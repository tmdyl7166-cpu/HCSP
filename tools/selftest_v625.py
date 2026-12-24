"""v6.2.5 自检：拖拽上传、Before/After 滑动对比、SVG 导航图标、设置页签、授权窗与安装器文案。

用法：python -m tools.selftest_v625
"""
from __future__ import annotations

import os
import shutil
import sys
import time
from pathlib import Path

os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl  # noqa: E402
from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDropEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from app.core import paths  # noqa: E402
from app.ui import theme  # noqa: E402
from app.ui.activation_dialog import ActivationDialog  # noqa: E402
from app.ui.common import DropCard  # noqa: E402
from app.ui.main_window import NAV, MainWindow  # noqa: E402
from app.ui.media_view import BeforeAfterCanvas  # noqa: E402
from app.ui.theme import apply_theme  # noqa: E402

DEMO = ROOT / "assets" / "demo"
SRC_IMG = DEMO / "source_face.jpg"
TGT_IMG = DEMO / "target_group.jpg"
CACHE = ROOT / "Cache" / "v625_test"

_results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    _results.append((name, bool(ok), str(detail)))
    print(("PASS " if ok else "FAIL ") + name + (f"  · {detail}" if detail else ""))


def spin(app: QApplication, n: int = 12) -> None:
    for _ in range(n):
        app.processEvents()
        time.sleep(0.01)


def _mime(paths_list: list[Path]) -> QMimeData:
    md = QMimeData()
    md.setUrls([QUrl.fromLocalFile(str(p)) for p in paths_list])
    return md


def _drag_enter(md: QMimeData) -> QDragEnterEvent:
    """注意：事件不持有 QMimeData 所有权，调用方必须让 md 活到事件用完。"""
    return QDragEnterEvent(QPoint(10, 10), Qt.DropAction.CopyAction, md,
                           Qt.MouseButton.LeftButton,
                           Qt.KeyboardModifier.NoModifier)


def _drop(md: QMimeData) -> QDropEvent:
    return QDropEvent(QPointF(10.0, 10.0), Qt.DropAction.CopyAction, md,
                      Qt.MouseButton.LeftButton,
                      Qt.KeyboardModifier.NoModifier)


