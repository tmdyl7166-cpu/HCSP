"""内置虚拟摄像头：直接使用 OBS 的 DirectShow 输出滤镜 + 自研共享内存帧写入。

来源说明
- 滤镜 DLL：`vendor/obs-virtualcam/obs-virtualcam-module64.dll`，从 OBS Studio 33.0.3
  官方 Windows 便携包中提取（原文件 core/win-dshow/data/obs-virtualcam-module64.dll）。
- 协议：`plugins/win-dshow/shared-memory-queue.c`（OBS 源码，GPL-2.0）。
  共享内存名 `OBSVirtualCamVideo`，3 个 NV12 帧槽，头部 80 字节。
  原版由 OBS 主程序写入；这里用 Python 实现同样的写入端，因此不再需要 OBS 进程。
"""
from __future__ import annotations

import ctypes
import os
import struct
import threading
import time
from ctypes import wintypes

import cv2
import numpy as np
from .error_log import note_swallowed

SHARED_NAME = "OBSVirtualCamVideo"
FILTER_GUID = "{A3FCE0F5-3493-419F-958A-ABA1250EC20B}"
CATEGORY_GUID = "{860BB310-5D01-11D0-BD3B-00A0C911CE86}"  # CLSID_VideoInputDeviceCategory
DEVICE_NAME = "OBS Virtual Camera"  # 模块内部会校验该名称，改名会导致读回黑屏；这是兼容标识，不是要求安装 OBS

_STATE_INVALID, _STATE_STARTING, _STATE_READY, _STATE_STOPPING = 0, 1, 2, 3
_HEADER_FMT = "<III" "3I" "I" "II" "4x" "Q" "8I"   # 80 字节，和 C 结构体一致
_HEADER_SIZE = 80
_SLOT_HEADER = 32          # FRAME_HEADER_SIZE
_ALIGN = 32

class _Kernel32Stub:
    """非 Windows 平台占位：模块可正常导入，真正调用时给出明确错误。"""

    class _Fn:
        def __call__(self, *args, **kwargs):
            raise OSError("内置虚拟摄像头只在 Windows 平台可用")

    def __getattr__(self, name: str):
        return self._Fn()


def _load_kernel32():
    if os.name != "nt" or not hasattr(ctypes, "WinDLL"):
        return _Kernel32Stub()
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileMappingW.restype = wintypes.HANDLE
    k32.CreateFileMappingW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                                       wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR]
    k32.MapViewOfFile.restype = ctypes.c_void_p
    k32.MapViewOfFile.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                                  wintypes.DWORD, ctypes.c_size_t]
    k32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.OpenFileMappingW.restype = wintypes.HANDLE
    k32.OpenFileMappingW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    return k32


_k32 = _load_kernel32()

_INVALID_HANDLE = wintypes.HANDLE(-1)
_PAGE_READWRITE = 0x04
_FILE_MAP_ALL_ACCESS = 0xF001F
_FILE_MAP_READ = 0x0004


def _align(v: int) -> int:
    return (v + _ALIGN - 1) & ~(_ALIGN - 1)


def queue_layout(cx: int, cy: int) -> tuple[int, list[int], int]:
    """返回（共享内存总大小，三个槽起始偏移，单帧字节数）。"""
    frame_size = cx * cy * 3 // 2
    size = _align(_HEADER_SIZE)
    offsets = []
    for _ in range(3):
        offsets.append(size)
        size += frame_size + _SLOT_HEADER
        size = _align(size)
    return size, offsets, frame_size


