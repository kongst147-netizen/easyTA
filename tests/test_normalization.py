# -*- coding: utf-8 -*-
"""Comprehensive unit, controller, export, and Qt UI tests for curve normalization."""
import os
import sys
import unittest

import numpy as np

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC = os.path.join(ROOT, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from ta_analyzer.core.kernel import pipeline_step_summary
from ta_analyzer.ui_qt import (
    fit_controller,
    normalization as norm_mod,
    origin_controller,
    pipeline as pipeline_helpers,
    pipeline_controller,
    plot_actions,
    retained_ops,
    undo as undo_mod,
    view_controller,
)
from ta_analyzer.ui_qt.plotting import (
    UNIT_MOD,
    UNIT_OD,
    full_range,
    plot_theme_spec,
)
from ta_analyzer.ui_qt.state import AppState, CURRENT_CURVE_KEY

try:
    from ta_analyzer.ui_qt import export_figs
    _MPL_ERROR = None
except Exception as _exc:                  # noqa: BLE001
    export_figs = None
    _MPL_ERROR = "%s: %s" % (type(_exc).__name__, _exc)

try:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtCore, QtWidgets
    from ta_analyzer.ui_qt.app import QtApp
    from ta_analyzer.ui_qt.dialogs.normalization import NormalizationRangeDialog
    _QT_ERROR = None
except Exception as _exc:                  # noqa: BLE001
    QtCore = None
    QtWidgets = None
    QtApp = None
    NormalizationRangeDialog = None
    _QT_ERROR = "%s: %s" % (type(_exc).__name__, _exc)


class _DummyDataset:
    def __init__(self, name="synth.csv", wl_count=5, t_count=6):
        self.name = name
        self.path = os.path.join(ROOT, "examples", name)
        self.node_id = "s1"
        self.is_derived = False
        self.wavelengths = np.linspace(500.0, 700.0, wl_count)
        self.times = np.array([-2.0, 0.0, 1.0, 5.0, 20.0, 100.0], dtype=float)
        if t_count != self.times.size:
            self.times = np.linspace(-2.0, 100.0, t_count)
        # Rows = wavelengths, cols = times
        # Row 0: positive peak = +0.020 at t=1.0, off-range artifact +0.50 at t=-2.0
        # Row 1: negative GSB peak = -0.040 at t=5.0
        # Row 2: noisy around t=20.0 (+0.010, +0.030 -> mean +0.020)
        self.data = np.zeros((wl_count, self.times.size), dtype=float)
        self.data[0] = np.array([0.500, 0.005, 0.020, 0.010, 0.004, 0.001])[:self.times.size]
        self.data[1] = np.array([-0.002, -0.010, -0.020, -0.040, -0.015, -0.003])[:self.times.size]
        self.data[2] = np.array([0.000, 0.004, 0.008, 0.010, 0.030, 0.005])[:self.times.size]
        if wl_count >= 5:
            self.data[3] = np.array([0.0, 0.012, 0.006, 0.003, 0.002, 0.001])[:self.times.size]
            self.data[4] = np.array([0.0, 0.000, 0.000, 0.000, 0.000, 0.000])[:self.times.size]


class _StubPlotItem:
    def __init__(self, panel):
        self._panel = panel

    def viewRange(self):
        xlim = self._panel.last_xlim or (0.0, 100.0)
        ylim = self._panel.last_ylim or (-1.0, 1.0)
        return [list(xlim), list(ylim)]


class _StubPanel:
    def __init__(self, which):
        self.which = which
        self.plot_item = _StubPlotItem(self)
        self._x_raw = np.array([], dtype=float)
        self.last_xlim = None
        self.last_ylim = None
        self.last_norm_tips = None
        self.last_norm_guide = None
        self.last_avg_preview = None
        self.norm_state = (False, None)
        self.sync_scale_enabled = True
        self.tool_states = {}
        self.ylabel_override = None
        self.current_updates = []

    def render(self, x_values, values, retained, state, colors, label,
               xlim=None, ylim=None, norm_tips=None):
        self._x_raw = np.asarray(x_values, dtype=float)
        self.last_xlim = tuple(xlim) if xlim is not None else (
            (float(np.min(self._x_raw)), float(np.max(self._x_raw)))
            if self._x_raw.size else None
        )
        self.last_ylim = tuple(ylim) if ylim is not None else None
        self.last_norm_tips = dict(norm_tips) if norm_tips else None

    def update_current(self, x_values, values, label, *, norm_tip=None):
        self._x_raw = np.asarray(x_values, dtype=float)
        self.current_updates.append((
            np.asarray(x_values, dtype=float),
            np.asarray(values, dtype=float),
            label,
            norm_tip,
        ))

    def set_current_source(self, dataset, label):
        pass

    def update_marker(self, index):
        pass

    def update_ylim(self, ylim):
        self.last_ylim = tuple(ylim) if ylim is not None else None

    def set_view_state(self, state):
        pass

    def set_tool_state(self, key, active):
        self.tool_states[key] = bool(active)

    def set_norm_state(self, active, tooltip=None, *, enabled=None):
        self.norm_state = (bool(active), tooltip, enabled)

    def set_norm_guide(self, norm_state, state=None):
        self.last_norm_guide = dict(norm_state) if norm_state else None

    def set_sync_scale_enabled(self, enabled):
        self.sync_scale_enabled = bool(enabled)

    def set_avg_preview(self, x_data, y_data, state=None, *, y_is_display=False):
        self.last_avg_preview = (
            np.asarray(x_data, dtype=float),
            np.asarray(y_data, dtype=float),
            bool(y_is_display),
        )

    def clear_avg_preview(self):
        self.last_avg_preview = None

    def set_avg_pill_status(self, info, valid=True, tooltip=""):
        pass

    def set_selection_text(self, value):
        pass

    def set_cmap(self, name):
        pass

    def apply_plot_colors(self, colors):
        pass

    def apply_colors(self, colors):
        pass

    def start_avg_band(self, *_args, **_kwargs):
        return True


class _StubAction:
    def __init__(self):
        self.enabled = False

    def setEnabled(self, value):
        self.enabled = bool(value)

    def setChecked(self, _value):
        pass


class _StubDialog:
    def update_history(self, *_args):
        pass

    def sync_from_dataset(self, *_args):
        pass


class _FakeControllerApp:
    """Minimal controller host wired directly to real controller modules (Qt-free)."""

    def __init__(self, dataset=None):
        self.state = AppState()
        self.data = self.state.data
        self.view = self.state.view
        self.ranges = self.state.ranges
        self.retained = self.state.retained
        self.lang = "EN"
        self.plot_style = "Original Modern"
        self.chirp_kinetics_mode = "common"
        self.pipeline = []
        self._node_ids = set()
        self._node_seq = {"s": 0, "n": 0, "v": 0}
        self._undo_stack = []
        self._redo_stack = []
        self._restoring_undo = False
        self.kinetics_norm = norm_mod.empty_state()
        self.spectrum_norm = norm_mod.empty_state()
        self._pre_norm_view = {"tr": None, "bl": None}
        self._norm_flip_pref = {"tr": False, "bl": False}
        self._norm_mode_pref = {
            "tr": norm_mod.MODE_TIME,
            "bl": norm_mod.MODE_TIME,
        }
        self._norm_range_pref = {"tr": None, "bl": None}
        self._last_norm_menu = None
        self._avg_band_state = None
        self._chirp_wl_bounds = None
        self._chirp_fit_info = None
        self.project_path = None

        self.tr_panel = _StubPanel("tr")
        self.bl_panel = _StubPanel("bl")
        self.heat_panel = _StubPanel("heat")
        self.controls_panel = _StubPanel("controls")
        self._undo_action = _StubAction()
        self._redo_action = _StubAction()
        self._global_kinetics_fit_action = _StubAction()
        self._unit_actions = ()
        self._wl_actions = ()
        self._kinetics_fit_dialog = _StubDialog()
        self._global_kinetics_fit_dialog = None
        self._peak_tracking_dialog = None

        self.toasts = []
        self.skips = []

        if dataset is not None:
            self.data.files = [dataset]
            self.data.dataset = dataset
            self.data.wl_idx = 0
            self.data.t_idx = 2
            self.data.tr_dataset = dataset
            self.data.tr_wl_idx = 0
            self.data.tr_t_idx = 2
            self.ranges.tr_xlim = (0.0, 100.0)
            self.ranges.bl_xlim = (
                float(dataset.wavelengths.min()),
                float(dataset.wavelengths.max()),
            )
            self.redraw_all()

    def show_toast(self, text, duration=2500):
        self.toasts.append((str(text), duration))

    def _journal(self, *_args, **_kwargs):
        pass

    def _record_view_op(self, op, params):
        self.pipeline.append({"op": op, "params": dict(params)})

    def _refresh_pipeline_panel(self):
        pass

    def _update_window_title(self):
        pass

    def _sync_unit_actions(self):
        pass

    def _sync_wl_actions(self):
        pass

    def _sync_heatmap_actions(self):
        pass

    def _sync_plot_style_actions(self):
        pass

    def _sync_kinetics_fit_actions(self):
        pass

    def _global_kinetics_fit_enabled(self):
        return False

    def _sync_peak_tracking_dialog(self):
        pass

    def _resync_avg_band(self):
        pass

    def is_avg_band_active(self, which=None):
        return retained_ops.is_avg_band_active(self, which)

    def cancel_avg_band(self):
        return retained_ops.cancel_avg_band(self)

    def _ensure_node_id(self, dataset):
        return pipeline_helpers.ensure_node_id(dataset, self._node_seq, self._node_ids)

    def _seed_node_ids(self, ids):
        pipeline_helpers.seed_node_ids(ids, self._node_seq, self._node_ids)

    def _sync_file_list(self):
        pass

    def _sync_sel_entries(self):
        pass

    def _sync_global_kinetics_fit(self):
        pass

    def _update_status(self):
        pass

    @staticmethod
    def _dataset_target(dataset):
        return {"id": getattr(dataset, "node_id", None), "name": getattr(dataset, "name", "")}

    @staticmethod
    def _dataset_source_tip(dataset):
        return retained_ops.dataset_source_tip(dataset)

    def _plot_spec(self):
        return plot_theme_spec(self.plot_style)

    @staticmethod
    def _signal_ylabel():
        return "mOD"

    def _tr_view_dataset(self):
        return self.data.tr_dataset or self.data.dataset

    def _tr_wl_index(self):
        return self.data.wl_idx if self.data.tr_wl_idx is None else self.data.tr_wl_idx

    def _tr_t_index(self):
        return self.data.t_idx if self.data.tr_t_idx is None else self.data.tr_t_idx

    def _current_tr_times(self):
        ds = self._tr_view_dataset()
        return np.array([], dtype=float) if ds is None else np.asarray(ds.times, dtype=float)

    def _current_tr_values(self):
        ds = self._tr_view_dataset()
        if ds is None:
            return np.array([], dtype=float)
        idx = self._tr_wl_index()
        return np.asarray(ds.data[idx], dtype=float) * float(self.view.unit_scale)

    def _current_bl_values(self):
        if self.data.dataset is None:
            return np.array([], dtype=float)
        return np.asarray(self.data.dataset.data[:, self.data.t_idx], dtype=float)

    def _current_tr_label(self):
        ds = self._tr_view_dataset()
        if ds is None:
            return ""
        return "%.2f nm" % float(ds.wavelengths[self._tr_wl_index()])

    def _current_bl_label(self):
        if self.data.dataset is None:
            return ""
        return "%.3f ps" % float(self.data.dataset.times[self.data.t_idx])

    def _tr_xlim(self):
        if self.ranges.tr_xlim is not None:
            return self.ranges.tr_xlim
        return self._current_tr_xlim_default()

    def _current_tr_xlim_default(self):
        t = self._current_tr_times()
        return (float(t.min()), float(t.max())) if t.size else (0.0, 1.0)

    def _bl_xlim(self):
        if self.ranges.bl_xlim is not None:
            return self.ranges.bl_xlim
        wl = self.data.dataset.wavelengths
        return (float(wl.min()), float(wl.max()))

    def _tr_ylabel(self):
        return norm_mod.format_axis_label(self._norm_state("tr"), "ps") or "mOD"

    def _bl_ylabel(self):
        return norm_mod.format_axis_label(self._norm_state("bl"), "nm") or "mOD"

    # Undo delegates
    def _reset_undo_history(self): return undo_mod.reset_undo_history(self)
    def _sync_undo_actions(self): return undo_mod.sync_undo_actions(self)
    def _workspace_snapshot(self, label=""): return undo_mod.workspace_snapshot(self, label)
    def _restore_workspace(self, snapshot): return undo_mod.restore_workspace(self, snapshot)
    def _push_undo(self, label=""): return undo_mod.push_undo(self, label)
    def undo_workspace(self): return undo_mod.undo_workspace(self)
    def redo_workspace(self): return undo_mod.redo_workspace(self)

    # View controller delegates
    def _retained_tr_for_plot(self): return view_controller.retained_tr_for_plot(self)
    def _retained_bl_for_plot(self): return view_controller.retained_bl_for_plot(self)
    def _tr_target_ylim(self): return view_controller.tr_target_ylim(self)
    def _bl_target_ylim(self): return view_controller.bl_target_ylim(self)
    def redraw_tr(self): return view_controller.redraw_tr(self)
    def redraw_bl(self): return view_controller.redraw_bl(self)
    def redraw_heatmap(self): pass
    def redraw_all(self):
        self.redraw_tr()
        self.redraw_bl()
    def _sync_toolbars(self): return view_controller.sync_toolbars(self)
    def _on_unit_action(self, unit_label): return view_controller.on_unit_action(self, unit_label)

    # Plot actions delegates
    def _norm_state(self, which): return plot_actions.norm_state(self, which)
    def _norm_active(self, which): return plot_actions.norm_active(self, which)
    def _norm_reference_text(self, which): return plot_actions.norm_reference_text(self, which)
    def _normalization_time(self): return plot_actions.normalization_time(self)
    def _normalization_wavelength(self): return plot_actions.normalization_wavelength(self)
    def _curve_norm_eval(self, which, y, x, label): return plot_actions.curve_norm_eval(self, which, y, x, label)
    def _curve_norm_scale(self, which, y, x, label): return plot_actions.curve_norm_scale(self, which, y, x, label)
    def _curve_norm_factor(self, which, label, y=None, x=None): return plot_actions.curve_norm_factor(self, which, label, y=y, x=x)
    def _curve_norm_tips(self, which): return plot_actions.curve_norm_tips(self, which)
    def _apply_tr_norm(self, y, t=None, label=None): return plot_actions.apply_tr_norm(self, y, t=t, label=label)
    def _current_spectrum_key(self): return plot_actions.current_spectrum_key(self)
    def _spectrum_norm_factor(self, label=None, y=None, x=None): return plot_actions.spectrum_norm_factor(self, label=label, y=y, x=x)
    def _apply_bl_norm(self, y, label=None, x=None): return plot_actions.apply_bl_norm(self, y, label=label, x=x)
    def _normalize_targets(self, which): return plot_actions.normalize_targets(self, which)
    def normalize_kinetics_at_selection(self): return plot_actions.normalize_kinetics_at_selection(self)
    def normalize_spectrum_at_selection(self): return plot_actions.normalize_spectrum_at_selection(self)
    def _normalize_profile_at_selection(self, which): return plot_actions.normalize_profile_at_selection(self, which)
    def normalize_peak_visible(self, which): return plot_actions.normalize_peak_visible(self, which)
    def normalize_peak_full(self, which): return plot_actions.normalize_peak_full(self, which)
    def toggle_norm_flip_sign(self, which): return plot_actions.toggle_norm_flip_sign(self, which)
    def quick_toggle_normalization(self, which): return plot_actions.quick_toggle_normalization(self, which)
    def _norm_idle_tooltip(self, which): return plot_actions.norm_idle_tooltip(self, which)
    def _show_normalization_skips(self, which, summary, skipped):
        self.skips.append((which, summary, list(skipped)))
    def clear_kinetics_normalization(self): return plot_actions.clear_kinetics_normalization(self)
    def clear_spectrum_normalization(self): return plot_actions.clear_spectrum_normalization(self)
    def _clear_norm_action(self, which): return plot_actions.clear_norm_action(self, which)
    def _register_norm_factor(self, which, label, source_label): return plot_actions.register_norm_factor(self, which, label, source_label)
    def _drop_norm_scale(self, which, label): return plot_actions.drop_norm_scale(self, which, label)
    def _sync_recorded_norm_factors(self, which): return plot_actions.sync_recorded_norm_factors(self, which)

    # Retained & fit & origin & pipeline helpers
    def _current_curve_hidden(self, which): return retained_ops.current_curve_hidden(self, which)
    def _current_curve_recipe(self, which):
        ds = self._tr_view_dataset() if which == "tr" else self.data.dataset
        idx = self._tr_wl_index() if which == "tr" else self.data.t_idx
        return {"profile": which, "target": getattr(ds, "node_id", None), "index": int(idx), "mode": "common"}
    def _curve_recipe_with_factor(self, recipe): return retained_ops.curve_recipe_with_factor(self, recipe)
    def _render_kinetics_fit_overlays(self, colors): pass
    def _sync_kinetics_fit_history(self): pass
    def _visible_kinetics_fit_curves(self): return fit_controller.visible_kinetics_fit_curves(self)
    def _fit_processing_steps(self, _node): return []
    @staticmethod
    def _origin_curve_columns(curves, axis_name):
        return (
            [axis_name] + [c[2] for c in curves],
            [c[2] for c in curves],
            [c[3] for c in curves],
            [axis_name] + ["Y"] * len(curves),
        )
    def _recorded_view_state(self): return pipeline_controller.recorded_view_state(self)
    def _pin_tr_view(self): pass
    def _restore_kinetics_selection(self, *_args): pass
    def _update_selection_views(self): pass


class NormalizationKernelTests(unittest.TestCase):
    """Pure unit tests for normalization modes, signs, scopes, formatting, and legacy compatibility."""

    def test_peak_range_vs_peak_full_ignores_off_range_spike(self):
        x = np.array([-5.0, 0.0, 1.0, 5.0, 10.0], dtype=float)
        y = np.array([-80.0, 1.0, -4.0, -2.0, -0.5], dtype=float)

        vis_state = norm_mod.make_rule_state(
            norm_mod.MODE_PEAK_RANGE, x_range=(0.0, 10.0), sign_mode=norm_mod.SIGN_PRESERVE
        )
        scaled_vis, fac_vis = norm_mod.apply_curve(vis_state, y, x, CURRENT_CURVE_KEY)
        self.assertAlmostEqual(fac_vis, 0.25)
        self.assertAlmostEqual(float(scaled_vis[2]), -1.0)

        full_state = norm_mod.make_rule_state(
            norm_mod.MODE_PEAK_FULL, sign_mode=norm_mod.SIGN_PRESERVE
        )
        scaled_full, fac_full = norm_mod.apply_curve(full_state, y, x, CURRENT_CURVE_KEY)
        self.assertAlmostEqual(fac_full, 1.0 / 80.0)
        self.assertAlmostEqual(float(scaled_full[0]), -1.0)

    def test_sign_preserve_vs_flip_positive(self):
        x = np.array([0.0, 1.0, 2.0], dtype=float)
        gsb = np.array([-0.5, -2.0, -1.0], dtype=float)
        esa = np.array([0.5, 4.0, 1.0], dtype=float)

        preserve = norm_mod.make_rule_state(
            norm_mod.MODE_PEAK_FULL, sign_mode=norm_mod.SIGN_PRESERVE
        )
        y_gsb, f_gsb = norm_mod.apply_curve(preserve, gsb, x, "c1")
        y_esa, f_esa = norm_mod.apply_curve(preserve, esa, x, "c2")
        self.assertAlmostEqual(f_gsb, 0.5)
        self.assertAlmostEqual(float(np.min(y_gsb)), -1.0)
        self.assertAlmostEqual(f_esa, 0.25)
        self.assertAlmostEqual(float(np.max(y_esa)), 1.0)

        flip = norm_mod.make_rule_state(
            norm_mod.MODE_PEAK_FULL, sign_mode=norm_mod.SIGN_FLIP_POSITIVE
        )
        y_gsb_f, f_gsb_f = norm_mod.apply_curve(flip, gsb, x, "c1")
        self.assertAlmostEqual(f_gsb_f, -0.5)
        self.assertAlmostEqual(float(np.max(y_gsb_f)), 1.0)

    def test_reference_interpolation_and_out_of_range_skip(self):
        x = np.array([0.0, 2.0, 4.0], dtype=float)
        y = np.array([0.0, 10.0, 2.0], dtype=float)

        state = norm_mod.make_rule_state(
            norm_mod.MODE_TIME, coordinate=1.0, label="1 ps"
        )
        scaled, factor = norm_mod.apply_curve(state, y, x, "c1")
        self.assertAlmostEqual(factor, 0.2)
        self.assertAlmostEqual(float(np.interp(1.0, x, scaled)), 1.0)

        oob_state = norm_mod.make_rule_state(norm_mod.MODE_TIME, coordinate=10.0)
        info = norm_mod.evaluate_curve(oob_state, y, x, "c1")
        self.assertIsNone(info["factor"])
        self.assertEqual(info["reason"], "invalid_ref")

    def test_window_mean_and_narrow_bracket_midpoint_fallback(self):
        x = np.array([0.0, 1.0, 2.0, 10.0], dtype=float)
        y = np.array([2.0, 4.0, 6.0, 1.0], dtype=float)

        win_state = norm_mod.make_rule_state(norm_mod.MODE_WINDOW, x_range=(0.0, 2.0))
        scaled, factor = norm_mod.apply_curve(win_state, y, x, "c1")
        self.assertAlmostEqual(factor, 0.25)  # mean(2,4,6) = 4
        self.assertAlmostEqual(float(np.mean(scaled[:3])), 1.0)

        # Narrow bracket strictly between x=0.0 and x=1.0 hits midpoint 0.5 -> interp=3.0
        narrow_state = norm_mod.make_rule_state(norm_mod.MODE_WINDOW, x_range=(0.4, 0.6))
        info = norm_mod.evaluate_curve(narrow_state, y, x, "c1")
        self.assertAlmostEqual(info["ref_value"], 3.0)
        self.assertAlmostEqual(info["factor"], 1.0 / 3.0)

    def test_scope_selected_filters_other_curves(self):
        x = np.array([0.0, 1.0], dtype=float)
        y = np.array([0.0, 5.0], dtype=float)
        state = norm_mod.make_rule_state(
            norm_mod.MODE_PEAK_FULL,
            scope=norm_mod.SCOPE_SELECTED,
            targets=["600 nm"],
        )
        ok_info = norm_mod.evaluate_curve(state, y, x, "600 nm")
        skip_info = norm_mod.evaluate_curve(state, y, x, CURRENT_CURVE_KEY)
        self.assertAlmostEqual(ok_info["factor"], 0.2)
        self.assertIsNone(skip_info["factor"])
        self.assertEqual(skip_info["reason"], "unselected")

    def test_zero_nan_bool_rejection_and_labels(self):
        self.assertIsNone(norm_mod.factor_from_ref(0.0))
        self.assertIsNone(norm_mod.factor_from_ref(float("nan")))
        self.assertIsNone(norm_mod.factor_from_ref(True))

        state = norm_mod.make_rule_state(
            norm_mod.MODE_WINDOW,
            x_range=(0.5, 5.0),
            sign_mode=norm_mod.SIGN_FLIP_POSITIVE,
            scope=norm_mod.SCOPE_SELECTED,
            targets=["c1", "c2"],
            label="0.5–5 ps",
        )
        self.assertEqual(norm_mod.format_axis_label(state, "ps"),
                         "Norm. Mean [0.5–5 ps] (+1) (a.u.)")
        self.assertIn("flip to +1", norm_mod.format_state_summary(state, "EN", "ps"))
        self.assertIn("2 selected", norm_mod.format_state_summary(state, "EN", "ps"))
        self.assertIn("翻正到 +1", norm_mod.format_state_summary(state, "ZH", "ps"))

    def test_legacy_make_time_state_and_copy_state_compatibility(self):
        legacy = norm_mod.make_time_state(5.0, "5 ps", {"550 nm": -0.25}, 1.0)
        self.assertFalse(legacy["live"])
        self.assertEqual(legacy["sign_mode"], norm_mod.SIGN_FLIP_POSITIVE)
        self.assertEqual(legacy["scope"], norm_mod.SCOPE_SELECTED)
        self.assertEqual(legacy["targets"], ["550 nm"])
        self.assertAlmostEqual(norm_mod.factor_for(legacy, "550 nm", UNIT_MOD), -0.25 / 1000.0)
        self.assertIsNone(norm_mod.factor_for(legacy, "other", UNIT_MOD))

        raw_old = {"mode": "reference", "coordinate": 5.0, "factors": {"a": 2.0}}
        migrated = norm_mod.copy_state(raw_old)
        self.assertFalse(migrated["live"])
        self.assertEqual(migrated["sign_mode"], norm_mod.SIGN_FLIP_POSITIVE)
        self.assertEqual(migrated["scope"], norm_mod.SCOPE_SELECTED)

        lvl, vcenter = norm_mod.resolve_color_levels(np.array([-1.0, 2.0]), center_zero=True)
        self.assertEqual(lvl, (-1.0, 2.0))
        self.assertEqual(vcenter, 0.0)


class NormalizationControllerTests(unittest.TestCase):
    """Controller-level tests for scopes, sweeps, viewport restore, Undo, and all bug fixes."""

    def test_selected_priority_does_not_leak_same_label_to_current_curve(self):
        ds = _DummyDataset()
        app = _FakeControllerApp(ds)
        # Retain a curve with exact same label as current (wl=0 -> 500.00 nm)
        cur_lbl = app._current_tr_label()
        app.retained.curves.append((ds.times.copy(), ds.data[1].copy(), cur_lbl))
        app.retained.tr_selected.add(cur_lbl)

        ok = app.normalize_peak_full("tr")
        self.assertTrue(ok)
        self.assertEqual(app.kinetics_norm["scope"], norm_mod.SCOPE_SELECTED)
        self.assertEqual(app.kinetics_norm["targets"], [cur_lbl])
        # Retained curve normalized, CURRENT_CURVE_KEY remains unnormalized!
        self.assertIsNotNone(app._curve_norm_factor("tr", cur_lbl))
        self.assertIsNone(app._curve_norm_factor("tr", CURRENT_CURVE_KEY))

    def test_toggle_flip_sign_preserves_targets_and_updates_pref(self):
        ds = _DummyDataset()
        app = _FakeControllerApp(ds)
        app.retained.curves.append((ds.times.copy(), ds.data[1].copy(), "GSB 550 nm"))
        app.retained.tr_selected.add("GSB 550 nm")
        self.assertTrue(app.normalize_peak_full("tr"))

        # Change user selection afterwards; flipping sign should still keep GSB 550 nm scope!
        app.retained.tr_selected.clear()
        self.assertTrue(app.toggle_norm_flip_sign("tr"))
        self.assertEqual(app.kinetics_norm["scope"], norm_mod.SCOPE_SELECTED)
        self.assertEqual(app.kinetics_norm["targets"], ["GSB 550 nm"])
        self.assertEqual(app.kinetics_norm["sign_mode"], norm_mod.SIGN_FLIP_POSITIVE)
        self.assertAlmostEqual(app._curve_norm_factor("tr", "GSB 550 nm"), -1.0 / 40.0)

        # Pref when inactive
        app.clear_kinetics_normalization()
        self.assertTrue(app._norm_flip_pref["tr"])
        self.assertFalse(app.toggle_norm_flip_sign("tr"))
        self.assertFalse(app._norm_flip_pref["tr"])

    def test_viewport_preserves_x_fits_y_and_restores_on_clear_and_undo(self):
        ds = _DummyDataset()
        app = _FakeControllerApp(ds)
        app.ranges.tr_xlim = (0.5, 50.0)
        app.ranges.tr_ylim = (-55.0, 520.0)
        app.ranges.auto_lock_tr = False
        app.ranges.lock_all_tr = False

        self.assertTrue(app.normalize_peak_visible("tr"))
        # X limits untouched
        self.assertEqual(app.ranges.tr_xlim, (0.5, 50.0))
        # Off-range +500 mOD spike at t=-2 is excluded from Y fit inside [0.5, 50.0]
        self.assertLessEqual(app.ranges.tr_ylim[1], 1.2)
        self.assertIsNotNone(app._pre_norm_view["tr"])

        # Clear restores original unlocked pre-norm Y limits and flags without altering X
        app.clear_kinetics_normalization()
        self.assertFalse(app._norm_active("tr"))
        self.assertEqual(app.ranges.tr_xlim, (0.5, 50.0))
        self.assertEqual(app.ranges.tr_ylim, (-55.0, 520.0))
        self.assertFalse(app.ranges.auto_lock_tr)
        self.assertFalse(app.ranges.lock_all_tr)

        # Undo restores active normalization; second undo restores pre-norm clean state
        self.assertTrue(app.undo_workspace())
        self.assertTrue(app._norm_active("tr"))
        self.assertTrue(app.undo_workspace())
        self.assertFalse(app._norm_active("tr"))
        self.assertIsNone(app._pre_norm_view["tr"])
        self.assertTrue(app.redo_workspace())
        self.assertTrue(app._norm_active("tr"))

        # When lock_all_tr was active before normalization, clearing restores it & raw auto Y
        app.clear_kinetics_normalization()
        app.ranges.lock_all_tr = True
        app.redraw_tr()
        raw_full_ylim = app.ranges.tr_ylim
        self.assertGreater(raw_full_ylim[1], 400.0)
        self.assertTrue(app.normalize_peak_visible("tr"))
        app.clear_kinetics_normalization()
        self.assertTrue(app.ranges.lock_all_tr)
        for got, exp in zip(app.ranges.tr_ylim, raw_full_ylim):
            self.assertAlmostEqual(got, exp, places=9)

    def test_sweep_updates_live_normalization_and_bug2_unit_switch(self):
        ds = _DummyDataset()
        app = _FakeControllerApp(ds)
        app.ranges.tr_xlim = (0.0, 100.0)
        app.ranges.tr_ylim = (-25.0, 25.0)
        app.ranges.bl_ylim = (-25.0, 25.0)

        self.assertTrue(app.normalize_peak_visible("tr"))
        self.assertTrue(app.normalize_peak_full("bl"))
        # wl_idx=0 -> peak in [0, 100] is +20 mOD -> factor = 1/20
        f0 = app._curve_norm_factor("tr", CURRENT_CURVE_KEY)
        self.assertAlmostEqual(f0, 1.0 / 20.0)

        # Crosshair sweeps to wl_idx=1 (GSB peak -40 mOD -> |ref|=40 -> factor=1/40)
        app.data.wl_idx = 1
        app.data.tr_wl_idx = 1
        app.redraw_tr()
        f1 = app._curve_norm_factor("tr", CURRENT_CURVE_KEY)
        self.assertAlmostEqual(f1, 1.0 / 40.0)
        tr_norm_ylim_before = app.ranges.tr_ylim
        bl_norm_ylim_before = app.ranges.bl_ylim

        # Bug #2 fix: switching mOD -> OD keeps normalized tr_ylim & bl_ylim unchanged,
        # while rescaling pre-norm saved raw ylims by 0.001!
        app._on_unit_action("OD")
        for got, exp in zip(app.ranges.tr_ylim, tr_norm_ylim_before):
            self.assertAlmostEqual(got, exp, places=12)
        for got, exp in zip(app.ranges.bl_ylim, bl_norm_ylim_before):
            self.assertAlmostEqual(got, exp, places=12)
        self.assertAlmostEqual(app._pre_norm_view["tr"]["ylim"][1], 0.025)
        self.assertAlmostEqual(app._pre_norm_view["bl"]["ylim"][1], 0.025)

    def test_bug3abc_retained_recipes_clear_sync_origin_and_fit_metadata(self):
        ds = _DummyDataset()
        app = _FakeControllerApp(ds)
        recipe = app._current_curve_recipe("tr")

        # Bug #3a: when unnormalized, no factor attached
        self.assertNotIn("factor", app._curve_recipe_with_factor(recipe))

        # Normalize ONLY one retained curve -> CURRENT_CURVE_KEY excluded!
        app.retained.curves.append((ds.times.copy(), ds.data[1].copy(), "550.00 nm"))
        app.retained.tr_origins["550.00 nm"] = "retained"
        app.retained.recipes["tr"]["550.00 nm"] = {
            "profile": "tr", "target": "s1", "index": 1, "mode": "common"
        }
        app.retained.tr_selected.add("550.00 nm")
        self.assertTrue(app.normalize_peak_full("tr"))

        self.assertNotIn("factor", app._curve_recipe_with_factor(recipe))

        # Bug #3c: Origin export labels ONLY normalized curves as a.u. and unselected as mOD
        payload = origin_controller.prepare_origin_export(app, "kinetics")
        self.assertIsNotNone(payload)
        _title, _cols, names, units, _axes = payload
        unit_by_name = dict(zip(names, units))
        self.assertEqual(unit_by_name["550.00 nm"], "a.u.")
        self.assertEqual(unit_by_name[app._current_tr_label()], "mOD")

        # fit_controller records normalization_mode & sign for selected curve
        cands = fit_controller.kinetics_fit_candidates(app, None)
        cand_map = {c["label"]: c for c in cands}
        self.assertTrue(cand_map["550.00 nm"]["source"]["normalized"])
        self.assertEqual(cand_map["550.00 nm"]["source"]["normalization_mode"],
                         norm_mod.MODE_PEAK_FULL)
        self.assertEqual(cand_map["550.00 nm"]["source"]["normalization_sign"],
                         norm_mod.SIGN_PRESERVE)
        self.assertFalse(cand_map[app._current_tr_label()]["source"]["normalized"])

        # Bug #3b: remove_retained_kinetics_at / remove_selected / clear all sync & clean up norm
        retained_ops.remove_selected_retained_curves(app, "tr")
        self.assertFalse(app._norm_active("tr"))

        # Retain two curves, select one & normalize it, then remove_retained_kinetics_at(0)
        app.retained.curves.append((ds.times.copy(), ds.data[1].copy(), "550.00 nm"))
        app.retained.curves.append((ds.times.copy(), ds.data[2].copy(), "600.00 nm"))
        app.retained.tr_selected.clear()
        app.retained.tr_selected.add("550.00 nm")
        self.assertTrue(app.normalize_peak_full("tr"))
        retained_ops.remove_retained_kinetics_at(app, 0, "Remove", "remove")
        self.assertFalse(app._norm_active("tr"))

        # Check clear_retained_kinetics on selected retained curve also clears empty norm
        app.retained.tr_selected.clear()
        app.retained.tr_selected.add("600.00 nm")
        self.assertTrue(app.normalize_peak_full("tr"))
        retained_ops.clear_retained_kinetics(app)
        self.assertFalse(app._norm_active("tr"))

        # Check recipe factor when ALL visible normalized
        app.normalize_peak_full("tr")
        full_rec = app._curve_recipe_with_factor(recipe)
        self.assertIn("factor", full_rec)
        self.assertEqual(full_rec["normalization_mode"], norm_mod.MODE_PEAK_FULL)
        self.assertEqual(full_rec["normalization_sign"], norm_mod.SIGN_PRESERVE)

    def test_avg_band_live_preview_normalized_when_scope_all(self):
        ds = _DummyDataset()
        app = _FakeControllerApp(ds)
        self.assertTrue(app.normalize_peak_full("tr"))
        self.assertTrue(retained_ops.start_avg_band(app, "bl"))
        retained_ops.on_avg_band_changed(app, "bl", 500.0, 560.0)
        self.assertIsNotNone(app.tr_panel.last_avg_preview)
        _px, py, y_is_disp = app.tr_panel.last_avg_preview
        self.assertTrue(y_is_disp)
        self.assertAlmostEqual(float(np.max(np.abs(py))), 1.0, places=5)

    def test_pipeline_controller_roundtrips_new_live_and_legacy_records(self):
        ds = _DummyDataset()
        app = _FakeControllerApp(ds)
        app.normalize_peak_visible("tr")
        app.toggle_norm_flip_sign("tr")
        step_new = dict(app.pipeline[-1])
        self.assertIn("normalized to peak in", pipeline_step_summary(step_new))
        self.assertIn("flip to +1", pipeline_step_summary(step_new))

        # Reset and restore live rule from pipeline
        saved_norm = norm_mod.copy_state(app.kinetics_norm)
        app.kinetics_norm = norm_mod.empty_state()
        pipeline_controller.restore_recorded_view_state(app)
        self.assertEqual(app.kinetics_norm["mode"], norm_mod.MODE_PEAK_RANGE)
        self.assertEqual(app.kinetics_norm["sign_mode"], norm_mod.SIGN_FLIP_POSITIVE)
        self.assertEqual(app.kinetics_norm["x_range"], saved_norm["x_range"])
        self.assertTrue(app._norm_flip_pref["tr"])

        # Legacy static MODE_TIME record without "live" key
        app.pipeline = [{
            "op": "normalize_kinetics",
            "params": {
                "mode": "reference",
                "coordinate": 5.0,
                "reference_label": "5 ps",
                "factors": {"500.00 nm": 0.1},
                "unit_scale": 1000.0,
            },
        }]
        pipeline_controller.restore_recorded_view_state(app)
        self.assertFalse(app.kinetics_norm["live"])
        self.assertEqual(app.kinetics_norm["sign_mode"], norm_mod.SIGN_FLIP_POSITIVE)
        self.assertEqual(app.kinetics_norm["scope"], norm_mod.SCOPE_SELECTED)

    def test_split_norm_default_mode_time_and_remembered_reapply(self):
        ds = _DummyDataset()
        app = _FakeControllerApp(ds)

        # Idle empty dataset disables Norm button via sync_toolbars
        empty_app = _FakeControllerApp(None)
        empty_app._sync_toolbars()
        self.assertFalse(empty_app.tr_panel.norm_state[0])
        self.assertFalse(empty_app.tr_panel.norm_state[2])

        # Default preferences: MODE_TIME + SIGN_PRESERVE on BOTH panels
        self.assertEqual(app._norm_mode_pref, {
            "tr": norm_mod.MODE_TIME,
            "bl": norm_mod.MODE_TIME,
        })
        self.assertEqual(app._norm_flip_pref, {"tr": False, "bl": False})
        self.assertIn("At Selected Time", app._norm_idle_tooltip("tr"))
        self.assertIn("At Selected Wavelength", app._norm_idle_tooltip("bl"))
        self.assertIn("preserve sign", app._norm_idle_tooltip("tr"))

        # 1-click apply on TR & BL activates MODE_TIME + SIGN_PRESERVE; 2nd click re-applies (never clears) and preserves _pre_norm_view
        self.assertTrue(app.quick_toggle_normalization("tr"))
        self.assertEqual(app.kinetics_norm["mode"], norm_mod.MODE_TIME)
        self.assertEqual(app.kinetics_norm["sign_mode"], norm_mod.SIGN_PRESERVE)
        self.assertAlmostEqual(app.kinetics_norm["coordinate"], float(ds.times[2]))
        self.assertTrue(app.tr_panel.norm_state[0])
        self.assertTrue(app.tr_panel.norm_state[2])
        self.assertIn("Normalized:", app.tr_panel.norm_state[1])
        saved_tr_pre_view = app._pre_norm_view["tr"]
        self.assertIsNotNone(saved_tr_pre_view)

        # Move selected time and click Norm again: stays active, re-anchors, keeps _pre_norm_view intact
        app.data.tr_t_idx = 3
        app.data.t_idx = 3
        self.assertTrue(app.quick_toggle_normalization("tr"))
        self.assertTrue(app._norm_active("tr"))
        self.assertEqual(app.kinetics_norm["mode"], norm_mod.MODE_TIME)
        self.assertAlmostEqual(app.kinetics_norm["coordinate"], float(ds.times[3]))
        self.assertEqual(app._pre_norm_view["tr"], saved_tr_pre_view)

        app.clear_kinetics_normalization()
        self.assertFalse(app._norm_active("tr"))

        self.assertTrue(app.quick_toggle_normalization("bl"))
        self.assertEqual(app.spectrum_norm["mode"], norm_mod.MODE_TIME)
        self.assertEqual(app.spectrum_norm["sign_mode"], norm_mod.SIGN_PRESERVE)
        self.assertAlmostEqual(app.spectrum_norm["coordinate"], float(ds.wavelengths[0]))
        saved_bl_pre_view = app._pre_norm_view["bl"]
        app.data.wl_idx = 1
        self.assertTrue(app.quick_toggle_normalization("bl"))
        self.assertTrue(app._norm_active("bl"))
        self.assertAlmostEqual(app.spectrum_norm["coordinate"], float(ds.wavelengths[1]))
        self.assertEqual(app._pre_norm_view["bl"], saved_bl_pre_view)
        app.clear_spectrum_normalization()
        self.assertFalse(app._norm_active("bl"))

        # Selecting Peak in Visible Range updates preference & reapplies after explicit Clear
        self.assertTrue(app.normalize_peak_visible("tr"))
        self.assertEqual(app._norm_mode_pref["tr"], norm_mod.MODE_PEAK_RANGE)
        self.assertIsNone(app._norm_range_pref["tr"])
        self.assertTrue(app.quick_toggle_normalization("tr"))
        self.assertEqual(app.kinetics_norm["mode"], norm_mod.MODE_PEAK_RANGE)
        app.clear_kinetics_normalization()
        self.assertFalse(app._norm_active("tr"))
        self.assertTrue(app.quick_toggle_normalization("tr"))
        self.assertEqual(app.kinetics_norm["mode"], norm_mod.MODE_PEAK_RANGE)
        app.clear_kinetics_normalization()
        self.assertFalse(app._norm_active("tr"))

        # Custom Window Mean remembers [0.5, 5.0] across sign flip, Clear Normalization, undo & pipeline restore
        self.assertTrue(plot_actions.apply_normalization_rule(
            app, "tr", norm_mod.MODE_WINDOW, x_range=(0.5, 5.0), remember_range=True,
        ))
        self.assertTrue(app.toggle_norm_flip_sign("tr"))
        self.assertEqual(app._norm_range_pref["tr"], [0.5, 5.0])
        app.clear_kinetics_normalization()
        self.assertFalse(app._norm_active("tr"))
        self.assertTrue(app.quick_toggle_normalization("tr"))
        self.assertEqual(app.kinetics_norm["mode"], norm_mod.MODE_WINDOW)
        self.assertEqual(app.kinetics_norm["x_range"], [0.5, 5.0])
        self.assertEqual(app.kinetics_norm["sign_mode"], norm_mod.SIGN_FLIP_POSITIVE)

        # Undo restores previous snapshot without losing preference consistency
        self.assertTrue(app.undo_workspace())
        self.assertFalse(app._norm_active("tr"))
        self.assertTrue(app.redo_workspace())
        self.assertEqual(app.kinetics_norm["mode"], norm_mod.MODE_WINDOW)

        # Pipeline restore preserves mode/range preferences
        app._norm_mode_pref["tr"] = norm_mod.MODE_TIME
        app._norm_range_pref["tr"] = None
        pipeline_controller.restore_recorded_view_state(app)
        self.assertEqual(app._norm_mode_pref["tr"], norm_mod.MODE_WINDOW)
        self.assertEqual(app._norm_range_pref["tr"], [0.5, 5.0])

    def test_strings_and_qss_selectors_for_split_norm_and_chirp(self):
        from ta_analyzer.ui_qt import strings, theme

        required_keys = (
            "profile_norm_btn",
            "profile_norm_menu_tip",
            "range_tip_norm_idle",
            "range_tip_norm_active",
            "norm_mode_short_reference_tr",
            "norm_mode_short_reference_bl",
            "norm_mode_short_peak_range",
            "norm_mode_short_peak_full",
            "norm_mode_short_window",
            "norm_sign_short_preserve",
            "norm_sign_short_flip",
            "ctrl_chirp",
            "ctrl_chirp_tip",
        )
        en = strings.STRINGS["EN"]
        zh = strings.STRINGS["ZH"]
        self.assertEqual(set(en.keys()), set(zh.keys()))
        for key in required_keys:
            self.assertTrue(str(en.get(key, "")).strip(), f"Missing EN key: {key}")
            self.assertTrue(str(zh.get(key, "")).strip(), f"Missing ZH key: {key}")

        qss_tpl = theme.QSS_TEMPLATE.template
        for selector in (
            "QFrame#tr_norm_group",
            "QToolButton#tr_norm_button",
            "QToolButton#bl_norm_button",
            "QToolButton#tr_norm_menu_button",
            "QToolButton#bl_norm_menu_button",
            "QPushButton#chirp_button",
        ):
            self.assertIn(selector, qss_tpl)


@unittest.skipIf(export_figs is None, "matplotlib unavailable: %s" % _MPL_ERROR)
class NormalizationExportFigsTests(unittest.TestCase):
    """Export figure tests including Bug #1 (current kinetics normalized via CURRENT_CURVE_KEY)."""

    def test_bug1_render_tr_and_bl_live_and_legacy_export(self):
        ds = _DummyDataset()
        ret_t = ds.times.copy()
        ret_y = ds.data[1].copy()
        state = export_figs.ExportState(
            dataset=ds,
            wl_idx=0,
            t_idx=2,
            unit_scale=UNIT_MOD,
            retained=[(ret_t, ret_y, "GSB 550 nm")],
            retained_bl=[(ds.wavelengths.copy(), ds.data[:, 1].copy(), "0 ps")],
            kinetics_norm=norm_mod.make_rule_state(
                norm_mod.MODE_PEAK_RANGE,
                x_range=(0.0, 100.0),
                sign_mode=norm_mod.SIGN_PRESERVE,
            ),
            spectrum_norm=norm_mod.make_rule_state(
                norm_mod.MODE_PEAK_FULL,
                sign_mode=norm_mod.SIGN_FLIP_POSITIVE,
            ),
        )
        fig_tr = export_figs.render_tr(state)
        ax_tr = fig_tr.axes[0]
        self.assertIn("Norm. Peak [0–100 ps]", ax_tr.get_ylabel())
        # Two lines: retained (index 0) and current (index 1); current curve peak in [0, 100] = +1.0!
        cur_x, cur_y = ax_tr.lines[1].get_data()
        in_win = (cur_x >= 0.0) & (cur_x <= 100.0)
        self.assertAlmostEqual(float(np.max(cur_y[in_win])), 1.0)
        ret_line_x, ret_line_y = ax_tr.lines[0].get_data()
        self.assertAlmostEqual(float(np.min(ret_line_y)), -1.0)

        fig_bl = export_figs.render_bl(state)
        ax_bl = fig_bl.axes[0]
        self.assertEqual(ax_bl.get_ylabel(), "Norm. Peak (+1) (a.u.)")
        bl_cur_y = ax_bl.lines[1].get_ydata()
        self.assertAlmostEqual(float(np.max(bl_cur_y)), 1.0)

        # Legacy frozen CURRENT_CURVE_KEY in render_tr
        legacy_state = export_figs.ExportState(
            dataset=ds,
            wl_idx=0,
            t_idx=2,
            unit_scale=UNIT_MOD,
            kinetics_norm=norm_mod.make_time_state(
                1.0, "1 ps", {CURRENT_CURVE_KEY: 0.05}, UNIT_MOD
            ),
        )
        fig_leg = export_figs.render_tr(legacy_state)
        leg_x, leg_y = fig_leg.axes[0].lines[0].get_data()
        self.assertAlmostEqual(float(np.interp(1.0, leg_x, leg_y)), 1.0)


@unittest.skipIf(QtApp is None, "PySide6/Qt unavailable: %s" % _QT_ERROR)
class NormalizationQtUITests(unittest.TestCase):
    """Offscreen Qt UI tests at 1040x720 covering buttons, menus, dialog, guides, Bug #4."""

    @classmethod
    def setUpClass(cls):
        cls._qt_app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def _make_window(self):
        win = QtApp()
        win.resize(1040, 720)
        win.load_paths([os.path.join(ROOT, "examples", "synthetic-ta.csv")])
        win.show()
        self._qt_app.processEvents()
        return win

    def test_toolbar_geometry_menus_guides_themes_and_status_bug4(self):
        empty_win = QtApp()
        try:
            empty_win.resize(1040, 720)
            self.assertEqual(empty_win.controls_panel.layout().count(), 4)
            self.assertFalse(empty_win.controls_panel.chirp_button.isEnabled())
            for panel in (empty_win.tr_panel, empty_win.bl_panel):
                self.assertNotIn("norm", panel._tool_buttons)
                self.assertFalse(panel.norm_button.isEnabled())
                self.assertFalse(panel.norm_menu_button.isEnabled())
        finally:
            empty_win.close()

        win = self._make_window()
        try:
            open_geo = win.controls_panel.open_csv_button.geometry()
            chirp_geo = win.controls_panel.chirp_button.geometry()
            self.assertTrue(win.controls_panel.chirp_button.isVisible())
            self.assertTrue(win.controls_panel.chirp_button.isEnabled())
            self.assertGreater(chirp_geo.left(), open_geo.right())
            self.assertFalse(open_geo.intersects(chirp_geo))

            for panel in (win.tr_panel, win.bl_panel):
                self.assertTrue(panel.norm_group.isVisible())
                self.assertTrue(panel.norm_button.isEnabled())
                self.assertTrue(panel.norm_menu_button.isEnabled())
                self.assertTrue(panel.badge.rect().contains(panel.norm_group.geometry()))
                self.assertFalse(panel.range_group.geometry().intersects(panel.norm_group.geometry()))
                self.assertFalse(panel.show_check.geometry().intersects(panel.norm_group.geometry()))
                fit_btn = getattr(panel, "fit_button", None)
                if fit_btn is not None:
                    self.assertFalse(fit_btn.geometry().intersects(panel.norm_group.geometry()))
                    self.assertLess(panel.norm_group.geometry().right(), fit_btn.geometry().left())

            # 1-click split Norm button applies & re-applies default At Selected Time/Wavelength (preserve sign); only Clear Normalization turns it off
            win.tr_panel.norm_button.click()
            self._qt_app.processEvents()
            self.assertTrue(win._norm_active("tr"))
            self.assertTrue(win.tr_panel.norm_button.isChecked())
            self.assertTrue(win.tr_panel.norm_menu_button.isChecked())
            win.tr_panel.norm_button.click()
            self._qt_app.processEvents()
            self.assertTrue(win._norm_active("tr"))
            self.assertTrue(win.tr_panel.norm_button.isChecked())
            self.assertTrue(win.tr_panel.norm_menu_button.isChecked())
            win.clear_kinetics_normalization()
            self._qt_app.processEvents()
            self.assertFalse(win._norm_active("tr"))
            self.assertFalse(win.tr_panel.norm_button.isChecked())
            self.assertFalse(win.tr_panel.norm_menu_button.isChecked())

            menu = win._build_plot_menu("kinetics")
            self.assertIsNotNone(menu.findChild(QtWidgets.QMenu, "norm_submenu_tr"))

            # Bug #4: status bar shows physical unit even with TR norm active
            self.assertTrue(win.normalize_peak_visible("tr"))
            self._qt_app.processEvents()
            status = win._status_text()
            self.assertIn("mOD", status)
            self.assertNotIn("a.u.", status)
            self.assertTrue(win.tr_panel._norm_region.isVisible())
            self.assertFalse(win.tr_panel._norm_line.isVisible())

            # Switch through the toolbar and verify the guide stays visible.
            scale_combo = win.tr_panel.scale_combo
            log_index = scale_combo.findData("log")
            self.assertGreaterEqual(log_index, 0)
            scale_combo.setCurrentIndex(log_index)
            self._qt_app.processEvents()
            self.assertTrue(win.tr_panel._norm_region.isVisible())
            win.set_theme("dark", persist=False)
            self._qt_app.processEvents()
            win.set_language("ZH", persist=False)
            self._qt_app.processEvents()
            self.assertEqual(win.tr_panel.norm_button.text(), "归一化")
            self.assertEqual(win.controls_panel.chirp_button.text(), "Chirp 校正…")
            win.normalize_kinetics_at_selection()
            self._qt_app.processEvents()
            self.assertTrue(win.tr_panel._norm_line.isVisible())
        finally:
            win.new_project(confirm=False)
            win.close()

    def test_normalization_range_dialog(self):
        dlg = NormalizationRangeDialog(
            None,
            "tr",
            default_lo=0.0,
            default_hi=10.0,
            visible_range=(-2.0, 50.0),
            selected_coord=5.0,
            bounds=(-5.0, 100.0),
        )
        dlg.from_edit.setText("10")
        dlg.to_edit.setText("2")
        dlg._accept()
        self.assertIsNone(dlg.result_spec())
        self.assertTrue(bool(dlg.error_label.text()))

        dlg.sel_chip_btn.click()
        dlg.vis_chip_btn.click()
        dlg.peak_radio.setChecked(True)
        dlg.flip_check.setChecked(True)
        dlg._accept()
        spec = dlg.result_spec()
        self.assertEqual(spec["mode"], norm_mod.MODE_PEAK_RANGE)
        self.assertEqual(spec["x_range"], (-2.0, 50.0))
        self.assertTrue(spec["flip_positive"])
        dlg.close()


if __name__ == "__main__":
    unittest.main()
