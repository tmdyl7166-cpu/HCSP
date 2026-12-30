"""B 阶段：快速模式（swap_fast_mode）设置语义的离线不变量。

覆盖用户批准的边界：
- 默认关闭；关闭时 `get_effective_boost`/`_pixel_boost` 完全等于原有自动策略（纯 CPU 256）；
- 显式开启后离线固定 128；
- 实时链路不受该开关影响；
- 开关只影响自身键，不写其他设置；
- 落盘后可被新实例读回（重启恢复）。

真实推理与界面接线由 `tests/gui/test_fast_mode_ui.py` 与
`reports/fast_mode/` 下的真机证据覆盖，本套件不伪造推理结果。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 隔离用户设置目录：本套件会真实 save()，必须落到临时 HCSP_HOME，
# 否则会把 swap_fast_mode=True 写进本机 Settings/app.json（2026-12-30 实测过污染）。
ISOLATED_HOME = tempfile.mkdtemp(prefix="hcsp_fastmode_unit_")
os.environ["HCSP_HOME"] = ISOLATED_HOME

from app.core import settings as settings_mod  # noqa: E402
from app.core.settings import FAST_MODE_BOOST, settings  # noqa: E402
from app.core.swap import _pixel_boost  # noqa: E402

KEY = "swap_fast_mode"
# inswapper 规格：size=128；只用到 size/default_boost 两个字段
SPEC = types.SimpleNamespace(size=128, default_boost=0, supported=True)


class FastModeBoostTest(unittest.TestCase):
    def setUp(self) -> None:
        self._snap = dict(settings._data)
        settings._data.pop(KEY, None)
        settings._data["swap_pixel_boost"] = 0
        settings._data["swap_pixel_boost_realtime"] = 0
        settings._data["swap_boost_auto"] = True

    def tearDown(self) -> None:
        settings._data.clear()
        settings._data.update(self._snap)

    def _boost(self, mode: str = "offline") -> int:
        # 设备无关：把推荐档固定成 CPU 基准 256
        with mock.patch.object(settings_mod.AppSettings, "get_recommended_boost", return_value=256):
            return _pixel_boost(SPEC, mode)

    def test_default_flag_present_and_off(self) -> None:
        """默认必须是 False，保证升级后行为不变。"""
        self.assertIn(KEY, settings_mod.DEFAULTS)
        self.assertIs(settings_mod.DEFAULTS[KEY], False)
        self.assertFalse(settings.fast_mode_enabled())

    def test_default_resolves_to_original_auto_256(self) -> None:
        """关闭态：等效长度仍是“显式 0 → 自动 256”，与 B 阶段之前一致。"""
        self.assertEqual(settings.get_effective_boost("offline"), 0)
        self.assertEqual(self._boost(), 256)

    def test_explicit_key_still_wins_when_fast_mode_off(self) -> None:
        """关闭态下用户显式档位照常生效（原逻辑不变）。"""
        settings._data["swap_pixel_boost"] = 512
        self.assertEqual(settings.get_effective_boost("offline"), 512)
        self.assertEqual(self._boost(), 512)

    def test_fast_mode_on_uses_128(self) -> None:
        settings._data[KEY] = True
        self.assertTrue(settings.fast_mode_enabled())
        self.assertEqual(settings.get_effective_boost("offline"), FAST_MODE_BOOST)
        self.assertEqual(FAST_MODE_BOOST, 128)
        self.assertEqual(self._boost(), 128)

    def test_fast_mode_off_restores_previous_strategy(self) -> None:
        settings._data[KEY] = True
        self.assertEqual(self._boost(), 128)
        settings._data[KEY] = False
        self.assertEqual(self._boost(), 256)
        settings._data["swap_pixel_boost"] = 512
        self.assertEqual(self._boost(), 512)

    def test_realtime_chain_not_affected(self) -> None:
        """实时链路读自己的键，快速模式不改变实时行为（默认 0 = 不增强）。"""
        settings._data[KEY] = True
        self.assertEqual(settings.get_effective_boost("realtime"), 0)
        self.assertEqual(self._boost("realtime"), 128)  # 实时=模型原生尺寸 128

    def test_no_side_effects_on_other_settings(self) -> None:
        """切换开关不写其他键（逐键比对，排除时间戳类易变键）。"""
        before = {k: v for k, v in settings._data.items() if k != KEY}
        settings._data[KEY] = True
        self.assertEqual(settings.get_effective_boost("offline"), 128)
        after = {k: v for k, v in settings._data.items() if k != KEY}
        self.assertEqual(before, after)

    def test_persistence_round_trip(self) -> None:
        """真实 save() 落盘 + 新实例 load() 读回：模拟重启后保持选择。"""
        tmp = Path(tempfile.mkdtemp(prefix="hcsp_fastmode_"))
        app_json = tmp / "app.json"
        with mock.patch.object(settings_mod, "SETTINGS_FILE", app_json), \
                mock.patch.object(settings_mod, "SETTINGS_DIR", tmp):
            first = settings_mod.AppSettings()
            first.set(KEY, True)
            self.assertTrue(first.save())
            raw = json.loads(app_json.read_text("utf-8"))
            self.assertIs(raw.get(KEY), True)

            second = settings_mod.AppSettings()  # 新实例 = 重启后加载
            self.assertTrue(second.fast_mode_enabled())
            first.shutdown()
            second.set(KEY, False)
            self.assertTrue(second.save())
            third = settings_mod.AppSettings()
            self.assertFalse(third.fast_mode_enabled())
            second.shutdown()
            third.shutdown()
            self.assertTrue(app_json.exists())
        shutil.rmtree(tmp, ignore_errors=True)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(ISOLATED_HOME, ignore_errors=True)

