"""启动授权隔离契约测试（TASK-AUTH-LOCAL-001 / TASK-AUTH-LOCAL-002）。

约束：
- 未授权（无本地激活记录）时 login_auth.has_persisted_activation() 必须返回 False，
  且 TOTP / 固定激活码错误码均被拒绝；
- 导入 app.main 时不得在模块顶层绑定 MainWindow / bootstrap / ServiceContainer，
  业务类与服务必须延后到授权通过后的 main() 内部导入；
- 正式版不得存在 --shot / HCSP_ALLOW_UNLICENSED_SHOT 授权旁路；
- 这些断言防止“授权前就实例化业务容器 / 主窗口”的回退。

说明：本用例不启动 Qt 事件循环、不弹模态窗口；只校验导入期副作用与门禁契约。
当 Qt/PySide6 或 OpenCV 缺失（如 Linux 无 libGL）时，与图形相关的导入期检查会
如实标记为 SKIP，不伪造通过；pure-Python 的授权逻辑断言始终执行。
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
        cls.main_module = None
        cls.source = ""
        cls._import_error = ""
        try:
            import app.main as main_module
            cls.main_module = main_module
            cls.source = inspect.getsource(main_module)
        except ImportError as exc:
            # Qt/cv2 等图形依赖缺失，导入期检查无法执行，如实标记
            cls._import_error = str(exc)

    def test_business_classes_not_bound_at_import(self) -> None:
        """导入期不得把业务主窗口 / 引导 / 容器绑定为模块属性。"""
        if self.main_module is None:
            self.skipTest(f"app.main 导入失败（图形依赖缺失）：{self._import_error}")
        for name in ("MainWindow", "ServiceContainer", "bootstrap"):
            self.assertFalse(
                hasattr(self.main_module, name),
                f"导入期不应绑定业务符号 {name}，须延后到授权后导入")

    def test_no_top_level_business_imports(self) -> None:
        """源码顶层不得直接导入主窗口、引导与服务容器（必须在 main() 内延迟导入）。"""
        if self.main_module is None:
            self.skipTest(f"app.main 导入失败（图形依赖缺失）：{self._import_error}")
        top_level = [
            line for line in self.source.splitlines()
            if line and not line[0].isspace() and not line.startswith("#")
        ]
        joined = "\n".join(top_level)
        self.assertNotIn("from app.ui.main_window import MainWindow", joined)
        self.assertNotIn("from app.application.bootstrap import bootstrap", joined)
        self.assertNotIn("from app.application.service_container import ServiceContainer",
                         joined)

    def test_unauthorized_has_persisted_activation_false(self) -> None:
        """无本地激活记录时，has_persisted_activation() 必须返回 False。"""
        from app.core import login_auth
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["HCSP_ACTIVATION_FILE"] = str(Path(tmp) / "activation.json")
            try:
                self.assertFalse(login_auth.has_persisted_activation())
            finally:
                os.environ.pop("HCSP_ACTIVATION_FILE", None)

    def test_totp_and_activation_code_reject_invalid(self) -> None:
        """错误 TOTP / 固定激活码一律拒绝，不得默认放行。"""
        from app.core import login_auth
        self.assertFalse(login_auth.verify_totp("000000"))
        self.assertFalse(login_auth.verify_activation_code("ABCDEF"))
        self.assertEqual(login_auth.normalize_activation_code(""), "")

    def test_main_entry_exists(self) -> None:
        """main() 入口必须存在并可调用。"""
        if self.main_module is None:
            self.skipTest(f"app.main 导入失败（图形依赖缺失）：{self._import_error}")
        self.assertTrue(callable(getattr(self.main_module, "main", None)))

    def test_no_shot_bypass_in_release(self) -> None:
        """正式版不得通过 --shot 或 HCSP_ALLOW_UNLICENSED_SHOT 绕过授权。"""
        if self.main_module is None:
            self.skipTest(f"app.main 导入失败（图形依赖缺失）：{self._import_error}")
        self.assertFalse(hasattr(self.main_module, "shot_mode_enabled"),
                         "shot_mode_enabled 不得存在（已移除授权旁路）")
        self.assertFalse(hasattr(self.main_module, "SHOT_ENV"),
                         "SHOT_ENV 不得存在（已移除环境变量旁路）")


if __name__ == "__main__":
    unittest.main(verbosity=2)
