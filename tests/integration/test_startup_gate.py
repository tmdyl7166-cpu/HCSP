"""启动授权隔离契约测试（TASK-LICENSE-001 / LIC-007）。

约束：
- 导入 ``app.main`` 时不得在模块顶层绑定 MainWindow / bootstrap / ServiceContainer，
  业务类与服务必须延后到授权通过后的 ``main()`` 内部导入；
- 未授权（空许可证目录）时新信任包必须返回 False，且 HMAC/固定码/裸签被拒绝；
- 这些断言防止“授权前就实例化业务容器 / 主窗口”的回退。

说明：本用例不启动 Qt 事件循环、不弹模态窗口；只校验导入期副作用与门禁契约。
"""
from __future__ import annotations

import inspect
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class StartupGateContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        import app.main as main_module
        cls.main_module = main_module
        cls.source = inspect.getsource(main_module)

    def test_business_classes_not_bound_at_import(self) -> None:
        """导入期不得把业务主窗口 / 引导 / 容器绑定为模块属性。"""
        for name in ("MainWindow", "ServiceContainer", "bootstrap"):
            self.assertFalse(
                hasattr(self.main_module, name),
                f"导入期不应绑定业务符号 {name}，须延后到授权后导入")

    def test_no_top_level_business_imports(self) -> None:
        """源码顶层不得直接导入主窗口、引导与服务容器（必须在 main() 内延迟导入）。"""
        top_level = [
            line for line in self.source.splitlines()
            if line and not line[0].isspace() and not line.startswith("#")
        ]
        joined = "\n".join(top_level)
        self.assertNotIn("from app.ui.main_window import MainWindow", joined)
        self.assertNotIn("from app.application.bootstrap import bootstrap", joined)
        self.assertNotIn("from app.application.service_container import ServiceContainer",
                         joined)

    def test_unauthorized_manager_status_false(self) -> None:
        from app.core.license import get_manager

        with tempfile.TemporaryDirectory() as tmp:
            os.environ["HCSP_LICENSE_FILE"] = str(Path(tmp) / "license.json")
            try:
                ok, reason, info = get_manager().status()
            finally:
                os.environ.pop("HCSP_LICENSE_FILE", None)
        self.assertFalse(ok)
        self.assertIsInstance(reason, str)
        self.assertIsNone(info)

    def test_legacy_shell_refuses_old_trust_paths(self) -> None:
        """兼容外壳不再内嵌旧秘密：TOTP/固定码/会话/通行证一律不通过。"""
        from app.core import licensing

        self.assertFalse(licensing.verify_totp("000000"))
        self.assertFalse(licensing.verify_activation_code("ABCDEF"))
        self.assertEqual(licensing.normalize_activation_code(""), "")
        self.assertFalse(licensing.session_verified())
        self.assertFalse(licensing.consume_first_run_pass())
        ok, _ = licensing.activate_at(None, "x")
        self.assertFalse(ok)
        ok, _ = licensing.create_first_run_pass(None)
        self.assertFalse(ok)

    def test_main_entry_exists(self) -> None:
        self.assertTrue(callable(getattr(self.main_module, "main", None)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
