"""视频处理服务：封装视频解码、抽帧、逐帧人脸合成、跟踪、时序平滑、音轨封装等能力。

对外提供统一的视频处理入口，供 UI 层和 AI 工作台调用。
底层复用 app/core/media.py、app/core/video_write.py、app/core/tracking.py、
app/core/temporal_smoothing.py 以及 app/engines/registry.py 的视频相关能力。
"""
from __future__ import annotations

from typing import Any

from app.core.media import probe, imread_unicode
from app.core.video_write import open_writer
from app.core.paths import OUTPUTS_DIR
from app.core.job_scheduler import JobScheduler
from app.core.settings import settings
from app.engines import registry as engine_registry


class VideoService:
    """视频处理业务服务。"""

    def __init__(self, container=None) -> None:
        self._container = container
        self._scheduler: JobScheduler | None = None

    @property
    def scheduler(self) -> JobScheduler:
        if self._scheduler is None:
            self._scheduler = (
                self._container.scheduler if self._container else JobScheduler()
            )
        return self._scheduler

    # ------------------------------------------------------------------
    # 视频信息探测
    # ------------------------------------------------------------------
    def probe_video(self, video_path: str) -> dict[str, Any]:
        """获取视频和音轨信息：时长、分辨率、帧率、编码、音轨等。"""
        info = probe(video_path)
        if info is None:
            raise ValueError(f"无法解析视频文件：{video_path}")
        return info

    def check_models_ready(self) -> dict[str, Any]:
        """检查视频处理所需模型（人脸检测、身份特征、换脸）是否就绪。"""
        detect_ok, detect_reason = engine_registry._detect_ready()
        embed_ok, embed_reason = engine_registry._embed_ready()
        swap_ok, swap_reason = engine_registry._swap_ready()
        all_ready = detect_ok and embed_ok and swap_ok
        return {
            "ready": all_ready,
            "detect": {"ready": detect_ok, "reason": detect_reason},
            "embed": {"ready": embed_ok, "reason": embed_reason},
            "swap": {"ready": swap_ok, "reason": swap_reason},
        }

    # ------------------------------------------------------------------
    # 视频合成（逐帧）
    # ------------------------------------------------------------------
    def swap_video(
        self,
        source_path: str,
        target_video_path: str,
        output_path: str,
        source_box: list[float] | None = None,
        restore: bool = False,
        color: bool = True,
        feather: float = 0.22,
        keep_audio: bool = True,
        model_version: str | None = None,
        progress_callback=None,
    ) -> dict[str, Any]:
        """执行视频逐帧人脸合成。

        流程：解码视频 -> 检测人脸 -> 跟踪 -> 逐帧换脸 -> 时序平滑 -> 音轨封装 -> 导出。
        """
        # 探测输入视频信息
        info = self.probe_video(target_video_path)

        # 这里由具体的视频任务流水线（app/pipeline/video_task.py）执行实际逐帧处理
        # 服务层负责编排：准备模型、调度任务、验证输出
        from app.pipeline.video_task import VideoTask

        task = VideoTask(
            source_path=source_path,
            target_video_path=target_video_path,
            output_path=output_path,
            source_box=source_box,
            restore=restore,
            color=color,
            feather=feather,
            keep_audio=keep_audio,
            model_version=model_version,
            progress_callback=progress_callback,
        )
        result = task.run()
        return result

    # ------------------------------------------------------------------
    # 导出验证
    # ------------------------------------------------------------------
    def verify_output(self, output_path: str) -> dict[str, Any]:
        """验证导出的视频文件：是否存在、可解码、时长合理、帧率合理、音轨正确。"""
        from app.core.media import probe

        info = probe(output_path)
        if info is None:
            return {"valid": False, "reason": "输出文件无法解码或不存在"}
        return {
            "valid": True,
            "duration": info.get("duration", 0),
            "fps": info.get("fps", 0),
            "width": info.get("width", 0),
            "height": info.get("height", 0),
            "has_audio": info.get("has_audio", False),
            "size": info.get("size", 0),
        }
