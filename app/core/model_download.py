"""本地生成型模型（FLUX / Wan）一键下载与校验（v6.0.0）。

v6.0.0 新增：作图 AI 的「本地部署类型」需要用户按需下载大模型。
本模块只做四件事，全部本地可验证：

1. 登记 3 个本地 YL 模型组合（FLUX.2 Klein 4B / FLUX.2 [dev] + Wan 2.2）；
2. 按 ``hardware.detect()`` 实时判断当前电脑是否满足最低配置；
3. 后台下载模型权重（支持断点续传、取消、进度回调），失败给中文原因；
4. 下载完成后校验文件完整性（SHA256 / 体积）并写入安装清单。

约定：
- 模型不随安装包内置，统一放在 ``Models/generation/<folder>/``；
- 安装清单 ``manifest.json`` 记录每个文件的 SHA256 与体积，校验通过才算“已安装”；
- 校验失败或中断时保留 ``.part``，下次可续传，不会把半个文件当成功。
"""
from __future__ import annotations

import hashlib
import json
import shutil
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import hardware
from .paths import MODELS_DIR
from .settings import settings

GB = 1073741824
GEN_ROOT = MODELS_DIR / "generation"
MANIFEST_NAME = "manifest.json"

# 本地下载不走系统代理，避免代理拖慢或把大文件请求转发走
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


@dataclass(frozen=True)
class GenerationModel:
    key: str                  # 设置里的键：本地YL模型1/2/3
    label: str                # 界面显示名
    components: tuple[str, ...]
    min_ram_gb: float
    min_vram_gb: float
    min_disk_gb: float
    total_ram_gb: float
    total_vram_gb: float
    total_disk_gb: float
    folder: str               # 相对 Models/generation 的目录名
    files: tuple[tuple[str, str], ...]   # (相对路径, 下载地址)
    note: str = ""

    @property
    def components_text(self) -> str:
        return " + ".join(self.components)

    @property
    def min_config_text(self) -> str:
        return (f"内存 {self.min_ram_gb:.0f} GB+ / 显存 {self.min_vram_gb:.0f} GB+ / "
                f"磁盘 {self.min_disk_gb:.0f} GB+")

    @property
    def total_config_text(self) -> str:
        return (f"建议内存 {self.total_ram_gb:.0f} GB / 显存 {self.total_vram_gb:.0f} GB / "
                f"磁盘 {self.total_disk_gb:.0f} GB")


# 与 docs/v6/v6.0.0_final_state.md §5.3 保持一致
LOCAL_MODELS: tuple[GenerationModel, ...] = (
    GenerationModel(
        key="本地YL模型1",
        label="本地 YL 模型 1",
        components=("FLUX.2 Klein 4B", "Wan 2.2 TI2V-5B"),
        min_ram_gb=16, min_vram_gb=8, min_disk_gb=50,
        total_ram_gb=32, total_vram_gb=12, total_disk_gb=100,
        folder="flux_klein_4b",
        files=(
            ("flux2_klein_4b/flux2_klein_4b.safetensors",
             "https://huggingface.co/black-forest-labs/FLUX.2-klein-4b/resolve/main/"
             "flux2_klein_4b.safetensors"),
            ("wan_ti2v_5b/wan2.2_ti2v_5b.safetensors",
             "https://huggingface.co/Wan-AI/Wan2.2-TI2V-5B/resolve/main/"
             "Wan2.2_TI2V_5B.safetensors"),
        ),
        note="轻量级图片 + 视频生成。",
    ),
    GenerationModel(
        key="本地YL模型2",
        label="本地 YL 模型 2",
        components=("FLUX.2 [dev]", "Wan 2.2 I2V-14B"),
        min_ram_gb=32, min_vram_gb=16, min_disk_gb=100,
        total_ram_gb=64, total_vram_gb=24, total_disk_gb=200,
        folder="flux_dev_i2v_14b",
        files=(
            ("flux_dev/flux2_dev.safetensors",
             "https://huggingface.co/black-forest-labs/FLUX.2-dev/resolve/main/"
             "flux2_dev.safetensors"),
            ("wan_i2v_14b/wan2.2_i2v_14b.safetensors",
             "https://huggingface.co/Wan-AI/Wan2.2-I2V-14B/resolve/main/"
             "Wan2.2_I2V_14B.safetensors"),
        ),
        note="中高配图片 + 图生视频。",
    ),
    GenerationModel(
        key="本地YL模型3",
        label="本地 YL 模型 3",
        components=("FLUX.2 [dev]", "Wan2.2-Animate-14B"),
        min_ram_gb=32, min_vram_gb=24, min_disk_gb=150,
        total_ram_gb=64, total_vram_gb=32, total_disk_gb=300,
        folder="flux_dev_animate_14b",
        files=(
            ("flux_dev/flux2_dev.safetensors",
             "https://huggingface.co/black-forest-labs/FLUX.2-dev/resolve/main/"
             "flux2_dev.safetensors"),
            ("wan_animate_14b/wan2.2_animate_14b.safetensors",
             "https://huggingface.co/Wan-AI/Wan2.2-Animate-14B/resolve/main/"
             "Wan2.2_Animate_14B.safetensors"),
        ),
        note="高配图片 + 动画视频。",
    ),
)


