"""AI 工作台（v6.3.1）：自然语言创作流程编排。

流程（与界面“AI 工作台”一致）::

    素材导入 → 素材分析 → 用户需求解析 → 方案规划 → 用户确认
    → 任务执行 → 质量检查 → 自动返工 → 结果交付

设计边界（不重复造轮子）：
- 素材分析 / 方案规划 / 执行 / 质量评估都复用既有模块
  （``assistant.analyze_source``、``assistant.preview_plan``、
  ``assistant.run_image`` / ``run_video``、``pipeline.shot_plan``、
  ``ai.generative``）；本模块只负责**流程编排、状态与项目持久化**；
- 执行器、分析器、生成式服务都可以注入（默认走上面的真实实现），
  因此测试与集成验证可以用假引擎跑通完整链路，不需要真实模型/GPU；
- **生成式与传统换脸严格区分**：每个镜头带 ``capability``，
  生成式镜头的服务不可用时状态为 ``blocked`` 且写明原因，
  **绝不**把换脸结果伪装成生成结果；
- 多张参考照片、图片 + 视频混合素材、多镜头：每个镜头独立保存
  需求、参数、质量、返工与失败原因；已完成的镜头不会重复执行；
- 失败后可 ``replan()`` 重新规划（只改失败/被阻塞镜头），支持中断后
  ``resume()`` 继续；项目可 ``save()/load()``，报告随项目保留。
"""
from __future__ import annotations

import contextlib
import copy
import inspect
import json
import os
import shutil
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..core.atomic import replace_with_retry
from ..core.secret_store import redact_secrets
from ..pipeline.shot_plan import ShotPlan

APP_CAPS = ("swap_faces", "generative_image", "generative_video")

IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff")
VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v")

CAP_SWAP = "swap_faces"
CAP_GEN_IMAGE = "generative_image"
CAP_GEN_VIDEO = "generative_video"
CAP_LABELS = {CAP_SWAP: "传统换脸", CAP_GEN_IMAGE: "生成式图片",
              CAP_GEN_VIDEO: "生成式视频"}
STAGE_LABELS = {
    "import": "素材导入", "analyze": "素材分析", "plan": "方案规划",
    "confirm": "等待用户确认", "execute": "任务执行", "quality": "质量检查",
    "rework": "自动返工", "deliver": "结果交付", "replan": "重新规划",
    "blocked": "等待处理（存在未解决项）",
    "cancelled": "已取消",
    "save_failed": "项目状态保存失败",
}
SHOT_STATUS_LABELS = {
    "pending": "待执行", "running": "执行中", "done": "已完成",
    "failed": "失败", "blocked": "不可用（能力未就绪）", "skipped": "已跳过",
    "cancelled": "已取消", "interrupted": "执行中断", "save_failed": "状态保存失败",
}


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _kind_of(path: str | Path) -> str:
    ext = Path(str(path)).suffix.lower()
    if ext in VIDEO_EXTS:
        return "video"
    if ext in IMAGE_EXTS:
        return "image"
    return ""


@dataclass
class ReferenceMaterial:
    """参考照片 / 参考视频（支持多张，按顺序保存，第一张为默认来源）。"""

    path: str
    kind: str = "image"
    ok: bool = False
    faces: int = 0
    suitable: bool = False
    tips: list[str] = field(default_factory=list)
    summary: str = ""
    error: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class TargetMaterial:
    """目标素材：图片或视频（可混合导入）。"""

    path: str
    kind: str = "video"
    width: int = 0
    height: int = 0
    frames: int = 0
    fps: float = 25.0
    duration: float = 0.0
    persons: int = 0
    summary: str = ""
    error: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class ShotSpec:
    """一个镜头的完整需求、参数与执行结果（每个镜头独立保存）。"""

    id: str
    index: int
    target: str
    kind: str = "video"                       # image | video
    start_frame: int = 0
    end_frame: int = 0
    requirement: str = ""
    params: dict = field(default_factory=dict)
    capability: str = CAP_SWAP
    status: str = "pending"                   # pending|running|done|failed|blocked|cancelled|interrupted|save_failed
    attempts: int = 0
    rework_count: int = 0
    replan_round: int = 0
    output: str = ""
    report: str = ""
    quality: dict = field(default_factory=dict)
    score: float = 0.0
    error: str = ""
    message: str = ""
    # v6.3.2：镜头名称、素材变更标记（素材被替换后需要重新检查）
    name: str = ""
    stale: bool = False
    history: list[dict] = field(default_factory=list)

    @property
    def frames(self) -> int:
        return max(0, int(self.end_frame) - int(self.start_frame))

    @property
    def status_label(self) -> str:
        return SHOT_STATUS_LABELS.get(self.status, self.status)

    @property
    def capability_label(self) -> str:
        return CAP_LABELS.get(self.capability, self.capability)

    @property
    def display_name(self) -> str:
        return self.name or self.id

    def note(self, text: str) -> None:
        self.history.append({"time": _now(), "status": self.status,
                             "shot_id": self.id, "task_id": self.id,
                             "error": redact_secrets(str(self.error))[:300],
                             "output": str(self.output or ""),
                             "message": redact_secrets(str(text))[:300]})
        if len(self.history) > 50:
            del self.history[:25]

    def as_dict(self) -> dict:
        data = asdict(self)
        data.update({"frames": self.frames, "status_label": self.status_label,
                     "capability_label": self.capability_label,
                     "display_name": self.display_name})
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "ShotSpec":
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in (data or {}).items() if k in known})


class WorkbenchError(RuntimeError):
    """AI 工作台项目错误（项目文件损坏、素材非法、保存失败等）。"""


class WorkbenchCancelled(WorkbenchError):
    """合作式取消：当前安全检查点停止，未完成镜头保留为待执行。"""


# ----------------------------------------------------------------------
# 默认分析器 / 执行器（复用既有模块；测试可注入替身）
# ----------------------------------------------------------------------
def detect_capability(text: str) -> str:
    """从用户需求里识别能力类型：默认传统换脸，明确要求生成才走生成式。"""
    value = str(text or "")
    if "生成式" in value:
        if "视频" in value:
            return CAP_GEN_VIDEO
        return CAP_GEN_IMAGE
    for token in ("文生视频", "生成视频", "视频生成"):
        if token in value:
            return CAP_GEN_VIDEO
    for token in ("文生图", "生成图片", "图片生成", "生成图像"):
        if token in value:
            return CAP_GEN_IMAGE
    return CAP_SWAP


def default_analyze_reference(path: str) -> dict:
    """分析参考素材：图片走 ``assistant.analyze_source``，视频只读元数据。"""
    kind = _kind_of(path)
    if kind == "image":
        from . import assistant

        info = assistant.analyze_source(path)
        return {"ok": True, "kind": "image", "faces": len(info or []),
                "suitable": bool(info), "tips": [] if info else ["未检测到人脸"],
                "summary": f"参考照片：检测到 {len(info or [])} 张人脸"}
    if kind == "video":
        from ..core import media

        info = media.probe(path) or {}
        return {"ok": bool(info), "kind": "video", "faces": 0,
                "suitable": False, "tips": ["参考视频仅作为素材记录，换脸以参考图片为准"],
                "summary": f"参考视频：{info.get('width', 0)}×{info.get('height', 0)} "
                           f"{info.get('duration', 0):.1f}s"}
    return {"ok": False, "kind": "", "summary": "",
            "error": "不支持的参考素材格式"}


def default_analyze_target(path: str) -> dict:
    """分析目标素材：只读元数据（不跑模型，不依赖 GPU）。"""
    kind = _kind_of(path)
    if kind == "video":
        from ..core import media

        info = media.probe(path) or {}
        if not info or info.get("kind") != "video":
            return {"ok": False, "kind": "video", "error": "目标视频无法读取"}
        frames = int(info.get("frames") or 0)
        fps = float(info.get("fps") or 25.0)
        duration = float(info.get("duration") or 0.0)
        if frames <= 0 and duration > 0:
            frames = int(round(duration * fps))
        return {"ok": True, "kind": "video", "width": int(info.get("width") or 0),
                "height": int(info.get("height") or 0), "frames": frames,
                "fps": fps, "duration": duration, "persons": 0,
                "summary": f"目标视频：{info.get('width', 0)}×{info.get('height', 0)}"
                           f"，{duration:.1f}s，{fps:.1f}fps"}
    if kind == "image":
        import cv2
        import numpy as np

        img = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            return {"ok": False, "kind": "image", "error": "目标图片无法读取"}
        h, w = img.shape[:2]
        return {"ok": True, "kind": "image", "width": int(w), "height": int(h),
                "frames": 1, "fps": 1.0, "duration": 0.0, "persons": 0,
                "summary": f"目标图片：{w}×{h}"}
    return {"ok": False, "kind": "", "error": "不支持的目标素材格式"}


