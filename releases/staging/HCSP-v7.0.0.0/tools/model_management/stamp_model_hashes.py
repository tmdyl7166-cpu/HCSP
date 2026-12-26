"""回填 / 校验 ``Models/versions.json`` 的 SHA256 与体积。

发布包不再在运行时下载模型，完整性只能靠“构建期写入哈希 + 运行时校验”
闭环。本脚本在构建前执行：
    python -m tools.stamp_model_hashes          # 回填缺失/过期的哈希
    python -m tools.stamp_model_hashes --check  # 只校验，不写文件（CI/预检）

``--check`` 发现文件缺失、哈希为空或不一致时返回非 0。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODELS = ROOT / "Models"
MANIFEST = MODELS / "versions.json"

# 不在 versions.json 的 4 个模型条目里，但仍必须随包的资源。
EXTRA_ASSETS = (
    "inswapper_emap.npy",
    "opencv_faces/deploy.prototxt",
    "opencv_faces/res10_300x300_ssd_iter_140000.caffemodel",
)


def sha256_file(path: Path, chunk: int = 4 * 1048576) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            buf = f.read(chunk)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def resolve(rel: str | Path) -> Path:
    """把清单里的相对/历史绝对路径安全地落到当前 ``Models/``。"""
    p = Path(str(rel or ""))
    if p.is_absolute():
        parts = list(p.parts)
        for anchor in ("Models", "models"):
            if anchor in parts:
                idx = len(parts) - 1 - parts[::-1].index(anchor)
                tail = [x for x in parts[idx + 1:] if x not in ("", ".")]
                if tail:
                    return MODELS.joinpath(*tail)
        return p
    raw = str(p).replace("\\", "/").lstrip("./")
    if raw.startswith("Models/"):
        raw = raw[len("Models/"):]
    return MODELS / raw


def iter_versions(data: dict):
    for key, block in sorted((data.get("models") or {}).items()):
        for index, ver in enumerate(block.get("versions") or []):
            yield key, index, ver


def main() -> int:
    parser = argparse.ArgumentParser(description="回填或校验模型哈希")
    parser.add_argument("--check", action="store_true", help="只校验，不写文件")
    parser.add_argument("--allow-missing", action="store_true",
                        help="允许文件缺失（仅打印警告，仍返回 0）")
    args = parser.parse_args()

    if not MANIFEST.is_file():
        print(f"找不到清单：{MANIFEST}")
        return 2
    data = json.loads(MANIFEST.read_text("utf-8"))
    problems: list[str] = []
    rows: list[tuple[str, str, str, int, str]] = []
    changed = False

    for key, _index, ver in iter_versions(data):
        rel = str(ver.get("path") or "")
        path = resolve(rel)
        if not path.is_file():
            problems.append(f"{key}: 文件缺失 {rel}")
            rows.append((key, rel, "缺失", 0, ""))
            continue
        digest = sha256_file(path)
        size = path.stat().st_size
        expected = str(ver.get("sha256") or "")
        expected_size = int(ver.get("size") or 0)
        if args.check:
            if not expected:
                problems.append(f"{key}: sha256 为空")
            elif expected.lower() != digest.lower():
                problems.append(f"{key}: sha256 不一致（清单 {expected[:12]}…，"
                                f"实际 {digest[:12]}…）")
            if expected_size and expected_size != size:
                problems.append(f"{key}: size 不一致（清单 {expected_size}，实际 {size}）")
        else:
            if expected.lower() != digest.lower() or expected_size != size:
                changed = True
            ver["sha256"] = digest
            ver["size"] = size
        rows.append((key, rel, digest, size, expected))

    for rel in EXTRA_ASSETS:
        path = MODELS / rel
        if not path.is_file():
            problems.append(f"随包资源缺失：Models/{rel}")
            rows.append(("asset", rel, "缺失", 0, ""))
            continue
        digest = sha256_file(path)
        rows.append(("asset", rel, digest, path.stat().st_size, ""))

    width = max((len(r[1]) for r in rows), default=8)
    for key, rel, digest, size, _expected in rows:
        shown = digest if digest in ("缺失",) else digest[:16] + "…"
        print(f"  {key:<10} {rel:<{width}}  {size / 1048576:9.1f} MB  {shown}")

    if args.check:
        if problems:
            print("\n校验未通过：")
            for item in problems:
                print("  - " + item)
            return 0 if args.allow_missing else 1
        print("\n校验通过：4 个模型哈希/体积与随包资源齐全。")
        return 0

    if problems and not args.allow_missing:
        print("\n无法回填：")
        for item in problems:
            print("  - " + item)
        return 1
    if changed:
        backup = MANIFEST.with_suffix(".json.bak")
        shutil.copy2(MANIFEST, backup)
        data["updated"] = datetime.now().isoformat(timespec="seconds")
        tmp = MANIFEST.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", "utf-8")
        tmp.replace(MANIFEST)
        print(f"\n已更新 {MANIFEST.name}（备份 {backup.name}）。")
    else:
        print("\n哈希与体积已是最新，无需写入。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
