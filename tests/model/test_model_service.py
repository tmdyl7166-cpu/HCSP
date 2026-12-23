"""统一模型服务测试（v6.3.0 §5.4）。

验证统一注册表字段完整性、状态统计一致性、校验/依赖检查、
以及卸载的安全边界（当前版本拒绝卸载、Models 目录外拒绝操作）。
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

os.environ.pop("HCSP_HOME", None)
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import model_service as ms  # noqa: E402
from app.core.paths import MODELS_DIR  # noqa: E402


class ModelServiceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.service = ms.ModelService()
        cls.rows = cls.service.registry()
        cls.by_id = {r["id"]: r for r in cls.rows}

    def test_registry_has_required_fields(self):
        required = ("id", "name", "kind", "version", "path", "sha256", "source",
                    "deps", "backend", "io_spec", "installed", "available",
                    "compatibility", "size_mb", "license", "license_status")
        self.assertGreaterEqual(len(self.rows), 4)
        for row in self.rows:
            for key in required:
                self.assertIn(key, row, f"{row.get('id')} 缺少字段 {key}")
            self.assertIn(row["kind"], ms.KIND_LABELS)
            self.assertIsInstance(row["installed"], bool)
            self.assertIsInstance(row["available"], bool)
            self.assertIsInstance(row["deps"], list)
            self.assertIsInstance(row["io_spec"], dict)

    def test_core_models_present(self):
        for key in ("yunet", "arcface", "inswapper", "gfpgan"):
            self.assertIn(key, self.by_id)
            row = self.by_id[key]
            self.assertEqual(row["id"], key)
            self.assertTrue(row["path"])
            self.assertTrue(row["io_spec"].get("inputs"))
            self.assertTrue(row["io_spec"].get("outputs"))
        # 生成式本地模型也进同一张表
        self.assertTrue(any(r["kind"] == "generative" for r in self.rows))

    def test_status_is_consistent(self):
        status = self.service.status()
        self.assertEqual(status["total"], len(self.rows))
        self.assertEqual(status["installed"],
                         sum(1 for r in self.rows if r["installed"]))
        self.assertEqual(status["available"],
                         sum(1 for r in self.rows if r["available"]))
        self.assertEqual(sum(status["by_kind"].values()), len(self.rows))
        self.assertIn("runtime", status)

    def test_get_and_available(self):
        self.assertIsNotNone(self.service.get("inswapper"))
        self.assertIsNone(self.service.get("no_such_model"))
        ok, reason = self.service.available("inswapper")
        self.assertIsInstance(ok, bool)
        self.assertTrue(reason)
        ok_unknown, reason_unknown = self.service.available("no_such_model")
        self.assertFalse(ok_unknown)
        self.assertIn("未知模型", reason_unknown)

    def test_check_dependencies(self):
        deps = self.service.check_dependencies("inswapper")
        self.assertIn("ok", deps)
        self.assertIsInstance(deps["missing"], list)
        # 本项目 Models/ 下模型齐全时，依赖检查应通过
        if all((MODELS_DIR / name).exists() for name in (
                "face_detection_yunet_2023mar.onnx", "inswapper_128.onnx",
                "inswapper_emap.npy", "insightface/arcface_w600k_r50.onnx")):
            self.assertTrue(deps["ok"], deps["message"])
        unknown = self.service.check_dependencies("nope")
        self.assertFalse(unknown["ok"])

    def test_verify_unknown_and_known(self):
        bad = self.service.verify("nope")
        self.assertFalse(bad["ok"])
        self.assertIn("未知模型", bad["message"])
        if (MODELS_DIR / "face_detection_yunet_2023mar.onnx").exists():
            res = self.service.verify("yunet")
            self.assertTrue(res["ok"], res["message"])
            self.assertTrue(res["path"])

    def test_uninstall_refuses_active_version(self):
        current = str(self.service._mm.current("inswapper") or "")
        res = self.service.uninstall("inswapper", current or None)
        self.assertFalse(res["ok"])
        self.assertTrue(res["message"])
        # 未指定版本同样拒绝，避免误删正在使用的模型
        res2 = self.service.uninstall("inswapper")
        self.assertFalse(res2["ok"])

    def test_uninstall_unknown_and_dry_run(self):
        self.assertFalse(self.service.uninstall("nope")["ok"])
        dry = self.service.uninstall("本地YL模型1", dry_run=True)
        self.assertTrue(dry["ok"])
        self.assertTrue(dry.get("dry_run"))

    def test_path_guard(self):
        self.assertTrue(ms._inside_models(MODELS_DIR / "inswapper_128.onnx"))
        self.assertFalse(ms._inside_models(Path("C:/Windows/System32/evil.onnx")))
        self.assertFalse(ms._inside_models(MODELS_DIR / ".." / "Settings" / "app.json"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
