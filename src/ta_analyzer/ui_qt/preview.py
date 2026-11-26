# -*- coding: utf-8 -*-
"""B3 预览基础设施：matplotlib Agg Figure → QWidget（b3-plan.md §2.3）。

两个交付：

* :class:FigurePreview —— 把任意 matplotlib Figure 嵌进 Qt 对话框。Figure
  的物理尺寸跟随控件（resize 后自动按新尺寸重绘），渲染走 Agg 光栅化后贴成
  QPixmap，不依赖 Qt 的 matplotlib 后端（QtAgg 会把 matplotlib 生命周期
  和 QApplication 绑死，离线门禁里更不可控）。鼠标点击用
  ax.transData.inverted() 映射成数据坐标，经 clicked(ax, x, y) 发出，
  manual fit 的点选就靠它。
* 预览主题 :func:preview_theme_spec / :func:style_axes —— B2 的
  plotting.plot_theme_spec 在 matplotlib 侧的对应物：颜色仍取自
  theme.PALETTES（B 轨唯一来源），字段覆盖 v1 _style_axes 用到的
  图/轴背景、边框、刻度、网格与 chirp 叠加色（v1 main.py:65-68 的
  COLOR_CHIRP_*，固定色不随主题变化）。app._style_preview_axes 可以薄封装
  :func:style_axes，对话框本身直接调用 app 方法。

线程/生命周期约定：本模块只用 Agg，不 import pyplot；Figure 由对话框创建
并持有，控件只负责渲染。窗口尺寸为 0（尚未 show）时按 Figure 构造时的尺寸
渲染一次，show/resize 后再按控件尺寸重画。
"""
import numpy as np
from matplotlib import font_manager, rcParams
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from PySide6 import QtCore, QtGui, QtWidgets

from .theme import PALETTES, normalize_theme

_CJK_FONT_CANDIDATES = ("Microsoft YaHei", "SimHei", "Noto Sans SC",
                        "Noto Sans CJK SC", "Source Han Sans SC",
                        "Source Han Serif SC", "PingFang SC", "DengXian")
try:
    _INSTALLED_FONTS = {entry.name for entry in font_manager.fontManager.ttflist}
except Exception:  # pragma: no cover - 字体缓存损坏不应阻断预览
    _INSTALLED_FONTS = set()
_CJK_FALLBACK_FONTS = [name for name in _CJK_FONT_CANDIDATES
                       if name in _INSTALLED_FONTS]
if _CJK_FALLBACK_FONTS:
    _existing_sans = list(rcParams.get("font.sans-serif") or [])
    _base = ["Arial"] + _CJK_FALLBACK_FONTS
    rcParams["font.family"] = list(_base)
    rcParams["font.sans-serif"] = _base + [
        f for f in _existing_sans if f not in _base
    ]
rcParams["axes.unicode_minus"] = False

# Figure 的逻辑 DPI：控件尺寸（逻辑像素）→ inches 的换算基准；HiDPI 时
# redraw 会把 Figure 的实际 dpi 乘 devicePixelRatio，再给 QPixmap 还原比例。
BASE_DPI = 100.0

# v1 main.py:65-68 的固定叠加色（不随主题切换；Tk 版同样固定）。
COLOR_CHIRP_PREVIEW = "#EAB308"
COLOR_CHIRP_ONSET = "#D946EF"
COLOR_CHIRP_FIT = "#10B981"
COLOR_CHIRP_MANUAL = "#06B6D4"


def preview_theme_spec(theme_name):
    """预览（matplotlib）配色：与 B2 plotting.plot_theme_spec 同源。

    字段名尽量沿用 v1 _plot_theme_spec()（figure_bg / axes_bg / axis /
    text / grid / boxed / spine_width / tick_*），另加 chirp 叠加色。
    """
    palette = PALETTES[normalize_theme(theme_name)]
    return {
        "figure_bg": palette["PANEL_BG"],
        "axes_bg": palette["PLOT_BG"],
        "axis": palette["AXIS"],
        "text": palette["TEXT"],
        "muted": palette["MUTED"],
        "grid": True,
        "grid_color": palette["GRID"],
        "grid_alpha": 0.65,
        "grid_width": 0.55,
        "boxed": True,
        "spine_width": 0.8,
        "tick_direction": "out",
        "tick_length": 3.0,
        "legend_bg": palette["PANEL_BG"],
        "legend_edge": palette["BORDER"],
        "accent": palette["ACCENT"],
        "tr": palette["TR_CUR"],
        "bl": palette["BL_CUR"],
        "marker": palette["MARKER"],
        "retained": palette["RETAINED"],
        "chirp_preview": COLOR_CHIRP_PREVIEW,
        "chirp_onset": COLOR_CHIRP_ONSET,
        "chirp_fit": COLOR_CHIRP_FIT,
        "chirp_manual": COLOR_CHIRP_MANUAL,
    }


