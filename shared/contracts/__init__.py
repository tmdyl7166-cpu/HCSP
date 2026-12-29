"""HCSP 统一数据契约（shared/contracts）。

本模块定义统一内核与 UI、管理端、引擎之间的数据契约。
所有字段均有明确类型、必填规则、默认值与版本兼容策略。

设计原则：
- 不重复创建已有等价数据结构；旧模块通过适配层（app/core/*.py、app/pipeline/*.py）与本契约互操作。
- 只放数据结构与枚举，不放业务逻辑、不放私钥、不放管理员账户。
- 字段缺省时使用明确默认值，反序列化时缺少字段按默认值处理，保证前后向兼容。
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields, asdict
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional


CONTRACT_SCHEMA_VERSION = "1.0.0"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _to_dict_value(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    if dataclasses_is_dataclass(value):
        return asdict(value)
    if isinstance(value, (list, tuple)):
        return [_to_dict_value(v) for v in value]
    if isinstance(value, dict):
        return {k: _to_dict_value(v) for k, v in value.items()}
    return value


def dataclasses_is_dataclass(value: Any) -> bool:
    return hasattr(value, "__dataclass_fields__")


class ContractBase:
    """契约基类：提供版本、序列化与反序列化。"""

    schema_version: str = CONTRACT_SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return _to_dict_value(asdict(self))

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ContractBase":
        known = {f.name for f in fields(cls) if f.init}
        init_kwargs: dict[str, Any] = {}
        for f in fields(cls):
            if not f.init:
                continue
            name = f.name
            if name in data and data[name] is not None:
                init_kwargs[name] = data[name]
            else:
                init_kwargs[name] = f.default if f.default is not field else None
        return cls(**init_kwargs)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 枚举
# ---------------------------------------------------------------------------


class TaskStatus(str, Enum):
    PENDING = "pending"
    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    RETRYING = "retrying"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


class ToolStatus(str, Enum):
    READY = "ready"
    BUSY = "busy"
    UNAVAILABLE = "unavailable"
    ERROR = "error"
    DISABLED = "disabled"


class QualityVerdict(str, Enum):
    PASS = "pass"
    WARNING = "warning"
    FAIL = "fail"
    NOT_APPLICABLE = "not_applicable"
    NOT_MEASURED = "not_measured"


class InitState(str, Enum):
    NOT_STARTED = "NOT_STARTED"
    DETECTING = "DETECTING"
    CHECKING_DEPENDENCIES = "CHECKING_DEPENDENCIES"
    INSTALLING = "INSTALLING"
    VERIFYING = "VERIFYING"
    READY = "READY"
    FAILED = "FAILED"
    RECOVERING = "RECOVERING"


class TaskType(str, Enum):
    IMAGE = "image"
    VIDEO = "video"
    AR = "ar"
    GENERATE = "generate"


# ---------------------------------------------------------------------------
# 设备能力
# ---------------------------------------------------------------------------


@dataclass
class CpuInfo:
    model: str = ""
    cores: int = 0
    threads: int = 0


@dataclass
class GpuInfo:
    name: str = ""
    vram_mb: int = 0
    provider: str = "CPU"
    available: bool = False


@dataclass
class DiskInfo:
    total_gb: float = 0.0
    free_gb: float = 0.0
    path: str = ""


@dataclass
class DeviceCapability(ContractBase):
    """设备能力快照，供任务调度与模型加载决策使用。"""

    os: str = ""
    architecture: str = ""
    cpu: CpuInfo = field(default_factory=CpuInfo)
    memory_mb: int = 0
    gpu: GpuInfo = field(default_factory=GpuInfo)
    disk: DiskInfo = field(default_factory=DiskInfo)
    runtime_versions: dict[str, str] = field(default_factory=dict)
    supported_features: list[str] = field(default_factory=list)
    performance_profile: str = "cpu_only"
    detected_at: str = field(default_factory=_utc_now)

    def to_summary(self) -> dict[str, Any]:
        return {
            "os": self.os,
            "architecture": self.architecture,
            "cpu_cores": self.cpu.cores,
            "memory_mb": self.memory_mb,
            "gpu": self.gpu.name or "未知",
            "vram_mb": self.gpu.vram_mb,
            "free_disk_gb": round(self.disk.free_gb, 2),
            "performance_profile": self.performance_profile,
            "detected_at": self.detected_at,
        }


# ---------------------------------------------------------------------------
# 模型能力
# ---------------------------------------------------------------------------


@dataclass
class ModelCapability(ContractBase):
    """单个模型的能力与状态声明。"""

    model_id: str = ""
    model_type: str = ""  # detection | identity | swap | restore | generate | analysis
    provider: str = "local"  # local | api
    runtime: str = "onnx"  # onnx | llama_cpp | api | builtin
    installed: bool = False
    available: bool = False
    version: str = ""
    resource_requirements: dict[str, Any] = field(default_factory=dict)
    capabilities: list[str] = field(default_factory=list)
    validation_status: str = "unknown"  # unknown | valid | invalid | missing
    path: str = ""
    sha256: str = ""

    def is_ready(self) -> bool:
        return bool(self.installed and self.available and self.validation_status == "valid")


# ---------------------------------------------------------------------------
# 工具定义
# ---------------------------------------------------------------------------


@dataclass
class ToolDefinition(ContractBase):
    """统一注册中心中的工具声明。"""

    tool_id: str = ""
    category: str = ""  # material_analysis | face_detect | segment | occlusion | swap | blend | ...
    version: str = "1.0.0"
    inputs: list[str] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)
    dependencies: list[str] = field(default_factory=list)
    resource_requirements: dict[str, Any] = field(default_factory=dict)
    supported_task_types: list[str] = field(default_factory=list)
    enabled: bool = True
    validation_status: str = "unknown"
    timeout_s: float = 30.0
    cancellable: bool = True
    recoverable: bool = True


# ---------------------------------------------------------------------------
# 任务请求与执行计划
# ---------------------------------------------------------------------------


@dataclass
class TaskRequest(ContractBase):
    """用户提交的业务任务，统一入口。"""

    task_id: str = ""
    project_id: str = ""
    task_type: str = TaskType.IMAGE
    input_assets: list[str] = field(default_factory=list)
    target_person_ids: list[int] = field(default_factory=list)
    output_options: dict[str, Any] = field(default_factory=dict)
    quality_profile: str = "standard"
    execution_preferences: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=_utc_now)


@dataclass
class PlanStep(ContractBase):
    engine: str = ""
    why: str = ""
    params: dict[str, Any] = field(default_factory=dict)
    depends_on: list[str] = field(default_factory=list)
    optional: bool = False


@dataclass
class ExecutionPlan(ContractBase):
    """规划器生成的可执行计划。"""

    plan_id: str = ""
    task_id: str = ""
    steps: list[PlanStep] = field(default_factory=list)
    dependencies: dict[str, list[str]] = field(default_factory=dict)
    selected_tools: list[str] = field(default_factory=list)
    selected_models: list[str] = field(default_factory=list)
    expected_outputs: list[str] = field(default_factory=list)
    retry_policy: dict[str, Any] = field(default_factory=dict)
    source: str = "rule"  # ai | rule
    created_at: str = field(default_factory=_utc_now)


# ---------------------------------------------------------------------------
# 工具执行结果
# ---------------------------------------------------------------------------


@dataclass
class ToolExecutionResult(ContractBase):
    """单次工具调用的真实执行结果。"""

    execution_id: str = ""
    tool_id: str = ""
    status: str = ToolStatus.READY
    input_refs: list[str] = field(default_factory=list)
    output_refs: list[str] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    duration: float = 0.0
    errors: list[str] = field(default_factory=list)
    started_at: str = field(default_factory=_utc_now)
    finished_at: str = field(default_factory=_utc_now)

    @property
    def ok(self) -> bool:
        return self.status in (ToolStatus.READY, ToolStatus.DONE) and not self.errors


# ---------------------------------------------------------------------------
# 质量报告
# ---------------------------------------------------------------------------


@dataclass
class QualityMetric(ContractBase):
    name: str = ""
    value: float = 0.0
    threshold: float = 0.0
    unit: str = ""
    measured_by: str = ""
    applicable: bool = True
    verdict: str = QualityVerdict.NOT_MEASURED


@dataclass
class QualityIssue(ContractBase):
    code: str = ""
    message: str = ""
    severity: str = "warning"  # info | warning | error | critical
    suggestion: str = ""
    retry_recommended: bool = False


@dataclass
class QualityReport(ContractBase):
    """统一质量报告，供返工决策与成果交付闸门使用。"""

    report_id: str = ""
    task_id: str = ""
    overall_status: str = QualityVerdict.NOT_MEASURED
    overall_score: float = 0.0
    metrics: list[QualityMetric] = field(default_factory=list)
    issues: list[QualityIssue] = field(default_factory=list)
    failure_reasons: list[str] = field(default_factory=list)
    retry_recommendations: list[str] = field(default_factory=list)
    artifact_validation: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=_utc_now)

    def passed(self) -> bool:
        return self.overall_status == QualityVerdict.PASS


# ---------------------------------------------------------------------------
# 任务结果
# ---------------------------------------------------------------------------


@dataclass
class TaskResult(ContractBase):
    """任务完成后的真实交付结果。"""

    task_id: str = ""
    status: str = TaskStatus.PENDING
    output_assets: list[str] = field(default_factory=list)
    quality_report: Optional[QualityReport] = None
    processing_report: dict[str, Any] = field(default_factory=dict)
    project_id: str = ""
    timestamps: dict[str, str] = field(default_factory=dict)
    error: str = ""

    def to_summary(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "status": self.status,
            "output_assets": list(self.output_assets),
            "overall_status": self.quality_report.overall_status
            if self.quality_report
            else QualityVerdict.NOT_MEASURED,
            "error": self.error,
        }


# ---------------------------------------------------------------------------
# 任务事件
# ---------------------------------------------------------------------------


@dataclass
class TaskEvent(ContractBase):
    """统一任务状态与进度事件，供 UI 与运行监控订阅。"""

    event_id: str = ""
    task_id: str = ""
    project_id: str = ""
    status: str = TaskStatus.QUEUED
    progress: int = 0
    message: str = ""
    stage: str = ""
    timestamp: str = field(default_factory=_utc_now)
    metadata: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# 初始化状态（首次启动）
# ---------------------------------------------------------------------------


@dataclass
class InitReport(ContractBase):
    state: str = InitState.NOT_STARTED
    message: str = ""
    device_capability: Optional[DeviceCapability] = None
    checks: dict[str, Any] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    created_at: str = field(default_factory=_utc_now)
