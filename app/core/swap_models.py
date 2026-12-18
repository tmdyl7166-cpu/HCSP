"""换脸模型族规格：决定裁剪模板、单块推理尺寸、归一化与来源输入形式。

规格来源（逐项对照 FaceFusion 3.3.0 / master 的 ``create_static_model_set``）：
- inswapper：template arcface_128，size 128，mean 0 / std 1，source = emap 投影后的 512 维；
- hyperswap：template arcface_128，size 256，mean 0.5 / std 0.5，source = L2 归一化的 ArcFace 512 维；
- alphaface：template arcface_128，size 256，mean 0 / std 1，source = 原始（未归一化）ArcFace 512 维；
- ghost / simswap / uniface 需要额外的 embedding 转换器或 256 源图，当前版本不接入，
  显式拒绝而不是“能加载但出废图”。

本模块只描述“怎么喂模型”，不做推理；推理仍在 ``app/core/swap.py``。
"""
from __future__ import annotations

from dataclasses import dataclass

# 支持的模板名（几何对齐用，见 swap._template_points）
TEMPLATE_ARCFACE_128 = "arcface_128"
TEMPLATE_FFHQ_512 = "ffhq_512"


@dataclass(frozen=True)
class SwapModelSpec:
    """一个换脸模型族的推理契约。"""

    key: str                     # 规范名，例如 hyperswap_1c_256
    display: str                 # 界面展示名
    family: str                  # inswapper | hyperswap | alphaface | ghost | simswap | uniface
    size: int                    # 单块推理边长（模型输入分辨率）
    template: str                # 对齐模板
    mean: tuple[float, float, float]
    std: tuple[float, float, float]
    source_kind: str             # emap | normed | raw | image
    default_boost: int           # 自动模式下离线像素增强边长（0=按 size）
    supported: bool = True
    reason: str = ""             # 不支持时的中文原因
    note: str = ""

    @property
    def tiles(self) -> int:
        """自动模式下每个脸要跑多少块（仅用于展示/预估耗时）。"""
        boost = self.default_boost or self.size
        n = max(1, boost // self.size)
        return n * n


def _spec(*args, **kwargs) -> SwapModelSpec:
    return SwapModelSpec(*args, **kwargs)


# 规范名 → 规格。键名与 FaceFusion 官方模型名一致，便于直接对照。
SWAP_MODELS: dict[str, SwapModelSpec] = {
    # 现有基线：128 单块。像素增强后仍是本工程最快的模型。
    "inswapper_128": _spec(
        "inswapper_128", "inswapper 128（现有基线）", "inswapper", 128,
        TEMPLATE_ARCFACE_128, (0.0, 0.0, 0.0), (1.0, 1.0, 1.0), "emap",
        default_boost=256, note="速度最快；128 原生分辨率，细节依赖像素增强与修复"),
    # 256 换脸模型：同样用 ArcFace 身份，但原生 256，边缘与五官细节明显更好。
    "hyperswap_1a_256": _spec(
        "hyperswap_1a_256", "HyperSwap 1A 256", "hyperswap", 256,
        TEMPLATE_ARCFACE_128, (0.5, 0.5, 0.5), (0.5, 0.5, 0.5), "normed",
        default_boost=512, note="原生 256，肤色一致性较好"),
    "hyperswap_1b_256": _spec(
        "hyperswap_1b_256", "HyperSwap 1B 256", "hyperswap", 256,
        TEMPLATE_ARCFACE_128, (0.5, 0.5, 0.5), (0.5, 0.5, 0.5), "normed",
        default_boost=512, note="原生 256，轮廓更贴合"),
    "hyperswap_1c_256": _spec(
        "hyperswap_1c_256", "HyperSwap 1C 256", "hyperswap", 256,
        TEMPLATE_ARCFACE_128, (0.5, 0.5, 0.5), (0.5, 0.5, 0.5), "normed",
        default_boost=512, note="原生 256，默认推荐的高画质档"),
    "alphaface_256": _spec(
        "alphaface_256", "AlphaFace 256", "alphaface", 256,
        TEMPLATE_ARCFACE_128, (0.0, 0.0, 0.0), (1.0, 1.0, 1.0), "raw",
        default_boost=512, note="原生 256，FaceFusion 较新的换脸模型"),
    # 暂不支持：需要额外转换器/源图，先显式拒绝，避免静默产出废图。
    "ghost_3_256": _spec(
        "ghost_3_256", "Ghost 3 256", "ghost", 256,
        TEMPLATE_ARCFACE_128, (0.5, 0.5, 0.5), (0.5, 0.5, 0.5), "converter",
        default_boost=512, supported=False,
        reason="需要 arcface_converter_ghost 转换器，当前版本尚未接入"),
    "simswap_256": _spec(
        "simswap_256", "SimSwap 256", "simswap", 256,
        TEMPLATE_ARCFACE_128, (0.485, 0.456, 0.406), (0.229, 0.224, 0.225), "converter",
        default_boost=512, supported=False,
        reason="需要 arcface_converter_simswap 转换器，当前版本尚未接入"),
    "uniface_256": _spec(
        "uniface_256", "UniFace 256", "uniface", 256,
        TEMPLATE_FFHQ_512, (0.5, 0.5, 0.5), (0.5, 0.5, 0.5), "image",
        default_boost=512, supported=False,
        reason="source 需要 256×256 源图而不是身份向量，当前版本尚未接入"),
}

DEFAULT_SPEC = SWAP_MODELS["inswapper_128"]


def get(key: str) -> SwapModelSpec | None:
    return SWAP_MODELS.get(str(key or "").strip())


def _match_by_name(name: str) -> SwapModelSpec | None:
    """按文件名推断规格；未知文件返回 None（由调用方决定拒绝而不是猜）。"""
    low = str(name or "").lower()
    if not low:
        return None
    for key, spec in SWAP_MODELS.items():
        if low == key + ".onnx" or low == key:
            return spec
    if "inswapper" in low:
        return SWAP_MODELS["inswapper_128"]
    for key, spec in SWAP_MODELS.items():
        stem = key.rsplit("_", 1)[0]
        if stem and stem in low:
            return spec
    return None


def spec_for(path_name: str, family_hint: str = "") -> SwapModelSpec | None:
    """解析当前应使用的换脸规格。

    解析顺序（越靠前越可信）：
    1. ``family`` 提示本身就是规范名（用户登记时写的 key）；
    2. 文件名与官方模型名匹配（``hyperswap_1c_256.onnx``）；
    3. 文件名匹配不到时，才按 ``family`` 取该族默认规格。
    两者都判断不出来时返回 None，让引擎明确报错，而不是用错模板跑出一张
    “看着换了但其实错位”的图。
    """
    hint = str(family_hint or "").strip().lower()
    if hint and hint in SWAP_MODELS:
        return SWAP_MODELS[hint]
    by_name = _match_by_name(path_name)
    if by_name is not None:
        return by_name
    if hint:
        for spec in SWAP_MODELS.values():
            if spec.family == hint:
                return spec
    return None


def supported_keys() -> list[str]:
    return [k for k, s in SWAP_MODELS.items() if s.supported]