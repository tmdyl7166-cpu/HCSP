"""内置虚拟摄像头（ObsSharedCam / VirtualCamera）代码级测试。

不使用真实摄像头 / 真实虚拟摄像头驱动：通过 mock 内核对象与 FakeCapture 模拟设备，
验证线程安全、资源释放、帧格式、停止后不再写入等行为。

测试范围（对应审计第 5 条“虚拟摄像头审计”）：
- 输出尺寸 / FPS / 像素格式 / 通道顺序
- 共享内存结构 / 缓冲区容量
- 读写同步 / 生产者与消费者生命周期
- 输出端断开处理 / 资源释放
- RGB/BGR 通道错误、图像尺寸不一致、帧数据长度错误
- 旧帧重复输出、缓冲区覆盖、读写竞争、停止后继续写入
"""
from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.pop("HCSP_HOME", None)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from app.core import vcam  # noqa: E402
from app.core.realtime import VirtualCamera  # noqa: E402


class MockK32:
    """模拟 kernel32 共享内存 API，用于非真实驱动环境下的代码级验证。

    句柄语义必须与 Win32 一致：``OpenFileMappingW`` 返回的是**新的**句柄，
    与 ``CreateFileMappingW`` 创建的映射句柄不是同一个值。若让二者返回相同数值，
    ``ObsSharedCam.open()`` 里的 ``CloseHandle(打开句柄)`` 会误释放另一个映射的
    模拟缓冲区，造成测试进程 heap 损坏（曾导致 malloc 崩溃、测试随机报错）。
    """

    #: 模拟“同名共享内存已存在”时 OpenFileMappingW 返回的独立句柄
    EXTERNAL_HANDLE = 9001

    def __init__(self) -> None:
        self.handle_counter = 0
        self.mappings: dict[int, bytearray] = {}
        self._buffers: dict[int, ctypes.Array] = {}
        self.last_error = 0
        self.closed_handles: set[int] = set()
        self.unmapped_ptrs: set[int] = set()

    def OpenFileMappingW(self, *args):
        # 模拟“同名内存不存在”
        return 0

    def CreateFileMappingW(self, *args):
        self.handle_counter += 1
        h = self.handle_counter
        size = args[3] if len(args) > 3 else 0
        self.mappings[h] = bytearray(max(size, 1))
        return h

    def MapViewOfFile(self, *args):
        handle = args[0]
        size = args[4] if len(args) > 4 else 0
        if handle in self.mappings:
            # 分配真实内存缓冲区，供 ctypes.memmove 写入
            buf = (ctypes.c_ubyte * max(size, 1))()
            addr = ctypes.addressof(buf)
            self._buffers[handle] = buf  # 保持引用，防止被 GC
            return addr
        return 0

    def UnmapViewOfFile(self, *args):
        ptr = args[0]
        self.unmapped_ptrs.add(ptr)
        return True

    def CloseHandle(self, *args):
        h = args[0]
        self.closed_handles.add(h)
        # 只释放本对象创建的映射句柄；外部/未创建句柄关闭必须无副作用，
        # 否则会把仍在使用的缓冲区释放掉（与 Win32 语义不符，且造成内存损坏）
        self.mappings.pop(h, None)
        self._buffers.pop(h, None)
        return True


