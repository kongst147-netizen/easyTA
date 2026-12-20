# -*- coding: utf-8 -*-
"""Modeless dialog for dynamic peak position and FWHM tracking."""
from copy import deepcopy
import csv
import math
import os

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtWidgets

from ...core.kernel import json_safe
from ...core.peak_tracking import build_peak_kinetics_candidate, track_peak_evolution
from ...io import prefs as prefs_mod
from .. import origin_export
from ..export_figs import render_peak_tracking
from ..normalization import resolve_color_levels
from ..panels.heat import HeatColorBarItem
from ..plotting import (
    apply_plot_style,
    apply_time_axis,
    cell_lut_indices,
    clip_span,
    colorize_cells,
    heat_edges,
    linlog_forward,
    make_color_map,
    make_lut,
    nearest_edges,
    normalize_time_scale,
    pixel_cell_maps,
    plot_theme_spec,
    sanitize_linlog_threshold,
    set_axis_label,
    signal_label,
    transform_heat_y,
    transform_time_axes,
)
from ..strings import ui_text
from .kinetics_fit import (
    _copy_fit_figure,
    _host_plot_style_and_theme,
    _number,
    _save_fit_figure,
    _send_fit_origin_payload,
)


def _normalize_source(source, *, unit_scale=None, signal_unit=None):
    """Accept either a Dataset object or a source dict and normalize fields."""
    if source is None:
        return None
    if not isinstance(source, dict) and hasattr(source, "data"):
        ds = source
        u_scale = 1000.0 if unit_scale is None else float(unit_scale)
        s_unit = str(signal_unit or signal_label(u_scale))
        name = str(getattr(ds, "name", "") or "")
        return {
            "times": np.array(ds.times, dtype=float, copy=True),
            "wavelengths": np.array(ds.wavelengths, dtype=float, copy=True),
            "values": np.array(ds.data, dtype=float, copy=True),
            "unit_scale": u_scale,
            "signal_unit": s_unit,
            "wl_mode": "nm",
            "cmap_name": "RdBu_r",
            "time_scale": "linear",
            "linlog_threshold_ps": 1.0,
            "source": {
                "label": name,
                "dataset": name,
                "node": getattr(ds, "node_id", None),
                "origin": str(getattr(ds, "path", "") or "file"),
                "processing": [],
            },
        }
    u_scale = float(source.get("unit_scale", 1000.0) if unit_scale is None else unit_scale)
    s_unit = str(signal_unit or source.get("signal_unit") or signal_label(u_scale))
    meta = deepcopy(source.get("source") or {})
    return {
        "times": np.array(source["times"], dtype=float, copy=True),
        "wavelengths": np.array(source["wavelengths"], dtype=float, copy=True),
        "values": np.array(source["values"], dtype=float, copy=True),
        "unit_scale": u_scale,
        "signal_unit": s_unit,
        "wl_mode": str(source.get("wl_mode") or "nm"),
        "cmap_name": str(source.get("cmap_name") or "RdBu_r"),
        "time_scale": normalize_time_scale(source.get("time_scale"), default="linear"),
        "linlog_threshold_ps": sanitize_linlog_threshold(
            source.get("linlog_threshold_ps", 1.0), 1.0
        ),
        "source": meta,
    }