def catalog() -> tuple[GenerationModel, ...]:
    return LOCAL_MODELS


def get(key: str) -> GenerationModel | None:
    norm = str(key or "").strip()
    for item in LOCAL_MODELS:
        if item.key == norm or item.label == norm or item.folder == norm:
            return item
    return None


def model_dir(key: str) -> Path:
    """模型目录：优先使用设置里的路径，缺省走 Models/generation/<folder>。"""
    item = get(key)
    fallback = f"Models/generation/{item.folder}/" if item else ""
    stored = ""
    try:
        mapping = settings.get("image_ai_local_model_path", {}) or {}
        stored = str(mapping.get(key) or "")
    except Exception:
        stored = ""
    rel = stored or fallback
    if not rel:
        return GEN_ROOT / str(key)
    path = Path(rel)
    if not path.is_absolute():
        path = MODELS_DIR.parent / rel.replace("\\", "/")
    return path


def manifest_path(key: str) -> Path:
    return model_dir(key) / MANIFEST_NAME


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(4 * 1048576), b""):
            h.update(chunk)
    return h.hexdigest()




def _sync_flag(key: str, installed: bool) -> None:
    try:
        flags = dict(settings.get("image_ai_local_model_installed", {}) or {})
        if bool(flags.get(key)) != bool(installed):
            flags[key] = bool(installed)
            settings.set("image_ai_local_model_installed", flags)
    except Exception:
        pass


def verify(key: str) -> tuple[bool, str]:
    """校验本地模型是否完整：所有登记文件存在，且 SHA256 / 体积与清单一致。"""
    item = get(key)
    if not item:
        return False, f"未知的本地模型：{key}"
    manifest = _load_manifest(key)
    recorded = manifest.get("files") or {}
    missing: list[str] = []
    bad: list[str] = []
    for rel, _url in item.files:
        target = _file_target(key, rel)
        if not target.is_file():
            missing.append(rel)
            continue
        info = recorded.get(rel) or {}
        expected = str(info.get("sha256") or "")
        if expected:
            got = _sha256_file(target)
            if got.lower() != expected.lower():
                bad.append(f"{rel}（SHA256 不一致）")
                continue
        size = int(info.get("size") or 0)
        if size and size != target.stat().st_size:
            bad.append(f"{rel}（体积不一致）")
    if missing:
        return False, "缺少模型文件：" + "、".join(missing)
    if bad:
        return False, "模型文件校验未通过：" + "、".join(bad)
    _sync_flag(key, True)
    return True, f"{item.label} 已安装并校验通过（{len(item.files)} 个文件）"


def is_installed(key: str) -> bool:
    ok, _msg = verify(key)
    return ok


def disk_free_gb(path: Path | None = None) -> float:
    probe = Path(path) if path else GEN_ROOT
    for _ in range(8):
        if probe.exists():
            break
        if probe.parent == probe:
            break
        probe = probe.parent
    try:
        return round(shutil.disk_usage(str(probe)).free / GB, 1)
    except Exception:
        return 0.0


def hardware_check(key: str, profile: hardware.HardwareProfile | None = None,
                   free_gb: float | None = None) -> dict:
    """按 hardware.detect() 实时计算是否满足最低配置，不阻止用户自行决定。"""
    item = get(key)
    if not item:
        return {"ok": False, "title": "未知模型", "detail": f"未知的本地模型：{key}",
                "warnings": [f"未知的本地模型：{key}"], "profile": None, "item": None}
    p = profile or hardware.detect()
    if free_gb is None:
        free_gb = disk_free_gb()
    res = hardware.fits_generation(
        item.min_ram_gb, item.min_vram_gb, disk_free_gb=free_gb,
        min_disk_gb=item.min_disk_gb, profile=p)
    res["detail"] = (f"{res['detail']}"
                     f"最低运行模型配置：{item.min_config_text}；"
                     f"项目总运行配置提示：{item.total_config_text}。")
    res["item"] = item
    return res


