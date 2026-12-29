"""智能工具调度（v6.1）：按素材条件决定是否调用增强模块。

设计原则（对应 v6.1 方案第四章）：

- 条件触发：只有检测到对应问题才调用工具（模糊→修复、眼镜/遮挡→解析、
  色差→光照匹配、低分辨率→超分……）；
- 资源管理：实时模式只启用轻量模块，修复/超分/模型对比一律跳过；
- 模型选择：按人脸清晰度与可用模型给出推荐（CodeFormer / GFPGAN / USM）；
- 效果验证与失败回退：每个模块都带 fallback 说明，由调用方在执行后复检；
- 避免重复处理：已经足够清晰/光照一致时显式跳过，并写明原因；
- Pixel Boost 与 Real-ESRGAN 严格区分：仅作为处理分辨率提升，不宣称 AI 超分。

本模块只做“决策”，不直接执行模型；``assistant`` / ``swap`` 等调用方
读取 ``SchedulePlan`` 后执行，并把决策写入任务台账。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class Decision:
    name: str                 # 模块名：landmarker / face_parsing / illumination_match ...
    run: bool                 # 是否执行
    reason: str               # 中文原因（界面/报告直接展示）
    strength: float = 0.0     # 建议强度（0~1，模块不适用时为 0）
    params: dict[str, Any] = field(default_factory=dict)
    fallback: str = ""        # 失败时的降级路径
    cost: str = "low"         # low | medium | high


@dataclass
class SchedulePlan:
    mode: str = "offline"
    decisions: list[Decision] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    resources: dict[str, Any] = field(default_factory=dict)

    def get(self, name: str) -> Decision | None:
        for d in self.decisions:
            if d.name == name:
                return d
        return None

    def enabled(self, name: str) -> bool:
        d = self.get(name)
        return bool(d and d.run)

    def strength(self, name: str, default: float = 0.0) -> float:
        d = self.get(name)
        if d is None or not d.run:
            return default
        return float(d.strength if d.strength > 0 else default)

    def summary(self) -> str:
        if not self.decisions:
            return "未调度任何增强模块"
        bits = []
        for d in self.decisions:
            if d.name in ("quality_check",):
                continue
            bits.append(f"{d.name}={'执行' if d.run else '跳过'}（{d.reason}）")
        return "；".join(bits)

    def as_dict(self) -> dict:
        return {"mode": self.mode,
                "decisions": [asdict(d) for d in self.decisions],
                "notes": list(self.notes), "resources": dict(self.resources),
                "summary": self.summary()}


def _num(ctx: dict, key: str, default: float = 0.0) -> float:
    try:
        value = ctx.get(key)
        return float(default if value is None else value)
    except (TypeError, ValueError):
        return float(default)


def _setting(key: str, default):
    try:
        from .settings import settings

        return settings.get(key, default)
    except Exception:
        return default


def _bool(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _illumination_cap() -> float:
    """设置里的光照匹配强度作为自适应强度的上限（0~1）。"""
    try:
        return max(0.0, min(1.0, float(_setting("illumination_match_strength", 1.0))))
    except (TypeError, ValueError):
        return 1.0


def illumination_decision(color_de: float, face_diff: float = 0.0,
                          color_step: float = 0.0, *, requested: bool = False,
                          faces: int = 1, enabled: bool = True) -> tuple[bool, float, str]:
    """v6.2.1 光照匹配强度映射：ΔE <2 跳过 / 2–6 → 0.75 / 6–20 → 0.85 / ≥20 → 1.0。

    兼容原有局部亮度差（face_diff ≥14）与内外圈亮度差（color_step ≥0.08）触发；
    ``illumination_match_strength`` 作为上限，用户在设置里调低时全局生效。
    """
    if not enabled:
        return False, 0.0, "设置中已关闭颜色与光照匹配"
    if faces <= 0:
        return False, 0.0, "没有人脸，跳过颜色匹配"
    if color_de >= 20.0:
        strength, why = 1.0, f"肤色差异较大（ΔE {color_de:.1f}），启用完整 LAB 光照匹配"
    elif color_de >= 6.0:
        strength, why = 0.85, f"肤色差异明显（ΔE {color_de:.1f}），启用 LAB 光照匹配（强度 0.85）"
    elif color_de >= 2.0:
        strength, why = 0.75, f"肤色略有差异（ΔE {color_de:.1f}），做肤色与阴影匹配（强度 0.75）"
    elif face_diff >= 14.0:
        strength, why = 0.85, f"人脸与周边亮度差 {face_diff:.0f}，做局部光照协调"
    elif color_step >= 0.08:
        strength, why = 0.75, f"内外圈亮度差 {color_step:.2f}，做肤色与阴影匹配"
    elif requested:
        strength, why = 0.70, "按请求执行轻度 LAB 颜色匹配"
    else:
        return False, 0.0, "光照与肤色差异较小，跳过颜色匹配以节省耗时"
    cap = _illumination_cap()
    if cap <= 0.0:
        return False, 0.0, "设置中光照匹配强度为 0，跳过颜色匹配"
    if cap < strength:
        strength = cap
        why += f"（受设置上限 {cap:.2f} 限制）"
    return True, round(strength, 3), why


def parsing_needed(*, glasses_ratio: float = 0.0, occlusion_ratio: float = 0.0,
                   occlusion_score: float = 0.0, edge_stop: float = 0.0,
                   seam_index: float = 0.0, color_step: float = 0.0,
                   hair_ratio: float = 0.0, realtime: bool = False,
                   faces: int = 1, parsing_available: bool = True,
                   requested: bool = False) -> tuple[bool, str, str]:
    """v6.2.1 条件触发人脸解析；返回 (run, reason, cost)。

    实时条件：眼镜 ≥ 0.01 / 遮挡分 ≥ 0.30 / 发际线 ≥ 0.04；离线无问题时默认启用。
    """
    if not parsing_available:
        return False, "人脸解析模块不可用", "low"
    if faces <= 0:
        return False, "没有检测到人脸，跳过人脸解析", "low"
    if glasses_ratio >= 0.01:
        return True, "检测到眼镜区域，启用精细人脸分割保护镜框", "medium"
    if occlusion_ratio >= 0.12 or occlusion_score >= 0.30:
        return True, "存在遮挡区域，启用局部融合遮罩避免覆盖遮挡物", "medium"
    if edge_stop > 0.35 or seam_index > 1.2 or color_step > 0.12:
        return True, "融合边缘可能偏生硬，启用分割遮罩优化羽化", "medium"
    if hair_ratio >= 0.04:
        return True, "发际线区域明显，启用分割保护头发区域", "medium"
    if requested:
        return True, "按请求启用精细人脸分割", "medium"
    if realtime:
        return False, "实时画面无眼镜/遮挡/发际线问题，跳过分分割以节省耗时", "low"
    return True, "离线合成默认启用分割遮罩，保护头发与边界", "medium"


def decide(context: dict | None = None, *, mode: str = "offline",
           resources: dict | None = None,
           requested: set[str] | list[str] | None = None) -> SchedulePlan:
    """根据素材分析结果生成工具调度计划。

    context 支持字段（缺失按保守默认值处理）:
      width/height/faces/min_face/sharpness/face_sharpness/source_sharpness/
      source_issues/pose_score/yaw/occlusion_ratio/occlusion_score/
      glasses_ratio/hair_ratio/color_delta_e/face_diff/edge_stop/seam_index/
      color_step/restore_requested/upscale_requested/identity/
      restore_available/gfpgan_available/codeformer_available/
      parsing_available/landmarker_available/sam2_available/upscaler_available/
      device/vram_gb/cpu_threads
    """
    ctx = dict(context or {})
    mode_v = str(mode or "offline").lower()
    realtime = mode_v == "realtime"
    res = dict(resources or {})
    req = set(str(x) for x in (requested or []))

    w, h = int(_num(ctx, "width")), int(_num(ctx, "height"))
    short = min(w, h) if w > 0 and h > 0 else int(_num(ctx, "resolution_short"))
    faces = int(_num(ctx, "faces"))
    min_face = _num(ctx, "min_face")
    sharp = _num(ctx, "sharpness")
    face_sharp = _num(ctx, "face_sharpness", sharp)
    source_sharp = _num(ctx, "source_sharpness", 0.0)
    source_issues = set(str(x) for x in (ctx.get("source_issues") or []))
    pose_score = _num(ctx, "pose_score")
    yaw = abs(_num(ctx, "yaw"))
    occ = _num(ctx, "occlusion_ratio")
    occ_score = _num(ctx, "occlusion_score")
    glasses = _num(ctx, "glasses_ratio")
    hair = _num(ctx, "hair_ratio")
    color_de = _num(ctx, "color_delta_e")
    face_diff = _num(ctx, "face_diff")
    edge_stop = _num(ctx, "edge_stop")
    seam_index = _num(ctx, "seam_index")
    color_step = _num(ctx, "color_step")

    restore_available = _bool(ctx.get("restore_available", True))
    gfpgan_available = _bool(ctx.get("gfpgan_available", restore_available))
    codeformer_available = _bool(ctx.get("codeformer_available", False))
    parsing_available = _bool(ctx.get("parsing_available", True))
    landmarker_available = _bool(ctx.get("landmarker_available", True))
    sam2_available = _bool(ctx.get("sam2_available", False))
    upscaler_available = _bool(ctx.get("upscaler_available", False))
    device = str(ctx.get("device") or res.get("device") or "")
    vram_gb = _num(ctx, "vram_gb", _num(res, "vram_gb"))
    if device.upper() == "CPU" or (vram_gb and vram_gb < 1.0):
        res.setdefault("device", device or "CPU")

    plan = SchedulePlan(mode=mode_v, resources=res)
    plan.notes.append("像素增强（Pixel Boost）只提高处理分辨率，不等同于 Real-ESRGAN 超分辨率")
    if realtime:
        plan.notes.append("实时模式优先保证帧率：修复、超分、模型对比与 SAM 2 默认不执行")

    # 1) 质量检测：始终执行（成本低，结果写进台账/报告）
    plan.decisions.append(Decision(
        "quality_check", True,
        "记录输入/输出质量评分" if faces > 0 else "画面里未检测到人脸，仍记录基础指标",
        cost="low", fallback="指标缺失时跳过该维度，不影响主流程"))

    # 2) 关键点/姿态：有脸就跑；侧脸时明确说明
    if not landmarker_available:
        plan.decisions.append(Decision(
            "landmarker", False, "关键点后端不可用", fallback="回退五点几何估计"))
    elif faces <= 0:
        plan.decisions.append(Decision("landmarker", False, "没有检测到人脸，跳过姿态分析"))
    else:
        yaw3d = _num(ctx, "yaw3d")
        pose3d = _bool(ctx.get("pose3d_available", False))
        if pose3d:
            side = abs(yaw3d) > 12.0 or pose_score > 0.25
        else:
            side = abs(yaw) > 12.0 or pose_score > 0.25
        if pose3d and side:
            why = f"检测到侧脸/较大角度（3DDFA 三维 yaw={yaw3d:.1f}°），启用三维关键点与姿态检测"
        elif side:
            why = "检测到侧脸/较大角度，启用三维关键点与姿态检测"
        else:
            why = "正脸素材，使用关键点做姿态匹配与质量评估"
        plan.decisions.append(Decision(
            "landmarker", True, why, cost="low",
            params={"pose_source": "3ddfa" if pose3d else "2d_landmark"},
            fallback=("3DDFA 失败时回退 MediaPipe 五点几何姿态估计" if pose3d
                      else "MediaPipe 不可用时回退五点几何姿态估计")))

    # 3) 人脸解析：眼镜 / 遮挡 / 边缘生硬 / 发际线明显 / 离线默认
    edge_issue = edge_stop > 0.35 or seam_index > 1.2 or color_step > 0.12
    run_parse, parse_why, parse_cost = parsing_needed(
        glasses_ratio=glasses, occlusion_ratio=occ, occlusion_score=occ_score,
        edge_stop=edge_stop, seam_index=seam_index, color_step=color_step,
        hair_ratio=hair, realtime=realtime, faces=faces,
        parsing_available=parsing_available)
    parse_dec = Decision(
        "face_parsing", run_parse, parse_why, cost=parse_cost,
        fallback="解析失败时回退椭圆羽化遮罩" if run_parse else "使用椭圆羽化遮罩")
    plan.decisions.append(parse_dec)

    # 4) 颜色与光照匹配：ΔE 分段（<2 跳过 / 2–6 0.75 / 6–20 0.85 / ≥20 1.0）
    illum_enabled = _bool(_setting("illumination_match_enabled", True))
    run_illum, illum_strength, illum_why = illumination_decision(
        color_de, face_diff, color_step,
        requested=("illumination_match" in req), faces=faces, enabled=illum_enabled)
    if run_illum:
        illum_dec = Decision(
            "illumination_match", True, illum_why, strength=illum_strength,
            params={"space": "lab", "shadow_aware": True},
            cost="low", fallback="匹配异常时回退旧的 RGB 均值/方差匹配")
    else:
        illum_dec = Decision("illumination_match", False, illum_why)
    plan.decisions.append(illum_dec)

    # 5) 人脸修复：模糊 / 人脸小 / 明确要求；已经清晰则跳过避免过度修复
    restore_requested = bool(ctx.get("restore_requested")) or "restore" in req
    blurry_src = ("照片偏模糊" in source_issues) or (0.0 < source_sharp < 35.0)
    already_sharp = (face_sharp >= 140.0 or (face_sharp <= 0.0 and sharp >= 180.0)) and not restore_requested
    need_restore = (face_sharp < 45.0 or blurry_src
                    or (0.0 < min_face < 64.0 and sharp < 70.0)
                    or (restore_requested and face_sharp < 90.0))
    if realtime:
        restore_dec = Decision("restore", False,
                               "实时模式为保帧率不启用人脸修复",
                               fallback="离线任务可启用修复")
    elif not restore_available:
        restore_dec = Decision("restore", False, "人脸修复模型不可用",
                               fallback="回退为 USM 轻度锐化（非生成式修复）")
    elif restore_requested and not need_restore:
        restore_dec = Decision("restore", True, "用户/方案明确要求修复",
                               strength=0.55, cost="high",
                               fallback="修复失败时保留换脸结果并降级 USM 锐化")
    elif need_restore and not already_sharp:
        if face_sharp < 20.0:
            strength, why = 0.75, f"目标人脸明显模糊（清晰度 {face_sharp:.0f}），启用适度修复"
        elif face_sharp < 35.0:
            strength, why = 0.65, f"目标人脸偏软（清晰度 {face_sharp:.0f}），启用适度修复"
        elif blurry_src:
            strength, why = 0.50, "来源照片偏模糊，轻度修复并保持身份"
        elif min_face and min_face < 64.0:
            strength, why = 0.50, f"人脸偏小（{min_face:.0f}px），轻度修复补充细节"
        else:
            strength, why = 0.45, f"人脸清晰度一般（{face_sharp:.0f}），轻度修复"
        restore_dec = Decision("restore", True, why, strength=strength, cost="high",
                               params={"avoid_identity_change": True},
                               fallback="修复失败时保留换脸结果并降级 USM 锐化")
    elif already_sharp:
        restore_dec = Decision("restore", False,
                               "目标画面已经足够清晰，跳过修复以避免过度处理")
    else:
        restore_dec = Decision("restore", False,
                               "未检测到需要修复的模糊，跳过人脸修复")
    plan.decisions.append(restore_dec)

    # 6) 修复模型选择：开启自动选择时按清晰度在 CodeFormer / GFPGAN 间切换
    if restore_dec.run:
        auto_select = _bool(_setting("restore_auto_select", True))
        fidelity = max(0.0, min(1.0, float(_setting("restore_fidelity", 0.7) or 0.7)))
        if auto_select and codeformer_available and face_sharp < 35.0:
            model, why = "codeformer", (
                f"自动选择：人脸清晰度 {face_sharp:.0f} < 35，优先 CodeFormer"
                f"（保真度 {fidelity:.1f} 兼顾身份）")
        elif gfpgan_available:
            model, why = "gfpgan_1.4", (
                "自动选择：清晰度足够，使用 GFPGAN 1.4 基线修复" if auto_select
                else "未启用自动选择，使用 GFPGAN 1.4 基线修复")
        elif codeformer_available:
            model, why = "codeformer", "GFPGAN 不可用，回退 CodeFormer（保真度 0.7）"
        else:
            model, why = "usm", "修复模型缺失，回退 USM 轻度锐化"
        plan.decisions.append(Decision(
            "restore_model", True, why,
            strength=restore_dec.strength,
            params={"model": model, "fidelity": fidelity, "strength": restore_dec.strength},
            fallback="模型加载失败时回退 GFPGAN/USM，不中断主流程"))
    else:
        plan.decisions.append(Decision("restore_model", False, "未启用修复，无需选择模型"))

    # 7) CodeFormer / GFPGAN 效果对比（仅离线、两者都可用且细节不足时建议）
    compare_ok = (not realtime and restore_dec.run and gfpgan_available
                  and codeformer_available and face_sharp < 70.0)
    plan.decisions.append(Decision(
        "codeformer_compare", bool(compare_ok),
        "人脸细节不足，建议对比 CodeFormer 与 GFPGAN 效果后择优" if compare_ok
        else "不满足模型对比条件（离线/双模型可用/细节不足）",
        params={"models": ["codeformer", "gfpgan_1.4"], "fidelity": 0.7}
        if compare_ok else {},
        cost="high", fallback="对比失败时保留当前修复结果"))

    # 8) SAM 2 精细分割：复杂发际线 / 人像边缘 / 明确要求
    if not sam2_available:
        sam_dec = Decision("sam2", False, "SAM 2 模型未安装",
                           fallback="回退 GrabCut 人像分割（背景处理仍可用）")
    elif realtime:
        sam_dec = Decision("sam2", False, "实时模式不启用重型分割模型")
    elif "segmentation" in req or hair >= 0.12 or edge_stop > 0.50:
        sam_dec = Decision("sam2", True, "发际线/人像边缘复杂，启用 SAM 2 精细分割",
                           cost="high", fallback="SAM 2 失败时回退 GrabCut 人像分割")
    else:
        sam_dec = Decision("sam2", False, "发际线与边缘不复杂，无需 SAM 2")
    plan.decisions.append(sam_dec)

    # 9) Real-ESRGAN 超分：输出分辨率不足或明确要求
    scale = max(1, int(_num(ctx, "upscale_scale", _setting("upscale_scale", 2) or 2)))
    need_upscale = ("upscaler" in req or "upscale" in req
                    or (short > 0 and short < 540))
    if realtime:
        up_dec = Decision("upscaler", False, "实时模式不做超分辨率处理")
    elif not need_upscale:
        up_dec = Decision("upscaler", False, "输出分辨率已足够，跳过超分辨率")
    elif not _bool(_setting("upscale_auto", True)) and "upscaler" not in req:
        up_dec = Decision("upscaler", False, "设置中已关闭自动超分辨率")
    else:
        why = (f"输出短边仅 {short}px，建议 Real-ESRGAN ×{scale} 提升分辨率"
               if short else f"按请求执行 ×{scale} 超分辨率")
        up_dec = Decision(
            "upscaler", True, why, params={"scale": scale, "ai": upscaler_available},
            cost="high",
            fallback="Real-ESRGAN 不可用时回退 Lanczos 高质量放大（非 AI 超分）")
    plan.decisions.append(up_dec)

    # 10) 实时跟踪状态机
    if realtime:
        hold = max(0, int(_num(ctx, "hold_frames",
                              _setting("tracking_hold_frames", 6) or 6)))
        every = max(1, int(_num(ctx, "redetect_every",
                                _setting("tracking_redetect_every", 4) or 4)))
        plan.decisions.append(Decision(
            "realtime_tracking", True,
            "实时模式启用人脸跟踪状态锁定与丢失恢复",
            params={"hold_frames": hold, "redetect_every": every},
            cost="low", fallback="跟踪持续失败时回退逐帧全图检测"))
    else:
        plan.decisions.append(Decision(
            "realtime_tracking", False, "离线任务逐帧处理，不需要实时跟踪状态机"))

    return plan


# ---------------------------------------------------------------------------
# F2：GFPGAN 恢复强度统一管理（供 swap / registry / assistant 共用，纯函数无模型依赖）
# ---------------------------------------------------------------------------

RESTORE_DEFAULT_STRENGTH = 0.6  # restore=True 未给强度时的历史兜底（selftest_v61 要求 >0.5）
RESTORE_LIGHT = 0.35
RESTORE_MEDIUM = 0.55
RESTORE_STRONG = 0.75
RESTORE_LEVELS = (("off", 0.0), ("light", RESTORE_LIGHT), ("medium", RESTORE_MEDIUM),
                  ("strong", RESTORE_STRONG), ("full", 1.0))


def restore_level_name(strength: float) -> str:
    s = max(0.0, min(1.0, float(strength or 0.0)))
    return min(RESTORE_LEVELS, key=lambda kv: abs(kv[1] - s))[0]


def restore_strength_cap() -> float:
    try:
        return max(0.0, min(1.0, float(_setting("restore_auto_max_strength", 0.85) or 0.85)))
    except Exception:
        return 0.85


def retry_restore_base_strength() -> float:
    """返工/重试链路的恢复基础强度（替代散落硬编码 1.0），受上限约束。"""
    try:
        base = float(_setting("restore_retry_strength", 0.55) or 0.55)
    except Exception:
        base = 0.55
    return round(max(0.0, min(restore_strength_cap(), base)), 3)


def fixed_or_default_strength(cfg_strength: float, explicit_strength: float = 0.0) -> float:
    """restore=True 显式强度解析：显式 > 配置 swap_restore_strength > 0.6 默认。"""
    s = float(explicit_strength or 0.0)
    if s > 0.0:
        return max(0.0, min(1.0, s))
    c = float(cfg_strength or 0.0)
    return max(0.0, min(1.0, c if c > 0.0 else RESTORE_DEFAULT_STRENGTH))


def adaptive_restore_strength(
    base_strength: float,
    *,
    face_sharpness: float | None = None,
    face_size: float | None = None,
    pose_offset: float = 0.0,
    occlusion_score: float = 0.0,
    already_restored_strength: float = 0.0,
    apply_cap: bool = True,
    allow_boost: bool = False,
    enabled: bool | None = None,
) -> dict:
    """按人脸条件调制 GFPGAN 强度并防止二次全强度恢复。

    返回 {run, strength, level, status, reason, degraded}：
    - ``status=off``：目标强度为 0 或已恢复强度足够（不重复恢复）；
    - ``status=restore``：执行恢复，强度落在 light/medium/strong 档；
    - 显式 ``apply_cap=False`` 时不受 ``restore_auto_max_strength`` 上限约束。
    """
    base = max(0.0, min(1.0, float(base_strength or 0.0)))
    if enabled is None:
        enabled = _bool(_setting("restore_adaptive_enabled", True))
    reasons: list[str] = []
    target = base
    cap = restore_strength_cap() if apply_cap else 1.0
    target = min(target, cap)

    if already_restored_strength > 0.0 and already_restored_strength + 1e-6 >= target:
        return {
            "run": False, "strength": 0.0, "level": "off",
            "status": "skipped_already_restored",
            "reason": (f"本轮已以 {already_restored_strength:.2f} 强度完成 GFPGAN 恢复，"
                       f"目标强度 {target:.2f} 不再重复施加（避免二次全强度恢复）"),
            "degraded": True, "base_strength": round(base, 3),
        }

    if enabled and target > 0.0:
        if face_sharpness is not None and float(face_sharpness) > 0:
            fs = float(face_sharpness)
            if fs >= 140.0:
                target = min(target, 0.35)
                reasons.append(f"人脸区清晰度 {fs:.0f} 已较好，降为轻度 0.35 以内")
            elif fs < 30.0 and allow_boost:
                target = max(target, min(cap, 0.75))
                reasons.append(f"人脸区清晰度 {fs:.0f} 很低，提高至强度档 0.75 以内")
        if pose_offset and float(pose_offset) >= 0.35:
            target = min(target, 0.35)
            reasons.append(f"侧脸偏移明显（{float(pose_offset):.2f}），上限压至 0.35 防拉平侧影")
        elif pose_offset and float(pose_offset) >= 0.22:
            target = min(target, 0.55)
            reasons.append(f"存在一定侧脸角度（{float(pose_offset):.2f}），上限压至 0.55")
        if occlusion_score and float(occlusion_score) >= 0.35:
            target = min(target, 0.35)
            reasons.append(f"遮挡较重（{float(occlusion_score):.2f}），上限压至 0.35 防糊遮挡物")
        if face_size and 0 < float(face_size) < 48.0:
            target = min(target, 0.55)
            reasons.append(f"人脸尺寸偏小（{float(face_size):.0f}px），上限压至 0.55")

    target = round(max(0.0, min(1.0, target)), 3)
    if target <= 1e-6:
        return {
            "run": False, "strength": 0.0, "level": "off", "status": "off",
            "reason": "目标恢复强度为 0，跳过 GFPGAN", "degraded": False,
            "base_strength": round(base, 3),
        }
    reason = "；".join(reasons) if reasons else f"按策略强度 {target:.2f} 执行 GFPGAN 恢复"
    return {
        "run": True, "strength": target, "level": restore_level_name(target),
        "status": "restore", "reason": reason, "degraded": False,
        "base_strength": round(base, 3),
    }


def face_pose_offset_from_lm(landmark, box) -> float:
    """五点关键点的鼻偏移比代理（0 正脸，越大越偏侧），与全帧 harness 口径一致。"""
    try:
        lm = landmark
        eye_mx = (float(lm[0][0]) + float(lm[1][0])) / 2.0
        nose_x = float(lm[2][0])
        w = max(1.0, float(box[2]))
        return abs(nose_x - eye_mx) / w
    except Exception:
        return 0.0
