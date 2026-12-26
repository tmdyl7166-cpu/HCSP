"""问题 6 质量评估专项自检：遮挡、表情突变、全帧 1080p 明细。

遮挡用下半脸涂色模拟口罩（受控样本，不是真实口罩照片）；
表情用嘴部区域横向拉伸模拟夸张口型（受控样本，不宣称真实表情分类）。
"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import sys
import time

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.core import occlusion, quality_expression  # noqa: E402
from app.engines import registry  # noqa: E402

GROUP = os.path.join(ROOT, "assets", "demo", "target_group.jpg")
OUT = os.path.join(ROOT, "Cache", "quality_test")


def imread(path: str) -> np.ndarray:
    return cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)


def imwrite(path: str, img: np.ndarray) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 95])[1].tofile(path)


def biggest_face(img: np.ndarray):
    faces = registry.get("detect_faces").run(image=img)["faces"]
    return max(faces, key=lambda f: f["box"][2] * f["box"][3])


def make_mask(img: np.ndarray) -> np.ndarray:
    f = biggest_face(img)
    lm = np.array(f["landmark"], dtype=np.float32)
    out = img.copy()
    cv2.fillPoly(out, [occlusion.lower_face_polygon(lm)], (190, 140, 90))
    return out


def make_wide_mouth(img: np.ndarray) -> np.ndarray:
    f = biggest_face(img)
    box = f["box"]
    lm = np.array(f["landmark"], dtype=np.float32)
    x0 = int(lm[3][0] - 0.28 * box[2])
    x1 = int(lm[4][0] + 0.28 * box[2])
    y0 = int(lm[3][1] - 0.08 * box[3])
    y1 = int(box[1] + box[3])
    patch = cv2.resize(img[y0:y1, x0:x1], None, fx=1.8, fy=1.05)
    out = img.copy()
    cx = (x0 + x1) // 2
    left = max(0, cx - patch.shape[1] // 2)
    right = min(out.shape[1], left + patch.shape[1])
    out[y0:y0 + patch.shape[0], left:right] = patch[:, :right - left]
    return out


class Check:
    def __init__(self):
        self.pass_n = self.fail_n = 0

    def run(self, name: str, fn):
        try:
            detail = fn()
            self.pass_n += 1
            print(f"PASS  {name}" + (f"  -> {detail}" if detail is not None else ""))
        except Exception as exc:
            self.fail_n += 1
            print(f"FAIL  {name}  -> {exc}")

    def ok(self):
        print(f"\n{self.pass_n}/{self.pass_n + self.fail_n} 项通过")
        return self.fail_n == 0


def main() -> int:
    os.makedirs(OUT, exist_ok=True)
    if not os.path.exists(GROUP):
        print("缺少素材：" + GROUP)
        return 2
    base = imread(GROUP)
    mask = make_mask(base)
    wide = make_wide_mouth(base)
    imwrite(os.path.join(OUT, "synthetic_mask.jpg"), mask)
    imwrite(os.path.join(OUT, "synthetic_wide_mouth.jpg"), wide)
    c = Check()

    def eval_image(img):
        return registry.get("evaluate_quality").run(
            image=img, source_path=GROUP, threshold=0.45)

    c.run("正常帧不误报遮挡", lambda: (
        eval_image(base)["occlusion_ratio"] == 0.0
        or (_ for _ in ()).throw(AssertionError("正常帧遮挡率非 0"))))

    def mask_quality():
        q = eval_image(mask)
        assert q["occlusion_ratio"] >= 0.30, q.get("occlusion_ratio")
        assert any("下半脸" in t for t in q["occlusion_types"]), q.get("occlusion_types")
        assert q["occlusion_boxes"], "缺遮挡框"
        assert q["verdict"] == "retry" and q["defect"] == "occlusion", q.get("reason")
        return f"ratio={q['occlusion_ratio']} types={q['occlusion_types']}"
    c.run("口罩帧单帧质评命中遮挡", mask_quality)

    def mask_sequence():
        q = registry.evaluate_sequence([base, mask, base], GROUP, None, 0.45)
        assert q["occlusion_frames"] == [1], q.get("occlusion_frames")
        assert q["occlusion_ratio"] >= 0.30, q.get("occlusion_ratio")
        assert q["verdict"] == "retry" and q["defect"] == "occlusion", q.get("defect")
        return f"ratio={q['occlusion_ratio']} frames={q['occlusion_frames']}"
    c.run("三帧序列标出遮挡帧", mask_sequence)

    def expression():
        m0 = quality_expression.metrics(base, biggest_face(base)["box"],
                                        np.array(biggest_face(base)["landmark"], np.float32))
        f2 = biggest_face(wide)
        m1 = quality_expression.metrics(wide, f2["box"], np.array(f2["landmark"], np.float32))
        cmp = quality_expression.compare(m0, m1)
        assert cmp["change"] >= 0.45, cmp
        q = registry.evaluate_sequence([base, wide, base], GROUP, None, 0.45)
        assert q["expression_worst_change"] >= 0.45, q.get("expression_worst_change")
        assert 1 in q["expression_jump_frames"] and 2 in q["expression_jump_frames"], q.get("expression_jump_frames")
        assert q["occlusion_ratio"] == 0.0, "表情形变被误判成遮挡"
        return f"change={q['expression_worst_change']} jumps={q['expression_jump_frames']}"
    c.run("夸张口型触发表情突变且不误报遮挡", expression)

    def full_1080():
        big = cv2.resize(base, (1920, 1080), interpolation=cv2.INTER_CUBIC)
        frames = [big.copy() for _ in range(100)]
        t = time.time()
        q = registry.evaluate_sequence(frames, GROUP, None, 0.45)
        dt = time.time() - t
        assert q["frames_checked"] == 100, q.get("frames_checked")
        assert len(q["per_frame"]) == 100, len(q.get("per_frame"))
        assert all("occlusion_ratio" in p and "expression_change" in p for p in q["per_frame"])
        return f"{dt:.1f}s，100 帧逐帧明细"
    c.run("1080p 100 帧全帧质评完成", full_1080)

    ok = c.ok()
    print("质量评估专项自检" + ("通过" if ok else "存在失败项"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
