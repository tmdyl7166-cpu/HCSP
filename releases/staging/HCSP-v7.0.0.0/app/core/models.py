"""模型清单与安装状态：所有界面只读取这里的中文状态，不暴露路径细节给普通用户。"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from .paths import MODELS_DIR, RESOURCES_DIR
from .error_log import note_swallowed

LICENSE_MANIFEST_PATH = MODELS_DIR / "manifest.json"
# 随包内置的许可清单（只读资源）：安装目录没有 manifest.json 时回退到它，
# 避免“配置没内嵌”导致所有模型都被判成许可异常。
BUNDLED_LICENSE_DIR = RESOURCES_DIR / "licenses"


@dataclass(frozen=True)
class ModelItem:
    key: str
    name: str            # 中文名称
    desc: str            # 一句话用途
    path: Path
    expect: int          # 期望字节数（用于判断是否下载完整）
    required: bool       # 换脸必需
    url: str             # 官方下载地址（用户授权后由程序下载）
    version: str = "v1"  # 默认版本；实际当前版本以 Models/versions.json 为准
    opset: int = 0       # 默认 opset；清单中可覆盖


MODEL_ITEMS: tuple[ModelItem, ...] = (
    ModelItem(
        "yunet", "人脸定位", "在画面里找到人脸并标出眼睛、鼻尖、嘴角位置",
        MODELS_DIR / "face_detection_yunet_2023mar.onnx", 232589, True,
        "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/"
        "face_detection_yunet_2023mar.onnx",
    ),
    ModelItem(
        "arcface", "人脸特征", "提取来源人脸的身份特征，供换脸时使用",
        MODELS_DIR / "insightface" / "arcface_w600k_r50.onnx", 174388474, True,
        "https://github.com/facefusion/facefusion-assets/releases/download/models-3.0.0/"
        "arcface_w600k_r50.onnx",
    ),
    ModelItem(
        "inswapper", "换脸推理", "把来源人脸的特征写入目标人脸（核心模型）",
        MODELS_DIR / "inswapper_128.onnx", 555303150, True,
        "https://github.com/facefusion/facefusion-assets/releases/download/models-3.0.0/"
        "inswapper_128.onnx",
    ),
    ModelItem(
        "gfpgan", "人脸修复", "合成后提升五官清晰度与质感（可选，速度较慢）",
        MODELS_DIR / "gfpgan_1.4.onnx", 340299087, False,
        "https://github.com/facefusion/facefusion-assets/releases/download/models-3.0.0/"
        "gfpgan_1.4.onnx",
    ),
)


def item_by_key(key: str) -> ModelItem | None:
    return next((m for m in MODEL_ITEMS if m.key == key), None)


def _active_path(item: ModelItem) -> Path:
    """当前版本文件优先；清单不可用时回退到静态路径。"""
    try:
        from .model_manager import manager
        p = manager.active_path(item.key)
        if p and p.exists():
            return p
    except Exception as exc:
        note_swallowed('app/core/models.py:69 _active_path', exc)
    return item.path


# --------------------------------------------------------------------------
# 模型许可清单（Models/manifest.json + Models/licenses/*）
# --------------------------------------------------------------------------
def _license_manifest_source() -> tuple[dict, Path]:
    """（清单内容, 清单所在目录）。

    安装目录的 ``Models/manifest.json`` 优先（用户可自行替换/补充）；
    没有时回退到随包内置清单 ``app/resources/licenses/manifest.json``。
    """
    for path in (LICENSE_MANIFEST_PATH, BUNDLED_LICENSE_DIR / "manifest.json"):
        try:
            raw = json.loads(path.read_text("utf-8"))
        except Exception:
            continue
        if isinstance(raw, dict):
            return raw, path.parent
    return {}, MODELS_DIR


def license_manifest() -> dict:
    """读许可清单；缺失/损坏时返回空，让调用方明确显示“许可清单缺失”。"""
    return _license_manifest_source()[0]


def license_info(key: str) -> dict:
    """单个模型的许可信息；未登记返回空字典。"""
    models = license_manifest().get("models") or {}
    info = models.get(key)
    return dict(info) if isinstance(info, dict) else {}


def license_status(key: str, manifest: dict | None = None,
                   base_dir: Path | None = None) -> dict:
    """校验许可清单与许可文本副本，返回许可状态。

    状态：
    - ok：清单有登记、许可文本存在且 SHA256 一致；
    - restricted：清单有登记，但只记录条款来源与商用限制、没有随包许可全文
      （内置清单即属此类；这是“受限”，不是“文件损坏”）；
    - missing：清单里没有这个模型；
    - license_missing：清单登记了许可文本，但文件缺失；
    - license_changed：许可文本 SHA256 与清单不一致（可能被替换）。
    """
    if manifest is None:
        data, root = _license_manifest_source()
    else:
        data, root = manifest, Path(base_dir) if base_dir else MODELS_DIR
    models = data.get("models") if isinstance(data, dict) else {}
    info = (models or {}).get(key) if isinstance(models, dict) else None
    if not isinstance(info, dict):
        return {"status": "missing", "license": "", "commercial_allowed": False,
                "file": "", "detail": "许可清单里没有登记这个模型"}
    rel = str(info.get("license_file") or "")
    path = root / rel if rel else Path()
    exists = bool(rel) and path.exists()
    digest = ""
    if exists:
        try:
            digest = sha256_file(path)
        except Exception:
            exists = False
    expected = str(info.get("license_sha256") or "")
    result = {
        "status": "ok",
        "license": str(info.get("license") or ""),
        "commercial_allowed": bool(info.get("commercial_allowed")),
        "file": str(path) if exists else "",
        "license_url": str(info.get("license_url") or ""),
        "source_url": str(info.get("source_url") or ""),
        "detail": "许可清单与许可文本一致",
    }
    if not rel:
        result.update({
            "status": "restricted",
            "detail": str(info.get("detail") or "已登记许可来源；许可全文以官方页面为准，程序不代为授权"),
        })
        return result
    if not exists:
        result.update({"status": "license_missing",
                       "detail": f"许可文本缺失：{rel}"})
        return result
    if expected and digest.lower() != expected.lower():
        result.update({"status": "license_changed",
                       "detail": f"许可文本哈希不一致（清单 {expected[:12]}…，"
                                 f"当前 {digest[:12]}…）"})
        return result
    return result


def commercial_allowed(key: str) -> bool:
    return bool(license_info(key).get("commercial_allowed", False))


def model_block_reason(key: str) -> str:
    """这个模型当前是否被禁止使用；返回中文原因，空串表示可用。

    策略（P2-10）：只按许可清单的**显式**声明阻断，不做“非商用即禁用”的推断：

    * 清单里写了 ``"blocked": true``（可配 ``block_reason``）→ 禁用；
    * 许可文本与清单哈希不一致（``license_changed``）→ 视为被替换，禁用；
    * 清单登记了许可文本但文件缺失（``license_missing``）→ 禁用。

    未登记、``commercial_allowed: false``、``restricted``（只登记条款来源）都不阻断，
    只在界面提示“非商业”，避免把正常安装误判成不可用。
    """
    info = license_info(key)
    if not info:
        return ""
    if info.get("blocked"):
        return str(info.get("block_reason")
                   or f"{info.get('name') or key} 在许可清单中被标记为禁止使用")
    status = license_status(key)
    if status["status"] == "license_changed":
        return status["detail"] + "；请恢复原许可文本或更新清单后重试"
    if status["status"] == "license_missing":
        return status["detail"] + "；请重新安装补齐许可文件"
    return ""


def license_notice() -> str:
    """给设置页/报告用的许可提示。"""
    return ("inswapper、ArcFace 仅限非商业研究使用；"
            "如需商用，请先取得对应模型授权。")


def license_summary() -> list[dict]:
    """许可清单摘要，供设置页与报告使用。"""
    out = []
    for item in MODEL_ITEMS:
        info = license_info(item.key)
        status = license_status(item.key)
        out.append({
            "key": item.key, "name": item.name,
            "license": info.get("license") or "未登记",
            "commercial_allowed": bool(info.get("commercial_allowed")),
            "license_file": info.get("license_file") or "",
            "license_url": info.get("license_url") or "",
            "status": status["status"], "detail": status["detail"],
            "blocked": bool(model_block_reason(item.key)),
        })
    return out


def _with_license(row: dict) -> dict:
    key = str(row.get("key") or "")
    info = license_info(key)
    status = license_status(key)
    reason = model_block_reason(key)
    row = dict(row)
    row.update({
        "license": info.get("license") or "未登记",
        "commercial_allowed": bool(info.get("commercial_allowed")),
        "license_file": info.get("license_file") or "",
        "license_url": info.get("license_url") or "",
        "license_status": status["status"],
        "license_detail": status["detail"],
        "blocked": bool(reason),
        "block_reason": reason,
    })
    return row


def _expected_size(item: ModelItem) -> int:
    """安装状态的参考字节数。

    优先用 ``Models/versions.json`` 当前版本登记的 ``size``：自定义模型/更小体积的
    变体（例如 fp16 或 256 模型）必须靠它才能被判成“已安装”，否则会被静态期望值
    的 92% 门槛挡住，引擎会误报“换脸模型未安装”。
    """
    try:
        from .model_manager import manager
        entry = manager.entry(item.key)
        size = int(entry.get("size") or 0)
        if size > 0:
            return size
    except Exception as exc:
        note_swallowed('app/core/models.py:249 _expected_size', exc)
    return int(item.expect)


def is_installed(item: ModelItem) -> bool:
    try:
        path = _active_path(item)
        if not path.exists():
            return False
        return path.stat().st_size >= int(_expected_size(item) * 0.92)
    except OSError:
        return False


def size_mb(item: ModelItem) -> float:
    try:
        return round(_active_path(item).stat().st_size / 1048576, 1)
    except OSError:
        return 0.0


def inventory() -> list[dict]:
    """给界面用的清单：优先读版本清单，回退到静态目录状态。"""
    try:
        from .model_manager import manager
        rows = manager.inventory()
        if len(rows) == len(MODEL_ITEMS):
            return [_with_license(row) for row in rows]
    except Exception as exc:
        note_swallowed('app/core/models.py:278 inventory', exc)
    out = []
    for m in MODEL_ITEMS:
        out.append(_with_license({
            "key": m.key, "name": m.name, "desc": m.desc,
            "ready": is_installed(m), "size_mb": size_mb(m),
            "required": m.required, "version": m.version,
            "sha256": "", "sha256_short": "", "opset": m.opset,
            "hot_swap": False, "versions": []}))
    return out


def swap_stack_ready() -> bool:
    return all(is_installed(m) for m in MODEL_ITEMS if m.required)


def missing_required() -> list[ModelItem]:
    return [m for m in MODEL_ITEMS if m.required and not is_installed(m)]


def total_missing_mb() -> float:
    return round(sum(m.expect for m in missing_required()) / 1048576, 0)


CHECKSUM_PATH = MODELS_DIR / "checksums.json"


def sha256_file(path: Path, chunk: int = 4 * 1048576) -> str:
    """分块算 SHA256，避免把 500MB 模型整个读进内存。"""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            buf = f.read(chunk)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def _load_checksums() -> dict[str, str]:
    try:
        data = json.loads(CHECKSUM_PATH.read_text("utf-8"))
        return {str(k): str(v) for k, v in data.items()}
    except Exception:
        return {}


def _version_hashes() -> dict[str, str]:
    """读 ``Models/versions.json`` 当前版本的 SHA256（构建期回填的基准）。

    读不到或字段为空时返回空字典，由 ``verify_models`` 回退到旧的 TOFU。
    """
    try:
        data = json.loads((MODELS_DIR / "versions.json").read_text("utf-8"))
    except Exception:
        return {}
    out: dict[str, str] = {}
    for key, block in (data.get("models") or {}).items():
        versions = block.get("versions") or []
        current = block.get("current")
        entry = next((v for v in versions if str(v.get("version")) == str(current)),
                     versions[0] if versions else None)
        if isinstance(entry, dict):
            digest = str(entry.get("sha256") or "").strip()
            if digest:
                out[str(key)] = digest
    return out


def verify_models(record_first: bool = True) -> list[dict]:
    """校验已安装模型的 SHA256 与许可状态。

    第一次运行时把当前哈希记进 checksums.json（之后被替换/损坏就能发现）；
    返回每个模型的中文状态，供设置页“校验模型文件”使用。
    许可状态来自 Models/manifest.json（缺失时用随包内置清单）：
    许可文本缺失/哈希不一致会标为异常，只登记条款来源的非商业模型标为
    restricted（受限，但不算文件损坏）。
    """
    manifest = _load_checksums()
    version_hashes = _version_hashes()
    results = []
    changed = False
    lic_manifest, lic_base = _license_manifest_source()
    for m in MODEL_ITEMS:
        path = _active_path(m)
        lic = license_status(m.key, lic_manifest, lic_base)
        if not path.exists():
            results.append({"key": m.key, "name": m.name, "status": "missing",
                            "detail": "文件不存在", "sha_status": "missing",
                            "license_status": lic["status"],
                            "license_detail": lic["detail"],
                            "license": lic["license"],
                            "commercial_allowed": lic["commercial_allowed"]})
            continue
        try:
            digest = sha256_file(path)
        except Exception as exc:
            results.append({"key": m.key, "name": m.name, "status": "error",
                            "detail": f"读取失败：{exc}", "sha_status": "error",
                            "license_status": lic["status"],
                            "license_detail": lic["detail"],
                            "license": lic["license"],
                            "commercial_allowed": lic["commercial_allowed"]})
            continue
        expected = version_hashes.get(m.key, "")
        old = manifest.get(m.key, "")
        if expected:
            if expected.lower() == digest.lower():
                sha_status, sha_detail = "ok", "与 versions.json 清单哈希一致"
            else:
                sha_status, sha_detail = (
                    "changed",
                    f"与 versions.json 不一致（清单 {expected[:12]}…，当前 {digest[:12]}…）")
        elif not old:
            if record_first:
                manifest[m.key] = digest
                changed = True
                sha_status, sha_detail = "recorded", "首次记录哈希，后续会用它发现替换/损坏"
            else:
                sha_status, sha_detail = "unknown", "还没有基准哈希"
        elif old == digest:
            sha_status, sha_detail = "ok", "哈希一致"
        else:
            sha_status, sha_detail = "changed", f"哈希不一致：记录 {old[:12]}…，当前 {digest[:12]}…"
        if lic["status"] in ("missing", "license_missing", "license_changed"):
            status = "license_error"
            detail = f"{sha_detail}；{lic['detail']}"
        elif sha_status in ("changed", "error"):
            status = "changed" if sha_status == "changed" else "error"
            detail = sha_detail
        else:
            status = "recorded" if sha_status == "recorded" else "ok"
            detail = sha_detail + ("；" + lic["detail"] if lic["status"] == "restricted" else "")
        results.append({"key": m.key, "name": m.name, "status": status,
                        "detail": detail, "sha_status": sha_status,
                        "license_status": lic["status"],
                        "license_detail": lic["detail"],
                        "license": lic["license"],
                        "commercial_allowed": lic["commercial_allowed"]})
    if changed:
        try:
            MODELS_DIR.mkdir(parents=True, exist_ok=True)
            tmp = CHECKSUM_PATH.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), "utf-8")
            tmp.replace(CHECKSUM_PATH)
        except Exception as exc:
            note_swallowed('app/core/models.py:424 verify_models', exc)
    return results

