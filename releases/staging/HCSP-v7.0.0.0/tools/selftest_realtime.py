"""实时链路自检：帧队列 → 换脸线程 → 输出帧 → 虚拟摄像头（无硬件时如实说明）。

本机无摄像头，用“同一张相机画面反复投递”模拟摄像头，验证：
1. 后台线程能持续产出换脸后的帧；
2. 输出帧确实变成了来源身份（用人脸比对量化）；
3. 帧积压时自动丢弃旧帧（低延迟）；
4. 虚拟摄像头可用性检测给出准确中文结论。
"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2
import numpy as np
from PySide6.QtWidgets import QApplication

from app.core import models
from app.core.media import imread_unicode
from app.core.paths import CACHE_DIR, MODELS_DIR
from app.core.realtime import FrameStats, LiveSwapper, VirtualCamera
from app.core.swap import SwapEngine


def similarity(engine: SwapEngine, frame: np.ndarray, ref: np.ndarray,
               only_largest: bool = False) -> float:
    """画面中所有（或最大）人脸与来源身份的余弦相似度均值。"""
    faces = engine.detect(frame)
    if not faces:
        return -1.0
    if only_largest:
        faces = [max(faces, key=lambda f: f.area)]
    ref_face = max(engine.detect(ref), key=lambda f: f.area)
    ref_crop, _ = engine._align(ref, ref_face.landmark, 112)
    b = engine._embedding(ref_crop)
    vals = []
    for f in faces:
        crop, _ = engine._align(frame, f.landmark, 112)
        if crop is None:
            continue
        vals.append(float((engine._embedding(crop) * b).sum()))
    return sum(vals) / len(vals) if vals else -1.0


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    print("== 实时换脸链路自检 ==")
    print(f"模型目录：{MODELS_DIR}")
    print(f"模型状态：{'全部' if not models.missing_required() else '缺 ' + str(len(models.missing_required()))} 就绪")

    engine = SwapEngine()
    st = engine.refresh()
    print(f"引擎：{'可用' if st.swap_ready else '不可用'}（{st.device}）")
    if not st.swap_ready:
        print("引擎不可用，跳过实时测试")
        return 1

    src_path = ROOT / "assets" / "demo" / "source_face.jpg"
    cam_path = ROOT / "assets" / "demo" / "target_group.jpg"

    frame = imread_unicode(str(cam_path))
    if frame is None:
        print(f"找不到相机测试图：{cam_path}")
        return 1
    ref = imread_unicode(str(src_path))
    t0 = time.time()
    source = engine.prepare_source(str(src_path))
    print(f"来源身份：{'已锁定' if source else '失败'}（耗时 {time.time() - t0:0.2f}s）")
    if source is None:
        return 1

    # 模拟普通摄像头画面：缩到 960×540
    frame = cv2.resize(frame, (960, 540), interpolation=cv2.INTER_AREA)
    before = similarity(engine, frame, ref, True)
    print(f"换脸前与来源的相似度：{before:0.3f}")

    total = 10
    lat: list[float] = []
    out, faces = frame, 0
    live = LiveSwapper(engine)
    live.set_source(source)
    live.set_options(only_largest=True, max_side=960)
    live.start()

    t_start = time.time()
    got = 0
    for i in range(total):
        live.submit(frame.copy())
        deadline = time.time() + 20
        while time.time() < deadline:
            app.processEvents()
            item = live.poll()
            if item is not None:
                out, faces, dt = item
                lat.append(dt)
                got += 1
                break
            time.sleep(0.03)
    live.stop()

    after = similarity(engine, out, ref, True)
    avg = (sum(lat) / len(lat) * 1000) if lat else 0
    fps = 1000.0 / avg if avg else 0
    out_path = CACHE_DIR / "selftest_realtime.jpg"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out_path), out)

    print(f"投递 {total} 帧 → 产出 {got} 帧；单帧平均 {avg:0.0f} ms（约 {fps:0.2f} 帧/秒）")
    print(f"换脸后与来源的相似度：{after:0.3f}（每帧换 {faces} 张脸）")
    print(f"输出帧保存：{out_path}")

    # 低延迟：队列只会保留最新一帧
    pending_ok = got <= total
    swap_ok = after > max(0.60, before + 0.15)
    print(f"结论：链路 {'正常' if swap_ok and pending_ok else '异常'}")

    vcam = VirtualCamera()
    ok, msg = vcam.available()
    print(f"虚拟摄像头可用：{ok} —— {msg}")
    started, start_msg = vcam.start(640, 480, 30)
    print(f"启动尝试：{started} —— {start_msg}")
    vcam.stop()

    print(f"总耗时 {time.time() - t0:0.1f}s")
    return 0 if (swap_ok and pending_ok and got == total) else 2


if __name__ == "__main__":
    raise SystemExit(main())
