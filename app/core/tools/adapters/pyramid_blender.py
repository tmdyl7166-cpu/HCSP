"""Laplacian 金字塔多尺度融合：替换 swap 里单尺度羽化贴合。

接口保持"基底图 + 贴回补丁 + 遮罩"三件套，可直接放在 ``_paste_back`` 之前；
尺寸或级别不匹配时抛 ValueError，由调用方回退到既有羽化实现。
"""
from __future__ import annotations

import cv2
import numpy as np


def available() -> bool:
    """能力判定：当前 OpenCV 构建是否具备金字塔运算（纯算法工具，无权重）。"""
    return bool(hasattr(cv2, "pyrDown") and hasattr(cv2, "pyrUp"))


def _gaussian(img: np.ndarray, levels: int) -> list[np.ndarray]:
    out = [img]
    for _ in range(levels - 1):
        out.append(cv2.pyrDown(out[-1]))
    return out


def _pyramid(img: np.ndarray, levels: int) -> list[np.ndarray]:
    gauss = _gaussian(img, levels)
    lap: list[np.ndarray] = []
    for i in range(levels - 1):
        up = cv2.pyrUp(gauss[i + 1], dstsize=(gauss[i].shape[1], gauss[i].shape[0]))
        lap.append(gauss[i] - up)
    lap.append(gauss[-1])
    return lap


def _reconstruct(pyr: list[np.ndarray]) -> np.ndarray:
    out = pyr[-1]
    for layer in reversed(pyr[:-1]):
        out = cv2.pyrUp(out, dstsize=(layer.shape[1], layer.shape[0])) + layer
    return out


def blend(base_bgr: np.ndarray, patch_bgr: np.ndarray, mask: np.ndarray,
          levels: int = 4) -> np.ndarray:
    """在 mask 区域用 patch 的多尺度细节替换 base，其余区域保持 base。"""
    if base_bgr.shape != patch_bgr.shape:
        raise ValueError(f"尺寸不一致：{base_bgr.shape} vs {patch_bgr.shape}")
    if mask.shape[:2] != base_bgr.shape[:2]:
        raise ValueError(f"遮罩尺寸不一致：{mask.shape} vs {base_bgr.shape}")
    h, w = base_bgr.shape[:2]
    lv = max(1, int(levels))
    # 逐层判断：任一边在该层的尺寸 <8 时不再继续下采样（两个条件都必须为假）
    while lv > 1 and ((h >> (lv - 1)) < 8 or (w >> (lv - 1)) < 8):
        lv -= 1
    lv = max(1, lv)
    m = cv2.GaussianBlur(mask.astype(np.float32) / 255.0, (0, 0), 3.0)
    m3 = np.repeat(m[:, :, None], 3, axis=2)
    py_b = _pyramid(base_bgr.astype(np.float32) / 255.0, lv)
    py_p = _pyramid(patch_bgr.astype(np.float32) / 255.0, lv)
    # 权重必须用高斯金字塔（未做差分），否则细节层权重恒为 0，遮罩形同虚设
    py_m = _gaussian(m3, lv)
    fused = [py_b[i] * (1.0 - py_m[i]) + py_p[i] * py_m[i] for i in range(lv)]
    out = np.clip(_reconstruct(fused), 0.0, 1.0)
    return (out * 255.0).astype(np.uint8)


def feather(mask: np.ndarray, radius: int = 5) -> np.ndarray:
    return cv2.GaussianBlur(mask, (0, 0), max(1, int(radius)))


def selftest() -> tuple[bool, str]:
    """三条判据：全 255 遮罩 ≈ patch；全 0 遮罩 ≈ base；半透明遮罩按比例过渡。

    第三条是“权重层是否真的生效”的判据：若权重金字塔退化为全 0/全 1，
    中间遮罩会出现 0/255 两端跳变，round(半遮罩) 的最大偏差会明显超标。
    """
    rng = np.random.default_rng(7)
    base = rng.integers(0, 255, (96, 96, 3), dtype=np.uint8)
    patch = rng.integers(0, 255, (96, 96, 3), dtype=np.uint8)
    half = np.full((96, 96), 128, np.uint8)
    try:
        full = blend(base, patch, np.full((96, 96), 255, np.uint8), levels=4)
        none = blend(base, patch, np.zeros((96, 96), np.uint8), levels=4)
        mixed = blend(base, patch, half, levels=4)
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"
    err_full = float(np.abs(full.astype(np.int16) - patch.astype(np.int16)).mean())
    err_none = float(np.abs(none.astype(np.int16) - base.astype(np.int16)).mean())
    if err_full > 6.0 or err_none > 6.0:
        return False, f"重建误差过大（patch {err_full:.2f} / base {err_none:.2f}）"
    # 半遮罩：多尺度融合结果应落在 base 与 patch 之间，且与两者都不同
    mean_mixed = mixed.astype(np.float32)
    mean_base = base.astype(np.float32)
    mean_patch = patch.astype(np.float32)
    d_base = float(np.abs(mean_mixed - mean_base).mean())
    d_patch = float(np.abs(mean_mixed - mean_patch).mean())
    inside = float(np.mean((mean_mixed >= np.minimum(mean_base, mean_patch) - 6) &
                           (mean_mixed <= np.maximum(mean_base, mean_patch) + 6)))
    if inside < 0.98 or d_base < 20.0 or d_patch < 20.0:
        return (False, f"半透明遮罩未按比例过渡（区间内 {inside:.1%}，"
                       f"距 base {d_base:.1f}、距 patch {d_patch:.1f}）")
    return True, (f"多尺度重建误差 patch {err_full:.2f} / base {err_none:.2f}；"
                  f"半透明遮罩区间内 {inside:.1%}")
