"""修复族模型 CPU 可行性实测：GFPGAN 1.4（随包） vs CodeFormer（探针下载到 Cache，不入 Models）。"""
from __future__ import annotations

import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

import cv2  # noqa: E402
import numpy as np  # noqa: E402
import onnxruntime as ort  # noqa: E402

from app.ai.assistant import _peak_mb  # noqa: E402


def prep_face() -> np.ndarray:
    img = cv2.imread(os.path.join(ROOT, "assets", "demo", "target_group.jpg"))
    h, w = img.shape[:2]
    s = min(h, w)
    crop = img[(h - s) // 2:(h - s) // 2 + s, (w - s) // 2:(w - s) // 2 + s]
    face = cv2.resize(crop, (512, 512))[:, :, ::-1].astype(np.float32) / 255.0
    face = (face - 0.5) / 0.5
    return face.transpose(2, 0, 1)[None].astype(np.float32)


def bench(name: str, path: str) -> dict:
    t0 = time.time()
    so = ort.SessionOptions()
    sess = ort.InferenceSession(path, so, providers=["CPUExecutionProvider"])
    load = time.time() - t0
    inputs = [(i.name, i.shape, str(i.type)) for i in sess.get_inputs()]
    face = prep_face()
    feed = {}
    for i in sess.get_inputs():
        if i.name == "weight":
            feed[i.name] = np.array([0.7], dtype=np.float64).reshape([d if isinstance(d, int) and d > 0 else 1 for d in i.shape])
        else:
            feed[i.name] = face
    times = []
    out = None
    for _ in range(2):
        t = time.time()
        out = sess.run(None, feed)
        times.append(round(time.time() - t, 3))
    res = {"name": name, "inputs": inputs, "load_s": round(load, 2),
           "infer_s_run1_run2": times, "peak_working_set_mb": _peak_mb(),
           "out_shapes": [list(o.shape) for o in out]}
    print(json.dumps(res, ensure_ascii=False))
    return res


def main() -> int:
    out = {}
    out["gfpgan_1.4"] = bench("gfpgan_1.4", os.path.join(ROOT, "Models", "gfpgan_1.4.onnx"))
    cf = os.path.join(ROOT, "Cache", "phaseC_probe", "codeformer.onnx")
    if os.path.exists(cf):
        out["codeformer"] = bench("codeformer(probe copy)", cf)
    os.makedirs(os.path.join(ROOT, "reports", "archive_phaseC"), exist_ok=True)
    with open(os.path.join(ROOT, "reports", "archive_phaseC", "bench_restore.json"), "w",
              encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())