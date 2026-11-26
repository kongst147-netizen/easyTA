# -*- coding: utf-8 -*-
"""左下光谱卡片（B2，b2-plan.md §2.3/§2.5）。

objectName 契约：panel_bl / bl_plot / bl_sync_scale_button / bl_sel_entry /
bl_show_check；坐标轴贴边按钮 bl_lock_btn / bl_auto_btn / bl_x_cur_btn /
bl_x_all_btn。

波长单位口径**与 v1 完全一致**（ui/app.py:3632-3647 `_wl_axis_label` /
`_apply_wl_ticks`）：横轴数据始终是 dataset.wavelengths（nm），xlim、点选、
十字线/状态栏读数都用 nm；eV 模式只把 X 轴**主刻度文本**格式化为
`1239.84193 / nm`（%.3f），轴标签换成 "Energy (eV)"。切回 nm 时恢复
pyqtgraph 默认刻度文本（等价 v1 ScalarFormatter）。
"""
import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from ..i18n import t
from ..plotting import (WavelengthAxisItem, apply_wl_axis_mode,
                        set_axis_label, signal_label, wl_axis_label)
from ..strings import ui_text
from .profile import ProfilePanel, PickPlotWidget  # noqa: F401


class SpectrumPanel(ProfilePanel):
    """Spectrum card: Sync Scale + time entry + Cur + axis-hugging buttons."""

    OBJECT_NAME = "panel_bl"
    PLOT_NAME = "bl_plot"
    TITLE_KEY = "bl_title"
    WHICH = "bl"
    HAS_SYNC_SCALE = True
    FLOATING_LEGEND = True

    def _new_plot(self):
        """BL 横轴：nm 数据 + eV 刻度文本（v1 _apply_wl_ticks 语义）。"""
        return PickPlotWidget(
            axis_items={"bottom": WavelengthAxisItem("bottom")})

    def _build_controls(self, layout):
        label_font = self.font()
        # Sync Scale：一次性动作（把当前光谱 Y 范围同步成热图色标范围）
        self.sync_scale_button = QtWidgets.QPushButton("Sync Scale", self.badge)
        self.sync_scale_button.setObjectName("bl_sync_scale_button")
        self.sync_scale_button.setFixedHeight(28)
        self.sync_scale_button.setCursor(QtCore.Qt.PointingHandCursor)
        self.sync_scale_button.clicked.connect(
            lambda _checked=False: self.sync_scale.emit())
        layout.addWidget(self.sync_scale_button)

        # ps 输入框（显示当前十字线时间，回车/双击跳转）
        self.sel_entry = QtWidgets.QLineEdit(self.badge)
        self.sel_entry.setObjectName("bl_sel_entry")
        self.sel_entry.setProperty("role", "numeric")
        self.sel_entry.setFixedWidth(70)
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
        unit_label = QtWidgets.QLabel("ps", self.badge)
        unit_label.setFont(label_font)
        layout.addWidget(unit_label)

        self.show_check = QtWidgets.QCheckBox("Cur", self.badge)
        self.show_check.setObjectName("bl_show_check")
        self.show_check.setChecked(True)
        self.show_check.toggled.connect(self.show_changed.emit)
        layout.addWidget(self.show_check)

    def set_sync_scale_enabled(self, enabled):
        self.sync_scale_button.setEnabled(enabled)
        self.sync_scale_button.setToolTip(
            ui_text(self._lang, "spectrum_sync_tip") if enabled
            else ui_text(self._lang, "spectrum_sync_incompat"))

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
        if obj is getattr(self, "sel_entry", None) and event.type() == QtCore.QEvent.MouseButtonDblClick:
            self._emit_entry()
            return True
        return super().eventFilter(obj, event)

    def set_selection_text(self, crosshair_time):
        """工具条输入框显示当前十字线时间（v1 bl_sel_var: %.3f）。

        v3.6.0：按字体实际宽度自适应，长数值（如 -12345.678）不再被截断。
        """
        text = ("" if crosshair_time is None
                else "%.3f" % float(crosshair_time))
        self.sel_entry.setText(text)
        self._fit_entry_width(text)

    def _fit_entry_width(self, text):
        metrics = self.sel_entry.fontMetrics()
        chrome = 18 + 2 + 8          # padding 18 + border 2 + 安全余量 8
        width = metrics.horizontalAdvance(text or "0000.000") + chrome
        self.sel_entry.setFixedWidth(max(70, min(int(width), 170)))

    # ---- ProfilePanel 抽象实现 ----
    def _map_x(self, values, state):
        # v1：eV 模式不改数据，横轴始终是 nm
        return np.asarray(values, dtype=float).copy()

    def _map_x_inverse(self, values, state):
        return np.asarray(values, dtype=float).copy()

    def _current_mask(self, x_plot, values):
        return np.isfinite(x_plot)

    def _map_range(self, xlim, state):
        lo, hi = sorted(float(v) for v in xlim)
        self.view_box.invertX(False)
        return (lo, hi)

    def _apply_axes(self, state):
        plot_item = self.plot_item
        set_axis_label(plot_item, "bottom", wl_axis_label(state.view.wl_mode),
                       self._spec)
        ylabel = getattr(self, "ylabel_override", None) or signal_label(
            state.view.unit_scale)
        set_axis_label(plot_item, "left", ylabel, self._spec)
        apply_wl_axis_mode(plot_item, state.view.wl_mode, self._spec,
                           side="bottom")

    def retranslate(self, lang):
        super().retranslate(lang)
        self.sync_scale_button.setText(ui_text(lang, "spectrum_sync_btn"))
        self.sync_scale_button.setToolTip(
            ui_text(lang, "spectrum_sync_tip")
            if self.sync_scale_button.isEnabled()
            else ui_text(lang, "spectrum_sync_incompat"))
        self.sel_entry.setToolTip(ui_text(lang, "profile_sel_tip_bl"))
        self.show_check.setText(ui_text(lang, "profile_show_cur_bl"))
        self.show_check.setToolTip(ui_text(lang, "profile_show_cur_tip"))
        wl_mode = (self._state.view.wl_mode
                   if getattr(self, "_state", None) is not None else "nm")
        unit_scale = (self._state.view.unit_scale
                      if getattr(self, "_state", None) is not None else 1000.0)
        self.plot_item.setLabel("bottom", wl_axis_label(wl_mode))
        self.plot_item.setLabel("left", signal_label(unit_scale))