def default_executor(shot: ShotSpec, project: "Workbench",
                     cancel: Callable[[], bool] | None = None) -> dict:
    """默认执行器：传统换脸走 ``assistant.run_image / run_video``。

    只处理 ``swap_faces`` 能力；生成式镜头由 ``generative`` 单独处理，
    绝不在这里拿换脸冒充生成结果。

    ``cancel`` 为可选回调；在启动引擎前检查，若返回 True 则不启动引擎，
    返回 ``{"cancelled": True}``（镜头保持待执行，不记为失败）。
    """
    if shot.capability != CAP_SWAP:
        return {"ok": False, "message": "默认执行器只处理传统换脸；生成式请走生成式服务"}
    if cancel is not None and cancel():
        return {"ok": False, "cancelled": True, "message": "已取消：引擎尚未启动"}
    source = project.primary_reference()
    if not source:
        return {"ok": False, "message": "缺少参考照片"}
    from . import assistant

    params = dict(shot.params or {})
    try:
        def progress(pct: int, message: str) -> None:
            active_cancel = cancel or getattr(project, "_active_cancel", None)
            # Once an image/video has crossed its export checkpoint, finish the
            # report/validation and let Workbench keep that completed shot. A
            # cancel during inference remains cooperative at the next stage.
            export_started = int(pct) >= (89 if shot.kind == "video" else 88)
            if callable(active_cancel) and active_cancel() and not export_started:
                from .assistant import Cancelled

                raise Cancelled("用户取消工作台任务；当前镜头在安全检查点停止")

        if shot.kind == "video":
            res = assistant.run_video(
                source, shot.target, shot.requirement or project.request,
                str(project.out_dir), use_ai=True,
                progress=progress,
                max_frames=int(params.get("max_frames") or 0),
                threshold_override=params.get("threshold"),
                segment_frames=int(params.get("segment_frames") or assistant.SEGMENT_FRAMES),
                force_restore=params.get("restore"))
        else:
            res = assistant.run_image(
                source, shot.target, shot.requirement or project.request,
                str(project.out_dir), progress=progress, use_ai=True,
                threshold_override=params.get("threshold"))
    except assistant.Cancelled as exc:
        raise WorkbenchCancelled(str(exc)) from exc
    except Exception as exc:
        return {"ok": False, "message": f"{type(exc).__name__}: {exc}"}
    output = str(res.get("output") or "")
    verified, verify_message, verification = project.verify_output_file(shot, output)
    if not verified:
        return {"ok": False, "output": output, "report": str(res.get("report") or ""),
                "quality": dict(res.get("quality") or {}),
                "message": f"执行结果文件校验失败：{verify_message}",
                "verification": verification}
    return {"ok": True, "output": output,
            "report": str(res.get("report") or ""),
            "quality": dict(res.get("quality") or {}),
            "score": 0.0,
            "message": "换脸任务完成；输出文件已验证",
            "verification": verification}


def executor_accepts_cancel(executor: Callable[..., dict]) -> bool:
    """判断注入的执行器是否接受 ``cancel`` 关键字参数。

    注入执行器存在两种历史签名：``(shot, project)`` 与
    ``(shot, project, cancel=...)``。调用方必须按实际签名传参，
    否则两参数执行器会抛 ``TypeError`` 并被误记为镜头失败。
    签名无法解析时按“不接受”处理（保守：不传多余参数）。
    """
    try:
        params = inspect.signature(executor).parameters
    except (TypeError, ValueError):
        return False
    if "cancel" in params:
        return True
    return any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())


