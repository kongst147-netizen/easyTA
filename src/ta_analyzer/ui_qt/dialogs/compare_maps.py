"""Linked heatmaps with independent display state and shared physical axes."""
from dataclasses import replace
from functools import partial
from itertools import zip_longest

import numpy as np
from PySide6 import QtCore, QtWidgets

from ..normalization import resolve_color_levels
from ..panels.heat import HeatPanel
from ..state import AppState, DataState, RangeState
from ..strings import ui_text
from .colorbar_range import ColorbarRangeDialog
from .copy_data import CopyDataButton
from ...core import analysis_tables as tables


class _ComparisonPanel(HeatPanel):
    """Allow placing the crosshair even when the last pick was out of range."""

    def _navigation_limits(self):
        return self._base_limits

    def _hover_zone(self, scene_pos):
        zone = super()._hover_zone(scene_pos)
        if zone is None and self._z is not None and self._scene_inside(scene_pos):
            return "both"
        return zone


class CompareMapsDialog(QtWidgets.QDialog):
    def __init__(self, app, datasets):
        super().__init__(app)
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        self.setWindowFlag(QtCore.Qt.WindowMaximizeButtonHint)
        self.setObjectName("compare_maps_dialog")
        self.lang = app.lang
        self.setWindowTitle(self.text("compare_maps").rstrip("…"))
        self.datasets = datasets
        self.spec = app._plot_spec()
        self.view = replace(app.view, heatmap_mode="common", show_crosshair=True)
        self.ratio = getattr(datasets[0], "ratio_label", "")
        if self.ratio:
            self.view.unit_scale = 1.
        self.ranges = RangeState(color_center_zero=app.ranges.color_center_zero)
        self.auto_color = (self.ratio != getattr(app.data.dataset, "ratio_label", "")
                           or (app.ranges.vmin is None and app.ranges.vmax is None))
        self.ranges.vmin, self.ranges.vmax = (
            self.auto_levels() if self.auto_color else app.heat_panel.levels())
        self.cursor = (app._current_selection_values()[0], app._current_crosshair_time())
        self.panels = []
        self.cards = []
        self.readouts = []
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 14)
        bar = QtWidgets.QHBoxLayout()
        root.addLayout(bar)
        bar.addWidget(QtWidgets.QLabel(self.text("compare_layout")))
        self.layout_choice = QtWidgets.QComboBox()
        n = len(datasets)
        column_choices = {2: (2, 1), 3: (2, 3), 4: (2,)}.get(n, (3, 2))
        for columns in column_choices:
            rows = (n + columns - 1) // columns
            self.layout_choice.addItem(f"{rows} × {columns}", columns)
        bar.addWidget(self.layout_choice)
        self.scale = QtWidgets.QComboBox()
        for name, mode in (("Lin", "linear"), ("Log", "log"), ("Lin-Log", "linlog")):
            self.scale.addItem(name, mode)
        self.scale.setToolTip(self.text("heat_scale_tooltip"))
        self.scale.activated.connect(lambda i: self.set_scale(self.scale.itemData(i)))
        bar.addWidget(self.scale)
        self.navigation = QtWidgets.QComboBox()
        for key in ("pick", "box", "drag"):
            self.navigation.addItem(self.text("compare_" + key), key)
        self.navigation.currentIndexChanged.connect(self.set_navigation)
        bar.addWidget(self.navigation)
        bar.addStretch()
        bar.addWidget(QtWidgets.QLabel(self.text("compare_shared")))
        bar.addStretch()
        items = [("cursor", "各样品光标读数", "Cursor readings"),
                 ("kinetics", "各样品动力学", "Kinetics at cursor"),
                 ("spectrum", "各样品光谱", "Spectra at cursor")]
        for i, ds in enumerate(datasets):
            title = f"{i+1} · {ds.name}".replace("&", "&&")
            items.append((str(i), "矩阵 · "+title, "Matrix · "+title))
        self.copy_button = CopyDataButton(self, self.lang, self.copy_table, items)
        bar.addWidget(self.copy_button)
        for key, callback in (("compare_colors", self.edit_colors),
                              ("compare_reset", self.reset_zoom)):
            button = QtWidgets.QPushButton(self.text(key))
            button.setAutoDefault(False)
            button.clicked.connect(callback)
            bar.addWidget(button)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        root.addWidget(scroll, 1)
        host = QtWidgets.QWidget()
        scroll.setWidget(host)
        host.setAutoFillBackground(False)
        scroll.viewport().setAutoFillBackground(False)
        self.grid = QtWidgets.QGridLayout(host)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(10)
        for index, ds in enumerate(datasets):
            card = QtWidgets.QWidget()
            box = QtWidgets.QVBoxLayout(card)
            box.setContentsMargins(0, 0, 0, 0)
            box.setSpacing(3)
            title = QtWidgets.QLabel()
            title.setTextFormat(QtCore.Qt.PlainText)
            title.setText(f"{index + 1}   {ds.name}")
            title.setToolTip(getattr(ds, "path", None) or ds.name)
            title.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
            font = title.font()
            font.setBold(True)
            title.setFont(font)
            box.addWidget(title)
            readout = QtWidgets.QLabel()
            box.addWidget(readout)
            panel = _ComparisonPanel(card, lang=self.lang, show_overlays=False)
            panel.setMinimumSize(348, 215)
            box.addWidget(panel, 1)
            panel.picked.connect(partial(self.pick, ds))
            panel.zoom_changed.connect(partial(self.link_zoom, panel))
            panel.plot.released.connect(self.finish_box)
            panel.scale_changed.connect(self.set_scale)
            panel.linlog_threshold_finished.connect(self.set_threshold)
            panel.linlog_edit_requested.connect(self.edit_threshold)
            panel.color_range_requested.connect(self.edit_colors)
            panel.colorbar_context_menu_requested.connect(self.edit_colors)
            panel.axis_range_requested.connect(partial(self.edit_axis, panel))
            self.panels.append(panel)
            self.cards.append(card)
            self.readouts.append(readout)
        self.layout_choice.currentIndexChanged.connect(self.arrange)
        self.arrange()
        self.render()
        area = app.screen().availableGeometry()
        self.resize(min(area.width() - 48, 1500 if n > 4 else 1200),
                    min(area.height() - 84, 640 if n == 2 else 940))

    def text(self, key):
        return ui_text(self.lang, key)

    def copy_table(self, key):
        scale = self.view.unit_scale
        unit = self.ratio or ("mOD" if scale == 1000 else "OD")
        if key.isdigit():
            ds = self.datasets[int(key)]
            return tables.matrix(ds.wavelengths, ds.times, ds.data, ds.name+" "+unit, scale)
        rows, headers, columns = [], [], []
        for i, (ds, indices) in enumerate(zip(self.datasets, self.samples), 1):
            if indices is None:
                rows.append([ds.name, None, None, None])
                continue
            wi, ti = indices
            wl, delay = ds.wavelengths[wi], ds.times[ti]
            if key == "cursor":
                rows.append([ds.name, wl, delay, ds.data[wi, ti]*scale])
            elif key == "kinetics":
                headers.extend(["delay_ps", f"{i} {ds.name} @ {wl:g} nm ({unit})"])
                columns.extend([ds.times, ds.data[wi]*scale])
            else:
                headers.extend(["wavelength_nm", f"{i} {ds.name} @ {delay:g} ps ({unit})"])
                columns.extend([ds.wavelengths, ds.data[:, ti]*scale])
        if key == "cursor":
            return ["name", "wavelength_nm", "delay_ps", unit], rows
        return headers, zip_longest(*columns)

    def arrange(self):
        cols = self.layout_choice.currentData()
        for card in self.cards:
            self.grid.removeWidget(card)
        for i, card in enumerate(self.cards):
            self.grid.addWidget(card, *divmod(i, cols))
        for k in range(3):
            self.grid.setColumnStretch(k, int(k < cols))
            self.grid.setRowStretch(k, int(k * cols < len(self.cards)))

    def set_navigation(self):
        mode = self.navigation.currentData()
        for panel in self.panels:
            panel._set_navigation_mode(None if mode == "pick" else mode)

    def finish_box(self):
        if self.navigation.currentData() == "box":
            self.navigation.setCurrentIndex(0)

    def auto_levels(self):
        bounds = []
        for ds in self.datasets:
            finite = ds.data[np.isfinite(ds.data)]
            if finite.size:
                bounds.extend((finite.min(), finite.max()))
        return resolve_color_levels(np.asarray(bounds) * self.view.unit_scale)[0]

    def render(self):
        # All panels use the union so non-overlapping measurements stay visible.
        self.ranges.bl_xlim = (min(ds.wavelengths.min() for ds in self.datasets),
                               max(ds.wavelengths.max() for ds in self.datasets))
        times = np.concatenate([ds.times for ds in self.datasets])
        if self.view.heatmap_time_scale == "log":
            positive = times[times > 0]
            if positive.size and positive.min() < positive.max():
                times = positive
            else:
                self.view.heatmap_time_scale = "linear"
        self.ranges.tr_xlim = (float(times.min()), float(times.max()))
        self.scale.setCurrentIndex(self.scale.findData(self.view.heatmap_time_scale))
        for ds, panel in zip(self.datasets, self.panels):
            state = AppState(lang=self.lang, view=self.view, ranges=self.ranges,
                             data=DataState(dataset=ds))
            panel.render(ds, state, self.spec)
        self.move_cursor(*self.cursor)

    def set_scale(self, scale):
        self.view.heatmap_time_scale = scale
        self.render()

    def set_threshold(self, value):
        self.view.linlog_threshold_ps = value
        self.render()

    def edit_threshold(self):
        from .linlog_range import LinLogRangeDialog

        panel = self.panels[0]
        x, times = panel.physical_limits()
        dialog = LinLogRangeDialog(self, self.view.linlog_threshold_ps, *times, lang=self.lang)
        if dialog.exec() == QtWidgets.QDialog.Accepted:
            self.set_threshold(dialog.threshold_value())
            _, y = panel._map_time_range(dialog.range_values(), self.ranges.tr_xlim)
            self.link_zoom(None, (x, y))
        dialog.deleteLater()

    def pick(self, ds, wi, ti):
        self.move_cursor(float(ds.wavelengths[wi]), float(ds.times[ti]))

    def move_cursor(self, wl, delay):
        self.cursor = (wl, delay)
        self.samples = []
        for ds, panel, label in zip(self.datasets, self.panels, self.readouts):
            if not (ds.wavelengths[0] <= wl <= ds.wavelengths[-1]
                    and ds.times[0] <= delay <= ds.times[-1]):
                panel.update_crosshair(None, None)
                self.samples.append(None)
                label.setText(self.text("compare_missing"))
                continue
            wi = int(np.argmin(np.abs(ds.wavelengths - wl)))
            ti = int(np.argmin(np.abs(ds.times - delay)))
            self.samples.append((wi, ti))
            panel.update_crosshair(wi, ti)
            value = ds.data[wi, ti] * self.view.unit_scale
            unit = self.ratio or ("mOD" if self.view.unit_scale == 1000 else "OD")
            signal = f"{value:.5g} {unit}" if np.isfinite(value) else "—"
            label.setText(f"{ds.wavelengths[wi]:.6g} nm  ·  {ds.times[ti]:.5g} ps  ·  ΔA {signal}")

    def link_zoom(self, source, limits):
        for panel in self.panels:
            if panel is not source:
                panel.set_linked_zoom(limits)

    def reset_zoom(self):
        self.link_zoom(None, None)

    def edit_axis(self, panel, axis):
        x, t = panel.physical_limits()
        is_x = axis == "x"
        bounds = self.parent()._ask_range("λ (nm)" if is_x else "t (ps)",
                                          x if is_x else t, parent=self)
        if bounds is None:
            return
        x, t = (bounds, t) if is_x else (x, bounds)
        _, y = panel._map_time_range(t, self.ranges.tr_xlim)
        self.link_zoom(None, (x, y))

    def edit_colors(self):
        values = np.concatenate([p.image_values().ravel() for p in self.panels])
        dlg = ColorbarRangeDialog(self, values, self.ranges.vmin, self.ranges.vmax,
                                  unit_scale=self.view.unit_scale, lang=self.lang,
                                  center_zero=self.ranges.color_center_zero,
                                  is_auto=self.auto_color, quantity=self.ratio)
        if dlg.exec() == QtWidgets.QDialog.Accepted:
            low, high, self.auto_color = dlg.result_range()
            if self.auto_color:
                low, high = self.auto_levels()
            self.set_colors(low, high, dlg.is_center_zero())
        dlg.deleteLater()

    def set_colors(self, low, high, center):
        self.ranges.vmin, self.ranges.vmax = low, high
        self.ranges.color_center_zero = center
        for panel in self.panels:
            panel.set_color_levels(low, high, center)
