"""可选工具资产实测锁定工具（联网环境运行）。

做三件事：
1. 对每个下载地址做 HEAD / Range 0-0 探测，记录 HTTP 状态、Content-Length、ETag；
2. （可选 ``--download``）流式下载到 Cache 临时目录并计算 SHA256，只保留哈希不保留文件；
3. ``--lock`` 输出可直接回填 ``app/core/tools/tool_manifest.py`` 的 JSON 补丁到
   ``docs/operations/tool_asset_probe.json``，同时在控制台打印 diff 摘要。

不使用任何外部转述哈希：只认本次实测结果。

用法：
    .\\.venv\\Scripts\\python.exe -m tools.model_management.probe_tool_assets
    .\\.venv\\Scripts\\python.exe -m tools.model_management.probe_tool_assets --download --lock
    .\\.venv\\Scripts\\python.exe -m tools.model_management.probe_tool_assets --only modnet,nafnet
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

OUT_JSON = ROOT / "docs" / "operations" / "tool_asset_probe.json"
_UA = "HCSP-ToolProbe/1.0 (+https://github.com/hcsp)"


def _head(url: str, timeout: float = 20.0) -> dict:
    req = urllib.request.Request(url, method="HEAD",
                                 headers={"User-Agent": _UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return {"status": int(resp.status), "size": int(resp.headers.get("Content-Length") or 0),
                    "final_url": resp.geturl(), "etag": resp.headers.get("ETag") or "",
                    "error": ""}
    except Exception as exc:  # noqa: BLE001 - 探测失败要记录原因
        return {"status": 0, "size": 0, "final_url": url, "etag": "",
                "error": f"{type(exc).__name__}: {exc}"}


def _download_hash(url: str, limit_mb: int = 2048) -> tuple[str, int, str]:
    digest = hashlib.sha256()
    total = 0
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    with urllib.request.urlopen(req, timeout=60) as resp, tempfile.TemporaryFile() as tmp:
        while True:
            chunk = resp.read(4 * 1048576)
            if not chunk:
                break
            total += len(chunk)
            if total > limit_mb * 1048576:
                return "", total, f"超过 {limit_mb} MB 上限，已中止"
            digest.update(chunk)
            tmp.write(chunk)
    return digest.hexdigest(), total, ""


def main() -> int:
    ap = argparse.ArgumentParser(description="探测并锁定可选工具资产")
    ap.add_argument("--download", action="store_true", help="真实下载计算 SHA256（较慢）")
    ap.add_argument("--lock", action="store_true", help="写 JSON 补丁供回填")
    ap.add_argument("--only", default="", help="只探测指定工具，逗号分隔")
    ap.add_argument("--limit-mb", type=int, default=2048)
    args = ap.parse_args()

    from app.core.tools.tool_manifest import TOOL_SPECS

    targets = {t.strip() for t in args.only.split(",") if t.strip()}
    report: dict[str, list[dict]] = {}
    patch: dict[str, dict[str, dict]] = {}
    t0 = time.time()
    for spec in TOOL_SPECS:
        if spec.bundled or not spec.files or (targets and spec.tool_id not in targets):
            continue
        rows: list[dict] = []
        patch[spec.tool_id] = {}
        for item in spec.files:
            row = {"rel": item.rel, "url": item.url, **_head(item.url)}
            if args.download and row["status"] == 200:
                digest, total, err = _download_hash(item.url, args.limit_mb)
                row["sha256"] = digest
                row["download_bytes"] = total
                if err:
                    row["download_error"] = err
                if digest and total and (not row["size"] or row["size"] == total):
                    row["size"] = total
            rows.append(row)
            patch[spec.tool_id][Path(item.rel).name] = {
                "size": row.get("size") or 0,
                "sha256": row.get("sha256") or "",
            }
            state = "OK" if row["status"] == 200 else f"HTTP {row['status']}"
            size_mb = (row.get("size") or 0) / 1048576
            print(f"  {spec.tool_id:16s} {Path(item.rel).name:38s} {state:10s} "
                  f"{size_mb:8.1f} MB {row.get('error') or ''}", flush=True)
        report[spec.tool_id] = rows

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    payload = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
               "root": str(ROOT), "download": bool(args.download), "tools": report}
    OUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n探测结果已写入 {OUT_JSON}（{time.time() - t0:.1f}s）")

    if args.lock:
        patch_path = OUT_JSON.with_name("tool_asset_patch.json")
        patch_path.write_text(json.dumps(patch, ensure_ascii=False, indent=2),
                              encoding="utf-8")
        print("回填补丁：")
        print(json.dumps(patch, ensure_ascii=False, indent=2))
        print(f"\n补丁文件：{patch_path}")
        missing = [(tid, name, v) for tid, d in patch.items() for name, v in d.items()
                   if not (v["size"] and v["sha256"])]
        if missing:
            print(f"仍未锁定 {len(missing)} 个文件（URL 不可用或未加 --download）：")
            for tid, name, v in missing:
                print(f"  - {tid}/{name}: size={v['size']} sha256={'有' if v['sha256'] else '空'}")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
