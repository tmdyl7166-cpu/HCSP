"""工具探活：只有"真的能推理"才算 READY。

每个探针都是可复现的合成输入测试：建 Session → 断言输入输出名/形状 → 跑一次真实推理 →
校验输出语义。任何异常都转成中文原因，不允许把异常吞成"成功"。
"""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np

from ..model_manager import build_session_options, runtime_from_settings
from . import tool_paths
from .tool_manifest import ToolSpec
from .tool_registry import registry

_PROBES: dict[str, str] = {
    "onnx_bisenet_19cls": "BiSeNet 19 类解析",
    "sidecar_landmarker": "MediaPipe Worker 478 点",
    "onnx_codeformer_weight": "CodeFormer weight 输入",
    "onnx_modnet_alpha": "MODNet alpha matte",
    "onnx_realesrgan_scale": "Real-ESRGAN 4 倍放大",
    "opencv_pyramid": "Laplacian 金字塔融合",
    "opencv_dis_flow": "DIS 光流",
    "onnx_3ddfa_params": "3DDFA 62 维参数",
    "bytetrack_association": "ByteTrack 关联",
    "onnx_nafnet_denoise": "NAFNet 去噪",
}


def _session(path: Path):
    import onnxruntime as ort
    so = build_session_options(runtime_from_settings())
    return ort.InferenceSession(str(path), so, providers=["CPUExecutionProvider"])


def _io_info(sess) -> tuple[list[tuple[str, list[int]]], list[tuple[str, list[int]]]]:
    ins = [(i.name, list(i.shape)) for i in sess.get_inputs()]
    outs = [(o.name, list(o.shape)) for o in sess.get_outputs()]
    return ins, outs


def _dyn(shape: list[int], dim: int) -> bool:
    return len(shape) > dim and isinstance(shape[dim], str)


def _synthetic_face(size: int) -> np.ndarray:
    """合成"头发+皮肤+眼+眉+嘴"的示意图，用于解析/关键点探活的确定性输入。"""
    import cv2
    img = np.full((size, size, 3), 30, np.uint8)
    c = size // 2
    cv2.ellipse(img, (c, c), (int(size * 0.26), int(size * 0.34)), 0, 0, 360,
                (120, 140, 175), -1)
    cv2.ellipse(img, (c, int(size * 0.22)), (int(size * 0.30), int(size * 0.20)),
                0, 180, 360, (60, 50, 40), -1)
    for dx in (-int(size * 0.11), int(size * 0.11)):
        cv2.ellipse(img, (c + dx, int(c * 0.95)),
                    (int(size * 0.07), int(size * 0.035)), 0, 0, 360, (245, 245, 245), -1)
        cv2.circle(img, (c + dx, int(c * 0.95)), int(size * 0.022), (30, 30, 30), -1)
        cv2.ellipse(img, (c + dx, int(c * 0.78)),
                    (int(size * 0.08), int(size * 0.012)), 0, 0, 360, (40, 35, 30), -1)
    cv2.ellipse(img, (c, int(c * 1.25)), (int(size * 0.08), int(size * 0.025)),
                0, 0, 360, (70, 60, 120), -1)
    return np.transpose(img.astype(np.float32) / 255.0, (2, 0, 1))[None, ...]


def probe_onnx_bisenet(spec: ToolSpec) -> tuple[bool, str]:
    path = tool_paths.primary_model(spec)
    if path is None or not path.is_file():
        return False, f"模型文件缺失：{path}"
    try:
        sess = _session(path)
        ins, outs = _io_info(sess)
        if len(ins) != 1:
            return False, f"输入数量异常（{len(ins)}）"
        shape = ins[0][1]
        size = shape[2] if len(shape) > 2 and isinstance(shape[2], int) and shape[2] > 0 else 512
        x = _synthetic_face(size)
        outputs = sess.run(None, {ins[0][0]: x})
        # 该权重导出 3 路输出：主输出（19 类）+ 辅助/aux；取 19 类那一路
        for y in outputs:
            y = np.asarray(y)
            if y.ndim == 4 and y.shape[1] == 19:
                logits = y[0]
                break
            if y.ndim == 4 and y.shape[-1] == 19:
                logits = np.transpose(y[0], (2, 0, 1))
                break
        else:
            return False, (f"未找到 19 类输出（共 {len(outputs)} 路："
                           + "、".join(str(tuple(np.shape(o))) for o in outputs) + "）")
        labels = np.argmax(logits, axis=0)
        uniq = int(len(np.unique(labels)))
        if uniq < 5:
            return False, f"合成人脸只激活 {uniq} 类，疑似权重/通道顺序不符"
        return True, f"19 类输出正常（{len(outputs)} 路输出），合成人脸激活 {uniq} 类"
    except Exception as exc:
        return False, f"初始化或推理失败：{type(exc).__name__}: {exc}"


