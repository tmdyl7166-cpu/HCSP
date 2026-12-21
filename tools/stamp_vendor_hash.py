"""回填 / 校验内置虚拟摄像头模块的 SHA256 清单（P1-5）。

程序启动时会把 ``vendor/obs-virtualcam/`` 复制到安装目录并注册到 HKCU；
注册前必须能证明 DLL 未被替换，因此发布包随带 ``sha256.txt``：

    python -m tools.stamp_vendor_hash          # 回填/更新清单
    python -m tools.stamp_vendor_hash --check  # 只校验（CI / 构建预检）

``--check`` 在文件缺失或哈希不一致时返回非 0。
"""
from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
from app.core.error_log import note_swallowed

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "vendor" / "obs-virtualcam"
DLL = VENDOR / "obs-virtualcam-module64.dll"
HASH_FILE = VENDOR / "sha256.txt"


def sha256_file(path: Path, chunk: int = 1048576) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            buf = f.read(chunk)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def declared_hash(path: Path = HASH_FILE, name: str = DLL.name) -> str:
    try:
        for line in path.read_text("utf-8").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[-1].lstrip("*") == name:
                return parts[0].lower()
    except Exception as exc:
        note_swallowed('tools/stamp_vendor_hash.py:41 declared_hash', exc)
    return ""


def main() -> int:
    parser = argparse.ArgumentParser(description="回填或校验虚拟摄像头 DLL 哈希")
    parser.add_argument("--check", action="store_true", help="只校验，不写文件")
    args = parser.parse_args()

    if not DLL.is_file():
        print(f"找不到模块：{DLL}")
        return 2
    actual = sha256_file(DLL)
    expected = declared_hash()
    print(f"  {DLL.name}  {DLL.stat().st_size / 1024:.1f} KB  {actual}")

    if args.check:
        if not expected:
            print("\n校验未通过：sha256.txt 未登记该文件")
            return 1
        if expected != actual:
            print(f"\n校验未通过：清单 {expected[:16]}…，实际 {actual[:16]}…")
            return 1
        print("\n校验通过：虚拟摄像头模块哈希与清单一致。")
        return 0

    if expected == actual:
        print("\n哈希已是最新，无需写入。")
        return 0
    HASH_FILE.write_text(
        "# 内置虚拟摄像头模块完整性清单（程序启动复制后校验，P1-5）\n"
        "# 格式：<sha256>  <文件名>    由 tools/stamp_vendor_hash.py 生成/校验\n"
        f"{actual}  {DLL.name}\n",
        encoding="utf-8")
    print(f"\n已更新 {HASH_FILE.relative_to(ROOT)}。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
