"""内置虚拟摄像头端到端自检：写入共享内存 → 用 DirectShow 当普通摄像头读回。"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from app.core.vcam import DEVICE_NAME, ObsSharedCam, directshow_names, registered  # noqa: E402


def main() -> int:
    ok, msg = registered()
    print(f"[注册状态] {msg}")
    if not ok:
        return 1
    names = directshow_names()
    print(f"[设备列表] {names}")
    if DEVICE_NAME not in names:
        print(f"[失败] 桌面应用枚举不到 {DEVICE_NAME}（当前 {names}）")
        return 5
    # 不能硬编码 0：机器上可能还有物理/虚拟摄像头排在前面，必须按设备名定位索引
    cam_index = names.index(DEVICE_NAME)
    print(f"[设备索引] {DEVICE_NAME} → {cam_index}")

    W, H, FPS = 1280, 720, 30
    cam = ObsSharedCam(W, H, FPS)
    cam.open()
    cam.start()
    time.sleep(0.6)

    # 推送一张高对比测试图：左半纯红、右半纯蓝，中间白条
    frame = np.zeros((H, W, 3), np.uint8)
    frame[:, : W // 2] = (0, 0, 255)      # BGR 红
    frame[:, W // 2:] = (255, 0, 0)       # BGR 蓝
    frame[:, W // 2 - 6: W // 2 + 6] = 255
    for _ in range(30):
        cam.push(frame)
        time.sleep(1 / FPS)

    cap = cv2.VideoCapture(cam_index, cv2.CAP_DSHOW)
    if not cap.isOpened():
        print(f"[失败] DirectShow 打不开 {DEVICE_NAME}（索引 {cam_index}）")
        cam.close()
        return 2
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, W)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, H)
    got = None
    for _ in range(30):
        ret, got = cap.read()
        if ret and got is not None and got.mean() > 10:
            break
        time.sleep(0.1)
    cap.release()
    cam.close()

    if got is None or got.mean() <= 10:
        print("[失败] 没有读到有效画面")
        return 3

    left = got[:, : W // 4].reshape(-1, 3).mean(axis=0)
    right = got[:, -W // 4:].reshape(-1, 3).mean(axis=0)
    print(f"[读回] 尺寸 {got.shape[1]}×{got.shape[0]}")
    print(f"[读回] 左半 BGR={left.round(1)}  右半 BGR={right.round(1)}")
    ok_left = left[2] > 180 and left[0] < 80
    ok_right = right[0] > 180 and right[2] < 80
    if ok_left and ok_right:
        print("[结果] 通过：左侧红、右侧蓝，帧来自本程序写入的共享内存")
        cv2.imwrite(str(Path("Cache") / "vcam_readback.jpg"), got)
        return 0
    print("[失败] 颜色不符合预期，画面可能不是本程序写入的内容")
    cv2.imwrite(str(Path("Cache") / "vcam_readback.jpg"), got)
    return 4


if __name__ == "__main__":
    raise SystemExit(main())
