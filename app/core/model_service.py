"""统一模型服务（v6.3.0 §5.4）：所有模块只通过这里查询/安装/校验/切换模型。

设计边界（不重复造轮子）：
- 模型清单与许可仍由 ``core.models`` 定义，版本清单/热更换/回滚仍由
  ``core.model_manager.ModelManager`` 实现，生成式模型下载/校验仍由
  ``core.model_download`` 实现，本地 ONNX 导入仍由 ``core.model_install`` 实现；
- 本模块只做**统一视图 + 统一入口**：把上面几处合并成一张 ``ModelRecord`` 表，
  补齐 ``id / 名称 / 类型 / 版本 / 路径 / 哈希 / 来源 / 依赖 / 后端 /
  输入输出规范 / 安装状态 / 可用状态 / 兼容性`` 字段，并提供
  verify / install / download / uninstall / upgrade / rollback /
  check_dependencies 这些标准动作；
- 破坏性操作（卸载）有明确边界：当前 active 版本拒绝卸载，文件先备份到
  ``Backups/models/<时间戳>/`` 再移出 ``Models/``，且只允许操作
  ``Models/`` 目录内的文件（防路径穿越）。
"""
from __future__ import annotations

import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import model_download, model_install, models, restore_models, swap_models
from .model_manager import ModelError
from .model_manager import manager as default_manager
from .paths import BACKUPS_DIR, MODELS_DIR
from .error_log import note_swallowed

KIND_LABELS: dict[str, str] = {
    "detect": "人脸检测",
    "embed": "人脸特征",
    "swap": "换脸推理",
    "restore": "人脸修复",
    "generative": "生成式模型",
}

_KIND_BY_KEY = {"yunet": "detect", "arcface": "embed", "inswapper": "swap",
                "gfpgan": "restore"}

#: 输入/输出契约（与 model_manager._EXPECTED_IO 对齐，用于界面/报告展示）
_IO_SPEC: dict[str, dict] = {
    "yunet": {"inputs": ["input"], "outputs": ["boxes", "scores", "landmarks"]},
    "arcface": {"inputs": ["input"], "outputs": ["output"]},
    "inswapper": {"inputs": ["target", "source"], "outputs": ["output"]},
    "gfpgan": {"inputs": ["input"], "outputs": ["output"]},
}

#: 依赖关系：换脸要 arcface + yunet + 身份映射矩阵；其余模型无前置依赖
_DEPS: dict[str, tuple[str, ...]] = {
    "yunet": (),
    "arcface": ("yunet",),
    "inswapper": ("arcface", "yunet"),
    "gfpgan": (),
}

EMAP_PATH = MODELS_DIR / "inswapper_emap.npy"


@dataclass
class ModelRecord:
    """统一模型记录：界面、任务台账与报告共用同一份结构。"""

    id: str
    name: str
    kind: str
    version: str = ""
    path: str = ""
    sha256: str = ""
    source: str = ""
    deps: list[str] = field(default_factory=list)
    backend: str = "onnxruntime"
    io_spec: dict = field(default_factory=dict)
    installed: bool = False
    available: bool = False
    compatibility: dict = field(default_factory=dict)
    size_mb: float = 0.0
    license: str = ""
    license_status: str = "not_applicable"
    hot_swap: bool = False
    versions: list[dict] = field(default_factory=list)
    notes: str = ""
    reason: str = ""

    @property
    def kind_label(self) -> str:
        return KIND_LABELS.get(self.kind, self.kind)

    def as_dict(self) -> dict:
        data = dict(self.__dict__)
        data["kind_label"] = self.kind_label
        return data


def _inside_models(path: Path) -> bool:
    """路径必须落在 ``Models/`` 之内，防止误删用户目录外的文件。"""
    try:
        resolved = path.resolve()
        root = MODELS_DIR.resolve()
        return resolved == root or root in resolved.parents
    except Exception:
        return False


