"""生成 v6.2.1 多条件回归素材库（assets/testset/）。

用法：python -m tools.make_test_assets
素材来自 assets/demo/source_face.jpg，通过确定性变换生成：
正脸 / 侧脸 / 低光照 / 眼镜 / 遮挡 / 模糊 / 小脸。
生成后用人脸检测、启发式解析与遮挡评分复核触发条件。
"""
from __future__ import annotations

import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core import face_parsing, occlusion, quality_assessment  # noqa: E402
from app.engines import registry  # noqa: E402

SRC = ROOT / "assets" / "demo" / "source_face.jpg"
OUT = ROOT / "assets" / "testset"


def imread(path: Path) -> np.ndarray:
    return cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)


def imwrite(path: Path, image: np.ndarray, quality: int = 94) -> None:
    ok, buf = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if not ok:
        raise RuntimeError(f"编码失败：{path}")
    buf.tofile(str(path))


def main_face(image: np.ndarray) -> dict:
    det = registry.get("detect_faces").run(image=image)
    faces = det.get("faces") or []
    if not faces:
        raise RuntimeError("未检测到人脸，无法生成测试素材")
    return max(faces, key=lambda f: float(f["box"][2]) * float(f["box"][3]))


def make_low_light(image: np.ndarray) -> np.ndarray:
    gam = np.power(np.clip(image.astype(np.float32) / 255.0, 0.0, 1.0), 2.4)
    return np.clip(gam * 0.62 * 255.0, 0, 255).astype(np.uint8)


def make_blur(image: np.ndarray) -> np.ndarray:
    return cv2.GaussianBlur(image, (0, 0), 3.6)


