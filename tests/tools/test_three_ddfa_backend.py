"""P6 契约测试：3DDFA 参数还原/顶点重建/姿态解算 + 调度侧三维姿态接入与回退。

真实权重推理与真实换脸链路证据由 ``tools/verification/p6_3ddfa_check.py`` 承担；
本文件锁定“12+40+10 参数布局、BFM 键语义、Euler 解算、3D 姿态优先与 2D 回退”。
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from app.ai import assistant as assistant_mod
from app.core import scheduler as scheduler_mod
from app.core.tools import tool_paths
from app.core.tools.adapters import three_ddfa as ddfa


def _rot(pitch: float, yaw: float, roll: float) -> np.ndarray:
    """按 (pitch=X, yaw=Y, roll=Z) 构造旋转矩阵（角度制）。"""
    p, y, r = np.radians([pitch, yaw, roll])
    rx = np.array([[1, 0, 0], [0, np.cos(p), -np.sin(p)], [0, np.sin(p), np.cos(p)]])
    ry = np.array([[np.cos(y), 0, np.sin(y)], [0, 1, 0], [-np.sin(y), 0, np.cos(y)]])
    rz = np.array([[np.cos(r), -np.sin(r), 0], [np.sin(r), np.cos(r), 0], [0, 0, 1]])
    return rz @ ry @ rx          # 与 pose_angles 的 ZYX 解算顺序一致


def _params(rot: np.ndarray, offset=(0.0, 0.0, 0.0), shp=None, exp=None) -> np.ndarray:
    pose = np.hstack([rot, np.asarray(offset, np.float64).reshape(3, 1)])
    p = np.zeros(62, np.float64)
    p[:12] = pose.ravel()
    if shp is not None:
        p[12:12 + len(shp)] = shp
    if exp is not None:
        p[52:52 + len(exp)] = exp
    return p.astype(np.float32)


class _TempBfm:
    """造一份与官方同布局的 BFM npz（u=(3N,1) / w_shp=(3N,40) / w_exp=(3N,10)）。"""

    def __init__(self, n: int = 4) -> None:
        self.n = n

    def __enter__(self) -> Path:
        self._dir = tempfile.TemporaryDirectory()
        path = Path(self._dir.name) / "bfm_noneck_v3.npz"
        rng = np.random.default_rng(7)
        u = np.full((self.n * 3, 1), 1000.0, np.float32)
        w_shp = np.zeros((self.n * 3, 40), np.float32)
        w_exp = np.zeros((self.n * 3, 10), np.float32)
        w_shp[:, 0] = rng.normal(0, 1e-4, self.n * 3)     # 真实量级的小系数基
        w_exp[:, 0] = rng.normal(0, 1e-4, self.n * 3)
        np.savez(path, u=u, w_shp=w_shp, w_exp=w_exp,
                 tri=np.zeros((3, 1), np.int32), keypoints=np.zeros(204, np.int32))
        return path

    def __exit__(self, *exc) -> None:
        self._dir.cleanup()


class ParamLayoutTest(unittest.TestCase):
    def test_pose_first_12_then_40_then_10(self) -> None:
        rot = _rot(6.0, 18.0, -3.0)
        p = _params(rot, offset=(50.0, 60.0, -70.0), shp=np.arange(40), exp=np.arange(10))
        pose = p[:12].reshape(3, 4)
        np.testing.assert_allclose(pose[:, :3], rot, atol=1e-6)
        np.testing.assert_allclose(pose[:, 3], (50.0, 60.0, -70.0), atol=1e-6)
        np.testing.assert_allclose(p[12:52], np.arange(40), atol=1e-6)
        np.testing.assert_allclose(p[52:62], np.arange(10), atol=1e-6)

    def test_dirs_matrix_accepts_3n_k_and_n_3_k(self) -> None:
        flat = np.arange(12, dtype=np.float32).reshape(6, 2)     # (3N,2) 直通
        np.testing.assert_allclose(ddfa._dirs_matrix(flat, 6), flat)
        n3k = np.arange(12, dtype=np.float32).reshape(2, 3, 2)   # (N,3,k)
        np.testing.assert_allclose(ddfa._dirs_matrix(n3k, 6), flat)
        one_d = np.arange(6, dtype=np.float32)
        np.testing.assert_allclose(ddfa._dirs_matrix(one_d, 6), one_d.reshape(6, 1))

    def test_stats_pick_mean_std_and_reject_zero_std(self) -> None:
        class _NPZ(dict):
            @property
            def files(self):
                return list(self.keys())

        mean = np.arange(62, dtype=np.float32)
        std = np.full(62, 2.0, np.float32)
        got = ddfa._stats_from(_NPZ({"mean": mean, "std": std}))
        self.assertIsNotNone(got)
        np.testing.assert_allclose(got[0], mean)
        np.testing.assert_allclose(got[1], std)
        self.assertIsNone(ddfa._stats_from(_NPZ({"mean": mean,
                                                 "std": np.zeros(62, np.float32)})))
        self.assertIsNone(ddfa._stats_from(_NPZ({"mean": mean})))


class PoseAnglesTest(unittest.TestCase):
    def test_recovers_yaw_pitch_roll(self) -> None:
        for pitch, yaw, roll in ((0, 0, 0), (8, 25, -6), (-12, -30, 15), (20, 5, 0)):
            got = ddfa.pose_angles(_params(_rot(pitch, yaw, roll)))
            self.assertAlmostEqual(got[0], pitch, delta=0.6, msg=f"pitch {pitch}")
            self.assertAlmostEqual(got[1], yaw, delta=0.6, msg=f"yaw {yaw}")
            self.assertAlmostEqual(got[2], roll, delta=0.6, msg=f"roll {roll}")

    def test_scale_invariance_keeps_angles(self) -> None:
        rot = _rot(4.0, 21.0, -5.0)
        scaled = _params(rot * 4e-4)
        got = ddfa.pose_angles(scaled)
        self.assertAlmostEqual(got[1], 21.0, delta=0.6)
        self.assertAlmostEqual(got[0], 4.0, delta=0.6)

    def test_short_params_raise(self) -> None:
        with self.assertRaises(ValueError):
            ddfa.pose_angles(np.zeros(9, np.float32))


class VerticesTest(unittest.TestCase):
    def test_rebuild_uses_u_w_shp_w_exp(self) -> None:
        with _TempBfm(n=4) as path:
            rot = np.eye(3) * 4e-4
            p = _params(rot, offset=(50.0, 60.0, -70.0), shp=np.zeros(40), exp=np.zeros(10))
            with mock.patch.object(ddfa, "bfm_file", return_value=path):
                v = ddfa.vertices(p)
        self.assertEqual(v.shape, (4, 3))
        # 形状/表情系数为 0（系数均值即 u），顶点应等于 R @ u + offset
        np.testing.assert_allclose(
            v, np.full((4, 3), 1000.0) * 4e-4 + np.array([50.0, 60.0, -70.0]), atol=1e-3)

    def test_shape_and_exp_coefficients_move_vertices(self) -> None:
        p0 = _params(np.eye(3) * 4e-4, shp=np.zeros(40), exp=np.zeros(10))
        p1 = _params(np.eye(3) * 4e-4, shp=np.full(40, 1.0), exp=np.zeros(10))
        with _TempBfm(n=4) as path, mock.patch.object(ddfa, "bfm_file", return_value=path):
            v0, v1 = ddfa.vertices(p0), ddfa.vertices(p1)
        self.assertGreater(float(np.abs(v1 - v0).max()), 0.0)

    def test_missing_bfm_raises_not_ready(self) -> None:
        with mock.patch.object(ddfa, "bfm_file", return_value=None):
            with self.assertRaises(ddfa.ToolNotReady):
                ddfa.vertices(_params(np.eye(3)))


class CropFaceTest(unittest.TestCase):
    def test_square_crop_with_padding_inside_frame(self) -> None:
        frame = np.zeros((400, 600, 3), np.uint8)
        out = ddfa.crop_face(frame, (200, 150, 90, 120), pad=0.35, size=120)
        self.assertEqual(out.shape, (120, 120, 3))

    def test_out_of_frame_box_is_replicated(self) -> None:
        frame = np.full((300, 300, 3), 128, np.uint8)
        out = ddfa.crop_face(frame, (-40, -30, 120, 120), pad=0.35, size=120)
        self.assertEqual(out.shape, (120, 120, 3))
        self.assertEqual(int(out.min()), 128)

    def test_empty_input_raises(self) -> None:
        with self.assertRaises(ValueError):
            ddfa.crop_face(np.zeros((0, 0, 3), np.uint8), (0, 0, 10, 10))


class AvailabilityTest(unittest.TestCase):
    def test_unavailable_without_ready_state(self) -> None:
        with mock.patch.object(ddfa, "tool_ready", return_value=False):
            self.assertFalse(ddfa.available())
        # 无权重时 predict_params 必须抛 ToolNotReady，不能静默返回假参数
        old_sess = ddfa._SESS
        try:
            ddfa._SESS = None
            with mock.patch.object(ddfa, "model_path", return_value=None):
                with self.assertRaises(ddfa.ToolNotReady):
                    ddfa.predict_params(np.zeros((120, 120, 3), np.uint8))
        finally:
            ddfa._SESS = old_sess

    def test_real_inference_semantics(self) -> None:
        if not ddfa.available():
            self.skipTest("3DDFA 未安装/未 READY，真实推理由验证据脚本按安装状态判定")
        ok, msg = ddfa.selftest()
        self.assertTrue(ok, msg)
        frame, box = ddfa._probe_face()
        self.assertIsNotNone(frame)
        params = ddfa.predict_params(ddfa.crop_face(frame, box))
        self.assertEqual(params.shape, (62,))
        self.assertTrue(np.all(np.isfinite(params)))
        vertices = ddfa.vertices(params)
        self.assertEqual(vertices.shape, (38365, 3))
        self.assertTrue(np.all(np.isfinite(vertices)))


class SchedulerPoseTest(unittest.TestCase):
    def _decide(self, **ctx_extra):
        ctx = {"width": 600, "height": 400, "faces": 1, "min_face": 90.0,
               "sharpness": 50.0, "source_sharpness": 50.0}
        ctx.update(ctx_extra)
        return scheduler_mod.decide(ctx, mode="offline")

    def test_side_face_detected_by_3d_yaw(self) -> None:
        plan = self._decide(pose3d_available=True, yaw3d=25.0, pose_score=0.0)
        dec = plan.get("landmarker")
        self.assertTrue(dec.run)
        self.assertIn("3DDFA", dec.reason)
        self.assertIn("25.0", dec.reason)
        self.assertEqual(dec.params["pose_source"], "3ddfa")
        self.assertIn("回退 MediaPipe", dec.fallback)

    def test_frontal_by_3d_yaw(self) -> None:
        plan = self._decide(pose3d_available=True, yaw3d=3.0, pose_score=0.0)
        dec = plan.get("landmarker")
        self.assertNotIn("侧脸", dec.reason)
        self.assertEqual(dec.params["pose_source"], "3ddfa")

    def test_2d_fallback_keeps_legacy_threshold(self) -> None:
        # 3DDFA 不可用：沿用 2D 口径 |yaw|>12 或 pose_score>0.25
        legacy_side = self._decide(yaw=13.0, pose_score=0.0).get("landmarker")
        legacy_front = self._decide(yaw=6.0, pose_score=0.1).get("landmarker")
        legacy_score = self._decide(yaw=0.0, pose_score=0.3).get("landmarker")
        self.assertIn("侧脸", legacy_side.reason)
        self.assertEqual(legacy_side.params["pose_source"], "2d_landmark")
        self.assertNotIn("侧脸", legacy_front.reason)
        self.assertIn("侧脸", legacy_score.reason)

    def test_3d_pose_overrides_2d_yaw(self) -> None:
        # 2D yaw 很大但 3D 判定正脸：以三维姿态为准（记录来源）
        dec = self._decide(pose3d_available=True, yaw3d=4.0, yaw=30.0, pose_score=0.0)
        dec = dec.get("landmarker")
        self.assertNotIn("侧脸", dec.reason)
        self.assertEqual(dec.params["pose_source"], "3ddfa")


class PrepareSchedulePoseTest(unittest.TestCase):
    def test_pose3d_sets_ctx_and_report(self) -> None:
        img = np.zeros((240, 240, 3), np.uint8)
        det = {"count": 1, "faces": [{"box": [60, 50, 120, 120], "landmark": None}]}
        with mock.patch.object(assistant_mod, "_pose3d",
                               return_value={"pitch": 2.0, "yaw": 21.0, "roll": -4.0}):
            report, _region, plan = assistant_mod._prepare_schedule(
                img, det, {"sharpness": 40.0, "tips": []},
                assistant_mod.MaterialFacts(kind="image", min_face=120.0, sharpness=40.0), False)
        self.assertEqual(report.get("pose3d", {}).get("yaw"), 21.0)
        dec = plan.get("landmarker")
        self.assertEqual(dec.params["pose_source"], "3ddfa")
        self.assertIn("侧脸", dec.reason)

    def test_pose3d_failure_falls_back_to_2d(self) -> None:
        img = np.zeros((240, 240, 3), np.uint8)
        det = {"count": 1, "faces": [{"box": [60, 50, 120, 120], "landmark": None}]}
        with mock.patch.object(assistant_mod, "_pose3d", return_value=None):
            report, _region, plan = assistant_mod._prepare_schedule(
                img, det, {"sharpness": 40.0, "tips": []},
                assistant_mod.MaterialFacts(kind="image", min_face=120.0, sharpness=40.0), False)
        self.assertNotIn("pose3d", report)
        self.assertEqual(plan.get("landmarker").params["pose_source"], "2d_landmark")

    def test_pose3d_helper_swallows_errors(self) -> None:
        img = np.zeros((240, 240, 3), np.uint8)
        with mock.patch.object(ddfa, "available", return_value=False):
            self.assertIsNone(assistant_mod._pose3d(img, (10, 10, 100, 100)))
        with mock.patch.object(ddfa, "available", return_value=True), \
                mock.patch.object(ddfa, "predict_params", side_effect=RuntimeError("boom")):
            self.assertIsNone(assistant_mod._pose3d(img, (10, 10, 100, 100)))
        self.assertIsNone(assistant_mod._pose3d(img, None))


class AssetSpecTest(unittest.TestCase):
    def test_lock_and_files_declared(self) -> None:
        from app.core.tools.tool_manifest import get as get_spec
        spec = get_spec("three_ddfa")
        self.assertIsNotNone(spec)
        self.assertTrue(spec.auto_install)
        self.assertEqual(getattr(spec, "batch", None), 5)
        names = {Path(f.rel).name for f in spec.files}
        self.assertEqual(names, {"mb1_120x120.onnx", "bfm_noneck_v3.pkl",
                                 "param_mean_std_62d_120x120.pkl", "tri.pkl"})
        for f in spec.files:
            self.assertTrue(str(getattr(f, "sha256", "") or ""), f"缺少 sha256 锁定：{f.rel}")
            self.assertGreater(int(getattr(f, "size", 0) or 0), 0, f"缺少 size 锁定：{f.rel}")
        self.assertEqual(str(getattr(spec, "asset_state", "")), "locked")


class RuntimeTargetTest(unittest.TestCase):
    def test_pkl_runtime_files_become_npz(self) -> None:
        from app.core.tools.tool_manifest import get as get_spec
        spec = get_spec("three_ddfa")
        for item in spec.files:
            path = tool_paths.runtime_target(spec, item)
            if Path(item.rel).suffix.lower() == ".pkl":
                self.assertEqual(path.suffix, ".npz", f"{item.rel} 运行期应为 npz")


if __name__ == "__main__":
    unittest.main()
