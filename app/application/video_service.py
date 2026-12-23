"""视频处理服务：封装视频解码、抽帧、逐帧人脸合成、跟踪、时序平滑、音轨封装等能力。

对外提供统一的视频处理入口，供 UI 层和 AI 工作台调用。

执行关系（本文件只做编排，不重复实现处理）：
- 真实的逐帧处理、分段、断点续跑、音轨合并、输出校验在
  ``app/core/jobs.py`` 的 ``_Worker._run_video`` 与 ``app/pipeline/video_task.py``
  的 ``VideoTaskState`` 里；
- 所有视频任务统一经 ``JobScheduler`` 排队（单任务串行），本服务提交后立即返回
  任务句柄，进度与最终结果从任务中心读取，不在 GUI 线程里同步阻塞。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from app.core.media import probe
from app.core import audio
from app.core.job_scheduler import JobScheduler
from app.core.jobs import JobOptions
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
        """获取视频和音轨信息：时长、分辨率、帧率、音轨等。

        返回 ``MediaInfo.to_dict()`` 结构，并附带 ``has_audio``（ffprobe 实测）。
        """
        info = probe(video_path)
        if info is None:
            raise ValueError(f"无法解析视频文件：{video_path}")
        data = info.to_dict()
        data["has_audio"] = bool(audio.probe(video_path).get("audio"))
        return data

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
    def submit_swap_video(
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
        only_largest: bool = False,
        start: float = 0.0,
        end: float = 0.0,
        resolution: str = "source",
        resume: bool = False,
    ) -> dict[str, Any]:
        """把视频换脸任务提交到统一任务队列（真实执行器，不在调用线程跑）。

        返回任务句柄：``{"queued": True, "job_id", "status", "output"}``；
        执行进度与结果请从 ``JobScheduler``（任务中心）读取，成功与否以
        ``job.status`` 与输出文件真实验证为准。
        """
        src = Path(source_path)
        if not source_path or not src.is_file():
            return {"queued": False, "reason": f"来源照片不存在：{source_path}"}
        target = Path(target_video_path)
        if not target_video_path or not target.is_file():
            return {"queued": False, "reason": f"目标视频不存在：{target_video_path}"}
        if not output_path:
            return {"queued": False, "reason": "没有指定输出路径"}

        info = probe(str(target))
        if info is None or info.kind != "video":
            return {"queued": False, "reason": "目标素材不是可用视频"}

        models = self.check_models_ready()
        if not models["ready"]:
            reasons = "；".join(
                f"{name}：{item['reason']}" for name, item in models.items()
                if isinstance(item, dict) and not item.get("ready"))
            return {"queued": False, "reason": f"模型未就绪（{reasons}）"}

        out = Path(output_path)
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return {"queued": False, "reason": f"输出目录不可用：{exc}"}

        payload = {
            "source": str(src),
            "source_box": source_box,
            "target": str(target),
            "out": str(out),
            "engine": engine_registry.engine(),
        }
        if model_version:
            payload["model_version"] = model_version
        opts = JobOptions(
            start=float(start or 0.0),
            end=float(end or 0.0),
            resolution=resolution,
            fps_mode="source",
            keep_audio=bool(keep_audio),
            engine_mode="inswapper",
            restore=bool(restore),
            swap_all=not bool(only_largest),
            color=bool(color),
            feather=float(feather),
            resume=bool(resume),
        )
        job = self.scheduler.submit(
            title=f"视频换脸 · {target.name}",
            kind="video",
            payload=payload,
            opts=opts,
        )
        return {
            "queued": True,
            "job_id": job.id,
            "status": job.status,
            "output": str(out),
            "duration": info.duration,
        }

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
        """兼容旧签名的视频合成入口（异步提交，语义同 ``submit_swap_video``）。

        注意：这是**提交**而不是等待完成——视频逐帧处理耗时长，任何同步等待都会
        卡死 GUI 线程。``progress_callback`` 仅为兼容保留，进度请订阅任务中心信号。
        """
        result = self.submit_swap_video(
            source_path=source_path,
            target_video_path=target_video_path,
            output_path=output_path,
            source_box=source_box,
            restore=restore,
            color=color,
            feather=feather,
            keep_audio=keep_audio,
            model_version=model_version,
        )
        if progress_callback is not None:
            try:
                progress_callback(0, "已提交到任务队列")
            except Exception:
                pass
        return result

    # ------------------------------------------------------------------
    # 导出验证
    # ------------------------------------------------------------------
    def verify_output(self, output_path: str) -> dict[str, Any]:
        """验证导出的视频文件：是否存在、可解码、时长、帧率、音轨、文件大小。"""
        info = probe(output_path)
        if info is None:
            return {"valid": False, "reason": "输出文件无法解码或不存在"}
        if info.kind != "video":
            return {"valid": False, "reason": "输出不是视频文件"}
        audio_info = audio.probe(output_path)
        try:
            size = Path(output_path).stat().st_size
        except OSError:
            size = 0
        return {
            "valid": True,
            "duration": info.duration,
            "fps": info.fps,
            "width": info.width,
            "height": info.height,
            "frames": info.frames,
            "has_audio": bool(audio_info.get("audio")),
            "size": size,
        }
