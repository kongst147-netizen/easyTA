# -*- coding: utf-8 -*-
"""左上热图卡片（B2，b2-plan.md §1 行 2/3、§2.3/§2.5、§3）。

结构：卡头 + PlotWidget(objectName `heat_view`) + 右侧 ColorBarItem；图像用
ImageItem 显示，十字线用两条 InfiniteLine；鼠标点击/拖拽换算到最近
wl_idx / t_idx 并发出 :attr:`picked` 信号。

**网格方案（与 b2-plan §6 取舍一致）**：4 个 fixture 的波长/时间轴都不是均匀
网格，且数据含 NaN，因此不能直接用 ImageItem 表达 `pcolormesh(shading="auto")`
的 cell 边界。这里先用 :mod:`ta_analyzer.ui_qt.plotting` 的纯函数算出
pcolormesh 语义的 cell 边界（非均匀网格 + per-wavelength 二维时间轴），再按当前
绘图区像素尺寸栅格化成 RGBA（NaN→透明），最后交给 ImageItem 显示 —— matplotlib
的 Agg 路径同样是在像素级栅格化 QuadMesh，因此显示语义一致而无需逐 quad 记录
QPicture（后者在 10 万级 cell 时明显更慢）。数值 Z 原样保存在面板里供断言使用。
"""
import time

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets
import pyqtgraph as pg

from .. import icons
from ..i18n import t
from ..normalization import resolve_color_levels
from ..plotting import (WavelengthAxisItem, apply_plot_style,
                        apply_wl_axis_mode, axis_band_at, cell_lut_indices,
                        clip_span, colorize_cells, data_to_plot_y, heat_edges,
                        heat_values, invalidate_scene_rects, linlog_forward,
                        linlog_inverse, linlog_tick_pairs, log_tick_pairs,
                        make_color_map, make_lut, normalize_time_scale,
                        pixel_cell_maps, plot_to_data_y, safe_axis_limits,
                        sanitize_linlog_threshold, set_axis_label,
                        signal_label, transform_heat_y,
                        two_slope_colorbar_ticks, ui_axis_label_font,
                        ui_tick_font, wheel_zoom_axes, wl_axis_label,
                        zoom_interval)
from ..strings import ui_text
from .linlog_marker import LinLogAxisMarker
from .profile import (PANEL_MIN_SIZE, PickPlotWidget, box_selection_item,
                      range_tool_button)

HEAT_LINE_GRAB_PX = 6            # v1 HEAT_LINE_GRAB_PX
DRAG_DEBOUNCE = 0.02             # v1 DRAG_DEBOUNCE


class HeatColorBarItem(pg.ColorBarItem):
    """色标：不带 pyqtgraph 自带右键菜单，支持两段零点居中色标轴。

    双击编辑上下限由 HeatPanel._on_axis_double_click 命中场景矩形后发
    color_range_requested（v3.3.4：ColorBarItem 是 PlotItem/GraphicsWidget，
    双击事件不会派发到 mouseClickEvent，旧入口收不到事件）。
    """

    color_range_requested = QtCore.Signal()

    def __init__(self, *args, **kwargs):
        self._vcenter = None
        super().__init__(*args, **kwargs)

    def set_two_slope_center(self, vcenter):
        self._vcenter = None if vcenter is None else float(vcenter)
        self._sync_axis_scale()

    def _sync_axis_scale(self):
        lo, hi = float(self.values[0]), float(self.values[1])
        vc = self._vcenter
        if (vc is not None and np.isfinite(lo) and np.isfinite(hi)
                and np.isfinite(vc) and lo < vc < hi):
            ticks = two_slope_colorbar_ticks(lo, hi, vc)
            self.axis.setRange(0.0, 1.0)
            self.axis.setTicks(ticks)
        else:
            self.axis.setTicks(None)
            self.axis.setRange(lo, hi)

    def setLevels(self, values=None, low=None, high=None, update_items=True):
        super().setLevels(values=values, low=low, high=high,
                          update_items=update_items)
        self._sync_axis_scale()

    def _update_items(self, update_cmap=False):
        super()._update_items(update_cmap=update_cmap)
        self._sync_axis_scale()


