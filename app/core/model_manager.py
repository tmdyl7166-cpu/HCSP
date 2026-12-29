"""模型版本清单与热更换。

设计边界：
- 这里只管理“模型文件 → ONNX/OpenCV 会话”的生命周期，不做换脸逻辑；
- 换版本时先验证清单、SHA256 和输入/输出签名，再预加载新会话；
- 新会话加载失败不切换；加载成功后原子替换 active 版本；
- 新版本推理抛错时，自动回滚到上一个可用会话并重试一次；
- 所有切换/回滚写 JSONL 事件日志，供设置页和排查使用。
"""
from __future__ import annotations

import copy
import gc
import json
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from threading import RLock
from typing import Any

from . import models
from .paths import LOGS_DIR, MODELS_DIR
from .error_log import note_swallowed
from .atomic import replace_with_retry


@dataclass(frozen=True)
class RuntimeConfig:
    """ORT 运行参数；供基准测试与不同设备显式切换，默认保持历史基线。"""

    execution_mode: str = "sequential"      # sequential | parallel
    intra_op_threads: int = 0                # 0 = 按物理核数自动（上限 6）
    inter_op_threads: int = 1
    enable_mem_pattern: bool = False
    providers: tuple[str, ...] | None = None  # None = CUDA 优先，否则 CPU

    def normalized(self) -> "RuntimeConfig":
        mode = "parallel" if str(self.execution_mode).lower() == "parallel" else "sequential"
        return RuntimeConfig(
            execution_mode=mode,
            intra_op_threads=max(0, int(self.intra_op_threads)),
            inter_op_threads=max(1, int(self.inter_op_threads)),
            enable_mem_pattern=bool(self.enable_mem_pattern),
            providers=tuple(self.providers) if self.providers else None,
        )


def _auto_intra_threads() -> int:
    """v6.2.1：自动线程按物理核心数计算并限制在 6 以内。

    旧实现用逻辑核数且上限 16，在超线程 CPU 上会与界面/主线程争抢；
    物理核数识别失败时回退逻辑核数，仍保证不超过安全上限。
    """
    try:
        from .hardware import physical_cores

        cores = int(physical_cores() or 0)
    except Exception:
        cores = 0
    if cores <= 0:
        cores = int(os.cpu_count() or 4)
    return max(1, min(6, cores))


def build_session_options(runtime: RuntimeConfig):
    """基准脚本与运行时代码共用同一份 SessionOptions，避免两套参数漂移。"""
    ort = _ensure_ort()
    cfg = runtime.normalized()
    so = ort.SessionOptions()
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    cores = _auto_intra_threads()
    so.intra_op_num_threads = max(1, min(cfg.intra_op_threads or cores, 16))
    so.inter_op_num_threads = max(1, cfg.inter_op_threads)
    so.enable_mem_pattern = bool(cfg.enable_mem_pattern)
    so.execution_mode = (ort.ExecutionMode.ORT_PARALLEL
                         if cfg.execution_mode == "parallel"
                         else ort.ExecutionMode.ORT_SEQUENTIAL)
    return so


_PROVIDER_MAP = {
    "auto": None,
    "cuda": ("CUDAExecutionProvider", "CPUExecutionProvider"),
    "tensorrt": ("TensorrtExecutionProvider", "CUDAExecutionProvider",
                 "CPUExecutionProvider"),
    "dml": ("DmlExecutionProvider", "CPUExecutionProvider"),
    "cpu": ("CPUExecutionProvider",),
}


def runtime_from_settings() -> RuntimeConfig:
    """把设置页/配置文件里的性能开关转成运行参数；未知值按安全默认处理。"""
    from .settings import settings
    provider = str(settings.get("ort_provider", "auto")).strip().lower()
    providers = _PROVIDER_MAP.get(provider, None)
    mode = str(settings.get("ort_execution_mode", "sequential")).strip().lower()
    return RuntimeConfig(
        execution_mode=mode if mode in ("sequential", "parallel") else "sequential",
        intra_op_threads=max(0, int(settings.get("ort_intra_op_threads", 0) or 0)),
        inter_op_threads=max(1, int(settings.get("ort_inter_op_threads", 1) or 1)),
        enable_mem_pattern=bool(settings.get("ort_enable_mem_pattern", False)),
        providers=providers,
    ).normalized()


