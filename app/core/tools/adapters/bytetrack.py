"""ByteTrack 风格离线目标关联：Kalman 预测 + 两段式 IoU 贪心匹配。

不引入 scipy/torch/YOLOX：检测框由既有检测器给出，这里只负责"帧间同一张脸"。
"""
from __future__ import annotations

import numpy as np

_TOL = 1e-6


def available() -> bool:
    """能力探测：NumPy + ``cv2.KalmanFilter`` 可用即可运行（无外部权重）。"""
    try:
        import cv2
        import numpy as np

        return hasattr(cv2, "KalmanFilter") and np.__version__ != ""
    except Exception:
        return False


def _iou(a: np.ndarray, b: np.ndarray) -> float:
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    area_a = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    area_b = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    union = area_a + area_b - inter
    return 0.0 if union <= _TOL else inter / union


class _Track:
    __slots__ = ("tid", "box", "state", "age", "lost", "hits", "mean", "cov", "_kf")

    def __init__(self, tid: int, box: np.ndarray, use_kalman: bool = True):
        self.tid = tid
        self.box = np.asarray(box, dtype=np.float64).ravel()[:4].copy()
        self.state = "tracked"
        self.age = 0
        self.lost = 0
        self.hits = 1
        self._kf = None
        if use_kalman:
            import cv2
            kf = cv2.KalmanFilter(8, 4)
            kf.transitionMatrix = np.eye(8, dtype=np.float32)
            for i in range(4):
                kf.transitionMatrix[i, i + 4] = 1.0
            kf.measurementMatrix = np.zeros((4, 8), dtype=np.float32)
            for i in range(4):
                kf.measurementMatrix[i, i] = 1.0
            kf.processNoiseCov = np.eye(8, dtype=np.float32) * 1e-2
            kf.measurementNoiseCov = np.eye(4, dtype=np.float32) * 1e-1
            kf.errorCovPost = np.eye(8, dtype=np.float32)
            self._kf = kf
            self._init_kf(box)

    # --- Kalman（状态用 cx, cy, w, h）---
    @staticmethod
    def _to_z(box: np.ndarray) -> np.ndarray:
        cx = (box[0] + box[2]) * 0.5
        cy = (box[1] + box[3]) * 0.5
        return np.array([[cx], [cy], [max(1.0, box[2] - box[0])],
                         [max(1.0, box[3] - box[1])]], dtype=np.float32)

    @staticmethod
    def _from_z(z: np.ndarray) -> np.ndarray:
        z = np.asarray(z, dtype=np.float32).ravel()
        cx, cy, w, h = float(z[0]), float(z[1]), float(z[2]), float(z[3])
        w, h = max(1.0, w), max(1.0, h)
        return np.array([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2])

    def _init_kf(self, box: np.ndarray) -> None:
        z = self._to_z(box)
        self._kf.statePost = np.zeros((8, 1), dtype=np.float32)
        self._kf.statePost[:4] = z
        self._kf.statePre = self._kf.statePost.copy()
        self._kf.correct(z)

    def predict(self) -> np.ndarray:
        self.age += 1
        if self._kf is None:
            return self.box
        pred = self._kf.predict()
        self.mean = pred
        return self._from_z(pred)

    def update(self, box: np.ndarray) -> None:
        self.box = np.asarray(box, dtype=np.float64).ravel()[:4].copy()
        self.hits += 1
        self.lost = 0
        self.state = "tracked"
        if self._kf is not None:
            self._kf.correct(self._to_z(box))


