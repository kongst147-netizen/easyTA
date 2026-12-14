"""Power series plots and per-acquisition results."""
import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtWidgets as Q

from ...core import power
from ...core.analysis_tables import power_fit_curve
from .analysis_plot import PlotActions, time_value
from ..plotting import (apply_plot_style, apply_time_axis, linlog_inverse,
                        set_axis_label, transform_time_axes)


def fmt(value):
    if value is None:
        return "—"
    return f"{value:.6g}" if isinstance(value, (int, float)) else str(value)


class PowerResults(Q.QTabWidget):
    picked = QtCore.Signal(str, float, bool)

    def __init__(self, spec, tr):
        super().__init__()
        self.spec, self.t = spec, tr
        self.time_scale = "linlog"
        graph = Q.QWidget()
        layout = Q.QGridLayout(graph)
        self.grid = layout
        self.cross = False
        layout.setContentsMargins(0, 4, 0, 0)
        self.plots = []
        for i, title in enumerate((tr("动力学", "Kinetics"), tr("光谱", "Spectra"),
                                   tr("功率依赖", "Power dependence"),
                                   tr("归一化动力学", "Normalized kinetics"))):
            plot = pg.PlotWidget()
            apply_plot_style(plot, spec, boxed=spec["boxed"])
            plot.setTitle(title, color=spec["text"], size="10pt")
            for axis in ("left", "bottom"):
                plot.getAxis(axis).enableAutoSIPrefix(False)
            plot.setMinimumSize(200, 165)
            pos = (0, 2, 3, 1)[i]
            layout.addWidget(plot, pos//2, pos%2)
            self.plots.append(plot)
            if i in (0, 3):
                plot.sigXRangeChanged.connect(
                    lambda _, bounds, item=plot.getPlotItem():
                    apply_time_axis(item, *bounds, self.time_scale, self.spec))
        self.diagnostics = []
        for title in [tr("拟合残差", "Fit residuals"), tr("平均激子数", "Mean exciton number")]:
            plot = pg.PlotWidget(graph)
            apply_plot_style(plot, spec, boxed=spec["boxed"])
            plot.setTitle(title, color=spec["text"], size="10pt")
            plot.hide()
            self.diagnostics.append(plot)
        self.addTab(graph, tr("四图联动", "Plots"))
        self.table = Q.QTableWidget()
        self.table.setEditTriggers(Q.QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(Q.QAbstractItemView.SelectRows)
        self.addTab(self.table, tr("信号、残差与激发密度", "Signal, residuals & excitation"))

    def change_layout(self, cross):
        self.cross = cross
        for plot in self.plots+self.diagnostics:
            self.grid.removeWidget(plot)
            plot.hide()
        if cross:
            self.grid.addWidget(self.plots[2], 0, 0, 2, 1)
            self.plots[2].show()
            for i, plot in enumerate(self.diagnostics):
                self.grid.addWidget(plot, i, 1)
                plot.show()
        else:
            for i, plot in enumerate(self.plots):
                pos = (0, 2, 3, 1)[i]
                self.grid.addWidget(plot, pos//2, pos%2)
                plot.show()
        self.grid.setColumnStretch(0, 3 if cross else 2)
        self.grid.setColumnStretch(1, 2)

    def bind(self, dialog):
        def options(menu, key):
            box = dialog.fields[key]
            for i in range(box.count()):
                action = menu.addAction(box.itemText(i))
                action.setCheckable(True)
                action.setChecked(i == box.currentIndex())
                action.triggered.connect(lambda checked=False, row=i: box.setCurrentIndex(row))
            if key == "model":
                menu.addAction(self.t("开始拟合", "Fit"), dialog.run_fit)

        for i, key in enumerate(("kinetics", "spectrum", "groups", "normalized")):
            is_band = i == 1
            which = "band" if is_band else "window"
            convert = (lambda x: x) if is_band else lambda x: time_value(x, self.time_scale)
            extra = ("norm", None, "model", "norm")[i]
            PlotActions(self.plots[i], dialog.app, key, lambda k=key: dialog.copy_table(k),
                        drag=(lambda a, b, k=which, f=convert: dialog.select_window(k, f(a), f(b))) if i != 2 else None,
                        click=(lambda x, shift, k=which, f=convert: self.picked.emit(k, f(x), shift)) if i != 2 else None,
                        extras=(lambda menu, k=extra: options(menu, k)) if extra else None)
        for plot, key in zip(self.diagnostics, ("residual", "mean_N")):
            PlotActions(plot, dialog.app, key, lambda k=key: self.diagnostic_table(dialog, k))

    def diagnostic_table(self, dialog, key):
        table = dialog.copy_table("groups")
        if not table:
            return None
        headers, rows = table
        idx = next(i for i, name in enumerate(headers) if name.startswith(key))
        return [headers[0], headers[idx]], ([r[0], r[idx]] for r in rows if r[idx] is not None)

    def reset(self):
        self.table.setRowCount(0)
        for plot in self.plots+self.diagnostics:
            plot.clear()

    def labels(self, plot, x, y):
        set_axis_label(plot.getPlotItem(), "bottom", x, self.spec)
        set_axis_label(plot.getPlotItem(), "left", y, self.spec)

    def render(self, rows, groups, traces, opts, fit, colors, issue):
        self.reset()
        kinetics, spectra, response, normalized = self.plots
        self.time_scale = opts["time_scale"]
        time = self.t("延迟 (ps)", "Delay (ps)")
        unit = "mOD·nm" if opts["method"] == "area" else "mOD"
        self.labels(kinetics, time, "ΔA (mOD)")
        self.labels(spectra, self.t("波长 (nm)", "Wavelength (nm)"), "ΔA (mOD)")
        self.labels(normalized, time, "mOD/µW" if opts["norm"] == "power" else "ΔA / ΔA(ref)")
        self.labels(response, self.t("功率计读数 (µW)", "Meter power (µW)"),
                    ("−ΔA" if opts["bleach"] else "ΔA") + " ("+unit+")")
        log = opts["log"]
        response.setLogMode(x=log, y=log)
        delays = transform_time_axes(opts["window"], self.time_scale)
        for plot, bounds in ((kinetics, delays), (normalized, delays), (spectra, opts["band"])):
            if bounds[0] != bounds[1]:
                area = pg.LinearRegionItem(bounds, movable=False, pen=None, brush=pg.mkBrush(52, 125, 235, 32))
                area.setZValue(-5)
                plot.addItem(area, ignoreBounds=True)
            for pos in set(bounds):
                pen = pg.mkPen(self.spec["text"], width=1, style=QtCore.Qt.DashLine)
                plot.addItem(pg.InfiniteLine(pos=pos, pen=pen), ignoreBounds=True)

        omitted = skipped = 0
        for row in rows:
            data = traces.get(row["node"])
            p = row["power_uW"]
            if data is None or not row["visible"]:
                continue
            color = colors[p]
            pen = pg.mkPen(color, width=1.6)
            t = transform_time_axes(data["times"], self.time_scale)
            kinetics.plot(t, data["trace"]*1000, pen=pen, connect="finite")
            spectra.plot(data["wavelengths"], data["spectrum"]*1000, pen=pen, connect="finite")
            scaled = power.normalize(data["trace"], data["times"], opts["norm"], opts["ref"], p)
            if scaled is None:
                skipped += 1
            else:
                if opts["norm"] == "power":
                    scaled = scaled*1000
                normalized.plot(t, scaled, pen=pen, connect="finite")
            if p is None:
                continue
            y = row["signal"]*1000
            if log and (p <= 0 or y <= 0):
                omitted += 1
                continue
            response.plot([p], [y], pen=None, symbol="o" if row["used"] else "x",
                          symbolSize=7, symbolBrush=None, symbolPen=pen)

        # Aggregates always include hidden acquisitions, just like the fit.
        for g in groups:
            x, y = g["power_uW"], g["mean"]*1000
            if log and (x <= 0 or y <= 0):
                continue
            pen = pg.mkPen(colors[x], width=1.5)
            if g["sd"] is not None:
                dy = 1000*g["sd"]
                if not log or y-dy > 0:
                    response.plot([x, x], [y-dy, y+dy], pen=pen)
            response.plot([x], [y], pen=None, symbol="d", symbolSize=10,
                          symbolBrush=colors[x], symbolPen=pen)
        if fit:
            xs, ys = power_fit_curve(fit, log)
            if log:
                ys[ys <= 0] = np.nan
            response.plot(xs, ys, pen=pg.mkPen(self.spec["text"], width=1.8), connect="finite")
        if self.cross:
            residual, occupancy = self.diagnostics
            self.labels(residual, "µW", unit)
            self.labels(occupancy, "µW", "⟨N⟩")
            use = {r["power_uW"]: r.get("mean_N") for r in rows if r["used"] and r.get("mean_N") is not None}
            residual.addLine(y=0., pen=pg.mkPen(self.spec["text"], style=QtCore.Qt.DashLine))
            if fit:
                residual.plot(fit["powers_uW"], np.array(fit["residual"])*1000,
                              pen=None, symbol="o", symbolBrush=self.spec["palette"][1])
            if use:
                occupancy.plot(list(use), list(use.values()), pen=pg.mkPen(self.spec["palette"][0], width=2),
                               symbol="o", symbolBrush=self.spec["palette"][0])
            for chart, empty, title, hint in (
                    (residual, not fit, self.t("拟合残差", "Fit residuals"), self.t("拟合后显示残差", "Fit to view residuals")),
                    (occupancy, not use, self.t("平均激子数", "Mean exciton number"),
                     self.t("输入或拟合 σ 后显示 ⟨N⟩", "Enter or fit σ to view ⟨N⟩"))):
                chart.setTitle(hint if empty else title, color=self.spec["text"], size="10pt")
                chart.autoRange()
        for plot in self.plots:
            plot.autoRange()
        for plot in (kinetics, normalized):
            apply_time_axis(plot.getPlotItem(), *plot.viewRange()[0], self.time_scale, self.spec)
        self.details(rows, unit, issue)
        return omitted, skipped

    def details(self, rows, unit, issue):
        t = self.t
        cols = [("power_uW", "µW"), ("repeat", t("重复", "Rep.")),
                ("signal", unit), ("count", t("有效点", "Points")), ("n", "n"),
                ("mean", t("均值", "Mean")), ("sd", "SD"),
                ("fit", t("拟合", "Fit")), ("residual", t("残差", "Residual")),
                ("pulse_nJ", "nJ"), ("fluence_uJ_cm2", "µJ/cm²"),
                ("photons_cm2", "photons/cm²"), ("mean_N", "⟨N⟩"),
                ("p0", "P(0)"), ("p1", "P(1)"), ("p2", "P(2)"), ("p_ge2", "P(≥2)"),
                ("actual_nm", "nm"), ("actual_ps", "ps"), ("issue", t("提示", "Note")),
                ("name", t("文件", "File"))]
        table = self.table
        table.setColumnCount(len(cols))
        table.setHorizontalHeaderLabels([label for _, label in cols])
        table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for j, (key, _) in enumerate(cols):
                value = row.get(key)
                if key == "issue":
                    value = issue(value) if value else ""
                elif value is not None and key in ("signal", "mean", "sd", "fit", "residual"):
                    value *= 1000
                elif isinstance(value, list):
                    value = " – ".join(dict.fromkeys(map(fmt, value)))
                item = Q.QTableWidgetItem(fmt(value))
                table.setItem(i, j, item)
        table.resizeColumnsToContents()
