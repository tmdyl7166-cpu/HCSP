"""基础分析 AI 运行时/模型/视觉推理状态回归测试（v6.3.2.1，CPU-only）。

覆盖：
- llama.cpp 运行时缺失 / 安装成功 / 重复安装不重复下载 / 平台不兼容；
- 主模型缺失 / SHA256 错误；
- mmproj 缺失 / SHA256 错误；
- 本地服务启动失败 / 端口冲突 / 服务退出后重新启动；
- 文字推理成功 / 图片视觉推理成功 / 图片格式错误；
- 重复状态检测不重复推理（不重复加载模型）。
"""
from __future__ import annotations

import hashlib
import io
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

os.environ.pop("HCSP_HOME", None)
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.ai import llama_cpp_client as client  # noqa: E402
from app.core import net_ssl  # noqa: E402


class _MockResponse:
    def __init__(self, body: bytes, status: int = 200, headers: dict | None = None):
        self._body = io.BytesIO(body)
        self.status = status
        self.headers = headers or {}

    def read(self, n: int = -1) -> bytes:
        return self._body.read(n)

    def close(self) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeProc:
    def __init__(self, exit_code=None):
        self.returncode = None
        self._exit_code = exit_code

    def poll(self):
        if self._exit_code is not None:
            self.returncode = self._exit_code
        return self.returncode

    def terminate(self):
        self.returncode = 0

    def kill(self):
        self.returncode = -9

    def wait(self, timeout=None):
        return self.returncode or 0

    def communicate(self, timeout=None):
        if self.returncode is None:
            self.returncode = self._exit_code
        return b"llama.cpp b13597", b""


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _gguf_bytes(size: int) -> bytes:
    return b"GGUF" + b"\x00" * (size - 4)


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hcsp_ai_rt_"))
        self._saved = {
            "LLAMA_RUNTIME_ROOT": client.LLAMA_RUNTIME_ROOT,
            "LLAMA_RUNTIME_DIR": client.LLAMA_RUNTIME_DIR,
            "LLAMA_SERVER_PATH": client.LLAMA_SERVER_PATH,
            "LLAMA_RUNTIME_URL": client.LLAMA_RUNTIME_URL,
            "LLAMA_RUNTIME_SHA256": client.LLAMA_RUNTIME_SHA256,
            "LLAMA_RUNTIME_EXPECTED_SIZE": client.LLAMA_RUNTIME_EXPECTED_SIZE,
            "QWEN3_VL_2B_PATH": client.QWEN3_VL_2B_PATH,
            "QWEN3_VL_2B_EXPECTED_SIZE": client.QWEN3_VL_2B_EXPECTED_SIZE,
            "QWEN3_VL_2B_SHA256": client.QWEN3_VL_2B_SHA256,
            "QWEN3_VL_2B_MMPROJ_PATH": client.QWEN3_VL_2B_MMPROJ_PATH,
            "QWEN3_VL_2B_MMPROJ_EXPECTED_SIZE":
                client.QWEN3_VL_2B_MMPROJ_EXPECTED_SIZE,
            "QWEN3_VL_2B_MMPROJ_SHA256": client.QWEN3_VL_2B_MMPROJ_SHA256,
            "LLAMA_MODELS_DIR": client.LLAMA_MODELS_DIR,
            "_SERVER_LOG_PATH": client._SERVER_LOG_PATH,
        }
        self._saved_globals = {
            "_SERVER_PROC": client._SERVER_PROC,
            "_SERVER_PORT": client._SERVER_PORT,
            "_SERVER_LOG_HANDLE": client._SERVER_LOG_HANDLE,
            "_PROBE_TEXT_OK": client._PROBE_TEXT_OK,
            "_PROBE_VISION_OK": client._PROBE_VISION_OK,
            "_LAST_ERROR": client._LAST_ERROR,
        }
        client._stop_locked()
        client._INTEGRITY_CACHE.clear()
        client._PROBE_TEXT_OK = False
        client._PROBE_VISION_OK = False
        client._LAST_ERROR = ""
        client._SERVER_LOG_PATH = self.tmp / "llama-server.log"
        client.LLAMA_MODELS_DIR = self.tmp / "Models" / "llama"
        client.LLAMA_RUNTIME_ROOT = client.LLAMA_MODELS_DIR / "runtime"
        client.LLAMA_RUNTIME_DIR = client.LLAMA_RUNTIME_ROOT / client.LLAMA_RUNTIME_VERSION
        client.LLAMA_SERVER_PATH = client.LLAMA_RUNTIME_DIR / "llama-server.exe"

    def tearDown(self):
        client._stop_locked()
        for key, value in self._saved.items():
            setattr(client, key, value)
        for key, value in self._saved_globals.items():
            setattr(client, key, value)
        client._INTEGRITY_CACHE.clear()
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _prepare_model(self, main_data: bytes, mm_data: bytes | None = None):
        main = self.tmp / "main.gguf"
        mm = self.tmp / "mmproj.gguf"
        main.write_bytes(main_data)
        client.QWEN3_VL_2B_PATH = main
        client.QWEN3_VL_2B_EXPECTED_SIZE = len(main_data)
        client.QWEN3_VL_2B_SHA256 = _sha(main_data)
        client.QWEN3_VL_2B_MMPROJ_PATH = mm
        if mm_data is not None:
            mm.write_bytes(mm_data)
            client.QWEN3_VL_2B_MMPROJ_EXPECTED_SIZE = len(mm_data)
            client.QWEN3_VL_2B_MMPROJ_SHA256 = _sha(mm_data)
        return main, mm


