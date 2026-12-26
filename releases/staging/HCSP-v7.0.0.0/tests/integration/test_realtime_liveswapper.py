"""LiveSwapper 实时接入测试（v6.3.1）。

不使用真实摄像头 / 模型 / GPU：用模拟帧 + 脚本化检测器 + 假引擎，
直接驱动 ``LiveSwapper._process_frame`` 与实时线程循环，验证：

- 跟踪状态机真的接在换脸链路上（可换脸/保持/低置信度跳过）；
- 身份再确认使用“最后一次可信观测的参考帧”，不会被丢失帧的背景污染；
- 轨迹超时/身份不匹配丢弃后同步清理平滑器与参考帧（防止旧数据污染新轨迹）；
- 场景切换重置状态机与参考帧；
- 多张人脸独立跟踪、交替遮挡互不影响；
- 单帧异常被结构化计数，停止后释放全部引用。
"""
from __future__ import annotations

import os
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.pop("HCSP_HOME", None)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from PySide6.QtCore import QCoreApplication  # noqa: E402

from app.core.faces import TrackedFace  # noqa: E402
from app.core.realtime import LiveSwapper  # noqa: E402
from app.core.tracking import TrackingConfig  # noqa: E402


def make_frame(w: int = 160, h: int = 120, color=(40, 40, 40), face=None,
               faces=None) -> np.ndarray:
    """合成一帧：纯色背景 + 指定位置的人脸图案（不同颜色便于外观相似度区分）。"""
    frame = np.full((h, w, 3), color, np.uint8)
    for spec in (faces or ([face] if face else [])):
        x, y, bw, bh, tint = spec
        frame[y:y + bh, x:x + bw] = tint
        # 加一点纹理，避免直方图退化为单一颜色
        frame[y + bh // 4:y + bh // 2, x + bw // 4:x + 3 * bw // 4] = (
            int(tint[0]) // 2, int(tint[1]) // 3, int(tint[2]) // 2)
    return frame


def face(box, score=0.9, track_id=0) -> TrackedFace:
    x, y, w, h = box
    lm = np.array([
        [x + w * 0.30, y + h * 0.38],
        [x + w * 0.70, y + h * 0.38],
        [x + w * 0.50, y + h * 0.55],
        [x + w * 0.35, y + h * 0.72],
        [x + w * 0.65, y + h * 0.72],
    ], dtype=np.float32)
    return TrackedFace(tuple(float(v) for v in box), lm, float(score), int(track_id))


class ScriptedTracker:
    """按脚本返回每帧观测的假检测器（保留真实 TrackedDetector 的接口）。"""

    def __init__(self) -> None:
        self.frames: list[list[TrackedFace]] = []
        self.index = -1
        self.stats = {"frames": 0, "detect_ms": 0.0, "track_ms": 0.0,
                      "full_detections": 0, "tracked_frames": 0}
        self.resets = 0

    def push(self, faces: list[TrackedFace]) -> "ScriptedTracker":
        self.frames.append(list(faces))
        return self

    def detect(self, frame, gray=None):
        self.index = min(self.index + 1, len(self.frames) - 1)
        self.stats["frames"] += 1
        return list(self.frames[self.index])

    def reset(self) -> None:
        self.resets += 1


class FakeEngine:
    """假换脸引擎：记录调用参数，返回原帧（或按需抛异常）。"""

    def __init__(self, fail: bool = False) -> None:
        self.status = SimpleNamespace(detail="", swap_ready=True,
                                      provider="CPUExecutionProvider", device="CPU")
        self.last_swap_info: dict = {}
        self.identity_sim_mean = 1.0
        self._last_error = ""
        self.swap_calls: list[dict] = []
        self.detect_calls = 0
        self.fail = fail
        self.prewarmed = False

    def detect(self, frame):
        self.detect_calls += 1
        return []

    def prewarm(self, include_restore: bool = False) -> bool:
        self.prewarmed = True
        return True

    def swap(self, frame, source, targets=None, **kwargs):
        self.swap_calls.append(dict(kwargs))
        if self.fail:
            raise RuntimeError("模拟推理失败")
        faces = kwargs.get("faces") or []
        return frame.copy(), len(faces)

    def active_spec(self):
        return None


def build_swapper(engine=None, config: TrackingConfig | None = None):
    sw = LiveSwapper(engine or FakeEngine())
    sw._tracker = ScriptedTracker()
    sw.set_source(object())          # 假引擎不关心来源类型
    sw.set_options(restore=False, temporal=False)
    sw._tracking.config = config or TrackingConfig(
        hold_frames=2, redetect_every=1, max_lost_frames=6,
        recovered_smooth_frames=2)
    return sw


def _preview_filled(sw: LiveSwapper) -> bool:
    return bool(sw._preview)


class LiveSwapperIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def tearDown(self) -> None:
        self.app.processEvents()

    def test_stop_immediately_after_start_is_not_overwritten(self):
        sw = build_swapper()
        sw.start()
        sw.stop()
        self.assertFalse(sw.isRunning(), "stop() must win a start/run-entry race")

    # ---- 1. 人脸正常连续出现 ----
    def test_continuous_face_is_swapped_every_frame(self):
        engine = FakeEngine()
        sw = build_swapper(engine)
        sw._tracker.push([face((20, 20, 60, 60))]).push([face((22, 20, 60, 60))])
        frames = [make_frame(face=(20, 20, 60, 60, (10, 120, 220))),
                  make_frame(face=(22, 20, 60, 60, (10, 120, 220)))]
        for fr in frames:
            out, n, dt, display = sw._process_frame(fr)
            self.assertEqual(n, 1)
            self.assertEqual(out.shape, fr.shape)
        self.assertEqual(len(engine.swap_calls), 2)
        self.assertFalse(_preview_filled(sw))
        sw._update_preview(display, n, dt)
        preview = sw.preview()
        self.assertEqual(preview["faces"], 1)
        self.assertEqual(preview["tracking_fsm"], "TRACKING")
        self.assertEqual(preview["tracking_tracks"], 1)
        self.assertIn("tracking_reasons", preview)

    # ---- 2. 人脸短暂消失后恢复（参考帧比对，不被丢失帧背景污染）----
    def test_brief_disappearance_recovers_with_reference_frame(self):
        engine = FakeEngine()
        sw = build_swapper(engine)
        tint = (20, 90, 120)                # 与背景灰度接近，避免误触发场景切换
        box = (40, 30, 40, 40)
        sw._tracker.push([face(box)])       # 帧1：人脸
        sw._tracker.push([])                # 帧2：消失（保持）
        sw._tracker.push([face((41, 31, 40, 40))])   # 帧3：同一张脸回来
        sw._process_frame(make_frame(face=(*box, tint)))
        _out2, n2, _dt2, _ = sw._process_frame(make_frame(color=(40, 40, 40)))
        self.assertEqual(n2, 0, "保持态的旧人脸不得用于贴图")
        self.assertEqual(sw.scene_change_count, 1, "人脸消失不应被当成场景切换")
        sw._process_frame(make_frame(face=(41, 31, 40, 40, tint)))
        stats = sw._tracking.stats
        self.assertGreaterEqual(stats["recoveries"], 1,
                                "同一张脸重新出现应通过参考帧相似度恢复")
        self.assertEqual(stats["identity_rejected"], 0)
        self.assertIn("recovered", sw._tracking.reason_counts)

    # ---- 3. 人脸被遮挡后重新出现（换人 → 身份不匹配 → 新轨迹）----
    def test_occlusion_reappear_identity_mismatch_creates_new_track(self):
        engine = FakeEngine()
        sw = build_swapper(engine)
        box = (40, 30, 40, 40)
        sw._tracker.push([face(box)])
        sw._tracker.push([])
        sw._tracker.push([face((41, 30, 40, 40))])
        sw._process_frame(make_frame(face=(*box, (20, 90, 120))))
        sw._process_frame(make_frame(color=(40, 40, 40)))
        sw._process_frame(make_frame(face=(41, 30, 40, 40, (30, 30, 210))))
        self.assertGreaterEqual(sw._tracking.stats["identity_rejected"], 1)
        self.assertIn("identity_mismatch", sw._tracking.reason_counts)

    # ---- 4. 人脸大幅移动后重新定位 ----
    def test_large_movement_relocalizes_with_velocity_prediction(self):
        engine = FakeEngine()
        sw = build_swapper(engine)
        sw._tracker.push([face((20, 20, 60, 60))])
        sw._tracker.push([face((50, 20, 60, 60))])
        sw._tracker.push([face((80, 20, 60, 60))])
        sw._tracker.push([])
        sw._tracker.push([face((110, 20, 60, 60))])
        tint = (20, 160, 220)
        for x in (20, 50, 80):
            sw._process_frame(make_frame(face=(x, 20, 60, 60, tint)))
        sw._process_frame(make_frame(color=(35, 35, 35)))
        _out, n, _dt, _ = sw._process_frame(
            make_frame(face=(110, 20, 60, 60, tint)))
        self.assertEqual(n, 1, "大幅移动后应重新命中同一轨迹并恢复换脸")
        self.assertEqual(sw._tracking.stats["tracks_created"], 1)
        self.assertGreaterEqual(sw._tracking.stats["recoveries"], 1)

    # ---- 5. 新人物进入画面 ----
    def test_new_person_enters_frame(self):
        engine = FakeEngine()
        sw = build_swapper(engine)
        sw._tracker.push([face((10, 10, 50, 50))])
        sw._tracker.push([face((10, 10, 50, 50)), face((100, 10, 50, 50))])
        sw._process_frame(make_frame(face=(10, 10, 50, 50, (20, 160, 220))))
        _out, n, _dt, display = sw._process_frame(make_frame(faces=[
            (10, 10, 50, 50, (20, 160, 220)), (100, 10, 50, 50, (220, 160, 20))]))
        self.assertEqual(n, 2)
        self.assertEqual(sw._tracking.stats["tracks_created"], 2)
        self.assertEqual(len(display), 2)

    # ---- 6. 多个人脸交替遮挡 ----
    def test_multiple_faces_alternating_occlusion(self):
        engine = FakeEngine()
        sw = build_swapper(engine)
        a = face((10, 10, 50, 50))
        b = face((100, 10, 50, 50))
        sw._tracker.push([a, b]).push([a]).push([b]).push([a, b])
        fa = make_frame(face=(10, 10, 50, 50, (20, 160, 220)))
        fb = make_frame(face=(100, 10, 50, 50, (220, 160, 20)))
        both = make_frame(faces=[(10, 10, 50, 50, (20, 160, 220)),
                                 (100, 10, 50, 50, (220, 160, 20))])
        _, n0, _, _ = sw._process_frame(both)
        self.assertEqual(n0, 2)
        _, n1, _, _ = sw._process_frame(fa)      # B 被遮挡
        self.assertEqual(n1, 1)
        _, n2, _, _ = sw._process_frame(fb)      # A 被遮挡
        self.assertEqual(n2, 1)
        _, n3, _, _ = sw._process_frame(both)    # 遮挡解除
        self.assertEqual(n3, 2, "交替遮挡解除后两张脸都应恢复换脸")
        self.assertEqual(len(sw._tracking.tracks()), 2)

    # ---- 7. 低置信度检测帧 ----
    def test_low_confidence_detection_is_skipped(self):
        engine = FakeEngine()
        sw = build_swapper(engine)
        sw._tracker.push([face((20, 20, 60, 60), score=0.12)])
        _out, n, dt, display = sw._process_frame(
            make_frame(face=(20, 20, 60, 60, (20, 160, 220))))
        self.assertEqual(n, 0, "低置信度帧不得进入换脸")
        sw._update_preview(display, n, dt)
        self.assertGreaterEqual(sw.preview()["low_confidence_skipped"], 1)
        self.assertIn("low_confidence", sw._tracking.reason_counts)

    # ---- 8. 场景变化 ----
    def test_scene_change_resets_tracking_and_references(self):
        engine = FakeEngine()
        sw = build_swapper(engine)
        sw._tracker.push([face((20, 20, 60, 60))]).push([face((20, 20, 60, 60))])
        sw._process_frame(make_frame(face=(20, 20, 60, 60, (20, 160, 220))))
        self.assertTrue(sw._track_refs)
        sw._process_frame(np.full((120, 160, 3), 250, np.uint8))
        self.assertGreaterEqual(sw.scene_change_count, 1)
        self.assertGreaterEqual(sw._tracking.stats["scene_resets"], 1)

    # ---- 9. 跟踪超时与轨迹清理 ----
    def test_track_timeout_cleans_smoother_and_reference(self):
        engine = FakeEngine()
        cfg = TrackingConfig(hold_frames=1, redetect_every=1, max_lost_frames=3,
                             recovered_smooth_frames=1)
        sw = build_swapper(engine, config=cfg)
        sw._tracker.push([face((20, 20, 60, 60))])
        for _ in range(8):
            sw._tracker.push([])
        sw._process_frame(make_frame(face=(20, 20, 60, 60, (20, 160, 220))))
        self.assertEqual(sw._tracking.track_ids(), [1])
        self.assertIn(1, sw._track_refs)
        for _ in range(6):
            sw._process_frame(make_frame(color=(35, 35, 35)))
        self.assertEqual(sw._tracking.tracks(), [], "丢失过久必须清空轨迹")
        self.assertGreaterEqual(sw._tracking.stats["timeouts"], 1)
        self.assertEqual(sw._track_refs, {}, "超时后参考帧必须释放")
        self.assertIsNone(sw._smoother.get(1), "超时后平滑器必须释放")

    # ---- 10. 单帧异常与停止释放 ----
    def test_frame_error_counted_and_stop_releases_resources(self):
        engine = FakeEngine(fail=True)
        sw = LiveSwapper(engine)
        sw._tracker = ScriptedTracker()
        sw._tracker.push([face((20, 20, 60, 60))])
        sw.set_source(object())
        sw.set_options(restore=False, temporal=False, max_side=0)
        sw.start()
        try:
            sw.submit(make_frame(face=(20, 20, 60, 60, (20, 160, 220))))
            deadline = time.time() + 5.0
            while time.time() < deadline and not sw._error:
                self.app.processEvents()
                time.sleep(0.02)
            self.assertGreaterEqual(sw._error_count, 1)
            err = sw.pop_error()
            self.assertIn("实时换脸出错", err)
            self.assertEqual(sw.pop_error(), "")
        finally:
            sw.stop()
        self.assertEqual(sw._tracking.tracks(), [])
        self.assertEqual(sw._track_refs, {})
        self.assertIsNone(sw._match_frame)


if __name__ == "__main__":
    unittest.main(verbosity=2)

