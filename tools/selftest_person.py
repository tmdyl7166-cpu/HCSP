"""按人物选择自测：只换勾选的人，其他人保持原样。

判据不是“看起来像”，而是 ArcFace 相似度：
- 选中人物：换脸后与来源照片的相似度明显上升；
- 未选中人物：与来源照片的相似度仍然很低（说明没被换）。
"""
from __future__ import annotations

import glob
import json
import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from app.ai import assistant  # noqa: E402
from app.engines import registry  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, "Cache", "person_test")
SOURCE = os.path.join(ROOT, "assets", "demo", "source_face.jpg")

_results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    _results.append((name, bool(ok), str(detail)))
    print(("PASS " if ok else "FAIL ") + name + (f"  · {detail}" if detail else ""))


def iou(a, b) -> float:
    ax, ay, aw, ah = a[:4]
    bx, by, bw, bh = b[:4]
    x1, y1 = max(ax, bx), max(ay, by)
    x2, y2 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    if x2 <= x1 or y2 <= y1:
        return 0.0
    inter = (x2 - x1) * (y2 - y1)
    return inter / (aw * ah + bw * bh - inter + 1e-6)


def emb_of(img, box):
    eng = registry.engine()
    faces = eng.detect(img)
    if not faces:
        return None
    f = max(faces, key=lambda x: iou(x.box, box))
    crop, _ = eng._align(img, f.landmark, 112)
    return eng._embedding(crop)


def cos(a, b) -> float:
    if a is None or b is None:
        return -1.0
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-6))


def _fixture_projects() -> str:
    return os.path.join(CACHE, "fixture_projects")


def _ensure_fixture_project() -> None:
    """既有项目没有 5 人素材时，在 Cache 下自建隔离示例项目（不动用户项目/设置）。"""
    if glob.glob(os.path.join(_fixture_projects(), "*", "project.json")):
        return
    from pathlib import Path

    from app.core.faces import FaceDetector
    from app.core.project import create_project
    from tools import make_demo

    make_demo.ensure_demo_assets()
    os.makedirs(_fixture_projects(), exist_ok=True)
    prj = create_project("人物自测示例", Path(_fixture_projects()))
    det = FaceDetector()
    make_demo.import_source(prj, make_demo.DEMO / "source_face.jpg", det)
    make_demo.import_target(prj, make_demo.DEMO / "target_group.jpg", det)
    make_demo.import_target(prj, make_demo.DEMO / "target_video.mp4", det)
    prj.save()


def _project_jsons():
    yield from glob.glob(os.path.join(ROOT, "Projects", "*", "project.json"))
    yield from glob.glob(os.path.join(_fixture_projects(), "*", "project.json"))


def pick_project_image() -> tuple[str, dict, list[dict]]:
    for attempt in range(2):
        for pj in _project_jsons():
            prj = json.load(open(pj, encoding="utf-8"))
            for t in prj.get("targets", []):
                if t.get("kind") == "image" and len(t.get("persons") or []) >= 5:
                    thumbs = [p.get("thumb") for p in t["persons"]]
                    if all(x and os.path.exists(x) for x in thumbs):
                        return t["path"], t, t["persons"]
        if attempt == 0:
            _ensure_fixture_project()
    raise RuntimeError("项目里没有含 5 人且带缩略图的图片目标")


def pick_project_video() -> tuple[str, list[dict]]:
    for attempt in range(2):
        for pj in _project_jsons():
            prj = json.load(open(pj, encoding="utf-8"))
            for t in prj.get("targets", []):
                if t.get("kind") == "video" and len(t.get("persons") or []) >= 5:
                    thumbs = [p.get("thumb") for p in t["persons"]]
                    if all(x and os.path.exists(x) for x in thumbs):
                        return t["path"], t["persons"]
        if attempt == 0:
            _ensure_fixture_project()
    raise RuntimeError("项目里没有含 5 人且带缩略图的视频目标")


def first_frame(path: str):
    cap = cv2.VideoCapture(path)
    ok, frame = cap.read()
    cap.release()
    return frame if ok else None