class ModelService:
    """统一模型服务门面；默认复用全局 ``model_manager.manager``。"""

    def __init__(self, manager=None) -> None:
        self._mm = manager or default_manager

    # ------------------------------------------------------------------
    # 统一视图
    # ------------------------------------------------------------------
    def _family(self, key: str) -> str:
        try:
            return str(self._mm.entry(key).get("family") or "")
        except Exception:
            return ""

    def _core_record(self, item: models.ModelItem) -> ModelRecord:
        key = item.key
        try:
            desc = self._mm.describe(key)
        except Exception as exc:  # 清单异常也不能让模型中心崩掉
            desc = {"current": "", "path": "", "sha256": "", "ready": False,
                    "size_mb": 0.0, "versions": [], "hot_swap": False,
                    "error": str(exc)}
        installed = bool(desc.get("ready")) and models.is_installed(item)
        try:
            block = models.model_block_reason(key)
        except Exception as exc:
            block = f"许可检查失败：{exc}"
        try:
            license_info = models.license_info(key)
        except Exception:
            license_info = {}
        compatibility: dict = {"supported": True, "reason": ""}
        active_name = Path(str(desc.get("path") or item.path.name)).name
        spec = None
        if key == "inswapper":
            spec = swap_models.spec_for(active_name, self._family(key))
        elif key == "gfpgan":
            spec = restore_models.spec_for(active_name, self._family(key))
        if spec is not None:
            compatibility = {"supported": bool(spec.supported),
                             "reason": spec.reason, "family": spec.family,
                             "display": spec.display, "size": spec.size}
        available = installed and not block and bool(compatibility.get("supported", True))
        return ModelRecord(
            id=key, name=item.name, kind=_KIND_BY_KEY.get(key, "core"),
            version=str(desc.get("current") or item.version or ""),
            path=str(desc.get("path") or item.path),
            sha256=str(desc.get("sha256") or ""),
            source=str(item.url or ""),
            deps=list(_DEPS.get(key, ())),
            backend="opencv_dnn" if key == "yunet" else "onnxruntime",
            io_spec=dict(_IO_SPEC.get(key, {})),
            installed=installed, available=available, compatibility=compatibility,
            size_mb=float(desc.get("size_mb") or 0.0),
            license=str(license_info.get("license") or ""),
            license_status="blocked" if block else "ok",
            hot_swap=bool(desc.get("hot_swap", False)),
            versions=list(desc.get("versions") or []),
            notes=item.desc, reason=block or ("" if installed else "模型文件缺失"),
        )

    def _generation_record(self, item: model_download.GenerationModel) -> ModelRecord:
        root = model_download.model_dir(item.key)
        files: list[tuple[str, Path]] = []
        path_error = ""
        for rel, _url in item.files:
            try:
                files.append((rel, model_download._file_target(item.key, rel)))
            except ValueError as exc:
                path_error = str(exc)
        installed = bool(files) and not path_error and len(files) == len(item.files) \
            and all(p.is_file() for _rel, p in files)
        size_mb = 0.0
        for _rel, p in files:
            try:
                if p.is_file():
                    size_mb += p.stat().st_size / 1048576
            except OSError as exc:
                note_swallowed('app/core/model_service.py:175 ModelService._generation_record', exc)
        return ModelRecord(
            id=item.key, name=item.label, kind="generative", version="v1",
            path=str(root), sha256="", source="huggingface",
            deps=list(item.components), backend="local",
            io_spec={"inputs": ["prompt", "image"], "outputs": ["image", "video"]},
            installed=installed, available=False,
            compatibility={"supported": True, "min": item.min_config_text,
                           "recommended": item.total_config_text,
                           "note": item.note},
            size_mb=round(size_mb, 1), license="", license_status="not_applicable",
            hot_swap=False, versions=[],
            notes=item.note, reason=(
                "模型权重已存在，但未接入本地推理后端，不能执行生成"
                if installed else f"模型目录路径无效：{path_error}" if path_error else "尚未下载"),
        )

    def registry(self) -> list[dict]:
        """统一模型注册表（核心模型 + 生成式本地模型）。"""
        out: list[ModelRecord] = []
        for item in models.MODEL_ITEMS:
            out.append(self._core_record(item))
        try:
            for gen in model_download.catalog():
                out.append(self._generation_record(gen))
        except Exception as exc:
            note_swallowed('app/core/model_service.py:199 ModelService.registry', exc)
        return [r.as_dict() for r in out]

    def get(self, model_id: str) -> dict | None:
        for row in self.registry():
            if row.get("id") == model_id:
                return row
        return None

    def status(self) -> dict:
        rows = self.registry()
        return {
            "total": len(rows),
            "installed": sum(1 for r in rows if r.get("installed")),
            "available": sum(1 for r in rows if r.get("available")),
            "missing": [r["id"] for r in rows if not r.get("installed")],
            "blocked": [r["id"] for r in rows
                        if r.get("installed") and r.get("reason")],
            "by_kind": {kind: sum(1 for r in rows if r.get("kind") == kind)
                        for kind in KIND_LABELS},
            "runtime": {
                "providers": list(getattr(self._mm.runtime, "providers", ()) or ()),
                "execution_mode": self._mm.runtime.execution_mode,
                "intra_op_threads": self._mm.runtime.intra_op_threads,
                "sessions": self._mm.session_count(),
            },
        }

    # ------------------------------------------------------------------
    # 校验
    # ------------------------------------------------------------------
    def verify(self, model_id: str, version: str | None = None,
               *, force_hash: bool = False) -> dict:
        """校验模型文件与清单哈希；核心模型走 model_manager，生成式走 model_download。"""
        if model_id in {item.key for item in models.MODEL_ITEMS}:
            try:
                path, digest = self._mm.verify_file(model_id, version,
                                                    force_hash=force_hash)
                if digest:
                    message = f"{model_id} 校验通过（SHA256 已核对）"
                else:
                    # 清单没有登记哈希时不得宣称“校验通过”：如实标注未做完整性核对
                    message = f"{model_id} 文件存在，但清单未记录 SHA256，未做哈希核对"
                return {"ok": True, "id": model_id, "path": str(path),
                        "sha256": digest, "message": message}
            except Exception as exc:
                return {"ok": False, "id": model_id, "path": "", "sha256": "",
                        "message": str(exc)}
        item = model_download.get(model_id)
        if item is not None:
            # v6.3.1：统一模型服务的显式校验要求清单里有 SHA256 记录
            ok, msg = model_download.verify(model_id, require_hash=True)
            return {"ok": bool(ok), "id": model_id,
                    "path": str(model_download.model_dir(model_id)),
                    "sha256": "", "message": msg}
        return {"ok": False, "id": model_id, "path": "", "sha256": "",
                "message": f"未知模型：{model_id}"}

    # ------------------------------------------------------------------
    # 安装 / 下载 / 升级 / 回滚
    # ------------------------------------------------------------------
    def register_local(self, path: str | Path, key: str = "inswapper",
                       name: str = "", family: str = "") -> dict:
        """导入本地 ONNX（换脸 / 修复），内部复用 model_install 的校验流程。"""
        return model_install.register_local_model(path, key=key, name=name, family=family)

    def download(self, model_id: str, progress=None, cancel=None) -> dict:
        """下载生成式本地模型（支持断点续传与取消，完成后自动校验）。"""
        item = model_download.get(model_id)
        if item is None:
            return {"ok": False, "id": model_id, "message": f"未知的本地模型：{model_id}"}
        ok, msg = model_download.download(model_id, progress=progress, cancel=cancel)
        return {"ok": bool(ok), "id": model_id, "message": msg}

    def upgrade(self, model_id: str, version: str) -> dict:
        """切换到指定版本（热更换，失败自动回滚到旧版本）。"""
        try:
            return self._mm.swap_model(model_id, version)
        except Exception as exc:
            return {"ok": False, "message": f"切换失败：{exc}"}

    def rollback(self, model_id: str, reason: str = "用户请求回滚") -> dict:
        return self._mm.rollback(model_id, reason)

    def uninstall(self, model_id: str, version: str | None = None,
                  *, dry_run: bool = False) -> dict:
        """卸载指定模型（或非当前版本）。

        安全边界：
        - 生成式模型：整目录删除（``model_download.remove``）；
        - 核心模型：只能删除“非当前 active”的版本；文件先备份到
          ``Backups/models/<时间戳>/``，再移出 ``Models/`` 并从清单注销；
        - 路径必须位于 ``Models/`` 内，否则拒绝（防路径穿越）。
        """
        gen = model_download.get(model_id)
        if gen is not None:
            if dry_run:
                return {"ok": True, "id": model_id, "dry_run": True,
                        "message": f"将删除 {model_download.model_dir(model_id)}"}
            ok, msg = model_download.remove(model_id)
            return {"ok": bool(ok), "id": model_id, "message": msg}
        item = models.item_by_key(model_id)
        if item is None:
            return {"ok": False, "id": model_id, "message": f"未知模型：{model_id}"}
        current = str(self._mm.current(model_id) or "")
        target = str(version or "")
        if not target:
            return {"ok": False, "id": model_id,
                    "message": "卸载核心模型必须显式指定版本；当前使用的版本不能卸载"}
        if target == current:
            return {"ok": False, "id": model_id,
                    "message": f"{model_id} 版本 {target} 正在使用，请先切换到其他版本再卸载"}
        try:
            entry = self._mm.entry(model_id, target)
        except ModelError as exc:
            return {"ok": False, "id": model_id, "message": str(exc)}
        raw = str(entry.get("path") or "")
        path = Path(raw)
        if not path.is_absolute():
            rel = raw.replace("\\", "/")
            if rel.startswith("Models/"):
                rel = rel[len("Models/"):]
            path = MODELS_DIR / rel
        if not _inside_models(path):
            return {"ok": False, "id": model_id,
                    "message": f"拒绝卸载 Models 目录以外的文件：{path}"}
        if dry_run:
            return {"ok": True, "id": model_id, "dry_run": True,
                    "message": f"将备份并移出 {path}"}
        backup_dir = BACKUPS_DIR / "models" / time.strftime("%Y%m%d_%H%M%S")
        moved = ""
        try:
            if path.is_file():
                backup_dir.mkdir(parents=True, exist_ok=True)
                dst = backup_dir / path.name
                shutil.move(str(path), str(dst))
                moved = str(dst)
        except OSError as exc:
            return {"ok": False, "id": model_id, "message": f"备份失败，已放弃卸载：{exc}"}
        try:
            removed = self._mm.remove_version(model_id, target)
        except Exception as exc:
            removed = False
            remove_error = str(exc)
        else:
            remove_error = "版本清单未确认删除"
        if not removed:
            # The model file was moved only to protect it with a backup. If the
            # manifest commit fails, restore the original location so it cannot
            # remain silently registered as a missing file.
            if moved:
                try:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(moved, str(path))
                except OSError as exc:
                    return {"ok": False, "id": model_id, "version": target,
                            "backup": moved,
                            "message": (f"版本清单更新失败：{remove_error}；原文件恢复失败：{exc}，"
                                        f"文件备份保留在 {moved}")}
            return {"ok": False, "id": model_id, "version": target,
                    "message": f"版本清单更新失败，已恢复原文件：{remove_error}"}
        return {"ok": True, "id": model_id, "version": target, "backup": moved,
                "message": f"已卸载 {model_id} 版本 {target}（备份在 {moved or '无文件'}）"}

    # ------------------------------------------------------------------
    # 依赖与可用性
    # ------------------------------------------------------------------
    def check_dependencies(self, model_id: str) -> dict:
        """检查模型依赖是否齐全（含 inswapper 的身份映射矩阵）。"""
        item = models.item_by_key(model_id)
        if item is None:
            gen = model_download.get(model_id)
            if gen is None:
                return {"ok": False, "id": model_id, "missing": [],
                        "message": f"未知模型：{model_id}"}
            missing = []
            for rel, _url in gen.files:
                try:
                    present = model_download._file_target(model_id, rel).is_file()
                except ValueError:
                    present = False
                if not present:
                    missing.append(rel)
            return {"ok": not missing, "id": model_id, "missing": missing,
                    "message": "依赖齐全" if not missing else "缺少：" + "、".join(missing)}
        missing: list[str] = []
        for dep in _DEPS.get(model_id, ()):
            dep_item = models.item_by_key(dep)
            if dep_item is None or not models.is_installed(dep_item):
                missing.append(dep)
        if model_id == "inswapper" and not EMAP_PATH.exists():
            missing.append("inswapper_emap")
        return {"ok": not missing, "id": model_id, "missing": missing,
                "message": "依赖齐全" if not missing else "缺少依赖：" + "、".join(missing)}

    def available(self, model_id: str) -> tuple[bool, str]:
        """（是否可用，中文原因）；供引擎与界面统一判断。"""
        row = self.get(model_id)
        if row is None:
            return False, f"未知模型：{model_id}"
        if not row.get("installed"):
            return False, row.get("reason") or "模型文件缺失"
        if row.get("reason"):
            return False, str(row["reason"])
        if not row.get("compatibility", {}).get("supported", True):
            return False, str(row["compatibility"].get("reason") or "模型不兼容")
        return True, f"{row.get('name')} 可用"


#: 全局单例：其它模块统一 `from ..core.model_service import service`
service = ModelService()
