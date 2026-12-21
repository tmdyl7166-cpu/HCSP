"""失败重规划：把一次失败变成一份“有证据的修正计划”。

这里不直接执行任何图像操作，只做三件事：
1. 把失败阶段、原因、质量指标、已尝试参数收敛成 ``FailureFacts``；
2. 优先让本地模型基于上一版计划给修正方案，模型不可用时走确定性规则；
3. 修正计划仍必须经过策略层，不能因为“重规划”就绕过白名单和参数范围。
"""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from typing import Any

from ..engines import registry
from . import llama_cpp_client as ollama_client, policy
from ..core.error_log import note_swallowed


# 规则修正时允许调整的参数上限，和策略层保持一致
_FEATHER_MAX = 0.60
_THRESHOLD_MIN = 0.20


@dataclass
class FailureFacts:
    """一次失败的证据包；既给模型看，也给报告看。"""

    kind: str = "image"
    attempt: int = 1
    stage: str = "执行"
    reason: str = ""
    action: str = ""
    quality: dict = field(default_factory=dict)
    tried_params: dict = field(default_factory=dict)
    error: str = ""
    previous_plan: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "kind": self.kind, "attempt": self.attempt, "stage": self.stage,
            "reason": self.reason, "action": self.action, "quality": self.quality,
            "tried_params": self.tried_params, "error": self.error,
            "previous_plan": self.previous_plan,
        }

    def as_text(self) -> str:
        return json.dumps(self.as_dict(), ensure_ascii=False, default=str)


def classify(stage: str, reason: str, quality: dict | None = None) -> str:
    """把失败归到一个可执行的修正动作，供“同一动作连续失败”计数。"""
    q = quality or {}
    defect = str(q.get("defect") or "")
    text = f"{stage} {reason} {defect} {q.get('reason') or ''}".lower()
    if "gfpgan" in text or "修复" in text or stage in ("restore", "retry_restore"):
        return "restore"
    if defect == "no_face" or "没有检测到人脸" in text or "未检测到人脸" in text:
        return "no_face"
    if defect == "identity" or "身份相似度" in text:
        return "identity"
    if defect in ("seam", "edge", "flicker") or "边缘" in text or "闪烁" in text:
        return "edge"
    if defect == "occlusion" or "遮挡" in text:
        return "occlusion"
    if defect == "expression" or "表情" in text:
        return "expression"
    if defect == "sharpness" or "偏软" in text or "清晰度" in text:
        return "sharpness"
    return "generic"


def _available(engine_id: str) -> bool:
    try:
        return bool(registry.get(engine_id).available()[0])
    except Exception:
        return False


def _step(raw: dict, engine_id: str) -> dict | None:
    for s in raw.get("steps") or []:
        if str(s.get("engine") or "") == engine_id:
            return s
    return None


def _set_step(raw: dict, engine_id: str, why: str, params: dict | None = None) -> None:
    """覆盖或追加一个步骤；质评永远保持在最后。"""
    steps = [s for s in (raw.get("steps") or []) if str(s.get("engine") or "") != engine_id]
    item = {"engine": engine_id, "why": why, "params": dict(params or {})}
    eval_idx = next((i for i, s in enumerate(steps)
                     if str(s.get("engine") or "") == "evaluate_quality"), len(steps))
    steps.insert(eval_idx, item)
    raw["steps"] = steps


def _drop_step(raw: dict, engine_id: str) -> None:
    raw["steps"] = [s for s in (raw.get("steps") or [])
                    if str(s.get("engine") or "") != engine_id]


def _params(raw: dict, engine_id: str) -> dict:
    s = _step(raw, engine_id)
    return dict((s or {}).get("params") or {})


def _set_param(raw: dict, engine_id: str, name: str, value: Any) -> None:
    s = _step(raw, engine_id)
    if s is None:
        return
    s.setdefault("params", {})[name] = value


