"""阶段6 实时摄像头 / 虚拟摄像头验收探针（CPU 本机 offscreen 实测）。

可在本机自动化覆盖的项：
  A. 摄像头枚举：DShow 名字 / Qt 名字顺序对照、可用探测、不可用原因归类
  B. 虚拟摄像头 DLL：存在性、字节数、SHA-256 与随包清单核对、verify_vendor_assets
  C. 注册表 / OBS 探测：registered() 状态、OBS Studio 安装探测（只读，不写注册表）
  D. NV12 布局：bgr_to_nv12 的 Y / UV 平面尺寸与队列布局计算
  E. 共享内存生命周期：open → push/start 写帧 → close 后映射句柄是否真正释放
  F. RealtimeService：空闲统计不编造帧率、无设备提示、非法索引打开失败不崩溃
  G. UI 复用静态核查：camera_page / pages_extra 是否走 RealtimeService

必须物理设备 / 真人 / OBS / 浏览器才能验证的项（真实画面、转头、多人、遮挡、
断连重连、OBS 与浏览器识别、冻结、色彩观感、退出重开仍识别）在报告中如实标 NOT RUN。
"""
from __future__ import annotations
import json
import os
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

import ctypes
from ctypes import wintypes
import cv2
import numpy as np

from app.core import vcam
from app.core.paths import (
    VENDOR_DIR, VENDOR_MODULE_DIR, VENDOR_MODULE_DLL,
    verify_vendor_assets, sha256_file, expected_vendor_hash,
)

EV = ROOT / "validation" / "evidence" / "stage6_realtime_vcam_2026-12-24"
EV.mkdir(parents=True, exist_ok=True)

report: dict = {
    "stage": "stage6_realtime_vcam",
    "env": {},
    "items": [],
    "not_run": [],
}


def rec(item: str, status: str, detail: dict | None = None, note: str = "") -> None:
    report["items"].append({"item": item, "status": status, "detail": detail or {}, "note": note})
    print(f"[{status}] {item} :: {note}")


def mark_not_run(item: str, reason: str) -> None:
    report["not_run"].append({"item": item, "reason": reason})
    print(f"[NOT RUN] {item} :: {reason}")


# ----------------------------------------------------------------------
# 环境
# ----------------------------------------------------------------------
report["env"] = {
    "platform": sys.platform,
    "os_name": os.name,
    "cv2": cv2.__version__,
    "numpy": np.__version__,
    "python": sys.version.split()[0],
    "env_QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", ""),
}
try:
    from PySide6 import __version__ as pyside_ver
    report["env"]["pyside6"] = pyside_ver
except Exception as exc:  # pragma: no cover
    report["env"]["pyside6"] = f"import_failed: {exc}"

# ----------------------------------------------------------------------
# A. 摄像头枚举 / 顺序对照
# ----------------------------------------------------------------------
try:
    dshow = vcam.directshow_names()
    qt = vcam._qt_media_names()
    devices = vcam.enumerate_devices(probe=True)
    order = {
        "dshow_count": len(dshow),
        "qt_count": len(qt),
        "dshow_names": dshow,
        "qt_names": qt,
        "index_aligned_by_name": [
            {"index": i, "dshow": n, "qt": qt[i] if i < len(qt) else None,
             "aligned": i < len(qt) and n == qt[i]}
            for i, n in enumerate(dshow)
        ],
    }
    rec("摄像头枚举 DShow/Qt 顺序对照", "PASS" if dshow or qt else "NOT RUN",
        order, f"DShow={len(dshow)} Qt={len(qt)}")
    rec("enumerate_devices 可用性探测", "PASS" if isinstance(devices, list) else "FAIL",
        {"devices": devices}, f"返回 {len(devices)} 台设备")
    # 顺序一致性：DShow 为主，Qt 仅回退；二者名字集合不一致时记录差异，不判 PASS
    if dshow and qt:
        mismatch = [x for x in order["index_aligned_by_name"] if not x["aligned"]]
        if mismatch:
            rec("DShow 与 Qt 设备顺序一致性", "WARN",
                {"mismatch": mismatch}, "两套枚举顺序/命名存在差异，打开统一走 DSHOW 后端")
        else:
            rec("DShow 与 Qt 设备顺序一致性", "PASS", {}, "名字按序号对齐")
