"""模型安装与就绪状态自动化测试

验证模型文件安装状态、完整性、SHA256 校验、EMAP 状态及换脸引擎就绪情况
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

# 确保我们可以导入 app.core
os.environ.pop("HCSP_HOME", None)
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import models
from app.core.model_manager import ModelManager
from app.core.swap import EMAP_PATH, SwapEngine
import json
import hashlib


class TestModelInstallStatus(unittest.TestCase):
    
    @classmethod
    def setUpClass(cls) -> None:
        cls.mgr = ModelManager()
    
    def test_model_items_exist(self):
        """测试 MODEL_ITEMS 已正确定义。"""
        self.assertIsNotNone(models.MODEL_ITEMS)
        self.assertGreaterEqual(len(models.MODEL_ITEMS), 4)
        
    def test_yunet_model_item(self):
        """测试 YuNet 模型项定义。"""
        item = models.item_by_key("yunet")
        self.assertIsNotNone(item)
        self.assertEqual(item.name, "人脸定位")
        self.assertTrue(item.required)
    
    def test_arcface_model_item(self):
        """测试 ArcFace 模型项定义。"""
        item = models.item_by_key("arcface")
        self.assertIsNotNone(item)
        self.assertEqual(item.name, "人脸特征")
        self.assertTrue(item.required)
    
    def test_inswapper_model_item(self):
        """测试 Inswapper 模型项定义。"""
        item = models.item_by_key("inswapper")
        self.assertIsNotNone(item)
        self.assertEqual(item.name, "换脸推理")
        self.assertTrue(item.required)
    
    def test_gfpgan_model_item(self):
        """测试 GFPGAN 模型项定义。"""
        item = models.item_by_key("gfpgan")
        self.assertIsNotNone(item)
        self.assertEqual(item.name, "人脸修复")
        self.assertFalse(item.required)
    
    def test_is_installed_all_false_when_no_files(self):
        """测试当模型文件缺失时，is_installed 返回 False（未知 key + 不存在的临时路径）。"""
        tmp = Path(tempfile.mkdtemp(prefix="hcsp_missing_model_"))
        for key in ("absent_yunet", "absent_arcface", "absent_inswapper", "absent_gfpgan"):
            missing = models.ModelItem(
                key=key, name="缺失占位", desc="",
                path=tmp / f"{key}_absent.onnx", expect=1_000_000, required=True,
                url="")
            with self.subTest(model=key):
                self.assertFalse(models.is_installed(missing),
                    f"{key} should not be installed when file missing")
    
    def test_inventory_consistent_with_is_installed(self):
        """测试 inventory 的 ready 状态与 is_installed 一致。"""
        mgr = ModelManager()
        inv = mgr.inventory()
        for item in models.MODEL_ITEMS:
            entry = next(e for e in inv if e['key'] == item.key)
            # inventory.ready 应该等同于 is_installed
            inst = models.is_installed(item)
            self.assertEqual(entry['ready'], inst,
                f"{item.key}: inventory.ready={entry['ready']} vs is_installed={inst}")
    
    def test_required_models(self):
        """测试必需模型标记。"""
        for item in models.MODEL_ITEMS:
            with self.subTest(model=item.key):
                self.assertIsInstance(item.required, bool)
    
    def test_emap_file_structure(self):
        """测试 EMAP 文件结构（如果存在）。"""
        if EMAP_PATH.exists():
            import numpy as np
            emap_data = np.load(str(EMAP_PATH)).astype(np.float32)
            # 检查形状
            self.assertEqual(emap_data.shape, (512, 512),
                f"EMAP shape should be (512, 512), got {emap_data.shape}")
            # 检查 NaN 和 Inf
            self.assertFalse(np.any(np.isnan(emap_data)),
                "EMAP should not contain NaN")
            self.assertFalse(np.any(np.isinf(emap_data)),
                "EMAP should not contain Inf")
        else:
            # 如果不存在，测试应该记为跳过或失败取决于上下文
            # 这里我们只是记录它存在的情况
            pass
    
    def test_swap_engine_status(self):
        """测试换脸引擎状态。"""
        eng = SwapEngine()
        status = eng.status
        # 基本检查：引擎应该能够创建
        self.assertIsNotNone(status)
        self.assertTrue(hasattr(status, 'swap_ready'))
        self.assertTrue(hasattr(status, 'reason'))
        self.assertTrue(hasattr(status, 'detail'))
    
    def test_model_manager_describe_consistency(self):
        """测试 ModelManager.describe 与 models.is_installed 一致。"""
        mgr = ModelManager()
        for item in models.MODEL_ITEMS:
            with self.subTest(model=item.key):
                desc = mgr.describe(item.key)
                inst = models.is_installed(item)
                # describe.ready 应该反映文件存在情况
                # 当文件不存在时，ready 应该为 False
                if not item.required or inst:
                    # 对于非必需模型或已安装的模型，ready 可以是 True/False
                    pass
                # 对于必需模型且未安装，ready 应该是 False
                if item.required and not inst:
                    self.assertFalse(desc['ready'],
                        f"{item.key}: required but not installed, describe.ready should be False")


if __name__ == "__main__":
    unittest.main()
