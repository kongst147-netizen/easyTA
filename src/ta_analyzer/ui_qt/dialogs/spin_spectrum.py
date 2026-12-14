"""Per-wavelength fit diagnostics for the paired kinetics dialog."""
from dataclasses import replace

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtWidgets

from ...core.data import Dataset
from ..panels.heat import HeatPanel
from ..state import AppState, RangeState
from ..plotting import apply_plot_style, set_axis_label
from .analysis_plot import PlotActions


class SpectralResults(QtWidgets.QWidget):
    def __init__(self, dialog, pages):
        super().__init__()
        self.dialog = dialog
        self.key = dialog.key
        self.pages = pages
        self.table = QtWidgets.QTableWidget()
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.cellDoubleClicked.connect(self.inspect)
        body = QtWidgets.QVBoxLayout(self)
        hint = QtWidgets.QLabel(self.key("inspect"))
        hint.setWordWrap(True)
        body.addWidget(hint)
        body.addWidget(self.table)
        self.map = HeatPanel(dialog, lang=dialog.source._lang, show_overlays=False)
        self.map.picked.connect(self.map_picked)
        pages.addTab(self, self.key("rows"))
        pages.addTab(self.map, self.key("map"))
        PlotActions(self.map.plot, dialog.source.app, "residual_map", lambda: dialog.copy_table("residuals"))
        self.trends = QtWidgets.QWidget()
        grid = QtWidgets.QGridLayout(self.trends)
        grid.setContentsMargins(0, 0, 0, 0)
        self.charts = []
        self.trend_data = {}
        for i, name in enumerate(("lifetimes", "amplitudes", "contrast")):
            chart = pg.PlotWidget()
            apply_plot_style(chart, dialog.colors, boxed=dialog.colors["boxed"])
            chart.getAxis("left").enableAutoSIPrefix(False)
            chart.getAxis("bottom").enableAutoSIPrefix(False)
            set_axis_label(chart.getPlotItem(), "bottom", "nm", dialog.colors)
            legend = chart.addLegend(offset=(-8, 6), brush=dialog.colors["legend_bg"])
            legend.setLabelTextColor(dialog.colors["text"])
            grid.addWidget(chart, 0 if i == 0 else 1, int(i == 2), 1, 2 if i == 0 else 1)
            PlotActions(chart, dialog.source.app, name, lambda j=i: self.trend_table(j),
                        click=self.pick_wavelength)
            self.charts.append(chart)
        pages.addTab(self.trends, dialog.source.t("波长依赖", "Spectral trends"))
        self.reset()

    def trend_table(self, index):
        if index not in self.trend_data:
            return None
        labels, columns = self.trend_data[index]
        return labels, zip(*columns)

    def pick_wavelength(self, x, extend):
        if self.dialog.series:
            self.inspect(int(np.argmin(abs(np.asarray(self.dialog.series["wavelengths"])-x))), 0)

    def render_trends(self, series, wl):
        d = self.dialog
        t = d.source.t
        fits = dict(zip(series["wavelengths"], series["results"]))
        results = [fits.get(w) for w in wl]
        count = len(next(f for f in results if f)["taus"])
        label = series["traces"][0]["label"]
        for i, (title, field, tag) in enumerate((
                (t("寿命 · 点击查看动力学", "Lifetimes · click to inspect"), "taus", "τ"),
                (t("分量振幅", "Amplitudes"), "amplitudes", "A"),
                (t("模型参考时刻的偏振", "Contrast at model reference"), None, label))):
            chart = self.charts[i]
            chart.clear()
            chart.setTitle(title, color=d.colors["text"], size="10pt")
            set_axis_label(chart.getPlotItem(), "left", "ps" if i == 0 else label, d.colors)
            headers = ["wavelength_nm"]
            cols = [wl]
            for j in range(count if field else 1):
                y = np.array([(f[field][j] if field else sum(f["amplitudes"])+f["offset"])
                              if f else np.nan for f in results])
                color = d.colors["palette"][j]
                name = f"{tag}{j+1}" if field else label
                chart.plot(wl, y, name=name, pen=pg.mkPen(color, width=1.6), connect="finite",
                           symbol="o", symbolSize=5, symbolBrush=color)
                headers.append(name+("_ps" if i == 0 else ""))
                cols.append(y)
                if not i:
                    se = np.array([f["errors"][j] if f else np.nan for f in results])
                    valid = np.isfinite(se)
                    chart.addItem(pg.ErrorBarItem(x=wl[valid], y=y[valid], top=se[valid],
                                                   bottom=se[valid], pen=pg.mkPen(color)))
                    headers.append(f"SE{j+1}_ps")
                    cols.append(se)
            if i == 2:
                headers.append("reference_ps")
                cols.append([f["start"] if f else None for f in results])
            self.trend_data[i] = headers, cols
            chart.autoRange()

    def reset(self):
        self.residual_data = None
        self.pages.setCurrentIndex(0)
        self.trend_data.clear()
        for i in (1, 2, 3):
            self.pages.setTabVisible(i, False)

    def inspect(self, index, column):
        if self.dialog.series is not None and index < len(self.dialog.series["traces"]):
            self.dialog.inspect.setCurrentIndex(index)
            self.pages.setCurrentIndex(0)

    def map_picked(self, index, time_index):
        if self.dialog.series is None:
            return
        self.map.update_crosshair(index, time_index)
        row = self.indices.get(index)
        if row is not None:
            self.dialog.inspect.setCurrentIndex(row)
            self.table.selectRow(row)

    def populate(self, series):
        self.pages.setTabVisible(3, True)
        self.pages.setTabVisible(1, True)
        self.pages.setTabVisible(2, True)
        d = self.dialog
        with QtCore.QSignalBlocker(d.inspect):
            d.inspect.clear()
            for wl in series["wavelengths"]:
                d.inspect.addItem(f"{wl:g} nm")
        self.table.clear()
        titles = ["λ (nm)", "N", "RMS"]
        count = d.components.currentIndex()+1
        for i in range(1, count+1):
            titles.extend([f"τ{i}", f"SE{i}", f"A{i}"])
        titles.append("C")
        self.table.setColumnCount(len(titles))
        self.table.setHorizontalHeaderLabels(titles)
        self.table.setRowCount(len(series["results"])+len(series["excluded"]))
        for row, wl in enumerate(series["wavelengths"]+series["excluded"]):
            f = series["results"][row] if row < len(series["results"]) else None
            values = [f"{wl:g}"]
            if f is not None:
                rms = np.sqrt(np.nanmean(f["residual"]**2))
                values += [str(f["n"]), f"{rms:.4g}"]
                for tau, se, amp in zip(f["taus"], f["errors"], f["amplitudes"]):
                    values += [f"{tau:.6g}", f"{se:.4g}", f"{amp:.5g}"]
                values += [f"{f['offset']:.5g}"]
            else:
                values.append(self.key("failed"))
            for j, text in enumerate(values):
                self.table.setItem(row, j, QtWidgets.QTableWidgetItem(text))
        self.table.resizeColumnsToContents()
        t, wl = d.pair["times"], d.pair["wavelengths"]
        lo, hi = d.fit_band()
        wl = wl[(wl >= lo) & (wl <= hi)]
        self.render_trends(series, wl)
        use = (t >= d.window[0]) & (t <= d.window[1])
        matrix = np.full((len(wl), int(use.sum())), np.nan)
        by_wl = {value: i for i, value in enumerate(wl)}
        self.indices = {}
        for j, (w, f) in enumerate(zip(series["wavelengths"], series["results"])):
            i = by_wl[w]
            self.indices[i] = j
            if f is not None:
                matrix[i] = f["residual"][use]
        ds = Dataset.derived(t[use], wl, matrix, "Residuals")
        self.residual_data = ds
        ds.ratio_label = "Δ" + series["traces"][0]["label"]
        limit = max(float(np.nanmax(abs(matrix))), 1e-12)
        state = AppState(lang=d.source._lang, view=replace(
            d.source._state.view, heatmap_time_scale="linlog", unit_scale=1.,
            cmap_name="RdBu_r", show_crosshair=True),
            ranges=RangeState(vmin=-limit, vmax=limit))
        state.data.dataset = ds
        state.data.wl_idx = state.data.t_idx = 0
        self.map.render(ds, state, d.colors)
