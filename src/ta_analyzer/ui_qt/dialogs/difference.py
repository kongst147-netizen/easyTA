# -*- coding: utf-8 -*-
"""Compare two datasets with linked heat maps and profile slices."""
from dataclasses import replace

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtWidgets

from ...core.data import Dataset
from ...core.ops.difference import prepare_pair, result_from_pair
from ...core.pipeline import dataset_from_op_result
from ..panels.heat import HeatPanel
from ..panels.profile import PickPlotWidget
from ..plotting import (DEFAULT_CROSSHAIR_T, DEFAULT_CROSSHAIR_WL,
                        WavelengthAxisItem, apply_plot_style,
                        apply_wl_axis_mode, set_axis_label, signal_label,
                        wl_axis_label)
from ..scaled_difference import robust_limits
from ..state import AppState, RangeState
from . import DialogBase, show_error, strings

TITLE = "Scaled Difference"


class DifferenceSelectDialog(DialogBase):
    """Choose exactly two opened datasets (A and B) for the subtraction."""

    OBJECT_NAME = "dialog_difference_select"

    def __init__(self, parent, app, datasets):
        table = strings(app)
        super().__init__(
            parent, "Select Datasets for Difference",
            "Choose two opened datasets: the difference is A − B.",
            resizable=False, minsize=(620, 300))
        self.setObjectName(self.OBJECT_NAME)
        self._datasets = list(datasets)
        self._table = table
        self.setMinimumWidth(680)
        self.combo_a = self._combo_row("Data A:", "difference_select_combo_a",
                                       0)
        self.combo_b = self._combo_row("Data B:", "difference_select_combo_b",
                                       1 if len(self._datasets) > 1 else 0)
        self.add_footer_buttons([
            (table["cancel"], self.reject, False),
            ("Continue", self._accept, True),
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
            show_error(self, "Scaled Difference",
                       "Choose two different datasets (A and B).")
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
        subtitle = (
            "B is aligned to A's wavelength and time grid. Drag either line "
            "or the intersection on any heat map, or pick a coordinate on "
            "either curve plot.")
        super().__init__(parent, TITLE, subtitle, resizable=True,
                         minsize=(980, 680))
        self.setObjectName(self.OBJECT_NAME)
        self.resize(1280, 760)
        self.app = app
        self._inputs = (dataset_a, dataset_b)
        self._pair = pair
        self._times = pair["times"]
        self._wavelengths = pair["wavelengths"]
        self._result = None
        self._applied_scales = None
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

        grid = QtWidgets.QGridLayout()
        grid.setSpacing(10)
        grid.setColumnStretch(0, 2)
        grid.setColumnStretch(1, 2)
        grid.setColumnStretch(2, 3)
        grid.setRowStretch(0, 1)
        grid.setRowStretch(1, 1)
        self.body_layout.addLayout(grid, 1)

        self._maps = tuple(HeatPanel(self.body, lang=app.lang, show_overlays=False)
                           for _ in range(3))
        self.preview_a, self.preview_b, self.preview_diff = self._maps
        for panel in self._maps:
            panel.setMinimumSize(250, 205)
            panel.picked.connect(self._select_sample)

        self.scale_a_edit = self._scale_edit("A")
        self.scale_b_edit = self._scale_edit("B")
        card_a, _ = self._panel(self.preview_a, "A · %s" % dataset_a.name,
                               "Scale A:", self.scale_a_edit)
        aligned = "B (aligned to A)" if pair["resampled"] else "B"
        card_b, _ = self._panel(self.preview_b, "%s · %s" % (aligned, dataset_b.name),
                               "Scale B:", self.scale_b_edit)
        card_diff, self.difference_title = self._panel(self.preview_diff, "Difference")
        for key, card in zip(("a", "b", "diff"), (card_a, card_b, card_diff)):
            card.setObjectName("difference_preview_%s" % key)
        grid.addWidget(card_a, 0, 0)
        grid.addWidget(card_b, 0, 1)
        grid.addWidget(card_diff, 1, 0, 1, 2)

        self.spectrum_plot, self.spectrum_curves, self._spectrum_marker = (
            self._profile_plot("spectrum", self._wavelengths, wavelength=True))
        self.kinetics_plot, self.kinetics_curves, self._kinetics_marker = (
            self._profile_plot("kinetics", self._times))
        spectrum_card, self._spectrum_title = self._panel(self.spectrum_plot, "Spectrum")
        kinetics_card, self._kinetics_title = self._panel(self.kinetics_plot, "Kinetics")
        grid.addWidget(spectrum_card, 0, 2)
        grid.addWidget(kinetics_card, 1, 2)

        self.add_footer_buttons([
            (table["close"], self.cancel, False),
            ("Add Difference to Project", self.add_to_project, False),
            ("Update Difference", self.update_difference, True),
        ])
        self.footer_buttons["Add Difference to Project"].setToolTip(
            "Add the last calculated difference as a dataset.")

        for panel, key, source in zip(self._maps, ("data_a", "data_b"), self._inputs):
            dataset = Dataset.derived(self._times, self._wavelengths, pair[key], source.name)
            self._render_heatmap(panel, dataset)
        self.update_difference()

    def _scale_edit(self, name):
        edit = QtWidgets.QLineEdit("1", self)
        edit.setObjectName("difference_scale_%s" % name.lower())
        edit.setFixedWidth(90)
        edit.setToolTip("Scale factor applied to dataset %s (default 1)" % name)
        return edit

    @staticmethod
    def _panel(plot, heading, scale_label=None, edit=None):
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
        layout.addWidget(title)
        layout.addWidget(plot, 1)
        if edit is not None:
            row = QtWidgets.QHBoxLayout()
            row.addStretch(1)
            row.addWidget(QtWidgets.QLabel(scale_label, panel))
            row.addWidget(edit)
            row.addStretch(1)
            layout.addLayout(row)
        return panel, title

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

        def pick(scene_pos):
            if not view_box.sceneBoundingRect().contains(scene_pos):
                return
            x = view_box.mapSceneToView(scene_pos).x()
            if not np.isfinite(x):
                return
            index = int(np.argmin(np.abs(axis - x)))
            selected = self._state.data
            if wavelength:
                self._select_sample(index, selected.t_idx)
            else:
                self._select_sample(selected.wl_idx, index)

        plot.pressed.connect(pick)
        plot.dragged.connect(pick)
        plot.released.connect(pick)
        return plot, curves, marker

    def _render_heatmap(self, panel, dataset, symmetric=False):
        unit = self._state.view.unit_scale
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
        self._update_profiles()

    def _update_profiles(self):
        wl_idx, t_idx = self._state.data.wl_idx, self._state.data.t_idx
        wavelength, delay = self._wavelengths[wl_idx], self._times[t_idx]
        self._spectrum_marker.setPos(wavelength)
        self._kinetics_marker.setPos(delay)
        self._spectrum_title.setText("Spectrum · %.3f ps" % delay)
        self._kinetics_title.setText("Kinetics · %.2f nm" % wavelength)
        unit = self._state.view.unit_scale
        matrices = (self._pair["data_a"], self._pair["data_b"], self._result["data"])
        for spectrum, kinetics, data in zip(
                self.spectrum_curves, self.kinetics_curves, matrices):
            spectrum.setData(self._wavelengths, data[:, t_idx] * unit)
            kinetics.setData(self._times, data[wl_idx, :] * unit)

    def _scales(self):
        try:
            return (float(self.scale_a_edit.text().strip() or "1"),
                    float(self.scale_b_edit.text().strip() or "1"))
        except ValueError:
            raise ValueError("Scale factors must be numbers.") from None

    def update_difference(self):
        """Recompute the difference and refresh its map and both profiles."""
        try:
            scale_a, scale_b = self._scales()
            params = {"scale_a": scale_a, "scale_b": scale_b}
            result = result_from_pair(self._pair, self._inputs, params)
        except ValueError as exc:
            show_error(self, TITLE, str(exc))
            return None
        self._result = result
        self._applied_scales = params
        self._render_heatmap(self.preview_diff, dataset_from_op_result(result),
                             symmetric=True)
        self.difference_title.setText(
            "Difference · A × %g − B × %g" % (scale_a, scale_b))
        self._update_profiles()
        status = "Difference = A × %g − B × %g" % (scale_a, scale_b)
        if self._pair["resampled"]:
            status += "  B aligned to A (%d NaN cells)." % self._pair["nan_cells"]
        self.set_status(status)
        return result["data"]

    def add_to_project(self):
        if self._result is None:
            return
        try:
            saved_with_project = self.app._add_scaled_difference(
                self._inputs, self._applied_scales, self._result)
        except ValueError as exc:
            show_error(self, TITLE, str(exc))
            return
        if saved_with_project:
            self.set_status("Difference added to the project.")
        else:
            self.set_status("Difference added to the workspace for this session "
                            "because an input is a temporary dataset.")

    def difference(self):
        return None if self._result is None else self._result["data"].copy()

    def resampled_data_b(self):
        return self._pair["data_b"].copy()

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