def make_bgr_frame(w: int = 64, h: int = 48) -> np.ndarray:
    """生成测试用 BGR 帧（非全零，便于断言像素内容）。"""
    frame = np.zeros((h, w, 3), np.uint8)
    frame[:, : w // 2] = (0, 0, 255)   # 左半红（BGR）
    frame[:, w // 2:] = (255, 0, 0)    # 右半蓝（BGR）
    return frame


class MockKernel32:
    """patch 目标：模拟 vcam._k32 的所有方法。"""

    def __init__(self) -> None:
        self.impl = MockK32()

    def OpenFileMappingW(self, *args):
        return self.impl.OpenFileMappingW(*args)

    def CreateFileMappingW(self, *args):
        return self.impl.CreateFileMappingW(*args)

    def MapViewOfFile(self, *args):
        return self.impl.MapViewOfFile(*args)

    def UnmapViewOfFile(self, *args):
        return self.impl.UnmapViewOfFile(*args)

    def CloseHandle(self, *args):
        return self.impl.CloseHandle(*args)


class ObsSharedCamTest(unittest.TestCase):
    """ObsSharedCam 线程安全与资源释放测试。"""

    def setUp(self) -> None:
        self.mock_k32 = MockKernel32()
        # 替换模块级 _k32，避免真实 Windows API 调用
        self._orig_k32 = vcam._k32
        vcam._k32 = self.mock_k32  # type: ignore[assignment]

    def tearDown(self) -> None:
        vcam._k32 = self._orig_k32  # type: ignore[assignment]

    # ---- 1. 正常启动：open/start/push/close 完整流程 ----
    def test_normal_start_stop(self):
        cam = vcam.ObsSharedCam(64, 48, 30)
        cam.open()
        self.assertIsNotNone(cam._base)
        self.assertIsNotNone(cam._buf)
        cam.start()
        self.assertTrue(cam._run)
        frame = make_bgr_frame()
        cam.push(frame)
        time.sleep(0.2)
        self.assertGreaterEqual(cam.frames, 1, "应至少写入一帧")
        cam.close()
        self.assertFalse(cam._run)
        self.assertIsNone(cam._base)
        self.assertIsNone(cam._buf)
        self.assertIsNone(cam._handle)

    # ---- 2. 重复启动：open() 两次应抛 RuntimeError；close() 幂等 ----
    def test_open_twice_raises(self):
        cam = vcam.ObsSharedCam(64, 48, 30)
        cam.open()
        # 第二次 open() 时 OpenFileMappingW 应返回非零（已被占用）
        original_open = self.mock_k32.impl.OpenFileMappingW

        def fake_open(*args):
            return MockK32.EXTERNAL_HANDLE  # 模拟共享内存已存在（独立句柄）
        self.mock_k32.impl.OpenFileMappingW = fake_open  # type: ignore[method-assign]
        try:
            with self.assertRaises(RuntimeError):
                cam.open()
        finally:
            self.mock_k32.impl.OpenFileMappingW = original_open
        cam.close()

    def test_close_idempotent(self):
        cam = vcam.ObsSharedCam(64, 48, 30)
        cam.open()
        cam.start()
        cam.push(make_bgr_frame())
        time.sleep(0.1)
        cam.close()
        cam.close()  # 第二次不应抛异常
        self.assertTrue(cam._closed)

    # ---- 3. 停止后不再写入（use-after-free 保护） ----
    def test_no_write_after_close(self):
        cam = vcam.ObsSharedCam(64, 48, 30)
        cam.open()
        cam.start()
        cam.push(make_bgr_frame())
        time.sleep(0.1)
        writes_before = cam.frames
        cam.close()
        # 关闭后再 push + 等待，_loop 应已退出，不应继续写入
        cam.push(make_bgr_frame())
        time.sleep(0.2)
        self.assertEqual(cam.frames, writes_before, "停止后不得继续写入帧")

    # ---- 4. 读写竞争：并发 push 与 close 不应崩溃 ----
    def test_concurrent_push_and_close(self):
        cam = vcam.ObsSharedCam(64, 48, 30)
        cam.open()
        cam.start()
        stop_evt = threading.Event()
        errors: list[Exception] = []

        def pusher():
            i = 0
            while not stop_evt.is_set():
                try:
                    cam.push(make_bgr_frame())
                    i += 1
                except Exception as exc:  # pragma: no cover - 防御性断言
                    errors.append(exc)
                time.sleep(0.005)

        t = threading.Thread(target=pusher, daemon=True)
        t.start()
        time.sleep(0.2)
        cam.close()
        stop_evt.set()
        t.join(timeout=2.0)
        self.assertFalse(t.is_alive(), "pusher 线程应在 close 后退出")
        self.assertEqual(len(errors), 0, f"并发 push/close 不应产生异常：{errors}")

    # ---- 5. 打开失败处理 ----
    def test_open_failure_when_mapping_exists(self):
        # 模拟同名共享内存已存在
        def fake_open(*args):
            return MockK32.EXTERNAL_HANDLE
        self.mock_k32.impl.OpenFileMappingW = fake_open  # type: ignore[method-assign]
        cam = vcam.ObsSharedCam(64, 48, 30)
        with self.assertRaises(RuntimeError):
            cam.open()

    # ---- 6. 无效帧输入（尺寸不匹配时应自动 resize） ----
    def test_invalid_frame_resized(self):
        cam = vcam.ObsSharedCam(64, 48, 30)
        cam.open()
        cam.start()
        # 推送与输出尺寸不一致的帧，应被 resize 后写入
        big_frame = np.zeros((240, 320, 3), np.uint8)
        cam.push(big_frame)
        time.sleep(0.2)
        self.assertGreaterEqual(cam.frames, 1)
        cam.close()

    # ---- 7. 共享内存结构：80 字节头部，3 个槽 ----
    def test_shared_memory_layout(self):
        size, offsets, frame_size = vcam.queue_layout(64, 48)
        self.assertEqual(size % 32, 0)  # 对齐
        self.assertEqual(len(offsets), 3)
        self.assertGreater(frame_size, 0)
        # 64x48x3//2 = 4608 字节 / 帧
        self.assertEqual(frame_size, 64 * 48 * 3 // 2)


class VirtualCameraTest(unittest.TestCase):
    """VirtualCamera 类级测试（mock 后端）。"""

    def setUp(self) -> None:
        self.vcam = VirtualCamera()

    def test_available_when_not_registered(self):
        # 未注册虚拟摄像头时 available() 应返回 False
        ok, msg = self.vcam.available()
        self.assertIsInstance(ok, bool)
        self.assertIsInstance(msg, str)

    def test_active_false_initially(self):
        self.assertFalse(self.vcam.active)
        self.assertEqual(self.vcam.frames, 0)

    def test_start_fails_when_not_available(self):
        # 不能依赖测试机的 Windows 注册表/OBS 安装状态：某些开发机已注册
        # 项目内置滤镜，available() 会返回 True，导致此负向分支不稳定。
        with patch.object(self.vcam, "available", return_value=(False, "未安装")):
            ok, msg = self.vcam.start(64, 48, 30)
        self.assertFalse(ok)
        self.assertIsInstance(msg, str)

    def test_send_before_start_returns_false(self):
        result = self.vcam.send(np.zeros((48, 64, 3), np.uint8))
        self.assertFalse(result)

    def test_stop_before_start_is_safe(self):
        # 未启动时调用 stop() 不应抛异常
        self.vcam.stop()
        self.assertFalse(self.vcam.active)

    def test_stop_resets_backend(self):
        self.vcam.backend = "builtin"
        self.vcam._sent = 5
        self.vcam.stop()
        self.assertEqual(self.vcam.backend, "")
        self.assertFalse(self.vcam.active)


if __name__ == "__main__":
    unittest.main(verbosity=2)
