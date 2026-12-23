# -*- coding: utf-8 -*-
"""Phase E 可行性探针：本机 CPU-only 环境下 FLUX / Wan 本地推理可行性（硬件 / 内存 / 磁盘 / 模型体积）
与生成式能力现状。只读探测，不下载模型、不写真实 Settings。
运行：.venv\\Scripts\\python.exe -m tools._probe_phase_e（须先把本文件复制到 tools 或 reports/archive_phaseE）
此处直接以脚本方式运行：.venv\\Scripts\\python.exe reports\\archive_phaseE\\_probe_phase_e.py
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import urllib.request
from pathlib import Path

SANDBOX = tempfile.mkdtemp(prefix="hcsp_phase_e_probe_")
os.environ["HCSP_HOME"] = SANDBOX
os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.core import hardware, model_download, resources, settings  # noqa: E402
from app.ai import generative  # noqa: E402


def head_size(url: str) -> dict:
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "hcsp-phase-e/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            length = resp.headers.get("Content-Length") or resp.headers.get("content-length") or ""
            return {"status": int(resp.status), "bytes": int(length) if str(length).isdigit() else 0,
                    "gb": round(int(length) / 1073741824, 2) if str(length).isdigit() else 0.0}
    except Exception as exc:  # noqa: BLE001
        return {"status": 0, "error": f"{type(exc).__name__}: {exc}", "bytes": 0, "gb": 0.0}


def main() -> None:
    p = hardware.detect()
    free_mb = resources.available_mb()
    disk = shutil.disk_usage("D:/")
    out: dict = {
        "hardware_summary": getattr(p, "summary", ""),
        "ram_gb": getattr(p, "ram_gb", None),
        "cuda": getattr(p, "cuda", None),
        "vram_gb": getattr(p, "vram_gb", None),
        "tier": getattr(p, "tier", None),
        "cpu_cores": os.cpu_count(),
        "available_mb": free_mb,
        "disk_free_gb": round(disk.free / 1073741824, 2),
        "disk_total_gb": round(disk.total / 1073741824, 2),
        "models": [],
        "generative_status": generative.status(),
        "generative_describe": generative.describe(),
    }
    for item in model_download.catalog():
        entry = {"key": item.key, "label": item.label, "components": list(item.components),
                 "min": item.min_config_text, "total": item.total_config_text,
                 "installed": False, "files": []}
        try:
            entry["installed"] = bool(model_download.is_installed(item.key))
        except Exception as exc:  # noqa: BLE001
            entry["installed_error"] = str(exc)
        try:
            fit = hardware.fits_generation(item.min_ram_gb, item.min_vram_gb,
                                           disk_free_gb=out["disk_free_gb"],
                                           min_disk_gb=item.min_disk_gb, profile=p)
            entry["fits"] = {"ok": fit["ok"], "title": fit["title"], "warnings": fit["warnings"]}
        except Exception as exc:  # noqa: BLE001
            entry["fits"] = {"error": str(exc)}
        for rel, url in item.files:
            info = head_size(url)
            info["path"] = rel
            info["url"] = url
            entry["files"].append(info)
        entry["total_download_gb"] = round(sum(f.get("gb") or 0 for f in entry["files"]), 2)
        out["models"].append(entry)
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()