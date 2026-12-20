# -*- coding: utf-8 -*-
"""Modeless kinetics fitting on a frozen set of plotted curves."""
from copy import deepcopy
import csv
import os
import threading
from uuid import uuid4

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from ...core.kernel import json_safe
from ...core.kinetics import compute_average_lifetimes, default_tail_range
from ...io import prefs as prefs_mod
from .. import icons, origin_export
from ..export_figs import figure_png_bytes, render_kinetics_fit
from ..plotting import (apply_plot_style, apply_time_axis, plot_theme_spec,
                        set_axis_label, transform_time_axes)
from ..strings import ui_text


def _host_plot_style_and_theme(dialog):
    host = dialog.parent()
    style = getattr(host, "plot_style", "Original Modern") if host is not None else "Original Modern"
    theme = getattr(host, "theme_mode", "light") if host is not None else "light"
    return style, theme


def _close_mpl_figure(fig):
    if fig is None:
        return
    try:
        import matplotlib.pyplot as plt
        plt.close(fig)
    except Exception:  # noqa: BLE001 - Offscreen/pyplot cleanup fallback
        fig.clear()


def _copy_fit_figure(dialog, fig, lang):
    try:
        png = figure_png_bytes(fig, dpi=300)
    finally:
        _close_mpl_figure(fig)
    image = QtGui.QImage.fromData(png, "PNG")
    if image.isNull():
        raise RuntimeError("Rendered PNG image is empty.")
    clipboard = QtWidgets.QApplication.clipboard()
    if clipboard is not None:
        clipboard.setImage(image)
    dialog.status.setText(ui_text(lang, "copy_plot_copied"))


def _save_fit_figure(dialog, fig, default_name, lang):
    try:
        start_dir = prefs_mod.get_pref_dir("last_export_dir")
        initial = os.path.join(start_dir, default_name) if start_dir else default_name
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            dialog,
            ui_text(lang, "save_figure_title"),
            initial,
            "PNG images (*.png);;PDF (*.pdf);;SVG (*.svg)",
        )
        if not path:
            return None
        if not os.path.splitext(path)[1]:
            path += ".png"
        prefs_mod.remember_pref_dir("last_export_dir", path)
        options = {"bbox_inches": "tight", "facecolor": fig.get_facecolor()}
        if path.lower().endswith(".png"):
            options["dpi"] = 300
        fig.savefig(path, **options)
        dialog.status.setText(ui_text(lang, "save_figure_done"))
        return path
    finally:
        _close_mpl_figure(fig)


def _send_fit_origin_payload(dialog, plot_key, payload, log_label, lang):
    if payload is None:
        dialog.status.setText(ui_text(lang, "origin_no_curves"))
        return False
    host = dialog.parent()
    exporter = getattr(host, "export_origin_payload", None)
    if not callable(exporter):
        win = dialog.window()
        exporter = getattr(win, "export_origin_payload", None)
    if callable(exporter):
        return bool(exporter(plot_key, payload, log_label=log_label))
    return False


_NAMES = ("tau1", "A1", "tau2", "A2", "tau3", "A3", "C", "t0", "fwhm")
_T0_ROW = _NAMES.index("t0")
_DIAGNOSTICS_ZH = {
    "Local Jacobian of the full model": "误差估计使用完整模型的局部雅可比矩阵。",
    "The solver did not converge within the search budget.": "求解器在搜索预算内未收敛。",
    "The parameters are poorly distinguished by these samples.": "现有采样点难以区分各参数。",
    "One or more parameters are at a bound.": "至少一个参数贴近边界。",
    "Some lifetimes are close together.": "部分寿命彼此接近。",
    "The slowest lifetime exceeds the observation span.": "最长寿命超过观测跨度。",
    "Different initial guesses led to different residual costs.": "不同初值产生了不同的残差代价。",
    "Similar residual costs were found with different lifetimes.": "不同寿命组合的残差代价相近。",
    "Some fitted parameters are strongly correlated.": "部分拟合参数高度相关。",
    "Residuals show substantial correlation between adjacent samples.": "相邻采样点的残差存在明显相关。",
    "AIC and BIC are unavailable for a degenerate residual likelihood.": "残差似然退化，无法计算 AIC 和 BIC。",
    "Linear solution or fixed model.": "已求解线性参数或直接计算固定模型。",
    "The maximum number of function evaluations is exceeded.": "已达到函数求值次数上限。",
    "Tail fitting starts at or after time zero. Adjust the range or enable IRF.":
        "尾部拟合从时间零点或之后开始。请调整范围或启用 IRF。",
    "A free t0 in a tail fit requires a fixed nonzero amplitude or IRF.":
        "要拟合自由 t₀，请开启 IRF 卷积，或固定至少一个非零振幅。",
    "The lower bound of a free t0 must precede the first fitted sample.":
        "自由 t₀ 的下限必须早于第一个参与拟合的采样点。",
    "Too few usable or distinct time points for the free parameters.": "有效采样点或不同时间点太少，无法估计自由参数。",
    "No usable samples in the fitting range.": "拟合范围内没有可用采样点。",
}


def _number(value):
    return "—" if value is None or not np.isfinite(value) else format(float(value), ".7g")


def _edit_number(value):
    return "" if value is None or not np.isfinite(value) else repr(float(value))


def _parameter_label(name, unit):
    if name.startswith("tau"):
        return "τ%s (ps)" % name[3:]
    if name in ("t0", "fwhm"):
        return "%s (ps)" % {"t0": "t₀", "fwhm": "FWHM"}[name]
    return "%s (%s)" % (name, unit) if unit else name


def _parameter_names(count, background, irf):
    return _NAMES[:2 * count] + (("C",) if background else ()) + ("t0",) + (
        ("fwhm",) if irf else ())


def _resolve_y_symbol(source):
    if not isinstance(source, dict):
        return "ΔA"
    sym = str(source.get("y_symbol") or "").strip()
    if sym:
        return sym
    unit = str(source.get("signal_unit") or "").strip()
    if unit in ("", "mOD", "ΔA", "OD", "a.u."):
        return "ΔA"
    return "y"


def _model_formula(count, background, irf, values=None, *, y_symbol="ΔA"):
    """Show the selected model or the same expression with fitted values."""
    terms = []
    for i, subscript in enumerate("₁₂₃"[:count], 1):
        if values is None:
            terms.append((False, f"A{subscript} exp(−d/τ{subscript})"))
        else:
            amplitude = values[f"A{i}"]
            lifetime = values[f"tau{i}"]
            terms.append((amplitude < 0, f"{_number(abs(amplitude))} exp(−d/({_number(lifetime)} ps))"))

    decay = ("−" if terms[0][0] else "") + terms[0][1]
    decay += "".join((" − " if negative else " + ") + term for negative, term in terms[1:])
    if irf:
        width = "FWHM" if values is None else f"{_number(values['fwhm'])} ps"
        causal_decay = f"({decay})" if count > 1 else decay
        decay = f"G({width}) * [H(d) · {causal_decay}]"
    if background:
        offset = values["C"] if values is not None else 0
        decay += (" − " if offset < 0 else " + ") + ("C" if values is None else _number(abs(offset)))
    t0 = "t − t₀" if values is None else (
        ("t + " if values["t0"] < 0 else "t − ") + f"{_number(abs(values['t0']))} ps")
    prefix = str(y_symbol or "ΔA")
    return f"{prefix}(t) = {decay}    (d = {t0})"


def _record_formula(record):
    settings = record["settings"]
    values = {p.get("parameter", p["name"]): p["value"] for p in record["result"]["parameters"]}
    names = _parameter_names(settings["components"], settings.get("background"), settings.get("irf"))
    complete = all(values.get(name) is not None and np.isfinite(values[name]) for name in names)
    y_symbol = _resolve_y_symbol(record.get("source"))
    return _model_formula(settings["components"], settings.get("background"), settings.get("irf"),
                          values if complete else None, y_symbol=y_symbol)


def _freeze_candidate(item):
    return {
        **item,
        "times": np.array(item["times"], dtype=float, copy=True),
        "values": np.array(item["values"], dtype=float, copy=True),
        "source": {"label": item["label"], **deepcopy(item.get("source", {}))},
    }


def _record_average_lifetimes(record):
    if not isinstance(record, dict):
        return None
    result = record.get("result") or {}
    if "average_lifetimes" in result:
        return result.get("average_lifetimes")
    return compute_average_lifetimes(
        result.get("parameters") or (),
        converged=bool(result.get("converged", False)),
    )


def _is_mixed_sign_multicomp(record):
    if not isinstance(record, dict):
        return False
    result = record.get("result") or {}
    if not result.get("converged"):
        return False
    amps = []
    for row in (result.get("parameters") or ()):
        name = str(row.get("name") or "")
        if name.startswith("A") and name[1:].isdigit():
            try:
                val = float(row["value"])
            except (KeyError, TypeError, ValueError):
                return False
            if np.isfinite(val) and val != 0.0:
                amps.append(val)
    if len(amps) < 2:
        return False
    return not (all(a > 0.0 for a in amps) or all(a < 0.0 for a in amps))


