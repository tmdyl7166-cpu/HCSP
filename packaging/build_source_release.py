"""源码级 Windows 发布包构建（基础运行包，不含虚拟环境与模型权重）。

与 ``build_release.py``（PyInstaller EXE/onedir）互补：
- 本脚本在缺少 PyInstaller、磁盘不足以容纳完整模型离线包时，交付可由
  ``setup.bat`` 重建环境、按模型安装/校验机制补装模型的源码包；
- 排除：.venv、模型权重与本地 AI 运行时、Cache/Logs/Outputs/Projects/Backups/
  releases/DELIVERY/.tmp/reports/Settings（个人激活记录与 API 密钥）、各类缓存与临时备份；
- 保留：应用源码、资源、文档、测试、工具、打包脚本、安装/启动脚本、模型清单 versions.json。

用法：
    python packaging/build_source_release.py
产物：
    releases/HCSP-Source-<version>.zip
    release_work/staging/<name>/MANIFEST.sha256.csv
"""
from __future__ import annotations

import hashlib
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RELEASES = ROOT / "releases"
# 暂存目录放在独立构建工作区（release_work/，已被 .gitignore 忽略），
# 不落在会被提交的源码树里；构建结束后只把成品 ZIP 写入 releases/。
STAGING_ROOT = ROOT / "release_work" / "staging"

INCLUDE_DIRS = (
    "app", "assets", "docs", "installer", "packaging", "tests", "tools",
    "vendor", "validation", "Models",
)
INCLUDE_ROOT_FILES = (
    "requirements.txt", "README.md", "START_HERE_CN.md", "EULA.md", "LICENSE",
    "AGENTS.md", "CLAUDE.md", "GEMINI.md", "run.bat", "run_console.bat",
    "run_tests.bat", "setup.bat", ".gitignore", ".gitattributes",
)
EXCLUDE_DIR_NAMES = {
    "__pycache__", ".venv", "venv", "Cache", "Logs", "Outputs", "Projects",
    "Backups", "Backup", "releases", "release_work", "DELIVERY", ".tmp",
    "reports", "Settings", "build", "build_onedir", "build_payload", "dist",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", "htmlcov", ".git",
    # 开发 AI / 编辑器工作区文件不随源码分发包发给最终用户
    ".cursor", ".kilo", ".vscode", ".agents", "skills",
}
EXCLUDE_SUFFIX = {
    ".pyc", ".pyo", ".pyd", ".bak", ".old", ".new", ".log", ".err", ".out",
    ".zip", ".egg-info",
}
# Models 下仅保留清单与占位文件，权重/运行时整体排除。
KEEP_MODELS = {"Models/versions.json", "Models/.gitkeep"}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _rel(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def collect(version: str) -> tuple[Path, list[tuple[Path, str]]]:
    stage = STAGING_ROOT / f"HCSP-v{version}"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True, exist_ok=True)
    copied: list[tuple[Path, str]] = []

    for d in INCLUDE_DIRS:
        src = ROOT / d
        if not src.exists():
            continue
        for path in src.rglob("*"):
            if path.is_dir():
                continue
            rel = _rel(ROOT, path)
            parts = set(path.parts)
            if parts & EXCLUDE_DIR_NAMES:
                continue
            if path.suffix in EXCLUDE_SUFFIX:
                continue
            if rel.startswith("Models/") and rel not in KEEP_MODELS:
                continue
            dst = stage / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, dst)
            copied.append((dst, rel))

    for name in INCLUDE_ROOT_FILES:
        src = ROOT / name
        if src.exists():
            shutil.copy2(src, stage / name)
            copied.append((stage / name, name))

    return stage, copied


def main() -> int:
    import re
    paths_py = (ROOT / "app" / "core" / "paths.py").read_text("utf-8")
    m = re.search(r'APP_VERSION\s*=\s*"([0-9]+\.[0-9]+\.[0-9]+(?:\.[0-9]+)?)"', paths_py)
    if not m:
        print("ERROR: 无法解析 APP_VERSION", file=sys.stderr)
        return 2
    version = m.group(1)

    stage, copied = collect(version)
    manifest = stage / "MANIFEST.sha256.csv"
    total_bytes = 0
    with manifest.open("w", encoding="utf-8", newline="") as f:
        f.write("rel,size,sha256\n")
        for dst, rel in copied:
            size = dst.stat().st_size
            total_bytes += size
            f.write(f"{rel},{size},{_sha256(dst)}\n")

    zip_path = RELEASES / f"HCSP-Source-v{version}.zip"
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for dst, rel in copied:
            z.write(dst, f"HCSP-v{version}/{rel}")
        z.write(manifest, f"HCSP-v{version}/MANIFEST.sha256.csv")

    zip_bytes = zip_path.stat().st_size
    print(f"源码包: {zip_path}")
    print(f"文件数: {len(copied) + 1}（含清单）")
    print(f"源码合计: {total_bytes / 1024 / 1024:.2f} MB")
    print(f"ZIP 大小: {zip_bytes / 1024 / 1024:.2f} MB")
    print(f"ZIP SHA256: {_sha256(zip_path)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
