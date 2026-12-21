"""深色专业工作站配色与全局 QSS。"""
from __future__ import annotations

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication, QLabel, QWidget
from ..core.error_log import note_swallowed

# ---- 层级色板（v6.2.4）：画布 → 外壳 → 卡片 → 浮层/悬停 ----
BG = "#090D12"          # 画布（最底层）
PANEL = "#0F141C"       # 外壳（顶栏 / 侧栏 / 状态栏）
PANEL_2 = "#151C27"     # 卡片
PANEL_3 = "#1C2533"     # 浮层 / 悬停
# 描边：QColor 只接受十六进制，这里保留 hex；QSS 里用 *_QSS 变量做半透明细线
BORDER = "#252F3D"
BORDER_SOFT = "#1A222E"
TEXT = "#E8EEF8"
MUTED = "#8B99AC"
MUTED_2 = "#6B7789"
ACCENT = "#6C8BFF"
ACCENT_DIM = "#3D5399"
ACCENT_2 = "#22C7B8"
OK = "#34D399"
WARN = "#F5B544"
ERR = "#F87171"
LINK = "#4FB8FF"   # 醒目超链接颜色（亮蓝）

FONT_FAMILY = "Microsoft YaHei UI"


def ensure_font() -> str:
    """选择系统可用的中文字体族；找不到时交给 Qt 回退。"""
    global FONT_FAMILY
    families = set(QFontDatabase.families())
    for name in ("Microsoft YaHei UI", "Microsoft YaHei", "微软雅黑",
                 "Noto Sans SC", "Source Han Sans SC", "SimHei", "DengXian"):
        if name in families:
            FONT_FAMILY = name
            return FONT_FAMILY
    return FONT_FAMILY


def base_font(size: int = 9, weight: int = 400) -> QFont:
    f = QFont(FONT_FAMILY, size)
    f.setWeight(QFont.Weight.Normal if weight < 500 else
                QFont.Weight.DemiBold if weight < 700 else QFont.Weight.Bold)
    return f


