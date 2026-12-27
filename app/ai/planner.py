"""AI 调度中心：把“用户一句话 + 素材事实”变成一份可执行、可校验的计划。

分工严格按架构约定：
- 大模型只做理解、判断、选工具、给参数；
- 计划必须落到注册表里的真实插件上，否则直接丢弃；
- 模型不可用或输出不合规时，用规则计划兜底，界面上会标明来源。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from ..core.settings import settings
from ..engines import registry
from . import llama_cpp_client as ollama_client, policy


SYSTEM_PROMPT = """你是“夜灵 AI Face Studio”的任务规划器，负责把用户需求翻译成工具调用计划。
规则：
1. 你只做决策，不亲自处理图像；真正干活的是工具。
2. 只能使用给出的工具清单里的 id，不要编造工具名。
3. 步骤顺序必须符合因果：先分析素材，再合成，再评估；修复和融合应在合成之后；
   背景处理放在融合之后、质评之前。
4. 用户要“自然真实”时：开启色彩匹配、边缘柔和；相似度不达标再加画质修复。
5. 用户提到背景（换背景、虚化、纯色底、棚拍、抠图）时，必须使用 replace_background：
   mode=blur 虚化、mode=color 纯色、mode=gradient 渐变棚拍；color 用 #RRGGBB。
6. 只输出 JSON，不要解释文字。"""

SCHEMA_HINT = """输出 JSON 结构：
{
  "understanding": "用普通用户能懂的话复述你理解的需求与目标",
  "analysis": "你从素材事实里看到的关键情况（人脸、清晰度、遮挡、时长）",
  "expected": "处理完成后大概会得到什么效果",
  "risks": ["可能的风险或限制"],
  "questions": ["信息不足时必须问用户的问题；没有就留空数组"],
  "summary": "一句话说明你打算怎么做",
  "steps": [{"engine": "工具id", "why": "为什么用这一步", "params": {}}],
  "restore": true 或 false,
  "swap_all": true 或 false,
  "threshold": 0.45,
  "note": "给用户看的注意事项"
}

背景处理示例（用户说“换成蓝色背景”）：
{"engine": "replace_background", "why": "按需求换背景", "params": {"mode": "color", "color": "#2B6CB0", "feather": 0.35}}"""

REPLAN_SYSTEM_PROMPT = """你是“夜灵 AI Face Studio”的失败重规划器。
上一轮已经执行过一版计划，现在你拿到的是真实失败证据，不是用户的新需求。
规则：
1. 必须先判断失败属于哪一类：身份不足、边缘生硬、清晰度不足、遮挡、表情突变、检测不到脸、修复模型失败。
2. 只能使用工具清单里的 id；不能编造工具，也不能绕过策略层。
3. 必须改变至少一个可执行参数或步骤，不能把上一版计划原样再跑一次。
4. 身份不足：优先补 restore_faces 或把 only_largest 放开；边缘生硬：提高 feather；
   GFPGAN/修复失败：明确改用 restore_faces 的 USM 降级（params 里 usm=true），并在 note 说明；
   检测不到脸：不要硬调参数，明确建议用户换来源照片或目标片段。