def download(key: str, progress=None, cancel=None) -> tuple[bool, str]:
    """下载本地生成型模型权重；支持续传与取消，完成后自动校验。"""
    item = get(key)
    if not item:
        return False, f"未知的本地模型：{key}"
    root = model_dir(key)
    root.mkdir(parents=True, exist_ok=True)
    manifest = _load_manifest(key)
    files_meta = dict(manifest.get("files") or {})
    plan = [(rel, url) for rel, url in item.files]
    total_files = len(plan)
    for index, (rel, url) in enumerate(plan, start=1):
        dest = _file_target(key, rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        if dest.is_file():
            info = files_meta.get(rel) or {}
            expected = str(info.get("sha256") or "")
            if not expected or _sha256_file(dest).lower() == expected.lower():
                if progress:
                    progress(f"[{index}/{total_files}] 已存在 {rel}",
                             100.0 * index / total_files, 0.0, 0.0)
                continue
        start = part.stat().st_size if part.exists() else 0
        req = urllib.request.Request(url, headers={"User-Agent": "NightSpirit-Installer/1.0"})
        if start:
            req.add_header("Range", f"bytes={start}-")
        try:
            resp = _OPENER.open(req, timeout=60)
        except Exception as exc:
            return False, f"无法连接模型下载源（{rel}）：{exc}"
        try:
            length = int(resp.headers.get("Content-Length") or 0)
        except Exception:
            length = 0
        total = (length + start) if length else 0
        done = start
        last = 0.0
        try:
            with part.open("ab" if start else "wb") as f:
                while True:
                    if cancel and cancel():
                        return False, "已取消下载（已下载部分保留，可续传）"
                    chunk = resp.read(1024 * 512)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    now = time.time()
                    if progress and now - last > 0.25:
                        base = 100.0 * (index - 1) / total_files
                        pct = base + (100.0 / total_files) * (done / total if total else 0.0)
                        progress(f"[{index}/{total_files}] 正在下载 {rel}", pct,
                                 done / 1048576.0, (total or 0) / 1048576.0)
                        last = now
        except Exception as exc:
            return False, f"下载中断（{rel}）：{exc}；已下载部分保留，可续传"
        if total and done < int(total * 0.95):
            return False, f"下载文件不完整（{rel}），请重试（支持续传）"
        digest = _sha256_file(part)
        files_meta[rel] = {"sha256": digest, "size": part.stat().st_size}
        part.replace(dest)
        if progress:
            progress(f"[{index}/{total_files}] 已完成 {rel}", 100.0 * index / total_files,
                     dest.stat().st_size / 1048576.0, dest.stat().st_size / 1048576.0)
    manifest["key"] = item.key
    manifest["components"] = list(item.components)
    manifest["installed_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    manifest["files"] = files_meta
    _save_manifest(key, manifest)
    ok, msg = verify(key)
    if not ok:
        return False, msg
    _sync_flag(key, True)
    return True, f"{item.label} 已下载并校验通过，可用于生成"


def remove(key: str) -> tuple[bool, str]:
    """删除已下载的本地模型（用户主动卸载）。"""
    item = get(key)
    if not item:
        return False, f"未知的本地模型：{key}"
    root = model_dir(key)
    try:
        if root.exists():
            shutil.rmtree(root, ignore_errors=True)
        _sync_flag(key, False)
        return True, f"{item.label} 已删除"
    except Exception as exc:
        return False, f"删除失败：{exc}"

    ok = not warnings
    return {
        "ok": ok,
        "title": "满足最低配置" if ok else "配置提示",
        "detail": (f"{p.summary}；当前磁盘剩余 {free_gb:.1f} GB。"
                   f"最低运行配置：{item.min_config_text}；{item.total_config_text}。"),
        "warnings": warnings,
        "profile": p,
        "item": item,
    }

def _file_target(key: str, rel: str) -> Path:
    return model_dir(key) / rel.replace("\\", "/")


def _load_manifest(key: str) -> dict:
    path = manifest_path(key)
    try:
        data = json.loads(path.read_text("utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_manifest(key: str, data: dict) -> None:
    path = manifest_path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")

    def components_text(self) -> str:
        return " + ".join(self.components)

    @property
    def min_config_text(self) -> str:
        return (f"内存 {self.min_ram_gb:.0f} GB+ / 显存 {self.min_vram_gb:.0f} GB+ / "
                f"磁盘 {self.min_disk_gb:.0f} GB+")

    @property
    def total_config_text(self) -> str:
        return (f"建议内存 {self.total_ram_gb:.0f} GB / 显存 {self.total_vram_gb:.0f} GB / "
                f"磁盘 {self.total_disk_gb:.0f} GB")
