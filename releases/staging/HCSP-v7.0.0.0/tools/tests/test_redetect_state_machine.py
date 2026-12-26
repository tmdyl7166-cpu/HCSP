"""实时重新检测状态机与合成恢复链路测试（v6.3.2.1 第四阶段）。

不使用真实摄像头 / 模型 / GPU：用模拟帧 + 可观测测试替身 + 假引擎，
直接驱动 ``LiveSwapper._process_frame``，验证：

- ``RedetectState`` 三态（IDLE / PENDING / EXECUTING）转换与边界（成功退出、
  空结果重试、达到上限放弃、检测器抛异常不卡死、重复 should_redetect 不重复请求）；
- 强制全图检测**真实执行**（``_full()`` 被实际调用，计数反映执行而非请求），
  且结果真正进入跟踪状态机（recoveries / track 不变 / 无重复建轨）；
- 合成恢复链路：关键点/人脸框刷新、旧平滑缓存失效、``engine.swap`` 收到新目标数据、
  输出帧尺寸与格式正确；
- 状态机用独立的 ``RedetectState`` 枚举，不与 ``TrackingState`` 或字符串混用。

注意：测试替身只验证代码路径与状态转换，不代表真实 AI 模型推理通过。
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.pop("HCSP_HOME", None)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from PySide6.QtCore import QCoreApplication  # noqa: E402

from app.core.faces import TrackedDetector, TrackedFace  # noqa: E402
from app.core.realtime import LiveSwapper, RedetectState  # noqa: E402
from app.core.tracking import TrackingConfig, TrackingState  # noqa: E402


class _DetectedFace:
    """最小检测结果对象（模拟引擎 detect 的返回项）。"""

    def __init__(self, box, score=0.9):
        x, y, w, h = box
        self.box = (float(x), float(y), float(w), float(h))
        self.landmark = np.array([
            [x + w * 0.30, y + h * 0.38],
            [x + w * 0.70, y + h * 0.38],
            [x + w * 0.50, y + h * 0.55],
            [x + w * 0.35, y + h * 0.72],
            [x + w * 0.65, y + h * 0.72],
        ], dtype=np.float32)
        self.score = float(score)


def make_frame(w: int = 160, h: int = 120, color=(40, 40, 40), face=None) -> np.ndarray:
    frame = np.full((h, w, 3), color, np.uint8)
    if face is not None:
        x, y, bw, bh, tint = face
        frame[y:y + bh, x:x + bw] = tint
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


class FullDetectTracker:
    """可观测测试替身：同时实现 detect() 与 _full()，区分“普通检测”和“强制全图检测”。"""

    def __init__(self) -> None:
        self.frames: list[list[TrackedFace]] = []
        self.index = -1
        self.stats = {"frames": 0, "detect_ms": 0.0, "track_ms": 0.0,
                      "full_detections": 0, "tracked_frames": 0}
        self.detect_calls = 0
        self.full_calls = 0
        self.raise_on_full = False
        self.raise_on_detect = False
        self.resets = 0

    def push(self, faces: list[TrackedFace]) -> "FullDetectTracker":
        self.frames.append(list(faces))
        return self

    def _advance(self) -> list[TrackedFace]:
        if not self.frames:
            return []
        self.index = min(self.index + 1, len(self.frames) - 1)
        return list(self.frames[self.index])

    def detect(self, frame, gray=None):
        self.detect_calls += 1
        self.stats["frames"] += 1
        if self.raise_on_detect:
            raise RuntimeError("模拟 detect 失败")
        return self._advance()

    def _full(self, frame, gray):
        # 强制全图检测：真实 TrackedDetector 在这里走 detect_fn（引擎全图检测）。
        self.full_calls += 1
        self.stats["full_detections"] += 1
        if self.raise_on_full:
            raise RuntimeError("模拟全图检测失败")
        return self._advance()

    def reset(self) -> None:
        self.resets += 1


class FakeEngine:
    def __init__(self) -> None:
        self.status = SimpleNamespace(detail="", swap_ready=True,
                                      provider="CPUExecutionProvider", device="CPU")
        self.last_swap_info: dict = {}
        self.identity_sim_mean = 1.0
        self._last_error = ""
        self.swap_calls: list[dict] = []
        self.prewarmed = False

    def detect(self, frame):
        return []

    def prewarm(self, include_restore: bool = False) -> bool:
        self.prewarmed = True
        return True

    def swap(self, frame, source, targets=None, **kwargs):
        self.swap_calls.append(dict(kwargs))
        faces = kwargs.get("faces") or []
        return frame.copy(), len(faces)

    def active_spec(self):
        return None


def build_swapper(tracker=None, config: TrackingConfig | None = None):
    engine = FakeEngine()
    sw = LiveSwapper(engine)
    sw._tracker = tracker or FullDetectTracker()
    sw.set_source(object())
    sw.set_options(restore=False, temporal=False)
    sw._tracking.config = config or TrackingConfig(
        hold_frames=2, redetect_every=1, max_lost_frames=8,
        recovered_smooth_frames=2)
    return sw, engine


class RedetectStateMachineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def tearDown(self) -> None:
        self.app.processEvents()

    # ---- 1. IDLE → PENDING（should_redetect 触发）----
    def test_idle_to_pending_on_should_redetect(self):
        tracker = FullDetectTracker()
        sw, _ = build_swapper(tracker)
        tracker.push([face((40, 30, 40, 40))]).push([]).push([face((40, 30, 40, 40))])
        self.assertIs(sw._redetect_state, RedetectState.IDLE)
        sw._process_frame(make_frame(face=(40, 30, 40, 40, (20, 90, 120))))
        self.assertIs(sw._redetect_state, RedetectState.IDLE)
        self.assertEqual(sw._redetect_stats["requests"], 0)
        # 帧2：人脸消失 → 跟踪状态机给出 should_redetect → 进入 PENDING
        sw._process_frame(make_frame(color=(40, 40, 40)))
        self.assertIs(sw._redetect_state, RedetectState.PENDING)
        self.assertEqual(sw._redetect_stats["requests"], 1)
        self.assertIsNotNone(sw._redetect_request_time)

    # ---- 2. PENDING → EXECUTING（强制全图检测真实执行）→ 成功退出 ----
    def test_pending_to_executing_runs_forced_full_detect_then_recovers(self):
        tracker = FullDetectTracker()
        sw, engine = build_swapper(tracker)
        tracker.push([face((40, 30, 40, 40))]).push([]).push([face((41, 31, 40, 40))])
        sw._process_frame(make_frame(face=(40, 30, 40, 40, (20, 90, 120))))
        sw._process_frame(make_frame(color=(40, 40, 40)))
        self.assertIs(sw._redetect_state, RedetectState.PENDING)
        self.assertEqual(tracker.full_calls, 0)
        # 帧3：消费 pending → executing → 强制全图检测 → 恢复成功
        sw._process_frame(make_frame(face=(41, 31, 40, 40, (20, 90, 120))))
        self.assertEqual(tracker.full_calls, 1, "强制全图检测必须真实执行一次")
        self.assertIs(sw._redetect_state, RedetectState.IDLE, "恢复成功后必须退出 executing")
        self.assertEqual(sw._redetect_stats["executions"], 1)
        self.assertEqual(sw._redetect_stats["successes"], 1)
        self.assertEqual(sw._redetect_stats["failures"], 0)
        self.assertGreaterEqual(sw._tracking.stats["recoveries"], 1,
                                "全图检测结果必须进入跟踪状态机并恢复原目标")
        self.assertEqual(sw._tracking.stats["identity_rejected"], 0)
        self.assertEqual(sw._tracking.stats["tracks_created"], 1, "不得重复建轨")

    # ---- 3. 检测结果为空 → 有限重试 → 达到上限放弃（不永久卡死）----
    def test_empty_results_retry_then_give_up_after_max_attempts(self):
        tracker = FullDetectTracker()
        sw, _ = build_swapper(tracker)
        tracker.push([face((40, 30, 40, 40))])
        for _ in range(8):
            tracker.push([])
        sw._process_frame(make_frame(face=(40, 30, 40, 40, (20, 90, 120))))
        # 帧2：消失 → pending
        sw._process_frame(make_frame(color=(40, 40, 40)))
        self.assertIs(sw._redetect_state, RedetectState.PENDING)
        # 连续空帧：每次执行一次强制全图检测并重试，最多 3 次后放弃
        for _ in range(3):
            sw._process_frame(make_frame(color=(40, 40, 40)))
        self.assertEqual(sw._redetect_stats["executions"], 3, "有限重试最多 3 次")
        self.assertGreaterEqual(sw._redetect_stats["empty_results"], 3)
        self.assertGreaterEqual(sw._redetect_stats["failures"], 1, "达到上限后必须判定失败")
        # 不得永久卡在 EXECUTING
        self.assertIsNot(sw._redetect_state, RedetectState.EXECUTING)
        self.assertEqual(sw._last_redetect_failure_reason, "max_attempts_exceeded")

    # ---- 4. 检测器抛异常 → 记录、清理、不永久卡 executing ----
    def test_detector_exception_does_not_stick_in_executing(self):
        tracker = FullDetectTracker()
        sw, _ = build_swapper(tracker)
        tracker.push([face((40, 30, 40, 40))])
        for _ in range(8):
            tracker.push([])
        sw._process_frame(make_frame(face=(40, 30, 40, 40, (20, 90, 120))))
        sw._process_frame(make_frame(color=(40, 40, 40)))
        self.assertIs(sw._redetect_state, RedetectState.PENDING)
        tracker.raise_on_full = True
        raised = 0
        for _ in range(3):
            try:
                sw._process_frame(make_frame(color=(40, 40, 40)))
            except RuntimeError:
                raised += 1
            self.assertIsNot(sw._redetect_state, RedetectState.EXECUTING,
                             "异常后不允许永久卡在 executing")
        self.assertEqual(raised, 3)
        self.assertEqual(sw._redetect_stats["exceptions"], 3)
        self.assertGreaterEqual(sw._redetect_stats["failures"], 1)
        self.assertIn("detect_exception", sw._last_redetect_failure_reason)


    # ---- 5. pending/executing 期间重复 should_redetect 不重复创建请求 ----
    def test_repeated_should_redetect_does_not_duplicate_request(self):
        tracker = FullDetectTracker()
        sw, _ = build_swapper(tracker)
        tracker.push([face((40, 30, 40, 40))])
        for _ in range(6):
            tracker.push([])
        sw._process_frame(make_frame(face=(40, 30, 40, 40, (20, 90, 120))))
        sw._process_frame(make_frame(color=(40, 40, 40)))   # pending (requests=1)
        self.assertEqual(sw._redetect_stats["requests"], 1)
        # 重试期间（pending↔executing 循环）不得重复计为新请求
        sw._process_frame(make_frame(color=(40, 40, 40)))
        self.assertEqual(sw._redetect_stats["requests"], 1,
                         "重试循环期间不应重复创建请求")
        self.assertIsNot(sw._redetect_state, RedetectState.IDLE)

    # ---- 6. 状态机枚举隔离：RedetectState 与 TrackingState 不混用 ----
    def test_redetect_state_is_separate_enum(self):
        self.assertIsInstance(RedetectState.PENDING, RedetectState)
        self.assertNotIn(RedetectState.PENDING.value,
                         {s.value for s in TrackingState},
                         "RedetectState 与 TrackingState 必须是不同枚举")
        for member in (RedetectState.IDLE, RedetectState.PENDING, RedetectState.EXECUTING):
            self.assertIsInstance(member.value, str)

    # ---- 7. 合成恢复链路：关键点/框刷新 + 旧缓存失效 + swap 收到新目标 ----
    def test_synthesis_recovery_refreshes_data_and_invalidates_old_cache(self):
        tracker = FullDetectTracker()
        sw, engine = build_swapper(tracker)
        old_box = (30, 30, 40, 40)
        new_box = (70, 30, 40, 40)
        tint = (20, 90, 120)
        tracker.push([face(old_box)]).push([]).push([face(new_box)])
        # 帧1：建立轨迹与平滑缓存
        out1, n1, _d1, _ = sw._process_frame(make_frame(face=(*old_box, tint)))
        self.assertEqual(n1, 1)
        tid = sw._tracking.track_ids()[0]
        cached = sw._smoother.get(tid)
        self.assertIsNotNone(cached)
        self.assertAlmostEqual(cached[0][0], old_box[0], delta=0.5)
        # 帧2：消失 → pending
        sw._process_frame(make_frame(color=(40, 40, 40)))
        self.assertIs(sw._redetect_state, RedetectState.PENDING)
        # 帧3：大幅移动到新位置 → 强制全图检测 → 身份恢复
        out3, n3, _d3, _ = sw._process_frame(make_frame(face=(*new_box, tint)))
        self.assertEqual(n3, 1, "恢复后应重新输出换脸")
        self.assertEqual(out3.shape, (120, 160, 3))
        self.assertEqual(out3.dtype, np.uint8)
        self.assertEqual(sw._tracking.track_ids(), [tid], "恢复后应保持原轨迹 ID")
        # 旧平滑缓存必须被清理并用新检测重建（关键点/框刷新）
        refreshed = sw._smoother.get(tid)
        self.assertIsNotNone(refreshed)
        self.assertAlmostEqual(refreshed[0][0], new_box[0], delta=0.5,
                               msg="关键点/框必须刷新为新检测，不能沿用旧缓存")
        # engine.swap 必须收到有效的新目标数据
        faces_arg = engine.swap_calls[-1].get("faces") or []
        self.assertEqual(len(faces_arg), 1)
        self.assertAlmostEqual(faces_arg[0].box[0], new_box[0], delta=0.5)
        np.testing.assert_allclose(
            faces_arg[0].landmark[0],
            [new_box[0] + new_box[2] * 0.30, new_box[1] + new_box[3] * 0.38],
            atol=1.0)

    # ---- 8. 强制全图检测替换而非叠加 detect 调用 ----
    def test_forced_full_detect_does_not_double_call_detect(self):
        tracker = FullDetectTracker()
        sw, _ = build_swapper(tracker)
        tracker.push([face((40, 30, 40, 40))]).push([]).push([face((41, 31, 40, 40))])
        sw._process_frame(make_frame(face=(40, 30, 40, 40, (20, 90, 120))))
        sw._process_frame(make_frame(color=(40, 40, 40)))
        sw._process_frame(make_frame(face=(41, 31, 40, 40, (20, 90, 120))))
        # 三帧：帧1、帧2 走普通 detect，帧3 走强制 _full（替换而非叠加）
        self.assertEqual(tracker.detect_calls, 2, "每帧最多一次检测，不得重复调用 detect")
        self.assertEqual(tracker.full_calls, 1, "强制全图检测只执行一次")

    # ---- 9. 真实 TrackedDetector 路径：强制全图检测绕过节流并进入跟踪器 ----
    def test_forced_full_detect_on_real_tracked_detector_bypasses_throttle(self):
        calls = {"n": 0}

        def detect_fn(frame):
            calls["n"] += 1
            return [_DetectedFace((40, 30, 40, 40))]

        # key_every=0 自适应 + redetect_every 很大：普通 detect 本不会每帧全图，
        # 但 _forced_full_detect 必须绕过节流真正调用一次全图检测（detect_fn）。
        tracker = TrackedDetector(detect_fn, key_every=0, max_missed=2,
                                  hold_frames=2, redetect_every=1000)
        sw, _ = build_swapper(tracker)
        frame = make_frame(face=(40, 30, 40, 40, (20, 90, 120)))
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        # 记录 reset() 调用次数，证明强制重检不是靠 reset 冒充全图检测
        resets = {"n": 0}
        _orig_reset = tracker.reset

        def _counting_reset(*args, **kwargs):
            resets["n"] += 1
            return _orig_reset(*args, **kwargs)

        tracker.reset = _counting_reset
        before = tracker.stats["full_detections"]
        faces1 = sw._forced_full_detect(frame, gray)
        faces2 = sw._forced_full_detect(frame, gray)
        self.assertEqual(tracker.stats["full_detections"], before + 2,
                         "每次强制重检都必须真实执行一次全图检测（非 reset）")
        self.assertEqual(calls["n"], 2, "全图检测必须真正调用到引擎 detect_fn")
        self.assertEqual(len(faces1), 1)
        self.assertEqual(len(faces2), 1)
        # 结果必须写回跟踪器内部轨迹（检测结果进入 tracker）
        self.assertEqual(len(tracker._tracks), 1,
                         "强制全图检测结果必须进入 TrackedDetector 内部轨迹")
        self.assertEqual(resets["n"], 0, "强制重检不得用 reset 冒充全图检测")




if __name__ == "__main__":
    unittest.main(verbosity=2)
