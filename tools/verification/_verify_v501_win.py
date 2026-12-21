"""v5.0.1 / W4B：Windows 专属链路本机验证（DPAPI / 授权 / 虚拟摄像头 / 安装器）。"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from app.core.error_log import note_swallowed

RESULTS: list[tuple[str, bool, str]] = []


def _restore_vcam() -> None:
    """安装/卸载用例会清理 HKCU 虚拟摄像头注册；测试结束恢复本机状态。"""
    try:
        from app.core import vcam
        vcam.ensure_registered()
    except Exception as exc:
        note_swallowed('tools/verification/_verify_v501_win.py:22 _restore_vcam', exc)


def check(name: str, fn) -> None:
    try:
        RESULTS.append((name, True, str(fn() or "")))
    except Exception as exc:  # noqa: BLE001
        RESULTS.append((name, False, f"{type(exc).__name__}: {exc}"))


def check_dpapi() -> str:
    from app.core import secret_store
    raw = "sk-test-1234567890abcdef"
    enc = secret_store.protect(raw)
    assert enc and enc != raw, "未加密"
    assert secret_store.is_encrypted(enc), "未识别为密文"
    assert secret_store.unprotect(enc) == raw, "解密不一致"
    # 安全设计：非密文一律拒绝使用（safe_unprotect 返回空串，而不是原样返回）
    assert secret_store.safe_unprotect(raw) == "", "明文不应被当作可用密钥"
    masked = secret_store.masked(raw)
    assert masked.startswith("sk-") and raw not in masked, masked
    return f"protect/unprotect 往返一致；masked={masked}"


def check_licensing() -> str:
    from app.core import licensing
    tmp = Path(tempfile.mkdtemp(prefix="hcsp_lic_"))
    try:
        ok, msg = licensing.create_first_run_pass(tmp)
        assert ok, msg
        assert licensing.consume_first_run_pass(tmp) is True, "首次消费应成功"
        assert licensing.consume_first_run_pass(tmp) is False, "重复消费必须失败"
        licensing.delete_license_at(tmp)
        status_ok, status_msg = licensing.license_status()
        assert isinstance(status_ok, bool) and status_msg
        return f"一次性通行证单次有效；license_status={status_ok}（{status_msg[:24]}…）"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_vcam() -> str:
    from app.core import vcam
    registered, reg_msg = vcam.registered()
    ok, ensure_msg = vcam.ensure_registered()
    assert ok, ensure_msg
    registered_after, _ = vcam.registered()
    assert registered_after, "注册后 registered() 仍为 False"
    names = vcam.directshow_names()
    has_obs = any("OBS Virtual Camera" in n for n in names)
    assert has_obs, f"DirectShow 未列出虚拟摄像头：{names}"
    vcam.publish_default_format(1280, 720, 30)
    fmt = Path(os.environ.get("APPDATA", "")) / "obs-virtualcam.txt"
    assert fmt.is_file(), "未写出 obs-virtualcam.txt"
    text = fmt.read_text("utf-8", errors="ignore")
    assert "1280" in text and "720" in text, text
    return (f"register 前={registered} / 后={registered_after}；"
            f"DirectShow 设备 {len(names)} 个（含 OBS Virtual Camera）；格式文件已写入")


def check_installer() -> str:
    from installer import app_installer, uninstaller
    tmp = Path(tempfile.mkdtemp(prefix="hcsp_inst_"))
    payload = tmp / "payload"
    payload.mkdir()
    # 微型占位载荷：只验证复制/进度/install.json 与卸载删除逻辑，避免复制 1.2 GB 真模型
    (payload / app_installer.APP_EXE).write_bytes(b"MZ" + b"0" * 1024)
    (payload / app_installer.UNINSTALL_EXE).write_bytes(b"MZ" + b"0" * 512)
    (payload / app_installer.MODELS_DIR_NAME).mkdir()
    (payload / app_installer.MODELS_DIR_NAME / "versions.json").write_text("{}", "utf-8")
    target = tmp / "install"
    saved = app_installer.payload_dir
    app_installer.payload_dir = lambda: payload
    try:
        seen: list[int] = []
        res = app_installer.install(target, shortcuts=False, registry=False,
                                    progress=lambda p, m: seen.append(int(p)))
        assert res["ok"], res
        assert (target / app_installer.APP_EXE).is_file()
        assert (target / app_installer.UNINSTALL_EXE).is_file()
        assert (target / "Models" / "versions.json").is_file()
        info = json.loads((target / "install.json").read_text("utf-8"))
        assert info["models_bundled"] is True and info["version"], info
        assert seen and max(seen) >= 90, f"进度回调异常：{seen[-3:]}"
        out = uninstaller.uninstall(target, purge=True)
        assert out["ok"], out
        leftovers = [p.name for p in target.iterdir()] if target.exists() else []
        assert not leftovers, f"卸载残留：{leftovers}"
    finally:
        app_installer.payload_dir = saved
        shutil.rmtree(tmp, ignore_errors=True)
        _restore_vcam()
    return "install() 复制/进度/install.json 正常；uninstall(purge=True) 无残留"


for label, fn in (
    ("W4B-1 DPAPI 加解密", check_dpapi),
    ("W4B-2 授权一次性通行证", check_licensing),
    ("W4B-3 虚拟摄像头注册与 DirectShow", check_vcam),
    ("W4B-4 安装/卸载真文件操作", check_installer),
):
    check(label, fn)

print("=" * 78)
for name, ok, detail in RESULTS:
    print(f"[{'PASS' if ok else 'FAIL'}] {name}：{detail}")
failed = [r for r in RESULTS if not r[1]]
print("=" * 78)
print(f"合计 {len(RESULTS)} 项，PASS {len(RESULTS) - len(failed)} 项，FAIL {len(failed)} 项")
sys.exit(1 if failed else 0)