def style_axes(ax, spec=None, title=None):
    """把预览主题套到一个 matplotlib Axes 上（v1 _style_axes 的 Qt 版）。

    title 为 None 时清除标题（v1 对话框在轴上方另有标题文案，保持空）；
    显式传字符串时写入小字号标题（对话框预览的常用口径）。
    """
    spec = spec or preview_theme_spec("light")
    figure = ax.figure
    figure.set_facecolor(spec["figure_bg"])
    ax.set_facecolor(spec["axes_bg"])
    for side in ("top", "right", "left", "bottom"):
        spine = ax.spines[side]
        spine.set_visible(bool(spec["boxed"]) or side in ("left", "bottom"))
        spine.set_color(spec["axis"])
        spine.set_linewidth(spec["spine_width"])
    ax.tick_params(colors=spec["text"], labelsize=8.5,
                   direction=spec["tick_direction"],
                   length=spec["tick_length"], width=0.8,
                   top=spec["boxed"], right=spec["boxed"])
    ax.tick_params(which="minor", top=spec["boxed"], right=spec["boxed"])
    ax.xaxis.label.set_color(spec["text"])
    ax.yaxis.label.set_color(spec["text"])
    ax.set_title("" if title is None else title,
                 color=spec["text"], fontsize=9)
    ax.set_axisbelow(True)
    if spec["grid"]:
        ax.grid(True, color=spec["grid_color"],
                alpha=spec["grid_alpha"], linewidth=spec["grid_width"])
    else:
        ax.grid(False)
    return ax


