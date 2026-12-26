"""图片处理服务：封装人脸检测、身份特征、人脸交换、融合、修复、质量评估等能力。

对外提供统一的图片处理入口，供 UI 层和 AI 工作台调用。
底层复用 app/engines/registry.py 的注册表引擎，避免重复实现。
"""
from __future__ import annotations

from typing import Any

import numpy as np

from app.engines import registry as engine_registry
from app.core.job_scheduler import JobScheduler
from app.core.media import imread_unicode, imwrite_unicode
from app.core.paths import OUTPUTS_DIR
from app.core.settings import settings
from app.core.error_log import note_swallowed


class ImageService:
    """图片处理业务服务。

    对外提供统一的图片处理入口，供 UI 层和 AI 工作台调用。
    底层复用 app/engines/registry.py 的注册表引擎，避免重复实现。
    """

    def __init__(self, container=None) -> None:
        self._container = container
        self._scheduler: JobScheduler | None = None
        self._engine = None  # 懒加载：首次使用时由 engine_registry.engine() 创建

    @property
    def scheduler(self) -> JobScheduler:
        if self._scheduler is None:
            self._scheduler = (
                self._container.scheduler if self._container else JobScheduler()
            )
        return self._scheduler

    # ------------------------------------------------------------------
    # 预热与状态
    # ------------------------------------------------------------------
    def _get_engine(self):
        """懒加载换脸引擎单例。"""
        if self._engine is None:
            self._engine = engine_registry.engine()
        return self._engine

    @property
    def engine(self):
        """底层换脸引擎（``SwapEngine``）。

        UI 与页面控制器需要 ``engine.status`` / ``prepare_source`` / ``refresh``
        等引擎能力时必须从这里取，不能再把 ImageService 当成引擎使用。
        """
        return self._get_engine()

    def _engine_status(self):
        return getattr(self._get_engine(), "status", None)

    def swap_ready(self) -> dict[str, Any]:
        """换脸能力是否就绪：真实读取引擎状态，不做恒真返回。

        返回结构固定包含：
        - ``ready`` / ``swap_ready``：bool，两者语义一致（同一状态的两个别名）；
        - ``reason``：未就绪时的中文原因（就绪时为空串）；
        - ``detail`` / ``backend`` / ``device`` / ``provider`` / ``label``：状态细节。
        """
        try:
            st = self._engine_status()
        except Exception as exc:
            note_swallowed("app/application/image_service.py:swap_ready", exc,
                           level="warning")
            return {
                "ready": False, "swap_ready": False, "reason": "",
                "detail": f"换脸引擎状态查询失败：{type(exc).__name__}: {exc}",
                "backend": "", "device": "", "provider": "", "label": "",
            }
        if st is None:
            return {
                "ready": False, "swap_ready": False, "reason": "换脸引擎未初始化",
                "detail": "换脸引擎未初始化", "backend": "", "device": "",
                "provider": "", "label": "",
            }
        ready = bool(getattr(st, "swap_ready", False))
        detail = getattr(st, "detail", "") or ""
        reason = "" if ready else (detail or getattr(st, "reason", "") or "换脸模型未就绪")
        return {
            "ready": ready,
            "swap_ready": ready,
            "reason": reason,
            "detail": detail,
            "backend": getattr(st, "backend", ""),
            "device": getattr(st, "device", ""),
            "provider": getattr(st, "provider", ""),
            "label": getattr(st, "label", ""),
        }

    def prewarm(self, include_restore: bool = False) -> bool:
        """预热模型Session，完成后回主线程更新状态栏。

        Args:
            include_restore: 是否包括恢复模型

        Returns:
            是否预热成功
        """
        try:
            eng = self._get_engine()
            ok = bool(eng.prewarm(include_restore=include_restore))
            detail = "" if ok else (eng.status.detail or "未知原因")
            return ok
        except Exception:
            return False

    def status(self) -> dict[str, Any]:
        """返回换脸引擎当前状态。

        Returns:
            包含 backend, swap_ready, ready, device, provider, reason, detail, label 的字典
        """
        info = self.swap_ready()
        return {
            "backend": info["backend"],
            "swap_ready": info["swap_ready"],
            "ready": info["ready"],
            "device": info["device"],
            "provider": info["provider"],
            "reason": info["reason"],
            "detail": info["detail"] or info["reason"],
            "label": info["label"],
        }

    # ------------------------------------------------------------------
    # 单图处理
    # ------------------------------------------------------------------
    def detect_faces(self, image_path: str, max_side: int = 1280) -> dict[str, Any]:
        """检测图片中所有人脸。"""
        img = imread_unicode(image_path)
        if img is None:
            raise ValueError(f"无法读取图片：{image_path}")
        result = engine_registry._detect(img, max_side=max_side)
        return result

    def embed_identity(
        self,
        image_path: str,
        box: list[float] | None = None,
    ) -> dict[str, Any]:
        """提取人脸身份特征，并评估素材可用性。"""
        img = imread_unicode(image_path)
        if img is None:
            raise ValueError(f"无法读取图片：{image_path}")
        result = engine_registry._embed(img, box=box)
        return result

    def swap_faces(
        self,
        source_path: str,
        target_path: str,
        source_box: list[float] | None = None,
        target_boxes: list[list[float]] | None = None,
        restore: bool = False,
        color: bool = True,
        feather: float = 0.22,
        only_largest: bool = False,
        model_version: str | None = None,
    ) -> dict[str, Any]:
        """执行单张图片人脸交换。

        流程：检测来源人脸 -> 提取身份特征 -> 检测目标人脸 -> 模型交换 -> 融合 -> 输出。
        """
        source_img = imread_unicode(source_path)
        if source_img is None:
            raise ValueError(f"无法读取来源图片：{source_path}")
        target_img = imread_unicode(target_path)
        if target_img is None:
            raise ValueError(f"无法读取目标图片：{target_path}")

        # 将目标图片按批次处理（单张图片视为一帧）
        frames = [target_img]
        targets = [target_boxes] if target_boxes else None

        result = engine_registry._swap(
            frame=target_img,
            source_path=source_path,
            source_box=source_box,
            targets=targets,
            restore=restore,
            color=color,
            feather=feather,
            only_largest=only_largest,
            model_version=model_version,
        )
        return result

    def restore_faces(
        self,
        image_path: str,
        strength: float = 1.0,
        usm: bool = False,
        model_version: str | None = None,
    ) -> dict[str, Any]:
        """人脸画质修复。"""
        img = imread_unicode(image_path)
        if img is None:
            raise ValueError(f"无法读取图片：{image_path}")
        result = engine_registry._restore(
            img, strength=strength, usm=usm, model_version=model_version
        )
        return result

    def blend_fusion(
        self,
        before_path: str,
        after_path: str,
        box: list[float] | None = None,
        color: bool = True,
        feather: float = 0.22,
    ) -> dict[str, Any]:
        """画面融合：颜色/光照匹配 + 羽化。"""
        before = imread_unicode(before_path)
        after = imread_unicode(after_path)
        if before is None:
            raise ValueError(f"无法读取图片：{before_path}")
        if after is None:
            raise ValueError(f"无法读取图片：{after_path}")
        result = engine_registry._blend(
            before, after, box=box, color=color, feather=feather
        )
        return result

    def evaluate_quality(
        self,
        image_path: str,
        source_path: str,
        source_box: list[float] | None = None,
        threshold: float = 0.45,
        before_path: str | None = None,
    ) -> dict[str, Any]:
        """换脸后质量评估。"""
        img = imread_unicode(image_path)
        if img is None:
            raise ValueError(f"无法读取图片：{image_path}")
        before = imread_unicode(before_path) if before_path else None
        result = engine_registry._evaluate(
            img,
            source_path=source_path,
            source_box=source_box,
            threshold=threshold,
            before=before,
        )
        return result

    # ------------------------------------------------------------------
    # 导出
    # ------------------------------------------------------------------
    def export_image(
        self,
        image: np.ndarray,
        output_path: str,
        fmt: str = "jpg",
        quality: int = 95,
    ) -> bool:
        """导出处理后的图片到指定路径。"""
        try:
            return imwrite_unicode(output_path, image)
        except Exception:
            return False

