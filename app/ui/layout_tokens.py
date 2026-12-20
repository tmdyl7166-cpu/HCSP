"""界面排版令牌：间距、字号、区域尺寸统一在这里定义，QSS 与各页面共用。

约定：
- 所有间距只用 4 / 8 / 12 / 16 / 24（8pt 栅格）；
- 中文最小字号 12px（96 DPI 下的可读下限，不再出现 11px）；
- 区域尺寸集中定义，避免各页面各自写死像素；
- v6.2：功能页改为整屏无滚动（FitPage），只有设置页允许纵向滚动。
"""
from __future__ import annotations

# ---- 间距（8pt 栅格）----
SPACE_XS = 4
SPACE_S = 8
SPACE_M = 12
SPACE_L = 16
SPACE_XL = 24

# ---- 窗口与区域尺寸 ----
TOPBAR_H = 48
STATUSBAR_H = 24
LICENSEBAR_H = 0          # 激活条改为顶栏胶囊，不再占用整行高度
SIDEBAR_W = 184
SIDEBAR_COMPACT_W = 56
INSPECTOR_W = 300
DOCK_HEAD_H = 0           # 底部 Dock 不再常驻折叠头
DOCK_MIN_H = 200
DOCK_MAX_H = 260
CONTENT_MAX_W = 1280      # 仅设置页使用

# ---- 页面 ----
PAGE_MARGIN_L = 12
PAGE_MARGIN_T = 12
PAGE_MARGIN_R = 12
PAGE_MARGIN_B = 12
PAGE_GAP = 12
PAGE_HEAD_H = 44

# ---- 工作台（AI / AR / 虚拟摄像头）----
STUDIO_RAIL_W = 320
STUDIO_RAIL_MIN_W = 272
STUDIO_RAIL_MAX_W = 340
STUDIO_RAIL_RATIO = 0.28
STUDIO_AR_RAIL_W = 320
STUDIO_CAMERA_RAIL_W = 320
STUDIO_RIGHT_W = 300
STUDIO_RIGHT_MIN_W = 280
STUDIO_RIGHT_MAX_W = 320
STUDIO_RIGHT_RATIO = 0.24
STUDIO_STAGE_MIN_W = 320
STUDIO_STAGE_MIN_H = 0    # 舞台不再设最小高，由画布等比自适应
STUDIO_ACTION_H = 52      # 舒适；紧凑 48 / 致密 44
STUDIO_BREAKPOINT_W = 900  # 页面可用宽低于该值：舞台在上、控制条在下
STUDIO_THREE_COL_W = 1340  # 页面可用宽不低于该值才启用三栏
STUDIO_WIDE_W = 1080       # 兼容旧引用
STUDIO_MEDIUM_W = 900      # 兼容旧引用
STUDIO_RAIL_COMPACT_H = 150

MEDIA_MAIN_MIN_W = 120
MEDIA_MAIN_MIN_H = 180
MEDIA_THUMB_MIN = 56

# 最小尺寸按逻辑像素设；实际启动时仍会按当前屏幕可用区动态钳制
WINDOW_MIN_W = 1000
WINDOW_MIN_H = 600
WINDOW_MAX_W = 1600
WINDOW_MAX_H = 980
WINDOW_DEFAULT_W = 1440
WINDOW_DEFAULT_H = 900
WINDOW_MARGIN_W = 80      # 兼容旧引用
WINDOW_MARGIN_H = 40      # 兼容旧引用
WINDOW_GEO_VERSION = 2    # 几何策略版本：旧版本保存的坐标不再直接恢复

# ---- 响应式阈值 ----
RESPONSIVE_COMPACT_W = 1120   # 窗口宽小于该值时，侧栏自动收起为图标栏
DOCK_AUTO_EXPAND_H = 99999    # 历史兼容；底部面板不再按高度自动展开
INSPECTOR_AUTO_W = 99999      # 历史兼容；参数面板不再随宽度自动展开

# ---- 自适应密度（按页面可视高度）----
DENSITY_COMFORT_H = 700
DENSITY_COMPACT_H = 600
THUMB_SIZES = {
    "comfort": (96, 144),
    "compact": (56, 84),
    "dense": (48, 72),
}
DENSITY_METRICS = {
    "comfort": {"margin": 12, "gap": 12, "header": 44, "action": 52,
                "card_pad": (14, 12), "thumb": (96, 144), "subtitle": True},
    "compact": {"margin": 10, "gap": 10, "header": 40, "action": 48,
                "card_pad": (8, 8), "thumb": (56, 84), "subtitle": True},
    "dense": {"margin": 8, "gap": 8, "header": 36, "action": 44,
              "card_pad": (8, 8), "thumb": (48, 72), "subtitle": False},
}


def density_for_height(page_h: int) -> str:
    if page_h >= DENSITY_COMFORT_H:
        return "comfort"
    if page_h >= DENSITY_COMPACT_H:
        return "compact"
    return "dense"


def density_metrics(density: str) -> dict:
    return dict(DENSITY_METRICS.get(density, DENSITY_METRICS["compact"]))


def thumb_size(density: str) -> tuple[int, int]:
    return tuple(THUMB_SIZES.get(density, THUMB_SIZES["compact"]))


def rail_width(avail: int) -> int:
    """工作台左栏宽度：随页面可用宽按比例缩放，限制在 [272, 340]。"""
    return max(STUDIO_RAIL_MIN_W, min(STUDIO_RAIL_MAX_W, int(avail * STUDIO_RAIL_RATIO)))


def right_width(avail: int) -> int:
    """工作台右栏宽度（仅三栏）：随页面可用宽按比例缩放，限制在 [280, 320]。"""
    return max(STUDIO_RIGHT_MIN_W, min(STUDIO_RIGHT_MAX_W, int(avail * STUDIO_RIGHT_RATIO)))


# ---- 字号（px）----
FS_PAGE_TITLE = 18
FS_CARD_TITLE = 14
FS_BODY = 13
FS_AUX = 12
FS_BIG = 24

# ---- 按钮高度（统一，避免各页自行写死）----
BTN_PRIMARY_H = 34
BTN_SECONDARY_H = 30
BTN_GHOST_H = 28
BTN_CHIP_H = 26

# ---- 最小可读字号（中文下限，再小就改用辅助说明）----
FS_MIN = 12

# ---- 圆角 ----
RADIUS_CARD = 12
RADIUS_CTRL = 8

# ---- 表单字段宽度（栅格里不跟着窗口无限拉伸，保持成组）----
FIELD_W = 150            # 数值输入框
FIELD_W_L = 240          # 下拉框 / 文本行

# ---- 卡片 ----
CARD_PAD_L = 14
CARD_PAD_T = 12
CARD_PAD_R = 14
CARD_PAD_B = 12
CARD_GAP = 12
CARD_ROW_GAP = 8

# ---- 侧边栏图标（Unicode 字形，不需要额外资源）----
NAV_GLYPHS: dict[str, str] = {
    "overview": "▣",
    "ai": "✦",
    "ar": "◈",
    "outputs": "▧",
    "camera": "◉",
    "settings": "⚙",
}
NAV_ITEM_H = 40


def nav_text(index: int, key: str, title: str, compact: bool = False) -> str:
    """导航项文字：折叠模式只留图标；宽模式为「图标 + 名称」。

    v6.2.4：去掉原先的「01  02  …」序号前缀——序号既占宽度又把注意力
    引到无意义的数字上，图标 + 名称已经足够区分。
    """
    glyph = NAV_GLYPHS.get(key, "•")
    if compact:
        return glyph
    return f"{glyph} {title}"
