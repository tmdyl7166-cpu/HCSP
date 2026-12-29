"""AI 工作台真实回归：GUI 选图 → 预览 → 执行 → 结果呈现 → 持久化。

只做本机可复现的验证，不把未运行的安装器/真机项写成 PASS。
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

os.environ.pop("HCSP_HOME", None)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# 让 AI 规划快速回退到规则，避免本机 Ollama 在 CPU 上生成 160 秒，
# 影响“执行/呈现”本身的验证；AI 规划超时另有单独断言。
os.environ["OLLAMA_MODEL"] = "verify-no-such-model"

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from app.core.error_log import note_swallowed

import cv2  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.ai import assistant  # noqa: E402
from app.core.faces import analyze_target  # noqa: E402
from app.core.media import imread_unicode  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402
from app.ui.theme import apply_theme  # noqa: E402

RESULTS: list[dict] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append({"check": name, "ok": bool(ok), "detail": str(detail)[:300]})
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))


def wait(app, fn, timeout: float = 120.0) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        app.processEvents()
        if fn():
            return True
        time.sleep(0.05)
    app.processEvents()
    return bool(fn())


def stage_outputs(ledger_path: str) -> dict:
    try:
        data = json.loads(Path(ledger_path).read_text(encoding="utf-8"))
    except Exception:
        return {}
    return {s.get("stage"): s.get("outputs") or {} for s in data.get("stages") or []}


def make_video(path: Path, frames: int = 6) -> bool:
    img = imread_unicode(str(ROOT / "assets" / "demo" / "target_group.jpg"))
    if img is None:
        return False
    h, w = img.shape[:2]
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 8.0, (w, h))
    if not writer.isOpened():
        return False
    try:
        for _ in range(frames):
            writer.write(img)
    finally:
        writer.release()
    return path.exists() and path.stat().st_size > 0


def main() -> int:
    _stub_message_boxes()
    app = QApplication(sys.argv)
    apply_theme(app)
    win = MainWindow()
    # 回归脚本立即开始预览；后台模型预热会与本进程争用同一模型锁/CPU，
    # 在低配机上可能让首屏预览超过等待阈值。这里显式停掉预热计时器，
    # 只验证 AI 工作台本身的规划/执行链路。
    timer = getattr(win, "_prewarm_timer", None)
    if timer is not None:
        timer.stop()
    win.resize(1600, 1000)
    win.show()
    app.processEvents()
    page = win.page_ai
    win.navigate("ai")
    app.processEvents()

    src = str(ROOT / "assets" / "demo" / "source_face.jpg")
    tgt = str(ROOT / "assets" / "demo" / "target_group.jpg")
    page.row_source.set_value(src)
    page.row_target.set_value(tgt)
    page.req.setText("把这张照片里的人换到合影里所有人脸上，自然一点")
    page.chk_ai.setChecked(False)  # 规则计划；AI 规划超时单独验证
    # v6.0.0：确认并生成前需要所选作图 AI 就绪；验证脚本用桩表示本地模型已安装
    from app.core import image_ai
    image_ai.set_selected("local", "本地YL模型1")
    image_ai.readiness = lambda key: (True, "验证桩：本地 YL 模型 1 已就绪")
    app.processEvents()
    page._update_media_preview()
    app.processEvents()

    check("来源缩略图已生成", not page.prev_source.pixmap().isNull(),
          page.prev_source._caption)
    check("目标缩略图已生成", not page.target_thumb.pixmap().isNull(),
          page.target_thumb._caption)
    check("目标预览完整显示", page.prev_target.fit_mode() == "fit",
          page.prev_target.fit_mode())

    t0 = time.time()
    page.btn_run.click()
    app.processEvents()
    ok_preview = wait(app, lambda: bool(page._preview), 60)
    check("方案预览已完成", ok_preview,
          f"{time.time() - t0:.1f}s / {page.plan_human.text()[:60]}")
    check("预览阶段未启动执行",
          not page._ai_job and not (page._worker and page._worker.isRunning()),
          str(page._ai_job))

    if ok_preview:
        # 006 修复旧脚本按钮误用：btn_run 现为「重新生成方案」，真实执行入口是 btn_execute（_start）
        page.btn_execute.click()
        app.processEvents()
        ok_done = wait(app, lambda: bool(page._result), 240)
    else:
        ok_done = False
    res = page._result or {}
    check("图片任务完成", ok_done and bool(res.get("output")),
          f"{time.time() - t0:.1f}s / {res.get('output')}")

    out = str(res.get("output") or "")
    check("结果文件存在", bool(out) and Path(out).exists(), out)
    out_img = imread_unicode(out) if out else None
    check("结果尺寸与目标一致（1600×900）",
          out_img is not None and out_img.shape[1] == 1600 and out_img.shape[0] == 900,
          "" if out_img is None else f"{out_img.shape[1]}×{out_img.shape[0]}")

    stages = stage_outputs(res.get("pipeline") or "")
    check("多人图执行全部人脸（5/5）",
          int((stages.get("swap") or {}).get("faces") or 0) == 5,
          f"swap={stages.get('swap')}")

    pm = page.res_img.pixmap()
    check("结果画框已显示完整图片",
          not pm.isNull() and pm.width() == 1600 and pm.height() == 900,
          f"{pm.width()}×{pm.height()} / fit={page.res_img.fit_mode()}")
    check("完成后自动切到最终输出", page.stage_preview.tabs.currentIndex() == 2,
          str(page.stage_preview.tabs.currentIndex()))
    res_text = (page.res_text.full_text() if hasattr(page.res_text, "full_text")
                else page.res_text.text())
    check("结果摘要包含输出检查",
          "输出检查：通过" in res_text, res_text[:80])

    # 导航离开再回来：不能把已经生成的结果画框清空。
    win.navigate("overview")
    app.processEvents()
    win.navigate("ai")
    app.processEvents()
    wait(app, lambda: page.res_img.pixmap().isNull() is False, 5)
    pm2 = page.res_img.pixmap()
    check("切页后结果仍保留", not pm2.isNull(),
          f"{pm2.width()}×{pm2.height()} / path={page.stage_preview._output_path}")

    # 人物筛选：只用第一个人物缩略图，执行层必须只换 1 张脸。
    person_dir = ROOT / "Cache" / "_verify_persons"
    person_dir.mkdir(parents=True, exist_ok=True)
    try:
        detected = analyze_target(tgt, person_dir)
    except Exception as exc:
        detected = {"persons": [], "error": str(exc)}
    persons = detected.get("persons") or []
    check("目标人物识别可用", len(persons) >= 1,
          f"{len(persons)} 人 / {detected.get('error', '')}")
    if persons:
        pid = int(persons[0].get("pid") or 1)
        thumb = str(persons[0].get("thumb") or "")
        pres = assistant.run_image(
            src, tgt, "只换指定人物", str(ROOT / "Outputs"), use_ai=False,
            person_thumbs={pid: thumb}, optimize=False)
        pstages = stage_outputs(pres.get("pipeline") or "")
        check("人物筛选只换指定人脸",
              int((pstages.get("swap") or {}).get("faces") or 0) == 1,
              f"pid={pid} / swap={pstages.get('swap')}")

    # 视频单独进程验证（图片任务结束后模型仍占内存，放在同一进程会被
    # 资源准入拦下，这是容量策略而不是视频链路故障）。
    # 见 Cache/_verify_ai_video.py。

    # AI 深度优化入口：执行不崩、给出状态；不把“没有更好”当作失败。
    page.btn_deep.click()
    app.processEvents()
    opt_done = wait(app, lambda: page._opt is None and "AI 深度优化" in (
        page.res_text.full_text() if hasattr(page.res_text, "full_text")
        else page.res_text.text()), 90)
    check("AI 深度优化入口可执行", opt_done, page.status.text()[:80])

    total = sum(1 for r in RESULTS if r["ok"])
    print(f"\n{total}/{len(RESULTS)} 项通过")
    (ROOT / "Cache" / "_verify_ai_workbench.json").write_text(
        json.dumps(RESULTS, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        win.close()
    except Exception as exc:
        note_swallowed('tools/verification/_verify_ai_workbench.py:204 main', exc)
    return 0 if total == len(RESULTS) else 1



def _stub_message_boxes() -> None:
    """离屏自测：把模态弹窗改成打印，避免自动化被挂住。"""
    from PySide6.QtWidgets import QMessageBox
    def _info(*args, **kwargs):
        print("[弹窗·信息]", args[1:3] if len(args) > 1 else args)
        return QMessageBox.StandardButton.Ok
    def _warn(*args, **kwargs):
        print("[弹窗·警告]", args[1:3] if len(args) > 1 else args)
        return QMessageBox.StandardButton.Ok
    def _ask(*args, **kwargs):
        print("[弹窗·询问]", args[1:3] if len(args) > 1 else args)
        return QMessageBox.StandardButton.Yes
    QMessageBox.information = staticmethod(_info)
    QMessageBox.warning = staticmethod(_warn)
    QMessageBox.critical = staticmethod(_warn)
    QMessageBox.question = staticmethod(_ask)

if __name__ == "__main__":
    sys.exit(main())
