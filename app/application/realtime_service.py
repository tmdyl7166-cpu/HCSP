"""实时处理服务：封装摄像头管理、实时人脸检测、跟踪、交换、时序平滑、虚拟摄像头输出等能力。

对外提供统一的实时处理入口，供 UI 层调用。
底层复用 app/core/realtime.py、app/core/vcam.py、app/core/tracking.py、
app/core/temporal_smoothing.py 以及 app/engines/registry.py 的实时相关能力。
"""
from __future__ import annotations

from typing import Any, Optional

from app.core.job_scheduler import JobScheduler
from app.core.settings import settings
from app.engines import registry as engine_registry


class RealtimeService:
    """实时处理业务服务。"""

    def __init__(self, container=None) -> None:
        self._container = container
        self._scheduler: JobScheduler | None = None
        self._camera = None
        self._vcam = None
        self._running = False

    @property
    def scheduler(self) -> JobScheduler:
        if self._scheduler is None:
            self._scheduler = (
                self._container.scheduler if self._container else JobScheduler()
            )
        return self._scheduler

    # ------------------------------------------------------------------
    # 摄像头管理
    # ------------------------------------------------------------------
    def enumerate_cameras(self) -> list[dict[str, Any]]:
        """列出系统可用的摄像头设备。"""
        try:
            from app.core import vcam

            devices = vcam.enumerate_devices()
            return devices if isinstance(devices, list) else []
        except Exception:
            return []

    def open_camera(
        self,
        device_index: int = 0,
        width: int = 1280,
        height: int = 720,
        fps: int = 30,
        mirror: bool = True,
    ) -> dict[str, Any]:
        """打开摄像头并开始实时采集。"""
        try:
            from app.core import realtime

            self._camera = realtime.CameraCapture(
                device_index=device_index,
                width=width,
                height=height,
                fps=fps,
                mirror=mirror,
            )
            ok = self._camera.open()
            self._running = bool(ok)
            return {
                "opened": self._running,
                "device_index": device_index,
                "width": width,
                "height": height,
                "fps": fps,
                "mirror": mirror,
            }
        except Exception as exc:
            return {"opened": False, "error": str(exc)}

    def close_camera(self) -> None:
        """关闭摄像头并释放资源。"""
        self._running = False
        if self._camera is not None:
            try:
                self._camera.close()
            except Exception:
                pass
            self._camera = None

    # ------------------------------------------------------------------
    # 实时合成
    # ------------------------------------------------------------------
    def start_processing(
        self,
        source_path: str,
        model_version: str | None = None,
    ) -> dict[str, Any]:
        """开始实时人脸交换处理。"""
        if not self._running:
            return {"started": False, "reason": "摄像头未打开"}

        # 检查模型就绪
        swap_ok, swap_reason = engine_registry._swap_ready()
        detect_ok, detect_reason = engine_registry._detect_ready()
        if not swap_ok or not detect_ok:
            return {
                "started": False,
                "reason": f"模型未就绪：{detect_reason} {swap_reason}",
            }

        try:
            from app.core import realtime

            self._processor = realtime.RealtimeProcessor(
                source_path=source_path,
                camera=self._camera,
                model_version=model_version,
            )
            self._processor.start()
            return {"started": True}
        except Exception as exc:
            return {"started": False, "error": str(exc)}

    def stop_processing(self) -> None:
        """停止实时处理。"""
        if self._processor is not None:
            try:
                self._processor.stop()
            except Exception:
                pass
            self._processor = None

    # ------------------------------------------------------------------
    # 虚拟摄像头
    # ------------------------------------------------------------------
    def start_virtual_camera(self) -> dict[str, Any]:
        """启动虚拟摄像头，向其他软件输出合成画面。"""
        try:
            from app.core import vcam

            ok, msg = vcam.ensure_registered()
            if ok:
                vcam.start()
                return {"started": True, "device": "OBS Virtual Camera"}
            return {"started": False, "reason": msg}
        except Exception as exc:
            return {"started": False, "error": str(exc)}

    def stop_virtual_camera(self) -> None:
        """停止虚拟摄像头。"""
        try:
            from app.core import vcam

            vcam.stop()
        except Exception:
            pass

    def get_stats(self) -> dict[str, Any]:
        """获取实时处理统计：输入 FPS、推理 FPS、输出 FPS、延迟、队列大小等。"""
        stats: dict[str, Any] = {
            "input_fps": 0.0,
            "inference_fps": 0.0,
            "output_fps": 0.0,
            "latency_ms": 0.0,
            "queue_size": 0,
            "face_count": 0,
            "tracking": "idle",
            "model": "",
            "cpu": 0.0,
            "memory": 0.0,
        }
        if self._processor is not None:
            try:
                proc_stats = self._processor.stats()
                if isinstance(proc_stats, dict):
                    stats.update(proc_stats)
            except Exception:
                pass
        return stats

    def shutdown(self) -> None:
        """释放所有实时处理资源。"""
        self.stop_processing()
        self.close_camera()
        self.stop_virtual_camera()
        self._running = False