MANIFEST_PATH = MODELS_DIR / "versions.json"
EVENT_LOG = LOGS_DIR / "model_versions.log"

# 兼容性签名：模型必须具备这些输入/输出名，避免“能加载但一跑就错”的错版。
# 用集合比较：不同导出版本的节点顺序可能不同（source/target 先后），
# 允许模型带额外输入（例如修复模型的 weight 控件），但必需项不能缺。
_EXPECTED_IO = {
    "arcface": ({"input"}, {"output"}),
    "inswapper": ({"target", "source"}, {"output"}),
    # 修复模型输出节点名各家不一致（output / out / 0），只要求“至少一个输出”；
    # CodeFormer 还带 weight 输入，集合比较天然允许额外输入。
    "gfpgan": ({"input"}, set()),
}

_SUPPORTED = {
    "yunet": ("人脸定位", "YuNet 检测器可重建"),
    "arcface": ("人脸特征", "ArcFace 会话可替换"),
    "inswapper": ("换脸推理", "inswapper 会话可替换"),
    "gfpgan": ("人脸修复", "GFPGAN 会话可替换"),
}


class ModelError(RuntimeError):
    """模型版本不可用/不兼容/校验失败。"""


def _ensure_ort():
    """Windows 下先加载 Qt 自带 VC++ 运行库，再导入 onnxruntime。"""
    try:
        import PySide6.QtCore  # noqa: F401
    except Exception as exc:
        note_swallowed('app/core/model_manager.py:135 _ensure_ort', exc)
    import onnxruntime as ort
    return ort


def _portable_rel(path: str | Path) -> str:
    """把历史清单里的绝对路径压回相对 ``Models/`` 的路径。

    旧安装或旧机器留下的 ``C:\\Users\\...\\Models\\xxx.onnx`` 不能直接使用，
    否则换一台电脑就会报 “Can't read ONNX file”。已知模型统一按最后的
    ``Models`` 目录截断；无法判断时只保留文件名，落到当前 ``Models`` 目录。
    """
    p = Path(str(path or ""))
    if not p.is_absolute():
        rel = str(p).replace("\\", "/").lstrip("./")
        return rel
    parts = list(p.parts)
    for anchor in ("Models", "models"):
        if anchor in parts:
            idx = len(parts) - 1 - parts[::-1].index(anchor)
            tail = [x for x in parts[idx + 1:] if x not in ("", ".")]
            if tail:
                return "Models/" + "/".join(tail)
    # 可选工具权重统一落 Tools/（%LOCALAPPDATA%\HCSP\Tools），清单里按前缀记录
    for anchor in ("Tools", "tools"):
        if anchor in parts:
            idx = len(parts) - 1 - parts[::-1].index(anchor)
            tail = [x for x in parts[idx + 1:] if x not in ("", ".")]
            if tail:
                return "Tools/" + "/".join(tail)
    # 外部绝对路径：文件仍存在才保留，避免把用户自选模型误搬走
    try:
        if p.exists():
            return str(p)
    except OSError as exc:
        note_swallowed('app/core/model_manager.py:163 _portable_rel', exc)
    return p.name


def _tools_root() -> Path:
    """工具权重根（%LOCALAPPDATA%\\HCSP\\Tools）；每次调用现读，便于测试打补丁。"""
    from .paths import TOOLS_DIR
    return TOOLS_DIR