def rule_replan(facts: FailureFacts, prev_plan, failure_log: list[dict] | None = None,
                quality_report: dict | None = None) -> dict:
    """确定性修正计划；不依赖模型，保证断网/模型缺失时也能继续。"""
    from . import planner

    prev = planner.plan_to_json(prev_plan) if hasattr(prev_plan, "steps") else dict(prev_plan or {})
    # 只保留首次计划允许的顶层字段，避免把 source/policy 等内部字段送进策略审计
    raw = {k: copy.deepcopy(prev.get(k)) for k in
           ("summary", "steps", "restore", "swap_all", "threshold") if k in prev}
    raw.setdefault("steps", [])
    raw.setdefault("threshold", 0.45)
    raw.setdefault("restore", False)
    raw.setdefault("swap_all", True)
    action = facts.action or classify(facts.stage, facts.reason, facts.quality)
    changed = []

    if action in ("restore", "sharpness"):
        # GFPGAN 失败/缺失：明确改成 USM 降级，不再走生成式修复
        if _available("restore_faces"):
            _set_step(raw, "restore_faces", "GFPGAN 不可用，改用 USM 锐化降级",
                      {"usm": True, "strength": 1.0})
            raw["restore"] = False
            changed.append("restore_faces.usm=true")
        else:
            raw["note"] = (str(raw.get("note") or "")
                           + "（修复插件不可用，建议安装 GFPGAN 或接受不修复）").strip()
    elif action == "identity":
        # 身份不足：优先补修复，其次放开“只换最大脸”的限制
        if _available("restore_faces"):
            _set_step(raw, "restore_faces", "身份不足，补一次修复以增强可辨识度",
                      {**_params(raw, "restore_faces"), "usm": False, "strength": 1.0})
            changed.append("restore_faces.strength=1.0")
        swap = _step(raw, "swap_faces")
        if swap is not None and bool((swap.get("params") or {}).get("only_largest")):
            _set_param(raw, "swap_faces", "only_largest", False)
            changed.append("swap.only_largest=false")
    elif action == "edge":
        old = float(_params(raw, "blend_fusion").get("feather", 0.22) or 0.22)
        new = min(_FEATHER_MAX, max(old + 0.12, 0.26))
        _set_step(raw, "blend_fusion", "边缘偏生硬，加大羽化让衔接更自然",
                  {**_params(raw, "blend_fusion"), "feather": new})
        _set_param(raw, "swap_faces", "feather", new)
        changed.append(f"feather={new:.2f}")
    elif action in ("occlusion", "expression"):
        # 遮挡/表情是素材事实，不能靠换参数“修掉”；保留原动作并给出人工建议
        raw["note"] = (str(raw.get("note") or "")
                       + f"（{('遮挡' if action == 'occlusion' else '表情突变')}属于素材问题，"
                         "换参数无法根治，建议更换源素材或目标片段）").strip()
    elif action == "no_face":
        raw["note"] = (str(raw.get("note") or "")
                       + "（目标画面没有可用正脸，建议换一张来源照片或换目标片段）").strip()
    else:
        old = float(_params(raw, "blend_fusion").get("feather", 0.22) or 0.22)
        _set_step(raw, "blend_fusion", "上一轮未达标，微调融合参数再试一次",
                  {**_params(raw, "blend_fusion"), "feather": min(_FEATHER_MAX, old + 0.06)})
        changed.append(f"feather={min(_FEATHER_MAX, old + 0.06):.2f}")

    raw["summary"] = "基于失败证据重规划：" + str(prev.get("summary") or "继续处理")
    raw["note"] = (str(raw.get("note") or "")
                   + f"（第 {facts.attempt} 轮失败：{facts.reason or facts.stage}；"
                     f"调整 {', '.join(changed) if changed else '无参数可调，转人工建议'}）").strip()

    try:
        plan = planner._validate(raw, planner.MaterialFacts(kind=facts.kind))
    except Exception:
        # 策略层把修正计划也拦掉时，至少保留上一版可执行计划，避免直接崩溃
        plan = planner._plan_from_raw_safe(prev, facts.kind)
    plan.source = "重规划"
    plan.summary = raw["summary"]
    plan.note = raw["note"]
    return plan