def probe_onnx_codeformer(spec: ToolSpec) -> tuple[bool, str]:
    path = tool_paths.primary_model(spec)
    if path is None or not path.is_file():
        return False, f"模型文件缺失：{path}"
    try:
        sess = _session(path)
        ins, _outs = _io_info(sess)
        names = [n for n, _s in ins]
        weight_name = "weight" if "weight" in names else ""
        image_name = next((n for n in names if n != weight_name), "")
        if not image_name:
            return False, f"未找到图像输入（实际输入 {names}）"
        if not weight_name:
            return False, "缺少 weight 输入，无法按保真度调节（与现有修复引擎契约不符）"
        x = np.random.default_rng(0).normal(0, 0.5, (1, 3, 512, 512)).astype(np.float32)
        # weight 的 dtype 由模型自己声明：CodeFormer ONNX 是 double，喂 float 会 INVALID_ARGUMENT
        weight_in = next((i for i in sess.get_inputs() if str(i.name) == weight_name), None)
        w_dtype = np.float64 if weight_in is not None and "double" in str(weight_in.type) else np.float32
        y0 = np.asarray(sess.run(None, {image_name: x, weight_name: np.array([0.0], w_dtype)})[0])
        y1 = np.asarray(sess.run(None, {image_name: x, weight_name: np.array([1.0], w_dtype)})[0])
        if y0.shape != y1.shape:
            return False, f"两档输出形状不一致：{y0.shape} / {y1.shape}"
        delta = float(np.mean(np.abs(y0 - y1)))
        if delta <= 1e-4:
            return False, f"weight 两档输出几乎相同（Δ={delta:.6f}），参数未生效"
        return True, f"weight 生效（两档平均差异 {delta:.4f}）"
    except Exception as exc:
        return False, f"初始化或推理失败：{type(exc).__name__}: {exc}"


_PROBE_PORTRAIT_CANDIDATES = (
    Path(__file__).resolve().parents[3] / "assets" / "testset" / "portrait_probe.jpg",
    Path(__file__).resolve().parents[3] / "assets" / "demo" / "target_group.jpg",
)


def _probe_portrait() -> tuple[np.ndarray | None, str]:
    """读取真实人像探活图；缺失返回 (None, "")，调用方退回结构校验并明确标注。"""
    import cv2
    for path in _PROBE_PORTRAIT_CANDIDATES:
        try:
            if not path.is_file():
                continue
            image = cv2.imread(str(path))
        except Exception:
            image = None
        if image is not None and getattr(image, "size", 0) > 0:
            if image.shape[0] > 900:      # 大合影只取左侧单人，避免整图缩小后发丝丢失
                image = image[90:880, 130:430]
            return image, str(path)
    return None, ""


def _modnet_blob(image_bgr: np.ndarray, height: int | None, width: int | None) -> tuple[np.ndarray, int, int]:
    """与适配器一致的预处理：BGR→RGB、缩放、[0,1]→[-1,1]、NCHW。

    该导出是动态 H/W：动态轴时保持长宽比缩到长边 1024 并 32 对齐，避免把 3:8 的
    竖幅人像硬压成 512×512 导致发丝被横向拉伸糊掉。
    """
    import cv2
    h, w = image_bgr.shape[:2]
    if not height or not width:
        scale = min(1.0, 1024 / max(h, w))
        height = max(160, int(round(h * scale)))
        width = max(160, int(round(w * scale)))
        height = int(np.ceil(height / 32) * 32)
        width = int(np.ceil(width / 32) * 32)
    rgb = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB)
    resized = cv2.resize(rgb, (width, height), interpolation=cv2.INTER_AREA)
    x = resized.astype(np.float32) / 255.0
    x = (x - 0.5) / 0.5
    return (np.ascontiguousarray(np.transpose(x, (2, 0, 1))[None, ...], dtype=np.float32),
            height, width)


