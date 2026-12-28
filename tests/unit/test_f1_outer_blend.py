"""F1（005）：冗余外层二次融合开关的离线可验证不变量。

- 默认值必须保持 7.0.0.1 旧行为（启用外层二次融合）；
- 开关可独立关闭，图片/视频两路共用同一 `_outer_blend_enabled()` 语义；
- 非布尔值按布尔语义收敛，不抛异常。

真实换脸出图、视频全帧与边缘/肤色目检需随包模型与素材，在真机/离线推理阶段
留证；本套件不构造推理结果，不伪造画质验收。
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.pop("HCSP_HOME", None)

from app.core.settings import DEFAULTS, settings  # noqa: E402
from app.ai import assistant  # noqa: E402

KEY = "redundant_outer_blend_enabled"


class F1OuterBlendFlagTest(unittest.TestCase):
    def setUp(self) -> None:
        self._saved = settings._data.pop(KEY, None)

    def tearDown(self) -> None:
        if self._saved is None:
            settings._data.pop(KEY, None)
        else:
            settings._data[KEY] = self._saved

    def test_default_flag_present_and_true(self) -> None:
        """默认必须为 True，保持旧行为，不静默改变现有融合结果。"""
        self.assertIn(KEY, DEFAULTS)
        self.assertIs(DEFAULTS[KEY], True)

    def test_helper_defaults_to_enabled(self) -> None:
        settings._data.pop(KEY, None)
        self.assertIs(assistant._outer_blend_enabled(), True)

    def test_helper_respects_disabled(self) -> None:
        settings._data[KEY] = False
        self.assertIs(assistant._outer_blend_enabled(), False)
        settings._data[KEY] = True
        self.assertIs(assistant._outer_blend_enabled(), True)

    def test_helper_coerces_non_bool(self) -> None:
        settings._data[KEY] = 0
        self.assertIs(assistant._outer_blend_enabled(), False)
        settings._data[KEY] = "off"
        self.assertIs(assistant._outer_blend_enabled(), True)


if __name__ == "__main__":
    unittest.main()
