# -*- coding: utf-8 -*-
"""Preview, auto-detect noisy spectral edges, and crop wavelength/time bounds."""
import numpy as np
from PySide6 import QtCore, QtWidgets

from ...core.ops import crop as crop_op
from . import (
    DialogBase,
    apply_pipeline_step,
    current_dataset,
    data_state,
    show_error,
    show_info,
    show_toast,
    theme_name,
    view_state,
)
from ..plotting import robust_range
from ..preview import FigurePreview, preview_theme_spec
from ..strings import ui_text

TITLE = "Crop Wavelength / Time"


def _parse_optional_float(text):
    raw = str(text or "").strip()
    if not raw:
        return None
    val = float(raw)
    if not np.isfinite(val):
        raise ValueError("Bounds must be finite numbers.")
    return val


class CropDialog(DialogBase):
    """Detect noisy edges and crop wavelength/time range (or hide edges in view)."""

    OBJECT_NAME = "dialog_crop"

    def __init__(self, parent, app, source=None):
        lang = getattr(app, "lang", "EN")
        source = source if source is not None else current_dataset(app)
        subtitle = ui_text(lang, "crop_sub")
        if source is not None:
            subtitle += "\n" + str(source.name)
        super().__init__(
            parent, ui_text(lang, "crop_title"), subtitle,
            resizable=True, minsize=(880, 620),
        )
        self.setObjectName(self.OBJECT_NAME)
        if self.subtitle_label is not None:
            self.subtitle_label.setTextFormat(QtCore.Qt.PlainText)
        self.app = app
        self._lang = lang
        self.source = source
        self._spec = preview_theme_spec(theme_name(app))
        self._last_detect = None
        self._last_summary = None

        wl = np.asarray(source.wavelengths, dtype=float) if source is not None else np.array([])
        times = np.asarray(source.times, dtype=float) if source is not None else np.array([])
        wl_lo_str = f"{float(np.nanmin(wl)):.6g}" if wl.size else ""
        wl_hi_str = f"{float(np.nanmax(wl)):.6g}" if wl.size else ""
        t_lo_str = f"{float(np.nanmin(times)):.6g}" if times.size else ""
        t_hi_str = f"{float(np.nanmax(times)):.6g}" if times.size else ""

        controls = QtWidgets.QHBoxLayout()
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(8)

        wl_box = QtWidgets.QGroupBox(ui_text(lang, "crop_wl_range"), self)
        wl_form = QtWidgets.QFormLayout(wl_box)
        self.wl_min_edit = QtWidgets.QLineEdit(wl_lo_str, wl_box)
        self.wl_min_edit.setObjectName("crop_wl_min_edit")
        self.wl_min_edit.setFixedWidth(96)
        self.wl_max_edit = QtWidgets.QLineEdit(wl_hi_str, wl_box)
        self.wl_max_edit.setObjectName("crop_wl_max_edit")
        self.wl_max_edit.setFixedWidth(96)
        wl_form.addRow("λ min (nm)", self.wl_min_edit)
        wl_form.addRow("λ max (nm)", self.wl_max_edit)
        controls.addWidget(wl_box, 1)

        t_box = QtWidgets.QGroupBox(ui_text(lang, "crop_t_range"), self)
        t_form = QtWidgets.QFormLayout(t_box)
        self.t_min_edit = QtWidgets.QLineEdit(t_lo_str, t_box)
        self.t_min_edit.setObjectName("crop_t_min_edit")
        self.t_min_edit.setFixedWidth(96)
        self.t_max_edit = QtWidgets.QLineEdit(t_hi_str, t_box)
        self.t_max_edit.setObjectName("crop_t_max_edit")
        self.t_max_edit.setFixedWidth(96)
        t_form.addRow("t min (ps)", self.t_min_edit)
        t_form.addRow("t max (ps)", self.t_max_edit)
        controls.addWidget(t_box, 1)

        edge_box = QtWidgets.QGroupBox(ui_text(lang, "crop_edge_group"), self)
        edge_form = QtWidgets.QFormLayout(edge_box)
        self.noise_ratio_spin = QtWidgets.QDoubleSpinBox(edge_box)
        self.noise_ratio_spin.setObjectName("crop_noise_ratio_spin")
        self.noise_ratio_spin.setRange(1.2, 50.0)
        self.noise_ratio_spin.setSingleStep(0.5)
        self.noise_ratio_spin.setDecimals(2)
        self.noise_ratio_spin.setValue(4.0)
        self.noise_ratio_spin.setFixedWidth(90)
        edge_form.addRow(ui_text(lang, "crop_noise_ratio"), self.noise_ratio_spin)
        self.auto_detect_btn = QtWidgets.QPushButton(
            ui_text(lang, "crop_auto_detect"), edge_box
        )
        self.auto_detect_btn.setObjectName("crop_auto_detect_btn")
        self.auto_detect_btn.clicked.connect(self.auto_detect_edges)
        edge_form.addRow(self.auto_detect_btn)
        controls.addWidget(edge_box, 1)

        self.body_layout.addLayout(controls)

        self.preview_widget = FigurePreview(self, figsize=(7.0, 4.6))
        self.preview_widget.setObjectName("crop_preview")
        self.ax_noise = self.preview_widget.figure.add_subplot(211)
        self.ax_spec = self.preview_widget.figure.add_subplot(212, sharex=self.ax_noise)
        self.preview_widget.figure.subplots_adjust(
            left=0.11, right=0.97, top=0.92, bottom=0.12, hspace=0.35
        )
        self.body_layout.addWidget(self.preview_widget, 1)

        self._view_only_label = ui_text(lang, "crop_view_only")
        self._cancel_label = "Cancel" if lang == "EN" else "取消"
        self._apply_label = "▶ " + ("Apply" if lang == "EN" else "应用")
        self.add_footer_buttons([
            (self._view_only_label, lambda: self.apply_view_only(recolor=True), False),
            (self._cancel_label, self.cancel, False),
            (self._apply_label, self.apply, True),
        ])
        self._apply_button = self.footer_buttons[self._apply_label]

        self._preview_timer = QtCore.QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(120)
        self._preview_timer.timeout.connect(self.refresh_preview)
        for edit in (self.wl_min_edit, self.wl_max_edit, self.t_min_edit, self.t_max_edit):
            edit.textChanged.connect(lambda _t: self._preview_timer.start())
        self.noise_ratio_spin.valueChanged.connect(lambda _v: self._preview_timer.start())

        self.refresh_preview()

    def auto_detect_edges(self):
        if self.source is None:
            return None
        ratio = float(self.noise_ratio_spin.value())
        det = crop_op.detect_edge_noise_bounds(
            self.source.wavelengths,
            self.source.times,
            self.source.data,
            noise_ratio=ratio,
        )
        self._last_detect = det
        if det["wl_min"] is not None:
            self.wl_min_edit.setText(f"{det['wl_min']:.6g}")
        if det["wl_max"] is not None:
            self.wl_max_edit.setText(f"{det['wl_max']:.6g}")
        self.refresh_preview()
        return det

    def configure(
        self,
        *,
        wl_min=None,
        wl_max=None,
        t_min=None,
        t_max=None,
        auto_edge_noise=False,
        noise_ratio=None,
    ):
        if noise_ratio is not None:
            self.noise_ratio_spin.setValue(float(noise_ratio))
        if auto_edge_noise and wl_min is None and wl_max is None:
            self.auto_detect_edges()
        else:
            if wl_min is not None:
                self.wl_min_edit.setText(f"{float(wl_min):.6g}")
            if wl_max is not None:
                self.wl_max_edit.setText(f"{float(wl_max):.6g}")
        if t_min is not None:
            self.t_min_edit.setText(f"{float(t_min):.6g}")
        if t_max is not None:
            self.t_max_edit.setText(f"{float(t_max):.6g}")
        self._preview_timer.stop()
        return self.refresh_preview()

    def _parameters(self):
        params = {}
        wl_min = _parse_optional_float(self.wl_min_edit.text())
        wl_max = _parse_optional_float(self.wl_max_edit.text())
        t_min = _parse_optional_float(self.t_min_edit.text())
        t_max = _parse_optional_float(self.t_max_edit.text())
        if wl_min is not None:
            params["wl_min"] = wl_min
        if wl_max is not None:
            params["wl_max"] = wl_max
        if t_min is not None:
            params["t_min"] = t_min
        if t_max is not None:
            params["t_max"] = t_max
        if wl_min is not None and wl_max is not None and wl_min > wl_max:
            params["wl_min"], params["wl_max"] = wl_max, wl_min
        if t_min is not None and t_max is not None and t_min > t_max:
            params["t_min"], params["t_max"] = t_max, t_min
        if self._last_detect is not None:
            params["auto_edge_noise"] = True
            params["noise_ratio"] = float(self.noise_ratio_spin.value())
        return params

    def _style_axes(self, ax):
        helper = getattr(self.app, "_style_preview_axes", None)
        if callable(helper):
            return helper(ax)
        from .. import preview as preview_mod
        return preview_mod.style_axes(ax, self._spec, None)

    def refresh_preview(self):
        self._preview_timer.stop()
        if self.source is None:
            return None
        try:
            params = self._parameters()
        except ValueError as exc:
            self._apply_button.setEnabled(False)
            self.set_status(str(exc))
            return None

        wl = np.asarray(self.source.wavelengths, dtype=float)
        times = np.asarray(self.source.times, dtype=float)
        data = np.asarray(self.source.data, dtype=float)
        ratio = float(self.noise_ratio_spin.value())
        profile = crop_op.wavelength_noise_profile(wl, times, data)
        det = crop_op.detect_edge_noise_bounds(wl, times, data, noise_ratio=ratio)
        self._last_detect = det if self._last_detect is not None else None

        wl_min = params.get("wl_min", float(np.nanmin(wl)) if wl.size else None)
        wl_max = params.get("wl_max", float(np.nanmax(wl)) if wl.size else None)
        t_min = params.get("t_min", float(np.nanmin(times)) if times.size else None)
        t_max = params.get("t_max", float(np.nanmax(times)) if times.size else None)

        wl_mask = np.ones(wl.size, dtype=bool)
        if wl_min is not None:
            wl_mask &= np.isfinite(wl) & (wl >= wl_min)
        if wl_max is not None:
            wl_mask &= np.isfinite(wl) & (wl <= wl_max)
        t_mask = np.ones(times.size, dtype=bool)
        if t_min is not None:
            t_mask &= np.isfinite(times) & (times >= t_min)
        if t_max is not None:
            t_mask &= np.isfinite(times) & (times <= t_max)

        kept_wl = int(np.count_nonzero(wl_mask))
        kept_t = int(np.count_nonzero(t_mask))

        # Top subplot: per-wavelength noise profile (mOD)
        ax1 = self.ax_noise
        ax1.clear()
        wl_s = profile["wavelengths"]
        sigma_mod = profile["sigma_od"] * 1000.0
        pos_sigma = np.where(np.isfinite(sigma_mod) & (sigma_mod > 0), sigma_mod, np.nan)
        ax1.plot(wl_s, pos_sigma, lw=1.2, color=self._spec["accent"], label="Noise σ (mOD)")
        if det.get("ref_noise_mod") and det["ref_noise_mod"] > 0:
            thresh_mod = det["ref_noise_mod"] * ratio
            ax1.axhline(
                thresh_mod, color=self._spec["marker"], ls="--", lw=1.0,
                label=f"{ratio:g}× median ({thresh_mod:.3g} mOD)",
            )
        if np.any(np.isfinite(pos_sigma)):
            ax1.set_yscale("log")
        if wl_min is not None and wl_max is not None and wl_s.size:
            orig_lo, orig_hi = float(wl_s[0]), float(wl_s[-1])
            if wl_min > orig_lo:
                ax1.axvspan(orig_lo, wl_min, color=self._spec["muted"], alpha=0.22)
            if wl_max < orig_hi:
                ax1.axvspan(wl_max, orig_hi, color=self._spec["muted"], alpha=0.22)
            ax1.axvline(wl_min, color=self._spec["marker"], lw=1.0)
            ax1.axvline(wl_max, color=self._spec["marker"], lw=1.0)
        self._style_axes(ax1)
        ax1.set_ylabel("Noise σ (mOD)")
        ax1.legend(fontsize=8, loc="upper center")

        # Bottom subplot: representative spectrum
        ax2 = self.ax_spec
        ax2.clear()
        t_idx = int(np.clip(getattr(data_state(self.app), "t_idx", 0) or 0, 0, max(times.size - 1, 0)))
        if times.size:
            order = profile["order"]
            spec_vals = data[order, t_idx] * view_state(self.app).unit_scale
            ax2.plot(wl_s, spec_vals, lw=1.2, color=self._spec["bl"])
            ax2.set_ylabel(f"Signal at {times[t_idx]:.3g} ps")
        if wl_min is not None and wl_max is not None and wl_s.size:
            orig_lo, orig_hi = float(wl_s[0]), float(wl_s[-1])
            if wl_min > orig_lo:
                ax2.axvspan(orig_lo, wl_min, color=self._spec["muted"], alpha=0.22)
            if wl_max < orig_hi:
                ax2.axvspan(wl_max, orig_hi, color=self._spec["muted"], alpha=0.22)
            ax2.axvline(wl_min, color=self._spec["marker"], lw=1.0)
            ax2.axvline(wl_max, color=self._spec["marker"], lw=1.0)
        self._style_axes(ax2)
        ax2.set_xlabel("Wavelength (nm)")
        self.preview_widget.redraw()

        valid = kept_wl >= 2 and kept_t >= 2
        self._apply_button.setEnabled(valid)
        summary = {
            "wl_min": wl_min,
            "wl_max": wl_max,
            "t_min": t_min,
            "t_max": t_max,
            "orig_wl_min": float(np.nanmin(wl)) if wl.size else None,
            "orig_wl_max": float(np.nanmax(wl)) if wl.size else None,
            "n_wavelengths_orig": int(wl.size),
            "n_wavelengths_kept": kept_wl,
            "n_times_orig": int(times.size),
            "n_times_kept": kept_t,
            "auto_detection": det,
            "params": params,
            "valid": valid,
        }
        self._last_summary = summary
        if valid:
            self.set_status(
                f"λ: {wl_min:.4g}–{wl_max:.4g} nm ({kept_wl}/{wl.size})  ·  "
                f"t: {t_min:.4g}–{t_max:.4g} ps ({kept_t}/{times.size})"
            )
        else:
            self.set_status("Crop must retain at least 2 wavelengths and 2 time points.")
        return summary

    def preview_summary(self):
        return self._last_summary if self._last_summary is not None else self.refresh_preview()

    def apply_view_only(self, recolor=True):
        """Hide noisy edges in the plot view without modifying the dataset."""
        summary = self.preview_summary()
        if not summary or summary["wl_min"] is None or summary["wl_max"] is None:
            return None
        wl_lo, wl_hi = sorted((float(summary["wl_min"]), float(summary["wl_max"])))
        app = self.app
        app.ranges.bl_xlim = (wl_lo, wl_hi)
        app.ranges.auto_x_bl = False
        app.ranges.lock_all_x_bl = False
        if summary["t_min"] is not None and summary["t_max"] is not None:
            app.ranges.tr_xlim = sorted((float(summary["t_min"]), float(summary["t_max"])))
            app.ranges.auto_x_tr = False
            app.ranges.lock_all_x_tr = False
        app.redraw_bl()
        app.redraw_tr()
        app._sync_profile_range_to_heatmap()
        if recolor and app.data.dataset is not None:
            ds = app.data.dataset
            wl = np.asarray(ds.wavelengths, dtype=float)
            mask = np.isfinite(wl) & (wl >= wl_lo) & (wl <= wl_hi)
            if np.any(mask):
                sub = np.asarray(ds.data, dtype=float)[mask, :] * view_state(app).unit_scale
                p2, p98 = robust_range(sub, 2.0, 98.0)
                if getattr(app.ranges, "color_center_zero", True):
                    mag = max(abs(float(p2)), abs(float(p98)))
                    if np.isfinite(mag) and mag > 0:
                        app.set_color_levels(-mag, mag)
                elif np.isfinite(p2) and np.isfinite(p98) and p2 < p98:
                    app.set_color_levels(float(p2), float(p98))
        app._sync_toolbars()
        show_toast(app, ui_text(self._lang, "toast_crop_view_only").format(lo=f"{wl_lo:g}", hi=f"{wl_hi:g}"))
        return summary

    def apply(self):
        if self.source is None or self.source not in data_state(self.app).files:
            show_error(self, ui_text(self._lang, "crop_title"), "The source dataset is no longer open.")
            return None
        try:
            params = self._parameters()
            dataset = apply_pipeline_step(self.app, "crop", self.source, params)
        except Exception as exc:        # noqa: BLE001
            show_error(self, ui_text(self._lang, "crop_title"), str(exc))
            return None
        self.cancel()
        show_toast(self.app, ui_text(self._lang, "toast_crop"))
        return dataset


def open_crop(app):
    """Open the Crop Wavelength / Time dialog; inform user when no dataset is loaded."""
    lang = getattr(app, "lang", "EN")
    if current_dataset(app) is None:
        show_info(None, ui_text(lang, "crop_title"), ui_text(lang, "open_csv_first"))
        return None
    parent = app if isinstance(app, QtWidgets.QWidget) else None
    dialog = CropDialog(parent, app, source=current_dataset(app))
    dialog.show()
    return dialog