def test_video() -> None:
    print("\n[视频] 只换指定人物")
    target, persons = pick_project_video()
    pid = int(persons[0]["pid"])
    chosen = next(p for p in persons if int(p["pid"]) == pid)
    base = first_frame(target)
    src = cv2.imdecode(np.fromfile(SOURCE, dtype=np.uint8), cv2.IMREAD_COLOR)
    src_emb = emb_of(src, [0, 0, 1, 1])
    before = {int(p["pid"]): emb_of(base, p["bbox"]) for p in persons}
    res = assistant.run_video(SOURCE, target, "视频只换指定人物", CACHE, use_ai=False,
                              max_frames=3, segment_frames=3, force_restore=False,
                              person_thumbs={pid: chosen["thumb"]})
    out = first_frame(res["output"])
    after = {int(p["pid"]): emb_of(out, p["bbox"]) for p in persons}
    check("视频：选中人物身份上升",
          cos(after[pid], src_emb) - cos(before[pid], src_emb) > 0.2,
          f"{cos(before[pid], src_emb):.2f} → {cos(after[pid], src_emb):.2f}")
    others = [k for k in after if k != pid]
    check("视频：其他人身份不变",
          all(abs(cos(after[k], src_emb) - cos(before[k], src_emb)) < 0.03 for k in others),
          {k: round(cos(after[k], src_emb) - cos(before[k], src_emb), 3) for k in others})
    check("视频：输出帧数 3", int(res.get("frames", 0)) == 3, res.get("frames"))


def main() -> int:
    os.makedirs(CACHE, exist_ok=True)
    print("按人物选择自测")
    print("-" * 56)
    target, rec, persons = pick_project_image()

    img = cv2.imdecode(np.fromfile(target, dtype=np.uint8), cv2.IMREAD_COLOR)
    src_emb = emb_of(cv2.imdecode(np.fromfile(SOURCE, dtype=np.uint8), cv2.IMREAD_COLOR),
                     [0, 0, 1, 1])
    before = {}
    for p in persons:
        before[int(p["pid"])] = emb_of(img, p["bbox"])
    src_sim_before = {k: cos(v, src_emb) for k, v in before.items()}

    # 选中人物必须满足本用例前提：换脸前与来源相似度低（<0.35）。
    # 演示素材里各人脸与来源的相似度有高有低，固定取中间位可能选到本来就像来源的脸，
    # 因此按前提在“非最大脸”里挑选第一个满足条件的人物；前提断言本身不下调。
    areas = {int(p["pid"]): float(p["bbox"][2]) * float(p["bbox"][3]) for p in persons}
    largest = max(areas, key=areas.get)
    eligible = [p for p in persons
                if int(p["pid"]) != largest and src_sim_before[int(p["pid"])] < 0.35]
    chosen_rec = eligible[0] if eligible else persons[2]
    pid = int(chosen_rec.get("pid"))
    chosen = next(p for p in persons if int(p["pid"]) == pid)
    print(f"目标：{os.path.basename(target)}｜选中人物 {pid}｜bbox {chosen['bbox']}")
    check("换脸前：选定人物与来源相似度低", src_sim_before[pid] < 0.35,
          round(src_sim_before[pid], 2))

    res = assistant.run_image(SOURCE, target, "只换指定人物", CACHE, use_ai=False,
                              person_thumbs={pid: chosen["thumb"]})
    out = cv2.imdecode(np.fromfile(res["output"], dtype=np.uint8), cv2.IMREAD_COLOR)
    after = {}
    for p in persons:
        after[int(p["pid"])] = emb_of(out, p["bbox"])
    src_sim_after = {k: cos(v, src_emb) for k, v in after.items()}

    check("选中人物已换成来源身份",
          src_sim_after[pid] > 0.45 and src_sim_after[pid] - src_sim_before[pid] > 0.2,
          f"{src_sim_before[pid]:.2f} → {src_sim_after[pid]:.2f}")
    others = [k for k in after if k != pid]
    check("未选中人物身份没有变化",
          all(abs(src_sim_after[k] - src_sim_before[k]) < 0.03 for k in others),
          {k: (round(src_sim_before[k], 2), round(src_sim_after[k], 2)) for k in others})
    check("未选中人物仍像本人",
          all(cos(after[k], before[k]) > 0.45 for k in others),
          {k: round(cos(after[k], before[k]), 2) for k in others})
    check("总人脸数不变", len(after) == len(persons), len(after))
    report = open(res["report"], encoding="utf-8").read()
    check("报告写明只换指定人物", f"只换指定人物：{pid}" in report, pid)
    test_video()

    passed = sum(1 for _, ok, _ in _results if ok)
    print("-" * 56)
    print(f"结果：{passed}/{len(_results)} 通过")
    return 0 if passed == len(_results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