class FigurePreview(QtWidgets.QWidget):
    """Agg Figure 的 Qt 预览控件（缩放自适应 + 点击坐标映射）。

    * figure / canvas 公开给对话框画图（ax = figure.add_subplot()）；
    * :meth:redraw 同步重绘并刷新控件，:meth:draw_idle 合并到事件循环下一拍；
    * :attr:clicked 信号 (ax, x, y)：x/y 是该 Axes 的 transData 坐标，
      点在 Axes 外（或颜色条等非数据区）不发出；doubleClicked 同口径，
      manual fit 用它实现"双击热图直接加点"；
    * :attr:dragged 信号 (ax, x, y) / :attr:released 信号：左键按下后拖动时
      持续发出（manual fit 的 v1 拖动选点；拖出 Axes 时暂停更新，回到
      Axes 内继续），松开左键发 released。
    """

    clicked = QtCore.Signal(object, float, float)
    doubleClicked = QtCore.Signal(object, float, float)
    # v3.3.4：任意位置的双击（Figure 显示坐标，左下原点、物理像素），
    # 供对话框对坐标轴刻度/色标轴做 matplotlib 式命中（v1 canvas 事件语义）。
    doubleClickedFigure = QtCore.Signal(float, float)
    dragged = QtCore.Signal(object, float, float)
    released = QtCore.Signal()

    def __init__(self, parent=None, figsize=(6.2, 4.0), dpi=BASE_DPI):
        super().__init__(parent)
        self._dpi = float(dpi)
        self.figure = Figure(figsize=tuple(figsize), dpi=self._dpi,
                             facecolor=PALETTES["light"]["PANEL_BG"])
        self.canvas = FigureCanvasAgg(self.figure)
        self._pixmap = None
        self._render_pixels = None
        self._draw_pending = False
        # 左键拖动状态：press 时记录命中的 Axes，move 时持续映射数据坐标。
        self._drag_ax = None
        policy = QtWidgets.QSizePolicy(QtWidgets.QSizePolicy.Expanding,
                                       QtWidgets.QSizePolicy.Expanding)
        self.setSizePolicy(policy)
        self.setMinimumSize(240, 180)

    # ------------------------------------------------------------------ #
    # 渲染
    # ------------------------------------------------------------------ #
    def redraw(self):
        """按控件当前逻辑尺寸重绘 Figure 并生成 QPixmap。

        尚未 show（宽/高为 0）时保留 Figure 构造尺寸，保证对话框在构造期间
        调用预览也不产生退化图形。
        """
        self._draw_pending = False
        width = int(self.width())
        height = int(self.height())
        ratio = float(self.devicePixelRatioF()) or 1.0
        if width > 2 and height > 2:
            # Figure 的逻辑尺寸 = 控件逻辑尺寸；物理像素 = 逻辑 * dpr。
            # matplotlib 画布尺寸取 int(figsize*dpi) 截断，浮点误差会把
            # 804.0 算成 803.999...；加半个物理像素让截断结果稳定等于
            # _expected_pixels()（门禁会断言两者一致）。
            physical_dpi = self._dpi * ratio
            pixels_w, pixels_h = self._expected_pixels()
            self.figure.set_dpi(physical_dpi)
            self.figure.set_size_inches((pixels_w + 0.5) / physical_dpi,
                                        (pixels_h + 0.5) / physical_dpi,
                                        forward=False)
        self.canvas.draw()
        rgba = np.asarray(self.canvas.buffer_rgba())
        pixels_h, pixels_w = int(rgba.shape[0]), int(rgba.shape[1])
        raw = rgba.tobytes()
        image = QtGui.QImage(raw, pixels_w, pixels_h, 4 * pixels_w,
                             QtGui.QImage.Format_RGBA8888).copy()
        pixmap = QtGui.QPixmap.fromImage(image)
        pixmap.setDevicePixelRatio(ratio)
        self._pixmap = pixmap
        self._render_pixels = (pixels_w, pixels_h)
        self.update()
        return pixmap

    def draw_idle(self):
        """合并到下一拍事件循环重绘（等价 matplotlib 的 draw_idle）。"""
        if self._draw_pending:
            return
        self._draw_pending = True
        QtCore.QTimer.singleShot(0, self.redraw)

    def refresh(self):
        """draw_idle 的别名，对话框里语义更直观。"""
        self.draw_idle()

    def pixmap(self):
        return self._pixmap

    def _expected_pixels(self):
        """当前控件逻辑尺寸对应的渲染像素（HiDPI 时乘以 devicePixelRatio）。"""
        ratio = float(self.devicePixelRatioF()) or 1.0
        return (max(1, int(round(self.width() * ratio))),
                max(1, int(round(self.height() * ratio))))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.width() > 2 and self.height() > 2:
            self.redraw()

    def showEvent(self, event):
        """首次 show 时布局才给出最终尺寸；补一次重绘避免停在初始小图。"""
        super().showEvent(event)
        self.redraw()

    def paintEvent(self, event):
        super().paintEvent(event)
        stale = self._pixmap is None
        if (not stale and self.width() > 2 and self.height() > 2
                and self._render_pixels != self._expected_pixels()):
            # 布局在 show 之后又改了尺寸而没触发 resizeEvent 的兜底。
            stale = True
        if stale:
            self.redraw()
        painter = QtGui.QPainter(self)
        try:
            background = self.figure.get_facecolor()
            painter.fillRect(self.rect(), QtGui.QColor.fromRgbF(
                min(max(background[0], 0.0), 1.0),
                min(max(background[1], 0.0), 1.0),
                min(max(background[2], 0.0), 1.0)))
            if self._pixmap is not None:
                painter.drawPixmap(0, 0, self._pixmap)
        finally:
            painter.end()

    def sizeHint(self):
        return QtCore.QSize(int(self.figure.get_figwidth() * self._dpi),
                            int(self.figure.get_figheight() * self._dpi))

    # ------------------------------------------------------------------ #
    # 鼠标 → Axes 数据坐标
    # ------------------------------------------------------------------ #
    def _figure_point(self, position):
        """Qt 逻辑坐标 → matplotlib Figure 显示坐标（左下原点、物理像素）。"""
        ratio = float(self.devicePixelRatioF()) or 1.0
        x_px = float(position.x()) * ratio
        y_px = (float(self.height()) - float(position.y())) * ratio
        return x_px, y_px

    def axes_and_data_at(self, position):
        """返回 (ax, x, y)；点不在任何 Axes 内时返回 (None, None, None)。"""
        if self.figure is None:
            return None, None, None
        x_px, y_px = self._figure_point(position)
        for ax in reversed(self.figure.axes):
            try:
                if not ax.bbox.contains(x_px, y_px):
                    continue
                data_x, data_y = ax.transData.inverted().transform((x_px, y_px))
            except Exception:       # noqa: BLE001 - 退化 Axes 不参与命中
                continue
            if not (np.isfinite(data_x) and np.isfinite(data_y)):
                continue
            return ax, float(data_x), float(data_y)
        return None, None, None

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            ax, data_x, data_y = self.axes_and_data_at(event.position())
            if ax is not None:
                self._drag_ax = ax
                self.clicked.emit(ax, data_x, data_y)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_ax is not None:
            ax, data_x, data_y = self.axes_and_data_at(event.position())
            # v1 motion 只在 Axes 内更新；拖出坐标区时保持最后选中点。
            if ax is self._drag_ax:
                self.dragged.emit(ax, data_x, data_y)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton and self._drag_ax is not None:
            self._drag_ax = None
            self.released.emit()
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            # v3.3.4：先发 Figure 坐标（轴/色标区域也能命中），再发 Axes 数据坐标
            size = self.figure.get_size_inches() * self.figure.dpi
            x_px, y_px = self._figure_point(event.position())
            if 0.0 <= x_px <= float(size[0]) and 0.0 <= y_px <= float(size[1]):
                self.doubleClickedFigure.emit(float(x_px), float(y_px))
            ax, data_x, data_y = self.axes_and_data_at(event.position())
            if ax is not None:
                self.doubleClicked.emit(ax, data_x, data_y)
        super().mouseDoubleClickEvent(event)
