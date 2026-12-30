"""B 阶段：快速模式在真实设置页上的接线与持久化（offscreen Qt）。

验证内容（用户批准边界的界面侧）：
- 设置页存在“快速模式”开关，默认关闭，界面带有指定的画质代价说明；
- 勾选后点“应用画质设置”会写入 `swap_fast_mode`，且引擎取到的像素增强档位为 128；
- 取消勾选并再次应用，恢复原有 256 自动策略；
- 落盘文件里真实存在该键，可被下一次启动读回；
- 只改这一个键，不串联改动其他合成设置。

真实推理（单脸/双脸/多人视频）由 `reports/fast_mode/` 的真机运行证据覆盖。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

# 隔离用户目录：设置写入临时 HCSP_HOME，不改本机 Settings/app.json
os.environ["HCSP_HOME"] = tempfile.mkdtemp(prefix="hcsp_fastmode_ui_")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.core import settings as settings_mod  # noqa: E402
from app.core.settings import settings  # noqa: E402
from app.core.swap import _pixel_boost  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402
from app.ui.theme import apply_theme  # noqa: E402

SPEC = types.SimpleNamespace(size=128, default_boost=0, supported=True)
KEY = "swap_fast_mode"
WARNING = "处理更快，但皮肤纹理和发丝细节可能降低，边缘融合效果可能略有差异"


def spin(app, n: int = 8) -> None:
    for _ in range(n):
        app.processEvents()
        time.sleep(0.01)


class FastModeUITest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self) -> None:
        self._snap = dict(settings._data)
        settings._data[KEY] = False
        settings._data["swap_pixel_boost"] = 0
        self.win = MainWindow()
        self.win.resize(1280, 800)
        spin(self.app, 10)
        self.win.navigate("settings")
        spin(self.app, 8)
        self.page = self.win.page_settings

    def tearDown(self) -> None:
        try:
            self.win.close()
            spin(self.app, 4)
        finally:
            settings._data.clear()
            settings._data.update(self._snap)

    def _boost(self) -> int:
        with mock.patch.object(settings_mod.AppSettings, "get_recommended_boost", return_value=256):
            return _pixel_boost(SPEC, "offline")

    def test_switch_defaults_off_with_warning_text(self) -> None:
        self.assertFalse(self.page.chk_fast_mode.isChecked())
        self.assertEqual(self._boost(), 256)
        self.assertIn("快速模式", self.page.chk_fast_mode.text())
        self.assertIn(WARNING, self.page.fast_mode_note.text())
        self.assertIn("128", self.page.chk_fast_mode.toolTip())

    def test_enable_applies_and_persists_128(self) -> None:
        # “应用画质设置”按设计会整体保存质量面板控件值；这里只校验与快速模式无关的
        # 合成链路键没有被串联改动（值取自加载后的控件，不应变化）。
        watched = ("swap_face_parsing", "pyramid_blend", "bytetrack_enabled",
                   "dis_flow_enabled", "tools_modnet_enabled", "occlusion_gate_enabled")
        before = {k: settings.get(k) for k in watched}
        self.page.chk_fast_mode.setChecked(True)
        self.page.btn_quality_apply.click()
        spin(self.app, 4)
        self.assertIs(settings.get(KEY), True)
        self.assertEqual(self._boost(), 128)
        after = {k: settings.get(k) for k in watched}
        self.assertEqual(before, after)  # 没有串联改动其他合成设置
        self.assertTrue(settings.save())
        raw = json.loads(settings_mod.SETTINGS_FILE.read_text("utf-8"))
        self.assertIs(raw.get(KEY), True)

    def test_disable_restores_256(self) -> None:
        self.page.chk_fast_mode.setChecked(True)
        self.page.btn_quality_apply.click()
        spin(self.app, 4)
        self.assertEqual(self._boost(), 128)
        self.page.chk_fast_mode.setChecked(False)
        self.page.btn_quality_apply.click()
        spin(self.app, 4)
        self.assertIs(settings.get(KEY), False)
        self.assertEqual(self._boost(), 256)
        self.assertTrue(settings.save())
        raw = json.loads(settings_mod.SETTINGS_FILE.read_text("utf-8"))
        self.assertIs(raw.get(KEY), False)

    def test_explicit_boost_key_untouched_by_toggle(self) -> None:
        combo = self.page.combo_pixel_boost
        combo.setCurrentIndex(combo.findData(512))
        self.page.chk_fast_mode.setChecked(True)
        self.page.btn_quality_apply.click()
        spin(self.app, 4)
        self.assertEqual(settings.get("swap_pixel_boost"), 512)  # 下拉值本身没被改写
        self.assertEqual(self._boost(), 128)                      # 但快速模式优先
