"""把探针验证过的 CodeFormer 权重登记为 gfpgan 模型族的可选版本（不改变 current=v1 GFPGAN）。"""
from __future__ import annotations

import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from app.core import models  # noqa: E402

SRC = os.path.join(ROOT, "Cache", "phaseC_probe", "codeformer.onnx")
DST = os.path.join(ROOT, "Models", "codeformer.onnx")
MANIFEST = os.path.join(ROOT, "Models", "versions.json")
URL = "https://github.com/facefusion/facefusion-assets/releases/download/models-3.0.0/codeformer.onnx"


def main() -> int:
    if not os.path.exists(DST):
        shutil.copyfile(SRC, DST)
    size = os.path.getsize(DST)
    sha = models.sha256_file(DST)
    print("codeformer.onnx size=", size, "sha256=", sha)
    with open(MANIFEST, "r", encoding="utf-8") as f:
        data = json.load(f)
    versions = data["models"]["gfpgan"]["versions"]
    existing = next((v for v in versions if str(v.get("family") or "") == "codeformer"), None)
    if existing is None:
        versions.append({
            "version": "v_codeformer",
            "path": "codeformer.onnx",
            "sha256": sha,
            "size": size,
            "url": URL,
            "opset": 0,
            "compatible_engines": [],
            "family": "codeformer",
            "notes": "CodeFormer 人脸修复（结构/纹理更强，CPU 推理约 2.6~2.9s/脸，峰值内存约 1.9GB）；保真度由 restore_fidelity 控制",
        })
    else:
        existing["sha256"] = sha
        existing["size"] = size
    tmp = MANIFEST + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, MANIFEST)
    print("registered:", json.dumps(versions[-1], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())