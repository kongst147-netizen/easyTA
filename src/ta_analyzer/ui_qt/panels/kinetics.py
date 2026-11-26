# -*- coding: utf-8 -*-
"""右上动力学卡片（B2，b2-plan.md §2.3/§2.5）。

objectName 契约：panel_tr / tr_plot / tr_scale_combo / tr_style_combo /
tr_sel_entry / tr_show_check；坐标轴贴边按钮 tr_lock_btn / tr_auto_btn /
tr_x_cur_btn / tr_x_all_btn（v1 _build_axis_buttons 语义）。

横轴刻度：Lin 用自动刻度；Log 时数据先取 log10 再画（与 pyqtgraph 的
PlotDataItem 日志模式等价，但由面板统一控制刻度文本，见 plotting.apply_time_axis）。
"""
import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from ..i18n import t
from ..plotting import (apply_time_axis, linlog_forward, normalize_time_scale,
                        plot_to_data_y, sanitize_linlog_threshold,
                        set_axis_label, signal_label, transform_time_axes)
from ..strings import ui_text
from .linlog_marker import LinLogAxisMarker
from .profile import ProfilePanel, PickPlotWidget  # noqa: F401 - 导出给烟测/复用


class KineticsPanel(ProfilePanel):
    """Kinetics card: badge toolbar + plot + axis-hugging buttons."""

    OBJECT_NAME = "panel_tr"
    PLOT_NAME = "tr_plot"
    TITLE_KEY = "tr_title"
    WHICH = "tr"
    # v3.7.3：右上图例独立成小浮窗，避免多条保留曲线挡住曲线本身。
    FLOATING_LEGEND = True
    HAS_SCALE = True
    HAS_STYLE = True
    SCALE_OPTIONS = (("Lin", "linear"), ("Log", "log"), ("Lin-Log", "linlog"))
    STYLE_OPTIONS = (("Line", "line"), ("L+Pt", "line_marker"),
                     ("Points", "marker"))
    fit_requested = QtCore.Signal()
    linlog_threshold_changed = QtCore.Signal(float)
    linlog_threshold_finished = QtCore.Signal(float)
    linlog_edit_requested = QtCore.Signal()

    def __init__(self, parent=None, lang="EN"):
        super().__init__(parent, lang)
        self.legend_widget.manage_current = True
        self._fit_items = []
        self._source_name = ""
        self._source_wavelength = ""
        self.linlog_marker = LinLogAxisMarker(self.plot, orientation="bottom")
        self.linlog_marker.threshold_changed.connect(
            self.linlog_threshold_changed.emit)
        self.linlog_marker.threshold_finished.connect(
            self.linlog_threshold_finished.emit)
        self.linlog_marker.edit_requested.connect(
            self.linlog_edit_requested.emit)
        self.source_label = QtWidgets.QLabel(self)
        self.source_label.setObjectName("tr_current_source")
        self.source_label.setTextFormat(QtCore.Qt.PlainText)
        self.source_label.setSizePolicy(QtWidgets.QSizePolicy.Ignored,
                                        QtWidgets.QSizePolicy.Fixed)
        self.source_label.installEventFilter(self)
        self.source_label.hide()
        self.layout().insertWidget(1, self.source_label)

    def set_current_source(self, dataset, wavelength=""):
        name = str(getattr(dataset, "name", "") or "")
        self._source_name = name
        self._source_wavelength = wavelength
        self.source_label.setToolTip(self._dataset_tip(dataset))
        self._refresh_source_label()
        self.source_label.setVisible(bool(name))

    def _refresh_source_label(self):
        if not self._source_name:
            self.source_label.clear()
            return
        prefix = t(self._lang, "current") + " · "
        suffix = " · " + self._source_wavelength
        metrics = self.source_label.fontMetrics()
        available = self.source_label.contentsRect().width()
        name_width = max(0, available - metrics.horizontalAdvance(prefix + suffix))
        name = metrics.elidedText(self._source_name, QtCore.Qt.ElideMiddle, name_width)
        self.source_label.setText(prefix + name + suffix)

    def _build_controls(self, layout):
        label_font = self.font()
        # Lin / Log / Lin-Log（objectName 供冒烟断言）
        self.scale_combo = QtWidgets.QComboBox(self.badge)
        self.scale_combo.setObjectName("tr_scale_combo")
        for label, value in self.SCALE_OPTIONS:
            self.scale_combo.addItem(label, value)
        self.scale_combo.setMinimumWidth(72)
        self.scale_combo.setFixedHeight(28)
        self.scale_combo.currentIndexChanged.connect(self._emit_scale)
        layout.addWidget(self.scale_combo)

        # Line / L+Pt / Points
        self.style_combo = QtWidgets.QComboBox(self.badge)
        self.style_combo.setObjectName("tr_style_combo")
        self.style_combo.addItems([label for label, _value in self.STYLE_OPTIONS])
        self.style_combo.setMinimumWidth(82)
        self.style_combo.setFixedHeight(28)
        self.style_combo.currentIndexChanged.connect(self._emit_style)
        layout.addWidget(self.style_combo)

        # t: 输入框（显示当前波长，回车/双击跳转）
        time_label = QtWidgets.QLabel("t:", self.badge)
        time_label.setFont(label_font)
        layout.addWidget(time_label)
        self.sel_entry = QtWidgets.QLineEdit(self.badge)
        self.sel_entry.setObjectName("tr_sel_entry")
        self.sel_entry.setProperty("role", "numeric")
        self.sel_entry.setFixedWidth(62)
        self.sel_entry.setFixedHeight(28)
        mono = QtGui.QFont()
        mono.setFamilies(["Cascadia Mono", "Consolas", "monospace"])
        mono.setStyleHint(QtGui.QFont.Monospace)
        self.sel_entry.setFont(mono)
        self.sel_entry.setAlignment(QtCore.Qt.AlignRight)
        self.sel_entry.returnPressed.connect(self._emit_entry)
        self.sel_entry.installEventFilter(self)
        self._fit_entry_width("")
        layout.addWidget(self.sel_entry)
        unit_label = QtWidgets.QLabel("nm", self.badge)
        unit_label.setFont(label_font)
        layout.addWidget(unit_label)

        # Cur 复选框
        self.show_check = QtWidgets.QCheckBox("Cur", self.badge)
        self.show_check.setObjectName("tr_show_check")
        self.show_check.setChecked(True)
        self.show_check.toggled.connect(self.show_changed.emit)
        layout.addWidget(self.show_check)

        self.fit_button = QtWidgets.QToolButton(self.badge)
        self.fit_button.setObjectName("tr_fit_button")
        self.fit_button.setFixedHeight(28)
        self.fit_button.setEnabled(False)
        self.fit_button.clicked.connect(self.fit_requested.emit)
        layout.addWidget(self.fit_button)

    # ---- 工具条 → 信号 ----
    def _emit_scale(self, index):
        data = self.scale_combo.itemData(int(index))
        self.scale_changed.emit(
            data if data is not None else self.SCALE_OPTIONS[int(index)][1])

    def _emit_style(self, index):
        self.style_changed.emit(self.STYLE_OPTIONS[int(index)][1])

    def _emit_entry(self):
        text = self.sel_entry.text().strip()
        if not text:
            return
        try:
            value = float(text)
        except ValueError:
            return
        if np.isfinite(value):
            self.selection_entered.emit(value)

    def eventFilter(self, obj, event):
        if (obj is getattr(self, "source_label", None)
                and event.type() in (QtCore.QEvent.Resize, QtCore.QEvent.FontChange)):
            self._refresh_source_label()
        if obj is getattr(self, "sel_entry", None) and event.type() == QtCore.QEvent.MouseButtonDblClick:
            self._emit_entry()
            return True
        return super().eventFilter(obj, event)

    def set_selection_text(self, wavelength):
        """工具条输入框显示当前波长（v1 tr_sel_var: %.2f）。

        v3.6.0：按字体实际宽度自适应，四位数的波长（如 1190.13）不再被截断。
        """
        text = "" if wavelength is None else "%.2f" % float(wavelength)
        self.sel_entry.setText(text)
        self._fit_entry_width(text)

    def _fit_entry_width(self, text):
        # QSS 给 QLineEdit 的内边距是 3px 9px（左右各 9）+ 1px 边；右对齐时
        # 少留 1px 就会把首位数字裁掉，所以这里把 padding/border 单独加进去。
        metrics = self.sel_entry.fontMetrics()
        chrome = 18 + 2 + 8          # padding 18 + border 2 + 安全余量 8
        width = metrics.horizontalAdvance(text or "0000.00") + chrome
        self.sel_entry.setFixedWidth(max(62, min(int(width), 150)))

    # ---- ProfilePanel 抽象实现 ----
    @staticmethod
    def _linlog_threshold(state):
        view = getattr(state, "view", None)
        return sanitize_linlog_threshold(
            getattr(view, "linlog_threshold_ps", 1.0), 1.0)

    def _map_x(self, values, state):
        return transform_time_axes(
            values, state.view.tr_scale,
            linlog_threshold_ps=self._linlog_threshold(state))

    def _map_x_inverse(self, values, state):
        # v3.3.5：绘图坐标 → 数据时间（log 轴是 10**value，不是再取 log10）。
        # 旧实现误用 data_to_plot_y（data→plot），对数轴拖动时选点被二次取对数，
        # marker 不跟鼠标。
        return np.asarray(
            plot_to_data_y(values, state.view.tr_scale,
                           linlog_threshold_ps=self._linlog_threshold(state)),
            dtype=float)

    def _current_mask(self, x_plot, values):
        return np.isfinite(x_plot) & np.isfinite(values)

    def _map_range(self, xlim, state):
        lo, hi = sorted(float(v) for v in xlim)
        scale = normalize_time_scale(state.view.tr_scale)
        if scale == "log":
            positive = self._x_raw[np.isfinite(self._x_raw) & (self._x_raw > 0)]
            floor = float(positive.min()) if positive.size else 1e-3
            if lo <= 0:
                lo = floor
            if hi <= lo:
                return (None, None)
            return (float(np.log10(lo)), float(np.log10(hi)))
        if scale == "linlog":
            mapped = linlog_forward([lo, hi], self._linlog_threshold(state))
            u_lo, u_hi = float(mapped[0]), float(mapped[1])
            if np.isfinite(u_lo) and np.isfinite(u_hi) and u_hi > u_lo:
                return (u_lo, u_hi)
            return (None, None)
        return (lo, hi)

    def _apply_axes(self, state):
        plot_item = self.plot_item
        set_axis_label(plot_item, "bottom", t(state.lang, "time"),
                       self._spec)
        ylabel = getattr(self, "ylabel_override", None) or signal_label(
            state.view.unit_scale)
        set_axis_label(plot_item, "left", ylabel, self._spec)
        x_range = plot_item.getViewBox().viewRange()[0]
        t_lin = self._linlog_threshold(state)
        apply_time_axis(plot_item, float(x_range[0]), float(x_range[1]),
                        state.view.tr_scale, self._spec, side="bottom",
                        linlog_threshold_ps=t_lin)
        marker = getattr(self, "linlog_marker", None)
        if marker is not None:
            is_linlog = (
                normalize_time_scale(state.view.tr_scale) == "linlog"
                and self._x_raw.size > 0
            )
            marker.set_active(
                is_linlog, threshold_ps=t_lin, times=self._x_raw,
                spec=self._spec, lang=state.lang)

    def render_fit_overlays(self, overlays, state, colors):
        """Draw saved predictions without adding them to the data legend."""
        for item in self._fit_items:
            self.plot_item.removeItem(item)
        self._fit_items.clear()
        for times, predicted, label in overlays:
            order = np.argsort(times, kind="stable")
            item = pg.PlotDataItem(self._map_x(times[order], state),
                                   predicted[order], connect="finite",
                                   pen=pg.mkPen(colors["marker"], width=2,
                                                style=QtCore.Qt.DashLine))
            item.setToolTip(label)
            self.plot_item.addItem(item, ignoreBounds=True)
            self._fit_items.append(item)

    def set_placeholder(self, text=None):
        super().set_placeholder(text=text)
        marker = getattr(self, "linlog_marker", None)
        if marker is not None:
            marker.set_active(False)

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

    def retranslate(self, lang):
        super().retranslate(lang)
        with QtCore.QSignalBlocker(self.scale_combo):
            for idx, key in enumerate(("scale_lin", "scale_log", "scale_linlog")):
                self.scale_combo.setItemText(idx, ui_text(lang, key))
        self.scale_combo.setToolTip(ui_text(lang, "profile_scale_tip"))
        marker = getattr(self, "linlog_marker", None)
        if marker is not None:
            marker.set_language(lang)
        with QtCore.QSignalBlocker(self.style_combo):
            for idx, key in enumerate(("style_line", "style_l_pt", "style_points")):
                self.style_combo.setItemText(idx, ui_text(lang, key))
        self.style_combo.setToolTip(ui_text(lang, "profile_style_tip"))
        self.sel_entry.setToolTip(ui_text(lang, "profile_sel_tip_tr"))
        self.show_check.setText(ui_text(lang, "profile_show_cur_tr"))
        self.show_check.setToolTip(ui_text(lang, "profile_show_cur_tip"))
        self.fit_button.setText(ui_text(lang, "kinetics_fit_button"))
        self.fit_button.setToolTip(ui_text(lang, "kinetics_fit"))
        if hasattr(self, "source_label"):
            self._refresh_source_label()
        self.plot_item.setLabel("bottom", t(lang, "time"))
        unit_scale = (self._state.view.unit_scale
                      if getattr(self, "_state", None) is not None else 1000.0)
        self.plot_item.setLabel("left", signal_label(unit_scale))