def probe_onnx_modnet(spec: ToolSpec) -> tuple[bool, str]:
    """MODNet 探活：真实人像 → alpha；无探活图时仅结构校验并明确标注。

    仅校验形状/值域不算通过：真实探活还要求 alpha 非退化（不是全 1/全 0），
    前景/背景两侧都真实存在，并记录软边像素比例（该转换版输出偏硬边，如实标注）。
    """
    path = tool_paths.primary_model(spec)
    if path is None or not path.is_file():
        return False, f"模型文件缺失：{path}"
    try:
        sess = _session(path)
        ins, _outs = _io_info(sess)
        if len(ins) != 1:
            return False, f"输入数量异常（{len(ins)}）"
        name, shape = ins[0]
        height = shape[2] if len(shape) > 2 and isinstance(shape[2], int) and shape[2] > 0 else None
        width = shape[3] if len(shape) > 3 and isinstance(shape[3], int) and shape[3] > 0 else None
        image, src = _probe_portrait()
        semantic = image is not None
        if semantic:
            x, height, width = _modnet_blob(image, height, width)
        else:
            height, width = height or 512, width or 512
            x = np.zeros((1, 3, height, width), np.float32)
        y = np.asarray(sess.run(None, {name: x})[0], dtype=np.float32).squeeze()
        if y.ndim != 2:
            return False, f"alpha 输出维度异常：{np.shape(y)}"
        if not np.isfinite(y).all():
            return False, "alpha 含 NaN/Inf"
        raw_min, raw_max = float(y.min()), float(y.max())
        if raw_min < -1.0 or raw_max > 2.0:
            return False, f"alpha 值域异常（{raw_min:.2f}~{raw_max:.2f}），既不是 0~1 也不是 logits"
        alpha = np.clip(y, 0.0, 1.0)
        mean = float(alpha.mean())
        std = float(alpha.std())
        mid = float(((alpha > 0.1) & (alpha < 0.9)).mean())
        fg = float((alpha > 0.9).mean())
        bg = float((alpha < 0.1).mean())
        if not semantic:
            return True, (f"alpha 输出正常（结构校验，无真实探活图；{height}×{width}，"
                          f"值域 {raw_min:.2f}~{raw_max:.2f}）")
        if std < 0.02:
            return False, f"alpha 近似常数（std={std:.4f}），模型未真正分割前景"
        if mean > 0.93:
            return False, f"alpha 几乎全为前景（均值 {mean:.3f}），背景未被分离"
        if mean < 0.03:
            return False, f"alpha 几乎全为背景（均值 {mean:.3f}），前景未被提取"
        if fg < 0.05 or bg < 0.02:
            return False, f"前景/背景两侧不成立（前景 {fg:.1%} / 背景 {bg:.1%}）"
        if mid < 0.002:
            return False, (f"中间透明度像素仅 {mid:.2%}（{fg:.0%} 全前景 / {bg:.0%} 全背景），"
                           "输出完全二值化，无有效软边")
        soft_note = f"软边 {mid:.1%}" if mid >= 0.02 else f"软边偏硬 {mid:.1%}（该转换版接近二值）"
        return True, (f"真实人像探活通过（{Path(src).name} → {height}×{width}，"
                      f"前景 {fg:.0%} / 背景 {bg:.0%} · {soft_note} · std {std:.2f}）")
    except Exception as exc:
        return False, f"初始化或推理失败：{type(exc).__name__}: {exc}"