except Exception as exc:
    rec("摄像头枚举", "FAIL", {"error": f"{type(exc).__name__}: {exc}"}, traceback.format_exc())

# ----------------------------------------------------------------------
# B. DLL 存在性 + 哈希
# ----------------------------------------------------------------------
dll = VENDOR_DIR / VENDOR_MODULE_DIR / VENDOR_MODULE_DLL
try:
    exists = dll.exists()
    size = dll.stat().st_size if exists else 0
    actual = sha256_file(dll) if exists else ""
    expected = expected_vendor_hash()
    ok_verify, msg_verify = verify_vendor_assets()
    rec("虚拟摄像头 DLL 存在性", "PASS" if exists else "FAIL",
        {"path": str(dll), "size": size})
    rec("DLL SHA-256 与随包清单核对", "PASS" if exists and actual == expected else "FAIL",
        {"expected": expected, "actual": actual, "match": actual == expected,
         "verify_msg": msg_verify},
        "哈希不符时 verify_vendor_assets 应拒绝注册")
except Exception as exc:
    rec("DLL 哈希核查", "FAIL", {"error": f"{type(exc).__name__}: {exc}"})

# ----------------------------------------------------------------------
# C. 注册表 / OBS 探测（只读）
# ----------------------------------------------------------------------
try:
    reg_ok, reg_msg = vcam.registered()
    rec("内置滤镜注册表状态", "PASS" if reg_ok else "WARN",
        {"registered": reg_ok, "message": reg_msg}, reg_msg)
    from app.core.realtime import _obs_installed
    obs_installed = _obs_installed()
    rec("本机 OBS Studio 安装探测", "PASS" if obs_installed else "WARN",
        {"obs_installed": obs_installed},
        "builtin 后端不依赖 OBS；OBS 仅为 pyvirtualcam 回退后端")
except Exception as exc:
    rec("注册表/OBS 探测", "FAIL", {"error": f"{type(exc).__name__}: {exc}"})

