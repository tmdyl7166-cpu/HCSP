"""v5.0.1 / W4A 验证：版本号、设置键、clean_artifacts、离屏设置页、调度器生命周期。"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, fn) -> None:
    try:
        detail = fn() or ""
        RESULTS.append((name, True, str(detail)))
    except Exception as exc:  # noqa: BLE001
        RESULTS.append((name, False, f"{type(exc).__name__}: {exc}"))


def check_version() -> str:
    from app.core.paths import APP_VERSION
    assert APP_VERSION == "5.0.1", APP_VERSION
    for name in ("version_app.txt", "version_installer.txt", "version_uninstaller.txt"):
        text = (ROOT / "packaging" / name).read_text("utf-8")
        assert "(5, 0, 1, 0)" in text, name
        assert "'5.0.1.0'" in text, name
    return "APP_VERSION=5.0.1；3 个版本资源均为 5.0.1.0"


def check_settings() -> str:
    from app.core.settings import DEFAULTS, settings
    assert DEFAULTS["artifacts_clean"] is True
    assert DEFAULTS["artifacts_clean_days"] == 7
    assert DEFAULTS["artifacts_clean_on_exit"] is True
    settings.set("artifacts_clean", False)
    assert settings.get("artifacts_clean") is False
    settings.set("artifacts_clean", True)
    assert settings.get("artifacts_clean") is True
    settings.set("artifacts_clean_days", 14)
    assert settings.get("artifacts_clean_days") == 14
    settings.set("artifacts_clean_days", 7)
    return "默认 True / 7 / True，读写正常（已还原 7 天）"


def check_wiring() -> str:
    main_src = (ROOT / "app" / "main.py").read_text("utf-8")
    assert "QTimer.singleShot(8000, _stage_artifacts_clean)" in main_src
    assert "artifacts_clean_on_exit" in main_src
    job_src = (ROOT / "app" / "core" / "job_scheduler.py").read_text("utf-8")
    assert "clean_artifacts" in job_src
    ui_src = (ROOT / "app" / "ui" / "pages_extra.py").read_text("utf-8")
    assert "_clean_artifacts" in ui_src and "_save_artifacts_settings" in ui_src
    return "启动 8s / 退出 / 任务完成 / 设置页 四处调用点齐全"


def check_dry_run() -> str:
    from app.core import cache
    res = cache.clean_artifacts(days=7, dry_run=True)
    assert res["dry_run"] is True
    assert {"removed_files", "removed_mb", "days"} <= set(res)
    return (f"真实目录 dry_run：将清理 {res['removed_files']} 个 / "
            f"{res['removed_mb']} MB（未删除任何文件）")


def check_sandbox() -> str:
    from app.core import cache
    from app.core import paths as P
    tmp = Path(tempfile.mkdtemp(prefix="hcsp_v501_"))
    outs, sets = tmp / "Outputs", tmp / "Settings"
    outs.mkdir()
    sets.mkdir()
    art = outs / "artifacts_20260101_000000"
    (art / "segments").mkdir(parents=True)
    seg = art / "segments" / "seg_0001.mp4"
    seg.write_bytes(b"x" * 1024)
    sample = art / "sample_0001.jpg"
    sample.write_bytes(b"y" * 2048)
    result = outs / "result_abc.mp4"
    result.write_bytes(b"r" * 512)
    # 真实位置：assistant._state_path() 把 resume_<stamp>.json 写在任务输出目录。
    done = outs / "resume_done.json"
    done.write_text(json.dumps({"status": "done"}), "utf-8")
    pending = outs / "resume_pending.json"
    pending.write_text(json.dumps({"status": "running"}), "utf-8")
    # 历史遗留：旧版本可能把 resume 放在 Settings，仍应兼容清理。
    legacy_done = sets / "resume_legacy_done.json"
    legacy_done.write_text(json.dumps({"status": "done"}), "utf-8")
    old = time.time() - 30 * 86400
    for p in (seg, sample, result, done, pending, legacy_done, art):
        os.utime(p, (old, old))
    saved = (P.OUTPUTS_DIR, P.SETTINGS_DIR)
    P.OUTPUTS_DIR, P.SETTINGS_DIR = outs, sets
    try:
        dry = cache.clean_artifacts(days=7, dry_run=True)
        assert art.exists() and done.exists(), "dry_run 不应删除文件"
        assert dry["removed_files"] >= 4, dry
        real = cache.clean_artifacts(days=7)
        assert not art.exists(), "旧 artifacts 未被删除"
        assert result.exists(), "最终结果 result_* 被误删"
        assert not done.exists(), "Outputs 下 done 的 resume 未被删除"
        assert not legacy_done.exists(), "Settings 下历史遗留 resume 未被删除"
        assert pending.exists(), "可续跑 resume 被误删"
    finally:
        P.OUTPUTS_DIR, P.SETTINGS_DIR = saved
        shutil.rmtree(tmp, ignore_errors=True)
    return (f"dry_run 统计 {dry['removed_files']} 个；实删 {real['removed_files']} 个；"
            "result_* 与未完成 resume 保留")


def check_scheduler() -> str:
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv)
    from app.core.job_scheduler import JobScheduler
    tmp = Path(tempfile.mkdtemp(prefix="hcsp_sched_"))
    sched = JobScheduler(state_path=tmp / "jobs.json")
    sched.shutdown()
    shutil.rmtree(tmp, ignore_errors=True)
    assert app is not None
    return "JobScheduler 创建/关闭正常（_on_done 清理分支已注入）"


def check_ui() -> str:
    from PySide6.QtWidgets import QApplication
    from app.ui.main_window import MainWindow
    from app.ui.pages_extra import SettingsPage
    app = QApplication.instance() or QApplication(sys.argv)
    mw = MainWindow()
    page = SettingsPage(mw)
    for attr in ("chk_artifacts_clean", "chk_artifacts_clean_on_exit",
                 "_clean_artifacts", "_save_artifacts_settings"):
        assert hasattr(page, attr), attr
    page.refresh()
    state = (page.chk_artifacts_clean.isChecked(),
             page.chk_artifacts_clean_on_exit.isChecked())
    assert state == (True, True), state
    mw.close()
    assert app is not None
    return "SettingsPage 可实例化，refresh() 回填 (True, True)"


for label, fn in (
    ("3.2 设置默认值与读写", check_settings),
    ("3.3a 版本号一致性", check_version),
    ("3.3b 调用点齐全", check_wiring),
    ("3.3c clean_artifacts dry_run", check_dry_run),
    ("3.3d clean_artifacts 保留/删除语义", check_sandbox),
    ("3.6 JobScheduler 生命周期", check_scheduler),
    ("3.5 离屏设置页冒烟", check_ui),
):
    check(label, fn)

print("=" * 78)
for name, ok, detail in RESULTS:
    print(f"[{'PASS' if ok else 'FAIL'}] {name}：{detail}")
failed = [r for r in RESULTS if not r[1]]
print("=" * 78)
print(f"合计 {len(RESULTS)} 项，PASS {len(RESULTS) - len(failed)} 项，FAIL {len(failed)} 项")
sys.exit(1 if failed else 0)
