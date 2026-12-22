"""项目与缓存清理边界的本地临时目录测试；不触碰用户项目或缓存。"""
from __future__ import annotations

import os
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import cache
from app.core.project import Scene, create_project, load_project
from app.ai import assistant


class ProjectPersistenceSafetyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="hcsp_project_safety_"))

    def test_corrupt_scene_recovers_from_existing_backup(self):
        project = create_project("test", self.tmp)
        scene = project.scenes[0]
        scene.name = "safe scene"
        self.assertTrue(project.save())
        scene_path = project.scenes_dir / f"{scene.id}.json"
        self.assertTrue(scene_path.with_suffix(".json.bak").is_file())
        backup_data = json.loads(scene_path.with_suffix(".json.bak").read_text("utf-8"))
        scene_path.write_text("{broken", "utf-8")
        loaded = load_project(project.root)
        self.assertEqual(loaded.scenes[0].name, backup_data["name"])

    def test_corrupt_scene_without_backup_is_not_silently_skipped(self):
        project = create_project("test", self.tmp)
        scene_path = project.scenes_dir / f"{project.scenes[0].id}.json"
        scene_path.write_text("{broken", "utf-8")
        with self.assertRaisesRegex(ValueError, "未跳过该场景"):
            load_project(project.root)
        self.assertEqual(scene_path.read_text("utf-8"), "{broken")

    def test_project_creation_reports_initial_save_failure(self):
        with patch("app.core.project.Project.save", return_value=False):
            with self.assertRaisesRegex(OSError, "初始项目文件保存失败"):
                create_project("unsaved", self.tmp)

    def test_failed_atomic_save_preserves_old_file_and_removes_own_temp(self):
        project = create_project("test", self.tmp)
        path = project.root / "project.json"
        previous = path.read_bytes()
        project.name = "new name"
        with patch("app.core.project.replace_with_retry",
                   side_effect=OSError("controlled replace failure")):
            self.assertFalse(project.save())
        self.assertEqual(path.read_bytes(), previous)
        self.assertFalse(path.with_suffix(".json.tmp").exists())


class CacheCleanupSafetyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="hcsp_cache_safety_"))
        self.cache_root = self.tmp / "Cache"
        self.cache_root.mkdir()
        self.task_state = self.tmp / "task_state.json"
        self.projects = self.tmp / "Projects"
        self.projects.mkdir()

    def _patch_cache_roots(self):
        return patch.multiple(cache, CACHE_DIR=self.cache_root,
                              TASK_STATE_FILE=self.task_state,
                              PROJECTS_DIR=self.projects)

    def _old_file(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("keep", "utf-8")
        old = time.time() - 86400 * 40
        os.utime(path, (old, old))
        return path

    def test_clean_fails_closed_when_task_references_are_corrupt(self):
        candidate = self._old_file(self.cache_root / "temporary" / "referenced.dat")
        self.task_state.write_text("{broken", "utf-8")
        with self._patch_cache_roots():
            result = cache.clean(days=0)
        self.assertEqual(result["removed_files"], 0)
        self.assertIn("跳过清理", result["skipped_reason"])
        self.assertTrue(candidate.exists())

    def test_clean_rejects_negative_retention(self):
        with self._patch_cache_roots():
            with self.assertRaises(ValueError):
                cache.clean(days=-1)

    def test_artifact_cleanup_fails_closed_if_resume_scan_fails(self):
        outputs = self.tmp / "Outputs"
        settings_dir = self.tmp / "Settings"
        artifacts = self._old_file(outputs / "artifacts_job" / "segments" / "seg_0001.bin")
        with (self._patch_cache_roots(),
              patch("app.core.paths.OUTPUTS_DIR", outputs),
              patch("app.core.paths.SETTINGS_DIR", settings_dir),
              patch("app.ai.assistant.find_resumable", side_effect=OSError("scan denied"))):
            result = cache.clean_artifacts(days=0)
        self.assertEqual(result["removed_files"], 0)
        self.assertIn("跳过中间产物清理", result["skipped_reason"])
        self.assertTrue(artifacts.exists())


class ResumeArtifactPathSafetyTest(unittest.TestCase):
    def test_resume_rejects_segment_path_outside_task_artifacts(self):
        root = Path(tempfile.mkdtemp(prefix="hcsp_resume_path_"))
        outside = root / "important-user-file.mp4"
        outside.write_bytes(b"keep")
        state = {"segments": [{"path": str(outside)}], "samples": []}
        with self.assertRaisesRegex(RuntimeError, "分片路径越出"):
            assistant._validate_resume_paths(str(root), "task1", state)
        self.assertEqual(outside.read_bytes(), b"keep")

    def test_resume_accepts_paths_inside_task_artifacts(self):
        root = Path(tempfile.mkdtemp(prefix="hcsp_resume_path_"))
        artifact = root / "artifacts_task1"
        state = {"segments": [{"path": str(artifact / "segments" / "seg_0001.mp4")}],
                 "samples": [{"path": str(artifact / "sample_1.jpg")}]}
        assistant._validate_resume_paths(str(root), "task1", state)


if __name__ == "__main__":
    unittest.main(verbosity=2)
