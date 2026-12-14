"""Linked to a single Diff selection. Only Apply changes the parent dialog."""
import threading

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtWidgets

from ...core import analysis_tables as tables, spin
from .copy_data import CopyDataButton
from .analysis_plot import PlotActions, snapped
from ...core.spin_models import estimate_shift
from .spin_spectrum import SpectralResults
from ...core.ops.difference import prepare_pair
from ...core.ops.polarization import ROLES
from ..plotting import apply_plot_style, full_range, set_axis_label
from . import DialogBase


class _Signals(QtCore.QObject):
    done = QtCore.Signal(object, object)


def _compute(job, stopped):
    try:
        func, args, settings = job
        return func(*args, cancelled=stopped.is_set, **settings), None
    except InterruptedError:
        return None, "stopped"
    except (ValueError, np.linalg.LinAlgError, ArithmeticError) as exc:
        key = str(exc)
        return None, key if key in ("range", "points", "mode", "initial", "band") else "unresolved"


def _worker(job, stopped, signals):
    try:
        result = _compute(job, stopped)
    except Exception:
        result = None, "bad_fit"
    try:
        signals.done.emit(*result)
    except RuntimeError:
        pass  # The containing analysis page has closed.


class SpinAnalysisDialog(DialogBase):
    def __init__(self, parent, *, embedded=False):
        self.embedded = embedded
        self.source = parent
        self.text_for = parent.tools.tr_key
        self.params = dict(parent._applied_scales)
        self.mode = self.params.get("mode", "normal")
        self.ratio = self.mode != "normal"
        self.pair = parent._pair
        self.trace = self.fit = self.series = None
        self._cancel = None
        self._closed = False
        self.signals = _Signals()
        self.signals.done.connect(self.finish, QtCore.Qt.QueuedConnection)
        self.colors = parent._colors
        self.band = parent.tools.current_band()
        title = self.text_for("spin_title")
        selection = ("%g nm" % self.band[0] if self.band[0] == self.band[1]
                     else "%g–%g nm" % tuple(self.band))
        a, b = parent._active_scales()
        names = ROLES[self.mode]
        super().__init__(parent, title, f"{selection}    ·    X = {a:.7g} × {names[0]}"
                         f"    ·    Y = {b:.7g} × {names[1]}", minsize=(920, 660))
        self.setObjectName("spin_analysis")
        self.resize(1090, 740)
        if embedded:
            self.setWindowFlags(QtCore.Qt.Widget)
            self.setMinimumSize(0, 0)
            self.layout().setContentsMargins(0, 0, 0, 0)
            self.title_label.hide()
            self.subtitle_label.hide()
        self.timer = QtCore.QTimer(self, singleShot=True, interval=110)
        self.timer.timeout.connect(self.refresh)
        row = QtWidgets.QHBoxLayout()
        self.body_layout.addLayout(row, 1)
        row.setSpacing(22)
        self.controls = QtWidgets.QTabWidget()
        self.controls.setFixedWidth(307)
        from ..theme import PALETTES
        palette = PALETTES[parent.app.theme_mode]
        self.setStyleSheet("""
            QTabWidget::pane {border: 1px solid %(BORDER)s; background: %(PANEL_BG)s;
                              border-radius: 8px; top: 0px;}
            QTabBar::tab {color: %(MUTED)s; padding: 7px 13px; margin: 0 3px 3px 0;
                          border-radius: 6px; background: transparent;}
            QTabBar::tab:selected {color: %(ACCENT)s; font-weight: 600; background: %(PANEL_BG)s;}
            QWidget#spin_form, QWidget#spin_curves {background: %(PANEL_BG)s; border-radius: 8px;}
            QTableWidget {background: %(PANEL_BG)s; alternate-background-color: %(PLOT_BG)s;
                          gridline-color: %(BORDER)s; color: %(TEXT)s; border: none;}
            QHeaderView::section {background: %(PLOT_BG)s; color: %(TEXT)s; padding: 5px;
                                  border: 1px solid %(BORDER)s;}
        """ % palette)
        row.addWidget(self.controls)
        self.pages = QtWidgets.QTabWidget()
        row.addWidget(self.pages, 1)
        self.curve_page = QtWidgets.QWidget()
        self.curve_page.setObjectName("spin_curves")
        self.pages.addTab(self.curve_page, self.key("curves"))
        self.graphs = QtWidgets.QVBoxLayout(self.curve_page)
        self.graphs.setContentsMargins(4, 4, 4, 4)
        self.inspect = QtWidgets.QComboBox()
        self.inspect.setMinimumWidth(140)
        self.inspect.currentIndexChanged.connect(self.select_row)
        self.spectral = SpectralResults(self, self.pages)
        self.early = False
        self._controls(parent)
        self.channels = self._plot("mOD", 3)
        self.contrast = self._plot({"normal": "Δ (mOD)", "circular": "P",
                                    "linear": "r"}[self.mode], 3)
        self.residual = self._plot(self.text_for("spin_residual"), 2)
        self.residual.hide()
        for index, chart in enumerate((self.channels, self.contrast, self.residual)):
            PlotActions(chart, parent.app, ("channels", "contrast", "residual")[index],
                        lambda i=index: self.plot_data(i),
                        drag=lambda a, b, i=index: self.drag_region(i, a, b))
        self.summary = QtWidgets.QLabel()
        self.summary.setWordWrap(True)
        self.summary.setMinimumHeight(34)
        summary_row = QtWidgets.QHBoxLayout()
        summary_row.addWidget(self.summary, 1)
        summary_row.addWidget(self.inspect)
        self.graphs.addLayout(summary_row)
        key = self.text_for
        buttons = [(key("spin_cancel"), self.cancel, False),
                   (key("spin_export"), self.export, False),
                   (key("spin_apply"), self.apply, not self.ratio)]
        if self.ratio:
            buttons.append((key("spin_fit"), self.start_fit, True))
        self.add_footer_buttons(buttons)
        self.copy_button = CopyDataButton(self, parent._lang, self.copy_table, [
            ("current", "当前动力学、误差与拟合", "Current trace, errors and fit"),
            ("all", "全部波长的动力学", "All wavelength traces"),
            ("parameters", "寿命、振幅与标准误", "Lifetimes, amplitudes and SE"),
            ("residuals", "残差矩阵", "Residual matrix"),
        ], table=self.spectral.table, table_key="parameters")
        self._button_layout.insertWidget(1, self.copy_button)
        self.refresh()

    def cancel(self):
        if self.embedded:
            self.source.tasks.setCurrentIndex(0)
            self.source.discard_spectral_page()
        else:
            super().cancel()

    def drag_region(self, index, a, b):
        if self._cancel is not None or not self.trace:
            return
        lo, hi = snapped(self.trace["times"], a, b)
        if hi <= lo:
            return
        if index == 0:
            if hi >= 0:
                self.set_status(self.key("base"))
                return
            self.pre_lo.setValue(lo)
            self.pre_hi.setValue(hi)
        elif self.ratio:
            self.window_lo.setValue(lo)
            self.window_hi.setValue(hi)

    def plot_data(self, index):
        tr = self.trace
        if not tr:
            return None
        if index == 0:
            return ["delay_ps", "X_mOD", "Y_mOD"], zip(tr["times"], tr["x"]*1000, tr["y"]*1000)
        if index == 2:
            return (["delay_ps", "residual_"+tr["label"]],
                    zip(tr["times"], self.fit["residual"])) if self.fit else None
        return self.copy_table("current")

    def _label(self, text, bold=False):
        label = QtWidgets.QLabel(text)
        label.setWordWrap(True)
        if bold:
            font = label.font()
            font.setBold(True)
            label.setFont(font)
        self.left.addWidget(label)
        return label

    def _number(self, value, step=.1, low=-1e9, digits=6):
        edit = QtWidgets.QDoubleSpinBox()
        edit.setDecimals(digits)
        edit.setRange(low, 1e9)
        edit.setSingleStep(step)
        edit.setValue(float(value))
        edit.setKeyboardTracking(False)
        edit.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        return edit

    def _row(self, *items):
        row = QtWidgets.QHBoxLayout()
        for item in items:
            row.addWidget(item)
        self.left.addLayout(row)

    def _button(self, key, action):
        button = QtWidgets.QPushButton(self.text_for(key))
        button.setAutoDefault(False)
        button.clicked.connect(action)
        return button

    def key(self, key):
        return self.text_for("spin_" + key)

    def _page(self, title):
        pane = QtWidgets.QWidget()
        pane.setObjectName("spin_form")
        self.left = QtWidgets.QVBoxLayout(pane)
        self.left.setContentsMargins(10, 10, 10, 10)
        self.left.setSpacing(7)
        scroll = QtWidgets.QScrollArea()
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setWidget(pane)
        self.controls.addTab(scroll, self.key(title))

    def _controls(self, parent):
        key = self.key
        self._page("align_tab")
        t = self.pair["times"]
        self._label(key("shift"), True)
        self.shift = self._number(self.pair["t0_b_ps"], .01)
        self.shift.setObjectName("relative_t0_ps")
        self.zoom = self._button("spin_zoom", self.toggle_zoom)
        self._row(self.shift, self.zoom)
        self._label(key("rule"))
        self._label(key("onset"))
        self.onset_lo, self.onset_hi = self._number(-2.), self._number(2.)
        self._row(self.onset_lo, self.onset_hi)
        self.limit = self._number(1., low=.000001)
        self._row(QtWidgets.QLabel(key("limit")), self.limit,
                  self._button("spin_auto", self.auto_align))
        self.left.addSpacing(5)
        self._label(key("noise"), True)
        neg = t[t < 0]
        self.pre_lo = self._number(neg.min() if neg.size else -5.)
        self.pre_hi = self._number(-.5 if (neg <= -.5).sum() >= 3 or not neg.size
                                   else neg.max())
        self._row(self.pre_lo, self.pre_hi)
        self.noise = self._label("")
        self.noise.setMinimumHeight(43)
        self.floor = self._number(parent.tools.threshold.value(), .01, 0)
        self.floor.setMaximum(parent.tools.threshold.maximum())
        self.sigma = self._button("spin_sigma", self.use_sigma)
        self.sigma.setToolTip(key("sigma_tip"))
        self.window_lo = self._number(max(0., min(.5, float(t.max()) / 10)), low=0)
        self.window_hi = self._number(max(0., float(t.max())), low=0)
        self.offset = QtWidgets.QCheckBox(key("offset"))
        self.registration = None
        self.scope = QtWidgets.QComboBox()
        self.scope.addItems([key(k) for k in ("single", "shared", "independent")])
        self.components = QtWidgets.QComboBox()
        self.components.addItems([key(k) for k in ("mono", "bi", "tri")])
        self.seeds = QtWidgets.QLineEdit()
        self.seeds.setPlaceholderText(key("seed"))
        self.irf = QtWidgets.QCheckBox(key("irf"))
        self.irf_width = self._number(.15, step=.01, low=.000001)
        self.center = self._number(0., step=.01)
        self.population = self._number(0., step=1., low=0)
        wl = self.pair["wavelengths"]
        span = self.band if self.band[1] > self.band[0] else (wl.min(), wl.max())
        self.wl_lo, self.wl_hi = [self._number(v, step=1.) for v in span]
        if self.ratio:
            self._label(key("floor"))
            self._row(self.floor, self.sigma)
            self.left.addStretch()
            self._page("model_tab")
            self._label(key("scope"), True)
            self.left.addWidget(self.scope)
            self.band_label = self._label(key("wl"))
            self._row(self.wl_lo, self.wl_hi)
            self._label(key("fit_range"), True)
            self._row(self.window_lo, self.window_hi)
            self.left.addWidget(self.components)
            self.advanced = QtWidgets.QCheckBox(parent.t("高级设置 · 初值、平台与 IRF", "Advanced · seeds, offset and IRF"))
            self.left.addWidget(self.advanced)
            self.advanced.toggled.connect(self.model_controls)
            self.left.addWidget(self.seeds)
            self.left.addWidget(self.offset)
            self.left.addSpacing(5)
            self._row(self.irf, self.irf_width)
            self.center_label = QtWidgets.QLabel(key("irf_zero"))
            self.pop_label = QtWidgets.QLabel(key("pop"))
            self._row(self.center_label, self.center)
            self._row(self.pop_label, self.population)
            self.irf_tip = self._label(key("irf_tip"))
            self.model_controls()
            self.scope.currentIndexChanged.connect(self.model_controls)
            self.irf.toggled.connect(self.model_controls)
        self.left.addStretch()
        self.shift.valueChanged.connect(self.manual_shift)
        for edit in (self.shift, self.pre_lo, self.pre_hi, self.floor,
                     self.window_lo, self.window_hi, self.irf_width, self.center,
                     self.population, self.wl_lo, self.wl_hi):
            edit.valueChanged.connect(self.invalidate)
        for box in (self.offset, self.irf):
            box.toggled.connect(self.invalidate)
        for box in (self.components, self.scope):
            box.currentIndexChanged.connect(self.invalidate)
        self.seeds.textChanged.connect(self.invalidate)

    def manual_shift(self):
        self.registration = None

    def model_controls(self):
        multi = self.scope.currentIndex() != 0
        more = self.advanced.isChecked()
        for element in (self.seeds, self.offset, self.irf, self.irf_width):
            element.setVisible(more)
        for element in (self.wl_lo, self.wl_hi, self.band_label):
            element.setVisible(multi)
        enabled = self.irf.isChecked()
        self.window_lo.setMinimum(-1e9 if enabled else 0)
        self.irf_width.setEnabled(enabled)
        for widget in (self.center_label, self.center, self.pop_label, self.population,
                       self.irf_tip):
            widget.setVisible(more and enabled)

    def auto_align(self):
        try:
            registration = estimate_shift(*self.source._inputs, self.band,
                                          (self.onset_lo.value(), self.onset_hi.value()),
                                          self.limit.value())
        except ValueError:
            self.set_status(self.key("registration"))
            return False
        self.shift.setValue(registration["shift"])
        self.registration = registration
        if not self.early:
            self.toggle_zoom()
        if not self.refresh():
            return False
        self.set_status(self.key("aligned_score").format(**registration))
        return True

    def fit_band(self):
        return (self.wl_lo.value(), self.wl_hi.value())

    def settings(self):
        text = self.seeds.text().strip().replace("，", ",")
        initial = None
        if text:
            try:
                initial = [float(v) for v in text.replace(",", " ").split()]
            except ValueError:
                raise ValueError("initial") from None
        return dict(components=self.components.currentIndex()+1,
                    offset=self.offset.isChecked(), initial=initial,
                    fwhm=self.irf_width.value() if self.irf.isChecked() else 0.,
                    irf_zero=self.center.value() if self.irf.isChecked() else 0.,
                    population_ps=self.population.value() if self.irf.isChecked() else 0.)

    def _plot(self, label, stretch):
        plot = pg.PlotWidget()
        apply_plot_style(plot, self.colors, boxed=self.colors["boxed"])
        item = plot.getPlotItem()
        item.getAxis("left").setWidth(86)
        item.getAxis("left").enableAutoSIPrefix(False)
        set_axis_label(item, "left", label, self.colors)
        set_axis_label(item, "bottom", "Time (ps)", self.colors)
        item.getViewBox().setMouseEnabled(x=True, y=True)
        plot.setMinimumHeight(97)
        self.graphs.addWidget(plot, stretch)
        return plot

    def toggle_zoom(self):
        self.early = not self.early
        self.zoom.setText(self.text_for("spin_full" if self.early else "spin_zoom"))
        if self.trace:
            self.draw()

    def use_sigma(self):
        if self.trace and np.isfinite(self.trace["sigma_sum"]):
            self.floor.setValue(3000 * self.trace["sigma_sum"])

    def invalidate(self):
        self.copy_button.setEnabled(False)
        if self.fit:
            self.set_status(self.text_for("spin_notfit"))
        for plot in (self.channels, self.contrast):
            plot.clear()
        self.fit = self.trace = None
        self.series = None
        self.spectral.reset()
        self.inspect.hide()
        self.residual.hide()
        self.summary.clear()
        self.sigma.setEnabled(False)
        self.timer.start()

    def refresh(self):
        self.timer.stop()
        self.copy_button.setEnabled(False)
        self.trace = self.fit = None
        self.series = None
        self.spectral.reset()
        self.inspect.hide()
        self.residual.hide()
        self.summary.clear()
        self.noise.clear()
        self.sigma.setEnabled(False)
        for plot in (self.channels, self.contrast, self.residual):
            plot.clear()
        shift = self.shift.value()
        if shift != self.pair["t0_b_ps"]:
            try:
                self.pair = prepare_pair(*self.source._inputs, t0_b_ps=shift)
            except ValueError:
                self.set_status(self.text_for("spin_no_overlap"))
                return False
        params = dict(self.params, t0_b_ps=shift, threshold_od=self.floor.value()/1000)
        self.trace_params = params
        self.baseline = (self.pre_lo.value(), self.pre_hi.value())
        self.window = (self.window_lo.value(), self.window_hi.value())
        if self.baseline[0] > self.baseline[1] or self.baseline[1] >= 0:
            self.set_status(self.text_for("spin_base"))
            return False
        preview_band = self.band
        if self.scope.currentIndex():
            lo, hi = self.fit_band()
            wl = self.pair["wavelengths"]
            options = wl[(wl >= lo) & (wl <= hi)]
            if options.size < 2:
                self.set_status(self.key("band"))
                return False
            rows = np.flatnonzero((wl >= lo) & (wl <= hi))
            for i in rows[np.argsort(abs(wl[rows]-np.mean(self.band)))]:
                if np.any(np.isfinite(self.pair["data_a"][i]) & np.isfinite(self.pair["data_b"][i])):
                    preview_band = (wl[i], wl[i])
                    break
            else:
                self.set_status(self.key("empty"))
                return False
        try:
            self.trace = spin.analyze_trace(self.pair, params, preview_band, self.baseline)
        except ValueError:
            self.set_status(self.text_for("spin_empty"))
            return False
        self.preview_band = preview_band
        self.update_copy()
        self.show_noise()
        self.draw()
        valid = np.isfinite(self.trace["value"])
        self.summary.setText(self.key("masked").format(n=int(valid.sum())))
        if self.scope.currentIndex():
            self.summary.setText(f"{preview_band[0]:g} nm · {self.summary.text()}")
        self.set_status(self.key("data_warning" if self.scope.currentIndex() else
                                 "irf_hint" if self.irf.isChecked() else
                                 "preview" if self.ratio else "mode"))
        return True

    def show_noise(self):
        trace = self.trace
        if trace["n"] < 3:
            self.noise.setText(self.text_for("spin_short").format(n=trace["n"]))
        else:
            self.noise.setText(f"σX {1000*trace['sx']:.4g}    σY {1000*trace['sy']:.4g} mOD\n"
                               f"σΔ {1000*trace['sigma_diff']:.4g} mOD    ·    N = {trace['n']}")
            self.sigma.setEnabled(trace["sigma_sum"] > 0)

    def _line(self, plot, values, index, name=None, points=False):
        color = self.colors["palette"][index]
        plot.plot(self.trace["times"], values, name=name, connect="finite",
                  pen=pg.mkPen(color, width=1.6), symbol="o" if points else None,
                  symbolSize=4, symbolBrush=color, symbolPen=None)

    def _range(self, plot, x, values):
        plot.setXRange(*full_range(x, .015), padding=0)
        plot.setYRange(*full_range(values, .1), padding=0)

    def draw(self):
        tr = self.trace
        t, x, y = tr["times"], tr["x"]*1000, tr["y"]*1000
        for plot in (self.channels, self.contrast, self.residual):
            plot.clear()
        for plot in (self.channels, self.contrast):
            if plot.getPlotItem().legend is None:
                legend = plot.addLegend(offset=(-8, 6), brush=self.colors["legend_bg"])
                legend.setLabelTextColor(self.colors["text"])
        self._line(self.channels, x, 0, "X")
        self._line(self.channels, y, 1, "Y")
        region = pg.LinearRegionItem(self.baseline, movable=False,
                                     brush=pg.mkBrush(8, 154, 125, 26), pen=None)
        region.setZValue(-5)
        self.channels.addItem(region, ignoreBounds=True)
        near = (abs(t) <= 2) if self.early else np.ones(t.shape, bool)
        if near.sum() < 2:
            near[:] = True
        self._range(self.channels, t[near], np.r_[x[near], y[near]])
        unit = 1 if self.ratio else 1000
        use = (t >= 0) if self.ratio and not self.irf.isChecked() else np.ones(t.shape, bool)
        v = np.where(use, tr["value"]*unit, np.nan)
        sigma = tr["error"]*unit
        ok = np.isfinite(v) & np.isfinite(sigma)
        if ok.any():
            self.contrast.addItem(pg.ErrorBarItem(
                x=t[ok], y=v[ok], top=sigma[ok], bottom=sigma[ok],
                pen=pg.mkPen(self.colors["palette"][0], width=1)))
        self._line(self.contrast, v, 0, tr["label"], points=True)
        if self.ratio:
            for pos in self.window:
                self.contrast.addLine(x=pos, pen=pg.mkPen(self.colors["text"],
                                      style=QtCore.Qt.DashLine, width=1))
        visible = use & (t >= self.window[0]) & (t <= self.window[1]) if self.ratio else use
        if visible.sum() < 2:
            visible = use if use.sum() >= 2 else np.ones(t.shape, bool)
        self._range(self.contrast, t[visible], v[visible])
        if self.fit:
            self._line(self.contrast, self.fit["fitted"], 1, self.text_for("spin_fitline"))
            self.residual.show()
            self.residual.addLine(y=0, pen=pg.mkPen(self.colors["text"]))
            self._line(self.residual, self.fit["residual"], 2, points=True)
            self._range(self.residual, t[visible], self.fit["residual"])

    def _job(self):
        if not self.refresh():
            return None
        if not all(self.source._active_scales()):
            self.set_status(self.key("zero"))
            return None
        try:
            settings = self.settings()
        except ValueError:
            self.set_status(self.key("initial"))
            return None
        if self.scope.currentIndex():
            settings["independent"] = self.scope.currentIndex() == 2
            return (spin.fit_spectral,
                    (self.pair, self.trace_params, self.fit_band(), self.baseline, self.window),
                    settings)
        return spin.fit_joint, (self.trace, self.window), settings

    def fit_now(self):
        """Synchronous entry for callers outside the interactive button handler."""
        job = self._job()
        return self.finish(*_compute(job, threading.Event())) if job else False

    def start_fit(self):
        if self._cancel is not None:
            self._cancel.set()
            return
        job = self._job()
        if not job:
            return
        self._cancel = threading.Event()
        self.copy_button.setEnabled(False)
        self.controls.setEnabled(False)
        self.set_status(self.key("busy"))
        for name in ("apply", "export"):
            self.footer_buttons[self.key(name)].setEnabled(False)
        self.footer_buttons[self.key("fit")].setText(self.key("stop"))
        threading.Thread(target=_worker, args=(job, self._cancel, self.signals),
                         name="PolarizationFit", daemon=True).start()

    @QtCore.Slot(object, object)
    def finish(self, result, error):
        if self._closed:
            return False
        if self._cancel is not None:
            if self._cancel.is_set():
                error = "stopped"
            self._cancel = None
            self.controls.setEnabled(True)
            for name in ("apply", "export"):
                self.footer_buttons[self.key(name)].setEnabled(True)
            self.footer_buttons[self.key("fit")].setText(self.key("fit"))
        if error:
            self.update_copy()
            self.set_status(self.key(error))
            return False
        if self.scope.currentIndex():
            self.series = result
            self.spectral.populate(result)
            self.inspect.show()
            nearest = min((i for i, f in enumerate(result["results"]) if f is not None),
                          key=lambda i: abs(result["wavelengths"][i]-self.preview_band[0]))
            with QtCore.QSignalBlocker(self.inspect):
                self.inspect.setCurrentIndex(nearest)
            self.select_row(nearest)
            if self.embedded:
                self.pages.setCurrentIndex(3)
        else:
            self.fit = result
            self.show_result()
        return True

    def select_row(self, index):
        if self.series is None or index < 0:
            return
        self.trace = self.series["traces"][index]
        self.fit = self.series["results"][index]
        self.spectral.table.selectRow(index)
        self.show_noise()
        self.show_result()

    def show_result(self):
        self.update_copy()
        f = self.fit
        self.residual.setVisible(bool(f))
        self.draw()
        if not f:
            self.summary.setText(self.key("failed"))
            self.set_status(self.key("unresolved"))
            return
        stats = self.key("stats").format(
            n=f["n"], weight=self.key("weighted" if f["weighted"] else "equal"))
        lifetimes = "    ·    ".join(f"τ{i} = {v:.5g} ± {s:.3g} ps"
                                    for i, (v, s) in enumerate(zip(f["taus"], f["errors"]), 1))
        amplitudes = ", ".join(f"{a:.4g}" for a in f["amplitudes"])
        self.summary.setText(f"{lifetimes}\nA = {amplitudes}   ·   C = {f['offset']:.4g}   ·   {stats}")
        status = []
        if self.series:
            rows = self.series["results"]
            failed = len(self.series["excluded"]) + rows.count(None)
            status.extend([self.scope.currentText(), self.key("total").format(n=len(rows)-rows.count(None))])
            if failed:
                status.append(self.key("excluded").format(n=failed))
        if f["weak"]:
            status.append(self.key("weak"))
        self.set_status(" · ".join(status) or self.key("irf_hint" if self.irf.isChecked() else "preview"))

    def update_copy(self):
        self.copy_button.setEnabled(self.trace is not None and self._cancel is None)
        self.copy_button.choices["parameters"].setEnabled(bool(self.fit or self.series))
        for key in ("all", "residuals"):
            self.copy_button.choices[key].setEnabled(self.series is not None)

    def copy_table(self, key):
        if self.trace is None or self._cancel is not None:
            return None
        if key == "parameters":
            return tables.spin_parameters(self.series, self.fit, self.preview_band)
        if key == "residuals":
            ds = self.spectral.residual_data
            return tables.matrix(ds.wavelengths, ds.times, ds.data, ds.ratio_label) if ds else None
        return tables.spin_curves(self.trace, self.fit, self.series if key == "all" else None)

    def export(self):
        if self.scope.currentIndex() and not self.series:
            self.set_status(self.key("notfit"))
            return
        if not self.trace and not self.refresh():
            return
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, self.text_for("spin_export"), "paired-kinetics.csv", "CSV (*.csv)")
        if not path:
            return
        if not path.lower().endswith(".csv"):
            path += ".csv"
        try:
            spin.write_trace(path, self.trace, self.fit, self.metadata(), series=self.series)
        except (OSError, ValueError) as exc:
            self.set_status(str(exc))
            return
        self.set_status(self.text_for("spin_saved"))

    def metadata(self):
        return dict(sources=[ds.name for ds in self.source._inputs],
                    channels=ROLES[self.mode], band_nm=list(self.band),
                    scales=self.source._active_scales(), t0_b_ps=self.shift.value(),
                    baseline_ps=self.baseline, cutoff_mOD=self.floor.value(),
                    window_ps=self.window, fit_offset=self.offset.isChecked(),
                    registration=self.registration,
                    fit_band_nm=self.fit_band() if self.series else None,
                    options=self.settings() if self.fit or self.series else None,
                    model=("IRF convolved X,Y (Gaussian FWHM in ps), then contrast"
                           if self.irf.isChecked() else "q = C + sum(Ai exp(-(t-t1)/tau_i)), ps")
                    if self.fit or self.series else None)

    def apply(self):
        if not self.trace and not self.refresh():
            return
        record = (spin.spectral_record(self.series, self.metadata()) if self.series
                  else spin.analysis_record(self.trace, self.fit, self.metadata()))
        if self.scope.currentIndex() and not self.series:
            record["preview_band_nm"] = list(self.preview_band)
        self.source.apply_analysis(self.pair, record)
        if self.fit and not self.series:
            view = self.source.overview
            for widget, value in zip(view.bounds, self.window):
                with QtCore.QSignalBlocker(widget):
                    widget.setMinimum(min(0., value))
                    widget.setValue(value)
            with QtCore.QSignalBlocker(view.components):
                view.components.setCurrentIndex(len(self.fit["taus"])-1)
            view.trace, view.fit = self.trace, self.fit
            view.draw()
        if self.embedded:
            self.source.tasks.setCurrentIndex(0)
        else:
            self.cancel()

    def _cleanup(self):
        self._closed = True
        if self._cancel is not None:
            self._cancel.set()
        self.timer.stop()
        super()._cleanup()