QSS = f"""
* {{ outline: none; }}
QWidget {{
    color: {TEXT};
    font-family: "__FAMILY__";
    font-size: 13px;
}}
QMainWindow, QWidget#Root {{ background: {BG}; }}

QFrame#TopBar {{
    background: {PANEL};
    border-bottom: 1px solid {BORDER};
}}
QFrame#SideBar {{
    background: {PANEL};
    border-right: 1px solid {BORDER};
}}
QFrame#CenterPanel {{ background: {BG}; }}
QFrame#Inspector {{
    background: {PANEL};
    border-left: 1px solid {BORDER};
}}
QFrame#InspectorFoot {{
    background: {PANEL};
    border-top: 1px solid {BORDER};
}}
QFrame#BottomDock {{
    background: {PANEL};
    border-top: 1px solid {BORDER};
}}
QFrame#Card {{
    background: {PANEL_2};
    border: 1px solid rgba(255,255,255,0.07);
    border-radius: 12px;
}}
QFrame#Card:hover {{ border: 1px solid rgba(255,255,255,0.16); }}
QFrame#Card[dragActive="true"] {{
    border: 1px dashed {ACCENT};
    background: {PANEL_3};
}}
QFrame#StatCard {{
    background: #101720;
    border: 1px solid {BORDER_SOFT};
    border-radius: 10px;
}}
QFrame#GroupBody {{
    background: transparent;
    border: none;
}}
QLabel#Brand {{ font-size: 20px; font-weight: 700; color: {TEXT}; }}
QLabel#BrandSub {{ font-size: 12px; color: {MUTED_2}; letter-spacing: 1px; }}
QLabel#BrandLink {{ font-size: 12px; }}
QLabel#BrandLink a {{ color: {LINK}; text-decoration: none; font-weight: 600; }}
QLabel#BrandLink a:hover {{ color: #8AD4FF; text-decoration: underline; }}
QLabel#PageTitle {{ font-size: 18px; font-weight: 700; }}
QLabel#PageSub {{ font-size: 12px; color: {MUTED}; }}
QLabel#Muted {{ color: {MUTED}; }}
QLabel#Muted2 {{ color: {MUTED_2}; font-size: 12px; }}
QLabel#CardTitle {{ font-size: 14px; font-weight: 600; }}
QLabel#BigNumber {{ font-size: 24px; font-weight: 700; }}
QLabel#SectionTitle {{ font-size: 14px; font-weight: 600; color: {TEXT}; }}
QLabel#Hint {{ color: {MUTED_2}; font-size: 12px; }}
QLabel#KeyName {{ color: {MUTED_2}; font-size: 12px; }}
QLabel#ValueText {{ color: {TEXT}; font-size: 13px; }}
QLabel#StatValue {{ font-size: 22px; font-weight: 700; color: {TEXT}; }}

QPushButton {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #263650, stop:1 #1B2534);
    border: 1px solid #3B4E6D;
    border-radius: 8px;
    padding: 6px 12px;
    color: #F2F6FF;
    font-weight: 600;
    min-height: 20px;
}}
QPushButton:hover {{ background: #2C3F5E; border-color: {ACCENT}; color: #FFFFFF; }}
QPushButton:pressed {{ background: {ACCENT_DIM}; border-color: {ACCENT}; color: #FFFFFF; }}
QPushButton:focus {{ border-color: #9FB3FF; }}
QPushButton:disabled {{ color: {MUTED_2}; background: #141A22; border-color: {BORDER_SOFT}; }}
QPushButton#Primary {{
    background: {ACCENT};
    border: 1px solid rgba(159,179,255,0.55);
    color: #07101F;
    font-weight: 800;
    padding: 7px 16px;
}}
QPushButton#Primary:hover {{ background: #849BFF; border-color: #C5D2FF; color: #07101F; }}
QPushButton#Primary:pressed {{ background: {ACCENT_DIM}; border-color: #6C8BFF; color: #FFFFFF; }}
QPushButton#Primary:disabled {{ background: {ACCENT_DIM}; border-color: {ACCENT_DIM}; color: #C9D3EA; }}
QPushButton#Ghost {{
    background: {PANEL_3};
    border: 1px solid {BORDER};
    color: {TEXT};
    padding: 6px 12px;
}}
QPushButton#Ghost:hover {{ color: #FFFFFF; background: #283749; border-color: {ACCENT}; }}
QPushButton#Danger {{ color: #FFB4B4; border-color: #5A2A2A; background: #2A1717; }}
QPushButton#Danger:hover {{ background: #3A1E1E; }}
QPushButton#Chip {{
    background: transparent; border: 1px solid {BORDER}; border-radius: 12px;
    padding: 4px 12px; color: {MUTED}; font-size: 12px;
}}
QPushButton#Chip:hover {{ color: {TEXT}; border-color: #33404F; }}
QPushButton#Chip:checked {{ background: {ACCENT}; color: #0B1020; border-color: {ACCENT}; font-weight: 600; }}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background: #0D131A;
    border: 1px solid {BORDER};
    border-radius: 7px;
    padding: 6px 9px;
    selection-background-color: {ACCENT};
    selection-color: #0B1020;
    min-height: 18px;
}}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{ border-color: {ACCENT}; }}
QComboBox::drop-down {{ border: none; width: 18px; }}
QComboBox QAbstractItemView {{
    background: {PANEL_2};
    border: 1px solid {BORDER};
    selection-background-color: {ACCENT};
    selection-color: #0B1020;
    outline: none;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button,
QSpinBox::down-button, QDoubleSpinBox::down-button {{ width: 14px; background: transparent; border: none; }}

QPlainTextEdit, QTextEdit {{
    background: #0D131A;
    border: 1px solid {BORDER};
    border-radius: 7px;
    padding: 6px 9px;
    color: {TEXT};
    selection-background-color: {ACCENT};
    selection-color: #0B1020;
}}
QPlainTextEdit:focus, QTextEdit:focus {{ border-color: {ACCENT}; }}

QSlider::groove:horizontal {{ height: 4px; background: {BORDER}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::handle:horizontal {{
    background: #E8EEF8; width: 12px; height: 12px; margin: -5px 0; border-radius: 6px;
}}
QSlider::handle:horizontal:hover {{ background: #FFFFFF; }}

QCheckBox {{ spacing: 8px; color: {TEXT}; }}
QCheckBox::indicator {{
    width: 15px; height: 15px; border-radius: 4px;
    border: 1px solid {BORDER}; background: #0D131A;
}}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}

QListWidget#NavList {{
    background: transparent; border: none; outline: none;
}}
QListWidget#NavList::item {{
    height: 40px; padding-left: 12px; color: {MUTED}; border-radius: 9px;
    margin: 2px 8px; font-size: 13px;
}}
QListWidget#NavList::item:hover {{ background: {PANEL_3}; color: {TEXT}; }}
QListWidget#NavList::item:selected {{
    background: #1B2432; color: {TEXT}; font-weight: 600;
    border-left: 3px solid {ACCENT};
}}

QListWidget {{
    background: {PANEL_2}; border: 1px solid {BORDER_SOFT}; border-radius: 8px;
    outline: none;
}}
QListWidget::item {{ padding: 6px 8px; border-radius: 6px; }}
QListWidget::item:selected {{ background: {ACCENT}; color: #0B1020; }}

QTabWidget::pane {{
    border: 1px solid {BORDER_SOFT};
    border-radius: 10px;
    background: #0C1117;
    top: -1px;
}}
QTabBar::tab {{
    background: transparent;
    color: {MUTED};
    padding: 6px 12px;
    margin-right: 4px;
    border: 1px solid transparent;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
}}
QTabBar::tab:hover {{ color: {TEXT}; }}
QTabBar::tab:selected {{
    color: {TEXT}; background: #0C1117;
    border: 1px solid {BORDER_SOFT}; border-bottom-color: #0C1117;
    font-weight: 600;
}}

QTableWidget {{
    background: {PANEL_2}; border: 1px solid {BORDER_SOFT}; border-radius: 8px;
    gridline-color: {BORDER_SOFT}; selection-background-color: #1E2A3C;
}}
QHeaderView::section {{
    background: {PANEL_3}; color: {MUTED}; border: none;
    padding: 5px 6px; font-weight: 600;
}}
QTableWidget::item {{ padding: 2px 6px; }}

QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 9px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #2A3543; border-radius: 4px; min-height: 24px; }}
QScrollBar::handle:vertical:hover {{ background: #3A4757; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 9px; }}
QScrollBar::handle:horizontal {{ background: #2A3543; border-radius: 4px; min-width: 24px; }}

QSplitter::handle {{ background: transparent; }}
QSplitter::handle:hover {{ background: #1E2733; }}

QToolTip {{
    background: {PANEL_3}; color: {TEXT}; border: 1px solid {BORDER};
    padding: 5px 8px; border-radius: 6px;
}}
QMenu {{ background: {PANEL_2}; border: 1px solid {BORDER}; padding: 6px; border-radius: 8px; }}
QMenu::item {{ padding: 6px 18px; border-radius: 6px; }}
QMenu::item:selected {{ background: {ACCENT}; color: #0B1020; }}
QStatusBar {{ background: {PANEL}; border-top: 1px solid {BORDER}; color: {MUTED}; min-height: 24px; }}
QStatusBar::item {{ border: none; }}
QToolButton#StatusBtn {{
    background: transparent; border: 1px solid {BORDER_SOFT}; border-radius: 4px;
    color: {MUTED}; padding: 0 6px; font-size: 12px;
}}
QToolButton#StatusBtn:hover {{ color: {TEXT}; border-color: {ACCENT}; background: {PANEL_3}; }}
QLabel#LicenseChip {{
    background: rgba(245,181,68,0.16); color: {WARN};
    border: 1px solid #7A4A1D; border-radius: 9px;
    padding: 2px 9px; font-size: 12px; font-weight: 600;
}}
QLabel#StatusText {{ color: {MUTED}; font-size: 12px; }}
QLabel#StatusDivider {{ color: #2A3543; font-size: 12px; }}
QProgressBar {{
    background: {BORDER_SOFT}; border: none; border-radius: 3px; height: 6px;
    text-align: center; color: transparent;
}}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 3px; }}
QProgressBar#TaskBar::chunk {{ background: {ACCENT_2}; }}

QDialog {{ background: {BG}; }}
QFrame#AuthBrand {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #141C28, stop:1 #0C1118);
    border-right: 1px solid {BORDER};
}}
QWidget#AuthBody {{ background: {BG}; }}
QFrame#AuthCard {{
    background: {PANEL_2};
    border: 1px solid {ACCENT_DIM};
    border-radius: 12px;
}}
QLabel#AuthTitle {{ font-size: 24px; font-weight: 800; color: {TEXT}; }}
QLabel#AuthHeading {{ font-size: 22px; font-weight: 700; }}
QLabel#AuthSub {{ color: {MUTED}; font-size: 12px; }}
QLabel#AuthDev {{ font-size: 15px; color: {TEXT}; }}
QLabel#AuthSection {{ font-size: 12px; font-weight: 600; color: #9FB3FF; }}
QLabel#AuthService {{ color: {MUTED}; font-size: 12px; }}
QLabel#AuthMuted {{ color: {MUTED_2}; font-size: 12px; }}
QLabel#AuthLink {{ color: {MUTED}; font-size: 12px; }}
QLabel#AuthLink a {{ color: {LINK}; text-decoration: none; }}
QLabel#AuthStatus {{ color: {WARN}; font-size: 13px; }}
QLabel#AuthStatus[kind="ok"] {{ color: {OK}; }}
QLabel#AuthStatus[kind="err"] {{ color: {ERR}; }}
QLineEdit#AuthCode {{
    background: #080C12;
    border: 2px solid {ACCENT};
    border-radius: 9px;
    padding: 8px 12px;
    font-size: 21px;
    font-family: Consolas, "Cascadia Mono", monospace;
    letter-spacing: 2px;
}}
QLineEdit#AuthCode:focus {{ border-color: #9FB3FF; }}
QLineEdit#AuthTotp {{
    font-size: 16px;
    font-family: Consolas, "Cascadia Mono", monospace;
    letter-spacing: 2px;
}}
QPushButton#PrimaryButton {{
    background: {ACCENT};
    border: 1px solid {ACCENT};
    color: #0B1020;
    font-weight: 700;
    border-radius: 8px;
}}
QPushButton#PrimaryButton:hover {{ background: #7C99FF; }}
QPushButton#PrimaryButton:disabled {{ background: {ACCENT_DIM}; border-color: {ACCENT_DIM}; }}
QPushButton#GhostButton {{
    background: transparent;
    border: 1px solid {BORDER};
    color: {MUTED};
    border-radius: 7px;
}}
QPushButton#GhostButton:hover {{ color: {TEXT}; background: {PANEL_3}; }}

/* ---------------- 布局优化（P1）：顶栏 / 激活条 / 侧栏 / 底部 Dock ---------------- */
QToolButton#IconBtn {{
    background: {PANEL_3};
    border: 1px solid {BORDER};
    border-radius: 8px;
    color: {TEXT};
    padding: 6px 10px;
    font-size: 14px;
}}
QToolButton#IconBtn:hover {{ border-color: {ACCENT}; color: #FFFFFF; background: #283749; }}
QToolButton#IconBtn:pressed {{ background: {ACCENT_DIM}; }}
QToolButton#IconBtn::menu-indicator {{ image: none; width: 0; }}
QToolButton#Ghost {{
    background: {PANEL_3};
    border: 1px solid {BORDER};
    border-radius: 8px;
    color: {TEXT};
    padding: 4px 8px;
}}
QToolButton#Ghost:hover {{ border-color: {ACCENT}; color: #FFFFFF; }}
QToolButton#Ghost::menu-indicator {{ image: none; width: 0; }}

QFrame#LicenseBar {{
    background: #3A2410;
    border-top: 1px solid #7A4A1D;
    border-bottom: 1px solid #7A4A1D;
}}
QLabel#LicenseText {{ color: #FFD39A; font-size: 13px; font-weight: 600; }}
QLineEdit#LicenseEdit {{
    background: #160D05; color: #FFF1D6;
    border: 2px solid #E8A34D; border-radius: 8px;
    padding: 6px 10px;
    font-family: Consolas; font-size: 14px;
}}
QPushButton#LicenseBtn {{
    background: #F0A63C; color: #1B1004;
    border: 0; border-radius: 8px;
    padding: 8px 16px; font-weight: 700;
}}
QPushButton#LicenseBtn:hover {{ background: #FFB85A; }}
QToolButton#LicenseHide {{
    background: transparent; border: 1px solid #7A4A1D; border-radius: 7px;
    color: #FFD39A; padding: 4px 8px; font-size: 12px;
}}
QToolButton#LicenseHide:hover {{ border-color: #E8A34D; color: #FFF1D6; }}

QToolButton#NavToggle {{
    background: transparent; border: 1px solid {BORDER_SOFT}; border-radius: 7px;
    color: {MUTED}; padding: 4px 8px; font-size: 12px;
}}
QToolButton#NavToggle:hover {{ color: {TEXT}; border-color: {BORDER}; background: {PANEL_3}; }}

QFrame#DockHead {{
    background: {PANEL_2};
    border: 1px solid {BORDER_SOFT};
    border-radius: 9px;
}}
QLabel#DockTitle {{ color: {TEXT}; font-size: 12px; font-weight: 600; }}

/* ---------------- 工作台三区（v5.2.0）：左输入栏 / 主舞台 / 操作条 ---------------- */
QWidget#StudioShell, QWidget#StudioBody, QWidget#StudioRailBody {{ background: transparent; }}
QScrollArea#StudioRail, QScrollArea#StudioScroll {{ background: transparent; border: none; }}
QFrame#StudioStage {{
    background: {PANEL_2};
    border: 1px solid {BORDER_SOFT};
    border-radius: 12px;
}}
QFrame#StudioAction {{
    background: {PANEL};
    border-top: 1px solid {BORDER};
}}
QFrame#StudioStage QTabWidget::pane {{
    border: 1px solid {BORDER_SOFT};
    border-radius: 9px;
    background: #0C1117;
}}
QFrame#StudioStage QTabBar::tab {{
    padding: 5px 10px;
    margin-right: 2px;
}}
"""