def make_small(image: np.ndarray) -> np.ndarray:
    h, w = image.shape[:2]
    return cv2.resize(image, (max(64, w // 2), max(64, h // 2)),
                      interpolation=cv2.INTER_AREA)


def make_glasses(image: np.ndarray, face: dict) -> np.ndarray:
    out = image.copy()
    lm = np.asarray(face["landmark"], dtype=np.float32)
    eye_mid = (lm[0] + lm[1]) / 2.0
    eye_d = max(6.0, float(np.linalg.norm(lm[1] - lm[0])))
    x0 = int(max(0, min(lm[0][0], lm[1][0]) - eye_d * 0.42))
    x1 = int(min(out.shape[1], max(lm[0][0], lm[1][0]) + eye_d * 0.42))
    y0 = int(max(0, eye_mid[1] - eye_d * 0.26))
    y1 = int(min(out.shape[0], eye_mid[1] + eye_d * 0.22))
    cv2.rectangle(out, (x0, y0), (x1, y1), (22, 22, 24), -1)
    for eye in (lm[0], lm[1]):
        cv2.rectangle(out,
                      (int(eye[0] - eye_d * 0.26), int(eye_mid[1] - eye_d * 0.16)),
                      (int(eye[0] + eye_d * 0.26), int(eye_mid[1] + eye_d * 0.16)),
                      (40, 40, 44), -1)
    return out


def make_occlusion(image: np.ndarray, face: dict) -> np.ndarray:
    out = image.copy()
    lm = np.asarray(face["landmark"], dtype=np.float32)
    x, y, w, h = [float(v) for v in face["box"]]
    eye_d = max(6.0, float(np.linalg.norm(lm[1] - lm[0])))
    nose, mouth = lm[2], (lm[3] + lm[4]) / 2.0
    y0 = int(max(0, nose[1] - eye_d * 0.10))
    y1 = int(min(out.shape[0], y + h + eye_d * 0.05))
    x0 = int(max(0, x + w * 0.12))
    x1 = int(min(out.shape[1], x + w * 0.88))
    if y1 > y0 and x1 > x0:
        cv2.rectangle(out, (x0, y0), (x1, y1), (150, 70, 35), -1)
        cv2.ellipse(out, (int(mouth[0]), int((y0 + y1) / 2)),
                    (max(4, int((x1 - x0) * 0.42)), max(4, int((y1 - y0) * 0.48))),
                    0, 0, 360, (140, 64, 32), -1)
    return out


def make_side(image: np.ndarray, face: dict) -> np.ndarray:
    """以鼻尖为锚点压缩右侧脸，模拟偏转侧脸（鼻尖相对双眼中点偏移）。"""
    h, w = image.shape[:2]
    lm = np.asarray(face["landmark"], dtype=np.float32)
    anchor = float(lm[2][0])
    scale = 0.35
    xs = np.arange(w, dtype=np.float32)
    src_x = np.where(xs <= anchor, xs, anchor + (xs - anchor) / scale)
    map_x = np.tile(np.clip(src_x, 0, w - 1), (h, 1)).astype(np.float32)
    map_y = np.tile(np.arange(h, dtype=np.float32)[:, None], (1, w))
    return cv2.remap(image, map_x, map_y, cv2.INTER_LINEAR,
                     borderMode=cv2.BORDER_REPLICATE)


def main() -> int:
    if not SRC.exists():
        print(f"缺少演示素材：{SRC}")
        return 2
    OUT.mkdir(parents=True, exist_ok=True)
    base = imread(SRC)
    face = main_face(base)
    x, y, w, h = [int(v) for v in face["box"]]
    pad = int(max(w, h) * 0.12)
    x0, y0 = max(0, x - pad), max(0, y - pad)
    x1, y1 = min(base.shape[1], x + w + pad), min(base.shape[0], y + h + pad)
    frontal = base[y0:y1, x0:x1].copy()
    face_full = {"box": [float(x - x0), float(y - y0), float(w), float(h)],
                 "landmark": (np.asarray(face["landmark"], dtype=np.float32)
                              - np.float32([x0, y0])).tolist()}
    assets = {
        "frontal.jpg": frontal,
        "low_light.jpg": make_low_light(frontal),
        "blur.jpg": make_blur(frontal),
        "glasses.jpg": make_glasses(frontal, face_full),
        "occlusion.jpg": make_occlusion(frontal, face_full),
        "side_face.jpg": make_side(frontal, face_full),
        "small_face.jpg": make_small(frontal),
    }
    for name, image in assets.items():
        imwrite(OUT / name, image)
    g_face = main_face(assets["glasses.jpg"])
    gpar = face_parsing.analyze_face(assets["glasses.jpg"], g_face["box"],
                                     g_face["landmark"], use_model=False)
    op_face = main_face(assets["occlusion.jpg"])
    occ = occlusion.analyze_face(assets["occlusion.jpg"], list(op_face["box"]),
                                  op_face["landmark"])
    sharp_front = quality_assessment.laplacian_var(frontal)
    sharp_blur = quality_assessment.laplacian_var(assets["blur.jpg"])
    print(f"素材输出：{OUT}")
    print(f"  正脸清晰度 {sharp_front:.1f} / 模糊 {sharp_blur:.1f}")
    print(f"  眼镜素材 glasses_ratio={gpar.get('glasses_ratio')} "
          f"hair_ratio={gpar.get('hair_ratio')}")
    print(f"  遮挡素材 occlusion_score={occ.get('score')} "
          f"ratio={occ.get('ratio')} types={occ.get('types')}")
    ok = True
    if float(gpar.get("glasses_ratio") or 0.0) < 0.01:
        print("  [WARN] 眼镜素材未触发启发式眼镜阈值 >= 0.01")
        ok = False
    if float(occ.get("score") or 0.0) < 0.30:
        print("  [WARN] 遮挡素材未触发遮挡阈值 >= 0.30")
        ok = False
    if not sharp_blur < sharp_front * 0.7:
        print("  [WARN] 模糊素材清晰度未明显下降")
        ok = False
    (OUT / "README.md").write_text(
        "# v6.2.1 多条件回归素材库\n\n"
        "由 `python -m tools.make_test_assets` 从 `assets/demo/source_face.jpg` 确定性生成。\n\n"
        "| 文件 | 条件 | 生成方式 |\n"
        "| --- | --- | --- |\n"
        "| frontal.jpg | 正脸基准 | 演示素材人脸外扩裁剪 |\n"
        "| side_face.jpg | 侧脸 | 透视压缩一侧模拟偏转 |\n"
        "| low_light.jpg | 低光照 | 伽马 2.4 + 0.62 亮度 |\n"
        "| glasses.jpg | 眼镜 | 眼周深色镜框/镜片（鼻梁连续暗线） |\n"
        "| occlusion.jpg | 遮挡 | 深蓝灰布料覆盖下半脸 |\n"
        "| blur.jpg | 模糊 | 高斯模糊 sigma=3.6 |\n"
        "| small_face.jpg | 小脸 | 宽高减半 |\n\n"
        "`tools/selftest_v621.py` 会读取这些素材验证调度触发条件。\n",
        encoding="utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
