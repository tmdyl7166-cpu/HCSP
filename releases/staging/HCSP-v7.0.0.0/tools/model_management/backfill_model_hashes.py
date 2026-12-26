"""回填 Models/versions.json 中缺失的随包模型 SHA256（D3 修复配套工具）。

用法：
    python -m tools.backfill_model_hashes           # 只计算并打印，不写入
    python -m tools.backfill_model_hashes --write   # 原子写回清单

只回填空 sha256 字段；已有哈希、体积不符、文件缺失一律不动并如实报告。
不修改模型文件本身，不触碰用户 Projects/Settings/Outputs。
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

VERSIONS = ROOT / "Models" / "versions.json"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    write = "--write" in sys.argv
    data = json.loads(VERSIONS.read_text("utf-8"))
    changed = 0
    for key, model in (data.get("models") or {}).items():
        for ver in model.get("versions") or []:
            rel = ver.get("path") or ""
            path = ROOT / "Models" / rel
            if ver.get("sha256"):
                print(f"SKIP {key} {rel}：已有哈希 {ver['sha256'][:12]}…")
                continue
            if not path.is_file():
                print(f"MISS {key} {rel}：文件不存在，不回填")
                continue
            size = int(ver.get("size") or 0)
            actual_size = path.stat().st_size
            if size and size != actual_size:
                print(f"BAD  {key} {rel}：体积不符（清单 {size} / 实际 {actual_size}），不回填")
                continue
            digest = sha256_file(path)
            print(f"FILL {key} {rel}：{digest}（{actual_size} B）")
            ver["sha256"] = digest
            changed += 1
    if write and changed:
        data["updated"] = datetime.now().isoformat(timespec="seconds")
        fd, tmp = tempfile.mkstemp(dir=str(VERSIONS.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.write("\n")
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, VERSIONS)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        print(f"已写回 {VERSIONS}（{changed} 项）")
    else:
        print(f"待回填 {changed} 项（未写入；加 --write 生效）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