def bgr_to_nv12(bgr: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """BGR → (Y 平面, 交错 UV 平面)，输出与 OBS 的 NV12 布局一致。

    注意 OpenCV 的 I420 是“行堆叠”布局：高度是 3/2×h、宽 w，
    U 平面占 h/4 行（每行 w），不是 h/2 行，不能直接 reshape 成交错 UV。
    """
    h, w = bgr.shape[:2]
    i420 = cv2.cvtColor(bgr, cv2.COLOR_BGR2YUV_I420)
    y = np.ascontiguousarray(i420[:h].reshape(-1))
    u = i420[h:h + h // 4].reshape(h // 2, w // 2)
    v = i420[h + h // 4:].reshape(h // 2, w // 2)
    uv = np.empty((h // 2, w // 2, 2), np.uint8)
    uv[..., 0] = u
    uv[..., 1] = v
    return y, np.ascontiguousarray(uv)


class ObsSharedCam:
    """把 NV12 帧写进 OBS 虚拟摄像头的共享内存队列。

    滤镜侧每帧读取 `read_idx`；连续 10 帧没变化就会退回占位图，
    所以这里用独立线程按固定帧率持续写入，而不是“有新帧才写”。
    """

    def __init__(self, width: int, height: int, fps: int = 30) -> None:
        if width % 2 or height % 2:
            raise ValueError("虚拟摄像头分辨率必须是偶数")
        self.width, self.height = int(width), int(height)
        self.fps = max(1, int(fps))
        self._interval = int(round(10_000_000 / self.fps))
        self._size, self._offsets, self._frame_size = queue_layout(self.width, self.height)
        self._handle = None
        self._base = None
        self._buf = None
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()   # 保护共享内存写入，防止 close() 与 _write() 竞争
        self._latest: np.ndarray | None = None
        self._seq = 0                      # push 计数：用来判断“这一帧是不是新的”
        self._nv12_seq = -1                # 最近一次 NV12 转换对应的序号
        self._nv12: tuple[np.ndarray, np.ndarray] | None = None
        self._blank: np.ndarray | None = None   # 无输入时的占位帧（只分配一次）
        self._run = False
        self._thread: threading.Thread | None = None
        self._closed = False               # close() 已执行标记，保证幂等
        self._writes = 0

    # ------------------------------------------------------------------
    @property
    def frames(self) -> int:
        return self._writes

    def open(self) -> None:
        """创建共享内存并写好头部；同名内存已存在时抛 RuntimeError。"""
        handle = _k32.OpenFileMappingW(_FILE_MAP_READ, False, SHARED_NAME)
        if handle:
            _k32.CloseHandle(handle)
            raise RuntimeError("虚拟摄像头共享内存已被占用（可能另一个程序正在输出）")

        self._handle = _k32.CreateFileMappingW(_INVALID_HANDLE, None, _PAGE_READWRITE,
                                               0, self._size, SHARED_NAME)
        if not self._handle:
            raise RuntimeError(f"创建共享内存失败（错误码 {ctypes.get_last_error()}）")
        ptr = _k32.MapViewOfFile(self._handle, _FILE_MAP_ALL_ACCESS, 0, 0, self._size)
        if not ptr:
            _k32.CloseHandle(self._handle)
            self._handle = None
            raise RuntimeError("映射共享内存失败")
        self._base = ptr
        self._buf = (ctypes.c_ubyte * self._size).from_address(ptr)

        header = struct.pack(_HEADER_FMT, 0, 0, _STATE_STARTING,
                             self._offsets[0], self._offsets[1], self._offsets[2],
                             0, self.width, self.height, self._interval,
                             0, 0, 0, 0, 0, 0, 0, 0)
        ctypes.memmove(ptr, header, _HEADER_SIZE)
        self._state(_STATE_STARTING)
        # 预填一帧灰底，避免消费者刚接到流时看到占位图
        gray = np.full((self.height, self.width, 3), 32, np.uint8)
        self._write(gray, timestamp=0)

    def start(self) -> None:
        self._run = True
        self._thread = threading.Thread(target=self._loop, name="obs-vcam", daemon=True)
        self._thread.start()
        self._state(_STATE_READY)

    def push(self, bgr: np.ndarray) -> None:
        with self._lock:
            self._latest = bgr
            self._seq += 1

    def close(self) -> None:
        # 幂等：多次调用只执行一次真正的清理
        if self._closed:
            return
        self._closed = True
        # 先置停止标记，让 _loop() 退出循环；再取写入锁，等待可能正在进行的 _write() 完成，
        # 然后再解除映射，彻底避免“写入已释放资源”的竞态。
        self._run = False
        with self._write_lock:
            if self._base and self._buf is not None:
                try:
                    self._state(_STATE_STOPPING)
                except Exception as exc:
                    note_swallowed('app/core/vcam.py:ObsSharedCam.close', exc)
            if self._base:
                _k32.UnmapViewOfFile(self._base)
                self._base = None
                self._buf = None
            if self._handle:
                _k32.CloseHandle(self._handle)
                self._handle = None
        th = self._thread
        if th is not None:
            th.join(timeout=2.0)
            self._thread = None

    # ------------------------------------------------------------------
    def _state(self, value: int) -> None:
        if self._buf is not None:
            off = struct.calcsize("<II")
            struct.pack_into("<I", self._buf, off, value)

    def _loop(self) -> None:
        period = 1.0 / self.fps
        next_at = time.perf_counter()
        while self._run:
            with self._lock:
                frame, seq = self._latest, self._seq
            if frame is None:
                if self._blank is None:
                    self._blank = np.full((self.height, self.width, 3), 32, np.uint8)
                # seq=0 是占位帧的固定序号：只在首帧转换，之后直接复用
                self._write(self._blank, timestamp=int(time.time() * 10_000_000), seq=0)
            else:
                # 同一帧按 30fps 重复写时不重复做 resize+cvtColor（每帧 3–5ms）
                self._write(frame, timestamp=int(time.time() * 10_000_000), seq=seq)
            next_at += period
            delay = next_at - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            else:
                next_at = time.perf_counter()

    def _write(self, bgr: np.ndarray, timestamp: int, seq: int | None = None) -> None:
        # 用写入锁保护共享内存访问，与 close() 的解除映射互斥；
        # 检查 _run 确保停止后不再写入已释放资源。
        with self._write_lock:
            if not self._run or self._buf is None or self._closed:
                return
            # 生产者没 push 新帧时（滤镜要求 30fps 持续写），直接复用上一次的 NV12，
            # 省掉 resize + cvtColor。约定：原地修改帧后必须再 push 一次。
            if seq is not None and seq == self._nv12_seq and self._nv12 is not None:
                y, uv = self._nv12
            else:
                h, w = bgr.shape[:2]
                if (w, h) != (self.width, self.height):
                    bgr = cv2.resize(bgr, (self.width, self.height), interpolation=cv2.INTER_AREA)
                y, uv = bgr_to_nv12(bgr)
                self._nv12, self._nv12_seq = (y, uv), seq if seq is not None else -1

            header = struct.unpack_from(_HEADER_FMT, self._buf, 0)
            write_idx = (header[0] + 1) & 0xFFFFFFFF
            idx = write_idx % 3
            off = self._offsets[idx]
            struct.pack_into("<Q", self._buf, off, timestamp)
            ctypes.memmove(self._base + off + _SLOT_HEADER, y.ctypes.data, y.size)
            ctypes.memmove(self._base + off + _SLOT_HEADER + y.size, uv.ctypes.data, uv.size)
            # 只发布 write_idx（header[0]），read_idx（header[1]）由消费者（驱动）维护。
            # 两者同步写同一值会导致消费者永远认为没有新帧。
            struct.pack_into("<I", self._buf, 0, write_idx)
            self._state(_STATE_READY)
            self._writes += 1


def appdata_res_file() -> str:
    import os
    return os.path.join(os.environ.get("APPDATA", ""), "obs-virtualcam.txt")


def publish_default_format(width: int, height: int, fps: int) -> None:
    """写 %APPDATA%\\obs-virtualcam.txt，让滤镜首次枚举就给出正确分辨率。

    格式与 OBS 一致：`宽x高x间隔（100ns）`，例如 1280x720x333333。
    """
    interval = int(round(10_000_000 / max(1, fps)))
    try:
        with open(appdata_res_file(), "w", encoding="ascii") as f:
            f.write(f"{width}x{height}x{interval}")
    except OSError as exc:
        note_swallowed('app/core/vcam.py:262 publish_default_format', exc)


def registered() -> tuple[bool, str]:
    """检查内置滤镜是否已注册（当前用户或机器级均可）。

    注册状态判定会先校验 DLL 完整性（P1-5）：被替换的模块不视为“已就绪”。
    """
    import winreg
    from pathlib import Path

    from .paths import VENDOR_DIR, verify_vendor_assets

    dll = VENDOR_DIR / "obs-virtualcam" / "obs-virtualcam-module64.dll"
    if not dll.exists():
        return False, "缺少内置虚拟摄像头模块（vendor/obs-virtualcam）"
    ok, verify_msg = verify_vendor_assets()
    if not ok:
        return False, verify_msg
    path = ""
    for root, prefix in ((winreg.HKEY_CURRENT_USER, r"Software\Classes"),
                         (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Classes")):
        try:
            with winreg.OpenKey(root,
                                rf"{prefix}\CLSID\{FILTER_GUID}\InprocServer32") as k:
                path = winreg.QueryValueEx(k, "")[0]
            break
        except OSError:
            continue
    if not path:
        return False, "内置虚拟摄像头尚未安装（运行 tools/install_virtualcam.py）"
    if not Path(path).exists():
        return False, "内置虚拟摄像头注册表指向的文件已被移动"
    return True, f"内置虚拟摄像头已就绪（{DEVICE_NAME}，无需 OBS）"


def ensure_registered() -> tuple[bool, str]:
    """首次启动时静默完成当前用户注册（只写 HKCU，不需要管理员）。

    幂等：已注册且路径一致就什么都不做；返回（可用, 中文说明）。
    注册前校验 DLL 哈希，哈希不符时拒绝注册（P1-5）。
    """
    import winreg
    from pathlib import Path

    from .paths import VENDOR_DIR, verify_vendor_assets

    dll = VENDOR_DIR / "obs-virtualcam" / "obs-virtualcam-module64.dll"
    if not dll.exists():
        return False, "缺少内置虚拟摄像头模块（vendor/obs-virtualcam）"
    ok, verify_msg = verify_vendor_assets()
    if not ok:
        return False, verify_msg

    ok, msg = registered()
    if _machine_registered(dll):
        return True, f"内置虚拟摄像头已就绪（{DEVICE_NAME}，系统级注册，无需 OBS）"
    if ok and Path(_registered_path()).resolve() == dll.resolve() and \
            _registered_name() == DEVICE_NAME and _registered_merit() == 0x800001:
        return True, msg

    base = rf"Software\Classes\CLSID\{FILTER_GUID}"
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base) as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, DEVICE_NAME)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base + r"\InprocServer32") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, str(dll))
            winreg.SetValueEx(k, "ThreadingModel", 0, winreg.REG_SZ, "Both")
        inst = rf"Software\Classes\CLSID\{CATEGORY_GUID}\Instance\{FILTER_GUID}"
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, inst) as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, DEVICE_NAME)
            winreg.SetValueEx(k, "FriendlyName", 0, winreg.REG_SZ, DEVICE_NAME)
            winreg.SetValueEx(k, "CLSID", 0, winreg.REG_SZ, FILTER_GUID)
            # 低优先级但可被浏览器/通讯软件枚举；MERIT_DO_NOT_USE 会让部分应用直接跳过
            winreg.SetValueEx(k, "Merit", 0, winreg.REG_DWORD, 0x800001)
    except OSError as exc:
        return False, f"注册内置虚拟摄像头失败：{exc}"
    return True, f"内置虚拟摄像头已注册（{DEVICE_NAME}，无需 OBS）"


def unregister() -> tuple[bool, str]:
    """卸载时移除当前用户（HKCU）写入的 DirectShow 滤镜登记。

    只删除本程序在 ``ensure_registered`` 里创建的 HKCU 键；**绝不触碰 HKLM
    机器级登记**（那可能由 OBS 安装或管理员保留）。键不存在视为已清理。
    注册表删除失败不阻断卸载流程，由调用方记录。
    """
    import winreg

    base = rf"Software\Classes\CLSID\{FILTER_GUID}"
    inst = rf"Software\Classes\CLSID\{CATEGORY_GUID}\Instance\{FILTER_GUID}"
    removed = 0
    try:
        for path in (inst, base + r"\InprocServer32", base):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
                removed += 1
            except FileNotFoundError:
                continue
            except OSError:
                # 子键仍存在时 DeleteKey 会失败；先删子键再删父键已按逆序处理
                continue
        return True, f"已清理当前用户虚拟摄像头登记（{removed} 项）"
    except Exception as exc:  # noqa: BLE001 - 卸载路径需兜底
        return False, f"清理虚拟摄像头登记失败：{exc}"


def _registered_name() -> str:
    import winreg
    try:
        with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                rf"Software\Classes\CLSID\{CATEGORY_GUID}\Instance\{FILTER_GUID}") as k:
            return str(winreg.QueryValueEx(k, "FriendlyName")[0])
    except OSError:
        return ""