class RuntimeTest(_Base):
    def _runtime_zip(self, omit: str = "") -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("llama-server.exe", b"MZ" + b"\x00" * 500)
            for name in client.runtime_required_dlls():
                if name != omit:
                    zf.writestr(name, b"dll")
        return buf.getvalue()

    def test_runtime_missing(self):
        ok, msg = client.runtime_validate()
        self.assertFalse(ok)
        self.assertIn("未安装", msg)
        status = client.get_status(check_server=False)
        self.assertFalse(status["runtime_installed"])
        self.assertEqual(status["runtime_version"], "")

    def test_platform_incompatible(self):
        with mock.patch.object(client, "runtime_platform_problem",
                               return_value="当前系统不是 Windows"):
            ok, msg = client.install_runtime()
        self.assertFalse(ok)
        self.assertIn("不是 Windows", msg)

    def test_runtime_install_success_and_no_repeat_download(self):
        zip_data = self._runtime_zip()
        client.LLAMA_RUNTIME_EXPECTED_SIZE = len(zip_data)
        client.LLAMA_RUNTIME_SHA256 = _sha(zip_data)
        calls = {"n": 0}

        def fake_urlopen(req, timeout=0):
            calls["n"] += 1
            return _MockResponse(zip_data, headers={
                "Content-Length": str(len(zip_data))})

        with mock.patch.object(client.subprocess, "Popen",
                               return_value=_FakeProc(exit_code=0)):
            with mock.patch.object(client, "runtime_platform_problem", return_value=""), \
                    mock.patch.object(net_ssl, "urlopen", side_effect=fake_urlopen):
                ok, msg = client.install_runtime()
            self.assertTrue(ok, msg)
            self.assertTrue(client.LLAMA_SERVER_PATH.is_file())
            self.assertEqual(calls["n"], 1)
            self.assertTrue(client.runtime_installed())
            # 重复安装不应再次下载
            with mock.patch.object(client, "runtime_platform_problem", return_value=""), \
                    mock.patch.object(net_ssl, "urlopen",
                                      side_effect=AssertionError("不应重复下载")):
                ok2, msg2 = client.install_runtime()
        self.assertTrue(ok2, msg2)
        self.assertEqual(calls["n"], 1)

    def test_bad_runtime_payload_preserves_existing_directory(self):
        zip_data = self._runtime_zip(omit="ggml.dll")
        old = client.LLAMA_RUNTIME_DIR / "user-preserved.marker"
        client.LLAMA_RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
        old.write_bytes(b"old runtime content")
        client.LLAMA_RUNTIME_EXPECTED_SIZE = len(zip_data)
        client.LLAMA_RUNTIME_SHA256 = _sha(zip_data)
        response = _MockResponse(zip_data, headers={"Content-Length": str(len(zip_data))})
        with mock.patch.object(client, "runtime_validate", return_value=(False, "old invalid")), \
                mock.patch.object(client, "runtime_platform_problem", return_value=""), \
                mock.patch.object(net_ssl, "urlopen", return_value=response):
            ok, msg = client.install_runtime()
        self.assertFalse(ok)
        self.assertIn("ggml.dll", msg)
        self.assertEqual(old.read_bytes(), b"old runtime content")

    def test_post_install_validation_failure_restores_old_directory(self):
        zip_data = self._runtime_zip()
        old = client.LLAMA_RUNTIME_DIR / "user-preserved.marker"
        client.LLAMA_RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
        old.write_bytes(b"old runtime content")
        client.LLAMA_RUNTIME_EXPECTED_SIZE = len(zip_data)
        client.LLAMA_RUNTIME_SHA256 = _sha(zip_data)
        response = _MockResponse(zip_data, headers={"Content-Length": str(len(zip_data))})
        with mock.patch.object(client, "runtime_validate", side_effect=[
                (False, "old invalid"), (False, "new invalid")]), \
                mock.patch.object(client, "runtime_platform_problem", return_value=""), \
                mock.patch.object(net_ssl, "urlopen", return_value=response):
            ok, msg = client.install_runtime()
        self.assertFalse(ok)
        self.assertIn("new invalid", msg)
        self.assertEqual(old.read_bytes(), b"old runtime content")


