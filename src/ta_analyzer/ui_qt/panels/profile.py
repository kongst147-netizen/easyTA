# -*- coding: utf-8 -*-
"""右上/左下曲线面板的公共底座（B2，b2-plan.md §2.3/§2.5）。

v1 的动力学（kinetics.py）与光谱（spectrum.py）面板结构几乎一致：顶部 badge
工具条 + pg.PlotWidget + 坐标轴贴边小按钮 + 可拖动的标记线。B2 把公共部分收敛
到 :class:`ProfilePanel`，两个子类只声明差异：

* :class:`ProfilePanel` —— 曲线绘制、图例、标记线、鼠标点选、工具条信号；
* kinetics.py —— Lin/Log + Line/L+Pt/Points + t: 波长输入 + Cur；
* spectrum.py —— Sync Scale + ps 输入 + Cur。

坐标轴贴边按钮（Y Cur / Y All / X Cur / X All）遵循 v1 `_build_axis_buttons`：
Y 组贴绘图区左上、X 组贴右下，浮在 viewport 上，不占图面。
"""
import time

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets
import pyqtgraph as pg

from .. import icons
from ..i18n import t
from ..plotting import (apply_plot_style, axis_band_at,
                        invalidate_scene_rects, normalize_time_scale,
                        retained_color, wheel_zoom_axes, zoom_interval)
from ..state import CURRENT_CURVE_KEY
from ..strings import ui_text
from .legend import (FLOATING_MARGIN, LEGEND_MIN_SIZE,
                     LegendWidget, _LegendLabel)  # noqa: F401

PANEL_MIN_SIZE = (420, 260)


def range_tool_button(parent, name, cursor):
    button = QtWidgets.QPushButton(parent)
    button.setObjectName(name)
    button.setCheckable(True)
    button.setProperty("role", "range")
    button.setFixedSize(30, 26)
    button.setIconSize(QtCore.QSize(20, 18))
    button.setCursor(cursor)
    return button


def box_selection_item(rect, accent):
    item = QtWidgets.QGraphicsRectItem(rect)
    color = QtGui.QColor(accent)
    color.setAlpha(40)
    item.setPen(pg.mkPen(accent, width=1.2, style=QtCore.Qt.DashLine))
    item.setBrush(pg.mkBrush(color))
    item.setZValue(20)
    return item


def _alpha_pen(color, width, alpha=1.0):
    """带透明度的 QPen（保留曲线用 0.45 透明度，同 v1 alpha=0.45）。"""
    qcolor = pg.mkColor(color)
    qcolor.setAlphaF(float(alpha))
    return pg.mkPen(qcolor, width=width)


class PickPlotWidget(pg.PlotWidget):
    """带点选/拖拽/悬停事件的 PlotWidget（B2 交互入口）。"""

    pressed = QtCore.Signal(object)      # scene pos（QPointF）
    dragged = QtCore.Signal(object)
    released = QtCore.Signal(object)
    clicked = QtCore.Signal(object)
    hovered = QtCore.Signal(object)
    pointer_left = QtCore.Signal()
    double_clicked = QtCore.Signal(object)   # scene pos -> 双击坐标轴编辑范围
    wheel_zoomed = QtCore.Signal(object, float, object)  # scene_pos, steps, modifiers

    def __init__(self, parent=None, axis_items=None):
        super().__init__(parent=parent, axisItems=axis_items)
        self.setMouseTracking(True)
        self._pressed = False
        self._press_pos = None
        self._moved = False
        self._press_seq = 0
        self._last_press_time = 0.0

    def _scene_pos(self, event):
        return self.mapToScene(event.position().toPoint())

    def mousePressEvent(self, event):
        self._pressed = event.button() == QtCore.Qt.LeftButton
        self._press_pos = event.position()
        self._moved = False
        if self._pressed:
            self._press_seq += 1
            self._last_press_time = time.monotonic()
        super().mousePressEvent(event)
        if self._pressed:
            self.pressed.emit(self._scene_pos(event))

    def mouseMoveEvent(self, event):
        pos = self._scene_pos(event)
        if self._pressed:
            if self._press_pos is not None:
                delta = event.position() - self._press_pos
                if abs(delta.x()) + abs(delta.y()) > 2:
                    self._moved = True
            super().mouseMoveEvent(event)
            self.dragged.emit(pos)
        else:
            super().mouseMoveEvent(event)
            self.hovered.emit(pos)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        was_pressed = self._pressed
        moved = self._moved
        self._pressed = False
        if was_pressed:
            pos = self._scene_pos(event)
            self.released.emit(pos)
            if not moved:
                self.clicked.emit(pos)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.pointer_left.emit()

    def mouseDoubleClickEvent(self, event):
        if event.button() != QtCore.Qt.LeftButton:
            super().mouseDoubleClickEvent(event)
            return
        super().mouseDoubleClickEvent(event)
        self.double_clicked.emit(self._scene_pos(event))

    def wheelEvent(self, event):
        angle_y = event.angleDelta().y()
        if angle_y:
            steps = float(angle_y) / 120.0
        else:
            pixel_y = event.pixelDelta().y()
            steps = float(pixel_y) / 120.0 if pixel_y else 0.0
        if not np.isfinite(steps) or steps == 0.0:
            event.ignore()
            return
        event.accept()
        self.wheel_zoomed.emit(self._scene_pos(event), steps, event.modifiers())


