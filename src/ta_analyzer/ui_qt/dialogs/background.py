# -*- coding: utf-8 -*-
"""背景校正对话框（Qt 版；支持时间窗 / 前 N 帧 + 均值 / 中位数 / 3σ 剔除 + 双子图残差诊断）。

控件：
- 选帧模式切换（`bg_mode_combo`）：`"time_window"`（有负延迟时默认）vs `"first_n"`；
- 时间窗输入（`bg_tmin_edit` 可选，`bg_tmax_edit` 必填）或前 N 条条数输入（`bg_count_edit`）；
- 统计方式切换（`bg_estimator_combo`）：`"mean"` / `"median"` / `"trimmed_3sigma"`；
- 上下双联 FigurePreview（`bg_preview`）：
  - 上图 `ax_bg`（兼容别名 `ax`）：入选原始负延迟光谱 + 3σ 异常点高亮 + 提取背景 B(λ)；
  - 下图 `ax_res`：扣除 B(λ) 后的负延迟残差光谱围绕 0 线的分布。
- 兼容路径：当提交 `mode == "first_n"` 且 `estimator == "mean"` 时，
  `params = {"n_first": int(n)}`（无多余键），保持与 v1 完全一致的配方与 toast。
"""
import numpy as np
from PySide6 import QtCore, QtWidgets

from ...core.kernel import (compute_background_preview, format_param_number)
from . import (DialogBase, apply_pipeline_step, current_dataset, show_error,
               show_info, show_toast, strings, theme_name, view_state)
from ..preview import FigurePreview, preview_theme_spec
from ..strings import ui_text

TITLE = "Background Correction"


class _PreviewInputError(ValueError):
    """Input validation error with separate silent-status and modal messages."""

    def __init__(self, silent_msg, modal_msg=None):
        super().__init__(modal_msg or silent_msg)
        self.silent_msg = str(silent_msg)
        self.modal_msg = str(modal_msg or silent_msg)


def _format_signal_stat(value):
    if not np.isfinite(value):
        return "nan"
    if abs(value) < 1e-12:
        return "0.000"
    if abs(value) >= 0.005:
        return "%.3f" % value
    return "%.3g" % value


