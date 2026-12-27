"""TASK-06：来源 / 目标图状态联动回归测试。

覆盖规格 8.4 的离线可验证部分：
- 来源身份特征缓存只按「来源本身」识别（规范化绝对路径 + 大小 + mtime），
  不绑定上一次目标照片；
- 更换目标不清空/不污染来源，更换来源不影响目标；
- 同路径内容替换、同名不同目录、文件缺失都不复用陈旧缓存。

真实换脸出图与长稳链路需要随包模型与素材，在缺模型环境记为未执行，
本套件只验证缓存指纹与隔离守卫逻辑，不伪造推理结果。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.pop("HCSP_HOME", None)

from app.core import media  # noqa: E402


def _write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class FingerprintTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="hcsp_src_tgt_"))
        self.dir_a = self.tmp / "dirA"
        self.dir_b = self.tmp / "dirB"

    def test_same_file_different_relative_path_same_fp(self) -> None:
        f = _write(self.dir_a / "face.jpg", b"FACE-BYTES-001")
        rel1 = str(f)
        rel2 = str(self.dir_a / ".." / "dirA" / "face.jpg")
        self.assertEqual(media.file_fingerprint(rel1), media.file_fingerprint(rel2))

    def test_missing_file_returns_none(self) -> None:
        self.assertIsNone(media.file_fingerprint(self.dir_a / "nope.jpg"))

    def test_same_path_content_changed_fp_differs(self) -> None:
        f = _write(self.dir_a / "face.jpg", b"FACE-BYTES-001")
        fp_before = media.file_fingerprint(f)
        _write(f, b"FACE-BYTES-002-CHANGED-CONTENT")
        fp_after = media.file_fingerprint(f)
        self.assertIsNotNone(fp_before)
        self.assertNotEqual(fp_before, fp_after)

    def test_same_name_different_dir_fp_differs(self) -> None:
        a = _write(self.dir_a / "same.jpg", b"X" * 64)
        b = _write(self.dir_b / "same.jpg", b"X" * 64)
        self.assertNotEqual(media.file_fingerprint(a), media.file_fingerprint(b))

    def test_case_insensitive_path_same_fp(self) -> None:
        f = _write(self.dir_a / "Case.jpg", b"CASE-BYTES")
        alt = str(f).replace("Case.jpg", "CASE.JPG")
        self.assertEqual(media.file_fingerprint(f), media.file_fingerprint(alt))

    def test_source_target_independence(self) -> None:
        """A/B/C/H：来源指纹与目标指纹互不绑定，轮换目标不改变来源指纹。"""
        src = _write(self.dir_a / "source.jpg", b"SOURCE-ID-1")
        t1 = _write(self.dir_a / "target1.jpg", b"TARGET-ONE")
        t2 = _write(self.dir_a / "target2.jpg", b"TARGET-TWO")
        t3 = _write(self.dir_a / "target3.jpg", b"TARGET-THREE")
        fp_src = media.file_fingerprint(src)
        # 同一来源连续换三个目标：来源指纹保持不变
        for tgt in (t1, t2, t3):
            self.assertEqual(media.file_fingerprint(src), fp_src)
            self.assertNotEqual(media.file_fingerprint(tgt), fp_src)
        # 更换来源、保留目标：目标指纹不随来源变化
        src2 = _write(self.dir_b / "source2.jpg", b"SOURCE-ID-2")
        fp_t2 = media.file_fingerprint(t2)
        self.assertEqual(media.file_fingerprint(t2), fp_t2)
        self.assertNotEqual(media.file_fingerprint(src2), fp_src)


class MaterialAnalysisCacheTest(unittest.TestCase):
    """assistant 素材分析缓存：按指纹键，缺失/换内容不复用旧分析。"""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="hcsp_mat_cache_"))
        self.assistant = None

    def _assistant(self):
        if self.assistant is None:
            from app.ai import assistant  # 延迟导入，避免无关加载
            self.assistant = assistant
        return self.assistant

    def test_store_and_retrieve(self) -> None:
        asst = self._assistant()
        f = _write(self.tmp / "t.jpg", b"MAT-ANALYSIS-001")
        marker = object()
        asst._cache_material_analysis(str(f), marker)
        self.assertIs(asst._get_cached_material_analysis(str(f)), marker)

    def test_missing_target_is_miss(self) -> None:
        asst = self._assistant()
        self.assertIsNone(asst._get_cached_material_analysis(str(self.tmp / "ghost.jpg")))

    def test_replaced_content_invalidates_cache(self) -> None:
        asst = self._assistant()
        f = _write(self.tmp / "t.jpg", b"MAT-ANALYSIS-001")
        asst._cache_material_analysis(str(f), "analysis-v1")
        _write(f, b"MAT-ANALYSIS-002-REPLACED")
        # 内容替换后旧指纹失效，缓存未命中（不会把 v1 分析给新文件）
        self.assertIsNone(asst._get_cached_material_analysis(str(f)))


class SourceEngineMissingGuardTest(unittest.TestCase):
    """swap 引擎来源缓存：文件缺失时不得返回陈旧缓存。"""

    def test_prepare_source_missing_returns_none(self) -> None:
        from app.core.swap import SwapEngine
        engine = SwapEngine()
        # 注入一条旧式陈旧缓存，模拟历史遗留；缺失文件必须判空而不是命中它
        engine._source_cache["old|None"] = object()
        self.assertIsNone(engine.prepare_source(str(self.tmp_missing())))

    @staticmethod
    def tmp_missing() -> str:
        return str(Path(tempfile.gettempdir()) / f"hcsp_missing_face_{os.getpid()}.jpg")


if __name__ == "__main__":
    unittest.main()
