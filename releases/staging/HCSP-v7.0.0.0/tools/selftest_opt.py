"""本轮优化的单元自测：去重复检测、来源只准备一次、阈值自适应、分片定位、哈希与显存探针。"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np

from app.ai import assistant
from app.ai.planner import MaterialFacts
from app.core import models, resources
from app.engines import registry

IMG = np.zeros((64, 64, 3), np.uint8)


class FakeLandmark:
    def __init__(self, value=0.0):
        self.value = value


class FakeFace:
    def __init__(self, box=(8, 8, 32, 32), tag=0):
        self.box = box
        self.area = box[2] * box[3]
        self.landmark = FakeLandmark(tag)


class FakeSource:
    def __init__(self):
        self.preview = IMG


class FakeEngine:
    def __init__(self):
        self.detect_calls = 0
        self.prepare_calls = 0
        self.embed_calls = 0
        self.face = FakeSource()

    def prepare_source(self, path, box=None):
        self.prepare_calls += 1
        return self.face

    def detect(self, image, max_side=None):
        self.detect_calls += 1
        return [FakeFace(tag=1)]

    def _align(self, image, landmark, size):
        return IMG, None

    def _embedding(self, crop):
        self.embed_calls += 1
        v = np.zeros(4, dtype=np.float32)
        v[0] = 1.0
        return v


def main() -> int:
    ok = 0
    total = 0

    def check(name, cond, detail=""):
        nonlocal ok, total
        total += 1
        print(("PASS " if cond else "FAIL ") + name + (f"  · {detail}" if detail else ""))
        if cond:
            ok += 1

    fake = FakeEngine()
    face = FakeFace()
    cache: dict = {}
    boxes1, faces1 = assistant._person_targets(fake, IMG, {1: np.array([1, 0, 0, 0], np.float32)},
                                              cache=cache)
    check("按人物筛选只检测一次", fake.detect_calls == 1, fake.detect_calls)
    check("按人物命中", len(boxes1) == 1 and len(faces1) == 1)
    check("首次嵌入计算一次", fake.embed_calls == 1, fake.embed_calls)
    assistant._person_targets(fake, IMG, {1: np.array([1, 0, 0, 0], np.float32)},
                              cache=cache, faces=[face])
    check("复用已检测结果不再 detect", fake.detect_calls == 1, fake.detect_calls)
    check("同位置人脸复用嵌入", fake.embed_calls == 1, fake.embed_calls)
    assistant._person_targets(fake, IMG, {1: np.array([1, 0, 0, 0], np.float32)},
                              cache=cache, faces=[FakeFace(box=(9, 9, 31, 31))])
    check("位置微动人脸仍复用嵌入", fake.embed_calls == 1, fake.embed_calls)
    assistant._person_targets(fake, IMG, {1: np.array([1, 0, 0, 0], np.float32)},
                              cache=cache, faces=[FakeFace(box=(40, 40, 20, 20), tag=2)])
    check("位置大变则重新嵌入", fake.embed_calls == 2, fake.embed_calls)

    old_engine = registry.engine
    eng2 = FakeEngine()
    registry.engine = lambda: eng2  # type: ignore[assignment]
    try:
        q = registry.evaluate_sequence([IMG, IMG, IMG], "src.jpg", None, 0.45)
    finally:
        registry.engine = old_engine  # type: ignore[assignment]
    check("逐帧质评来源只准备一次", eng2.prepare_calls == 1, eng2.prepare_calls)
    check("逐帧质评返回最差位置", "per_frame" in q and q["worst_index"] == 0, q.get("worst_index"))
    check("逐帧质评逐帧明细", len(q["per_frame"]) == 3, len(q["per_frame"]))

    facts = MaterialFacts(kind="video", width=1280, height=720, sharpness=30,
                          min_face=60)
    thr, note = assistant._adapt_threshold(0.45, facts)
    check("低清晰度阈值放宽到 0.38", thr == 0.38 and "清晰度" in note, f"{thr} {note}")
    facts2 = MaterialFacts(kind="video", width=1280, height=720, sharpness=120,
                           min_face=200)
    thr2, note2 = assistant._adapt_threshold(0.45, facts2)
    check("正常素材不放宽", thr2 == 0.45 and note2 == "", f"{thr2} {note2}")
    facts3 = MaterialFacts(kind="video", width=1280, height=720, sharpness=30, min_face=20)
    check("小脸素材也会放宽", assistant._adapt_threshold(0.45, facts3)[0] == 0.38)
    facts4 = MaterialFacts(kind="video", width=1280, height=720,
                           target_notes=["侧脸样帧较多"], motion=25)
    txt = facts4.as_text()
    check("素材风险提示进入规划文本", "目标提示" in txt and "侧脸" in txt and "运动量" in txt, txt)

    segs = [{"index": 1, "start": 0, "end": 40},
            {"index": 2, "start": 40, "end": 80},
            {"index": 3, "start": 80, "end": 120}]
    q2 = {"per_frame": [{"verdict": "pass"}, {"verdict": "retry"}, {"verdict": "pass"}],
          "sample_frames": [10, 50, 110], "worst_index": 1}
    bad = assistant._bad_segments(q2, segs)
    check("只定位到第 2 片", [s["index"] for s in bad] == [2], [s["index"] for s in bad])
    q3 = {"per_frame": [{"verdict": "retry"}, {"verdict": "retry"}, {"verdict": "retry"}],
          "sample_frames": [10, 50, 110], "worst_index": 0}
    check("全不达标时三片都要返工", len(assistant._bad_segments(q3, segs)) == 3)

    with tempfile.NamedTemporaryFile("wb", suffix=".bin", delete=False) as f:
        f.write(b"face-studio")
        tmp = f.name
    try:
        digest = models.sha256_file(os.path.join(tmp))
        check("SHA256 可计算", len(digest) == 64, digest[:12])
        check("SHA256 内容稳定", models.sha256_file(tmp) == digest)
    finally:
        os.remove(tmp)

    info = resources.gpu_info()
    check("显存探针不抛异常", isinstance(info, dict) and "available" in info, info)
    check("CPU 推理跳过显存预检", resources.check_vram(2600, False)[0] is True)
    check("进程峰值内存可读", assistant._peak_mb() > 0, assistant._peak_mb())

    # 分片完整性：坏片之后的尾片全部丢弃，断点退回最后一个好片
    import cv2
    segdir = os.path.join("Cache", "seg_ok_test")
    os.makedirs(segdir, exist_ok=True)
    segs = []
    for i in range(1, 4):
        path = os.path.join(segdir, f"seg_{i:04d}.mp4")
        writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), 25, (64, 64))
        for _ in range(8):
            writer.write(IMG)
        writer.release()
        start = (i - 1) * 8
        segs.append({"index": i, "start": start, "end": start + 8,
                     "frames": 8, "path": path})
    check("完好分片通过校验", all(assistant._segment_ok(s) for s in segs))
    with open(segs[1]["path"], "wb") as f:
        f.write(b"")
    state = {"segments": [dict(s) for s in segs], "done_frames": 24}
    assistant._repair_state(state)
    check("坏片处截断续跑点", len(state["segments"]) == 1 and state["done_frames"] == 8,
          (len(state["segments"]), state["done_frames"]))
    check("记录丢弃分片数", state.get("repaired_segments") == 2,
          state.get("repaired_segments"))
    check("720p 自适应 300 帧分片", assistant._segment_frames_for({"height": 720}) == 300)
    check("1080p 保持 200 帧分片", assistant._segment_frames_for({"height": 1080}) == 200)
    check("4K 缩短到 100 帧分片", assistant._segment_frames_for({"height": 2160}) == 100)
    check("显式分片数优先", assistant._segment_frames_for({"height": 720}, 6) == 6)

    clip = os.path.join("Cache", "resume_test", "clip_single_face.mp4")
    if os.path.exists(clip):
        stats = assistant.analyze_video(clip, samples=4)
        check("视频分析给出运动量", stats.get("motion", -1) >= 0, stats.get("motion"))
        check("视频分析给出人脸样帧数", stats.get("face_frames", 0) >= 1,
              stats.get("face_frames"))
        check("视频分析给出人物轨迹", isinstance(stats.get("tracks"), list) and stats["tracks"],
              stats.get("tracks"))
        check("视频分析给出侧脸/糊帧统计",
              isinstance(stats.get("side_ratio"), float)
              and isinstance(stats.get("blur_ratio"), float)
              and isinstance(stats.get("notes"), list), (stats.get("side_ratio"),
                                                         stats.get("blur_ratio")))

    print(f"\n结果：{ok}/{total} 通过")
    return 0 if ok == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