def _registered_merit() -> int:
    import winreg
    try:
        with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                rf"Software\Classes\CLSID\{CATEGORY_GUID}\Instance\{FILTER_GUID}") as k:
            return int(winreg.QueryValueEx(k, "Merit")[0])
    except OSError:
        return 0


def _machine_registered(dll) -> bool:
    """机器级（HKLM）已注册且指向同一模块时，不再重复写 HKCU，避免设备重复。"""
    import winreg
    from pathlib import Path
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            rf"SOFTWARE\Classes\CLSID\{FILTER_GUID}\InprocServer32") as k:
            path = Path(winreg.QueryValueEx(k, "")[0])
        return path.resolve() == dll.resolve()
    except (OSError, ValueError):
        return False


def directshow_names() -> list[str]:
    """列出 DirectShow 视频输入设备；用于确认桌面应用能否看到本机摄像头。"""
    try:
        from pygrabber.dshow_graph import FilterGraph
        return [str(n) for n in FilterGraph().get_input_devices()]
    except Exception as exc:
        note_swallowed("app/core/vcam.py:directshow_names", exc, level="warning")
        return []


def _qt_media_names() -> list[str]:
    """DirectShow 枚举不可用时的回退：Qt Multimedia 设备列表（只有名字，没有序号）。"""
    try:
        from PySide6.QtMultimedia import QMediaDevices

        return [str(d.description()) for d in QMediaDevices.videoInputs()]
    except Exception as exc:
        note_swallowed("app/core/vcam.py:_qt_media_names", exc, level="warning")
        return []


