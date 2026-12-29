"""MediaPipe Face Landmarker 独立 Worker（Sidecar）。

运行在 MediaPipeWorker 自带 venv 内，与主程序进程隔离：
  主程序 → stdin(JSON+base64 JPEG) → 本进程 → stdout(JSON)

为什么需要独立进程：mediapipe 对 numpy/protobuf 的 ABI 要求与主程序
（OpenCV 4.14 / NumPy 2.5.5 / onnxruntime 1.32）不兼容，混装会破坏主程序。
本进程不导入项目内任何模块，可单独用任意兼容 Python 启动。

自检：python worker.py --model <face_landmarker.task> --selftest
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

import mediapipe as mp
from mediapipe.tasks import python as mp_python
from mediapipe.tasks.python import vision as mp_vision

VERSION = f"mp{mp.__version__}"


class Landmarker:
    def __init__(self, model_path: str, min_confidence: float = 0.5) -> None:
        base = mp_python.BaseOptions(model_asset_path=model_path)
        opts = mp_vision.FaceLandmarkerOptions(
            base_options=base,
            running_mode=mp_vision.RunningMode.VIDEO,
            num_faces=1,
            min_face_detection_confidence=min_confidence,
            min_face_presence_confidence=min_confidence,
            min_tracking_confidence=min_confidence,
            output_face_blendshapes=True,
            output_facial_transformation_matrixes=True)
        self._lm = mp_vision.FaceLandmarker.create_from_options(opts)
        self._last_ts = -1

    def detect(self, rgb: np.ndarray, ts_ms: int) -> dict:
        # VIDEO 模式要求时间戳严格递增
        ts = max(int(ts_ms), self._last_ts + 1)
        self._last_ts = ts
        image = mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb))
        t0 = time.perf_counter()
        result = self._lm.detect_for_video(image, ts)
        ms = (time.perf_counter() - t0) * 1000.0
        faces = []
        for idx, marks in enumerate(result.face_landmarks or []):
            item = {"landmarks": [[round(float(p.x), 6), round(float(p.y), 6),
                                  round(float(p.z), 6)] for p in marks]}
            if result.face_blendshapes and idx < len(result.face_blendshapes):
                item["blendshapes"] = {c.category_name: round(float(c.score), 5)
                                      for c in result.face_blendshapes[idx]}
            if (result.facial_transformation_matrixes
                    and idx < len(result.facial_transformation_matrixes)):
                item["matrix"] = [round(float(v), 6) for v in
                                  np.asarray(result.facial_transformation_matrixes[idx]).ravel()]
            faces.append(item)
        return {"ok": True, "faces": faces, "ms": round(ms, 2),
                "image_size": [int(rgb.shape[1]), int(rgb.shape[0])], "ts": ts}

    def close(self) -> None:
        try:
            self._lm.close()
        except Exception as exc:  # noqa: swallow - 关闭失败不影响进程退出
            print(f"[worker] landmarker close failed: {exc}", file=sys.stderr)

def _decode(b64: str) -> np.ndarray:
    raw = base64.b64decode(b64)
    img = Image.open(io.BytesIO(raw)).convert("RGB")
    return np.asarray(img)


def serve(model_path: str) -> int:
    lm = Landmarker(model_path)
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            out.write(json.dumps({"ok": False, "error": f"bad json: {exc}"}) + "\n")
            out.flush()
            continue
        cmd = req.get("cmd")
        try:
            if cmd == "ping":
                reply = {"ok": True, "version": VERSION}
            elif cmd == "health":
                reply = {"ok": True, "version": VERSION,
                         "model": model_path.split("\\")[-1].split("/")[-1]}
            elif cmd == "detect":
                rgb = _decode(req["img"])
                reply = lm.detect(rgb, int(req.get("ts", 0)))
            elif cmd == "quit":
                out.write(json.dumps({"ok": True}) + "\n")
                out.flush()
                break
            else:
                reply = {"ok": False, "error": f"unknown cmd {cmd}"}
        except Exception as exc:  # noqa: BLE001 - 任何异常都转为错误应答，避免主进程挂死
            reply = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        out.write(json.dumps(reply, ensure_ascii=False) + "\n")
        out.flush()
    lm.close()
    return 0


def _probe_image() -> np.ndarray:
    """探活输入：优先用随 Worker 分发的真实人脸（合成色块 MediaPipe 检不出）。"""
    bases = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bases.append(Path(meipass))
    if getattr(sys, "frozen", False):
        bases.append(Path(sys.executable).resolve().parent)
    bases.append(Path(__file__).resolve().parent)
    for base in bases:
        for name in ("probe_face.jpg", "probe_face.png"):
            p = base / name
            if p.is_file():
                return np.asarray(Image.open(p).convert("RGB"))
    canvas = np.zeros((480, 640, 3), dtype=np.uint8)
    canvas[80:400, 200:440] = (200, 170, 140)
    return canvas


def selftest(model_path: str) -> int:
    lm = Landmarker(model_path)
    reply = lm.detect(_probe_image(), 1000)
    faces = reply["faces"]
    print(json.dumps({"version": VERSION, "faces": len(faces),
                      "landmarks": len(faces[0]["landmarks"]) if faces else 0,
                      "blendshapes": len(faces[0].get("blendshapes") or {}) if faces else 0,
                      "ms": reply["ms"]}))
    lm.close()
    if not faces:
        return 2
    if len(faces[0]["landmarks"]) < 400:
        return 3
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=os.environ.get("MEDIAPIPE_WORKER_MODEL", ""))
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if not args.model:
        print("[worker] --model 缺失且未设置 MEDIAPIPE_WORKER_MODEL", file=sys.stderr)
        return 4
    return selftest(args.model) if args.selftest else serve(args.model)


if __name__ == "__main__":
    sys.exit(main())
