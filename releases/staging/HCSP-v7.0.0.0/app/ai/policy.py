"""策略与权限层：大模型只能说“想做什么”，能不能做由这里裁决。

设计原则（对应架构约定“AI 不直接控制程序”）：
- 白名单：只能调用注册表里真实存在、且当前可用的插件；
- 参数模板：每个插件允许哪些参数、什么类型、取值范围，全部写死在这里；
- 任何未知参数、路径、命令、脚本字段一律丢弃并记账，绝不透传给执行层；
- 所有裁决都留痕，写进计划与报告，方便复盘“模型提了什么、为什么被拦”。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


class PolicyError(RuntimeError):
    """计划在执行层被判定为不可执行。"""


@dataclass(frozen=True)
class Rule:
    kind: str                      # bool | int | float | box | enum | color
    default: Any = None
    lo: float | None = None
    hi: float | None = None
    choices: tuple[str, ...] = ()


SPECS: dict[str, dict[str, Rule]] = {
    "detect_faces": {"max_side": Rule("int", 1280, 320, 2560)},
    "embed_identity": {"box": Rule("box")},
    "swap_faces": {"restore": Rule("bool", False),
                   "color": Rule("bool", True),
                   "feather": Rule("float", 0.22, 0.0, 0.60),
                   "only_largest": Rule("bool", False)},
    "restore_faces": {"strength": Rule("float", 1.0, 0.0, 1.0),
                      "usm": Rule("bool", False)},
    "blend_fusion": {"color": Rule("bool", True),
                     "feather": Rule("float", 0.22, 0.0, 0.60),
                     "box": Rule("box")},
    # 背景替换只允许三种固定模式 + 合法色值，绝不接受任意字符串/路径
    "replace_background": {"mode": Rule("enum", "blur", choices=("blur", "color", "gradient")),
                           "strength": Rule("float", 0.7, 0.0, 1.0),
                           "color": Rule("color", "#2B6CB0"),
                           "feather": Rule("float", 0.35, 0.0, 0.60),
                           "box": Rule("box")},
    "track_faces": {},
    "evaluate_quality": {"threshold": Rule("float", 0.45, 0.20, 0.90)},
}

# 计划对象允许出现的顶层字段；多出来的字段一律忽略并记账
PLAN_KEYS = {"summary", "steps", "restore", "swap_all", "threshold", "note"}

# 这些参数名只要出现就直接拦掉：执行层永远不需要它们
_FORBIDDEN_PREFIX = ("cmd", "command", "shell", "powershell", "bash", "exec", "eval",
                     "subprocess", "system", "script", "path", "file", "filename",
                     "dir", "url", "download", "upload", "registry", "reg", "env",
                     "token", "password", "secret", "key")

# 值里出现这些片段，说明模型想让它“被执行”，不是参数
_DANGEROUS_VALUE = re.compile(
    r"(?i)(powershell|cmd\.exe|/c\s|&&|\|\||;\s*(del|rm|format|shutdown|reg)|\brm\s+-rf|"
    r"subprocess|os\.system|import\s+os|https?://|[A-Za-z]:\\)")


@dataclass
class Audit:
    blocked: list[str] = field(default_factory=list)     # 直接拒绝
    adjusted: list[str] = field(default_factory=list)    # 夹紧/改类型后放行
    dropped: list[str] = field(default_factory=list)     # 未知参数丢弃
    unknown_plan_keys: list[str] = field(default_factory=list)

    @property
    def clean(self) -> bool:
        return not self.blocked and not self.adjusted and not self.dropped

    def note(self) -> str:
        bits = []

        def short(items: list[str], label: str) -> str:
            head = "、".join(items[:3])
            more = f" 等 {len(items)} 项" if len(items) > 3 else ""
            return f"{label}：{head}{more}"

        if self.blocked:
            bits.append(short(self.blocked, "拦截"))
        if self.adjusted:
            bits.append(short(self.adjusted, "修正"))
        if self.dropped:
            bits.append(short(self.dropped, "丢弃未知参数"))
        if self.unknown_plan_keys:
            bits.append(short(self.unknown_plan_keys, "忽略多余字段"))
        return "；".join(bits)

    def as_dict(self) -> dict:
        return {"blocked": self.blocked, "adjusted": self.adjusted,
                "dropped": self.dropped, "unknown_plan_keys": self.unknown_plan_keys}


def _is_forbidden(name: str) -> bool:
    low = str(name).strip().lower()
    return any(low == p or low.startswith(p) for p in _FORBIDDEN_PREFIX)


def _coerce(rule: Rule, value: Any) -> tuple[Any, str | None, bool]:
    """返回 (值, 修正说明, 是否拦截)。类型不对直接丢弃，不做“猜”。"""
    if rule.kind == "bool":
        if isinstance(value, bool):
            return value, None, False
        if isinstance(value, (int, float)) and value in (0, 1):
            return bool(value), f"{value}→{bool(value)}", False
        if isinstance(value, str) and value.lower() in {"true", "false"}:
            return value.lower() == "true", f"'{value}'→布尔", False
        return rule.default, None, True
    if rule.kind in ("int", "float"):
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            return rule.default, None, True
        try:
            num = float(value)
        except (TypeError, ValueError):
            return rule.default, None, True
        if rule.kind == "int":
            num = int(round(num))
        if rule.lo is not None and num < rule.lo:
            return rule.lo, f"{value}→{rule.lo}", False
        if rule.hi is not None and num > rule.hi:
            return rule.hi, f"{value}→{rule.hi}", False
        return num, None, False
    if rule.kind == "box":
        if value is None:
            return None, None, False
        if isinstance(value, (list, tuple)) and len(value) == 4 and all(
                isinstance(v, (int, float)) and not isinstance(v, bool) for v in value):
            return [float(v) for v in value], None, False
        return None, None, True
    if rule.kind == "enum":
        text = str(value).strip().lower() if isinstance(value, str) else ""
        if text in rule.choices:
            return text, None, False
        if text:
            return rule.default, f"'{value}'→{rule.default}", False
        return rule.default, None, True
    if rule.kind == "color":
        text = str(value or "").strip() if isinstance(value, str) else ""
        if re.fullmatch(r"#?[0-9a-fA-F]{3}([0-9a-fA-F]{3})?", text):
            return ("#" + text.lstrip("#")).upper(), None, False
        return rule.default, (f"'{value}'→{rule.default}" if text else None), False
    return rule.default, None, True


def sanitize_params(engine_id: str, params: Any) -> tuple[dict, Audit]:
    """按插件模板收敛参数；未知/可疑一律丢弃，数值夹紧到安全区间。"""
    audit = Audit()
    if not isinstance(params, dict):
        if params not in (None, {}):
            audit.dropped.append(f"{engine_id}:非字典参数")
        return {}, audit
    spec = SPECS.get(engine_id, {})
    clean: dict = {}
    for name, value in params.items():
        key = str(name)
        if _is_forbidden(key):
            audit.blocked.append(f"{engine_id}.{key}")
            continue
        rule = spec.get(key)
        if rule is None:
            audit.dropped.append(f"{engine_id}.{key}")
            continue
        if isinstance(value, str) and _DANGEROUS_VALUE.search(value):
            audit.blocked.append(f"{engine_id}.{key}=可疑字符串")
            continue
        val, fix, blocked = _coerce(rule, value)
        if blocked:
            audit.dropped.append(f"{engine_id}.{key}=类型不符")
            continue
        if fix:
            audit.adjusted.append(f"{engine_id}.{key}:{fix}")
        clean[key] = val
    return clean, audit


def merge(a: Audit, b: Audit) -> Audit:
    return Audit(a.blocked + b.blocked, a.adjusted + b.adjusted,
                 a.dropped + b.dropped, a.unknown_plan_keys + b.unknown_plan_keys)


def audit_plan_raw(raw: dict) -> Audit:
    """模型原始 JSON 的顶层字段检查（只留已知字段，其余记账）。"""
    audit = Audit()
    for key in raw:
        if key not in PLAN_KEYS:
            audit.unknown_plan_keys.append(str(key))
    return audit


def ensure_executable(steps) -> None:
    """执行前最后一道门：只允许注册表内的插件，且必须当前可用。"""
    from ..engines import registry
    for s in steps:
        try:
            eng = registry.get(s.engine)
        except KeyError as exc:
            raise PolicyError(str(exc)) from exc
        ok, reason = eng.available()
        if not ok:
            raise PolicyError(f"插件 {s.engine} 当前不可用：{reason}")


def limits_note() -> str:
    """给界面/报告看的权限边界说明。"""
    return ("AI 只能提出方案：插件、参数、阈值全部经程序校验；"
            "路径、命令、脚本类字段不允许进入执行层。")


def validate_plan(plan) -> Audit:
    """对已生成的 Plan 再做一次策略审查，供首次计划和重规划共用。

    与 ``audit_plan_raw`` 不同，这里检查的是结构化步骤与参数，不把
    source/policy 等内部字段误判成“模型多余字段”。不可用插件直接抛
    PolicyError，由调用方决定停止或退回上一版计划。
    """
    from ..engines import registry
    audit = Audit()
    try:
        threshold = float(getattr(plan, "threshold", 0.45))
    except (TypeError, ValueError):
        threshold = 0.45
    if threshold < 0.20 or threshold > 0.90:
        audit.adjusted.append(f"plan.threshold:{threshold}→夹紧")
    for step in getattr(plan, "steps", []) or []:
        eid = str(getattr(step, "engine", "") or "")
        try:
            eng = registry.get(eid)
        except KeyError as exc:
            audit.blocked.append(f"{eid}:未知插件")
            raise PolicyError(str(exc)) from exc
        ok, reason = eng.available()
        if not ok:
            audit.blocked.append(f"{eid}:不可用")
            raise PolicyError(f"插件 {eid} 当前不可用：{reason}")
        clean, sub = sanitize_params(eid, getattr(step, "params", {}) or {})
        audit = merge(audit, sub)
        if clean != (getattr(step, "params", {}) or {}):
            # 不直接改调用方对象；执行层会按干净参数再走一次
            audit.adjusted.append(f"{eid}:参数已收敛")
    return audit
