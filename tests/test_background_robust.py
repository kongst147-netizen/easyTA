# -*- coding: utf-8 -*-
"""Tests for Topic 6A: Robust Negative-Delay Background Subtraction."""
import json
import os
import tempfile
import types
import unittest
from unittest import mock

import numpy as np

from ta_analyzer.core import batch as batch_core
from ta_analyzer.core import data as core_data
from ta_analyzer.core import kernel
from ta_analyzer.core.ops import BACKGROUND_MODES, run_pipeline_op
from ta_analyzer.core.pipeline import apply_pipeline_steps
from ta_analyzer.ui_qt import pipeline as ui_pipeline
from ta_analyzer.ui_qt.strings import STRINGS, ui_text

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SYNTHETIC_CSV = os.path.join(ROOT_DIR, "examples", "synthetic-ta.csv")
BGSUB_RECIPE = os.path.join(ROOT_DIR, "examples", "background-subtraction.tas")

_QT_AVAILABLE = False
_QT_SKIP_REASON = "PySide6.QtWidgets is unavailable"
try:
    from PySide6 import QtCore, QtWidgets

    _QT_AVAILABLE = True
except Exception as _exc:  # pragma: no cover - depends on host Qt DLLs
    _QT_SKIP_REASON = f"PySide6 unavailable: {_exc}"


def _write_csv(path, times, wavelengths, data):
    mat = np.empty((len(wavelengths) + 1, len(times) + 1), dtype=float)
    mat[0, 0] = np.nan
    mat[0, 1:] = times
    mat[1:, 0] = wavelengths
    mat[1:, 1:] = data
    np.savetxt(path, mat, delimiter=",", fmt="%.8g")


