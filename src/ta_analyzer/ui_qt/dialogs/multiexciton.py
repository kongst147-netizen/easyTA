"""Multiexciton inspection and fitting on the selected power series."""
from datetime import datetime
import threading

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtWidgets as Q

from ...core import analysis_tables as tables, multiexciton as mx
from .copy_data import CopyDataButton
from .analysis_plot import PlotActions, snapped, time_value
from ..plotting import apply_plot_style, apply_time_axis, set_axis_label, transform_time_axes
from ..multi_dataset import _gradient
from .power_plots import fmt


class _Signals(QtCore.QObject):
    finished = QtCore.Signal(object, object)


def _run(job, cancel):
    try:
        return mx.analyze(**job, cancel=cancel), None
    except InterruptedError:
        return None, "cancelled"
    except (ValueError, ArithmeticError, np.linalg.LinAlgError) as exc:
        return None, str(exc)


def _worker(job, cancel, signals):
    try:
        payload = _run(job, cancel)
    except Exception as exc:
        payload = None, str(exc)
    try:
        signals.finished.emit(*payload)
    except RuntimeError:
        pass  # Parent already closed.


def open_analysis(parent, saved=None, *, embedded=False):
    """Re-use processed grids, independently of the static power-plot delay."""
    if parent.timer.isActive():
        parent.refresh()
    t = parent.t
    try:
        options = parent.options()
        lo, hi = options["limits"]
        if lo < 0 or (hi is not None and hi < lo):
            raise ValueError("range")
    except (ValueError, ArithmeticError) as exc:
        parent.status.setText(parent.issue(str(exc)))
        return None
    inputs, nodes = [], []
    for row in parent.entries:
        p, node = row["power_uW"], row["node"]
        if (not row["include"] or p is None or p <= 0 or p < lo
                or (hi is not None and p > hi)):
            continue
        if row["shift_ps"] is None or node not in parent.cache:
            parent.status.setText(t("请检查 T₀ 和预处理条件", "Check T₀ and preprocessing"))
            return None
        recipe, prepared = parent.cache[node]
        if recipe != (options["background"], options["chirp"]):
            parent.status.setText(parent.issue("process"))
            return None
        inputs.append((p, row["shift_ps"], prepared))
        nodes.append(node)
    if len({r[0] for r in inputs}) < 2:
        parent.status.setText(t("至少勾选两档正功率，并检查功率范围。", "Select at least two positive powers in range."))
        return None
    sigma = options["sigma"]
    if parent.fit and parent.fit["model"] == "poisson":
        sigma = parent.fit["params"][1]
    if saved is not None:
        if saved.get("nodes") != nodes:
            parent.status.setText(t("入选数据与保存记录不一致，已停止回放。", "Selection differs from the saved inputs. Replay stopped."))
            return None
        sigma = saved.get("input_sigma_cm2", sigma)
        if sigma is not None and (not isinstance(sigma, (float, int)) or not np.isfinite(sigma) or sigma <= 0):
            parent.status.setText(parent.issue("sigma"))
            return None
    dialog = MultiexcitonDialog(parent, inputs, nodes, options, sigma, embedded=embedded)
    if not embedded:
        parent.app._polish_dialog(dialog)
        dialog.show()
    if saved is not None:
        dialog.restore(saved)
    return dialog