class ModelStatusTest(_Base):
    def _no_server(self):
        return mock.patch.object(client, "server_running", return_value=False)

    def test_model_missing(self):
        main = self.tmp / "missing.gguf"
        client.QWEN3_VL_2B_PATH = main
        client.QWEN3_VL_2B_MMPROJ_PATH = self.tmp / "missing_mm.gguf"
        with self._no_server(), \
                mock.patch.object(client, "runtime_validate", return_value=(True, "")):
            status = client.get_status()
        self.assertFalse(status["model_file_exists"])
        self.assertFalse(status["model_integrity"])
        self.assertFalse(status["text_inference_ready"])
        self.assertIn("不存在", status["last_error"])

    def test_model_sha256_wrong(self):
        data = _gguf_bytes(256)
        main, mm = self._prepare_model(data, _gguf_bytes(128))
        client.QWEN3_VL_2B_SHA256 = "0" * 64
        with self._no_server(), \
                mock.patch.object(client, "runtime_validate", return_value=(True, "")):
            status = client.get_status()
        self.assertTrue(status["model_file_exists"])
        self.assertFalse(status["model_integrity"])
        self.assertIn("SHA256", status["model_error"])

    def test_mmproj_missing(self):
        data = _gguf_bytes(256)
        _, mm = self._prepare_model(data, None)
        self.assertFalse(mm.exists())
        with self._no_server(), \
                mock.patch.object(client, "runtime_validate", return_value=(True, "")):
            status = client.get_status()
        self.assertTrue(status["model_integrity"])
        self.assertFalse(status["mmproj_exists"])
        self.assertFalse(status["mmproj_integrity"])
        self.assertFalse(status["vision_inference_ready"])

    def test_mmproj_sha256_wrong(self):
        data = _gguf_bytes(256)
        _, mm = self._prepare_model(data, _gguf_bytes(128))
        client.QWEN3_VL_2B_MMPROJ_SHA256 = "f" * 64
        with self._no_server(), \
                mock.patch.object(client, "runtime_validate", return_value=(True, "")):
            status = client.get_status()
        self.assertTrue(status["model_integrity"])
        self.assertTrue(status["mmproj_exists"])
        self.assertFalse(status["mmproj_integrity"])
        self.assertFalse(status["vision_inference_ready"])

    def test_status_fields_present(self):
        self._prepare_model(_gguf_bytes(256), _gguf_bytes(128))
        with self._no_server(), \
                mock.patch.object(client, "runtime_validate", return_value=(True, "")):
            status = client.get_status()
        for key in ("runtime_installed", "runtime_version", "model_file_exists",
                    "model_integrity", "mmproj_exists", "mmproj_integrity",
                    "server_running", "text_inference_ready",
                    "vision_inference_ready", "last_error"):
            self.assertIn(key, status)

    def test_status_ignores_settings_install_flag(self):
        from app.core.settings import settings
        self._prepare_model(_gguf_bytes(256), _gguf_bytes(128))
        settings.set("ai_analysis_installed", True)
        with self._no_server(), \
                mock.patch.object(client, "runtime_validate", return_value=(False, "未安装")):
            status = client.get_status()
        self.assertFalse(status["runtime_installed"])
        self.assertFalse(status["vision_inference_ready"])