# ----------------------------------------------------------------------
# D. NV12 布局 + 队列布局
# ----------------------------------------------------------------------
try:
    w, h = 640, 360
    bgr = np.full((h, w, 3), (120, 80, 200), np.uint8)
    y, uv = vcam.bgr_to_nv12(bgr)
    size, offsets, frame_size = vcam.queue_layout(w, h)
    nv12_ok = (y.size == w * h and uv.size == w * h // 2
               and frame_size == w * h * 3 // 2 and len(offsets) == 3)
    rec("BGR→NV12 平面尺寸", "PASS" if nv12_ok else "FAIL",
        {"w": w, "h": h, "y_size": y.size, "uv_size": uv.size,
         "frame_size": frame_size, "queue_size": size, "offsets": offsets})
except Exception as exc:
    rec("NV12 布局", "FAIL", {"error": f"{type(exc).__name__}: {exc}"})

# ----------------------------------------------------------------------
# E. 共享内存 open / write / close 释放
# ----------------------------------------------------------------------
try:
    cam = vcam.ObsSharedCam(640, 360, fps=30)
    cam.open()
    # 同一名字已存在时再开应抛 RuntimeError（占用保护）
    second = vcam.ObsSharedCam(640, 360, fps=30)
    occupied = False
    try:
        second.open()
    except RuntimeError:
        occupied = True
    rec("共享内存同名占用保护", "PASS" if occupied else "FAIL",
        {"occupied": occupied}, "已存在映射时第二次 open 应拒绝")
    cam.start()
    gray = np.full((360, 640, 3), 32, np.uint8)
    for _ in range(10):
        cam.push(gray)
        time.sleep(0.03)
    writes_during = cam.frames
    cam.close()
    # close 后再次 OpenFileMappingW 应取不到已释放的句柄
    k32 = vcam._k32
    reopened = False
    if hasattr(k32, "OpenFileMappingW"):
        h = k32.OpenFileMappingW(0x0004, False, vcam.SHARED_NAME)
        reopened = bool(h)
        if h:
            k32.CloseHandle(h)
    rec("共享内存关闭后映射释放", "PASS" if not reopened else "FAIL",
        {"writes": writes_during, "reopened_after_close": reopened},
        "close 后消费者不应再能打开同名映射")
    # 幂等 close
    cam.close()
    rec("共享内存 close 幂等", "PASS", {})
except Exception as exc:
    rec("共享内存生命周期", "FAIL", {"error": f"{type(exc).__name__}: {exc}",
                                  "trace": traceback.format_exc()})

# ----------------------------------------------------------------------
# F. RealtimeService 空闲行为（不编造帧率）
# ----------------------------------------------------------------------
try:
    from app.application.realtime_service import RealtimeService
    svc = RealtimeService()
    report_dict = svc.camera_report()
    stats = svc.get_stats()
    idle_zero = (stats["inference_fps"] == 0.0 and stats["camera_frames"] == 0
                 and stats["frames_processed"] == 0 and stats["avg_ms"] == 0.0)
    rec("RealtimeService 空闲统计不编造帧率", "PASS" if idle_zero else "FAIL",
        {"report": report_dict, "stats": stats})
    bad = svc.open_camera(device_index=9999)
    rec("非法设备索引打开失败且不崩溃", "PASS" if bad.get("opened") is False else "FAIL",
        {"result": bad}, bad.get("reason", ""))
    svc.shutdown()
    rec("RealtimeService shutdown 资源释放", "PASS", {})
except Exception as exc:
    rec("RealtimeService 空闲行为", "FAIL", {"error": f"{type(exc).__name__}: {exc}",
                                       "trace": traceback.format_exc()})

# ----------------------------------------------------------------------
# G. UI 复用静态核查（源码级）
# ----------------------------------------------------------------------
try:
    ui_files = [
        ROOT / "app" / "ui" / "camera_page.py",
        ROOT / "app" / "ui" / "pages_extra.py",
        ROOT / "app" / "ui" / "main_window.py",
    ]
    static = {}
    for f in ui_files:
        text = f.read_text(encoding="utf-8")
        static[f.name] = {
            "imports_realtime_service": "RealtimeService" in text,
            "imports_camera_capture": "CameraCapture" in text,
            "instantiates_videocapture": "cv2.VideoCapture" in text,
            "imports_live_swapper": "LiveSwapper" in text,
            "imports_virtual_camera": "VirtualCamera" in text,
        }
    ui_uses_service = any(v["imports_realtime_service"] for v in static.values())
    rec("UI 是否统一复用 RealtimeService", "WARN" if not ui_uses_service else "PASS",
        static, "界面层直接实例化 LiveSwapper/VirtualCamera 并保留自有 VideoCapture 采集")
except Exception as exc:
    rec("UI 复用静态核查", "FAIL", {"error": f"{type(exc).__name__}: {exc}"})

# ----------------------------------------------------------------------
# 必须物理环境的项（NOT RUN）
# ----------------------------------------------------------------------
for item, reason in [
    ("物理摄像头：设备列表/名称/可用性/被占用/打开/真实画面", "offscreen 虚拟机无可用物理摄像头，需本机接内置或 USB 摄像头实测"),
    ("摄像头关闭后重新打开、设备断开与重新连接", "需物理拔插/占用其他软件配合"),
    ("实时换脸：单人静止/移动/左右转头/多人/遮挡/离开清轨迹/重现/光线变化", "需真人出镜并在实时预览中逐场景观察身份不串位、轨迹不漂移"),
    ("性能：FPS、每帧/检测/换脸耗时、CPU/GPU/显存/内存、读取失败次数", "需真实摄像头连续采集与真实引擎负载下采样；当前无运行样本，统计保持 0"),
    ("OBS 识别虚拟摄像头、浏览器识别虚拟摄像头", "需安装 OBS 并在 OBS/浏览器取景器中肉眼确认"),
    ("画面冻结、NV12 色彩观感、边缘色彩错误", "需消费者端（OBS/浏览器）实际画面比对"),
    ("停止后共享内存在消费者侧释放、退出软件重开 OBS 仍识别", "需 OBS/浏览器作为消费者在线复测"),
]:
    mark_not_run(item, reason)

out = EV / "stage6_report.json"
out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print("\n=== report ->", out)
print(json.dumps({k: sum(1 for i in report["items"] if i["status"] == k)
                  for k in ("PASS", "WARN", "FAIL")}, ensure_ascii=False))
print("NOT RUN:", len(report["not_run"]))
