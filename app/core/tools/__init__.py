"""可选工具治理层（v7.0.1 引入）。

设计约束（见 docs/operations/TOOL_ASSET_LOCK.md 与计划 §2）：
- 工具元数据只有一个事实源：``tool_manifest.py``（下载地址与哈希硬编码，仅开发者修改）；
- 状态只有一个事实源：``tool_registry.py``（UI/任务/报告都读它，不各自维护）；
- 下载语义与 ``app.ai.llama_cpp_client`` 对齐（Range 续传 + Content-Range 校验 + 隔离）；
- 十项工具按"缺陷 → 工具"互斥表按需调用，不做无条件串行叠加。
"""
from __future__ import annotations

__all__ = [
    "tool_manifest", "tool_registry", "net_download",
    "download_coordinator", "tool_installer", "tool_health_check",
    "tool_bootstrap", "tool_preflight",
]