class ServiceTest(_Base):
    def _prep_runtime_and_model(self):
        self._prepare_model(_gguf_bytes(256), _gguf_bytes(128))
        runtime_dir = client.LLAMA_RUNTIME_DIR
        runtime_dir.mkdir(parents=True, exist_ok=True)
        client.LLAMA_SERVER_PATH.write_bytes(b"MZ" + b"\x00" * 128)
        for name in client.runtime_required_dlls():
            (runtime_dir / name).write_bytes(b"dll")

    def test_service_start_failure_shows_reason(self):
        self._prep_runtime_and_model()
        with mock.patch.object(client, "_choose_port", return_value=12345), \
                mock.patch.object(client.subprocess, "Popen",
                                  return_value=_FakeProc(exit_code=1)), \
                mock.patch.object(client, "runtime_validate", return_value=(True, "")):
            ok, msg = client.start_local_service(wait_seconds=5)
        self.assertFalse(ok)
        self.assertIn("退出码 1", msg)
        self.assertFalse(client.server_running(check_http=False))

    def test_port_conflict_picks_available_port(self):
        with mock.patch.object(client, "_port_is_free", return_value=False), \
                mock.patch.dict(os.environ, {"HCSP_LLAMA_PORT": ""}):
            port = client._choose_port()
        self.assertGreater(port, 0)
        self.assertNotIn(port, (11434, 11435, 11436))

    def test_service_restart_after_crash(self):
        self._prep_runtime_and_model()
        # 模拟上一次进程已退出
        client._SERVER_PROC = _FakeProc(exit_code=9)
        client._SERVER_PORT = 11434
        self.assertFalse(client.server_running())
        with mock.patch.object(client, "_choose_port", return_value=12346), \
                mock.patch.object(client.subprocess, "Popen",
                                  return_value=_FakeProc(exit_code=None)), \
                mock.patch.object(client, "runtime_validate", return_value=(True, "")), \
                mock.patch.object(client, "_server_healthy",
                                  return_value=(True, "")):
            ok, msg = client.start_local_service(wait_seconds=5)
            self.assertTrue(ok, msg)
            self.assertTrue(client.server_running())
            client.stop_local_service()
        self.assertFalse(client.server_running(check_http=False))

    def test_service_bind_is_loopback_only(self):
        self._prep_runtime_and_model()
        cmd = client._server_cmd(12399)
        self.assertIn("--host", cmd)
        idx = cmd.index("--host")
        self.assertEqual(cmd[idx + 1], "127.0.0.1")
        self.assertIn("--mmproj", cmd)
        self.assertIn(str(client._mmproj_path()), cmd)


