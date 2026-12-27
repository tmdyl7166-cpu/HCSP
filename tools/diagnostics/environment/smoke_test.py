"""端到端冒烟测试：不依赖人工点击，直接驱动主窗口完成真实流程。

覆盖：项目加载 → 场景切换 → 人物选择 → 生成预览 → 视频导出 → 图片导出 → 保存项目。
运行：.venv\\Scripts\\python.exe -m tools.smoke_test
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# 冒烟会切换场景 / 导出 / 保存项目：必须在隔离 HCSP_HOME 沙箱里跑，
# 绝不读写用户真实 Settings / Projects。模型与演示素材仍走随包只读目录。
import tempfile  # noqa: E402

import subprocess  # noqa: E402

HOME_DIR = tempfile.mkdtemp(prefix="hcsp_smoke_home_")
os.environ["HCSP_HOME"] = HOME_DIR
# 模型随包只读放在真实 Models/（约 2GB，不能复制）；HCSP_HOME 会改变 APP_ROOT，
# 因此用目录联接把真实 Models 映射进沙箱，保证 DNN 检测与换脸模型在隔离环境可见。
_REAL_MODELS = Path(__file__).resolve().parents[3] / "Models"
if _REAL_MODELS.is_dir():
    subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(Path(HOME_DIR) / "Models"), str(_REAL_MODELS)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
    )
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from app.core.media import probe
from app.ui.main_window import MainWindow
from app.ui.theme import apply_theme

RESULTS: list[dict] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append({"check": name, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))


def wait_for_jobs(win, timeout: float = 120) -> None:
    t0 = time.time()
    while time.time() - t0 < timeout:
        app_process()
        if not win.jobs.running():
            return
        time.sleep(0.15)


def app_process() -> None:
    QApplication.processEvents()


def main() -> int:
    # 沙箱内先造示例项目（5 人合影 + 视频），并写入沙箱 last_project，
    # 主窗口随后自动加载的就是这个隔离项目，而不是用户真实项目。
    from tools import make_demo

    make_demo.main()
    app = QApplication(sys.argv)
    apply_theme(app)
    win = MainWindow(authorized=True)
    win.resize(1500, 950)
    win.show()
    app_process()

    prj = win.project
    check("项目自动加载", prj is not None, str(prj.root) if prj else "")
    check("来源素材 ≥1 个", bool(prj and len(prj.sources) >= 1), str(len(prj.sources) if prj else 0))
    check("目标素材 ≥2 个", bool(prj and len(prj.targets) >= 2), str(len(prj.targets) if prj else 0))
    if not prj:
        return 1

    t_img = next((t for t in prj.targets if t["kind"] == "image"
                  and len(t.get("persons") or []) == 5),
             next(t for t in prj.targets if t["kind"] == "image"))
    t_vid = next(t for t in prj.targets if t["kind"] == "video")
    check("合影检测到 5 人", len(t_img["persons"]) == 5, str(len(t_img["persons"])))
    check("视频检测到 5 人", len(t_vid["persons"]) == 5, str(len(t_vid["persons"])))
    check("检测后端为 DNN（YuNet/SSD，非 Haar 基础模式）",
          win.detector.backend in ("dnn_ssd", "yunet"), win.detector.backend)

    # 场景切换 + 人物选择
    scene2 = next(s for s in prj.scenes if s.target_id == t_vid["id"])
    win.activate_scene(scene2.id)
    app_process()
    check("切换到视频场景", win.scene_id == scene2.id, scene2.name)
    win.toggle_person(2, True)
    check("新增人物选择", 2 in win.scene.selected, str(win.scene.selected))
    win.toggle_person(2, False)
    check("取消人物选择", 2 not in win.scene.selected, str(win.scene.selected))

    # 视频预览
    win.preview.seek_seconds(1.5)
    app_process()
    frame = win.preview.capture_frame()
    check("视频跳转取帧", frame is not None and frame.shape[0] == 720,
          str(frame.shape) if frame is not None else "None")
    win.generate_preview()
    app_process()
    prev = win.scene.outputs[-1]
    check("生成预览文件", Path(prev["path"]).exists(), prev["name"])

    # 视频导出（真实换脸，CPU 较慢，这里只取前 0.6 秒验证链路）
    scene2.set_param("video", "start", 0)
    scene2.set_param("video", "end", 0.6)
    scene2.set_param("blend", "swap_all", False)
    win.activate_scene(scene2.id)
    app_process()
    before = len(win.scene.outputs)
    win.export_final()
    wait_for_jobs(win, 300)
    job = win.jobs.jobs[-1]
    check("视频导出任务完成", job.status == "已完成", f"{job.status} {job.message}")
    if job.output and Path(job.output).exists():
        info = probe(job.output)
        check("视频输出可读", info is not None and info.duration > 0,
              f"{info.width}×{info.height} {info.duration:.2f}s {info.fps}fps" if info else "")
        check("视频输出为 720p", info is not None and info.height == 720,
              str(info.height) if info else "")
        check("输出记录已登记", len(win.scene.outputs) > before,
              f"{before} → {len(win.scene.outputs)}")
    else:
        check("视频输出文件存在", False, str(job.output))

    # 图片导出
    scene1 = next((s for s in prj.scenes if s.target_id == t_img["id"]), None)
    if scene1 is None:  # 项目素材变多后可能没有对应场景，补建一个用于回归
        scene1 = prj.add_scene("场景 01 · 素材回归")
        scene1.mode = "image"
        scene1.target_id = t_img["id"]
        scene1.source_id = prj.sources[0]["id"]
        prj.save()
    win.activate_scene(scene1.id)
    app_process()
    win.export_final()
    wait_for_jobs(win, 60)
    job2 = win.jobs.jobs[-1]
    check("图片导出任务完成", job2.status == "已完成", f"{job2.status} {job2.message}")
    if job2.output and Path(job2.output).exists():
        info2 = probe(job2.output)
        check("图片输出可读", info2 is not None and info2.width > 0,
              f"{info2.width}×{info2.height}" if info2 else "")

    # 保存
    win.save_project(silent=True)
    check("项目保存成功", prj.root.joinpath("project.json").exists() and not prj.dirty,
          str(prj.root))

    total = sum(1 for r in RESULTS if r["ok"])
    print(f"\n{total}/{len(RESULTS)} 项通过")
    print(json.dumps(RESULTS, ensure_ascii=False, indent=2))
    win.preview.stop()
    return 0 if total == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
