"""按程序真实调用路径验证虚拟摄像头：VirtualCamera.start → send → 用摄像头读回比对。"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响

import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from app.core.realtime import VirtualCamera  # noqa: E402
from app.core.vcam import DEVICE_NAME, directshow_names  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FRAME = cv2.imread(str(ROOT / "assets" / "demo" / "target_group.jpg"))
if FRAME is None:
    raise SystemExit("演示素材缺失")


def main() -> int:
    names = directshow_names()
    print(f"[设备列表] {names}")
    if DEVICE_NAME not in names:
        print(f"[失败] 桌面应用枚举不到 {DEVICE_NAME}")
        return 6
    # 不能硬编码 0：机器上可能还有物理/虚拟摄像头排在前面，必须按设备名定位索引
    cam_index = names.index(DEVICE_NAME)
    print(f"[设备索引] {DEVICE_NAME} → {cam_index}")
    cam = VirtualCamera()
    ok, msg = cam.available()
    print(f"[可用性] {msg}")
    if not ok:
        return 1
    ok, msg = cam.start(1280, 720, 30)
    print(f"[启动] {msg}  backend={cam.backend}")
    if not ok:
        return 2
    if cam.device != DEVICE_NAME:
        print(f"[失败] 程序对外设备名是 {cam.device}，应为 {DEVICE_NAME}")
        cam.stop()
        return 7

    stop = False

    def pump() -> None:
        while not stop:
            cam.send(FRAME)
            time.sleep(1 / 30)

    th = threading.Thread(target=pump, daemon=True)
    th.start()
    time.sleep(1.2)

    cap = cv2.VideoCapture(cam_index, cv2.CAP_DSHOW)
    if not cap.isOpened():
        print(f"[失败] 打不开 {DEVICE_NAME}（索引 {cam_index}）")
        stop = True
        cam.stop()
        return 3
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
    got = None
    for _ in range(40):
        ret, got = cap.read()
        if ret and got is not None and got.mean() > 5:
            break
        time.sleep(0.05)
    cap.release()
    stop = True
    th.join(timeout=0.5)
    cam.stop()

    if got is None:
        print("[失败] 没读到帧")
        return 4
    a = cv2.resize(FRAME, (320, 180), interpolation=cv2.INTER_AREA).astype(np.float32)
    b = cv2.resize(got, (320, 180), interpolation=cv2.INTER_AREA).astype(np.float32)
    diff = float(np.abs(a - b).mean())
    print(f"[比对] 读回 {got.shape[1]}×{got.shape[0]}，与推送画面平均色差 {diff:.1f}")
    cv2.imwrite(str(ROOT / "Cache" / "vcam_app.jpg"), got)
    if diff < 25:
        print("[结果] 通过：虚拟摄像头输出的是程序实时推送的画面")
        return 0
    print("[结果] 失败：读回画面与推送内容差异过大")
    return 5


if __name__ == "__main__":
    raise SystemExit(main())