def _prompt(facts: FailureFacts, prev_plan: dict, failure_log: list[dict] | None,
            quality_report: dict | None) -> str:
    return f"""上一版计划：
{json.dumps(prev_plan, ensure_ascii=False, indent=2, default=str)}

失败证据（必须逐条回应，不要重复上一轮已经失败的做法）：
{facts.as_text()}

执行日志（只保留失败/关键阶段）：
{json.dumps([r for r in (failure_log or []) if isinstance(r, dict) and r.get("status") in ("failed", "ok")][-12:],
            ensure_ascii=False, indent=2, default=str)}

质量报告：
{json.dumps(quality_report or facts.quality, ensure_ascii=False, indent=2, default=str)}

可用工具：
{registry.catalog_text()}

要求：
1. 只使用可用工具，不要编造工具 id；
2. 必须改变至少一个可执行参数（feather/threshold/restore/only_largest 或步骤），不能原样重试；
3. 身份不足优先补修复或放开 only_largest；边缘生硬优先加大 feather；GFPGAN 失败优先降级 USM；检测不到脸明确建议换素材；
4. 只输出 JSON，结构同首次计划。"""


def replan(facts: FailureFacts | dict, prev_plan, failure_log: list[dict] | None = None,
           quality_report: dict | None = None, *, use_ai: bool = True,
           model: str = ollama_client.DEFAULT_MODEL,
           system_prompt: str = "", schema_hint: str = "") -> Any:
    """生成修正计划；签名保持 ``replan(facts, prev_plan, failure_log, quality_report)``。"""
    from . import planner

    if not isinstance(facts, FailureFacts):
        facts = FailureFacts(**{k: v for k, v in dict(facts or {}).items()
                                if k in FailureFacts.__dataclass_fields__})
    if not facts.action:
        facts.action = classify(facts.stage, facts.reason, facts.quality)
    prev_json = planner.plan_to_json(prev_plan) if hasattr(prev_plan, "steps") else dict(prev_plan or {})
    facts.previous_plan = prev_json

    if use_ai:
        ok, _ = ollama_client.available(model)
        if ok:
            try:
                raw = ollama_client.generate_json(_prompt(facts, prev_json, failure_log or [],
                                                          quality_report),
                                                  system_prompt or planner.REPLAN_SYSTEM_PROMPT,
                                                  model=model)
                raw = {k: raw.get(k) for k in
                       ("summary", "steps", "restore", "swap_all", "threshold", "note")
                       if k in raw}
                candidate = planner._validate(raw, planner.MaterialFacts(kind=facts.kind))
                candidate.source = "重规划"
                candidate.summary = "AI 重规划：" + candidate.summary
                # 模型可能把上一版“规则计划”的 note 原样抄回来，不能让它冒充当前来源
                note = str(candidate.note or "").replace(
                    "本次使用内置规则计划（AI 模型不可用）。", "").strip()
                candidate.note = (note + "（AI 基于失败证据重规划）").strip()
                # 模型可能“换个说法但参数没变”，这种情况退回规则修正
                if _fingerprint(candidate) != _fingerprint(prev_plan):
                    candidate_doc = planner.plan_to_json(candidate)
                    if _addresses_action(candidate_doc, facts.action, prev_json):
                        return _audit(candidate, prev_plan)
                    # 模型只改了无关参数：以 AI 计划为底稿，用规则补齐失败动作
                    fixed = rule_replan(facts, candidate_doc, failure_log, quality_report)
                    fixed.summary = "AI 重规划（动作校正）：" + \
                        str(candidate.summary or "").removeprefix("AI 重规划：")
                    fixed.note = (str(fixed.note or "")
                                  + "（AI 方案未命中失败动作，已按规则补齐）").strip()
                    if _fingerprint(fixed) != _fingerprint(prev_plan):
                        return _audit(fixed, prev_plan)
            except Exception as exc:
                note_swallowed('app/ai/replanner.py:257 replan', exc)

    plan = rule_replan(facts, prev_json, failure_log, quality_report)
    # 规则修正若仍与原计划完全相同，至少改一个阈值/羽化，避免无效循环
    if _fingerprint(plan) == _fingerprint(prev_plan):
        raw = planner.plan_to_json(plan)
        raw["threshold"] = max(_THRESHOLD_MIN, float(raw.get("threshold") or 0.45) - 0.03)
        _set_step(raw, "blend_fusion", "规则兜底：微调羽化后重试",
                  {**_params(raw, "blend_fusion"), "feather": 0.30})
        plan = planner._validate(
            {k: raw.get(k) for k in ("summary", "steps", "restore", "swap_all",
                                     "threshold", "note")},
            planner.MaterialFacts(kind=facts.kind))
        plan.source = "重规划"
        plan.summary = raw["summary"]
        plan.note = raw["note"]
    return _audit(plan, prev_plan)