class InferenceTest(_Base):
    def _patch_ready(self):
        return (
            mock.patch.object(client, "_precheck_installed", return_value=(True, "")),
            mock.patch.object(client, "ensure_local_service", return_value=(True, "")),
        )

    def test_text_inference_success(self):
        p1, p2 = self._patch_ready()
        with p1, p2, mock.patch.object(
                client, "_request_chat",
                return_value={"content": "<think>x</think>你好"}) as req:
            text = client.chat("hi", system="sys")
        self.assertEqual(text, "你好")
        sent = req.call_args[0][0]
        self.assertEqual(sent[0]["role"], "system")
        self.assertEqual(sent[1]["content"], "hi")

    def test_vision_inference_success_uses_image_url(self):
        img = self.tmp / "输入 图片.png"
        png = client._tiny_png_bytes(16, 16)
        img.write_bytes(png)
        p1, p2 = self._patch_ready()
        captured = {}

        def fake_chat(messages, **kwargs):
            captured["messages"] = messages
            return {"content": "主要颜色是红色"}

        with p1, p2, mock.patch.object(client, "_request_chat", side_effect=fake_chat):
            text = client.analyze_image(str(img), "这是什么颜色？")
        self.assertIn("红色", text)
        content = captured["messages"][-1]["content"]
        self.assertIsInstance(content, list)
        image_parts = [x for x in content if x.get("type") == "image_url"]
        self.assertEqual(len(image_parts), 1)
        url = image_parts[0]["image_url"]["url"]
        self.assertTrue(url.startswith("data:image/png;base64,"))

    def test_vision_inference_format_error(self):
        bad = self.tmp / "fake.jpg"
        bad.write_bytes(b"<html>not an image</html>")
        p1, p2 = self._patch_ready()
        with p1, p2:
            with self.assertRaises(RuntimeError) as ctx:
                client.analyze_image(str(bad), "看看")
        self.assertIn("格式错误", str(ctx.exception))
        ok, msg, _w, _h = client._validate_image_file(bad)
        self.assertFalse(ok)
        self.assertIn("格式错误", msg)

    def test_repeated_status_probe_does_not_reload_model(self):
        self._prepare_model(_gguf_bytes(256), _gguf_bytes(128))
        calls = {"n": 0}
        vision_calls = {"n": 0}

        def fake_chat(messages, **kwargs):
            calls["n"] += 1
            content = messages[0]["content"]
            if isinstance(content, list):
                vision_calls["n"] += 1
                color = "红色" if vision_calls["n"] == 1 else "蓝色"
                return {"content": color}
            return {"content": "ok"}

        with mock.patch.object(client, "runtime_validate", return_value=(True, "")), \
                mock.patch.object(client, "server_running", return_value=True), \
                mock.patch.object(client, "_request_chat", side_effect=fake_chat):
            s1 = client.get_status(probe_inference=True)
            n1 = calls["n"]
            s2 = client.get_status(probe_inference=True)
            n2 = calls["n"]
        self.assertTrue(s1["text_inference_ready"], s1.get("last_error"))
        self.assertTrue(s1["vision_inference_ready"], s1.get("last_error"))
        self.assertTrue(s2["vision_inference_ready"])
        self.assertEqual(n1, 3)   # 文字 + 红图 + 蓝图各一次
        self.assertEqual(n2, 3)   # 第二次状态检测复用缓存，不重复推理

    def test_vision_not_ready_without_probe_success(self):
        self._prepare_model(_gguf_bytes(256), _gguf_bytes(128))
        client._PROBE_TEXT_OK = False
        client._PROBE_VISION_OK = False
        with mock.patch.object(client, "runtime_validate", return_value=(True, "")), \
                mock.patch.object(client, "server_running", return_value=True):
            status = client.get_status(probe_inference=False)
        self.assertFalse(status["vision_inference_ready"])
        self.assertFalse(status["text_inference_ready"])



