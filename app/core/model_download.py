"""本地生成型模型（FLUX / Wan）一键下载与校验（v6.0.0）。

v6.0.0 新增：作图 AI 的「本地部署类型」需要用户按需下载大模型。
本模块只做四件事，全部本地可验证：

1. 登记 3 个本地 YL 模型组合（FLUX.2 Klein 4B / FLUX.2 [dev] + Wan 2.2）；
2. 按 ``hardware.detect()`` 实时判断当前电脑是否满足最低配置；
3. 后台下载模型权重（支持断点续传、取消、进度回调），失败给中文原因；
4. 下载完成后检查 HTTP 声明长度并记录本地 SHA256 / 实际体积。

约定：
- 模型不随安装包内置，统一放在 ``Models/generation/<folder>/``；
- 安装清单 ``manifest.json`` 记录每个文件的本地 SHA256 与体积；这不等于发布方可信哈希，
  也不证明 ONNX/生成模型可加载或可推理；
- 校验失败或中断时保留 ``.part``，下次可续传，不会把半个文件当成功。
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import hardware, net_ssl
from .paths import MODELS_DIR
from .atomic import replace_with_retry
from .settings import settings
from .error_log import note_swallowed

GB = 1073741824
GEN_ROOT = MODELS_DIR / "generation"
MANIFEST_NAME = "manifest.json"

# 本地下载不走系统代理，避免代理拖慢或把大文件请求转发走；追加随包 Amazon Root CA 1
_OPENER = net_ssl.build_opener(urllib.request.ProxyHandler({}))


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
    return _safe_target(model_dir(key), MANIFEST_NAME)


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
    except Exception as exc:
        note_swallowed('app/core/model_download.py:175 _sync_flag', exc)


def verify(key: str, *, require_hash: bool = False) -> tuple[bool, str]:
    """校验本地模型是否完整：所有登记文件存在，且 SHA256 / 体积与清单一致。

    ``require_hash=True``（v6.3.1，供 ``model_service.verify`` 使用）时，
    清单里缺少 SHA256 记录也会判为未通过，避免“没记录就当通过”。
    """
    item = get(key)
    if not item:
        return False, f"未知的本地模型：{key}"
    manifest = _load_manifest(key)
    recorded = manifest.get("files") or {}
    missing: list[str] = []
    bad: list[str] = []
    for rel, _url in item.files:
        try:
            target = _file_target(key, rel)
        except ValueError:
            bad.append(f"{rel}（路径超出模型目录或经过符号链接）")
            continue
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
            # 严格模式：哈希匹配还不够，必须来自可信发布清单。
            # 下载后本地计算的哈希（download_observed）只能证明“和下载时一致”，
            # 不能证明“和发布方一致”，不得当作可信校验放行。
            if require_hash and str(info.get("hash_source") or "") != "trusted_catalog":
                bad.append(f"{rel}（只有下载后本地计算的哈希，缺少可信发布清单）")
                continue
        elif require_hash:
            bad.append(f"{rel}（缺少 SHA256 校验记录）")
            continue
        size = int(info.get("size") or 0)
        if size and size != target.stat().st_size:
            bad.append(f"{rel}（体积不一致）")
    if missing:
        return False, "缺少模型文件：" + "、".join(missing)
    if bad:
        return False, "模型文件校验未通过：" + "、".join(bad)
    _sync_flag(key, True)
    trust_note = ("可信发布哈希已核对" if all(
        (recorded.get(rel) or {}).get("hash_source") == "trusted_catalog"
        for rel, _url in item.files) else "仅与本地下载记录一致，未核对发布方可信哈希")
    return True, f"{item.label} 文件存在且与本地记录一致（{len(item.files)} 个文件；{trust_note}）"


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
    if root.is_symlink():
        return False, f"模型目录不能是符号链接：{root}"
    root.mkdir(parents=True, exist_ok=True)
    manifest = _load_manifest(key)
    files_meta = dict(manifest.get("files") or {})
    plan = [(rel, url) for rel, url in item.files]
    total_files = len(plan)
    for index, (rel, url) in enumerate(plan, start=1):
        try:
            dest = _file_target(key, rel)
        except ValueError as exc:
            return False, f"模型文件路径无效（{rel}）：{exc}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        if dest.is_file():
            info = files_meta.get(rel) or {}
            expected = str(info.get("sha256") or "")
            got = _sha256_file(dest)
            if not expected:
                # v6.3.1：清单缺少哈希记录时补算并写入，后续 verify 才能真正校验
                files_meta[rel] = {"sha256": got, "size": dest.stat().st_size}
                expected = got
            if got.lower() == expected.lower():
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
        # 续传请求被服务端忽略时，响应是完整的 200。不能把完整响应追加到
        # .part 尾部，否则会把重复数据登记为一个“完整”且自洽的模型文件。
        status = getattr(resp, "status", None)
        if status is None:
            try:
                status = resp.getcode()
            except (AttributeError, OSError):
                status = None
        if start and status != 206:
            start = 0
        try:
            length = int(resp.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            length = 0
        total = length if length else 0
        if start:
            # A 206 response is only resumable when its range starts exactly at
            # our partial-file length and declares the complete representation.
            content_range = str(resp.headers.get("Content-Range") or "")
            match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", content_range)
            if status != 206 or not match or int(match.group(1)) != start:
                resp.close()
                return False, f"下载源返回无效续传范围（{rel}）：{content_range or '缺少 Content-Range'}"
            range_end, remote_total = int(match.group(2)), int(match.group(3))
            if range_end < start or remote_total <= range_end or (length and length != range_end - start + 1):
                resp.close()
                return False, f"下载源续传长度不一致（{rel}）"
            total = remote_total
        elif length <= 0:
            resp.close()
            return False, f"下载源未提供有效 Content-Length，无法确认文件完整性（{rel}）"
        elif status != 200:
            resp.close()
            return False, f"下载源返回意外 HTTP 状态 {status}（{rel}）"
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
            resp.close()
            return False, f"下载中断（{rel}）：{exc}；已下载部分保留，可续传"
        finally:
            resp.close()
        if done != total:
            return False, (f"下载文件长度不完整（{rel}）：收到 {done} 字节，"
                           f"预期 {total} 字节；请重试（支持续传）")
        digest = _sha256_file(part)
        # This digest proves consistency with our local download record only;
        # it is not a publisher-authenticated checksum.
        files_meta[rel] = {"sha256": digest, "size": part.stat().st_size,
                           "hash_source": "download_observed"}
        part.replace(dest)
        if progress:
            progress(f"[{index}/{total_files}] 已完成 {rel}", 100.0 * index / total_files,
                     dest.stat().st_size / 1048576.0, dest.stat().st_size / 1048576.0)
    manifest["key"] = item.key
    manifest["components"] = list(item.components)
    manifest["installed_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    manifest["files"] = files_meta
    try:
        _save_manifest(key, manifest)
    except OSError as exc:
        return False, f"模型文件已下载，但安装清单写入失败：{exc}"
    ok, msg = verify(key)
    if not ok:
        return False, msg
    _sync_flag(key, True)
    return True, (f"{item.label} 权重已下载且长度与本地 SHA256 记录一致；"
                  "发布方可信哈希及本地推理后端尚未提供，当前不可用于本地生成")


def remove(key: str) -> tuple[bool, str]:
    """只删除目录清单登记的模型文件，不递归删除用户指定目录中的其他内容。

    模型目录支持用户配置到 Models/ 以外；因此卸载不能把整个目录当作
    应用私有目录。仅处理目录清单声明的文件、对应续传临时文件和本模型清单。
    """
    item = get(key)
    if not item:
        return False, f"未知的本地模型：{key}"
    root = model_dir(key)
    try:
        if root.is_symlink():
            return False, f"拒绝卸载符号链接模型目录：{root}"
        manifest = _load_manifest(key)
        declared_key = str(manifest.get("key") or "")
        if declared_key and declared_key != item.key:
            return False, f"拒绝卸载：模型清单属于 {declared_key}，不是 {item.key}"
        targets = [_file_target(key, rel) for rel, _url in item.files]
        manifest_target = _safe_target(root, MANIFEST_NAME)
        for target in (*targets,):
            for candidate in (target, target.with_name(target.name + ".part")):
                if candidate.is_symlink():
                    return False, f"拒绝卸载符号链接文件：{candidate}"
                if candidate.is_file():
                    candidate.unlink()
        if manifest_target.is_symlink():
            return False, f"拒绝卸载符号链接清单：{manifest_target}"
        if manifest_target.is_file():
            manifest_target.unlink()
        # 只刪空的模型专属子目录；遇到用户文件时保留目录及其内容。
        if root.is_dir():
            for directory in sorted((p for p in root.rglob("*") if p.is_dir()),
                                    key=lambda p: len(p.parts), reverse=True):
                if not directory.is_symlink():
                    try:
                        directory.rmdir()
                    except OSError:  # noqa: swallow - 非空或短暂占用目录必须保留
                        pass
            try:
                root.rmdir()
            except OSError:  # noqa: swallow - 用户仍有文件时保留模型目录
                pass
        _sync_flag(key, False)
        return True, f"{item.label} 模型文件已卸载；目录中其他文件（如有）已保留"
    except (OSError, ValueError) as exc:
        return False, f"删除失败：{exc}"


def _file_target(key: str, rel: str) -> Path:
    return _safe_target(model_dir(key), rel)


def _safe_target(root: Path, rel: str) -> Path:
    """解析目录内文件目标，拒绝绝对路径、穿越路径和经链接逃逸的目标。"""
    raw = str(rel).replace("\\", "/")
    # Reject Windows drive / UNC forms on every platform: Path("C:/x").is_absolute()
    # is False on POSIX, which would otherwise let a Windows absolute path through.
    is_windows_drive = len(raw) >= 2 and raw[0].isalpha() and raw[1] == ":"
    if is_windows_drive or raw.startswith("//"):
        raise ValueError("只允许模型目录内的相对路径")
    relative = Path(raw)
    if (not relative.parts or relative.is_absolute()
            or any(part in ("", ".", "..") for part in relative.parts)):
        raise ValueError("只允许模型目录内的相对路径")
    if root.is_symlink():
        raise ValueError("模型目录不能是符号链接")
    cursor = root
    for part in relative.parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise ValueError(f"模型路径不能经过符号链接：{cursor}")
    base = root.resolve()
    target = (base / relative).resolve(strict=False)
    if target != base and base not in target.parents:
        raise ValueError("目标路径超出模型目录")
    return target


def _load_manifest(key: str) -> dict:
    try:
        path = manifest_path(key)
        data = json.loads(path.read_text("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, json.JSONDecodeError):
        return {}


def _save_manifest(key: str, data: dict) -> None:
    path = manifest_path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    replace_with_retry(str(tmp), str(path))