def build_kinetics_summary_rows(records, lang="EN"):
    """Build (headers, rows) for the KineticsFitDialog summary comparison table."""
    zh = str(lang or "EN").strip().upper() == "ZH"
    headers = (
        ["曲线标签", "来源数据集", "拟合区间 (ps)", "τ₁ ± SE", "A₁ (%)",
         "τ₂ ± SE", "A₂ (%)", "τ₃ ± SE", "A₃ (%)", "C",
         "⟨τ⟩_amp ± SE", "⟨τ⟩_int ± SE", "RMSE", "AIC", "BIC", "诊断状态"]
        if zh else
        ["Curve", "Dataset", "Range (ps)", "τ₁ ± SE", "A₁ (%)",
         "τ₂ ± SE", "A₂ (%)", "τ₃ ± SE", "A₃ (%)", "C",
         "⟨τ⟩_amp ± SE", "⟨τ⟩_int ± SE", "RMSE", "AIC", "BIC", "Status"]
    )
    rows = []
    for record in (records or ()):
        if not isinstance(record, dict):
            continue
        source = record.get("source") or {}
        settings = record.get("settings") or {}
        result = record.get("result") or {}
        params = {
            str(p.get("name")): p
            for p in (result.get("parameters") or ())
            if isinstance(p, dict) and p.get("name")
        }
        range_ps = settings.get("range_ps")
        if isinstance(range_ps, (list, tuple)) and len(range_ps) == 2:
            range_str = f"{_number(range_ps[0])}–{_number(range_ps[1])}"
        else:
            range_str = "—"

        amp_items = {
            name: p["value"]
            for name, p in params.items()
            if name.startswith("A") and name[1:].isdigit()
        }
        amp_vals = np.array(list(amp_items.values()), dtype=float)
        shares = {}
        if amp_vals.size >= 1 and np.all(np.isfinite(amp_vals)) and (
                np.all(amp_vals > 0) or np.all(amp_vals < 0)):
            mags = np.abs(amp_vals)
            total_mag = float(np.sum(mags))
            if total_mag > 0:
                shares = dict(zip(amp_items, mags / total_mag * 100.0))

        comp_cells = []
        for idx in (1, 2, 3):
            tau_p = params.get(f"tau{idx}")
            if tau_p is not None:
                tau_val = _number(tau_p.get("value"))
                tau_se = tau_p.get("stderr")
                tau_str = f"{tau_val} ± {_number(tau_se)}" if tau_se is not None else tau_val
            else:
                tau_str = ""
            amp_p = params.get(f"A{idx}")
            if amp_p is not None:
                amp_val = _number(amp_p.get("value"))
                amp_str = (f"{amp_val} ({shares[f'A{idx}']:.1f}%)"
                           if f"A{idx}" in shares else amp_val)
            else:
                amp_str = ""
            comp_cells.extend([tau_str, amp_str])

        c_param = params.get("C")
        c_str = _number(c_param.get("value")) if c_param is not None else ""

        avg = _record_average_lifetimes(record)
        if avg is not None:
            amp_avg = _number(avg.get("amplitude_weighted_ps"))
            amp_avg_se = avg.get("amplitude_weighted_stderr_ps")
            amp_avg_str = f"{amp_avg} ± {_number(amp_avg_se)}" if amp_avg_se is not None else amp_avg
            int_avg = _number(avg.get("intensity_weighted_ps"))
            int_avg_se = avg.get("intensity_weighted_stderr_ps")
            int_avg_str = f"{int_avg} ± {_number(int_avg_se)}" if int_avg_se is not None else int_avg
        elif _is_mixed_sign_multicomp(record):
            undef_txt = "异号未定义" if zh else "undef (mixed sign)"
            amp_avg_str = undef_txt
            int_avg_str = undef_txt
        else:
            amp_avg_str = "—"
            int_avg_str = "—"

        if not result.get("converged"):
            status_str = "未收敛" if zh else "Not converged"
        elif any(p.get("at_bound") for p in params.values()):
            status_str = "收敛（贴边）" if zh else "Converged (at bound)"
        elif result.get("warnings"):
            status_str = "收敛（有警告）" if zh else "Converged (warnings)"
        else:
            status_str = "收敛" if zh else "Converged"

        rows.append([
            str(source.get("label") or ""),
            str(source.get("dataset") or ""),
            range_str,
            *comp_cells,
            c_str,
            amp_avg_str,
            int_avg_str,
            _number(result.get("rmse")),
            _number(result.get("aic")),
            _number(result.get("bic")),
            status_str,
        ])
    return headers, rows


class _FitSignals(QtCore.QObject):
    progress = QtCore.Signal(int, int, int, int, int)
    finished = QtCore.Signal(int, object, object)


def _fit_job(signals, job, cancel, times, values, settings_list):
    """Run only on copied inputs and report completions to the GUI thread."""
    results, errors = [], []
    try:
        from ...core.kinetics import FitCancelled, fit_kinetics

        model_count = len(settings_list)
        for index, entry in enumerate(settings_list, start=1):
            if cancel.is_set():
                break
            if isinstance(entry, tuple) and len(entry) == 4:
                c_times, c_values, settings, batch_pos = entry
            else:
                c_times, c_values, settings, batch_pos = times, values, entry, None
            signals.progress.emit(job, index, model_count, 0, 0)
            try:
                res = fit_kinetics(
                    c_times, c_values, settings, weights=settings.get("weights"),
                    is_cancelled=cancel.is_set,
                    progress=lambda done, total, idx=index: signals.progress.emit(
                        job, idx, model_count, done, total))
                if batch_pos is not None:
                    res["_batch_pos"] = batch_pos
                results.append(res)
            except FitCancelled:
                break
            except (ValueError, ArithmeticError, np.linalg.LinAlgError) as exc:
                tag = batch_pos if batch_pos is not None else settings["components"]
                errors.append((tag, str(exc)))
    except Exception as exc:  # ensure the interface recovers from optimizer failures
        errors.append((0, str(exc)))
    finally:
        signals.finished.emit(job, results if not cancel.is_set() else None, errors)