class ToolCallTest(_Base):
    TOOLS = [{
        "type": "function",
        "function": {
            "name": "blend_fusion",
            "description": "重新融合",
            "parameters": {
                "type": "object",
                "properties": {
                    "feather": {"type": "number", "minimum": 0.0, "maximum": 0.6},
                    "color": {"type": "boolean"},
                },
                "required": [],
                "additionalProperties": False,
            },
        },
    }]

    def _patch_ready(self):
        return (
            mock.patch.object(client, "_precheck_installed", return_value=(True, "")),
            mock.patch.object(client, "ensure_local_service", return_value=(True, "")),
        )

    def test_native_tool_call_parsed_and_validated(self):
        p1, p2 = self._patch_ready()
        with p1, p2, mock.patch.object(client, "_request_chat", return_value={
                "content": "",
                "tool_calls": [{
                    "id": "c1", "type": "function",
                    "function": {"name": "blend_fusion",
                                 "arguments": '{"feather": 0.35, "bad": 1}'},
                }],
        }):
            res = client.chat_with_tools(
                [{"role": "user", "content": "优化边缘"}], self.TOOLS)
        self.assertEqual(len(res["tool_calls"]), 1)
        call = res["tool_calls"][0]
        self.assertEqual(call["name"], "blend_fusion")
        self.assertAlmostEqual(call["arguments"]["feather"], 0.35)
        self.assertNotIn("bad", call["arguments"])
        self.assertTrue(any("bad" in x for x in client.last_tool_errors()))

    def test_unknown_tool_is_dropped(self):
        p1, p2 = self._patch_ready()
        with p1, p2, mock.patch.object(client, "_request_chat", return_value={
                "content": "",
                "tool_calls": [{"function": {"name": "rm_rf", "arguments": "{}"}}],
        }):
            res = client.chat_with_tools(
                [{"role": "user", "content": "x"}], self.TOOLS)
        self.assertEqual(res["tool_calls"], [])
        self.assertTrue(any("未知工具" in x for x in client.last_tool_errors()))

    def test_json_fallback_planning_and_tool_result_roundtrip(self):
        p1, p2 = self._patch_ready()
        responses = [
            RuntimeError("原生 tools 不支持"),
            {"content": '```json\n{"content": "先融合", "tool_calls": '
                        '[{"name": "blend_fusion", "arguments": {"feather": 0.3}}]}\n```'},
            {"content": '{"content": "完成", "tool_calls": []}'},
        ]
        seen = []

        def fake_chat(messages, **kwargs):
            seen.append(messages)
            item = responses.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        with p1, p2, mock.patch.object(client, "_request_chat", side_effect=fake_chat):
            first = client.chat_with_tools(
                [{"role": "user", "content": "优化边缘"}], self.TOOLS)
            self.assertEqual(first["tool_calls"][0]["name"], "blend_fusion")
            messages = [
                {"role": "user", "content": "优化边缘"},
                {"role": "assistant", "content": first["content"],
                 "tool_calls": first["tool_calls"]},
                {"role": "tool", "tool_call_id": first["tool_calls"][0]["id"],
                 "content": "已重新融合（处理 1 张脸）"},
            ]
            second = client.chat_with_tools(messages, self.TOOLS)
        self.assertEqual(second["content"], "完成")
        self.assertEqual(second["tool_calls"], [])
        # JSON 规划模式下必须把工具执行结果带回给模型
        joined = "\n".join(str(m.get("content") or "") for m in seen[-1])
        self.assertIn("已重新融合", joined)

    def test_parameter_type_error_recorded(self):
        calls = client._normalize_tool_calls([
            {"function": {"name": "blend_fusion",
                          "arguments": {"feather": "abc"}}}])
        specs = client._tool_specs(self.TOOLS)
        out, errors = client._validate_tool_calls(calls, specs)
        self.assertEqual(out[0]["arguments"], {})
        self.assertTrue(any("参数格式错误" in x for x in errors))


if __name__ == "__main__":
    unittest.main(verbosity=2)

