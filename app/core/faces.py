"""人脸检测与人物聚类。

检测后端：
  1) OpenCV DNN SSD（Models/opencv_faces），输出真实置信度，多人脸更稳；
  2) Haar 级联（cv2 自带），仅在 DNN 模型缺失时降级使用。

聚类：对目标素材按时间抽样若干帧，用人脸区域 HSV 直方图相似度 + 尺寸相似度
把人脸归并成“人物 01/02/03…”，并保存每个人物的人脸缩略图与实际出现时间段。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from .error_log import note_swallowed
from .media import imwrite_unicode, sample_frames
from .paths import MODELS_DIR

FACE_MODEL_DIR = MODELS_DIR / "opencv_faces"
PROTOTXT = FACE_MODEL_DIR / "deploy.prototxt"
CAFFEMODEL = FACE_MODEL_DIR / "res10_300x300_ssd_iter_140000.caffemodel"


@dataclass
class FaceBox:
    x: int
    y: int
    w: int
    h: int
    score: float

    def as_list(self) -> list[int]:
        return [int(self.x), int(self.y), int(self.w), int(self.h)]


class FaceDetector:
    def __init__(self) -> None:
        self.backend = "none"
        self._net = None
        self._haar = None
        self._yunet = None
        
        # 1) 优先 OpenCV DNN SSD
        if PROTOTXT.exists() and CAFFEMODEL.exists():
            try:
                self._net = cv2.dnn.readNetFromCaffe(str(PROTOTXT), str(CAFFEMODEL))
                self.backend = "dnn_ssd"
            except Exception:
                self._net = None
        
        # 2) YuNet（5 关键点，顺序与 ArcFace 模板一致）
        try:
            from cv2 import FaceDetectorYN
            yunet_path = MODELS_DIR / "face_detection_yunet_2023mar.onnx"
            if yunet_path.exists():
                self._yunet = cv2.FaceDetectorYN.create(str(yunet_path), "", (320, 320), 0.6, 0.3, 5000)
                # YuNet 默认输出 5 个关键点（眼睛、鼻尖、嘴 corners），与 ArcFace 模板一致
                self.backend = "yunet"
        except Exception:
            self._yunet = None
        
        # 3) Haar 级联（仅在 DNN 模型缺失时降级）
        if self._net is None:
            xml = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
            if xml.exists():
                self._haar = cv2.CascadeClassifier(str(xml))
                self.backend = "haar"

    @property
    def available(self) -> bool:
        return self.backend != "none"

    def detect(self, frame: np.ndarray, min_score: float = 0.5,
               min_face: int = 32) -> list[FaceBox]:
        if frame is None or frame.size == 0:
            return []
        if self._yunet is not None:
            return self._detect_yunet(frame, min_score, min_face)
        if self._net is not None:
            return self._detect_dnn(frame, min_score, min_face)
        if self._haar is not None:
            return self._detect_haar(frame, min_score, min_face)
        return []

    def _detect_yunet(self, frame: np.ndarray, min_score: float, min_face: int) -> list[FaceBox]:
        import cv2
        h, w = frame.shape[:2]
        # YuNet 需要固定输入尺寸，但我们在内部按比例缩放以保持检测精度
        self._yunet.setInputSize((w, h))
        _, faces = self._yunet.detect(frame)
        if faces is None:
            return []
        out: list[FaceBox] = []
        for f in faces:
            # f 结构: [x, y, w, h, kp1_x, kp1_y, kp2_x, kp2_y, kp3_x, kp3_y, kp4_x, kp4_y, kp5_x, kp5_y, score]
            box = f[:4]
            # 转换为 FaceBox 格式 (x, y, w, h)
            x, y, w, h = float(box[0]), float(box[1]), float(box[2]), float(box[3])
            # 关键点（5×2），与 ArcFace 112×112 模板顺序一致
            lm = f[4:14].reshape(5, 2).astype(np.float32)
            score = float(f[-1])
            out.append(FaceBox(int(x), int(y), int(w), int(h), score))
            # 同时保存关键点以便后续使用（通过 TrackedFace 等中介传递）
            # 这里仅在检测时返回 FaceBox，关键点将在后续跟踪/对齐时提供
        return out

    def _detect_dnn(self, frame: np.ndarray, min_score: float, min_face: int) -> list[FaceBox]:
        boxes = self._forward(frame, min_score, min_face)
        h, w = frame.shape[:2]
        # 大图里的小脸在 300×300 输入下会丢失，用重叠分块补检
        if max(w, h) > 900:
            tw, th = int(w * 0.62) & ~1, int(h * 0.62) & ~1
            for oy in (0, h - th):
                for ox in (0, w - tw):
                    tile = frame[oy:oy + th, ox:ox + tw]
                    for b in self._forward(tile, min_score, min_face):
                        boxes.append(FaceBox(b.x + ox, b.y + oy, b.w, b.h, b.score))
        return _nms(boxes, 0.45)

    def _detect_haar(self, frame: np.ndarray, min_score: float, min_face: int) -> list[FaceBox]:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        rects, weights = [], []
        try:
            rects, weights = self._haar.detectMultiScale3(
                gray, scaleFactor=1.12, minNeighbors=5, minSize=(min_face, min_face),
                outputRejectLevels=True)[:2]
        except Exception:
            rects = self._haar.detectMultiScale(gray, 1.12, 5, minSize=(min_face, min_face))
        out: list[FaceBox] = []
        for i, (x, y, w, h) in enumerate(rects):
            weight = float(weights[i]) if i < len(weights) else 0.0
            score = min(0.99, 0.5 + weight / 200.0) if weight else 0.75
            if score < min_score:
                continue
            out.append(FaceBox(int(x), int(y), int(w), int(h), score))
        return out

    def _forward(self, frame: np.ndarray, min_score: float, min_face: int) -> list[FaceBox]:
        h, w = frame.shape[:2]
        blob = cv2.dnn.blobFromImage(cv2.resize(frame, (300, 300)), 1.0,
                                     (300, 300), (104.0, 177.0, 123.0), False, False)
        self._net.setInput(blob)
        det = self._net.forward()
        out: list[FaceBox] = []
        for i in range(det.shape[2]):
            score = float(det[0, 0, i, 2])
            if score < min_score:
                continue
            box = det[0, 0, i, 3:7] * np.array([w, h, w, h])
            x1, y1, x2, y2 = box.astype(int)
            x1, y1 = max(0, x1), max(0, y1)
            x2, y2 = min(w - 1, x2), min(h - 1, y2)
            bw, bh = x2 - x1, y2 - y1
            if bw < min_face or bh < min_face:
                continue
            out.append(FaceBox(x1, y1, bw, bh, score))
        return out

    def _detect_dnn(self, frame: np.ndarray, min_score: float, min_face: int) -> list[FaceBox]:
        boxes = self._forward(frame, min_score, min_face)
        h, w = frame.shape[:2]
        # 大图里的小脸在 300×300 输入下会丢失，用重叠分块补检
        if max(w, h) > 900:
            tw, th = int(w * 0.62) & ~1, int(h * 0.62) & ~1
            for oy in (0, h - th):
                for ox in (0, w - tw):
                    tile = frame[oy:oy + th, ox:ox + tw]
                    for b in self._forward(tile, min_score, min_face):
                        boxes.append(FaceBox(b.x + ox, b.y + oy, b.w, b.h, b.score))
        return _nms(boxes, 0.45)

    def _forward(self, frame: np.ndarray, min_score: float, min_face: int) -> list[FaceBox]:
        h, w = frame.shape[:2]
        blob = cv2.dnn.blobFromImage(cv2.resize(frame, (300, 300)), 1.0,
                                     (300, 300), (104.0, 177.0, 123.0), False, False)
        self._net.setInput(blob)
        det = self._net.forward()
        out: list[FaceBox] = []
        for i in range(det.shape[2]):
            score = float(det[0, 0, i, 2])
            if score < min_score:
                continue
            box = det[0, 0, i, 3:7] * np.array([w, h, w, h])
            x1, y1, x2, y2 = box.astype(int)
            x1, y1 = max(0, x1), max(0, y1)
            x2, y2 = min(w - 1, x2), min(h - 1, y2)
            bw, bh = x2 - x1, y2 - y1
            if bw < min_face or bh < min_face:
                continue
            out.append(FaceBox(x1, y1, bw, bh, score))
        return out

    def _detect_haar(self, frame: np.ndarray, min_score: float, min_face: int) -> list[FaceBox]:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        rects, weights = [], []
        try:
            rects, weights = self._haar.detectMultiScale3(
                gray, scaleFactor=1.12, minNeighbors=5, minSize=(min_face, min_face),
                outputRejectLevels=True)[:2]
        except Exception:
            rects = self._haar.detectMultiScale(gray, 1.12, 5, minSize=(min_face, min_face))
        out: list[FaceBox] = []
        for i, (x, y, w, h) in enumerate(rects):
            weight = float(weights[i]) if i < len(weights) else 0.0
            score = min(0.99, 0.5 + weight / 200.0) if weight else 0.75
            if score < min_score:
                continue
            out.append(FaceBox(int(x), int(y), int(w), int(h), score))
        return out


@dataclass
class TrackedFace:
    """跟踪帧输出，字段与 swap.DetectedFace 对齐，可直接传给换脸引擎。"""
    box: tuple[float, float, float, float]
    landmark: np.ndarray
    score: float = 0.0
    track_id: int = 0
    held: bool = False           # v6.1：跟踪短暂丢失时保留的历史状态（不应用于换脸贴图）
    # v6.3.0：由 tracking.TrackingStateMachine 回填，旧构造方式（5 个位置参数）不受影响
    track_state: str = ""        # 状态机状态名：TRACKING / RECOVERED / TEMPORARILY_LOST ...
    confidence: float = 0.0      # 状态机维护的跟踪置信度（0 = 未填）

    @property
    def area(self) -> float:
        return self.box[2] * self.box[3]

    @property
    def center(self) -> tuple[float, float]:
        return self.box[0] + self.box[2] / 2, self.box[1] + self.box[3] / 2


class TrackedDetector:
    """关键帧全图检测 + 非关键帧五点光流跟踪。

    设计目的：视频逐帧都做 YuNet 全图推理太贵；关键帧（每 N 帧/场景切换）
    用原检测器，其余帧只用 5 个关键点的 LK 光流预测框和关键点，
    跟踪失败或置信度低时立刻回退到全图检测，避免“跟丢了还硬换”。

    这不是人脸识别模型，不判断身份；身份仍由 ArcFace 向量负责。
    """

    def __init__(self, detect_fn: Callable[[np.ndarray], list], key_every: int = 0,
                 max_missed: int = 2, scene_threshold: float = 28.0,
                 hold_frames: int | None = None,
                 redetect_every: int | None = None,
                 stable_ids: bool | None = None) -> None:
        self.detect_fn = detect_fn
        # P5：默认按 ``bytetrack_enabled`` 用 ByteTrack 给出稳定 track_id；
        # 实时链路的 ID 由 TrackingStateMachine 重新编号（这里的结果会被覆盖），
        # 因此实时链路显式传 False，避免每帧 1–2ms 的无用关联开销。
        self.stable_ids = stable_ids
        # key_every<=0 表示完全自适应：只在场景切换/无轨迹/跟踪失败/
        # 置信度掉到 0.40 以下时重检；>0 时每 N 帧强制全图（可关闭优化回退旧策略）。
        self.key_every = max(0, int(key_every))
        self.max_missed = max(0, int(max_missed))
        self.scene_threshold = float(scene_threshold)
        # v6.1：人脸短暂丢失时保留跟踪状态的最大帧数；画面无人脸时每 N 帧重检一次
        if hold_frames is None or redetect_every is None:
            try:
                from .settings import settings

                if hold_frames is None:
                    hold_frames = int(settings.get("tracking_hold_frames", 6) or 0)
                if redetect_every is None:
                    redetect_every = int(settings.get("tracking_redetect_every", 4) or 4)
            except Exception:
                hold_frames = 6 if hold_frames is None else hold_frames
                redetect_every = 4 if redetect_every is None else redetect_every
        self.hold_frames = max(0, int(hold_frames))
        self.redetect_every = max(1, int(redetect_every))
        self._prev_gray: np.ndarray | None = None
        self._prev_small: np.ndarray | None = None
        self._tracks: list[dict] = []
        self._hold: list[TrackedFace] = []
        self._hold_age = 0
        self._state = "init"            # init | tracking | holding | lost | recovered
        self._frame_idx = 0
        self._last_full = -10**9
        self._empty_scene = False
        self._last_track_missed = 0
        self._bt = None                 # P5：ByteTracker 实例（None=未建/lazy）
        self._bt_seen: set[int] = set() # P5：本实例分配过的轨迹号（统计与探针用）
        self.stats = {"frames": 0, "full_detections": 0, "tracked_frames": 0,
                      "recoveries": 0, "fallbacks": 0, "detect_ms": 0.0,
                      "track_ms": 0.0, "held_frames": 0, "hold_events": 0,
                      "lost_events": 0, "recover_events": 0,
                      "bt_frames": 0, "bt_ms": 0.0, "bt_fallback": 0,
                      "bt_ids": 0}

    @property
    def state(self) -> str:
        """跟踪状态：init / tracking / holding（短暂丢失保持）/ lost / recovered。"""
        return self._state

    def reset(self) -> None:
        """重置轨迹与缓存状态（场景切换时调用），保留配置与累计 stats。"""
        self._prev_gray = None
        self._prev_small = None
        self._tracks = []
        self._hold = []
        self._hold_age = 0
        self._state = "init"
        self._last_full = -10**9
        self._empty_scene = False
        self._last_track_missed = 0
        self._bt = None
        self._bt_seen = set()

    def _id_backend(self):
        """P5：返回用于稳定 ``track_id`` 的 ``ByteTracker``；``None`` = 退回下标。"""
        if self.stable_ids is False:
            return None
        try:
            from .settings import settings

            if not bool(settings.get("bytetrack_enabled", True)):
                return None
        except Exception as exc:
            note_swallowed("app/core/faces.py:_id_backend:settings", exc)
            return None
        if self._bt is not None:
            return self._bt
        try:
            from .tools.adapters import bytetrack as _bt_adapter

            if not _bt_adapter.available():
                self.stats["bt_fallback"] += 1
                return None
            self._bt = _bt_adapter.ByteTracker()
        except Exception as exc:                # 适配器缺失/构造失败：保持原行为
            note_swallowed("app/core/faces.py:_id_backend", exc)
            self.stats["bt_fallback"] += 1
            return None
        return self._bt

    def _track_ids(self, dets: list) -> list[int]:
        """P5：用 ByteTrack 关联给检测结果分配稳定 ``track_id``。

        ``dets`` = ``[(box(x,y,w,h), landmark, score), ...]``（也接受带 ``box/score``
        属性的检测对象）；返回等长 id 列表。未启用 / 适配器不可用 / 关联返回异常时
        退回 ``enumerate`` 下标（与旧行为一致）。
        """
        ids = list(range(len(dets)))
        if not dets:
            return ids
        norm: list[tuple] = []
        for d in dets:
            if isinstance(d, (tuple, list)):
                norm.append((tuple(float(v) for v in d[0]), d[1], float(d[2])))
            else:
                norm.append((tuple(float(v) for v in getattr(d, "box", (0, 0, 0, 0))),
                             np.asarray(getattr(d, "landmark", None), dtype=np.float32),
                             float(getattr(d, "score", 0.0))))
        dets = norm
        bt = self._id_backend()
        if bt is None:
            return ids
        try:
            import time

            rows_in = [[b[0], b[1], b[0] + b[2], b[1] + b[3],
                        max(0.05, min(0.99, float(s)))] for (b, _lm, s) in dets]
            t0 = time.perf_counter()
            rows = bt.update(rows_in, self._frame_idx) or []
            self.stats["bt_ms"] += (time.perf_counter() - t0) * 1000
            self.stats["bt_frames"] += 1
        except Exception as exc:                # 关联失败：本帧退回下标，不影响检测
            note_swallowed("app/core/faces.py:_track_ids", exc)
            self.stats["bt_fallback"] += 1
            return ids
        used: set[int] = set()
        for row in rows:
            if len(row) < 6:
                continue
            rbox = (float(row[0]), float(row[1]),
                    float(row[2]) - float(row[0]), float(row[3]) - float(row[1]))
            best, best_d = -1, 1e9
            for j, (b, _lm, _s) in enumerate(dets):
                if j in used:
                    continue
                d = sum(abs(rbox[k] - float(b[k])) for k in range(4))
                if d < best_d:
                    best, best_d = j, d
            # 轨迹框在 update() 里被 correct 成检测框本身，正常距离≈0；阈值只挡异常
            if best >= 0 and best_d <= 2.0:
                ids[best] = int(row[4])
                used.add(best)
        self._bt_seen.update(int(t) for t in ids)
        self.stats["bt_ids"] = len(self._bt_seen)
        return ids

    def _full(self, frame: np.ndarray, gray: np.ndarray) -> list[TrackedFace]:
        import time
        t0 = time.perf_counter()
        faces = self.detect_fn(frame) or []
        self.stats["detect_ms"] += (time.perf_counter() - t0) * 1000
        self.stats["full_detections"] += 1
        self._last_full = self._frame_idx
        dets: list[tuple] = []
        for f in faces:
            lm = np.asarray(getattr(f, "landmark", None), dtype=np.float32)
            if lm.shape != (5, 2):
                continue
            dets.append((tuple(float(v) for v in f.box), lm,
                         float(getattr(f, "score", 0.0))))
        ids = self._track_ids(dets)
        out: list[TrackedFace] = [TrackedFace(box, lm, score, ids[i])
                                  for i, (box, lm, score) in enumerate(dets)]
        self._tracks = [{"box": list(x.box), "score": x.score, "lm": x.landmark.copy(),
                         "id": x.track_id, "missed": 0} for x in out]
        self._empty_scene = not out
        self._prev_gray = gray
        return out

    def _scene_change(self, gray: np.ndarray) -> bool:
        small = cv2.resize(gray, (64, 36), interpolation=cv2.INTER_AREA).astype(np.float32)
        if self._prev_small is None:
            self._prev_small = small
            return True
        diff = float(np.mean(np.abs(small - self._prev_small)))
        self._prev_small = small
        return diff >= self.scene_threshold

    def _track(self, gray: np.ndarray) -> list[TrackedFace]:
        import time
        self._last_track_missed = 0
        if not self._tracks or self._prev_gray is None:
            return []
        t0 = time.perf_counter()
        prev_pts = np.array([t["lm"].reshape(-1, 2) for t in self._tracks],
                            dtype=np.float32).reshape(-1, 2)
        # 每张脸 5 点，LK 一次算完整批；状态/误差逐点判断
        flow, status, err = cv2.calcOpticalFlowPyrLK(
            self._prev_gray, gray, prev_pts, None,
            winSize=(21, 21), maxLevel=2,
            criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 20, 0.03))
        self.stats["track_ms"] += (time.perf_counter() - t0) * 1000
        if flow is None or status is None:
            return []
        out: list[TrackedFace] = []
        good_tracks: list[dict] = []
        missed = 0
        for i, t in enumerate(self._tracks):
            base = i * 5
            ok = status[base:base + 5].reshape(-1).astype(bool)
            if int(ok.sum()) < 3:
                t["missed"] += 1
                missed += 1
                continue
            lm = flow[base:base + 5].reshape(5, 2).astype(np.float32)
            # 关键点必须跟着脸走；用双眼距离变化估计尺度，避免框随镜头远近漂移
            old_d = float(np.linalg.norm(t["lm"][0] - t["lm"][1])) or 1.0
            new_d = float(np.linalg.norm(lm[0] - lm[1])) or old_d
            scale = min(1.6, max(0.6, new_d / old_d))
            old_box = t["box"]
            old_cx = old_box[0] + old_box[2] / 2
            old_cy = old_box[1] + old_box[3] / 2
            shift = lm.mean(axis=0) - t["lm"].mean(axis=0)
            bw, bh = old_box[2] * scale, old_box[3] * scale
            cx, cy = old_cx + float(shift[0]), old_cy + float(shift[1])
            box = (cx - bw / 2, cy - bh / 2, bw, bh)
            score = min(0.99, max(0.35, float(t["score"]) * 0.92))
            face = TrackedFace(tuple(float(v) for v in box), lm, score, int(t["id"]))
            out.append(face)
            t.update(box=list(box), score=score, lm=lm, missed=0)
            good_tracks.append(t)
        self._tracks = good_tracks
        self._last_track_missed = missed
        self.stats["tracked_frames"] += 1
        return out

    def _held_faces(self) -> list[TrackedFace]:
        """把最近一次有效结果包装成 held 副本（置信度略降，不参与换脸贴图）。"""
        out: list[TrackedFace] = []
        for f in self._hold:
            out.append(TrackedFace(tuple(f.box), np.array(f.landmark, dtype=np.float32,
                                                          copy=True),
                                   max(0.30, float(f.score) * 0.9),
                                   int(f.track_id), True))
        return out

    def _after(self, faces: list[TrackedFace]) -> list[TrackedFace]:
        """统一维护跟踪状态机与短暂保持队列（v6.1）。"""
        if faces:
            self._hold = [TrackedFace(tuple(f.box),
                                      np.array(f.landmark, dtype=np.float32, copy=True),
                                      float(f.score), int(f.track_id), False)
                          for f in faces]
            self._hold_age = 0
            self._empty_scene = False
            if self._state in ("holding", "lost"):
                self._state = "recovered"
                self.stats["recover_events"] += 1
            elif self._state != "recovered":
                self._state = "tracking"
            return faces
        if self._hold and self.hold_frames > 0 and self._hold_age < self.hold_frames:
            if self._state != "holding":
                self.stats["hold_events"] += 1
            self._state = "holding"
            self._hold_age += 1
            self._empty_scene = True
            self.stats["held_frames"] += 1
            return self._held_faces()
        if self._state != "lost":
            self.stats["lost_events"] += 1
        self._state = "lost"
        self._hold = []
        self._empty_scene = True
        return []

    def detect(self, frame: np.ndarray, gray: np.ndarray | None = None) -> list[TrackedFace]:
        """返回当前帧人脸；关键帧走全图检测，其余帧走光流跟踪。

        ``gray`` 可由调用方传入已算好的灰度图：实时链路每帧都要用灰度图做场景
        切换检测，这里再算一次纯属重复，CPU 上每帧能省 1–2ms。

        v6.1 状态机：一次检测失败不会立刻清空全部人脸数据，而是在 ``hold_frames``
        内保留历史跟踪状态（标记 ``held=True``）；画面无人脸时仍每
        ``redetect_every`` 帧强制全图重检一次，避免“人脸消失后一直无法恢复”。
        """
        self._frame_idx += 1
        self.stats["frames"] += 1
        if gray is None:
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        scene = self._scene_change(gray)
        if scene:
            self._empty_scene = False
            self._hold = []
            self._hold_age = 0
            self._state = "init"
        if self._empty_scene and not scene:
            self._prev_gray = gray
            if self._frame_idx - self._last_full >= self.redetect_every:
                # 周期重检：即使画面与上一帧差异不大，也要尝试恢复人脸
                self.stats["recoveries"] += 1
                return self._after(self._full(frame, gray))
            if self._hold and self.hold_frames > 0 and self._hold_age < self.hold_frames:
                self._state = "holding"
                self._hold_age += 1
                self.stats["held_frames"] += 1
                return self._held_faces()
            if self._state != "lost":
                self.stats["lost_events"] += 1
                self._state = "lost"
            return []
        # 自适应关键帧：场景切换、首帧、没有可跟踪轨迹时才全图；稳定跟踪时
        # 由下面的低置信度/跟踪失败分支即时重检，而不是固定帧数强制重检。
        # key_every>0 是显式回退：每 N 帧无条件全图，供关闭自适应优化时使用。
        force = (self._prev_gray is None or scene or self._last_full < 0
                 or (self.key_every > 0
                     and self._frame_idx - self._last_full >= self.key_every))
        if force:
            return self._after(self._full(frame, gray))
        faces = self._track(gray)
        if not faces or self._last_track_missed:
            # 跟踪整体失败或任何一张脸丢失（遮挡/快速运动）：立即全图检测，
            # 不能只保留“还跟得住”的脸而丢掉其他人，质量优先。
            self.stats["recoveries"] += 1
            return self._after(self._full(frame, gray))
        if any(f.score < 0.40 for f in faces):
            # 关键点漂移导致置信度掉下阈值：以全图检测重新锚定
            self.stats["recoveries"] += 1
            return self._after(self._full(frame, gray))
        self._prev_gray = gray
        return self._after(faces)


def _nms(boxes: list[FaceBox], thr: float) -> list[FaceBox]:
    if not boxes:
        return []
    rects = [[b.x, b.y, b.w, b.h] for b in boxes]
    scores = [b.score for b in boxes]
    idxs = cv2.dnn.NMSBoxes(rects, scores, 0.35, thr)
    if len(idxs) == 0:
        return boxes
    return [boxes[int(i)] for i in np.array(idxs).flatten()]


def _descriptor(frame: np.ndarray, b: FaceBox) -> np.ndarray:
    h, w = frame.shape[:2]
    x1, y1 = max(0, b.x), max(0, b.y)
    x2, y2 = min(w, b.x + b.w), min(h, b.y + b.h)
    crop = frame[y1:y2, x1:x2]
    if crop.size == 0:
        return np.zeros((16, 8), np.float32)
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1], None, [16, 8], [0, 180, 0, 256])
    cv2.normalize(hist, hist, 0, 1, cv2.NORM_MINMAX)
    return hist


def _hist_sim(a: np.ndarray, b: np.ndarray) -> float:
    try:
        return float(cv2.compareHist(a, b, cv2.HISTCMP_CORREL))
    except Exception:
        return 0.0


def _iou(a: list[int], b: list[int]) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    x1, y1 = max(ax, bx), max(ay, by)
    x2, y2 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    union = aw * ah + bw * bh - inter
    return inter / union if union else 0.0


def _save_face_crop(frame: np.ndarray, b: FaceBox, dst: Path, size: int = 160) -> str | None:
    h, w = frame.shape[:2]
    m = int(max(b.w, b.h) * 0.35)
    x1, y1 = max(0, b.x - m), max(0, b.y - m)
    x2, y2 = min(w, b.x + b.w + m), min(h, b.y + b.h + m)
    crop = frame[y1:y2, x1:x2]
    if crop.size == 0:
        return None
    crop = cv2.resize(crop, (size, size), interpolation=cv2.INTER_AREA)
    dst.parent.mkdir(parents=True, exist_ok=True)
    imwrite_unicode(dst, crop, quality=92)
    return str(dst)


# 来源照片统一裁剪成竖版大头照（720×1080，2:3），界面上只呈现这一张
HEADSHOT_SIZE = (720, 1080)


def _crop_padded(frame: np.ndarray, x1: int, y1: int, x2: int, y2: int) -> np.ndarray | None:
    """按矩形取块；越界部分用边缘像素补齐，保证比例不变、不会变形。"""
    h, w = frame.shape[:2]
    left, top = max(0, -x1), max(0, -y1)
    right, bottom = max(0, x2 - w), max(0, y2 - h)
    cx1, cy1 = max(0, x1), max(0, y1)
    cx2, cy2 = min(w, x2), min(h, y2)
    if cx2 <= cx1 or cy2 <= cy1:
        return None
    crop = frame[cy1:cy2, cx1:cx2]
    if left or top or right or bottom:
        crop = cv2.copyMakeBorder(crop, top, bottom, left, right,
                                  cv2.BORDER_REPLICATE)
    return crop


def headshot(frame: np.ndarray, box: "FaceBox | list | tuple",
             size: tuple[int, int] = HEADSHOT_SIZE,
             head_margin: float = 0.45, shoulder: float = 0.75) -> np.ndarray | None:
    """按人脸框裁出一张竖版大头照：上方留头顶、下方带少量肩部。

    宽度由「固定比例」反推，所以不管原图是横图还是竖图，结果都是同一规格；
    人脸靠近画面边缘时会用边缘像素补齐，不会出现拉伸或空黑块。
    """
    if frame is None or getattr(frame, "size", 0) == 0:
        return None
    if isinstance(box, FaceBox):
        bx, by, bw, bh = box.x, box.y, box.w, box.h
    else:
        try:
            bx, by, bw, bh = [float(v) for v in list(box)[:4]]
        except Exception:
            return None
    if bw < 4 or bh < 4:
        return None
    out_w, out_h = max(2, int(size[0])), max(2, int(size[1]))
    ratio = out_w / float(out_h)
    face_h = float(bh)
    span_h = face_h * (1.0 + head_margin + shoulder)
    span_w = span_h * ratio
    centre_x = bx + float(bw) * 0.5
    x1 = int(round(centre_x - span_w / 2))
    y1 = int(round(by - face_h * head_margin))
    crop = _crop_padded(frame, x1, y1, x1 + int(round(span_w)), y1 + int(round(span_h)))
    if crop is None or crop.size == 0:
        return None
    interp = cv2.INTER_AREA if crop.shape[1] > out_w else cv2.INTER_LINEAR
    return cv2.resize(crop, (out_w, out_h), interpolation=interp)


def save_headshot(frame: np.ndarray, box: "FaceBox | list | tuple", dst: str | Path,
                  size: tuple[int, int] = HEADSHOT_SIZE) -> str | None:
    """把人脸裁成大头照并存盘（中文路径安全）。"""
    crop = headshot(frame, box, size)
    if crop is None:
        return None
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not imwrite_unicode(dst, crop, quality=92):
        return None
    return str(dst)


def best_face(faces: list[dict] | None) -> dict | None:
    """从识别结果里挑一张「最大且清晰」的脸，用于界面唯一大头照与换脸身份。"""
    best, best_score = None, -1.0
    for f in faces or []:
        try:
            x, y, w, h = [float(v) for v in (f.get("bbox") or [0, 0, 0, 0])[:4]]
        except Exception:
            continue
        area = max(0.0, w) * max(0.0, h)
        if area <= 0:
            continue
        score = area * max(0.05, float(f.get("score") or 0.0))
        if score > best_score:
            best, best_score = f, score
    return best


def analyze_target(path: str | Path, out_dir: str | Path,
                   detector: FaceDetector | None = None,
                   threshold: float = 0.5,
                   samples: int = 12,
                   progress: Callable[[int, int], None] | None = None) -> dict:
    """扫描目标素材，返回 {"persons": [...], "backend": ..., "samples": n}。

    每个人物：pid / label / bbox / score / samples / times / thumb
    """
    det = detector or FaceDetector()
    out_dir = Path(out_dir)
    frames = sample_frames(path, samples)
    persons: list[dict] = []
    total = len(frames)

    for i, (ts, frame) in enumerate(frames):
        if progress:
            progress(i + 1, total)
        if frame is None:
            continue
        for b in det.detect(frame, min_score=threshold):
            desc = _descriptor(frame, b)
            best, best_score = None, 0.0
            cx, cy = b.x + b.w / 2, b.y + b.h / 2
            for p in persons:
                if p.get("_frame") == i:      # 同一帧里不可能出现同一个人两次
                    continue
                sim = _hist_sim(desc, p["_hist"])
                size_ratio = min(b.w, p["bbox"][2]) / max(b.w, p["bbox"][2], 1)
                px, py = p["bbox"][0] + p["bbox"][2] / 2, p["bbox"][1] + p["bbox"][3] / 2
                dist = ((cx - px) ** 2 + (cy - py) ** 2) ** 0.5
                near = dist < max(1.2, 1.6 * max(b.w, b.h))
                overlap = _iou(b.as_list(), p["bbox"])
                if sim > 0.40 and size_ratio > 0.6 and (near or overlap > 0.25):
                    score = sim * 0.7 + size_ratio * 0.15 + (0.15 if near else 0.0)
                    if score > best_score:
                        best, best_score = p, score
            if best is None:
                pid = len(persons) + 1
                person = {"pid": pid, "label": f"人物 {pid:02d}",
                          "bbox": b.as_list(), "score": round(b.score, 3),
                          "samples": 1, "times": [[round(ts, 2), round(ts, 2)]],
                          "_hist": desc, "_best_score": b.score,
                          "_best_frame": i, "_frame": i}
                persons.append(person)
            else:
                best["samples"] += 1
                best["_frame"] = i
                t0, t1 = best["times"][-1]
                if abs(ts - t1) <= 1.2:
                    best["times"][-1] = [t0, round(ts, 2)]
                else:
                    best["times"].append([round(ts, 2), round(ts, 2)])
                if b.score > best["_best_score"]:
                    best["bbox"] = b.as_list()
                    best["_best_score"] = b.score
                    best["_best_frame"] = i
                    best["score"] = round(b.score, 3)

    # 用每个人物最佳帧保存缩略图
    for p in persons:
        fb = FaceBox(*p["bbox"], p["score"])
        idx = min(max(0, p.get("_best_frame", 0)), max(0, len(frames) - 1))
        thumb = _save_face_crop(frames[idx][1], fb, out_dir / f"face_{p['pid']:02d}.jpg")
        p["thumb"] = thumb or ""
        p.pop("_hist", None)
        p.pop("_best_score", None)
        p.pop("_best_frame", None)
        p.pop("_frame", None)
        p["times"] = [[round(a, 2), round(b, 2)] for a, b in p["times"]]

    return {"persons": persons, "backend": det.backend, "samples": total}


def headshot_from_image(frame: np.ndarray, box=None, detector: "FaceDetector | None" = None,
                        size: tuple[int, int] = HEADSHOT_SIZE, max_side: int = 1600,
                        min_score: float = 0.5) -> tuple[np.ndarray | None, bool]:
    """界面用：把一张照片变成「一张大头照」。

    大图先缩小再识别/裁剪，避免界面线程被 4K 照片卡住；返回（大头照, 是否有人脸）。
    box 命中时直接用该人脸，否则现场检测并取最大的一张脸。
    """
    if frame is None or getattr(frame, "size", 0) == 0:
        return None, False
    h, w = frame.shape[:2]
    scale = 1.0
    if max_side and max(h, w) > max_side:
        scale = max_side / float(max(h, w))
        frame = cv2.resize(frame, (max(2, int(w * scale)), max(2, int(h * scale))),
                           interpolation=cv2.INTER_AREA)
    if box:
        try:
            scaled = [float(v) * scale for v in list(box)[:4]]
        except Exception:
            scaled = None
        if scaled:
            crop = headshot(frame, scaled, size)
            if crop is not None:
                return crop, True
    det = detector if detector is not None else FaceDetector()
    try:
        boxes = det.detect(frame, min_score=min_score)
    except Exception:
        boxes = []
    if not boxes:
        return None, False
    best = max(boxes, key=lambda b: float(b.w) * float(b.h))
    return headshot(frame, best, size), True


def analyze_source(path: str | Path, out_dir: str | Path,
                   detector: FaceDetector | None = None,
                   threshold: float = 0.5) -> list[dict]:
    """单张来源照片的人脸识别（通常只需要 1 张脸）。

    每张脸额外保存一张竖版大头照（portrait），界面上只呈现最大且最清晰的那一张，
    不再把整张原图当成来源缩略图。
    """
    det = detector or FaceDetector()
    img = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return []
    out_dir = Path(out_dir)
    faces: list[dict] = []
    for i, b in enumerate(det.detect(img, min_score=threshold), start=1):
        thumb = _save_face_crop(img, b, out_dir / f"source_face_{i:02d}.jpg", 256)
        portrait = save_headshot(img, b, out_dir / f"source_headshot_{i:02d}.jpg")
        faces.append({"index": i, "bbox": b.as_list(), "score": round(b.score, 3),
                      "area": int(b.w) * int(b.h),
                      "thumb": thumb or "", "portrait": portrait or ""})
    return faces
