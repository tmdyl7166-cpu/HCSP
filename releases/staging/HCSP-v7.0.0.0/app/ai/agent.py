"""合成结果自动优化：本地规则优先，大模型通过「工具调用」深度参与。

两类优化，互不依赖：
1. 规则优化（不消耗大模型、随时可用）：按质评缺陷定向补偿——
   边缘生硬→重新融合；清晰度不足→补修复；用户要求换背景→背景处理；
   每次改动都重新质评，只有分数变好才采纳，绝不"越修越差"。
2. 大模型优化（本机 Ollama 或云端 API）：把同一批工具以函数调用形式交给模型，
   由模型自己决定调用顺序与参数；每次调用都经过 ``toolcall`` / ``policy`` 审计，
   模型只能组合已被审计的图像能力，碰不到文件系统、命令或网络。
"""
from __future__ import annotations

import json
import os
from datetime import datetime

import cv2
import numpy as np

from ..core.media import imwrite_unicode
from ..pipeline.quality_loop import (
    QualityBudget,
    RepairStrategy,
    run_quality_loop,
)
from . import llama_cpp_client as ollama_client, planner, toolcall

# 规则优化的动作表：缺陷 → （工具, 参数, 人类可读说明）
RULE_ACTIONS: dict[str, tuple[str, dict, str]] = {
    "seam": ("blend_fusion", {"feather": 0.38, "color": True},
             "边缘偏生硬，用更强羽化重新融合"),
    "sharpness": ("restore_faces", {"strength": 1.0},
                  "画面偏软，补一次面部清晰度"),
    "identity": ("blend_fusion", {"feather": 0.26, "color": True},
                 "身份相似度偏低，收窄融合范围重贴一次"),
}

SYSTEM_PROMPT = """你是“夜灵 AI Face Studio”的结果优化总监，只能通过调用工具来优化画面。
规则：
1. 只能调用给定的工具，不能编造；不要索要文件路径、命令或脚本。
2. 先看指标再动手：身份相似度低不要盲目开修复；边缘生硬优先重新融合；
   清晰度低才补修复；用户要求换背景时必须用 replace_background。
3. 每一步只改一件事，调用后看返回的新指标再决定下一步；没有更好就停止。
4. 最多调用 3 次工具；如果已经没有可改进的地方，直接回复一句结论。"""


def _score(quality: dict) -> float:
    """把质评结果压成单一分数，用于比较"改完是不是更好"。"""
    if not quality:
        return 0.0
    verdict = {"pass": 1.0, "retry": 0.4, "fail": 0.0}.get(
        str(quality.get("verdict") or ""), 0.2)
    ident = float(quality.get("identity_best") or 0.0)
    sharp = min(1.0, float(quality.get("sharpness") or 0.0) / 200.0)
    color_step = float(quality.get("color_step") or 0.0)
    edge = float(quality.get("edge_stop") or 0.0)
    occ = float(quality.get("occlusion_ratio") or 0.0)
    return round(verdict + 0.7 * ident + 0.2 * sharp
                 - 0.8 * color_step - 0.3 * edge - 0.5 * occ, 4)


def _metrics_text(quality: dict) -> str:
    if not quality:
        return "暂时拿不到质评指标（缺模型或没检测到人脸）"
    return (f"结论={quality.get('verdict')}；缺陷={quality.get('defect') or '无'}；"
            f"相似度={quality.get('identity_best')}；清晰度={quality.get('sharpness')}；"
            f"内外亮度差={quality.get('color_step')}；边缘突变={quality.get('edge_stop')}；"
            f"遮挡={quality.get('occlusion_ratio')}；说明={quality.get('reason')}")


def _evaluate(ctx: toolcall.ToolContext) -> dict:
    """质评一次；缺模型/无来源照片时返回空 dict，不打断优化流程。"""
    if not ctx.source_path:
        return {}
    item = toolcall.execute_tool("evaluate_quality", {}, ctx)
    return ctx.quality if item.get("ok") else {}