def _resolve(path: str | Path) -> Path:
    raw = str(path or "")
    if not raw:
        return Path()
    p = Path(raw)
    if p.is_absolute():
        parts = list(p.parts)
        for anchor in ("Tools", "tools"):
            if anchor in parts:
                tail = parts[len(parts) - 1 - parts[::-1].index(anchor) + 1:]
                target = Path(*tail) if tail else Path()
                if target.is_absolute() or ".." in target.parts:
                    raise ModelError(f"工具路径越界：{raw}")
                root = _tools_root()
                resolved = (root / target).resolve()
                if not resolved.is_relative_to(root.resolve()):
                    raise ModelError(f"工具路径越界：{raw}")
                return resolved
        if "Models" in parts or "models" in parts:
            rel = _portable_rel(p)
            rel = rel.removeprefix("Models/")
            target = Path(rel)
            if target.is_absolute() or ".." in target.parts:
                raise ModelError(f"模型路径越界：{raw}")
            resolved = (MODELS_DIR / target).resolve()
            if not resolved.is_relative_to(MODELS_DIR.resolve()):
                raise ModelError(f"模型路径越界：{raw}")
            return resolved
        # 外部绝对路径：不再静默改指向当前 Models 目录，缺失由调用方按 exists() 判定
        return p
    rel = raw.replace("\\", "/")
    if rel.startswith("Models/"):
        rel = rel[len("Models/"):]
    elif rel.startswith("Tools/"):
        target = Path(rel[len("Tools/"):])
        if target.is_absolute() or ".." in target.parts:
            raise ModelError(f"工具路径越界：{raw}")
        root = _tools_root()
        resolved = (root / target).resolve()
        if not resolved.is_relative_to(root.resolve()):
            raise ModelError(f"工具路径越界：{raw}")
        return resolved
    target = Path(rel)
    if target.is_absolute() or ".." in target.parts:
        raise ModelError(f"模型路径越界：{raw}")
    resolved = (MODELS_DIR / target).resolve()
    if not resolved.is_relative_to(MODELS_DIR.resolve()):
        raise ModelError(f"模型路径越界：{raw}")
    return resolved


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class ModelManager:
    def __init__(self, manifest_path: Path | None = None,
                 log_path: Path | None = None,
                 runtime: RuntimeConfig | None = None) -> None:
        self.manifest_path = Path(manifest_path or MANIFEST_PATH)
        self.log_path = Path(log_path or EVENT_LOG)
        self._lock = RLock()
        self._swap_lock = RLock()
        self._data: dict = {}
        self._sessions: dict[tuple[str, str], Any] = {}
        self._active: dict[str, str] = {}
        self._fallback: dict[str, tuple[str, Any]] = {}
        self._hash_cache: dict[tuple[str, int, int], str] = {}
        self._generation = 0
        self.runtime = (runtime or runtime_from_settings()).normalized()
        self.last_provider_fallback: dict | None = None
        self.provider_events: list[dict] = []
        self._ensure_manifest()

    # ------------------------------------------------------------------
    # 清单
    # ------------------------------------------------------------------
    def _bootstrap(self) -> dict:
        checks = {}
        try:
            raw = json.loads((MODELS_DIR / "checksums.json").read_text("utf-8"))
            checks = {str(k): str(v) for k, v in raw.items()}
        except Exception:
            checks = {}
        data = {"schema": 1, "updated": _now(), "models": {}}
        for item in models.MODEL_ITEMS:
            digest = checks.get(item.key, "")
            data["models"][item.key] = {
                "current": item.version or "v1",
                "versions": [{
                    "version": item.version or "v1",
                    "path": str(item.path.relative_to(MODELS_DIR)) if item.path.is_relative_to(MODELS_DIR)
                    else str(item.path),
                    "sha256": digest,
                    "size": item.expect,
                    "url": item.url,
                    "opset": 0,
                    "compatible_engines": [],
                    "notes": item.desc,
                }],
            }
        return data

    def _normalize(self, data: dict) -> tuple[dict, bool]:
        changed = False
        if not isinstance(data, dict):
            data, changed = self._bootstrap(), True
        if not isinstance(data.get("models"), dict):
            data["models"], changed = self._bootstrap()["models"], True
        for item in models.MODEL_ITEMS:
            block = data["models"].get(item.key)
            if not isinstance(block, dict) or not block.get("versions"):
                base = self._bootstrap()["models"][item.key]
                data["models"][item.key] = base
                changed = True
                continue
            versions = [v for v in block.get("versions") or [] if isinstance(v, dict)]
            if not versions:
                data["models"][item.key] = self._bootstrap()["models"][item.key]
                changed = True
                continue
            for v in versions:
                raw_path = str(v.get("path") or "").strip()
                rel = _portable_rel(raw_path)
                if raw_path != rel and rel:
                    v["path"] = rel
                    changed = True
                if not v.get("path"):
                    v["path"] = str(item.path.relative_to(MODELS_DIR))
                    changed = True
            current = str(block.get("current") or versions[0].get("version") or "v1")
            if not any(str(v.get("version")) == current for v in versions):
                block["current"] = str(versions[0].get("version") or "v1")
                changed = True
            if not block.get("current"):
                block["current"] = str(versions[0].get("version") or "v1")
                changed = True
        if not data.get("schema"):
            data["schema"] = 1
            changed = True
        return data, changed

    def _ensure_manifest(self) -> None:
        with self._lock:
            if self.manifest_path.exists():
                try:
                    data = json.loads(self.manifest_path.read_text("utf-8"))
                except Exception:
                    # Preserve corrupt user version metadata before bootstrapping;
                    # never silently replace the only copy.
                    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                    backup = self.manifest_path.with_name(
                        f"{self.manifest_path.name}.corrupt_{stamp}.bak")
                    try:
                        backup.write_bytes(self.manifest_path.read_bytes())
                    except OSError as exc:
                        raise ModelError(
                            f"模型版本清单损坏且无法备份，已停止覆盖：{exc}") from exc
                    data = {}
            else:
                data = {}
            data, changed = self._normalize(data)
            self._data = data
            self._active = {k: str(v.get("current") or "")
                            for k, v in data["models"].items()}
            if changed or not self.manifest_path.exists():
                self._write()

    def _write(self) -> None:
        self.manifest_path.parent.mkdir(parents=True, exist_ok=True)
        self._data["updated"] = _now()
        tmp = self.manifest_path.with_suffix(".json.tmp")
        try:
            tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), "utf-8")
            replace_with_retry(tmp, self.manifest_path)
        except Exception:
            try:
                tmp.unlink(missing_ok=True)
            except OSError as exc:
                note_swallowed('app/core/model_manager.py:ModelManager._write', exc)
            raise

    def reload(self) -> dict:
        with self._lock:
            self._ensure_manifest()
            return copy.deepcopy(self._data)

    def manifest(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._data)

    def models(self) -> dict:
        return self.manifest().get("models", {})

    def versions(self, key: str) -> list[dict]:
        with self._lock:
            block = self._data.get("models", {}).get(key) or {}
            return copy.deepcopy(block.get("versions") or [])

    def current(self, key: str) -> str:
        with self._lock:
            return str(self._active.get(key) or "")

    def entry(self, key: str, version: str | None = None) -> dict:
        with self._lock:
            block = self._data.get("models", {}).get(key) or {}
            # 以内存里的 _active 为准：swap_model 先改它，再落盘，
            # 否则热更换后 entry()/active_path() 会继续返回旧版本的文件。
            version = str(version or self._active.get(key) or block.get("current") or "")
            for v in block.get("versions") or []:
                if str(v.get("version")) == version:
                    return copy.deepcopy(v)
            raise ModelError(f"{key} 没有版本 {version}")

    def active_path(self, key: str, fallback: str | Path | None = None) -> Path:
        try:
            return _resolve(self.entry(key)["path"])
        except Exception:
            return _resolve(fallback) if fallback else Path()

    def describe(self, key: str) -> dict:
        from . import models as mod
        with self._lock:
            block = self._data.get("models", {}).get(key) or {}
            current = str(self._active.get(key) or block.get("current") or "")
            versions = copy.deepcopy(block.get("versions") or [])
            entry = next((v for v in versions if str(v.get("version")) == current), {})
            path = _resolve(entry.get("path", ""))
            ready = False
            size_mb = 0.0
            try:
                # 使用与 is_installed 相同的标准：文件存在且大小 >= 92% 期望值
                path_exists = path.exists()
                if path_exists:
                    import os
                    actual_size = path.stat().st_size
                    expected_size = mod._expected_size(mod.MODEL_ITEMS[[m.key for m in mod.MODEL_ITEMS].index(key)]) if key in [m.key for m in mod.MODEL_ITEMS] else 0
                    ready = actual_size >= int(expected_size * 0.92) if expected_size > 0 else False
                    size_mb = round(actual_size / 1048576, 1) if ready else 0.0
                else:
                    ready = False
            except OSError:
                ready = False
            return {
                "key": key,
                "current": current,
                "version": current,
                "sha256": str(entry.get("sha256") or ""),
                "sha256_short": str(entry.get("sha256") or "")[:12],
                "opset": entry.get("opset"),
                "url": entry.get("url") or "",
                "compatible_engines": entry.get("compatible_engines") or [],
                "hot_swap": key in _SUPPORTED,
                "path": str(path),
                "ready": ready,
                "size_mb": size_mb,
                "versions": versions,
            }

    def inventory(self) -> list[dict]:
        out = []
        for item in models.MODEL_ITEMS:
            info = self.describe(item.key)
            versions = []
            for v in info["versions"]:
                versions.append({
                    "version": str(v.get("version") or ""),
                    "sha256": str(v.get("sha256") or ""),
                    "sha256_short": str(v.get("sha256") or "")[:12],
                    "opset": v.get("opset"),
                    "url": v.get("url") or "",
                    "compatible_engines": v.get("compatible_engines") or [],
                    "notes": v.get("notes") or "",
                    "current": str(v.get("version") or "") == info["current"],
                })
            out.append({
                "key": item.key, "name": item.name, "desc": item.desc,
                "ready": info["ready"], "size_mb": info["size_mb"],
                "required": item.required, "version": info["current"],
                "sha256": info["sha256"], "sha256_short": info["sha256_short"],
                "opset": info["opset"], "hot_swap": info["hot_swap"],
                "versions": versions,
            })
        return out

    # ------------------------------------------------------------------
    # 校验/会话
    # ------------------------------------------------------------------
    def verify_file(self, key: str, version: str | None = None,
                    *, force_hash: bool = False) -> tuple[Path, str]:
        entry = self.entry(key, version)
        path = _resolve(entry.get("path", ""))
        if not path.exists():
            raise ModelError(f"{key} {entry.get('version')} 文件不存在：{path}")
        expected = str(entry.get("sha256") or "")
        if expected:
            stat = path.stat()
            cache_key = (str(path.resolve()), int(stat.st_size), int(stat.st_mtime_ns))
            actual = "" if force_hash else self._hash_cache.get(cache_key, "")
            if not actual:
                actual = models.sha256_file(path)
                self._hash_cache[cache_key] = actual
            if actual.lower() != expected.lower():
                self._hash_cache.pop(cache_key, None)
                raise ModelError(
                    f"{key} {entry.get('version')} SHA256 不一致（清单 {expected[:12]}…，"
                    f"实际 {actual[:12]}…），拒绝热更换")
            return path, actual
        return path, ""

    def _providers(self) -> list[str]:
        ort = _ensure_ort()
        available = list(ort.get_available_providers())
        requested = list(self.runtime.providers or [])
        if requested:
            usable = [p for p in requested if p in available]
            if usable:
                if "CPUExecutionProvider" not in usable:
                    usable.append("CPUExecutionProvider")
                return usable
            # 用户请求的后端不可用：显式回退 CPU，并把原因留给调用方查看。
            return ["CPUExecutionProvider"]
        return (["CUDAExecutionProvider", "CPUExecutionProvider"]
                if "CUDAExecutionProvider" in available else ["CPUExecutionProvider"])

    def _provider_candidates(self) -> list[list[str]]:
        """按“目标后端 → 次优加速后端 → CPU”生成真实可执行的降级链路。"""
        base = self._providers()
        if base == ["CPUExecutionProvider"]:
            return [base]
        candidates: list[list[str]] = [base]
        without_trt = [p for p in base if p != "TensorrtExecutionProvider"]
        if without_trt and without_trt != base:
            if "CPUExecutionProvider" not in without_trt:
                without_trt.append("CPUExecutionProvider")
            candidates.append(without_trt)
        if base != ["CPUExecutionProvider"]:
            candidates.append(["CPUExecutionProvider"])
        # 去重且保持顺序，避免同一组 provider 重试两次
        unique: list[list[str]] = []
        for item in candidates:
            if item not in unique:
                unique.append(item)
        return unique

    def _note_provider_fallback(self, requested: list[str], actual: list[str],
                                reason: str) -> None:
        event = {"requested": list(requested), "actual": list(actual),
                 "reason": str(reason)[:500], "time": _now()}
        with self._lock:
            self.last_provider_fallback = event
            self.provider_events.append(event)
            self.provider_events[:] = self.provider_events[-20:]

    def _options(self):
        return build_session_options(self.runtime)

    def set_runtime_config(self, runtime: RuntimeConfig) -> None:
        """切换 ORT 参数；配置未变化时直接跳过，避免无意义重建全部会话。"""
        norm = runtime.normalized()
        with self._swap_lock:
            with self._lock:
                if norm == self.runtime:
                    return
                self._sessions.clear()
                self._fallback.clear()
                self.runtime = norm
                self._generation += 1
            try:
                from . import face_parsing
                face_parsing.release_session()
            except Exception as exc:
                note_swallowed('app/core/model_manager.py:480 ModelManager.set_runtime_config', exc)
            gc.collect()

    @property
    def generation(self) -> int:
        """会话缓存代数；外部持有 Session 的引擎据此判断自己的缓存是否过期。"""
        return self._generation

    def session_count(self) -> int:
        with self._lock:
            return len(self._sessions)

    def unload_all(self) -> int:
        """释放全部会话（基准测试/退出前使用）；与只卸载非 active 的接口区分。"""
        with self._swap_lock:
            with self._lock:
                count = len(self._sessions)
                self._sessions.clear()
                self._fallback.clear()
                self._generation += 1
            try:
                from . import face_parsing
                face_parsing.release_session()
            except Exception as exc:
                note_swallowed('app/core/model_manager.py:504 ModelManager.unload_all', exc)
            gc.collect()
            return count

    def _prune_key_sessions(self, key: str, keep: set[str]) -> int:
        """删除同一模型下不再使用的会话，避免热更换/回滚后显存滞留。"""
        with self._lock:
            victims = [cache_key for cache_key in self._sessions
                       if cache_key[0] == key and cache_key[1] not in keep]
            for cache_key in victims:
                self._sessions.pop(cache_key, None)
        return len(victims)

    def _validate_session(self, key: str, sess) -> None:
        expected = _EXPECTED_IO.get(key)
        if not expected:
            return
        ins = {str(i.name) for i in sess.get_inputs()}
        outs = {str(o.name) for o in sess.get_outputs()}
        missing = expected[0] - ins
        if missing or not outs or (expected[1] and not (expected[1] & outs)):
            raise ModelError(
                f"{key} 输入输出不兼容：缺少 {sorted(missing) or '输出'}，"
                f"实际输入 {sorted(ins)}，输出 {sorted(outs)}")

    def _build(self, key: str, path: Path):
        if key == "yunet":
            import cv2
            # 先创建一次，确认文件是可用的 YuNet，而不是只“存在”
            return cv2.FaceDetectorYN.create(str(path), "", (320, 320), 0.6, 0.3, 5000)
        ort = _ensure_ort()
        candidates = self._provider_candidates()
        last_exc: Exception | None = None
        for providers in candidates:
            try:
                sess = ort.InferenceSession(str(path), self._options(), providers=providers)
                actual = list(sess.get_providers())
                wanted = providers[0]
                if providers != candidates[0]:
                    self._note_provider_fallback(
                        candidates[0], actual, f"{candidates[0][0]} 创建失败，已降级")
                elif wanted != "CPUExecutionProvider" and wanted not in actual:
                    self._note_provider_fallback(
                        providers, actual, f"ORT 未把会话放到 {wanted}")
                self._validate_session(key, sess)
                return sess
            except Exception as exc:
                last_exc = exc
                # 下一轮仍会尝试 CPU；失败原因保留在事件里，便于设置页/日志排查。
                self._note_provider_fallback(
                    providers, ["CPUExecutionProvider"],
                    f"{providers[0]} 初始化失败：{type(exc).__name__}: {exc}")
        raise ModelError(f"{key} 会话创建失败（已尝试 {candidates}）：{last_exc}")

    def load_model(self, key: str, version: str | None = None, *, force: bool = False):
        reason = models.model_block_reason(key)
        if reason:
            raise ModelError(reason)
        with self._lock:
            version = str(version or self._active.get(key) or self.entry(key)["version"])
            cached = self._sessions.get((key, version))
            if cached is not None and not force:
                return cached
        path, _digest = self.verify_file(key, version)
        obj = self._build(key, path)
        with self._lock:
            self._sessions[(key, version)] = obj
        return obj

    def session(self, key: str, version: str | None = None):
        return self.load_model(key, version)

    def has_session(self, key: str, version: str | None = None) -> bool:
        with self._lock:
            version = str(version or self._active.get(key) or "")
            return (key, version) in self._sessions

    def unload_model(self, key: str, version: str | None = None) -> int:
        """释放指定/全部版本会话；active 版本不会被卸载。"""
        with self._lock:
            active = self._active.get(key)
            victims = []
            for (k, v), obj in list(self._sessions.items()):
                if k != key or v == active:
                    continue
                if version is None or v == version:
                    victims.append(((k, v), obj))
            for cache_key, _obj in victims:
                self._sessions.pop(cache_key, None)
        if victims:
            gc.collect()
        return len(victims)

    # ------------------------------------------------------------------
    # 热更换/回滚
    # ------------------------------------------------------------------
    def swap_model(self, key: str, new_version: str) -> dict:
        new_version = str(new_version)
        reason = models.model_block_reason(key)
        if reason:
            with self._lock:
                old = self.current(key)
            self._log("license_blocked", key, old, new_version, reason)
            return {"ok": False, "rolled_back": False, "active": old,
                    "previous": old, "message": reason, "error": "license_blocked"}
        with self._swap_lock:
            with self._lock:
                old = self.current(key)
            if new_version == old:
                return {"ok": True, "active": old, "previous": old,
                        "already": True, "message": f"当前已是 {old}"}
            try:
                # 先在旧 active 仍可用的情况下预加载新版本，失败不碰旧会话；
                # 哈希/建会话可能耗时数秒，只短暂持状态锁，保证设置页仍能刷新。
                self.entry(key, new_version)
                path, digest = self.verify_file(key, new_version, force_hash=True)
                obj = self._build(key, path)
            except Exception as exc:
                message = f"热更换失败，已回滚到 {old}：{exc}"
                self._log("failed", key, old, new_version, message)
                return {"ok": False, "rolled_back": True, "active": old,
                        "previous": old, "message": message, "error": str(exc)}
            with self._lock:
                old_data = copy.deepcopy(self._data)
                old_active = dict(self._active)
                self._sessions[(key, new_version)] = obj
                # 持久化选择：否则重启后版本会悄悄回到旧值，active_path 也会指向旧文件
                block = self._data.get("models", {}).get(key)
                if block is not None and str(block.get("current") or "") != new_version:
                    block["current"] = new_version
                    try:
                        self._write()
                    except Exception:
                        self._data = old_data
                        self._active = old_active
                        self._sessions.pop((key, new_version), None)
                        message = f"热更换状态无法保存，保留当前版本 {old}"
                        self._log("failed", key, old, new_version, message)
                        return {"ok": False, "rolled_back": True, "active": old,
                                "previous": old, "message": message,
                                "error": "manifest_write_failed"}
                self._active[key] = new_version
                # 代数递增：通知持有 Session 的引擎（SwapEngine 的输入名缓存等）失效
                self._generation += 1
                old_obj = self._sessions.get((key, old))
                if old and old_obj is not None:
                    self._fallback[key] = (old, old_obj)
            # 旧 active 作为 fallback 保留；更早的临时版本立即释放。
            self._prune_key_sessions(key, {new_version, old})
            self._log("swapped", key, old, new_version,
                      f"已切换到 {new_version}，SHA256 {digest[:12] or '-'}")
            return {"ok": True, "active": new_version, "previous": old,
                    "sha256": digest, "message": f"已切换到 {new_version}"}

    def remove_version(self, key: str, version: str) -> bool:
        """删除一个非当前版本（导入校验失败时清理用；当前版本拒绝删除）。"""
        with self._lock:
            block = self._data.get("models", {}).get(key) or {}
            versions = block.get("versions") or []
            victim = next((v for v in versions if str(v.get("version")) == str(version)), None)
            if victim is None:
                return False
            if str(self._active.get(key) or block.get("current")) == str(version):
                return False
            old_data = copy.deepcopy(self._data)
            versions.remove(victim)
            try:
                self._write()
            except Exception:
                self._data = old_data
                raise
            self._log("removed", key, str(version), "", "已移除未通过校验的版本")
            return True

    def register_version(self, key: str, version: str, path: str | Path, *,
                         sha256: str = "", size: int = 0, family: str = "",
                         notes: str = "", url: str = "",
                         set_current: bool = True) -> dict:
        """登记一个新模型版本（下载/导入的自定义模型走这里）。

        ``family`` 写进版本条目，``swap.active_spec()`` 据此选择对齐模板与归一化；
        不填时按文件名推断。``size`` 用于安装状态判断（92% 容差），
        必须写真实字节数，否则更小体积的模型会被判成“未安装”。
        """
        with self._lock:
            old_data = copy.deepcopy(self._data)
            old_active = dict(self._active)
            block = self._data.get("models", {}).get(key)
            if not isinstance(block, dict):
                raise ModelError(f"清单里没有模型 {key}")
            rel = _portable_rel(path)
            versions = block.setdefault("versions", [])
            entry = next((v for v in versions if str(v.get("version")) == str(version)), None)
            payload = {"path": rel, "sha256": str(sha256 or ""), "notes": notes or ""}
            if size:
                payload["size"] = int(size)
            if url:
                payload["url"] = str(url)
            if family:
                payload["family"] = str(family)
            if entry is None:
                entry = {"version": str(version), "path": rel, "sha256": str(sha256 or ""),
                         "size": int(size), "url": str(url), "opset": 0,
                         "compatible_engines": [], "notes": notes or ""}
                if family:
                    entry["family"] = str(family)
                versions.append(entry)
            else:
                entry.update({k: v for k, v in payload.items() if v not in ("", None)})
                if size:
                    entry["size"] = int(size)
            if set_current:
                block["current"] = str(version)
                self._active[key] = str(version)
            try:
                self._write()
            except Exception:
                self._data = old_data
                self._active = old_active
                raise
            self._log("registered", key, self.current(key), str(version),
                      f"登记版本 {version} → {rel}（family={family or '按文件名推断'}）")
            return copy.deepcopy(entry)

    def rollback(self, key: str, reason: str) -> dict:
        with self._lock:
            active = self.current(key)
            fb = self._fallback.get(key)
            if not fb:
                return {"ok": False, "active": active, "message": "没有可回滚的上一版本"}
            old_version, old_obj = fb
            old_data = copy.deepcopy(self._data)
            old_active = dict(self._active)
            self._active[key] = old_version
            self._sessions[(key, old_version)] = old_obj
            block = self._data.get("models", {}).get(key)
            if block is not None:
                block["current"] = old_version
                try:
                    self._write()
                except Exception as exc:
                    self._data = old_data
                    self._active = old_active
                    return {"ok": False, "active": active,
                            "message": f"回滚状态无法保存，保留当前版本：{exc}"}
            self._generation += 1
            self._fallback.pop(key, None)
            self._prune_key_sessions(key, {old_version})
            self._log("rolled_back", key, active, old_version, reason)
            return {"ok": True, "active": old_version, "previous": active,
                    "message": f"已回滚到 {old_version}：{reason}"}

    def run(self, key: str, feed: dict, version: str | None = None) -> list:
        """执行一次推理；新版本推理异常时自动回滚并重试一次。

        v6.2.1：``version`` 显式给出时使用该版本会话（调度器为单次任务选择
        CodeFormer / GFPGAN 时按任务覆盖，不改变全局 active 版本）。
        """
        with self._lock:
            current = self.current(key)
            version = str(version or current)
            sess = self._sessions.get((key, version))
            fallback = self._fallback.get(key)
        if sess is None:
            sess = self.load_model(key, version)
        try:
            return sess.run(None, feed)
        except Exception as exc:
            if (version == current and fallback and fallback[0] != version
                    and fallback[1] is not None):
                self.rollback(key, f"{version} 推理异常：{exc}")
                return fallback[1].run(None, feed)
            raise

    def loaded_versions(self) -> dict[str, list[str]]:
        with self._lock:
            out: dict[str, list[str]] = {}
            for (key, version) in self._sessions:
                out.setdefault(key, []).append(version)
            return out

    # ------------------------------------------------------------------
    # 事件
    # ------------------------------------------------------------------
    def _log(self, status: str, key: str, old: str, new: str, message: str) -> None:
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            line = json.dumps({"time": _now(), "status": status, "model": key,
                               "from": old, "to": new, "message": message},
                              ensure_ascii=False)
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception as exc:
            note_swallowed('app/core/model_manager.py:766 ModelManager._log', exc)

    def history(self, limit: int = 20) -> list[dict]:
        try:
            lines = self.log_path.read_text("utf-8").splitlines()[-limit:]
        except Exception:
            return []
        out = []
        for line in lines:
            try:
                out.append(json.loads(line))
            except Exception as exc:
                note_swallowed('app/core/model_manager.py:778 ModelManager.history', exc)
        return out


manager = ModelManager()
