# -*- coding: utf-8 -*-
"""B1/B6 主题：PALETTES（B 轨唯一来源）+ QSS / 应用字体 / pyqtgraph 配色。

v3.2.0 现代外观：QSS 全量重写为“工作台”风格（白色圆角卡片、发丝描边、
清晰字号层级、浅色/深色一致）。**旧 PALETTES 键的值保持不变**：export_figs /
plotting / preview 会读取这些键生成 PNG/PPTX/预览，改色会破坏 v1 字节级
oracle。所有新视觉只新增 UI-only token，或只改 QSS。

模块级不 import Qt：QFont 只在 build_app_font() 内延迟导入；QSS 图标只在
build_stylesheet() 内延迟调用 icons（QImage 不需要 QApplication），这样
ui_qt.export_figs（headless 导出渲染器）复用 PALETTES 时不会拉起 Qt。
"""
import hashlib
from string import Template

from ..io.prefs import read_prefs, write_prefs

# --------------------------------------------------------------------------- #
# v3.3.0 UI-only 字阶 + 图表 chrome（评审 U5/U14，ui-plan-v3.3.0.md §1.1/§1.5）
#
# 4 级字阶：context 9.5pt / body 10pt / aux 9pt / axis·chip 9pt（轴标题 9.5pt）。
# 这里是**数值唯一来源**：PALETTES 的 *PT 字符串 token 与 plotting.py 的 QFont
# （ui_tick_font / ui_axis_label_font）都从这些常量派生，避免两处各写一份。
# --------------------------------------------------------------------------- #
CONTEXT_POINT_SIZE = 9.5      # 卡内上下文小标签（600 字重 / MUTED / 字距 0.4px）
BODY_POINT_SIZE = 10.0        # 按钮/菜单/列表主名/输入框/正文
AUX_POINT_SIZE = 9.0          # 次级文字/维度/计数 chip/COLOR MAP/状态栏右栏
CHIP_POINT_SIZE = 9.0         # 热图读数 chip（等宽数字）
STATUS_POINT_SIZE = 9.5       # 状态栏左栏读数（等宽数字）
AXIS_TICK_POINT_SIZE = 9.0    # 图轴/色标刻度（等宽数字，plotting.ui_tick_font）
AXIS_LABEL_POINT_SIZE = 9.5   # 图轴/色标标题（plotting.ui_axis_label_font）
# 图表网格 alpha 按主题取（评审 U14：dark 网格在深底上偏亮，由 0.22 降到 0.14）。
GRID_ALPHA = {"light": 0.20, "dark": 0.14}


def _pt_token(point_size):
    """数值字号 -> QSS token 文本（9.0 -> "9pt"，9.5 -> "9.5pt"）。"""
    text = ("%.2f" % float(point_size)).rstrip("0").rstrip(".")
    return text + "pt"


