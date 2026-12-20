"""界面排版令牌：间距、字号、区域尺寸统一在这里定义，QSS 与各页面共用。

约定：
- 所有间距只用 4 / 8 / 12 / 16 / 24（8pt 栅格）；
- 中文最小字号 12px（96 DPI 下的可读下限，不再出现 11px）；
- 区域尺寸集中定义，避免各页面各自写死像素。
"""
from __future__ import annotations

# ---- 间距（8pt 栅格）----
SPACE_XS = 4
SPACE_S = 8
SPACE_M = 12
SPACE_L = 16
SPACE_XL = 24

# ---- 窗口与区域尺寸 ----
TOPBAR_H = 56
LICENSEBAR_H = 44
SIDEBAR_W = 224
SIDEBAR_COMPACT_W = 68
INSPECTOR_W = 320
DOCK_HEAD_H = 36
DOCK_MIN_H = 220
DOCK_MAX_H = 300
CONTENT_MAX_W = 1180

# ---- 工作台（AI / AR / 虚拟摄像头）----
# 舞台优先：左栏只放输入，中央画框占满剩余高度，底部操作条常驻。
STUDIO_RAIL_W = 360
STUDIO_RAIL_MIN_W = 320
STUDIO_AR_RAIL_W = 340
STUDIO_CAMERA_RAIL_W = 340
STUDIO_STAGE_MIN_W = 420
STUDIO_STAGE_MIN_H = 460
STUDIO_ACTION_H = 56
STUDIO_BREAKPOINT_W = 860       # 页面宽度低于该值：舞台在上、输入栏在下
STUDIO_WIDE_W = 1080            # 页面宽度不低于该值：左栏 360 + 主舞台
STUDIO_MEDIUM_W = 860           # 左栏 320 + 主舞台
STUDIO_RAIL_COMPACT_H = 240     # 窄屏时输入栏最大高度（内部滚动）
# v6.0.1：AI 页三栏（输入 | 2:3 画布 | 作图 AI + 方案反馈）
STUDIO_RIGHT_W = 330            # 右栏宽度（宽屏三栏）
STUDIO_RIGHT_MIN_W = 300        # 右栏最小宽度
STUDIO_THREE_COL_W = 1020       # 页面可用宽度不低于该值才启用三栏（否则右栏并入左栏）
MEDIA_MAIN_MIN_W = 280
MEDIA_MAIN_MIN_H = 220
MEDIA_THUMB_MIN = 88
# 最小尺寸按 1366×768 笔记本可用的工作区设：再大就会在小屏上被系统压出屏幕
WINDOW_MIN_W = 1024
WINDOW_MIN_H = 680
WINDOW_DEFAULT_W = 1440
WINDOW_DEFAULT_H = 900
WINDOW_MARGIN_W = 80      # 默认宽度 = 屏幕可用宽 - 该值
WINDOW_MARGIN_H = 40      # 默认高度 = 屏幕可用高 - 该值
# ---- 响应式阈值（启动时按窗口尺寸自动调整，用户手动调整过后不再自动改）----
RESPONSIVE_COMPACT_W = 1280   # 窗口宽小于该值时，侧栏自动收起为图标栏
DOCK_AUTO_EXPAND_H = 1100     # 仅作历史兼容；v5.2.0 起底部面板默认折叠，不再自动展开
INSPECTOR_AUTO_W = 1500       # 窗口宽不小于该值时，参数面板默认展开（仅 AI 页）

# ---- 字号（px）----
FS_PAGE_TITLE = 20
FS_CARD_TITLE = 14
FS_BODY = 13
FS_AUX = 12
FS_BIG = 24

# ---- 圆角 ----
RADIUS_CARD = 12
RADIUS_CTRL = 8

# ---- 表单字段宽度（栅格里不跟着窗口无限拉伸，保持成组）----
FIELD_W = 150            # 数值输入框
FIELD_W_L = 240          # 下拉框 / 文本行

# ---- 卡片 ----
CARD_PAD_L = 16
CARD_PAD_T = 14
CARD_PAD_R = 16
CARD_PAD_B = 16
CARD_GAP = 16
CARD_ROW_GAP = 8

# ---- 页面 ----
# v6.0.1：页边距与间距收紧，把垂直空间让给 2:3 画布
PAGE_MARGIN_L = 16
PAGE_MARGIN_T = 12
PAGE_MARGIN_R = 16
PAGE_MARGIN_B = 12
PAGE_GAP = 12

# ---- 侧边栏图标（Unicode 字形，不需要额外资源）----
NAV_GLYPHS: dict[str, str] = {
    "overview": "▣",
    "ai": "✦",
    "ar": "◈",
    "outputs": "▧",
    "camera": "⌾",
    "settings": "⚙",
}
NAV_ITEM_H = 44


def nav_text(index: int, key: str, title: str, compact: bool = False) -> str:
    """导航项文字：宽模式带序号与图标，折叠模式只留图标。"""
    glyph = NAV_GLYPHS.get(key, "•")
    if compact:
        return glyph
    return f"{index:02d}   {glyph}   {title}"