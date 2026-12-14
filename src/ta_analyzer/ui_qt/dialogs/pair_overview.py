"""Four linked physical-coordinate views for a pair of TA channels."""
import threading
import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtWidgets as Q

from ...core import spin
from ...core.ops import polarization as pol
from ...core.ops.difference import prepare_pair
from ...core.spin_models import estimate_shift
from ..plotting import apply_plot_style, apply_time_axis, set_axis_label, transform_time_axes
from .analysis_plot import PlotActions, snapped, time_value
from .difference_tools import GainEdit


class PairOverview(Q.QWidget):
    def __init__(self, dialog):
        super().__init__()
        self.d = d = dialog
        self.t = t = d.t
        self.trace = self.fit = self.signature = self.worker = self.registration = None
        self.tables = {}
        self.spec = d._colors
        layout = Q.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        bar = Q.QHBoxLayout()
        layout.addLayout(bar)
        self.gain_label = Q.QLabel()
        self.gain = GainEdit("1")
        self.gain.setFixedWidth(84)
        self.gain.setToolTip(t("滚轮或方向键微调第二通道", "Wheel or arrow keys adjust the second channel"))
        self.gain.textChanged.connect(d.scale_b_edit.setText)
        d.scale_b_edit.textChanged.connect(self.gain.setText)
        d.tools.step.currentTextChanged.connect(lambda text: setattr(self.gain, "step", float(text)))
        self.auto = Q.QCheckBox(t("自动 3σ", "Auto 3σ"))
        self.auto.setChecked(True)
        self.auto.toggled.connect(d.tools.schedule)
        self.auto.setToolTip(t("用所选波段的负延迟估计分母噪声。取消勾选可手动设阈值。",
                               "Estimate denominator noise at negative delays. Uncheck for a manual cutoff."))
        self.cutoff = Q.QDoubleSpinBox()
        self.cutoff.setRange(0, 1e6)
        self.cutoff.setDecimals(6)
        self.cutoff.setSingleStep(.01)
        self.cutoff.setSuffix(" mOD")
        self.cutoff.setFixedWidth(145)
        self.cutoff.valueChanged.connect(d.tools.threshold.setValue)
        d.tools.threshold.valueChanged.connect(self.manual_threshold)
        self.align = self.button(t("对齐 T₀", "Align T₀"), self.auto_align)
        self.calibrate = self.button(t("校准 B", "Calibrate B"), self.calibrate_tail)
        self.calibrate.setToolTip(t("在左上图拖选已知两通道相等的延迟区间，然后校准。", "Drag over a known common tail in the top left plot, then calibrate."))
        self.scale = Q.QComboBox()
        self.scale.addItems(["Lin-Log", "Lin"])
        self.scale.currentIndexChanged.connect(self.draw)
        for w in (self.gain_label, self.gain, self.align, self.calibrate, self.auto, self.cutoff):
            bar.addWidget(w)
        bar.addStretch()
        interval = Q.QPushButton(d.tools.profile_menu.text())
        interval.setAutoDefault(False)
        interval.setMenu(d.tools.profile_menu.menu())
        bar.addWidget(interval)
        bar.addWidget(self.scale)
        self.info = Q.QLabel()
        self.info.setTextFormat(QtCore.Qt.PlainText)
        self.info.setSizePolicy(Q.QSizePolicy.Ignored, Q.QSizePolicy.Preferred)
        layout.addWidget(self.info)
        grid = Q.QGridLayout()
        grid.setSpacing(8)
        layout.addLayout(grid, 1)
        self.plots = []
        for i, name in enumerate(("channels", "difference", "contrast", "spectrum", "residual")):
            plot = pg.PlotWidget()
            apply_plot_style(plot, self.spec, boxed=self.spec["boxed"])
            plot.setMinimumSize(220, 88 if i == 4 else 120)
            for axis in ("left", "bottom"):
                plot.getAxis(axis).enableAutoSIPrefix(False)
            if i != 3:
                plot.sigXRangeChanged.connect(lambda _, limits, p=plot:
                    apply_time_axis(p.getPlotItem(), *limits, self.time_scale(), self.spec))
            if i in (0, 3):
                legend = plot.addLegend(offset=(-7, 5), brush=self.spec["legend_bg"])
                legend.setLabelTextColor(self.spec["text"])
            PlotActions(plot, d.app, name, lambda j=i: self.data(j),
                        drag=lambda a, b, j=i: self.select(j, a, b),
                        click=lambda x, extend, j=i: self.pick(j, x, extend))
            self.plots.append(plot)
        grid.addWidget(self.plots[0], 0, 0)
        grid.addWidget(self.plots[1], 0, 1)
        grid.addWidget(self.plots[2], 1, 0)
        grid.addWidget(self.plots[3], 1, 1, 2, 1)
        grid.addWidget(self.plots[4], 2, 0)
        grid.setRowStretch(0, 4)
        grid.setRowStretch(1, 3)
        grid.setRowStretch(2, 1)
        self.plots[4].hide()
        self.fit_bar = Q.QWidget()
        controls = Q.QHBoxLayout(self.fit_bar)
        controls.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.fit_bar)
        self.summary = Q.QLabel()
        self.summary.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.summary.setWordWrap(True)
        controls.addWidget(self.summary, 1)
        self.components = Q.QComboBox()
        for name in ("mono", "bi", "tri"):
            self.components.addItem(d.tools.tr_key("spin_"+name))
        self.components.currentIndexChanged.connect(self.invalidate_fit)
        controls.addWidget(self.components)
        controls.addWidget(Q.QLabel(t("拟合 (ps)", "Fit (ps)")))
        self.bounds = []
        end = max(d._times)
        for val in (max(0., min(.5, end/10)), max(0., end)):
            box = Q.QDoubleSpinBox()
            box.setDecimals(5)
            box.setRange(0., 1.e9)
            box.setValue(float(val))
            box.setButtonSymbols(Q.QAbstractSpinBox.NoButtons)
            box.setFixedWidth(100)
            box.valueChanged.connect(self.invalidate_fit)
            self.bounds.append(box)
            controls.addWidget(box)
        self.fit_button = self.button(t("开始拟合", "Fit"), self.start)
        self.fit_button.setProperty("primary", True)
        controls.addWidget(self.fit_button)
        from .spin_analysis import _Signals
        self.signals = _Signals()
        self.signals.done.connect(self.finish, QtCore.Qt.QueuedConnection)

    @staticmethod
    def button(label, handler):
        button = Q.QPushButton(label)
        button.setAutoDefault(False)
        button.clicked.connect(handler)
        return button

    def baseline(self):
        neg = self.d._times[self.d._times < 0]
        if not neg.size:
            return -5., -.5
        return float(neg.min()), -.5 if (neg <= -.5).sum() >= 3 else float(neg.max())

    def manual_threshold(self, value):
        self.auto.setChecked(False)
        with QtCore.QSignalBlocker(self.cutoff):
            self.cutoff.setValue(value)

    def estimate_noise(self, params):
        d = self.d
        if not self.auto.isChecked() or params.get("mode", "normal") == "normal":
            return
        try:
            tr = spin.analyze_trace(d._pair, params, d.tools.current_band(), self.baseline())
        except ValueError:
            return
        floor = 3000*tr["sigma_sum"] if np.isfinite(tr["sigma_sum"]) else 0.
        with QtCore.QSignalBlocker(d.tools.threshold):
            d.tools.threshold.setValue(float(floor))
        if params.get("output") in pol.RATIOS:
            params["threshold_od"] = d.tools.threshold.value()/1000

    def time_scale(self):
        return "linear" if self.scale.currentIndex() else "linlog"

    def physical(self, x):
        return time_value(x, self.time_scale())

    def pick(self, index, x, extend):
        d = self.d
        state = d._state.data
        if index == 3:
            if extend:
                self.select(3, d.tools.current_band()[0], x)
                return
            d.tools.intervals["wl"] = None
            state.wl_idx = int(np.argmin(abs(d._wavelengths-x)))
        else:
            d.tools.intervals["t"] = None
            state.t_idx = int(np.argmin(abs(d._times-self.physical(x))))
        for panel in d._maps:
            panel.update_crosshair(state.wl_idx, state.t_idx)
        d.update_difference(quiet=True)

    def select(self, index, a, b):
        d = self.d
        if index == 3:
            d.tools.intervals["wl"] = tuple(snapped(d._wavelengths, a, b))
        else:
            lo, hi = snapped(d._times, self.physical(a), self.physical(b))
            if hi <= lo:
                return
            if index == 0:
                d.tools.set_region((*d.tools.current_band(), lo, hi))
            elif index == 1:
                d.tools.intervals["t"] = (lo, hi)
            elif hi > 0:
                self.bounds[0].setValue(max(0., lo))
                self.bounds[1].setValue(hi)
                return
        d.update_difference(quiet=True)

    def calibrate_tail(self):
        d = self.d
        if not d.tools.region:
            d.set_status(self.t("请先在左上图拖选长尾区间。", "Drag a tail interval on the top left first."))
            return
        d.tools.set_region((*d.tools.current_band(), *d.tools.region[2:]))
        d.tools.calibrate()

    def auto_align(self):
        d = self.d
        try:
            reg = estimate_shift(*d._inputs, d.tools.current_band(), (-2., 2.), 1.)
            pair = prepare_pair(*d._inputs, t0_b_ps=reg["shift"])
        except ValueError:
            d.set_status(d.tools.tr_key("spin_registration"))
            return
        self.registration = reg
        d.tools.analysis = None
        d.tools.clear_region()
        d._pair = pair
        d.tools.update_titles()
        d._render_channels()
        d.set_status(self.t("已对齐，检查起始沿并复核 B 系数。", "Aligned. Check onset and B gain.")+
                     f"  ΔT₀ = {reg['shift']:+.5g} ps · R = {reg['score']:.4f}")

    def invalidate_fit(self, *_):
        if self.worker is not None:
            self.worker.set()
        if self.fit is not None:
            self.d.tools.analysis = None
        self.fit = None
        self.summary.clear()
        self.plots[4].hide()
        self.draw()

    def refresh(self):
        d = self.d
        params = dict(d._applied_scales)
        mode = params.get("mode", "normal")
        ratio = mode != "normal"
        self.fit_bar.setVisible(ratio)
        self.auto.setVisible(ratio)
        self.cutoff.setVisible(ratio)
        self.cutoff.setEnabled(not self.auto.isChecked())
        with QtCore.QSignalBlocker(self.cutoff):
            self.cutoff.setValue(d.tools.threshold.value())
        roles = pol.ROLES[mode]
        self.gain_label.setText(roles[1]+" ×")
        self.calibrate.setText(self.t("校准 ", "Calibrate ")+roles[1])
        band = d.tools.current_band()
        params["threshold_od"] = d.tools.threshold.value()/1000
        sig = (tuple(ds.name for ds in d._inputs), id(d._pair), band, mode,
               *d._active_scales(), params["threshold_od"])
        if sig != self.signature:
            if d.tasks.currentIndex() != 2:
                d.discard_spectral_page()
            self.signature = sig
            self.trace = None
            self.invalidate_fit()
        try:
            self.trace = spin.analyze_trace(d._pair, params, band, self.baseline())
        except ValueError:
            self.trace = None
            d.set_status(d.tools.tr_key("empty"))
        self.draw()

    def fit_window(self):
        return tuple(box.value() for box in self.bounds)

    def start(self):
        if self.worker is not None:
            self.worker.set()
            return
        d = self.d
        if d.update_difference(quiet=True) is None or not self.trace:
            return
        self.invalidate_fit()
        from .spin_analysis import _worker
        self.worker = threading.Event()
        self.fit_button.setText(d.tools.tr_key("spin_stop"))
        d.set_status(d.tools.tr_key("spin_busy"))
        job = spin.fit_joint, (self.trace, self.fit_window()), {"components": self.components.currentIndex()+1}
        threading.Thread(target=_worker, args=(job, self.worker, self.signals), daemon=True).start()

    def finish(self, result, error):
        d = self.d
        stopped = self.worker is None or self.worker.is_set()
        self.worker = None
        self.fit_button.setText(self.t("开始拟合", "Fit"))
        if stopped or error:
            d.set_status(d.tools.tr_key("spin_"+("stopped" if stopped else error)))
            return
        if d.tools.timer.isActive():
            before = self.signature
            if d.update_difference(quiet=True) is None or before != self.signature:
                return
        self.fit = result
        registration = self.registration
        if registration and registration["shift"] != d._pair["t0_b_ps"]:
            registration = None
        metadata = dict(sources=[ds.name for ds in d._inputs], channels=pol.ROLES[self.trace["mode"]],
                        band_nm=list(d.tools.current_band()), scales=d._active_scales(),
                        t0_b_ps=d._pair["t0_b_ps"], baseline_ps=self.baseline(),
                        cutoff_mOD=d.tools.threshold.value(), window_ps=self.fit_window(),
                        fit_offset=False, registration=registration, fit_band_nm=None,
                        options=dict(components=len(result["taus"]), offset=False, initial=None,
                                     fwhm=0., irf_zero=0., population_ps=0.),
                        model="q = sum(Ai exp(-(t-t1)/tau_i)), ps")
        d.tools.analysis = spin.analysis_record(self.trace, result, metadata)
        d.set_status(d.tools.tr_key("spin_weak") if result["weak"] else
                     self.t("已拟合。右键曲线复制数据或导出。", "Fit ready. Right-click to copy or export."))
        self.draw()

    def data(self, index):
        if self.d.tools.timer.isActive():
            self.d.update_difference(quiet=True)
        if index not in self.tables:
            return None
        headers, cols = self.tables[index]
        return headers, zip(*cols)

    def plot(self, i, title, headers, x, series, unit, shade=None):
        chart = self.plots[i]
        chart.setTitle(title, color=self.spec["text"], size="10pt")
        self.tables[i] = (headers, [x, *series])
        xx = x if i == 3 else transform_time_axes(x, self.time_scale())
        set_axis_label(chart.getPlotItem(), "bottom", "nm" if i == 3 else "ps", self.spec)
        set_axis_label(chart.getPlotItem(), "left", unit, self.spec)
        if shade:
            ends = shade if i == 3 else transform_time_axes(shade, self.time_scale())
            if ends[0] == ends[1]:
                chart.addLine(x=ends[0], pen=pg.mkPen("#DC526E", style=QtCore.Qt.DashLine))
            else:
                region = pg.LinearRegionItem(ends, movable=False, brush=pg.mkBrush(42, 133, 221, 35), pen=None)
                region.setZValue(-4)
                chart.addItem(region, ignoreBounds=True)
        for j, y in enumerate(series):
            color = self.spec["palette"][j]
            chart.plot(xx, y, connect="finite", name=headers[j+1].replace("_mOD", ""),
                       pen=pg.mkPen(color, width=1.8 if i != 2 or j else 1.2))
        chart.autoRange()
        if i != 3:
            apply_time_axis(chart.getPlotItem(), *chart.viewRange()[0], self.time_scale(), self.spec)

    def draw(self, *_):
        self.d.copy_button.choices["lifetimes"].setEnabled(self.fit is not None)
        self.tables.clear()
        for chart in self.plots:
            chart.clear()
        tr, d, t = self.trace, self.d, self.t
        if not tr:
            self.info.clear()
            return
        mode = tr["mode"]
        roles = pol.ROLES[mode]
        band = d.tools.current_band()
        tail = d.tools.region[2:] if d.tools.region else None
        tt = tr["times"]
        chosen = float(tt[d._state.data.t_idx])
        delay = d.tools.intervals["t"] or (chosen, chosen)
        desc = lambda v: "–".join(dict.fromkeys(f"{p:g}" for p in v))
        names = [f"{role} · {ds.name}" for role, ds in zip(roles, d._inputs)]
        if d._active_scales()[0] != 1:
            names[0] += f" × {d._active_scales()[0]:.6g}"
        details = f"{desc(band)} nm    ·    {desc(delay)} ps    ·    ΔT₀ {d._pair['t0_b_ps']:+.4g} ps"
        if mode != "normal" and self.auto.isChecked() and not np.isfinite(tr["sigma_sum"]):
            details += t("    ·    负延迟不足，阈值为 0", "    ·    Too few baseline points. Cutoff 0")
        self.info.setText(details+"     |     "+"     ".join(names))
        self.info.setToolTip(self.info.text())
        self.plot(0, t("通道对比 · 拖选长尾", "Channels · drag tail"), ["delay_ps", *[r+"_mOD" for r in roles]],
                  tt, [tr["x"]*1000, tr["y"]*1000], "mOD", tail)
        self.plot(1, t("差分 · 拖选光谱时间窗", "Difference · drag spectrum window"),
                  ["delay_ps", "difference_mOD"], tt, [tr["difference"]*1000], "mOD", delay)
        if mode == "normal":
            self.plot(2, t("平均信号", "Mean signal"), ["delay_ps", "mean_mOD"], tt,
                      [(tr["x"]+tr["y"])*500], "mOD")
        else:
            label = tr["label"]
            headers = ["delay_ps", label]
            irf = bool(self.fit and d.tools.analysis and (d.tools.analysis.get("options") or {}).get("fwhm"))
            series = [tr["value"] if irf else np.where(tt >= 0, tr["value"], np.nan)]
            if self.fit:
                headers.append("fit_"+label)
                series.append(self.fit["fitted"])
            self.plot(2, t("偏振衰减 · 拖选拟合窗", "Polarization · drag fit window"),
                      headers, tt, series, label, self.fit_window())
            bad = (tt >= 0) & ~np.isfinite(tr["value"])
            if bad.any():
                x = transform_time_axes(tt[bad], self.time_scale())
                self.plots[2].plot(x, np.zeros_like(x), pen=None, symbol="x", symbolSize=5,
                                   symbolPen=pg.mkPen("#97A3B6"))
            if self.fit:
                f = self.fit
                self.plots[4].show()
                self.plot(4, t("残差", "Residual"), ["delay_ps", "residual_"+label], tt,
                          [f["residual"]], label)
                values = [f"τ{j+1} = {v:.5g} ± {e:.2g} ps" for j, (v, e) in enumerate(zip(f["taus"], f["errors"]))]
                ref = label + (" (IRF)" if irf else "")
                values.append(f"{ref}({f['start']:.4g} ps) = {sum(f['amplitudes'])+f['offset']:.4g}")
                self.summary.setText("    ·    ".join(values))
            else:
                self.summary.setText(t("灰叉表示屏蔽点，拟合默认不含 IRF。", "Gray crosses are masked. Default fit excludes IRF."))
        mask = (tt >= delay[0]) & (tt <= delay[1])
        a, b = pol.paired_mean(d._pair["data_a"][:, mask], d._pair["data_b"][:, mask], 1)
        sa, sb = d._active_scales()
        x, y = 1000*sa*a, 1000*sb*b
        self.plot(3, t("光谱 · 点击选波长，拖选波段", "Spectrum · click or drag a band"),
                  ["wavelength_nm", roles[0]+"_mOD", roles[1]+"_mOD", "Δ_mOD"],
                  d._wavelengths, [x, y, x-y], "mOD", band)
