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

import json
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..pipeline.shot_plan import ShotPlan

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
}
SHOT_STATUS_LABELS = {
    "pending": "待执行", "running": "执行中", "done": "已完成",
    "failed": "失败", "blocked": "不可用（能力未就绪）", "skipped": "已跳过",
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
    status: str = "pending"                   # pending|running|done|failed|blocked
    attempts: int = 0
    rework_count: int = 0
    replan_round: int = 0
    output: str = ""
    report: str = ""
    quality: dict = field(default_factory=dict)
    score: float = 0.0
    error: str = ""
    message: str = ""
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

    def note(self, text: str) -> None:
        self.history.append({"time": _now(), "status": self.status,
                             "message": str(text)[:300]})
        if len(self.history) > 50:
            del self.history[:25]

    def as_dict(self) -> dict:
        data = asdict(self)
        data.update({"frames": self.frames, "status_label": self.status_label,
                     "capability_label": self.capability_label})
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "ShotSpec":
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in (data or {}).items() if k in known})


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


def default_executor(shot: ShotSpec, project: "Workbench") -> dict:
    """默认执行器：传统换脸走 ``assistant.run_image / run_video``。

    只处理 ``swap_faces`` 能力；生成式镜头由 ``generative`` 单独处理，
    绝不在这里拿换脸冒充生成结果。
    """
    if shot.capability != CAP_SWAP:
        return {"ok": False, "message": "默认执行器只处理传统换脸；生成式请走生成式服务"}
    source = project.primary_reference()
    if not source:
        return {"ok": False, "message": "缺少参考照片"}
    from . import assistant

    params = dict(shot.params or {})
    try:
        if shot.kind == "video":
            res = assistant.run_video(
                source, shot.target, shot.requirement or project.request,
                str(project.out_dir), use_ai=True,
                max_frames=int(params.get("max_frames") or 0),
                threshold_override=params.get("threshold"),
                segment_frames=int(params.get("segment_frames") or assistant.SEGMENT_FRAMES),
                force_restore=params.get("restore"))
        else:
            res = assistant.run_image(
                source, shot.target, shot.requirement or project.request,
                str(project.out_dir), use_ai=True,
                threshold_override=params.get("threshold"))
    except Exception as exc:
        return {"ok": False, "message": f"{type(exc).__name__}: {exc}"}
    return {"ok": True, "output": str(res.get("output") or ""),
            "report": str(res.get("report") or ""),
            "quality": dict(res.get("quality") or {}),
            "score": 0.0,
            "message": "换脸任务完成"}