class ByteTracker:
    """轻量 ByteTrack：高分框先匹配、低分框补匹配、未匹配轨迹保留 ``buffer`` 帧。"""

    def __init__(self, high_thresh: float = 0.5, low_thresh: float = 0.1,
                 match_iou: float = 0.25, buffer: int = 30):
        self.high_thresh = float(high_thresh)
        self.low_thresh = float(low_thresh)
        self.match_iou = float(match_iou)
        self.buffer = int(buffer)
        self._tracks: list[_Track] = []
        self._next_id = 1

    # 对外：dets = [[x1,y1,x2,y2,score], ...]，返回 [[x1,y1,x2,y2,track_id,score], ...]
    def update(self, dets, frame_index: int = 0) -> list[list[float]]:
        boxes = np.asarray(dets, dtype=np.float64).reshape(-1, 5) if len(dets) else np.zeros((0, 5))
        scores = boxes[:, 4] if len(boxes) else np.zeros((0,))
        high = boxes[scores >= self.high_thresh]
        low = boxes[(scores >= self.low_thresh) & (scores < self.high_thresh)]

        predicted = [t.predict() for t in self._tracks]
        matches, unmatched_tracks, unmatched_high = self._greedy(predicted, high)
        results: list[list[float]] = []
        for ti, di in matches:
            track = self._tracks[ti]
            track.update(high[di])
            results.append([*track.box.tolist(), float(track.tid), float(high[di, 4])])

        # 低分框只用于延续已确认轨迹
        rest_idx = [i for i in unmatched_tracks if self._tracks[i].hits >= 2]
        if rest_idx and len(low):
            pred_rest = [predicted[i] for i in rest_idx]
            m2, _, _ = self._greedy(pred_rest, low)
            for k, dj in m2:
                track = self._tracks[rest_idx[k]]
                track.update(low[dj])
                results.append([*track.box.tolist(), float(track.tid), float(low[dj, 4])])
            matched_set = {rest_idx[k] for k, _ in m2}
            unmatched_tracks = [i for i in unmatched_tracks if i not in matched_set]

        for i in unmatched_high:
            track = _Track(self._next_id, high[i])
            self._next_id += 1
            self._tracks.append(track)
            results.append([*track.box.tolist(), float(track.tid), float(high[i, 4])])
        for i in unmatched_tracks:
            t = self._tracks[i]
            t.state = "lost"
            t.lost += 1
        self._tracks = [t for t in self._tracks if t.lost <= self.buffer]
        return results

    def _greedy(self, predicted: list[np.ndarray], dets: np.ndarray):
        if not predicted or not len(dets):
            return [], list(range(len(predicted))), list(range(len(dets)))
        ious = np.zeros((len(predicted), len(dets)), dtype=np.float64)
        for i, p in enumerate(predicted):
            for j in range(len(dets)):
                ious[i, j] = _iou(p, dets[j, :4])
        matches = []
        used_t, used_d = set(), set()
        order = np.dstack(np.unravel_index(np.argsort(-ious, axis=None), ious.shape))[0]
        for ti, di in order:
            if ti in used_t or di in used_d or ious[ti, di] < self.match_iou:
                break
            used_t.add(ti)
            used_d.add(di)
            matches.append((int(ti), int(di)))
        unmatched_t = [i for i in range(len(predicted)) if i not in used_t]
        unmatched_d = [j for j in range(len(dets)) if j not in used_d]
        return matches, unmatched_t, unmatched_d

    def active_ids(self) -> list[int]:
        return [t.tid for t in self._tracks if t.state == "tracked"]


def selftest() -> tuple[bool, str]:
    """合成序列验证：① 双目标 ID 稳定；② 遮挡 2 帧后重现保持同 ID；③ 超过 buffer 才换号。"""
    tracker = ByteTracker(high_thresh=0.4, low_thresh=0.05, match_iou=0.2)
    ids_motion = []
    try:
        for f in range(8):
            a = [10 + f * 6, 10, 50 + f * 6, 60, 0.9]
            b = [200 - f * 5, 40, 240 - f * 5, 90, 0.85]
            out = tracker.update([a, b], frame_index=f)
            if len(out) != 2:
                return False, f"第 {f} 帧关联数 {len(out)} ≠ 2"
            ids_motion.append(tuple(sorted(int(o[4]) for o in out)))
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"
    first = ids_motion[0]
    if len(set(first)) != 2:
        return False, "首帧 ID 重复"
    if any(ids != first for ids in ids_motion):
        return False, f"ID 发生切换：{ids_motion}"

    try:
        # ② a 在第 2–3 帧消失（只喂 b），第 4 帧重现 → 应回到原 ID
        t2 = ByteTracker(high_thresh=0.4, low_thresh=0.05, match_iou=0.2, buffer=10)
        a0 = [10, 10, 50, 60, 0.9]
        b0 = [200, 40, 240, 90, 0.85]
        base = t2.update([a0, b0], frame_index=0)
        tid_a = int(max(base, key=lambda o: -o[0])[4])
        for f in range(1, 5):
            a = [10 + f * 6, 10 + f * 2, 50 + f * 6, 60 + f * 2, 0.9]
            b = [200 - f * 5, 40, 240 - f * 5, 90, 0.85]
            out = t2.update([b] if f in (2, 3) else [a, b], frame_index=f)
            if f == 4:
                back = [o for o in out if o[0] < 150]
                if not back or int(back[0][4]) != tid_a:
                    return False, f"遮挡 2 帧后重现换了 ID：{tid_a} → {[int(o[4]) for o in back]}"
        # ③ 遮挡超过 buffer：允许换号（符合“久消失即新人”语义）
        t3 = ByteTracker(high_thresh=0.4, low_thresh=0.05, match_iou=0.2, buffer=2)
        t3.update([a0, b0], frame_index=0)
        for f in range(1, 6):
            out3 = t3.update([b0], frame_index=f)
            if not out3:
                return False, f"buffer=2 时 b 轨迹意外消失（f={f}）"
        out4 = t3.update([a0, b0], frame_index=6)
        tid_again = int(min(out4, key=lambda o: o[0])[4])
        if tid_again == tid_a:
            return False, "超过 buffer 仍复用旧 ID（应与“久消失=新人”语义一致）"
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"
    return True, (f"8 帧两目标 ID 稳定 {first}；遮挡 2 帧重现保持 ID {tid_a}；"
                  f"超 buffer 换号 {tid_a}→{tid_again}")