def _sr_blob(image_bgr: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """超分/降噪探针共用：裁到短边 96 并做 32 对齐，返回 (NCHW[0,1], 对应 BGR u8)。"""
    import cv2
    h, w = image_bgr.shape[:2]
    side = min(h, w)
    if side > 192:
        y0 = max(0, (h - side) // 2)
        x0 = max(0, (w - side) // 2)
        image_bgr = image_bgr[y0:y0 + side, x0:x0 + side]
        h, w = image_bgr.shape[:2]
    scale = min(1.0, 128 / max(h, w))
    nh = max(32, int(round(h * scale / 32) * 32))
    nw = max(32, int(round(w * scale / 32) * 32))
    small = cv2.resize(image_bgr, (nw, nh), interpolation=cv2.INTER_AREA)
    rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    x = np.ascontiguousarray(np.transpose(rgb, (2, 0, 1))[None, ...], dtype=np.float32)
    return x, small


def _highpass_std(image_bgr: np.ndarray) -> float:
    import cv2
    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    blur = cv2.GaussianBlur(gray, (0, 0), 1.2)
    return float((gray - blur).std())


def _lapvar(image_bgr: np.ndarray) -> float:
    import cv2
    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_32F, ksize=3).var())


def probe_onnx_realesrgan(spec: ToolSpec) -> tuple[bool, str]:
    """Real-ESRGAN 探活：真实人像小块 → 4× 输出，并要求非退化且有真实细节增益。

    全零输入只能验证形状；真实探活额外要求：放大后既不是纯色/纯噪声，
    相对 Lanczos 插值的高频细节确有提升（否则等于拿插值冒充超分）。
    """
    path = tool_paths.primary_model(spec)
    if path is None or not path.is_file():
        return False, f"模型文件缺失：{path}"
    try:
        import cv2

        sess = _session(path)
        ins, _outs = _io_info(sess)
        if len(ins) != 1:
            return False, f"输入数量异常（{len(ins)}）"
        image, src = _probe_portrait()
        if image is None:
            return False, "缺少真实人像探活图，无法做语义校验（需 assets/testset/portrait_probe.jpg）"
        x, small = _sr_blob(image)
        y = np.asarray(sess.run(None, {ins[0][0]: x})[0], dtype=np.float32)
        if y.ndim != 4:
            return False, f"输出维度异常：{y.shape}"
        h, w = small.shape[:2]
        if y.shape[-2] != h * 4 or y.shape[-1] != w * 4:
            return False, f"放大倍率不符：{h}×{w} → {y.shape[-2]}×{y.shape[-1]}（应为 4×）"
        arr = np.clip(np.transpose(y[0], (1, 2, 0)), 0, 1)
        if not np.isfinite(arr).all():
            return False, "输出含 NaN/Inf"
        out_u8 = (arr[:, :, ::-1] * 255.0).astype(np.uint8)
        std = float(out_u8.std())
        mean = float(out_u8.mean())
        if std < 12.0 or mean < 10.0 or mean > 245.0:
            return False, f"输出近似纯色（std {std:.1f} / 均值 {mean:.1f}），未真正重建画面"
        lanczos = cv2.resize(small, (w * 4, h * 4), interpolation=cv2.INTER_LANCZOS4)
        lap_sr, lap_lz = _lapvar(out_u8), _lapvar(lanczos)
        if lap_sr < lap_lz * 1.10:
            return False, (f"细节未优于 Lanczos（Laplacian 方差 {lap_sr:.0f} vs {lap_lz:.0f}），"
                           "疑似只做了插值")
        mse = float(np.mean((cv2.resize(out_u8, (w, h), interpolation=cv2.INTER_AREA).astype(np.float32)
                             - small.astype(np.float32)) ** 2))
        psnr = 99.0 if mse <= 1e-6 else float(10 * np.log10(255.0 ** 2 / mse))
        if psnr < 15.0:
            return False, f"回缩后与输入差异过大（PSNR {psnr:.1f} dB），输出偏离原画面"
        return True, (f"真实人像探活通过（{Path(src).name} {w}×{h} → {w * 4}×{h * 4}，"
                      f"细节 {lap_sr:.0f} vs Lanczos {lap_lz:.0f}，PSNR {psnr:.1f} dB）")
    except Exception as exc:
        return False, f"初始化或推理失败：{type(exc).__name__}: {exc}"


def probe_onnx_nafnet(spec: ToolSpec) -> tuple[bool, str]:
    """NAFNet 探活：真实人像加固定种子噪声 → 去噪，要求噪声真下降且细节保留。

    只测形状/尺寸一致等于没测语义：这里要求高通噪声显著下降、PSNR 提升，
    同时输出不能变成平坦色块（std 与 Laplacian 方差保留）。
    """
    path = tool_paths.primary_model(spec)
    if path is None or not path.is_file():
        return False, f"模型文件缺失：{path}"
    try:
        import cv2

        sess = _session(path)
        ins, _outs = _io_info(sess)
        if len(ins) != 1:
            return False, f"输入数量异常（{len(ins)}）"
        image, src = _probe_portrait()
        if image is None:
            return False, "缺少真实人像探活图，无法做语义校验"
        x, clean = _sr_blob(image)
        rng = np.random.default_rng(20261230)
        noisy = np.clip(clean.astype(np.float32) + rng.normal(0, 25.0, clean.shape).astype(np.float32),
                        0, 255).astype(np.uint8)
        blob = cv2.cvtColor(noisy, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        blob = np.ascontiguousarray(np.transpose(blob, (2, 0, 1))[None, ...], dtype=np.float32)
        y = np.asarray(sess.run(None, {ins[0][0]: blob})[0], dtype=np.float32)
        if y.ndim != 4 or y.shape[0] != 1:
            return False, f"输出维度异常：{y.shape}"
        h, w = clean.shape[:2]
        if y.shape[-2] != h or y.shape[-1] != w:
            return False, f"输出尺寸与输入不一致：{y.shape[-2:]} vs {(h, w)}"
        if not np.isfinite(y).all():
            return False, "输出含 NaN/Inf"
        out = (np.clip(np.transpose(y[0], (1, 2, 0)), 0, 1)[:, :, ::-1] * 255.0).astype(np.uint8)
        hp_noisy, hp_out = _highpass_std(noisy), _highpass_std(out)
        if hp_out > hp_noisy * 0.60:
            return False, f"噪声几乎未下降（高通 std {hp_noisy:.1f} → {hp_out:.1f}）"
        def _psnr(a, b):
            mse = float(np.mean((a.astype(np.float32) - b.astype(np.float32)) ** 2))
            return 99.0 if mse <= 1e-6 else float(10 * np.log10(255.0 ** 2 / mse))
        p_in, p_out = _psnr(clean, noisy), _psnr(clean, out)
        if p_out < p_in + 3.0:
            return False, f"去噪后保真度提升不足（PSNR {p_in:.1f} → {p_out:.1f} dB）"
        lap_c, lap_o = _lapvar(clean), _lapvar(out)
        if lap_o < lap_c * 0.25:
            return False, f"输出过平滑（Laplacian 方差 {lap_o:.0f}，干净图 {lap_c:.0f}），细节被抹平"
        if float(out.std()) < 12.0:
            return False, f"输出近似平坦（std {float(out.std()):.1f}）"
        return True, (f"真实人像探活通过（{Path(src).name} {w}×{h} · σ25 噪声，"
                      f"高通 {hp_noisy:.1f}→{hp_out:.1f} · PSNR {p_in:.1f}→{p_out:.1f} dB · "
                      f"细节保留 {lap_o / max(lap_c, 1e-3):.0%}）")
    except Exception as exc:
        return False, f"初始化或推理失败：{type(exc).__name__}: {exc}"


def probe_onnx_3ddfa(spec: ToolSpec) -> tuple[bool, str]:
    """P6：真实人像语义探针（全零输入只能证明“输出 62 维”，不能证明可用）。"""
    model = tool_paths.primary_model(spec)
    if model is None or not model.is_file():
        return False, f"模型文件缺失：{model}"
    for item, path in tool_paths.resolved_files(spec):
        if item.kind == "params" and not path.is_file():
            return False, f"参数文件缺失（应已转换为 npz）：{path}"
    try:
        from .adapters import three_ddfa
        frame, box = three_ddfa._probe_face()
        if frame is None or box is None:
            return False, "找不到真实人脸样本，无法做语义探针"
        crop = three_ddfa.crop_face(frame, box, pad=0.35, size=120)
        params = three_ddfa.predict_params(crop)
        if params.size != 62 or not np.all(np.isfinite(params)):
            return False, f"参数异常：dim={params.size} finite={bool(np.all(np.isfinite(params)))}"
        pitch, yaw, roll = three_ddfa.pose_angles(params)
        if max(abs(pitch), abs(yaw)) > 45.0:
            return False, (f"正脸样本姿态不合理：pitch={pitch:.1f}° yaw={yaw:.1f}° "
                           f"roll={roll:.1f}°")
        vcount = 0
        try:
            vcount = int(three_ddfa.vertices(params).shape[0])
        except Exception as exc:
            return False, f"BFM 顶点重建失败：{type(exc).__name__}: {exc}"
        if vcount < 1000:
            return False, f"BFM 顶点数量异常：{vcount}"
        return True, (f"真实人像推理正常：62 维参数，pitch={pitch:.1f}° yaw={yaw:.1f}° "
                      f"roll={roll:.1f}°，BFM 顶点 {vcount}")
    except Exception as exc:
        return False, f"初始化或推理失败：{type(exc).__name__}: {exc}"


def probe_opencv_pyramid(_spec: ToolSpec) -> tuple[bool, str]:
    import cv2
    if not (hasattr(cv2, "pyrDown") and hasattr(cv2, "pyrUp")):
        return False, "当前 OpenCV 构建缺少 pyrDown/pyrUp"
    img = np.random.default_rng(1).integers(0, 255, (256, 256, 3), np.uint8)
    g = cv2.pyrDown(img)
    up = cv2.pyrUp(g)
    if up.shape[:2] != img.shape[:2]:
        return False, f"金字塔往返尺寸不一致：{up.shape} vs {img.shape}"
    return True, "pyrDown/pyrUp 往返正常"


def probe_opencv_dis(_spec: ToolSpec) -> tuple[bool, str]:
    import cv2
    if not hasattr(cv2, "DISOpticalFlow_create"):
        return False, "当前 OpenCV 构建缺少 DISOpticalFlow_create"
    try:
        rng = np.random.default_rng(2)
        a = rng.integers(0, 255, (240, 320, 3), np.uint8)
        b = np.roll(a, 3, axis=1)
        g1 = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY)
        g2 = cv2.cvtColor(b, cv2.COLOR_BGR2GRAY)
        flow = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_FAST)
        out = flow.calc(g1, g2, None)
        if out is None or out.shape[:2] != g1.shape[:2]:
            return False, "DIS 光流输出尺寸异常"
        if np.isnan(out).any():
            return False, "DIS 光流输出包含 NaN"
        return True, f"DIS 光流可用（均值 u={float(out[..., 0].mean()):.2f}）"
    except Exception as exc:
        return False, f"DIS 光流调用失败：{type(exc).__name__}: {exc}"