class Workbench:
    """AI 工作台项目：素材 → 需求 → 规划 → 确认 → 执行 → 质检 → 返工 → 交付。"""

    def __init__(self, out_dir: str | Path, *, name: str = "未命名项目",
                 project_path: str | Path | None = None,
                 executor: Callable[[ShotSpec, "Workbench"], dict] | None = None,
                 analyzer_ref: Callable[[str], dict] | None = None,
                 analyzer_target: Callable[[str], dict] | None = None,
                 generative_service: Any | None = None,
                 max_reworks: int = 1) -> None:
        self.out_dir = Path(out_dir)
        self.name = str(name or "未命名项目")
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
        self.created = _now()
        self.updated = self.created
        self._executor = executor or default_executor
        self._analyze_ref = analyzer_ref or default_analyze_reference
        self._analyze_target = analyzer_target or default_analyze_target
        self._generative = generative_service

    # ------------------------------------------------------------------
    # 事件与阶段
    # ------------------------------------------------------------------
    def _event(self, text: str, **extra: Any) -> None:
        event = {"time": _now(), "stage": self.stage, "message": str(text)[:300],
                 **extra}
        self.events.append(event)
        if len(self.events) > 300:
            del self.events[:150]
        self.updated = event["time"]

    def _set_stage(self, stage: str, note: str = "") -> None:
        self.stage = stage
        self._event(note or STAGE_LABELS.get(stage, stage), stage=stage)

    # ------------------------------------------------------------------
    # 素材导入 / 分析
    # ------------------------------------------------------------------
    def add_reference(self, path: str | Path) -> ReferenceMaterial:
        """导入一张参考照片或参考视频（可多次调用，支持多张参考照片）。"""
        raw = str(path)
        self._set_stage("analyze", f"分析参考素材：{Path(raw).name}")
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
        if not ref.ok:
            self.errors.append(f"参考素材不可用：{Path(raw).name}（{ref.error or '未知原因'}）")
        return ref

    def add_target(self, path: str | Path) -> TargetMaterial:
        """导入图片或视频目标素材（可混合导入多个）。"""
        raw = str(path)
        self._set_stage("analyze", f"分析目标素材：{Path(raw).name}")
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
        if not target.kind:
            self.errors.append(f"目标素材格式不支持：{Path(raw).name}")
        elif target.error:
            self.errors.append(f"目标素材不可用：{Path(raw).name}（{target.error}）")
        return target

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
                        id=f"shot_{index:04d}", index=index, target=target.path,
                        kind="video", start_frame=start,
                        end_frame=min(total, start + step), requirement=self.request,
                        params=dict(base), capability=cap))
            else:
                index += 1
                self.shots.append(ShotSpec(
                    id=f"shot_{index:04d}", index=index, target=target.path,
                    kind=target.kind, start_frame=0,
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
                *, shot_ids: list[str] | None = None) -> dict:
        """执行未完成的镜头：已完成的镜头不重复处理；生成式不可用时明确标记。"""
        if not self.confirmed:
            raise RuntimeError("方案尚未确认：请先调用 confirm() 再执行任务")
        todo = [s for s in self.shots
                if s.status != "done" and (shot_ids is None or s.id in shot_ids)]
        total = max(1, len(todo))
        for i, shot in enumerate(todo, start=1):
            if progress:
                progress(int(100 * (i - 1) / total), f"执行镜头 {shot.id}")
            self._execute_shot(shot)
        self._set_stage(self._final_stage(), "本轮执行结束")
        return self.status()

    def _execute_shot(self, shot: ShotSpec) -> None:
        shot.status = "running"
        shot.attempts += 1
        shot.error = ""
        shot.note(f"第 {shot.attempts} 次执行（{shot.capability_label}）")
        try:
            if shot.capability == CAP_SWAP:
                result = self._executor(shot, self) or {}
            else:
                result = self._run_generative(shot)
        except Exception as exc:
            result = {"ok": False, "message": f"执行异常：{type(exc).__name__}: {exc}"}
        if result.get("blocked"):
            shot.status = "blocked"
            shot.error = str(result.get("message") or "生成式服务不可用")
            shot.message = shot.error
            shot.note(f"生成式能力不可用：{shot.error}")
            return
        if not result.get("ok"):
            shot.status = "failed"
            shot.error = str(result.get("message") or "执行失败")
            shot.message = shot.error
            shot.note(f"执行失败：{shot.error}")
            return
        shot.output = str(result.get("output") or "")
        shot.report = str(result.get("report") or "")
        shot.quality = dict(result.get("quality") or {})
        shot.score = round(float(result.get("score") or 0.0), 4)
        shot.message = str(result.get("message") or "完成")
        shot.status = "done"
        shot.error = ""
        if shot.output and shot.output not in self.outputs:
            self.outputs.append(shot.output)
        shot.note("镜头完成")
        # 质量检查：不通过则自动返工（有次数上限，且只在有明确质量结论时）
        verdict = str(shot.quality.get("verdict") or "").lower()
        if verdict in ("retry", "fail") and shot.rework_count < self.max_reworks:
            self._auto_rework(shot, f"质量结论 {verdict}")

    def _auto_rework(self, shot: ShotSpec, reason: str) -> None:
        self._set_stage("rework", f"镜头 {shot.id} 自动返工：{reason}")
        shot.rework_count += 1
        shot.note(f"自动返工第 {shot.rework_count} 次：{reason}")
        # 返工参数：更保守的阈值 + 开启修复，只影响本镜头
        params = dict(shot.params or {})
        try:
            params["threshold"] = round(max(0.2, float(params.get("threshold", 0.45)) - 0.05), 3)
        except (TypeError, ValueError):
            params["threshold"] = 0.4
        params["restore"] = True
        shot.params = params
        shot.status = "pending"
        self._execute_shot(shot)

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
        if any(s.status == "failed" for s in self.shots):
            return "blocked"
        if any(s.status == "blocked" for s in self.shots):
            return "blocked"
        if any(s.status in ("pending", "running") for s in self.shots):
            return "execute"
        return "deliver"

    # ------------------------------------------------------------------
    # 状态 / 报告 / 项目持久化
    # ------------------------------------------------------------------
    def status(self) -> dict:
        counts = {key: 0 for key in SHOT_STATUS_LABELS}
        for shot in self.shots:
            counts[shot.status] = counts.get(shot.status, 0) + 1
        return {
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
                           "skipped": "skipped"}.get(shot.status, shot.status)
        return plan

    def report(self) -> dict:
        """完整任务报告：素材、需求、方案、镜头结果、质量、返工、重规划。"""
        return {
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
            "events": list(self.events[-80:]),
            "errors": list(self.errors),
            "status": self.status(),
        }

    def to_dict(self) -> dict:
        return {
            "schema": 1, "name": self.name, "out_dir": str(self.out_dir),
            "request": self.request, "stage": self.stage,
            "confirmed": bool(self.confirmed),
            "primary_reference_index": int(self.primary_reference_index),
            "default_params": dict(self.default_params),
            "max_reworks": int(self.max_reworks),
            "references": [r.as_dict() for r in self.references],
            "targets": [t.as_dict() for t in self.targets],
            "shots": [s.as_dict() for s in self.shots],
            "outputs": list(self.outputs), "replans": list(self.replans),
            "events": list(self.events[-80:]), "errors": list(self.errors),
            "created": self.created, "updated": self.updated,
        }

    @classmethod
    def from_dict(cls, data: dict, **kwargs: Any) -> "Workbench":
        data = dict(data or {})
        obj = cls(data.get("out_dir") or ".", name=str(data.get("name") or "未命名项目"),
                  **kwargs)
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
        return obj

    def save(self, path: str | Path | None = None) -> str:
        """保存项目（可继续编辑/续跑），写入采用临时文件 + 原子替换。"""
        target = Path(path) if path else (self.project_path or
                                          (self.out_dir / f"workbench_{self.name}.json"))
        target.parent.mkdir(parents=True, exist_ok=True)
        self.updated = _now()
        data = json.dumps(self.to_dict(), ensure_ascii=False, indent=2)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(data, "utf-8")
        os.replace(tmp, target)
        self.project_path = target
        return str(target)

    @classmethod
    def load(cls, path: str | Path, **kwargs: Any) -> "Workbench":
        p = Path(path)
        data = json.loads(p.read_text("utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"项目文件格式不正确：{p}")
        obj = cls.from_dict(data, **kwargs)
        obj.project_path = p
        return obj

    def resume(self, progress: Callable[[int, str], None] | None = None) -> dict:
        """继续执行未完成的项目：已完成的镜头不会重复处理。"""
        if not self.confirmed and self.shots:
            self.confirmed = True
        self._event("从项目文件继续执行", stage=self.stage)
        return self.execute(progress=progress)