class PeakTrackingDialog(QtWidgets.QDialog):
    """Modeless dynamic peak wavelength, energy shift, and FWHM tracking dialog."""

    def __init__(self, parent, source=None, *, lang="EN", theme=None):
        super().__init__(parent)
        self.setObjectName("dialog_peak_tracking")
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setModal(False)

        self._lang = "ZH" if str(lang or "EN").strip().upper() == "ZH" else "EN"
        self._theme = theme if isinstance(theme, dict) else plot_theme_spec(theme or "light")
        self._source = None
        self._result = None
        self._ui_update = False
        self._lut = make_lut("RdBu_r")
        self._cmap_name = "RdBu_r"
        self._color_map = None

        self._recompute_timer = QtCore.QTimer(self, interval=40, singleShot=True)
        self._recompute_timer.timeout.connect(self._recompute)

        self.setWindowTitle(ui_text(self._lang, "peak_track_title"))
        self.resize(1220, 820)
        self.setMinimumSize(820, 620)

        root = QtWidgets.QVBoxLayout(self)
        splitter = QtWidgets.QSplitter(self)
        root.addWidget(splitter, 1)
        splitter.addWidget(self._build_controls())
        splitter.addWidget(self._build_plots())
        splitter.setSizes([350, 870])
        splitter.setStretchFactor(1, 1)

        footer = QtWidgets.QHBoxLayout()
        self.status = QtWidgets.QLabel(self)
        self.status.setWordWrap(True)
        footer.addWidget(self.status, 1)
        self.close_button = self._button(self._t("Close", "关闭"), self.reject)
        footer.addWidget(self.close_button)
        root.addLayout(footer)

        self.set_theme(self._theme)
        self.set_source(source)

    def _t(self, en, zh):
        return zh if self._lang == "ZH" else en

    def _button(self, caption, callback):
        btn = QtWidgets.QPushButton(caption, self)
        btn.setAutoDefault(False)
        btn.clicked.connect(lambda: callback())
        return btn

    def _build_controls(self):
        scroll = QtWidgets.QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(300)
        panel = QtWidgets.QWidget(scroll)
        scroll.setWidget(panel)
        layout = QtWidgets.QVBoxLayout(panel)

        # Source info
        self.source_group = QtWidgets.QGroupBox(
            ui_text(self._lang, "peak_track_source_group"), panel
        )
        src_layout = QtWidgets.QVBoxLayout(self.source_group)
        self.source_label = QtWidgets.QLabel(self.source_group)
        self.source_label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.source_label.setWordWrap(True)
        src_layout.addWidget(self.source_label)
        layout.addWidget(self.source_group)

        # Range & algorithm
        self.params_group = QtWidgets.QGroupBox(
            ui_text(self._lang, "peak_track_params_group"), panel
        )
        pform = QtWidgets.QFormLayout(self.params_group)
        pform.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)

        self.wl_min_spin = QtWidgets.QDoubleSpinBox(self.params_group)
        self.wl_min_spin.setObjectName("peak_tracking_wl_min")
        self.wl_min_spin.setDecimals(2)
        self.wl_min_spin.setSingleStep(1.0)
        self.wl_min_spin.valueChanged.connect(self._on_wl_spin_changed)

        self.wl_max_spin = QtWidgets.QDoubleSpinBox(self.params_group)
        self.wl_max_spin.setObjectName("peak_tracking_wl_max")
        self.wl_max_spin.setDecimals(2)
        self.wl_max_spin.setSingleStep(1.0)
        self.wl_max_spin.valueChanged.connect(self._on_wl_spin_changed)

        self.wl_min_label = QtWidgets.QLabel(ui_text(self._lang, "peak_track_wl_min"), self.params_group)
        self.wl_max_label = QtWidgets.QLabel(ui_text(self._lang, "peak_track_wl_max"), self.params_group)
        pform.addRow(self.wl_min_label, self.wl_min_spin)
        pform.addRow(self.wl_max_label, self.wl_max_spin)

        self.polarity_combo = QtWidgets.QComboBox(self.params_group)
        self.polarity_combo.setObjectName("peak_tracking_polarity")
        self.polarity_combo.addItem(ui_text(self._lang, "peak_track_pol_max"), "max")
        self.polarity_combo.addItem(ui_text(self._lang, "peak_track_pol_min"), "min")
        self.polarity_combo.currentIndexChanged.connect(self._schedule_recompute)
        self.polarity_label = QtWidgets.QLabel(ui_text(self._lang, "peak_track_polarity"), self.params_group)
        pform.addRow(self.polarity_label, self.polarity_combo)

        self.method_combo = QtWidgets.QComboBox(self.params_group)
        self.method_combo.setObjectName("peak_tracking_method")
        self.method_combo.addItem(ui_text(self._lang, "peak_track_method_parabolic"), "parabolic")
        self.method_combo.addItem(ui_text(self._lang, "peak_track_method_centroid"), "centroid")
        self.method_combo.addItem(ui_text(self._lang, "peak_track_method_discrete"), "discrete")
        self.method_combo.currentIndexChanged.connect(self._schedule_recompute)
        self.method_label = QtWidgets.QLabel(ui_text(self._lang, "peak_track_method"), self.params_group)
        pform.addRow(self.method_label, self.method_combo)
        layout.addWidget(self.params_group)

        # Noise mask
        self.mask_group = QtWidgets.QGroupBox(
            ui_text(self._lang, "peak_track_mask_group"), panel
        )
        mform = QtWidgets.QFormLayout(self.mask_group)
        mform.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)

        self.auto_snr_check = QtWidgets.QCheckBox(
            ui_text(self._lang, "peak_track_auto_snr"), self.mask_group
        )
        self.auto_snr_check.setObjectName("peak_tracking_auto_snr")
        self.auto_snr_check.setChecked(True)
        self.auto_snr_check.toggled.connect(self._on_auto_snr_toggled)
        mform.addRow(self.auto_snr_check)

        self.snr_sigma_spin = QtWidgets.QDoubleSpinBox(self.mask_group)
        self.snr_sigma_spin.setObjectName("peak_tracking_snr_sigma")
        self.snr_sigma_spin.setRange(0.0, 50.0)
        self.snr_sigma_spin.setDecimals(2)
        self.snr_sigma_spin.setSingleStep(0.5)
        self.snr_sigma_spin.setValue(3.0)
        self.snr_sigma_spin.valueChanged.connect(self._schedule_recompute)
        self.sigma_mult_label = QtWidgets.QLabel(
            ui_text(self._lang, "peak_track_sigma_mult"), self.mask_group
        )
        mform.addRow(self.sigma_mult_label, self.snr_sigma_spin)

        self.min_amp_spin = QtWidgets.QDoubleSpinBox(self.mask_group)
        self.min_amp_spin.setObjectName("peak_tracking_min_amp")
        self.min_amp_spin.setRange(0.0, 1e9)
        self.min_amp_spin.setDecimals(4)
        self.min_amp_spin.setSingleStep(0.05)
        self.min_amp_spin.setValue(0.0)
        self.min_amp_spin.setEnabled(False)
        self.min_amp_spin.valueChanged.connect(self._schedule_recompute)
        self.min_amp_label = QtWidgets.QLabel(
            ui_text(self._lang, "peak_track_min_amp").format(unit="mOD"),
            self.mask_group,
        )
        mform.addRow(self.min_amp_label, self.min_amp_spin)

        self.diag_label = QtWidgets.QLabel(self.mask_group)
        self.diag_label.setObjectName("peak_tracking_diag")
        self.diag_label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.diag_label.setWordWrap(True)
        mform.addRow(self.diag_label)
        layout.addWidget(self.mask_group)

        # View & units
        self.view_group = QtWidgets.QGroupBox(
            ui_text(self._lang, "peak_track_view_group"), panel
        )
        vform = QtWidgets.QFormLayout(self.view_group)
        vform.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)

        self.peak_unit_combo = QtWidgets.QComboBox(self.view_group)
        self.peak_unit_combo.setObjectName("peak_tracking_peak_unit")
        self.peak_unit_combo.addItem("nm", "nm")
        self.peak_unit_combo.addItem("eV", "eV")
        self.peak_unit_combo.currentIndexChanged.connect(self._render_plots)
        self.peak_unit_label = QtWidgets.QLabel(
            ui_text(self._lang, "peak_track_peak_unit"), self.view_group
        )
        vform.addRow(self.peak_unit_label, self.peak_unit_combo)

        self.fwhm_unit_combo = QtWidgets.QComboBox(self.view_group)
        self.fwhm_unit_combo.setObjectName("peak_tracking_fwhm_unit")
        self.fwhm_unit_combo.addItem("nm", "nm")
        self.fwhm_unit_combo.addItem("meV", "meV")
        self.fwhm_unit_combo.currentIndexChanged.connect(self._render_plots)
        self.fwhm_unit_label = QtWidgets.QLabel(
            ui_text(self._lang, "peak_track_fwhm_unit"), self.view_group
        )
        vform.addRow(self.fwhm_unit_label, self.fwhm_unit_combo)

        self.time_scale_combo = QtWidgets.QComboBox(self.view_group)
        self.time_scale_combo.setObjectName("peak_tracking_time_scale")
        self.time_scale_combo.addItem(ui_text(self._lang, "scale_lin"), "linear")
        self.time_scale_combo.addItem(ui_text(self._lang, "scale_log"), "log")
        self.time_scale_combo.addItem(ui_text(self._lang, "scale_linlog"), "linlog")
        self.time_scale_combo.currentIndexChanged.connect(self._render_plots)
        self.time_scale_label = QtWidgets.QLabel(
            ui_text(self._lang, "peak_track_time_scale"), self.view_group
        )
        vform.addRow(self.time_scale_label, self.time_scale_combo)
        layout.addWidget(self.view_group)

        # Fit & export
        self.fit_group = QtWidgets.QGroupBox(
            ui_text(self._lang, "peak_track_fit_group"), panel
        )
        flayout = QtWidgets.QVBoxLayout(self.fit_group)
        obs_form = QtWidgets.QFormLayout()
        obs_form.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
        self.observable_combo = QtWidgets.QComboBox(self.fit_group)
        self.observable_combo.setObjectName("peak_tracking_observable")
        self.observable_combo.addItem(ui_text(self._lang, "peak_track_obs_wl"), "peak_wl_nm")
        self.observable_combo.addItem(ui_text(self._lang, "peak_track_obs_shift"), "peak_shift_mev")
        self.observable_combo.addItem(ui_text(self._lang, "peak_track_obs_ev"), "peak_energy_ev")
        self.observable_combo.addItem(ui_text(self._lang, "peak_track_obs_fwhm_nm"), "fwhm_nm")
        self.observable_combo.addItem(ui_text(self._lang, "peak_track_obs_fwhm_mev"), "fwhm_mev")
        self.observable_label = QtWidgets.QLabel(
            ui_text(self._lang, "peak_track_observable"), self.fit_group
        )
        obs_form.addRow(self.observable_label, self.observable_combo)
        flayout.addLayout(obs_form)

        self.fit_button = self._button(
            ui_text(self._lang, "peak_track_fit_btn"), self._fit_peak_kinetics
        )
        self.fit_button.setObjectName("peak_tracking_fit_btn")
        self.fit_button.setProperty("primary", True)
        flayout.addWidget(self.fit_button)

        exp_grid = QtWidgets.QGridLayout()
        self.export_csv_button = self._button(
            ui_text(self._lang, "peak_track_export_csv"), self._export_csv
        )
        self.export_csv_button.setObjectName("peak_tracking_export_csv")
        self.copy_plot_button = self._button(
            ui_text(self._lang, "copy_plot"), self._copy_plot
        )
        self.copy_plot_button.setObjectName("peak_tracking_copy_plot")
        self.save_figure_button = self._button(
            ui_text(self._lang, "save_figure"), self._save_figure
        )
        self.save_figure_button.setObjectName("peak_tracking_save_figure")
        self.origin_button = self._button(
            ui_text(self._lang, "send_to_origin"), self._send_to_origin
        )
        self.origin_button.setObjectName("peak_tracking_send_origin")
        exp_grid.addWidget(self.export_csv_button, 0, 0)
        exp_grid.addWidget(self.copy_plot_button, 0, 1)
        exp_grid.addWidget(self.save_figure_button, 1, 0)
        exp_grid.addWidget(self.origin_button, 1, 1)
        flayout.addLayout(exp_grid)
        layout.addWidget(self.fit_group)
        layout.addStretch(1)
        return scroll

    def _build_plots(self):
        panel = QtWidgets.QWidget(self)
        layout = QtWidgets.QVBoxLayout(panel)
        layout.setContentsMargins(6, 0, 0, 0)

        vsplit = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical, panel)
        layout.addWidget(vsplit, 1)

        self.heat_plot = pg.PlotWidget(vsplit)
        self.heat_plot.setObjectName("peak_tracking_heat_plot")
        self.heat_plot.setMinimumHeight(180)
        self.image_item = pg.ImageItem(axisOrder="row-major")
        self.image_item.setZValue(0)
        self.heat_plot.addItem(self.image_item)

        self.colorbar = HeatColorBarItem(
            values=(0.0, 1.0),
            width=12,
            colorMap=make_color_map(self._lut),
            interactive=False,
            colorMapMenu=False,
        )
        self.colorbar.setImageItem([], insert_in=self.heat_plot.getPlotItem())

        self.wl_region = pg.LinearRegionItem(orientation="vertical", movable=True)
        self.wl_region.setZValue(10)
        self.wl_region.sigRegionChanged.connect(self._on_region_moving)
        self.wl_region.sigRegionChangeFinished.connect(self._on_region_moved)
        self.heat_plot.addItem(self.wl_region, ignoreBounds=True)

        self.traj_curve = self.heat_plot.plot(connect="finite", symbol="o", symbolSize=4)
        self.traj_curve.setZValue(20)
        self.heat_linlog_line = pg.InfiniteLine(pos=1.0, angle=0, movable=False)
        self.heat_linlog_line.setZValue(15)
        self.heat_linlog_line.setVisible(False)
        self.heat_plot.addItem(self.heat_linlog_line, ignoreBounds=True)
        vsplit.addWidget(self.heat_plot)

        self.peak_plot = pg.PlotWidget(vsplit)
        self.peak_plot.setObjectName("peak_tracking_peak_plot")
        self.peak_plot.setMinimumHeight(130)
        self.peak_curve = self.peak_plot.plot(connect="finite", symbol="o", symbolSize=4)
        self.peak_linlog_line = pg.InfiniteLine(pos=1.0, angle=90, movable=False)
        self.peak_linlog_line.setVisible(False)
        self.peak_plot.addItem(self.peak_linlog_line, ignoreBounds=True)
        self.peak_plot.getViewBox().sigXRangeChanged.connect(self._update_time_axes)
        vsplit.addWidget(self.peak_plot)

        self.fwhm_plot = pg.PlotWidget(vsplit)
        self.fwhm_plot.setObjectName("peak_tracking_fwhm_plot")
        self.fwhm_plot.setMinimumHeight(130)
        self.fwhm_plot.setXLink(self.peak_plot)
        self.fwhm_curve = self.fwhm_plot.plot(connect="finite", symbol="o", symbolSize=4)
        self.fwhm_linlog_line = pg.InfiniteLine(pos=1.0, angle=90, movable=False)
        self.fwhm_linlog_line.setVisible(False)
        self.fwhm_plot.addItem(self.fwhm_linlog_line, ignoreBounds=True)
        self.fwhm_plot.getViewBox().sigXRangeChanged.connect(self._update_time_axes)
        vsplit.addWidget(self.fwhm_plot)

        vsplit.setSizes([320, 240, 220])
        return panel

    def _current_time_scale(self):
        return normalize_time_scale(self.time_scale_combo.currentData(), default="linear")

    def _linlog_threshold(self):
        if self._source is not None:
            return sanitize_linlog_threshold(
                self._source.get("linlog_threshold_ps", 1.0), 1.0
            )
        return 1.0

    def _unit_scale(self):
        return float(self._source.get("unit_scale", 1000.0)) if self._source else 1000.0

    def _signal_unit(self):
        return str(self._source.get("signal_unit") or "mOD") if self._source else "mOD"

    def set_theme(self, theme):
        self._theme = theme if isinstance(theme, dict) else plot_theme_spec(theme or "light")
        spec = self._theme
        for graph in (self.heat_plot, self.peak_plot, self.fwhm_plot):
            apply_plot_style(graph, spec)
        # Allow x/y range auto-fitting on plots while keeping heatmap region drag clean.
        self.traj_curve.setPen(pg.mkPen(spec["marker"], width=2))
        self.traj_curve.setSymbolBrush(spec["marker"])
        self.traj_curve.setSymbolPen(None)

        self.peak_curve.setPen(pg.mkPen(spec["tr"], width=2))
        self.peak_curve.setSymbolBrush(spec["tr"])
        self.peak_curve.setSymbolPen(None)

        self.fwhm_curve.setPen(pg.mkPen(spec["bl"], width=2))
        self.fwhm_curve.setSymbolBrush(spec["bl"])
        self.fwhm_curve.setSymbolPen(None)

        reg_color = pg.mkColor(spec["accent"])
        reg_color.setAlpha(35)
        self.wl_region.setBrush(pg.mkBrush(reg_color))
        reg_color.setAlpha(55)
        self.wl_region.setHoverBrush(pg.mkBrush(reg_color))
        pen_color = pg.mkColor(spec["accent"])
        pen_color.setAlpha(180)
        for line in getattr(self.wl_region, "lines", ()):
            line.setPen(pg.mkPen(pen_color, width=1.5))

        ll_pen = pg.mkPen(spec["tr"], width=1.0, style=QtCore.Qt.PenStyle.DotLine)
        for line in (self.heat_linlog_line, self.peak_linlog_line, self.fwhm_linlog_line):
            line.setPen(ll_pen)

        self._render_plots()

    def set_language(self, lang):
        self._lang = "ZH" if str(lang or "EN").strip().upper() == "ZH" else "EN"
        self.setWindowTitle(ui_text(self._lang, "peak_track_title"))
        self.source_group.setTitle(ui_text(self._lang, "peak_track_source_group"))
        self.params_group.setTitle(ui_text(self._lang, "peak_track_params_group"))
        self.wl_min_label.setText(ui_text(self._lang, "peak_track_wl_min"))
        self.wl_max_label.setText(ui_text(self._lang, "peak_track_wl_max"))
        self.polarity_label.setText(ui_text(self._lang, "peak_track_polarity"))
        with QtCore.QSignalBlocker(self.polarity_combo):
            self.polarity_combo.setItemText(0, ui_text(self._lang, "peak_track_pol_max"))
            self.polarity_combo.setItemText(1, ui_text(self._lang, "peak_track_pol_min"))
        self.method_label.setText(ui_text(self._lang, "peak_track_method"))
        with QtCore.QSignalBlocker(self.method_combo):
            self.method_combo.setItemText(0, ui_text(self._lang, "peak_track_method_parabolic"))
            self.method_combo.setItemText(1, ui_text(self._lang, "peak_track_method_centroid"))
            self.method_combo.setItemText(2, ui_text(self._lang, "peak_track_method_discrete"))
        self.mask_group.setTitle(ui_text(self._lang, "peak_track_mask_group"))
        self.auto_snr_check.setText(ui_text(self._lang, "peak_track_auto_snr"))
        self.sigma_mult_label.setText(ui_text(self._lang, "peak_track_sigma_mult"))
        self.min_amp_label.setText(
            ui_text(self._lang, "peak_track_min_amp").format(unit=self._signal_unit())
        )
        self.view_group.setTitle(ui_text(self._lang, "peak_track_view_group"))
        self.peak_unit_label.setText(ui_text(self._lang, "peak_track_peak_unit"))
        self.fwhm_unit_label.setText(ui_text(self._lang, "peak_track_fwhm_unit"))
        self.time_scale_label.setText(ui_text(self._lang, "peak_track_time_scale"))
        with QtCore.QSignalBlocker(self.time_scale_combo):
            self.time_scale_combo.setItemText(0, ui_text(self._lang, "scale_lin"))
            self.time_scale_combo.setItemText(1, ui_text(self._lang, "scale_log"))
            self.time_scale_combo.setItemText(2, ui_text(self._lang, "scale_linlog"))
        self.fit_group.setTitle(ui_text(self._lang, "peak_track_fit_group"))
        self.observable_label.setText(ui_text(self._lang, "peak_track_observable"))
        with QtCore.QSignalBlocker(self.observable_combo):
            self.observable_combo.setItemText(0, ui_text(self._lang, "peak_track_obs_wl"))
            self.observable_combo.setItemText(1, ui_text(self._lang, "peak_track_obs_shift"))
            self.observable_combo.setItemText(2, ui_text(self._lang, "peak_track_obs_ev"))
            self.observable_combo.setItemText(3, ui_text(self._lang, "peak_track_obs_fwhm_nm"))
            self.observable_combo.setItemText(4, ui_text(self._lang, "peak_track_obs_fwhm_mev"))
        self.fit_button.setText(ui_text(self._lang, "peak_track_fit_btn"))
        self.export_csv_button.setText(ui_text(self._lang, "peak_track_export_csv"))
        self.copy_plot_button.setText(ui_text(self._lang, "copy_plot"))
        self.save_figure_button.setText(ui_text(self._lang, "save_figure"))
        self.origin_button.setText(ui_text(self._lang, "send_to_origin"))
        self.close_button.setText(self._t("Close", "关闭"))
        self._update_source_label()
        self._update_diagnostics()
        self._render_plots()

    def set_source(self, source, *, unit_scale=None, signal_unit=None, preserve_range=False):
        prev = self._source
        norm = _normalize_source(source, unit_scale=unit_scale, signal_unit=signal_unit)
        self._source = norm
        if norm is None:
            self._result = None
            self._update_source_label()
            self._update_diagnostics()
            self._render_plots()
            self._update_buttons()
            return

        old_scale = float(prev["unit_scale"]) if prev is not None else norm["unit_scale"]
        new_scale = float(norm["unit_scale"])
        same_dataset = (
            prev is not None
            and (prev.get("source") or {}).get("node") == (norm.get("source") or {}).get("node")
            and (prev.get("source") or {}).get("dataset") == (norm.get("source") or {}).get("dataset")
            and np.array_equal(prev["wavelengths"], norm["wavelengths"], equal_nan=True)
            and np.array_equal(prev["times"], norm["times"], equal_nan=True)
        )

        self._cmap_name = norm["cmap_name"]
        self._lut = make_lut(self._cmap_name)
        self._color_map = None

        self._ui_update = True
        try:
            if same_dataset and preserve_range:
                if old_scale != new_scale and old_scale > 0.0:
                    with QtCore.QSignalBlocker(self.min_amp_spin):
                        self.min_amp_spin.setValue(self.min_amp_spin.value() * (new_scale / old_scale))
            else:
                wl = norm["wavelengths"]
                finite_wl = wl[np.isfinite(wl)]
                lo = float(np.min(finite_wl)) if finite_wl.size else 400.0
                hi = float(np.max(finite_wl)) if finite_wl.size else 800.0
                lo_out = math.floor(lo * 100.0) / 100.0
                hi_out = math.ceil(hi * 100.0) / 100.0
                with QtCore.QSignalBlocker(self.wl_min_spin), QtCore.QSignalBlocker(self.wl_max_spin):
                    self.wl_min_spin.setRange(lo_out, hi_out)
                    self.wl_max_spin.setRange(lo_out, hi_out)
                    self.wl_min_spin.setValue(lo_out)
                    self.wl_max_spin.setValue(hi_out)
                with QtCore.QSignalBlocker(self.wl_region):
                    self.wl_region.setBounds((lo_out, hi_out))
                    self.wl_region.setRegion((lo_out, hi_out))
                scale_idx = self.time_scale_combo.findData(norm["time_scale"])
                if scale_idx >= 0:
                    with QtCore.QSignalBlocker(self.time_scale_combo):
                        self.time_scale_combo.setCurrentIndex(scale_idx)
                wl_unit_idx = self.peak_unit_combo.findData(
                    "eV" if str(norm.get("wl_mode", "nm")).lower() == "ev" else "nm"
                )
                if wl_unit_idx >= 0:
                    with QtCore.QSignalBlocker(self.peak_unit_combo):
                        self.peak_unit_combo.setCurrentIndex(wl_unit_idx)
            self.min_amp_label.setText(
                ui_text(self._lang, "peak_track_min_amp").format(unit=self._signal_unit())
            )
        finally:
            self._ui_update = False

        self._update_source_label()
        self._recompute()

    def _update_source_label(self):
        if self._source is None:
            self.source_label.setText(ui_text(self._lang, "peak_track_no_data"))
            return
        meta = self._source.get("source") or {}
        name = str(meta.get("label") or meta.get("dataset") or "Dataset")
        wl = self._source["wavelengths"]
        times = self._source["times"]
        f_wl = wl[np.isfinite(wl)]
        wl_span = f"{float(f_wl.min()):.1f}–{float(f_wl.max()):.1f} nm" if f_wl.size else "—"
        self.source_label.setText(
            f"{name} · {self._signal_unit()}\n{wl_span} ({wl.size} λ × {times.size} t)"
        )

    def _on_auto_snr_toggled(self, checked):
        self.snr_sigma_spin.setEnabled(bool(checked))
        self.min_amp_spin.setEnabled(not bool(checked))
        if not self._ui_update:
            self._recompute()

    def _on_wl_spin_changed(self):
        if self._ui_update or self._source is None:
            return
        lo = float(self.wl_min_spin.value())
        hi = float(self.wl_max_spin.value())
        if lo > hi:
            sender = self.sender()
            with QtCore.QSignalBlocker(self.wl_min_spin), QtCore.QSignalBlocker(self.wl_max_spin):
                if sender is self.wl_min_spin:
                    self.wl_max_spin.setValue(lo)
                    hi = lo
                else:
                    self.wl_min_spin.setValue(hi)
                    lo = hi
        with QtCore.QSignalBlocker(self.wl_region):
            self.wl_region.setRegion((lo, hi))
        self._schedule_recompute()

    def _on_region_moving(self):
        if self._ui_update or self._source is None:
            return
        lo, hi = sorted(float(v) for v in self.wl_region.getRegion())
        with QtCore.QSignalBlocker(self.wl_min_spin), QtCore.QSignalBlocker(self.wl_max_spin):
            self.wl_min_spin.setValue(lo)
            self.wl_max_spin.setValue(hi)
        self._schedule_recompute()

    def _on_region_moved(self):
        if self._ui_update or self._source is None:
            return
        self._on_region_moving()
        self._recompute_timer.stop()
        self._recompute()

    def _schedule_recompute(self, *_args):
        if not self._ui_update:
            self._recompute_timer.start()

    def configure(self, *, wl_range=None, polarity=None, method=None):
        """Programmatically configure peak tracking controls and recompute."""
        self._ui_update = True
        try:
            if wl_range is not None and len(wl_range) == 2:
                lo, hi = sorted((float(wl_range[0]), float(wl_range[1])))
                lo = max(float(self.wl_min_spin.minimum()), min(lo, float(self.wl_min_spin.maximum())))
                hi = max(float(self.wl_max_spin.minimum()), min(hi, float(self.wl_max_spin.maximum())))
                self.wl_min_spin.setValue(lo)
                self.wl_max_spin.setValue(hi)
                self.wl_region.setRegion((lo, hi))
            if polarity is not None:
                idx = self.polarity_combo.findData(str(polarity).strip().lower())
                if idx >= 0:
                    self.polarity_combo.setCurrentIndex(idx)
            if method is not None:
                m_key = str(method).strip().lower()
                if m_key == "argmax":
                    m_key = "discrete"
                idx = self.method_combo.findData(m_key)
                if idx >= 0:
                    self.method_combo.setCurrentIndex(idx)
        finally:
            self._ui_update = False
        self._recompute_timer.stop()
        self._recompute()
        return {
            "wl_range": [float(self.wl_min_spin.value()), float(self.wl_max_spin.value())],
            "polarity": str(self.polarity_combo.currentData() or "max"),
            "method": str(self.method_combo.currentData() or "parabolic"),
        }

    def _recompute(self):
        if self._source is None:
            return
        lo = float(self.wl_min_spin.value())
        hi = float(self.wl_max_spin.value())
        if lo > hi:
            lo, hi = hi, lo
        polarity = str(self.polarity_combo.currentData() or "max")
        method = str(self.method_combo.currentData() or "parabolic")
        auto_snr = self.auto_snr_check.isChecked()
        snr_sigma = float(self.snr_sigma_spin.value())
        u_scale = self._unit_scale()
        min_amp = None if auto_snr else (float(self.min_amp_spin.value()) / max(u_scale, 1e-12))

        try:
            res = track_peak_evolution(
                self._source["times"],
                self._source["wavelengths"],
                self._source["values"],
                wl_range=(lo, hi),
                polarity=polarity,
                method=method,
                min_amplitude=min_amp,
                snr_sigma=snr_sigma,
            )
        except ValueError as exc:
            self._result = None
            self.status.setText(str(exc))
            self._update_diagnostics()
            self._render_plots()
            self._update_buttons()
            return

        self._result = res
        if auto_snr:
            with QtCore.QSignalBlocker(self.min_amp_spin):
                self.min_amp_spin.setValue(res["effective_threshold"] * u_scale)
        self.status.clear()
        self._update_diagnostics()
        self._render_plots()
        self._update_buttons()

    def _update_diagnostics(self):
        if self._result is None:
            self.diag_label.setText("")
            return
        u_scale = self._unit_scale()
        unit = self._signal_unit()
        sigma_disp = _number(self._result["baseline_sigma"] * u_scale)
        thresh_disp = _number(self._result["effective_threshold"] * u_scale)
        text = ui_text(self._lang, "peak_track_diag_fmt").format(
            sigma=sigma_disp,
            thresh=thresh_disp,
            unit=unit,
            n_valid=self._result["n_valid"],
            n_total=self._result["n_total"],
            n_fwhm=self._result["n_fwhm_valid"],
        )
        if self._result.get("warnings"):
            text += "\n" + " · ".join(self._result["warnings"][:2])
        self.diag_label.setText(text)

    def _update_time_axes(self, *_args):
        scale = self._current_time_scale()
        t_lin = self._linlog_threshold()
        for widget in (self.peak_plot, self.fwhm_plot):
            pi = widget.getPlotItem()
            lo, hi = pi.getViewBox().viewRange()[0]
            apply_time_axis(pi, lo, hi, scale, self._theme, side="bottom", linlog_threshold_ps=t_lin)

    def _render_plots(self, *_args):
        spec = self._theme
        scale = self._current_time_scale()
        t_lin = self._linlog_threshold()
        wl_unit = str(self.peak_unit_combo.currentData() or "nm")
        fwhm_unit = str(self.fwhm_unit_combo.currentData() or "nm")

        self.heat_plot.setTitle(ui_text(self._lang, "peak_track_fig_heat_title"), color=spec["text"])
        self.peak_plot.setTitle(ui_text(self._lang, "peak_track_fig_pos_title"), color=spec["text"])
        self.fwhm_plot.setTitle(ui_text(self._lang, "peak_track_fig_fwhm_title"), color=spec["text"])

        set_axis_label(self.heat_plot.getPlotItem(), "bottom", ui_text(self._lang, "fit_fig_wavelength_nm"), spec)
        set_axis_label(self.heat_plot.getPlotItem(), "left", ui_text(self._lang, "fit_fig_time_ps"), spec)
        set_axis_label(
            self.peak_plot.getPlotItem(),
            "left",
            ui_text(self._lang, "peak_track_ev_label" if wl_unit == "eV" else "peak_track_wl_label"),
            spec,
        )
        set_axis_label(
            self.fwhm_plot.getPlotItem(),
            "left",
            ui_text(self._lang, "peak_track_fwhm_mev_label" if fwhm_unit == "meV" else "peak_track_fwhm_nm_label"),
            spec,
        )
        set_axis_label(self.fwhm_plot.getPlotItem(), "bottom", ui_text(self._lang, "fit_fig_time_ps"), spec)

        if self._source is None:
            self.image_item.clear()
            self.traj_curve.setData([], [])
            self.peak_curve.setData([], [])
            self.fwhm_curve.setData([], [])
            return

        # Render full source heatmap sorted ascending in both wavelength and time
        wl = np.asarray(self._source["wavelengths"], dtype=float)
        times = np.asarray(self._source["times"], dtype=float)
        vals = np.asarray(self._source["values"], dtype=float)
        wl_order = np.argsort(wl, kind="stable")
        t_order = np.argsort(times, kind="stable")
        wl_s = wl[wl_order]
        t_s = times[t_order]
        z = vals[np.ix_(wl_order, t_order)].T * self._unit_scale()

        levels, vcenter = resolve_color_levels(z, None, None, center_zero=True)
        self.colorbar.setLevels(levels)
        cmap = make_color_map(self._lut)
        self.colorbar.setColorMap(cmap)
        self.colorbar.set_two_slope_center(vcenter)
        set_axis_label(self.colorbar, "left", self._signal_unit(), spec)

        z_draw = z
        if scale == "log":
            pos_mask = np.isfinite(t_s) & (t_s > 0.0)
            if np.any(pos_mask):
                t_pos = t_s[pos_mask]
                z_draw = z[pos_mask, :]
                x_edges = nearest_edges(wl_s)
                y_edges_plot = nearest_edges(np.log10(t_pos))
            else:
                x_edges = np.array([], dtype=float)
                y_edges_plot = np.array([], dtype=float)
        else:
            x_edges, y_edges_data = heat_edges(wl_s, t_s, False)
            y_edges_plot = transform_heat_y(y_edges_data, scale, linlog_threshold_ps=t_lin)
        finite_y = y_edges_plot[np.isfinite(y_edges_plot)]
        finite_x = x_edges[np.isfinite(x_edges)]
        if finite_x.size >= 2 and finite_y.size >= 2 and z_draw.size > 0:
            x_span = (float(finite_x.min()), float(finite_x.max()))
            y_span = (float(finite_y.min()), float(finite_y.max()))
            if y_span[1] <= y_span[0]:
                y_span = (y_span[0], y_span[0] + 1.0)
            vb_size = self.heat_plot.getViewBox().size()
            px_w = max(200, min(1200, int(vb_size.width()) or 560))
            px_h = max(140, min(800, int(vb_size.height()) or 280))
            col_map, row_map = pixel_cell_maps(
                x_edges, y_edges_plot, px_w, px_h,
                x_span=x_span, y_span=y_span,
            )
            cell_indices = cell_lut_indices(z_draw, levels, vcenter=vcenter)
            rgba = colorize_cells(cell_indices, row_map, col_map, self._lut)
            self.image_item.setImage(rgba, autoLevels=False)
            self.image_item.setRect(x_span[0], y_span[0], x_span[1] - x_span[0], y_span[1] - y_span[0])
            self.heat_plot.getViewBox().setRange(xRange=x_span, yRange=y_span, padding=0)
            apply_time_axis(
                self.heat_plot.getPlotItem(), y_span[0], y_span[1], scale, spec,
                side="left", linlog_threshold_ps=t_lin,
            )
        else:
            self.image_item.clear()

        is_linlog = scale == "linlog"
        if is_linlog:
            u_break = float(linlog_forward([t_lin], t_lin)[0])
            self.heat_linlog_line.setPos(u_break)
            self.peak_linlog_line.setPos(u_break)
            self.fwhm_linlog_line.setPos(u_break)
        self.heat_linlog_line.setVisible(is_linlog)
        self.peak_linlog_line.setVisible(is_linlog)
        self.fwhm_linlog_line.setVisible(is_linlog)

        if self._result is None:
            self.traj_curve.setData([], [])
            self.peak_curve.setData([], [])
            self.fwhm_curve.setData([], [])
            return

        r_times = np.asarray(self._result["times"], dtype=float)
        r_order = np.argsort(r_times, kind="stable")
        x_plot = transform_time_axes(r_times[r_order], scale, linlog_threshold_ps=t_lin)
        x_fin = np.isfinite(x_plot)

        p_wl = np.asarray(self._result["peak_wl"], dtype=float)[r_order]
        traj_valid = x_fin & np.isfinite(p_wl)
        if np.any(traj_valid):
            self.traj_curve.setData(p_wl[x_fin], x_plot[x_fin])
        else:
            self.traj_curve.setData([], [])

        y_pk = (
            np.asarray(self._result["peak_ev"], dtype=float)[r_order]
            if wl_unit == "eV"
            else p_wl
        )
        pk_valid = x_fin & np.isfinite(y_pk)
        if np.any(pk_valid):
            self.peak_curve.setData(x_plot[x_fin], y_pk[x_fin])
        else:
            self.peak_curve.setData([], [])

        y_fw = np.asarray(
            self._result["fwhm_mev" if fwhm_unit == "meV" else "fwhm_nm"], dtype=float
        )[r_order]
        fw_valid = x_fin & np.isfinite(y_fw)
        if np.any(fw_valid):
            self.fwhm_curve.setData(x_plot[x_fin], y_fw[x_fin])
        else:
            self.fwhm_curve.setData([], [])

        self.peak_plot.getViewBox().autoRange()
        self.fwhm_plot.getViewBox().autoRange()
        self._update_time_axes()

    def _update_buttons(self):
        has_result = self._result is not None
        has_valid = has_result and self._result["n_valid"] > 0
        self.fit_button.setEnabled(has_valid)
        self.export_csv_button.setEnabled(has_result)
        self.copy_plot_button.setEnabled(has_result)
        self.save_figure_button.setEnabled(has_result)
        self.origin_button.setEnabled(has_result)

    def _flush_pending_recompute(self):
        if self._recompute_timer.isActive():
            self._recompute_timer.stop()
            self._recompute()

    def _fit_peak_kinetics(self):
        self._flush_pending_recompute()
        if self._result is None:
            return
        meta = (self._source or {}).get("source") or {}
        observable = str(self.observable_combo.currentData() or "peak_wl_nm")
        try:
            candidate = build_peak_kinetics_candidate(
                self._result,
                observable=observable,
                dataset_name=str(meta.get("dataset") or meta.get("label") or ""),
                node_id=meta.get("node"),
                processing=meta.get("processing") or (),
                source_origin=str(meta.get("origin") or "file"),
            )
        except ValueError as exc:
            self.status.setText(str(exc))
            return

        host = self.parent()
        opener = getattr(host, "open_kinetics_fit_dialog", None)
        if callable(opener):
            opener(candidate=candidate)

    def _export_csv(self):
        self._flush_pending_recompute()
        if self._result is None:
            return
        start_dir = prefs_mod.get_pref_dir("last_export_dir")
        initial = os.path.join(start_dir, "peak-tracking.csv") if start_dir else "peak-tracking.csv"
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            ui_text(self._lang, "peak_track_csv_title"),
            initial,
            "CSV (*.csv)",
        )
        if not path:
            return
        if not path.lower().endswith(".csv"):
            path += ".csv"
        prefs_mod.remember_pref_dir("last_export_dir", path)
        try:
            res = self._result
            u_scale = self._unit_scale()
            unit = self._signal_unit()
            order = np.argsort(res["times"], kind="stable")
            with open(path, "w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow([
                    "time_ps",
                    "peak_wl_nm",
                    "peak_ev",
                    "peak_shift_mev",
                    f"peak_amp_{unit}",
                    "fwhm_nm",
                    "fwhm_mev",
                    "valid",
                ])
                for idx in order:
                    row = [
                        res["times"][idx],
                        res["peak_wl"][idx],
                        res["peak_ev"][idx],
                        res["peak_shift_mev"][idx],
                        res["peak_amp"][idx] * u_scale,
                        res["fwhm_nm"][idx],
                        res["fwhm_mev"][idx],
                    ]
                    writer.writerow([
                        "" if v is None or not np.isfinite(v) else json_safe(float(v))
                        for v in row
                    ] + [int(bool(res["valid_mask"][idx]))])
        except (OSError, ValueError) as exc:
            QtWidgets.QMessageBox.warning(self, self._t("Export failed", "导出失败"), str(exc))
        else:
            self.status.setText(ui_text(self._lang, "peak_track_csv_done"))

    def _render_export_figure(self):
        style, theme = _host_plot_style_and_theme(self)
        meta = (self._source or {}).get("source") or {}
        ds_label = str(meta.get("label") or meta.get("dataset") or "")
        return render_peak_tracking(
            self._result,
            wl_unit=str(self.peak_unit_combo.currentData() or "nm"),
            fwhm_unit=str(self.fwhm_unit_combo.currentData() or "nm"),
            time_scale=self._current_time_scale(),
            linlog_threshold_ps=self._linlog_threshold(),
            plot_theme=style,
            theme=theme,
            lang=self._lang,
            cmap=self._cmap_name,
            unit_scale=self._unit_scale(),
            signal_unit=self._signal_unit(),
            title=ds_label,
        )

    def _copy_plot(self):
        self._flush_pending_recompute()
        if self._result is None:
            return
        try:
            fig = self._render_export_figure()
            _copy_fit_figure(self, fig, self._lang)
        except Exception as exc:  # noqa: BLE001
            self.status.setText(ui_text(self._lang, "export_fit_failed").format(error=exc))

    def _save_figure(self):
        self._flush_pending_recompute()
        if self._result is None:
            return
        try:
            fig = self._render_export_figure()
            _save_fit_figure(self, fig, "peak-tracking.png", self._lang)
        except Exception as exc:  # noqa: BLE001
            self.status.setText(ui_text(self._lang, "export_fit_failed").format(error=exc))

    def _send_to_origin(self):
        self._flush_pending_recompute()
        if self._result is None:
            return
        meta = (self._source or {}).get("source") or {}
        ds_label = str(meta.get("label") or meta.get("dataset") or "")
        payload = origin_export.build_peak_tracking_payload(
            self._result,
            label=ds_label,
            unit_scale=self._unit_scale(),
            signal_unit=self._signal_unit(),
        )
        _send_fit_origin_payload(
            self, "peak_tracking", payload,
            ui_text(self._lang, "peak_tracking"), self._lang,
        )