def _probe_camera_index(index: int) -> tuple[bool, str]:
    """真实占用探测：打开并读一帧。

    返回 (是否可用, 不可用原因)。原因区分“打不开（不存在/被占用）”
    与“能打开但读不到画面（被其它程序抢占、驱动无输出）”，
    不再把两者混成一句“没有摄像头”。
    """
    cap = None
    try:
        backend = getattr(cv2, "CAP_DSHOW", 0)
        cap = cv2.VideoCapture(int(index), backend) if backend else cv2.VideoCapture(int(index))
        if not cap.isOpened():
            return False, "打不开设备：不存在或已被其它程序占用"
        ok, frame = cap.read()
        if not ok or frame is None:
            return False, "设备可打开但读不到画面：可能被占用或无访问权限"
        return True, ""
    except Exception as exc:
        note_swallowed("app/core/vcam.py:_probe_camera_index", exc, level="warning")
        return False, f"访问失败：{type(exc).__name__}: {exc}"
    finally:
        if cap is not None:
            try:
                cap.release()
            except Exception as exc:
                note_swallowed("app/core/vcam.py:_probe_camera_index.release", exc)


def enumerate_devices(probe: bool = True, max_devices: int = 8) -> list[dict]:
    """统一摄像头设备发现（全仓唯一入口，禁止各处自行拼 VideoCapture 枚举）。

    返回 ``[{"index": int, "name": str, "available": bool, "reason": str}]``：

    - ``available=True`` 表示该序号能真实打开并读到一帧；
    - ``available=False`` 时 ``reason`` 说明是“被占用/无权限/打不开”，
      不能当成“本机没有摄像头”；
    - 只有设备列表本身取不到（无 pygrabber 且 Qt 回退也失败）时才返回空列表，
      失败原因写入 ``error_log``，便于排查。
    """
    names = directshow_names()
    if not names:
        names = _qt_media_names()

    devices: list[dict] = []
    for index, name in enumerate(names[:max_devices]):
        low = str(name).lower()
        if "obs virtual" in low or "hcsp" in low or "虚拟摄像头" in low:
            continue  # 本程序自己的虚拟摄像头不作为采集源
        entry = {"index": index, "name": str(name), "available": False, "reason": ""}
        if probe:
            ok, reason = _probe_camera_index(index)
            entry["available"] = bool(ok)
            entry["reason"] = reason
        else:
            entry["available"] = True
        devices.append(entry)
    return devices


def _registered_path() -> str:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            rf"Software\Classes\CLSID\{FILTER_GUID}\InprocServer32") as k:
            return str(winreg.QueryValueEx(k, "")[0])
    except OSError:
        return ""