def _fingerprint(plan) -> str:
    if hasattr(plan, "steps"):
        from . import planner
        d = planner.plan_to_json(plan)
    else:
        d = dict(plan or {})
    steps = []
    for s in d.get("steps") or []:
        steps.append((str(s.get("engine") or ""),
                      json.dumps(s.get("params") or {}, ensure_ascii=False, sort_keys=True)))
    return json.dumps({"steps": steps, "threshold": d.get("threshold"),
                       "restore": d.get("restore"), "swap_all": d.get("swap_all")},
                      ensure_ascii=False, sort_keys=True)


def _addresses_action(plan_doc: dict, action: str, prev_doc: dict) -> bool:
    """检查修正计划是否真的针对失败动作，而不是只改了无关参数。"""
    def step(engine_id: str) -> dict:
        return next((s for s in (plan_doc.get("steps") or [])
                     if str(s.get("engine") or "") == engine_id), {})

    def params(engine_id: str) -> dict:
        return dict(step(engine_id).get("params") or {})

    if action == "restore":
        return bool(params("restore_faces").get("usm"))
    if action == "sharpness":
        return bool(step("restore_faces"))
    if action == "identity":
        if step("restore_faces") and not bool(params("restore_faces").get("usm")):
            return True
        old_swap, new_swap = (_params(prev_doc, "swap_faces"),
                              params("swap_faces"))
        if bool(old_swap.get("only_largest")) and not bool(new_swap.get("only_largest")):
            return True
        try:
            return float(plan_doc.get("threshold") or 0.45) <= \
                float(prev_doc.get("threshold") or 0.45) - 0.02
        except (TypeError, ValueError):
            return False
    if action == "edge":
        try:
            old = float(_params(prev_doc, "blend_fusion").get("feather", 0.22) or 0.22)
            new = float(params("blend_fusion").get("feather", 0.22) or 0.22)
            return new >= old + 0.02
        except (TypeError, ValueError):
            return False
    return True


def _audit(plan, prev_plan=None):
    """重规划计划也必须过策略层；拦截原因写进 note，不静默放行。"""
    try:
        audit = policy.validate_plan(plan)
        plan.policy = audit.as_dict()
        if not audit.clean:
            plan.note = (str(plan.note or "") + "（重规划策略层：" + audit.note() + "）").strip()
    except policy.PolicyError as exc:
        # 不可执行：退回上一版计划并留下原因，由调用方决定是否停止
        from . import planner
        fallback = planner._plan_from_raw_safe(
            planner.plan_to_json(prev_plan) if hasattr(prev_plan, "steps") else dict(prev_plan or {}),
            "image")
        fallback.source = "重规划"
        fallback.note = (str(fallback.note or "") + f"（重规划不可执行：{exc}）").strip()
        fallback.policy = {"blocked": [str(exc)]}
        return fallback
    return plan


def recommendations(facts: FailureFacts) -> list[str]:
    """给用户的操作建议；不假装系统还能自动修好素材问题。"""
    action = facts.action or classify(facts.stage, facts.reason, facts.quality)
    base = []
    if action == "restore":
        base.append("安装或修复 GFPGAN 模型后重跑；暂时可用 USM 降级，但清晰度提升有限。")
    elif action == "identity":
        base.append("换一张更正、更清晰、无遮挡的来源照片；或确认目标人脸足够大。")
    elif action == "edge":
        base.append("在预览里把 feather 调到 0.30–0.45，或换光照更接近的来源照片。")
    elif action == "occlusion":
        base.append("更换无口罩/手/头发遮挡的目标片段；遮挡区域无法靠融合参数修复。")
    elif action == "expression":
        base.append("换表情更稳定的目标片段，或接受该段表情跳变。")
    elif action == "no_face":
        base.append("换一张有正脸、脸足够大的目标素材；或换来源照片后重试。")
    elif action == "sharpness":
        base.append("开启画质修复，或换更清晰的来源照片/目标视频。")
    else:
        base.append("打开报告和台账，确认失败阶段；在方案预览里手动调整 threshold/feather 后再跑。")
    base.append("如果连续两轮同一动作仍失败，建议停止自动重试，按报告中的帧区间更换源素材。")
    return base
