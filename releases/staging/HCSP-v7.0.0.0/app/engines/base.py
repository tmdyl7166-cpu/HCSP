"""专业引擎插件层：所有能力的统一接口。

设计原则（对应架构里的“专业 AI 引擎层”）：
- 每个插件只回答四件事：我能做什么、需要什么输入、大概多少开销、返回什么结果。
- 调度中心（AI 或规则）只读 describe()，永远不需要知道插件内部用什么网络。
- 换模型只换插件实现，上层编排逻辑不动。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class EngineSpec:
    id: str                  # 唯一标识，计划里直接用它
    name: str                # 中文名
    capability: str          # detect / embed / swap / restore / blend / track / evaluate
    source: str              # 模型或算法来源（给合规用）
    license_note: str        # 许可说明
    desc: str                # 一句话说明能做什么
    inputs: list[str] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)
    cost: str = "中等"        # 速度/资源提示，纯文本，给用户看的
    version: str = ""        # 插件/模型版本，健康卡展示
    fallback: str = ""       # 失败时的备选路径说明
    model_key: str = ""      # 绑定的模型 key（用于版本清单/热更换）
    hot_swap: bool = False   # 是否支持不重启进程更换版本
    # ---- 说明书要求的工具注册中心声明项（Phase D 补齐，全部有默认值不破坏旧插件） ----
    requires_api_key: bool = False   # 是否需要云端 API Key（本地引擎为 False）
    hardware: str = "cpu"            # 硬件要求：cpu / cpu+gpu
    memory_mb: int = 0               # 预计常驻内存增量（MB）；0 表示未实测
    concurrency: int = 1             # 同时可执行的任务数上限
    timeout_s: float = 0.0           # 固定超时（秒）；0 表示按任务检查点协作式取消
    cancellable: bool = False        # 长任务执行中是否支持协作式取消
    error_format: str = "EngineError(engine_id, 中文原因)"
    recoverable: bool = True         # 失败后是否可单步重跑/恢复


class EngineError(RuntimeError):
    """插件执行失败：带上插件名，方便编排层给出中文原因。"""

    def __init__(self, engine_id: str, message: str) -> None:
        super().__init__(f"{engine_id}: {message}")
        self.engine_id = engine_id
        self.message = message


class Engine:
    """插件基类。子类实现 available() 与 run()。"""

    spec: EngineSpec

    def blocked_reason(self) -> str:
        """许可策略禁用原因；空串表示当前设置允许运行。"""
        if not self.spec.model_key:
            return ""
        try:
            from ..core import models
            return models.model_block_reason(self.spec.model_key)
        except Exception as exc:
            return f"许可检查失败，已按不可用处理：{exc}"

    def license_meta(self) -> dict:
        if not self.spec.model_key:
            return {"license": "", "commercial_allowed": True,
                    "license_status": "not_applicable", "license_detail": ""}
        try:
            from ..core import models
            info = models.license_info(self.spec.model_key)
            status = models.license_status(self.spec.model_key)
            return {"license": info.get("license") or self.spec.license_note,
                    "commercial_allowed": bool(info.get("commercial_allowed", False)),
                    "license_status": status["status"],
                    "license_detail": status["detail"]}
        except Exception:
            return {"license": self.spec.license_note, "commercial_allowed": False,
                    "license_status": "unknown", "license_detail": "许可检查失败"}

    def available(self) -> tuple[bool, str]:
        """（是否可用，中文原因）。不可用时计划里会被跳过。"""
        raise NotImplementedError

    def run(self, **kwargs: Any) -> dict:
        raise NotImplementedError

    def describe(self) -> dict:
        """给 AI 调度中心看的结构化能力说明。"""
        ok, reason = False, "未检测"
        try:
            ok, reason = self.available()
        except Exception as exc:  # 探测失败也不能让计划器崩溃
            reason = f"检测失败：{exc}"
        model_info: dict = {}
        if self.spec.model_key:
            try:
                from ..core.model_manager import manager
                model_info = manager.describe(self.spec.model_key)
            except Exception as exc:
                model_info = {"version": "", "sha256": "",
                              "hot_swap": False, "error": str(exc)}
        license = self.license_meta()
        return {
            "id": self.spec.id,
            "name": self.spec.name,
            "capability": self.spec.capability,
            "desc": self.spec.desc,
            "inputs": self.spec.inputs,
            "outputs": self.spec.outputs,
            "cost": self.spec.cost,
            "version": self.spec.version,
            "license": license["license"] or self.spec.license_note,
            "license_status": license["license_status"],
            "license_detail": license["license_detail"],
            "commercial_allowed": license["commercial_allowed"],
            "blocked": bool(self.blocked_reason()),
            "block_reason": self.blocked_reason(),
            "fallback": self.spec.fallback,
            "model_key": self.spec.model_key,
            "model_version": str(model_info.get("version") or ""),
            "sha256": str(model_info.get("sha256") or ""),
            "hot_swap": bool(self.spec.hot_swap and model_info.get("hot_swap", False)),
            "model_versions": model_info.get("versions", []),
            "available": ok,
            "reason": reason,
            # 注册表声明项（工具调用闭环据此判断是否允许被计划命中）
            "requires_api_key": bool(self.spec.requires_api_key),
            "hardware": self.spec.hardware,
            "memory_mb": int(self.spec.memory_mb),
            "concurrency": int(self.spec.concurrency),
            "timeout_s": float(self.spec.timeout_s),
            "cancellable": bool(self.spec.cancellable),
            "error_format": self.spec.error_format,
            "recoverable": bool(self.spec.recoverable),
        }


class FuncEngine(Engine):
    """用函数包装的简易插件，减少样板代码。"""

    def __init__(self, spec: EngineSpec, fn: Callable[..., dict],
                 probe: Callable[[], tuple[bool, str]] | None = None) -> None:
        self.spec = spec
        self._fn = fn
        self._probe = probe or (lambda: (True, "就绪"))

    def available(self) -> tuple[bool, str]:
        blocked = self.blocked_reason()
        if blocked:
            return False, blocked
        try:
            return self._probe()
        except Exception as exc:
            return False, f"检测失败：{exc}"

    def run(self, **kwargs: Any) -> dict:
        blocked = self.blocked_reason()
        if blocked:
            raise EngineError(self.spec.id, blocked)
        try:
            return self._fn(**kwargs)
        except EngineError:
            raise
        except Exception as exc:
            raise EngineError(self.spec.id, str(exc)) from exc