class HeatPanel(QtWidgets.QFrame):
    """Heatmap card: PlotWidget + ImageItem + ColorBarItem + draggable crosshair."""

    OBJECT_NAME = "panel_heat"
    VIEW_NAME = "heat_view"
    IMAGE_NAME = "heat_image"
    COLORBAR_NAME = "heat_colorbar"
    TITLE_KEY = "heat_title"

    picked = QtCore.Signal(int, int)                 # wl_idx, t_idx
    zoom_changed = QtCore.Signal(object)
    before_pick = QtCore.Signal(int)                 # press_seq before pick
    double_click_reset = QtCore.Signal(int)          # press_seq on interior double-click reset
    interaction_finished = QtCore.Signal()           # 点选/拖拽结束（app 补全量重绘）
    scale_changed = QtCore.Signal(str)               # "linear" / "log" / "linlog"
    linlog_threshold_changed = QtCore.Signal(float)
    linlog_threshold_finished = QtCore.Signal(float)
    linlog_edit_requested = QtCore.Signal()
    color_range_requested = QtCore.Signal()
    context_menu_requested = QtCore.Signal(object)   # global QPoint（B6 gap-ui）
    colorbar_context_menu_requested = QtCore.Signal(object)  # global QPoint on colorbar
    axis_range_requested = QtCore.Signal(str)        # "x" / "y"（B6 gap-ui）
    hover_hint_changed = QtCore.Signal(str)

    def __init__(self, parent=None, lang="EN", *, show_overlays=True):
        super().__init__(parent)
        self._lang = lang
        self._show_overlays = show_overlays
        self._spec = None
        self._state = None
        self._dataset = None
        self._z = None
        self._x = np.array([], dtype=float)
        self._times = np.array([], dtype=float)
        self._x_edges = None
        self._y_edges_plot = None
        self._data_limits = None
        self._base_limits = None
        self._base_data_limits = None
        self._zoom_limits = None
        self._image_rect = None
        self._levels = (-1.0, 1.0)
        self._color_center_zero = True
        self._lut = make_lut("RdBu_r")
        self._cmap_name = None
        self._color_map = None
        self._use_individual = False
        self._log = False
        self._time_scale = "linear"
        self._linlog_threshold_ps = 1.0
        self._pixel_size_cache = None
        self._span_cache = None          # v3.3.2：上次栅格化用的可见范围
        self._raster_refresh_pending = False
        self._raster_timer = QtCore.QTimer(self)
        self._raster_timer.setSingleShot(True)
        self._raster_timer.setInterval(16)
        self._raster_timer.timeout.connect(self._refresh_raster_after_range)
        self._col_map = None
        self._row_map = None
        self._wl_idx = None
        self._t_idx = None
        self._crosshair = (None, None, False)
        self._avg_band = None
        self._last_drag = 0.0
        self._dragging = False
        self._drag_zone = None
        self._navigation_mode = None
        self._navigation_start = None
        self._mid_pan_start = None
        self._box_rect = None
        self._last_hover_hint = ""

        self.setObjectName(self.OBJECT_NAME)
        self.setMinimumSize(*PANEL_MIN_SIZE)
        layout = QtWidgets.QVBoxLayout(self)
        # v3.3.1：保留 v3.3.0 的卡内网格（U2）；U1/U3 已按用户要求回退——
        # 读数 chip 回到绘图区右上角浮层（v3.2.2 行为），不再有卡内顶栏。
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        # v3.2.2：卡片不再有标题行；十字线读数 chip 改为浮在绘图区右上角
        # （见下方 _place_readout），把整个卡头高度让给热图。

        # 热图 X 轴与 v1 一致：位置/范围是 nm，eV 模式只换刻度文本
        self.plot = PickPlotWidget(
            axis_items={"bottom": WavelengthAxisItem("bottom")})
        self.plot.setObjectName(self.VIEW_NAME)
        self.plot.setMinimumHeight(180)
        self.plot_item = self.plot.getPlotItem()
        self.plot_item.setMenuEnabled(False)
        self.plot_item.hideButtons()
        self.view_box = self.plot_item.getViewBox()
        self.view_box.setMouseEnabled(False, False)
        self.view_box.setMenuEnabled(False)
        layout.addWidget(self.plot, 1)
        # 色标插入/布局变化会改变 view_box 的宽度，读数 chip 需要跟着重新定位
        # （只监听 heat 面板 resize 不足以覆盖内部布局变化）。
        self.view_box.sigResized.connect(
            lambda *_args: self._place_readout(defer=True))
        # v3.3.2：视图范围变化（编辑时间范围/缩放）后按新的可见范围重建栅格。
        # render() 自身也会重建；这里兜底覆盖任何直接 setRange 的路径。
        self.view_box.sigRangeChanged.connect(self._schedule_raster_refresh)

        # 十字线读数 chip：绘图区右上角浮层（不占布局高度，不拦截鼠标）
        self.readout_label = QtWidgets.QLabel("", self.plot.viewport())
        self.readout_label.setObjectName("panel_heat_readout")
        self.readout_label.setAlignment(QtCore.Qt.AlignRight
                                        | QtCore.Qt.AlignVCenter)
        self.readout_label.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents,
                                         True)
        self.readout_label.hide()
        self._readout_place_pending = False
        self._build_navigation_tools()

        self.image_item = pg.ImageItem(axisOrder="row-major")
        self.image_item.setObjectName(self.IMAGE_NAME)
        self.image_item.setZValue(0)
        self.plot_item.addItem(self.image_item)

        self.colorbar = HeatColorBarItem(
            values=(0.0, 1.0), width=12,
            colorMap=make_color_map(self._lut),
            interactive=False, colorMapMenu=False)
        self.colorbar.setObjectName(self.COLORBAR_NAME)
        self.colorbar.setImageItem([], insert_in=self.plot_item)
        self.colorbar.color_range_requested.connect(
            lambda: self.color_range_requested.emit())
        # B6 gap-ui：双击坐标轴编辑范围 + 右键菜单（Origin/PNG/Copy）
        self.plot.double_clicked.connect(self._on_axis_double_click)
        self.plot.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.plot.customContextMenuRequested.connect(self._emit_context_menu)

        # 十字线（infinite、不可拖动；点击/拖拽由面板换算到最近采样点）
        self.vline_wl = pg.InfiniteLine(
            angle=90, movable=False,
            pen=pg.mkPen("#E11D48", width=1, style=QtCore.Qt.DashLine))
        self.vline_wl.setObjectName("heat_crosshair_wl")
        self.vline_wl.setZValue(20)
        self.hline_t = pg.InfiniteLine(
            angle=0, movable=False,
            pen=pg.mkPen("#E11D48", width=1, style=QtCore.Qt.DashLine))
        self.hline_t.setObjectName("heat_crosshair_t")
        self.hline_t.setZValue(20)
        # 十字线本身不拦截鼠标：press 必须落到 PlotWidget 上，由面板按像素
        # 距离判断是否抓住轴线（v1 同）。
        for line in (self.vline_wl, self.hline_t):
            try:
                line.setAcceptedMouseButtons(QtCore.Qt.NoButton)
            except Exception:       # noqa: BLE001 - 旧版 pyqtgraph 无此方法
                pass
        self.plot_item.addItem(self.vline_wl, ignoreBounds=True)
        self.plot_item.addItem(self.hline_t, ignoreBounds=True)
        self.vline_wl.setVisible(False)
        self.hline_t.setVisible(False)

        self._avg_line_lo = pg.InfiniteLine(
            angle=90, movable=False, pen=self._avg_band_pen())
        self._avg_line_hi = pg.InfiniteLine(
            angle=90, movable=False, pen=self._avg_band_pen())
        for line in (self._avg_line_lo, self._avg_line_hi):
            line.setZValue(19)
            try:
                line.setAcceptedMouseButtons(QtCore.Qt.NoButton)
            except Exception:       # noqa: BLE001
                pass
            self.plot_item.addItem(line, ignoreBounds=True)
            line.setVisible(False)

        self._placeholder = pg.TextItem(anchor=(0.5, 0.5), color="#64748B")
        self._placeholder.setZValue(30)
        self.plot_item.addItem(self._placeholder, ignoreBounds=True)

        self.plot.pressed.connect(self._on_pressed)
        self.plot.dragged.connect(self._on_dragged)
        self.plot.released.connect(self._on_released)
        self.plot.press_cancelled.connect(self._on_press_cancelled)
        self.plot.pan_pressed.connect(self._on_mid_pan_pressed)
        self.plot.pan_dragged.connect(self._on_mid_pan_dragged)
        self.plot.pan_released.connect(self._on_mid_pan_released)
        self.plot.hovered.connect(self._on_hovered)
        self.plot.pointer_left.connect(self._on_pointer_left)
        self.plot.wheel_zoomed.connect(self._on_wheel_zoom)
        self.linlog_marker = LinLogAxisMarker(self.plot, orientation="left")
        self.linlog_marker.threshold_changed.connect(
            self.linlog_threshold_changed.emit)
        self.linlog_marker.threshold_finished.connect(
            self.linlog_threshold_finished.emit)
        self.linlog_marker.edit_requested.connect(
            self.linlog_edit_requested.emit)
        self.set_placeholder()
        self.retranslate(lang)

    def _build_navigation_tools(self):
        self._navigation_bar = QtWidgets.QFrame(self.plot.viewport())
        self._navigation_bar.setObjectName("range_group")
        self._navigation_bar.setFrameShape(QtWidgets.QFrame.NoFrame)
        layout = QtWidgets.QHBoxLayout(self._navigation_bar)
        layout.setContentsMargins(6, 3, 6, 3)
        layout.setSpacing(4)
        self._navigation_buttons = {}
        for mode, cursor in (("box", QtCore.Qt.CrossCursor),
                             ("drag", QtCore.Qt.OpenHandCursor)):
            button = range_tool_button(
                self._navigation_bar, "heat_%s_btn" % mode, cursor)
            button.clicked.connect(
                lambda checked, mode=mode: self._set_navigation_mode(
                    mode if checked else None))
            layout.addWidget(button)
            self._navigation_buttons[mode] = button
        self._refresh_navigation_icons()

        self.scale_combo = QtWidgets.QComboBox(self._navigation_bar)
        self.scale_combo.setObjectName("heat_scale_combo")
        self.scale_combo.addItem("Lin", "linear")
        self.scale_combo.addItem("Log", "log")
        self.scale_combo.addItem("Lin-Log", "linlog")
        self.scale_combo.setMinimumWidth(72)
        self.scale_combo.setFixedHeight(28)
        self.scale_combo.activated.connect(
            lambda index: self.scale_changed.emit(self.scale_combo.itemData(index)))
        layout.addWidget(self.scale_combo)

    def _refresh_navigation_icons(self):
        spec = self._spec or {}
        normal = spec.get("muted") or spec.get("text") or "#64748B"
        accent = spec.get("accent") or spec.get("tr") or "#2563EB"
        for mode, button in self._navigation_buttons.items():
            button.setIcon(icons.axis_range_icon(mode, normal, accent))

    # ------------------------------------------------------------------ #
    # 文案 / 主题
    # ------------------------------------------------------------------ #
    def retranslate(self, lang):
        self._lang = lang
        for mode, button in self._navigation_buttons.items():
            tooltip = ui_text(lang, "heat_%s_tooltip" % mode)
            button.setToolTip(tooltip)
            button.setAccessibleName(tooltip)
        with QtCore.QSignalBlocker(self.scale_combo):
            for idx, key in enumerate(("scale_lin", "scale_log", "scale_linlog")):
                self.scale_combo.setItemText(idx, ui_text(lang, key))
        scale_label = ui_text(lang, "heat_scale_tooltip")
        self.scale_combo.setToolTip(scale_label)
        self.scale_combo.setAccessibleName(scale_label)
        marker = getattr(self, "linlog_marker", None)
        if marker is not None:
            marker.set_language(lang)
        if self._z is None:
            self._placeholder.setText(t(lang, "open_prompt"))
        else:
            self._apply_labels()

    def apply_plot_colors(self, spec):
        """主题切换：刷背景/轴线/色标/十字线颜色（D2；图像颜色只由 LUT 决定）。"""
        self._spec = spec
        self._apply_plot_style(spec)
        self._refresh_navigation_icons()
        marker = pg.mkPen(spec["marker"], width=1, style=QtCore.Qt.DashLine)
        self.vline_wl.setPen(marker)
        self.hline_t.setPen(marker)
        avg_pen = self._avg_band_pen()
        self._avg_line_lo.setPen(avg_pen)
        self._avg_line_hi.setPen(avg_pen)
        self._placeholder.setColor(spec["muted"])
        marker_ctl = getattr(self, "linlog_marker", None)
        if marker_ctl is not None:
            marker_ctl.set_spec(spec)
        if self._z is not None:
            self._apply_labels()

    def _apply_plot_style(self, spec):
        apply_plot_style(self.plot, spec, boxed=True)
        axis_pen = pg.mkPen(spec["axis"])
        text_pen = pg.mkPen(spec["text"])
        # v3.3.0（§1.5）：色标刻度 9pt 等宽数字、标题 9.5pt（plotting helper）。
        tick_font = ui_tick_font()
        for side in ("left", "right", "top", "bottom"):
            axis = self.colorbar.getAxis(side)
            if axis is None:
                continue
            axis.setPen(axis_pen)
            axis.setTextPen(text_pen)
            try:
                axis.setStyle(tickFont=tick_font)
            except Exception:       # noqa: BLE001 - 轴样式 API 差异时不影响渲染
                pass
        self._apply_colorbar_label(spec)

    def _apply_colorbar_label(self, spec):
        """色标轴标题：单位文案 + 9.5pt 轴标题字体（v3.3.0 §1.5）。"""
        unit_scale = self._state.view.unit_scale if self._state else 1000.0
        axis = self.colorbar.getAxis("left")
        if axis is None:
            return
        axis.setLabel(getattr(self._dataset, "ratio_label", "") or signal_label(unit_scale),
                      color=spec["text"])
        try:
            axis.label.setFont(ui_axis_label_font())
        except Exception:           # noqa: BLE001 - LabelItem 实现差异
            pass

    def _effective_vcenter(self):
        """Return 0.0 when zero-centering is active and levels cross 0, else None."""
        if not self._color_center_zero:
            return None
        lo, hi = float(self._levels[0]), float(self._levels[1])
        if np.isfinite(lo) and np.isfinite(hi) and lo < 0.0 < hi:
            return 0.0
        return None

    def _sync_colorbar_colormap(self):
        # Always render the full unwarped 256-entry LUT on the bar; when
        # two-slope zero-centering is active, HeatColorBarItem positions the
        # axis ticks via the exact same two-slope transform as cell_lut_indices.
        self._color_map = make_color_map(self._lut)
        self.colorbar.setColorMap(self._color_map)
        self.colorbar.set_two_slope_center(self._effective_vcenter())

    # ------------------------------------------------------------------ #
    # 全量渲染
    # ------------------------------------------------------------------ #
    def render(self, dataset, state, colors):
        """全量重绘（LUT/色标/轴范围/刻度/十字线），同 b2-plan §2.3。"""
        self._state = state
        self._spec = colors
        self._lang = state.lang
        old_vcenter = self._effective_vcenter()
        self._color_center_zero = bool(
            getattr(state.ranges, "color_center_zero", True))
        if dataset is None:
            self.set_placeholder()
            return
        z, x_axis, y_axis, use_individual = heat_values(
            dataset, 1. if getattr(dataset, "ratio_label", "") else state.view.unit_scale,
            state.view.heatmap_mode)
        time_scale = normalize_time_scale(
            state.view.heatmap_time_scale, default="log")
        t_lin = sanitize_linlog_threshold(
            getattr(state.view, "linlog_threshold_ps", 1.0), 1.0)
        log = (time_scale == "log")
        if (dataset is not self._dataset or use_individual != self._use_individual
                or time_scale != self._time_scale):
            self._zoom_limits = None
            self._base_data_limits = None
            self._cancel_mid_pan()
            self._cancel_navigation()
        elif (time_scale == "linlog" and t_lin != self._linlog_threshold_ps
              and self._zoom_limits is not None):
            zx, (zy_lo, zy_hi) = self._zoom_limits
            t_pair = linlog_inverse([zy_lo, zy_hi], self._linlog_threshold_ps)
            u_pair = linlog_forward(t_pair, t_lin)
            if (np.all(np.isfinite(u_pair))
                    and float(u_pair[1]) > float(u_pair[0])):
                self._zoom_limits = (zx, (float(u_pair[0]), float(u_pair[1])))
            else:
                self._zoom_limits = None
        self._dataset = dataset
        self._z = np.asarray(z, dtype=float)
        self._x = np.asarray(x_axis, dtype=float)
        self._times = np.asarray(dataset.times, dtype=float)
        self._use_individual = bool(use_individual)
        self._log = log
        self._time_scale = time_scale
        self._linlog_threshold_ps = t_lin
        self.set_time_scale(time_scale)
        cmap_changed = (self._cmap_name != state.view.cmap_name)
        if cmap_changed:
            self._lut = make_lut(state.view.cmap_name)
            self._cmap_name = state.view.cmap_name

        old_levels = self._levels
        self._levels = self._resolve_levels(self._z, state)
        new_vcenter = self._effective_vcenter()
        self.colorbar.setLevels(self._levels)
        if cmap_changed or self._color_map is None:
            self._sync_colorbar_colormap()
        elif self._levels != old_levels or new_vcenter != old_vcenter:
            self.colorbar.set_two_slope_center(new_vcenter)

        self._x_edges, y_edges_data = heat_edges(self._x, y_axis, use_individual)
        self._y_edges_plot = transform_heat_y(
            y_edges_data, time_scale, linlog_threshold_ps=t_lin)
        finite_y = self._y_edges_plot[np.isfinite(self._y_edges_plot)]
        y_limits = ((float(finite_y.min()), float(finite_y.max()))
                    if finite_y.size else (-1.0, 1.0))
        self._data_limits = ((float(np.nanmin(self._x_edges)),
                              float(np.nanmax(self._x_edges))), y_limits)

        self._apply_plot_style(colors)
        self._apply_ranges(state)
        self._raster_timer.stop()
        self._raster_refresh_pending = False
        self._pixel_size_cache = None
        self._rebuild_pixels(force_maps=True)
        self._apply_axes(state)
        self._apply_labels()
        self.linlog_marker.set_active(
            time_scale == "linlog", threshold_ps=t_lin, times=self._times,
            spec=colors, lang=self._lang)
        self._update_readout()
        self.update_crosshair(state.data.wl_idx, state.data.t_idx)
        if self._avg_band is not None:
            self.set_avg_band(*self._avg_band)
        self._placeholder.setVisible(False)
        self.image_item.setVisible(True)
        self.colorbar.setVisible(True)
        self._navigation_bar.setVisible(self._show_overlays)
        self._place_readout()

    def _resolve_levels(self, z, state):
        """色标范围：vmin/vmax 优先；否则 = 有限值 min/max（与 export_figs 共享口径）。"""
        levels, _vc = resolve_color_levels(
            z, state.ranges.vmin, state.ranges.vmax,
            center_zero=self._color_center_zero)
        return levels

    def _visible_spans(self):
        """当前视图可见范围 ∩ 数据边界（绘图坐标；log 模式为 log10 值）。

        v3.3.2：栅格化只覆盖这个范围（而不是整段数据），保证缩放后每个屏幕
        像素仍对应可见范围内最细的采样；返回 (x_lo, x_hi, y_lo, y_hi)。
        """
        if self._data_limits is None:
            return None
        try:
            x_range, y_range = self.view_box.viewRange()
        except Exception:       # noqa: BLE001 - 场景未就绪时退回数据范围
            return None
        x_limits, y_limits = self._data_limits
        x_lo, x_hi = clip_span(x_range, *x_limits)
        y_lo, y_hi = clip_span(y_range, *y_limits)
        return (x_lo, x_hi, y_lo, y_hi)

    def _update_image_rect(self, spans):
        """按可见范围设置 ImageItem 的数据矩形（v3.3.2）。"""
        x_lo, x_hi, y_lo, y_hi = spans
        self._image_rect = (float(x_lo), float(y_lo),
                            float(x_hi - x_lo), float(y_hi - y_lo))
        return self._image_rect

    def _schedule_raster_refresh(self, *_args):
        """视图范围变化后用 16 ms 单次定时器合并栅格重建（约 60 FPS）。"""
        if self._z is None:
            return
        self._raster_refresh_pending = True
        if not self._raster_timer.isActive():
            self._raster_timer.start()

    def _refresh_raster_after_range(self):
        self._raster_refresh_pending = False
        if self._z is None:
            return
        spans = self._visible_spans()
        if spans is None or spans == self._span_cache:
            return
        self._rebuild_pixels()

    def set_time_scale(self, time_scale):
        """Sync the heatmap scale combobox without emitting scale_changed."""
        normalized = normalize_time_scale(time_scale, default="log")
        combo = getattr(self, "scale_combo", None)
        if combo is None:
            return
        with QtCore.QSignalBlocker(combo):
            idx = combo.findData(normalized)
            combo.setCurrentIndex(max(0, idx))

    def _map_time_range(self, candidate, fallback):
        times = self._times
        t_lo, t_hi = safe_axis_limits(candidate, fallback)
        if self._time_scale == "log":
            positive = times[np.isfinite(times) & (times > 0)]
            floor = float(positive.min()) if positive.size else 1e-3
            if not np.isfinite(t_lo) or t_lo <= 0:
                t_lo = floor
            if not np.isfinite(t_hi) or t_hi <= t_lo:
                t_hi = max(float(np.nanmax(times)), t_lo * 10.0)
            y_lo, y_hi = float(np.log10(t_lo)), float(np.log10(t_hi))
        elif self._time_scale == "linlog":
            mapped = linlog_forward([t_lo, t_hi], self._linlog_threshold_ps)
            y_lo, y_hi = float(mapped[0]), float(mapped[1])
        else:
            y_lo, y_hi = float(t_lo), float(t_hi)
        return (float(t_lo), float(t_hi)), (y_lo, y_hi)

    def _apply_ranges(self, state):
        """v1 redraw_heatmap 的轴范围逻辑：X 跟随 BL、Y 跟随 TR（common 模式）。"""
        wavelengths = self._x
        times = self._times
        xlim = safe_axis_limits(
            state.ranges.bl_xlim,
            (float(np.nanmin(wavelengths)), float(np.nanmax(wavelengths))))
        fallback_t = (float(np.nanmin(times)), float(np.nanmax(times)))
        if self._use_individual:
            if state.ranges.tr_xlim is not None:
                mapped_t, (y_lo, y_hi) = self._map_time_range(
                    state.ranges.tr_xlim, fallback_t)
                base_data_limits = (
                    "individual", xlim, mapped_t, self._time_scale)
            else:
                y_lo, y_hi = self._data_limits[1]
                base_data_limits = ("individual", xlim, None, self._time_scale)
        else:
            mapped_t, (y_lo, y_hi) = self._map_time_range(
                state.ranges.tr_xlim, fallback_t)
            base_data_limits = ("common", xlim, mapped_t, self._time_scale)
        if not np.isfinite(y_lo) or not np.isfinite(y_hi) or y_hi <= y_lo:
            y_lo, y_hi = -1.0, 1.0
        limits = (xlim, (y_lo, y_hi))
        if base_data_limits != self._base_data_limits:
            self._base_data_limits = base_data_limits
            self._base_limits = limits
            self._zoom_limits = None
            self._cancel_navigation()
        else:
            self._base_limits = limits
        self._set_view_limits(self._zoom_limits or limits)

    def _set_view_limits(self, limits):
        x_range, y_range = limits
        self.view_box.setRange(xRange=x_range, yRange=y_range, padding=0)
        if self._time_scale == "log":
            ticks = log_tick_pairs(*y_range)
        elif self._time_scale == "linlog":
            ticks = linlog_tick_pairs(*y_range, threshold_ps=self._linlog_threshold_ps)
        else:
            ticks = None
        self.plot_item.getAxis("left").setTicks(ticks)
        marker = getattr(self, "linlog_marker", None)
        if marker is not None:
            marker.sync_position()

    def can_reset_zoom(self):
        return self._zoom_limits is not None

    def reset_zoom(self):
        if self.can_reset_zoom():
            self._zoom_limits = None
            self._cancel_navigation()
            self._set_view_limits(self._base_limits)
            self.zoom_changed.emit(None)

    def physical_limits(self):
        return tuple(self.view_box.viewRange()[0]), self.visible_time_limits()

    def restore_physical_limits(self, limits):
        """Re-map a physical selection after changing the dataset or time axis."""
        x, t = limits
        _, y = self._map_time_range(t, self._times[[0, -1]])
        if any(hi <= a or lo >= b for (lo, hi), (a, b)
               in zip((x, y), self._data_limits)):
            return False
        self.set_linked_zoom((x, y))
        return True

    def set_linked_zoom(self, limits):
        self._zoom_limits = limits
        self._set_view_limits(limits or self._base_limits)

    def _apply_axes(self, state):
        plot_item = self.plot_item
        set_axis_label(plot_item, "bottom", wl_axis_label(state.view.wl_mode),
                       self._spec)
        set_axis_label(plot_item, "left", t(self._lang, "time"), self._spec)
        apply_wl_axis_mode(plot_item, state.view.wl_mode, self._spec,
                           side="bottom")

    def _apply_labels(self):
        if self._state is None or self._spec is None:
            return
        self._apply_colorbar_label(self._spec)

    # ------------------------------------------------------------------ #
    # 像素栅格化 / 增量刷新
    # ------------------------------------------------------------------ #
    def _pixel_size(self):
        size = self.view_box.size()
        width = int(size.width())
        height = int(size.height())
        if width <= 8 or height <= 8:
            return (800, 500)
        return (max(128, min(1600, width)), max(128, min(1200, height)))

    def _rebuild_pixels(self, force_maps=False):
        """把 cell 数据栅格化成显示像素（改尺寸/改色标/改色图/改范围后调用）。

        v3.3.2：栅格化范围 = 当前可见范围 ∩ 数据边界（不是整段数据）；可见范围
        或控件像素尺寸变化时重建 col/row map，否则只重上色（改色标/色图）。
        """
        if self._z is None:
            return
        spans = self._visible_spans()
        if spans is None:
            return
        size = self._pixel_size()
        if force_maps or size != self._pixel_size_cache \
                or spans != self._span_cache \
                or self._col_map is None or self._row_map is None:
            self._col_map, self._row_map = pixel_cell_maps(
                self._x_edges, self._y_edges_plot, size[0], size[1],
                x_span=spans[0:2], y_span=spans[2:4])
            self._pixel_size_cache = size
            self._span_cache = spans
            self._update_image_rect(spans)
        cell_indices = cell_lut_indices(
            self._z, self._levels, vcenter=self._effective_vcenter())
        rgba = colorize_cells(cell_indices, self._row_map, self._col_map,
                              self._lut)
        self.image_item.setImage(rgba, autoLevels=False)
        x0, y0, width, height = self._image_rect
        self.image_item.setRect(x0, y0, width, height)

    def _place_readout(self, defer=True):
        """把十字线读数与工具栏并排放在绘图区右上角。

        resize/render 期间 view_box 的场景矩形可能还没随布局更新，因此默认延后
        一帧再定位（与图例 overlay 的延后策略一致）；deferred 调用本身不再排期。
        """
        bar = getattr(self, "_navigation_bar", None)
        if bar is None or not bar.isVisible():
            return
        if defer and not self._readout_place_pending:
            self._readout_place_pending = True
            QtCore.QTimer.singleShot(0, self._place_readout_deferred)
            return
        try:
            rect = self.view_box.sceneBoundingRect()
            left = self.plot.mapFromScene(rect.topLeft()).x()
            top_right = self.plot.mapFromScene(rect.topRight())
        except Exception:       # noqa: BLE001 - 场景未就绪时跳过定位
            return
        bar.adjustSize()
        x = max(0, top_right.x() - bar.width() - 10)
        y = max(0, top_right.y() + 8)
        bar.move(x, y)
        bar.raise_()
        label = self.readout_label
        if label.isVisible():
            label.setWordWrap(False)
            label.adjustSize()
            available = max(1, top_right.x() - left)
            if label.width() > available:
                label.setWordWrap(True)
                label.resize(available, label.heightForWidth(available))
            label_x = x - label.width() - 6
            label_y = y + (bar.height() - label.height()) // 2
            if label_x < left:
                label_x = max(left, top_right.x() - label.width() - 10)
                label_y = y + bar.height() + 3
            label.move(label_x, label_y)
            label.raise_()

    def _place_readout_deferred(self):
        self._readout_place_pending = False
        self._place_readout(defer=False)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._z is not None:
            if self._pixel_size() != self._pixel_size_cache:
                self._rebuild_pixels(force_maps=True)
        self._place_readout()

    def showEvent(self, event):
        super().showEvent(event)
        self._place_readout()

    # ------------------------------------------------------------------ #
    # 色标范围 / 色图（app 调用）
    # ------------------------------------------------------------------ #
    def set_color_levels(self, vmin, vmax, center_zero=None):
        """设置色标上下限并重上色（None 表示该项自动）。"""
        if center_zero is not None:
            self._color_center_zero = bool(center_zero)
        self._levels = self._resolve_levels_from(vmin, vmax)
        self.colorbar.setLevels(self._levels)
        if self._color_map is None:
            self._sync_colorbar_colormap()
        else:
            self.colorbar.set_two_slope_center(self._effective_vcenter())
        self._rebuild_pixels()

    def set_color_center_zero(self, enabled):
        """设置是否将中间色固定在 0，并刷新色标与图像。"""
        enabled = bool(enabled)
        changed = (enabled != self._color_center_zero)
        self._color_center_zero = enabled
        if not changed and self._color_map is not None:
            return
        self.colorbar.setLevels(self._levels)
        if self._color_map is None:
            self._sync_colorbar_colormap()
        else:
            self.colorbar.set_two_slope_center(self._effective_vcenter())
        self._rebuild_pixels()

    def _resolve_levels_from(self, vmin, vmax):
        if self._z is None:
            return (-1.0, 1.0)
        levels, _vc = resolve_color_levels(
            self._z, vmin, vmax, center_zero=self._color_center_zero)
        return levels

    def set_cmap(self, cmap_name):
        """切换色图：重建 LUT + 色标 + 图像。"""
        self._lut = make_lut(cmap_name)
        self._cmap_name = cmap_name
        self._sync_colorbar_colormap()
        self._rebuild_pixels()

    # ------------------------------------------------------------------ #
    # 十字线 / 标记线
    # ------------------------------------------------------------------ #
    def _crosshair_time(self, wl_idx, t_idx):
        if wl_idx is None or t_idx is None:
            return None
        wavelengths = self._x
        times = self._times
        if not (0 <= int(wl_idx) < wavelengths.size and 0 <= int(t_idx) < times.size):
            return None
        if self._use_individual:
            individual = getattr(self._dataset, "chirp_individual_times", None)
            if individual is not None:
                matrix = np.asarray(individual, dtype=float)
                if matrix.ndim == 2 and matrix.shape[0] == wavelengths.size \
                        and matrix.shape[1] == times.size:
                    return float(matrix[int(wl_idx), int(t_idx)])
        return float(times[int(t_idx)])

    def _update_readout(self):
        """卡头 chip：有选择时显示 λ/t；无数据/无选择时隐藏（不占空白 pill）。"""
        label = getattr(self, "readout_label", None)
        if label is None:
            return

        def _clear():
            label.setText("")
            label.setVisible(False)

        if self._z is None or not self._show_overlays:
            _clear()
            return
        wl_idx, t_idx = self._wl_idx, self._t_idx
        if (wl_idx is None or t_idx is None
                or not (0 <= int(wl_idx) < self._x.size)):
            _clear()
            return
        time_value = self._crosshair_time(int(wl_idx), int(t_idx))
        if time_value is None or not np.isfinite(float(time_value)):
            _clear()
            return
        label.setText("λ %.2f nm · t %.3f ps"
                       % (float(self._x[int(wl_idx)]), float(time_value)))
        label.setVisible(True)
        self._place_readout()

    def _avg_band_pen(self):
        spec = self._spec or {}
        accent = spec.get("accent") or spec.get("tr") or "#2563EB"
        color = pg.mkColor(accent)
        color.setAlphaF(0.75)
        return pg.mkPen(color, width=1.2, style=QtCore.Qt.DashLine)

    def _avg_line_rects(self):
        rects = []
        for line in (self._avg_line_lo, self._avg_line_hi):
            try:
                if line.isVisible():
                    rects.append(QtCore.QRectF(line.sceneBoundingRect()))
            except Exception:       # noqa: BLE001
                continue
        return rects

    def set_avg_band(self, axis, lo, hi):
        """Show subtle dashed guide lines for an active averaging band ('wl' or 't')."""
        if axis not in ("wl", "t"):
            raise ValueError("axis must be 'wl' or 't', got %r" % (axis,))
        lo_val, hi_val = float(lo), float(hi)
        if not (np.isfinite(lo_val) and np.isfinite(hi_val)):
            self.clear_avg_band()
            return
        if lo_val > hi_val:
            lo_val, hi_val = hi_val, lo_val
        old_rects = self._avg_line_rects()
        self._avg_band = (axis, lo_val, hi_val)
        pen = self._avg_band_pen()
        angle = 90 if axis == "wl" else 0
        for line in (self._avg_line_lo, self._avg_line_hi):
            if getattr(line, "angle", None) != angle:
                line.setAngle(angle)
            line.setPen(pen)
        if axis == "wl":
            self._avg_line_lo.setPos(lo_val)
            self._avg_line_hi.setPos(hi_val)
            self._avg_line_lo.setVisible(True)
            self._avg_line_hi.setVisible(True)
        else:
            mapped = data_to_plot_y(
                [lo_val, hi_val], self._time_scale,
                linlog_threshold_ps=self._linlog_threshold_ps)
            y_lo, y_hi = float(mapped[0]), float(mapped[1])
            if np.isfinite(y_lo):
                self._avg_line_lo.setPos(y_lo)
                self._avg_line_lo.setVisible(True)
            else:
                self._avg_line_lo.setVisible(False)
            if np.isfinite(y_hi):
                self._avg_line_hi.setPos(y_hi)
                self._avg_line_hi.setVisible(True)
            else:
                self._avg_line_hi.setVisible(False)
        invalidate_scene_rects(self.plot, old_rects + self._avg_line_rects(),
                               margin=4)

    def clear_avg_band(self):
        """Hide averaging band guide lines on the heatmap."""
        old_rects = self._avg_line_rects()
        self._avg_band = None
        self._avg_line_lo.setVisible(False)
        self._avg_line_hi.setVisible(False)
        invalidate_scene_rects(self.plot, old_rects, margin=4)

    def avg_band_positions(self):
        """Return (axis, lo_plot_pos, hi_plot_pos) when active, else None."""
        if self._avg_band is None:
            return None
        return (
            self._avg_band[0],
            float(self._avg_line_lo.value()) if self._avg_line_lo.isVisible() else None,
            float(self._avg_line_hi.value()) if self._avg_line_hi.isVisible() else None,
        )

    def _marker_scene_rects(self):
        """当前可见 marker 线的场景矩形（移动前抓取，供旧位置重绘用）。"""
        rects = []
        for line in (self.vline_wl, self.hline_t):
            try:
                if line.isVisible():
                    rects.append(QtCore.QRectF(line.sceneBoundingRect()))
            except Exception:       # noqa: BLE001 - 场景未就绪时跳过
                continue
        return rects

    def update_crosshair(self, wl_idx, t_idx):
        """把两条 marker 移到选中的采样点；show_crosshair=False 时隐藏。"""
        show = bool(getattr(self._state.view, "show_crosshair", False)) \
            if self._state is not None else False
        self._wl_idx = wl_idx
        self._t_idx = t_idx
        x_value = None
        time_value = self._crosshair_time(wl_idx, t_idx)
        # v3.3.3：移动/隐藏前抓取旧位置，显式重绘（见 plotting.invalidate_scene_rects）
        old_rects = self._marker_scene_rects()
        if wl_idx is not None and 0 <= int(wl_idx) < self._x.size:
            x_value = float(self._x[int(wl_idx)])
        if x_value is None or time_value is None:
            self.vline_wl.setVisible(False)
            self.hline_t.setVisible(False)
            self._crosshair = (None, None, False)
            self._update_readout()
            invalidate_scene_rects(self.plot, old_rects)
            return
        y_value = float(data_to_plot_y(
            [time_value], self._time_scale,
            linlog_threshold_ps=self._linlog_threshold_ps)[0])
        self.vline_wl.setPos(x_value)
        self.hline_t.setPos(y_value)
        self.vline_wl.setVisible(show)
        self.hline_t.setVisible(show and bool(np.isfinite(y_value)))
        self._crosshair = (x_value, time_value, show)
        self._update_readout()
        invalidate_scene_rects(self.plot, old_rects)

    # ------------------------------------------------------------------ #
    # 鼠标交互：点选/拖拽 → picked(wl_idx, t_idx)
    # ------------------------------------------------------------------ #
    def _scene_inside(self, scene_pos):
        return self.view_box.sceneBoundingRect().contains(scene_pos)

    def _hover_zone(self, scene_pos):
        """v1 _heat_hover_zone：返回 "x"/"y"/"both"/None（按屏幕像素距离）。"""
        if self._state is None or not self._state.view.show_crosshair:
            return None
        if not self._scene_inside(scene_pos):
            return None
        if not self.vline_wl.isVisible():
            return None
        view = self.view_box
        vline_scene = view.mapViewToScene(
            QtCore.QPointF(float(self.vline_wl.value()), 0.0))
        near_x = abs(scene_pos.x() - vline_scene.x()) <= HEAT_LINE_GRAB_PX
        near_y = False
        if self.hline_t.isVisible():
            hline_scene = view.mapViewToScene(
                QtCore.QPointF(0.0, float(self.hline_t.value())))
            near_y = abs(scene_pos.y() - hline_scene.y()) <= HEAT_LINE_GRAB_PX
        if near_x and near_y:
            return "both"
        if near_x:
            return "x"
        if near_y:
            return "y"
        return None

    def pick_scene(self, scene_pos, zone=None):
        """把场景坐标换算成最近的 (wl_idx, t_idx) 并发出 picked。

        zone 为锁定方向（"x"/"y"/"both"）；不传时按当前位置 hover zone 推断。
        空白处/十字线不可见时返回 None（不移动任何选择）。
        """
        if self._z is None or self._state is None:
            return None
        if not self._scene_inside(scene_pos):
            return None
        if zone is None:
            zone = self._drag_zone or self._hover_zone(scene_pos)
        if zone is None:
            return None
        view_pos = self.view_box.mapSceneToView(scene_pos)
        x_data = float(view_pos.x())
        y_plot = float(view_pos.y())
        if not (np.isfinite(x_data) and np.isfinite(y_plot)):
            return None
        # 视图坐标是绘图坐标（log 轴存的是 log10；linlog 存的是 u），先反变换回数据时间
        time_data = float(plot_to_data_y(
            [y_plot], self._time_scale,
            linlog_threshold_ps=self._linlog_threshold_ps)[0])
        if not np.isfinite(time_data):
            return None
        wl_idx = self._wl_idx
        t_idx = self._t_idx
        if zone != "y" and self._x.size:
            wl_idx = int(np.argmin(np.abs(self._x - x_data)))
        if zone != "x" and self._times.size:
            t_axis = self._times
            if self._use_individual and wl_idx is not None:
                ind_times = getattr(self._dataset, "chirp_individual_times", None)
                if ind_times is not None:
                    matrix = np.asarray(ind_times, dtype=float)
                    if (matrix.ndim == 2
                            and 0 <= int(wl_idx) < matrix.shape[0]
                            and matrix.shape[1] == self._times.size):
                        t_axis = matrix[int(wl_idx)]
            finite = np.isfinite(t_axis)
            if not np.any(finite):
                t_axis = self._times
                finite = np.isfinite(t_axis)
            if np.any(finite):
                finite_idx = np.flatnonzero(finite)
                best = int(np.argmin(np.abs(t_axis[finite] - time_data)))
                t_idx = int(finite_idx[best])
            else:
                t_idx = int(np.argmin(np.abs(self._times - time_data)))
        if wl_idx is None or t_idx is None:
            return None
        self.picked.emit(int(wl_idx), int(t_idx))
        return (int(wl_idx), int(t_idx))

    def drag_zone(self):
        """当前锁定的拖动方向（只读；未拖动时为 None）。"""
        return self._drag_zone

    def _on_pressed(self, scene_pos):
        """按下时锁定方向；空白/隐藏状态完全不响应（v1 _on_heat_press）。"""
        marker = getattr(self, "linlog_marker", None)
        if marker is not None:
            if marker.is_dragging():
                return
            if marker.hit_test(scene_pos):
                marker.begin_drag(scene_pos, panel_captured=True)
                return
        self._drag_zone = None
        self._dragging = False
        if self._navigation_mode is not None:
            self._start_navigation(scene_pos)
            self._update_cursor(scene_pos)
            return
        self._update_cursor(scene_pos)
        zone = self._hover_zone(scene_pos)
        if zone is None:
            return
        self._drag_zone = zone
        self._dragging = True
        self._last_drag = 0.0
        self.before_pick.emit(int(self.plot._press_seq))
        self.pick_scene(scene_pos, zone)

    def _on_dragged(self, scene_pos):
        marker = getattr(self, "linlog_marker", None)
        if marker is not None and marker.is_dragging():
            if marker.is_panel_captured():
                marker.move_drag(scene_pos)
            return
        if self._navigation_mode is not None:
            self._navigate(scene_pos)
            return
        if self._drag_zone is None:
            return
        now = time.monotonic()
        if now - self._last_drag < DRAG_DEBOUNCE:
            return
        self._last_drag = now
        self._dragging = True
        # 关键：整个拖动过程只用按下时锁定的方向，不按当前位置重算 zone；
        # 否则横拖竖线时新位置靠近横线，zone 会翻成 "y" 导致只改时间。
        self.pick_scene(scene_pos, self._drag_zone)

    def _on_released(self, scene_pos):
        marker = getattr(self, "linlog_marker", None)
        press_seq = getattr(self.plot, "_press_seq", None)
        if marker is not None and (marker.is_dragging() or marker.just_finished(press_seq)):
            if marker.is_dragging() and marker.is_panel_captured():
                marker.end_drag(scene_pos)
            return
        if self._navigation_mode is not None:
            self._navigate(scene_pos, finished=True)
            return
        zone = self._drag_zone
        if zone is None:
            self._dragging = False
            return
        # 松手位置也生效（20ms 节流可能丢最后一帧），随后 app 全量重绘
        self.pick_scene(scene_pos, zone)
        self._dragging = False
        self._drag_zone = None
        self.interaction_finished.emit()

    def is_dragging(self):
        return bool(self._dragging)

    def crosshair_scene_positions(self):
        """供冒烟/测试：十字线竖线/横线/交点/空白处的场景坐标。"""
        x_value, y_value = self.crosshair_positions()
        if x_value is None or y_value is None:
            return None
        x_range = self.view_box.viewRange()[0]
        y_range = self.view_box.viewRange()[1]
        x_mid = (float(x_range[0]) + float(x_range[1])) / 2.0
        y_mid = (float(y_range[0]) + float(y_range[1])) / 2.0
        x_span = float(x_range[1]) - float(x_range[0])
        y_span = float(y_range[1]) - float(y_range[0])
        return {
            "vertical": self.view_box.mapViewToScene(
                QtCore.QPointF(float(x_value), y_mid)),
            "horizontal": self.view_box.mapViewToScene(
                QtCore.QPointF(x_mid, float(y_value))),
            "center": self.view_box.mapViewToScene(
                QtCore.QPointF(float(x_value), float(y_value))),
            "blank": self.view_box.mapViewToScene(
                QtCore.QPointF(float(x_range[0]) + 0.17 * x_span,
                               float(y_range[0]) + 0.17 * y_span)),
        }

    def _emit_hover_hint(self, hint):
        hint = str(hint or "")
        if hint != self._last_hover_hint:
            self._last_hover_hint = hint
            self.hover_hint_changed.emit(hint)

    def clear_hover_hint_cache(self):
        """Reset cached hover hint so the next hover re-emits cleanly."""
        self._last_hover_hint = ""

    def _hover_hint_for_pos(self, scene_pos):
        if self._z is None or scene_pos is None:
            return ""
        marker = getattr(self, "linlog_marker", None)
        if marker is not None and (marker.is_dragging() or marker.hit_test(scene_pos)):
            return "hint_linlog_marker"
        if self._colorbar_hit(scene_pos):
            return "hint_heat_colorbar"
        if axis_band_at(self.plot_item, self.view_box, scene_pos) in ("x", "y"):
            return "hint_axis_band"
        if (self._navigation_mode not in ("box", "drag")
                and self._mid_pan_start is None):
            if self._hover_zone(scene_pos):
                return "hint_heat_crosshair"
            if self._scene_inside(scene_pos):
                return "hint_heat_plot"
        return ""

    def _on_hovered(self, scene_pos):
        self._update_cursor(scene_pos)
        self._emit_hover_hint(self._hover_hint_for_pos(scene_pos))

    def _on_pointer_left(self):
        self.plot.setCursor(QtCore.Qt.ArrowCursor)
        self._emit_hover_hint("")

    def _update_cursor(self, scene_pos):
        if self._mid_pan_start is not None:
            self.plot.setCursor(QtCore.Qt.ClosedHandCursor)
            return
        marker = getattr(self, "linlog_marker", None)
        if marker is not None and (marker.is_dragging() or marker.hit_test(scene_pos)):
            self.plot.setCursor(marker.hover_cursor())
            return
        if not self._scene_inside(scene_pos):
            cursor = QtCore.Qt.ArrowCursor
        elif self._navigation_mode == "drag":
            cursor = (QtCore.Qt.ClosedHandCursor if self._navigation_start is not None
                      else QtCore.Qt.OpenHandCursor)
        elif self._navigation_mode == "box":
            cursor = QtCore.Qt.CrossCursor
        else:
            cursor = {
                "x": QtCore.Qt.SizeHorCursor,
                "y": QtCore.Qt.SizeVerCursor,
                "both": QtCore.Qt.SizeAllCursor,
            }.get(self._hover_zone(scene_pos), QtCore.Qt.CrossCursor)
        self.plot.setCursor(cursor)

    # ------------------------------------------------------------------ #
    # Box / Drag：热图视窗的框选缩放和平移
    # ------------------------------------------------------------------ #
    def _set_navigation_mode(self, mode):
        self._cancel_navigation()
        self._navigation_mode = mode
        if mode in ("box", "drag"):
            self._emit_hover_hint("")
        for key, button in self._navigation_buttons.items():
            button.setChecked(key == mode)

    def _start_navigation(self, scene_pos):
        self._cancel_navigation()
        if not self._scene_inside(scene_pos):
            return
        self._navigation_start = scene_pos
        if self._navigation_mode == "box":
            accent = self._spec.get("accent") or self._spec.get("tr") or "#2563EB"
            self._box_rect = box_selection_item(QtCore.QRectF(), accent)
            self._box_rect.setAcceptedMouseButtons(QtCore.Qt.NoButton)
            self.plot_item.addItem(self._box_rect, ignoreBounds=True)

    def _navigate(self, scene_pos, finished=False):
        if self._navigation_start is None:
            if finished and self._navigation_mode == "box":
                self._set_navigation_mode(None)
                self._update_cursor(scene_pos)
            return
        if self._box_rect is None:
            self._pan_to(scene_pos)
        else:
            view = self.view_box
            selection = QtCore.QRectF(self._navigation_start, scene_pos).normalized()
            selection = selection.intersected(view.sceneBoundingRect())
            first = view.mapSceneToView(selection.topLeft())
            last = view.mapSceneToView(selection.bottomRight())
            rect = QtCore.QRectF(first, last).normalized()
            if not finished:
                self._box_rect.setRect(rect)
            else:
                px_tl = self.plot.mapFromScene(selection.topLeft())
                px_br = self.plot.mapFromScene(selection.bottomRight())
                if (abs(px_br.x() - px_tl.x()) > 4
                        and abs(px_br.y() - px_tl.y()) > 4):
                    self._zoom_to(((rect.left(), rect.right()),
                                   (rect.top(), rect.bottom())))
        if finished:
            was_box = self._navigation_mode == "box"
            self._cancel_navigation()
            if was_box:
                self._set_navigation_mode(None)
            self._update_cursor(scene_pos)

    def _navigation_limits(self):
        return self._data_limits

    def _pan_from(self, start_pos, scene_pos):
        if start_pos is None or self._data_limits is None:
            return start_pos
        view = self.view_box
        delta = view.mapSceneToView(start_pos) - view.mapSceneToView(scene_pos)
        current = tuple(tuple(axis) for axis in view.viewRange())
        limits = []
        for (lo, hi), (data_lo, data_hi), shift in zip(
                current, self._navigation_limits(), (delta.x(), delta.y())):
            # Clamp translation, rather than clipping the ends and changing zoom.
            min_shift = min(0.0, data_lo - lo)
            max_shift = max(0.0, data_hi - hi)
            shift = min(max(shift, min_shift), max_shift)
            limits.append((lo + shift, hi + shift))
        limits = tuple(limits)
        if limits != current:
            self._zoom_to(limits)
        return scene_pos

    def _pan_to(self, scene_pos):
        self._navigation_start = self._pan_from(
            self._navigation_start, scene_pos)

    def _cancel_mid_pan(self, *, placeholder=False):
        was_active = self._mid_pan_start is not None or bool(
            getattr(self.plot, "_mid_pressed", False)
        )
        self._mid_pan_start = None
        if getattr(self.plot, "_mid_pressed", False):
            self.plot._mid_pressed = False
        if was_active:
            if placeholder or self._z is None:
                self.plot.setCursor(QtCore.Qt.ArrowCursor)
            elif self._navigation_mode == "drag":
                self.plot.setCursor(QtCore.Qt.OpenHandCursor)
            else:
                self.plot.setCursor(QtCore.Qt.CrossCursor)

    def _on_press_cancelled(self):
        marker = getattr(self, "linlog_marker", None)
        if marker is not None and marker.is_dragging() and marker.is_panel_captured():
            marker.cancel_drag()
        if self._navigation_start is not None:
            self._cancel_navigation()
        was_drag = self._drag_zone is not None or self._dragging
        if was_drag:
            self._dragging = False
            self._drag_zone = None
        self.plot.setCursor(
            QtCore.Qt.OpenHandCursor if self._navigation_mode == "drag"
            else QtCore.Qt.ArrowCursor)
        if was_drag:
            self.interaction_finished.emit()

    def _on_mid_pan_pressed(self, scene_pos):
        if (self._z is not None and self._data_limits is not None
                and scene_pos is not None and self._scene_inside(scene_pos)):
            self._mid_pan_start = scene_pos
            self.plot.setCursor(QtCore.Qt.ClosedHandCursor)

    def _on_mid_pan_dragged(self, scene_pos):
        if (self._mid_pan_start is not None and self._z is not None
                and self._data_limits is not None and scene_pos is not None):
            self._mid_pan_start = self._pan_from(self._mid_pan_start, scene_pos)
            if self._navigation_start is not None and self._box_rect is None:
                self._navigation_start = scene_pos

    def _on_mid_pan_released(self, scene_pos=None):
        if self._mid_pan_start is not None:
            self._mid_pan_start = None
            if (scene_pos is not None and self._navigation_start is not None
                    and self._box_rect is None):
                self._navigation_start = scene_pos
            if scene_pos is not None:
                self._update_cursor(scene_pos)
            else:
                self.plot.setCursor(
                    QtCore.Qt.OpenHandCursor if self._navigation_mode == "drag"
                    else QtCore.Qt.ArrowCursor)

    def _zoom_to(self, limits):
        self.set_linked_zoom(limits)
        self.zoom_changed.emit(limits)

    def _cancel_navigation(self):
        self._navigation_start = None
        if self._box_rect is not None:
            self.plot_item.removeItem(self._box_rect)
            self._box_rect = None

    # ------------------------------------------------------------------ #
    # B6 gap-ui：坐标轴双击 / 右键菜单 / 滚轮缩放
    # ------------------------------------------------------------------ #
    def _colorbar_hit(self, scene_pos):
        try:
            colorbar = self.colorbar
            return bool(colorbar is not None and colorbar.isVisible()
                        and colorbar.sceneBoundingRect().contains(scene_pos))
        except Exception:       # noqa: BLE001 - 色标尚未建立时不外溢
            return False

    def _on_axis_double_click(self, scene_pos):
        """双击分段标记 -> 编辑分界点；色标 -> 编辑上下限；轴 -> 编辑范围；空白 -> 重置缩放。"""
        marker = getattr(self, "linlog_marker", None)
        if marker is not None and marker.hit_test(scene_pos):
            marker.request_edit()
            return
        if self._colorbar_hit(scene_pos):
            self.color_range_requested.emit()
            return
        name = axis_band_at(self.plot_item, self.view_box, scene_pos)
        if name is not None:
            self.axis_range_requested.emit(name)
            return
        if self._z is not None and self._scene_inside(scene_pos):
            self.reset_zoom()
            self.double_click_reset.emit(int(self.plot._press_seq))

    def _emit_context_menu(self, pos):
        global_pos = self.plot.mapToGlobal(pos)
        if self._colorbar_hit(self.plot.mapToScene(pos)):
            self.colorbar_context_menu_requested.emit(global_pos)
            return
        self.context_menu_requested.emit(global_pos)

    def _min_zoom_spans(self):
        """Minimum zoom span: 1/20 of smallest positive sampling step (fallback 1e-6)."""
        min_x = 1e-6
        if self._x_edges is not None:
            x_arr = np.asarray(self._x_edges, dtype=float)
            x_fin = np.sort(x_arr[np.isfinite(x_arr)])
            if x_fin.size >= 2:
                diffs = np.diff(x_fin)
                pos = diffs[diffs > 0]
                if pos.size:
                    min_x = float(pos.min()) / 20.0
        min_y = 1e-6
        if self._y_edges_plot is not None:
            y_arr = np.asarray(self._y_edges_plot, dtype=float)
            if y_arr.ndim == 1:
                y_fin = np.sort(y_arr[np.isfinite(y_arr)])
                if y_fin.size >= 2:
                    diffs = np.diff(y_fin)
                    pos = diffs[diffs > 0]
                    if pos.size:
                        min_y = float(pos.min()) / 20.0
            elif y_arr.ndim == 2 and y_arr.shape[0] >= 2:
                diffs = np.diff(y_arr, axis=0)
                pos = diffs[np.isfinite(diffs) & (diffs > 0)]
                if pos.size:
                    min_y = float(pos.min()) / 20.0
        return (max(min_x, 1e-12), max(min_y, 1e-12))

    def _on_wheel_zoom(self, scene_pos, steps, modifiers):
        if self._z is None or self._data_limits is None:
            return
        marker = getattr(self, "linlog_marker", None)
        if marker is not None and marker.is_dragging():
            return
        if self._colorbar_hit(scene_pos):
            return
        band = axis_band_at(self.plot_item, self.view_box, scene_pos)
        inside = self._scene_inside(scene_pos)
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
        x_bounds, y_bounds = self._navigation_limits()
        min_span_x, min_span_y = self._min_zoom_spans()
        new_x = (
            zoom_interval(x_cur[0], x_cur[1], anchor_x, steps,
                          bounds=x_bounds, min_span=min_span_x)
            if zoom_x else (float(x_cur[0]), float(x_cur[1]))
        )
        new_y = (
            zoom_interval(y_cur[0], y_cur[1], anchor_y, steps,
                          bounds=y_bounds, min_span=min_span_y)
            if zoom_y else (float(y_cur[0]), float(y_cur[1]))
        )
        self._zoom_to((new_x, new_y))

    # ------------------------------------------------------------------ #
    # 空状态
    # ------------------------------------------------------------------ #
    def set_placeholder(self, text=None):
        """无数据时的占位提示（v1 _draw_placeholders 语义）。"""
        self._emit_hover_hint("")
        self._raster_timer.stop()
        self._raster_refresh_pending = False
        self._cancel_mid_pan(placeholder=True)
        self._set_navigation_mode(None)
        self._navigation_bar.hide()
        self._dataset = None
        self._z = None
        self._data_limits = None
        self._base_limits = None
        self._base_data_limits = None
        self._zoom_limits = None
        marker = getattr(self, "linlog_marker", None)
        if marker is not None:
            marker.set_active(False)
        self._col_map = None
        self._row_map = None
        self._pixel_size_cache = None
        self.image_item.setVisible(False)
        self.colorbar.setVisible(False)
        self.vline_wl.setVisible(False)
        self.hline_t.setVisible(False)
        self.clear_avg_band()
        self._crosshair = (None, None, False)
        self._update_readout()
        if text is None:
            text = t(self._lang, "open_prompt")
        self._placeholder.setText(text)
        self._placeholder.setVisible(True)
        self._placeholder.setPos(0.5, 0.5)
        for side in ("bottom", "left"):
            axis = self.plot_item.getAxis(side)
            if axis is not None:
                axis.setTicks([[]])
        self.plot_item.setXRange(0.0, 1.0, padding=0)
        self.plot_item.setYRange(0.0, 1.0, padding=0)

    # ------------------------------------------------------------------ #
    # 供冒烟断言读取的只读视图
    # ------------------------------------------------------------------ #
    def image_values(self):
        """v1 口径的热图 Z：dataset.data.T * unit_scale（NaN 原样保留）。"""
        return self._z

    def levels(self):
        return tuple(float(v) for v in self._levels)

    def lut_array(self):
        return self._lut

    def crosshair_positions(self):
        """两条 marker 的绘图坐标 (x=nm, y=log10(ps) | ps)；不可见时对应 None。"""
        x_value = float(self.vline_wl.value()) if self.vline_wl.isVisible() else None
        y_value = float(self.hline_t.value()) if self.hline_t.isVisible() else None
        return (x_value, y_value)

    def crosshair_data(self):
        return self._crosshair

    def crosshair_visible(self):
        return (self.vline_wl.isVisible(), self.hline_t.isVisible())

    def visible_time_limits(self):
        """当前 Y 轴可见范围换算回数据时间（ps）。"""
        lo, hi = self.view_box.viewRange()[1]
        vals = plot_to_data_y(
            [lo, hi], self._time_scale,
            linlog_threshold_ps=self._linlog_threshold_ps)
        return (float(vals[0]), float(vals[1]))

    def linlog_marker_visible(self):
        return bool(self.linlog_marker.is_marker_visible())

    def linlog_marker_scene_pos(self):
        return self.linlog_marker.marker_scene_pos()

    def linlog_drag_capsule_text(self):
        return self.linlog_marker.drag_capsule_text()

    def begin_linlog_drag(self, scene_pos=None):
        return self.linlog_marker.begin_drag(scene_pos)

    def move_linlog_drag(self, scene_pos):
        return self.linlog_marker.move_drag(scene_pos)

    def end_linlog_drag(self, scene_pos=None):
        return self.linlog_marker.end_drag(scene_pos)

    def image_rect(self):
        return self._image_rect

    def uses_individual_grid(self):
        return self._use_individual

    def pixel_size(self):
        return self._pixel_size_cache

    def colorbar_levels(self):
        return tuple(float(v) for v in self.colorbar.levels())
