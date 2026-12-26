"""任务诊断：把台账 + 质量结论翻译成“哪里出了问题、下一步怎么办”。

大模型只负责措辞，结论必须来自台账里的真实字段；模型不可用时用规则话术。
"""
from __future__ import annotations

import json

from ..pipeline import Ledger
from . import llama_cpp_client as ollama_client

_SYSTEM = """你是桌面软件“夜灵 AI Face Studio”的技术支持。用户只会点界面，不能改代码。
只根据给出的任务台账和质量结论解释，不要编造没发生的步骤。
建议必须是用户点几下就能做的具体动作，例如：
- 换一张更清晰、正脸、光线均匀的来源照片；
- 开启或提高「换脸后修复画质」；
- 提高「边缘自然过渡」（羽化）；
- 只换最大的人脸、缩短处理区间、降低输出分辨率；
- 确认模型已安装、显存/内存充足。
禁止给“优化算法、升级模型、改代码、调参训练”这类用户做不到的建议。
输出 JSON：{"summary": "一句话结论", "causes": ["原因1"], "suggestions": ["建议1"]}"""

_DEFECT_HINT = {
    "identity": ("换脸后的身份相似度没达到阈值",
                 ["换一张更清晰、更正脸、光线更好的来源照片",
                  "画面里人脸太小或角度太大时，先把人脸放大再处理"]),
    "sharpness": ("结果画面偏软，细节不足",
                  ["开启「换脸后修复画质」，或提高修复强度",
                   "来源照片本身模糊时，先换一张清晰的"]),
    "seam": ("人脸边缘的改动过渡不够自然，容易被看出拼接",
             ["提高「边缘自然过渡」的羽化值",
              "确认来源与目标的光线、肤色差异不要过大"]),
    "flicker": ("相邻帧之间出现闪烁/跳变",
                ["减少每帧参数的随机变化，保持同一套参数",
                 "对运动剧烈的片段先做稳定处理或缩短处理区间"]),
}


def _facts(ledger: dict) -> dict:
    stages = ledger.get("stages") or []
    failed = [s for s in stages if s.get("status") == "failed"]
    retries = [s for s in stages if str(s.get("stage", "")).startswith("retry_")]
    slow = sorted([s for s in stages if s.get("status") == "ok"],
                  key=lambda s: s.get("seconds") or 0, reverse=True)[:2]
    return {"failed": [{"stage": s.get("stage"), "error": s.get("error")} for s in failed],
            "retries": [{"stage": s.get("stage"), "attempt": s.get("attempt"),
                         "seconds": s.get("seconds")} for s in retries],
            "slowest": [{"stage": s.get("stage"), "seconds": s.get("seconds")} for s in slow],
            "elapsed": ledger.get("elapsed"), "task": ledger.get("task")}


def _rule(facts: dict, quality: dict) -> dict:
    defect = (quality or {}).get("defect") or ""
    causes, suggestions = [], []
    if defect in _DEFECT_HINT:
        cause, tips = _DEFECT_HINT[defect]
        causes.append(cause)
        suggestions += tips
    if facts["failed"]:
        causes.append("有步骤执行失败：" + "；".join(
            f"{x['stage']}（{x['error']}）" for x in facts["failed"]))
        suggestions.append("先按失败步骤的错误信息处理（模型缺失/显存不足/素材读不出）再重跑")
    if facts["retries"] and not causes:
        causes.append(f"进行了 {len(facts['retries'])} 次定向返工")
        suggestions.append("如果返工后仍不达标，换更好的来源照片或降低期望阈值")
    if not causes:
        causes.append("流程正常完成，没有失败步骤")
        suggestions.append("无需处理；想更自然可开启修复与更大羽化")
    return {"summary": f"任务{'失败' if facts['failed'] else '完成'}，"
                       f"主要问题：{causes[0]}", "causes": causes,
            "suggestions": suggestions, "source": "规则"}


def explain(ledger_path: str, quality: dict | None = None, use_ai: bool = True) -> dict:
    ledger = Ledger.load(ledger_path)
    facts = _facts(ledger)
    if not use_ai:
        return _rule(facts, quality or {})
    ok, _ = ollama_client.available()
    if not ok:
        out = _rule(facts, quality or {})
        out["source"] = "规则（本地模型不可用）"
        return out
    prompt = ("任务台账事实：\n" + json.dumps(facts, ensure_ascii=False, indent=2) +
              "\n质量结论：\n" + json.dumps(quality or {}, ensure_ascii=False))
    try:
        raw = ollama_client.generate_json(prompt, _SYSTEM)
        out = {"summary": str(raw.get("summary") or ""),
               "causes": [str(x) for x in (raw.get("causes") or [])][:4],
               "suggestions": [str(x) for x in (raw.get("suggestions") or [])][:4],
               "source": "AI"}
        if not out["summary"] or not out["causes"]:
            raise ValueError("模型输出不完整")
        return out
    except Exception as exc:
        out = _rule(facts, quality or {})
        out["source"] = f"规则（AI 诊断失败：{exc}）"
        return out