# --------------------------------------------------------------------------- #
# 主题调色板：旧键（v1 语义，export_figs/plotting/preview 共用，禁止改值）
# + v3.2.0 新增的 UI-only token（QSS 使用，导出不读取）。
# --------------------------------------------------------------------------- #
PALETTES = {
    "light": {
        # ---- v1 语义键：值冻结（见模块 docstring / v3.2.0-ui-plan.md §2）----
        "APP_BG": "#E9EEF5", "PANEL_BG": "#FFFFFF", "PLOT_BG": "#F8FAFC",
        "BORDER": "#E4E9F1", "TEXT": "#172033", "MUTED": "#64748B",
        "ACCENT": "#2563EB", "ACCENT_HOVER": "#1D4ED8", "ACCENT_SOFT": "#E8F0FE",
        "ACCENT_FG": "#FFFFFF", "SUCCESS": "#16A34A", "DANGER": "#E11D48",
        "HOVER_BG": "#E2E8F0", "PRESS_BG": "#CBD5E1", "SOFT_BG": "#F1F5F9",
        "FIELD_BG": "#FFFFFF", "FIELD_ALT": "#F8FAFC",
        "LOCK_ACTIVE": "#DBEAFE", "LOCK_NORMAL": "#F1F5F9",
        "MENUBAR_BG": "#172033", "MENUBAR_FG": "#E2E8F0",
        "MENUBAR_HOVER": "#273449", "MENUBAR_ACTIVE_FG": "#FFFFFF",
        "TOOLTIP_BG": "#172033", "TOOLTIP_FG": "#E2E8F0",
        "STATUS_BG": "#172033", "STATUS_FG": "#CBD5E1",
        "AXIS": "#CBD5E1", "GRID": "#DDE4EE",
        "SCROLL_BG": "#CBD5E1", "SCROLL_TROUGH": "#F1F5F9",
        "TR_CUR": "#2563EB", "BL_CUR": "#059669",
        "MARKER": "#E11D48", "RETAINED": "#8888CC",
        # ---- v3.2.0 UI-only token（QSS）----
        "APP_BG_TOP": "#F2F6FC",
        "CARD_BG": "#FFFFFF", "CARD_BORDER": "#E2E8F2",
        "CARD_RADIUS": "14px",
        "HEADER_BG": "#FFFFFF", "HEADER_FG": "#334155",
        "HEADER_HOVER": "#EEF3FA", "HEADER_BORDER": "#E2E8F2",
        "STATUS_BAR_BG": "#FFFFFF", "STATUS_BAR_FG": "#64748B",
        "STATUS_BORDER": "#E2E8F2",
        "INSET_BG": "#F6F8FC",
        "CHIP_BG": "#F1F5F9", "CHIP_BORDER": "#E2E8F0",
        "CHIP_ACTIVE_BG": "#E8F0FE",
        "DIVIDER": "#E8EDF5", "MUTED_2": "#94A3B8",
        "FOCUS_BORDER": "#2563EB",
        "MENU_RADIUS": "8px",
        "CONTROL_H": "28px",
        "TITLE_PT": "12pt", "CONTROLS_TITLE_PT": "20pt",
        "SUBTITLE_PT": _pt_token(AUX_POINT_SIZE),
        "EYEBROW_PT": _pt_token(AUX_POINT_SIZE),
        # ---- v3.3.0 字阶 token（数值见模块常量；两套 palette 同值）----
        # 旧 BODY_PT=9pt / EYEBROW_PT=8pt 由 4 级字阶取代（U5：不再用 8pt 小字）。
        "CONTEXT_PT": _pt_token(CONTEXT_POINT_SIZE),
        "BODY_PT": _pt_token(BODY_POINT_SIZE),
        "AUX_PT": _pt_token(AUX_POINT_SIZE),
        "CHIP_PT": _pt_token(CHIP_POINT_SIZE),
        "STATUS_PT": _pt_token(STATUS_POINT_SIZE),
        "DIALOG_TITLE_PT": "16pt",     # 对话框展示级标题（不在正文字阶内）
        "MONO_FAMILY": "Cascadia Mono, Consolas, monospace",
        "PRIMARY_FG": "#FFFFFF",
        "PREVIEW_BG": "#FFFFFF",
        "DIALOG_BG": "#F2F6FC",
    },
    "dark": {
        # ---- v1 语义键（值冻结）----
        "APP_BG": "#0F172A", "PANEL_BG": "#1E293B", "PLOT_BG": "#0B1220",
        "BORDER": "#334155", "TEXT": "#E2E8F0", "MUTED": "#94A3B8",
        "ACCENT": "#60A5FA", "ACCENT_HOVER": "#93C5FD", "ACCENT_SOFT": "#1E3A5F",
        "ACCENT_FG": "#0B1220", "SUCCESS": "#4ADE80", "DANGER": "#FB7185",
        "HOVER_BG": "#334155", "PRESS_BG": "#475569", "SOFT_BG": "#243347",
        "FIELD_BG": "#243347", "FIELD_ALT": "#1B2A3D",
        "LOCK_ACTIVE": "#1E3A5F", "LOCK_NORMAL": "#243347",
        "MENUBAR_BG": "#0B1220", "MENUBAR_FG": "#CBD5E1",
        "MENUBAR_HOVER": "#1E293B", "MENUBAR_ACTIVE_FG": "#FFFFFF",
        "TOOLTIP_BG": "#334155", "TOOLTIP_FG": "#F1F5F9",
        "STATUS_BG": "#0B1220", "STATUS_FG": "#94A3B8",
        "AXIS": "#475569", "GRID": "#233247",
        "SCROLL_BG": "#475569", "SCROLL_TROUGH": "#1E293B",
        "TR_CUR": "#60A5FA", "BL_CUR": "#34D399",
        "MARKER": "#FB7185", "RETAINED": "#A5B4FC",
        # ---- v3.2.0 UI-only token ----
        "APP_BG_TOP": "#111C31",
        "CARD_BG": "#1E293B", "CARD_BORDER": "#2A3A55",
        "CARD_RADIUS": "14px",
        "HEADER_BG": "#0D1728", "HEADER_FG": "#CBD5E1",
        "HEADER_HOVER": "#1B2A42", "HEADER_BORDER": "#22314B",
        "STATUS_BAR_BG": "#0D1728", "STATUS_BAR_FG": "#94A3B8",
        "STATUS_BORDER": "#22314B",
        "INSET_BG": "#17243A",
        "CHIP_BG": "#1C2B44", "CHIP_BORDER": "#2A3A55",
        "CHIP_ACTIVE_BG": "#1E3A5F",
        "DIVIDER": "#25344D", "MUTED_2": "#7C8BA3",
        "FOCUS_BORDER": "#60A5FA",
        "MENU_RADIUS": "8px",
        "CONTROL_H": "28px",
        "TITLE_PT": "12pt", "CONTROLS_TITLE_PT": "20pt",
        "SUBTITLE_PT": _pt_token(AUX_POINT_SIZE),
        "EYEBROW_PT": _pt_token(AUX_POINT_SIZE),
        # ---- v3.3.0 字阶 token（与 light 同值，见模块常量）----
        "CONTEXT_PT": _pt_token(CONTEXT_POINT_SIZE),
        "BODY_PT": _pt_token(BODY_POINT_SIZE),
        "AUX_PT": _pt_token(AUX_POINT_SIZE),
        "CHIP_PT": _pt_token(CHIP_POINT_SIZE),
        "STATUS_PT": _pt_token(STATUS_POINT_SIZE),
        "DIALOG_TITLE_PT": "16pt",     # 对话框展示级标题（不在正文字阶内）
        "MONO_FAMILY": "Cascadia Mono, Consolas, monospace",
        "PRIMARY_FG": "#0B1220",
        "PREVIEW_BG": "#1E293B",
        "DIALOG_BG": "#0F172A",
    },
}
THEME_MODES = ("light", "dark")
THEMES = THEME_MODES                 # ("light", "dark")
DEFAULT_THEME = "light"
FONT_FAMILY = "Segoe UI Variable Text"
# 中文回退：Qt6 的 QFont.setFamilies 会按顺序找第一个装得上的字体。
FONT_FAMILIES = ("Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI")
BASE_FONT_POINT_SIZE = BODY_POINT_SIZE   # v3.3.0：9.5 -> 10pt（U5 正文字号）

# 色图清单：B2 起 **本文件是 B 轨唯一来源**（verification-b1.md N10 / b2-plan D10）。
# 与 v1 TAApp.CMAP_CHOICES 逐项一致，controls.cmap_combo 与渲染 LUT 都从这里取；
# v1 那份副本等 B6 删除 ui/ 时一并收敛，勿再在别处复制。
CMAP_CHOICES = [
    "RdBu_r", "seismic", "coolwarm", "bwr", "Spectral",
    "viridis", "plasma", "inferno", "magma", "turbo",
    "cividis", "jet", "twilight", "RdYlBu", "rainbow",
]
DEFAULT_CMAP = "RdBu_r"