def _background_params(goal: str) -> dict | None:
    """用户提到背景时，复用规划器的关键词解析，保证口径一致。"""
    step = planner.background_step(goal) if goal else None
    return dict(step.params) if step is not None else None


def _rule_action(quality: dict, tried: set[str]) -> tuple[str, dict, str] | None:
    """按缺陷给出下一步动作；已经试过的不再重复。"""
    defect = str(quality.get("defect") or "")
    if quality.get("verdict") == "pass" and defect not in RULE_ACTIONS:
        return None
    entry = RULE_ACTIONS.get(defect)
    if entry is None or defect in tried:
        return None
    return entry


def _assistant_tool_message(content: str, calls: list[dict]) -> dict:
    """按后端格式拼 assistant 消息（云端要 id/type，本机 Ollama 只要 function）。"""
    if ollama_client.provider() == "cloud":
        tool_calls = [{"id": c["id"], "type": "function",
                       "function": {"name": c["name"],
                                    "arguments": json.dumps(c["arguments"],
                                                            ensure_ascii=False)}}
                      for c in calls]
    else:
        tool_calls = [{"function": {"name": c["name"], "arguments": c["arguments"]}}
                      for c in calls]
    return {"role": "assistant", "content": content or "", "tool_calls": tool_calls}


def _ai_pass(ctx: toolcall.ToolContext, goal: str, max_calls: int,
             progress) -> dict:
    """让大模型自己决定调用哪些工具；失败时安静回退到规则结果。"""
    ok, msg = ollama_client.available()
    if not ok:
        return {"used": False, "note": f"大模型不可用，只用本地规则优化（{msg}）",
                "advice": "", "calls": []}
    tools = toolcall.tool_schemas()
    if not tools:
        return {"used": False, "note": "没有可用的优化工具", "advice": "", "calls": []}
    if progress:
        progress("让大模型判断还需要怎么优化")
    user = (f"用户目标：{goal or '让合成结果更真实自然'}\n"
            f"当前指标：{_metrics_text(ctx.quality)}\n"
            f"可用工具：\n{toolcall.describe_tools()}\n"
            "请只调用必要的工具，最多 3 次；没有可改进的地方就直接给结论。")
    messages = [{"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user}]
    calls: list[dict] = []
    advice: list[str] = []
    try:
        for _ in range(max(0, int(max_calls))):
            resp = ollama_client.chat_with_tools(messages, tools)
            content = str(resp.get("content") or "").strip()
            tool_calls = resp.get("tool_calls") or []
            if content:
                advice.append(content)
            if not tool_calls:
                break
            messages.append(_assistant_tool_message(content, tool_calls))
            for call in tool_calls:
                item = toolcall.execute_tool(call["name"], call["arguments"], ctx)
                calls.append({"tool": call["name"], "arguments": call["arguments"],
                              "ok": item.get("ok"), "summary": item.get("summary"),
                              "changed": item.get("changed")})
                messages.append({"role": "tool", "tool_call_id": call["id"],
                                 "content": str(item.get("summary") or "")})
    except Exception as exc:
        return {"used": bool(calls), "note": f"大模型工具调用中断：{exc}",
                "advice": "；".join(advice), "calls": calls}
    return {"used": True, "note": "", "advice": "；".join(advice), "calls": calls}


def optimize_image(image: np.ndarray, *, source_path: str = "", source_box=None,
                   original: np.ndarray | None = None, goal: str = "",
                   use_ai: bool = False, max_rounds: int = 2,
                   max_tool_calls: int = 3, progress=None) -> dict:
    """对一张已合成的画面做二次优化，返回最好的一版。

    - ``use_ai=False`` 只跑本地规则（默认，界面随时可用）；
    - ``use_ai=True`` 在规则之后追加一轮大模型工具调用；
    - 任何一步只要没让质评分数变好，就丢弃这一步，保证"优化不会更差"。
    """
    if image is None or getattr(image, "size", 0) == 0:
        raise RuntimeError("没有可优化的画面")
    ctx = toolcall.ToolContext(image=image.copy(),
                               original=original if original is not None else image,
                               source_path=source_path,
                               source_box=list(source_box) if source_box else None)
    actions: list[str] = []
    notes: list[str] = []

    # 1) 用户明确要求换背景：必须执行，且不受质评结论影响
    bg = _background_params(goal)
    if bg is not None:
        if progress:
            progress("按需求处理背景")
        item = toolcall.execute_tool("replace_background", bg, ctx)
        actions.append(f"背景处理（{bg.get('mode')}）：{item.get('summary')}")

    # 2) 本地规则：按质评缺陷定向补偿，只保留更好的结果
    #    v6.3.0：闭环控制统一走 pipeline.quality_loop（轮次/耗时预算、无改善终止、
    #    失败原因记录都在那一层实现，这里只负责把策略翻译成工具调用）。
    def _evaluate_image(image):
        ctx.image = image
        return _evaluate(ctx)

    def _strategies(quality: dict, tried: set[str]):
        action = _rule_action(quality, tried)
        if action is None:
            return []
        tool, params, why = action
        return [RepairStrategy(name=tool, params=dict(params), reason=why,
                               defect=str(quality.get("defect") or tool))]

    def _apply(strategy: RepairStrategy, image):
        ctx.image = image
        item = toolcall.execute_tool(strategy.name, strategy.params, ctx)
        if not item.get("ok"):
            return None, False, str(item.get("summary") or "优化步骤失败")
        return ctx.image, True, str(item.get("summary") or "")

    try:
        from ..core.settings import settings as _settings
        _max_seconds = float(_settings.get("quality_loop_max_seconds", 180.0) or 180.0)
    except Exception:
        _max_seconds = 180.0
    loop = run_quality_loop(
        ctx.image, evaluate=_evaluate_image, strategies=_strategies, apply=_apply,
        score=_score,
        budget=QualityBudget(max_rounds=max(0, int(max_rounds)), max_no_improve=1,
                             max_failures=1, max_seconds=_max_seconds),
        progress=progress)
    best_image = loop.image.copy()
    best_quality = dict(loop.quality)
    best_score = float(loop.score)
    actions.extend(loop.actions)
    notes.extend(loop.notes)
    notes.extend(loop.failures)
    ctx.image = best_image.copy()

    # 3) 大模型工具调用（可选）：模型自己决定还要不要继续改
    ai = {"used": False, "note": "", "advice": "", "calls": []}
    if use_ai:
        ctx.image = best_image.copy()
        ctx.quality = dict(best_quality)
        ai = _ai_pass(ctx, goal, max_tool_calls, progress)
        if ai.get("calls"):
            quality = _evaluate(ctx)
            score = _score(quality) if quality else best_score
            if quality and score > best_score + 1e-6:
                best_image, best_quality, best_score = ctx.image.copy(), dict(quality), score
                used = "、".join(c["tool"] for c in ai["calls"] if c.get("changed"))
                actions.append("大模型工具调用优化：" + (used or "仅评估"))
            else:
                notes.append("大模型工具的改动没有带来提升，已保留规则优化结果")
        if ai.get("note"):
            notes.append(ai["note"])

    changed = bool(actions)
    return {"image": best_image, "changed": changed, "quality": best_quality,
            "score": best_score, "actions": actions, "notes": notes,
            "tool_calls": ctx.history, "ai_advice": ai.get("advice", ""),
            "ai_used": bool(ai.get("used")),
            "source": "大模型 + 本地规则" if ai.get("used") else "本地规则",
            # v6.3.0：闭环过程（轮次/停止原因/失败记录），供报告与排查使用
            "quality_loop": loop.report()}


LIVE_PROMPT = """你是实时换脸直播的画质顾问。根据画面指标给出参数建议，只输出 JSON：
{"feather": 0.16 到 0.40 之间的小数, "color": true 或 false,
 "only_largest": true 或 false, "note": "一句话中文建议"}
规则：
1. 运动大（motion>=25）→ feather 取小值（0.16~0.20），避免拖影；
2. 画面稳定（motion<=6）→ feather 可以取 0.24~0.30，边缘更自然；
3. 画面偏暗或人脸与周边亮度差大 → color 必须 true；
4. 画面里有多张脸时 only_largest 保持用户当前选择，不要擅自改变人数策略；
5. 只输出 JSON，不要解释。"""


def _clamp(value, lo: float, hi: float, default: float) -> float:
    try:
        return max(lo, min(hi, float(value)))
    except (TypeError, ValueError):
        return default


def advise_live(metrics: dict, current: dict | None = None) -> dict:
    """实时模式的 AI 调参建议：把指标交给大模型，返回校验后的参数。

    模型不可用或返回不合规时抛异常，调用方保留本地规则结果即可。
    """
    current = current or {}
    ok, msg = ollama_client.available()
    if not ok:
        raise RuntimeError(msg)
    prompt = (f"当前指标：亮度={metrics.get('brightness')}，过曝={metrics.get('overexposed')}，"
              f"欠曝={metrics.get('underexposed')}，清晰度={metrics.get('sharpness')}，"
              f"运动={metrics.get('motion')}，人脸周边亮度差={metrics.get('face_diff')}，"
              f"人脸数={metrics.get('faces')}。\n"
              f"当前参数：羽化={current.get('feather', 0.22)}，"
              f"颜色匹配={current.get('color', True)}，"
              f"只换最大人脸={current.get('only_largest', True)}。")
    raw = ollama_client.generate_json(prompt, LIVE_PROMPT, num_predict=220)
    note = str(raw.get("note") or "").strip()[:160]
    color = raw.get("color")
    if not isinstance(color, bool):
        color = bool(current.get("color", True))
    only_largest = raw.get("only_largest")
    if not isinstance(only_largest, bool):
        only_largest = bool(current.get("only_largest", True))
    return {"feather": round(_clamp(raw.get("feather"), 0.10, 0.50,
                                    float(current.get("feather", 0.22))), 3),
            "color": color, "only_largest": only_largest,
            "note": note or "模型没有给出说明，已按指标保守调参",
            "source": "大模型"}


def optimize_file(path: str, *, source_path: str = "", source_box=None,
                  original_path: str = "", goal: str = "", out_dir: str = "",
                  use_ai: bool = False, suffix: str = "_opt") -> dict:
    """对磁盘上的合成结果做优化，并落盘为一个新文件（不覆盖原文件）。"""
    source = str(path or "")
    if not source or not os.path.exists(source):
        raise RuntimeError(f"找不到要优化的文件：{source}")
    image = cv2.imdecode(np.fromfile(source, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise RuntimeError(f"文件读不出来：{source}")
    original = None
    if original_path and os.path.exists(original_path):
        original = cv2.imdecode(np.fromfile(original_path, dtype=np.uint8),
                                cv2.IMREAD_COLOR)
    result = optimize_image(image, source_path=source_path, source_box=source_box,
                            original=original, goal=goal, use_ai=use_ai)
    if not result.get("changed"):
        result["output"] = source
        result["saved"] = False
        return result
    folder = out_dir or os.path.dirname(source) or "."
    os.makedirs(folder, exist_ok=True)
    base = os.path.splitext(os.path.basename(source))[0]
    stamp = datetime.now().strftime("%H%M%S")
    out_path = os.path.join(folder, f"{base}{suffix}_{stamp}.jpg")
    if not imwrite_unicode(out_path, result["image"], quality=95):
        raise RuntimeError(f"优化结果写不出去：{out_path}")
    result["output"] = out_path
    result["saved"] = True
    return result