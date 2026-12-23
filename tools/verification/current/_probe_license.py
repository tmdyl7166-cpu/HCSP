"""临时探针：复现安装器写永久授权的落盘路径。"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.core import licensing  # noqa: E402
from installer import app_installer  # noqa: E402

CODE = "ba5a-980C-2d3b-0d3a-A3CB"


def make_payload(base: Path) -> Path:
    payload = base / "payload"
    payload.mkdir(parents=True)
    (payload / app_installer.APP_EXE).write_bytes(b"MZ" + b"0" * 2048)
    (payload / app_installer.UNINSTALL_EXE).write_bytes(b"MZ" + b"0" * 512)
    models = payload / app_installer.MODELS_DIR_NAME
    models.mkdir()
    (models / "versions.json").write_text("{}", "utf-8")
    return payload


tmp = Path(tempfile.mkdtemp(prefix="hcsp_license_probe_"))
payload = make_payload(tmp)
target = tmp / "install"
saved = app_installer.payload_dir
app_installer.payload_dir = lambda: payload
try:
    # 先造一个"旧版本已激活"的场景，验证 install() 的删除 + worker 写入顺序
    target.mkdir(parents=True)
    ok, msg = licensing.activate_at(target, CODE)
    print("pre-activate:", ok, msg, (target / "Settings" / "license.dat").exists())
    # 真实安装器路径：install(..., gate=("permanent", code)) 内部写授权并自检
    res = app_installer.install(target, shortcuts=False, registry=False,
                                gate=("permanent", CODE))
    lic = target / "Settings" / "license.dat"
    ok, msg = licensing.license_status_at(target)
    print("install+gate:", res["layout"], "license_exists=", lic.exists(),
          "size=", lic.stat().st_size if lic.exists() else 0,
          "status_at=", ok, msg)
    assert lic.exists() and ok, "安装器 gate 路径未落盘永久授权"
    # 校验安装目录下的 license 是否真的属于本机且签名正确
    raw = licensing._unprotect(lic.read_text("ascii").strip()) if lic.exists() else ""
    print("payload:", raw[:120])
    # 当前运行根的 license_status 与安装目录无关，这里只做文件级检查
finally:
    app_installer.payload_dir = saved
    shutil.rmtree(tmp, ignore_errors=True)