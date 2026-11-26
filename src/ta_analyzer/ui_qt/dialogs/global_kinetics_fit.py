# -*- coding: utf-8 -*-
"""Fit shared lifetimes to a frozen wavelength-by-time TA matrix."""
from copy import deepcopy
import csv
import os
import threading
from types import SimpleNamespace
from uuid import uuid4

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtWidgets

from ...io import prefs as prefs_mod
from .. import icons, origin_export
from ..export_figs import render_global_kinetics_fit
from ..panels.heat import HeatPanel
from ..plotting import apply_plot_style, plot_theme_spec, set_axis_label
from ..state import AppState
from ..strings import ui_text
from .kinetics_fit import (_DIAGNOSTICS_ZH, _copy_fit_figure,
                           _host_plot_style_and_theme, _number,
                           _save_fit_figure, _send_fit_origin_payload)


_GLOBAL_DIAGNOSTICS_ZH = {
    "A wavelength has too few distinct time points for this model.": "某个波长的有效时间点太少，无法拟合此模型。",
    "Too few usable samples for the free parameters.": "有效采样点太少，无法估计自由参数。",
    "Some selected wavelengths have no usable samples.": "部分所选波长没有有效采样点。",
    "Local Jacobian with the per-wavelength linear parameters projected out": "共享寿命的标准误由消去各波长线性参数后的局部雅可比矩阵估计。",
    "Lifetimes are too close for a well-conditioned sequential EADS transformation.": "相邻寿命过于接近，串联 EADS 变换病态，已禁用。",
    "Sequential EADS transformation is ill-conditioned for these lifetimes.": "当前寿命组合导致串联 EADS 变换条件数过大，已禁用。",
    "Sequential EADS transformation is singular for these lifetimes.": "当前寿命组合存在简并，无法进行串联 EADS 变换。",
    "Missing lifetime parameters for sequential EADS.": "缺少寿命参数，无法计算串联 EADS。",
}


class _FitSignals(QtCore.QObject):
    progress = QtCore.Signal(int, int, int, int)
    finished = QtCore.Signal(object, object)


def _fit_job(signals, cancel, inputs, options):
    results, errors = [], []
    try:
        from ...core.global_kinetics import fit_global_kinetics
        from ...core.kinetics import FitCancelled

        for index, settings in enumerate(options, 1):
            if cancel.is_set():
                break
            signals.progress.emit(index, len(options), 0, 0)
            try:
                result = fit_global_kinetics(
                    inputs["times"], inputs["wavelengths"], inputs["values"],
                    settings, is_cancelled=cancel.is_set,
                    progress=lambda done, total: signals.progress.emit(
                        index, len(options), done, total))
                results.append(result)
            except FitCancelled:
                cancel.set()
                break
            except (ValueError, ArithmeticError, np.linalg.LinAlgError) as exc:
                errors.append((settings["components"], str(exc)))
    except Exception as exc:
        errors.append((0, str(exc)))
    finally:
        signals.finished.emit(None if cancel.is_set() else results, errors)


