# -*- coding: utf-8 -*-
"""A-2 复核：项目 / 场景文件损坏后从 .bak 备份恢复（core/project.py 只读路径实测）。
运行：.venv\\Scripts\\python.exe -m tools.tests.test_backup_recovery
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

_SANDBOX = tempfile.mkdtemp(prefix="hcsp_backup_recovery_")
os.environ["HCSP_HOME"] = _SANDBOX
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from app.core import project as project_mod  # noqa: E402
from app.core.project import Scene, create_project, load_project  # noqa: E402


class BackupRecoveryTests(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(_SANDBOX, ignore_errors=True)

    def _make(self, name: str):
        parent = Path(_SANDBOX) / name
        prj = create_project(name, parent=parent)
        prj.scenes[0].name = "第一版"
        prj.save()
        prj.scenes[0].name = "第二版"
        prj.save()  # 第二次写入前把第一版复制为 .bak
        return prj

    def test_01_project_json_corrupt_recovers_from_bak(self):
        prj = self._make("proj_rec")
        pj = prj.root / "project.json"
        bak = prj.root / "project.json.bak"
        self.assertTrue(bak.is_file())
        data = json.loads(pj.read_text("utf-8"))
        pj.write_text("{corrupted!!!", "utf-8")
        loaded = load_project(prj.root)
        self.assertEqual(loaded.id, data["id"])
        self.assertEqual(loaded.name, data["name"])
        # 场景同样存在
        self.assertTrue(loaded.scenes)

    def test_02_scene_json_corrupt_recovers_from_bak(self):
        prj = self._make("scene_rec")
        sf = prj.scenes_dir / f"{prj.scenes[0].id}.json"
        sbak = sf.with_suffix(".json.bak")
        self.assertTrue(sbak.is_file())
        sf.write_text("not json at all", "utf-8")
        loaded = load_project(prj.root)
        self.assertEqual(len(loaded.scenes), 1)
        # .bak 是第二次写入前复制的内容：第一版名称
        self.assertEqual(loaded.scenes[0].name, "第一版")

    def test_03_scene_corrupt_and_no_valid_backup_raises(self):
        prj = self._make("scene_bad")
        sf = prj.scenes_dir / f"{prj.scenes[0].id}.json"
        sbak = sf.with_suffix(".json.bak")
        sf.write_text("broken", "utf-8")
        sbak.write_text("broken too", "utf-8")
        with self.assertRaises(ValueError) as ctx:
            load_project(prj.root)
        self.assertIn("场景文件损坏且无有效备份", str(ctx.exception))

    def test_04_missing_project_and_backup_raises(self):
        empty = Path(_SANDBOX) / "empty_proj"
        empty.mkdir(parents=True, exist_ok=True)
        (empty / "project.json").write_text("oops", "utf-8")
        with self.assertRaises(ValueError) as ctx:
            load_project(empty)
        self.assertIn("无备份可恢复", str(ctx.exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)