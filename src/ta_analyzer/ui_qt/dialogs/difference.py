# -*- coding: utf-8 -*-
"""Compare two datasets with linked heat maps and profile slices."""
import time
from dataclasses import replace

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtWidgets

from ...core.data import Dataset
from ...core import analysis_tables as tables
from .copy_data import CopyDataButton
from .analysis_plot import PlotActions, task_bar
from .pair_overview import PairOverview
from ...core.ops.difference import prepare_pair, result_from_pair
from ...core.pipeline import dataset_from_op_result
from .. import icons
from .difference_tools import GainEdit, PairHeat, PairTools
from ...core.ops.polarization import ROLES
from ..panels.kinetics import KineticsPanel
from ..panels.profile import PickPlotWidget, box_selection_item, range_tool_button
from ..plotting import (DEFAULT_CROSSHAIR_T, DEFAULT_CROSSHAIR_WL,
                        WavelengthAxisItem, apply_plot_style, apply_time_axis,
                        apply_wl_axis_mode, axis_band_at, full_range,
                        plot_to_data_y, set_axis_label, signal_label,
                        transform_time_axes, wheel_zoom_axes, wl_axis_label,
                        zoom_interval)
from ..scaled_difference import robust_limits
from ..state import AppState, RangeState
from ..strings import ui_text
from . import DialogBase, show_error, strings

TITLE = "Scaled Difference"


class DifferenceSelectDialog(DialogBase):
    """Choose exactly two opened datasets (A and B) for the subtraction."""

    OBJECT_NAME = "dialog_difference_select"

    def __init__(self, parent, app, datasets, default_a=0, default_b=None):
        table = strings(app)
        lang = getattr(app, "lang", "EN")
        super().__init__(
            parent, ui_text(lang, "diff_select_title"),
            ui_text(lang, "diff_select_sub"),
            resizable=False, minsize=(620, 300))
        self.setObjectName(self.OBJECT_NAME)
        self._lang = lang
        self._datasets = list(datasets)
        self._table = table
        self.setMinimumWidth(680)
        count = len(self._datasets)
        idx_a = int(default_a) if default_a is not None else 0
        if not (0 <= idx_a < count):
            idx_a = 0
        idx_b = None if default_b is None else int(default_b)
        if count > 1:
            if idx_b is None or not (0 <= idx_b < count) or idx_b == idx_a:
                idx_b = next((i for i in range(count) if i != idx_a), 0)
        else:
            idx_b = 0
        self.combo_a = self._combo_row(ui_text(lang, "diff_data_a"),
                                       "difference_select_combo_a", idx_a)
        self.combo_b = self._combo_row(ui_text(lang, "diff_data_b"),
                                       "difference_select_combo_b", idx_b)
        self.add_footer_buttons([
            (table["cancel"], self.reject, False),
            (ui_text(lang, "diff_continue"), self._accept, True),
        ])

    def _combo_row(self, label, object_name, default_index):
        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        text = QtWidgets.QLabel(label, self)
        text.setObjectName("difference_select_label")
        row.addWidget(text)
        combo = QtWidgets.QComboBox(self)
        combo.setObjectName(object_name)
        for dataset in self._datasets:
            combo.addItem(self._dataset_label(dataset))
        if self._datasets:
            combo.setCurrentIndex(
                min(int(default_index), len(self._datasets) - 1))
        combo.setMinimumWidth(420)
        row.addWidget(combo, 1)
        self.body_layout.addLayout(row)
        return combo

    @staticmethod
    def _dataset_label(dataset):
        name = str(getattr(dataset, "name", "?"))
        times = getattr(dataset, "times", [])
        wavelengths = getattr(dataset, "wavelengths", [])
        suffix = "   (derived)" if getattr(dataset, "is_derived", False) else ""
        return "%s   %d×%d%s" % (name, len(times), len(wavelengths), suffix)

    def _accept(self):
        if self.selected_datasets() is None:
            show_error(self, ui_text(self._lang, "diff_title"),
                       ui_text(self._lang, "diff_need_two"))
            return None
        self.accept()
        return True

    def selected_datasets(self):
        index_a = self.combo_a.currentIndex()
        index_b = self.combo_b.currentIndex()
        if index_a < 0 or index_b < 0 or index_a == index_b:
            return None
        return self._datasets[index_a], self._datasets[index_b]


