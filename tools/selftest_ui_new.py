"""新增界面控件自测：设置页缓存卡、AI 页续跑入口与人物卡。"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QMessageBox  # noqa: E402

from app.ui.main_window import MainWindow, NAV  # noqa: E402
from app.ui.theme import apply_theme  # noqa: E402
from app.core.settings import settings as app_settings  # noqa: E402

_results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    _results.append((name, bool(ok), str(detail)))
    print(("PASS " if ok else "FAIL ") + name + (f"  · {detail}" if detail else ""))


def main() -> int:
    print("新增界面控件自测")
    print("-" * 56)
    app = QApplication.instance() or QApplication([])
    # 必须套主题：字体族/字号与全局 QSS 直接决定控件尺寸，
    # 不套主题测出来的宽高与真实运行不一致，布局断言会失真。
    apply_theme(app)
    win = MainWindow()
    win.resize(1400, 900)

    check("侧边栏为 6 个主入口", len(NAV) == 6 and win.stack.count() == 6,
          f"NAV={[k for k, _ in NAV]} stack={win.stack.count()}")
    check("主入口顺序符合产品要求",
          [t for _, t in NAV] == ["项目概览", "AI智能合成工作台", "AR手动合成",
                                  "成果内容", "虚拟摄像头", "系统设置"],
          [t for _, t in NAV])
    win.show()
    win.navigate("ai")
    app.processEvents()
    check("AI 工作台是独立主页面且可见",
          win.page_ai.isVisible() and win.stack.currentWidget() is win.page_ai,
          type(win.stack.currentWidget()).__name__)

    # 项目概览：只显示四块内容，没有快速开始
    win.navigate("overview")
    app.processEvents()
    ov = win.page_overview
    ov_texts = [x.text() for x in ov.findChildren(QLabel)]
    check("项目概览有四个指定内容块",
          all(t in ov_texts for t in ("项目自检内容", "模型工具管理", "当前配置", "AI 模型选择")),
          " / ".join(t for t in ov_texts if t in
                     ("项目自检内容", "模型工具管理", "当前配置", "AI 模型选择")))
    check("项目概览没有快速开始",
          not any("快速开始" in t for t in ov_texts)
          and not any("新建项目" == b.text() for b in ov.findChildren(QPushButton)),
          "ok")

    # AI 页结构
    ai_texts = [x.text() for x in win.page_ai.findChildren(QLabel)]
    check("AI 页按指定结构组织",
          all(any(t == x or t.startswith(x) for t in ai_texts) for x in
              ("引擎状态", "上传素材", "一句话说明你的需求", "指定人物（可选）",
               "预览", "方案生成", "处理结果")),
          " / ".join(ai_texts[:12]))
    check("AI 页有生成方案按钮", win.page_ai.btn_run.text() == "生成方案",
          win.page_ai.btn_run.text())

    # AR 四象限
    ar = win.page_ar
    check("AR 手动合成四象限控件齐全",
          all(x is not None for x in (ar.source_view, ar.target_view,
                                      ar.preview_view, ar.out_view, ar.person_view)),
          "source/target/preview/output/persons")
    check("AR 目标可识别且输出有进度与时间",
          ar.btn_detect is not None and ar.progress is not None
          and ar.time_label is not None, ar.time_label.text())

    # 成果内容：文件位置 + 缓存清理
    out = win.page_outputs
    check("成果内容显示文件所在位置",
          "文件所在位置" in out.path_label.text(), out.path_label.text())
    check("成果内容有缓存清理",
          any(b.text() == "清理缓存" for b in out.findChildren(QPushButton))
          and "缓存占用" in out.cache_hint.text(), out.cache_hint.text())

    check("AI 页有安全取消入口",
          win.page_ai.btn_cancel.text() == "取消当前任务"
          and not win.page_ai.btn_cancel.isEnabled(), win.page_ai.btn_cancel.text())

    settings = win.page_settings
    settings.refresh()
    text = settings.cache_hint.text()
    check("设置页显示缓存体积", "临时文件" in text and "MB" in text, text)
    check("设置页有清理按钮",
          any("清理缓存" in b.text() for b in settings.findChildren(QPushButton)), "")
    check("设置页显示严格单任务", hasattr(settings, "pill_serial")
          and settings.pill_serial.text() == "严格单任务串行"
          and not hasattr(settings, "spin_concurrent"), settings.pill_serial.text())
    check("调度器固定单任务串行", win.jobs._max_concurrent == 1,
          win.jobs._max_concurrent)
    device_texts = [x.text() for x in settings.device_card.findChildren(QLabel)]
    check("设置页显示 AI 方案与当前使用方式",
          any("AI 方案" in x for x in device_texts)
          and any("当前使用" in x for x in device_texts)
          and any("自动" in x or "手动" in x for x in device_texts),
          " / ".join(device_texts[-8:]))
    check("设置页可打开模型中心调整方案",
          hasattr(settings, "btn_ai_plan")
          and settings.btn_ai_plan.text() == "调整 AI 方案",
          settings.btn_ai_plan.text())
    check("设置页有运行健康度卡", hasattr(settings, "health_body")
          and settings.health_body.count() >= 7, settings.health_body.count())
    perf_titles = [x.text() for x in settings.perf_card.findChildren(QLabel)]
    check("设置页有性能与运行卡", hasattr(settings, "perf_card")
          and any("性能与运行" in x for x in perf_titles), " / ".join(perf_titles[:3]))
    check("性能开关默认开启且可回退",
          all(x.isChecked() for x in (settings.chk_perf_monitor, settings.chk_adaptive,
                                      settings.chk_temporal, settings.chk_fusion_quality,
                                      settings.chk_gfpgan_gate))
          and not settings.chk_mem_pattern.isChecked(),
          f"monitor={settings.chk_perf_monitor.isChecked()} mem={settings.chk_mem_pattern.isChecked()}")
    try:
        from app.ui.model_center import ModelCenterDialog
        dlg = ModelCenterDialog(win)
        check("模型中心可打开", dlg.tabs.count() == 2, dlg.tabs.count())
        check("模型中心密钥默认脱敏", dlg.cloud_key.echoMode() == dlg.cloud_key.EchoMode.Password)
        check("模型中心有按硬件自动选择", dlg.cmb_provider.findData("auto") >= 0,
              [dlg.cmb_provider.itemText(i) for i in range(dlg.cmb_provider.count())])
        check("模型中心显示这台电脑的推荐",
              "建议" in dlg.hw_title.text() and "内存" in dlg.hw_detail.text(),
              dlg.hw_title.text())
        check("模型中心状态说明可见",
              bool(dlg.status_hint.text()) and len(dlg.status_hint.text()) > 8,
              dlg.status_hint.text()[:80])
        auto_idx = dlg.cmb_provider.findData("auto")
        dlg.cmb_provider.setCurrentIndex(auto_idx)
        app.processEvents()
        check("自动模式同时保留本机与云端配置",
              not dlg.auto_hint.isHidden() and not dlg.local_box.isHidden()
              and not dlg.cloud_box.isHidden(),
              f"hint={not dlg.auto_hint.isHidden()} local={not dlg.local_box.isHidden()}")
        check("自动模式不要求先填云端密钥",
              dlg.btn_save.text() == "保存配置", dlg.btn_save.text())
        dlg._toggle_key_visible(True)
        check("模型中心可临时显示密钥",
              dlg.cloud_key.echoMode() == dlg.cloud_key.EchoMode.Normal)
        check("模型中心列出 7 个本机模型预设",
              dlg.cmb_local_preset.count() == 7,
              [dlg.cmb_local_preset.itemText(i) for i in range(dlg.cmb_local_preset.count())])
        molmo = dlg.cmb_local_preset.findData("molmo3_8b")
        dlg.cmb_local_preset.setCurrentIndex(molmo)
        app.processEvents()
        check("Molmo3 在 Windows 上明确不可安装",
              "不支持" in dlg.preset_pill.text() and not dlg.btn_install_preset.isEnabled(),
              dlg.preset_pill.text())
        two_b = dlg.cmb_local_preset.findData("qwen35_2b")
        dlg.cmb_local_preset.setCurrentIndex(two_b)
        app.processEvents()
        check("2B 预设可安装或可启用",
              dlg.btn_install_preset.isEnabled() or dlg.btn_use_preset.isEnabled(),
              f"{dlg.preset_pill.text()} / install={dlg.btn_install_preset.isEnabled()} "
              f"use={dlg.btn_use_preset.isEnabled()}")
        check("安装进度条默认隐藏", dlg.preset_bar.isHidden(),
              f"visible={dlg.preset_bar.isVisible()}")
        dlg.close()
    except Exception as exc:
        check("模型中心可打开", False, exc)

    # 设置页 GUI 热更换：v1→v2→v1，不重启进程；弹窗改为静默避免测试阻塞
    import time
    from app.core import model_manager
    QMessageBox.information = staticmethod(lambda *a, **k: None)
    QMessageBox.warning = staticmethod(lambda *a, **k: None)
    combo = settings.version_combos.get("inswapper")
    if combo and combo.count() > 1:
        for target in ("v2", "v1"):
            combo = settings.version_combos.get("inswapper")
            idx = combo.findData(target) if combo else -1
            if idx >= 0:
                combo.setCurrentIndex(idx)
                settings._swap_version("inswapper")
                end = time.time() + 20
                while settings._version_worker and settings._version_worker.isRunning() \
                        and time.time() < end:
                    app.processEvents()
                    time.sleep(0.05)
                app.processEvents()
        check("GUI 热更换 v1→v2→v1 成功",
              model_manager.manager.current("inswapper") == "v1",
              model_manager.manager.current("inswapper"))
        check("热更换事件已记录",
              bool(model_manager.manager.history()) and
              any(h.get("status") == "swapped" for h in model_manager.manager.history()),
              len(model_manager.manager.history()))
    else:
        check("GUI 热更换 v1→v2→v1 成功（当前只有单版本，跳过）", True,
              "versions.json 未提供第二版本")

    ai = win.page_ai
    ai.refresh()
    check("AI 页有续跑按钮", hasattr(ai, "btn_resume"), "")
    check("续跑按钮在无中断时禁用", not ai.btn_resume.isEnabled(), ai.btn_resume.text())
    check("AI 页有人物勾选区", hasattr(ai, "person_flow"), "")
    check("AI 页有可读方案卡与追问区",
          all(hasattr(ai, n) for n in ("plan_human", "question_box", "answer")), "")
    check("AI 页插件卡带版本/许可",
          any("版本" in p.toolTip() for p in ai.engine_pills.values()),
          next(iter(ai.engine_pills.values())).toolTip())

    # 前置校验
    src = os.path.join(ROOT, "assets", "demo", "source_face.jpg")
    tgt = os.path.join(ROOT, "assets", "demo", "target_group.jpg")
    check("正常素材通过校验", ai._check_inputs(src, tgt) == "")
    check("同一文件被拦截", "同一个文件" in ai._check_inputs(src, src))
    check("不支持的格式被拦截", "格式不支持" in ai._check_inputs(src, "x.xyz"),
          ai._check_inputs(src, "x.xyz"))

    # 处理中锁定 / 结束恢复
    ai._lock_inputs(True)
    check("处理中锁定素材与需求输入",
          not ai.row_target.isEnabled() and not ai.req.isEnabled())
    ai._lock_inputs(False)
    check("结束后恢复输入", ai.row_target.isEnabled() and ai.req.isEnabled())

    # 勾选保持：同一素材刷新不清空，换素材才清空
    prj = getattr(win, "project", None)
    rec = next((t for t in prj.targets if t.get("persons")), None) if prj else None
    if rec:
        ai.row_target.set_value(rec.get("path", ""))
        ai._sync_persons()
        pid = next(iter(ai.person_checks))
        ai.person_checks[pid].setChecked(True)
        ai._sync_persons()
        check("同一素材刷新后勾选保留", ai.person_checks[pid].isChecked())
        ai.row_target.set_value(src)
        ai._sync_persons()
        check("换了素材不残留旧勾选",
              all(not cb.isChecked() for cb in ai.person_checks.values()))
    else:
        check("项目里有可测试人物（当前项目无多人素材，跳过）", True,
              "勾选保持逻辑需先导入带人物的目标素材")

    # 海外实时摄像头入口
    win.navigate("camera")
    app.processEvents()
    cam = win.page_camera
    texts = [x.text() for x in cam.findChildren(QLabel)]
    check("实时摄像头文案面向海外软件",
          any("Telegram" in t and "虚拟摄像头" in t for t in texts),
          next((t for t in texts if "Telegram" in t), ""))
    check("摄像头页有应用可见性检查与权限设置",
          cam.compat_btn.text() == "应用可见性"
          and cam.win_btn.text() == "权限设置",
          f"{cam.compat_btn.text()} / {cam.win_btn.text()}")
    check("虚拟摄像头页有四象限：来源列表/大图/目标场景/输出",
          cam.source_list is not None and cam.source_view is not None
          and cam.target_view is not None and cam.canvas is not None
          and cam.target_mode.count() == 2,
          f"mode={cam.target_mode.count()}")
    device_names = [cam.device_combo.itemText(i)
                    for i in range(cam.device_combo.count())]
    check("虚拟摄像头不被当作输入源",
          cam._is_output_name("OBS Virtual Camera")
          and all(not cam._is_output_name(name) for name in device_names),
          f"{device_names}")
    check("说明桌面应用可直接选择虚拟摄像头",
          "Telegram" in cam.vcam_note.text(), cam.vcam_note.text()[:60])
    cam.check_compat()
    app.processEvents()
    check("可见性检查能识别虚拟摄像头",
          cam.compat_btn.text() == "应用可见" and "已确认桌面应用" in cam.vcam_note.text(),
          cam.vcam_note.text()[:60])

    # ---- 布局回归：任何窗口尺寸下都不横向裁切、卡片不被压缩（“文字重影”的根因）----
    from PySide6.QtWidgets import QScrollArea
    from app.ui.common import Card

    for width, height in ((1120, 720), (1294, 771)):
        win.resize(width, height)
        app.processEvents()
        for key in ("overview", "ai", "ar", "outputs", "camera", "settings"):
            win.navigate(key)
            app.processEvents()
            app.processEvents()
            page = win.stack.currentWidget()
            area = page.findChild(QScrollArea)
            hmax = area.horizontalScrollBar().maximum() if area else -1
            check(f"{key} 页面不横向裁切（{width}×{height}）", hmax == 0,
                  f"hscroll={hmax} page={page.width()}x{page.height()}")
            squeezed = [c for c in page.findChildren(Card)
                        if c.isVisible() and c.height() + 1 < c.minimumSizeHint().height()]
            check(f"{key} 卡片没有被压缩（{width}×{height}）", not squeezed,
                  f"{[(c.height(), c.minimumSizeHint().height()) for c in squeezed]}")

    # AR：时间/耗时标签必须独占整行，不能被按钮挤成竖排
    win.navigate("ar")
    app.processEvents()
    ar = win.page_ar
    check("AR 输出时间标签不被挤压",
          ar.time_label.width() >= 200 and ar.time_label.height() <= 24,
          f"{ar.time_label.width()}x{ar.time_label.height()}")

    win.close()
    app.processEvents()
    passed = sum(1 for _, ok, _ in _results if ok)
    print("-" * 56)
    print(f"结果：{passed}/{len(_results)} 通过")
    return 0 if passed == len(_results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