# --------------------------------------------------------------------------- #
# QSS 图标：Qt 样式表不能内嵌 SVG/位图；运行时用 QPainter 生成 PNG 再写 url()。
# 打包已排除 QtSvg，因此这里只依赖 QtGui（QImage/QPainter）。
# --------------------------------------------------------------------------- #
def _slug(color):
    return hashlib.md5(str(color).encode("utf-8")).hexdigest()[:8]


def _qss_icon_urls(mode):
    """生成当前主题需要的 QSS 图标，返回 token -> 绝对 URL（失败为空串）。"""
    from . import icons

    palette = PALETTES[normalize_theme(mode)]
    muted = palette["MUTED"]
    muted_2 = palette["MUTED_2"]
    accent = palette["ACCENT"]
    check_fg = palette["PRIMARY_FG"]
    urls = {
        "CHEVRON_URL": icons.qss_icon_url(
            "chevron_%s_%s" % (mode, _slug(muted)),
            lambda painter, size: icons.draw_chevron_down(painter, size, muted),
            size=24),
        "ARROW_RIGHT_URL": icons.qss_icon_url(
            "arrow_right_%s_%s" % (mode, _slug(muted_2)),
            lambda painter, size: icons.draw_chevron_right(
                painter, size, muted_2),
            size=24),
        "CHECK_URL": icons.qss_icon_url(
            "check_%s_%s" % (mode, _slug(check_fg)),
            lambda painter, size: icons.draw_check(painter, size, check_fg),
            size=24),
        "MENU_CHECK_URL": icons.qss_icon_url(
            "menu_check_%s_%s" % (mode, _slug(accent)),
            lambda painter, size: icons.draw_check(painter, size, accent),
            size=24),
        "RADIO_DOT_URL": icons.qss_icon_url(
            "radio_dot_%s_%s" % (mode, _slug(check_fg)),
            lambda painter, size: icons.draw_radio_dot(
                painter, size, check_fg),
            size=24),
    }
    return urls