class BackgroundCoreUnitTests(unittest.TestCase):
    def test_legacy_replay_byte_for_byte_compatibility(self):
        self.assertEqual(kernel.PIPELINE_OP_SUFFIX["background_subtract"], "_bgsub")
        self.assertEqual(kernel.BACKGROUND_MODES, ("first_n", "time_window", "dataset"))
        self.assertEqual(BACKGROUND_MODES, ("first_n", "time_window", "dataset"))
        self.assertEqual(
            kernel.BACKGROUND_ESTIMATORS,
            ("mean", "median", "trimmed_3sigma"),
        )

        with open(BGSUB_RECIPE, "r", encoding="utf-8") as handle:
            recipe = json.load(handle)

        src = core_data.Dataset(SYNTHETIC_CSV)
        expected = kernel.background_subtract_matrix(src.data, 3)

        created, report = apply_pipeline_steps({"s1": src}, recipe["pipeline"])
        self.assertEqual(report[0]["op"], "background_subtract")
        self.assertTrue(np.array_equal(created[0].data, expected))

        for params in (
            {"n_first": 3},
            {"mode": "first_n", "n_first": 3},
            {"mode": "first_n", "n_first": 3, "estimator": "mean"},
        ):
            res = run_pipeline_op("background_subtract", [src], params)
            self.assertEqual(res["suffix"], "_bgsub")
            self.assertTrue(np.array_equal(res["data"], expected))

        self.assertEqual(
            kernel.pipeline_step_summary(recipe["pipeline"][0]),
            "subtract mean of first 3 spectra",
        )
        self.assertEqual(
            kernel.pipeline_step_summary({"op": "background_subtract", "params": {"mode": "dataset"}}),
            "subtract a background file (interpolated to the data time axis)",
        )

    def test_select_background_columns_first_n_and_time_window(self):
        times = np.array([-5.0, -3.0, -1.0, -0.5, 0.0, 0.5, 2.0])
        self.assertTrue(np.array_equal(
            kernel.select_background_columns(times, mode="first_n", n_first=3),
            np.array([0, 1, 2]),
        ))
        for bad_n in (0, -1, 8, None, True, 1.5, "abc"):
            with self.assertRaises(ValueError):
                kernel.select_background_columns(times, mode="first_n", n_first=bad_n)

        self.assertTrue(np.array_equal(
            kernel.select_background_columns(times, mode="time_window", t_max=-0.5),
            np.array([0, 1, 2, 3]),
        ))
        self.assertTrue(np.array_equal(
            kernel.select_background_columns(times, mode="time_window", t_min=-3.0, t_max=-0.5),
            np.array([1, 2, 3]),
        ))

        # NaN times are excluded cleanly; 0 matching frames raises ValueError (no fallback!)
        times_nan = np.array([np.nan, 0.0, 0.5, 1.0])
        with self.assertRaises(ValueError):
            kernel.select_background_columns(times_nan, mode="time_window", t_max=-0.5)

        with self.assertRaises(ValueError):
            kernel.select_background_columns(times, mode="time_window", t_min=0.0, t_max=-0.5)
        with self.assertRaises(ValueError):
            kernel.select_background_columns(times, mode="time_window", t_max=None)
        with self.assertRaises(ValueError):
            kernel.select_background_columns(times, mode="time_window", t_max=float("nan"))

    def test_estimate_background_spectrum_mean_median_and_trimmed_3sigma(self):
        # 6 pre-zero frames with slight noise + one huge cosmic-ray spike on row 1, col 2
        times = np.array([-5.0, -4.0, -3.0, -2.0, -1.0, -0.5, 1.0, 5.0])
        base = np.array([
            [0.010, 0.011, 0.009, 0.010, 0.012, 0.008, 0.100, 0.050],
            [0.020, 0.021, 5.000, 0.019, 0.022, 0.018, 0.200, 0.100],
            [0.030, 0.030, 0.030, 0.030, 0.030, 0.030, 0.300, 0.150],
        ])
        # Inject an isolated spike on noiseless row 2 (sigma == 0) at col 4
        base[2, 4] = 1.500
        cols = kernel.select_background_columns(times, mode="time_window", t_max=-0.5)

        est_mean = kernel.estimate_background_spectrum(base, cols, estimator="mean")
        self.assertGreater(est_mean["background"][1], 0.8)
        self.assertEqual(est_mean["outlier_count"], 0)

        est_med = kernel.estimate_background_spectrum(base, cols, estimator="median")
        self.assertAlmostEqual(est_med["background"][1], 0.0205, places=6)
        self.assertAlmostEqual(est_med["background"][2], 0.030, places=6)
        self.assertEqual(est_med["outlier_count"], 0)

        est_trim = kernel.estimate_background_spectrum(base, cols, estimator="trimmed_3sigma")
        self.assertFalse(est_trim["fallback_to_median"])
        self.assertEqual(est_trim["effective_estimator"], "trimmed_3sigma")
        self.assertEqual(est_trim["outlier_count"], 2)
        self.assertTrue(est_trim["outlier_mask"][1, 2])
        self.assertTrue(est_trim["outlier_mask"][2, 4])
        # Inlier mean for row 1 excludes col 2 (5.000), average of [0.020, 0.021, 0.019, 0.022, 0.018] == 0.020
        self.assertAlmostEqual(est_trim["background"][1], 0.020, places=9)
        # Inlier mean for row 2 excludes col 4 (1.500), yielding exact 0.030
        self.assertAlmostEqual(est_trim["background"][2], 0.030, places=9)

        # K < 5 triggers automatic fallback to median
        cols_small = kernel.select_background_columns(times, mode="first_n", n_first=4)
        est_fb = kernel.estimate_background_spectrum(base, cols_small, estimator="trimmed_3sigma")
        self.assertTrue(est_fb["fallback_to_median"])
        self.assertEqual(est_fb["effective_estimator"], "median")
        self.assertEqual(est_fb["outlier_count"], 0)
        self.assertFalse(np.any(est_fb["outlier_mask"]))
        self.assertTrue(np.allclose(
            est_fb["background"], np.nanmedian(base[:, cols_small], axis=1)
        ))

        # Row with < 5 finite entries (due to NaNs) uses nanmedian and marks no outliers
        with_nans = base.copy()
        with_nans[0, :3] = np.nan
        est_nan_row = kernel.estimate_background_spectrum(with_nans, cols, estimator="trimmed_3sigma")
        self.assertFalse(np.any(est_nan_row["outlier_mask"][0]))
        self.assertAlmostEqual(est_nan_row["background"][0], np.nanmedian(with_nans[0, cols]))

        # Infinities must be excluded before median/MAD/inlier/fallback computations
        inf_mat = np.array([
            [1.0, 1.0, 1.0, 1.0, 100.0, np.inf, np.inf, np.inf, np.inf, np.inf],
            [2.0, 2.0, 2.0, 2.0, -50.0, -np.inf, np.inf, np.nan, np.inf, -np.inf],
        ])
        inf_cols = np.arange(inf_mat.shape[1], dtype=int)
        est_inf_trim = kernel.estimate_background_spectrum(inf_mat, inf_cols, estimator="trimmed_3sigma")
        self.assertEqual(est_inf_trim["outlier_count"], 2)
        self.assertTrue(est_inf_trim["outlier_mask"][0, 4])
        self.assertTrue(est_inf_trim["outlier_mask"][1, 4])
        self.assertAlmostEqual(est_inf_trim["background"][0], 1.0, places=9)
        self.assertAlmostEqual(est_inf_trim["background"][1], 2.0, places=9)

        est_inf_med = kernel.estimate_background_spectrum(inf_mat, inf_cols, estimator="median")
        self.assertAlmostEqual(est_inf_med["background"][0], 1.0, places=9)
        self.assertAlmostEqual(est_inf_med["background"][1], 2.0, places=9)

        inf_small = np.array([[1.0, 2.0, np.inf, -np.inf]])
        est_inf_fb = kernel.estimate_background_spectrum(
            inf_small, np.arange(4, dtype=int), estimator="trimmed_3sigma"
        )
        self.assertTrue(est_inf_fb["fallback_to_median"])
        self.assertAlmostEqual(est_inf_fb["background"][0], 1.5, places=9)

    def test_first_n_mean_preview_matches_legacy_apply_bit_for_bit(self):
        rng = np.random.default_rng(20261126)
        n_wl, n_t = 120, 40
        wl = np.linspace(450.0, 750.0, n_wl)
        times = np.linspace(-5.0, 100.0, n_t)
        data = rng.normal(loc=1.3e-4, scale=4.7e-5, size=(n_wl, n_t))
        for n_first in (1, 3, 7, 15):
            preview = kernel.compute_background_preview(
                times, wl, data, mode="first_n", n_first=n_first, estimator="mean"
            )
            applied = kernel.background_subtract_matrix(data, n_first)
            self.assertTrue(np.array_equal(applied[:, :n_first], preview["residuals"]))
            self.assertTrue(np.array_equal(applied, data - preview["background"][:, None]))

    def test_compute_background_preview_and_cross_grid_robust_subtraction(self):
        wl = np.array([500.0, 550.0, 600.0])
        # Fine scan: 8 negative frames <= -0.5 ps, plus positive signal
        t_fine = np.array([-5.0, -4.0, -3.0, -2.0, -1.5, -1.0, -0.8, -0.5, 0.0, 0.5, 2.0])
        bg_true = np.array([0.01, 0.02, 0.03])[:, None]
        d_fine = bg_true + np.zeros((3, t_fine.size))
        d_fine[:, t_fine >= 0.0] += 0.5
        d_fine[1, 2] += 2.0  # single spike at t=-3.0 ps

        # Coarse scan: only 3 negative frames <= -0.5 ps
        t_coarse = np.array([-5.0, -2.0, -0.5, 0.2, 1.0, 5.0])
        d_coarse = bg_true + np.zeros((3, t_coarse.size))
        d_coarse[:, t_coarse >= 0.0] += 0.5

        preview = kernel.compute_background_preview(
            t_fine, wl, d_fine, mode="time_window", t_max=-0.5, estimator="trimmed_3sigma"
        )
        self.assertEqual(preview["n_frames"], 8)
        self.assertEqual(preview["t_span"], (-5.0, -0.5))
        self.assertEqual(preview["outlier_count"], 1)
        self.assertTrue(np.allclose(preview["background"], [0.01, 0.02, 0.03]))
        self.assertAlmostEqual(preview["residual_mean"], 2.0 / (3 * 8), places=9)

        # Robust subtraction matches preview background exactly
        sub_fine = kernel.background_subtract_robust(
            t_fine, d_fine, mode="time_window", t_max=-0.5, estimator="trimmed_3sigma"
        )
        self.assertTrue(np.allclose(sub_fine[:, preview["col_indices"]], preview["residuals"]))
        self.assertTrue(np.allclose(sub_fine[:, t_fine >= 0.0], 0.5))

        # Same time_window recipe applied to coarse scan only subtracts pre-zero frames
        sub_coarse = kernel.background_subtract_robust(
            t_coarse, d_coarse, mode="time_window", t_max=-0.5, estimator="median"
        )
        self.assertTrue(np.allclose(sub_coarse[:, t_coarse < 0.0], 0.0))
        self.assertTrue(np.allclose(sub_coarse[:, t_coarse >= 0.0], 0.5))