def main() -> int:
    _stub_message_boxes()
    print("v6.2.5 自检：拖拽上传 + 滑动对比 + SVG 图标 + 页签 + 授权窗")
    print("-" * 60)
    app = QApplication.instance() or QApplication([])
    apply_theme(app)

    # ---------------- 版本与随包资源 ----------------
    # v6.3.0 更新：原断言把版本号写死为 6.2.5，升级后会产生“设计性失败”。
    # 改为以 APP_VERSION 为单一事实来源，校验安装器版本文件与功能说明书是否同步，
    # 检查目的（版本一致性门禁）不变，且后续升级不需要再改测试。
    _ver = paths.APP_VERSION
    _parts = _ver.split(".")
    if len(_parts) == 3:
        _tuple = "(" + ", ".join(_parts) + ", 0)"
        _file_ver = _ver + ".0"
    else:
        _tuple = "(" + ", ".join(_parts) + ")"
        _file_ver = _ver
    check(f"APP_VERSION = {_ver}（> 6.2.5）", _ver != "6.2.5" and _ver >= "6.2.5",
          _ver)
    for name in ("version_app.txt", "version_installer.txt", "version_uninstaller.txt"):
        text = (ROOT / "packaging" / name).read_text("utf-8")
        check(f"{name} 版本为 {_file_ver}", _tuple in text and _file_ver in text)
    manual = (ROOT / "app" / "resources" / "功能说明书.html").read_text("utf-8")
    check(f"功能说明书版本 v{_ver}", f"v{_ver}" in manual)

    icons_dir = ROOT / "app" / "resources" / "icons"
    nav_keys = [k for k, _ in NAV]
    missing = [k for k in nav_keys if not (icons_dir / f"{k}.svg").is_file()]
    check("6 个导航 SVG 图标齐全", not missing, missing or nav_keys)
    mono = []
    for k in nav_keys:
        p = icons_dir / f"{k}.svg"
        if p.is_file() and "currentColor" in p.read_text("utf-8"):
            mono.append(k)
    check("SVG 使用 currentColor 单色描边", len(mono) == len(nav_keys), mono)
    icon_null = [k for k in nav_keys if theme.nav_icon(k, 16).isNull()]
    check("theme.nav_icon 能渲染全部导航图标", not icon_null, icon_null or "6/6")

    # ---------------- 安装器 / 授权窗源码事实 ----------------
    inst_src = (ROOT / "installer" / "app_installer.py").read_text("utf-8")
    check("安装器为双栏向导（品牌栏 + 步骤页）",
          "_brand_panel" in inst_src and "step=1" in inst_src and "step=2" in inst_src)
    check("安装器文案不再提 Ollama", "Ollama" not in inst_src and "ollama" not in inst_src)
    check("安装器文案说明基础分析 AI 与本地大模型按需下载",
          "Qwen3-VL-2B" in inst_src and "本地生成型大模型按需下载" in inst_src)

    # ---------------- 主窗口 ----------------
    win = MainWindow()
    win.resize(1440, 900)
    win.show()
    spin(app, 20)

    nav_icons = getattr(win, "_nav_icons", {})
    null_nav = [k for k in nav_keys if nav_icons.get(k) is None or nav_icons[k].isNull()]
    check("侧栏导航项已套用 SVG 图标", not null_nav, null_nav or f"{len(nav_icons)} 项")

    win.navigate("settings")
    spin(app, 12)
    st = win.page_settings
    tab_names = [st.tabs.tabText(i) for i in range(st.tabs.count())]
    check("设置页 5 个分类页签",
          tab_names == ["运行与健康", "模型与 AI", "画质与性能", "电脑与显示", "文件与支持"],
          tab_names)
    st_texts = [x.text() for x in st.findChildren(QLabel)]
    check("设置页卡片已挂在页面上（作图 AI 配置可见）",
          any("作图 AI 配置" == t for t in st_texts)
          and any("基础分析 AI（llama.cpp）" == t for t in st_texts))

    dlg = ActivationDialog(win)
    # 当前授权窗为「许可证文件导入 + TOTP 临时进入」两条路径；旧固定码文本框已随
    # 许可证导入改造移除（固定码摘要校验由后端 licensing 探针覆盖，见 stage3 证据）。
    check("授权窗包含许可证导入控件",
          hasattr(dlg, "license_path_edit") and hasattr(dlg, "import_btn"))
    check("授权窗动态码一键粘贴可用",
          hasattr(dlg, "paste_totp_btn") and dlg.paste_totp_btn.text() == "粘贴")
    check("动态码 30 秒进度条就绪",
          dlg.totp_bar.maximum() == 30 and dlg.totp_countdown.text().startswith("剩余"))
    QApplication.clipboard().setText("  12 34 56  ")
    dlg._paste_into(dlg.totp_edit, False)
    check("动态码粘贴只保留 6 位数字", dlg.totp_edit.text() == "123456", dlg.totp_edit.text())
    dlg.close()

    # ---------------- 拖拽上传：AI 页 ----------------
    win.navigate("ai")
    spin(app, 15)
    ai = win.page_ai
    check("AI 页参考照片 / 目标素材卡支持整卡拖入",
          isinstance(ai.ref_card, DropCard) and isinstance(ai.target_card, DropCard))

    ai.row_source.set_value("")
    ai.row_target.set_value("")
    md_src = _mime([SRC_IMG])
    md_tgt = _mime([TGT_IMG])
    md_bad = _mime([ROOT / "requirements.txt"])
    ai.ref_card.dragEnterEvent(_drag_enter(md_src))
    check("拖入参考照片卡时高亮", ai.ref_card.is_drag_over())
    ai.ref_card.dropEvent(_drop(md_src))
    check("拖入参考照片生效", Path(ai.row_source.value()).name == SRC_IMG.name,
          ai.row_source.value())
    check("松手后高亮复位", not ai.ref_card.is_drag_over())

    ai.ref_card.dropEvent(_drop(md_bad))
    check("参考照片卡拒绝非图片文件", Path(ai.row_source.value()).name == SRC_IMG.name,
          ai.row_source.value())

    ai.target_card.dropEvent(_drop(md_tgt))
    spin(app, 8)
    check("拖入目标素材卡生效", Path(ai.row_target.value()).name == TGT_IMG.name,
          ai.row_target.value())
    check("AI 页目标缩略图已刷新", ai.target_thumb.pixmap() is not None
          and not ai.target_thumb.pixmap().isNull())

    ai.target_thumb.dragEnterEvent(_drag_enter(md_tgt))
    check("画框拖入时显示落点高亮", ai.target_thumb.is_drag_over())
    ai.target_thumb.dragLeaveEvent(QDragLeaveEvent())
    check("离开画框后高亮消失", not ai.target_thumb.is_drag_over())

    ai.row_target.set_value("")
    ai.prev_target.dropEvent(_drop(md_tgt))
    spin(app, 8)
    check("舞台「输入素材」画框可拖入目标", Path(ai.row_target.value()).name == TGT_IMG.name,
          ai.row_target.value())

    # ---------------- 拖拽上传：AR 页 ----------------
    win.navigate("ar")
    spin(app, 12)
    ar = win.page_ar
    check("AR 页两张卡也支持整卡拖入",
          isinstance(ar.source_card, DropCard) and isinstance(ar.target_card, DropCard))
    ar.source_card.dropEvent(_drop(md_src))
    spin(app, 8)
    check("AR 拖入身份源照片生效", Path(ar._source_path).name == SRC_IMG.name, ar._source_path)
    ar.detect_persons = lambda: None  # 自测不跑后台识人线程
    ar.target_card.dropEvent(_drop(md_tgt))
    spin(app, 8)
    check("AR 拖入目标素材生效", Path(ar._target_path).name == TGT_IMG.name, ar._target_path)

    # ---------------- Before / After 滑动对比 ----------------
    win.navigate("ai")
    spin(app, 10)
    sp = ai.stage_preview
    tab_names = [sp.tabs.tabText(i) for i in range(sp.tabs.count())]
    check("AI 舞台新增「滑动对比」页签", tab_names[-1] == "滑动对比", tab_names)
    ba = sp.canvas_before_after
    check("AI 滑动对比是 BeforeAfterCanvas", isinstance(ba, BeforeAfterCanvas))
    CACHE.mkdir(parents=True, exist_ok=True)
    out_copy = CACHE / "ai_out.jpg"
    shutil.copyfile(TGT_IMG, out_copy)
    sp.load_target({"path": str(TGT_IMG), "kind": "image", "name": TGT_IMG.name})
    sp.show_output(str(out_copy), "最终效果")
    spin(app, 8)
    check("生成后滑动对比有原图与结果",
          not ba.is_empty() and ba._before is not None and ba._after is not None)
    ba.resize(420, 300)
    ba.set_split(0.5)
    ba._update_split(105.0)
    check("拖动分割线按位置更新比例", abs(ba.split() - 105.0 / ba.width()) < 1e-6,
          f"{ba.split():.3f}")
    pm = ba.grab()
    check("滑动对比能正常绘制（含两张图）", not pm.isNull() and pm.width() > 0)
    sp.tabs.setCurrentIndex(4)
    spin(app, 5)
    check("切到滑动对比页签不报错", sp.tabs.currentIndex() == 4)

    win.navigate("ar")
    spin(app, 10)
    check("AR 舞台有滑动对比页签",
          "滑动对比" in [ar.stage_panel.tabs.tabText(i)
                          for i in range(ar.stage_panel.tabs.count())])
    ar._target_path = str(TGT_IMG)
    ar._update_compare_view(str(out_copy))
    spin(app, 5)
    check("AR 合成后滑动对比载入原图与结果",
          not ar.compare_view.is_empty() and ar.compare_view._before is not None
          and ar.compare_view._after is not None)
    ar.compare_view.resize(420, 300)
    check("AR 滑动对比能正常绘制", not ar.compare_view.grab().isNull())

    win.close()
    app.processEvents()
    passed = sum(1 for _, ok, _ in _results if ok)
    print("-" * 60)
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
