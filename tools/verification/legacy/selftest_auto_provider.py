"""自动 provider 解析与模型中心保存自测。

旧版固定 local 且没有云端密钥时，导入设置会执行一次真实迁移；
除此之外，测试中的“保存”只改内存，不写真实配置文件。
"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import sys
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from app.ai import ollama_client  # noqa: E402
from app.core import hardware  # noqa: E402
from app.core.settings import DEFAULTS, migrate_legacy_provider, settings  # noqa: E402
from app.ui.model_center import ModelCenterDialog  # noqa: E402

_results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    _results.append((name, bool(ok), str(detail)))
    print(("PASS " if ok else "FAIL ") + name + (f"  · {detail}" if detail else ""))


def main() -> int:
    print("自动 provider 与模型中心保存自测")
    print("-" * 56)
    check("新安装默认使用自动模式", DEFAULTS.get("ai_provider") == "auto",
          DEFAULTS.get("ai_provider"))
    legacy = {"ai_provider": "local", "ai_api_key": ""}
    check("旧版无密钥的 local 会迁移为自动", migrate_legacy_provider(legacy)
          and legacy["ai_provider"] == "auto", legacy["ai_provider"])
    kept = {"ai_provider": "local", "ai_api_key": "", "ai_provider_explicit": True}
    check("用户手动选过的 local 不会被迁移", not migrate_legacy_provider(kept)
          and kept["ai_provider"] == "local", kept["ai_provider"])
    with_key = {"ai_provider": "local", "ai_api_key": "encrypted"}
    check("有云端密钥的 local 不被悄悄切走", not migrate_legacy_provider(with_key)
          and with_key["ai_provider"] == "local", with_key["ai_provider"])

    old_data = dict(settings._data)
    old_set = settings.set
    old_detect = hardware.detect
    old_key = ollama_client.api_key
    warning_count = [0]

    def fake_set(key: str, value: object) -> None:
        settings._data[key] = value

    settings.set = fake_set
    QMessageBox.warning = staticmethod(lambda *a, **k: warning_count.__setitem__(0, warning_count[0] + 1))
    QMessageBox.information = staticmethod(lambda *a, **k: None)
    try:
        settings._data["ai_provider"] = "auto"
        settings._data["ai_api_key"] = ""
        ollama_client.api_key = lambda: ""
        check("自动 + 轻量配置 + 无密钥 → 本机", ollama_client.provider() == "local",
              ollama_client.provider())

        ollama_client.api_key = lambda: "test-key"
        check("自动 + 轻量配置 + 有密钥 → 云端", ollama_client.provider() == "cloud",
              ollama_client.provider())

        hardware.detect = lambda: hardware.HardwareProfile(
            ram_gb=32, cpu_cores=12, cpu_name="test", gpu_name="test",
            vram_gb=8, cuda=True, os_name="test", tier="high")
        check("自动 + 高配 + 有密钥 → 仍本机", ollama_client.provider() == "local",
              ollama_client.provider())

        hardware.detect = lambda: hardware.HardwareProfile(
            ram_gb=10, cpu_cores=6, cpu_name="test", gpu_name="test",
            vram_gb=0, cuda=False, os_name="test", tier="low")
        ollama_client.api_key = lambda: ""

        app = QApplication.instance() or QApplication([])
        calls: list[str] = []
        mw = SimpleNamespace(
            status_message=lambda text: calls.append(str(text)),
            page_ai=SimpleNamespace(refresh=lambda: None),
            navigate=lambda *a, **k: None,
        )
        dlg = ModelCenterDialog(mw)
        idx = dlg.cmb_provider.findData("auto")
        dlg.cmb_provider.setCurrentIndex(idx)
        app.processEvents()
        dlg._save()
        app.processEvents()
        check("模型中心可把自动模式保存下来",
              settings._data.get("ai_provider") == "auto",
              settings._data.get("ai_provider"))
        check("未配密钥时自动模式仍可用本机",
              ollama_client.provider() == "local", ollama_client.provider())
        check("保存时提示先配置云端密钥", warning_count[0] >= 1, warning_count[0])
        check("保存后状态栏说明已保存", any("模型配置已保存" in x for x in calls),
              calls[-1] if calls else "")
        dlg.close()
    finally:
        settings.set = old_set
        settings._data.clear()
        settings._data.update(old_data)
        hardware.detect = old_detect
        ollama_client.api_key = old_key

    passed = sum(1 for _, ok, _ in _results if ok)
    print("-" * 56)
    print(f"结果：{passed}/{len(_results)} 通过")
    return 0 if passed == len(_results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