class MultiexcitonDialog(Q.QDialog):
    def __init__(self, parent, inputs, nodes, options, sigma, *, embedded=False):
        super().__init__(parent)
        if embedded:
            self.setWindowFlags(QtCore.Qt.Widget)
        else:
            self.setWindowModality(QtCore.Qt.WindowModal)
            self.setAttribute(QtCore.Qt.WA_DeleteOnClose)
            self.setWindowFlag(QtCore.Qt.WindowMaximizeButtonHint)
        self.setObjectName("multiexciton_dialog")
        self.source = parent
        self.embedded = embedded
        self.t = t = parent.t
        self.inputs, self.nodes = inputs, nodes
        self.options, self.sigma = options, sigma
        self.spec = parent.app._plot_spec()
        self.powers = sorted({item[0] for item in inputs})
        self.result = self.cancel_event = None
        self.closed = False
        self.signals = _Signals()
        self.signals.finished.connect(self.finish, QtCore.Qt.QueuedConnection)
        self.setWindowTitle(t("多激子动力学与 Auger 寿命", "Multiexciton kinetics and Auger lifetime"))
        self.resize(1270, 815)
        layout = Q.QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0) if embedded else layout.setContentsMargins(14, 12, 14, 12)
        bar = Q.QHBoxLayout()
        layout.addLayout(bar)
        band = "–".join(dict.fromkeys(fmt(v) for v in options["band"]))
        label = t("波段", "Band")+f"  {band} nm     ·     "+t("功率档数", "Powers")+f"  {len(self.powers)}"
        if sigma:
            label += f"     ·     σ = {sigma:.5g} cm²"
        bar.addWidget(Q.QLabel(label))
        bar.addStretch()
        self.inspect = Q.QComboBox()
        self.wavelength = Q.QComboBox()
        self.scale = Q.QComboBox()
        self.scale.addItems(["Lin-Log", "Lin"])
        for combo in (self.inspect, self.wavelength, self.scale):
            combo.currentIndexChanged.connect(self.draw)
            bar.addWidget(combo)
        self.inspect.hide()
        self.wavelength.hide()
        self.fields = {}
        split = Q.QSplitter()
        layout.addWidget(split, 1)
        self.controls = Q.QScrollArea()
        self.controls.setFrameShape(Q.QFrame.NoFrame)
        self.controls.setWidgetResizable(True)
        self.controls.setMinimumWidth(316)
        self.panel = Q.QWidget()
        self.controls.setWidget(self.panel)
        self.form = Q.QFormLayout(self.panel)
        self.form.setContentsMargins(4, 8, 12, 8)
        self.form.setFieldGrowthPolicy(Q.QFormLayout.AllNonFixedFieldsGrow)
        split.addWidget(self.controls)
        self.build_fields()
        self.pages = Q.QTabWidget()
        split.addWidget(self.pages)
        split.setSizes([342, 880])
        split.setStretchFactor(1, 1)
        canvas = Q.QWidget()
        grid = Q.QGridLayout(canvas)
        grid.setContentsMargins(2, 4, 2, 2)
        self.plots = []
        for i in range(4):
            plot = pg.PlotWidget()
            apply_plot_style(plot, self.spec, boxed=self.spec["boxed"])
            plot.setMinimumSize(205, 158)
            for side in ("bottom", "left"):
                plot.getAxis(side).enableAutoSIPrefix(False)
            if i < 3:
                plot.sigXRangeChanged.connect(
                    lambda _, bounds, item=plot.getPlotItem():
                    apply_time_axis(item, *bounds, self.time_scale(), self.spec))
            self.plots.append(plot)
            PlotActions(plot, parent.app, ("reference", "kinetics", "residual", "states")[i],
                        lambda j=i: self.plot_data(j),
                        drag=self.drag_bounds if i < 3 else None)
            grid.addWidget(plot, i//2, i%2)
        self.pages.addTab(canvas, t("动力学与残差", "Kinetics and residuals"))
        self.table = Q.QTableWidget()
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(Q.QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(Q.QAbstractItemView.SelectRows)
        self.table.cellDoubleClicked.connect(self.select_row)
        self.pages.addTab(self.table, t("逐功率结果", "By power"))
        self.summary = self.label("")
        self.summary.setMinimumHeight(46)
        self.summary.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        layout.addWidget(self.summary)
        bottom = Q.QHBoxLayout()
        layout.addLayout(bottom)
        self.status = self.label("")
        bottom.addWidget(self.status, 1)
        self.copy_button = CopyDataButton(self, parent.app.lang, self.copy_table, [
            ("current", "当前曲线、拟合与残差", "Current trace, fit and residuals"),
            ("all", "全部功率与波长的曲线", "All powers and wavelengths"),
            ("rows", "逐功率结果", "Results by power"),
            ("parameters", "寿命与拟合参数", "Lifetimes and fit parameters"),
            ("populations", "各阶布居", "Populations"),
            ("spectra", "特征光谱或波段响应", "Component spectra or band response"),
        ], table=self.table, table_key="rows")
        bottom.addWidget(self.copy_button)
        self.export_button = parent.button(t("导出 CSV", "Export CSV"), self.export)
        self.save_button = parent.button(t("存入项目", "Add to project"), self.save)
        self.fit_button = parent.button(t("开始拟合", "Fit"), self.start)
        self.fit_button.setProperty("primary", True)
        for button in (self.export_button, self.save_button, self.fit_button,
                       parent.button(t("关闭", "Close"), parent.close if embedded else self.close)):
            bottom.addWidget(button)
        self.preview_key = None
        self.preview_timer = QtCore.QTimer(self)
        self.preview_timer.setSingleShot(True)
        self.preview_timer.timeout.connect(self.preview)
        self.invalidate()

    @staticmethod
    def label(text):
        label = Q.QLabel(text)
        label.setTextFormat(QtCore.Qt.PlainText)
        label.setWordWrap(True)
        return label

    def field(self, key, value):
        if isinstance(value, list):
            w = Q.QComboBox()
            for code, label in value:
                w.addItem(label, code)
            w.currentIndexChanged.connect(self.invalidate)
        elif isinstance(value, bool):
            w = Q.QCheckBox()
            w.setChecked(value)
            w.toggled.connect(self.invalidate)
        else:
            w = Q.QLineEdit(str(value))
            w.setMinimumWidth(48)
            w.textChanged.connect(self.invalidate)
        w.setObjectName("mx_"+key)
        self.fields[key] = w
        return w

    def bounds(self, key, label, lo, hi):
        container = Q.QWidget()
        box = Q.QHBoxLayout(container)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(self.field(key+"_lo", str(float(lo))))
        box.addWidget(Q.QLabel("–"))
        box.addWidget(self.field(key+"_hi", str(float(hi))))
        self.form.addRow(label, container)
        return container

    def build_fields(self):
        t = self.t
        add = self.form.addRow
        times = self.inputs[0][2][1]-self.inputs[0][1]
        pos = times[times >= 0]
        end = float(times[-1])
        split = max(1, len(pos)-max(2, len(pos)//5))
        start = float(pos[0]) if pos.size else 0.
        stop = float(pos[split-1]) if pos.size >= 6 else end*.5
        tail = float(pos[split]) if pos.size >= 6 else end*.8
        add(t("模式", "Mode"), self.field("mode", [
            ("single", t("单条差减", "Single subtraction")),
            ("shared", t("共享双激子寿命", "Shared XX lifetime")),
            ("cascade", t("多激子级联", "Cascade"))]))
        items = [(v, f"{v:g} µW") for v in self.powers]
        add(t("低功率参考", "Reference"), self.field("reference", items))
        add(t("目标功率", "Target"), self.field("target", items[1:]))
        self.drag_choice = Q.QComboBox()
        self.drag_choice.addItem(t("拖选长尾", "Select tail"), "tail")
        self.drag_choice.addItem(t("拖选拟合窗", "Select fit window"), "window")
        add(t("图上拖动", "Drag to"), self.drag_choice)
        self.tail = self.bounds("tail", t("长尾 (ps)", "Tail (ps)"), tail, end)
        self.bounds("window", t("拟合 (ps)", "Fit (ps)"), start, stop)
        self.default_ends = (self.fields["window_hi"].text(), str(end))
        self.fields["mode"].currentIndexChanged.connect(self.update_end)
        self.explain = self.label("")
        add(self.explain)
        self.advanced = Q.QCheckBox(t("高级设置 · IRF 与模型", "Advanced · IRF and model"))
        self.advanced.toggled.connect(self.show_options)
        add(self.advanced)
        add(t("比例微调 ×", "Scale ×"), self.field("factor", 1))
        add(t("时间零点 (ps)", "Zero (ps)"), self.field("zero", 0))
        add("IRF FWHM (ps)", self.field("fwhm", 0))
        add(t("初值 (ps)", "Seeds (ps)"), self.field("seeds", "1000, 100, 20"))
        add(t("逐波长联合", "Resolve spectra"), self.field("spectral", False))
        add(t("联合优化 σ", "Refine σ"), self.field("refine", False))
        add(self.label(t("Auger 换算（可选）", "Auger estimate (optional)")))
        add(t("独立依据", "Input"), self.field("branch", [
            ("off", t("仅报告总寿命", "Total lifetime only")),
            ("qy", t("双激子 QY", "Biexciton QY")),
            ("radiative_ps", t("双激子辐射寿命", "XX radiative lifetime"))]))
        add("QY (0–1)", self.field("qy", ""))
        add("τᵣ,XX (ps)", self.field("radiative_ps", ""))
        add(t("其他速率 (ps⁻¹)", "Other rate (ps⁻¹)"), self.field("other_rate", 0))
        self.warning = self.label(t("其他速率为 0 时假设非辐射损失全部来自 Auger。",
                                    "Zero other rate assigns all nonradiative losses to Auger."))
        add(self.warning)

    def show_options(self):
        cascade = self.mode() == "cascade"
        more = self.advanced.isChecked()
        self.form.setRowVisible(self.drag_choice, not cascade)
        for key in ("zero", "fwhm", "factor", "seeds", "spectral", "refine"):
            relevant = (cascade if key in ("seeds", "spectral", "refine")
                        else not cascade if key == "factor" else True)
            self.form.setRowVisible(self.fields[key], relevant and more)
        self.form.setRowVisible(self.warning, self.fields["branch"].currentData() != "off")

    def drag_bounds(self, a, b):
        if self.cancel_event is not None:
            return
        key = "window" if self.mode() == "cascade" else self.drag_choice.currentData()
        axis = self.preview_series["times"] if self.preview_key else self.inputs[0][2][1]-self.inputs[0][1]
        lo, hi = snapped(axis, time_value(a, self.time_scale()), time_value(b, self.time_scale()))
        if hi > lo:
            self.fields[key+"_lo"].setText(str(lo))
            self.fields[key+"_hi"].setText(str(hi))

    def plot_data(self, index):
        if not self.result:
            if index != 0 or self.preview_key is None:
                return None
            s = self.preview_series
            return (["delay_ps"]+[f"{p:g} µW (mOD)" for p in s["powers"]],
                    zip(s["times"], *[row[:, 0]*1000 for row in s["data"]]))
        r = self.result
        i = self.inspect.currentIndex()
        if index == 3:
            if "spectra" in r:
                if len(r["wl"]) == 1:
                    return ["occupancy", "response_mOD"], enumerate(1000*r["spectra"][:, 0], 1)
                return self.copy_table("spectra")
            return (["power_uW", "tau_XX_ps", "SE_ps", "shared_ps"],
                    ([row["power_uW"], row["tau_ps"], row["se_ps"], r["summary"]["tau_xx"]]
                     for row in r["summary"]["rows"]))
        if index == 0:
            if "spectra" in r:
                prefix = "IRF_P_" if self.opts["fwhm"] else "P_"
                return (["delay_ps"]+[prefix+"X"*(j+1) for j in range(len(r["spectra"]))],
                        zip(r["times"], *r["populations"][i].T))
            return ["delay_ps", "target_mOD", "scaled_reference_mOD"], zip(
                r["times"], 1000*r["raw"][i], 1000*r["scaled"][i])
        key = (i, slice(None), self.wavelength.currentIndex()) if "spectra" in r else i
        if index == 2:
            return ["delay_ps", "residual_mOD"], zip(r["times"], 1000*r["residual"][key])
        return ["delay_ps", "signal_mOD", "fit_mOD"], zip(
            r["times"], 1000*r["signal"][key], 1000*r["model"][key])

    def mode(self):
        return self.fields["mode"].currentData()

    def time_scale(self):
        return "linlog" if self.scale.currentIndex() == 0 else "linear"

    def update_end(self, *_):
        field = self.fields["window_hi"]
        if field.text() in self.default_ends:
            field.setText(self.default_ends[int(self.mode() == "cascade")])

    def preview(self):
        if self.closed or self.result is not None or self.cancel_event is not None:
            return
        t = self.t
        key = (self.mode(), self.fields["reference"].currentData(), self.fields["target"].currentData())
        if key != self.preview_key:
            self.preview_key = None
            try:
                selected = mx.select_inputs(self.inputs, *key)
                self.preview_series = mx.collect(selected, self.options["band"])
            except ValueError as exc:
                self.summary.setText(self.error(str(exc)))
                return
            self.preview_key = key
        series = self.preview_series
        plot = self.plots[0]
        plot.clear()
        plot.setTitle(t("拟合前预览 · 波段平均", "Preview · band mean"), color=self.spec["text"], size="10pt")
        self.axes(plot, t("延迟 (ps)", "Delay (ps)"), "ΔA (mOD)")
        times = transform_time_axes(series["times"], self.time_scale())
        powers = series["powers"]
        if plot.getPlotItem().legend is None:
            legend = plot.addLegend(offset=(-8, 6), brush=self.spec["legend_bg"])
            legend.setLabelTextColor(self.spec["text"])
        for i, p in enumerate(powers):
            name = f"{p:g} µW" if len(powers) <= 8 or i in (0, len(powers)-1) else None
            plot.plot(times, 1000*series["data"][i, :, 0], name=name, connect="finite",
                      pen=pg.mkPen(_gradient(i, len(powers)), width=1.6))
        for field, color in (("window", (47, 104, 220, 28)), ("tail", (230, 147, 37, 36))):
            if field == "tail" and self.mode() == "cascade":
                continue
            try:
                bounds = [float(self.fields[field+"_"+s].text()) for s in ("lo", "hi")]
            except ValueError:
                continue
            if np.isfinite(bounds).all() and bounds[0] < bounds[1]:
                area = pg.LinearRegionItem(values=transform_time_axes(bounds, self.time_scale()),
                                           movable=False, brush=pg.mkBrush(*color), pen=pg.mkPen(*color))
                area.setZValue(-1)
                plot.addItem(area, ignoreBounds=True)
        plot.autoRange()
        apply_time_axis(plot.getPlotItem(), *plot.viewRange()[0], self.time_scale(), self.spec)
        self.summary.setText(t("蓝色为拟合窗", "Blue shading marks the fit window")
                             + ("" if self.mode() == "cascade" else t("，橙色为长尾窗", ", orange marks the tail")))

    def invalidate(self, *_):
        self.result = None
        self.copy_button.setEnabled(False)
        self.inspect.hide()
        self.wavelength.hide()
        self.save_button.setEnabled(False)
        self.export_button.setEnabled(False)
        self.table.setRowCount(0)
        self.pages.setTabEnabled(1, False)
        for plot in self.plots[1:]:
            plot.hide()
        self.preview_timer.start(120)
        for plot in self.plots:
            plot.clear()
            plot.setTitle("")
        self.pages.setCurrentIndex(0)
        self.summary.clear()
        mode = self.mode()
        cascade = mode == "cascade"
        branch = self.fields["branch"].currentData()
        self.form.setRowVisible(self.tail, not cascade)
        for key, visible in dict(reference=not cascade, target=mode == "single",
                                 factor=not cascade, seeds=cascade, refine=cascade,
                                 spectral=cascade, qy=branch == "qy",
                                 radiative_ps=branch == "radiative_ps", other_rate=branch != "off").items():
            self.form.setRowVisible(self.fields[key], visible)
        t = self.t
        self.show_options()
        if cascade:
            text = t("拖选拟合时间。默认拟合 X、XX、XXX。高级设置可填 2–5 个寿命初值。请先在吸收截面页设置光路和 σ。",
                     "Drag to set the fit window. Default X, XX, XXX. Enter 2–5 seeds in Advanced. Set beam and σ in Cross section first.")
        else:
            text = t("长尾匹配后，用目标减去缩放的参考。长尾应在拟合窗之后。共享模式使用所有高于参考的入选功率。",
                     "Subtract the scaled reference. Place the tail after the fit window. Shared mode uses all selected powers above reference.")
        self.explain.setText(text)
        self.status.setText(t("IRF 宽度填 0 关闭卷积。拟合区间需避开未建模的热载流子弛豫。",
                              "Zero IRF width disables convolution. Exclude unmodeled cooling."))

    def settings(self):
        def num(key):
            v = float(self.fields[key].text())
            if not np.isfinite(v):
                raise ValueError("number")
            return v
        def bounds(k):
            return [num(k+"_lo"), num(k+"_hi")]
        mode = self.mode()
        opts = dict(mode=mode, window=bounds("window"), zero=num("zero"), fwhm=num("fwhm"))
        if mode == "cascade":
            text = self.fields["seeds"].text().replace("，", ",")
            opts.update(seeds=[float(s) for s in text.replace(",", " ").split()],
                        spectral=self.fields["spectral"].isChecked(),
                        refine=self.fields["refine"].isChecked())
        else:
            opts.update(reference=self.fields["reference"].currentData(),
                        tail=bounds("tail"), factor=num("factor"))
            if mode == "single":
                opts["target"] = self.fields["target"].currentData()
        branch = self.fields["branch"].currentData()
        if branch != "off":
            opts[branch] = num(branch)
            opts["other_rate"] = num("other_rate")
        return opts

    def restore(self, saved):
        try:
            opts = dict(saved["settings"])
            for k in ("window", "tail"):
                if k in opts:
                    opts[k+"_lo"], opts[k+"_hi"] = opts.pop(k)
            opts["branch"] = next((k for k in ("qy", "radiative_ps") if k in opts), "off")
            if "seeds" in opts:
                opts["seeds"] = ", ".join(map(str, opts["seeds"]))
            for key, val in opts.items():
                w = self.fields[key]
                with QtCore.QSignalBlocker(w):
                    if isinstance(w, Q.QComboBox):
                        index = w.findData(val)
                        if index < 0:
                            raise ValueError()
                        w.setCurrentIndex(index)
                    elif isinstance(w, Q.QCheckBox):
                        w.setChecked(bool(val))
                    else:
                        w.setText(str(val))
            self.advanced.setChecked(True)
            self.invalidate()
            self.start()
        except (KeyError, ValueError, TypeError):
            self.status.setText(self.t("多激子记录无效", "Invalid multiexciton record"))

    def error(self, code):
        if code == "powers" and self.mode() == "cascade":
            return self.t("级联拟合至少需两档正功率，联合优化 σ 至少需三档。",
                          "Use at least two powers for the cascade or three to refine σ.")
        messages = {
            "powers": ("目标功率应高于参考。共享拟合至少需两档更高功率。", "Select higher powers. Shared fits need at least two above the reference."),
            "beam": ("请在功率窗口填写光束参数，并输入或拟合 σ。", "Set beam parameters and enter or fit σ in the power window."),
            "tail": ("长尾应晚于拟合窗，至少有两个重叠点且比例为正。", "Use ≥2 common points after the fit window with positive scaling."),
            "branch": ("双激子 QY、辐射寿命或其他速率与拟合不相容。可关闭换算。", "Incompatible XX branching inputs. Try total lifetime only."),
            "range": ("检查时间范围、时间零点和 IRF。无卷积时从零点或之后开始。", "Check window and IRF. Start at or after zero without IRF."),
            "points": ("有效延迟点不足，请扩大拟合范围。", "Too few valid delays. Widen the window."),
            "coverage": ("有文件未覆盖所选波段或延迟。", "Some files do not cover the band or delays."),
            "grid": ("需要无重复的时间和波长轴。", "Resolve duplicate axis values."),
            "seeds": ("请输入 2–5 个正寿命初值。", "Enter 2–5 positive lifetime seeds."),
            "degenerate": ("寿命过于接近，无法分离。", "Lifetimes too close to separate."),
            "weak": ("参数约束不足。请核对功率范围、拟合窗和模型阶数。", "Unresolved parameters. Check powers, window and model order."),
            "order": ("高于所选阶数的初始概率超过 2%，请增加阶数或降低功率上限。", "Initial tail above order exceeds 2%. Add a state or lower maximum power."),
            "cancelled": ("已停止拟合", "Fit stopped"),
        }
        return self.t(*messages.get(code, ("请检查输入数值及拟合条件", "Check values and fit settings")))

    def start(self, _checked=False, *, synchronous=False):
        if self.cancel_event is not None:
            self.cancel_event.set()
            return False
        self.invalidate()
        try:
            self.opts = self.settings()
        except (ValueError, OverflowError):
            self.status.setText(self.error("number"))
            return False
        job = dict(inputs=self.inputs, band=self.options["band"], settings=self.opts,
                   beam=self.options["beam"], sigma=self.sigma)
        self.cancel_event = threading.Event()
        self.controls.setEnabled(False)
        self.fit_button.setText(self.t("停止", "Stop"))
        self.status.setText(self.t("正在拟合…", "Fitting…"))
        if synchronous:
            return self.finish(*_run(job, self.cancel_event.is_set))
        threading.Thread(target=_worker, args=(job, self.cancel_event.is_set, self.signals),
                         name="MultiexcitonFit", daemon=True).start()
        return True

    @QtCore.Slot(object, object)
    def finish(self, result, error):
        if self.closed:
            return False
        if self.cancel_event is not None and self.cancel_event.is_set():
            error = "cancelled"
        self.cancel_event = None
        self.controls.setEnabled(True)
        self.fit_button.setText(self.t("开始拟合", "Fit"))
        if error is not None:
            self.status.setText(self.error(error))
            self.preview_timer.start(0)
            return False
        self.result = result
        self.pages.setTabEnabled(1, True)
        for plot in self.plots[1:]:
            plot.show()
        self.export_button.setEnabled(True)
        self.save_button.setEnabled(True)
        f = result["summary"]
        cascade = "spectra" in result
        self.copy_button.setEnabled(True)
        for key in ("populations", "spectra"):
            self.copy_button.choices[key].setEnabled(cascade)
        t = self.t
        with QtCore.QSignalBlocker(self.inspect), QtCore.QSignalBlocker(self.wavelength):
            self.inspect.clear()
            self.wavelength.clear()
            for p in result["powers"]:
                self.inspect.addItem(f"{p:g} µW")
            self.inspect.setCurrentIndex(len(result["powers"])-1)
            if cascade:
                for wl in result["wl"]:
                    self.wavelength.addItem(f"{wl:.6g} nm")
                self.wavelength.setCurrentIndex(len(result["wl"])//2)
        self.inspect.setVisible(len(result["powers"]) > 1)
        self.wavelength.setVisible(cascade and len(result["wl"]) > 1)
        if cascade:
            stats = [f"τ{'X'*i} = {v:.5g} ± {s:.3g} ps"
                     for i, (v, s) in enumerate(zip(f["taus"], f["errors"]), 1)]
            sigma = f"σ = {f['sigma_cm2']:.5g}"
            if f["sigma_se"] is not None:
                sigma += f" ± {f['sigma_se']:.3g}"
            stats.append(sigma+" cm²")
            tail = max(row["tail"] for row in f["rows"])
            note = t("并入最高阶的最大概率", "Largest folded tail")+f" {tail:.3%}"
        else:
            stats = [t("表观 ", "Apparent ")+f"τXX = {f['tau_xx']:.6g} ± {f['se_xx']:.3g} ps"]
            note = t("标准误以参考曲线和缩放系数已知为条件，未含共用参考的不确定度。",
                     "Conditional SE excludes uncertainty in the shared reference and scaling.")
        if f["auger"] is not None:
            stats.append(t("估算 ", "Est. ")+f"τAuger = {f['auger']['tau_ps']:.6g} ps")
        else:
            note += t("  未分离辐射与 Auger 通道。", "  Radiative and Auger channels unresolved.")
        if f["weak"]:
            note = t("⚠ 寿命或 σ 约束较弱。 ", "⚠ Weak lifetime or σ constraints. ")+note
        self.summary.setText("     ·     ".join(stats))
        self.status.setText(note)
        self.fill_table()
        self.draw()
        return True

    def fill_table(self):
        f = self.result["summary"]
        _, rows = tables.mx_table(self.result)
        cascade = "spectra" in self.result
        titles = ["µW", self.t("有效点数", "Points"), "RMS (mOD)"]
        if cascade:
            titles += [f"P{i}(0)" for i in range(1, len(f["taus"])+1)]+["P(>max)"]
        else:
            titles += ["c", "A (mOD)", "τXX (ps)", "SE (ps)", "N tail", "RMS tail (mOD)"]
        self.table.setColumnCount(len(titles))
        self.table.setHorizontalHeaderLabels(titles)
        self.table.setRowCount(len(f["rows"]))
        for i, values in enumerate(rows):
            for j, v in enumerate(values):
                self.table.setItem(i, j, Q.QTableWidgetItem(fmt(v)))
        self.table.resizeColumnsToContents()

    def select_row(self, row, _col):
        self.inspect.setCurrentIndex(row)
        self.pages.setCurrentIndex(0)

    def draw(self, *_):
        result = self.result
        if not result:
            self.preview_timer.start(0)
            return
        t = self.t
        spec = self.spec
        i = self.inspect.currentIndex()
        self.table.selectRow(i)
        cascade = "spectra" in result
        spectra = cascade and len(result["wl"]) > 1
        p = result["powers"]
        f = result["summary"]
        wave = self.wavelength.currentIndex()
        key = (i, slice(None), wave) if cascade else i
        time = transform_time_axes(result["times"], self.time_scale())
        first, second, third, fourth = self.plots
        population_title = (t("卷积后布居", "IRF-convolved populations") if self.opts["fwhm"]
                            else t("布居", "Populations"))
        titles = [population_title if cascade else t("目标与缩放参考", "Target and scaled reference"),
                  t("实测与拟合", "Observed and fitted") if cascade else t("差减与拟合", "Difference and fit"),
                  t("残差", "Residual"),
                  (t("特征光谱", "Component spectra") if spectra else t("波段响应", "Band response"))
                  if cascade else t("逐功率 τXX", "Independent τXX")]
        for j, plot in enumerate(self.plots):
            plot.clear()
            plot.setTitle(titles[j], color=spec["text"], size="10pt")
            x = t("延迟 (ps)", "Delay (ps)")
            y = "mOD"
            if j == 0 and cascade:
                y = "P"
            if j == 3:
                if cascade:
                    x = "nm" if spectra else t("激子数", "Occupancy")
                else:
                    x, y = "µW", "ps"
            self.axes(plot, x, y)
        def curve(plot, x, data, num, name=None, points=False):
            color = spec["palette"][num % len(spec["palette"])]
            plot.plot(x, data, connect="finite", name=name,
                      pen=None if points else pg.mkPen(color, width=1.7),
                      symbol="o" if points else None, symbolSize=5,
                      symbolBrush=color, symbolPen=None)
        for plot in (first, second):
            if plot.getPlotItem().legend is None:
                legend = plot.addLegend(offset=(-8, 6), brush=spec["legend_bg"])
                legend.setLabelTextColor(spec["text"])
        if cascade:
            for j, response in enumerate(result["spectra"]):
                name = "X"*(j+1)
                curve(first, time, result["populations"][i, :, j], j, name)
                if spectra:
                    curve(fourth, result["wl"], 1000*response, j)
                else:
                    curve(fourth, np.array([j+1]), 1000*response, j, points=True)
        else:
            curve(first, time, 1000*result["raw"][i], 0, t("目标", "Target"))
            curve(first, time, 1000*result["scaled"][i], 1, t("参考 × c", "Ref × c"))
            for pos in transform_time_axes(self.opts["tail"], self.time_scale()):
                first.addLine(x=pos, pen=pg.mkPen(spec["text"], style=QtCore.Qt.DashLine))
            fourth.addLine(y=f["tau_xx"], pen=pg.mkPen(spec["text"], style=QtCore.Qt.DashLine))
            for j, row in enumerate(f["rows"]):
                if row["tau_ps"] is not None:
                    color = _gradient(j, len(p))
                    tau, se = row["tau_ps"], row["se_ps"]
                    fourth.plot([p[j], p[j]], [tau-se, tau+se], pen=pg.mkPen(color))
                    fourth.plot([p[j]], [tau], pen=None, symbol="o", symbolBrush=color,
                                symbolSize=11 if i == j else 7)
        curve(second, time, 1000*result["signal"][key], 0, t("数据", "Data"), True)
        curve(second, time, 1000*result["model"][key], 1, t("拟合", "Fit"))
        third.addLine(y=0, pen=pg.mkPen(spec["text"]))
        curve(third, time, 1000*result["residual"][key], 2, points=True)
        for plot in self.plots:
            plot.autoRange()
        for plot in self.plots[:3]:
            apply_time_axis(plot.getPlotItem(), *plot.viewRange()[0], self.time_scale(), spec)

    def axes(self, plot, x, y):
        set_axis_label(plot.getPlotItem(), "bottom", x, self.spec)
        set_axis_label(plot.getPlotItem(), "left", y, self.spec)

    def copy_table(self, key):
        if not self.result:
            return None
        if key == "current":
            return tables.mx_curves(self.result, self.inspect.currentIndex(), self.wavelength.currentIndex())
        if key == "all":
            return tables.mx_curves(self.result)
        if key == "rows":
            return tables.mx_table(self.result)
        if key == "parameters":
            return tables.mx_parameters(self.result, self.opts)
        return tables.mx_states(self.result, self.opts, spectra=key == "spectra")

    def metadata(self):
        return dict(settings=self.opts, summary=self.result["summary"], nodes=self.nodes,
                    input_sigma_cm2=self.sigma, beam=self.options["beam"])

    def save(self):
        if not self.result:
            return False
        title = datetime.now().strftime("%m-%d %H:%M:%S")+" · "+self.fields["mode"].currentText()
        self.source.save_record(title, self.metadata())
        self.status.setText(self.t("已存入项目工作区，关闭窗口后保存 .tas。", "Added to workspace. Save the .tas project after closing."))
        return True

    def export(self):
        if not self.result:
            return False
        path, _ = Q.QFileDialog.getSaveFileName(self, self.windowTitle(), "multiexciton.csv", "CSV (*.csv)")
        if not path:
            return False
        parent = self.source
        metadata = dict(self.metadata(), power_settings=parent.read_fields(), inputs=parent.entries)
        try:
            mx.write_csv(path if path.lower().endswith(".csv") else path+".csv", self.result, metadata)
        except (ValueError, OSError) as exc:
            self.status.setText(str(exc))
            return False
        self.status.setText(self.t("已导出", "Exported"))
        return True

    def reject(self):
        if self.embedded:
            self.source.tasks.setCurrentIndex(int(self.source.results.cross))
        else:
            super().reject()

    def done(self, code):
        self.closed = True
        self.preview_timer.stop()
        if self.cancel_event is not None:
            self.cancel_event.set()
        super().done(code)