class Workbench:
    """AI 工作台项目：素材 → 需求 → 规划 → 确认 → 执行 → 质检 → 返工 → 交付。"""

    def __init__(self, out_dir: str | Path, *, name: str = "未命名项目",
                 project_path: str | Path | None = None,
                 executor: Callable[[ShotSpec, "Workbench"], dict] | None = None,
                 analyzer_ref: Callable[[str], dict] | None = None,
                 analyzer_target: Callable[[str], dict] | None = None,
                 generative_service: Any | None = None,
                 quality_fn: Callable[[ShotSpec, "Workbench"], dict] | None = None,
                 max_reworks: int = 1, project_id: str = "") -> None:
        self.out_dir = Path(out_dir)
        self.name = str(name or "未命名项目")
        self.project_id = str(project_id or f"wb_{uuid.uuid4().hex[:12]}")
        self.project_path = Path(project_path) if project_path else None
        self.references: list[ReferenceMaterial] = []
        self.targets: list[TargetMaterial] = []
        self.shots: list[ShotSpec] = []
        self.request = ""
        self.stage = "import"
        self.confirmed = False
        self.default_params: dict = {"threshold": 0.45, "restore": False,
                                     "quality_mode": "sample", "segment_frames": 0}
        self.replans: list[dict] = []
        self.events: list[dict] = []
        self.errors: list[str] = []
        self.outputs: list[str] = []
        self.primary_reference_index = 0
        self.max_reworks = max(0, int(max_reworks))
        # v6.3.2：素材指纹、镜头一致性记录、交付结果、取消标记、保存锁
        self.material_signatures: dict[str, dict] = {}
        self.consistency: dict = {}
        self.delivery: dict = {}
        self.keep_audio = True
        self._cancel = threading.Event()
        self._state_lock = threading.RLock()
        self._save_lock = threading.Lock()
        self._active_cancel: Callable[[], bool] | None = None
        self.recovery_notes: list[str] = []
        self.created = _now()
        self.updated = self.created
        self._executor = executor or default_executor
        self._analyze_ref = analyzer_ref or default_analyze_reference
        self._analyze_target = analyzer_target or default_analyze_target
        self._generative = generative_service
        self._quality_fn = quality_fn

    # ------------------------------------------------------------------
    # 项目创建 / 打开（统一项目 ID）
    # ------------------------------------------------------------------
    @classmethod
    def create(cls, out_dir: str | Path, name: str = "未命名项目",
               **kwargs: Any) -> "Workbench":
        """新建 AI 工作台项目（生成唯一项目 ID）。"""
        return cls(out_dir, name=name, **kwargs)

    def project_summary(self) -> dict:
        return {
            "project_id": self.project_id, "name": self.name,
            "created": self.created, "updated": self.updated,
            "stage": self.stage, "stage_label": STAGE_LABELS.get(self.stage, self.stage),
            "path": str(self.project_path or ""), "out_dir": str(self.out_dir),
            "references": len(self.references), "targets": len(self.targets),
            "shots": len(self.shots), "status": self.status(),
            "delivery": dict(self.delivery),
        }

    def verify_output_file(self, shot: ShotSpec, output: str | Path,
                           *, expected_frames: int | None = None,
                           fps_override: float | None = None) -> tuple[bool, str, dict]:
        """Validate the actual image/video output before a shot can become done."""
        from ..core import media

        path = Path(str(output or ""))
        kind = ("image" if shot.capability == CAP_GEN_IMAGE else
                "video" if shot.capability == CAP_GEN_VIDEO else shot.kind)
        details: dict[str, Any] = {"path": str(path), "kind": kind,
                                   "exists": False, "size_bytes": 0,
                                   "decoded": False}
        try:
            if not str(output or "").strip():
                return False, "执行器没有返回输出路径", details
            if not path.is_file():
                return False, f"输出文件不存在：{path}", details
            size = int(path.stat().st_size)
            details.update({"exists": True, "size_bytes": size})
            if size <= 0:
                return False, f"输出文件为空：{path}", details
            info = media.probe(path)
            if info is None:
                return False, f"输出文件无法解码或容器无效：{path}", details
            actual_kind = str(getattr(info, "kind", "") or "")
            if actual_kind != kind:
                return False, (f"输出类型不匹配：镜头要求 {kind}，"
                               f"实际文件为 {actual_kind or '未知'}"), details
            details.update({"decoded": True,
                            "width": int(getattr(info, "width", 0) or 0),
                            "height": int(getattr(info, "height", 0) or 0),
                            "frames": int(getattr(info, "frames", 0) or 0),
                            "fps": float(getattr(info, "fps", 0) or 0),
                            "duration": float(getattr(info, "duration", 0) or 0)})
            if kind == "image":
                if details["width"] <= 0 or details["height"] <= 0:
                    return False, f"图片解码尺寸无效：{path}", details
                return True, f"图片可解码：{details['width']}×{details['height']}", details

            from ..pipeline.video_task import VideoTaskState

            fps = float(details["fps"] or 0.0)
            if fps <= 0:
                target = next((t for t in self.targets if t.path == shot.target), None)
                fps = float(target.fps or 0.0) if target is not None else 0.0
            if fps <= 0:
                fps = 25.0
            expected = (int(expected_frames) if expected_frames is not None
                        else (shot.frames if shot.capability == CAP_SWAP else 0))
            if fps_override and float(fps_override) > 0:
                fps = float(fps_override)
            ok, message, video_info = VideoTaskState.validate_output(
                path, expect_frames=expected, fps=fps)
            details["video_validation"] = video_info
            if not ok:
                return False, message, details
            if details["frames"] <= 0:
                return False, f"视频没有可验证帧数：{path}", details
            return True, message, details
        except Exception as exc:
            details["error"] = f"{type(exc).__name__}: {exc}"
            return False, f"输出文件验证失败：{type(exc).__name__}: {exc}", details

    # ------------------------------------------------------------------
    # 事件与阶段
    # ------------------------------------------------------------------
    def _event(self, text: str, **extra: Any) -> None:
        with self._state_lock:
            event = {"time": _now(), "stage": self.stage, "message": str(text)[:300],
                     **extra}
            self.events.append(event)
            if len(self.events) > 300:
                del self.events[:150]
            self.updated = event["time"]

    def _set_stage(self, stage: str, note: str = "") -> None:
        with self._state_lock:
            self.stage = stage
            self._event(note or STAGE_LABELS.get(stage, stage), stage=stage)

    def _checkpoint(self, save_callback: Callable[[], Any] | None, context: str) -> None:
        """Persist a consistent project snapshot or stop the job as a save failure."""
        if save_callback is None:
            return
        try:
            save_callback()
        except Exception as exc:
            message = f"{context}时项目状态保存失败：{type(exc).__name__}: {exc}"
            with self._state_lock:
                self.errors.append(message)
                self._set_stage("save_failed", message)
            raise WorkbenchError(message) from exc

    # ------------------------------------------------------------------
    # 素材导入 / 分析
    # ------------------------------------------------------------------
    @staticmethod
    def _file_signature(path: str) -> dict:
        """素材指纹：大小 + 修改时间（用于判断素材是否被替换/改动）。"""
        try:
            st = Path(path).stat()
            return {"size": int(st.st_size), "mtime_ns": int(st.st_mtime_ns)}
        except OSError:
            return {}

    @staticmethod
    def _validate_material_path(path: str, *, allow_kinds: tuple[str, ...]) -> str:
        """素材路径合法性：必须存在、是文件、扩展名受支持；返回错误原因（空串=通过）。"""
        p = Path(path)
        if not str(path).strip():
            return "素材路径为空"
        if not p.exists():
            return f"素材文件不存在：{p}"
        if not p.is_file():
            return f"素材路径不是文件：{p}"
        kind = _kind_of(p)
        if kind not in allow_kinds:
            allowed = "、".join("图片" if k == "image" else "视频" for k in allow_kinds)
            return f"不支持的素材格式（只允许{allowed}）：{p.suffix or '无扩展名'}"
        return ""

    def add_reference(self, path: str | Path) -> ReferenceMaterial:
        """导入一张参考照片或参考视频（可多次调用，支持多张参考照片）。"""
        raw = str(path)
        self._set_stage("analyze", f"分析参考素材：{Path(raw).name}")
        problem = self._validate_material_path(raw, allow_kinds=("image", "video"))
        if problem:
            ref = ReferenceMaterial(path=raw, kind=_kind_of(raw) or "image",
                                    ok=False, error=problem,
                                    summary=f"参考素材不可用：{problem}")
            self.references.append(ref)
            self.errors.append(f"参考素材不可用：{problem}")
            self._event(f"参考素材被拒绝：{problem}", stage="analyze")
            return ref
        try:
            info = self._analyze_ref(raw) or {}
        except Exception as exc:
            info = {"ok": False, "error": f"参考素材分析失败：{exc}"}
        ref = ReferenceMaterial(
            path=raw, kind=str(info.get("kind") or _kind_of(raw) or "image"),
            ok=bool(info.get("ok", False)), faces=int(info.get("faces") or 0),
            suitable=bool(info.get("suitable", False)),
            tips=[str(t) for t in (info.get("tips") or [])],
            summary=str(info.get("summary") or ""), error=str(info.get("error") or ""))
        self.references.append(ref)
        self.material_signatures[raw] = self._file_signature(raw)
        if not ref.ok:
            self.errors.append(f"参考素材不可用：{Path(raw).name}（{ref.error or '未知原因'}）")
        return ref

    def add_target(self, path: str | Path) -> TargetMaterial:
        """导入图片或视频目标素材（可混合导入多个）。"""
        raw = str(path)
        self._set_stage("analyze", f"分析目标素材：{Path(raw).name}")
        problem = self._validate_material_path(raw, allow_kinds=("image", "video"))
        if problem:
            target = TargetMaterial(path=raw, kind=_kind_of(raw) or "video",
                                    error=problem, summary=f"目标素材不可用：{problem}")
            self.targets.append(target)
            self.errors.append(f"目标素材不可用：{problem}")
            self._event(f"目标素材被拒绝：{problem}", stage="analyze")
            return target
        try:
            info = self._analyze_target(raw) or {}
        except Exception as exc:
            info = {"ok": False, "error": f"目标素材分析失败：{exc}"}
        target = TargetMaterial(
            path=raw, kind=str(info.get("kind") or _kind_of(raw) or "video"),
            width=int(info.get("width") or 0), height=int(info.get("height") or 0),
            frames=int(info.get("frames") or 0), fps=float(info.get("fps") or 25.0),
            duration=float(info.get("duration") or 0.0),
            persons=int(info.get("persons") or 0),
            summary=str(info.get("summary") or ""), error=str(info.get("error") or ""))
        self.targets.append(target)
        self.material_signatures[raw] = self._file_signature(raw)
        if not target.kind:
            self.errors.append(f"目标素材格式不支持：{Path(raw).name}")
        elif target.error:
            self.errors.append(f"目标素材不可用：{Path(raw).name}（{target.error}）")
        return target

    def refresh_materials(self) -> dict:
        """重新检查素材是否有变化；变化的素材会让相关**已完成**镜头回到待执行。

        v6.3.2 §5.7：修改素材后必须重新检查相关镜头，已完成镜头不得无故重复执行。
        """
        changed_paths: list[str] = []
        affected: list[str] = []
        for mat in list(self.references) + list(self.targets):
            old = self.material_signatures.get(mat.path)
            new = self._file_signature(mat.path)
            if not new:
                if old:
                    changed_paths.append(mat.path)
                    self.errors.append(f"素材已不可访问：{mat.path}")
            elif old != new and old is not None:
                changed_paths.append(mat.path)
            self.material_signatures[mat.path] = new
        if not changed_paths:
            return {"changed": [], "affected": []}
        changed_ref = any(ref.path in changed_paths for ref in self.references)
        for shot in self.shots:
            hit = shot.target in changed_paths or (changed_ref and shot.capability == CAP_SWAP)
            if not hit:
                continue
            shot.stale = True
            if shot.status in ("done", "failed", "blocked"):
                shot.status = "pending"
                shot.error = ""
                shot.message = "素材已变更，需要重新检查/执行"
                shot.note("素材已变更，镜头回到待执行")
                affected.append(shot.id)
            else:
                shot.note("素材已变更（本镜头尚未执行）")
        if affected:
            self.confirmed = True
            self._set_stage("execute", f"素材变更，{len(affected)} 个镜头需要重新执行")
        else:
            self._event(f"素材已变更：{'、'.join(Path(p).name for p in changed_paths)}",
                        stage="analyze")
        return {"changed": changed_paths, "affected": affected}

    def remove_material(self, path: str) -> bool:
        """移除一个素材（参考或目标）；指向该素材的镜头只标记待重新检查，不自动删除。"""
        raw = str(path)
        before = len(self.references) + len(self.targets)
        self.references = [r for r in self.references if r.path != raw]
        self.targets = [t for t in self.targets if t.path != raw]
        self.material_signatures.pop(raw, None)
        if len(self.references) + len(self.targets) == before:
            return False
        for shot in self.shots:
            if shot.target == raw:
                shot.stale = True
                if shot.status == "done":
                    shot.status = "pending"
                    shot.note("目标素材已移除，镜头需要重新指定")
        return True

    def primary_reference(self) -> str:
        """默认参考照片：可用的参考素材里第一张图片，否则取第一张。"""
        usable = [r for r in self.references if r.ok]
        if 0 <= self.primary_reference_index < len(self.references):
            preferred = self.references[self.primary_reference_index]
            if preferred.ok:
                return preferred.path
        for ref in usable:
            if ref.kind == "image":
                return ref.path
        if usable:
            return usable[0].path
        return self.references[0].path if self.references else ""

    def set_primary_reference(self, index: int) -> bool:
        if 0 <= int(index) < len(self.references):
            self.primary_reference_index = int(index)
            return True
        return False

    # ------------------------------------------------------------------
    # 需求解析 / 方案规划 / 用户确认
    # ------------------------------------------------------------------
    def set_request(self, request: str) -> None:
        self.request = str(request or "").strip()

    def plan(self, *, shot_seconds: float = 0.0, capability: str | None = None,
             base_params: dict | None = None) -> list[ShotSpec]:
        """按目标素材生成镜头表：视频可按 ``shot_seconds`` 拆成多个镜头。"""
        self._set_stage("plan", "生成镜头方案")
        self.shots = []
        cap = capability or detect_capability(self.request)
        base = dict(self.default_params)
        base.update(base_params or {})
        index = 0
        for target in self.targets:
            if not target.kind or target.error:
                continue
            if target.kind == "video" and shot_seconds and shot_seconds > 0:
                fps = max(1.0, float(target.fps or 25.0))
                step = max(1, int(round(shot_seconds * fps)))
                total = max(1, int(target.frames or 0))
                for start in range(0, total, step):
                    index += 1
                    self.shots.append(ShotSpec(
                        id=f"shot_{index:04d}", index=index, name=f"镜头 {index}",
                        target=target.path, kind="video", start_frame=start,
                        end_frame=min(total, start + step), requirement=self.request,
                        params=dict(base), capability=cap))
            else:
                index += 1
                self.shots.append(ShotSpec(
                    id=f"shot_{index:04d}", index=index, name=f"镜头 {index}",
                    target=target.path, kind=target.kind, start_frame=0,
                    end_frame=int(target.frames or (1 if target.kind == "image" else 0)),
                    requirement=self.request, params=dict(base), capability=cap))
        self._set_stage("confirm", f"方案包含 {len(self.shots)} 个镜头，等待用户确认")
        self.confirmed = False
        return list(self.shots)

    def get_shot(self, shot_id: str) -> ShotSpec | None:
        return next((s for s in self.shots if s.id == shot_id), None)

    def set_shot(self, shot_id: str, *, requirement: str | None = None,
                 params: dict | None = None, capability: str | None = None) -> bool:
        """修改单个镜头的需求/参数/能力（不影响其它镜头）。"""
        shot = self.get_shot(shot_id)
        if shot is None:
            return False
        if capability and capability not in CAP_LABELS:
            return False
        if requirement is not None:
            shot.requirement = str(requirement)[:500]
        if params is not None:
            shot.params = {**shot.params, **dict(params)}
        if capability:
            shot.capability = capability
        shot.note("镜头参数已更新")
        return True

    def confirm(self) -> bool:
        """用户确认方案后，才允许进入执行阶段。"""
        if not self.shots:
            self.errors.append("方案里没有可执行的镜头，请先导入素材并规划")
            return False
        self.confirmed = True
        self._set_stage("execute", "用户已确认方案")
        return True

    # ------------------------------------------------------------------
    # 多镜头管理（v6.3.2 §6：拆分 / 合并 / 排序 / 单镜头执行 / 复评 / 返工）
    # ------------------------------------------------------------------
    def _next_shot_id(self) -> str:
        used = {int(s.id.split("_")[-1]) for s in self.shots
                if s.id.startswith("shot_") and s.id.split("_")[-1].isdigit()}
        nxt = max(used, default=0) + 1
        existing = {s.id for s in self.shots}
        while f"shot_{nxt:04d}" in existing:
            nxt += 1
        return f"shot_{nxt:04d}"

    def _reindex(self) -> None:
        """按当前列表顺序重排 index（id 保持不变，保证任务关联稳定）。"""
        for pos, shot in enumerate(self.shots, start=1):
            shot.index = pos
            if not shot.name:
                shot.name = f"镜头 {pos}"

    def split_shot(self, shot_id: str, frame: int) -> list[ShotSpec]:
        """把视频镜头在 frame 帧处拆成两个镜头；两个新镜头各自独立。"""
        shot = self.get_shot(shot_id)
        if shot is None or shot.kind != "video":
            return []
        f = int(frame)
        if not (int(shot.start_frame) < f < int(shot.end_frame)):
            return []
        old_end = int(shot.end_frame)
        right = ShotSpec(id=self._next_shot_id(), index=0, name=f"{shot.display_name}（后）",
                         target=shot.target, kind="video", start_frame=f,
                         end_frame=old_end, requirement=shot.requirement,
                         params=dict(shot.params), capability=shot.capability)
        shot.end_frame = f
        if "（前）" not in shot.name:
            shot.name = f"{shot.display_name}（前）"
        shot.note(f"镜头在帧 {f} 处拆分")
        pos = self.shots.index(shot)
        self.shots.insert(pos + 1, right)
        self._reindex()
        right.note("由拆分创建")
        return [shot, right]

    def merge_shot(self, shot_id: str) -> ShotSpec | None:
        """把镜头与其后一个同目标视频镜头合并（要求相邻帧区间）。"""
        shot = self.get_shot(shot_id)
        if shot is None or shot.kind != "video":
            return None
        pos = self.shots.index(shot)
        if pos + 1 >= len(self.shots):
            return None
        nxt = self.shots[pos + 1]
        if nxt.kind != "video" or nxt.target != shot.target:
            return None
        if int(shot.end_frame) != int(nxt.start_frame):
            return None
        shot.end_frame = int(nxt.end_frame)
        shot.note(f"与 {nxt.id} 合并")
        self.shots.pop(pos + 1)
        self._reindex()
        return shot

    def move_shot(self, shot_id: str, delta: int) -> bool:
        """调整镜头顺序（只改顺序/索引，不改镜头 ID）。"""
        shot = self.get_shot(shot_id)
        if shot is None:
            return False
        pos = self.shots.index(shot)
        new_pos = max(0, min(len(self.shots) - 1, pos + int(delta)))
        if new_pos == pos:
            return False
        self.shots.pop(pos)
        self.shots.insert(new_pos, shot)
        self._reindex()
        shot.note(f"顺序调整到第 {new_pos + 1} 位")
        return True

    def remove_shot(self, shot_id: str) -> bool:
        """移除一个镜头（只影响本镜头；其它镜头状态不变）。"""
        shot = self.get_shot(shot_id)
        if shot is None:
            return False
        self.shots.remove(shot)
        self._reindex()
        return True

    def request_cancel(self) -> None:
        self._cancel.set()
        self._event("收到取消请求：当前镜头结束后停止", stage=self.stage)

    def reset_cancel(self) -> None:
        self._cancel.clear()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def _cancel_predicate(self) -> bool:
        """取消判据（只读）：供执行/返工在关键步骤前检查，不产生副作用。"""
        return bool(self._cancel.is_set())

    def reexecute_shot(self, shot_id: str,
                       progress: Callable[[int, str], None] | None = None,
                       cancel: Callable[[], bool] | None = None) -> ShotSpec | None:
        """单镜头重新执行（其它镜头不动）。"""
        shot = self.get_shot(shot_id)
        if shot is None:
            return None
        if not self.confirmed:
            self.confirmed = True
        self.reset_cancel()
        shot.stale = False
        self._execute_shot(shot, cancel=cancel or self._cancel_predicate,
                           checkpoint=self.save)
        if progress:
            progress(100, f"镜头 {shot.id} 执行结束：{shot.status_label}")
        self._set_stage(self._final_stage(), "单镜头重新执行结束")
        return shot

    def reevaluate_shot(self, shot_id: str) -> dict:
        """单镜头质量复评：默认检查输出文件是否有效；可注入 quality_fn 做真实质评。"""
        shot = self.get_shot(shot_id)
        if shot is None:
            return {"ok": False, "message": f"未知镜头：{shot_id}"}
        if self._quality_fn is not None:
            try:
                report = dict(self._quality_fn(shot, self) or {})
            except Exception as exc:
                report = {"verdict": "fail", "reason": f"质量复评失败：{exc}"}
        else:
            p = Path(shot.output) if shot.output else None
            if p is not None and p.is_file() and p.stat().st_size > 0:
                report = {"verdict": "pass", "reason": "输出文件存在且非空",
                          "size": int(p.stat().st_size)}
            else:
                report = {"verdict": "fail", "reason": "输出文件不存在或为空", "size": 0}
        shot.quality = report
        verdict = str(report.get("verdict") or "").lower()
        if verdict == "pass":
            shot.score = round(max(shot.score, 0.8), 4)
        elif verdict in ("fail", "retry"):
            shot.score = round(min(shot.score, 0.4), 4)
        shot.note(f"质量复评：{verdict or '未知'}")
        return {"ok": verdict == "pass", **report}

    def rework_shot(self, shot_id: str, reason: str = "") -> ShotSpec | None:
        """单镜头自动返工：调保守参数并只重跑该镜头。"""
        shot = self.get_shot(shot_id)
        if shot is None:
            return None
        if shot.rework_count >= max(1, self.max_reworks) + 1:
            shot.note("返工次数已达上限，跳过自动返工")
            return shot
        self._set_stage("rework", f"镜头 {shot.id} 返工：{reason or '用户请求'}")
        # 手动单镜头返工：先清掉上一次遗留的取消标记，避免返工被静默跳过
        self.reset_cancel()
        shot.rework_count += 1
        shot.note(f"返工第 {shot.rework_count} 次：{reason or '用户请求'}")
        if shot.capability == CAP_SWAP:
            params = dict(shot.params or {})
            try:
                params["threshold"] = round(
                    max(0.2, float(params.get("threshold", 0.45)) - 0.05), 3)
            except (TypeError, ValueError):
                params["threshold"] = 0.4
            params["restore"] = True
            shot.params = params
        shot.status = "pending"
        self._execute_shot(shot, cancel=self._cancel_predicate, checkpoint=self.save)
        self._set_stage(self._final_stage(), "单镜头返工结束")
        return shot

    def consistency_report(self) -> dict:
        """跨镜头人物一致性 + 画面风格一致性记录（v6.3.2 §6.8/6.9）。"""
        done = [s for s in self.shots if s.status == "done"]
        identities: list[dict] = []
        for shot in done:
            q = shot.quality or {}
            value = None
            for key in ("identity_best", "identity", "identity_min"):
                raw = q.get(key)
                if isinstance(raw, (int, float)):
                    value = float(raw)
                    break
            if value is None and shot.score:
                value = float(shot.score)
            if value is not None:
                identities.append({"shot": shot.id, "identity": round(value, 4)})
        id_values = [x["identity"] for x in identities]
        identity = {
            "available": bool(id_values), "count": len(id_values),
            "min": round(min(id_values), 4) if id_values else 0.0,
            "mean": round(sum(id_values) / len(id_values), 4) if id_values else 0.0,
            "consistent": bool(id_values) and min(id_values) >= 0.35,
            "shots": identities,
        }
        variants: dict[str, list[str]] = {}
        for shot in done:
            params = shot.params or {}
            key = "/".join(str(x) for x in (str(params.get("style") or ""),
                                            bool(params.get("restore")),
                                            str(params.get("color", True))))
            variants.setdefault(key, []).append(shot.id)
        style_report = {
            "variants": [{"style": k, "shots": v} for k, v in variants.items()],
            "consistent": len(variants) <= 1,
            "note": "风格参数来自每个镜头的 params（style/restore/color）",
        }
        self.consistency = {"checked": len(done), "identity": identity,
                            "style": style_report, "time": _now()}
        return dict(self.consistency)


    # ------------------------------------------------------------------
    # 生成式能力（与传统换脸严格区分）
    # ------------------------------------------------------------------
    @staticmethod
    def _gen_capability(capability: str) -> str:
        return "video_generation" if capability == CAP_GEN_VIDEO else "image_generation"

    def generative_status(self, capability: str) -> dict:
        """查询生成式服务状态：不可用时返回明确中文原因，绝不伪造可用。"""
        cap = self._gen_capability(capability)
        if self._generative is not None:
            try:
                if hasattr(self._generative, "status"):
                    info = dict(self._generative.status(cap) or {})
                else:
                    info = dict(self._generative(cap) or {})
            except Exception as exc:
                return {"available": False, "capability": cap,
                        "reason": f"生成式服务状态检查失败：{exc}"}
            info.setdefault("capability", cap)
            info.setdefault("available", False)
            info.setdefault("reason", "生成式服务未配置")
            return info
        try:
            from . import generative
            info = dict(generative.status(cap) or {})
        except Exception as exc:
            return {"available": False, "capability": cap,
                    "reason": f"生成式服务不可用：{exc}"}
        info.setdefault("capability", cap)
        return info

    def _run_generative(self, shot: ShotSpec) -> dict:
        info = self.generative_status(shot.capability)
        if not info.get("available"):
            return {"ok": False, "available": False, "blocked": True,
                    "message": str(info.get("reason") or "生成式服务不可用")}
        cap = self._gen_capability(shot.capability)
        try:
            from .generative import GenerativeRequest

            request = GenerativeRequest(
                capability=cap, prompt=shot.requirement or self.request,
                images=[self.primary_reference()] if self.primary_reference() else [],
                out_dir=str(self.out_dir))
            if self._generative is not None and hasattr(self._generative, "generate"):
                result = self._generative.generate(request)
                data = result.as_dict() if hasattr(result, "as_dict") else dict(result)
                return {"ok": bool(data.get("ok")), "output": str(data.get("output") or ""),
                        "message": str(data.get("message") or ""),
                        "available": bool(data.get("available", True))}
            from . import generative

            result = generative.generate(request)
            return {"ok": bool(result.ok), "output": str(result.output or ""),
                    "message": str(result.message or ""),
                    "available": bool(result.available)}
        except Exception as exc:
            return {"ok": False, "message": f"生成式服务调用失败：{exc}"}

    # ------------------------------------------------------------------
    # 执行 / 质量检查 / 自动返工
    # ------------------------------------------------------------------
    def execute(self, progress: Callable[[int, str], None] | None = None,
                *, shot_ids: list[str] | None = None,
                cancel: Callable[[], bool] | None = None,
                checkpoint: Callable[[], Any] | None = None) -> dict:
        """执行未完成的镜头：已完成的镜头不重复处理；生成式不可用时明确标记。

        ``cancel()`` 返回 True（或调用过 ``request_cancel()``）时，在下一个镜头前停止：
        已完成的镜头保留，未执行的镜头保持原状态，阶段记为 cancelled。
        """
        if not self.confirmed:
            raise RuntimeError("方案尚未确认：请先调用 confirm() 再执行任务")
        if cancel is None:
            cancel = self._cancel_predicate
        previous_cancel = self._active_cancel
        self._active_cancel = cancel
        self._set_stage("execute", "开始执行工作台镜头")
        todo = [s for s in self.shots
                if s.status != "done" and (shot_ids is None or s.id in shot_ids)]
        total = max(1, len(todo))
        try:
            self._checkpoint(checkpoint, "开始执行")
            for i, shot in enumerate(todo, start=1):
                if cancel():
                    self._set_stage(
                        "cancelled", "任务已取消：已完成镜头保留，未执行镜头保持待处理")
                    self._checkpoint(checkpoint, "取消任务")
                    return self.status()
                if progress:
                    progress(int(100 * (i - 1) / total),
                             f"执行镜头 {shot.display_name}（{shot.capability_label}）")
                try:
                    self._execute_shot(shot, cancel=cancel, checkpoint=checkpoint)
                except WorkbenchCancelled as exc:
                    with self._state_lock:
                        shot.status = "pending"
                        shot.error = f"已取消：当前镜头未完成，可继续执行。{exc}"
                        shot.message = shot.error
                        shot.note(shot.error)
                        self._set_stage("cancelled", "当前镜头在安全检查点停止")
                    self._checkpoint(checkpoint, "取消任务")
                    return self.status()
                if progress:
                    progress(int(100 * i / total),
                             f"镜头 {shot.display_name}：{shot.status_label}"
                             + (f"（{shot.error}）" if shot.error else ""))
            if cancel():
                self._set_stage("cancelled", "任务已取消；已完成镜头保留")
                self._checkpoint(checkpoint, "取消任务")
                return self.status()
            self._set_stage(self._final_stage(), "本轮执行结束")
            self._checkpoint(checkpoint, "任务结束")
            return self.status()
        finally:
            self._active_cancel = previous_cancel

    def _execute_shot(self, shot: ShotSpec, *, cancel: Callable[[], bool] | None = None,
                      checkpoint: Callable[[], Any] | None = None) -> None:
        # 启动前取消：不进入执行中状态、不消耗尝试次数，镜头保持待执行
        if cancel is not None and cancel():
            shot.note("已取消：本次未开始执行")
            return
        with self._state_lock:
            shot.status = "running"
            shot.attempts += 1
            shot.error = ""
            shot.message = "执行中"
            shot.note(f"第 {shot.attempts} 次执行（{shot.capability_label}）")
        try:
            self._checkpoint(checkpoint, f"镜头 {shot.id} 开始")
        except WorkbenchError as exc:
            with self._state_lock:
                shot.status = "failed"
                shot.error = str(exc)
                shot.message = shot.error
                shot.note(shot.error)
            raise
        try:
            if shot.capability == CAP_SWAP:
                if executor_accepts_cancel(self._executor):
                    result = self._executor(shot, self, cancel=cancel) or {}
                else:
                    result = self._executor(shot, self) or {}
            else:
                result = self._run_generative(shot)
        except WorkbenchCancelled:
            raise
        except Exception as exc:
            result = {"ok": False, "message": f"执行异常：{type(exc).__name__}: {exc}"}
        if result.get("cancelled"):
            # 执行器在启动前取消：不算失败，镜头回到待执行，保留原有输出/分数
            with self._state_lock:
                shot.status = "pending"
                shot.error = ""
                shot.message = str(result.get("message") or "已取消")
                shot.note(f"已取消：{shot.message}")
            return
        if result.get("blocked"):
            with self._state_lock:
                shot.status = "blocked"
                shot.error = str(result.get("message") or "生成式服务不可用")
                shot.message = shot.error
                shot.note(f"生成式能力不可用：{shot.error}")
            self._checkpoint(checkpoint, f"镜头 {shot.id} 阻塞")
            return
        if not result.get("ok"):
            with self._state_lock:
                shot.status = "failed"
                shot.error = str(result.get("message") or "执行失败")
                shot.message = shot.error
                shot.output = str(result.get("output") or shot.output or "")
                shot.report = str(result.get("report") or shot.report or "")
                shot.note(f"执行失败：{shot.error}")
            self._checkpoint(checkpoint, f"镜头 {shot.id} 失败")
            return
        output = str(result.get("output") or "")
        verified, verify_message, verification = self.verify_output_file(shot, output)
        if not verified:
            with self._state_lock:
                shot.status = "failed"
                shot.output = output
                shot.report = str(result.get("report") or "")
                shot.error = f"输出文件校验失败：{verify_message}"
                shot.message = shot.error
                shot.quality = dict(result.get("quality") or {})
                shot.note(shot.error)
            self._checkpoint(checkpoint, f"镜头 {shot.id} 输出校验失败")
            return
        with self._state_lock:
            shot.output = output
            shot.report = str(result.get("report") or "")
            shot.quality = dict(result.get("quality") or {})
            shot.quality["output_verification"] = verification
            shot.score = round(float(result.get("score") or shot.score or 0.0), 4)
            shot.message = str(result.get("message") or verify_message or "完成")
            shot.status = "done"
            shot.error = ""
            if shot.output and shot.output not in self.outputs:
                self.outputs.append(shot.output)
            shot.note("镜头完成；输出文件已验证")
        # 质量检查：不通过则自动返工（有次数上限，且只在有明确质量结论时）
        verdict = str(shot.quality.get("verdict") or "").lower()
        if verdict in ("retry", "fail") and shot.rework_count < self.max_reworks:
            self._auto_rework(shot, f"质量结论 {verdict}", cancel=cancel,
                              checkpoint=checkpoint)
            return
        if verdict in ("retry", "fail"):
            with self._state_lock:
                shot.status = "failed"
                shot.error = str(shot.quality.get("reason") or
                                 f"质量结论 {verdict}，自动返工次数已用完")
                shot.message = shot.error
                shot.note(f"质检未通过：{shot.error}")
        self._checkpoint(checkpoint, f"镜头 {shot.id} 结果")

    def _auto_rework(self, shot: ShotSpec, reason: str, *,
                     cancel: Callable[[], bool] | None = None,
                     checkpoint: Callable[[], Any] | None = None) -> None:
        self._set_stage("rework", f"镜头 {shot.id} 自动返工：{reason}")
        with self._state_lock:
            shot.rework_count += 1
            shot.note(f"自动返工第 {shot.rework_count} 次：{reason}")
        # 返工参数：更保守的阈值 + 开启修复，只影响本镜头
        params = dict(shot.params or {})
        try:
            params["threshold"] = round(max(0.2, float(params.get("threshold", 0.45)) - 0.05), 3)
        except (TypeError, ValueError):
            params["threshold"] = 0.4
        params["restore"] = True
        with self._state_lock:
            shot.params = params
            shot.status = "pending"
        self._checkpoint(checkpoint, f"镜头 {shot.id} 返工排队")
        self._execute_shot(shot, cancel=cancel, checkpoint=checkpoint)

    def replan(self, *, shot_ids: list[str] | None = None, note: str = "") -> dict:
        """失败/被阻塞镜头的重新规划：调整参数并重新排队（已完成镜头不动）。

        注意：生成式镜头被阻塞时不会自动改成换脸——能力区分必须由用户显式决定。
        """
        self._set_stage("replan", note or "对失败镜头重新规划")
        changed: list[str] = []
        for shot in self.shots:
            if shot.status not in ("failed", "blocked"):
                continue
            if shot_ids is not None and shot.id not in shot_ids:
                continue
            shot.replan_round += 1
            if shot.capability == CAP_SWAP:
                params = dict(shot.params or {})
                try:
                    params["threshold"] = round(
                        max(0.2, float(params.get("threshold", 0.45)) - 0.05), 3)
                except (TypeError, ValueError):
                    params["threshold"] = 0.4
                params["restore"] = True
                params["quality_mode"] = "sample"
                shot.params = params
                shot.status = "pending"
            else:
                # 生成式仍不可用：保持 blocked，重新检查可用性后再决定
                info = self.generative_status(shot.capability)
                if info.get("available"):
                    shot.status = "pending"
                else:
                    shot.error = str(info.get("reason") or shot.error)
            shot.error = shot.error if shot.status == "blocked" else ""
            shot.note(f"重新规划第 {shot.replan_round} 轮")
            changed.append(shot.id)
        record = {"time": _now(), "note": str(note or ""), "shots": changed,
                  "rounds": {sid: (self.get_shot(sid).replan_round if self.get_shot(sid) else 0)
                             for sid in changed}}
        self.replans.append(record)
        if len(self.replans) > 50:
            del self.replans[:25]
        self.confirmed = True
        self._set_stage(self._final_stage(), f"已重新规划 {len(changed)} 个镜头")
        return record

    def _final_stage(self) -> str:
        if not self.shots:
            return "import"
        if any(s.status in ("failed", "save_failed") for s in self.shots):
            return "blocked"
        if any(s.status == "blocked" for s in self.shots):
            return "blocked"
        if any(s.status in ("pending", "running", "cancelled", "interrupted")
               for s in self.shots):
            return "execute"
        return "deliver"

    # ------------------------------------------------------------------
    # 状态 / 报告 / 项目持久化
    # ------------------------------------------------------------------
    def status(self) -> dict:
        with self._state_lock:
            counts = {key: 0 for key in SHOT_STATUS_LABELS}
            for shot in self.shots:
                counts[shot.status] = counts.get(shot.status, 0) + 1
            return {
                "project_id": self.project_id,
                "name": self.name, "stage": self.stage,
                "stage_label": STAGE_LABELS.get(self.stage, self.stage),
                "confirmed": bool(self.confirmed),
                "references": len(self.references),
                "targets": len(self.targets),
                "shots": len(self.shots),
                "counts": counts,
                "outputs": list(self.outputs),
                "replans": len(self.replans),
                "errors": len(self.errors),
                "cancelled": self._cancel.is_set(),
                "stale_shots": [s.id for s in self.shots if s.stale],
                "delivery_ready": bool(self.delivery.get("verified")),
                "updated": self.updated,
            }

    def shot_plan(self) -> ShotPlan:
        """导出与既有 ``pipeline.shot_plan.ShotPlan`` 对齐的镜头表（便于复用）。"""
        plan = ShotPlan(fps=25.0, total_frames=0,
                        source=self.primary_reference(), requirement=self.request,
                        tool=CAP_SWAP)
        for shot in self.shots:
            plan.add(int(shot.start_frame), int(shot.end_frame),
                     source=shot.target, requirement=shot.requirement,
                     tool=shot.capability)
        for shot in self.shots:
            item = next((s for s in plan.shots if s.index == int(shot.index)), None)
            if item is None:
                continue
            item.quality = dict(shot.quality)
            item.score = float(shot.score)
            item.rework_count = int(shot.rework_count)
            item.attempts = int(shot.attempts)
            item.error = shot.error
            item.output = shot.output
            item.params = dict(shot.params)
            item.status = {"pending": "pending", "running": "running", "done": "done",
                           "failed": "failed", "blocked": "failed",
                           "cancelled": "cancelled", "interrupted": "pending",
                           "save_failed": "failed",
                           "skipped": "skipped"}.get(shot.status, shot.status)
        return plan

    def report(self) -> dict:
        """完整任务报告：素材、需求、方案、镜头结果、质量、返工、重规划、一致性、交付。"""
        with self._state_lock:
            return {
                "schema": 2, "project_id": self.project_id,
                "name": self.name, "created": self.created, "updated": self.updated,
                "out_dir": str(self.out_dir), "stage": self.stage,
                "stage_label": STAGE_LABELS.get(self.stage, self.stage),
                "confirmed": bool(self.confirmed), "request": self.request,
                "references": [r.as_dict() for r in self.references],
                "primary_reference": self.primary_reference(),
                "targets": [t.as_dict() for t in self.targets],
                "generative": {cap: self.generative_status(cap)
                               for cap in (CAP_GEN_IMAGE, CAP_GEN_VIDEO)},
                "shots": [s.as_dict() for s in self.shots],
                "outputs": list(self.outputs),
                "replans": list(self.replans),
                "consistency": dict(self.consistency),
                "delivery": dict(self.delivery),
                "events": list(self.events[-80:]),
                "errors": [redact_secrets(e) for e in self.errors],
                "status": self.status(),
            }

    def to_dict(self) -> dict:
        with self._state_lock:
            return {
                "schema": 2, "project_id": self.project_id,
                "name": self.name, "out_dir": str(self.out_dir),
                "request": self.request, "stage": self.stage,
                "confirmed": bool(self.confirmed),
                "primary_reference_index": int(self.primary_reference_index),
                "default_params": dict(self.default_params),
                "max_reworks": int(self.max_reworks),
                "keep_audio": bool(self.keep_audio),
                "material_signatures": dict(self.material_signatures),
                "consistency": dict(self.consistency),
                "delivery": dict(self.delivery),
                "references": [r.as_dict() for r in self.references],
                "targets": [t.as_dict() for t in self.targets],
                "shots": [s.as_dict() for s in self.shots],
                "outputs": list(self.outputs), "replans": list(self.replans),
                "events": list(self.events[-80:]),
                "errors": [redact_secrets(e) for e in self.errors],
                "created": self.created, "updated": self.updated,
            }

    @classmethod
    def from_dict(cls, data: dict, **kwargs: Any) -> "Workbench":
        data = dict(data or {})
        obj = cls(data.get("out_dir") or ".", name=str(data.get("name") or "未命名项目"),
                  project_id=str(data.get("project_id") or ""), **kwargs)
        known_ref = set(ReferenceMaterial.__dataclass_fields__)
        obj.references = [ReferenceMaterial(**{k: v for k, v in item.items()
                                               if k in known_ref})
                          for item in (data.get("references") or [])
                          if isinstance(item, dict)]
        known_target = set(TargetMaterial.__dataclass_fields__)
        obj.targets = [TargetMaterial(**{k: v for k, v in item.items()
                                         if k in known_target})
                       for item in (data.get("targets") or [])
                       if isinstance(item, dict)]
        obj.shots = [ShotSpec.from_dict(item) for item in (data.get("shots") or [])
                     if isinstance(item, dict)]
        obj.request = str(data.get("request") or "")
        obj.stage = str(data.get("stage") or "import")
        obj.confirmed = bool(data.get("confirmed", False))
        obj.primary_reference_index = int(data.get("primary_reference_index") or 0)
        obj.default_params.update(dict(data.get("default_params") or {}))
        obj.max_reworks = max(0, int(data.get("max_reworks", obj.max_reworks)))
        obj.outputs = [str(x) for x in (data.get("outputs") or [])]
        obj.replans = [dict(x) for x in (data.get("replans") or []) if isinstance(x, dict)]
        obj.events = [dict(x) for x in (data.get("events") or []) if isinstance(x, dict)]
        obj.errors = [str(x) for x in (data.get("errors") or [])]
        obj.created = str(data.get("created") or obj.created)
        obj.updated = str(data.get("updated") or obj.updated)
        obj.keep_audio = bool(data.get("keep_audio", True))
        obj.material_signatures = {str(k): dict(v) for k, v in
                                   (data.get("material_signatures") or {}).items()
                                   if isinstance(v, dict)}
        obj.consistency = dict(data.get("consistency") or {})
        obj.delivery = dict(data.get("delivery") or {})
        obj._reindex()
        return obj

    # ------------------------------------------------------------------
    # 最终交付（镜头拼接 + 音轨 + 完整性/音画校验 + 报告）
    # ------------------------------------------------------------------
    def _video_shots(self) -> list[ShotSpec]:
        """已完成且输出确为视频文件的镜头（生成式图片即使目标是视频也按图片交付）。"""
        return [s for s in self.shots if s.status == "done" and s.output
                and Path(s.output).is_file()
                and Path(s.output).suffix.lower() in
                (".mp4", ".mov", ".mkv", ".avi", ".webm")]

    def primary_output(self) -> str:
        """主输出（优先交付成片，其次已完成视频/图片镜头）。"""
        if self.delivery.get("video"):
            return str(self.delivery["video"])
        videos = self._video_shots()
        if videos:
            return videos[0].output
        imgs = [s for s in self.shots if s.status == "done" and s.output]
        return imgs[0].output if imgs else ""

    def _concat_videos(self, paths: list[str], out_path: Path) -> tuple[bool, str]:
        """把多个镜头输出拼成一条视频：优先无损 concat，失败则逐帧重编码。"""
        from ..core import audio, video_write

        if not paths:
            return False, "没有可拼接的镜头视频"
        if len(paths) == 1:
            try:
                shutil.copyfile(paths[0], str(out_path))
                return True, "单镜头直接输出"
            except OSError as exc:
                return False, f"复制镜头视频失败：{exc}"
        if audio.available():
            ok, note = audio.concat_videos(paths, str(out_path))
            if ok and out_path.exists() and out_path.stat().st_size > 0:
                return True, f"{note}（{len(paths)} 个镜头）"
        try:
            import cv2

            cap0 = cv2.VideoCapture(paths[0])
            w = int(cap0.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
            h = int(cap0.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
            fps = float(cap0.get(cv2.CAP_PROP_FPS) or 25.0)
            cap0.release()
            if w <= 0 or h <= 0:
                return False, "无法读取镜头视频尺寸"
            writer = video_write.open_writer(str(out_path), fps, (w, h))
            n = 0
            try:
                for path in paths:
                    cap = cv2.VideoCapture(path)
                    while True:
                        ok, frame = cap.read()
                        if not ok or frame is None:
                            break
                        if (frame.shape[1], frame.shape[0]) != (w, h):
                            frame = cv2.resize(frame, (w, h), interpolation=cv2.INTER_AREA)
                        writer.write(frame)
                        n += 1
                    cap.release()
            finally:
                writer.release()
            if n <= 0:
                return False, "逐帧重编码没有写入任何帧"
            return True, f"逐帧重编码拼接 {n} 帧（{len(paths)} 个镜头）"
        except Exception as exc:
            return False, f"拼接失败：{exc}"

    def _write_delivery_report(self, result: dict) -> dict:
        """Write a report after delivery state is finalized and verify its contents."""
        report_path = self.out_dir / f"workbench_{self.project_id}_report.json"
        result["report_path"] = str(report_path)
        with self._state_lock:
            self.delivery = dict(result)
            self._set_stage("deliver" if result.get("verified") else "blocked",
                            str(result.get("message") or "交付校验未通过"))
            report_doc = self.report()
        tmp = report_path.with_name(
            f"{report_path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            report_path.parent.mkdir(parents=True, exist_ok=True)
            with tmp.open("w", encoding="utf-8") as f:
                json.dump(report_doc, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            replace_with_retry(str(tmp), str(report_path))
            stored = json.loads(report_path.read_text("utf-8"))
            if stored.get("delivery") != result:
                raise WorkbenchError("交付报告回读内容与最终交付状态不一致")
            if report_path.stat().st_size <= 0:
                raise WorkbenchError("交付报告文件为空")
        except Exception as exc:
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)
            message = f"交付报告写入/校验失败：{type(exc).__name__}: {exc}"
            result["verified"] = False
            result["report_path"] = ""
            result["message"] = (str(result.get("message") or "交付未完成")
                                 + f"；{message}")
            with self._state_lock:
                self.errors.append(message)
                self.delivery = dict(result)
                self._set_stage("blocked", result["message"])
            return dict(result)
        return dict(result)

    def deliver(self, out_path: str | Path | None = None) -> dict:
        """交付仅在所有镜头输出有效且完整时 verified；总是先定状态再写报告。"""
        from ..core import audio
        from ..pipeline.video_task import VideoTaskState

        self.out_dir.mkdir(parents=True, exist_ok=True)
        with self._state_lock:
            shots = list(self.shots)
        done = [s for s in shots if s.status == "done"]
        if not done:
            message = "没有可交付的镜头结果：请先完成至少一个镜头并通过输出校验"
            # 失败定位到镜头：把各失败镜头的真实原因带进交付错误，
            # 便于任务台账 / UI 直接看到根因，而不是只有一句笼统提示。
            failed = [s for s in shots if s.status == "failed" and s.error]
            if failed:
                reasons = "；".join(f"{s.display_name}：{s.error}" for s in failed[:3])
                message += f"。失败原因：{reasons}"
                if len(failed) > 3:
                    message += f"（另有 {len(failed) - 3} 个失败镜头，详见任务报告）"
            with self._state_lock:
                self.delivery = {"time": _now(), "images": [], "video": "",
                                 "spliced": False, "audio_kept": False,
                                 "verified": False, "partial": False,
                                 "message": message, "report_path": ""}
                self._set_stage("blocked", message)
            raise WorkbenchError(message)
        incomplete = [s for s in shots if s.status != "done"]
        checks: list[dict] = []
        valid_done: list[ShotSpec] = []
        for shot in done:
            ok, message, info = self.verify_output_file(shot, shot.output)
            checks.append({"shot_id": shot.id, "ok": bool(ok),
                           "message": message, "info": info})
            if ok:
                valid_done.append(shot)
            else:
                with self._state_lock:
                    shot.status = "failed"
                    shot.error = f"交付前输出复验失败：{message}"
                    shot.message = shot.error
                    shot.note(shot.error)
                incomplete.append(shot)
        videos = [s for s in valid_done
                  if Path(s.output).suffix.lower() in
                  (".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v")]
        video_paths = {s.output for s in videos}
        images = [s.output for s in valid_done if s.output not in video_paths]
        result: dict = {"time": _now(), "images": images, "video": "", "spliced": False,
                        "audio_kept": False, "verified": False, "partial": False,
                        "output_checks": checks, "message": "", "report_path": ""}
        if incomplete or not valid_done:
            result["partial"] = bool(valid_done)
            details = [f"{s.display_name}：{s.status_label}"
                       + (f"（{s.error}）" if s.error else "") for s in incomplete]
            result["message"] = (
                "部分结果可用，但存在未完成/失败镜头；未标记为完整交付。"
                + (" " + "；".join(details) if details else ""))
            with self._state_lock:
                self.consistency = self.consistency_report()
            result["consistency"] = dict(self.consistency)
            return self._write_delivery_report(result)

        if videos:
            target_out = (Path(out_path) if out_path else
                          (self.out_dir / f"workbench_{self.project_id}.mp4"))
            if target_out.parent == Path("."):
                target_out = self.out_dir / target_out.name
            if target_out.exists():
                target_out = target_out.with_name(
                    f"{target_out.stem}_{time.strftime('%Y%m%d_%H%M%S')}{target_out.suffix}")
            tmp = target_out.with_name(target_out.stem + "_video_only.mp4")
            ok, note = self._concat_videos([s.output for s in videos], tmp)
            if not ok:
                result["message"] = f"最终视频拼接失败：{note}"
                result["partial"] = True
                result["consistency"] = self.consistency_report()
                return self._write_delivery_report(result)
            result["spliced"] = len(videos) > 1
            audio_note = "未合并音轨"
            src_target = videos[0].target
            source_has_audio = bool(Path(src_target).is_file()
                                    and audio.probe(str(src_target)).get("audio"))
            if self.keep_audio and source_has_audio:
                if not audio.available():
                    result["message"] = "源素材含音轨，但 FFmpeg 不可用；完整交付失败"
                    result["partial"] = True
                    result["consistency"] = self.consistency_report()
                    return self._write_delivery_report(result)
                merged, detail = audio.mux_audio(str(tmp), str(src_target), str(target_out))
                if not merged:
                    result["message"] = f"源素材音轨合并失败：{detail}；未标记为完整交付"
                    result["partial"] = True
                    result["video"] = str(tmp) if tmp.is_file() else ""
                    result["consistency"] = self.consistency_report()
                    return self._write_delivery_report(result)
                tmp.unlink(missing_ok=True)
                audio_note = detail
                result["audio_kept"] = bool(audio.probe(str(target_out)).get("audio"))
                if not result["audio_kept"]:
                    result["message"] = "FFmpeg 报告合并成功，但最终文件没有音轨"
                    result["partial"] = True
                    result["video"] = str(target_out)
                    result["consistency"] = self.consistency_report()
                    return self._write_delivery_report(result)
            else:
                shutil.move(str(tmp), str(target_out))
                audio_note = ("源素材没有音轨" if self.keep_audio and not source_has_audio
                              else "未合并音轨")
            expect_frames = sum(max(1, int(s.end_frame) - int(s.start_frame)) for s in videos)
            # 帧率优先用素材分析结果（与镜头规划一致），其次视频探测，最后默认 25fps
            fps = 0.0
            mat = next((t for t in self.targets if t.path == src_target), None)
            if mat is not None and float(mat.fps or 0) > 0:
                fps = float(mat.fps)
            if fps <= 0:
                try:
                    from ..core import media

                    info = media.probe(str(src_target))
                    fps = float(getattr(info, "fps", 0.0) or 0.0) if info else 0.0
                except Exception as exc:  # 探测失败不阻断交付，按默认 25fps 校验
                    self._event(f"源视频帧率探测失败，按 25fps 校验：{exc}", stage="deliver")
            if fps <= 0:
                fps = 25.0
            ok_out, msg_out, out_info = VideoTaskState.validate_output(
                target_out, expect_frames, fps, audio_seconds=0.0)
            result.update({"video": str(target_out), "verified": bool(ok_out),
                           "verify_message": msg_out, "audio_note": audio_note,
                           "output_info": out_info, "frames_expected": expect_frames,
                           "fps": fps})
            result["message"] = f"{note}；{audio_note}；{msg_out}"
            if not ok_out:
                self.errors.append(f"交付校验未通过：{msg_out}")
        else:
            result["verified"] = True
            result["message"] = "图片镜头结果已就绪"
        result["consistency"] = self.consistency_report()
        if videos and result.get("verified"):
            ok, message, info = self.verify_output_file(
                videos[0], result.get("video") or "",
                expected_frames=expect_frames, fps_override=fps)
            result["final_video_check"] = info
            if not ok:
                result["verified"] = False
                result["partial"] = True
                result["verify_message"] = message
                result["message"] = f"最终成片复验失败：{message}"
        return self._write_delivery_report(result)

    def save(self, path: str | Path | None = None) -> str:
        """保存项目：线程锁 + 唯一临时文件 + 原子替换 + 旧文件备份（.bak）。

        失败抛 ``WorkbenchError``（带原因），绝不留下半个 JSON 覆盖正常项目。
        """
        target = Path(path) if path else (self.project_path or
                                          (self.out_dir / f"workbench_{self.project_id}.json"))
        with self._save_lock:
            tmp = target.with_name(
                f"{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                with self._state_lock:
                    self.updated = _now()
                    payload = json.dumps(self.to_dict(), ensure_ascii=False, indent=2)
                tmp.write_text(payload, "utf-8")
                if target.exists():
                    try:
                        shutil.copyfile(target, target.with_suffix(target.suffix + ".bak"))
                    except OSError as exc:  # 备份失败不阻断保存，但记录
                        self._event(f"备份旧项目文件失败（继续保存）：{exc}",
                                    stage=self.stage)
                replace_with_retry(str(tmp), str(target))
            except Exception as exc:
                # 保存失败：清理临时文件，原项目文件保持不变
                with contextlib.suppress(OSError):
                    tmp.unlink(missing_ok=True)
                raise WorkbenchError(
                    f"项目保存失败：{target}（{type(exc).__name__}: {exc}）") from exc
            with self._state_lock:
                self.project_path = target
        self._event(f"项目已保存：{target.name}", stage=self.stage)
        return str(target)

    def reconcile_after_load(self) -> list[str]:
        """Recover interrupted shots and reject stale delivered-file records."""
        notes: list[str] = []
        with self._state_lock:
            for shot in self.shots:
                if shot.status == "running":
                    shot.status = "interrupted"
                    shot.error = "上次程序退出时镜头执行中断；可安全续跑"
                    shot.message = shot.error
                    shot.note(shot.error)
                    notes.append(f"{shot.display_name} 执行中断，已恢复为待执行")
                elif shot.status == "done":
                    ok, message, info = self.verify_output_file(shot, shot.output)
                    if not ok:
                        shot.status = "failed"
                        shot.error = f"已完成镜头输出不可恢复：{message}"
                        shot.message = shot.error
                        shot.stale = True
                        shot.quality["recovery_output_check"] = info
                        shot.note(shot.error)
                        notes.append(shot.error)
            if self.delivery.get("verified"):
                delivery_error = ""
                for path in (self.delivery.get("images") or []):
                    if not Path(str(path)).is_file():
                        delivery_error = f"交付图片文件丢失：{path}"
                        break
                video = str(self.delivery.get("video") or "")
                if not delivery_error and video:
                    if not Path(video).is_file():
                        delivery_error = f"交付视频文件丢失：{video}"
                    else:
                        # 交付成片是拼接/合并后的新文件，不等于任何镜头输出；
                        # 用交付时记录的期望帧数/帧率直接复验成片本身。
                        video_shots = [s for s in self.shots
                                       if s.status == "done"
                                       and Path(s.output).suffix.lower() in
                                       (".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v")]
                        base = next((s for s in self.shots if s.output == video),
                                    None) or (video_shots[0] if video_shots else None)
                        if base is None:
                            delivery_error = f"交付视频没有关联的镜头：{video}"
                        else:
                            expected = int(self.delivery.get("frames_expected") or 0)
                            fps_saved = float(self.delivery.get("fps") or 0.0)
                            ok, message, _info = self.verify_output_file(
                                base, video,
                                expected_frames=expected if expected > 0 else None,
                                fps_override=fps_saved if fps_saved > 0 else None)
                            if not ok:
                                delivery_error = f"交付视频不可恢复：{message}"
                report_path = str(self.delivery.get("report_path") or "")
                if not delivery_error and not report_path:
                    delivery_error = "交付状态缺少报告路径"
                if not delivery_error:
                    try:
                        report = json.loads(Path(report_path).read_text("utf-8"))
                        if report.get("delivery") != self.delivery:
                            delivery_error = "交付报告与项目交付状态不一致"
                    except Exception as exc:
                        delivery_error = f"交付报告无法恢复：{type(exc).__name__}: {exc}"
                if delivery_error:
                    self.delivery["verified"] = False
                    self.delivery["message"] = delivery_error
                    self.errors.append(delivery_error)
                    notes.append(delivery_error)
            if notes:
                self.recovery_notes.extend(notes)
                self._set_stage(self._final_stage(), "项目恢复检查：" + "；".join(notes))
        return notes

    @classmethod
    def load_checked(cls, path: str | Path, **kwargs: Any) -> tuple["Workbench | None", str]:
        """读取项目文件，损坏时返回明确中文错误（供界面提示 / 测试断言）。"""
        p = Path(path)
        if not p.is_file():
            return None, f"项目文件不存在：{p}"
        try:
            raw = p.read_text("utf-8")
        except OSError as exc:
            return None, f"项目文件无法读取：{p}（{exc}）"
        try:
            data = json.loads(raw)
        except Exception as exc:
            return None, f"项目文件损坏（JSON 无法解析）：{p}（{exc}）"
        if not isinstance(data, dict):
            return None, f"项目文件格式不正确（顶层不是对象）：{p}"
        if "shots" in data and not isinstance(data.get("shots"), list):
            return None, f"项目文件内容不完整（shots 字段类型错误）：{p}"
        try:
            obj = cls.from_dict(data, **kwargs)
        except Exception as exc:
            return None, f"项目内容不完整：{p}（{exc}）"
        obj.project_path = p
        obj.reconcile_after_load()
        return obj, ""

    @classmethod
    def load(cls, path: str | Path, **kwargs: Any) -> "Workbench":
        obj, err = cls.load_checked(path, **kwargs)
        if obj is None:
            raise WorkbenchError(err)
        return obj

    def resume(self, progress: Callable[[int, str], None] | None = None) -> dict:
        """继续执行未完成的项目：已完成的镜头不会重复处理（素材变化会重新检查）。"""
        if not self.confirmed and self.shots:
            self.confirmed = True
        self.reset_cancel()
        self.refresh_materials()
        self._event("从项目文件继续执行", stage=self.stage)
        return self.execute(progress=progress)


