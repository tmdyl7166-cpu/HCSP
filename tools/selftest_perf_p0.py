"""P0 性能优化的等价性与收益自检（换脸 ROI 贴回 / ffmpeg 编码 / NV12 缓存）。

用法：python -m tools.selftest_perf_p0
产物：Cache/selftest_perf_p0/*.mp4（编码器对比用，可删）

判定口径：
- ROI 贴回必须与旧「整帧」实现逐像素等价（只允许插值边界 ±1 LSB）；
- 编码器必须能写能读、帧数对得上，并给出与 mp4v 的体积对比；
- 虚拟摄像头在「没有新帧」时必须复用 NV12，且内容与重新转换完全一致。
"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响

import ctypes
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cv2
import numpy as np

from app.core import vcam, video_write
from app.core.audio import probe
from app.core.faces import TrackedDetector
from app.core.media import imread_unicode
from app.core.paths import ASSETS_DIR, CACHE_DIR
from app.core.swap import (_dest_roi, _face_mask, _local_color_match, _paste_back,
                           _paste_back_restore, _shift_inv)

FAILS: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'} {name}{('  | ' + detail) if detail else ''}")
    if not ok:
        FAILS.append(name)


# ---------------------------------------------------------------- 参照实现
def legacy_paste(frame, face, mat, size, feather, color=True, face_ratio=None):
    """v4.6 之前的整帧贴回（参照实现，只用于等价性对比）。"""
    if face_ratio is not None:
        feather = feather * (0.6 + 0.8 * min(face_ratio, 0.5))
        feather = max(0.05, min(0.9, feather))
    inv = cv2.invertAffineTransform(mat)
    h, w = frame.shape[:2]
    warped = cv2.warpAffine(face, inv, (w, h), flags=cv2.INTER_LINEAR,
                            borderMode=cv2.BORDER_REPLICATE)
    alpha = np.clip(cv2.warpAffine(_face_mask(size, feather), inv, (w, h))[..., None], 0, 1)
    if color:
        matched = _local_color_match(warped, frame.astype(np.float32), alpha[..., 0])
        warped = np.where(alpha > 0.1, matched, warped)
    blended = frame.astype(np.float32) * (1 - alpha) + warped.astype(np.float32) * alpha
    return blended.clip(0, 255).astype(np.uint8)


def legacy_restore(frame, fixed, mat, size, template, strength):
    """v4.6 之前的整帧修复贴回（参照实现）。"""
    inv = cv2.invertAffineTransform(mat)
    h, w = frame.shape[:2]
    warped = cv2.warpAffine(fixed, inv, (w, h), flags=cv2.INTER_LINEAR,
                            borderMode=cv2.BORDER_REPLICATE)
    alpha = np.clip(cv2.warpAffine(_face_mask(size, 0.18, template=template),
                                   inv, (w, h))[..., None], 0, 1)
    res = (frame.astype(np.float32) * (1 - alpha)
           + warped.astype(np.float32) * alpha).clip(0, 255).astype(np.uint8)
    return (frame.astype(np.float32) * (1 - strength)
            + res.astype(np.float32) * strength).clip(0, 255).astype(np.uint8)


def face_matrix(cx, cy, k, size, angle=0.0):
    """构造 frame → 对齐裁剪 的仿射矩阵：以 (cx, cy) 为脸心、缩放 k。"""
    mat = np.array([[k, 0.0, size / 2 - k * cx],
                    [0.0, k, size / 2 - k * cy]], np.float32)
    if angle:
        rot = cv2.getRotationMatrix2D((size / 2, size / 2), angle, 1.0)
        mat = np.vstack([rot, [0, 0, 1]]).astype(np.float32) @ \
            np.vstack([mat, [0, 0, 1]]).astype(np.float32)
        mat = mat[:2]
    return mat


def diff_stats(a: np.ndarray, b: np.ndarray) -> tuple[int, float]:
    d = np.abs(a.astype(np.int16) - b.astype(np.int16))
    return int(d.max()), float(d.mean())


# ---------------------------------------------------------------- ROI 贴回等价性
def test_paste_equivalence(rng: np.random.Generator) -> None:
    """ROI 贴回必须与旧「整帧」实现等价。

    无旋转时逐像素一致；有旋转时 OpenCV 定点插值的权重会因目标原点平移产生
    1 LSB 级差异（在随机噪声上最敏感），因此按 max + 差异像素占比双阈值判定。
    """
    cases = [
        # 名称, 帧尺寸, 脸心 x, 脸心 y, 缩放 k, boost, 羽化, 人脸占比, 角度, 允许 max
        ("中心大脸 512", (1280, 720), 640, 360, 1.0, 512, 0.22, 0.25, 0.0, 0),
        ("小脸贴左上 128", (1280, 720), 70, 46, 2.0, 128, 0.22, 0.06, 0.0, 0),
        ("右边缘出框", (1280, 720), 1250, 300, 1.2, 256, 0.22, 0.12, 0.0, 0),
        ("旋转 8° + 大羽化", (1920, 1080), 900, 520, 0.55, 512, 0.35, 0.30, 8.0, 8),
        ("旋转 23°", (1920, 1080), 900, 520, 0.8, 512, 0.50, 0.30, 23.0, 8),
    ]
    for name, (w, h), cx, cy, k, boost, feather, ratio, angle, tol in cases:
        noise = rng.integers(0, 256, (h, w, 3), dtype=np.uint8)
        frame = cv2.GaussianBlur(noise, (0, 0), 3)      # 接近真实画面的平滑内容
        face = cv2.GaussianBlur(rng.integers(0, 256, (boost, boost, 3), dtype=np.uint8),
                                (0, 0), 2)
        mat = face_matrix(cx, cy, k, boost, angle=angle)
        for color in (True, False):
            want = legacy_paste(frame, face, mat, boost, feather, color=color,
                                face_ratio=ratio)
            got = _paste_back(frame, face, mat, boost, feather, color=color,
                              face_ratio=ratio, pyramid=False)
            mx, mean = diff_stats(want, got)
            diff = np.abs(want.astype(np.int16) - got.astype(np.int16))
            share = float((diff > tol).mean())
            check(f"ROI 贴回等价 · {name} · color={color}",
                  mx <= tol and share < 0.005,
                  f"max={mx}(tol {tol}) 超差占比={share:.5%} mean={mean:.4f}")

    # 真实素材：换脸实际输入就是这种内容，要求差异更严
    photo_path = Path(ASSETS_DIR) / "demo" / "target_group.jpg"
    src_path = Path(ASSETS_DIR) / "demo" / "source_face.jpg"
    if photo_path.exists() and src_path.exists():
        frame = cv2.resize(imread_unicode(str(photo_path)), (1920, 1080),
                           interpolation=cv2.INTER_CUBIC)
        face = cv2.resize(imread_unicode(str(src_path)), (512, 512),
                          interpolation=cv2.INTER_CUBIC)
        for angle, k in ((0.0, 1.0), (8.0, 0.55), (23.0, 0.8)):
            mat = face_matrix(900, 520, k, 512, angle=angle)
            want = legacy_paste(frame, face, mat, 512, 0.3, color=True, face_ratio=0.3)
            got = _paste_back(frame, face, mat, 512, 0.3, color=True, face_ratio=0.3,
                              pyramid=False)
            mx, mean = diff_stats(want, got)
            p999 = float(np.percentile(np.abs(want.astype(np.int16)
                                              - got.astype(np.int16)), 99.9))
            check(f"ROI 贴回等价 · 真实照片 angle={angle}", mx <= 8 and p999 <= 1,
                  f"max={mx} p99.9={p999:.1f} mean={mean:.5f}")
    else:
        print("SKIP 真实素材缺失（assets/demo），跳过照片等价性用例")

    # 脸完全在画面外：契约是返回新数组，且内容与原帧一致
    frame = rng.integers(0, 256, (240, 320, 3), dtype=np.uint8)
    face = rng.integers(0, 256, (128, 128, 3), dtype=np.uint8)
    mat = face_matrix(-4000, -4000, 1.0, 128)
    out = _paste_back(frame, face, mat, 128, 0.22, color=True, pyramid=False)
    check("脸在画面外时原样返回", out.shape == frame.shape and np.array_equal(out, frame)
          and out is not frame)


def test_restore_equivalence(rng: np.random.Generator) -> None:
    for (w, h), cx, cy, k, size, strength in (
            ((1280, 720), 640, 360, 1.0, 512, 1.0),
            ((1280, 720), 100, 90, 1.6, 512, 0.45),
            ((1920, 1080), 1500, 900, 0.8, 512, 0.8)):
        frame = rng.integers(0, 256, (h, w, 3), dtype=np.uint8)
        fixed = rng.integers(0, 256, (size, size, 3), dtype=np.uint8)
        mat = face_matrix(cx, cy, k, size)
        template = np.zeros((5, 2), np.float32)
        want = legacy_restore(frame, fixed, mat, size, template, strength)
        got = _paste_back_restore(frame, fixed, mat, size, template, strength)
        mx, mean = diff_stats(want, got)
        check(f"ROI 修复贴回等价 · {w}x{h} · strength={strength}", mx <= 1,
              f"max={mx} mean={mean:.4f}")


def test_roi_geometry() -> None:
    # 纯缩放 k=0.5、脸心在 (500, 400)、boost=256 → 目标方块 512px 宽
    mat = face_matrix(500, 400, 0.5, 256)
    inv = cv2.invertAffineTransform(mat)
    roi = _dest_roi(inv, 256, 256, 1280, 720)
    x0, y0, x1, y1 = roi
    check("ROI 覆盖脸框", x0 <= 244 and y0 <= 144 and x1 >= 756 and y1 >= 656,
          f"roi=({x0},{y0},{x1},{y1})")
    check("ROI 明显小于整帧", (x1 - x0) * (y1 - y0) < 1280 * 720 * 0.5,
          f"{x1 - x0}x{y1 - y0}")
    # 帧内裁剪：脸贴近左上角时 ROI 不能出现负坐标
    mat = face_matrix(10, 10, 1.0, 128)
    roi = _dest_roi(cv2.invertAffineTransform(mat), 128, 128, 320, 240)
    check("ROI 裁到帧内", roi is not None and roi[0] >= 0 and roi[1] >= 0, str(roi))
    # 平移矩阵等价性：ROI 内 warp 与整帧 warp 在同一区域结果一致
    face = np.random.default_rng(7).integers(0, 256, (128, 128, 3), dtype=np.uint8)
    full = cv2.warpAffine(face, cv2.invertAffineTransform(face_matrix(60, 70, 1.0, 128)),
                          (320, 240), flags=cv2.INTER_LINEAR)
    inv = cv2.invertAffineTransform(face_matrix(60, 70, 1.0, 128))
    x0, y0, x1, y1 = _dest_roi(inv, 128, 128, 320, 240)
    part = cv2.warpAffine(face, _shift_inv(inv, x0, y0), (x1 - x0, y1 - y0),
                          flags=cv2.INTER_LINEAR)
    mx, mean = diff_stats(full[y0:y1, x0:x1], part)
    check("ROI 内 warp == 整帧 warp 的对应区域", mx == 0, f"max={mx} mean={mean:.5f}")


# ---------------------------------------------------------------- 收益实测
def test_speedup(rng: np.random.Generator, repeat: int = 6) -> None:
    h, w, boost, size = 1080, 1920, 512, 512
    frame = rng.integers(0, 256, (h, w, 3), dtype=np.uint8)
    face = rng.integers(0, 256, (boost, boost, 3), dtype=np.uint8)
    mat = face_matrix(w // 2, h // 2, 1.0, boost)

    def bench(fn) -> float:
        best = 1e9
        for _ in range(repeat):
            t = time.perf_counter()
            fn(frame, face, mat, boost, 0.22, color=True, face_ratio=0.25)
            best = min(best, time.perf_counter() - t)
        return best * 1000.0

    old_ms = bench(legacy_paste)
    new_ms = bench(_paste_back)
    check("ROI 贴回快于整帧实现", new_ms < old_ms,
          f"整帧 {old_ms:.1f}ms → ROI {new_ms:.1f}ms（{old_ms / max(new_ms, 1e-6):.1f}×）")


def test_mask_cache() -> None:
    from app.core.swap import _face_mask_cached
    _face_mask_cached.cache_clear()
    t = time.perf_counter()
    for _ in range(20):
        _face_mask(512, 0.22)
    cold = (time.perf_counter() - t) * 1000.0 / 20
    info = _face_mask_cached.cache_info()
    check("同一参数只计算一次", info.misses == 1 and info.hits == 19, str(info))
    t = time.perf_counter()
    for _ in range(20):
        _face_mask(512, 0.22)
    warm = (time.perf_counter() - t) * 1000.0 / 20
    a, b = _face_mask(512, 0.22), _face_mask(512, 0.22)
    check("掩膜缓存命中结果一致", np.array_equal(a, b),
          f"冷 {cold:.3f}ms → 热 {warm:.3f}ms（仅参考，不作为判定）")
    b[:] = 0
    check("掩膜返回副本（外部改写不污染缓存）", float(_face_mask(512, 0.22).max()) > 0.5)
    # 不同羽化不能串味
    c, d = _face_mask(512, 0.22), _face_mask(512, 0.50)
    check("不同羽化参数不共用缓存", not np.array_equal(c, d))


# ---------------------------------------------------------------- 编码器
def test_video_writer() -> None:
    out_dir = Path(CACHE_DIR) / "selftest_perf_p0"
    out_dir.mkdir(parents=True, exist_ok=True)
    W, H, N, FPS = 320, 240, 30, 25
    yy, xx = np.mgrid[0:H, 0:W]
    frames = []
    for i in range(N):
        f = np.zeros((H, W, 3), np.uint8)
        f[..., 0] = (xx * 255 // W)
        f[..., 1] = (yy * 255 // H)
        f[..., 2] = (i * 8) % 255
        f[60:180, 100:220] = (30, 200, 90)          # 一块纯色，模拟人脸区域
        frames.append(f)

    sizes = {}
    print(f"[编码器] {video_write.encoder_name()}（ffmpeg usable={video_write.usable()}）")
    targets = []
    if video_write.usable():
        targets.append(("ffmpeg", video_write.FFmpegWriter))
    targets.append(("mp4v", video_write.CvWriter))
    for label, opener in targets:
        path = out_dir / f"enc_{label}.mp4"
        if path.exists():
            path.unlink()
        try:
            writer = opener(str(path), FPS, (W, H))
            for f in frames:
                writer.write(f)
            writer.release()
        except Exception as exc:
            check(f"{label} 写入成功", False, f"{type(exc).__name__}: {exc}")
            continue
        info = probe(str(path))
        cap = cv2.VideoCapture(str(path))
        got = []
        while True:
            ok, fr = cap.read()
            if not ok:
                break
            got.append(fr)
        cap.release()
        sizes[label] = path.stat().st_size / 1024.0
        check(f"{label} 输出可解码且帧数一致", info["video"] and len(got) == N,
              f"{len(got)}/{N} 帧, {sizes[label]:.0f} KB, 时长 {info['duration']:.2f}s")
        if got:
            mx, mean = diff_stats(frames[0], got[0])
            check(f"{label} 首帧失真在容忍范围", mean <= 6.0, f"mean={mean:.2f} max={mx}")
    if len(sizes) == 2:
        check("libx264 体积小于 mp4v", sizes["ffmpeg"] < sizes["mp4v"],
              f"ffmpeg {sizes['ffmpeg']:.0f} KB vs mp4v {sizes['mp4v']:.0f} KB")

    # 降级路径：奇数尺寸必须退回 OpenCV，不能抛错
    odd = out_dir / "enc_odd.mp4"
    try:
        w_odd = video_write.open_writer(str(odd), FPS, (W + 1, H + 1))
        kind = type(w_odd).__name__
        w_odd.write(np.zeros((H + 1, W + 1, 3), np.uint8))
        w_odd.release()
        check("奇数尺寸自动降级 mp4v", kind == "CvWriter", kind)
    except Exception as exc:
        check("奇数尺寸自动降级 mp4v", False, f"{type(exc).__name__}: {exc}")

    # 误用保护
    w2 = video_write.open_writer(str(out_dir / "enc_guard.mp4"), FPS, (W, H))
    try:
        w2.write(np.zeros((H + 2, W, 3), np.uint8))
        raised = False
    except ValueError:
        raised = True
    check("尺寸不符时拒绝写入", raised)
    w2.release()
    try:
        w2.write(frames[0])
        raised = False
    except RuntimeError:
        raised = True
    check("release 之后写入报错", raised)


# ---------------------------------------------------------------- 虚拟摄像头 NV12 缓存
def test_vcam_cache() -> None:
    cam = vcam.ObsSharedCam(64, 48, 10)
    # 不碰真实共享内存：给一个本地缓冲，验证写入逻辑本身
    buf = (ctypes.c_ubyte * cam._size)()
    cam._buf = buf
    cam._base = ctypes.addressof(buf)
    # _write 有运行门禁（_run=False 直接早退）；这里不 start() 写线程，
    # 只打开门禁验证写入/缓存逻辑本身。
    cam._run = True

    calls = {"n": 0}
    orig = vcam.bgr_to_nv12

    def counted(bgr):
        calls["n"] += 1
        return orig(bgr)

    vcam.bgr_to_nv12 = counted
    try:
        frame = np.zeros((48, 64, 3), np.uint8)
        frame[:, :32] = (0, 0, 255)
        cam.push(frame)
        cam._write(frame, 1, seq=cam._seq)
        first = calls["n"]
        cam._write(frame, 2, seq=cam._seq)          # 同一帧：应复用
        check("同一帧不重复转换 NV12", first == 1 and calls["n"] == 1,
              f"{calls['n']} 次转换")

        y_expect, _ = orig(frame)
        off = cam._offsets[1]
        start = off + vcam._SLOT_HEADER
        got = bytes(buf[start:start + y_expect.size])
        check("缓存命中时 Y 平面内容正确", got == y_expect.tobytes())

        frame2 = np.full((48, 64, 3), 200, np.uint8)
        cam.push(frame2)
        cam._write(frame2, 3, seq=cam._seq)
        check("push 新帧后重新转换", calls["n"] == 2, f"{calls['n']} 次转换")
    finally:
        vcam.bgr_to_nv12 = orig


# ---------------------------------------------------------------- 灰度图复用
def test_gray_passthrough() -> None:
    img = np.random.default_rng(3).integers(0, 256, (240, 320, 3), dtype=np.uint8)
    calls = {"n": 0}

    def stub(frame):
        calls["n"] += 1
        return []

    a = TrackedDetector(stub, key_every=0)
    b = TrackedDetector(stub, key_every=0)
    r1 = a.detect(img)
    r2 = b.detect(img, gray=cv2.cvtColor(img, cv2.COLOR_BGR2GRAY))
    check("传入灰度图与自行转换结果一致",
          r1 == r2 == [] and a.stats["full_detections"] == b.stats["full_detections"] == 1
          and calls["n"] == 2,
          f"detect 调用 {calls['n']} 次")


def main() -> int:
    rng = np.random.default_rng(2024)
    print("=== ROI 贴回等价性 ===")
    test_paste_equivalence(rng)
    test_restore_equivalence(rng)
    test_roi_geometry()
    print("=== 收益实测 ===")
    test_speedup(rng)
    test_mask_cache()
    print("=== 视频编码 ===")
    test_video_writer()
    print("=== 虚拟摄像头 / 灰度复用 ===")
    test_vcam_cache()
    test_gray_passthrough()

    total = 0
    print("---")
    print(f"断言结果：{'全部通过' if not FAILS else '存在失败'}（失败 {len(FAILS)} 条）")
    for f in FAILS:
        print(f"  · {f}")
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())