class BatchAndPipelineCompatibilityTests(unittest.TestCase):
    def test_step_summary_details_folding_and_batch_helpers(self):
        tw_step = {
            "id": "n1",
            "op": "background_subtract",
            "inputs": ["s1"],
            "params": {"mode": "time_window", "t_max": -0.5, "estimator": "median"},
        }
        tw_range_step = {
            "id": "n1",
            "op": "background_subtract",
            "inputs": ["s1"],
            "params": {
                "mode": "time_window",
                "t_min": -5.0,
                "t_max": -0.5,
                "estimator": "trimmed_3sigma",
            },
        }
        fn_med_step = {
            "id": "n1",
            "op": "background_subtract",
            "inputs": ["s1"],
            "params": {"mode": "first_n", "n_first": 15, "estimator": "median"},
        }
        fn_trim_step = {
            "id": "n1",
            "op": "background_subtract",
            "inputs": ["s1"],
            "params": {"mode": "first_n", "n_first": 15, "estimator": "trimmed_3sigma"},
        }

        self.assertEqual(kernel.pipeline_step_summary(tw_step), "bg: t ≤ -0.5 ps (median)")
        self.assertEqual(
            kernel.pipeline_step_summary(tw_range_step),
            "bg: -5 ≤ t ≤ -0.5 ps (3σ clipped)",
        )
        self.assertEqual(
            kernel.pipeline_step_summary(fn_med_step),
            "subtract median of first 15 spectra",
        )
        self.assertEqual(
            kernel.pipeline_step_summary(fn_trim_step),
            "subtract 3σ-clipped mean of first 15 spectra",
        )

        # ui_qt/pipeline.py step_details & folding
        details = ui_pipeline.step_details(tw_range_step)
        self.assertIn("Background mode: time_window", details)
        self.assertIn("Estimator: trimmed_3sigma", details)

        chirp_step = {"id": "n2", "op": "chirp_correct", "inputs": ["n1"], "params": {}}
        folded = ui_pipeline.folded_step_map([tw_step, chirp_step])
        self.assertEqual(folded, {"s1": "n2", "n1": "n2"})

        # batch.py helpers
        self.assertEqual(batch_core.recorded_background_mode([tw_step]), ("time_window", None))
        self.assertIsNone(batch_core.recorded_first_n([tw_step]))
        self.assertEqual(batch_core.recorded_background_mode([fn_med_step]), ("first_n", 15))
        self.assertEqual(batch_core.recorded_first_n([fn_med_step]), 15)

        rec_summary = batch_core.background_summary({"data": "a.csv", "bg_mode": "recorded"}, [tw_step])
        self.assertIn("bg: t ≤ -0.5 ps (median)", rec_summary)
        fn_summary = batch_core.background_summary({"data": "a.csv", "bg_mode": "recorded"}, [fn_med_step])
        self.assertIn("N=15", fn_summary)
        self.assertIn("median", fn_summary)

        # effective_steps preserves recorded params, and cleans stale keys when overriding
        preserved = batch_core.effective_steps([tw_range_step])
        self.assertEqual(preserved[0]["params"], tw_range_step["params"])

        over_first_n = batch_core.effective_steps([tw_range_step], first_n=5)
        self.assertEqual(over_first_n[0]["params"], {"mode": "first_n", "n_first": 5})

        over_file = batch_core.effective_steps([tw_range_step], bind_background=True)
        self.assertEqual(over_file[0]["params"], {"mode": "dataset"})
        self.assertEqual(over_file[0]["inputs"], ["s1", batch_core.BACKGROUND_NODE_ID])

    def test_batch_run_rows_with_time_window_across_different_grids(self):
        wl = np.array([500.0, 550.0, 600.0])
        bg = np.array([[0.01], [0.02], [0.03]])
        t1 = np.array([-5.0, -4.0, -3.0, -2.0, -1.0, -0.5, 1.0, 5.0])
        d1 = bg + np.where(t1 >= 0, 0.2, 0.0)[None, :]
        d1[1, 1] = 3.0  # spike in file 1

        t2 = np.array([-2.0, -0.5, 1.0, 5.0])
        d2 = bg + np.where(t2 >= 0, 0.4, 0.0)[None, :]

        pipeline = [{
            "id": "n1",
            "op": "background_subtract",
            "inputs": ["s1"],
            "params": {"mode": "time_window", "t_max": -0.5, "estimator": "median"},
        }]
        with tempfile.TemporaryDirectory() as tmp:
            p1 = os.path.join(tmp, "fine.csv")
            p2 = os.path.join(tmp, "coarse.csv")
            _write_csv(p1, t1, wl, d1)
            _write_csv(p2, t2, wl, d2)
            rows = [{"data": p1, "bg_mode": "recorded"}, {"data": p2, "bg_mode": "recorded"}]
            summary = batch_core.run_rows(rows, pipeline, write=False)
            self.assertEqual(summary["failed"], [])
            self.assertEqual(len(summary["datasets"]), 2)
            self.assertTrue(np.allclose(summary["datasets"][0].data[:, t1 >= 0], 0.2, atol=1e-6))
            self.assertTrue(np.allclose(summary["datasets"][1].data[:, t2 >= 0], 0.4, atol=1e-6))
            self.assertTrue(np.allclose(summary["datasets"][1].data[:, t2 < 0], 0.0, atol=1e-6))