5. 只输出 JSON，不要解释文字，不要输出路径、命令、脚本或文件字段。"""


@dataclass
class MaterialFacts:
    kind: str                      # image | video
    width: int = 0
    height: int = 0
    duration: float = 0.0
    fps: float = 0.0
    faces: int = 0                 # 目标画面里的人脸数
    people: int = 0                # 视频里统计到的人数
    source_suitable: bool = True
    source_tips: list[str] = field(default_factory=list)
    sharpness: float = 0.0
    min_face: float = 0.0
    size_mb: float = 0.0
    motion: float = 0.0             # 视频抽样平均运动量（0~255）
    face_ratio: float = 0.0         # 最小脸边占短边比例
    face_frames: int = 0            # 抽到人脸的帧数
    side_ratio: float = 0.0         # 侧脸样帧占比
    blur_ratio: float = 0.0         # 人脸偏糊样帧占比
    occlusion_ratio: float = 0.0    # 疑似遮挡样帧占比
    occlusion_types: list[str] = field(default_factory=list)
    occluded_frames: list[int] = field(default_factory=list)   # 疑似遮挡样帧的 0 基帧号
    motion_blur_type: str = "none"  # none/global/subject/mixed
    blur_frames: list[int] = field(default_factory=list)
    expression_consistency: float = 1.0  # 1=相邻帧表情稳定
    occlusion_report: list[dict] = field(default_factory=list)  # 每帧遮挡率/类型/框
    target_notes: list[str] = field(default_factory=list)  # 目标素材风险提示
    tracks: list[dict] = field(default_factory=list)  # 人物轨迹（按抽样帧估算）

    def as_text(self) -> str:
        bits = [f"类型={'视频' if self.kind == 'video' else '照片'}",
                f"分辨率={self.width}×{self.height}"]
        if self.kind == "video":
            bits += [f"时长={self.duration:.1f}s", f"帧率={self.fps:.0f}fps",
                     f"统计到的人数={self.people}",
                     f"运动量={self.motion:.0f}", f"有人脸样帧={self.face_frames}",
                     f"侧脸占比={self.side_ratio:.0%}", f"人脸糊帧={self.blur_ratio:.0%}",
                     f"遮挡样帧={self.occlusion_ratio:.0%}",
                     "模糊类型=" + {"none": "无明显", "global": "全局/相机抖动",
                                   "subject": "主体运动", "mixed": "全局+主体"}.get(
                                       self.motion_blur_type, self.motion_blur_type),
                     f"表情一致性={self.expression_consistency:.0%}"]
        bits += [f"目标人脸数={self.faces}", f"人脸最小边={self.min_face:.0f}px",
                f"最小脸占比={self.face_ratio:.1%}",
                f"画面清晰度={self.sharpness:.0f}"]
        bits += [f"来源照片可用={'是' if self.source_suitable else '否'}"]
        if self.source_tips:
            bits.append("来源问题=" + "、".join(self.source_tips))
        if self.target_notes:
            bits.append("目标提示=" + "、".join(self.target_notes))
        return "；".join(bits)


@dataclass
class PlanStep:
    engine: str
    why: str = ""
    params: dict = field(default_factory=dict)


@dataclass
class Plan:
    summary: str
    steps: list[PlanStep]
    restore: bool = False
    swap_all: bool = True
    threshold: float = 0.45
    note: str = ""
    source: str = "规则"           # AI | 规则
    raw: dict = field(default_factory=dict)
    policy: dict = field(default_factory=dict)   # 策略层裁决记录
    target_person_ids: list[int] = field(default_factory=list)  # 只换指定人物时非空
    understanding: str = ""       # 普通用户能懂的需求理解
    analysis: str = ""            # 素材分析摘要
    expected: str = ""            # 预期结果
    risks: list[str] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)  # 信息不足时先问，不执行

    def engine_ids(self) -> list[str]:
        return [s.engine for s in self.steps]


# 允许出现在计划里的顺序约束：后面的步骤不能跑到前面去
_ORDER = {"detect_faces": 0, "embed_identity": 0, "track_faces": 0,
          "swap_faces": 10, "blend_fusion": 20, "restore_faces": 20,
          "replace_background": 25, "evaluate_quality": 30}

# 背景需求关键词 → 工具参数（AI 不可用时也能正确落工具）
_BG_WORDS = ("背景", "背景布", "换背景", "虚化", "景深", "抠图", "抠像", "棚拍",
             "纯色", "白底", "蓝底", "红底", "灰底", "底色")


def background_step(request: str) -> PlanStep | None:
    """从用户需求里识别背景类诉求，生成可执行步骤；没提就返回 None。

    公开给「结果二次优化」复用，保证界面与规划器对"换背景"的口径完全一致。
    """
    text = str(request or "")
    if not any(w in text for w in _BG_WORDS):
        return None
    params: dict = {"feather": 0.35}
    if any(w in text for w in ("虚化", "景深", "模糊")):
        params.update({"mode": "blur", "strength": 0.75})
        why = "按需求把背景做虚化，突出人物"
    elif any(w in text for w in ("棚拍", "渐变")):
        params.update({"mode": "gradient", "color": "#2B6CB0"})
        why = "按需求把背景换成渐变棚拍效果"
    else:
        color = "#FFFFFF"
        if "蓝底" in text or "蓝色" in text:
            color = "#2B6CB0"
        elif "红底" in text or "红色" in text:
            color = "#B4232B"
        elif "灰底" in text or "灰色" in text:
            color = "#8A8F98"
        params.update({"mode": "color", "color": color})
        why = f"按需求把背景换成纯色（{color}）"
    return PlanStep("replace_background", why, params)


def _blocking_questions(facts: MaterialFacts) -> list[str]:
    """素材级阻断项：没有可换的身份源或目标人脸，必须先确认或更换素材。

    这类问题才允许阻断执行；普通描述、风格偏好、额外要求都不在此列。
    """
    out: list[str] = []
    if not facts.source_suitable:
        out.append("来源照片" + ("、".join(facts.source_tips) or "质量一般")
                   + "；仍要用它继续，还是换一张正脸清晰的照片？")
    if facts.kind == "image" and facts.faces <= 0:
        out.append("目标画面里没有检测到可换的人脸；要换一张目标素材吗？")
    if facts.kind == "video" and facts.face_frames <= 0:
        out.append("抽样帧里没有检测到人脸；要换一段目标视频吗？")
    return out


def _advisory_risks(facts: MaterialFacts) -> list[str]:
    """质量风险提示：只在方案风险区展示，不阻断执行、不隐藏执行按钮。"""
    out: list[str] = []
    if facts.kind == "video" and facts.occlusion_ratio >= 0.3:
        out.append(f"约 {facts.occlusion_ratio:.0%} 样帧疑似有遮挡，换脸边缘可能不自然")
    if facts.kind == "video" and facts.motion_blur_type in ("global", "mixed"):
        out.append("画面有较强运动/相机抖动，换脸边缘可能不稳")
    return out


def _wants_only_largest(request: str) -> bool:
    """只有用户明确说“只换最大/只换一个人”时才收窄范围。

    多人素材默认必须换全部人脸；旧规则在 ``people > 1`` 时自动
    ``only_largest=True``，与 ``swap_all=True`` 和界面“不勾选=全部人脸”
    直接冲突，也是 5 人合影只换 1 张脸的根因。
    """
    text = str(request or "")
    return any(w in text for w in ("只换最大", "只换一个人", "只处理最大",
                                   "最大人脸", "只换一人", "只改一个人"))


def normalize_swap_scope(plan: Plan) -> Plan:
    """让 ``swap_all`` 与 ``swap_faces.only_largest`` 保持同一口径。

    ``swap_all=True`` 时必须清掉 ``only_largest``；只有计划明确收窄到
    单张脸时才允许 ``only_largest=True``。所有入口（规则、AI、重规划、
    预览回填）都走这里，避免某一层改参数后另一层仍按旧值执行。
    """
    for step in plan.steps:
        if step.engine != "swap_faces":
            continue
        if plan.swap_all:
            step.params["only_largest"] = False
        elif "only_largest" not in step.params:
            step.params["only_largest"] = True
    return plan


def _rule_plan(request: str, facts: MaterialFacts) -> Plan:
    """模型不可用时的兜底计划：和 AI 计划同构，保证程序照常能跑。"""
    want_natural = any(w in request for w in ("自然", "真实", "像", "融合", "好看"))
    steps = [PlanStep("detect_faces", "先确认目标画面里的人脸位置与大小"),
             PlanStep("swap_faces", "把来源脸替换到目标人脸",
                      {"color": True, "feather": 0.22 if want_natural else 0.15,
                       "only_largest": _wants_only_largest(request)}),
             PlanStep("evaluate_quality", "检查身份相似度与清晰度")]
    if facts.kind == "video" and facts.people > 1:
        steps.insert(1, PlanStep("track_faces", "视频里先把同一个人串起来，避免重复换脸"))
    restore = (not facts.source_suitable) or facts.sharpness < 70
    if restore:
        steps.insert(-1, PlanStep("restore_faces", "画面偏软或来源质量一般，补一次清晰度"))
    bg = background_step(request)
    if bg is not None:
        # 背景在换脸/融合之后处理，避免人脸区域被背景操作影响
        steps.insert(len(steps) - 1, bg)
    understanding = "把来源照片里的脸，按你的要求换到目标画面里"
    if bg is not None:
        understanding += "，并按需求处理背景"
    if facts.kind == "video":
        understanding += "，并逐帧保持同一个人"
    if want_natural:
        understanding += "；优先自然过渡、色彩匹配，避免明显的贴脸感"
    return normalize_swap_scope(Plan(
        summary=("按标准流程处理：分析 → 换脸 → 背景处理 → 质评" if bg is not None
                 else "按标准流程处理：分析 → 换脸 → 质评"),
        steps=steps, restore=restore, swap_all=not _wants_only_largest(request),
        threshold=0.45 if want_natural else 0.40,
        note="本次使用内置规则计划（AI 模型不可用）。", source="规则",
        understanding=understanding,
        analysis=facts.as_text(),
        expected=("输出一张换脸后的图片" if facts.kind != "video"
                  else "输出一段换脸后的视频，原音轨尽量保留"),
        risks=list(dict.fromkeys((list(facts.target_notes or [])
                                  + _advisory_risks(facts)))),
        questions=_blocking_questions(facts)))


def _catalog() -> str:
    return registry.catalog_text()


def _validate(raw: dict, facts: MaterialFacts) -> Plan:
    """把模型返回的 JSON 收敛成合法计划：策略层校验 → 丢未知/不可用工具 → 修顺序。"""
    audit = policy.audit_plan_raw(raw)
    steps_in = raw.get("steps") or []
    parsed: list[PlanStep] = []
    dropped: list[str] = []
    for item in steps_in:
        if not isinstance(item, dict):
            continue
        eid = str(item.get("engine") or item.get("tool") or "").strip()
        try:
            eng = registry.get(eid)
        except KeyError:
            dropped.append(eid or "空")
            continue
        ok, reason = eng.available()
        if not ok:
            dropped.append(f"{eid}({reason})")
            continue
        if eid in {s.engine for s in parsed}:
            continue
        params, param_audit = policy.sanitize_params(eid, item.get("params"))
        audit = policy.merge(audit, param_audit)
        parsed.append(PlanStep(eid, str(item.get("why") or eng.spec.desc), params))
    if "swap_faces" not in {s.engine for s in parsed}:
        parsed.append(PlanStep("swap_faces", "必须有换脸这一步"))
    if "evaluate_quality" not in {s.engine for s in parsed}:
        parsed.append(PlanStep("evaluate_quality", "收尾做质量检查"))
    parsed.sort(key=lambda s: _ORDER.get(s.engine, 5))
    # 质评永远放最后
    parsed = [s for s in parsed if s.engine != "evaluate_quality"] + \
             [s for s in parsed if s.engine == "evaluate_quality"]
    # USM 降级是显式的后处理步骤，不应再触发换脸引擎内部的生成式修复
    restore = bool(raw.get("restore")) or any(
        s.engine == "restore_faces" and not bool((s.params or {}).get("usm"))
        for s in parsed)
    try:
        threshold = float(raw.get("threshold") or 0.45)
    except (TypeError, ValueError):
        threshold = 0.45
    threshold = min(0.9, max(0.2, threshold))
    note = str(raw.get("note") or "")
    if dropped:
        note = (note + f"（已忽略不可用工具：{'、'.join(dropped)}）").strip()
    if not audit.clean:
        note = (note + f"（策略层{'；'.join(filter(None, [audit.note()]))}）").strip()
    swap_all = bool(raw.get("swap_all", True))
    return Plan(
        summary=str(raw.get("summary") or "按计划处理"),
        steps=parsed, restore=restore, swap_all=swap_all,
        threshold=threshold, note=note, source="AI", raw=raw,
        policy=audit.as_dict(),
        understanding=str(raw.get("understanding") or "").strip(),
        analysis=str(raw.get("analysis") or "").strip(),
        expected=str(raw.get("expected") or "").strip(),
        risks=[str(x).strip() for x in (raw.get("risks") or []) if str(x).strip()][:6],
        questions=[str(x).strip() for x in (raw.get("questions") or [])
                   if str(x).strip()][:6])


def make_plan(request: str, facts: MaterialFacts, model: str = ollama_client.DEFAULT_MODEL,
              use_ai: bool = True, person_ids: list[int] | None = None) -> Plan:
    """生成计划：优先让本地大模型决策，失败则用规则兜底。

    person_ids 来自界面的人物勾选，只写进计划做记录与报告，不交给模型自由发挥。
    """
    request = (request or "").strip() or "自然真实地把来源照片里的脸换到目标画面里的人脸上"
    if use_ai:
        ok, _ = ollama_client.available(model)
        from . import cloud_llm

        if ok or cloud_llm.llm_available():
            prompt = f"""可用工具：
{_catalog()}