class GlobalKineticsFitDialog(QtWidgets.QDialog):
    """Modeless global lifetime fitting and saved-result review."""

    records_added = QtCore.Signal(object)
    record_deleted = QtCore.Signal(str)

    def __init__(self, parent, source, *, lang="EN", theme=None, records=()):
        super().__init__(parent)
        self.setObjectName("dialog_global_kinetics_fit")
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(self._title(lang))
        self.resize(1250, 840)
        self.setMinimumSize(850, 670)
        self._lang = lang
        self._source = None if source is None else {
            **deepcopy({k: value for k, value in source.items()
                       if k not in ("times", "wavelengths", "values")}),
            **{k: np.array(source[k], dtype=float, copy=True)
               for k in ("times", "wavelengths", "values")},
        }
        self._records = []
        self._record = None
        self._result_data = None
        self._selected_wl_row = None
        self._heat_order = np.empty(0, dtype=int)
        self._cancel = None
        self._job_input = None
        self._closed = False
        self._errors = []
        self._spectrum_mode = "dads"
        self._seq_view = None
        self._svd_preview = None
        self._svd_items = []
        self._heat_state = AppState(lang=lang)
        self._heat_state.view.unit_scale = 1.0
        self._heat_state.view.heatmap_time_scale = "linear"
        self._heat_state.view.show_crosshair = True

        self._signals = _FitSignals()
        self._signals.progress.connect(self._progress, QtCore.Qt.ConnectionType.QueuedConnection)
        self._signals.finished.connect(self._completed, QtCore.Qt.ConnectionType.QueuedConnection)
        self._preview_timer = QtCore.QTimer(self, interval=100, singleShot=True)
        self._preview_timer.timeout.connect(self._show_input)

        layout = QtWidgets.QVBoxLayout(self)
        splitter = QtWidgets.QSplitter(self)
        layout.addWidget(splitter, 1)
        splitter.addWidget(self._build_controls())
        splitter.addWidget(self._build_results())
        splitter.setSizes([390, 840])
        splitter.setStretchFactor(1, 1)

        footer = QtWidgets.QHBoxLayout()
        self.status = self._label()
        footer.addWidget(self.status, 1)
        self.run_button = self._button(self._t("Fit", "拟合"), self._start_fit)
        self.run_button.setObjectName("global_kinetics_fit_run")
        self.run_button.setProperty("primary", True)
        self.compare_button = self._button(self._t("Compare 1–3", "比较 1–3 指数"),
                                           lambda: self._start_fit(compare=True))
        self.stop_button = self._button(self._t("Stop", "停止"), self.cancel_fit)
        self.export_button = self._button(ui_text(self._lang, "global_export_spectra"), self._export)
        self.copy_plot_button = self._button(ui_text(self._lang, "copy_plot"), self._copy_plot)
        self.copy_plot_button.setObjectName("global_kinetics_fit_copy_plot")
        self.save_figure_button = self._button(ui_text(self._lang, "save_figure"), self._save_figure)
        self.save_figure_button.setObjectName("global_kinetics_fit_save_figure")
        self.origin_button = self._button(ui_text(self._lang, "send_to_origin"), self._send_to_origin)
        self.origin_button.setObjectName("global_kinetics_fit_send_origin")
        self.close_button = self._button(self._t("Close", "关闭"), self.reject)
        for button in (self.run_button, self.compare_button, self.stop_button,
                       self.export_button, self.copy_plot_button,
                       self.save_figure_button, self.origin_button,
                       self.close_button):
            footer.addWidget(button)
        layout.addLayout(footer)

        self._set_source_defaults()
        self.set_theme(theme)
        self.set_records(records)

    @staticmethod
    def _title(lang):
        return "全局动力学拟合" if lang == "ZH" else "Global Kinetics Fit"

    def _t(self, en, zh):
        return zh if self._lang == "ZH" else en

    def _label(self, text=""):
        label = QtWidgets.QLabel(text, self)
        label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        return label

    def _button(self, caption, callback):
        button = QtWidgets.QPushButton(caption, self)
        button.setAutoDefault(False)
        button.clicked.connect(lambda: callback())
        return button

    def _range_row(self, form, label):
        row = QtWidgets.QHBoxLayout()
        edits = tuple(QtWidgets.QLineEdit(self) for _ in range(2))
        for edit, suffix in zip(edits, (self._t("From", "起点"), self._t("To", "终点"))):
            edit.setProperty("role", "numeric")
            edit.setAccessibleName(f"{label} · {suffix}")
            edit.textEdited.connect(self._input_changed)
            row.addWidget(edit, 1)
        form.addRow(label, row)
        return edits

    def _build_controls(self):
        scroll = QtWidgets.QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(296)
        panel = QtWidgets.QWidget(scroll)
        scroll.setWidget(panel)
        layout = QtWidgets.QVBoxLayout(panel)

        self.input_box = QtWidgets.QGroupBox(self._t("Fit input", "拟合输入"), panel)
        form = QtWidgets.QFormLayout(self.input_box)
        form.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
        self.source_label = self._label()
        form.addRow(self.source_label)
        self.time_edits = self._range_row(form, self._t("Time (ps)", "时间 (ps)"))
        self.time_range_label = form.labelForField(self.time_edits[0].parentWidget() or self.time_edits[0])
        self.wavelength_edits = self._range_row(form, self._t("Wavelength (nm)", "波长 (nm)"))
        self.wavelength_range_label = form.labelForField(self.wavelength_edits[0].parentWidget() or self.wavelength_edits[0])
        self.exclude_time = QtWidgets.QLineEdit(self.input_box, placeholderText="1:2, 10:12")
        self.exclude_wavelength = QtWidgets.QLineEdit(self.input_box, placeholderText="510:530")
        for edit in (self.exclude_time, self.exclude_wavelength):
            edit.setToolTip(self._t("Enter comma-separated start:end intervals.",
                                    "用起点:终点表示区间，多个区间用逗号分隔。"))
            edit.textEdited.connect(self._input_changed)
        self.excl_time_label = QtWidgets.QLabel(self._t("Exclude (ps)", "排除 (ps)"), self.input_box)
        self.excl_wl_label = QtWidgets.QLabel(self._t("Exclude (nm)", "排除 (nm)"), self.input_box)
        form.addRow(self.excl_time_label, self.exclude_time)
        form.addRow(self.excl_wl_label, self.exclude_wavelength)
        self.point_info = self._label()
        form.addRow(self.point_info)
        self.svd_preview_toggle = QtWidgets.QCheckBox(
            ui_text(self._lang, "global_svd_preview"), self.input_box)
        self.svd_preview_toggle.setObjectName("global_kinetics_svd_toggle")
        self.svd_preview_toggle.setChecked(True)
        self.svd_preview_toggle.toggled.connect(self._on_svd_toggled)
        form.addRow(self.svd_preview_toggle)
        layout.addWidget(self.input_box)

        self.model_box = QtWidgets.QGroupBox(self._t("Model", "模型"), panel)
        form = QtWidgets.QFormLayout(self.model_box)
        form.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
        self.model = QtWidgets.QComboBox(self.model_box)
        for count in (1, 2, 3):
            self.model.addItem(self._t("%d exponential", "%d 指数") % count, count)
        self.components_label = QtWidgets.QLabel(self._t("Components", "分量"), self.model_box)
        form.addRow(self.components_label, self.model)
        self.background = QtWidgets.QCheckBox(self._t("Fit a constant per wavelength", "各波长拟合常数背景"))
        self.irf = QtWidgets.QCheckBox(self._t("Gaussian IRF", "高斯 IRF"))
        self.irf.toggled.connect(self._input_changed)
        form.addRow(self.background)
        form.addRow(self.irf)
        self.t0 = QtWidgets.QLineEdit("0", self.model_box)
        self.fwhm = QtWidgets.QLineEdit(self.model_box)
        for edit in (self.t0, self.fwhm):
            edit.setProperty("role", "numeric")
        self.t0.textEdited.connect(self._input_changed)
        self.fwhm.setEnabled(False)
        self.irf.toggled.connect(self.fwhm.setEnabled)
        self.t0_label = QtWidgets.QLabel(self._t("Fixed t₀ (ps)", "固定 t₀ (ps)"), self.model_box)
        self.fwhm_label = QtWidgets.QLabel(self._t("Fixed FWHM (ps)", "固定 FWHM (ps)"), self.model_box)
        form.addRow(self.t0_label, self.t0)
        form.addRow(self.fwhm_label, self.fwhm)
        layout.addWidget(self.model_box)

        self.fits_group = QtWidgets.QGroupBox(self._t("Global fits", "全局拟合记录"), panel)
        fits = self.fits_group
        fits_layout = QtWidgets.QHBoxLayout(fits)
        self.record_combo = QtWidgets.QComboBox(fits)
        self.record_combo.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.record_combo.setMinimumContentsLength(12)
        self.record_combo.currentIndexChanged.connect(self._show_record)
        fits_layout.addWidget(self.record_combo, 1)
        self.delete_button = self._button("", self._remove_selected)
        self.delete_button.setProperty("role", "icon")
        self.delete_button.setFixedSize(28, 28)
        self.delete_button.setToolTip(self._t("Delete selected fit", "删除选中的拟合"))
        self.delete_button.setAccessibleName(self.delete_button.toolTip())
        fits_layout.addWidget(self.delete_button)
        layout.addWidget(fits)
        self.diagnostics = QtWidgets.QPlainTextEdit(panel, readOnly=True)
        self.diagnostics.setPlaceholderText(self._t("Fit diagnostics", "拟合诊断"))
        self.diagnostics.setMinimumHeight(108)
        layout.addWidget(self.diagnostics, 1)
        return scroll

    def _build_results(self):
        panel = QtWidgets.QWidget(self)
        layout = QtWidgets.QVBoxLayout(panel)
        self.result_title = self._label()
        layout.addWidget(self.result_title)
        self.lifetimes = QtWidgets.QTableWidget(0, 4, panel)
        self.lifetimes.setHorizontalHeaderLabels(
            [self._t("Lifetime", "寿命"), self._t("Value (ps)", "数值 (ps)"),
             self._t("Std. error (ps)", "标准误 (ps)"), self._t("Status", "状态")])
        self.lifetimes.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.lifetimes.verticalHeader().hide()
        self.lifetimes.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.lifetimes.setMaximumHeight(115)
        layout.addWidget(self.lifetimes)

        upper = QtWidgets.QSplitter(panel)
        self.heat = HeatPanel(upper, self._lang, show_overlays=False)
        self.heat.setObjectName("global_kinetics_heat")
        self.heat.picked.connect(self._pick_wavelength)
        upper.addWidget(self.heat)
        self.spectra_container = QtWidgets.QWidget(upper)
        spectra_layout = QtWidgets.QVBoxLayout(self.spectra_container)
        spectra_layout.setContentsMargins(0, 0, 0, 0)
        spectra_layout.setSpacing(4)
        self.spectra_mode_bar = QtWidgets.QWidget(self.spectra_container)
        mode_layout = QtWidgets.QHBoxLayout(self.spectra_mode_bar)
        mode_layout.setContentsMargins(0, 0, 0, 0)
        mode_layout.setSpacing(4)
        self.spectra_mode_group = QtWidgets.QButtonGroup(self.spectra_mode_bar)
        self.spectra_mode_group.setExclusive(True)
        self.mode_dads_btn = QtWidgets.QPushButton(
            ui_text(self._lang, "global_mode_dads"), self.spectra_mode_bar)
        self.mode_dads_btn.setObjectName("global_fit_mode_dads")
        self.mode_eads_btn = QtWidgets.QPushButton(
            ui_text(self._lang, "global_mode_eads"), self.spectra_mode_bar)
        self.mode_eads_btn.setObjectName("global_fit_mode_eads")
        self.mode_conc_btn = QtWidgets.QPushButton(
            ui_text(self._lang, "global_mode_conc"), self.spectra_mode_bar)
        self.mode_conc_btn.setObjectName("global_fit_mode_conc")
        for mode_name, btn in (("dads", self.mode_dads_btn),
                               ("eads", self.mode_eads_btn),
                               ("concentrations", self.mode_conc_btn)):
            btn.setCheckable(True)
            btn.setAutoDefault(False)
            self.spectra_mode_group.addButton(btn)
            btn.clicked.connect(lambda _checked=False, m=mode_name: self._set_spectrum_mode(m))
            mode_layout.addWidget(btn)
        self.mode_dads_btn.setChecked(True)
        mode_layout.addStretch(1)
        spectra_layout.addWidget(self.spectra_mode_bar)
        self.dads_plot = pg.PlotWidget(self.spectra_container, title="DADS")
        self.dads_legend = self.dads_plot.addLegend(offset=(10, 10))
        spectra_layout.addWidget(self.dads_plot, 1)
        upper.addWidget(self.spectra_container)
        upper.setSizes([520, 380])
        layout.addWidget(upper, 3)

        self.trace_plot = pg.PlotWidget(panel)
        self.trace_legend = self.trace_plot.addLegend(offset=(10, 10))
        self.observed_curve = self.trace_plot.plot(name=self._t("Observed", "实测"))
        self.fit_curve = self.trace_plot.plot(name=self._t("Fit", "拟合"))
        self.used_curve = self.trace_plot.plot(symbol="o", symbolSize=4, pen=None,
                                               name=self._t("Fitted points", "参与拟合点"))
        layout.addWidget(self.trace_plot, 2)
        self.residual_plot = pg.PlotWidget(panel)
        self.residual_plot.setXLink(self.trace_plot)
        self.residual_curve = self.residual_plot.plot(symbol="o", symbolSize=4, pen=None)
        self.zero_line = self.residual_plot.addLine(y=0)
        layout.addWidget(self.residual_plot, 1)
        return panel

    def set_theme(self, theme):
        self._theme = theme if isinstance(theme, dict) else plot_theme_spec(theme or "light")
        spec = self._theme
        self.delete_button.setIcon(icons.delete_icon(spec["muted"], spec["accent"]))
        self.heat.apply_plot_colors(spec)
        for graph in (self.dads_plot, self.trace_plot, self.residual_plot):
            apply_plot_style(graph, spec)
        self.dads_plot.setTitle("DADS", color=spec["text"])
        title = self.trace_plot.getPlotItem().titleLabel.text
        if title:
            self.trace_plot.setTitle(title, color=spec["text"])
        self.observed_curve.setPen(pg.mkPen(spec["muted"], width=1))
        self.fit_curve.setPen(pg.mkPen(spec["accent"], width=2))
        self.used_curve.setSymbolBrush(spec["muted"])
        self.used_curve.setSymbolPen(None)
        self.residual_curve.setSymbolBrush(spec["tr"])
        self.residual_curve.setSymbolPen(None)
        self.zero_line.setPen(pg.mkPen(spec["axis"], style=QtCore.Qt.PenStyle.DashLine))
        for legend in (self.dads_legend, self.trace_legend):
            legend.setBrush(pg.mkBrush(spec["legend_bg"]))
            legend.setPen(pg.mkPen(spec["legend_edge"]))
            legend.setLabelTextColor(spec["text"])
            for _, label in legend.items:
                label.setText(label.text)
        axes = ((self.dads_plot, "bottom", self._t("Wavelength (nm)", "波长 (nm)")),
                (self.residual_plot, "bottom", self._t("Time (ps)", "时间 (ps)")))
        for graph, side, label in axes:
            set_axis_label(graph.getPlotItem(), side, label, spec)
        self.residual_plot.getViewBox().enableAutoRange(axis="y")
        self._apply_unit_labels()
        self._render_dads()

    def _set_source_defaults(self):
        if self._source is None:
            self.source_label.setText(self._t("No active TA matrix", "没有当前 TA 矩阵"))
            return
        source = self._source["source"]
        label = self._t("Common time axis · Equal point weights", "公共时间轴 · 采样点等权")
        interpolation = {
            "linear": self._t("Linear Chirp interpolation", "Chirp 线性插值"),
            "cubic": self._t("Cubic Chirp interpolation", "Chirp 三次插值"),
            "mixed": self._t("Mixed Chirp interpolation", "Chirp 混合插值"),
        }.get(source.get("chirp_interpolation"))
        lines = [f"{source.get('label', '')} · {self._unit(source)}", label]
        if interpolation:
            lines.append(interpolation)
        self.source_label.setText("\n".join(lines))
        for key, axis, edits in (("range_ps", "times", self.time_edits),
                                 ("range_nm", "wavelengths", self.wavelength_edits)):
            values = self._source[axis]
            values = values[np.isfinite(values)]
            if not values.size:
                continue
            fallback = (float(values.min()), float(values.max()))
            chosen = self._source.get(key)
            if chosen is None:
                chosen = fallback
            lo, hi = max(min(chosen), fallback[0]), min(max(chosen), fallback[1])
            if lo <= hi:
                if key == "range_ps" and hi >= 0:
                    lo = max(lo, 0.0)
                edits[0].setText(repr(float(lo)))
                edits[1].setText(repr(float(hi)))

    def _unit(self, source):
        return str(source.get("signal_unit") or "ΔA")

    def _finite(self, text, field):
        try:
            value = float(text)
        except ValueError:
            value = np.nan
        if not np.isfinite(value):
            raise ValueError(self._t("%s requires a finite number.", "%s需输入有限数值。") % field)
        return value

    def _interval(self, texts, field):
        values = [self._finite(text, field) for text in texts]
        if len(values) != 2 or values[0] > values[1]:
            raise ValueError(self._t("%s requires an ordered start and end.", "%s需按顺序输入起止值。") % field)
        return values

    def _selection(self):
        settings = {}
        fields = (("range_ps", "exclude_ps", self.time_edits, self.exclude_time,
                   self._t("Time range", "时间范围"), self._t("Time exclusions", "时间排除区间")),
                  ("range_nm", "exclude_nm", self.wavelength_edits, self.exclude_wavelength,
                   self._t("Wavelength range", "波长范围"), self._t("Wavelength exclusions", "波长排除区间")))
        for range_key, exclude_key, edits, exclusions, range_label, exclude_label in fields:
            settings[range_key] = self._interval([edit.text() for edit in edits], range_label)
            text = exclusions.text().strip().replace("，", ",").replace("：", ":")
            settings[exclude_key] = ([self._interval(pair.split(":"), exclude_label)
                                     for pair in text.split(",")] if text else [])
        return settings

    def _input_arrays(self, settings):
        times, wavelengths, matrix = (self._source[key] for key in ("times", "wavelengths", "values"))
        t_lo, t_hi = settings["range_ps"]
        w_lo, w_hi = settings["range_nm"]
        t_sel = (times >= t_lo) & (times <= t_hi)
        w_sel = (wavelengths >= w_lo) & (wavelengths <= w_hi)
        if not t_sel.any() or not w_sel.any():
            raise ValueError(self._t("The selected ranges contain no matrix samples.", "所选范围内没有矩阵采样点。"))
        return {"times": times[t_sel], "wavelengths": wavelengths[w_sel],
                "values": matrix[np.ix_(w_sel, t_sel)]}

    def _input_changed(self):
        if self._source is None:
            return
        if self.record_combo.currentData() is not None:
            self.record_combo.setCurrentIndex(0)
        else:
            self._preview_timer.start()

    def _on_svd_toggled(self, checked):
        if self._record is not None:
            if checked and self._source is not None:
                self.record_combo.setCurrentIndex(0)
            return
        if self._source is not None:
            self._show_input()

    def _set_spectrum_mode(self, mode):
        if mode not in ("dads", "eads", "concentrations"):
            mode = "dads"
        if mode in ("eads", "concentrations") and (
                self._seq_view is None or not self._seq_view.get("available")):
            mode = "dads"
        self._spectrum_mode = mode
        for key, btn in (("dads", self.mode_dads_btn),
                         ("eads", self.mode_eads_btn),
                         ("concentrations", self.mode_conc_btn)):
            with QtCore.QSignalBlocker(btn):
                btn.setChecked(key == mode)
        self._render_dads()
        self._apply_unit_labels()

    def _clear_svd_items(self):
        for graph, item in self._svd_items:
            try:
                graph.removeItem(item)
            except Exception:  # noqa: BLE001
                pass
        self._svd_items.clear()

    def _restore_record_curves(self):
        self._clear_svd_items()
        self.residual_plot.setXLink(self.trace_plot)
        self.residual_plot.setTitle("")
        self.trace_legend.clear()
        for curve, label in (
            (self.observed_curve, self._t("Observed", "实测")),
            (self.fit_curve, self._t("Fit", "拟合")),
            (self.used_curve, self._t("Fitted points", "参与拟合点")),
        ):
            curve.setVisible(True)
            self.trace_legend.addItem(curve, label)
        self.residual_curve.setVisible(True)
        self.zero_line.setVisible(True)

    def _render_svd_preview(self):
        self._clear_svd_items()
        self.dads_plot.clear()
        self.dads_legend.clear()
        self.spectra_mode_bar.setVisible(False)
        if self._record is not None:
            return
        svd = self._svd_preview
        show_svd = svd is not None and self.svd_preview_toggle.isChecked()
        for widget in (self.spectra_container, self.trace_plot, self.residual_plot):
            widget.setVisible(show_svd)
        if not show_svd:
            return
        self.residual_plot.setXLink(None)
        for curve in (self.observed_curve, self.fit_curve, self.used_curve,
                      self.residual_curve, self.zero_line):
            curve.setVisible(False)
        self.trace_legend.clear()

        spec = self._theme
        s = svd["singular_values"]
        if s.size:
            idx = np.arange(1, s.size + 1, dtype=float)
            log_s = np.log10(np.maximum(s, np.finfo(float).tiny))
            self.dads_plot.plot(
                idx, log_s,
                pen=pg.mkPen(spec["accent"], width=2),
                symbol="o", symbolSize=6,
                symbolBrush=spec["accent"], symbolPen=None,
                name="log₁₀(σₖ)",
            )
        self.dads_plot.setTitle(self._t("SVD Scree Plot", "SVD 奇异值陡降图"), color=spec["text"])
        set_axis_label(self.dads_plot.getPlotItem(), "bottom",
                       self._t("Component index k", "组分阶数 k"), spec)
        set_axis_label(self.dads_plot.getPlotItem(), "left", "log₁₀(σ)", spec)
        self.dads_plot.getViewBox().autoRange()

        wl = svd["wavelengths"]
        U = svd["left_vectors"]
        evr = svd["explained_variance_ratio"]
        for k in range(U.shape[1]):
            color = spec["palette"][k % len(spec["palette"])]
            lbl = f"U{k + 1} ({evr[k] * 100.0:.1f}%)"
            item = self.trace_plot.plot(
                wl, U[:, k],
                pen=pg.mkPen(color, width=2),
                connect="finite",
            )
            self._svd_items.append((self.trace_plot, item))
            self.trace_legend.addItem(item, lbl)
        self.trace_plot.setTitle(
            self._t("Left Singular Vectors U(λ)", "左奇异向量 U(λ)（光谱主成分）"),
            color=spec["text"],
        )
        set_axis_label(self.trace_plot.getPlotItem(), "bottom",
                       self._t("Wavelength (nm)", "波长 (nm)"), spec)
        set_axis_label(self.trace_plot.getPlotItem(), "left", "U(λ)", spec)
        self.trace_plot.getViewBox().autoRange()

        t = svd["times"]
        Vt = svd["right_vectors"]
        for k in range(Vt.shape[0]):
            color = spec["palette"][k % len(spec["palette"])]
            item = self.residual_plot.plot(
                t, Vt[k, :],
                pen=pg.mkPen(color, width=2),
                connect="finite",
            )
            self._svd_items.append((self.residual_plot, item))
        self.residual_plot.setTitle(
            self._t("Right Singular Vectors V(t)", "右奇异向量 V(t)（动力学主成分）"),
            color=spec["text"],
        )
        set_axis_label(self.residual_plot.getPlotItem(), "bottom",
                       self._t("Time (ps)", "时间 (ps)"), spec)
        set_axis_label(self.residual_plot.getPlotItem(), "left", "V(t)", spec)
        self.residual_plot.getViewBox().autoRange()

    def _show_input(self):
        if self._record is not None or self._source is None:
            return
        source = self._source["source"]
        self.result_title.setText(self._t("Fit input · %s", "拟合输入 · %s") % source.get("label", ""))
        self._svd_preview = None
        try:
            settings = self._selection()
            data = self._input_arrays(settings)
            mask = self._preview_mask(data, settings)
            self._show_heat(data["times"], data["wavelengths"],
                            np.where(mask, data["values"], np.nan), self._unit(source))
            if self.svd_preview_toggle.isChecked():
                from ...core.global_kinetics import compute_svd_preview

                self._svd_preview = compute_svd_preview(
                    self._source["times"], self._source["wavelengths"],
                    self._source["values"], settings, max_components=10,
                )
        except ValueError as exc:
            self.point_info.setText(str(exc))
            self.heat.set_placeholder(str(exc))
        self._render_svd_preview()
        self._render_diagnostics()

    def _preview_mask(self, data, settings):
        times, wavelengths = data["times"], data["wavelengths"]
        mask = np.isfinite(data["values"])
        for lo, hi in settings["exclude_ps"]:
            mask[:, (times >= lo) & (times <= hi)] = False
        for lo, hi in settings["exclude_nm"]:
            mask[(wavelengths >= lo) & (wavelengths <= hi), :] = False
        if not self.irf.isChecked():
            t0 = self._finite(self.t0.text(), "t₀")
            if mask[:, times < t0].any():
                raise ValueError(self._t("Set the time range at or after t₀, or enable Gaussian IRF.",
                                         "请从 t₀ 或其后设定时间范围，或启用高斯 IRF。"))
        self.point_info.setText(self._t("%d wavelengths · %d usable points", "%d 个波长 · %d 个有效点")
                                % (mask.any(axis=1).sum(), mask.sum()))
        return mask

    def _show_heat(self, times, wavelengths, matrix, unit):
        wl_order = np.argsort(wavelengths, kind="stable")
        t_order = np.argsort(times, kind="stable")
        self._heat_order = wl_order
        data = SimpleNamespace(times=times[t_order], wavelengths=wavelengths[wl_order],
                               data=matrix[np.ix_(wl_order, t_order)])
        finite = matrix[np.isfinite(matrix)]
        extent = float(np.max(np.abs(finite))) if finite.size else 0.0
        extent = extent or 1.0
        state = self._heat_state
        state.data.wl_idx = state.data.t_idx = None
        state.ranges.vmin, state.ranges.vmax = -extent, extent
        self.heat.render(data, state, self._theme)
        set_axis_label(self.heat.colorbar, "left", unit, self._theme)

    def _apply_unit_labels(self):
        record = self._record
        source = record["source"] if record is not None else (self._source or {}).get("source")
        if source is None:
            return
        unit = self._unit(source)
        set_axis_label(self.heat.colorbar, "left", unit, self._theme)
        if record is not None:
            if self._spectrum_mode == "concentrations":
                top_ylabel = ui_text(self._lang, "fit_fig_population")
                top_xlabel = self._t("Time (ps)", "时间 (ps)")
            elif self._spectrum_mode == "eads":
                top_ylabel = f"EADS ({unit})"
                top_xlabel = self._t("Wavelength (nm)", "波长 (nm)")
            else:
                top_ylabel = f"DADS ({unit})"
                top_xlabel = self._t("Wavelength (nm)", "波长 (nm)")
            set_axis_label(self.dads_plot.getPlotItem(), "left", top_ylabel, self._theme)
            set_axis_label(self.dads_plot.getPlotItem(), "bottom", top_xlabel, self._theme)
            set_axis_label(self.trace_plot.getPlotItem(), "left", unit, self._theme)
            set_axis_label(self.trace_plot.getPlotItem(), "bottom", "", self._theme)
            set_axis_label(self.residual_plot.getPlotItem(), "left",
                           self._t("Residual", "残差") + f" ({unit})", self._theme)
            set_axis_label(self.residual_plot.getPlotItem(), "bottom",
                           self._t("Time (ps)", "时间 (ps)"), self._theme)

    def _start_fit(self, compare=False):
        if self._source is None or self._cancel is not None:
            return
        try:
            settings = self._selection()
            data = self._input_arrays(settings)
            self._preview_mask(data, settings)
            t0 = self._finite(self.t0.text(), "t₀")
            settings.update(background=self.background.isChecked(), irf=self.irf.isChecked(),
                            params={"t0": {"initial": t0, "fixed": True}})
            if settings["irf"]:
                width = self._finite(self.fwhm.text(), "FWHM")
                if width <= 0:
                    raise ValueError(self._t("FWHM must be positive.", "FWHM 必须为正数。"))
                settings["params"]["fwhm"] = {"initial": width, "fixed": True}
        except ValueError as exc:
            self.point_info.setText(str(exc))
            self.status.setText(str(exc))
            return
        counts = (1, 2, 3) if compare else (self.model.currentData(),)
        options = [{**settings, "components": count} for count in counts]
        self._job_input = (data, uuid4().hex if compare else None, self.model.currentData())
        self._cancel = threading.Event()
        self._errors = []
        self._render_diagnostics()
        self.status.setText(self._t("Fitting…", "正在拟合…"))
        self._update_buttons()
        threading.Thread(target=_fit_job, args=(self._signals, self._cancel, data, options),
                         name="GlobalKineticsFit", daemon=True).start()

    @QtCore.Slot(int, int, int, int)
    def _progress(self, index, models, done, total):
        if self._closed or self._cancel is None or self._cancel.is_set():
            return
        message = self._t("Fitting model %d/%d", "正在拟合模型 %d/%d") % (index, models)
        if total:
            message += self._t(" · Start %d/%d", " · 起点 %d/%d") % (done, total)
        self.status.setText(message)

    @QtCore.Slot(object, object)
    def _completed(self, results, errors):
        if self._closed:
            return
        cancelled = self._cancel.is_set() or results is None
        self._cancel = None
        data, comparison_id, preferred_count = self._job_input
        self._job_input = None
        self._update_buttons()
        if cancelled:
            self.status.setText(self._t("Fit stopped.", "拟合已停止。"))
            return
        self._errors = errors
        if not results:
            self.status.setText(self._diagnostic(errors[0][1]) if errors else self._t("Fit failed.", "拟合失败。"))
            self._render_diagnostics()
            return
        records = [{
            "version": 1, "id": uuid4().hex, "source": deepcopy(self._source["source"]),
            "input": data, "settings": result.pop("settings"), "result": result,
            **({"comparison_id": comparison_id} if comparison_id else {}),
        } for result in results]
        selected = next((record for record in records if record["settings"]["components"] == preferred_count),
                        records[0])
        self._record = selected
        self.set_records(records + self._records)
        self.records_added.emit(records)
        self.status.setText(self._t("Fit complete.", "拟合完成。") if selected["result"]["converged"]
                            else self._t("Review convergence diagnostics.", "请核对收敛诊断。"))

    def cancel_fit(self):
        if self._cancel is not None:
            self._cancel.set()
            self.status.setText(self._t("Stopping…", "正在停止…"))
            self._update_buttons()

    def done(self, code):
        self._closed = True
        self.cancel_fit()
        super().done(code)

    def closeEvent(self, event):
        self._closed = True
        self.cancel_fit()
        super().closeEvent(event)

    def set_records(self, records):
        selected = self._record["id"] if self._record is not None else self.record_combo.currentData()
        show_input = self.record_combo.count() and selected is None and self._source is not None
        self._records = list(records)
        with QtCore.QSignalBlocker(self.record_combo):
            self.record_combo.clear()
            self.record_combo.addItem(self._t("Fit input", "拟合输入") if self._source is not None
                                      else self._t("Select a saved fit", "选择已保存的拟合"), None)
            for record in self._records:
                name = record["source"].get("label", "")
                count = record["settings"]["components"]
                self.record_combo.addItem(self._t("%s · %d exp", "%s · %d 指数") % (name, count), record["id"])
            index = self.record_combo.findData(selected) if selected is not None else -1
            if index < 0:
                index = int(bool(self._records) and not show_input)
            self.record_combo.setCurrentIndex(index)
        self._show_record()

    def _show_record(self):
        record_id = self.record_combo.currentData()
        self._record = next((record for record in self._records if record["id"] == record_id), None)
        self._result_data = None
        self._seq_view = None
        self._selected_wl_row = None
        self.lifetimes.setRowCount(0)
        for widget in (self.lifetimes, self.spectra_container, self.trace_plot, self.residual_plot):
            widget.setVisible(self._record is not None)
        self.spectra_mode_bar.setVisible(self._record is not None)
        self.observed_curve.setData([], [])
        self.fit_curve.setData([], [])
        self.used_curve.setData([], [])
        self.residual_curve.setData([], [])
        self.trace_plot.setTitle("")
        if self._record is None:
            if self._source is not None:
                self._show_input()
            else:
                self._svd_preview = None
                self._render_svd_preview()
                message = self._t("No saved global fits", "没有已保存的全局拟合")
                self.result_title.setText(message)
                self.heat.set_placeholder(message)
        else:
            from ...core.global_kinetics import compute_sequential_view

            self._svd_preview = None
            self._restore_record_curves()
            record = self._record
            result = record["result"]
            axes = {key: np.asarray(record["input"][key], dtype=float)
                    for key in ("times", "wavelengths", "values")}
            predicted = np.asarray(result["predicted"], dtype=float)
            mask = np.asarray(result["mask"], dtype=bool)
            residuals = np.where(mask, np.asarray(result["residuals"], dtype=float), np.nan)
            self._result_data = {**axes, "predicted": predicted, "residuals": residuals, "mask": mask}
            self._seq_view = compute_sequential_view(axes["times"], result, record["settings"])
            seq_ok = bool(self._seq_view.get("available"))
            self.mode_eads_btn.setEnabled(seq_ok)
            self.mode_conc_btn.setEnabled(seq_ok)
            if not seq_ok:
                tip = self._diagnostic(self._seq_view.get("reason") or "")
                self.mode_eads_btn.setToolTip(tip)
                self.mode_conc_btn.setToolTip(tip)
                if self._spectrum_mode != "dads":
                    self._spectrum_mode = "dads"
            else:
                self.mode_eads_btn.setToolTip("")
                self.mode_conc_btn.setToolTip("")
            for key, btn in (("dads", self.mode_dads_btn),
                             ("eads", self.mode_eads_btn),
                             ("concentrations", self.mode_conc_btn)):
                with QtCore.QSignalBlocker(btn):
                    btn.setChecked(key == self._spectrum_mode)
            self.result_title.setText(self._t("Residual map · %s", "残差图 · %s")
                                      % record["source"].get("label", ""))
            unit = self._unit(record["source"])
            self._show_heat(axes["times"], axes["wavelengths"], residuals, unit)
            self._set_lifetimes(result["parameters"])
            self._apply_unit_labels()
            fitted = np.flatnonzero(mask.any(axis=1))
            if fitted.size:
                mid_row = int(fitted[fitted.size // 2])
                self._selected_wl_row = mid_row
                heat_index = int(np.flatnonzero(self._heat_order == mid_row)[0])
                self._pick_wavelength(heat_index, len(axes["times"]) // 2)
        self._render_dads()
        self._render_diagnostics()
        self._update_buttons()

    def _set_lifetimes(self, parameters):
        lifetimes = [p for p in parameters if p["name"].startswith("tau")]
        self.lifetimes.setRowCount(len(lifetimes))
        for index, parameter in enumerate(lifetimes):
            flag = ""
            if parameter.get("fixed"):
                flag = self._t("Fixed", "固定")
            elif parameter.get("at_bound"):
                flag = self._t("At bound", "贴边")
            values = ("τ" + parameter["name"][3:], _number(parameter["value"]),
                      _number(parameter.get("stderr")), flag)
            for column, value in enumerate(values):
                self.lifetimes.setItem(index, column, QtWidgets.QTableWidgetItem(value))
        height = self.lifetimes.horizontalHeader().height() + 2 * self.lifetimes.frameWidth()
        self.lifetimes.setFixedHeight(height + sum(self.lifetimes.rowHeight(i) for i in range(len(lifetimes))))

    def _render_dads(self):
        if self._record is None:
            if self._svd_preview is not None and self.svd_preview_toggle.isChecked():
                self._render_svd_preview()
            else:
                self.dads_plot.clear()
                self.dads_legend.clear()
            return
        self.dads_plot.clear()
        self.dads_legend.clear()
        result = self._record["result"]
        lifetimes = [p["value"] for p in result["parameters"] if p["name"].startswith("tau")]
        mode = self._spectrum_mode
        if mode in ("eads", "concentrations") and (
                self._seq_view is None or not self._seq_view.get("available")):
            mode = "dads"

        if mode == "concentrations":
            times = np.asarray(self._record["input"]["times"], dtype=float)
            t_order = np.argsort(times, kind="stable")
            t_s = times[t_order]
            conc = np.asarray(self._seq_view["concentrations"], dtype=float)
            n_species = len(lifetimes)
            for index in range(min(n_species, conc.shape[0])):
                color = self._theme["palette"][index % len(self._theme["palette"])]
                tau = lifetimes[index]
                self.dads_plot.plot(
                    t_s, conc[index, t_order],
                    pen=pg.mkPen(color, width=2),
                    name=f"S{index + 1} (τ{index + 1} = {_number(tau)} ps)",
                    connect="finite",
                )
            self.dads_plot.setTitle(ui_text(self._lang, "global_mode_conc"), color=self._theme["text"])
            self.dads_plot.getViewBox().autoRange()
            return

        wavelength = np.asarray(self._record["input"]["wavelengths"], dtype=float)
        order = np.argsort(wavelength, kind="stable")
        if mode == "eads":
            spectra = self._seq_view["eads"]
            bg_spec = self._seq_view.get("constant_offset")
            prefix = "EADS"
            title = ui_text(self._lang, "global_mode_eads")
            bg_label = ui_text(self._lang, "fit_fig_background")
        else:
            spectra = result["dads"]
            bg_spec = result.get("background_spectrum")
            prefix = "DADS"
            title = "DADS"
            bg_label = ui_text(self._lang, "fit_fig_background")

        for index, (spectrum, tau) in enumerate(zip(spectra, lifetimes), 1):
            color = self._theme["palette"][(index - 1) % len(self._theme["palette"])]
            self.dads_plot.plot(
                wavelength[order], np.asarray(spectrum, dtype=float)[order],
                pen=pg.mkPen(color, width=2), symbol="o", symbolSize=3,
                symbolBrush=color, symbolPen=None,
                name=f"{prefix}{index} (τ{index} = {_number(tau)} ps)" if mode == "eads"
                else f"τ{index} = {_number(tau)} ps",
                connect="finite",
            )
        if bg_spec is not None:
            self.dads_plot.plot(
                wavelength[order], np.asarray(bg_spec, dtype=float)[order],
                pen=pg.mkPen(self._theme["axis"], width=1.5, style=QtCore.Qt.PenStyle.DashLine),
                name=bg_label,
                connect="finite",
            )
        self.dads_plot.setTitle(title, color=self._theme["text"])
        self.dads_plot.getViewBox().autoRange()

    def _pick_wavelength(self, wl_index, time_index):
        if self._result_data is None:
            return
        data = self._result_data
        row = int(self._heat_order[wl_index])
        self._selected_wl_row = row
        self.heat.update_crosshair(wl_index, time_index)
        order = np.argsort(data["times"], kind="stable")
        times = data["times"][order]
        for curve, name in ((self.observed_curve, "values"), (self.fit_curve, "predicted"),
                            (self.residual_curve, "residuals")):
            curve.setData(times, data[name][row, order], connect="finite")
        mask = data["mask"][row, order]
        self.used_curve.setData(times[mask], data["values"][row, order][mask])
        self.trace_plot.getViewBox().autoRange()
        label = self._t("%d fitted points", "%d 个拟合点") % mask.sum()
        self.trace_plot.setTitle(f"λ = {_number(data['wavelengths'][row])} nm · {label}",
                                 color=self._theme["text"])

    def _diagnostic(self, message):
        message = str(message)
        return self._t(message, _GLOBAL_DIAGNOSTICS_ZH.get(message,
                       _DIAGNOSTICS_ZH.get(message, message)))

    def _render_diagnostics(self):
        lines = []
        if self._record is not None:
            record = self._record
            settings, result = record["settings"], record["result"]
            t_lo, t_hi = settings["range_ps"]
            w_lo, w_hi = settings["range_nm"]
            lines.extend([f"{_number(w_lo)}–{_number(w_hi)} nm · {_number(t_lo)}–{_number(t_hi)} ps",
                          self._t("%d fitted points · %d free parameters", "%d 个拟合点 · %d 个自由参数")
                          % (result["n_points"], result["n_free"]),
                          f"RMSE {_number(result.get('rmse'))} {self._unit(record['source'])}"])
            shared = [p for p in result["parameters"] if p["name"] in ("t0", "fwhm")]
            if shared:
                lines.append(" · ".join(f"{'t₀' if p['name'] == 't0' else 'FWHM'} = {_number(p['value'])} ps"
                                        for p in shared))
            for key, unit in (("exclude_nm", "nm"), ("exclude_ps", "ps")):
                if settings.get(key):
                    spans = ", ".join(f"{_number(lo)}–{_number(hi)}" for lo, hi in settings[key])
                    lines.append(self._t("Excluded %s %s", "排除 %s %s") % (spans, unit))
            if not result["converged"]:
                lines.append(self._t("Optimizer did not converge.", "优化未收敛。"))
            lines.extend(self._diagnostic(warning) for warning in result.get("warnings", ()))
            if self._seq_view is not None and not self._seq_view.get("available"):
                lines.append(self._diagnostic(self._seq_view.get("reason") or ""))
            if result.get("uncertainty_method"):
                lines.append(self._diagnostic(result["uncertainty_method"]))
            batch = record.get("comparison_id")
            peers = ([p for p in self._records if p.get("comparison_id") == batch]
                     if batch else [record])
            for peer in sorted(peers, key=lambda item: item["settings"]["components"]):
                score = peer["result"]
                lines.append(self._t("%d exp · AIC %s · BIC %s", "%d 指数 · AIC %s · BIC %s") %
                             (peer["settings"]["components"], _number(score.get("aic")), _number(score.get("bic"))))
        elif self._svd_preview is not None and self.svd_preview_toggle.isChecked():
            svd = self._svd_preview
            n_wl, n_t = svd["matrix_shape"]
            num_rank = svd.get("numerical_rank", svd["total_rank"])
            lines.append(self._t(
                "SVD preview · %d × %d matrix (num. rank %d · %d modes)",
                "SVD 判阶预览 · %d × %d 矩阵（数值秩 %d · %d 个奇异值）")
                % (n_wl, n_t, num_rank, svd["total_rank"]))
            if svd["had_missing"]:
                lines.append(self._t(
                    "Imputed %d masked/missing cell(s) along time for SVD rank preview.",
                    "已对 %d 个缺失/排除点沿时间线性插值以进行 SVD 判阶预览。") % svd["imputed_points"])
            for k, (sv, evr, cum) in enumerate(zip(
                svd["singular_values"],
                svd["explained_variance_ratio"],
                svd["cumulative_variance_ratio"],
            ), 1):
                lines.append(
                    f"σ{k} = {_number(sv)}  ({evr * 100.0:.2f}%, Σ = {cum * 100.0:.2f}%)"
                )
        lines.extend(self._t("%d exp · %s", "%d 指数 · %s") % (count, self._diagnostic(message))
                     if count else self._diagnostic(message) for count, message in self._errors)
        self.diagnostics.setPlainText("\n".join(lines))

    def set_language(self, lang):
        """Retranslate open global kinetics fit dialog controls dynamically."""
        self._lang = "ZH" if str(lang or "EN").strip().upper() == "ZH" else "EN"
        self.setWindowTitle(self._title(self._lang))
        self._heat_state.lang = self._lang
        self.heat.retranslate(self._lang)
        self.input_box.setTitle(self._t("Fit input", "拟合输入"))
        if self.time_range_label is not None:
            self.time_range_label.setText(self._t("Time (ps)", "时间 (ps)"))
        if self.wavelength_range_label is not None:
            self.wavelength_range_label.setText(self._t("Wavelength (nm)", "波长 (nm)"))
        self.excl_time_label.setText(self._t("Exclude (ps)", "排除 (ps)"))
        self.excl_wl_label.setText(self._t("Exclude (nm)", "排除 (nm)"))
        excl_tip = self._t("Enter comma-separated start:end intervals.",
                           "用起点:终点表示区间，多个区间用逗号分隔。")
        self.exclude_time.setToolTip(excl_tip)
        self.exclude_wavelength.setToolTip(excl_tip)
        self.model_box.setTitle(self._t("Model", "模型"))
        self.components_label.setText(self._t("Components", "分量"))
        with QtCore.QSignalBlocker(self.model):
            cur_idx = self.model.currentIndex()
            for idx, count in enumerate((1, 2, 3)):
                self.model.setItemText(idx, self._t("%d exponential", "%d 指数") % count)
            if cur_idx >= 0:
                self.model.setCurrentIndex(cur_idx)
        self.background.setText(self._t("Fit a constant per wavelength", "各波长拟合常数背景"))
        self.irf.setText(self._t("Gaussian IRF", "高斯 IRF"))
        self.t0_label.setText(self._t("Fixed t₀ (ps)", "固定 t₀ (ps)"))
        self.fwhm_label.setText(self._t("Fixed FWHM (ps)", "固定 FWHM (ps)"))
        self.fits_group.setTitle(self._t("Global fits", "全局拟合记录"))
        del_tip = self._t("Delete selected fit", "删除选中的拟合")
        self.delete_button.setToolTip(del_tip)
        self.delete_button.setAccessibleName(del_tip)
        self.diagnostics.setPlaceholderText(self._t("Fit diagnostics", "拟合诊断"))
        self.lifetimes.setHorizontalHeaderLabels(
            [self._t("Lifetime", "寿命"), self._t("Value (ps)", "数值 (ps)"),
             self._t("Std. error (ps)", "标准误 (ps)"), self._t("Status", "状态")])
        for curve, new_lbl in (
            (self.observed_curve, self._t("Observed", "实测")),
            (self.fit_curve, self._t("Fit", "拟合")),
            (self.used_curve, self._t("Fitted points", "参与拟合点")),
        ):
            curve.opts["name"] = new_lbl
            lbl_item = self.trace_legend.getLabel(curve)
            if lbl_item is not None:
                lbl_item.setText(new_lbl)
        self.run_button.setText(self._t("Fit", "拟合"))
        self.compare_button.setText(self._t("Compare 1–3", "比较 1–3 指数"))
        self.stop_button.setText(self._t("Stop", "停止"))
        self.export_button.setText(ui_text(self._lang, "global_export_spectra"))
        self.svd_preview_toggle.setText(ui_text(self._lang, "global_svd_preview"))
        self.mode_dads_btn.setText(ui_text(self._lang, "global_mode_dads"))
        self.mode_eads_btn.setText(ui_text(self._lang, "global_mode_eads"))
        self.mode_conc_btn.setText(ui_text(self._lang, "global_mode_conc"))
        self.copy_plot_button.setText(ui_text(self._lang, "copy_plot"))
        self.save_figure_button.setText(ui_text(self._lang, "save_figure"))
        self.origin_button.setText(ui_text(self._lang, "send_to_origin"))
        self.close_button.setText(self._t("Close", "关闭"))
        saved_row = self._selected_wl_row
        self.set_records(self._records)
        if saved_row is not None and self._result_data is not None and self._heat_order.size:
            hits = np.flatnonzero(self._heat_order == int(saved_row))
            if hits.size:
                self._pick_wavelength(int(hits[0]), len(self._result_data["times"]) // 2)
        self._apply_unit_labels()
        self._render_diagnostics()
        self._update_buttons()

    def _update_buttons(self):
        active = self._cancel is not None
        ready = self._source is not None and not active
        self.input_box.setEnabled(ready)
        self.model_box.setEnabled(ready)
        self.run_button.setEnabled(ready)
        self.compare_button.setEnabled(ready)
        self.stop_button.setEnabled(active and not self._cancel.is_set())
        self.delete_button.setEnabled(self._record is not None and not active)
        has_record = self._record is not None
        self.export_button.setEnabled(has_record)
        self.copy_plot_button.setEnabled(has_record)
        self.save_figure_button.setEnabled(has_record)
        self.origin_button.setEnabled(has_record)

    def _copy_plot(self):
        if self._record is None:
            return
        style, theme = _host_plot_style_and_theme(self)
        try:
            fig = render_global_kinetics_fit(
                self._record,
                wavelength_index=self._selected_wl_row,
                plot_theme=style,
                theme=theme,
                lang=self._lang,
                spectrum_mode=self._spectrum_mode,
            )
            _copy_fit_figure(self, fig, self._lang)
        except Exception as exc:  # noqa: BLE001
            self.status.setText(ui_text(self._lang, "export_fit_failed").format(error=exc))

    def _save_figure(self):
        if self._record is None:
            return
        style, theme = _host_plot_style_and_theme(self)
        try:
            fig = render_global_kinetics_fit(
                self._record,
                wavelength_index=self._selected_wl_row,
                plot_theme=style,
                theme=theme,
                lang=self._lang,
                spectrum_mode=self._spectrum_mode,
            )
            _save_fit_figure(self, fig, "global-kinetics-fit.png", self._lang)
        except Exception as exc:  # noqa: BLE001
            self.status.setText(ui_text(self._lang, "export_fit_failed").format(error=exc))

    def _send_to_origin(self):
        if self._record is None:
            return
        payload = origin_export.build_global_kinetics_fit_payload(
            self._record, wavelength_index=self._selected_wl_row,
            spectrum_mode=self._spectrum_mode)
        _send_fit_origin_payload(
            self, "global_kinetics_fit", payload,
            ui_text(self._lang, "global_kinetics_fit"), self._lang)

    def _remove_selected(self):
        if self._record is not None:
            record_id = self._record["id"]
            self.set_records(record for record in self._records if record["id"] != record_id)
            self.record_deleted.emit(record_id)

    def _export(self):
        if self._record is None:
            return
        start_dir = prefs_mod.get_pref_dir("last_export_dir")
        initial = (os.path.join(start_dir, "global-fit-spectra.csv")
                   if start_dir else "global-fit-spectra.csv")
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, self._t("Export DADS / EADS", "导出 DADS / EADS"), initial, "CSV (*.csv)")
        if not path:
            return
        if not path.lower().endswith(".csv"):
            path += ".csv"
        prefs_mod.remember_pref_dir("last_export_dir", path)
        result = self._record["result"]
        unit = self._unit(self._record["source"])
        spectra = list(result["dads"])
        lifetimes = [p["value"] for p in result["parameters"] if p["name"].startswith("tau")]
        headers = [f"DADS{index} (tau={tau:.15g} ps, {unit})" for index, tau in enumerate(lifetimes, 1)]
        if result.get("background_spectrum") is not None:
            headers.append(f"Background ({unit})")
            spectra.append(result["background_spectrum"])
        seq = self._seq_view
        if seq is None:
            from ...core.global_kinetics import compute_sequential_view

            seq = compute_sequential_view(
                self._record["input"]["times"], result, self._record["settings"]
            )
        if seq.get("available") and seq.get("eads") is not None:
            for index, (ead, tau) in enumerate(zip(seq["eads"], lifetimes), 1):
                headers.append(f"EADS{index} (tau={tau:.15g} ps, {unit})")
                spectra.append(ead)
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["Wavelength (nm)", *headers])
                for row in zip(self._record["input"]["wavelengths"], *spectra):
                    writer.writerow([value if value is not None and np.isfinite(value) else "" for value in row])
        except OSError as exc:
            self.status.setText(self._t("Could not export spectra. %s", "无法导出光谱。%s") % exc)
        else:
            self.status.setText(self._t("Spectra exported.", "光谱已导出。"))