class StringsParityTests(unittest.TestCase):
    def test_background_strings_en_zh_parity(self):
        self.assertEqual(set(STRINGS["EN"].keys()), set(STRINGS["ZH"].keys()))
        for key in (
            "bg_subtitle", "bg_mode_label", "bg_mode_time_window", "bg_mode_first_n",
            "bg_tmin_label", "bg_tmax_label", "bg_tmin_placeholder", "bg_count_label",
            "bg_estimator_label", "bg_est_mean", "bg_est_median", "bg_est_trimmed_3sigma",
            "bg_selected_legend", "bg_outlier_legend", "bg_curve_legend",
            "bg_residual_title", "bg_res_legend", "bg_err_need_tmax", "bg_err_bad_window",
            "bg_err_window_order", "bg_err_empty_window", "bg_status_summary",
            "bg_status_outliers", "bg_status_fallback",
            "bg_toast_first_n_est", "bg_toast_window_le", "bg_toast_window_range",
        ):
            self.assertTrue(ui_text("EN", key))
            self.assertTrue(ui_text("ZH", key))

    def test_background_dialog_ast_and_contracts(self):
        import ast
        from tests.test_app_decoupling import _undefined_module_globals

        bg_path = os.path.join(
            ROOT_DIR, "src", "ta_analyzer", "ui_qt", "dialogs", "background.py"
        )
        with open(bg_path, "r", encoding="utf-8") as handle:
            src = handle.read()
        tree = ast.parse(src, filename=bg_path)
        self.assertEqual(_undefined_module_globals(tree), [])
        for required_name in (
            "bg_mode_combo", "bg_tmin_edit", "bg_tmax_edit",
            "bg_count_edit", "bg_estimator_combo", "bg_preview",
            "ax_bg", "ax_res", "compute_background_preview",
        ):
            self.assertIn(required_name, src)


