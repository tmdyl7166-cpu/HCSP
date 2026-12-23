"""生成式服务接口测试（v6.3.0 §5.3）。

重点验证“不伪造生成成功”：
- 未配置外部服务时，状态必须为不可用且给出中文原因；
- 本地生成模型未接入推理后端时必须明确不可用；
- 传统换脸能力不得出现在生成式能力清单里；
- 注册一个模拟服务后，请求能正确路由（模拟服务在测试内标记为模拟）。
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

from app.ai import generative  # noqa: E402


class FakeGenerative(generative.GenerativeService):
    """测试用的模拟服务（非真实模型，不产生真实文件）。"""

    id = "fake_test_service"
    name = "模拟生成服务（测试用）"

    def capabilities(self):
        return [generative.Capability.IMAGE_GENERATION.value]

    def status(self, capability=None):
        return {"id": self.id, "name": self.name, "capability": capability or "",
                "available": True, "reason": "模拟服务就绪", "requirements": []}

    def generate(self, request):
        return generative.GenerativeResult(
            ok=True, capability=request.capability, provider=self.id,
            output="simulated://fake/output.png", message="模拟生成完成（非真实生成）",
            meta={"simulated": True})


class GenerativeServiceTest(unittest.TestCase):
    def tearDown(self) -> None:
        generative._SERVICES.pop("fake_test_service", None)

    def test_default_services_are_honest(self):
        rows = generative.status()
        self.assertIn("image_generation", rows)
        self.assertIn("video_generation", rows)
        for cap, info in rows.items():
            self.assertIn(info["capability_label"], ("生成式图片", "生成式视频"))
            self.assertIsInstance(info["available"], bool)
            self.assertTrue(info["reason"])
            self.assertTrue(info["services"])

    def test_local_generative_reports_unavailable(self):
        svc = generative.LocalGenerativeService()
        info = svc.status(generative.Capability.IMAGE_GENERATION.value)
        self.assertFalse(info["available"])
        self.assertIn("未接入", info["reason"])
        result = svc.generate(generative.GenerativeRequest(
            capability="image_generation", prompt="一只猫", out_dir="."))
        self.assertFalse(result.ok)
        self.assertFalse(result.available)
        self.assertIn("未接入", result.message)

    def test_api_service_without_keys_is_unavailable(self):
        svc = generative.ApiGenerativeService()
        info = svc.status("image_generation")
        self.assertIn("available", info)
        self.assertTrue(info["reason"])
        if not info["available"]:
            self.assertIn("未配置", info["reason"])
            result = svc.generate(generative.GenerativeRequest(
                capability="image_generation", prompt="测试", out_dir="."))
            self.assertFalse(result.ok)
            self.assertFalse(result.available)

    def test_unknown_capability_returns_error_not_success(self):
        result = generative.generate(generative.GenerativeRequest(
            capability="text_to_3d", prompt="x", out_dir="."))
        self.assertFalse(result.ok)
        self.assertFalse(result.available)
        self.assertIn("未知的生成能力", result.message)

    def test_registered_fake_service_routes_request(self):
        generative.register(FakeGenerative())
        result = generative.generate(generative.GenerativeRequest(
            capability="image_generation", prompt="测试", out_dir="."))
        self.assertTrue(result.ok)
        self.assertEqual(result.provider, "fake_test_service")
        self.assertTrue(result.meta.get("simulated"))
        self.assertIn("模拟", result.message)
        info = generative.status("image_generation")
        self.assertTrue(info["available"])

    def test_capability_list_excludes_traditional_swap(self):
        labels = [row["capability"] for row in generative.describe()]
        self.assertEqual(sorted(labels),
                         ["image_generation", "video_generation"])
        self.assertNotIn("swap_faces", labels)
        self.assertNotIn("face_swap", labels)
        # 文档级约束：传统换脸在 app.engines 注册，而不是生成式服务
        from app.engines import registry

        ids = [row["id"] for row in registry.describe_all()]
        self.assertIn("swap_faces", ids)


if __name__ == "__main__":
    unittest.main(verbosity=2)
