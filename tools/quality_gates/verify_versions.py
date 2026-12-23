"""版本一致性门禁：APP_VERSION / Windows 版本资源 / 发布资料一致。

用法::

    python -m tools.verify_versions

只读检查，不修改任何文件；不一致时返回非 0 并打印具体差异。
CI 与本地交付前都应运行。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _version() -> str:
    text = (ROOT / "app" / "core" / "paths.py").read_text("utf-8-sig")
    m = re.search(
        r'APP_VERSION\s*=\s*"([0-9]+\.[0-9]+\.[0-9]+(?:\.[0-9]+)?)"', text)
    if not m:
        raise SystemExit("无法从 app/core/paths.py 解析 APP_VERSION")
    return m.group(1)


def check() -> list[str]:
    version = _version()
    parts = [int(part) for part in version.split(".")]
    if len(parts) not in (3, 4):
        return [f"APP_VERSION 格式无效：{version}（需要 x.y.z 或 x.y.z.w）"]
    parts += [0] * (4 - len(parts))
    tuple_text = f"({', '.join(str(part) for part in parts)})"
    file_version = ".".join(str(part) for part in parts)
    problems: list[str] = []
    for name in ("version_app.txt", "version_installer.txt", "version_uninstaller.txt"):
        path = ROOT / "packaging" / name
        try:
            text = path.read_text("utf-8-sig")
        except OSError as exc:
            problems.append(f"{name} 读取失败：{exc}")
            continue
        if tuple_text not in text:
            problems.append(f"{name} 缺少 {tuple_text}")
        if file_version not in text:
            problems.append(f"{name} 缺少 {file_version}")
    html_path = ROOT / "app" / "resources" / "功能说明书.html"
    try:
        html = html_path.read_text("utf-8-sig")
    except OSError as exc:
        problems.append(f"功能说明书读取失败：{exc}")
    else:
        # The feature manual tracks the public release line (three-part); the
        # fourth component is a source/build fix level recorded in release notes.
        release_line = ".".join(str(part) for part in parts[:3])
        if f"v{release_line}" not in html:
            problems.append(f"功能说明书缺少 v{release_line}")
    # v6.3.1：README / 发布说明的版本号也必须与 APP_VERSION 一致
    for name in ("README.md", "发布说明.md"):
        path = ROOT / name
        try:
            text = path.read_text("utf-8-sig")
        except OSError as exc:
            problems.append(f"{name} 读取失败：{exc}")
            continue
        if f"v{version}" not in text:
            problems.append(f"{name} 缺少 v{version}")
        if file_version not in text:
            problems.append(f"{name} 缺少文件版本号 {file_version}")
    return problems


def main() -> int:
    version = _version()
    problems = check()
    if problems:
        for item in problems:
            print(f"[版本不一致] {item}")
        print(f"当前 APP_VERSION = {version}")
        return 1
    file_version = version if version.count(".") == 3 else f"{version}.0"
    print(f"版本一致：APP_VERSION={version} → {file_version} / v{version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