def probe_sidecar_landmarker(spec: ToolSpec) -> tuple[bool, str]:
    from . import tool_paths as _tp
    task = tool_paths.runtime_target(spec, spec.files[0]) if spec.files else None
    if task is None or not task.is_file():
        return False, f".task 模型缺失：{task}"
    try:
        from .. import mediapipe_sidecar
    except Exception as exc:
        return False, f"Sidecar 客户端未就绪：{exc}"
    return mediapipe_sidecar.selftest(task)


def probe_bytetrack(_spec: ToolSpec) -> tuple[bool, str]:
    try:
        from .adapters import bytetrack
    except Exception as exc:
        return False, f"ByteTrack 适配器未就绪：{exc}"
    return bytetrack.selftest()


PROBES = {
    "onnx_bisenet_19cls": probe_onnx_bisenet,
    "onnx_codeformer_weight": probe_onnx_codeformer,
    "onnx_modnet_alpha": probe_onnx_modnet,
    "onnx_realesrgan_scale": probe_onnx_realesrgan,
    "onnx_nafnet_denoise": probe_onnx_nafnet,
    "onnx_3ddfa_params": probe_onnx_3ddfa,
    "opencv_pyramid": probe_opencv_pyramid,
    "opencv_dis_flow": probe_opencv_dis,
    "sidecar_landmarker": probe_sidecar_landmarker,
    "bytetrack_association": probe_bytetrack,
}


def run_probe(spec: ToolSpec, *, persist: bool = True) -> tuple[bool, str, float]:
    """执行探活；``persist=True`` 时把结果写入 registry（READY / FAILED）。"""
    fn = PROBES.get(spec.probe)
    if fn is None:
        return False, f"未实现的探活标识：{spec.probe}", 0.0
    started = time.perf_counter()
    try:
        ok, detail = fn(spec)
    except Exception as exc:
        ok, detail = False, f"探活异常：{type(exc).__name__}: {exc}"
    elapsed = round(time.perf_counter() - started, 3)
    if persist:
        reg = registry()
        reg.set_state(spec.tool_id, "READY" if ok else "FAILED",
                      detail, last_probe=time.strftime("%Y-%m-%d %H:%M:%S"),
                      probe_seconds=elapsed)
        reg.log("health", spec.tool_id, f"probe={spec.probe} ok={ok} {detail} ({elapsed}s)")
    return ok, detail, elapsed


def probe_label(spec: ToolSpec) -> str:
    return _PROBES.get(spec.probe, spec.probe or "未定义")
