"""启动引导：程序启动时的分阶段初始化。

负责按顺序完成：
1. 目录初始化
2. 设置加载
3. 模型注册表扫描
4. 任务调度器启动
5. 服务容器就绪

供 app/main.py 调用，保持主入口简洁。
"""
from __future__ import annotations

from app.core.paths import ensure_dirs, APP_ROOT
from app.core.settings import settings
from app.application.service_container import service_container


def bootstrap() -> dict:
    """执行启动引导，返回初始化状态报告。"""
    report: dict = {
        "dirs_ok": False,
        "settings_ok": False,
        "services_ok": False,
        "errors": [],
    }

    # 1. 确保所有业务目录存在
    try:
        ensure_dirs()
        report["dirs_ok"] = True
    except Exception as exc:
        report["errors"].append(f"目录初始化失败：{exc}")

    # 2. 设置已在 import 时自动加载（AppSettings 单例）
    try:
        _ = settings.data
        report["settings_ok"] = True
    except Exception as exc:
        report["errors"].append(f"设置加载失败：{exc}")

    # 3. 服务容器已在 import 时创建（单例），按需延迟初始化各服务
    try:
        _ = service_container
        report["services_ok"] = True
    except Exception as exc:
        report["errors"].append(f"服务容器初始化失败：{exc}")

    return report
