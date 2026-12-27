"""v6.0.0 界面控件自测：六大主入口、AI 5 窗口、AR 3 窗口、设置页卡片与模型中心。"""
from __future__ import annotations

import os

os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication, QLabel, QPushButton  # noqa: E402

from app.ui.main_window import MainWindow, NAV  # noqa: E402
from app.ui.theme import apply_theme  # noqa: E402

_results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    _results.append((name, bool(ok), str(detail)))
    print(("PASS " if ok else "FAIL ") + name + (f"  · {detail}" if detail else ""))


def main() -> int:
    _stub_message_boxes()
    print("v6.0.0 界面控件自测")
    print("-" * 56)
    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    win = MainWindow()
    win.resize(1400, 900)
    win.show()
    app.processEvents()

    check("侧边栏为 6 个主入口", len(NAV) == 6 and win.stack.count() == 6,
          f"NAV={[k for k, _ in NAV]} stack={win.stack.count()}")
    check("主入口标题与顺序符合 v6",
          [t for _, t in NAV] == ["项目概览", "AI 自动合成工作台", "AR 自动合成",
                                  "成果内容", "虚拟摄像头", "系统设置"],
          [t for _, t in NAV])
    from app.core.paths import APP_VERSION as _APP_VER
    check("状态栏显示当前版本", win.status_version.text() == f"v{_APP_VER}",
          win.status_version.text())

    # ---- AI 自动合成工作台：5 个功能区 ----
    win.navigate("ai")
    app.processEvents()
    ai = win.page_ai
    check("AI 工作台是独立主页面且可见",
          ai.isVisible() and win.stack.currentWidget() is ai, type(ai).__name__)
    ai_texts = [x.text() for x in ai.findChildren(QLabel)]
    # v6.2.4：卡片标题去掉冗余的「窗口」后缀
    windows = ("参考照片识别", "文字描述输入", "做图 AI 选择",
               "生成方案反馈", "最终效果")
    check("AI 页 5 个功能区齐全",
          all(any(t == x for t in ai_texts) for x in windows),
          " / ".join(x for x in windows if not any(t == x for t in ai_texts)) or "ok")
    check("AI 页有 6 个 API 选项（含 YL5API 与自定义 YLCUSTOM）",
          len(ai.ai_type_buttons) == 6,
          list(ai.ai_type_buttons))
    check("AI 页 API 选项显示厂商品牌名",
          all(any(ch.isalpha() for ch in b.text())
              for b in ai.ai_type_buttons.values()),
          " / ".join(b.text() for b in ai.ai_type_buttons.values()))
    check("AI 页有 3 个本地模型选项", len(ai.ai_local_buttons) == 3,
          list(ai.ai_local_buttons))
    check("AI 页每个本地模型都有下载按钮",
          all(callable(getattr(btn, "click", None)) for btn, _ in ai.ai_local_buttons.values()))
    check("AI 页无手动人物勾选框", len(ai.person_checks) == 0, len(ai.person_checks))
    check("AI 页主按钮为「生成方案」", ai.btn_run.text() == "生成方案", ai.btn_run.text())
    check("AI 页有安全取消入口",
          ai.btn_cancel.text() == "取消当前任务" and not ai.btn_cancel.isEnabled(),
          ai.btn_cancel.text())
    check("AI 页有方案反馈与追问区",
          all(hasattr(ai, n) for n in ("plan_human", "question_box", "answer", "plan_view")))
    check("AI 页有最终效果与结果摘要",
          all(hasattr(ai, n) for n in ("stage_preview", "res_img", "res_text")))
    check("AI 页有可读方案卡", "还没有方案" in ai.plan_human.text(), ai.plan_human.text()[:20])
    check("AI 页插件状态带版本/许可",
          any("版本" in p.toolTip() for p in ai.engine_pills.values()),
          next(iter(ai.engine_pills.values())).toolTip()[:40])

    # ---- AR 自动合成：3 个功能区 + 全自动 ----
    win.navigate("ar")
    app.processEvents()
    ar = win.page_ar
    ar_texts = [x.text() for x in ar.findChildren(QLabel)]
    ar_windows = ("身份源照片", "目标图片/视频", "最终合成照片")
    check("AR 页 3 个功能区齐全",
          all(any(t == x for t in ar_texts) for x in ar_windows),
          " / ".join(x for x in ar_windows if not any(t == x for t in ar_texts)) or "ok")
    check("AR 页已移除手动识别/AI优化控件",
          not hasattr(ar, "btn_detect") and not hasattr(ar, "ai_check")
          and not hasattr(ar, "ai_opt_btn"))
    check("AR 页有「确认合成」按钮（v6.0.1）",
          hasattr(ar, "btn_run") and ar.btn_run.text() == "确认合成",
          getattr(getattr(ar, "btn_run", None), "text", lambda: "缺失")())
    check("AR 页保留进度与时间标签",
          ar.progress is not None and ar.time_label is not None, ar.time_label.text())
    check("AR 页有自动流程入口", callable(getattr(ar, "run_auto", None)))

    # ---- 成果内容 ----
    out = win.page_outputs
    check("成果内容显示文件所在位置", "文件所在位置" in out.path_label.text(),
          out.path_label.text())
    check("成果内容有缓存清理",
          any(b.text() == "清理缓存" for b in out.findChildren(QPushButton))
          and "缓存占用" in out.cache_hint.text(), out.cache_hint.text())

    # ---- 系统设置 ----
    settings = win.page_settings
    settings.refresh()
    app.processEvents()
    check("设置页显示缓存体积", "临时文件" in settings.cache_hint.text()
          and "MB" in settings.cache_hint.text(), settings.cache_hint.text())
    check("设置页有清理按钮",
          any("清理缓存" in b.text() for b in settings.findChildren(QPushButton)))
    check("设置页显示严格单任务", hasattr(settings, "pill_serial")
          and settings.pill_serial.text() == "严格单任务串行"
          and not hasattr(settings, "spin_concurrent"), settings.pill_serial.text())
    check("调度器固定单任务串行", win.jobs._max_concurrent == 1, win.jobs._max_concurrent)
    check("设置页无 Ollama 卡片", not hasattr(settings, "ollama_card"))
    st_texts = [x.text() for x in settings.findChildren(QLabel)]
    check("设置页有基础分析 AI（llama.cpp）卡片",
          any("基础分析 AI（llama.cpp）" == t for t in st_texts))
    check("设置页有作图 AI 配置卡片", any("作图 AI 配置" == t for t in st_texts))
    check("设置页作图 AI 配置含 9 行（6 API + 3 本地，含自定义 YLCUSTOM）",
          settings.image_ai_body.count() == 9, settings.image_ai_body.count())
    check("设置页可打开模型中心调整方案",
          hasattr(settings, "btn_ai_plan")
          and settings.btn_ai_plan.text() == "调整 AI 方案", settings.btn_ai_plan.text())
    check("设置页有运行健康度卡", hasattr(settings, "health_body")
          and settings.health_body.count() >= 7, settings.health_body.count())
    check("设置页有性能与运行卡", hasattr(settings, "perf_card")
          and any("性能与运行" in x.text() for x in settings.perf_card.findChildren(QLabel)))
    check("性能开关默认开启且可回退",
          all(x.isChecked() for x in (settings.chk_perf_monitor, settings.chk_adaptive,
                                      settings.chk_temporal, settings.chk_fusion_quality,
                                      settings.chk_gfpgan_gate))
          and not settings.chk_mem_pattern.isChecked(),
          f"monitor={settings.chk_perf_monitor.isChecked()} mem={settings.chk_mem_pattern.isChecked()}")

    # ---- 模型中心 ----
    try:
        from app.ui.model_center import ModelCenterDialog
        dlg = ModelCenterDialog(win)
        check("模型中心 3 个页签", dlg.tabs.count() == 3,
              [dlg.tabs.tabText(i) for i in range(dlg.tabs.count())])
        check("模型中心 API/本地行齐全（6 API + 3 本地）",
              len(dlg.api_rows) == 6 and len(dlg.local_rows) == 3,
              f"API {len(dlg.api_rows)} / 本地 {len(dlg.local_rows)}")
        check("模型中心密钥默认脱敏",
              dlg.cloud_key.echoMode() == dlg.cloud_key.EchoMode.Password)
        check("模型中心显示这台电脑的硬件画像",
              bool(dlg.hw_title.text()) and "内存" in dlg.hw_detail.text(),
              dlg.hw_title.text()[:40])
        check("模型中心状态说明可见",
              bool(dlg.status_hint.text()) and len(dlg.status_hint.text()) > 4,
              dlg.status_hint.text()[:60])
        check("模型中心基础分析预设为 Qwen3-VL-2B",
              dlg.cmb_local_preset.count() == 1 and "Qwen3-VL-2B" in
              dlg.cmb_local_preset.itemText(0), dlg.cmb_local_preset.itemText(0))
        check("安装进度条默认隐藏", dlg.preset_bar.isHidden())
        dlg.close()
    except Exception as exc:
        check("模型中心可打开", False, exc)

    # ---- 海外实时摄像头（保持不变） ----
    win.navigate("camera")
    app.processEvents()
    cam = win.page_camera
    texts = [x.text() for x in cam.findChildren(QLabel)]
    check("实时摄像头文案面向海外软件",
          any("Telegram" in t and "虚拟摄像头" in t for t in texts),
          next((t for t in texts if "Telegram" in t), ""))
    check("摄像头页有应用可见性检查与权限设置",
          cam.compat_btn.text() == "应用可见性" and cam.win_btn.text() == "权限设置",
          f"{cam.compat_btn.text()} / {cam.win_btn.text()}")
    check("虚拟摄像头页有四象限", cam.source_list is not None and cam.source_view is not None
          and cam.target_view is not None and cam.canvas is not None
          and cam.target_mode.count() == 2, f"mode={cam.target_mode.count()}")

    # ---- 项目概览 ----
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
          and not any("新建项目" == b.text() for b in ov.findChildren(QPushButton)))

    # ---- 布局回归 ----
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
            hmax = area.horizontalScrollBar().maximum() if area else 0
            check(f"{key} 页面不横向裁切（{width}×{height}）", hmax == 0, f"hscroll={hmax}")
            squeezed = [c for c in page.findChildren(Card)
                        if c.isVisible() and c.height() + 1 < c.minimumSizeHint().height()]
            check(f"{key} 卡片没有被压缩（{width}×{height}）", not squeezed,
                  f"{[(c.height(), c.minimumSizeHint().height()) for c in squeezed]}")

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
    raise SystemExit(main())
