"""工具调用层：把注册表里的引擎暴露成大模型可以直接调用的函数。

设计边界（与 ``policy`` 保持一致，绝不放宽）：
- 只暴露白名单工具，工具的可用参数在 ``policy.SPECS`` 里写死；
- 参数先过 ``policy.sanitize_params``，未知/路径/命令类字段直接丢弃并记账；
- 工具只吃内存里的图像数组，永远不接受文件路径、命令或脚本；
- 每次调用（名称、参数、耗时、结果摘要）都写进 history，供界面和报告展示。

这样“让大模型自己调工具”不会变成“让大模型控制程序”：模型只能组合已有的、
被审计过的图像处理能力。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np

from ..engines import registry
from . import policy

# 允许 Agent 调用的工具：都是「在已有结果上继续优化」的只读或图像级操作
AGENT_TOOLS: tuple[str, ...] = ("detect_faces", "evaluate_quality",
                                "blend_fusion", "restore_faces",
                                "replace_background")

# 参数说明（给模型看）；真正校验仍由 policy.SPECS 负责
_PARAMS: dict[str, dict[str, dict]] = {
    "detect_faces": {
        "max_side": {"type": "integer", "minimum": 320, "maximum": 2560,
                     "description": "检测时使用的最大边长，默认 1280"},
    },
    "evaluate_quality": {
        "threshold": {"type": "number", "minimum": 0.2, "maximum": 0.9,
                      "description": "身份相似度阈值，默认 0.45"},
    },
    "blend_fusion": {
        "feather": {"type": "number", "minimum": 0.0, "maximum": 0.6,
                    "description": "边缘羽化，0.3~0.4 更柔和，适合生硬边缘"},
        "color": {"type": "boolean", "description": "是否做肤色/亮度对齐，默认 true"},
    },
    "restore_faces": {
        "strength": {"type": "number", "minimum": 0.0, "maximum": 1.0,
                     "description": "修复强度，1.0 为全强度"},
        "usm": {"type": "boolean", "description": "缺少 GFPGAN 时用 USM 锐化降级"},
    },
    "replace_background": {
        "mode": {"type": "string", "enum": ["blur", "color", "gradient"],
                 "description": "blur=背景虚化 color=纯色背景 gradient=渐变棚拍"},
        "strength": {"type": "number", "minimum": 0.0, "maximum": 1.0,
                     "description": "虚化/变化强度，默认 0.7"},
        "color": {"type": "string", "description": "背景颜色，#RRGGBB"},
        "feather": {"type": "number", "minimum": 0.0, "maximum": 0.6,
                    "description": "人像边缘羽化，默认 0.35"},
    },
}

_DESC = {
    "detect_faces": "检测画面里的人脸位置与数量，用来确认人像范围",
    "evaluate_quality": "评估当前结果的相似度、清晰度、边缘与遮挡，给出结论与缺陷类型",
    "blend_fusion": "把换脸结果与原画面重新融合，降低生硬的拼接边缘",
    "restore_faces": "补充面部清晰度（GFPGAN，缺失时自动降级为 USM 锐化）",
    "replace_background": "更换背景：虚化 / 纯色 / 渐变棚拍，只改人像以外的区域",
}


@dataclass
class ToolContext:
    """一次优化会话的可变状态：工具直接在它上面改图，便于链式调用。"""

    image: np.ndarray
    original: np.ndarray | None = None       # 换脸前的原画面（融合用）
    source_path: str = ""
    source_box: list[float] | None = None
    threshold: float = 0.45
    history: list[dict] = field(default_factory=list)
    quality: dict = field(default_factory=dict)

    @property
    def changed(self) -> bool:
        return any(item.get("changed") for item in self.history)


def tool_schemas(names: tuple[str, ...] | list[str] | None = None) -> list[dict]:
    """OpenAI 兼容的 tools 数组（本机 Ollama 与云端接口通用）。"""
    picked = list(names or AGENT_TOOLS)
    out = []
    for name in picked:
        try:
            spec = registry.get(name).spec
        except KeyError:
            continue
        params = _PARAMS.get(name, {})
        schema = {"type": "object", "properties": params, "required": [],
                  "additionalProperties": False}
        out.append({"type": "function",
                    "function": {"name": name,
                                 "description": f"{spec.name}：{_DESC.get(name, spec.desc)}",
                                 "parameters": schema}})
    return out


def describe_tools(names: tuple[str, ...] | list[str] | None = None) -> str:
    """给提示词用的纯文本清单（模型不支持 tools 字段时也能读懂）。"""
    lines = []
    for item in tool_schemas(names):
        fn = item["function"]
        props = fn["parameters"]["properties"]
        detail = "，".join(f"{k}({v.get('type')})" for k, v in props.items()) or "无参数"
        lines.append(f"- {fn['name']}：{fn['description']}；参数：{detail}")
    return "\n".join(lines)


def _summary(engine_id: str, result: dict) -> str:
    """把工具返回值压成一行中文摘要，避免把数组塞回模型上下文。"""
    if engine_id == "detect_faces":
        return f"检测到 {int(result.get('count') or 0)} 张人脸"
    if engine_id == "evaluate_quality":
        return (f"结论 {result.get('verdict')}；相似度 {result.get('identity_best')}；"
                f"清晰度 {result.get('sharpness')}；缺陷 {result.get('defect') or '无'}；"
                f"说明：{result.get('reason')}")
    if engine_id == "blend_fusion":
        return f"已重新融合（处理 {result.get('faces', 0)} 张脸）"
    if engine_id == "restore_faces":
        return (f"已修复 {result.get('faces', 0)} 张脸"
                + (f"；{result.get('note')}" if result.get("note") else ""))
    if engine_id == "replace_background":
        return str(result.get("note") or f"背景已处理（{result.get('mode')}）")
    return "已完成"


def execute_tool(name: str, arguments: dict | None, ctx: ToolContext) -> dict:
    """执行一次工具调用；返回 {ok, summary, audit, seconds, changed}。"""
    engine_id = str(name or "").strip()
    started = time.time()
    if engine_id not in AGENT_TOOLS:
        return {"ok": False, "summary": f"不允许的工具：{engine_id or '空'}",
                "audit": {}, "seconds": 0.0, "changed": False}
    clean, audit = policy.sanitize_params(engine_id, arguments or {})
    try:
        eng = registry.get(engine_id)
    except KeyError:
        return {"ok": False, "summary": f"未知工具：{engine_id}", "audit": {},
                "seconds": 0.0, "changed": False}
    ok, reason = eng.available()
    if not ok:
        return {"ok": False, "summary": f"{engine_id} 当前不可用：{reason}",
                "audit": audit.as_dict(), "seconds": 0.0, "changed": False}
    try:
        if engine_id == "detect_faces":
            res = eng.run(image=ctx.image, **clean)
        elif engine_id == "evaluate_quality":
            if not ctx.source_path:
                return {"ok": False, "summary": "没有来源照片，无法做质量评估",
                        "audit": audit.as_dict(), "seconds": 0.0, "changed": False}
            res = eng.run(image=ctx.image, source_path=ctx.source_path,
                          source_box=ctx.source_box,
                          threshold=float(clean.get("threshold", ctx.threshold)),
                          before=ctx.original)
        elif engine_id == "blend_fusion":
            res = eng.run(before=ctx.original if ctx.original is not None else ctx.image,
                          after=ctx.image, box=clean.get("box"),
                          color=bool(clean.get("color", True)),
                          feather=float(clean.get("feather", 0.30)))
        else:      # restore_faces / replace_background：单图进出
            res = eng.run(image=ctx.image, **clean)
    except Exception as exc:
        item = {"ok": False, "summary": f"{engine_id} 执行失败：{exc}",
                "audit": audit.as_dict(), "seconds": round(time.time() - started, 3),
                "changed": False}
        ctx.history.append({"tool": engine_id, "arguments": clean, **item})
        return item

    new_image = res.get("image") if isinstance(res, dict) else None
    mutating = ("blend_fusion", "restore_faces", "replace_background")
    changed = bool(isinstance(new_image, np.ndarray) and engine_id in mutating)
    if changed:
        ctx.image = new_image
    if engine_id == "evaluate_quality" and isinstance(res, dict):
        ctx.quality = res
    item = {"ok": True, "summary": _summary(engine_id, res if isinstance(res, dict) else {}),
            "audit": audit.as_dict(), "seconds": round(time.time() - started, 3),
            "changed": changed}
    ctx.history.append({"tool": engine_id, "arguments": clean, **item})
    return item