class KineticsFitDialog(QtWidgets.QDialog):
    """Edit fit settings and examine results without blocking the main window."""

    records_added = QtCore.Signal(object)
    remove_requested = QtCore.Signal(str)
    overlay_requested = QtCore.Signal(object)

    def __init__(self, parent, candidates, *, lang="EN", theme=None, records=()):
        super().__init__(parent)
        self.setObjectName("dialog_kinetics_fit")
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setModal(False)
        self._lang = lang
        self._candidates = [_freeze_candidate(item) for item in candidates]
        self._saved_input = None
        self._records = []
        self._comparisons = {}
        self._record = None
        self._record_source = None
        self._errors = []
        self._revision = 0
        self._result_revision = -1
        self._preview = None
        self._t0_auto = True
        self._cancel = None
        self._job = 0
        self._closed = False
        self._job_context = None
        self._ui_update = False
        self._regions = []
        self._checked_candidates = set()
        self._active_batch_id = None
        self._theme = plot_theme_spec("light")
        self._timer = QtCore.QTimer(self, interval=45, singleShot=True)
        self._timer.timeout.connect(self._refresh)

        self.setWindowTitle(self._t("Kinetics Fit", "动力学拟合"))
        self.resize(1220, 800)
        self.setMinimumSize(760, 570)
        layout = QtWidgets.QVBoxLayout(self)
        splitter = QtWidgets.QSplitter(self)
        layout.addWidget(splitter, 1)
        splitter.addWidget(self._build_settings())
        splitter.addWidget(self._build_results())
        splitter.setSizes([330, 890])
        splitter.setStretchFactor(1, 1)

        actions = QtWidgets.QHBoxLayout()
        self.status = QtWidgets.QLabel(self)
        self.status.setWordWrap(True)
        actions.addWidget(self.status, 1)
        self.run_button = self._button(self._t("Fit", "拟合"), lambda: self._start_fit())
        self.compare_button = self._button(
            self._t("Compare 1–3", "比较 1–3 指数"), lambda: self._start_fit(compare=True))
        self.preview_button = self._button(self._t("Preview parameters", "预览参数"), self._preview_model)
        self.stop_button = self._button(self._t("Stop", "停止"), self.cancel_fit)
        self.close_button = self._button(self._t("Close", "关闭"), self.reject)
        self.run_button.setObjectName("kinetics_fit_run")
        self.run_button.setProperty("primary", True)
        self.stop_button.setObjectName("kinetics_fit_stop")
        for button in (self.preview_button, self.run_button, self.compare_button,
                       self.stop_button, self.close_button):
            actions.addWidget(button)
        layout.addLayout(actions)

        self._outputs = _FitSignals()
        self._outputs.progress.connect(self._progress, QtCore.Qt.ConnectionType.QueuedConnection)
        self._outputs.finished.connect(self._completed, QtCore.Qt.ConnectionType.QueuedConnection)
        self._source_changed()
        self.set_records(records)
        self.set_theme(theme)
        if not self._candidates and self._records:
            self.record_combo.setCurrentIndex(1)

    def _t(self, en, zh):
        return zh if self._lang == "ZH" else en

    def _diagnostic_text(self, message):
        message = str(message)
        return self._t(message, _DIAGNOSTICS_ZH.get(message, message))

    def _button(self, caption, callback):
        button = QtWidgets.QPushButton(caption, self)
        button.setAutoDefault(False)
        button.clicked.connect(callback)
        return button

    def _build_settings(self):
        scroll = QtWidgets.QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(310)
        panel = QtWidgets.QWidget(scroll)
        panel.setObjectName("kinetics_fit_settings")
        scroll.setWidget(panel)
        column = QtWidgets.QVBoxLayout(panel)
        form = QtWidgets.QFormLayout()
        form.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
        column.addLayout(form)
        self.curve_label = QtWidgets.QLabel(self._t("Curve", "曲线"), panel)
        self.curve_combo = QtWidgets.QComboBox(panel)
        self.curve_combo.setObjectName("kinetics_fit_curve")
        self.curve_combo.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.curve_combo.setMinimumContentsLength(16)
        self.curve_combo.addItems([str(item["label"]) for item in self._candidates])
        self.curve_combo.currentIndexChanged.connect(self._source_changed)
        form.addRow(self.curve_label, self.curve_combo)
        self.source_info = QtWidgets.QLabel(panel)
        self.source_info.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.source_info.setWordWrap(True)
        form.addRow(self.source_info)

        limits = QtWidgets.QHBoxLayout()
        self.start_edit, self.end_edit = QtWidgets.QLineEdit(panel), QtWidgets.QLineEdit(panel)
        for edit in (self.start_edit, self.end_edit):
            edit.setProperty("role", "numeric")
            edit.setPlaceholderText(self._t("Auto", "自动"))
            edit.textChanged.connect(self._settings_changed)
            limits.addWidget(edit, 1)
        self.start_edit.setAccessibleName(self._t("Start time", "起始时间"))
        self.end_edit.setAccessibleName(self._t("End time", "终止时间"))
        self.fit_range_label = QtWidgets.QLabel(self._t("Fit range (ps)", "拟合范围 (ps)"), panel)
        form.addRow(self.fit_range_label, limits)
        self.point_info = QtWidgets.QLabel(panel)
        form.addRow(self.point_info)

        self.exclusions = QtWidgets.QTableWidget(0, 2, panel)
        self.exclusions.setHorizontalHeaderLabels(
            [self._t("From (ps)", "起始 (ps)"), self._t("To (ps)", "终止 (ps)")])
        self.exclusions.horizontalHeader().setSectionResizeMode(
            QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.exclusions.verticalHeader().hide()
        self.exclusions.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.exclusions.setMaximumHeight(82)
        self.exclusions.itemChanged.connect(self._settings_changed)
        column.addWidget(self.exclusions)
        exclude_buttons = QtWidgets.QHBoxLayout()
        self.add_excl_button = self._button(
            self._t("Add exclusion", "添加排除区间"), self._add_exclusion)
        self.rm_excl_button = self._button(self._t("Remove", "移除"), self._remove_exclusion)
        exclude_buttons.addWidget(self.add_excl_button)
        exclude_buttons.addWidget(self.rm_excl_button)
        column.addLayout(exclude_buttons)

        self.fits_group = QtWidgets.QGroupBox(self._t("Curve fits", "曲线拟合列表"), panel)
        fits = self.fits_group
        fits_layout = QtWidgets.QVBoxLayout(fits)
        fits_layout.setContentsMargins(0, 0, 0, 0)
        list_toolbar = QtWidgets.QHBoxLayout()
        self.select_all_button = self._button(
            self._t("Select All", "全选"), self._select_all_candidates)
        self.select_all_button.setObjectName("kinetics_fit_select_all")
        self.clear_selection_button = self._button(
            self._t("Clear", "清空"), self._clear_checked_candidates)
        self.clear_selection_button.setObjectName("kinetics_fit_clear_selection")
        self.delete_button = self._button("", self._remove_selected_fit)
        self.delete_button.setObjectName("kinetics_fit_delete")
        self.delete_button.setProperty("role", "icon")
        self.delete_button.setFixedSize(26, 26)
        self.delete_button.setIconSize(QtCore.QSize(17, 17))
        self.delete_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.delete_button.setAccessibleName(self._t("Delete selected fit", "删除选中的拟合"))
        self.delete_button.setToolTip(self.delete_button.accessibleName())
        list_toolbar.addWidget(self.select_all_button)
        list_toolbar.addWidget(self.clear_selection_button)
        list_toolbar.addStretch(1)
        list_toolbar.addWidget(self.delete_button)
        fits_layout.addLayout(list_toolbar)
        self.fit_list = QtWidgets.QTableWidget(0, 2, fits)
        self.fit_list.setObjectName("kinetics_fit_list")
        self.fit_list.setHorizontalHeaderLabels(
            [self._t("File / curve", "文件 / 曲线"), self._t("Fit model", "拟合模型")])
        self.fit_list.verticalHeader().hide()
        self.fit_list.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.fit_list.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.fit_list.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.fit_list.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.fit_list.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.fit_list.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.fit_list.currentCellChanged.connect(self._select_list_row)
        self.fit_list.cellClicked.connect(self._list_clicked)
        self.fit_list.itemChanged.connect(self._on_fit_list_item_changed)
        self.fit_list.itemSelectionChanged.connect(self._update_buttons)
        fits_layout.addWidget(self.fit_list)
        batch_row = QtWidgets.QHBoxLayout()
        self.batch_range_mode = QtWidgets.QComboBox(fits)
        self.batch_range_mode.setObjectName("kinetics_fit_batch_range_mode")
        self.batch_range_mode.addItem(self._t("Range: Per-curve", "区间：按各曲线"), "per_curve")
        self.batch_range_mode.addItem(self._t("Range: Shared", "区间：共享当前"), "shared")
        self.batch_range_mode.setToolTip(self._t(
            "Choose whether batch fitting uses each curve's own time span or the active shared fit range.",
            "选择批量拟合时使用各曲线自身时间范围，还是强制共享当前输入的起止范围。"))
        self.batch_fit_button = self._button(
            self._t("Batch Fit Selected…", "批量拟合选中曲线…"), self._start_batch_fit)
        self.batch_fit_button.setObjectName("kinetics_fit_batch_fit")
        batch_row.addWidget(self.batch_range_mode)
        batch_row.addWidget(self.batch_fit_button, 1)
        fits_layout.addLayout(batch_row)
        column.addWidget(fits, 1)
        return scroll

    def _build_parameters(self, tabs):
        panel = QtWidgets.QWidget(tabs)
        column = QtWidgets.QVBoxLayout(panel)
        options = QtWidgets.QHBoxLayout()
        self.model_label = QtWidgets.QLabel(self._t("Fit model", "拟合模型"), panel)
        model_label = self.model_label
        self.model = QtWidgets.QComboBox(panel)
        self.model.addItems([self._t("1 exponential", "单指数"),
                             self._t("2 exponentials", "双指数"),
                             self._t("3 exponentials", "三指数")])
        self.model.currentIndexChanged.connect(self._settings_changed)
        model_label.setBuddy(self.model)
        options.addWidget(model_label)
        options.addWidget(self.model)
        self.background = QtWidgets.QCheckBox(self._t("Constant background", "常数背景"), panel)
        self.background.toggled.connect(self._settings_changed)
        options.addWidget(self.background)
        self.irf = QtWidgets.QCheckBox(self._t("Gaussian IRF", "高斯 IRF 卷积"), panel)
        self.irf.setToolTip(self._t("Enter the calibrated FWHM in ps. A fixed width and t₀ are the default.",
                                   "填写标定的 FWHM（ps）。默认固定宽度和 t₀。"))
        self.irf.toggled.connect(self._settings_changed)
        options.addWidget(self.irf)
        options.addStretch(1)
        column.addLayout(options)
        self.formula = QtWidgets.QLabel(panel)
        self.formula.setObjectName("kinetics_fit_formula")
        self.formula.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.formula.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        self.formula.setWordWrap(True)
        column.addWidget(self.formula)

        self.params = QtWidgets.QTableWidget(len(_NAMES), 8, panel)
        self.params.setObjectName("kinetics_fit_parameters")
        self.params.setHorizontalHeaderLabels([
            self._t("Initial", "初值"), self._t("Lower", "下限"),
            self._t("Upper", "上限"), self._t("Fixed", "固定"),
            self._t("Fit value", "拟合值"), self._t("A share", "A 占比"),
            self._t("Std. error", "标准误"), self._t("Boundary", "边界"),
        ])
        header = self.params.horizontalHeader()
        header.setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        for col in (3, 5, 7):
            header.setSectionResizeMode(col, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.params.verticalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Fixed)
        self.params.verticalHeader().setDefaultSectionSize(25)
        self.params.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.params.setToolTip(self._t(
            "Click an initial value or bound to edit it. Leave initial values blank for automatic estimates. "
            "Free amplitudes and background use "
            "their initial values only in the preview. Leave bounds blank for the defaults.",
            "点击初值或上下限可直接修改。初值留空时自动估计。"
            "自由振幅及背景的初值用于预览。上下限留空时采用默认值。"))
        self.params.horizontalHeaderItem(5).setToolTip(self._t(
            "Fraction of total amplitude when all fitted amplitudes have the same sign.",
            "各拟合振幅同为正值或同为负值时，显示该振幅占总振幅的百分比。"))
        self.params.cellClicked.connect(self._edit_parameter)
        self.params.itemChanged.connect(self._parameter_changed)
        column.addWidget(self.params)
        self.avg_lifetime_label = QtWidgets.QLabel(panel)
        self.avg_lifetime_label.setObjectName("kinetics_fit_avg_lifetime")
        self.avg_lifetime_label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.avg_lifetime_label.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        self.avg_lifetime_label.setWordWrap(True)
        column.addWidget(self.avg_lifetime_label)
        self._reset_params({})
        return panel

    def _build_summary_page(self, tabs):
        page = QtWidgets.QWidget(tabs)
        layout = QtWidgets.QVBoxLayout(page)
        toolbar = QtWidgets.QHBoxLayout()
        self.copy_summary_button = self._button(
            self._t("Copy Table", "复制表格"), self._copy_summary_table)
        self.copy_summary_button.setObjectName("kinetics_fit_copy_summary")
        self.export_summary_button = self._button(
            self._t("Export Summary CSV", "导出汇总 CSV"), self._export_summary_csv)
        self.export_summary_button.setObjectName("kinetics_fit_export_summary")
        toolbar.addWidget(self.copy_summary_button)
        toolbar.addWidget(self.export_summary_button)
        toolbar.addStretch(1)
        layout.addLayout(toolbar)
        self.summary_table = QtWidgets.QTableWidget(0, 16, page)
        self.summary_table.setObjectName("kinetics_fit_summary_table")
        self.summary_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.summary_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.summary_table.verticalHeader().hide()
        self.summary_table.horizontalHeader().setSectionResizeMode(
            QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.summary_table, 1)
        return page

    def _build_results(self):
        panel = QtWidgets.QWidget(self)
        column = QtWidgets.QVBoxLayout(panel)
        column.setContentsMargins(8, 0, 0, 0)
        top = QtWidgets.QHBoxLayout()
        self.record_combo = QtWidgets.QComboBox(panel)
        self.record_combo.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.record_combo.setMinimumContentsLength(18)
        self.record_combo.currentIndexChanged.connect(self._select_record)
        top.addWidget(self.record_combo, 1)
        self.log_scale = QtWidgets.QCheckBox(self._t("Log time", "对数时间轴"), panel)
        self.log_scale.toggled.connect(lambda: self._refresh(reset_plot=True))
        top.addWidget(self.log_scale)
        self.overlay_button = self._button(
            self._t("Overlay", "叠加主图"), lambda: self.overlay_requested.emit(self._record))
        self.csv_button = self._button(self._t("Export CSV", "导出 CSV"), self._export_csv)
        self.copy_plot_button = self._button(ui_text(self._lang, "copy_plot"), self._copy_plot)
        self.copy_plot_button.setObjectName("kinetics_fit_copy_plot")
        self.save_figure_button = self._button(ui_text(self._lang, "save_figure"), self._save_figure)
        self.save_figure_button.setObjectName("kinetics_fit_save_figure")
        self.origin_button = self._button(ui_text(self._lang, "send_to_origin"), self._send_to_origin)
        self.origin_button.setObjectName("kinetics_fit_send_origin")
        top.addWidget(self.overlay_button)
        top.addWidget(self.csv_button)
        top.addWidget(self.copy_plot_button)
        top.addWidget(self.save_figure_button)
        top.addWidget(self.origin_button)
        column.addLayout(top)
        vertical = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical, panel)
        column.addWidget(vertical, 1)
        graphs = QtWidgets.QWidget(vertical)
        plots = QtWidgets.QVBoxLayout(graphs)
        plots.setContentsMargins(0, 0, 0, 0)
        plots.setSpacing(0)
        self.plot = pg.PlotWidget(graphs)
        self.residual_plot = pg.PlotWidget(graphs)
        self.residual_plot.setXLink(self.plot)
        self.plot.getPlotItem().getAxis("bottom").setStyle(showValues=False)
        for graph, weight in ((self.plot, 2), (self.residual_plot, 1)):
            graph.setMinimumHeight(120 if graph is self.residual_plot else 90)
            graph.getPlotItem().hideButtons()
            graph.getViewBox().setMouseEnabled(x=True, y=True)
            graph.getViewBox().sigXRangeChanged.connect(self._update_axes)
            plots.addWidget(graph, weight)
        self.data_curve = self.plot.plot(connect="finite", symbol="o", symbolSize=4)
        self.used_curve = self.plot.plot(pen=None, symbol="o", symbolSize=5)
        self.fit_curve = self.plot.plot(connect="finite")
        self.preview_curve = self.plot.plot(connect="finite")
        self.residual_curve = self.residual_plot.plot(pen=None, symbol="o", symbolSize=4)
        self.zero = pg.InfiniteLine(pos=0, angle=0)
        self.residual_plot.addItem(self.zero, ignoreBounds=True)
        self.legend = self.plot.addLegend(offset=(12, 10))
        for curve, label in ((self.data_curve, self._t("Input", "输入")),
                             (self.used_curve, self._t("Included", "参与拟合")),
                             (self.fit_curve, self._t("Fit", "拟合"))):
            self.legend.addItem(curve, label)

        self.fit_region = pg.LinearRegionItem(movable=True)
        self.fit_region.setZValue(-10)
        self.fit_region.sigRegionChangeFinished.connect(self._range_dragged)
        self.plot.addItem(self.fit_region, ignoreBounds=True)
        vertical.addWidget(graphs)

        tabs = self.result_tabs = QtWidgets.QTabWidget(vertical)
        tabs.setObjectName("kinetics_fit_tabs")
        self.parameter_page = self._build_parameters(tabs)
        tabs.addTab(self.parameter_page, self._t("Parameters", "参数"))
        self.diagnostics = QtWidgets.QPlainTextEdit(tabs)
        self.diagnostics.setObjectName("kinetics_fit_diagnostics")
        self.diagnostics.setReadOnly(True)
        tabs.addTab(self.diagnostics, self._t("Diagnostics", "诊断"))
        self.summary_page = self._build_summary_page(tabs)
        tabs.addTab(self.summary_page, self._t("Summary Table", "汇总对比表"))
        vertical.addWidget(tabs)
        vertical.setSizes([435, 290])
        vertical.setStretchFactor(0, 1)
        return panel

    def set_theme(self, theme):
        self._theme = theme if isinstance(theme, dict) else plot_theme_spec(theme or "light")
        spec = self._theme
        self.delete_button.setIcon(icons.delete_icon(spec["muted"], spec["accent"]))
        for graph in (self.plot, self.residual_plot):
            apply_plot_style(graph, spec)
        self.data_curve.setPen(pg.mkPen(spec["muted"], width=1))
        self.data_curve.setSymbolBrush(spec["muted"])
        self.data_curve.setSymbolPen(None)
        self.used_curve.setSymbolBrush(spec["tr"])
        self.used_curve.setSymbolPen(None)
        self.fit_curve.setPen(pg.mkPen(spec["accent"], width=2))
        self.preview_curve.setPen(pg.mkPen(spec["marker"], width=2, style=QtCore.Qt.PenStyle.DashLine))
        self.residual_curve.setSymbolBrush(spec["tr"])
        self.residual_curve.setSymbolPen(None)
        self.zero.setPen(pg.mkPen(spec["axis"], style=QtCore.Qt.PenStyle.DashLine))
        self.legend.setBrush(pg.mkBrush(spec["legend_bg"]))
        self.legend.setPen(pg.mkPen(spec["legend_edge"]))
        self.legend.setLabelTextColor(spec["text"])
        for _, label in self.legend.items:
            label.setText(label.text)
        range_color = pg.mkColor(spec["accent"])
        range_color.setAlpha(35)
        self.fit_region.setBrush(pg.mkBrush(range_color))
        range_color.setAlpha(55)
        self.fit_region.setHoverBrush(pg.mkBrush(range_color))
        self._refresh()

    def _active_source(self):
        index = self.curve_combo.currentIndex()
        if 0 <= index < len(self._candidates):
            return self._candidates[index]
        return self._saved_input

    def select_candidate(self, candidate):
        """Select a curve chosen explicitly in the main plot's legend."""
        item = _freeze_candidate(candidate)
        for index, existing in enumerate(self._candidates):
            if (existing["source"] == item["source"]
                    and existing.get("range_ps") == item.get("range_ps")
                    and np.array_equal(existing["times"], item["times"], equal_nan=True)
                    and np.array_equal(existing["values"], item["values"], equal_nan=True)):
                if self.curve_combo.currentIndex() != index:
                    self.curve_combo.setCurrentIndex(index)
                return
        index = len(self._candidates)
        self._candidates.append(item)
        with QtCore.QSignalBlocker(self.curve_combo):
            self.curve_combo.insertItem(index, item["label"])
        if self.curve_combo.currentIndex() == index:
            self._source_changed()
        else:
            self.curve_combo.setCurrentIndex(index)

    def _reset_params(self, params):
        t0 = params.get("t0", {})
        self._t0_auto = t0.get("range_start", t0.get("initial") is None)
        with QtCore.QSignalBlocker(self.params):
            for row, name in enumerate(_NAMES):
                setting = params.get(name, {})
                for col, field in enumerate(("initial", "lower", "upper")):
                    item = QtWidgets.QTableWidgetItem(_edit_number(setting.get(field)))
                    self.params.setItem(row, col, item)
                fixed = QtWidgets.QTableWidgetItem()
                fixed.setFlags(QtCore.Qt.ItemFlag.ItemIsEnabled | QtCore.Qt.ItemFlag.ItemIsUserCheckable
                               | QtCore.Qt.ItemFlag.ItemIsSelectable)
                fixed.setCheckState(QtCore.Qt.CheckState.Checked if setting.get(
                    "fixed", name in ("t0", "fwhm")) else QtCore.Qt.CheckState.Unchecked)
                self.params.setItem(row, 3, fixed)
            self.params.item(_T0_ROW, 0).setToolTip(self._t(
                "Clear to follow the start of the fit range.",
                "清空此值可恢复跟随拟合范围的起点。"))
            self.params.item(_T0_ROW, 3).setToolTip(self._t(
                "With t₀ free, enable IRF or fix a nonzero amplitude.",
                "取消固定 t₀ 时，请开启 IRF 或固定一个非零振幅。"))

    def _edit_parameter(self, row, col):
        if col < 3:
            self.params.editItem(self.params.item(row, col))

    def _parameter_changed(self, item):
        if item.column() < 4:
            if item.row() == _T0_ROW and item.column() == 0:
                self._t0_auto = not item.text().strip()
            self._settings_changed()

    def _source_changed(self):
        if self._ui_update:
            return
        item = self._active_source()
        if item is None:
            return
        default_bg = bool(
            item.get(
                "default_background",
                (item.get("source") or {}).get("kind") == "peak_tracking",
            )
        )
        self._load_settings(
            {"range_ps": item.get("range_ps"), "background": default_bg}, item
        )
        self._record = self._record_source = None
        self._errors = []
        self.preview_button.show()
        if self._cancel is None:
            self.status.clear()
        self._settings_changed()
        self.set_records(self._records)
        self._render_result()
        self.result_tabs.setCurrentWidget(self.parameter_page)
        self._refresh(reset_plot=True)

    def _load_settings(self, settings, item):
        self._ui_update = True
        try:
            self.model.setCurrentIndex(settings.get("components", 1) - 1)
            self.background.setChecked(settings.get("background", False))
            self.irf.setChecked(settings.get("irf", False))
            self._reset_params(settings.get("params", {}))
            limits = settings.get("range_ps")
            if limits is None:
                limits = self._default_limits(item, irf=bool(settings.get("irf", False)))
            self.start_edit.setText(_edit_number(limits[0]))
            self.end_edit.setText(_edit_number(limits[1]))
            self.exclusions.setRowCount(0)
            for lo, hi in settings.get("exclude_ps", ()):
                self._append_exclusion(lo, hi)
        finally:
            self._ui_update = False

    def _data_limits(self, item):
        times = np.asarray(item["times"], dtype=float)
        values = np.asarray(item["values"], dtype=float)
        finite_pair = times[np.isfinite(times) & np.isfinite(values)]
        if finite_pair.size:
            return float(finite_pair.min()), float(finite_pair.max())
        finite = times[np.isfinite(times)]
        if finite.size:
            return float(finite.min()), float(finite.max())
        return None, None

    def _default_limits(self, item, *, irf=False):
        if not irf:
            peak_limits = default_tail_range(item["times"], item["values"])
            if peak_limits is not None:
                return peak_limits
        return self._data_limits(item)

    def _append_exclusion(self, lo, hi):
        row = self.exclusions.rowCount()
        self.exclusions.insertRow(row)
        self.exclusions.setItem(row, 0, QtWidgets.QTableWidgetItem(_edit_number(lo)))
        self.exclusions.setItem(row, 1, QtWidgets.QTableWidgetItem(_edit_number(hi)))
        self.exclusions.selectRow(row)

    def _add_exclusion(self):
        if self._active_source() is None:
            return
        try:
            lo, hi = self._current_limits() or self._data_limits(self._active_source())
        except ValueError:
            lo, hi = self._data_limits(self._active_source())
        if lo is None or hi is None or not lo < hi:
            return
        mid = lo + (hi - lo) / 2
        self._append_exclusion(mid - (hi - lo) / 20, mid + (hi - lo) / 20)

    def _remove_exclusion(self):
        for row in sorted({index.row() for index in self.exclusions.selectedIndexes()}, reverse=True):
            self.exclusions.removeRow(row)
        self._settings_changed()

    def _float(self, text):
        if not text.strip():
            return None
        try:
            value = float(text)
            if np.isfinite(value):
                return value
        except ValueError:
            pass
        raise ValueError(self._t("Enter finite numbers in the settings.", "请输入有限数值。"))

    def _current_limits(self):
        lo, hi = (self._float(edit.text()) for edit in (self.start_edit, self.end_edit))
        if lo is None and hi is None:
            return None
        if lo is None or hi is None or lo >= hi:
            raise ValueError(self._t("Enter a start time smaller than the end time.",
                                     "请输入小于终止时间的起始时间。"))
        return lo, hi

    def _intervals(self):
        intervals = []
        for row in range(self.exclusions.rowCount()):
            lo, hi = (self._float(self.exclusions.item(row, col).text()) for col in (0, 1))
            if lo is None or hi is None or lo > hi:
                raise ValueError(self._t("Enter two ordered values for each exclusion.",
                                         "请为每个排除区间填写起止时间。"))
            intervals.append((lo, hi))
        return intervals

    def _settings(self, *, include_range=True):
        count = self.model.currentIndex() + 1
        irf = self.irf.isChecked()
        background = self.background.isChecked()
        limits = self._current_limits() if include_range else None
        params = {}
        for name in _parameter_names(count, background, irf):
            row = _NAMES.index(name)
            fields = {key: self._float(self.params.item(row, col).text())
                      for col, key in enumerate(("initial", "lower", "upper"))}
            fixed = self.params.item(row, 3).checkState() == QtCore.Qt.CheckState.Checked
            if name == "t0" and self._t0_auto:
                if include_range:
                    fields["initial"] = (limits or self._data_limits(self._active_source()))[0]
                else:
                    fields["initial"] = None
                fields["range_start"] = True
            params[name] = {**fields, "fixed": fixed}
        return {"components": count, "background": background, "irf": irf,
                "range_ps": limits, "exclude_ps": self._intervals(),
                "params": params}

    def _settings_changed(self):
        if self._ui_update:
            return
        self._revision += 1
        self._preview = None
        self._timer.start()
        if self._record is not None and self._cancel is None:
            self.status.setText(self._t("Settings changed. Fit again to update the result.",
                                        "设置已更改，重新拟合后可更新结果。"))

    def _refresh(self, reset_plot=False):
        self._update_buttons()
        item = self._active_source()
        if item is None:
            return
        source = item["source"]
        unit = str(source.get("signal_unit") or "")
        recipe = source.get("extraction") or {}
        tags = [str(source[key]) for key in ("dataset", "chirp_mode") if source.get(key)]
        if recipe.get("range"):
            tags.append("–".join(_number(value) for value in recipe["range"]) + " nm")
        if unit:
            tags.append(unit)
        if source.get("normalized"):
            tags.append(self._t("Normalized", "已归一化"))
        operations = [
            str(step.get("op")) for step in (source.get("processing") or []) if step.get("op")
        ]
        if operations:
            tags.append(" → ".join(operations))
        self.source_info.setText(" · ".join(tags))
        self.source_info.setToolTip(str(source.get("origin") or ""))
        count, background, irf = (self.model.currentIndex() + 1, self.background.isChecked(),
                                  self.irf.isChecked())
        names = _parameter_names(count, background, irf)
        self.params.setVerticalHeaderLabels([_parameter_label(name, unit) for name in _NAMES])
        for row, name in enumerate(_NAMES):
            self.params.setRowHidden(row, name not in names)
        if self._t0_auto:
            try:
                first = (self._current_limits() or self._data_limits(item))[0]
            except ValueError:
                first = None
            with QtCore.QSignalBlocker(self.params):
                self.params.item(_T0_ROW, 0).setText(_edit_number(first))
        current_fit = self._record is not None and self._result_revision == self._revision
        y_symbol = _resolve_y_symbol(source)
        self.formula.setText(_record_formula(self._record) if current_fit
                             else _model_formula(count, background, irf, y_symbol=y_symbol))
        times, values = item["times"], item["values"]
        try:
            from ...core.kinetics import fit_mask

            mask = fit_mask(times, values, self._settings())
            self.point_info.setText(self._t("%d / %d samples included", "参与拟合 %d / %d 点")
                                    % (np.count_nonzero(mask), mask.size))
        except ValueError as exc:
            mask = np.zeros(len(times), dtype=bool)
            self.point_info.setText(self._t("Check range and parameters", "请检查范围与参数"))
            self.point_info.setToolTip(self._diagnostic_text(exc))
        else:
            self.point_info.setToolTip("")
        self._draw(times, values, mask, reset_plot)

    def _scale(self):
        return "log" if self.log_scale.isChecked() else "linear"

    def _update_axes(self, *_):
        for widget in (self.plot, self.residual_plot):
            graph = widget.getPlotItem()
            lo, hi = graph.getViewBox().viewRange()[0]
            apply_time_axis(graph, lo, hi, self._scale(), self._theme)

    def _draw(self, times, values, mask, reset_plot):
        x = transform_time_axes(times, self._scale())
        order = np.argsort(x, kind="stable")
        valid = np.isfinite(x) & np.isfinite(values)
        data_valid = np.isfinite(x[order])
        if np.any(valid):
            self.data_curve.setData(x[order][data_valid], values[order][data_valid])
        else:
            self.data_curve.setData([], [])
        self.used_curve.setData(x[valid & mask], values[valid & mask])
        self.fit_curve.setData([], [])
        self.residual_curve.setData([], [])
        if self._record is not None and self._record_source is self._active_source():
            result = self._record["result"]
            old_mask = np.asarray(result["mask"], dtype=bool)
            prediction = np.asarray(result["predicted"], dtype=float)
            residuals = np.asarray(result["residuals"], dtype=float)
            fit_valid = np.isfinite(x[order]) & np.isfinite(prediction[order])
            if np.any(fit_valid):
                self.fit_curve.setData(x[order][fit_valid], prediction[order][fit_valid])
            res_valid = valid & old_mask & np.isfinite(residuals)
            if np.any(res_valid):
                self.residual_curve.setData(x[res_valid], residuals[res_valid])
        if self._preview is not None:
            prev_valid = data_valid & np.isfinite(self._preview[order])
            if np.any(prev_valid):
                self.preview_curve.setData(x[order][data_valid], self._preview[order][data_valid])
            else:
                self.preview_curve.setData([], [])
            if self.legend.getLabel(self.preview_curve) is None:
                self.legend.addItem(self.preview_curve, self._t("Preview", "预览"))
        else:
            self.preview_curve.setData([], [])
            self.legend.removeItem(self.preview_curve)
        source = self._active_source()["source"]
        unit = str(source.get("signal_unit") or "ΔA")
        y_symbol = _resolve_y_symbol(source)
        if str(source.get("y_symbol") or "").strip():
            y_label = f"{y_symbol} ({unit})" if unit else y_symbol
        else:
            y_label = unit
        set_axis_label(self.plot.getPlotItem(), "left", y_label, self._theme)
        set_axis_label(self.residual_plot.getPlotItem(), "left",
                       self._t("Residual (%s)", "残差 (%s)") % unit, self._theme)
        set_axis_label(self.residual_plot.getPlotItem(), "bottom",
                       self._t("Delay (ps)", "延迟 (ps)"), self._theme)
        self._sync_regions(times)
        if reset_plot:
            self.plot.getViewBox().autoRange()
            self.residual_plot.getViewBox().enableAutoRange(axis="y")
        self._update_axes()

    def _sync_regions(self, times):
        positive = times[np.isfinite(times) & (times > 0)]
        floor = float(positive.min()) if positive.size else None

        def show(region, endpoints):
            if endpoints is None or any(value is None for value in endpoints):
                region.hide()
                return
            lo, hi = endpoints
            if self.log_scale.isChecked():
                if floor is None or hi <= 0:
                    region.hide()
                    return
                lo = lo if lo > 0 else min(floor, hi)
                lo, hi = np.log10((lo, hi))
            with QtCore.QSignalBlocker(region):
                region.setRegion((lo, hi))
            region.show()

        try:
            limits = self._current_limits()
        except ValueError:
            limits = None
        show(self.fit_region, limits or self._data_limits(self._active_source()))
        try:
            intervals = self._intervals()
        except ValueError:
            intervals = []
        while len(self._regions) > len(intervals):
            self.plot.removeItem(self._regions.pop())
        while len(self._regions) < len(intervals):
            row = len(self._regions)
            region = pg.LinearRegionItem(movable=True, brush=pg.mkBrush(210, 105, 45, 62),
                                         pen=pg.mkPen(210, 105, 45, 155))
            region.setZValue(-8)
            region.sigRegionChangeFinished.connect(lambda item, index=row: self._exclusion_dragged(index, item))
            self.plot.addItem(region, ignoreBounds=True)
            self._regions.append(region)
        for region, endpoints in zip(self._regions, intervals):
            show(region, endpoints)

    def _region_times(self, region, previous):
        current = region.getRegion()
        if not self.log_scale.isChecked():
            return current
        lo, hi = (float(10.0 ** value) for value in current)
        # Keep an invisible lower endpoint if only the right edge was moved.
        if previous and previous[0] is not None and previous[0] <= 0:
            times = self._active_source()["times"]
            positive = times[np.isfinite(times) & (times > 0)]
            if positive.size and np.isclose(lo, min(float(positive.min()), previous[1]),
                                             rtol=1e-10, atol=0):
                lo = previous[0]
        return lo, hi

    def _range_dragged(self, region):
        try:
            previous = self._current_limits()
        except ValueError:
            previous = None
        lo, hi = self._region_times(region, previous)
        self.start_edit.setText(_edit_number(lo))
        self.end_edit.setText(_edit_number(hi))

    def _exclusion_dragged(self, row, region):
        try:
            previous = self._intervals()[row]
        except (ValueError, IndexError):
            return
        values = self._region_times(region, previous)
        for col, value in enumerate(values):
            self.exclusions.item(row, col).setText(_edit_number(value))

    def _preview_model(self):
        item = self._active_source()
        if item is None:
            return
        try:
            from ...core.kinetics import preview_kinetics

            self._preview = preview_kinetics(item["times"], item["values"], self._settings())
        except (ValueError, ArithmeticError, np.linalg.LinAlgError, ImportError) as exc:
            self.status.setText(self._diagnostic_text(exc))
            return
        self._refresh()

    def _start_fit(self, *, compare=False):
        item = self._active_source()
        if item is None or self._cancel is not None:
            return
        try:
            settings = self._settings()
        except ValueError as exc:
            self.status.setText(self._diagnostic_text(exc))
            return
        if item.get("weights") is not None:
            settings.update(weights=item["weights"], absolute_weights=item["absolute_weights"])
        counts = range(1, 4) if compare else (settings["components"],)
        options = []
        for count in counts:
            names = _parameter_names(count, settings["background"], settings["irf"])
            options.append({**settings, "components": count,
                            "params": {name: settings["params"][name] for name in names
                                       if name in settings["params"]}})
        self._job += 1
        self._cancel = threading.Event()
        arrays = item["times"].copy(), item["values"].copy()
        self._job_context = ("single", item, deepcopy(item["source"]), arrays, self._revision, compare)
        self.preview_button.hide()
        self._preview = None
        self.preview_curve.setData([], [])
        self.legend.removeItem(self.preview_curve)
        self.status.setText(self._t("Fitting…", "拟合中…"))
        self._update_buttons()
        threading.Thread(target=_fit_job, args=(
            self._outputs, self._job, self._cancel, *arrays, options),
            name="KineticsFit", daemon=True).start()

    def _start_batch_fit(self):
        if self._cancel is not None:
            return
        indices = [idx for idx in sorted(self._checked_candidates)
                   if 0 <= idx < len(self._candidates)]
        if not indices:
            self.status.setText(self._t(
                "Check one or more curves in the list to batch fit.",
                "请先在列表中勾选一条或多条曲线再批量拟合。"))
            return
        try:
            use_shared = self.batch_range_mode.currentData() == "shared"
            base_settings = self._settings(include_range=use_shared)
            explicit_limits = base_settings["range_ps"] if use_shared else None
        except ValueError as exc:
            self.status.setText(self._diagnostic_text(exc))
            return
        count = base_settings["components"]
        background = base_settings["background"]
        irf = base_settings["irf"]
        names = _parameter_names(count, background, irf)
        base_params = {name: deepcopy(base_settings["params"][name])
                       for name in names if name in base_settings["params"]}
        tasks = []
        batch_items = []
        for batch_pos, cand_idx in enumerate(indices):
            cand = self._candidates[cand_idx]
            cand_range = explicit_limits if explicit_limits is not None else cand.get("range_ps")
            cand_limits = cand_range or self._default_limits(cand, irf=irf)
            cand_params = deepcopy(base_params)
            if self._t0_auto and "t0" in cand_params:
                cand_params["t0"] = {
                    **cand_params["t0"],
                    "initial": cand_limits[0],
                    "range_start": True,
                }
            cand_settings = {
                "components": count,
                "background": background,
                "irf": irf,
                "range_ps": list(cand_range) if cand_range is not None else None,
                "exclude_ps": deepcopy(base_settings["exclude_ps"]),
                "params": cand_params,
            }
            if cand.get("weights") is not None:
                cand_settings.update(
                    weights=cand["weights"],
                    absolute_weights=cand["absolute_weights"],
                )
            arrays = (cand["times"].copy(), cand["values"].copy())
            batch_items.append((cand, deepcopy(cand["source"]), arrays, cand_idx))
            tasks.append((arrays[0], arrays[1], cand_settings, batch_pos))

        self._job += 1
        self._cancel = threading.Event()
        self._job_context = ("batch", batch_items, uuid4().hex, self._revision)
        self.preview_button.hide()
        self._preview = None
        self.preview_curve.setData([], [])
        self.legend.removeItem(self.preview_curve)
        self.status.setText(self._t(
            "Batch fitting %d curve(s)…", "正在批量拟合 %d 条曲线…") % len(tasks))
        self._update_buttons()
        threading.Thread(target=_fit_job, args=(
            self._outputs, self._job, self._cancel, None, None, tasks),
            name="KineticsBatchFit", daemon=True).start()

    def cancel_fit(self):
        if self._cancel is not None:
            self._cancel.set()
            self.status.setText(self._t("Stopping…", "正在停止…"))
            self._update_buttons()

    def done(self, code):
        self.cancel_fit()
        self._closed = True
        super().done(code)

    def closeEvent(self, event):
        self.cancel_fit()
        self._closed = True
        super().closeEvent(event)

    @QtCore.Slot(int, int, int, int, int)
    def _progress(self, job, index, total, starts_done, starts_total):
        if not self._closed and job == self._job and self._cancel and not self._cancel.is_set():
            if starts_total:
                self.status.setText(self._t("Model %d/%d · Start %d/%d",
                                             "模型 %d/%d · 起点 %d/%d")
                                    % (index, total, starts_done, starts_total))
            else:
                self.status.setText(self._t("Fitting model %d of %d…", "正在拟合模型 %d / %d…")
                                    % (index, total))

    @QtCore.Slot(int, object, object)
    def _completed(self, job, results, errors):
        if self._closed or job != self._job:
            return
        cancelled = self._cancel.is_set() or results is None
        self._cancel = None
        context = self._job_context
        self._job_context = None
        self._update_buttons()
        if cancelled:
            self.status.setText(self._t("Fit stopped.", "拟合已停止。"))
            return
        if context and context[0] == "batch":
            _, batch_items, batch_fit_id, revision = context
            self._errors = [
                (batch_items[tag][0]["label"] if isinstance(tag, int) and 0 <= tag < len(batch_items) else tag, msg)
                for tag, msg in errors
            ]
            if not results:
                self.status.setText(
                    self._diagnostic_text(errors[0][1]) if errors
                    else self._t("Batch fit failed.", "批量拟合失败。"))
                self._render_result()
                self.result_tabs.setCurrentWidget(self.diagnostics)
                return
            latest = []
            latest_by_cand_idx = {}
            for result in results:
                pos = result.pop("_batch_pos", 0)
                cand, source, arrays, cand_idx = batch_items[pos]
                rec = {
                    "id": uuid4().hex, "version": 1, "source": deepcopy(source),
                    "input": {"times": arrays[0], "values": arrays[1]},
                    "settings": result.pop("settings"), "result": result,
                    "batch_fit_id": batch_fit_id,
                }
                latest.append(rec)
                latest_by_cand_idx[cand_idx] = rec
            self._active_batch_id = batch_fit_id
            active = self._active_source()
            active_idx = self.curve_combo.currentIndex()
            if (0 <= active_idx < len(self._candidates)
                    and self._candidates[active_idx] is active
                    and active_idx in latest_by_cand_idx):
                self._record = latest_by_cand_idx[active_idx]
                self._record_source = active
            else:
                self._record = None
                self._record_source = None
            self._result_revision = revision
            self.set_records(latest + self._records)
            self.records_added.emit(latest)
            self._render_result()
            self._refresh()
            n_ok = len(latest)
            n_err = len(errors)
            if n_err:
                self.status.setText(self._t(
                    "Batch fit finished: %d succeeded, %d failed.",
                    "批量拟合完成：%d 条成功，%d 条失败。") % (n_ok, n_err))
            else:
                self.status.setText(self._t(
                    "Batch fit complete (%d curves).",
                    "批量拟合完成（共 %d 条曲线）。") % n_ok)
            self.result_tabs.setCurrentWidget(self.summary_page)
            return

        _, item, source, arrays, revision, compare = context
        self._errors = errors
        if not results:
            self.status.setText(self._diagnostic_text(errors[0][1]) if errors
                                else self._t("Fit failed.", "拟合失败。"))
            self._render_result()
            self.result_tabs.setCurrentWidget(self.diagnostics)
            return
        comparison_id = uuid4().hex if (compare or len(results) > 1) else None
        latest = [{
            "id": uuid4().hex, "version": 1, "source": deepcopy(source),
            "input": {"times": arrays[0], "values": arrays[1]},
            "settings": result.pop("settings"), "result": result,
            **({"comparison_id": comparison_id} if comparison_id else {}),
        } for result in results]
        if len(latest) > 1:
            ids = tuple(record["id"] for record in latest)
            self._comparisons.update((key, ids) for key in ids)
        current_source = item is self._active_source()
        if current_source:
            previous_count = self.model.currentIndex() + 1
            preferred = next((record for record in latest
                              if record["settings"]["components"] == previous_count), latest[0])
            comparison_stale = compare and preferred["settings"]["components"] != previous_count
            self._record = preferred
            self._record_source = item
            self._result_revision = revision - int(comparison_stale)
        self.set_records(latest + self._records)
        self.records_added.emit(latest)
        if not current_source:
            self.status.setText(self._t("Fit complete for %s.", "%s 的拟合已完成。") % item["label"])
            return
        self._render_result()
        self._refresh()
        self._result_status()
        self.result_tabs.setCurrentWidget(self.diagnostics if compare else self.parameter_page)

    def _result_status(self):
        if self._result_revision != self._revision:
            message = self._t("Result uses earlier settings. Fit again to update it.",
                              "此结果来自先前设置，重新拟合后可更新。")
        elif not self._record["result"].get("converged"):
            message = self._t("Optimizer did not converge. Review diagnostics.",
                              "优化未收敛，请查看诊断。")
        else:
            message = self._t("Fit complete.", "拟合完成。")
        self.status.setText(message)

    def _match_candidate_index(self, source):
        clean = {k: v for k, v in (source or {}).items() if k != "overlay_available"}
        for idx, item in enumerate(self._candidates):
            if item["source"] == clean:
                return idx
        key = (clean.get("legend_key"), clean.get("node"), clean.get("label"))
        for idx, item in enumerate(self._candidates):
            s = item["source"]
            if (s.get("legend_key"), s.get("node"), s.get("label")) == key:
                return idx
        return None

    def set_records(self, records):
        self._records = list(records)
        self._checked_candidates = {
            idx for idx in self._checked_candidates if 0 <= idx < len(self._candidates)
        }
        groups = {}
        for record in self._records:
            cid = record.get("comparison_id")
            if cid:
                groups.setdefault(cid, []).append(record["id"])
        rebuilt_comparisons = {}
        for ids in groups.values():
            if len(ids) > 1:
                id_tuple = tuple(ids)
                for key in ids:
                    rebuilt_comparisons[key] = id_tuple
        self._comparisons = rebuilt_comparisons

        selected = self._record["id"] if self._record is not None else None
        removed = selected is not None and not any(record["id"] == selected for record in self._records)
        if removed:
            self._record = self._record_source = None
            self._errors = []
            selected = None
            if self._cancel is None:
                self.status.clear()
        with QtCore.QSignalBlocker(self.record_combo), QtCore.QSignalBlocker(self.fit_list):
            self.record_combo.clear()
            self.record_combo.addItem(self._t("Fit results", "拟合结果"))
            self.fit_list.setRowCount(0)
            fitted_sources = []
            assigned_candidates = set()
            current = 0
            for record in self._records:
                key = record["id"]
                source = {name: value for name, value in record["source"].items()
                          if name != "overlay_available"}
                fitted_sources.append(source)
                name = str(source.get("label") or self._t("Curve", "曲线"))
                count = record["settings"]["components"]
                label = self._t("%s · %d exp", "%s · %d 指数") % (name, count)
                self.record_combo.addItem(label, key)
                model = "%d × exp" % count
                if record["settings"].get("irf"):
                    model += " · IRF"
                if record["settings"].get("background"):
                    model += " + C"
                cand_idx = self._match_candidate_index(source)
                if cand_idx is not None and cand_idx not in assigned_candidates:
                    assigned_candidates.add(cand_idx)
                    row_cand = cand_idx
                else:
                    row_cand = None
                row = self._append_fit_row(name, source, model, key, _record_formula(record),
                                           candidate_index=row_cand)
                if key == selected:
                    current = self.record_combo.count() - 1
                    self.fit_list.selectRow(row)
            for index, item in enumerate(self._candidates):
                if index in assigned_candidates or item["source"] in fitted_sources:
                    continue
                assigned_candidates.add(index)
                row = self._append_fit_row(item["label"], item["source"], "—", index,
                                           candidate_index=index)
                if selected is None and index == self.curve_combo.currentIndex():
                    self.fit_list.selectRow(row)
            self.record_combo.setCurrentIndex(current)
        self._render_summary_table()
        if removed:
            self._render_result()
            self._refresh()
        self._update_buttons()

    def _append_fit_row(self, name, source, model, key, formula="", *, candidate_index=None):
        dataset = str(source.get("dataset") or "")
        label = "%s · %s" % (name, dataset) if dataset and dataset not in name else name
        row = self.fit_list.rowCount()
        self.fit_list.insertRow(row)
        curve = QtWidgets.QTableWidgetItem(label)
        curve.setToolTip("\n".join(filter(None, (label, str(source.get("origin") or "")))))
        curve.setData(QtCore.Qt.ItemDataRole.UserRole, key)
        if candidate_index is not None:
            curve.setFlags(curve.flags() | QtCore.Qt.ItemFlag.ItemIsUserCheckable)
            curve.setData(QtCore.Qt.ItemDataRole.UserRole + 1, int(candidate_index))
            curve.setCheckState(
                QtCore.Qt.CheckState.Checked if candidate_index in self._checked_candidates
                else QtCore.Qt.CheckState.Unchecked
            )
        self.fit_list.setItem(row, 0, curve)
        model_item = QtWidgets.QTableWidgetItem(model)
        model_item.setToolTip(formula)
        self.fit_list.setItem(row, 1, model_item)
        return row

    def _on_fit_list_item_changed(self, item):
        if item.column() != 0:
            return
        cand_idx = item.data(QtCore.Qt.ItemDataRole.UserRole + 1)
        if isinstance(cand_idx, int):
            if item.checkState() == QtCore.Qt.CheckState.Checked:
                self._checked_candidates.add(cand_idx)
            else:
                self._checked_candidates.discard(cand_idx)
            self._update_buttons()

    def _select_all_candidates(self):
        self._checked_candidates = set(range(len(self._candidates)))
        self._sync_fit_list_check_states()

    def _clear_checked_candidates(self):
        self._checked_candidates.clear()
        self._sync_fit_list_check_states()

    def _sync_fit_list_check_states(self):
        with QtCore.QSignalBlocker(self.fit_list):
            for row in range(self.fit_list.rowCount()):
                item = self.fit_list.item(row, 0)
                if item is None:
                    continue
                cand_idx = item.data(QtCore.Qt.ItemDataRole.UserRole + 1)
                if isinstance(cand_idx, int):
                    item.setCheckState(
                        QtCore.Qt.CheckState.Checked if cand_idx in self._checked_candidates
                        else QtCore.Qt.CheckState.Unchecked
                    )
        self._update_buttons()

    def _list_clicked(self, row, _column):
        item = self.fit_list.item(row, 0)
        if item is not None and self._record is not None and self._result_revision != self._revision:
            if item.data(QtCore.Qt.ItemDataRole.UserRole) == self._record["id"]:
                self._select_record()
        self.result_tabs.setCurrentWidget(self.parameter_page)

    def _select_list_row(self, row, *_):
        item = self.fit_list.item(row, 0)
        if item is None:
            return
        key = item.data(QtCore.Qt.ItemDataRole.UserRole)
        if isinstance(key, int):
            self.curve_combo.setCurrentIndex(key)
        else:
            self.record_combo.setCurrentIndex(self.record_combo.findData(key))
        self.result_tabs.setCurrentWidget(self.parameter_page)

    def _selected_fit_id(self):
        item = self.fit_list.item(self.fit_list.currentRow(), 0)
        key = item.data(QtCore.Qt.ItemDataRole.UserRole) if item is not None and item.isSelected() else None
        return key if isinstance(key, str) else None

    def _remove_selected_fit(self):
        key = self._selected_fit_id()
        if key is not None:
            self.remove_requested.emit(key)

    def _select_record(self):
        key = self.record_combo.currentData()
        if key is None:
            return
        record = next(record for record in self._records if record["id"] == key)
        source = record["source"]
        item = {"label": source.get("label") or self._t("Curve", "曲线"),
                "source": source,
                "times": np.asarray(record["input"]["times"], dtype=float),
                "values": np.asarray(record["input"]["values"], dtype=float),
                "weights": record["settings"].get("weights"),
                "absolute_weights": record["settings"].get("absolute_weights", False)}
        self._saved_input = item
        with QtCore.QSignalBlocker(self.curve_combo):
            if self.curve_combo.count() > len(self._candidates):
                self.curve_combo.removeItem(len(self._candidates))
            self.curve_combo.addItem(self._t("%s · Fit input", "%s · 拟合输入") % item["label"])
            self.curve_combo.setCurrentIndex(self.curve_combo.count() - 1)
        self._load_settings(record["settings"], item)
        self._settings_changed()
        self._record = record
        self._record_source = item
        if record.get("batch_fit_id"):
            self._active_batch_id = record["batch_fit_id"]
        self._result_revision = self._revision
        self._errors = []
        self.preview_button.hide()
        self.set_records(self._records)
        self._render_result()
        self._refresh(reset_plot=True)
        self._result_status()

    def _render_result(self):
        with QtCore.QSignalBlocker(self.params):
            self._render_parameter_values()
        lines = []
        avg_text = ""
        if self._record is not None:
            result = self._record["result"]
            avg = _record_average_lifetimes(self._record)
            if avg is not None:
                amp_val = avg.get("amplitude_weighted_ps")
                amp_se = avg.get("amplitude_weighted_stderr_ps")
                int_val = avg.get("intensity_weighted_ps")
                int_se = avg.get("intensity_weighted_stderr_ps")
                amp_str = (f"{_number(amp_val)} ± {_number(amp_se)} ps"
                           if amp_se is not None else f"{_number(amp_val)} ps")
                int_str = (f"{_number(int_val)} ± {_number(int_se)} ps"
                           if int_se is not None else f"{_number(int_val)} ps")
                avg_text = self._t(
                    f"⟨τ⟩_amp = {amp_str}  |  ⟨τ⟩_int = {int_str}",
                    f"平均寿命：⟨τ⟩_amp = {amp_str}  |  ⟨τ⟩_int = {int_str}",
                )
            elif _is_mixed_sign_multicomp(self._record):
                avg_text = self._t(
                    "Mixed-sign amplitudes (rise/decay); weighted average lifetime is undefined.",
                    "含上升/衰减异号分量，不定义加权平均寿命。",
                )
            self.avg_lifetime_label.setText(avg_text)
            lines.append(self._t("Samples: %s   Free parameters: %s   RMSE: %s",
                                 "采样点：%s   自由参数：%s   RMSE：%s") %
                         (_number(result.get("n_points")), _number(result.get("n_free")),
                          _number(result.get("rmse"))))
            lines.append("AIC: %s   BIC: %s" % (_number(result.get("aic")), _number(result.get("bic"))))
            if avg_text:
                lines.append(avg_text)
            if result.get("aic_parameters") is not None:
                lines.append(self._t("Parameters in AIC/BIC: %s", "AIC/BIC 计入的参数数：%s") %
                             _number(result["aic_parameters"]))
            if result.get("lag1_residual_correlation") is not None:
                lines.append(self._t("Residual lag-1 correlation: %s", "残差一阶自相关：%s") %
                             _number(result["lag1_residual_correlation"]))
            if result.get("uncertainty_method"):
                lines.append(self._diagnostic_text(result["uncertainty_method"]))
            if result.get("message"):
                lines.append(self._diagnostic_text(result["message"]))
            lines.extend(self._diagnostic_text(warning) for warning in (result.get("warnings") or []))
            correlations = result.get("correlation")
            if correlations is not None and len(correlations):
                for i, row in enumerate(correlations):
                    for j, value in enumerate(row[:i]):
                        if value is not None and np.isfinite(value) and abs(value) >= 0.85:
                            a, b = (result["parameters"][k]["name"] for k in (j, i))
                            lines.append(self._t("Correlation %s / %s: %.3f",
                                                 "相关系数 %s / %s：%.3f") % (a, b, value))
            starts = result.get("starts") or []
            if starts:
                lines.append(self._t("Refined starts: %d", "迭代起点：%d") % len(starts))
        else:
            self.avg_lifetime_label.setText("")
        comparison = self._comparisons.get(self._record["id"], ()) if self._record else ()
        available = sorted(
            (record for record in self._records if record["id"] in comparison),
            key=lambda rec: rec["settings"]["components"],
        )
        if len(available) > 1:
            aics = [r["result"].get("aic") for r in available
                    if r["result"].get("aic") is not None and np.isfinite(r["result"].get("aic"))]
            bics = [r["result"].get("bic") for r in available
                    if r["result"].get("bic") is not None and np.isfinite(r["result"].get("bic"))]
            min_aic = min(aics) if aics else None
            min_bic = min(bics) if bics else None
            lines.append("")
            for record in available:
                other = record["result"]
                aic_val = other.get("aic")
                bic_val = other.get("bic")
                d_aic = (aic_val - min_aic) if (min_aic is not None and aic_val is not None and np.isfinite(aic_val)) else None
                d_bic = (bic_val - min_bic) if (min_bic is not None and bic_val is not None and np.isfinite(bic_val)) else None
                lines.append(self._t(
                    "%d exp  AIC: %s (ΔAIC: %s)   BIC: %s (ΔBIC: %s)",
                    "%d 指数  AIC：%s (ΔAIC：%s)   BIC：%s (ΔBIC：%s)") %
                    (record["settings"]["components"],
                     _number(aic_val), _number(d_aic),
                     _number(bic_val), _number(d_bic)))
        for count, error in self._errors:
            message = self._diagnostic_text(error)
            lines.append(self._t("%s: %s", "%s：%s") % (count, message) if count else message)
        self.diagnostics.setPlainText("\n".join(lines))

    def _summary_records(self):
        if self._active_batch_id:
            scoped = [r for r in self._records if r.get("batch_fit_id") == self._active_batch_id]
            if scoped:
                return scoped
        latest_batch = next((r.get("batch_fit_id") for r in self._records if r.get("batch_fit_id")), None)
        if latest_batch:
            return [r for r in self._records if r.get("batch_fit_id") == latest_batch]
        return list(self._records)

    def _render_summary_table(self):
        headers, rows = build_kinetics_summary_rows(self._summary_records(), lang=self._lang)
        self.summary_table.setColumnCount(len(headers))
        self.summary_table.setHorizontalHeaderLabels(headers)
        self.summary_table.setRowCount(len(rows))
        for r_idx, row in enumerate(rows):
            for c_idx, value in enumerate(row):
                item = QtWidgets.QTableWidgetItem(value)
                item.setFlags(QtCore.Qt.ItemFlag.ItemIsEnabled | QtCore.Qt.ItemFlag.ItemIsSelectable)
                self.summary_table.setItem(r_idx, c_idx, item)

    def _copy_summary_table(self):
        headers, rows = build_kinetics_summary_rows(self._summary_records(), lang=self._lang)
        if not rows:
            return
        lines = ["\t".join(headers), *("\t".join(row) for row in rows)]
        clipboard = QtWidgets.QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText("\n".join(lines))
        self.status.setText(self._t("Summary table copied to clipboard.", "汇总对比表已复制到剪贴板。"))

    def _export_summary_csv(self):
        headers, rows = build_kinetics_summary_rows(self._summary_records(), lang=self._lang)
        if not rows:
            return
        start_dir = prefs_mod.get_pref_dir("last_export_dir")
        initial = (os.path.join(start_dir, "kinetics-summary.csv")
                   if start_dir else "kinetics-summary.csv")
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, self._t("Export Kinetics Summary", "导出动力学汇总表"),
            initial, "CSV (*.csv)")
        if not path:
            return
        if not path.lower().endswith(".csv"):
            path += ".csv"
        prefs_mod.remember_pref_dir("last_export_dir", path)
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(headers)
                writer.writerows(rows)
        except OSError as exc:
            QtWidgets.QMessageBox.warning(self, self._t("Export failed", "导出失败"), str(exc))
        else:
            self.status.setText(self._t("Summary CSV exported.", "汇总 CSV 已导出。"))

    def _render_parameter_values(self):
        by_name = {}
        if self._record is not None:
            by_name = {p.get("parameter", p["name"]): p
                       for p in self._record["result"]["parameters"]}
        amplitudes = {name: p["value"] for name, p in by_name.items() if name.startswith("A")}
        values = np.array(list(amplitudes.values()), dtype=float)
        shares = {}
        if values.size > 1 and np.all(np.isfinite(values)) and (
                np.all(values > 0) or np.all(values < 0)):
            magnitudes = np.abs(values)
            weights = magnitudes / magnitudes.max()
            shares = dict(zip(amplitudes, weights / weights.sum() * 100))
        for row, name in enumerate(_NAMES):
            parameter = by_name.get(name)
            cells = ("", "", "", "")
            if parameter is not None:
                share = "%.1f%%" % shares[name] if name in shares else ""
                cells = (_number(parameter["value"]), share, _number(parameter.get("stderr")),
                         self._t("Hit", "贴边") if parameter.get("at_bound") else "")
            for col, value in enumerate(cells, start=4):
                cell = QtWidgets.QTableWidgetItem(value)
                cell.setFlags(QtCore.Qt.ItemFlag.ItemIsEnabled | QtCore.Qt.ItemFlag.ItemIsSelectable)
                if col == 4 and parameter and parameter.get("fixed"):
                    cell.setToolTip(self._t("Fixed in this fit", "该次拟合中固定"))
                self.params.setItem(row, col, cell)

    def set_language(self, lang):
        """Retranslate open dialog controls dynamically."""
        self._lang = "ZH" if str(lang or "EN").strip().upper() == "ZH" else "EN"
        self.setWindowTitle(self._t("Kinetics Fit", "动力学拟合"))
        self.curve_label.setText(self._t("Curve", "曲线"))
        self.fit_range_label.setText(self._t("Fit range (ps)", "拟合范围 (ps)"))
        self.start_edit.setPlaceholderText(self._t("Auto", "自动"))
        self.end_edit.setPlaceholderText(self._t("Auto", "自动"))
        self.start_edit.setAccessibleName(self._t("Start time", "起始时间"))
        self.end_edit.setAccessibleName(self._t("End time", "终止时间"))
        self.exclusions.setHorizontalHeaderLabels(
            [self._t("From (ps)", "起始 (ps)"), self._t("To (ps)", "终止 (ps)")])
        self.add_excl_button.setText(self._t("Add exclusion", "添加排除区间"))
        self.rm_excl_button.setText(self._t("Remove", "移除"))
        self.fits_group.setTitle(self._t("Curve fits", "曲线拟合列表"))
        del_tip = self._t("Delete selected fit", "删除选中的拟合")
        self.delete_button.setAccessibleName(del_tip)
        self.delete_button.setToolTip(del_tip)
        self.fit_list.setHorizontalHeaderLabels(
            [self._t("File / curve", "文件 / 曲线"), self._t("Fit model", "拟合模型")])
        self.model_label.setText(self._t("Fit model", "拟合模型"))
        with QtCore.QSignalBlocker(self.model):
            cur_idx = self.model.currentIndex()
            for idx, (en_lbl, zh_lbl) in enumerate((
                ("1 exponential", "单指数"),
                ("2 exponentials", "双指数"),
                ("3 exponentials", "三指数"),
            )):
                self.model.setItemText(idx, self._t(en_lbl, zh_lbl))
            if cur_idx >= 0:
                self.model.setCurrentIndex(cur_idx)
        self.background.setText(self._t("Constant background", "常数背景"))
        self.irf.setText(self._t("Gaussian IRF", "高斯 IRF 卷积"))
        self.irf.setToolTip(self._t(
            "Enter the calibrated FWHM in ps. A fixed width and t₀ are the default.",
            "填写标定的 FWHM（ps）。默认固定宽度和 t₀。"))
        self.params.setHorizontalHeaderLabels([
            self._t("Initial", "初值"), self._t("Lower", "下限"),
            self._t("Upper", "上限"), self._t("Fixed", "固定"),
            self._t("Fit value", "拟合值"), self._t("A share", "A 占比"),
            self._t("Std. error", "标准误"), self._t("Boundary", "边界"),
        ])
        self.result_tabs.setTabText(0, self._t("Parameters", "参数"))
        self.result_tabs.setTabText(1, self._t("Diagnostics", "诊断"))
        self.result_tabs.setTabText(2, self._t("Summary Table", "汇总对比表"))
        self.select_all_button.setText(self._t("Select All", "全选"))
        self.clear_selection_button.setText(self._t("Clear", "清空"))
        with QtCore.QSignalBlocker(self.batch_range_mode):
            self.batch_range_mode.setItemText(0, self._t("Range: Per-curve", "区间：按各曲线"))
            self.batch_range_mode.setItemText(1, self._t("Range: Shared", "区间：共享当前"))
        self.batch_range_mode.setToolTip(self._t(
            "Choose whether batch fitting uses each curve's own time span or the active shared fit range.",
            "选择批量拟合时使用各曲线自身时间范围，还是强制共享当前输入的起止范围。"))
        self.batch_fit_button.setText(self._t("Batch Fit Selected…", "批量拟合选中曲线…"))
        self.copy_summary_button.setText(self._t("Copy Table", "复制表格"))
        self.export_summary_button.setText(self._t("Export Summary CSV", "导出汇总 CSV"))
        self.log_scale.setText(self._t("Log time", "对数时间轴"))
        self.overlay_button.setText(self._t("Overlay", "叠加主图"))
        self.csv_button.setText(self._t("Export CSV", "导出 CSV"))
        self.copy_plot_button.setText(ui_text(self._lang, "copy_plot"))
        self.save_figure_button.setText(ui_text(self._lang, "save_figure"))
        self.origin_button.setText(ui_text(self._lang, "send_to_origin"))
        self.preview_button.setText(self._t("Preview parameters", "预览参数"))
        self.run_button.setText(self._t("Fit", "拟合"))
        self.compare_button.setText(self._t("Compare 1–3", "比较 1–3 指数"))
        self.stop_button.setText(self._t("Stop", "停止"))
        self.close_button.setText(self._t("Close", "关闭"))
        legend_labels = (self._t("Input", "输入"), self._t("Included", "参与拟合"), self._t("Fit", "拟合"))
        for (_sample, text_item), new_lbl in zip(self.legend.items, legend_labels):
            text_item.setText(new_lbl)
        self.set_records(self._records)
        self._render_result()
        self._refresh()
        self._update_buttons()

    def _update_buttons(self):
        ready = self._active_source() is not None and self._cancel is None
        for button in (self.run_button, self.compare_button):
            button.setEnabled(ready)
        self.preview_button.setEnabled(ready)
        has_candidates = bool(self._candidates) and self._cancel is None
        self.select_all_button.setEnabled(has_candidates)
        self.clear_selection_button.setEnabled(has_candidates and bool(self._checked_candidates))
        self.batch_range_mode.setEnabled(has_candidates)
        self.batch_fit_button.setEnabled(has_candidates)
        self.stop_button.setEnabled(self._cancel is not None and not self._cancel.is_set())
        self.delete_button.setEnabled(self._selected_fit_id() is not None)
        has_summary = bool(self._summary_records())
        self.copy_summary_button.setEnabled(has_summary)
        self.export_summary_button.setEnabled(has_summary)
        has_record = self._record is not None
        self.csv_button.setEnabled(has_record)
        self.copy_plot_button.setEnabled(has_record)
        self.save_figure_button.setEnabled(has_record)
        self.origin_button.setEnabled(has_record)
        saved = next((row for row in self._records
                      if has_record and row["id"] == self._record["id"]), None)
        matching = saved is None or saved["source"].get("overlay_available", True)
        self.overlay_button.setEnabled(has_record and (matching or bool(saved.get("overlay"))))
        self.overlay_button.setToolTip(self._t(
            "The saved input is missing or differs from the current curve.",
            "原曲线已缺失，或当前曲线与保存时的输入不同。") if not matching
            else self._t("Show or hide this fit on the main plot.", "在主图显示或隐藏此拟合。"))

    def _copy_plot(self):
        if self._record is None:
            return
        style, theme = _host_plot_style_and_theme(self)
        try:
            fig = render_kinetics_fit(
                self._record,
                plot_theme=style,
                theme=theme,
                lang=self._lang,
                log_time=self.log_scale.isChecked(),
            )
            _copy_fit_figure(self, fig, self._lang)
        except Exception as exc:  # noqa: BLE001
            self.status.setText(ui_text(self._lang, "export_fit_failed").format(error=exc))

    def _save_figure(self):
        if self._record is None:
            return
        style, theme = _host_plot_style_and_theme(self)
        try:
            fig = render_kinetics_fit(
                self._record,
                plot_theme=style,
                theme=theme,
                lang=self._lang,
                log_time=self.log_scale.isChecked(),
            )
            _save_fit_figure(self, fig, "kinetics-fit.png", self._lang)
        except Exception as exc:  # noqa: BLE001
            self.status.setText(ui_text(self._lang, "export_fit_failed").format(error=exc))

    def _send_to_origin(self):
        if self._record is None:
            return
        payload = origin_export.build_kinetics_fit_payload(self._record)
        _send_fit_origin_payload(
            self, "kinetics_fit", payload,
            ui_text(self._lang, "kinetics_fit"), self._lang)

    def _export_csv(self):
        record = self._record
        if record is None:
            return
        start_dir = prefs_mod.get_pref_dir("last_export_dir")
        initial = os.path.join(start_dir, "kinetics-fit.csv") if start_dir else "kinetics-fit.csv"
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, self._t("Export Kinetics Fit", "导出动力学拟合"),
            initial, "CSV (*.csv)")
        if not path:
            return
        if not path.lower().endswith(".csv"):
            path += ".csv"
        prefs_mod.remember_pref_dir("last_export_dir", path)
        try:
            source, result = record["input"], record["result"]
            with open(path, "w", encoding="utf-8-sig", newline="") as handle:
                csv_file = csv.writer(handle)
                components = result["components"]
                csv_file.writerow(["time_ps", "observed", "predicted",
                                   *("component_%d" % n for n in range(1, len(components) + 1)),
                                   "residual", "included"])
                for row in zip(source["times"], source["values"], result["predicted"],
                               *components, result["residuals"], result["mask"]):
                    csv_file.writerow([*json_safe(row[:-1]), int(row[-1])])
        except (OSError, ValueError) as exc:
            QtWidgets.QMessageBox.warning(self, self._t("Export failed", "导出失败"), str(exc))