# QSS 模板：$TOKEN 全部来自 PALETTES[mode] + _qss_icon_urls()；
# substitute 后不允许再有 $ 残留。
QSS_TEMPLATE = Template("""
* {
    outline: 0;
}
QMainWindow {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                stop:0 $APP_BG_TOP, stop:1 $APP_BG);
}
QWidget#central {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                stop:0 $APP_BG_TOP, stop:1 $APP_BG);
}
QWidget {
    color: $TEXT;
}
QLabel {
    color: $TEXT;
    background: transparent;
}
QLabel:disabled {
    color: $MUTED;
}

/* ------------------------------- 菜单栏 ------------------------------- */
QMenuBar {
    background: $HEADER_BG;
    color: $HEADER_FG;
    border: none;
    border-bottom: 1px solid $HEADER_BORDER;
    padding: 0 8px;
    min-height: 32px;
    font-size: $BODY_PT;
}
QMenuBar::item {
    background: transparent;
    color: $HEADER_FG;
    padding: 6px 12px;
    margin: 2px 1px;
    border-radius: 8px;
}
QMenuBar::item:selected {
    background: $HEADER_HOVER;
    color: $TEXT;
}
QMenuBar::item:pressed {
    background: $CHIP_ACTIVE_BG;
    color: $TEXT;
}
QMenu {
    background: $CARD_BG;
    color: $TEXT;
    border: 1px solid $CARD_BORDER;
    border-radius: $MENU_RADIUS;
    padding: 6px;
    font-size: $BODY_PT;
}
QMenu::item {
    background: transparent;
    /* v3.3.0：正文 10pt 后行高随字号微调（7px -> 6px 垂直内边距，菜单不显臃肿）。 */
    padding: 6px 30px 6px 32px;
    border-radius: 6px;
    margin: 1px 2px;
}
QMenu::item:selected {
    background: $CHIP_ACTIVE_BG;
    color: $TEXT;
}
QMenu::item:disabled {
    color: $MUTED_2;
}
QMenu::item:checked {
    color: $ACCENT;
}
QMenu::indicator {
    width: 14px;
    height: 14px;
    left: 10px;
}
QMenu::indicator:checked {
    image: url("$MENU_CHECK_URL");
}
QMenu::separator {
    height: 1px;
    background: $DIVIDER;
    margin: 6px 10px;
}
QMenu::right-arrow {
    image: url("$ARROW_RIGHT_URL");
    width: 10px;
    height: 10px;
    right: 10px;
}

/* ------------------------------- 状态栏 ------------------------------- */
QStatusBar {
    background: $STATUS_BAR_BG;
    color: $STATUS_BAR_FG;
    border: none;
    border-top: 1px solid $STATUS_BORDER;
    min-height: 30px;
}
QStatusBar::item {
    border: none;
}
QStatusBar QLabel {
    background: transparent;
    color: $STATUS_BAR_FG;
    font-size: $STATUS_PT;
    padding: 0 10px;
}
/* v3.3.0（U6）：左栏读数是「仪器面板」——等宽数字 9.5pt（λ/t/mOD 固定单位）；
   右栏是数据集辅助信息，保持 aux 9pt（可读性下限，不得再小）。 */
QLabel#status_label {
    font-family: $MONO_FAMILY;
    font-size: $STATUS_PT;
}
QLabel#status_right {
    color: $MUTED_2;
    font-size: $AUX_PT;
}
QWidget#menubar_corner_bar {
    background: transparent;
    border: none;
}
QToolButton#help_button {
    background: $CHIP_BG;
    color: $HEADER_FG;
    border: 1px solid $CHIP_BORDER;
    border-radius: 8px;
    min-width: 14px;
    min-height: 20px;
    padding: 2px 8px;
    margin: 0px;
    font-weight: 700;
    font-size: $BODY_PT;
}
QToolButton#help_button:hover {
    background: $HEADER_HOVER;
    color: $TEXT;
    border-color: $ACCENT;
}
QToolButton#help_button:pressed {
    background: $PRESS_BG;
}
QToolButton#help_button:focus {
    border: 1px solid $FOCUS_BORDER;
}
QToolButton#help_button:disabled {
    color: $MUTED_2;
    background: $INSET_BG;
}
QToolButton#lang_button {
    background: $CHIP_BG;
    color: $HEADER_FG;
    border: 1px solid $CHIP_BORDER;
    border-radius: 8px;
    min-width: 22px;
    min-height: 20px;
    padding: 2px 10px;
    margin: 0px;
    font-weight: 600;
    font-size: $BODY_PT;
}
QToolButton#lang_button:hover {
    background: $HEADER_HOVER;
    color: $TEXT;
    border-color: $ACCENT;
}
QToolButton#lang_button:pressed {
    background: $PRESS_BG;
}
QToolButton#lang_button:focus {
    border: 1px solid $FOCUS_BORDER;
}
QToolButton#lang_button:disabled {
    color: $MUTED_2;
    background: $INSET_BG;
}

/* ------------------------------ 卡片/标题 ----------------------------- */
QFrame#panel_heat, QFrame#panel_tr, QFrame#panel_bl, QFrame#panel_controls {
    background: $CARD_BG;
    border: 1px solid $CARD_BORDER;
    border-radius: $CARD_RADIUS;
}
/* v3.2.3：控制卡去掉 WORKSPACE / Data controls / DATASETS 标题，仅保留
   COLOR MAP 小节标签（顶行由 Open CSV + 计数 + 删除按钮组成）。 */
QLabel#cmap_label {
    color: $MUTED;
    font-size: $AUX_PT;
    font-weight: 600;
}
QLabel#file_count_label {
    background: $CHIP_BG;
    color: $MUTED;
    border: 1px solid $CHIP_BORDER;
    border-radius: 9px;
    padding: 1px 8px;
    font-size: $AUX_PT;
}
/* v3.3.0：热图读数 chip 9pt 等宽数字（U5/U6）；内边距保持紧凑，
   总高 ≈23px，T2 把它移入卡顶栏后不会撑高 32px 顶栏。 */
QLabel#panel_heat_readout {
    background: $CHIP_BG;
    color: $MUTED;
    border: 1px solid $CHIP_BORDER;
    border-radius: 9px;
    padding: 2px 10px;
    font-size: $CHIP_PT;
    font-family: $MONO_FAMILY;
}
/* v3.3.1：U1（卡内 context 标签）按用户要求回退，QLabel[role="context"]
   样式随之移除；CONTEXT_PT token 保留（UI-only，不参与 QSS/导出）。 */
QFrame#range_group {
    background: $CHIP_BG;
    border: 1px solid $CHIP_BORDER;
    border-radius: 9px;
}
QFrame#bl_avg_pill, QFrame#tr_avg_pill {
    background: $CARD_BG;
    border: 1px solid $CARD_BORDER;
    border-radius: 10px;
}
QFrame#bl_avg_pill QLabel, QFrame#tr_avg_pill QLabel {
    color: $MUTED;
    font-size: $AUX_PT;
    background: transparent;
}
QFrame#bl_avg_pill QLabel#bl_avg_info_label,
QFrame#tr_avg_pill QLabel#tr_avg_info_label {
    font-family: $MONO_FAMILY;
}
QFrame#bl_avg_pill QLineEdit, QFrame#tr_avg_pill QLineEdit {
    min-height: 14px;
    max-height: 22px;
    padding: 1px 6px;
    border-radius: 6px;
    font-size: $AUX_PT;
}
QFrame#bl_avg_pill QPushButton, QFrame#tr_avg_pill QPushButton {
    min-height: 14px;
    max-height: 22px;
    padding: 1px 8px;
    border-radius: 6px;
    font-size: $AUX_PT;
}
QFrame#range_divider {
    background: $CHIP_BORDER;
    max-width: 1px;
}
QPushButton[role="range"] {
    background: transparent;
    /* v3.3.0：透明 1px 边占位，checked 时换成 $ACCENT 边不会让图标位移。 */
    border: 1px solid transparent;
    border-radius: 7px;
    /* 按钮在面板里用 30×26 固定尺寸装 20×18 图标；min-height/padding 必须
       小于全局 QPushButton，否则 sizeHint 会大于固定尺寸（v3.2 复核 D4 边角）。 */
    min-height: 0px;
    padding: 1px;
    margin: 0px;
}
QPushButton[role="range"]:hover {
    background: $HEADER_HOVER;
}
QPushButton[role="range"]:checked {
    background: $CHIP_ACTIVE_BG;
    border: 1px solid $ACCENT;
}
QPushButton[role="range"]:pressed {
    background: $PRESS_BG;
}
QPushButton[role="range"]:focus {
    border: 1px solid $FOCUS_BORDER;
}
QPushButton[role="range"]:disabled {
    background: transparent;
}
QPushButton[role="icon"] {
    background: transparent;
    border: none;
    border-radius: 7px;
    /* 固定 26×26 图标按钮；QSS 的 min/max 会覆盖 setFixedSize，需显式给足。 */
    min-width: 26px;
    max-width: 26px;
    min-height: 26px;
    max-height: 26px;
    padding: 0px;
    margin: 0px;
}
QPushButton[role="icon"]:hover {
    background: $HEADER_HOVER;
}
QPushButton[role="icon"]:pressed {
    background: $PRESS_BG;
}
QPushButton[role="icon"]:focus {
    background: $CHIP_BG;
    border: 1px solid $FOCUS_BORDER;
}
QPushButton[role="icon"]:disabled {
    background: transparent;
}

/* ------------------------------- 按钮 ------------------------------- */
/* v3.3.0（U9）：按钮高度三档 = 主 32 / 次 28 / 图标 26；正文 10pt。
   padding(4+4) + min-height 18 + 1px 边 = 28（次控件）。 */
QPushButton {
    background: $SOFT_BG;
    color: $TEXT;
    border: 1px solid $CARD_BORDER;
    border-radius: 8px;
    padding: 4px 12px;
    min-height: 18px;
    font-size: $BODY_PT;
}
QPushButton:hover {
    background: $HOVER_BG;
    border-color: $CHIP_BORDER;
}
QPushButton:pressed {
    background: $PRESS_BG;
}
QPushButton:checked {
    background: $CHIP_ACTIVE_BG;
    color: $TEXT;
    border: 1px solid $ACCENT;
}
QPushButton:focus {
    border: 1px solid $FOCUS_BORDER;
}
QPushButton:disabled {
    color: $MUTED_2;
    background: $INSET_BG;
    border-color: $DIVIDER;
}
/* v3.3.0（U11）：QToolButton 五态（menubar 语言 pill / 图标工具按钮）。 */
QToolButton {
    background: transparent;
    color: $TEXT;
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 3px 8px;
    font-size: $BODY_PT;
}
QToolButton:hover {
    background: $HEADER_HOVER;
    border-color: $CHIP_BORDER;
}
QToolButton:pressed {
    background: $PRESS_BG;
}
QToolButton:checked {
    background: $CHIP_ACTIVE_BG;
    border: 1px solid $ACCENT;
}
QToolButton:focus {
    border: 1px solid $FOCUS_BORDER;
}
QToolButton:disabled {
    color: $MUTED_2;
    background: $INSET_BG;
}
QPushButton[primary="true"], QToolButton#tr_fit_button {
    background: $ACCENT;
    color: $PRIMARY_FG;
    border: 1px solid $ACCENT;
    font-weight: 600;
}
QPushButton[primary="true"] {
    /* 主按钮 32px：min-height 20 + padding(5+5) + 1px 边 = 32。 */
    padding: 5px 14px;
    min-height: 20px;
}
QPushButton[primary="true"]:hover, QToolButton#tr_fit_button:hover {
    background: $ACCENT_HOVER;
    border-color: $ACCENT_HOVER;
}
QPushButton[primary="true"]:pressed, QToolButton#tr_fit_button:pressed {
    background: $ACCENT_HOVER;
}
QPushButton[primary="true"]:disabled, QToolButton#tr_fit_button:disabled {
    background: $MUTED_2;
    border-color: $MUTED_2;
    color: $CARD_BG;
}
/* 主按钮 32px（U9 第一档）：min-height 22 + padding(4+4) + 1px 边 = 32。
   控件自身 setMinimumHeight(32) 与此一致，1040×743 下顶行不挤压。 */
QPushButton#open_csv_button {
    background: $ACCENT;
    color: $PRIMARY_FG;
    border: 1px solid $ACCENT;
    border-radius: 10px;
    font-weight: 600;
    padding: 4px 16px;
    min-height: 22px;
}
QPushButton#open_csv_button:hover {
    background: $ACCENT_HOVER;
    border-color: $ACCENT_HOVER;
}
QPushButton#open_csv_button:pressed {
    background: $ACCENT_HOVER;
}
QFrame#tr_norm_group, QFrame#bl_norm_group {
    background: transparent;
    border: none;
}
QToolButton#tr_norm_button, QToolButton#bl_norm_button {
    background: $SOFT_BG;
    color: $ACCENT;
    border: 1px solid $ACCENT;
    border-top-left-radius: 7px;
    border-bottom-left-radius: 7px;
    border-top-right-radius: 0px;
    border-bottom-right-radius: 0px;
    padding: 3px 8px;
    font-weight: 600;
}
QToolButton#tr_norm_button:hover, QToolButton#bl_norm_button:hover {
    background: $CHIP_ACTIVE_BG;
    border-color: $ACCENT_HOVER;
    color: $ACCENT_HOVER;
}
QToolButton#tr_norm_button:checked, QToolButton#bl_norm_button:checked {
    background: $ACCENT;
    color: $PRIMARY_FG;
    border-color: $ACCENT;
}
QToolButton#tr_norm_button:checked:hover, QToolButton#bl_norm_button:checked:hover {
    background: $ACCENT_HOVER;
    border-color: $ACCENT_HOVER;
}
QToolButton#tr_norm_button:pressed, QToolButton#bl_norm_button:pressed {
    background: $ACCENT_HOVER;
    color: $PRIMARY_FG;
    border-color: $ACCENT_HOVER;
}
QToolButton#tr_norm_button:disabled, QToolButton#bl_norm_button:disabled {
    background: $INSET_BG;
    color: $MUTED_2;
    border-color: $DIVIDER;
}
QToolButton#tr_norm_menu_button, QToolButton#bl_norm_menu_button {
    background: $SOFT_BG;
    color: $ACCENT;
    border: 1px solid $ACCENT;
    border-left: none;
    border-top-left-radius: 0px;
    border-bottom-left-radius: 0px;
    border-top-right-radius: 7px;
    border-bottom-right-radius: 7px;
    padding: 3px 0px;
    font-weight: 600;
}
QToolButton#tr_norm_menu_button:hover, QToolButton#bl_norm_menu_button:hover {
    background: $CHIP_ACTIVE_BG;
    border-color: $ACCENT_HOVER;
    color: $ACCENT_HOVER;
}
QToolButton#tr_norm_menu_button:checked, QToolButton#bl_norm_menu_button:checked {
    background: $ACCENT;
    color: $PRIMARY_FG;
    border-color: $ACCENT;
    border-left: 1px solid rgba(255, 255, 255, 0.35);
}
QToolButton#tr_norm_menu_button:checked:hover, QToolButton#bl_norm_menu_button:checked:hover {
    background: $ACCENT_HOVER;
    border-color: $ACCENT_HOVER;
    border-left: 1px solid rgba(255, 255, 255, 0.45);
}
QToolButton#tr_norm_menu_button:pressed, QToolButton#bl_norm_menu_button:pressed {
    background: $ACCENT_HOVER;
    color: $PRIMARY_FG;
    border-color: $ACCENT_HOVER;
}
QToolButton#tr_norm_menu_button:disabled, QToolButton#bl_norm_menu_button:disabled {
    background: $INSET_BG;
    color: $MUTED_2;
    border-color: $DIVIDER;
    border-left: none;
}
/* ---- 曲线面板顶栏（统一 9pt 清晰字阶、舒适留白与自适应双行） ---- */
QToolButton#tr_auto_range_btn, QToolButton#bl_auto_range_btn {
    background: transparent;
    color: $TEXT;
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 2px 6px;
    margin: 0px;
    font-size: $AUX_PT;
    font-weight: 600;
}
QToolButton#tr_auto_range_btn:hover, QToolButton#bl_auto_range_btn:hover {
    background: $HEADER_HOVER;
    border-color: $CHIP_BORDER;
}
QToolButton#tr_auto_range_btn:checked, QToolButton#bl_auto_range_btn:checked {
    background: $CHIP_ACTIVE_BG;
    color: $ACCENT;
    border: 1px solid $ACCENT;
}
QToolButton#tr_auto_range_btn:pressed, QToolButton#bl_auto_range_btn:pressed {
    background: $PRESS_BG;
}
QToolButton#tr_auto_range_btn:focus, QToolButton#bl_auto_range_btn:focus {
    border: 1px solid $FOCUS_BORDER;
}
QToolButton#tr_auto_range_btn:disabled, QToolButton#bl_auto_range_btn:disabled {
    color: $MUTED_2;
    background: transparent;
}
QPushButton#tr_avg_btn, QPushButton#bl_avg_btn {
    font-size: $AUX_PT;
    font-weight: 600;
    padding: 2px 6px;
}
QFrame#tr_badge QLabel, QFrame#bl_badge QLabel {
    font-size: $AUX_PT;
    color: $MUTED;
}
QFrame#tr_badge QComboBox, QFrame#bl_badge QComboBox {
    font-size: $AUX_PT;
    padding: 3px 4px 3px 7px;
    min-height: 20px;
    border-radius: 7px;
}
QFrame#tr_badge QComboBox::drop-down, QFrame#bl_badge QComboBox::drop-down {
    width: 18px;
}
QFrame#tr_badge QComboBox::down-arrow, QFrame#bl_badge QComboBox::down-arrow {
    width: 9px;
    height: 9px;
}
QFrame#tr_badge QLineEdit, QFrame#bl_badge QLineEdit {
    font-size: $AUX_PT;
    padding: 3px 7px;
    min-height: 20px;
    border-radius: 7px;
}
QFrame#tr_badge QCheckBox, QFrame#bl_badge QCheckBox {
    font-size: $AUX_PT;
    spacing: 5px;
}
QFrame#tr_badge QCheckBox::indicator, QFrame#bl_badge QCheckBox::indicator {
    width: 14px;
    height: 14px;
}
QPushButton#bl_sync_scale_button {
    font-size: $AUX_PT;
    font-weight: 600;
    padding: 3px 10px;
    min-height: 20px;
    border-radius: 7px;
}
QToolButton#tr_retain_button, QToolButton#bl_retain_button {
    background: $SOFT_BG;
    color: $TEXT;
    border: 1px solid $CARD_BORDER;
    border-radius: 7px;
    padding: 3px 7px;
    font-size: $AUX_PT;
    font-weight: 600;
}
QToolButton#tr_retain_button:hover, QToolButton#bl_retain_button:hover {
    background: $HOVER_BG;
    border-color: $ACCENT;
    color: $ACCENT;
}
QToolButton#tr_retain_button:pressed, QToolButton#bl_retain_button:pressed {
    background: $PRESS_BG;
}
QToolButton#tr_retain_button:focus, QToolButton#bl_retain_button:focus {
    border: 1px solid $FOCUS_BORDER;
}
QToolButton#tr_retain_button:disabled, QToolButton#bl_retain_button:disabled {
    color: $MUTED_2;
    background: $INSET_BG;
    border-color: $DIVIDER;
}
QFrame#tr_badge QToolButton#tr_norm_button, QFrame#bl_badge QToolButton#bl_norm_button {
    font-size: $AUX_PT;
    padding: 3px 7px;
}
QFrame#tr_badge QToolButton#tr_norm_menu_button, QFrame#bl_badge QToolButton#bl_norm_menu_button {
    font-size: $AUX_PT;
    padding: 3px 0px;
}
QFrame#tr_badge QToolButton#tr_fit_button {
    font-size: $AUX_PT;
    padding: 3px 9px;
}
QPushButton#chirp_button {
    background: $SOFT_BG;
    color: $TEXT;
    border: 1px solid $CARD_BORDER;
    border-radius: 10px;
    font-weight: 600;
    padding: 4px 12px;
    min-height: 22px;
}
QPushButton#chirp_button:hover {
    background: $HOVER_BG;
    border-color: $ACCENT;
    color: $ACCENT;
}
QPushButton#chirp_button:pressed {
    background: $PRESS_BG;
}
QPushButton#chirp_button:disabled {
    background: $INSET_BG;
    color: $MUTED_2;
    border-color: $DIVIDER;
}

/* ---------------------------- 输入 / 下拉 ---------------------------- */
QLineEdit {
    background: $FIELD_BG;
    color: $TEXT;
    border: 1px solid $CARD_BORDER;
    border-radius: 8px;
    /* 次控件 28px（U9）：min-height 20 + padding(3+3) + 1px 边 = 28。 */
    padding: 3px 9px;
    min-height: 20px;
    font-size: $BODY_PT;
    selection-background-color: $ACCENT;
    selection-color: $PRIMARY_FG;
}
QLineEdit:focus {
    border: 1px solid $FOCUS_BORDER;
    background: $CARD_BG;
}
QLineEdit:disabled {
    color: $MUTED_2;
    background: $INSET_BG;
}
QLineEdit[role="numeric"] {
    font-family: $MONO_FAMILY;
}
QComboBox {
    background: $FIELD_BG;
    color: $TEXT;
    border: 1px solid $CARD_BORDER;
    border-radius: 8px;
    /* 右侧留白由 ::drop-down 宽度承担；此处 padding-right 过大会把文字挤没。
       min-height 20 + padding(3+3) + 1px 边 = 28（U9 次控件档）。 */
    padding: 3px 6px 3px 10px;
    min-height: 20px;
    font-size: $BODY_PT;
}
QComboBox:hover {
    border-color: $CHIP_BORDER;
}
QComboBox:focus {
    border: 1px solid $FOCUS_BORDER;
}
QComboBox:disabled {
    color: $MUTED_2;
    background: $INSET_BG;
}
QComboBox::drop-down {
    border: none;
    width: 26px;
}
QComboBox::down-arrow {
    image: url("$CHEVRON_URL");
    width: 12px;
    height: 12px;
}
QComboBox QAbstractItemView {
    background: $CARD_BG;
    color: $TEXT;
    border: 1px solid $CARD_BORDER;
    border-radius: 8px;
    padding: 4px;
    outline: 0;
    selection-background-color: $CHIP_ACTIVE_BG;
    selection-color: $TEXT;
}
QComboBox QAbstractItemView::item {
    padding: 5px 8px;
    border-radius: 6px;
    min-height: 18px;
}
QSpinBox, QDoubleSpinBox {
    background: $FIELD_BG;
    color: $TEXT;
    border: 1px solid $CARD_BORDER;
    border-radius: 8px;
    /* 次控件 28px（U9）：内置编辑行 + 上下按钮会各撑 1-2px，这里给 2px 内边距。 */
    padding: 2px 8px;
    min-height: 20px;
    max-height: 22px;      /* 总高 28 = 22 内容 + padding(2+2) + 1px 边（QSS 盒模型） */
    font-size: $BODY_PT;
    font-family: $MONO_FAMILY;      /* 数值输入用等宽数字（U6） */
    selection-background-color: $ACCENT;
    selection-color: $PRIMARY_FG;
}
QSpinBox:focus, QDoubleSpinBox:focus {
    border: 1px solid $FOCUS_BORDER;
}
QSpinBox:disabled, QDoubleSpinBox:disabled {
    color: $MUTED_2;
    background: $INSET_BG;
}
QSpinBox::up-button, QDoubleSpinBox::up-button,
QSpinBox::down-button, QDoubleSpinBox::down-button {
    width: 16px;
    border: none;
    background: transparent;
}
QCheckBox {
    color: $TEXT;
    background: transparent;
    spacing: 7px;
    font-size: $BODY_PT;
}
QCheckBox:disabled {
    color: $MUTED_2;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border: 1px solid $CHIP_BORDER;
    border-radius: 4px;
    background: $FIELD_BG;
}
QCheckBox::indicator:hover {
    border: 1px solid $ACCENT;
}
QCheckBox::indicator:checked {
    background: $ACCENT;
    border: 1px solid $ACCENT;
    image: url("$CHECK_URL");
}
QCheckBox::indicator:focus {
    border: 1px solid $FOCUS_BORDER;
}
QCheckBox::indicator:disabled {
    background: $INSET_BG;
    border-color: $DIVIDER;
}
QRadioButton {
    color: $TEXT;
    background: transparent;
    spacing: 7px;
    font-size: $BODY_PT;
}
QRadioButton:disabled {
    color: $MUTED_2;
}
QRadioButton::indicator {
    width: 16px;
    height: 16px;
    border: 1px solid $CHIP_BORDER;
    border-radius: 8px;
    background: $FIELD_BG;
}
QRadioButton::indicator:hover {
    border: 1px solid $ACCENT;
}
QRadioButton::indicator:checked {
    background: $ACCENT;
    border: 1px solid $ACCENT;
    image: url("$RADIO_DOT_URL");
}
QRadioButton::indicator:focus {
    border: 1px solid $FOCUS_BORDER;
}
QRadioButton::indicator:disabled {
    background: $INSET_BG;
}

/* ------------------------------- 列表 ------------------------------- */
QListWidget {
    background: $INSET_BG;
    color: $TEXT;
    border: 1px solid $CARD_BORDER;
    border-radius: 10px;
    padding: 4px;
    outline: 0;
    font-size: $BODY_PT;
}
QListWidget:focus {
    border: 1px solid $FOCUS_BORDER;
}
QListWidget::item {
    padding: 7px 9px;
    border-radius: 7px;
    margin: 1px 2px;
}
QListWidget::item:hover {
    background: $HEADER_HOVER;
}
QListWidget::item:selected {
    background: $CHIP_ACTIVE_BG;
    color: $TEXT;
}
QListWidget::item:selected:!active {
    background: $CHIP_ACTIVE_BG;
    color: $TEXT;
}

/* ------------------------------- 表格 ------------------------------- */
QTableWidget, QTableView {
    background: $CARD_BG;
    alternate-background-color: $INSET_BG;
    color: $TEXT;
    border: 1px solid $CARD_BORDER;
    border-radius: 10px;
    gridline-color: $DIVIDER;
    selection-background-color: $CHIP_ACTIVE_BG;
    selection-color: $TEXT;
    outline: 0;
}
QTableWidget::item, QTableView::item {
    padding: 4px 6px;
}
QHeaderView {
    background: transparent;
    border: none;
}
QHeaderView::section {
    background: transparent;
    color: $MUTED;
    border: none;
    border-bottom: 1px solid $DIVIDER;
    padding: 6px 8px;
    font-weight: 600;
    font-size: $AUX_PT;
}
QTableCornerButton::section {
    background: transparent;
    border: none;
}

/* ----------------------------- 对话框 ------------------------------- */
QDialog {
    background: $DIALOG_BG;
}
QLabel#dialog_title {
    font-size: $DIALOG_TITLE_PT;
    font-weight: 600;
    color: $TEXT;
}
QLabel#dialog_subtitle {
    color: $MUTED;
    font-size: $AUX_PT;
}
QFrame#dialog_separator {
    background: $DIVIDER;
    border: none;
    max-height: 1px;
}
QLabel#dialog_status {
    color: $MUTED;
    font-size: $AUX_PT;
}
QDialog QGroupBox {
    background: $CARD_BG;
    border: 1px solid $CARD_BORDER;
    border-radius: 10px;
    margin-top: 16px;
    padding: 14px 12px 10px 12px;
    font-weight: 600;
}
QDialog QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    padding: 0 4px;
    color: $TEXT;
    background: transparent;
}
QDialog QPushButton {
    min-height: 20px;
    padding: 6px 14px;
}
QWidget#kinetics_fit_settings {
    background: $DIALOG_BG;
}
QTabWidget#kinetics_fit_tabs::pane {
    background: $DIALOG_BG;
    border: 1px solid $CARD_BORDER;
    border-radius: 8px;
}
QTabWidget#kinetics_fit_tabs QTabBar::tab {
    background: $FIELD_BG;
    border: 1px solid $CARD_BORDER;
    border-radius: 6px;
    padding: 5px 12px;
    margin-right: 4px;
}
QTabWidget#kinetics_fit_tabs QTabBar::tab:selected {
    background: $CHIP_ACTIVE_BG;
}
QPlainTextEdit#kinetics_fit_diagnostics {
    background: $CARD_BG;
    border: 1px solid $CARD_BORDER;
    border-radius: 8px;
}
QLabel#kinetics_fit_formula {
    background: $INSET_BG;
    border: 1px solid $CARD_BORDER;
    border-radius: 8px;
    padding: 5px 8px;
}
QTableWidget#kinetics_fit_parameters::indicator {
    width: 13px;
    height: 13px;
    border: 1px solid $CHIP_BORDER;
    border-radius: 3px;
    background: $FIELD_BG;
}
QTableWidget#kinetics_fit_parameters::indicator:checked {
    background: $ACCENT;
    border-color: $ACCENT;
    image: url("$CHECK_URL");
}
QProgressBar {
    background: $INSET_BG;
    border: 1px solid $CARD_BORDER;
    border-radius: 5px;
    min-height: 10px;
    max-height: 10px;
    text-align: center;
    color: transparent;
}
QProgressBar::chunk {
    background: $ACCENT;
    border-radius: 4px;
}
QSlider::groove:horizontal {
    height: 4px;
    background: $CHIP_BG;
    border-radius: 2px;
}
QSlider::sub-page:horizontal {
    background: $ACCENT;
    border-radius: 2px;
}
QSlider::handle:horizontal {
    background: $CARD_BG;
    border: 2px solid $ACCENT;
    width: 14px;
    height: 14px;
    margin: -6px 0;
    border-radius: 8px;
}
QSplitter::handle {
    background: transparent;
}
QSplitter::handle:hover {
    background: $CHIP_ACTIVE_BG;
}
QScrollArea {
    border: none;
    background: transparent;
}

/* ------------------------------ 滚动条 ------------------------------ */
QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: $SCROLL_BG;
    min-height: 28px;
    border-radius: 3px;
}
QScrollBar::handle:vertical:hover {
    background: $MUTED_2;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: transparent;
}
QScrollBar:horizontal {
    background: transparent;
    height: 10px;
    margin: 2px;
}
QScrollBar::handle:horizontal {
    background: $SCROLL_BG;
    min-width: 28px;
    border-radius: 3px;
}
QScrollBar::handle:horizontal:hover {
    background: $MUTED_2;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0;
}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    background: transparent;
}

/* ------------------------------ 提示框 ------------------------------ */
QToolTip {
    background: $TOOLTIP_BG;
    color: $TOOLTIP_FG;
    border: 1px solid $TOOLTIP_BG;
    border-radius: 6px;
    padding: 5px 8px;
    font-size: $AUX_PT;
}
QSizeGrip {
    background: transparent;
    width: 0;
    height: 0;
}
""")


