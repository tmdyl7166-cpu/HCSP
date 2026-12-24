from pathlib import Path

p = Path(r"D:\A\HCSP\app\ui\activation_dialog.py")
lines = p.read_text(encoding="utf-8").splitlines(keepends=True)
new = '''    def _temporary(self) -> None:
        """Google 动态验证码（TOTP）临时进入本次会话。"""
        code = self.totp_edit.text().strip()
        if licensing.verify_totp(code):
            licensing.mark_session_verified()
            self.mode = "temporary"
            self._set_status("✓ 动态验证码校验通过，进入主界面。", "ok")
            self.accept()
            return
        self._fail("动态验证码错误或已过期")

    def _import_license(self) -> None:
        """校验并导入所选许可证文件；校验通过后落盘到正式许可证路径。"""
        license_file = self.license_path_edit.text().strip()
        if not license_file:
            self._set_status("请先选择 license.json 文件。", "err")
            return
        import os
        if not os.path.exists(license_file):
            self._fail("选择的文件不存在。")
            return
        ok, msg = licensing.license_status_at(license_file)
        if not ok:
            self._fail(msg)
            return
        try:
            from ..core.paths import LICENSE_FILE
            LICENSE_FILE.parent.mkdir(parents=True, exist_ok=True)
            LICENSE_FILE.write_bytes(Path(license_file).read_bytes())
        except OSError as exc:
            self._fail(f"许可证写入失败：{exc}")
            return
        licensing.clear_failures()
        self.mode = "permanent"
        self._set_status("✓ 许可证验证成功，进入主界面。", "ok")
        self.accept()
'''
out = lines[:252] + [new] + lines[327:]
p.write_text("".join(out), encoding="utf-8")
print("spliced")