class BackgroundDialog(DialogBase):
    """Estimate and subtract the pre-zero background spectrum."""

    OBJECT_NAME = "dialog_background"
    AUTO_PREVIEW_MS = 350

    def __init__(self, parent, app, on_applied=None):
        table = strings(app)
        lang = getattr(app, "lang", "EN")
        super().__init__(parent, ui_text(lang, "bg_title"),
                         ui_text(lang, "bg_subtitle"),
                         resizable=True, minsize=(820, 620))
        self.setObjectName(self.OBJECT_NAME)
        self.app = app
        self._lang = lang
        self._fit_state = {}
        self.on_applied = on_applied
        self._spec = preview_theme_spec(theme_name(app))

        # ---- Top control bar ----
        controls = QtWidgets.QHBoxLayout()
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(8)

        controls.addWidget(QtWidgets.QLabel(ui_text(lang, "bg_mode_label"), self))
        self.mode_combo = QtWidgets.QComboBox(self)
        self.mode_combo.setObjectName("bg_mode_combo")
        self.mode_combo.addItem(ui_text(lang, "bg_mode_time_window"), "time_window")
        self.mode_combo.addItem(ui_text(lang, "bg_mode_first_n"), "first_n")
        controls.addWidget(self.mode_combo)

        # Time window inputs
        self._time_window_widget = QtWidgets.QWidget(self)
        tw_layout = QtWidgets.QHBoxLayout(self._time_window_widget)
        tw_layout.setContentsMargins(0, 0, 0, 0)
        tw_layout.setSpacing(6)
        tw_layout.addWidget(QtWidgets.QLabel(ui_text(lang, "bg_tmin_label"),
                                             self._time_window_widget))
        self.t_min_edit = QtWidgets.QLineEdit("", self._time_window_widget)
        self.t_min_edit.setObjectName("bg_tmin_edit")
        self.t_min_edit.setFixedWidth(74)
        self.t_min_edit.setPlaceholderText(ui_text(lang, "bg_tmin_placeholder"))
        tw_layout.addWidget(self.t_min_edit)
        tw_layout.addWidget(QtWidgets.QLabel(ui_text(lang, "bg_tmax_label"),
                                             self._time_window_widget))
        self.t_max_edit = QtWidgets.QLineEdit("", self._time_window_widget)
        self.t_max_edit.setObjectName("bg_tmax_edit")
        self.t_max_edit.setFixedWidth(74)
        tw_layout.addWidget(self.t_max_edit)
        tw_layout.addWidget(QtWidgets.QLabel("ps", self._time_window_widget))
        controls.addWidget(self._time_window_widget)

        # First-N input (keeps self.n_edit & bg_count_edit objectName)
        self._first_n_widget = QtWidgets.QWidget(self)
        fn_layout = QtWidgets.QHBoxLayout(self._first_n_widget)
        fn_layout.setContentsMargins(0, 0, 0, 0)
        fn_layout.setSpacing(6)
        fn_layout.addWidget(QtWidgets.QLabel(ui_text(lang, "bg_count_label"),
                                             self._first_n_widget))
        self.n_edit = QtWidgets.QLineEdit("15", self._first_n_widget)
        self.n_edit.setObjectName("bg_count_edit")
        self.n_edit.setFixedWidth(74)
        fn_layout.addWidget(self.n_edit)
        controls.addWidget(self._first_n_widget)

        controls.addWidget(QtWidgets.QLabel(ui_text(lang, "bg_estimator_label"), self))
        self.estimator_combo = QtWidgets.QComboBox(self)
        self.estimator_combo.setObjectName("bg_estimator_combo")
        self.estimator_combo.addItem(ui_text(lang, "bg_est_mean"), "mean")
        self.estimator_combo.addItem(ui_text(lang, "bg_est_median"), "median")
        self.estimator_combo.addItem(ui_text(lang, "bg_est_trimmed_3sigma"),
                                     "trimmed_3sigma")
        controls.addWidget(self.estimator_combo)
        controls.addStretch(1)
        self.body_layout.addLayout(controls)

        # ---- Dual-subplot FigurePreview ----
        self.preview_widget = FigurePreview(self, figsize=(6.8, 4.8))
        self.preview_widget.setObjectName("bg_preview")
        self.body_layout.addWidget(self.preview_widget, 1)
        fig = self.preview_widget.figure
        gs = fig.add_gridspec(2, 1, height_ratios=[1.2, 1.0], hspace=0.16)
        self.ax_bg = fig.add_subplot(gs[0])
        self.ax_res = fig.add_subplot(gs[1], sharex=self.ax_bg)
        self.ax = self.ax_bg
        fig.subplots_adjust(left=0.12, right=0.97, top=0.92, bottom=0.12)

        # ---- Smart defaults based on dataset times ----
        self._init_defaults()

        # ---- Debounced preview wiring ----
        self._auto_timer = QtCore.QTimer(self)
        self._auto_timer.setSingleShot(True)
        self._auto_timer.setInterval(self.AUTO_PREVIEW_MS)
        self._auto_timer.timeout.connect(self._auto_preview)

        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        self.estimator_combo.currentIndexChanged.connect(self._schedule_preview)
        self.t_min_edit.textChanged.connect(self._schedule_preview)
        self.t_max_edit.textChanged.connect(self._schedule_preview)
        self.n_edit.textChanged.connect(self._schedule_preview)
        self.t_min_edit.returnPressed.connect(self.refresh_preview)
        self.t_max_edit.returnPressed.connect(self.refresh_preview)
        self.n_edit.returnPressed.connect(self.refresh_preview)

        self.add_footer_buttons([
            (table["preview"], self.refresh_preview, False),
            (table["cancel"], lambda: self._close(False), False),
            ("▶ " + table["apply"], self.apply, True),
        ])
        self.refresh_preview()

    # ------------------------------------------------------------------ #
    # Defaults & mode helpers
    # ------------------------------------------------------------------ #
    def _init_defaults(self):
        dataset = self._current_dataset()
        times = (np.asarray(dataset.times, dtype=float).ravel()
                 if dataset is not None else np.array([], dtype=float))
        n_default = min(15, int(times.size)) if times.size > 0 else 15
        self.n_edit.setText(str(n_default))
        neg = times[np.isfinite(times) & (times < 0.0)]
        if neg.size > 0:
            tmax = -0.5 if np.any(neg <= -0.5) else float(np.max(neg))
            self.t_min_edit.setText("")
            self.t_max_edit.setText(str(float(tmax)))
            self.set_mode("time_window")
        else:
            self.t_min_edit.setText("")
            self.t_max_edit.setText("")
            self.set_mode("first_n")

    def mode(self):
        return str(self.mode_combo.currentData() or "first_n")

    def set_mode(self, mode):
        index = self.mode_combo.findData(str(mode))
        if index >= 0:
            self.mode_combo.setCurrentIndex(index)
        self._sync_mode_visibility()
        return self.mode()

    def estimator(self):
        return str(self.estimator_combo.currentData() or "mean")

    def set_estimator(self, estimator):
        index = self.estimator_combo.findData(str(estimator))
        if index >= 0:
            self.estimator_combo.setCurrentIndex(index)
        return self.estimator()

    def _sync_mode_visibility(self):
        is_window = self.mode() == "time_window"
        self._time_window_widget.setVisible(is_window)
        self._first_n_widget.setVisible(not is_window)

    def _on_mode_changed(self, *_args):
        self._sync_mode_visibility()
        self._schedule_preview()

    # ------------------------------------------------------------------ #
    # Input parsing & preview
    # ------------------------------------------------------------------ #
    def _schedule_preview(self, *_args):
        self._auto_timer.start()

    def _auto_preview(self):
        self._preview(silent=True)

    def _current_dataset(self):
        return current_dataset(self.app)

    def _parse_inputs(self, dataset):
        times = np.asarray(dataset.times, dtype=float).ravel()
        mode = self.mode()
        estimator = self.estimator()
        if mode == "first_n":
            raw_n = self.n_edit.text().strip()
            if not raw_n:
                raise _PreviewInputError(
                    ui_text(self._lang, "bg_err_need_count"),
                    ui_text(self._lang, "bg_err_int"))
            try:
                n_float = float(raw_n)
            except ValueError:
                raise _PreviewInputError(
                    ui_text(self._lang, "bg_err_int"),
                    ui_text(self._lang, "bg_err_int"))
            if not np.isfinite(n_float) or not n_float.is_integer():
                raise _PreviewInputError(
                    ui_text(self._lang, "bg_err_int"),
                    ui_text(self._lang, "bg_err_int"))
            n = int(n_float)
            if n <= 0 or n > times.size:
                msg = ui_text(self._lang, "bg_err_range").format(n=times.size)
                raise _PreviewInputError(msg, msg)
            return {
                "mode": "first_n",
                "n_first": n,
                "t_min": None,
                "t_max": None,
                "estimator": estimator,
            }

        raw_tmax = self.t_max_edit.text().strip()
        if not raw_tmax:
            raise _PreviewInputError(ui_text(self._lang, "bg_err_need_tmax"))
        try:
            tmax = float(raw_tmax)
        except ValueError:
            raise _PreviewInputError(ui_text(self._lang, "bg_err_bad_window"))
        if not np.isfinite(tmax):
            raise _PreviewInputError(ui_text(self._lang, "bg_err_bad_window"))

        raw_tmin = self.t_min_edit.text().strip()
        tmin = None
        if raw_tmin:
            try:
                tmin = float(raw_tmin)
            except ValueError:
                raise _PreviewInputError(ui_text(self._lang, "bg_err_bad_window"))
            if not np.isfinite(tmin):
                raise _PreviewInputError(ui_text(self._lang, "bg_err_bad_window"))
            if tmin > tmax:
                raise _PreviewInputError(ui_text(self._lang, "bg_err_window_order"))

        return {
            "mode": "time_window",
            "n_first": None,
            "t_min": tmin,
            "t_max": tmax,
            "estimator": estimator,
        }

    def _build_params_dict(self, parsed):
        mode = parsed["mode"]
        estimator = parsed["estimator"]
        if mode == "first_n" and estimator == "mean":
            return {"n_first": int(parsed["n_first"])}
        if mode == "first_n":
            return {
                "mode": "first_n",
                "n_first": int(parsed["n_first"]),
                "estimator": estimator,
            }
        params = {
            "mode": "time_window",
            "t_max": float(parsed["t_max"]),
            "estimator": estimator,
        }
        if parsed["t_min"] is not None:
            params["t_min"] = float(parsed["t_min"])
        return params

    def _unit_scale(self):
        try:
            view = view_state(self.app)
            scale = float(getattr(view, "unit_scale", 1000.0))
        except (AttributeError, TypeError, ValueError):
            scale = 1000.0
        return scale if np.isfinite(scale) and scale != 0.0 else 1.0

    def _unit_label(self):
        helper = getattr(self.app, "_signal_ylabel", None)
        if callable(helper):
            return helper()
        from ..plotting import signal_label
        return signal_label(self._unit_scale())

    def _est_short_label(self, estimator):
        return ui_text(self._lang, "bg_est_short_" + estimator, estimator)

    def _current_inputs_key(self):
        return (
            self.mode(),
            self.estimator(),
            self.n_edit.text().strip(),
            self.t_min_edit.text().strip(),
            self.t_max_edit.text().strip(),
        )

    def _preview(self, silent=False):
        """Redraw the dual-subplot background extraction & residual preview."""
        dataset = self._current_dataset()
        if dataset is None:
            return None
        self._fit_state.clear()
        try:
            parsed = self._parse_inputs(dataset)
        except _PreviewInputError as exc:
            if silent:
                self.set_status(exc.silent_msg)
            else:
                show_error(self, ui_text(self._lang, "bg_title"), exc.modal_msg)
            return None

        t = np.asarray(dataset.times, dtype=float)
        wl = np.asarray(dataset.wavelengths, dtype=float)
        data = np.asarray(dataset.data, dtype=float)
        try:
            preview = compute_background_preview(
                t, wl, data,
                mode=parsed["mode"],
                n_first=parsed["n_first"],
                t_min=parsed["t_min"],
                t_max=parsed["t_max"],
                estimator=parsed["estimator"],
            )
        except ValueError as exc:
            msg = (ui_text(self._lang, "bg_err_empty_window")
                   if parsed["mode"] == "time_window" and "No frames" in str(exc)
                   else str(exc))
            if silent:
                self.set_status(msg)
            else:
                show_error(self, ui_text(self._lang, "bg_title"), msg)
            return None

        scale = self._unit_scale()
        unit_lbl = self._unit_label()
        spectra_y = preview["selected_spectra"] * scale
        bg_y = preview["background"] * scale
        res_y = preview["residuals"] * scale
        outlier_mask = preview["outlier_mask"]
        n_frames = preview["n_frames"]

        ax_bg = self.ax_bg
        ax_bg.clear()
        for k in range(n_frames):
            ax_bg.plot(
                wl, spectra_y[:, k], lw=0.6,
                color=self._spec["retained"], alpha=0.45,
                label=(ui_text(self._lang, "bg_selected_legend").format(k=n_frames)
                       if k == 0 else None),
            )
        if preview["outlier_count"] > 0:
            wl_idx, col_idx = np.nonzero(outlier_mask)
            ax_bg.scatter(
                wl[wl_idx], spectra_y[wl_idx, col_idx],
                s=22, color=self._spec.get("chirp_onset", "#D946EF"),
                zorder=5,
                label=ui_text(self._lang, "bg_outlier_legend").format(
                    n=preview["outlier_count"]),
            )
        est_label = self._est_short_label(preview["effective_estimator"])
        ax_bg.plot(
            wl, bg_y, color=self._spec["marker"], lw=2.0, zorder=4,
            label=ui_text(self._lang, "bg_curve_legend").format(est=est_label),
        )
        self._style_axes(ax_bg)
        ax_bg.set_ylabel(unit_lbl)
        ax_bg.set_title(ui_text(self._lang, "bg_preview_title"), fontsize=9)
        ax_bg.tick_params(labelbottom=False)
        ax_bg.legend(fontsize=8, loc="best")

        ax_res = self.ax_res
        ax_res.clear()
        ax_res.axhline(0.0, color=self._spec["axis"], lw=0.9, ls="--", alpha=0.8)
        for k in range(n_frames):
            ax_res.plot(
                wl, res_y[:, k], lw=0.6,
                color=self._spec["tr"], alpha=0.5,
                label=(ui_text(self._lang, "bg_res_legend") if k == 0 else None),
            )
        self._style_axes(ax_res)
        ax_res.set_xlabel(ui_text(self._lang, "bg_xlabel_nm"))
        ax_res.set_ylabel(unit_lbl)
        ax_res.set_title(ui_text(self._lang, "bg_residual_title"), fontsize=9)
        ax_res.legend(fontsize=8, loc="best")

        self.preview_widget.redraw()

        params = self._build_params_dict(parsed)
        self._fit_state["bg"] = preview["background"]
        self._fit_state["params"] = params
        self._fit_state["parsed"] = parsed
        self._fit_state["preview"] = preview
        self._fit_state["dataset"] = dataset
        self._fit_state["inputs_key"] = self._current_inputs_key()
        if parsed["n_first"] is not None:
            self._fit_state["n"] = int(parsed["n_first"])

        t_lo, t_hi = preview["t_span"]
        status = ui_text(self._lang, "bg_status_summary").format(
            k=n_frames,
            t_lo=format_param_number(t_lo),
            t_hi=format_param_number(t_hi),
            raw=_format_signal_stat(preview["raw_mean"] * scale),
            res=_format_signal_stat(preview["residual_mean"] * scale),
            rms=_format_signal_stat(preview["residual_rms"] * scale),
            unit=unit_lbl,
        )
        if preview["outlier_count"] > 0:
            status += ui_text(self._lang, "bg_status_outliers").format(
                n=preview["outlier_count"])
        if preview["fallback_to_median"]:
            status += ui_text(self._lang, "bg_status_fallback")
        self.set_status(status)
        return params

    def refresh_preview(self):
        """Preview 按钮 / 程序化预览入口（非静默错误提示）。"""
        if self._auto_timer.isActive():
            self._auto_timer.stop()
        return self._preview(silent=False)

    def _style_axes(self, ax):
        """套 v1 _style_axes 的预览外观（标题由调用方单独设置）。"""
        helper = getattr(self.app, "_style_preview_axes", None)
        if callable(helper):
            return helper(ax)
        from .. import preview as preview_mod
        return preview_mod.style_axes(ax, self._spec, None)

    def _ylabel(self):
        return self._unit_label()

    # ------------------------------------------------------------------ #
    # 关闭 / 应用
    # ------------------------------------------------------------------ #
    def _cleanup(self):
        if self._auto_timer.isActive():
            self._auto_timer.stop()
        if getattr(self.app, "_chirp_background_window", None) is self:
            self.app._chirp_background_window = None

    def _close(self, applied=False):
        if self.on_applied is not None and not applied:
            self.app._chirp_bg_pending = False
            self.app._chirp_main_view_snapshot = None
        self.cancel()

    def configure(self, *, mode=None, estimator=None, t_min=None, t_max=None,
                  n_first=None):
        """Programmatically configure inputs and render a silent preview."""
        self._auto_timer.stop()
        if mode is not None:
            self.set_mode(mode)
        if estimator is not None:
            self.set_estimator(estimator)
        if mode == "first_n" or (mode is None and self.mode() == "first_n"):
            if n_first is not None:
                self.n_edit.setText(str(int(n_first)))
        else:
            if t_min is not None:
                self.t_min_edit.setText("" if t_min == "" else format_param_number(t_min))
            if t_max is not None:
                self.t_max_edit.setText(format_param_number(t_max))
        if n_first is not None and mode == "first_n":
            self.n_edit.setText(str(int(n_first)))
        self._sync_mode_visibility()
        return self._preview(silent=True)

    def preview_summary(self):
        """Return structured diagnostics from the latest preview, or None."""
        state = self._fit_state or {}
        if "params" not in state or "preview" not in state:
            return None
        preview = state["preview"]
        parsed = state.get("parsed") or {}
        raw_mean = preview.get("raw_mean", np.nan)
        raw_rms = preview.get("raw_rms", np.nan)
        res_mean = preview.get("residual_mean", np.nan)
        res_rms = preview.get("residual_rms", np.nan)
        t_span = preview.get("t_span")
        return {
            "params": dict(state["params"]),
            "mode": parsed.get("mode"),
            "estimator": preview.get("effective_estimator") or parsed.get("estimator"),
            "requested_estimator": parsed.get("estimator"),
            "fallback_to_median": bool(preview.get("fallback_to_median", False)),
            "n_frames": int(preview.get("n_frames", 0)),
            "t_span_ps": [float(t_span[0]), float(t_span[1])] if t_span else None,
            "n_total_cells": int(np.asarray(preview.get("outlier_mask", [])).size),
            "outlier_count": int(preview.get("outlier_count", 0)),
            "before_mean_od": float(raw_mean) if np.isfinite(raw_mean) else None,
            "before_rms_od": float(raw_rms) if np.isfinite(raw_rms) else None,
            "after_mean_od": float(res_mean) if np.isfinite(res_mean) else None,
            "after_rms_od": float(res_rms) if np.isfinite(res_rms) else None,
            "before_mean_mod": float(raw_mean * 1000.0) if np.isfinite(raw_mean) else None,
            "before_rms_mod": float(raw_rms * 1000.0) if np.isfinite(raw_rms) else None,
            "after_mean_mod": float(res_mean * 1000.0) if np.isfinite(res_mean) else None,
            "after_rms_mod": float(res_rms * 1000.0) if np.isfinite(res_rms) else None,
            "dataset_node_id": getattr(state.get("dataset"), "node_id", None),
        }

    def apply_silent(self):
        """Apply current settings without showing modal QMessageBox dialogs."""
        source = self._current_dataset()
        if source is None:
            raise ValueError("No dataset loaded.")
        needs_refresh = (
            self._auto_timer.isActive()
            or "params" not in self._fit_state
            or self._fit_state.get("dataset") is not source
            or self._fit_state.get("inputs_key") != self._current_inputs_key()
        )
        if needs_refresh:
            if self._preview(silent=True) is None:
                raise ValueError(self.status_label.text() or "Invalid background settings.")
            source = self._current_dataset()
            if source is None or "params" not in self._fit_state:
                raise ValueError("Invalid background settings.")
        params = dict(self._fit_state["params"])
        summary = self.preview_summary()
        dataset = apply_pipeline_step(
            self.app, "background_subtract", source, params)
        self._close(applied=True)
        return dataset, params, summary

    def apply(self):
        """应用背景扣除；先按当前控件与当前数据集同步校验，避免记录过期参数。"""
        title = ui_text(self._lang, "bg_title")
        source = self._current_dataset()
        if source is None:
            return None
        needs_refresh = (
            self._auto_timer.isActive()
            or "params" not in self._fit_state
            or self._fit_state.get("dataset") is not source
            or self._fit_state.get("inputs_key") != self._current_inputs_key()
        )
        if needs_refresh:
            if self.refresh_preview() is None:
                return None
            source = self._current_dataset()
            if source is None or "params" not in self._fit_state:
                return None
        params = dict(self._fit_state["params"])
        parsed = dict(self._fit_state["parsed"])
        try:
            dataset = apply_pipeline_step(
                self.app, "background_subtract", source, params)
        except Exception as exc:        # noqa: BLE001 - 算子/流水线错误弹框
            show_error(self, title, str(exc))
            return None

        self._close(applied=True)
        mode = parsed["mode"]
        estimator = parsed["estimator"]
        if mode == "first_n" and estimator == "mean":
            toast = strings(self.app)["toast_bg"].format(
                n=int(parsed["n_first"]))
        elif mode == "first_n":
            toast = ui_text(self._lang, "bg_toast_first_n_est").format(
                n=int(parsed["n_first"]),
                est=self._est_short_label(estimator),
            )
        elif parsed["t_min"] is not None:
            toast = ui_text(self._lang, "bg_toast_window_range").format(
                tmin=format_param_number(parsed["t_min"]),
                tmax=format_param_number(parsed["t_max"]),
                est=self._est_short_label(estimator),
            )
        else:
            toast = ui_text(self._lang, "bg_toast_window_le").format(
                tmax=format_param_number(parsed["t_max"]),
                est=self._est_short_label(estimator),
            )
        show_toast(self.app, toast)
        callback = self.on_applied
        if callback:
            owner = getattr(callback, "__self__", None)
            alive = True
            if isinstance(owner, QtCore.QObject):
                try:
                    import shiboken6
                    alive = bool(shiboken6.isValid(owner))
                except Exception:
                    alive = True
            if alive:
                callback()
        return dataset


def open_background(app, on_applied=None):
    """打开背景校正对话框；无数据时提示并返回 None。"""
    lang = getattr(app, "lang", "EN")
    if current_dataset(app) is None:
        show_info(None, ui_text(lang, "bg_title"),
                  ui_text(lang, "open_csv_first"))
        return None
    dialog = BackgroundDialog(app if isinstance(app, QtWidgets.QWidget) else None,
                              app, on_applied=on_applied)
    if on_applied is not None:
        app._chirp_background_window = dialog
    dialog.show()
    return dialog
