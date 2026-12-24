"""第三阶段授权生命周期/安装器一致性实测探针（临时目录，备份 app.json，结束还原）。"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
EVID = ROOT / "validation" / "evidence" / "stage3_authorization_2026-12-24"
EVID.mkdir(parents=True, exist_ok=True)

from app.core import licensing  # noqa
from app.core.settings import settings  # noqa
from app.core.paths import SETTINGS_FILE  # noqa

report: dict = {"cases": {}}
backup = SETTINGS_FILE.read_bytes() if SETTINGS_FILE.exists() else None

CODE = "ba5a-980C-2d3b-0d3a-A3CB"


def record(name, expect_reject, passed, msg=""):
    # passed: 断言是否成立；expect_reject: 期望该用例被拒绝
    report["cases"][name] = {"rejected_expected": bool(expect_reject),
                             "assertion_pass": bool(passed), "msg": str(msg)}


def expect(name, ok, msg=""):
    record(name, False, ok, msg)


def reject(name, ok, msg=""):
    record(name, True, not ok, msg)


try:
    target = Path(tempfile.mkdtemp(prefix="hcsp_life_"))
    settings.set("first_run_pass_consumed", False); settings.save()

    # 1) 安装器永久激活码写入后，同一目录重新读取通过（安装器自检链路）
    ok, msg = licensing.activate_at(target, CODE)
    expect("installer_activate_written", ok, msg)
    ok, msg = licensing.license_status_at(target)
    expect("installer_reread_ok", ok, msg)

    # 2) 运行时把 SETTINGS_DIR 指到安装目录/Settings，license_status() 读到同一份授权
    runtime_dir = target / "Settings"
    with patch.object(licensing, "SETTINGS_DIR", runtime_dir), \
         patch.object(licensing, "LICENSE_FILE", Path()):
        ok, msg = licensing.license_status()
    expect("runtime_reads_installed_license", ok, msg)

    # 3) 导入失败不破坏已有授权：已存在合法许可证时，校验一个坏文件不影响存量
    bad = runtime_dir / "broken.json"
    bad.write_text("{broken", encoding="utf-8")
    ok, msg = licensing.license_status_at(bad)
    reject("bad_import_rejected", ok, msg)
    with patch.object(licensing, "SETTINGS_DIR", runtime_dir), \
         patch.object(licensing, "LICENSE_FILE", Path()):
        ok, msg = licensing.license_status()
    expect("existing_license_intact_after_bad_import", ok, msg)

    # 4) 一次性通行证：写入后首次消费通过，重复消费拒绝，机器不符拒绝
    pass_target = Path(tempfile.mkdtemp(prefix="hcsp_pass_"))
    ok, msg = licensing.create_first_run_pass(pass_target)
    expect("first_run_pass_written", ok, msg)
    pass_dir = pass_target / "Settings"
    settings.set("first_run_pass_consumed", False); settings.save()
    with patch.object(licensing, "SETTINGS_DIR", pass_dir), \
         patch.object(licensing, "LICENSE_FILE", Path()):
        first = licensing.consume_first_run_pass()
        second = licensing.consume_first_run_pass()
    expect("first_run_pass_consumed_once", first and not second,
           f"first={first} second={second}")

    # 通行证机器不符：改 machine 字段
    pass_file = pass_dir / "first_run.pass"
    data = json.loads(pass_file.read_text(encoding="utf-8"))
    data["machine"] = "OTHER-PC"
    pass_file.write_text(json.dumps(data), encoding="utf-8")
    settings.set("first_run_pass_consumed", False); settings.save()
    with patch.object(licensing, "SETTINGS_DIR", pass_dir), \
         patch.object(licensing, "LICENSE_FILE", Path()):
        mismatch = licensing.consume_first_run_pass()
    reject("pass_machine_mismatch_rejected", mismatch, f"consumed={mismatch}")

    # 5) 卸载/重装清除：delete_license_at 删除许可证与通行证
    licensing.delete_license_at(target)
    ok, msg = licensing.license_status_at(target)
    reject("uninstall_clears_license", ok, msg)
    leftovers = [p.name for p in runtime_dir.iterdir() if p.name in
                ("license.json", "license.dat", "first_run.pass")]
    expect("uninstall_no_auth_leftover", not leftovers, f"leftover={leftovers}")

    shutil.rmtree(target, ignore_errors=True)
    shutil.rmtree(pass_target, ignore_errors=True)
finally:
    if backup is not None:
        SETTINGS_FILE.write_bytes(backup)
    elif SETTINGS_FILE.exists():
        SETTINGS_FILE.unlink()

(EVID / "license_lifecycle_probe.json").write_text(
    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(report, ensure_ascii=False, indent=2))
