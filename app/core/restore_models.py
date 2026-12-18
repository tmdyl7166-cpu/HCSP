"""人脸修复（增强）模型族规格。

规格来源：FaceFusion 3.3.0 ``modules/face_enhancer.py``（create_static_model_set）。
三类模型的推理契约完全相同，只有权重文件和是否带 ``weight`` 输入不同：

- 对齐模板：``ffhq_512``；
- 预处理：RGB / 255 → (x - 0.5) / 0.5（即 mean 0.5 / std 0.5）；
- 后处理：clip(-1, 1) → (x + 1) / 2 → ×255；
- CodeFormer 额外输入 ``weight``（float64，形状 (1,)，0=更强修复、1=更保真）。

因此换修复模型只需要换 ONNX 文件 + 登记版本，不需要改算法。
"""
from __future__ import annotations

from dataclasses import dataclass

TEMPLATE_FFHQ_512 = "ffhq_512"


@dataclass(frozen=True)
class RestoreModelSpec:
    key: str
    display: str
    family: str                 # gfpgan | codeformer | gpen | restoreformer
    size: int                   # 单次推理边长
    template: str
    mean: tuple[float, float, float] = (0.5, 0.5, 0.5)
    std: tuple[float, float, float] = (0.5, 0.5, 0.5)
    needs_weight: bool = False  # CodeFormer 的保真度输入
    supported: bool = True
    reason: str = ""
    note: str = ""


RESTORE_MODELS: dict[str, RestoreModelSpec] = {
    "gfpgan_1.4": RestoreModelSpec(
        "gfpgan_1.4", "GFPGAN 1.4（现有基线）", "gfpgan", 512, TEMPLATE_FFHQ_512,
        note="速度适中，锐化明显；原有默认模型"),
    "gfpgan_1.3": RestoreModelSpec(
        "gfpgan_1.3", "GFPGAN 1.3", "gfpgan", 512, TEMPLATE_FFHQ_512,
        note="比 1.4 略保守"),
    "gfpgan_1.2": RestoreModelSpec(
        "gfpgan_1.2", "GFPGAN 1.2", "gfpgan", 512, TEMPLATE_FFHQ_512,
        note="老版本，细节不如 1.4"),
    "codeformer": RestoreModelSpec(
        "codeformer", "CodeFormer", "codeformer", 512, TEMPLATE_FFHQ_512,
        needs_weight=True,
        note="五官结构与纹理更强；保真度 weight 可调（0 更激进、1 更贴近原脸）"),
    "gpen_bfr_512": RestoreModelSpec(
        "gpen_bfr_512", "GPEN-BFR 512", "gpen", 512, TEMPLATE_FFHQ_512,
        note="GPEN BFR 512；皮肤质感偏自然，偶有过度平滑"),
    "gpen_bfr_256": RestoreModelSpec(
        "gpen_bfr_256", "GPEN-BFR 256", "gpen", 256, TEMPLATE_FFHQ_512,
        note="更快的轻量档"),
    "gpen_bfr_1024": RestoreModelSpec(
        "gpen_bfr_1024", "GPEN-BFR 1024", "gpen", 1024, TEMPLATE_FFHQ_512,
        note="原生 1024；CPU 上极慢，仅高配机器考虑"),
    "restoreformer_plus_plus": RestoreModelSpec(
        "restoreformer_plus_plus", "RestoreFormer++", "restoreformer", 512,
        TEMPLATE_FFHQ_512, note="另一路修复模型，风格偏柔和"),
}

DEFAULT_SPEC = RESTORE_MODELS["gfpgan_1.4"]


def get(key: str) -> RestoreModelSpec | None:
    return RESTORE_MODELS.get(str(key or "").strip())


def _match_by_name(name: str) -> RestoreModelSpec | None:
    low = str(name or "").lower()
    if not low:
        return None
    for key, spec in RESTORE_MODELS.items():
        if low in (key + ".onnx", key):
            return spec
    if "codeformer" in low:
        return RESTORE_MODELS["codeformer"]
    if "gpen" in low:
        if "1024" in low:
            return RESTORE_MODELS["gpen_bfr_1024"]
        if "256" in low:
            return RESTORE_MODELS["gpen_bfr_256"]
        return RESTORE_MODELS["gpen_bfr_512"]
    if "restoreformer" in low:
        return RESTORE_MODELS["restoreformer_plus_plus"]
    if "gfpgan" in low:
        return RESTORE_MODELS["gfpgan_1.4"]
    return None


def spec_for(path_name: str, family_hint: str = "") -> RestoreModelSpec | None:
    """解析当前应使用的修复规格；判断不出来时返回 None（引擎会明确报错）。"""
    hint = str(family_hint or "").strip().lower()
    if hint and hint in RESTORE_MODELS:
        return RESTORE_MODELS[hint]
    by_name = _match_by_name(path_name)
    if by_name is not None:
        return by_name
    if hint:
        for spec in RESTORE_MODELS.values():
            if spec.family == hint:
                return spec
    return None


def supported_keys() -> list[str]:
    return [k for k, s in RESTORE_MODELS.items() if s.supported]