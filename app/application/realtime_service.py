"""实时处理服务：封装摄像头管理、实时人脸检测、跟踪、交换、时序平滑、虚拟摄像头输出。

对外提供统一的实时处理入口，供 UI 层与 AI 工作台调用。
底层复用现有真实实现，不在服务层重复造采集/换脸：
- ``app/core/realtime.py``：CameraCapture（采集）、LiveSwapper（实时换脸线程）、
  VirtualCamera（虚拟摄像头输出）；
- ``app/core/vcam.py``：设备枚举 ``enumerate_devices`` 与虚拟摄像头注册状态；
- ``app/engines/registry.py``：统一换脸引擎与就绪状态。

本服务只做编排与状态聚合，任何失败都返回可读原因（不返回“假成功”）。
"""
from __future__ import annotations

from typing import Any, Optional

from app.core.job_scheduler import JobScheduler
from app.core.error_log import note_swallowed
from app.engines import registry as engine_registry


class RealtimeService:
    """实时处理业务服务。"""

    def __init__(self, container=None) -> None:
        self._container = container
        self._scheduler: JobScheduler | None = None
        self._capture = None            # realtime.CameraCapture
        self._live = None               # realtime.LiveSwapper
        self._virtual = None            # realtime.VirtualCamera
        self._source = None             # swap.SourceFace
        self._last_faces = 0
        self._last_error = ""
        self._running = False

    @property
    def scheduler(self) -> JobScheduler:
        if self._scheduler is None:
            self._scheduler = (
                self._container.scheduler if self._container else JobScheduler()
            )
        return self._scheduler

    @property
    def last_error(self) -> str:
        return self._last_error

    # ------------------------------------------------------------------
    # 摄像头枚举
    # ------------------------------------------------------------------
    def enumerate_cameras(self) -> list[dict[str, Any]]:
        """列出系统摄像头设备（含可用性与不可用原因）。

        返回项结构：``{"index", "name", "available", "reason"}``。
        枚举本身失败时返回空列表，并把原因记到 ``last_error`` 与 error_log，
        不再静默吞掉异常。
        """
        try:
            from app.core import vcam

            devices = vcam.enumerate_devices()
        except Exception as exc:
            self._last_error = f"摄像头枚举失败：{type(exc).__name__}: {exc}"
            note_swallowed("app/application/realtime_service.py:enumerate_cameras",
                           exc, level="warning")
            return []
        if not isinstance(devices, list):
            self._last_error = "摄像头枚举返回了非列表结果"
            note_swallowed("app/application/realtime_service.py:enumerate_cameras",
                           self._last_error, level="warning")
            return []
        self._last_error = ""
        return devices

    def camera_report(self) -> dict[str, Any]:
        """区分“没有设备 / 设备被占用 / 访问失败”，供界面直接展示。"""
        devices = self.enumerate_cameras()
        usable = [d for d in devices if d.get("available")]
        if usable:
            message = f"检测到 {len(usable)} 个可用摄像头"
        elif devices:
            reasons = "；".join(
                f"{d.get('name')}：{d.get('reason') or '不可用'}" for d in devices[:3])
            message = f"检测到 {len(devices)} 个设备，但都打不开（{reasons}）"
        elif self._last_error:
            message = self._last_error
        else:
            message = "本机没有检测到摄像头"
        return {
            "count": len(devices),
            "available": len(usable),
            "devices": devices,
            "message": message,
            "error": self._last_error,
        }

    # ------------------------------------------------------------------
    # 摄像头打开 / 关闭
    # ------------------------------------------------------------------
    def open_camera(
        self,
        device_index: int = 0,
        width: int = 1280,
        height: int = 720,
        fps: int = 30,
        mirror: bool = True,
    ) -> dict[str, Any]:
        """打开真实摄像头。返回的是协商后的真实参数，不是请求参数。"""
        self.close_camera()
        try:
            from app.core.realtime import CameraCapture

            capture = CameraCapture(
                device_index=device_index,
                width=width,
                height=height,
                fps=fps,
                mirror=mirror,
            )
            if not capture.open():
                self._last_error = capture.last_error or "摄像头打开失败"
                return {
                    "opened": False,
                    "device_index": device_index,
                    "reason": self._last_error,
                }
        except Exception as exc:
            self._last_error = f"打开摄像头异常：{type(exc).__name__}: {exc}"
            note_swallowed("app/application/realtime_service.py:open_camera",
                           exc, level="warning")
            return {"opened": False, "device_index": device_index,
                    "reason": self._last_error}

        self._capture = capture
        actual = capture.actual
        self._last_error = ""
        return {
            "opened": True,
            "device_index": device_index,
            "width": actual["width"],
            "height": actual["height"],
            "fps": actual["fps"],
            "mirror": mirror,
            "reason": "",
        }

    def grab_frame(self):
        """从摄像头读一帧原始画面；失败返回 None 并记录原因。"""
        if self._capture is None:
            self._last_error = "摄像头未打开"
            return None
        frame = self._capture.read()
        if frame is None:
            self._last_error = self._capture.last_error or "读取摄像头画面失败"
        return frame

    def close_camera(self) -> None:
        """停止实时处理并释放摄像头（先停处理线程，再放设备）。"""
        self.stop_processing()
        capture, self._capture = self._capture, None
        if capture is not None:
            try:
                capture.close()
            except Exception as exc:
                note_swallowed("app/application/realtime_service.py:close_camera",
                               exc, level="warning")
        self._running = False

    # ------------------------------------------------------------------
    # 实时合成
    # ------------------------------------------------------------------
    def start_processing(
        self,
        source_path: str,
        model_version: str | None = None,
        color: bool = True,
        feather: float = 0.22,
        only_largest: bool = True,
    ) -> dict[str, Any]:
        """启动实时换脸：真实引擎 + LiveSwapper 线程。"""
        if self._capture is None:
            return {"started": False, "reason": "摄像头未打开"}
        if self._live is not None:
            return {"started": True, "reason": "实时处理已在运行", "source": source_path}

        swap_ok, swap_reason = engine_registry._swap_ready()
        detect_ok, detect_reason = engine_registry._detect_ready()
        if not swap_ok or not detect_ok:
            return {
                "started": False,
                "reason": f"模型未就绪：{detect_reason or swap_reason}",
            }

        try:
            from app.core.realtime import LiveSwapper

            engine = engine_registry.engine()
            if model_version:
                engine.set_restore_version(model_version)
            source = engine.prepare_source(source_path)
            if source is None:
                return {"started": False,
                        "reason": "来源照片里没有检测到可用人脸"}
            live = LiveSwapper(engine)
            live.set_options(restore=False, color=color, feather=feather,
                             only_largest=only_largest)
            live.set_source(source)
            live.start()
        except Exception as exc:
            self._last_error = f"启动实时处理失败：{type(exc).__name__}: {exc}"
            note_swallowed("app/application/realtime_service.py:start_processing",
                           exc, level="warning")
            return {"started": False, "reason": self._last_error}

        self._live = live
        self._source = source
        self._running = True
        self._last_error = ""
        return {"started": True, "source": source_path, "reason": ""}

    def process_frame(
        self,
        frame=None,
        push_to_virtual: bool = False,
    ) -> dict[str, Any]:
        """处理一帧：没有传帧时从摄像头读；返回真实结果与延迟。

        返回 ``{"ok", "frame", "processed", "faces", "latency_ms", "reason"}``：
        - ``processed=False`` 表示这一帧还在处理中（返回原帧），不是“假成功”。
        """
        if frame is None:
            frame = self.grab_frame()
        if frame is None:
            return {"ok": False, "frame": None, "processed": False, "faces": 0,
                    "latency_ms": 0.0, "reason": self._last_error or "没有画面"}
        if self._live is None:
            return {"ok": True, "frame": frame, "processed": False, "faces": 0,
                    "latency_ms": 0.0, "reason": "实时处理未启动"}

        self._live.submit(frame)
        got = self._live.poll()
        if got is None:
            out, faces, latency = frame, 0, 0.0
            processed = False
        else:
            out, faces, latency = got
            processed = True
            self._last_faces = int(faces or 0)

        err = self._live.pop_error()
        if push_to_virtual and self._virtual is not None:
            self._virtual.send(out)

        return {
            "ok": True,
            "frame": out,
            "processed": processed,
            "faces": self._last_faces,
            "latency_ms": round(float(latency or 0.0), 2),
            "reason": err,
        }

    def stop_processing(self) -> None:
        """停止实时处理线程并释放跟踪状态。"""
        live, self._live = self._live, None
        self._source = None
        self._running = False
        if live is not None:
            try:
                live.stop()
                live.deleteLater()
            except Exception as exc:
                note_swallowed("app/application/realtime_service.py:stop_processing",
                               exc, level="warning")

    # ------------------------------------------------------------------
    # 虚拟摄像头
    # ------------------------------------------------------------------
    def start_virtual_camera(
        self,
        width: int = 1280,
        height: int = 720,
        fps: int = 30,
    ) -> dict[str, Any]:
        """启动虚拟摄像头输出（内置 OBS 滤镜或 OBS 后端）。"""
        try:
            from app.core.realtime import VirtualCamera

            camera = self._virtual or VirtualCamera()
            ok, msg = camera.start(width, height, fps)
        except Exception as exc:
            self._last_error = f"启动虚拟摄像头异常：{type(exc).__name__}: {exc}"
            note_swallowed("app/application/realtime_service.py:start_virtual_camera",
                           exc, level="warning")
            return {"started": False, "reason": self._last_error}
        if not ok:
            self._last_error = msg
            return {"started": False, "reason": msg}
        self._virtual = camera
        self._last_error = ""
        return {
            "started": True,
            "device": camera.device,
            "backend": camera.backend,
            "width": camera.width,
            "height": camera.height,
            "fps": camera.fps,
            "reason": msg,
        }

    def send_to_virtual_camera(self, frame) -> bool:
        """把一帧推给虚拟摄像头；未启动时返回 False（不装作推流成功）。"""
        if self._virtual is None or frame is None:
            return False
        return bool(self._virtual.send(frame))

    def stop_virtual_camera(self) -> None:
        """停止虚拟摄像头输出。"""
        camera, self._virtual = self._virtual, None
        if camera is not None:
            try:
                camera.stop()
            except Exception as exc:
                note_swallowed("app/application/realtime_service.py:stop_virtual_camera",
                               exc, level="warning")

    # ------------------------------------------------------------------
    # 统计与生命周期
    # ------------------------------------------------------------------
    def get_stats(self) -> dict[str, Any]:
        """实时统计：真实采样值，没有运行时保持 0，不编造帧率。"""
        stats: dict[str, Any] = {
            "running": bool(self._running),
            "tracking": "running" if self._live is not None else "idle",
            "face_count": int(self._last_faces),
            "input_fps": 0.0,
            "inference_fps": 0.0,
            "latency_ms": 0.0,
            "avg_ms": 0.0,
            "p95_ms": 0.0,
            "frames_processed": 0,
            "camera_frames": 0,
            "queue": {},
            "swap_ms": 0.0,
            "blend_ms": 0.0,
            "frames_output": 0,
            "virtual_frames": 0,
            "virtual_push_ms": 0.0,
            "virtual_active": bool(self._virtual is not None and self._virtual.active),
        }
        if self._capture is not None:
            stats["camera_frames"] = int(self._capture.frames_read)
        if self._live is not None:
            try:
                perf = self._live.performance_stats()
            except Exception as exc:
                note_swallowed("app/application/realtime_service.py:get_stats",
                               exc, level="warning")
            else:
                if isinstance(perf, dict):
                    stats.update({
                        "inference_fps": float(perf.get("fps", 0.0) or 0.0),
                        "latency_ms": float(perf.get("last_ms", 0.0) or 0.0),
                        "avg_ms": float(perf.get("avg_ms", 0.0) or 0.0),
                        "p95_ms": float(perf.get("p95_ms", 0.0) or 0.0),
                        "frames_processed": int(perf.get("frames_processed", 0) or 0),
                        "frames_output": int(perf.get("frames_output", 0) or 0),
                        "swap_ms": float(perf.get("swap_ms", 0.0) or 0.0),
                        "blend_ms": float(perf.get("blend_ms", 0.0) or 0.0),
                        "queue": dict(perf.get("queue") or {}),
                    })
        if self._virtual is not None:
            try:
                stats["virtual_frames"] = int(self._virtual.frames)
                stats["virtual_push_ms"] = float(self._virtual.push_ms)
            except Exception as exc:
                note_swallowed("app/application/realtime_service.py:get_stats",
                               exc, level="warning")
        return stats

    def shutdown(self) -> None:
        """释放所有实时处理资源。"""
        self.close_camera()
        self.stop_virtual_camera()
        self._running = False