def normalize_theme(mode):
    """Coerce a theme name to one of THEMES (unknown -> light, same as v1)."""
    mode = str(mode or "").lower()
    return mode if mode in THEMES else DEFAULT_THEME


def preferred_theme():
    """Theme saved by a previous run (default: light); mirrors v1 _preferred_theme."""
    mode = str(read_prefs().get("theme") or "").lower()
    return mode if mode in THEMES else DEFAULT_THEME


def build_stylesheet(mode):
    """Render the QSS for one theme; raises if any $TOKEN is left unresolved."""
    effective = normalize_theme(mode)
    colors = dict(PALETTES[effective])
    colors.update(_qss_icon_urls(effective))
    stylesheet = QSS_TEMPLATE.substitute(colors)
    if "$" in stylesheet:
        raise ValueError("unresolved $TOKEN left in QSS for theme %r" % mode)
    return stylesheet


def build_app_font():
    """Application font: Segoe UI Variable / Segoe UI 9.5pt，CJK 回退雅黑。"""
    from PySide6 import QtGui      # 延迟导入：模块级保持 Qt-free

    font = QtGui.QFont()
    try:
        font.setFamilies(list(FONT_FAMILIES))
    except AttributeError:      # very old Qt: no multi-family API
        font.setFamily(FONT_FAMILY)
    font.setPointSizeF(float(BASE_FONT_POINT_SIZE))
    return font


def apply_theme(app, mode, persist=True):
    """Apply a theme to the QApplication and return the effective mode.

    persist=False 只重刷界面、不写用户偏好文件；离屏冒烟必须用它，
    否则会污染用户真实设置（b1-plan.md §4）。
    """
    effective = normalize_theme(mode)
    app.setStyleSheet(build_stylesheet(effective))
    app.setFont(build_app_font())
    if persist:
        write_prefs(theme=effective)
    return effective


def plot_colors(mode):
    """pyqtgraph colors for one theme (B2 画曲线/热图时使用)."""
    colors = PALETTES[normalize_theme(mode)]
    return {
        "background": colors["PLOT_BG"],
        "foreground": colors["TEXT"],
        "axis": colors["AXIS"],
        "grid": colors["GRID"],
        "curve_tr": colors["TR_CUR"],
        "curve_bl": colors["BL_CUR"],
        "retained": colors["RETAINED"],
        "marker": colors["MARKER"],
    }