# 语义色 → 提示条配色（成功 / 警告 / 错误 / 信息）
_TOAST_KINDS = {
    "ok": ("#17251A", "#8CF0B0", "#2F6A45"),
    "warn": ("#2A2213", "#FFD39A", "#7A5A1D"),
    "err": ("#2A1717", "#FFB4B4", "#5A2A2A"),
    "info": ("#151F33", "#B7C9FF", "#31477F"),
}


def toast(parent, message: str, kind: str = "ok", msec: int = 2200) -> None:
    """在窗口底部显示一条轻量提示（成功/警告/错误/信息）。

    只用于“动作真的完成了”的场景：保存、激活成功、导出完成、清理缓存、
    复制信息等。纯导航/切换/打开对话框的按钮不要调用。

    ``parent`` 可以是窗口，也可以是任意控件（会自动取其所在窗口）。
    """
    if not message:
        return
    try:
        if isinstance(parent, QWidget):
            win = parent.window()
        else:
            win = parent
        if win is None:
            return
        bg, fg, border = _TOAST_KINDS.get(kind, _TOAST_KINDS["info"])
        label = QLabel(f"{message}", win)
        label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        label.setStyleSheet(
            f"background:{bg};color:{fg};border:1px solid {border};"
            "border-radius:8px;padding:7px 12px;font-size:12px;font-weight:600;")
        label.adjustSize()
        x = max(12, (win.width() - label.width()) // 2)
        y = max(12, win.height() - label.height() - 48)
        label.move(x, y)
        label.show()
        label.raise_()
        QTimer.singleShot(int(msec), lambda w=label: _delete_quietly(w))
    except RuntimeError:
        # 窗口正在销毁时忽略：提示条只是锦上添花，不该让程序报错
        return


def _delete_quietly(widget) -> None:
    """延迟销毁提示条；窗口先关闭时对象可能已销毁，忽略即可。"""
    try:
        widget.deleteLater()
    except RuntimeError as exc:
        note_swallowed('app/ui/theme.py:480 _delete_quietly', exc)


def nav_icon(key: str, size: int = 16):
    """加载随包单色 SVG 导航图标，并生成默认/选中两种着色态。

    找不到 SVG 或运行环境缺少 QtSvg 时返回空 QIcon，调用方回退 Unicode 字形。
    """
    from PySide6.QtCore import QByteArray, Qt
    from PySide6.QtGui import QIcon, QPainter, QPixmap
    from ..core.paths import resource_path

    path = resource_path("icons", f"{key}.svg")
    icon = QIcon()
    if not path.is_file():
        return icon
    try:
        from PySide6.QtSvg import QSvgRenderer
        raw = path.read_text(encoding="utf-8")
    except Exception:
        return icon

    def _render(color: str) -> QPixmap:
        data = QByteArray(raw.replace("currentColor", color).encode("utf-8"))
        renderer = QSvgRenderer(data)
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pm)
        renderer.render(painter)
        painter.end()
        return pm

    normal = _render(MUTED)
    active = _render(TEXT)
    icon.addPixmap(normal, QIcon.Mode.Normal, QIcon.State.Off)
    icon.addPixmap(active, QIcon.Mode.Active, QIcon.State.Off)
    icon.addPixmap(active, QIcon.Mode.Selected, QIcon.State.Off)
    icon.addPixmap(active, QIcon.Mode.Normal, QIcon.State.On)
    return icon


def apply_theme(app: QApplication) -> None:
    family = ensure_font()
    app.setStyle("Fusion")
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.WindowText, QColor(TEXT))
    pal.setColor(QPalette.ColorRole.Base, QColor(PANEL_2))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor(PANEL))
    pal.setColor(QPalette.ColorRole.Text, QColor(TEXT))
    pal.setColor(QPalette.ColorRole.Button, QColor(PANEL_3))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(TEXT))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(ACCENT))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#0B1020"))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(PANEL_3))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(TEXT))
    app.setPalette(pal)
    app.setFont(base_font(9))
    app.setStyleSheet(QSS.replace("__FAMILY__", family))
    # v6.2.4：移除了全局“按钮点击即弹提示”的事件过滤器。
    # 原因：它对「浏览…」「关闭」「切换」这类无副作用的按钮也弹“✓ 已执行”，
    # 让用户误以为动作真的执行了。现在只由具体动作显式调用 theme.toast()。