素材情况：{facts.as_text()}
用户需求：{request}

{SCHEMA_HINT}"""
            try:
                timeout = float(settings.get("ai_plan_timeout", 30.0) or 30.0)
                raw = cloud_llm.generate_json_with_fallback(
                    prompt, SYSTEM_PROMPT, model=model,
                    timeout=max(5.0, min(180.0, timeout)), num_predict=600)
                plan = _validate(raw, facts)
            except Exception as exc:
                plan = _rule_plan(request, facts)
                plan.note = f"AI 规划失败或超时（{exc}），已用规则计划。"
        else:
            plan = _rule_plan(request, facts)
    else:
        plan = _rule_plan(request, facts)
    plan = normalize_swap_scope(plan)
    ids = sorted({int(x) for x in (person_ids or [])})
    if ids:
        plan.target_person_ids = ids
        plan.note = (plan.note + f"（只换指定人物：{'、'.join(str(i) for i in ids)}）").strip()
    return plan


def explain(plan: Plan) -> str:
    """把计划转成人话，给界面显示。"""
    lines = []
    if plan.understanding:
        lines.append(f"我理解的需求：{plan.understanding}")
    if plan.analysis:
        lines.append(f"素材情况：{plan.analysis}")
    lines.append(f"方案：{plan.summary}")
    for i, s in enumerate(plan.steps, 1):
        name = registry.get(s.engine).spec.name if s.engine in registry._REGISTRY else s.engine
        lines.append(f"{i}. {name}——{s.why}")
    if plan.expected:
        lines.append(f"预期结果：{plan.expected}")
    for risk in plan.risks:
        lines.append(f"风险：{risk}")
    if plan.note:
        lines.append(f"提示：{plan.note}")
    if plan.questions:
        lines.append("需要你确认：" + "；".join(plan.questions))
    return "\n".join(lines)


def plan_to_json(plan: Plan) -> dict:
    return {"summary": plan.summary, "source": plan.source, "policy": plan.policy,
            "restore": plan.restore, "swap_all": plan.swap_all,
            "threshold": plan.threshold, "note": plan.note,
            "target_person_ids": plan.target_person_ids,
            "understanding": plan.understanding, "analysis": plan.analysis,
            "expected": plan.expected, "risks": plan.risks,
            "questions": plan.questions,
            "steps": [{"engine": s.engine, "why": s.why, "params": s.params}
                      for s in plan.steps]}


def _plan_from_raw_safe(raw: dict, kind: str = "image") -> Plan:
    """策略层把修正计划拦掉时的保底：只保留真实可用插件，仍保证可执行。"""
    steps: list[PlanStep] = []
    for item in (raw.get("steps") or []):
        eid = str((item or {}).get("engine") or "")
        try:
            eng = registry.get(eid)
            if not eng.available()[0]:
                continue
            params, _ = policy.sanitize_params(eid, (item or {}).get("params"))
            steps.append(PlanStep(eid, str((item or {}).get("why") or eng.spec.desc), params))
        except Exception:
            continue
    if "swap_faces" not in {s.engine for s in steps}:
        steps.append(PlanStep("swap_faces", "必须有换脸这一步"))
    if "evaluate_quality" not in {s.engine for s in steps}:
        steps.append(PlanStep("evaluate_quality", "收尾做质量检查"))
    steps.sort(key=lambda s: _ORDER.get(s.engine, 5))
    steps = [s for s in steps if s.engine != "evaluate_quality"] + \
            [s for s in steps if s.engine == "evaluate_quality"]
    try:
        threshold = min(0.9, max(0.2, float(raw.get("threshold") or 0.45)))
    except (TypeError, ValueError):
        threshold = 0.45
    return normalize_swap_scope(Plan(
        summary=str(raw.get("summary") or "按计划处理"), steps=steps,
        restore=bool(raw.get("restore")), swap_all=bool(raw.get("swap_all", True)),
        threshold=threshold, note=str(raw.get("note") or ""), source="规则",
        raw=raw, policy={"blocked": ["重规划计划不可执行，已收敛为可用步骤"]},
        understanding=str(raw.get("understanding") or ""),
        analysis=str(raw.get("analysis") or ""),
        expected=str(raw.get("expected") or ""),
        risks=[str(x) for x in (raw.get("risks") or []) if str(x)][:6],
        questions=[str(x) for x in (raw.get("questions") or []) if str(x)][:6]))


def replan(facts, prev_plan, failure_log: list[dict] | None = None,
           quality_report: dict | None = None, *, use_ai: bool = True,
           model: str = ollama_client.DEFAULT_MODEL) -> Plan:
    """对外入口：委托给 ``replanner.replan``，并注入 RePlan 系统提示词。"""
    from .replanner import replan as _replan
    return _replan(facts, prev_plan, failure_log, quality_report, use_ai=use_ai,
                   model=model, system_prompt=REPLAN_SYSTEM_PROMPT, schema_hint=SCHEMA_HINT)
