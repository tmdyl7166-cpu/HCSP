"""F5（006）：结构化错误码、有界重试、首败留痕、process_trace 与 AAC/帧数完整性单测。

包含真实 ffmpeg 音轨合并测试（使用 imageio_ffmpeg 自带二进制，临时目录隔离，不碰 sp/ 素材）。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import audio  # noqa: E402
from app.ai import assistant  # noqa: E402
from app.pipeline import ledger as lm  # noqa: E402

SPEC_15 = {
    "video_probe_failed", "video_decode_failed", "image_read_failed",
    "no_face", "multi_face_mismatch", "tracking_failed",
    "identity_match_failed", "model_inference_failed", "blend_failed",
    "restore_failed", "encode_failed", "audio_merge_failed",
    "file_write_failed", "user_cancelled", "resource_insufficient",
}


class ErrorSpecAndRetryTest(unittest.TestCase):
    def test_spec_has_15_lowercase_codes_plus_unknown(self) -> None:
        self.assertTrue(SPEC_15.issubset(set(lm.ERROR_SPECS)))
        self.assertIn("unknown", lm.ERROR_SPECS)
        for code in SPEC_15:
            spec = lm.ERROR_SPECS[code]
            self.assertIn("retryable", spec)
            self.assertIn("max_retries", spec)
            self.assertIn("degradable", spec)
            self.assertIn("action", spec)
        self.assertFalse(lm.ERROR_SPECS["unknown"]["retryable"])
        self.assertEqual(lm.ERROR_SPECS["unknown"]["max_retries"], 0)

    def test_classify_error_codes(self) -> None:
        self.assertEqual(lm.classify_error("用户取消任务"), "user_cancelled")
        self.assertEqual(lm.classify_error("CUDA out of memory 显存不足"), "resource_insufficient")
        self.assertEqual(lm.classify_error("画面中未检测到人脸"), "no_face")
        self.assertEqual(lm.classify_error("PermissionError: Access denied"), "file_write_failed")
        self.assertEqual(lm.classify_error(RuntimeError("GFPGAN boom"), stage="restore"),
                         "restore_failed")
        self.assertEqual(lm.classify_error("任意未识别异常"), "unknown")
        self.assertEqual(lm.classify_error("自定义", code="blend_failed"), "blend_failed")

    def test_retry_decision_bounded_and_respects_cancel_budget(self) -> None:
        ok_retry = lm.retry_decision("model_inference_failed", 0)
        self.assertTrue(ok_retry["retry"])
        self.assertGreaterEqual(float(ok_retry["backoff_s"]), 0.0)
        max_r = lm.ERROR_SPECS["model_inference_failed"]["max_retries"]
        exhausted = lm.retry_decision("model_inference_failed", max_r)
        self.assertFalse(exhausted["retry"])
        self.assertFalse(lm.retry_decision("no_face", 0)["retry"])
        self.assertFalse(lm.retry_decision("identity_match_failed", 0)["retry"])
        self.assertFalse(lm.retry_decision("unknown", 0)["retry"])
        self.assertFalse(lm.retry_decision("model_inference_failed", 0, user_cancelled=True)["retry"])
        self.assertFalse(lm.retry_decision("model_inference_failed", 0, budget_exceeded=True)["retry"])

    def test_append_retry_trace_keeps_first_error_after_success(self) -> None:
        retries: list[dict] = []
        lm.append_retry_trace(retries, {"action": "restore", "attempt": 2,
                                        "error": "GFPGAN 首次崩溃", "error_code": "restore_failed"})
        lm.append_retry_trace(retries, {"action": "restore", "attempt": 3,
                                        "verdict": "pass", "reason": "恢复后达标"})
        self.assertEqual(len(retries), 2)
        self.assertIn("first_error", retries[1])
        self.assertIn("GFPGAN 首次崩溃", str(retries[1]["first_error"]))
        self.assertEqual(retries[1].get("first_error_code"), "restore_failed")


class LedgerTraceTest(unittest.TestCase):
    def test_ledger_structured_fail_and_process_trace_saved(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hcsp_f5_") as td:
            p = os.path.join(td, "ledger.json")
            lg = lm.Ledger(p, task="unit_f5")
            lg.meta["source_material"] = "in.mp4"
            lg.meta["output_file"] = "out.mp4"
            r1 = lg.start("restore")
            lg.fail(r1, "模拟 GFPGAN 推理崩溃")
            self.assertEqual(r1["status"], "failed")
            self.assertEqual(r1["error_code"], "restore_failed")
            self.assertTrue(r1.get("first_error"))
            r2 = lg.start("blend")
            lg.ok(r2, artifact="out.mp4")
            doc = lg.finish_trace(restore_status="degraded")
            self.assertIn("task", doc)
            self.assertIn("stages", doc)
            self.assertIn("retries", doc)
            self.assertIn("summary", doc)
            self.assertEqual(doc.get("restore_status"), "degraded")
            self.assertIsNotNone(lg.finished)
            raw = json.loads(Path(p).read_text(encoding="utf-8"))
            self.assertEqual(raw["task_id"], lg.task_id)
            self.assertEqual(raw["meta"]["process_trace"]["task"]["task_id"], lg.task_id)
            self.assertIn("finished", raw["stages"][0])
            self.assertIn("error_code", lg.summary()["stages"][0])


class AudioIntegrityTest(unittest.TestCase):
    def test_parse_audio_stream_formats(self) -> None:
        st = audio.parse_audio_stream(
            "Stream #0:1(und): Audio: aac (mp4a / 0x6134706D), 48000 Hz, stereo, fltp, 128 kb/s")
        self.assertTrue(st["available"])
        self.assertEqual(st["codec"], "aac")
        self.assertEqual(st["sample_rate"], 48000)
        self.assertEqual(st["channels"], 2)
        mono = audio.parse_audio_stream("Audio: pcm_s16le, 44100 Hz, mono")
        self.assertEqual(mono["channels"], 1)
        bad = audio.parse_audio_stream("no audio stream here")
        self.assertFalse(bad["available"])

    @unittest.skipIf(not audio.ffmpeg_exe(), "无 ffmpeg 二进制，跳过真实 AAC 合并验证")
    def test_mux_audio_preserves_all_frames_and_aac_decodes(self) -> None:
        """构造非 AAC 整包时长视频，验证去掉 -shortest 后零丢帧、AAC 48k/2ch 可解码。

        帧率取 S-03 实测 20.0415fps，64 帧时长 3.1933s，不为 AAC 帧长整数倍，
        旧 `-shortest` 极易在 AAC 包边界截尾丢帧。
        """
        exe = audio.ffmpeg_exe()
        with tempfile.TemporaryDirectory(prefix="hcsp_mux_") as td:
            silent = os.path.join(td, "silent.mp4")
            src = os.path.join(td, "source_audio.mp4")
            out = os.path.join(td, "muxed.mp4")
            fps = 20.0415
            n_frames = 64
            writer = cv2.VideoWriter(silent, cv2.VideoWriter_fourcc(*"mp4v"), fps, (96, 96))
            self.assertTrue(writer.isOpened())
            for i in range(n_frames):
                frame = np.full((96, 96, 3), (40 + i * 2) % 255, np.uint8)
                cv2.rectangle(frame, (10, 10), (20 + i % 30, 40), (240, 200, 80), -1)
                writer.write(frame)
            writer.release()
            self.assertEqual(audio.count_decoded_frames(silent), n_frames)

            p = subprocess.run(
                [exe, "-y", "-hide_banner", "-loglevel", "error",
                 "-f", "lavfi", "-i", "color=c=black:s=96x96:r=20.0415",
                 "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                 "-t", "4.0", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                 "-c:a", "aac", "-ar", "48000", "-ac", "2", "-shortest", src],
                capture_output=True, text=True, timeout=60,
                creationflags=getattr(audio, "_CREATE_NO_WINDOW", 0))
            if p.returncode != 0:
                self.skipTest(f"测试源 H.264/AAC 编码器不可用：{(p.stderr or '')[-120:]}")

            ok, note = audio.mux_audio(silent, src, out)
            self.assertTrue(ok, note)
            self.assertEqual(audio.count_decoded_frames(out), n_frames,
                             f"AAC 合并后丢帧：{note}")
            pa = audio.probe_audio_stream(out)
            self.assertTrue(pa["available"])
            self.assertEqual(pa["sample_rate"], 48000)
            self.assertEqual(pa["channels"], 2)
            pcm = audio.decode_audio_pcm(out, 48000, 2)
            self.assertTrue(pcm["ok"], pcm.get("error"))
            self.assertGreater(pcm["seconds"], 2.5)
            # assistant._output_check 真实帧数核对：精确帧数通过、错误帧数拒绝
            ok_chk, msg_chk = assistant._output_check(out, n_frames, {"fps": fps})
            self.assertTrue(ok_chk, msg_chk)
            ok_bad, msg_bad = assistant._output_check(out, n_frames - 4, {"fps": fps})
            self.assertFalse(ok_bad)
            self.assertIn("帧数", msg_bad)


if __name__ == "__main__":
    unittest.main()
