"""AI 工作台界面与编排层集成测试（v6.3.2）。

验证真实的 UI → Workbench → JobScheduler → WorkbenchJob → 交付 闭环（执行器/分析器/
生成式服务为测试替身，界面、调度器、Workbench、文件读写与任务中心均为真实实现）：

- AI 页面「工作台模式」切换，原单任务控件保持不变；
- 面板完整流程：新建 → 导入素材 → 方案 → 单镜头编辑/拆分/合并/排序 → 确认 →
  提交统一任务中心 → 实时进度 → 完成 → 导出 → 任务报告；
- 失败/取消任务界面绝不显示成功；
- 项目保存/打开/损坏报错/恢复；取消后继续不重复执行已完成镜头；
- 任务中心定位项目与镜头；
- 1024×640 / 1440×900 分辨率下界面控件可用。
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

# 隔离用户目录：任务/设置状态写入临时 HCSP_HOME，不污染本机 Settings 与历史任务
os.environ["HCSP_HOME"] = tempfile.mkdtemp(prefix="hcsp_wbui_home_")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.core import task_status as TS  # noqa: E402
from app.ui import workbench_panel as panel_mod  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402
from app.ui.theme import apply_theme  # noqa: E402
from tests.integration.test_workbench_flow import (  # noqa: E402
    FakeExecutor, FakeGenerative, fake_ref_analyzer, fake_target_analyzer,
    make_clip, make_image,
)


def spin(app, n: int = 8) -> None:
    for _ in range(n):
        app.processEvents()
        time.sleep(0.01)


def wait_until(app, predicate, timeout: float = 15.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    return False


class WorkbenchUITestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="hcsp_wbui_"))
        make_image(self.tmp / "ref.jpg")
        make_clip(self.tmp / "target.mp4", frames=12)
        make_image(self.tmp / "target.jpg")
        self.win = MainWindow()
        self.win.resize(1440, 900)
        self.win.show()
        spin(self.app, 12)
        self.win.navigate("ai")
        spin(self.app, 8)
        self.page = self.win.page_ai
        self.panel = self.page.workbench_panel
        self.executor = FakeExecutor()
        self.panel._executor_override = self.executor
        self.panel._analyzer_ref_override = fake_ref_analyzer
        self.panel._analyzer_target_override = fake_target_analyzer
        self.panel._generative_override = FakeGenerative(available=True)

    def tearDown(self) -> None:
        try:
            jobs = getattr(self.win, "jobs", None)
            if jobs is not None:
                for job in list(jobs.jobs):
                    if job.status in TS.CANCELLABLE:
                        jobs.cancel(job.id)
        finally:
            self.win.close()
            spin(self.app, 6)

    def make_project(self, name: str = "界面项目", *, shot_seconds: float = 0.6):
        out_dir = self.tmp / "out"
        panel = self.panel
        panel.new_project(name, out_dir=out_dir)
        panel.add_reference_file(str(self.tmp / "ref.jpg"))
        panel.add_target_file(str(self.tmp / "target.mp4"))
        panel.req_edit.setText("自然换脸")
        panel.cap_combo.setCurrentIndex(0)
        panel.shot_seconds.setValue(shot_seconds)
        panel.plan()
        return panel.bench

    def run_to_terminal(self, job, timeout: float = 45.0) -> None:
        self.assertTrue(wait_until(self.app, lambda: job.status in TS.TERMINAL,
                                   timeout=timeout),
                        f"任务未结束：{job.status} / {job.error}")
        spin(self.app, 4)
        self.panel.refresh()


class WorkbenchModeAndFlowTest(WorkbenchUITestBase):
    def test_ai_page_mode_toggle_keeps_single_task_ui(self):
        self.assertIs(self.page.view_stack.currentWidget(), self.page.shell)
        self.assertFalse(self.page._wb_mode)
        self.page.btn_mode.click()
        spin(self.app, 4)
        self.assertTrue(self.page._wb_mode)
        self.assertIs(self.page.view_stack.currentWidget(), self.panel)
        self.assertEqual(self.page.btn_mode.text(), "返回单任务模式")
        # 原单任务流程控件仍在且可用（不因接入工作台被删除）
        self.assertTrue(hasattr(self.page, "btn_run"))
        self.assertTrue(hasattr(self.page, "stage_preview"))
        self.assertEqual(self.page.btn_run.text(), "生成方案")
        self.page.btn_mode.click()
        spin(self.app, 4)
        self.assertFalse(self.page._wb_mode)
        self.assertIs(self.page.view_stack.currentWidget(), self.page.shell)

    def test_full_flow_from_import_to_delivery(self):
        panel = self.panel
        panel.new_project("界面闭环", out_dir=self.tmp / "out")
        ref = panel.add_reference_file(str(self.tmp / "ref.jpg"))
        tgt = panel.add_target_file(str(self.tmp / "target.mp4"))
        self.assertTrue(ref.ok)
        self.assertEqual(tgt.kind, "video")
        self.assertEqual(panel.ref_list.count(), 1)
        self.assertEqual(panel.target_list.count(), 1)
        self.assertIn("target.mp4", panel.material_info.text())
        panel.req_edit.setText("自然换脸")
        panel.shot_seconds.setValue(0.6)
        panel.plan()
        bench = panel.bench
        self.assertEqual(len(bench.shots), 2)
        self.assertEqual(panel.shots_table.rowCount(), 2)
        self.assertIn("未确认", panel.plan_info.text())
        # 单镜头编辑：只影响选中镜头
        self.assertTrue(panel.select_shot("shot_0001"))
        panel.shot_req_edit.setText("镜头 1 特殊需求")
        panel.shot_threshold.setValue(0.4)
        panel.shot_restore.setChecked(True)
        self.assertTrue(panel.apply_shot_edit())
        self.assertEqual(bench.get_shot("shot_0001").requirement, "镜头 1 特殊需求")
        self.assertEqual(bench.get_shot("shot_0002").requirement, "自然换脸")
        self.assertAlmostEqual(bench.get_shot("shot_0001").params["threshold"], 0.4)
        # 拆分 / 合并 / 排序
        panel.select_shot("shot_0001")
        panel.split_frame.setValue(3)
        self.assertTrue(panel.split_selected())
        self.assertEqual(len(bench.shots), 3)
        panel.select_shot("shot_0001")
        self.assertTrue(panel.merge_selected())
        self.assertEqual(len(bench.shots), 2)
        self.assertEqual([s.id for s in bench.shots], ["shot_0001", "shot_0002"])
        panel.select_shot("shot_0002")
        self.assertTrue(panel.move_selected(-1))
        self.assertEqual(bench.shots[0].id, "shot_0002")
        self.assertTrue(panel.move_selected(+1))
        # 确认 → 执行
        self.assertTrue(panel.confirm())
        self.assertIn("已确认", panel.plan_info.text())
        job = panel.run_task()
        self.assertIsNotNone(job)
        self.assertEqual(job.kind, "ai_workbench")
        self.assertEqual(job.project_id, bench.project_id)
        self.run_to_terminal(job)
        self.assertEqual(job.status, TS.DONE, job.error)
        self.assertTrue(all(s.status == "done" for s in bench.shots))
        # 界面显示来自真实状态
        statuses = [panel.shots_table.item(r, 6).text()
                    for r in range(panel.shots_table.rowCount())]
        self.assertTrue(all("完成" in x for x in statuses), statuses)
        self.assertIn("2/2 完成", panel.stage_label.text())
        self.assertIn("已交付", panel.stage_label.text())
        self.assertIn("交付完成", panel.status_detail.text())
        self.assertIn("交付：校验通过", panel.report_view.toPlainText())
        delivery = bench.delivery
        self.assertTrue(delivery["verified"], delivery.get("message"))
        video = Path(delivery["video"])
        self.assertTrue(video.is_file())
        self.assertEqual(video.parent, self.tmp / "out")
        self.assertTrue(Path(delivery["report_path"]).is_file())
        # 任务中心：关联字段与定位项目/镜头
        self.assertEqual(job.shot_ids, [s.id for s in bench.shots])
        self.win.page_tasks.refresh()
        tasks = self.win.page_tasks
        row = next((r for r in range(tasks.table.rowCount())
                    if tasks.table.item(r, 0).data(Qt.ItemDataRole.UserRole) == job.id), None)
        self.assertIsNotNone(row, "任务中心未显示工作台任务")
        self.assertIn(bench.project_id, tasks.table.item(row, 10).text())
        tasks.table.selectRow(row)
        self.assertTrue(tasks._locate())
        spin(self.app, 6)
        self.assertIs(self.win.stack.currentWidget(), self.page)
        self.assertTrue(self.page._wb_mode)
        self.assertEqual(self.panel.bench.project_id, bench.project_id)
        self.assertEqual(self.panel.selected_shot_id(), bench.shots[0].id)

    def test_failed_task_never_shows_success_in_ui(self):
        self.panel._executor_override = FakeExecutor(fail_ids={"shot_0001"})
        bench = self.make_project("失败项目", shot_seconds=0.0)
        self.assertEqual(len(bench.shots), 1)
        self.panel.confirm()
        job = self.panel.run_task()
        self.assertIsNotNone(job)
        self.run_to_terminal(job)
        self.assertEqual(job.status, TS.FAILED)
        self.assertIn("模拟失败", job.error)
        self.assertEqual(bench.shots[0].status, "failed")
        self.assertEqual(self.panel.shots_table.item(0, 6).text(), "失败")
        self.assertIn("失败 1", self.panel.stage_label.text())
        self.assertNotIn("交付完成", self.panel.status_detail.text())
        self.assertNotIn("已交付", self.panel.stage_label.text())
        self.assertIn("模拟失败", self.panel.report_view.toPlainText())
        with mock.patch.object(panel_mod.QMessageBox, "warning"):
            self.assertEqual(self.panel.deliver(), {})
        self.assertIn("没有可交付", self.panel.status_detail.text())
        self.assertEqual(self.panel.bar.value(), job.progress)


class ProjectAndTaskUIControlTest(WorkbenchUITestBase):
    def test_project_save_open_restore_and_corrupt_error(self):
        panel = self.panel
        bench = self.make_project("保存恢复", shot_seconds=0.6)
        self.assertTrue(panel.confirm())
        job = panel.run_task()
        self.run_to_terminal(job)
        self.assertEqual(job.status, TS.DONE, job.error)
        project_path = self.tmp / "saved_project.json"
        saved = panel.save_project(project_path)
        self.assertEqual(Path(saved), project_path)
        self.assertTrue(project_path.is_file())
        # 新建空项目后重新打开：素材、镜头、状态、交付完整恢复
        panel.new_project("临时项目", out_dir=self.tmp / "other")
        self.assertEqual(panel.shots_table.rowCount(), 0)
        self.assertTrue(panel.open_project(project_path))
        spin(self.app, 4)
        restored = panel.bench
        self.assertEqual(restored.project_id, bench.project_id)
        self.assertEqual(panel.ref_list.count(), 1)
        self.assertEqual(panel.target_list.count(), 1)
        self.assertEqual(panel.shots_table.rowCount(), 2)
        self.assertTrue(all(s.status == "done" for s in restored.shots))
        self.assertTrue(restored.delivery.get("verified"))
        self.assertIn("已交付", panel.stage_label.text())
        # 损坏项目：给出明确错误且不覆盖当前项目
        broken = self.tmp / "broken.json"
        broken.write_text("{broken", "utf-8")
        with mock.patch.object(panel_mod.QMessageBox, "warning") as warn:
            self.assertFalse(panel.open_project(broken))
        self.assertTrue(warn.called)
        self.assertIn("损坏", panel.status_detail.text())
        self.assertEqual(panel.bench.project_id, bench.project_id)
        self.assertEqual(panel.shots_table.rowCount(), 2)

    def test_cancel_and_resume_from_ui(self):
        self.panel._executor_override = FakeExecutor(slow=0.2)
        panel = self.panel
        bench = self.make_project("取消续跑", shot_seconds=0.4)   # 3 个镜头
        self.assertEqual(len(bench.shots), 3)
        self.assertTrue(panel.confirm())
        job = panel.run_task()
        self.assertIsNotNone(job)
        self.assertTrue(wait_until(
            self.app, lambda: any(s.status == "done" for s in bench.shots), timeout=30))
        self.assertTrue(panel.cancel_task())
        self.assertTrue(wait_until(self.app, lambda: job.status == TS.CANCELLED,
                                   timeout=30), f"{job.status} / {job.error}")
        panel.refresh()
        done_ids = [s.id for s in bench.shots if s.status == "done"]
        self.assertGreaterEqual(len(done_ids), 1)
        self.assertLess(len(done_ids), 3)
        self.assertIn("取消", panel.status_detail.text())
        self.assertNotIn("已交付", panel.stage_label.text())
        attempts = {s.id: s.attempts for s in bench.shots}
        second = panel.resume_task()
        self.assertIsNotNone(second)
        self.assertNotEqual(second.id, job.id)
        self.assertTrue(wait_until(self.app, lambda: second.status == TS.DONE,
                                   timeout=45), second.error)
        panel.refresh()
        self.assertTrue(all(s.status == "done" for s in bench.shots))
        for sid in done_ids:
            self.assertEqual(bench.get_shot(sid).attempts, attempts[sid])
        self.assertIn("已交付", panel.stage_label.text())

    def test_narrow_screen_1024_layout_keeps_controls_usable(self):
        for w, h in ((1024, 640), (1440, 900)):
            self.win.resize(w, h)
            spin(self.app, 12)
            self.win.navigate("ai")
            self.page.show_workbench()
            spin(self.app, 10)
            self.assertTrue(self.panel.isVisible())
            self.assertLessEqual(self.panel.width(), self.win.stack.width())
            self.assertEqual(self.panel.shots_table.columnCount(),
                             len(panel_mod.SHOT_COLUMNS))
            for btn in (self.panel.btn_run, self.panel.btn_cancel, self.panel.btn_plan,
                        self.panel.btn_confirm, self.panel.btn_deliver,
                        self.panel.btn_add_ref_img, self.panel.btn_add_tgt_vid):
                self.assertTrue(btn.isVisible(), btn.text())
                self.assertGreater(btn.width(), 20, btn.text())
            self.assertTrue(self.panel.shots_table.isVisible())
            self.assertTrue(self.panel.report_view.isVisible())
        self.page.show_single()
        spin(self.app, 4)
