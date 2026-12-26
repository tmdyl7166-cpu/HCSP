"""随包人脸模型的校验与构建期下载。

运行时不联网：人脸检测 / 特征 / 换脸 / 修复模型全部随安装包内置，
界面只做“文件是否存在、体积与哈希是否正确”的校验，缺失时提示重新
运行安装程序修复。``download()`` 仅供 ``tools/fetch_models.py`` 在开发机
准备随包资源时使用，任何界面路径都不会调用它。
"""
from __future__ import annotations

import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from . import models, net_ssl
from .paths import MODELS_DIR
from .error_log import note_swallowed

Progress = Callable[[str, float, float, float], None]  # 名称, 百分比, 已完成MB, 总量MB

# 显式声明运行时策略，供自检脚本与文档引用：True 表示发布版会在运行时下载模型。
RUNTIME_DOWNLOADS = False

OPENCV_FACES = MODELS_DIR / "opencv_faces"
OPENCV_FILES = {
    "deploy.prototxt": (
        "https://raw.githubusercontent.com/opencv/opencv/4.x/samples/dnn/face_detector/deploy.prototxt",
        28104,
    ),
    "res10_300x300_ssd_iter_140000.caffemodel": (
        "https://github.com/opencv/opencv_3rdparty/raw/dnn_samples_face_detector_20170830/"
        "res10_300x300_ssd_iter_140000.caffemodel",
        10666211,
    ),
}


