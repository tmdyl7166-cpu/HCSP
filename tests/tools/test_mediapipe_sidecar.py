"""P1 契约测试：MediaPipe Sidecar 启动命令解析 / 时间戳 / 应答换算 / CodeFormer 登记桥。

只验证“纯逻辑与接口换算”，真实子进程与真实模型推理由
``.tmp`` 验收脚本 + OPERATION_LOG 证据承担，不在这里用假模型冒充。
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np

from app.core import mediapipe_sidecar, landmarker
from app.core.tools import tool_model_bridge
from app.core.tools.tool_manifest import get as get_tool


class TestWorkerResolution(unittest.TestCase):
    def test_worker_launch_prefers_exe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "MediaPipeWorker.exe").write_bytes(b"stub")
            (d / "worker.py").write_text("print('x')", encoding="utf-8")
            old = mediapipe_sidecar.WORKER_NAME
            mediapipe_sidecar.WORKER_NAME = d.name
            try:
                cmd = mediapipe_sidecar.worker_launch(Path("m.task"))
            finally:
                mediapipe_sidecar.WORKER_NAME = old
            self.assertIsNone(cmd, "目录名不是 MediaPipeWorker 时不应被当成组件")
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / mediapipe_sidecar.WORKER_NAME).mkdir()
            (d / mediapipe_sidecar.WORKER_NAME / "MediaPipeWorker.exe").write_bytes(b"stub")
            import os
            env = os.environ.get("HCSP_MEDIAPIPE_WORKER")
            os.environ["HCSP_MEDIAPIPE_WORKER"] = str(d / mediapipe_sidecar.WORKER_NAME)
            try:
                cmd = mediapipe_sidecar.worker_launch(Path("m.task"))
            finally:
                if env is None:
                    os.environ.pop("HCSP_MEDIAPIPE_WORKER", None)
                else:
                    os.environ["HCSP_MEDIAPIPE_WORKER"] = env
            self.assertIsNotNone(cmd)
            self.assertTrue(cmd[0].endswith("MediaPipeWorker.exe"))
            self.assertEqual(cmd[1:], ["--model", "m.task"])

    def test_launch_none_when_empty_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "MediaPipeWorker"
            d.mkdir()
            import os
            os.environ["HCSP_MEDIAPIPE_WORKER"] = str(d)
            try:
                self.assertIsNone(mediapipe_sidecar.worker_launch(Path("m.task")))
            finally:
                os.environ.pop("HCSP_MEDIAPIPE_WORKER", None)


class TestSidecarBackend(unittest.TestCase):
    def test_timestamp_strictly_increasing(self) -> None:
        be = landmarker._SidecarBackend()
        ts = [be.next_ts() for _ in range(5)]
        self.assertTrue(all(b > a for a, b in zip(ts, ts[1:])))

    def test_normalized_landmarks_converted_to_pixels(self) -> None:
        class Stub:
            def detect(self, frame):
                pts = [[0.5, 0.5, 0.0]] * 478
                return {"ok": True, "faces": [{"landmarks": pts,
                                               "blendshapes": {"jawOpen": 0.4,
                                                               "mouthSmileLeft": 0.2}}],
                        "ms": 1.0}

        frame = np.zeros((480, 640, 3), np.uint8)
        got = landmarker._analyze_mediapipe(Stub(), frame)
        self.assertIsNotNone(got)
        self.assertEqual(got["backend"], "mediapipe-sidecar")
        self.assertEqual(got["landmark_count"], 478)
        self.assertTrue(got["landmarks_3d"])
        self.assertAlmostEqual(got["landmarks"][0][0], 320.0, places=1)
        self.assertAlmostEqual(got["landmarks"][0][1], 240.0, places=1)
        self.assertGreater(got["blendshapes"]["jawOpen"], 0.39)
        self.assertGreater(got["expression"]["smile"], 0.09)  # 只给了左嘴角 0.2，均值约 0.1

    def test_short_landmarks_rejected(self) -> None:
        class Stub:
            def detect(self, frame):
                return {"ok": True, "faces": [{"landmarks": [[0.1, 0.1, 0.0]] * 5}]}

        got = landmarker._analyze_mediapipe(Stub(), np.zeros((100, 100, 3), np.uint8))
        self.assertIsNone(got)


class TestCodeFormerBridge(unittest.TestCase):
    def test_spec_declares_restore_family(self) -> None:
        spec = get_tool("codeformer")
        self.assertEqual(spec.model_key, "gfpgan")
        self.assertEqual(spec.model_family, "codeformer")
        self.assertTrue(spec.unlock_setting)

    def test_active_for_shape(self) -> None:
        info = tool_model_bridge.active_for("codeformer")
        self.assertTrue(info["supported"])
        self.assertIn("registered", info)
        self.assertEqual(info["version"], get_tool("codeformer").model_version)

    def test_unsupported_tool(self) -> None:
        self.assertFalse(tool_model_bridge.active_for("pyramid_blender")["supported"])


if __name__ == "__main__":
    unittest.main()