class ProfilePanel(QtWidgets.QFrame):
    """曲线面板公共实现；子类给出 objectName / 标题 / 工具条差异。"""

    OBJECT_NAME = ""
    PLOT_NAME = ""
    TITLE_KEY = ""
    WHICH = ""
    HAS_SCALE = False
    HAS_STYLE = False
    HAS_SYNC_SCALE = False
    ENTRY_WIDTH = 6
    # v3.7.3：右上动力学图例改为独立小浮窗（不挡曲线）；BL 保持绘图区内浮层。
    FLOATING_LEGEND = False

    picked = QtCore.Signal(float)            # 数据横轴坐标（ps / nm）
    interaction_finished = QtCore.Signal()    # 一次点击/拖拽结束（app 在此补全量重绘）
    selection_entered = QtCore.Signal(float)  # 工具条输入框回车/双击
    scale_changed = QtCore.Signal(str)        # "linear" / "log"
    style_changed = QtCore.Signal(str)        # "line" / "line_marker" / "marker"
    show_changed = QtCore.Signal(bool)
    auto_y_current = QtCore.Signal()
    auto_y_all = QtCore.Signal()
    auto_x_current = QtCore.Signal()
    auto_x_all = QtCore.Signal()
    sync_scale = QtCore.Signal()
    # B6 gap-ui：右键菜单 / 坐标轴双击 / 框选 / 图例交互
    context_menu_requested = QtCore.Signal(object)   # global QPoint
    axis_range_requested = QtCore.Signal(str)        # "x" / "y"
    box_zoom_toggled = QtCore.Signal()
    box_zoom_chosen = QtCore.Signal(float, float, float, float)  # xlo,xhi,ylo,yhi
    box_zoom_finished = QtCore.Signal()
    reset_zoom_requested = QtCore.Signal()
    before_pick = QtCore.Signal(int)                 # press_seq before pick
    wheel_zoom_requested = QtCore.Signal(object, object)  # xlim_or_None, ylim_or_None
    legend_hidden_changed = QtCore.Signal(str, bool)
    legend_selected_changed = QtCore.Signal(str, bool)
    legend_export_requested = QtCore.Signal(str)
    avg_band_toggled = QtCore.Signal()
    avg_band_changed = QtCore.Signal(float, float)
    avg_band_retain_requested = QtCore.Signal()
    avg_band_cancel_requested = QtCore.Signal()

    SCALE_OPTIONS = (("Lin", "linear"), ("Log", "log"))
    STYLE_OPTIONS = (("Line", "line"), ("L+Pt", "line_marker"),
                     ("Points", "marker"))

    def __init__(self, parent=None, lang="EN"):
        super().__init__(parent)
        self._lang = lang
        self._retained_items = []
        self._data_items = []
        self._current_curve = None
        self._current_label_item = None
        self._x_raw = np.array([], dtype=float)
        self._values = np.array([], dtype=float)
        self._which = self.WHICH
        self._state = None
        self._spec = None
        self._background = None
        self._last_drag = 0.0
        self._dragging = False
        self.scale_combo = None
        self.style_combo = None
        self.show_check = None
        self.setObjectName(self.OBJECT_NAME)
        self.setMinimumSize(*PANEL_MIN_SIZE)

        layout = QtWidgets.QVBoxLayout(self)
        # v3.3.1：保留 v3.3.0 的四卡统一卡内网格（U2）；U1/U3 已按用户要求回退——
        # 图例回到绘图区右上角浮层（v3.2.4 行为），不再有元信息条/context 标签。
        layout.setContentsMargins(14, 10, 14, 12)
        layout.setSpacing(8)

        # ---- 单行功能栏（v3.2.2）：范围按钮分组（左）+ 工具条控件（右）。
        #      卡片不再有标题行；objectName <which>_range_group / <which>_badge
        #      保持既有契约不变。
        self.badge = QtWidgets.QFrame(self)
        self.badge.setObjectName("%s_badge" % self._which)
        self.badge.setFrameShape(QtWidgets.QFrame.NoFrame)
        # v3.3.0（U2 保留）：卡内首行统一 32px（冒烟 #56 契约 ≤34）。
        self.badge.setFixedHeight(32)
        badge_layout = QtWidgets.QHBoxLayout(self.badge)
        badge_layout.setContentsMargins(0, 0, 0, 0)
        # 单行工具条在 1040px 最小窗口下也要放得下：间距 6，控件宽度收紧。
        badge_layout.setSpacing(6)
        self.range_group = QtWidgets.QFrame(self.badge)
        self.range_group.setObjectName("%s_range_group" % self._which)
        self.range_group.setFrameShape(QtWidgets.QFrame.NoFrame)
        badge_layout.addWidget(self.range_group, 0, QtCore.Qt.AlignVCenter)
        badge_layout.addStretch(1)
        self._build_controls(badge_layout)
        layout.addWidget(self.badge)

        # ---- 绘图区 ----
        self.plot = self._new_plot()
        self.plot.setObjectName(self.PLOT_NAME)
        self.plot.setMinimumHeight(120)
        self.plot_item = self.plot.getPlotItem()
        self.plot_item.setMenuEnabled(False)
        self.plot_item.hideButtons()
        self.view_box = self.plot_item.getViewBox()
        self.view_box.setMouseEnabled(False, False)
        self.view_box.setMenuEnabled(False)
        layout.addWidget(self.plot, 1)

        self._marker = pg.InfiniteLine(
            angle=90, movable=False,
            pen=pg.mkPen("#E11D48", width=1, style=QtCore.Qt.DashLine))
        self._marker.setZValue(20)
        self.plot_item.addItem(self._marker, ignoreBounds=True)
        self._marker.setVisible(False)

        self._placeholder = pg.TextItem(anchor=(0.5, 0.5), color="#64748B")
        self.plot_item.addItem(self._placeholder, ignoreBounds=True)
        self._placeholder.setZValue(30)
        self._placeholder.setPos(0.5, 0.5)
        self._set_placeholder_visible(True)

        self.legend = self.plot_item.addLegend(offset=(-8, 8))
        if hasattr(self.legend, "setLabelTextColor"):
            self.legend.setLabelTextColor("#172033")
        # B6 gap-ui：v1 的复选框图例由自绘 LegendWidget 承担；pyqtgraph 自带的
        # LegendItem 仍保留（供既有冒烟读取 items），但隐藏不显示。
        self.legend.setVisible(False)
        self.legend_widget = LegendWidget(self.plot.viewport(),
                                          manage_retained=self.FLOATING_LEGEND)
        self.legend_widget.hidden_toggled.connect(self.legend_hidden_changed.emit)
        self.legend_widget.selection_toggled.connect(
            self.legend_selected_changed.emit)
        self.legend_widget.export_requested.connect(
            self.legend_export_requested.emit)
        # 行内容/数量变化后重新定位（否则 overlay 可能保持初始 0 尺寸）
        self.legend_widget.entries_changed.connect(self._place_legend)
        self.legend_window = None
        self._legend_window_placed = False
        self._legend_window_closed = False
        # v3.8.1：全局图例显示开关（Settings -> Show Legends）
        self._legend_visible = True
        if self.FLOATING_LEGEND:
            self._build_floating_legend()
        self.plot.double_clicked.connect(self._on_axis_double_click)
        self.plot.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.plot.customContextMenuRequested.connect(self._emit_context_menu)
        self._legend_entries = []
        self._legend_place_pending = False
        self._box_armed = False
        self._box_start = None
        self._box_start_scene = None
        self._box_rect = None
        self._avg_active = False
        self._avg_bounds = None
        self._avg_range = None
        self._avg_syncing_region = False
        self._avg_pointer_captured = False
        self._avg_preview_data = None
        self._avg_preview_halo = None
        self._avg_preview_curve = None
        self._avg_throttle_timer = QtCore.QTimer(self)
        self._avg_throttle_timer.setSingleShot(True)
        self._avg_throttle_timer.setInterval(15)
        self._avg_throttle_timer.timeout.connect(self._emit_avg_band_from_region)

        self._build_axis_buttons()
        self._build_avg_band_ui()
        self.plot.pressed.connect(self._on_pressed)
        self.plot.dragged.connect(self._on_dragged)
        self.plot.released.connect(self._on_released)
        self.plot.hovered.connect(self._on_hovered)
        self.plot.pointer_left.connect(self._on_pointer_left)
        self.plot.wheel_zoomed.connect(self._on_wheel_zoom)
        self.retranslate(lang)

    # ------------------------------------------------------------------ #
    # 子类可覆写的工具条构建
    # ------------------------------------------------------------------ #
    def _new_plot(self):
        """子类可返回带自定义 AxisItem 的 PickPlotWidget（如波长轴）。"""
        return PickPlotWidget()

    def _build_controls(self, layout):
        """子类实现：向 badge 布局追加控件。"""
        raise NotImplementedError

    # ------------------------------------------------------------------ #
    # 坐标轴贴边按钮
    # ------------------------------------------------------------------ #
    _RANGE_ICON_KINDS = {"y_cur": "y_current", "y_all": "y_all",
                         "x_cur": "x_current", "x_all": "x_all",
                         "box": "box", "avg": "avg"}

    def _build_axis_buttons(self):
        """v3.2：范围按钮放进卡头 range_group（图标按钮，不再浮在绘图区）。"""
        # 外层保留契约 objectName <which>_range_group；内层 range_group 由
        # theme.py 的 QSS（QFrame#range_group）负责 chip 观感。
        self._range_group_outer = self.range_group
        # 固定宽度：单行工具条里不允许布局把 5 个图标按钮压扁/裁切。
        self.range_group.setSizePolicy(QtWidgets.QSizePolicy.Fixed,
                                       QtWidgets.QSizePolicy.Fixed)
        self._range_group_inner = QtWidgets.QFrame(self.range_group)
        self._range_group_inner.setObjectName("range_group")
        self._range_group_inner.setFrameShape(QtWidgets.QFrame.NoFrame)
        outer_layout = QtWidgets.QVBoxLayout(self.range_group)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)
        outer_layout.addWidget(self._range_group_inner)
        group_layout = QtWidgets.QHBoxLayout(self._range_group_inner)
        group_layout.setContentsMargins(4, 2, 4, 2)
        group_layout.setSpacing(1)
        group_layout.setAlignment(QtCore.Qt.AlignVCenter)
        self._range_group_layout = group_layout

        names = (
            ("y_cur", self.auto_y_current, "lock_btn",
             "Y Cur — fit Y to the current curve (auto-track)"),
            ("y_all", self.auto_y_all, "auto_btn",
             "Y All — fit Y to all retained curves"),
            ("x_cur", self.auto_x_current, "x_cur_btn",
             "X Cur — fit X to the current dataset"),
            ("x_all", self.auto_x_all, "x_all_btn",
             "X All — fit X to all retained curves"),
        )
        self._tool_buttons = {}
        for key, signal, object_suffix, tooltip in names:
            button = range_tool_button(
                self._range_group_inner, "%s_%s" % (self._which, object_suffix),
                QtCore.Qt.PointingHandCursor)
            button.setToolTip(tooltip)
            button.clicked.connect(
                lambda _checked=False, sig=signal: sig.emit())
            group_layout.addWidget(button, 0, QtCore.Qt.AlignVCenter)
            self._tool_buttons[key] = button

        self._range_divider = QtWidgets.QFrame(self._range_group_inner)
        self._range_divider.setObjectName("range_divider")
        self._range_divider.setFrameShape(QtWidgets.QFrame.NoFrame)
        self._range_divider.setFixedSize(1, 18)
        group_layout.addWidget(self._range_divider, 0, QtCore.Qt.AlignVCenter)

        box_button = range_tool_button(
            self._range_group_inner, "%s_box_btn" % self._which,
            QtCore.Qt.CrossCursor)
        box_button.setToolTip("Box — drag a rectangle to zoom both axes")
        box_button.clicked.connect(
            lambda _checked=False: self.box_zoom_toggled.emit())
        group_layout.addWidget(box_button, 0, QtCore.Qt.AlignVCenter)
        self._tool_buttons["box"] = box_button

        avg_button = range_tool_button(
            self._range_group_inner, "%s_avg_btn" % self._which,
            QtCore.Qt.PointingHandCursor)
        avg_button.setToolTip(ui_text(
            self._lang,
            "range_tip_avg_bl" if self._which == "bl" else "range_tip_avg_tr"))
        avg_button.clicked.connect(
            lambda _checked=False: self.avg_band_toggled.emit())
        group_layout.addWidget(avg_button, 0, QtCore.Qt.AlignVCenter)
        self._tool_buttons["avg"] = avg_button
        self._refresh_range_icons()

    def _refresh_range_icons(self):
        """Normal=MUTED / On=ACCENT 的线性图标（主题切换时重刷）。"""
        spec = self._spec or {}
        normal = spec.get("muted") or spec.get("text") or "#64748B"
        active = spec.get("accent") or spec.get("tr") or "#2563EB"
        for key, button in getattr(self, "_tool_buttons", {}).items():
            kind = self._RANGE_ICON_KINDS.get(key, "box")
            button.setIcon(icons.axis_range_icon(kind, normal, active))

    def _place_axis_buttons(self):
        """v3.2 起范围按钮在卡头里，只保留图例定位（浮层不再移动）。"""
        self._place_legend()
        self._place_avg_pill()

    def _build_avg_band_ui(self):
        """Build LinearRegionItem shaded band and floating inline control pill."""
        self._avg_region = pg.LinearRegionItem(
            values=(0.0, 1.0), orientation="vertical",
            movable=True, swapMode="sort")
        self._avg_region.setZValue(15)
        self._avg_region.setVisible(False)
        self.plot_item.addItem(self._avg_region, ignoreBounds=True)
        self._avg_region.sigRegionChanged.connect(self._on_avg_region_moved)
        self._avg_region.sigRegionChangeFinished.connect(
            self._on_avg_region_finished)
        self._apply_avg_band_colors()

        pill = QtWidgets.QFrame(self.plot.viewport())
        pill.setObjectName("%s_avg_pill" % self._which)
        pill.setFrameShape(QtWidgets.QFrame.StyledPanel)
        pill_root = QtWidgets.QVBoxLayout(pill)
        pill_root.setContentsMargins(6, 4, 6, 4)
        pill_root.setSpacing(3)
        self._avg_pill_root = pill_root
        self._avg_row1 = QtWidgets.QHBoxLayout()
        self._avg_row1.setContentsMargins(0, 0, 0, 0)
        self._avg_row1.setSpacing(4)
        self._avg_row2 = QtWidgets.QHBoxLayout()
        self._avg_row2.setContentsMargins(0, 0, 0, 0)
        self._avg_row2.setSpacing(4)
        pill_root.addLayout(self._avg_row1)
        pill_root.addLayout(self._avg_row2)
        self._avg_pill_wrapped = False
        self._avg_from_dirty = False
        self._avg_to_dirty = False
        self._avg_valid = True

        mono = QtGui.QFont()
        mono.setFamilies(["Cascadia Mono", "Consolas", "monospace"])
        mono.setStyleHint(QtGui.QFont.Monospace)

        self._avg_from_label = QtWidgets.QLabel(pill)
        self._avg_from_edit = QtWidgets.QLineEdit(pill)
        self._avg_from_edit.setObjectName("%s_avg_from_edit" % self._which)
        self._avg_from_edit.setProperty("role", "numeric")
        self._avg_from_edit.setFont(mono)
        self._avg_from_edit.setFixedWidth(58)
        self._avg_from_edit.setAlignment(QtCore.Qt.AlignRight)

        self._avg_dash_label = QtWidgets.QLabel("—", pill)

        self._avg_to_label = QtWidgets.QLabel(pill)
        self._avg_to_edit = QtWidgets.QLineEdit(pill)
        self._avg_to_edit.setObjectName("%s_avg_to_edit" % self._which)
        self._avg_to_edit.setProperty("role", "numeric")
        self._avg_to_edit.setFont(mono)
        self._avg_to_edit.setFixedWidth(58)
        self._avg_to_edit.setAlignment(QtCore.Qt.AlignRight)

        self._avg_info_label = QtWidgets.QLabel(pill)
        self._avg_info_label.setObjectName("%s_avg_info_label" % self._which)
        self._avg_info_label.setTextFormat(QtCore.Qt.PlainText)

        self._avg_retain_btn = QtWidgets.QPushButton(pill)
        self._avg_retain_btn.setObjectName("%s_avg_retain_btn" % self._which)
        self._avg_retain_btn.setProperty("primary", True)
        self._avg_retain_btn.setCursor(QtCore.Qt.PointingHandCursor)

        self._avg_cancel_btn = QtWidgets.QPushButton("✕", pill)
        self._avg_cancel_btn.setObjectName("%s_avg_cancel_btn" % self._which)
        self._avg_cancel_btn.setCursor(QtCore.Qt.PointingHandCursor)
        self._avg_cancel_btn.setFixedWidth(26)

        self._set_avg_pill_wrapped(False, force=True)

        self._avg_from_edit.textChanged.connect(self._mark_avg_from_dirty)
        self._avg_to_edit.textChanged.connect(self._mark_avg_to_dirty)
        self._avg_from_edit.editingFinished.connect(self._on_avg_edit_committed)
        self._avg_from_edit.returnPressed.connect(self._on_avg_edit_committed)
        self._avg_to_edit.editingFinished.connect(self._on_avg_edit_committed)
        self._avg_to_edit.returnPressed.connect(self._on_avg_edit_committed)
        self._avg_retain_btn.clicked.connect(
            lambda _checked=False: self.avg_band_retain_requested.emit())
        self._avg_cancel_btn.clicked.connect(
            lambda _checked=False: self.avg_band_cancel_requested.emit())

        pill.hide()
        self.avg_pill = pill

    def _set_avg_pill_wrapped(self, wrapped, force=False):
        wrapped = bool(wrapped)
        if not force and getattr(self, "_avg_pill_wrapped", False) == wrapped:
            return
        self._avg_pill_wrapped = wrapped
        for row in (self._avg_row1, self._avg_row2):
            while row.count():
                row.takeAt(0)
        if not wrapped:
            self._avg_info_label.setWordWrap(False)
            self._avg_info_label.setSizePolicy(
                QtWidgets.QSizePolicy.Preferred,
                QtWidgets.QSizePolicy.Preferred)
            for widget in (
                    self._avg_from_label, self._avg_from_edit,
                    self._avg_dash_label, self._avg_to_label,
                    self._avg_to_edit, self._avg_info_label,
                    self._avg_retain_btn, self._avg_cancel_btn):
                self._avg_row1.addWidget(widget, 0, QtCore.Qt.AlignVCenter)
            self._avg_pill_root.setSpacing(0)
        else:
            self._avg_info_label.setWordWrap(True)
            self._avg_info_label.setSizePolicy(
                QtWidgets.QSizePolicy.Expanding,
                QtWidgets.QSizePolicy.Preferred)
            for widget in (
                    self._avg_from_label, self._avg_from_edit,
                    self._avg_dash_label, self._avg_to_label,
                    self._avg_to_edit):
                self._avg_row1.addWidget(widget, 0, QtCore.Qt.AlignVCenter)
            self._avg_row1.addStretch(1)
            self._avg_row1.addWidget(
                self._avg_retain_btn, 0, QtCore.Qt.AlignVCenter)
            self._avg_row1.addWidget(
                self._avg_cancel_btn, 0, QtCore.Qt.AlignVCenter)
            self._avg_row2.addWidget(
                self._avg_info_label, 1, QtCore.Qt.AlignVCenter)
            self._avg_pill_root.setSpacing(3)

    def _place_avg_pill(self):
        pill = getattr(self, "avg_pill", None)
        if pill is None or not pill.isVisible():
            return
        vp_w = max(1, int(self.plot.viewport().width()))
        vp_h = max(1, int(self.plot.viewport().height()))
        max_w = max(120, vp_w - 8)
        pill.setMaximumWidth(max_w)
        self._set_avg_pill_wrapped(False)
        self._avg_pill_root.activate()
        single_w = max(int(pill.sizeHint().width()),
                       int(pill.minimumSizeHint().width()))
        if single_w > max_w:
            self._set_avg_pill_wrapped(True)
            self._avg_pill_root.activate()
        hint = pill.sizeHint()
        min_hint = pill.minimumSizeHint()
        target_w = min(max(int(hint.width()), int(min_hint.width()), 120), max_w)
        h_for_w = pill.heightForWidth(target_w)
        target_h = max(int(h_for_w if h_for_w > 0 else 0),
                       int(hint.height()), int(min_hint.height()), 28)
        pill.resize(target_w, target_h)
        actual_w = int(pill.width())
        actual_h = int(pill.height())
        try:
            rect = self.view_box.sceneBoundingRect()
            top_left = self.plot.mapFromScene(rect.topLeft())
            top_right = self.plot.mapFromScene(rect.topRight())
            vb_left = int(top_left.x())
            vb_right = int(top_right.x())
            vb_top = int(top_left.y())
        except Exception:       # noqa: BLE001
            vb_left, vb_right, vb_top = 4, vp_w - 4, 4
        center_x = (vb_left + vb_right - actual_w) // 2
        max_x = max(4, vp_w - actual_w - 4)
        min_x = min(max(4, vb_left + 6), max_x)
        x = max(min_x, min(center_x, max_x))
        max_y = max(4, vp_h - actual_h - 4)
        y = max(4, min(max(4, vb_top + 6), max_y))
        pill.move(x, y)
        pill.raise_()

    def _apply_avg_band_colors(self):
        region = getattr(self, "_avg_region", None)
        if region is None:
            return
        accent = self._accent_color()
        fill = pg.mkColor(accent)
        fill.setAlpha(45)
        hover_fill = pg.mkColor(accent)
        hover_fill.setAlpha(68)
        region.setBrush(pg.mkBrush(fill))
        region.setHoverBrush(pg.mkBrush(hover_fill))
        edge_pen = pg.mkPen(accent, width=1.6)
        hover_pen = pg.mkPen(accent, width=2.2)
        for line in getattr(region, "lines", ()):
            line.setPen(edge_pen)
            line.setHoverPen(hover_pen)

    def _apply_avg_preview_colors(self):
        if self._avg_preview_halo is None or self._avg_preview_curve is None:
            return
        accent = self._accent_color()
        halo_color = pg.mkColor(accent)
        halo_color.setAlpha(72)
        halo_pen = pg.mkPen(halo_color, width=6.0)
        halo_pen.setCapStyle(QtCore.Qt.RoundCap)
        main_pen = pg.mkPen(accent, width=2.2, style=QtCore.Qt.DashDotLine)
        self._avg_preview_halo.setPen(halo_pen)
        self._avg_preview_curve.setPen(main_pen)

    def _ensure_avg_preview_items(self):
        if self._avg_preview_halo is None:
            self._avg_preview_halo = pg.PlotDataItem(connect="finite")
            self._avg_preview_halo.setZValue(12)
            self._avg_preview_halo.setVisible(False)
            self.plot_item.addItem(self._avg_preview_halo, ignoreBounds=True)
        if self._avg_preview_curve is None:
            self._avg_preview_curve = pg.PlotDataItem(connect="finite")
            self._avg_preview_curve.setZValue(13)
            self._avg_preview_curve.setVisible(False)
            self.plot_item.addItem(self._avg_preview_curve, ignoreBounds=True)
        self._apply_avg_preview_colors()

    def set_avg_preview(self, x_data, y_data, state=None):
        """Draw or update the live interval-averaged preview curve on this panel."""
        state = state or self._state
        if state is None or x_data is None or y_data is None:
            self.clear_avg_preview()
            return
        x_arr = np.asarray(x_data, dtype=float).ravel()
        y_arr = np.asarray(y_data, dtype=float).ravel()
        if x_arr.size == 0 or y_arr.size == 0 or x_arr.size != y_arr.size:
            self.clear_avg_preview()
            return
        self._avg_preview_data = (x_arr.copy(), y_arr.copy())
        x_plot = self._map_x(x_arr, state)
        unit_scale = float(getattr(state.view, "unit_scale", 1.0))
        y_plot = y_arr * unit_scale
        mask = np.isfinite(x_plot) & np.isfinite(y_plot)
        self._ensure_avg_preview_items()
        if not np.any(mask):
            self._avg_preview_halo.setData([], [])
            self._avg_preview_curve.setData([], [])
            self._avg_preview_halo.setVisible(False)
            self._avg_preview_curve.setVisible(False)
            return
        xv = x_plot[mask]
        yv = y_plot[mask]
        self._avg_preview_halo.setData(xv, yv)
        self._avg_preview_curve.setData(xv, yv)
        self._avg_preview_halo.setVisible(True)
        self._avg_preview_curve.setVisible(True)

    def clear_avg_preview(self):
        """Clear and hide the live averaging preview curve."""
        self._avg_preview_data = None
        for item in (self._avg_preview_halo, self._avg_preview_curve):
            if item is not None:
                try:
                    item.setData([], [])
                    item.setVisible(False)
                except Exception:   # noqa: BLE001
                    pass

    def avg_preview_data(self):
        """Return currently plotted preview (x_plot, y_plot) arrays, or None."""
        if (self._avg_preview_curve is None
                or not self._avg_preview_curve.isVisible()):
            return None
        data = self._avg_preview_curve.getData()
        return (np.asarray(data[0], dtype=float),
                np.asarray(data[1], dtype=float))

    def _format_avg_coord(self, value):
        val = float(value)
        if self._which == "bl":
            return "%.2f" % val
        if val == 0.0:
            return "0.000"
        if 0.01 <= abs(val) < 1000.0:
            return "%.3f" % val
        return "%.4g" % val

    def _mark_avg_from_dirty(self, *_args):
        if self._avg_active:
            self._avg_from_dirty = True
            self._avg_retain_btn.setEnabled(True)

    def _mark_avg_to_dirty(self, *_args):
        if self._avg_active:
            self._avg_to_dirty = True
            self._avg_retain_btn.setEnabled(True)

    def _set_avg_edits(self, lo, hi):
        for edit, val in ((self._avg_from_edit, lo), (self._avg_to_edit, hi)):
            edit.blockSignals(True)
            edit.setText(self._format_avg_coord(val))
            edit.blockSignals(False)
        self._avg_from_dirty = False
        self._avg_to_dirty = False

    def start_avg_band(self, lo, hi, bounds=None, focus_input=False):
        """Show and position the LinearRegionItem and floating control pill."""
        if self._state is None:
            return False
        lo_val, hi_val = sorted((float(lo), float(hi)))
        if bounds is not None:
            b_lo, b_hi = sorted((float(bounds[0]), float(bounds[1])))
            self._avg_bounds = (b_lo, b_hi)
            lo_val = max(b_lo, min(b_hi, lo_val))
            hi_val = max(b_lo, min(b_hi, hi_val))
            if lo_val > hi_val:
                lo_val, hi_val = hi_val, lo_val
        else:
            self._avg_bounds = None

        mapped = np.asarray(
            self._map_x(np.asarray([lo_val, hi_val], dtype=float), self._state),
            dtype=float)
        if not np.all(np.isfinite(mapped)):
            return False
        if self._avg_bounds is not None:
            mapped_b = np.asarray(
                self._map_x(np.asarray(self._avg_bounds, dtype=float),
                            self._state),
                dtype=float)
            if np.all(np.isfinite(mapped_b)) and mapped_b[1] >= mapped_b[0]:
                self._avg_region.setBounds(
                    [float(mapped_b[0]), float(mapped_b[1])])
            else:
                self._avg_region.setBounds([None, None])
        else:
            self._avg_region.setBounds([None, None])

        self._avg_syncing_region = True
        try:
            self._avg_region.setRegion((float(mapped[0]), float(mapped[1])))
        finally:
            self._avg_syncing_region = False
        self._avg_range = (lo_val, hi_val)
        self._avg_active = True
        self._avg_valid = True
        self._avg_region.setVisible(True)
        self._set_avg_edits(lo_val, hi_val)
        self._avg_retain_btn.setEnabled(True)
        self.avg_pill.show()
        self._place_avg_pill()
        self.set_tool_state("avg", True)
        if focus_input:
            self._avg_from_edit.setFocus()
            self._avg_from_edit.selectAll()
        return True

    def stop_avg_band(self):
        """Hide the LinearRegionItem and floating control pill."""
        self._avg_throttle_timer.stop()
        self._avg_active = False
        self._avg_valid = False
        self._avg_from_dirty = False
        self._avg_to_dirty = False
        self._avg_pointer_captured = False
        self._avg_bounds = None
        self._avg_range = None
        self._avg_region.setVisible(False)
        self.avg_pill.hide()
        self.set_tool_state("avg", False)

    def is_avg_band_active(self):
        return bool(self._avg_active)

    def avg_band_range(self):
        return tuple(self._avg_range) if self._avg_range is not None else None

    def set_avg_pill_status(self, info_text, valid=True, tooltip=""):
        self._avg_valid = bool(valid)
        self._avg_info_label.setText(str(info_text or ""))
        self._avg_info_label.setToolTip(str(tooltip or ""))
        self._avg_retain_btn.setEnabled(self._avg_valid)
        self._place_avg_pill()

    def _on_avg_region_moved(self):
        if self._avg_syncing_region or not self._avg_active:
            return
        if not self._avg_throttle_timer.isActive():
            self._avg_throttle_timer.start()

    def _on_avg_region_finished(self):
        if self._avg_syncing_region or not self._avg_active:
            return
        self._avg_throttle_timer.stop()
        self._emit_avg_band_from_region()

    def _emit_avg_band_from_region(self):
        if not self._avg_active or self._state is None:
            return
        plot_lo, plot_hi = self._avg_region.getRegion()
        data_vals = np.asarray(
            self._map_x_inverse(
                np.asarray([plot_lo, plot_hi], dtype=float), self._state),
            dtype=float)
        if not np.all(np.isfinite(data_vals)):
            return
        lo, hi = sorted((float(data_vals[0]), float(data_vals[1])))
        if self._avg_bounds is not None:
            b_lo, b_hi = self._avg_bounds
            lo = max(b_lo, min(b_hi, lo))
            hi = max(b_lo, min(b_hi, hi))
        self._avg_range = (lo, hi)
        self._set_avg_edits(lo, hi)
        self.avg_band_changed.emit(lo, hi)

    def _on_avg_edit_committed(self):
        if not self._avg_active or not (self._avg_from_dirty or self._avg_to_dirty):
            return
        self.commit_avg_inputs()

    def sync_avg_band_for_retain(self):
        """Ensure pending user edits or throttled region moves are synced before Retain."""
        if not self._avg_active or self._state is None:
            return False
        if self._avg_from_dirty or self._avg_to_dirty:
            if not self.commit_avg_inputs():
                return False
        elif self._avg_throttle_timer.isActive():
            self._avg_throttle_timer.stop()
            self._emit_avg_band_from_region()
        return bool(self._avg_valid)

    def commit_avg_inputs(self):
        """Parse edited From/To inputs (preserving untouched endpoints), sync region, and emit."""
        if not self._avg_active or self._state is None:
            return False
        cur_range = self._avg_range
        parse_from = self._avg_from_dirty or cur_range is None
        parse_to = self._avg_to_dirty or cur_range is None
        try:
            lo = (float(self._avg_from_edit.text().strip())
                  if parse_from else float(cur_range[0]))
            hi = (float(self._avg_to_edit.text().strip())
                  if parse_to else float(cur_range[1]))
        except ValueError:
            self.set_avg_pill_status(
                ui_text(self._lang, "avg_pill_invalid"), valid=False)
            return False
        if not (np.isfinite(lo) and np.isfinite(hi)):
            self.set_avg_pill_status(
                ui_text(self._lang, "avg_pill_invalid"), valid=False)
            return False
        if lo > hi:
            lo, hi = hi, lo
        if self._avg_bounds is not None:
            b_lo, b_hi = self._avg_bounds
            lo = max(b_lo, min(b_hi, lo))
            hi = max(b_lo, min(b_hi, hi))
            if lo > hi:
                lo, hi = hi, lo
        mapped = np.asarray(
            self._map_x(np.asarray([lo, hi], dtype=float), self._state),
            dtype=float)
        if not np.all(np.isfinite(mapped)):
            self.set_avg_pill_status(
                ui_text(self._lang, "avg_pill_invalid"), valid=False)
            return False
        self._set_avg_edits(lo, hi)
        self._avg_syncing_region = True
        try:
            self._avg_region.setRegion((float(mapped[0]), float(mapped[1])))
        finally:
            self._avg_syncing_region = False
        self._avg_range = (float(lo), float(hi))
        self.avg_band_changed.emit(float(lo), float(hi))
        return True

    def _avg_region_hit_zone(self, scene_pos):
        """Return 'edge', 'body', or None for pointer interaction with active avg band."""
        if not self._avg_active or not self._avg_region.isVisible():
            return None
        scene = self.plot.scene()
        grabber = scene.mouseGrabberItem() if scene is not None else None
        if grabber in getattr(self._avg_region, "lines", ()):
            return "edge"
        if grabber is self._avg_region:
            return "body"
        if not self.view_box.sceneBoundingRect().contains(scene_pos):
            return None
        r_lo, r_hi = self._avg_region.getRegion()
        sx_lo = self.view_box.mapViewToScene(
            QtCore.QPointF(float(r_lo), 0.0)).x()
        sx_hi = self.view_box.mapViewToScene(
            QtCore.QPointF(float(r_hi), 0.0)).x()
        if (abs(scene_pos.x() - sx_lo) <= 6.0
                or abs(scene_pos.x() - sx_hi) <= 6.0):
            return "edge"
        x_min, x_max = min(sx_lo, sx_hi), max(sx_lo, sx_hi)
        if x_min <= scene_pos.x() <= x_max:
            return "body"
        return None

    def _build_floating_legend(self):
        """把自绘图例搬进无边框浮窗（圆角卡片 + 投影，可拖动/关闭）。

        v3.8.0：窗口改为 FramelessWindowHint + 半透明底，卡片自带 12px 阴影
        边距；标题栏由卡片内的抓取点阵 + 关闭按钮替代。
        """
        window = QtWidgets.QFrame(
            self,
            QtCore.Qt.Tool | QtCore.Qt.FramelessWindowHint)
        window.setObjectName("%s_legend_window" % self._which)
        window.setWindowTitle(
            "%s Legend" % ("Kinetics" if self._which == "tr" else "Spectrum"))
        window.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        window.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
        window.setFocusPolicy(QtCore.Qt.NoFocus)
        layout = QtWidgets.QVBoxLayout(window)
        layout.setContentsMargins(FLOATING_MARGIN, FLOATING_MARGIN,
                                  FLOATING_MARGIN, FLOATING_MARGIN)
        layout.setSpacing(0)
        self.legend_widget.setParent(window)
        self.legend_widget.set_floating(True)
        self.legend_widget.set_title(
            "KINETICS" if self._which == "tr" else "SPECTRUM")
        layout.addWidget(self.legend_widget)
        self.legend_widget.close_requested.connect(window.close)
        window.installEventFilter(self)
        self.legend_window = window

    def hide_floating_legend(self):
        if getattr(self, "legend_window", None) is not None:
            self.legend_window.hide()

    def show_floating_legend(self):
        """右键菜单重新打开被用户关闭的独立图例窗。"""
        if not getattr(self, "_legend_visible", True):
            return
        self._legend_window_closed = False
        self._place_floating_legend()

    def set_legend_visible(self, visible):
        """全局显示/隐藏图例（Settings -> Show Legends，v3.8.1）。"""
        self._legend_visible = bool(visible)
        self._place_legend()

    def eventFilter(self, watched, event):
        if (getattr(self, "legend_window", None) is not None
                and watched is self.legend_window
                and event.type() == QtCore.QEvent.Close):
            # 用户点了浮窗的关闭按钮：记住状态，后续重绘不再强行弹回来；
            # 右键菜单 "Show Legend Window" 可重新打开。
            self._legend_window_closed = True
        return super().eventFilter(watched, event)

    def _place_floating_legend(self):
        """首次在绘图区外找空位，之后保留用户拖动的位置。"""
        legend = self.legend_widget
        window = self.legend_window
        if not getattr(self, "_legend_visible", True):
            window.hide()
            return
        # 只有当前曲线（没有保留曲线）时不弹独立图例：单行图例没信息量，
        # 保留曲线一出现才显示小浮窗。
        if legend.row_count() <= 1 or self._legend_window_closed:
            window.hide()
            return
        if legend.layout() is not None:
            legend.layout().activate()
        hint = legend.sizeHint()
        window.resize(max(int(hint.width()) + 2 * FLOATING_MARGIN, 60),
                      max(int(hint.height()) + 2 * FLOATING_MARGIN, 40))
        legend.show()
        window.show()
        window.raise_()
        if self._legend_window_placed:
            return
        main = self.window()
        screen = (QtGui.QGuiApplication.screenAt(
            main.frameGeometry().center())
            or QtGui.QGuiApplication.primaryScreen())
        avail = (screen.availableGeometry() if screen is not None
                 else QtCore.QRect(0, 0, 1920, 1080))
        width, height = window.width(), window.height()
        top = main.mapToGlobal(QtCore.QPoint(0, 40)).y() - FLOATING_MARGIN
        top = max(avail.top(), min(top, avail.bottom() - height + 1))
        right_x = (main.mapToGlobal(QtCore.QPoint(main.width(), 0)).x()
                   + 8 - FLOATING_MARGIN)
        left_x = (main.mapToGlobal(QtCore.QPoint(0, 0)).x()
                  - width - 8 + FLOATING_MARGIN)
        other_panel = getattr(main, "bl_panel" if self._which == "tr"
                              else "tr_panel", None)
        occupied = QtCore.QRect()
        if other_panel is not None and other_panel._legend_window_placed:
            occupied = other_panel.legend_window.frameGeometry()
        positions = [QtCore.QPoint(x, top) for x in (right_x, left_x)]
        if not occupied.isEmpty():
            positions.extend(QtCore.QPoint(x, occupied.bottom() + 9)
                             for x in (right_x, left_x))
        fallback = QtCore.QPoint(
            max(avail.left(), avail.right() - width - 8), top)
        positions.append(fallback)
        if not occupied.isEmpty():
            positions.extend([
                QtCore.QPoint(occupied.left() - width - 8, top),
                QtCore.QPoint(occupied.right() + 9, top),
                QtCore.QPoint(fallback.x(), occupied.bottom() + 9),
            ])
        for pos in positions:
            rect = QtCore.QRect(pos, window.size())
            if avail.contains(rect) and not occupied.intersects(rect):
                break
        else:
            pos = fallback
        window.move(pos)
        self._legend_window_placed = True

    def _place_legend(self, defer=True):
        legend = getattr(self, "legend_widget", None)
        if legend is None or legend.row_count() == 0:
            if legend is not None:
                legend.hide()
            if getattr(self, "legend_window", None) is not None:
                self.legend_window.hide()
            return
        if not getattr(self, "_legend_visible", True):
            legend.hide()
            if getattr(self, "legend_window", None) is not None:
                self.legend_window.hide()
            return
        if getattr(self, "legend_window", None) is not None:
            self._place_floating_legend()
            return
        legend.show()
        if legend.layout() is not None:
            legend.layout().activate()
        hint = legend.sizeHint()
        layout = legend.layout()
        if layout is not None:
            layout_hint = layout.sizeHint()
            hint = QtCore.QSize(max(hint.width(), layout_hint.width()),
                                max(hint.height(), layout_hint.height()))
        legend.setMinimumSize(
            max(int(hint.width()), LEGEND_MIN_SIZE[0]),
            max(int(hint.height()), LEGEND_MIN_SIZE[1]))
        legend.resize(max(int(hint.width()), 1), max(int(hint.height()), 1))
        rect = self.view_box.sceneBoundingRect()
        top_right = self.plot.mapFromScene(rect.topRight())
        legend.move(max(0, int(top_right.x()) - legend.width() - 10),
                    max(0, int(top_right.y()) + 8))
        legend.raise_()
        # 新建行的 sizeHint 要等一次事件循环才 polish；延后一帧再按真实
        # sizeHint 定位（否则 overlay 会停在 22×14 的初始尺寸）。
        if defer and not self._legend_place_pending:
            self._legend_place_pending = True
            QtCore.QTimer.singleShot(0, self._place_legend_deferred)

    def _place_legend_deferred(self):
        self._legend_place_pending = False
        self._place_legend(defer=False)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_axis_buttons()

    def showEvent(self, event):
        super().showEvent(event)
        self._place_axis_buttons()

    # ------------------------------------------------------------------ #
    # 视图状态 / 文案 / 配色
    # ------------------------------------------------------------------ #
    def set_view_state(self, state):
        """把 ViewState / RetainedState 同步到工具条控件（不触发信号）。"""
        view = state.view
        if self.HAS_SCALE and self.scale_combo is not None:
            scale = normalize_time_scale(getattr(view, "tr_scale", "linear"))
            idx = self.scale_combo.findData(scale)
            if idx < 0:
                values = [value for _label, value in self.SCALE_OPTIONS]
                idx = values.index(scale) if scale in values else 0
            self.scale_combo.blockSignals(True)
            self.scale_combo.setCurrentIndex(idx)
            self.scale_combo.blockSignals(False)
        if self.HAS_STYLE and self.style_combo is not None:
            labels = [label for label, value in self.STYLE_OPTIONS]
            try:
                index = [value for _label, value in self.STYLE_OPTIONS].index(
                    view.tr_plot_style)
            except ValueError:
                index = 0
            self.style_combo.blockSignals(True)
            self.style_combo.setCurrentIndex(index)
            self.style_combo.blockSignals(False)
        show = view.show_current_tr if self._which == "tr" else view.show_current_bl
        if self.show_check is not None:
            self.show_check.blockSignals(True)
            self.show_check.setChecked(bool(show))
            self.show_check.blockSignals(False)

    def set_tool_state(self, key, active):
        """高亮/熄灭一个坐标轴贴边按钮（v1 _set_tool_state 的 Qt 版）。"""
        button = self._tool_buttons.get(key)
        if button is None:
            return
        button.setChecked(bool(active))

    def apply_plot_colors(self, spec):
        """主题切换：刷背景/轴线/图例/标记线颜色（D2）。"""
        self._spec = spec
        self._background = spec["axes_bg"]
        apply_plot_style(self.plot, spec, boxed=bool(spec.get("boxed", True)))
        if hasattr(self.legend, "setLabelTextColor"):
            self.legend.setLabelTextColor(spec["text"])
        self._marker.setPen(pg.mkPen(spec["marker"], width=1,
                                    style=QtCore.Qt.DashLine))
        self._placeholder.setColor(spec["muted"])
        if getattr(self, "legend_widget", None) is not None:
            self.legend_widget.set_spec(spec)
        self._apply_avg_band_colors()
        self._apply_avg_preview_colors()
        self._refresh_range_icons()
        marker = getattr(self, "linlog_marker", None)
        if marker is not None:
            marker.set_spec(spec)

    def retranslate(self, lang):
        self._lang = lang
        self._placeholder.setText(t(lang, "open_prompt"))
        tip_keys = {
            "y_cur": "range_tip_y_cur",
            "y_all": "range_tip_y_all",
            "x_cur": "range_tip_x_cur",
            "x_all": "range_tip_x_all",
            "box": "range_tip_box",
            "avg": "range_tip_avg_bl" if self._which == "bl" else "range_tip_avg_tr",
        }
        for key, button in getattr(self, "_tool_buttons", {}).items():
            tip_key = tip_keys.get(key)
            if tip_key:
                button.setToolTip(ui_text(lang, tip_key))
        if hasattr(self, "_avg_from_label"):
            self._avg_from_label.setText(ui_text(lang, "avg_pill_from"))
            self._avg_to_label.setText(ui_text(lang, "avg_pill_to"))
            self._avg_retain_btn.setText(ui_text(lang, "avg_pill_retain"))
            self._avg_retain_btn.setToolTip(
                ui_text(lang, "avg_pill_retain_tip"))
            self._avg_cancel_btn.setToolTip(
                ui_text(lang, "avg_pill_cancel_tip"))
            self._place_avg_pill()
        legend = getattr(self, "legend_widget", None)
        if legend is not None:
            legend.set_language(lang)
            if getattr(self, "legend_window", None) is not None:
                self.legend_window.setWindowTitle(
                    ui_text(lang, "legend_window_%s" % self._which))
                legend.set_title(ui_text(lang, "legend_title_%s" % self._which))

    def set_placeholder(self, text=None):
        """切到空状态：清曲线/图例/标记线/旧刻度，只留提示文本。

        v1 _draw_placeholders 在无 dataset（Project->New、打开项目缺源失败）时
        会把三张图都清空；Qt 侧此前只有热图切占位，TR/BL 仍残留旧曲线/图例。
        """
        if text is None:
            text = t(self._lang, "open_prompt")
        for item in self._data_items:
            try:
                self.plot_item.removeItem(item)
            except Exception:       # noqa: BLE001 - 图元已随场景销毁
                pass
        self._data_items = []
        self._retained_items = []
        self._current_curve = None
        self._current_label_item = None
        self._x_raw = np.array([], dtype=float)
        self._values = np.array([], dtype=float)
        try:
            self.legend.clear()
        except Exception:           # noqa: BLE001 - 图例不可用不应阻断空状态
            pass
        self._marker.setVisible(False)
        self.stop_avg_band()
        self.clear_avg_preview()
        for side in ("bottom", "left"):
            try:
                self.plot_item.getAxis(side).setTicks([[]])
            except Exception:       # noqa: BLE001
                pass
        try:
            self.view_box.setRange(xRange=(0.0, 1.0), yRange=(0.0, 1.0),
                                   padding=0.0)
        except Exception:           # noqa: BLE001
            pass
        if getattr(self, "legend_widget", None) is not None:
            self._legend_entries = []
            self.legend_widget.clear()
            self.legend_widget.hide()
            self.hide_floating_legend()
        self._placeholder.setText(text)
        # 占位文字锚定在占位视图 (0..1) 的中心；否则默认 (0,0) 会落在左下角
        # 并被裁剪（v3.2.0 空状态审阅发现）。
        self._placeholder.setPos(0.5, 0.5)
        self._set_placeholder_visible(True)

    def _set_placeholder_visible(self, visible):
        self._placeholder.setVisible(bool(visible))

    # ------------------------------------------------------------------ #
    # 绘制
    # ------------------------------------------------------------------ #
    def _map_x(self, values, state):
        raise NotImplementedError

    def _map_x_inverse(self, values, state):
        raise NotImplementedError

    def _x_axis_label(self, state):
        raise NotImplementedError

    def _hidden(self, state):
        return state.retained.tr_hidden if self._which == "tr" else state.retained.bl_hidden

    def _selected(self, state):
        return state.retained.tr_selected if self._which == "tr" else state.retained.bl_selected

    def _current_visible(self, state):
        return (state.view.show_current_tr if self._which == "tr"
                else state.view.show_current_bl)

    @staticmethod
    def _dataset_tip(dataset):
        """数据集 → 图例悬浮提示（优先完整路径，退回文件名）。"""
        if dataset is None:
            return ""
        path = getattr(dataset, "path", None)
        if path:
            return str(path)
        return str(getattr(dataset, "name", "") or "")

    def render(self, x_values, values, retained, state, colors, label,
               xlim=None, ylim=None):
        """全量重绘：保留曲线 + 当前曲线 + 标记线 + 范围/刻度。"""
        self._state = state
        self._spec = colors
        self._lang = state.lang
        self._x_raw = np.asarray(x_values, dtype=float)
        self._values = np.asarray(values, dtype=float)

        # 清掉上一次的数据图元（不碰坐标轴/图例/标记线）
        for item in self._data_items:
            try:
                self.plot_item.removeItem(item)
            except Exception:       # noqa: BLE001 - 图元已随场景销毁
                pass
        self._data_items = []
        self._retained_items = []
        self._current_curve = None
        self._current_label_item = None
        self.legend.clear()

        x_plot = self._map_x(self._x_raw, state)
        hidden = self._hidden(state)
        selected = self._selected(state)

        # 保留曲线（v1：alpha 0.45、选中加粗到 2.5、隐藏的不画；
        # v1 _tr_plot_kwargs 的 Line/L+Pt/Points 样式同样作用于保留曲线）
        retained_style = state.view.tr_plot_style if self._which == "tr" else "line"
        for index, (rx, ry, rlabel) in enumerate(retained):
            label_text = str(rlabel)
            if label_text in hidden:
                continue
            rx = np.asarray(rx, dtype=float)
            ry = np.asarray(ry, dtype=float)
            rxp = self._map_x(rx, state)
            is_selected = label_text in selected
            width = 2.5 if is_selected else 1.0
            # v3.3.6：选中的保留曲线改为不透明（宽度仍 2.5px），与当前曲线
            # 一样清晰；未选中保留曲线保持 v1 的 1.0px / 45% 透明。
            retained_pen = _alpha_pen(retained_color(index), width,
                                      1.0 if is_selected else 0.45)
            style_kwargs = {}
            if retained_style in ("line_marker", "marker"):
                mark_color = pg.mkColor(retained_color(index))
                mark_color.setAlphaF(0.45)
                style_kwargs = {
                    "symbol": "o",
                    "symbolSize": 3 if retained_style == "line_marker" else 4,
                    "symbolPen": pg.mkPen(mark_color),
                    "symbolBrush": pg.mkBrush(mark_color),
                }
                if retained_style == "marker":
                    retained_pen = pg.mkPen(None)
            item = self.plot_item.plot(
                rxp, ry, pen=retained_pen, name=label_text, connect="finite",
                **style_kwargs)
            self._data_items.append(item)
            self._retained_items.append(item)

        # 当前曲线：隐藏/选中状态用固定的 CURRENT_CURVE_KEY 作身份，
        # 与坐标文案解耦（否则与同坐标的保留曲线/其它数据集互相牵连）。
        show_current = (self._current_visible(state)
                        and CURRENT_CURVE_KEY not in hidden)
        current_mask = self._current_mask(x_plot, self._values)
        selected = self._selected(state)
        current_selected = CURRENT_CURVE_KEY in selected
        pen = pg.mkPen(colors["tr"] if self._which == "tr" else colors["bl"],
                       width=2.5 if current_selected else 2)
        current_pen = pen
        plot_kwargs = {}
        if self._which == "tr":
            # v1 _tr_plot_kwargs：Line / L+Pt / Points 三种样式只作用于当前曲线
            style = state.view.tr_plot_style
            color = pen.color()
            if style in ("line_marker", "marker"):
                plot_kwargs = {
                    "symbol": "o",
                    "symbolSize": 4 if style == "line_marker" else 5,
                    "symbolPen": pg.mkPen(color),
                    "symbolBrush": pg.mkBrush(color),
                }
            if style == "marker":
                # 只画点不连线（v1 linestyle="None"）；pen 只能传一次，
                # 用 NoPen 而不是 plot_kwargs["pen"]=None（NB1 回归）
                current_pen = pg.mkPen(None)
        self._current_curve = self.plot_item.plot(
            x_plot[current_mask], self._values[current_mask],
            pen=current_pen, name=str(label), connect="finite", **plot_kwargs)
        self._current_curve.setVisible(bool(show_current))
        self._data_items.append(self._current_curve)
        self._current_mask_last = current_mask
        self._update_current_label_item(str(label))

        self._placeholder.setVisible(False)
        if hasattr(self.legend, "setLabelTextColor"):
            self.legend.setLabelTextColor(colors["text"])
        # B6 gap-ui：图例（保留曲线 + 当前曲线，含隐藏/选中态）
        self._legend_entries = []
        # v3.7.3：图例行 tooltip = 曲线来源的完整文件名（label 只放坐标）。
        origins = (getattr(state.retained, "tr_origins", {})
                   if self._which == "tr"
                   else getattr(state.retained, "bl_origins", {}))
        source_dataset = getattr(state.data, "dataset", None)
        if self._which == "tr":
            source_dataset = (getattr(state.data, "tr_dataset", None)
                              or source_dataset)
        current_tip = self._dataset_tip(source_dataset)
        for index, (_rx, _ry, rlabel) in enumerate(retained):
            label_text = str(rlabel)
            self._legend_entries.append(
                (label_text, label_text, retained_color(index),
                 label_text in hidden, label_text in selected, False,
                 str(origins.get(label_text) or label_text)))
        self._legend_entries.append(
            (CURRENT_CURVE_KEY, str(label),
             colors["tr"] if self._which == "tr" else colors["bl"],
             not bool(show_current), current_selected, True, current_tip))
        self.legend_widget.set_spec(colors)
        self.legend_widget.set_entries(self._legend_entries)
        self._apply_ranges(xlim, ylim, state)
        self._apply_axes(state)
        # v3.3.0 保留的可读性修复：空态 set_placeholder 会清空 bottom/left 刻度，
        # render 只经 apply_*_axis 恢复 bottom；这里恢复左轴（Y）自动刻度。
        self._restore_left_ticks()
        self._place_axis_buttons()

    def _restore_left_ticks(self):
        """恢复左轴（Y）自动刻度——有数据后必须显示数值刻度（v3.3.0）。"""
        try:
            self.plot_item.getAxis("left").setTicks(None)   # pyqtgraph None = 自动刻度
        except Exception:       # noqa: BLE001 - 轴不可用不应阻断绘制
            pass

    def _current_mask(self, x_plot, values):
        raise NotImplementedError

    def _apply_ranges(self, xlim, ylim, state):
        if xlim is not None:
            lo, hi = self._map_range(xlim, state)
            if lo is not None and hi is not None and hi > lo:
                self.plot_item.setXRange(lo, hi, padding=0)
        if ylim is not None:
            lo, hi = float(ylim[0]), float(ylim[1])
            if np.isfinite(lo) and np.isfinite(hi) and hi > lo:
                self.plot_item.setYRange(lo, hi, padding=0)

    def _map_range(self, xlim, state):
        raise NotImplementedError

    def _apply_axes(self, state):
        raise NotImplementedError

    def _update_current_label_item(self, label):
        """记录当前曲线在图例里的文本，便于增量更新。"""
        try:
            for sample, text in reversed(self.legend.items):
                item = getattr(sample, "item", sample)
                if item is self._current_curve:
                    self._current_label_item = text
                    return
        except Exception:       # noqa: BLE001 - 图例实现差异时不影响绘制
            pass

    # ------------------------------------------------------------------ #
    # 增量更新（点选/拖拽时只动当前曲线与标记线）
    # ------------------------------------------------------------------ #
    def update_current(self, x_values, values, label):
        """选中坐标变化后更新当前曲线（v1 update_profiles 的增量路径）。

        v3.3.5：曲线形状变化时 pyqtgraph 的旧 boundingRect 不一定被 Qt 标脏
        （GraphicsItem.prepareGeometryChange 为 no-op），拖动中（12 Hz 刷新）
        会留下旧曲线残影；这里在 setData 前后显式重绘旧/新曲线矩形。
        """
        if self._current_curve is None:
            return
        old_rect = None
        try:
            if self._current_curve.isVisible():
                old_rect = QtCore.QRectF(self._current_curve.sceneBoundingRect())
        except Exception:       # noqa: BLE001 - 场景未就绪
            old_rect = None
        x_plot = self._map_x(np.asarray(x_values, dtype=float), self._state)
        values = np.asarray(values, dtype=float)
        mask = self._current_mask(x_plot, values)
        self._current_curve.setData(x_plot[mask], values[mask])
        new_rect = None
        try:
            if self._current_curve.isVisible():
                new_rect = QtCore.QRectF(self._current_curve.sceneBoundingRect())
        except Exception:       # noqa: BLE001 - 场景未就绪
            new_rect = None
        invalidate_scene_rects(self.plot, [old_rect, new_rect])
        if label is not None:
            try:
                self._current_curve.opts["name"] = str(label)
            except Exception:   # noqa: BLE001 - 老版本 pyqtgraph 无 name 选项
                pass
            if self._current_label_item is not None:
                self._current_label_item.setText(str(label))
            # 图例中的当前曲线文字跟随十字线读数
            if getattr(self, "legend_widget", None) is not None and self._legend_entries:
                entries = list(self._legend_entries)
                last = entries[-1]
                # 只更新当前曲线那一行的显示文案，身份键（last[0]）不变
                entries[-1] = (last[0], str(label)) + tuple(last[2:])
                self._legend_entries = entries
                self.legend_widget.set_entries(entries)
                self._place_legend()

    def update_marker(self, index):
        """把标记线移到第 index 个采样点（越界/非正 log 时隐藏）。"""
        # v3.3.3：移动/隐藏前抓取旧位置，显式重绘（见 plotting.invalidate_scene_rects；
        # 拖动热图十字线时 TR/BL 自动 Y 范围同帧刷新会丢旧脏矩形，留下虚线残影）。
        old_rects = []
        try:
            if self._marker.isVisible():
                old_rects.append(QtCore.QRectF(self._marker.sceneBoundingRect()))
        except Exception:       # noqa: BLE001 - 场景未就绪时跳过
            old_rects = []
        if index is None or self._x_raw.size == 0 or not (0 <= int(index) < self._x_raw.size):
            self._marker.setVisible(False)
            invalidate_scene_rects(self.plot, old_rects)
            return
        index = int(index)
        pos = float(self._map_x(self._x_raw[index:index + 1], self._state)[0])
        if not np.isfinite(pos):
            self._marker.setVisible(False)
            invalidate_scene_rects(self.plot, old_rects)
            return
        self._marker.setPos(pos)
        self._marker.setVisible(True)
        invalidate_scene_rects(self.plot, old_rects)

    def update_ylim(self, ylim):
        if ylim is None:
            return
        lo, hi = float(ylim[0]), float(ylim[1])
        if np.isfinite(lo) and np.isfinite(hi) and hi > lo:
            self.plot_item.setYRange(lo, hi, padding=0)

    # ------------------------------------------------------------------ #
    # 鼠标交互
    # ------------------------------------------------------------------ #
    def _scene_to_data_x(self, scene_pos):
        rect = self.view_box.sceneBoundingRect()
        if not rect.contains(scene_pos):
            return None
        view_pos = self.view_box.mapSceneToView(scene_pos)
        value = float(view_pos.x())
        if not np.isfinite(value):
            return None
        return float(self._map_x_inverse(np.asarray([value]), self._state)[0])

    def _on_pressed(self, scene_pos):
        marker = getattr(self, "linlog_marker", None)
        if marker is not None:
            if marker.is_dragging():
                return
            if marker.hit_test(scene_pos):
                marker.begin_drag(scene_pos, panel_captured=True)
                return
        if self._box_armed:
            self._begin_box(scene_pos)
            return
        if self._avg_region_hit_zone(scene_pos) is not None:
            self._avg_pointer_captured = True
            return
        value = self._scene_to_data_x(scene_pos)
        if value is not None and np.isfinite(value):
            self.before_pick.emit(int(self.plot._press_seq))
            self.picked.emit(value)

    def _on_dragged(self, scene_pos):
        marker = getattr(self, "linlog_marker", None)
        if marker is not None and marker.is_dragging():
            if marker.is_panel_captured():
                marker.move_drag(scene_pos)
            return
        if self._box_armed and self._box_start is not None:
            self._update_box(scene_pos)
            return
        if self._avg_pointer_captured:
            return
        import time
        now = time.monotonic()
        if now - self._last_drag < 0.02:
            return
        self._last_drag = now
        self._dragging = True
        value = self._scene_to_data_x(scene_pos)
        if value is not None and np.isfinite(value):
            self.picked.emit(value)

    def _on_released(self, scene_pos):
        marker = getattr(self, "linlog_marker", None)
        press_seq = getattr(self.plot, "_press_seq", None)
        if marker is not None and (marker.is_dragging() or marker.just_finished(press_seq)):
            if marker.is_dragging() and marker.is_panel_captured():
                marker.end_drag(scene_pos)
            return
        if self._box_armed:
            self._finish_box(scene_pos)
            return
        if self._avg_pointer_captured:
            self._avg_pointer_captured = False
            return
        if self._dragging:
            # 松手位置也生效（拖拽中 20 ms 节流可能丢掉最后一帧），随后补全量重绘
            value = self._scene_to_data_x(scene_pos)
            if value is not None and np.isfinite(value):
                self.picked.emit(float(value))
            self._dragging = False
            self.interaction_finished.emit()

    def is_dragging(self):
        return bool(self._dragging)

    def _on_hovered(self, scene_pos):
        marker = getattr(self, "linlog_marker", None)
        if marker is not None and (marker.is_dragging() or marker.hit_test(scene_pos)):
            self.plot.setCursor(marker.hover_cursor())
            return
        if not self._box_armed:
            hit = self._avg_region_hit_zone(scene_pos)
            if hit == "edge":
                self.plot.setCursor(QtCore.Qt.SizeHorCursor)
                return
            if hit == "body":
                self.plot.setCursor(QtCore.Qt.OpenHandCursor)
                return
        if self.view_box.sceneBoundingRect().contains(scene_pos):
            self.plot.setCursor(QtCore.Qt.CrossCursor)
        else:
            self.plot.setCursor(QtCore.Qt.ArrowCursor)

    def _on_pointer_left(self):
        self.plot.setCursor(QtCore.Qt.ArrowCursor)

    # ------------------------------------------------------------------ #
    # B6 gap-ui：坐标轴双击编辑 / 右键菜单 / 框选缩放 / 滚轮缩放
    # ------------------------------------------------------------------ #
    def _on_axis_double_click(self, scene_pos):
        """双击分段标记 -> 编辑分界点/范围；双击轴 -> 编辑范围；双击空白 -> 重置缩放。"""
        marker = getattr(self, "linlog_marker", None)
        if marker is not None and marker.hit_test(scene_pos):
            marker.request_edit()
            return
        name = axis_band_at(self.plot_item, self.view_box, scene_pos)
        if name is not None:
            self.axis_range_requested.emit(name)
            return
        legend = getattr(self, "legend_widget", None)
        if (legend is not None and getattr(self, "legend_window", None) is None
                and legend.isVisible()):
            vp_pos = self.plot.mapFromScene(scene_pos)
            if legend.geometry().contains(vp_pos):
                return
        if (self._x_raw.size > 0
                and self.view_box.sceneBoundingRect().contains(scene_pos)):
            self.reset_zoom_requested.emit()

    def _on_wheel_zoom(self, scene_pos, steps, modifiers):
        if self._state is None or self._x_raw.size == 0:
            return
        marker = getattr(self, "linlog_marker", None)
        if marker is not None and marker.is_dragging():
            return
        band = axis_band_at(self.plot_item, self.view_box, scene_pos)
        inside = self.view_box.sceneBoundingRect().contains(scene_pos)
        shift = bool(modifiers & QtCore.Qt.ShiftModifier)
        ctrl = bool(modifiers & QtCore.Qt.ControlModifier)
        zoom_x, zoom_y = wheel_zoom_axes(band, inside, shift=shift, ctrl=ctrl)
        if not (zoom_x or zoom_y):
            return
        view_pos = self.view_box.mapSceneToView(scene_pos)
        anchor_x = float(view_pos.x())
        anchor_y = float(view_pos.y())
        if not (np.isfinite(anchor_x) and np.isfinite(anchor_y)):
            return
        x_cur, y_cur = self.view_box.viewRange()
        new_xlim = None
        new_ylim = None
        if zoom_x:
            scale = (
                normalize_time_scale(self._state.view.tr_scale)
                if self._which == "tr" else "linear"
            )
            is_log_x = (scale == "log")
            is_linlog_x = (scale == "linlog")
            if is_log_x:
                x_bounds = (-15.0, 15.0)
            elif is_linlog_x:
                x_bounds = (-1e6, 500.0)
            else:
                x_bounds = None
            new_x_plot = zoom_interval(
                x_cur[0], x_cur[1], anchor_x, steps,
                bounds=x_bounds, min_span=1e-6)
            x_data = np.asarray(self._map_x_inverse(
                np.asarray(new_x_plot, dtype=float), self._state), dtype=float)
            if np.all(np.isfinite(x_data)):
                xlo, xhi = sorted(float(v) for v in x_data)
                if xhi > xlo and (not is_log_x or xlo > 0.0):
                    new_xlim = (xlo, xhi)
        if zoom_y:
            ylo, yhi = zoom_interval(
                y_cur[0], y_cur[1], anchor_y, steps, min_span=1e-9)
            if np.isfinite(ylo) and np.isfinite(yhi) and yhi > ylo:
                new_ylim = (float(ylo), float(yhi))
        if new_xlim is not None or new_ylim is not None:
            self.wheel_zoom_requested.emit(new_xlim, new_ylim)

    def _emit_context_menu(self, pos):
        self.context_menu_requested.emit(self.plot.mapToGlobal(pos))

    def set_box_zoom(self, armed):
        """Box 开关：开启后左键拖出矩形框选 X/Y 一起缩放（再点退出）。"""
        self._box_armed = bool(armed)
        button = self._tool_buttons.get("box")
        if button is not None:
            button.setChecked(self._box_armed)
        self.plot.setCursor(QtCore.Qt.CrossCursor if self._box_armed
                            else QtCore.Qt.ArrowCursor)
        if not self._box_armed:
            self._clear_box()

    def is_box_zoom(self):
        return bool(self._box_armed)

    def _accent_color(self):
        spec = self._spec or {}
        return spec.get("accent") or spec.get("tr") or "#2563EB"

    def _begin_box(self, scene_pos):
        if not self._box_armed:
            return False
        if not self.view_box.sceneBoundingRect().contains(scene_pos):
            return False
        pos = self.view_box.mapSceneToView(scene_pos)
        self._box_start = (float(pos.x()), float(pos.y()))
        self._box_start_scene = scene_pos
        item = box_selection_item(
            QtCore.QRectF(pos, QtCore.QSizeF(0.0, 0.0)), self._accent_color())
        self.plot_item.addItem(item)
        self._box_rect = item
        return True

    def _update_box(self, scene_pos):
        if self._box_start is None or self._box_rect is None:
            return
        pos = self.view_box.mapSceneToView(scene_pos)
        x0, y0 = self._box_start
        self._box_rect.setRect(QtCore.QRectF(min(x0, float(pos.x())),
                                             min(y0, float(pos.y())),
                                             abs(float(pos.x()) - x0),
                                             abs(float(pos.y()) - y0)))

    def _finish_box(self, scene_pos):
        if self._box_start is None:
            self.set_box_zoom(False)
            self._on_hovered(scene_pos)
            self.box_zoom_finished.emit()
            return
        pos = self.view_box.mapSceneToView(scene_pos)
        x0, y0 = self._box_start
        x1, y1 = float(pos.x()), float(pos.y())
        start_scene = self._box_start_scene
        self._clear_box()
        x_range = self.view_box.viewRange()[0]
        y_range = self.view_box.viewRange()[1]
        span_x = abs(x_range[1] - x_range[0])
        span_y = abs(y_range[1] - y_range[0])
        if start_scene is None:
            start_scene = self.view_box.mapViewToScene(QtCore.QPointF(x0, y0))
        px0 = self.plot.mapFromScene(start_scene)
        px1 = self.plot.mapFromScene(scene_pos)
        applied = (abs(px1.x() - px0.x()) > 4
                   and abs(px1.y() - px0.y()) > 4
                   and abs(x1 - x0) > span_x * 1e-4
                   and abs(y1 - y0) > span_y * 1e-4)
        self.set_box_zoom(False)
        if applied:
            state = self._state
            x_data = np.asarray(self._map_x_inverse(
                np.asarray([x0, x1], dtype=float), state), dtype=float)
            xlo, xhi = sorted(float(v) for v in x_data)
            ylo, yhi = sorted((y0, y1))
            self.box_zoom_chosen.emit(xlo, xhi, ylo, yhi)
        self._on_hovered(scene_pos)
        self.box_zoom_finished.emit()

    def _clear_box(self):
        self._box_start = None
        self._box_start_scene = None
        item, self._box_rect = self._box_rect, None
        if item is not None:
            try:
                self.plot_item.removeItem(item)
            except Exception:       # noqa: BLE001 - 场景已销毁
                pass

    # ------------------------------------------------------------------ #
    # 供冒烟断言读取的只读视图
    # ------------------------------------------------------------------ #
    def current_curve_data(self):
        """当前曲线已绘制的 (x_plot, y) 数组（NaN 过滤后）。"""
        if self._current_curve is None:
            return (np.array([]), np.array([]))
        data = self._current_curve.getData()
        return (np.asarray(data[0], dtype=float), np.asarray(data[1], dtype=float))

    def retained_labels(self):
        """当前绘制出的保留曲线标签（按出现顺序）。"""
        labels = []
        for item in self._retained_items:
            try:
                labels.append(item.opts.get("name"))
            except Exception:   # noqa: BLE001
                labels.append(None)
        return labels

    def visible_curve_labels(self):
        labels = []
        for item in self._retained_items + ([self._current_curve] if self._current_curve else []):
            if item is not None and item.isVisible():
                try:
                    labels.append(item.opts.get("name"))
                except Exception:   # noqa: BLE001
                    labels.append(None)
        return labels

    def current_ylim(self):
        """当前 Y 轴可见范围（Sync Scale / 断言用）。"""
        y_range = self.view_box.viewRange()[1]
        return (float(y_range[0]), float(y_range[1]))

    def current_xlim(self):
        x_range = self.view_box.viewRange()[0]
        return (float(x_range[0]), float(x_range[1]))

    def marker_position(self):
        return float(self._marker.value())

    def marker_visible(self):
        if not self._marker.isVisible():
            return False
        return bool(np.isfinite(float(self._marker.value())))

    def curve_pen_color(self):
        if self._current_curve is None:
            return None
        pen = self._current_curve.opts.get("pen")
        if isinstance(pen, (tuple, list)):
            pen = pen[0] if pen else None
        if pen is None:
            return None
        if isinstance(pen, QtGui.QPen):
            return pen.color().name()
        color = pg.mkColor(pen)
        return color.name()

    def plot_background(self):
        return self._background

    def x_axis_ticks(self):
        """当前 X 轴刻度 (位置, 文本) 列表；自动刻度返回 None。"""
        ticks = self.plot_item.getAxis("bottom")._tickLevels
        if not ticks:
            return None
        return ticks

    def axis_label(self, side):
        axis = self.plot_item.getAxis(side)
        if axis is None or axis.label is None:
            return ""
        return axis.labelText