def download(url: str, dst: Path, expect: int, label: str,
             progress: Progress | None = None, cancel: Callable[[], bool] | None = None) -> bool:
    """构建期下载（仅 ``tools.fetch_models`` 使用）；支持断点续传。

    发布版不调用此函数：模型由安装器写入 ``Models/``，运行时不再联网。
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    part = dst.with_suffix(dst.suffix + ".part")
    if dst.is_symlink() or part.is_symlink():
        return False
    start = part.stat().st_size if part.exists() else 0
    if dst.exists() and dst.stat().st_size >= int(expect * 0.92):
        if progress:
            progress(label, 100.0, dst.stat().st_size / 1048576, expect / 1048576)
        return True

    req = urllib.request.Request(url, headers={"User-Agent": "NightSpirit-Installer/1.0"})
    if start:
        req.add_header("Range", f"bytes={start}-")
    try:
        resp = net_ssl.urlopen(req, timeout=60)
    except urllib.error.HTTPError as exc:
        if not (start and exc.code == 416):
            return False
        # A stale/oversized partial file may be beyond the server's current
        # object length. Retry once from byte zero instead of becoming stuck.
        try:
            resp = net_ssl.urlopen(
                urllib.request.Request(url, headers={"User-Agent": "NightSpirit-Installer/1.0"}),
                timeout=60)
            start = 0
        except Exception:
            return False
    except Exception:
        return False

    status = int(getattr(resp, "status", 200) or 200)
    if start and status != 206:
        # Some servers ignore Range and return a full 200 response. Do not
        # append that body to an existing partial model.
        start = 0

    total = expect
    try:
        length = int(resp.headers.get("Content-Length") or 0)
        if length:
            total = length + start
    except Exception as exc:
        note_swallowed('app/core/model_install.py:64 download', exc)

    done = start
    t0 = time.time()
    last_emit = 0.0
    try:
        with open(part, "ab" if start else "wb") as f:
            while True:
                if cancel and cancel():
                    return False
                chunk = resp.read(1024 * 512)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                now = time.time()
                if progress and (now - last_emit > 0.25 or done >= total):
                    progress(label, min(100.0, done * 100 / max(1, total)),
                             done / 1048576, total / 1048576)
                    last_emit = now
    except Exception:
        return False
    finally:
        close = getattr(resp, "close", None)
        if close is not None:
            try:
                close()
            except Exception as exc:
                note_swallowed('app/core/model_install.py:download.close', exc)

    if part.stat().st_size < int(expect * 0.92):
        return False
    part.replace(dst)
    return True


def _emit(progress: Progress | None, label: str, path: Path, expect: int) -> None:
    """把“已存在/已校验”报成 100%，让界面的进度窗能正常关闭。"""
    if progress is None:
        return
    try:
        size = path.stat().st_size if path.is_file() else 0
    except OSError:
        size = 0
    progress(label, 100.0, size / 1048576, expect / 1048576)


def verify_bundled_detection(progress: Progress | None = None) -> list[str]:
    """校验随包 OpenCV 人脸检测文件，返回缺失/不完整项的文件名。"""
    missing: list[str] = []
    for name, (_url, size) in OPENCV_FILES.items():
        path = OPENCV_FACES / name
        ok = path.is_file() and path.stat().st_size >= int(size * 0.92)
        _emit(progress, "人脸检测", path, size)
        if not ok:
            missing.append(name)
    return missing


def verify_bundled_swap(progress: Progress | None = None) -> list[str]:
    """校验换脸必需模型；运行时不下载，返回缺失/不完整项的中文名。"""
    missing: list[str] = []
    for item in models.MODEL_ITEMS:
        if item.key == "gfpgan":
            continue  # 修复模型单独校验，不影响换脸
        ok = models.is_installed(item)
        _emit(progress, item.name, item.path, item.expect)
        if not ok:
            missing.append(item.name)
    return missing


def verify_bundled_restore(progress: Progress | None = None) -> bool:
    """校验随包人脸修复模型；运行时不下载。"""
    item = models.item_by_key("gfpgan")
    if item is None:
        return False
    ok = models.is_installed(item)
    _emit(progress, item.name, item.path, item.expect)
    return ok


# 兼容旧调用名：语义已改为“只校验随包文件”，不再触发任何下载。
def install_detection(progress: Progress | None = None) -> bool:
    """兼容入口：只校验随包检测文件；构建期下载请直接调用 ``download``。"""
    return not verify_bundled_detection(progress)


def install_swap(progress: Progress | None = None,
                 cancel: Callable[[], bool] | None = None) -> list[str]:
    """兼容入口：只校验随包换脸模型，返回缺失项；不再下载。"""
    if cancel and cancel():
        return ["已取消"]
    return verify_bundled_swap(progress)


def install_restore(progress: Progress | None = None) -> bool:
    """兼容入口：只校验随包修复模型；不再下载。"""
    return verify_bundled_restore(progress)


EMAP_PATH = MODELS_DIR / "inswapper_emap.npy"


def register_local_model(path: str | Path, key: str = "inswapper", name: str = "",
                         family: str = "") -> dict:
    """导入本地 ONNX：算 SHA256 → 登记版本（不激活）→ 建立会话校验输入输出。

    返回 dict：
    - ok / message：中文结果；
    - version / family / spec：登记结果与识别到的模型族；
    - warning：能登记但当前引擎不支持的提示（例如 ghost/uniface）。

    ``key`` 取 ``inswapper``（换脸）或 ``gfpgan``（修复）；不激活由调用方决定，
    这样校验失败时不会把用户正在用的模型换掉。
    """
    from . import restore_models, swap_models
    from .model_manager import manager as mm

    p = Path(path)
    key = "gfpgan" if str(key).lower() in ("gfpgan", "restore", "restorer") else "inswapper"
    if not p.exists():
        return {"ok": False, "message": f"文件不存在：{p}"}
    if p.suffix.lower() != ".onnx":
        return {"ok": False, "message": f"只支持 .onnx 文件，当前是 {p.suffix or '（无扩展名）'}"}
    version = str(name).strip() or p.stem
    hint = str(family).strip().lower()
    mod = restore_models if key == "gfpgan" else swap_models
    spec = mod.spec_for(p.name, hint)
    warning = ""
    if spec is None:
        warning = ("无法从文件名判断模型族；请在 versions.json 里补 family 字段，"
                   "否则引擎会拒绝使用")
    elif not spec.supported:
        warning = spec.reason or "该模型类型暂不支持"

    digest = models.sha256_file(p)
    size = p.stat().st_size
    versions = mm.versions(key)
    prior = next((v for v in versions if str(v.get("version")) == version), None)
    existed = prior is not None
    # Never overwrite metadata for a prior version before validating a newly
    # imported file. Give changed bytes a content-addressed version name so a
    # failed session build cannot poison the previous entry.
    if prior is not None and str(prior.get("sha256") or "").lower() != digest.lower():
        version = f"{version}-{digest[:8]}"
        existed = any(str(v.get("version")) == version for v in versions)
    entry = mm.register_version(
        key, version, p, sha256=digest, size=size,
        family=(spec.family if spec else hint), notes=f"导入 {p.name}", set_current=False)
    try:
        mm.load_model(key, version, force=True)
    except Exception as exc:
        if not existed:
            mm.remove_version(key, version)
        return {"ok": False, "version": version, "family": entry.get("family", ""),
                "message": f"会话校验未通过，已撤销登记：{exc}", "warning": warning}
    return {"ok": True, "version": version, "family": entry.get("family", ""),
            "size_mb": round(size / 1048576, 1), "sha256": digest,
            "spec": (spec.display if spec else ""), "warning": warning,
            "message": (f"已导入 {p.name}（{size / 1048576:.1f} MB，"
                        f"family={entry.get('family') or '未识别'}）")}


def extract_emap(verbose: bool = False) -> bool:
    """导出 inswapper 内置的身份映射矩阵（最后一个 initializer，512×512）。

    没有它换脸的身份几乎无效，属必需产物；导出后保存为 npy，运行时无需 onnx 库。
    """
    inswapper = models.item_by_key("inswapper")
    if not inswapper or not models.is_installed(inswapper):
        return False
    if EMAP_PATH.exists() and EMAP_PATH.stat().st_size > 512 * 512 * 4 * 0.9:
        return True
    try:
        import onnx
        from onnx import numpy_helper
        import numpy as np
        model = onnx.load(str(inswapper.path), load_external_data=False)
        emap = numpy_helper.to_array(model.graph.initializer[-1]).astype("float32")
        if emap.shape != (512, 512):
            raise ValueError(f"映射矩阵尺寸异常：{emap.shape}")
        np.save(str(EMAP_PATH), emap)
        if verbose:
            print(f"  特征映射：已生成 {EMAP_PATH.name}")
        return True
    except Exception as exc:
        if verbose:
            print(f"  特征映射生成失败：{exc}")
        return False
