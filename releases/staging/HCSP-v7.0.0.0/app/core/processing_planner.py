"""统一策略决策引擎（ProcessingPlanner）。

根据素材分析结果、模型能力、设备性能和质量目标，生成处理计划。
为内容感知的自动合成调度系统提供核心决策能力。

设计原则：
- 根据素材特征（人脸数量、姿态、遮挡、光照、清晰度、运动）自动选择策略；
- 考虑设备能力（CPU/GPU、显存、并行度）自动降级处理分辨率和模型复杂度；
- 每个策略选择都记录原因，便于审计和调试；
- 支持图片和视频两种素材类型，视频支持镜头级独立策略；
- 不直接执行模型，只输出决策；执行由调用方（assistant.py）完成。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..core.material_analyzer import MaterialAnalysis, FaceAnalysis, ShotAnalysis
from ..core.settings import settings

__all__ = [
    "ProcessingPlan",
    "StrategyDecision",
    "ProcessingPlanner",
    "plan_processing",
]


# --------------------------------------------------------------------------
# 数据模型
# --------------------------------------------------------------------------

@dataclass
class StrategyDecision:
    """单个模块的策略决策。"""
    module: str                    # 模块名：detect / align / swap / restore / fuse / enhance
    enabled: bool                  # 是否启用
    model: str | None              # 推荐模型名（None=使用默认）
    params: dict[str, Any]         # 模块专用参数
    reason: str                    # 决策中文原因（界面/报告直接展示）
    cost: str = "low"              # low | medium | high
    fallback: str = ""             # 失败时的降级路径
    device_hint: str = "auto"      # cpu | cuda | auto


@dataclass
class ProcessingPlan:
    """处理计划：一套完整的策略决策。"""
    material_kind: str             # "image" | "video"
    overall_strategy: str          # 总体策略描述
    decisions: list[StrategyDecision] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    quality_gates: dict[str, Any] = field(default_factory=dict)
    estimated_seconds: float = 0.0
    device: str = "CPU"

    def get(self, module: str) -> StrategyDecision | None:
        for d in self.decisions:
            if d.module == module:
                return d
        return None

    def enabled(self, module: str) -> bool:
        d = self.get(module)
        return bool(d and d.enabled)

    def as_dict(self) -> dict:
        return {
            "material_kind": self.material_kind,
            "overall_strategy": self.overall_strategy,
            "decisions": [
                {"module": d.module, "enabled": d.enabled, "model": d.model,
                 "params": d.params, "reason": d.reason, "cost": d.cost,
                 "fallback": d.fallback, "device_hint": d.device_hint}
                for d in self.decisions
            ],
            "notes": list(self.notes),
            "quality_gates": dict(self.quality_gates),
            "estimated_seconds": self.estimated_seconds,
            "device": self.device,
        }


# --------------------------------------------------------------------------
# 决策引擎
# --------------------------------------------------------------------------

class ProcessingPlanner:
    """统一策略决策引擎。

    根据 MaterialAnalysis 生成 ProcessingPlan。
    """

    def __init__(self) -> None:
        self._device = self._detect_device()

    # ------------------------------------------------------------------
    # 公共入口
    # ------------------------------------------------------------------

    def plan(self, analysis: MaterialAnalysis,
             quality_target: float = 0.75,
             user_preferences: dict[str, Any] | None = None
             ) -> ProcessingPlan:
        """根据素材分析生成处理计划。

        Args:
            analysis: 素材分析结果
            quality_target: 质量目标分数（0~1，越高要求越严格）
            user_preferences: 用户偏好（如强制开启/关闭某些模块）

        Returns:
            ProcessingPlan 实例
        """
        prefs = dict(user_preferences or {})
        device = prefs.get("device", self._device)

        if analysis.kind == "video":
            return self._plan_video(analysis, quality_target, prefs, device)
        return self._plan_image(analysis, quality_target, prefs, device)

    # ------------------------------------------------------------------
    # 图片计划
    # ------------------------------------------------------------------

    def _plan_image(self, analysis: MaterialAnalysis,
                    quality_target: float,
                    prefs: dict[str, Any],
                    device: str) -> ProcessingPlan:
        """为单张图片生成处理计划。"""
        decisions: list[StrategyDecision] = []
        notes: list[str] = []

        # 1. 检测策略
        det_enabled = analysis.face_count > 0 or True  # 始终检测
        det_model = "yunet"
        det_reason = "YuNet 人脸定位 + 五点关键点"
        if analysis.face_count == 0:
            det_reason += "（未检测到人脸，将按无人脸处理）"
        decisions.append(StrategyDecision(
            module="detect", enabled=True, model=det_model,
            params={"max_side": 1280},
            reason=det_reason, cost="low", device_hint=device))

        # 2. 对齐策略
        align_model = "arcface_5point"
        align_reason = "五点关键点仿射对齐"
        side_faces = [f for f in analysis.faces if f.pose_score > 0.30]
        if side_faces:
            align_reason += "（侧脸检测，姿态匹配已启用）"
        decisions.append(StrategyDecision(
            module="align", enabled=True, model=align_model,
            params={"template": "arcface_128"},
            reason=align_reason, cost="low", device_hint=device))

        # 3. 合成策略
        swap_model = "inswapper_128"
        swap_reason = "InSwapper 128 换脸 + emap 特征映射"
        swap_params: dict[str, Any] = {"color": True, "feather": 0.22}

        # 根据人脸大小调整像素增强
        if analysis.min_face_size > 0 and analysis.min_face_size < 64:
            swap_params["pixel_boost"] = 256
            swap_reason += "（小人脸，启用 256px 像素增强）"
        elif analysis.min_face_size > 0 and analysis.min_face_size < 96:
            swap_params["pixel_boost"] = 256
            swap_reason += "（中等人脸，启用 256px 像素增强）"
        else:
            swap_params["pixel_boost"] = 0
            swap_reason += "（人脸尺寸充足，使用原生分辨率）"

        # 根据姿态调整
        if side_faces:
            swap_params["only_largest"] = False
            swap_reason += "（侧脸存在，不限制只换最大脸）"

        # 根据遮挡调整
        if analysis.occlusion_ratio >= 0.30:
            swap_params["occlusion_gate"] = True
            swap_reason += "（检测到遮挡，启用遮挡门禁）"

        cost = "high" if swap_params.get("pixel_boost", 0) > 0 else "medium"
        decisions.append(StrategyDecision(
            module="swap", enabled=True, model=swap_model,
            params=swap_params, reason=swap_reason, cost=cost,
            device_hint=device))

        # 4. 区域保护与融合策略
        fuse_model = "lab_blend"
        fuse_reason = "LAB 颜色匹配 + 融合羽化"
        fuse_params: dict[str, Any] = {"color": True, "feather": 0.22}

        has_glasses = any(f.glasses_ratio >= 0.02 for f in analysis.faces)
        has_hair = any(f.hair_ratio >= 0.04 for f in analysis.faces)
        if has_glasses or has_hair or analysis.occlusion_ratio >= 0.12:
            fuse_params["face_parsing"] = True
            fuse_reason += "（人脸解析保护眼镜/头发/遮挡区域）"
            cost = "high"
        else:
            fuse_params["face_parsing"] = False

        decisions.append(StrategyDecision(
            module="fuse", enabled=True, model=fuse_model,
            params=fuse_params, reason=fuse_reason, cost=cost,
            fallback="回退椭圆羽化遮罩", device_hint=device))

        # 5. 修复策略（条件触发）
        restore_enabled = False
        restore_model = None
        restore_params: dict[str, Any] = {}
        restore_reason = "跳过修复（画面已足够清晰）"

        blurry = analysis.sharpness < 30 or analysis.blur_ratio > 0.3
        small_face = analysis.min_face_size > 0 and analysis.min_face_size < 64
        force_restore = prefs.get("force_restore", False)

        if force_restore or blurry or small_face:
            restore_enabled = True
            if analysis.sharpness < 20:
                restore_model = "codeformer"
                restore_params = {"strength": 0.65, "fidelity": 0.7}
                restore_reason = "人脸明显模糊，启用 CodeFormer 适度修复"
            elif analysis.sharpness < 45:
                restore_model = "gfpgan_1.4"
                restore_params = {"strength": 0.55}
                restore_reason = "人脸偏软，启用 GFPGAN 轻度修复"
            elif small_face:
                restore_model = "gfpgan_1.4"
                restore_params = {"strength": 0.45}
                restore_reason = "人脸偏小，轻度修复补充细节"
            else:
                restore_model = "gfpgan_1.4"
                restore_params = {"strength": 0.50}
                restore_reason = "启用适度人脸修复"

            if device.upper() == "CPU":
                restore_params["strength"] = min(restore_params.get("strength", 0.5), 0.5)
                restore_reason += "（CPU 环境，降低修复强度以保速度）"

        decisions.append(StrategyDecision(
            module="restore", enabled=restore_enabled, model=restore_model,
            params=restore_params, reason=restore_reason, cost="high",
            fallback="GFPGAN 失败时回退 USM 锐化", device_hint=device))

        # 6. 增强策略（超分辨率，可选）
        enhance_enabled = False
        enhance_model = None
        enhance_params: dict[str, Any] = {}
        enhance_reason = "跳过超分辨率（分辨率已足够）"

        short_side = min(analysis.width, analysis.height)
        if short_side < 540 or prefs.get("force_upscale", False):
            enhance_enabled = True
            enhance_model = "lanczos"
            enhance_params = {"scale": 2}
            enhance_reason = f"输出短边仅 {short_side}px，启用超分辨率"
            if device.upper() == "CPU":
                enhance_reason += "（CPU 环境，使用 Lanczos 而非 AI 超分）"

        decisions.append(StrategyDecision(
            module="enhance", enabled=enhance_enabled, model=enhance_model,
            params=enhance_params, reason=enhance_reason, cost="high",
            fallback="回退原分辨率输出", device_hint=device))

        # 7. 质量门禁
        quality_gates = {
            "identity_required": True,
            "identity_threshold": 0.45,
            "occlusion_gate": analysis.occlusion_ratio >= 0.30,
            "min_coverage": 0.60,
        }

        # 总体策略描述
        strategy_parts = []
        if restore_enabled:
            strategy_parts.append("修复")
        if enhance_enabled:
            strategy_parts.append("超分")
        if has_glasses or has_hair:
            strategy_parts.append("区域保护")
        if side_faces:
            strategy_parts.append("姿态适配")
        if not strategy_parts:
            strategy_parts.append("标准合成")

        overall = " + ".join(strategy_parts)

        # 估算耗时
        est_seconds = self._estimate_image_seconds(decisions, device)

        return ProcessingPlan(
            material_kind="image",
            overall_strategy=overall,
            decisions=decisions,
            notes=notes,
            quality_gates=quality_gates,
            estimated_seconds=est_seconds,
            device=device,
        )

    # ------------------------------------------------------------------
    # 视频计划（镜头级）
    # ------------------------------------------------------------------

    def _plan_video(self, analysis: MaterialAnalysis,
                    quality_target: float,
                    prefs: dict[str, Any],
                    device: str) -> ProcessingPlan:
        """为视频生成镜头级处理计划。"""
        decisions: list[StrategyDecision] = []
        notes: list[str] = []

        # 1. 检测策略（视频：提高检测频率）
        decisions.append(StrategyDecision(
            module="detect", enabled=True, model="yunet",
            params={"max_side": 960, "detect_every_n_frames": 1},
            reason="视频逐帧人脸检测，镜头切换后重新检测",
            cost="low", device_hint=device))

        # 2. 对齐策略
        decisions.append(StrategyDecision(
            module="align", enabled=True, model="arcface_5point",
            params={"template": "arcface_128", "track_landmarks": True},
            reason="视频人脸关键点跟踪与姿态匹配",
            cost="low", device_hint=device))

        # 3. 合成策略（视频：强调时间一致性）
        swap_params: dict[str, Any] = {
            "color": True, "feather": 0.22,
            "temporal_smoothing": True,
            "identity_guard": True,
        }
        swap_reason = "InSwapper 128 视频换脸 + 时间平滑 + 身份保护"

        # 根据镜头特征调整
        if analysis.shots:
            fast_motion_shots = [s for s in analysis.shots if s.motion > 30]
            if fast_motion_shots:
                swap_params["detect_every_n_frames"] = 1
                swap_params["reduce_complexity_on_fast_motion"] = True
                swap_reason += "（快速运动镜头，提高检测频率，降低处理强度）"

        if analysis.side_ratio > 0.35:
            swap_params["only_largest"] = False
            swap_reason += "（侧脸较多，放宽身份匹配限制）"

        if analysis.occlusion_ratio >= 0.20:
            swap_params["occlusion_gate"] = True
            swap_reason += "（检测到遮挡，启用遮挡门禁保护）"

        cost = "high"
        decisions.append(StrategyDecision(
            module="swap", enabled=True, model="inswapper_128",
            params=swap_params, reason=swap_reason, cost=cost,
            device_hint=device))

        # 4. 融合策略
        fuse_params: dict[str, Any] = {
            "color": True, "feather": 0.25,
            "temporal_consistency": True,
        }
        fuse_reason = "LAB 颜色匹配 + 时间一致性融合"

        if analysis.side_ratio > 0.30 or analysis.occlusion_ratio >= 0.15:
            fuse_params["face_parsing"] = True
            fuse_reason += "（人脸解析保护，避免遮挡区域被覆盖）"
            cost = "high"

        decisions.append(StrategyDecision(
            module="fuse", enabled=True, model="lab_blend",
            params=fuse_params, reason=fuse_reason, cost=cost,
            fallback="回退椭圆羽化遮罩", device_hint=device))

        # 5. 修复策略（视频：只对问题片段修复）
        restore_enabled = False
        restore_model = None
        restore_params: dict[str, Any] = {}
        restore_reason = "跳过修复（视频已足够清晰）"

        if analysis.blur_ratio > 0.3 or analysis.sharpness < 40:
            restore_enabled = True
            restore_model = "gfpgan_1.4"
            restore_params = {"strength": 0.50, "temporal_consistency": True}
            restore_reason = ("视频人脸偏模糊，启用适度修复；"
                             "仅对低质量片段应用修复")

            if device.upper() == "CPU":
                restore_params["strength"] = min(restore_params.get("strength", 0.5), 0.4)
                restore_params["skip_fast_motion"] = True
                restore_reason += "（CPU 环境，降低强度并跳过快速运动帧）"

        decisions.append(StrategyDecision(
            module="restore", enabled=restore_enabled, model=restore_model,
            params=restore_params, reason=restore_reason, cost="high",
            fallback="仅对问题片段修复，其余帧保持原样", device_hint=device))

        # 6. 质量门禁（视频：增加时间一致性门禁）
        quality_gates = {
            "identity_required": True,
            "identity_threshold": 0.45,
            "identity_std_threshold": 0.10,   # 身份跨帧漂移阈值
            "flicker_threshold": 28.0,         # 闪烁阈值
            "occlusion_gate": analysis.occlusion_ratio >= 0.30,
            "temporal_consistency_required": True,
            "min_coverage": 0.60,
        }

        # 总体策略描述
        strategy_parts = ["视频逐帧合成"]
        if restore_enabled:
            strategy_parts.append("分段修复")
        if analysis.shots and len(analysis.shots) > 1:
            strategy_parts.append("镜头级策略")
        if analysis.motion_mean > 20:
            strategy_parts.append("运动适配")

        overall = " + ".join(strategy_parts)

        # 估算耗时
        est_seconds = self._estimate_video_seconds(decisions, analysis, device)

        return ProcessingPlan(
            material_kind="video",
            overall_strategy=overall,
            decisions=decisions,
            notes=notes,
            quality_gates=quality_gates,
            estimated_seconds=est_seconds,
            device=device,
        )

    # ------------------------------------------------------------------
    # 内部辅助
    # ------------------------------------------------------------------

    def _detect_device(self) -> str:
        """检测当前设备类型。"""
        try:
            from ..engines import registry as _reg
            st = _reg.engine().status
            if st.get("provider", "").upper().find("CUDA") >= 0:
                return "CUDA"
        except Exception:
            pass
        return "CPU"

    def _estimate_image_seconds(self, decisions: list[StrategyDecision],
                                device: str) -> float:
        """估算图片处理耗时（秒）。"""
        base = 1.0  # 检测+对齐+合成基础耗时
        for d in decisions:
            if d.module == "restore" and d.enabled:
                base += 2.0 if device.upper() == "CPU" else 0.5
            if d.module == "enhance" and d.enabled:
                base += 3.0 if device.upper() == "CPU" else 1.0
            if d.module == "fuse" and d.params.get("face_parsing"):
                base += 0.5
        return round(base, 1)

    def _estimate_video_seconds(self, decisions: list[StrategyDecision],
                                analysis: MaterialAnalysis,
                                device: str) -> float:
        """估算视频处理耗时（秒/100帧）。"""
        base = 0.8  # 每帧基础耗时
        fps_factor = max(1.0, analysis.fps / 25.0)
        for d in decisions:
            if d.module == "restore" and d.enabled:
                base += 1.5 if device.upper() == "CPU" else 0.4
            if d.module == "fuse" and d.params.get("face_parsing"):
                base += 0.3
        return round(base * fps_factor, 1)


# --------------------------------------------------------------------------
# 便捷函数
# --------------------------------------------------------------------------

def plan_processing(analysis: MaterialAnalysis,
                    quality_target: float = 0.75,
                    user_preferences: dict[str, Any] | None = None
                    ) -> ProcessingPlan:
    """便捷函数：根据素材分析生成处理计划。

    Args:
        analysis: 素材分析结果
        quality_target: 质量目标分数（0~1）
        user_preferences: 用户偏好

    Returns:
        ProcessingPlan 实例
    """
    planner = ProcessingPlanner()
    return planner.plan(analysis, quality_target=quality_target,
                        user_preferences=user_preferences)
