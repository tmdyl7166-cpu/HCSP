"""M13 素材分析自检：逐帧遮挡、全局/主体运动模糊、事件触发抽样。

只使用项目自带的五人合影合成测试视频，不引入外部素材；打印每一项的真实数值。
"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cv2
import numpy as np

from app.ai import assistant
from app.ai.planner import MaterialFacts, Plan, PlanStep
from app.core import motion_blur, occlusion
from app.engines import registry

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GROUP = os.path.join(ROOT, "assets", "demo", "target_group.jpg")
CACHE = os.path.join(ROOT, "Cache", "analysis_test")
PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("PASS " if ok else "FAIL ") + name + (f" | {detail}" if detail else ""))


def _read(path: str) -> np.ndarray:
    return cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)


def _faces(img: np.ndarray) -> list[dict]:
    return registry.get("detect_faces").run(image=img).get("faces") or []


def _write(path: str, frames: list[np.ndarray], size: tuple[int, int]) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    w = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), 25, size)
    for f in frames:
        w.write(f)
    w.release()
    if not os.path.exists(path) or os.path.getsize(path) < 1000:
        raise RuntimeError(f"测试视频没写出来：{path}")
    return path


def _poly(img: np.ndarray, pts: np.ndarray, color: tuple[int, int, int]) -> None:
    cv2.fillPoly(img, [np.round(pts).astype(np.int32)], color)


def _scaled(pts: np.ndarray, scale: float) -> np.ndarray:
    return pts.astype(np.float32) * scale


def part_occlusion(img: np.ndarray, faces: list[dict]) -> None:
    if not faces:
        raise RuntimeError("测试素材没人脸")
    f = max(faces, key=lambda x: x["box"][2] * x["box"][3])
    lm = np.array(f["landmark"], dtype=np.float32)
    box = f["box"]

    base = occlusion.analyze_face(img, box, lm)
    check("正常脸不误报遮挡", base["score"] == 0 and not base["types"],
          f"score={base['score']} types={base['types']}")

    lower = img.copy()
    _poly(lower, occlusion.lower_face_polygon(lm), (190, 140, 90))
    r = occlusion.analyze_face(lower, box, lm)
    check("下半脸口罩判为下半脸遮挡",
          r["score"] >= 0.45 and any("下半脸遮挡" in t for t in r["types"]),
          f"score={r['score']} types={r['types']}")

    hand = img.copy()
    _poly(hand, occlusion.cheek_polygon(lm, +1), (190, 140, 90))
    r = occlusion.analyze_face(hand, box, lm)
    check("单侧手挡判为单侧遮挡", r["score"] >= 0.45 and any("单侧" in t for t in r["types"]),
          f"score={r['score']} types={r['types']}")

    r = occlusion.analyze_face(img, box, np.zeros((3, 2), np.float32))
    check("关键点格式不对时跳过", r["score"] == 0 and r["parts"] == {},
          f"score={r['score']} parts={r['parts']}")


def part_motion(img: np.ndarray, faces: list[dict]) -> None:
    f = max(faces, key=lambda x: x["box"][2] * x["box"][3])
    box = f["box"]
    n = motion_blur.classify(img, img, box)
    check("清晰合影判为无运动模糊", n["type"] == "none",
          f"type={n['type']} global={n['global_sharp']} face={n['face_sharp']}")

    g = cv2.GaussianBlur(img, (0, 0), 7)
    g = np.roll(g, 6, axis=1)
    gb = motion_blur.classify(g, img, box)
    check("全图糊+平移判为全局模糊", gb["type"] == "global" and gb["flow"] >= 0.5,
          f"type={gb['type']} flow={gb['flow']}")

    s = img.copy()
    x, y, w, h = [int(round(v)) for v in box]
    s[y:y + h, x:x + w] = cv2.GaussianBlur(s[y:y + h, x:x + w], (0, 0), 7)
    sb = motion_blur.classify(s, img, box)
    check("仅脸区糊判为主体运动模糊", sb["type"] == "subject" and sb["flow"] <= 0.3,
          f"type={sb['type']} flow={sb['flow']}")


def make_mask_video(img: np.ndarray) -> str:
    faces = _faces(img)
    f = max(faces, key=lambda x: x["box"][2] * x["box"][3])
    lm = np.array(f["landmark"], dtype=np.float32)
    lower = occlusion.lower_face_polygon(lm)
    size = (640, 360)
    small = cv2.resize(img, size)
    scale = size[0] / img.shape[1]
    frames = []
    for i in range(60):
        fr = small.copy()
        if 24 <= i <= 32:
            _poly(fr, _scaled(lower, scale), (190, 140, 90))
        frames.append(fr)
    return _write(os.path.join(CACHE, "mask_event.mp4"), frames, size)


def make_motion_video(img: np.ndarray) -> str:
    size = (960, 540)
    small = cv2.resize(img, size)
    faces = _faces(small)
    boxes = [[int(round(v)) for v in f["box"]] for f in faces]
    frames = []
    for i in range(90):
        fr = small.copy()
        if 30 <= i < 60:
            for x, y, w, h in boxes:
                x0, y0 = max(0, x - 12), max(0, y - 12)
                x1, y1 = min(size[0], x + w + 12), min(size[1], y + h + 12)
                fr[y0:y1, x0:x1] = cv2.GaussianBlur(fr[y0:y1, x0:x1], (0, 0), 9)
        elif i >= 60:
            fr = cv2.GaussianBlur(fr, (0, 0), 7)
            m = np.float32([[1, 0, 4], [0, 1, 0]])
            fr = cv2.warpAffine(fr, m, size, borderMode=cv2.BORDER_REFLECT)
        frames.append(fr)
    return _write(os.path.join(CACHE, "motion_event.mp4"), frames, size)


def make_speed_video(img: np.ndarray) -> str:
    size = (1920, 1080)
    frame = cv2.resize(img, size)
    return _write(os.path.join(CACHE, "speed1080.mp4"), [frame] * 30, size)


def part_video(img: np.ndarray) -> None:
    os.makedirs(CACHE, exist_ok=True)
    mask = make_mask_video(img)
    t0 = time.perf_counter()
    st = assistant.analyze_video(mask, samples=6)
    cost = time.perf_counter() - t0
    check("遮挡视频标出遮挡帧", st["occlusion_ratio"] > 0 and st["occluded_frames"],
          f"ratio={st['occlusion_ratio']} frames={st['occluded_frames']}")
    check("遮挡类型包含下半脸", any("下半脸遮挡" in t for t in st["occlusion_types"]),
          f"types={st['occlusion_types']}")
    check("事件触发补帧且不超 12", 6 < st["analyzed_frames"] <= 12,
          f"analyzed={st['analyzed_frames']} samples={st['samples']}")

    facts = MaterialFacts(kind="video", width=640, height=360, duration=2.4, fps=25,
                          faces=st["faces"], people=st["people"],
                          occlusion_ratio=st["occlusion_ratio"],
                          occlusion_types=st["occlusion_types"],
                          motion_blur_type=st["motion_blur_type"],
                          blur_frames=st["blur_frames"])
    out = os.path.join(CACHE, "report")
    assistant._write_report(out, "analysis", "video", "测试遮挡报告", facts,
                            Plan(summary="测试", steps=[PlanStep("detect_faces", "分析")]),
                            [], {"verdict": "pass", "reason": "测试"}, {}, GROUP, mask)
    with open(os.path.join(out, "report_analysis.md"), "r", encoding="utf-8") as f:
        md = f.read()
    check("报告写出遮挡样帧", "疑似遮挡样帧" in md and "下半脸遮挡" in md)
    import json
    with open(os.path.join(out, "report_analysis.json"), "r", encoding="utf-8") as f:
        data = json.load(f)["素材分析"]
    check("报告 JSON 写入新字段",
          {"occlusion_ratio", "occlusion_types", "motion_blur_type", "blur_frames"}
          <= set(data), str({k: data[k] for k in
                              ("occlusion_ratio", "motion_blur_type", "blur_frames")}))

    motion = make_motion_video(img)
    st2 = assistant.analyze_video(motion, samples=6)
    check("主体+全局模糊视频判为叠加模糊", st2["motion_blur_type"] == "mixed",
          f"type={st2['motion_blur_type']} frames={st2['blur_frames']}")
    check("主客体模糊帧都被列出",
          any(30 <= i < 60 for i in st2["blur_frames"])
          and any(i >= 60 for i in st2["blur_frames"]),
          f"frames={st2['blur_frames']}")

    speed = make_speed_video(img)
    assistant.analyze_video(speed, samples=6)             # 预热
    t0 = time.perf_counter()
    st4 = assistant.analyze_video(speed, samples=6)
    cost1080 = time.perf_counter() - t0
    check("1080p 六帧分析热态 <5s", cost1080 < 5.0,
          f"{cost1080:.2f}s analyzed={st4['analyzed_frames']} faces={st4['faces']}")

    demo = os.path.join(ROOT, "Cache", "demo", "target_video.mp4")
    if os.path.exists(demo):
        assistant.analyze_video(demo, samples=6)          # 预热模型/首次加载
        t0 = time.perf_counter()
        st3 = assistant.analyze_video(demo, samples=6)
        warm = time.perf_counter() - t0
        check("720p 六帧分析热态 <5s", warm < 5.0,
              f"{warm:.2f}s analyzed={st3['analyzed_frames']}")
        check("正常视频不误报遮挡",
              st3["occlusion_ratio"] == 0 and not st3["occlusion_types"],
              f"ratio={st3['occlusion_ratio']} types={st3['occlusion_types']}")
    print(f"遮挡视频单次分析 {cost:.2f}s（含首次模型加载）")


def main() -> int:
    img = _read(GROUP)
    if img is None:
        print("FAIL 读不到测试素材")
        return 1
    faces = _faces(img)
    print(f"素材 {GROUP} size={img.shape[1]}x{img.shape[0]} faces={len(faces)}")
    part_occlusion(img, faces)
    part_motion(img, faces)
    part_video(img)
    print(f"\n{len(PASS)}/{len(PASS) + len(FAIL)} 通过")
    if FAIL:
        print("失败项：" + "、".join(FAIL))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