class _FakeApp:
    def __init__(self, dataset, lang="EN", unit_scale=1000.0):
        from ta_analyzer.ui_qt.state import RangeState, ViewState

        self.lang = lang
        self.theme_mode = "light"
        self.state = types.SimpleNamespace(
            data=types.SimpleNamespace(dataset=dataset, files=[dataset], wl_idx=0, t_idx=0),
            view=ViewState(unit_scale=unit_scale, cmap_name="RdBu_r"),
            ranges=RangeState(vmin=-1.0, vmax=1.0),
        )
        self.data = self.state.data
        self.view = self.state.view
        self.ranges = self.state.ranges
        self.applied_results = []
        self.recorded_ops = []
        self.toasts = []

    def _apply_op_result(self, result):
        ds = core_data.Dataset.derived(
            result["times"], result["wavelengths"], result["data"],
            result["name"], op=result["op"],
        )
        self.applied_results.append(result)
        return ds

    def _record_op(self, op, inputs, params, dataset):
        self.recorded_ops.append((op, inputs, dict(params), dataset))

    def show_toast(self, message):
        self.toasts.append(str(message))


@unittest.skipUnless(_QT_AVAILABLE, _QT_SKIP_REASON)
class BackgroundDialogQtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["test"])

    def _make_dataset(self, times, data, wl=None):
        wl = np.array([500.0, 550.0, 600.0]) if wl is None else wl
        return core_data.Dataset.derived(times, wl, data, "sample.csv")

    def test_defaults_dual_subplots_unit_scaling_and_apply_parity(self):
        from ta_analyzer.ui_qt.dialogs.background import BackgroundDialog

        src = core_data.Dataset(SYNTHETIC_CSV)
        app = _FakeApp(src, lang="EN", unit_scale=1000.0)
        dlg = BackgroundDialog(None, app)
        try:
            self.assertIsNotNone(dlg.findChild(QtWidgets.QLineEdit, "bg_count_edit"))
            self.assertIsNotNone(dlg.findChild(QtWidgets.QWidget, "bg_preview"))
            self.assertIsNotNone(dlg.findChild(QtWidgets.QComboBox, "bg_mode_combo"))
            self.assertIsNotNone(dlg.findChild(QtWidgets.QLineEdit, "bg_tmin_edit"))
            self.assertIsNotNone(dlg.findChild(QtWidgets.QLineEdit, "bg_tmax_edit"))
            self.assertIsNotNone(dlg.findChild(QtWidgets.QComboBox, "bg_estimator_combo"))

            self.assertIs(dlg.ax, dlg.ax_bg)
            self.assertEqual(len(dlg.preview_widget.figure.axes), 2)
            self.assertEqual(dlg.mode(), "time_window")
            self.assertEqual(dlg.t_min_edit.text(), "")
            self.assertEqual(dlg.t_max_edit.text(), "-0.5")
            self.assertFalse(dlg._time_window_widget.isHidden())
            self.assertTrue(dlg._first_n_widget.isHidden())

            # Status displays K=4, time interval, mean transition, and RMS in mOD
            status = dlg.footer_status.text()
            self.assertIn("4 frame(s)", status)
            self.assertIn("[-5, -0.5] ps", status)
            self.assertIn("mOD", status)
            self.assertIn("RMS:", status)

            # Check plotted Y values match unit_scale=1000 (mOD)
            bg_line = dlg.ax_bg.lines[-1]
            self.assertTrue(np.allclose(
                bg_line.get_ydata(),
                dlg._fit_state["bg"] * 1000.0,
            ))

            # Switch to first_n + mean -> legacy exact {"n_first": 3} and toast_bg
            dlg.set_mode("first_n")
            self.assertTrue(dlg._time_window_widget.isHidden())
            self.assertFalse(dlg._first_n_widget.isHidden())
            dlg.n_edit.setText("3")
            dlg.set_estimator("mean")
            dlg.refresh_preview()
            out_ds = dlg.apply()
            self.assertIsNotNone(out_ds)
            self.assertEqual(app.recorded_ops[-1][2], {"n_first": 3})
            self.assertIn("first 3 spectra", app.toasts[-1])
            self.assertTrue(
                np.array_equal(out_ds.data, kernel.background_subtract_matrix(src.data, 3))
            )
        finally:
            dlg.close()

    def test_defaults_without_le_minus_half_and_without_negative_times(self):
        from ta_analyzer.ui_qt.dialogs.background import BackgroundDialog

        # Negative times exist, none <= -0.5 -> default time_window with t_max = max(t<0) = -0.1
        t_near = np.array([-0.3, -0.1, 0.0, 0.5, 1.0])
        ds_near = self._make_dataset(t_near, np.ones((3, t_near.size)) * 0.01)
        dlg_near = BackgroundDialog(None, _FakeApp(ds_near))
        try:
            self.assertEqual(dlg_near.mode(), "time_window")
            self.assertEqual(dlg_near.t_max_edit.text(), "-0.1")
        finally:
            dlg_near.close()

        # High-precision single negative delay must NOT be rounded out of default window
        t_precise = np.array([-0.12345674, 0.0, 0.5, 1.0])
        ds_precise = self._make_dataset(t_precise, np.ones((3, t_precise.size)) * 0.01)
        dlg_precise = BackgroundDialog(None, _FakeApp(ds_precise))
        try:
            self.assertEqual(dlg_precise.mode(), "time_window")
            self.assertEqual(float(dlg_precise.t_max_edit.text()), -0.12345674)
            self.assertEqual(dlg_precise._fit_state["preview"]["n_frames"], 1)
        finally:
            dlg_precise.close()

        # No negative times -> default first_n with min(15, t.size)
        t_pos = np.array([0.0, 0.5, 1.0, 2.0])
        ds_pos = self._make_dataset(t_pos, np.ones((3, t_pos.size)) * 0.01)
        dlg_pos = BackgroundDialog(None, _FakeApp(ds_pos))
        try:
            self.assertEqual(dlg_pos.mode(), "first_n")
            self.assertEqual(dlg_pos.n_edit.text(), "4")
        finally:
            dlg_pos.close()

    def test_outlier_highlight_fallback_note_empty_window_and_zh(self):
        from ta_analyzer.ui_qt.dialogs.background import BackgroundDialog

        times = np.array([-5.0, -4.0, -3.0, -2.0, -1.0, -0.5, 1.0, 5.0])
        data = np.full((3, times.size), 0.01)
        data[1, 2] = 0.50  # spike
        ds = self._make_dataset(times, data)

        app = _FakeApp(ds, lang="ZH", unit_scale=1.0)
        dlg = BackgroundDialog(None, app)
        try:
            dlg.set_estimator("trimmed_3sigma")
            dlg.refresh_preview()
            status = dlg.footer_status.text()
            self.assertIn("ΔA", status)
            self.assertIn("剔除 1 个离群点", status)
            # Outlier scatter points rendered on ax_bg
            self.assertEqual(len(dlg.ax_bg.collections), 1)

            # Restrict window to < 5 frames -> K < 5 fallback note
            dlg.t_min_edit.setText("-2.0")
            dlg.refresh_preview()
            self.assertIn("K < 5", dlg.footer_status.text())

            # Empty window -> editing t_max and IMMEDIATELY clicking Apply before debounce aborts
            dlg.t_min_edit.setText("")
            dlg.t_max_edit.setText("-100")
            self.assertTrue(dlg._auto_timer.isActive())
            with mock.patch("ta_analyzer.ui_qt.dialogs.background.show_error") as m_err:
                self.assertIsNone(dlg.apply())
                m_err.assert_called_once()
            self.assertEqual(app.recorded_ops, [])

            # Silent auto-preview also sets status and refuses apply
            dlg._auto_preview()
            self.assertEqual(dlg._fit_state, {})
            self.assertIn("拒绝回退", dlg.footer_status.text())
            with mock.patch("ta_analyzer.ui_qt.dialogs.background.show_error") as m_err:
                self.assertIsNone(dlg.apply())
                m_err.assert_called_once()
            self.assertEqual(app.recorded_ops, [])

            # Valid window apply -> exact params & preview match
            dlg.t_max_edit.setText("-0.5")
            dlg.set_estimator("median")
            dlg.refresh_preview()
            expected_bg = dlg._fit_state["bg"].copy()
            out_ds = dlg.apply()
            self.assertEqual(
                app.recorded_ops[-1][2],
                {"mode": "time_window", "t_max": -0.5, "estimator": "median"},
            )
            self.assertTrue(np.allclose(out_ds.data, ds.data - expected_bg[:, None]))
        finally:
            dlg.close()

    def test_chirp_closed_before_background_apply_does_not_raise(self):
        from ta_analyzer.ui_qt.dialogs.chirp import open_chirp

        src = core_data.Dataset(SYNTHETIC_CSV)
        app = _FakeApp(src, lang="EN", unit_scale=1000.0)
        chirp_dlg = open_chirp(app)
        self.assertIsNotNone(chirp_dlg)
        bg_dlg = chirp_dlg.open_background()
        self.assertIsNotNone(bg_dlg)
        try:
            chirp_dlg.close()
            QtWidgets.QApplication.processEvents()
            out_ds = bg_dlg.apply()
            self.assertIsNotNone(out_ds)
            self.assertEqual(len(app.recorded_ops), 1)
        finally:
            bg_dlg.close()


if __name__ == "__main__":
    unittest.main()
