"""可选增强工具治理层单元测试（P0 契约）。

覆盖：清单结构、落位路径、状态机持久化、Content-Range 解析、校验、授权门禁、
预检分类、纯算法适配器的真实自检（不下载、不联网、不需要权重）。
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np

from app.core.paths import MODELS_DIR, TOOL_DOWNLOAD_DIR, TOOLS_DIR, USER_DATA_ROOT
from app.core.tools import (net_download, tool_installer, tool_manifest,
                            tool_paths, tool_preflight, tool_registry)


class TestManifest(unittest.TestCase):
    def test_ten_specs_registered(self) -> None:
        ids = [s.tool_id for s in tool_manifest.TOOL_SPECS]
        self.assertEqual(len(ids), 10, ids)
        self.assertEqual(len(set(ids)), 10)

    def test_structural_rules(self) -> None:
        self.assertEqual(tool_manifest.structural_problems(), [])
        self.assertEqual(len(tool_registry.STATE_LABELS), 11)

    def test_batches_cover_all(self) -> None:
        batches = {s.tool_id: s.batch for s in tool_manifest.TOOL_SPECS}
        self.assertEqual(batches["bisenet"], 1)
        self.assertEqual(batches["codeformer"], 1)
        self.assertEqual(batches["modnet"], 2)
        self.assertEqual(batches["nafnet"], 5)


class TestPaths(unittest.TestCase):
    def test_bundled_in_models(self) -> None:
        spec = tool_manifest.get("bisenet")
        target = tool_paths.runtime_target(spec, spec.files[0])
        self.assertTrue(str(target).startswith(str(MODELS_DIR)))
        self.assertEqual(target.name, "bisenet_face_parsing.onnx")
        self.assertEqual(target.parent.name, "face_parsing")

    def test_runtime_tools_in_user_data(self) -> None:
        for tool_id in ("modnet", "realesrgan", "nafnet", "codeformer", "three_ddfa"):
            spec = tool_manifest.get(tool_id)
            for item in spec.files:
                path = tool_paths.runtime_target(spec, item)
                self.assertTrue(str(path).startswith(str(TOOLS_DIR)), path)
                self.assertTrue(str(path).startswith(str(USER_DATA_ROOT)), path)

    def test_download_cache(self) -> None:
        spec = tool_manifest.get("three_ddfa")
        self.assertTrue(str(tool_paths.raw_dir(spec))
                        .startswith(str(TOOL_DOWNLOAD_DIR)))
        converted = [i for i in spec.files if i.transform == "pkl_to_npz"]
        self.assertTrue(converted)
        for item in converted:
            self.assertEqual(tool_paths.runtime_target(spec, item).suffix, ".npz")


class TestRegistry(unittest.TestCase):
    def test_roundtrip_and_reject(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tools_state.json"
            reg = tool_registry.ToolRegistry(path=path, log_dir=Path(tmp) / "log")
            reg.set_state("modnet", tool_registry.READY, "探活通过")
            reg.save()
            again = tool_registry.ToolRegistry(path=path, log_dir=Path(tmp) / "log")
            again.load()
            self.assertEqual(again.state("modnet"), tool_registry.READY)
            self.assertTrue(again.usable("modnet"))
            with self.assertRaises(ValueError):
                again.set_state("modnet", "WHATEVER", "x")

    def test_stateless_default_is_not_installed(self) -> None:
        reg = tool_registry.ToolRegistry(
            path=Path(tempfile.mkdtemp()) / "none.json")
        reg.load()
        self.assertEqual(reg.state("bisenet"), tool_registry.NOT_INSTALLED)
        self.assertFalse(reg.usable("bisenet"))


class TestNetDownload(unittest.TestCase):
    def test_content_range(self) -> None:
        self.assertEqual(net_download.parse_content_range("bytes 0-99/1000"),
                         (0, 99, 1000))
        self.assertEqual(net_download.parse_content_range("bytes 100-199/*"),
                         (100, 199, None))
        self.assertEqual(net_download.parse_content_range(""), (None, None, None))
        self.assertEqual(net_download.parse_content_range("garbage"), (None, None, None))

    def test_verify_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "x.bin"
            p.write_bytes(b"hello")
            ok, msg = net_download.verify_file(p, 5, "")
            self.assertTrue(ok, msg)
            ok, msg = net_download.verify_file(p, 6, "")
            self.assertFalse(ok)
            ok, msg = net_download.verify_file(p, 5, "0" * 64)
            self.assertFalse(ok, msg)
            ok, _ = net_download.verify_file(p, 0, "")
            self.assertTrue(ok)

    def test_quarantine(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "bad.onnx"
            p.write_bytes(b"x")
            moved = net_download.quarantine(p)
            self.assertIsNotNone(moved)
            self.assertFalse(p.exists())


class TestInstaller(unittest.TestCase):
    def test_license_gate_default(self) -> None:
        spec = tool_manifest.get("codeformer")
        ok, msg = tool_installer.license_gate(spec)
        self.assertFalse(ok)
        self.assertIn("授权受限", msg)
        self.assertTrue(tool_installer.license_gate(tool_manifest.get("modnet"))[0])

    def test_inspect_reports_missing_without_network(self) -> None:
        # 不能依赖本机安装态：把 Tools 目录临时指向空目录，才能稳定断言“未安装”
        with tempfile.TemporaryDirectory() as tmp:
            old = tool_paths.TOOLS_DIR, tool_paths.TOOL_DOWNLOAD_DIR
            tool_paths.TOOLS_DIR = Path(tmp)
            tool_paths.TOOL_DOWNLOAD_DIR = Path(tmp) / "downloads"
            try:
                info = tool_installer.inspect(tool_manifest.get("modnet"))
            finally:
                tool_paths.TOOLS_DIR, tool_paths.TOOL_DOWNLOAD_DIR = old
        self.assertIn("modnet/modnet_photographic_portrait_matting.onnx", info["missing"])
        self.assertEqual(info["missing_modules"], [])
        self.assertFalse(info["ok"])

    def test_inspect_bundled_bisenet_ready(self) -> None:
        info = tool_installer.inspect(tool_manifest.get("bisenet"))
        self.assertEqual(info["missing"], [])
        self.assertEqual(info["size_mismatch"], [])
        self.assertFalse(info["license_blocked"], info.get("license_message", ""))

    def test_uninstall_refuses_bundled(self) -> None:
        ok, msg = tool_installer.uninstall(tool_manifest.get("bisenet"))
        self.assertFalse(ok)
        self.assertIn("内嵌", msg)


class TestPreflight(unittest.TestCase):
    def test_fallback_and_waiting(self) -> None:
        # 预检读的是持久化状态：P3 起 NAFNet 在本机可能已 READY，
        # 用固定“未安装”状态替身才能稳定断言回退分类，不依赖本机安装态。
        class _NotInstalled:
            def state(self, _tool_id):
                return "NOT_INSTALLED"

            def usable(self, _tool_id):
                return False

        old = tool_preflight.registry
        tool_preflight.registry = lambda: _NotInstalled()
        try:
            pre = tool_preflight.check(["nafnet", "not_a_tool"])
        finally:
            tool_preflight.registry = old
        self.assertEqual(pre["unknown"], ["not_a_tool"])
        self.assertIn("nafnet", pre["fallback"])
        self.assertFalse(pre["ok"])
        self.assertIn("NAFNet", tool_preflight.describe("nafnet"))

    def test_license_gate_blocks_codeformer_by_default(self) -> None:
        from app.core.settings import settings
        from app.core.tools import tool_installer
        spec = tool_manifest.get("codeformer")
        old = settings.get(spec.unlock_setting, False)
        try:
            settings.set(spec.unlock_setting, False)
            ok, msg = tool_installer.license_gate(spec)
            self.assertFalse(ok)
            self.assertIn("授权受限", msg)
            settings.set(spec.unlock_setting, True)
            ok2, _msg2 = tool_installer.license_gate(spec)
            self.assertTrue(ok2)
        finally:
            settings.set(spec.unlock_setting, old)

    def test_all_fallback_ok(self) -> None:
        pre = tool_preflight.check(["pyramid_blender", "bytetrack", "dis_flow"])
        self.assertTrue(pre["ok"], pre)
        self.assertEqual(len(pre["fallback"]), 3)


class TestAlgorithms(unittest.TestCase):
    """纯算法适配器不依赖权重，必须真实跑通。"""

    def test_pyramid_blender(self) -> None:
        from app.core.tools.adapters import pyramid_blender
        ok, msg = pyramid_blender.selftest()
        self.assertTrue(ok, msg)

    def test_blend_sizes_mismatch_raises(self) -> None:
        from app.core.tools.adapters import pyramid_blender
        with self.assertRaises(ValueError):
            pyramid_blender.blend(np.zeros((32, 32, 3), np.uint8),
                                  np.zeros((16, 16, 3), np.uint8),
                                  np.zeros((32, 32), np.uint8))

    def test_bytetrack(self) -> None:
        from app.core.tools.adapters import bytetrack
        ok, msg = bytetrack.selftest()
        self.assertTrue(ok, msg)

    def test_bytetrack_new_object(self) -> None:
        from app.core.tools.adapters import bytetrack
        tr = bytetrack.ByteTracker()
        first = tr.update([[10, 10, 50, 50, 0.9]])
        second = tr.update([[300, 10, 340, 50, 0.9]])
        self.assertEqual(len(first), 1)
        # 远处新目标不与旧轨迹匹配：旧轨迹转 lost 不输出，新目标获得新 ID
        self.assertEqual(len(second), 1)
        self.assertNotEqual(int(first[0][4]), int(second[0][4]))

    def test_dis_flow(self) -> None:
        from app.core.tools.adapters import dis_flow
        ok, msg = dis_flow.selftest()
        self.assertTrue(ok, msg)


if __name__ == "__main__":
    unittest.main()