class ScaledDifferenceDialog(DialogBase):
    """Compare three maps on A's grid with one wavelength/time selection."""

    OBJECT_NAME = "dialog_difference"

    def __init__(self, parent, app, pair, dataset_a, dataset_b):
        table = strings(app)
        lang = getattr(app, "lang", "EN")
        subtitle = ui_text(lang, "diff_sub")
        super().__init__(parent, ui_text(lang, "diff_title"), subtitle,
                         resizable=True, minsize=(980, 680))
        self.setObjectName(self.OBJECT_NAME)
        self.resize(1280, 840)
        self.app = app
        self._lang = lang
        self._inputs = (dataset_a, dataset_b)
        self._pair = pair
        self._times = pair["times"]
        self._wavelengths = pair["wavelengths"]
        self._result = None
        self._applied_scales = None
        self._kinetics_scale = getattr(app.view, "tr_scale", "linear")
        self._t_lin = getattr(app.view, "linlog_threshold_ps", 1.)
        self._kinetics_xlim = None
        self._kinetics_ylim = None
        self._kinetics_box_armed = False
        self._kinetics_box_cancelled = False
        self._kinetics_box_start = None
        self._kinetics_box_start_scene = None
        self._kinetics_box_rect = None
        self._pre_press_selection = None
        self._kinetics_curve_colors = tuple(app._plot_spec()["palette"][:3])
        self._state = AppState(lang=app.lang, view=replace(
            app.view, heatmap_mode="common", heatmap_time_scale="linear",
            show_crosshair=True))
        self._colors = app._plot_spec()

        wavelength, delay = app._current_selection_values()
        if wavelength is None:
            lo, hi = self._wavelengths[0], self._wavelengths[-1]
            wavelength = (DEFAULT_CROSSHAIR_WL if lo <= DEFAULT_CROSSHAIR_WL <= hi
                          else (lo + hi) / 2.0)
        if delay is None:
            delay = DEFAULT_CROSSHAIR_T
        self._state.data.wl_idx = int(np.argmin(np.abs(self._wavelengths - wavelength)))
        self._state.data.t_idx = int(np.argmin(np.abs(self._times - delay)))

        self.title_label.hide()
        self.subtitle_label.hide()
        self.nav = QtWidgets.QHBoxLayout()
        self.body_layout.addLayout(self.nav)
        self.tasks = task_bar([self.t("动力学分析", "Kinetics"), self.t("二维分析", "Maps"),
                               self.t("波长依赖", "Wavelength dependence")], self._colors)
        self.nav.addWidget(self.tasks)
        self.nav.addStretch()
        self.pages = QtWidgets.QStackedWidget()
        self.body_layout.addWidget(self.pages, 1)
        self.maps_page = QtWidgets.QWidget()
        maps_layout = QtWidgets.QVBoxLayout(self.maps_page)
        maps_layout.setContentsMargins(0, 0, 0, 0)
        grid = QtWidgets.QGridLayout()
        grid.setSpacing(10)
        grid.setColumnStretch(0, 2)
        grid.setColumnStretch(1, 2)
        grid.setColumnStretch(2, 3)
        grid.setRowStretch(0, 1)
        grid.setRowStretch(1, 1)
        maps_layout.addLayout(grid, 1)

        self._maps = tuple(PairHeat(self.body, lang=app.lang, show_overlays=False)
                           for _ in range(3))
        self.preview_a, self.preview_b, self.preview_diff = self._maps
        for panel in self._maps:
            panel.layout().setContentsMargins(5, 5, 5, 5)
            panel.plot.setMinimumHeight(120)
            panel.setMinimumSize(235, 135)
            panel.picked.connect(self._select_sample)

        self.scale_a_edit = self._scale_edit("A")
        self.scale_b_edit = self._scale_edit("B")
        self.swap_btn = QtWidgets.QPushButton(ui_text(lang, "pair_swap"))
        self.swap_btn.setAutoDefault(False)
        self.swap_btn.setToolTip(ui_text(lang, "pair_swap_tip"))
        self.swap_btn.clicked.connect(self.swap_channels)
        card_a, title_a = self._panel(self.preview_a, "A · %s" % dataset_a.name,
                               ui_text(lang, "diff_scale_a"), self.scale_a_edit)
        aligned = (ui_text(lang, "diff_aligned_b") if pair["resampled"]
                   else ui_text(lang, "diff_label_b"))
        card_b, title_b = self._panel(self.preview_b, "%s · %s" % (aligned, dataset_b.name),
                               ui_text(lang, "diff_scale_b"), self.scale_b_edit)
        self.channel_titles = title_a, title_b
        self.tools = PairTools(self)
        maps_layout.insertWidget(0, self.tools)
        self.output_label = QtWidgets.QLabel(self.t("项目输出", "Output"))
        for control in (self.tools.mode, self.swap_btn, self.output_label, self.tools.output):
            self.nav.addWidget(control)
        card_b.layout().itemAt(2).layout().insertWidget(0, self.tools.slider, 1)
        card_a.layout().itemAt(2).layout().insertWidget(0, self.tools.step)
        card_a.layout().itemAt(2).layout().insertStretch(1, 1)
        card_diff, self.difference_title = self._panel(
            self.preview_diff, ui_text(lang, "diff_card_diff"))
        for key, card in zip(("a", "b", "diff"), (card_a, card_b, card_diff)):
            card.setObjectName("difference_preview_%s" % key)
        grid.addWidget(card_a, 0, 0)
        grid.addWidget(card_b, 0, 1)
        grid.addWidget(card_diff, 1, 0, 1, 2)

        (self.spectrum_plot, self.spectrum_curves,
         self._spectrum_marker, self._spectrum_legend) = (
            self._profile_plot("spectrum", self._wavelengths, wavelength=True))
        (self.kinetics_plot, self.kinetics_curves,
         self._kinetics_marker, self._kinetics_legend) = (
            self._profile_plot("kinetics", self._times))
        spectrum_card, self._spectrum_title = self._panel(
            self.spectrum_plot, ui_text(lang, "diff_card_spec"))
        kinetics_toolbar = self._build_kinetics_toolbar()
        kinetics_card, self._kinetics_title = self._panel(
            self.kinetics_plot, ui_text(lang, "diff_card_kin"),
            header_widget=kinetics_toolbar)
        grid.addWidget(spectrum_card, 0, 2)
        grid.addWidget(kinetics_card, 1, 2)

        add_btn_label = ui_text(lang, "diff_add_btn")
        self.add_footer_buttons([
            (table["close"], self.cancel, False),
            (self.tools.tr_key("analysis"), self.open_analysis, False),
            (add_btn_label, self.add_to_project, False),
            (ui_text(lang, "diff_update_btn"), self.update_difference, True),
        ])
        self.footer_buttons[add_btn_label].setToolTip(
            ui_text(lang, "diff_add_tip"))
        self.copy_button = CopyDataButton(self, lang, self.copy_table, [
            ("overview", "双通道、差分与拟合", "Channels, difference and fit"),
            ("lifetimes", "寿命、振幅与标准误", "Lifetimes, amplitudes and SE"),
            ("spectra", "双通道与差分光谱", "Channel and difference spectra"),
            ("kinetics", "项目输出 · 动力学", "Output kinetics"),
            ("spectrum", "项目输出 · 光谱", "Output spectrum"),
            ("matrix", "完整结果矩阵", "Full result matrix"),
        ])
        self._button_layout.insertWidget(1, self.copy_button)
        self.copy_button.choices["lifetimes"].setEnabled(False)

        self.overview = PairOverview(self)
        self.pages.addWidget(self.overview)
        self.pages.addWidget(self.maps_page)
        self.spectral_page = None
        self.tasks.currentChanged.connect(self.change_task)
        self.tools.mode.currentIndexChanged.connect(self.mode_changed)
        self.tools.region_btn.toggled.connect(lambda on: self.tasks.setCurrentIndex(1) if on else None)
        self.mode_changed()
        self.change_task(0)
        for plot, key in ((self.spectrum_plot, "spectrum"), (self.kinetics_plot, "kinetics")):
            PlotActions(plot, app, key, lambda k=key: self.copy_table(k))
        for index, panel in enumerate(self._maps):
            PlotActions(panel.plot, app, ("channel_A", "channel_B", "output")[index],
                        lambda i=index: self.map_table(i))
        self._render_channels()

    def t(self, zh, en):
        return zh if self._lang == "ZH" else en

    def mode_changed(self):
        active = self.tools.mode.currentData() != "normal"
        self.tasks.setTabEnabled(2, active)
        self.tasks.setTabToolTip(2, "" if active else self.t("请先选圆偏振或线偏振", "Select circular or linear polarization"))

    def map_table(self, index):
        if index == 2:
            return self.copy_table("matrix")
        scale = self._state.view.unit_scale
        return tables.matrix(self._wavelengths, self._times, self._pair[("data_a", "data_b")[index]],
                             "mOD" if scale == 1000 else "OD", scale)

    def discard_spectral_page(self):
        page, self.spectral_page = self.spectral_page, None
        if page is not None:
            self.pages.removeWidget(page)
            page._cleanup()
            page.deleteLater()

    def change_task(self, index):
        if index == 2:
            if self.update_difference(quiet=True) is None or self.tools.mode.currentData() == "normal":
                self.tasks.setCurrentIndex(0)
                return
            if self.spectral_page is None:
                from .spin_analysis import SpinAnalysisDialog
                page = self.spectral_page = SpinAnalysisDialog(self, embedded=True)
                page.scope.setCurrentIndex(2)
                page.controls.setCurrentIndex(1)
                self.init_fit_controls(page)
                self.pages.addWidget(page)
        elif self.spectral_page is not None and self.spectral_page.series is None:
            self.discard_spectral_page()
        self.pages.setCurrentIndex(index)
        self._footer.setVisible(index != 2)
        for w in (self.tools.mode, self.swap_btn, self.output_label, self.tools.output):
            w.setEnabled(index != 2)
        self.footer_buttons[ui_text(self._lang, "diff_update_btn")].setVisible(index == 1)
        if index != 1:
            self.tools.disarm()
        if index == 0 and self._applied_scales:
            self.overview.refresh()

    def copy_table(self, key):
        try:
            dirty = self.tools.timer.isActive() or self.tools.parameters() != self._applied_scales
        except ValueError:
            self.set_status(self.tools.tr_key("invalid"))
            return None
        if (dirty or self._result is None) and self.update_difference(quiet=True) is None:
            return None
        view = self.overview
        if key == "overview":
            return tables.spin_curves(view.trace, view.fit) if view.trace else None
        if key == "lifetimes":
            return tables.spin_parameters(None, view.fit, self.tools.current_band())
        if key == "spectra":
            return view.data(3)
        scale = self._state.view.unit_scale
        ratio = self._result["ratio_label"]
        unit = ratio or ("mOD" if scale == 1000 else "OD")
        if key == "matrix":
            label = self._applied_scales.get("output", "difference")+"_"+unit
            return tables.matrix(self._wavelengths, self._times, self._result["data"],
                                 label, 1. if ratio else scale)
        kinetics = key == "kinetics"
        if kinetics:
            headers, columns = ["delay_ps"], [self._times]
            curves = self.kinetics_curves
        else:
            headers, columns = ["wavelength_nm"], [self._wavelengths]
            curves = self.spectrum_curves
        for curve, values in zip(curves, self.tools.profile(kinetics)):
            if values is not None:
                headers.append(f"{curve.name()} ({unit})")
                columns.append(values)
        return headers, zip(*columns)

    def init_fit_controls(self, dialog):
        dialog.components.setCurrentIndex(self.overview.components.currentIndex())
        for w, value in zip((dialog.window_lo, dialog.window_hi), self.overview.fit_window()):
            w.setValue(value)
        dialog.refresh()

    def open_analysis(self):
        from .spin_analysis import SpinAnalysisDialog
        if self.update_difference() is None:
            return None
        dialog = SpinAnalysisDialog(self)
        if self.tasks.currentIndex() == 0 and dialog.ratio:
            self.init_fit_controls(dialog)
        dialog.setWindowModality(QtCore.Qt.WindowModal)
        return dialog.show()

    def apply_analysis(self, pair, record):
        self.overview.invalidate_fit()
        zoom = self.preview_a._zoom_limits
        if pair["t0_b_ps"] != self._pair["t0_b_ps"]:
            self.tools.calibration = None
            self._pair = pair
            self.tools.update_titles()
            source = Dataset.derived(self._times, self._wavelengths,
                                     pair["data_b"], self._inputs[1].name)
            self._render_heatmap(self.preview_b, source)
            if zoom:
                self.preview_b.set_linked_zoom(zoom)
        self.overview.auto.setChecked(False)
        self.tools.threshold.setValue(record["cutoff_mOD"])
        self.update_difference()
        self.tools.analysis = record

    def swap_channels(self):
        inputs = self._inputs[::-1]
        try:
            pair = prepare_pair(*inputs)
        except ValueError as exc:
            show_error(self, TITLE, str(exc))
            return
        selected = self._state.data
        wl, delay = self._wavelengths[selected.wl_idx], self._times[selected.t_idx]
        self._inputs, self._pair = inputs, pair
        self._wavelengths, self._times = pair["wavelengths"], pair["times"]
        selected.wl_idx = int(np.argmin(abs(self._wavelengths - wl)))
        selected.t_idx = int(np.argmin(abs(self._times - delay)))
        self.tools.disarm()
        self.tools.clear_region()
        self.tools.analysis = None
        self.overview.registration = None
        self.tools.intervals = {"wl": None, "t": None}
        self.tools.update_titles()
        self.set_scales(1, 1)
        self._kinetics_xlim = self._kinetics_ylim = None
        self.preview_a.reset_zoom()
        self.spectrum_plot.getPlotItem().setXRange(
            float(self._wavelengths.min()), float(self._wavelengths.max()), padding=.025)
        self._render_channels()

    def _render_channels(self):
        for panel, key, source in zip(self._maps, ("data_a", "data_b"), self._inputs):
            dataset = Dataset.derived(self._times, self._wavelengths, self._pair[key], source.name)
            self._render_heatmap(panel, dataset)
        self.update_difference()

    def _scale_edit(self, name):
        edit = GainEdit("1", self)
        edit.setObjectName("difference_scale_%s" % name.lower())
        edit.setFixedWidth(109)
        edit.setToolTip(ui_text(self._lang, "diff_scale_tip").format(name=name))
        return edit

    @staticmethod
    def _panel(plot, heading, scale_label=None, edit=None, header_widget=None):
        panel = QtWidgets.QWidget(plot.parent())
        layout = QtWidgets.QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        title = QtWidgets.QLabel(heading, panel)
        title.setTextFormat(QtCore.Qt.PlainText)
        title.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        title.setToolTip(heading)
        font = title.font()
        font.setBold(True)
        title.setFont(font)
        if header_widget is not None:
            header = QtWidgets.QHBoxLayout()
            header.setContentsMargins(0, 0, 0, 0)
            header.setSpacing(6)
            header.addWidget(title, 1)
            header.addWidget(header_widget, 0, QtCore.Qt.AlignVCenter)
            layout.addLayout(header)
        else:
            layout.addWidget(title)
        layout.addWidget(plot, 1)
        if edit is not None:
            row = QtWidgets.QHBoxLayout()
            row.addWidget(QtWidgets.QLabel(scale_label, panel))
            row.addWidget(edit)
            layout.addLayout(row)
        return panel, title

    def _build_kinetics_toolbar(self):
        bar = QtWidgets.QWidget(self.body)
        bar.setObjectName("difference_kinetics_toolbar")
        row = QtWidgets.QHBoxLayout(bar)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)

        group = QtWidgets.QFrame(bar)
        group.setObjectName("range_group")
        group.setFrameShape(QtWidgets.QFrame.NoFrame)
        group_layout = QtWidgets.QHBoxLayout(group)
        group_layout.setContentsMargins(4, 2, 4, 2)
        group_layout.setSpacing(1)
        group_layout.setAlignment(QtCore.Qt.AlignVCenter)

        normal = self._colors.get("muted") or self._colors.get("text") or "#64748B"
        active = self._colors.get("accent") or self._colors.get("tr") or "#2563EB"

        self.kinetics_auto_y_btn = range_tool_button(
            group, "difference_kinetics_auto_y_btn", QtCore.Qt.PointingHandCursor)
        self.kinetics_auto_y_btn.setIcon(icons.axis_range_icon("y_all", normal, active))
        self.kinetics_auto_y_btn.setToolTip(ui_text(self._lang, "diff_auto_y_tip"))
        self.kinetics_auto_y_btn.clicked.connect(self._reset_kinetics_y)
        group_layout.addWidget(self.kinetics_auto_y_btn, 0, QtCore.Qt.AlignVCenter)

        self.kinetics_auto_x_btn = range_tool_button(
            group, "difference_kinetics_auto_x_btn", QtCore.Qt.PointingHandCursor)
        self.kinetics_auto_x_btn.setIcon(icons.axis_range_icon("x_all", normal, active))
        self.kinetics_auto_x_btn.setToolTip(ui_text(self._lang, "diff_auto_x_tip"))
        self.kinetics_auto_x_btn.clicked.connect(self._reset_kinetics_x)
        group_layout.addWidget(self.kinetics_auto_x_btn, 0, QtCore.Qt.AlignVCenter)

        divider = QtWidgets.QFrame(group)
        divider.setObjectName("range_divider")
        divider.setFrameShape(QtWidgets.QFrame.NoFrame)
        divider.setFixedSize(1, 18)
        group_layout.addWidget(divider, 0, QtCore.Qt.AlignVCenter)

        self.kinetics_box_btn = range_tool_button(
            group, "difference_kinetics_box_btn", QtCore.Qt.CrossCursor)
        self.kinetics_box_btn.setIcon(icons.axis_range_icon("box", normal, active))
        self.kinetics_box_btn.setToolTip(ui_text(self._lang, "diff_box_tip"))
        self.kinetics_box_btn.clicked.connect(
            lambda _checked=False: self.set_kinetics_box_zoom(not self._kinetics_box_armed))
        group_layout.addWidget(self.kinetics_box_btn, 0, QtCore.Qt.AlignVCenter)

        row.addWidget(group, 0, QtCore.Qt.AlignVCenter)

        self.kinetics_scale_combo = QtWidgets.QComboBox(bar)
        self.kinetics_scale_combo.setObjectName("difference_kinetics_scale_combo")
        for key, (_en_lbl, val) in zip(("scale_lin", "scale_log", "scale_linlog"),
                                       KineticsPanel.SCALE_OPTIONS):
            self.kinetics_scale_combo.addItem(ui_text(self._lang, key), val)
        self.kinetics_scale_combo.setMinimumWidth(60)
        self.kinetics_scale_combo.setFixedHeight(28)
        self.kinetics_scale_combo.setCurrentIndex(
            self.kinetics_scale_combo.findData(self._kinetics_scale))
        self.kinetics_scale_combo.currentIndexChanged.connect(
            lambda idx: self.set_kinetics_scale(
                KineticsPanel.SCALE_OPTIONS[int(idx)][1]))
        row.addWidget(self.kinetics_scale_combo, 0, QtCore.Qt.AlignVCenter)
        return bar

    def _profile_plot(self, name, axis, wavelength=False):
        plot = PickPlotWidget(
            self.body, axis_items={"bottom": WavelengthAxisItem("bottom")}
            if wavelength else None)
        plot.setObjectName("difference_%s_plot" % name)
        plot.setCursor(QtCore.Qt.CrossCursor)
        item = plot.getPlotItem()
        colors = self._colors
        view = self._state.view
        apply_plot_style(plot, colors, boxed=colors["boxed"])
        set_axis_label(item, "left", signal_label(view.unit_scale), colors)
        if wavelength:
            set_axis_label(item, "bottom", wl_axis_label(view.wl_mode), colors)
            apply_wl_axis_mode(item, view.wl_mode, colors)
        else:
            set_axis_label(item, "bottom", "Time (ps)", colors)
        item.setXRange(float(np.min(axis)), float(np.max(axis)), padding=0.025)
        if wavelength:
            item.enableAutoRange(axis=pg.ViewBox.YAxis)

        legend = item.addLegend(offset=(-8, 8), brush=colors["legend_bg"],
                                pen=colors["legend_edge"])
        legend.setLabelTextColor(colors["text"])
        curves = [
            item.plot(name=label, pen=pg.mkPen(color, width=1.6), connect="finite")
            for label, color in zip(("A", "B", "Difference"), colors["palette"])]
        marker = pg.InfiniteLine(
            angle=90, pen=pg.mkPen("#E11D48", width=1, style=QtCore.Qt.DashLine))
        marker.setZValue(20)
        item.addItem(marker, ignoreBounds=True)

        view_box = item.getViewBox()
        if wavelength:
            def pick(scene_pos):
                if not view_box.sceneBoundingRect().contains(scene_pos):
                    return
                x = view_box.mapSceneToView(scene_pos).x()
                if not np.isfinite(x):
                    return
                index = int(np.argmin(np.abs(self._wavelengths - x)))
                self._select_sample(index, self._state.data.t_idx)

            plot.pressed.connect(pick)
            plot.dragged.connect(pick)
            plot.released.connect(pick)
        else:
            plot.pressed.connect(self._on_kinetics_pressed)
            plot.dragged.connect(self._on_kinetics_dragged)
            plot.released.connect(self._on_kinetics_released)
            plot.hovered.connect(self._on_kinetics_hovered)
            plot.pointer_left.connect(self._on_kinetics_pointer_left)
            plot.double_clicked.connect(self._on_kinetics_double_click)
            plot.wheel_zoomed.connect(self._on_kinetics_wheel_zoom)
        return plot, curves, marker, legend

    def _render_heatmap(self, panel, dataset, symmetric=False):
        unit = 1. if getattr(dataset, "ratio_label", "") else self._state.view.unit_scale
        lo, hi = robust_limits(dataset.data * unit, symmetric=symmetric)
        state = replace(self._state, ranges=RangeState(vmin=lo, vmax=hi))
        panel.render(dataset, state, self._colors)

    def _select_sample(self, wl_idx, t_idx):
        selected = self._state.data
        if (wl_idx, t_idx) == (selected.wl_idx, selected.t_idx):
            return
        selected.wl_idx, selected.t_idx = wl_idx, t_idx
        for panel in self._maps:
            panel.update_crosshair(wl_idx, t_idx)
        if self.overview.auto.isChecked() and self.tools.mode.currentData() != "normal" and not self.tools.intervals["wl"]:
            self.update_difference(quiet=True)
        else:
            self._update_profiles()

    def _active_scales(self):
        scales = self._applied_scales or {}
        return (float(scales.get("scale_a", 1.0)),
                float(scales.get("scale_b", 1.0)))

    @staticmethod
    def _curve_label(prefix, scale):
        val = float(scale)
        if val == 0.0:
            val = 0.0
        return prefix if val == 1.0 else "%s × %g" % (prefix, val)

    def _update_curve_labels(self, scale_a, scale_b):
        a, b = ROLES[self._applied_scales.get("mode", "normal")]
        output = self._applied_scales.get("output", "difference")
        ratio = self._result["ratio_label"]
        for plot, curves, legend in (
                (self.spectrum_plot, self.spectrum_curves, self._spectrum_legend),
                (self.kinetics_plot, self.kinetics_curves, self._kinetics_legend)):
            labels = (self._curve_label(a, scale_a), self._curve_label(b, scale_b),
                      self.tools.tr_key(output))
            if plot is self.kinetics_plot and self.tools.sensitivity.isChecked():
                eps = self.tools.percent.value()
                labels = (f"b − {eps:g}%", f"b + {eps:g}%", "b")
            set_axis_label(plot.getPlotItem(), "left",
                           ratio or signal_label(self._state.view.unit_scale), self._colors)
            if ratio != getattr(legend, "_ratio_label", ""):
                legend.clear()
                for curve, label in zip(curves, labels):
                    if not ratio or curve is curves[-1]:
                        legend.addItem(curve, label)
                legend._ratio_label = ratio
            for curve, label in zip(curves, labels):
                curve.opts["name"] = label
                curve.setVisible(not ratio or curve is curves[-1])
                label_item = legend.getLabel(curve)
                if label_item is not None:
                    label_item.setText(label)
            legend.updateSize()

    def _sync_kinetics_toolbar(self):
        self.kinetics_auto_y_btn.setChecked(self._kinetics_ylim is None)
        self.kinetics_auto_x_btn.setChecked(self._kinetics_xlim is None)
        self.kinetics_box_btn.setChecked(bool(self._kinetics_box_armed))
        idx = self.kinetics_scale_combo.findData(self._kinetics_scale)
        if self.kinetics_scale_combo.currentIndex() != idx:
            self.kinetics_scale_combo.blockSignals(True)
            self.kinetics_scale_combo.setCurrentIndex(idx)
            self.kinetics_scale_combo.blockSignals(False)

    def _update_spectrum_profile(self):
        if self._result is None:
            return
        t_idx = self._state.data.t_idx
        delay = self._times[t_idx]
        self._spectrum_marker.setPos(self._wavelengths[self._state.data.wl_idx])
        self._spectrum_title.setText(
            "%s · %.3f ps" % (ui_text(self._lang, "diff_card_spec"), delay))
        if self.tools.intervals["t"]:
            self._spectrum_title.setText("%s · %.5g–%.5g ps" % (
                ui_text(self._lang, "diff_card_spec"), *self.tools.intervals["t"]))
        series = self.tools.profile(False)
        for curve, values in zip(self.spectrum_curves, series):
            if values is not None:
                curve.setData(self._wavelengths, values)
        ylo, yhi = full_range(np.concatenate([v for v in series if v is not None]))
        self.spectrum_plot.getPlotItem().setYRange(ylo, yhi, padding=0)

    def _normalize_kinetics_xlim_for_scale(self, times):
        """Keep manual kinetics X limits valid and consistent with display scale."""
        if self._kinetics_xlim is None:
            return
        try:
            lo, hi = sorted(float(v) for v in self._kinetics_xlim)
        except (TypeError, ValueError):
            self._kinetics_xlim = None
            return
        if not (np.isfinite(lo) and np.isfinite(hi)):
            self._kinetics_xlim = None
            return
        if self._kinetics_scale == "log":
            if hi <= 0.0:
                self._kinetics_xlim = None
                return
            if lo <= 0.0:
                pos = times[np.isfinite(times) & (times > 0.0)]
                floor = float(pos.min()) if pos.size > 0 else None
                lo = floor if (floor is not None and floor < hi) else hi / 10.0
            if not (np.isfinite(lo) and lo > 0.0 and hi > lo):
                self._kinetics_xlim = None
                return
        elif hi <= lo:
            pad = max(abs(lo) * 0.05, 0.5)
            lo, hi = lo - pad, hi + pad
        self._kinetics_xlim = (lo, hi)

    def _apply_kinetics_x_range(self, item, times):
        self._normalize_kinetics_xlim_for_scale(times)
        if self._kinetics_scale == "linlog":
            span = self._kinetics_xlim or (np.nanmin(times), np.nanmax(times))
            lo, hi = transform_time_axes(span, "linlog", self._t_lin)
            item.setXRange(float(lo), float(hi), padding=0 if self._kinetics_xlim else .025)
            return
        if self._kinetics_scale == "log":
            if self._kinetics_xlim is not None:
                lo, hi = self._kinetics_xlim
                l_lo, l_hi = float(np.log10(lo)), float(np.log10(hi))
                if l_lo == l_hi:
                    item.setXRange(l_lo - 0.5, l_hi + 0.5, padding=0)
                else:
                    item.setXRange(l_lo, l_hi, padding=0)
                return
            pos = times[np.isfinite(times) & (times > 0.0)]
            if pos.size == 0:
                item.setXRange(-1.0, 1.0, padding=0)
                return
            floor = float(pos.min())
            ceil = float(pos.max())
            if floor == ceil:
                center = float(np.log10(floor))
                item.setXRange(center - 0.5, center + 0.5, padding=0)
            else:
                item.setXRange(float(np.log10(floor)), float(np.log10(ceil)),
                               padding=0.025)
            return

        if self._kinetics_xlim is not None:
            lo, hi = self._kinetics_xlim
            item.setXRange(lo, hi, padding=0)
            return

        finite = times[np.isfinite(times)]
        if finite.size == 0:
            item.setXRange(-1.0, 1.0, padding=0)
            return
        lo, hi = float(finite.min()), float(finite.max())
        if lo == hi:
            pad = max(abs(lo) * 0.05, 0.5)
            item.setXRange(lo - pad, hi + pad, padding=0)
        else:
            item.setXRange(lo, hi, padding=0.025)

    def _update_kinetics_profile(self):
        if self._result is None:
            return
        wl_idx, t_idx = self._state.data.wl_idx, self._state.data.t_idx
        wavelength = self._wavelengths[wl_idx]
        self._kinetics_title.setText(
            "%s · %.2f nm" % (ui_text(self._lang, "diff_card_kin"), wavelength))
        if self.tools.intervals["wl"]:
            self._kinetics_title.setText("%s · %.5g–%.5g nm" % (
                ui_text(self._lang, "diff_card_kin"), *self.tools.intervals["wl"]))
        times = np.asarray(self._times, dtype=float)
        x_plot = transform_time_axes(times, self._kinetics_scale, self._t_lin)
        x_valid = np.isfinite(x_plot)
        x_draw = x_plot[x_valid]
        series = self.tools.profile(True)
        plotted_ys = []
        for curve, color, values in zip(
                self.kinetics_curves, self._kinetics_curve_colors, series):
            if values is None:
                continue
            arr = np.asarray(values, dtype=float)
            y_draw = arr[x_valid]
            finite_y = np.isfinite(y_draw)
            has_segment = (
                bool(np.any(finite_y[:-1] & finite_y[1:]))
                if finite_y.size >= 2 else False
            )
            if bool(np.any(finite_y)) and not has_segment:
                curve.setData(
                    x_draw, y_draw,
                    symbol="o", symbolSize=6,
                    symbolPen=pg.mkPen(color), symbolBrush=pg.mkBrush(color),
                )
            else:
                curve.setData(x_draw, y_draw, symbol=None)
            if np.any(finite_y):
                plotted_ys.append(y_draw[finite_y])

        marker_x = float(transform_time_axes(
            times[t_idx:t_idx + 1], self._kinetics_scale, self._t_lin)[0])
        if np.isfinite(marker_x):
            self._kinetics_marker.setPos(marker_x)
            self._kinetics_marker.setVisible(True)
        else:
            self._kinetics_marker.setVisible(False)

        item = self.kinetics_plot.getPlotItem()
        self._apply_kinetics_x_range(item, times)
        if self._kinetics_ylim is not None:
            ylo, yhi = sorted(float(v) for v in self._kinetics_ylim)
            if np.isfinite(ylo) and np.isfinite(yhi) and yhi > ylo:
                item.setYRange(ylo, yhi, padding=0)
        else:
            merged = (np.concatenate(plotted_ys) if plotted_ys
                      else np.array([], dtype=float))
            ylo, yhi = full_range(merged)
            item.setYRange(ylo, yhi, padding=0)

        x_range = item.getViewBox().viewRange()[0]
        apply_time_axis(item, float(x_range[0]), float(x_range[1]),
                        self._kinetics_scale, self._colors, side="bottom",
                        linlog_threshold_ps=self._t_lin)
        self._sync_kinetics_toolbar()

    def _update_profiles(self):
        if self._result is None:
            return
        scale_a, scale_b = self._active_scales()
        self._update_curve_labels(scale_a, scale_b)
        self._update_spectrum_profile()
        self._update_kinetics_profile()
        self.overview.refresh()

    def set_kinetics_scale(self, scale):
        """Switch the kinetics axis between linear, logarithmic and Lin-Log."""
        normalized = str(scale).strip().lower()
        if normalized not in ("log", "linlog"):
            normalized = "linear"
        self._kinetics_scale = normalized
        idx = self.kinetics_scale_combo.findData(normalized)
        if self.kinetics_scale_combo.currentIndex() != idx:
            self.kinetics_scale_combo.blockSignals(True)
            self.kinetics_scale_combo.setCurrentIndex(idx)
            self.kinetics_scale_combo.blockSignals(False)
        if self._result is not None:
            self._update_kinetics_profile()

    def _reset_kinetics_y(self):
        self._kinetics_ylim = None
        self._update_kinetics_profile()

    def _reset_kinetics_x(self):
        self._kinetics_xlim = None
        self._update_kinetics_profile()

    def reset_kinetics_zoom(self):
        """Clear manual X/Y limits on the kinetics plot and refit."""
        self._kinetics_xlim = None
        self._kinetics_ylim = None
        self._update_profiles()

    def set_kinetics_box_zoom(self, armed):
        """Arm or disarm one-shot box zoom on the kinetics plot."""
        armed = bool(armed)
        if not armed and (
                self._kinetics_box_start is not None
                or (self._kinetics_box_armed
                    and getattr(self.kinetics_plot, "_pressed", False))):
            self._kinetics_box_cancelled = True
        self._kinetics_box_armed = armed
        self.kinetics_box_btn.setChecked(self._kinetics_box_armed)
        self.kinetics_plot.setCursor(
            QtCore.Qt.CrossCursor if self._kinetics_box_armed
            else QtCore.Qt.ArrowCursor)
        if not self._kinetics_box_armed:
            self._clear_kinetics_box()

    def is_kinetics_box_zoom(self):
        return bool(self._kinetics_box_armed)

    def _kinetics_scene_to_data_x(self, scene_pos):
        view_box = self.kinetics_plot.getPlotItem().getViewBox()
        if not view_box.sceneBoundingRect().contains(scene_pos):
            return None
        x = float(view_box.mapSceneToView(scene_pos).x())
        if not np.isfinite(x):
            return None
        if self._kinetics_scale == "log" and abs(x) > 300.0:
            return None
        t_data = float(plot_to_data_y(x, self._kinetics_scale, self._t_lin))
        if not np.isfinite(t_data):
            return None
        return t_data

    def _nearest_kinetics_time_index(self, t_data):
        times = np.asarray(self._times, dtype=float)
        if times.size == 0 or not np.isfinite(t_data):
            return None
        if self._kinetics_scale == "log":
            candidates = np.flatnonzero(np.isfinite(times) & (times > 0.0))
            if candidates.size == 0:
                return None
            if t_data > 0.0:
                distances = np.abs(
                    np.log10(times[candidates]) - float(np.log10(t_data)))
            else:
                distances = np.abs(times[candidates] - float(t_data))
            return int(candidates[int(np.argmin(distances))])
        candidates = np.flatnonzero(np.isfinite(times))
        if candidates.size == 0:
            return None
        return int(candidates[int(np.argmin(np.abs(times[candidates] - float(t_data))))])

    def _capture_pre_press_selection(self, seq):
        self._pre_press_selection = {
            "seq": int(seq),
            "time": time.monotonic(),
            "wl_idx": int(self._state.data.wl_idx),
            "t_idx": int(self._state.data.t_idx),
        }

    def _on_kinetics_pressed(self, scene_pos):
        self._kinetics_box_cancelled = False
        if self._kinetics_box_armed:
            self._begin_kinetics_box(scene_pos)
            return
        t_data = self._kinetics_scene_to_data_x(scene_pos)
        if t_data is None:
            return
        index = self._nearest_kinetics_time_index(t_data)
        if index is None:
            return
        self._capture_pre_press_selection(int(self.kinetics_plot._press_seq))
        self._select_sample(self._state.data.wl_idx, index)

    def _on_kinetics_dragged(self, scene_pos):
        if self._kinetics_box_cancelled:
            return
        if self._kinetics_box_armed:
            if self._kinetics_box_start is not None:
                self._update_kinetics_box(scene_pos)
            return
        t_data = self._kinetics_scene_to_data_x(scene_pos)
        if t_data is None:
            return
        index = self._nearest_kinetics_time_index(t_data)
        if index is None:
            return
        self._select_sample(self._state.data.wl_idx, index)

    def _on_kinetics_released(self, scene_pos):
        if self._kinetics_box_cancelled:
            self._kinetics_box_cancelled = False
            return
        if self._kinetics_box_armed:
            self._finish_kinetics_box(scene_pos)
            return
        t_data = self._kinetics_scene_to_data_x(scene_pos)
        if t_data is None:
            return
        index = self._nearest_kinetics_time_index(t_data)
        if index is None:
            return
        self._select_sample(self._state.data.wl_idx, index)

    def _on_kinetics_hovered(self, scene_pos):
        view_box = self.kinetics_plot.getPlotItem().getViewBox()
        if self._kinetics_box_armed or view_box.sceneBoundingRect().contains(scene_pos):
            self.kinetics_plot.setCursor(QtCore.Qt.CrossCursor)
        else:
            self.kinetics_plot.setCursor(QtCore.Qt.ArrowCursor)

    def _on_kinetics_pointer_left(self):
        self.kinetics_plot.setCursor(
            QtCore.Qt.CrossCursor if self._kinetics_box_armed
            else QtCore.Qt.ArrowCursor)

    def _ask_range(self, title, lo, hi):
        helper = getattr(self.app, "_ask_range", None)
        if callable(helper):
            try:
                value = helper(title, float(lo), float(hi), parent=self)
            except TypeError:
                value = helper(title, float(lo), float(hi))
        else:
            from ..app import _RangeDialog

            dialog = _RangeDialog(self, title, float(lo), float(hi))
            if dialog.exec() != QtWidgets.QDialog.Accepted:
                return None
            value = (dialog.low_value(), dialog.high_value())
        if value is None:
            return None
        try:
            low, high = float(value[0]), float(value[1])
        except (TypeError, ValueError, IndexError):
            return None
        if not (np.isfinite(low) and np.isfinite(high)) or high <= low:
            return None
        return (low, high)

    def _on_kinetics_double_click(self, scene_pos):
        if self._kinetics_box_armed:
            self.set_kinetics_box_zoom(False)
            return
        item = self.kinetics_plot.getPlotItem()
        view_box = item.getViewBox()
        band = axis_band_at(item, view_box, scene_pos, pad=6.0)
        if band == "x":
            self._normalize_kinetics_xlim_for_scale(
                np.asarray(self._times, dtype=float))
            if self._kinetics_xlim is not None:
                cur_x = tuple(sorted(float(v) for v in self._kinetics_xlim))
            else:
                xr = view_box.viewRange()[0]
                if self._kinetics_scale == "log":
                    x0 = max(min(float(xr[0]), 300.0), -300.0)
                    x1 = max(min(float(xr[1]), 300.0), -300.0)
                    cur_x = tuple(sorted(
                        float(v) for v in plot_to_data_y([x0, x1], "log")))
                else:
                    cur_x = tuple(sorted(plot_to_data_y(xr, self._kinetics_scale, self._t_lin)))
            value = self._ask_range(
                ui_text(self._lang, "diff_kin_t_range"), cur_x[0], cur_x[1])
            if value is None:
                return
            lo, hi = sorted((float(value[0]), float(value[1])))
            if self._kinetics_scale == "log" and hi <= 0.0:
                show_error(self, ui_text(self._lang, "diff_title"),
                           ui_text(self._lang, "diff_log_err"))
                return
            self._kinetics_xlim = (lo, hi)
            self._normalize_kinetics_xlim_for_scale(
                np.asarray(self._times, dtype=float))
            self._update_kinetics_profile()
            return
        if band == "y":
            if self._kinetics_ylim is not None:
                cur_y = tuple(sorted(float(v) for v in self._kinetics_ylim))
            else:
                yr = view_box.viewRange()[1]
                cur_y = tuple(sorted((float(yr[0]), float(yr[1]))))
            value = self._ask_range(
                ui_text(self._lang, "diff_kin_y_range"), cur_y[0], cur_y[1])
            if value is None:
                return
            lo, hi = sorted((float(value[0]), float(value[1])))
            if not (np.isfinite(lo) and np.isfinite(hi)) or hi <= lo:
                return
            self._kinetics_ylim = (lo, hi)
            self._update_kinetics_profile()
            return
        if not view_box.sceneBoundingRect().contains(scene_pos):
            return
        snap = self._pre_press_selection
        self._pre_press_selection = None
        if snap is not None:
            try:
                interval_ms = QtWidgets.QApplication.doubleClickInterval()
            except Exception:       # noqa: BLE001
                interval_ms = 400
            max_age = max(float(interval_ms) / 1000.0 + 0.25, 1.0)
            if (int(snap.get("seq", -1)) == int(self.kinetics_plot._press_seq)
                    and (time.monotonic() - float(snap.get("time", 0.0))) <= max_age):
                self._state.data.wl_idx = int(snap["wl_idx"])
                self._state.data.t_idx = int(snap["t_idx"])
                for panel in self._maps:
                    panel.update_crosshair(
                        self._state.data.wl_idx, self._state.data.t_idx)
        self.reset_kinetics_zoom()

    def _on_kinetics_wheel_zoom(self, scene_pos, steps, modifiers):
        if (self._times.size == 0 or self._result is None
                or self._kinetics_box_start is not None
                or self._kinetics_box_rect is not None):
            return
        item = self.kinetics_plot.getPlotItem()
        view_box = item.getViewBox()
        band = axis_band_at(item, view_box, scene_pos, pad=6.0)
        inside = view_box.sceneBoundingRect().contains(scene_pos)
        shift = bool(modifiers & QtCore.Qt.ShiftModifier)
        ctrl = bool(modifiers & QtCore.Qt.ControlModifier)
        zoom_x, zoom_y = wheel_zoom_axes(band, inside, shift=shift, ctrl=ctrl)
        if not (zoom_x or zoom_y):
            return
        view_pos = view_box.mapSceneToView(scene_pos)
        anchor_x = float(view_pos.x())
        anchor_y = float(view_pos.y())
        if not (np.isfinite(anchor_x) and np.isfinite(anchor_y)):
            return
        x_cur, y_cur = view_box.viewRange()
        changed = False
        if zoom_x:
            is_log_x = self._kinetics_scale == "log"
            x_bounds = (-15.0, 15.0) if is_log_x else None
            new_x_plot = zoom_interval(
                x_cur[0], x_cur[1], anchor_x, steps,
                bounds=x_bounds, min_span=1e-6)
            x_data = np.asarray(
                plot_to_data_y(np.asarray(new_x_plot, dtype=float),
                               self._kinetics_scale, self._t_lin),
                dtype=float)
            if np.all(np.isfinite(x_data)):
                xlo, xhi = sorted(float(v) for v in x_data)
                if xhi > xlo and (not is_log_x or xlo > 0.0):
                    self._kinetics_xlim = (xlo, xhi)
                    changed = True
        if zoom_y:
            ylo, yhi = zoom_interval(
                y_cur[0], y_cur[1], anchor_y, steps, min_span=1e-9)
            if np.isfinite(ylo) and np.isfinite(yhi) and yhi > ylo:
                self._kinetics_ylim = (float(ylo), float(yhi))
                changed = True
        if changed:
            self._update_kinetics_profile()

    def _begin_kinetics_box(self, scene_pos):
        if not self._kinetics_box_armed:
            return False
        item = self.kinetics_plot.getPlotItem()
        view_box = item.getViewBox()
        if not view_box.sceneBoundingRect().contains(scene_pos):
            return False
        pos = view_box.mapSceneToView(scene_pos)
        self._kinetics_box_start = (float(pos.x()), float(pos.y()))
        self._kinetics_box_start_scene = scene_pos
        accent = self._colors.get("accent") or self._colors.get("tr") or "#2563EB"
        rect_item = box_selection_item(
            QtCore.QRectF(pos, QtCore.QSizeF(0.0, 0.0)), accent)
        item.addItem(rect_item)
        self._kinetics_box_rect = rect_item
        return True

    def _update_kinetics_box(self, scene_pos):
        if self._kinetics_box_start is None or self._kinetics_box_rect is None:
            return
        view_box = self.kinetics_plot.getPlotItem().getViewBox()
        pos = view_box.mapSceneToView(scene_pos)
        x0, y0 = self._kinetics_box_start
        x1, y1 = float(pos.x()), float(pos.y())
        self._kinetics_box_rect.setRect(QtCore.QRectF(
            min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0)))

    def _finish_kinetics_box(self, scene_pos):
        if self._kinetics_box_start is None:
            self.set_kinetics_box_zoom(False)
            self._kinetics_box_cancelled = False
            self._on_kinetics_hovered(scene_pos)
            return
        item = self.kinetics_plot.getPlotItem()
        view_box = item.getViewBox()
        pos = view_box.mapSceneToView(scene_pos)
        x0, y0 = self._kinetics_box_start
        x1, y1 = float(pos.x()), float(pos.y())
        start_scene = self._kinetics_box_start_scene
        self._clear_kinetics_box()
        x_range, y_range = view_box.viewRange()
        span_x = abs(x_range[1] - x_range[0])
        span_y = abs(y_range[1] - y_range[0])
        if start_scene is None:
            start_scene = view_box.mapViewToScene(QtCore.QPointF(x0, y0))
        px0 = self.kinetics_plot.mapFromScene(start_scene)
        px1 = self.kinetics_plot.mapFromScene(scene_pos)
        applied = (abs(px1.x() - px0.x()) > 4
                   and abs(px1.y() - px0.y()) > 4
                   and abs(x1 - x0) > span_x * 1e-4
                   and abs(y1 - y0) > span_y * 1e-4)
        self.set_kinetics_box_zoom(False)
        self._kinetics_box_cancelled = False
        if applied:
            is_log_x = self._kinetics_scale == "log"
            if not is_log_x or (abs(x0) <= 300.0 and abs(x1) <= 300.0):
                x_data = np.asarray(
                    plot_to_data_y(np.asarray([x0, x1], dtype=float),
                                   self._kinetics_scale, self._t_lin),
                    dtype=float)
                if np.all(np.isfinite(x_data)):
                    xlo, xhi = sorted(float(v) for v in x_data)
                    ylo, yhi = sorted((y0, y1))
                    if (xhi > xlo and yhi > ylo
                            and np.isfinite(ylo) and np.isfinite(yhi)
                            and (not is_log_x or xlo > 0.0)):
                        self._kinetics_xlim = (xlo, xhi)
                        self._kinetics_ylim = (ylo, yhi)
                        self._update_kinetics_profile()
        self._on_kinetics_hovered(scene_pos)

    def _clear_kinetics_box(self):
        self._kinetics_box_start = None
        self._kinetics_box_start_scene = None
        rect_item, self._kinetics_box_rect = self._kinetics_box_rect, None
        if rect_item is not None:
            try:
                self.kinetics_plot.getPlotItem().removeItem(rect_item)
            except Exception:       # noqa: BLE001 - scene destroyed
                pass

    def keyPressEvent(self, event):
        if event.key() == QtCore.Qt.Key_Escape and self.tools.region_btn.isChecked():
            self.tools.disarm()
            event.accept()
            return
        if event.key() == QtCore.Qt.Key_Escape and self.is_kinetics_box_zoom():
            self.set_kinetics_box_zoom(False)
            event.accept()
            return
        super().keyPressEvent(event)

    def _cleanup(self):
        if self.overview.worker is not None:
            self.overview.worker.set()
        if self.spectral_page:
            self.spectral_page._cleanup()
        self._kinetics_box_cancelled = False
        self._clear_kinetics_box()
        self.tools.timer.stop()
        super()._cleanup()

    def _scales(self):
        try:
            return (float(self.scale_a_edit.text().strip()),
                    float(self.scale_b_edit.text().strip()))
        except ValueError:
            raise ValueError("Scale factors must be numbers.") from None

    def update_difference(self, quiet=False):
        """Both preview and commit use the current parameters."""
        self.tools.timer.stop()
        try:
            params = self.tools.parameters()
            self.overview.estimate_noise(params)
            result = result_from_pair(self._pair, self._inputs, params)
        except ValueError as exc:
            self.overview.trace = None
            self.overview.invalidate_fit()
            self.set_status(self.tools.tr_key("invalid"))
            if not quiet:
                show_error(self, TITLE, str(exc))
            return None
        self._result = result
        self._applied_scales = params
        zoom = self.preview_a._zoom_limits
        self._render_heatmap(self.preview_diff, dataset_from_op_result(result), symmetric=True)
        if zoom:
            self.preview_diff.set_linked_zoom(zoom)
        output = params.get("output", "difference")
        sa, sb = self._active_scales()
        self.difference_title.setText(f"{self.tools.tr_key(output)} · a={sa:.6g}   b={sb:.6g}")
        self._update_profiles()
        status = self.tools.stats(params) or self.tools.tr_key("pair_hint")
        if result["ratio_label"]:
            count = int(np.count_nonzero(~np.isfinite(result["data"])))
            status += self.tools.tr_key("masked").format(n=count)
        if self._pair["resampled"]:
            status += self.tools.tr_key("aligned")
        self.set_status(status)
        return result["data"]

    def add_to_project(self):
        if self.update_difference() is None:
            return
        params = dict(self._applied_scales)
        record = self.tools.matching_analysis(params)
        if record:
            params["trace_analysis"] = record
        try:
            saved_with_project = self.app._add_scaled_difference(
                self._inputs, params, self._result)
        except ValueError as exc:
            show_error(self, TITLE, str(exc))
            return
        if saved_with_project:
            self.set_status(self.tools.tr_key("saved"))
        else:
            self.set_status(self.tools.tr_key("session"))

    def difference(self):
        return None if self._result is None else self._result["data"].copy()

    def resampled_data_b(self):
        return self._pair["data_b"].copy()

    def configure(self, *, mode=None, output=None, scale_a=None, scale_b=None,
                  t0_b_ps=None, threshold_od=None, calibrate_region=None,
                  calibrate_method=None):
        """Programmatically configure polarization/difference controls and preview."""
        self.tools.timer.stop()
        if t0_b_ps is not None:
            shift = float(t0_b_ps)
            if shift != float(self._pair.get("t0_b_ps", 0.0)):
                self._pair = prepare_pair(self._inputs[0], self._inputs[1], t0_b_ps=shift)
                self._times = self._pair["times"]
                self._wavelengths = self._pair["wavelengths"]
                self._render_channels()
        if mode is not None:
            idx = self.tools.mode.findData(str(mode))
            if idx < 0:
                raise ValueError(f"Unknown mode: {mode}")
            self.tools.mode.setCurrentIndex(idx)
        if output is not None:
            idx = self.tools.output.findData(str(output))
            if idx < 0:
                raise ValueError(f"Unknown output '{output}' for mode '{self.tools.mode.currentData()}'")
            self.tools.output.setCurrentIndex(idx)
        if threshold_od is not None:
            self.tools.threshold.setValue(float(threshold_od) * 1000.0)
        if scale_a is not None or scale_b is not None:
            cur_a, cur_b = self._scales()
            self.set_scales(
                cur_a if scale_a is None else float(scale_a),
                cur_b if scale_b is None else float(scale_b),
            )
        if calibrate_method is not None:
            idx = self.tools.method.findData(str(calibrate_method))
            if idx >= 0:
                self.tools.method.setCurrentIndex(idx)
        calibrated = None
        if calibrate_region is not None:
            if len(calibrate_region) != 4:
                raise ValueError("calibrate_region must be [wl_min, wl_max, t_min, t_max].")
            self.tools.set_region(tuple(float(v) for v in calibrate_region))
            calibrated = bool(self.tools.calibrate())
        data = self.update_difference(quiet=True)
        if data is None:
            raise ValueError(self.status_label.text() or "Invalid polarization/difference configuration.")
        params = dict(self._applied_scales or {})
        arr = np.asarray(data, dtype=float)
        summary = {
            "params": params,
            "mode": params.get("mode", self.tools.mode.currentData()),
            "output": params.get("output", self.tools.output.currentData()),
            "scale_a": float(params.get("scale_a", 1.0)),
            "scale_b": float(params.get("scale_b", 1.0)),
            "t0_b_ps": float(self._pair.get("t0_b_ps", 0.0)),
            "threshold_od": float(params.get("threshold_od", 0.0)),
            "resampled": bool(self._pair.get("resampled", False)),
            "nan_ratio": float(np.count_nonzero(~np.isfinite(arr)) / arr.size) if arr.size else 1.0,
            "finite_count": int(np.count_nonzero(np.isfinite(arr))),
            "total_count": int(arr.size),
            "ratio_label": self._result.get("ratio_label", "") if self._result else "",
            "calibrated": calibrated,
            "calibration": dict(self.tools.calibration) if self.tools.calibration else None,
        }
        if self.tools.region:
            try:
                from ...core.ops import polarization as pol
                n, mean, rms = pol.residual_stats(
                    self._pair, self.tools.region,
                    summary["scale_a"], summary["scale_b"],
                )
                summary["residual_stats"] = {
                    "count": int(n),
                    "mean_mod": float(mean * 1000.0),
                    "rms_mod": float(rms * 1000.0),
                }
            except ValueError:
                pass
        return summary

    def apply_silent(self):
        """Commit the current previewed result without modal QMessageBox dialogs."""
        if self.update_difference(quiet=True) is None:
            raise ValueError(self.status_label.text() or "Invalid polarization/difference settings.")
        params = dict(self._applied_scales)
        record = self.tools.matching_analysis(params)
        if record:
            params["trace_analysis"] = record
        saved_with_project = self.app._add_scaled_difference(
            self._inputs, params, self._result)
        dataset = self.app.data.dataset
        return dataset, bool(saved_with_project), params

    def set_scales(self, scale_a, scale_b):
        self.scale_a_edit.setText("%g" % float(scale_a))
        self.scale_b_edit.setText("%g" % float(scale_b))


def open_difference(app, dataset_a, dataset_b):
    """Prepare two opened datasets and show the scaled-difference dialog."""
    parent = app if isinstance(app, QtWidgets.QWidget) else None
    try:
        pair = prepare_pair(dataset_a, dataset_b)
    except Exception as exc:        # noqa: BLE001 - show a readable error
        show_error(parent, TITLE, str(exc))
        return None
    dialog = ScaledDifferenceDialog(parent, app, pair, dataset_a, dataset_b)
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    return dialog
