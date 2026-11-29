# -*- coding: utf-8 -*-
"""Unit and offscreen Qt regression tests for ScaledDifferenceDialog."""
import ast
import os
import tempfile
import unittest
from unittest import mock

import numpy as np

from ta_analyzer.core.data import Dataset
from ta_analyzer.core.ops.difference import prepare_pair, result_from_pair
from ta_analyzer.io import prefs as prefs_mod

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SYNTHETIC_CSV = os.path.join(ROOT_DIR, "examples", "synthetic-ta.csv")
DIFFERENCE_PATH = os.path.join(
    ROOT_DIR, "src", "ta_analyzer", "ui_qt", "dialogs", "difference.py"
)
APP_PATH = os.path.join(ROOT_DIR, "src", "ta_analyzer", "ui_qt", "app.py")

_QT_AVAILABLE = False
_QT_SKIP_REASON = "PySide6.QtWidgets is unavailable"
try:
    from PySide6 import QtCore, QtGui, QtWidgets

    _QT_AVAILABLE = True
except Exception as _exc:  # pragma: no cover - depends on host Qt DLLs
    _QT_SKIP_REASON = f"PySide6 unavailable in this environment: {_exc}"


class _OffscreenAppMixin:
    """Shared setup/teardown helpers for real offscreen QtApp regression tests."""

    def _boot_app(self, load_example=True, lang="EN"):
        from ta_analyzer.ui_qt.app import create_app

        self._tmp_dir = tempfile.TemporaryDirectory()
        self._prefs_file = os.path.join(self._tmp_dir.name, "prefs.json")
        self._env_patch = mock.patch.dict(
            os.environ,
            {"QT_QPA_PLATFORM": "offscreen", prefs_mod.PREFS_ENV_VAR: self._prefs_file},
            clear=False,
        )
        self._env_patch.start()
        self.qapp, self.win = create_app(
            argv=["ta-data-viewer"],
            lang=lang,
            load_paths=[SYNTHETIC_CSV] if load_example else None,
        )
        self.win.resize(1280, 820)
        self.win.show()
        self._pump()
        if load_example:
            self.win._mark_workspace_clean()
        return self.win

    def _pump(self):
        QtWidgets.QApplication.processEvents()

    def tearDown(self):
        if hasattr(self, "dialog") and self.dialog is not None:
            try:
                self.dialog.close()
                self._pump()
            except Exception:
                pass
        if hasattr(self, "win") and self.win is not None:
            try:
                self.win.new_project(confirm=False)
                self.win.close()
                self._pump()
            except Exception:
                pass
        if hasattr(self, "_env_patch") and self._env_patch is not None:
            self._env_patch.stop()
        if hasattr(self, "_tmp_dir") and self._tmp_dir is not None:
            import gc
            import time

            gc.collect()
            for attempt in range(5):
                try:
                    self._tmp_dir.cleanup()
                    break
                except PermissionError:
                    if attempt == 4:
                        try:
                            import shutil
                            shutil.rmtree(self._tmp_dir.name, ignore_errors=True)
                        except OSError:
                            pass
                    else:
                        time.sleep(0.1 * (attempt + 1))


def _make_pair_datasets(with_neg_outlier=False):
    times = np.array([-2.0, 0.0, 0.5, 2.0, 10.0, 100.0], dtype=float)
    wavelengths = np.array([450.0, 500.0, 550.0, 600.0], dtype=float)
    data_a = np.array([
        [0.001, 0.002, 0.010, 0.020, 0.015, 0.005],
        [0.002, 0.004, 0.020, 0.040, 0.030, 0.010],
        [-0.001, 0.001, 0.012, 0.025, 0.018, 0.006],
        [0.000, 0.003, 0.008, 0.016, 0.011, 0.004],
    ], dtype=float)
    data_b = np.array([
        [0.0005, 0.001, 0.004, 0.008, 0.006, 0.002],
        [0.0010, 0.002, 0.006, 0.012, 0.009, 0.003],
        [0.0005, 0.001, 0.005, 0.010, 0.007, 0.002],
        [0.0002, 0.001, 0.003, 0.006, 0.004, 0.001],
    ], dtype=float)
    if with_neg_outlier:
        data_a[1, 0] = 5.0
    ds_a = Dataset.derived(times, wavelengths, data_a, "sample_A.csv")
    ds_b = Dataset.derived(times, wavelengths, data_b, "sample_B.csv")
    return ds_a, ds_b


class ScaledDifferenceContractAndMathTests(unittest.TestCase):
    """Non-Qt contract, AST boundary, and scaled difference math tests."""

    def test_difference_module_contracts_and_no_top_level_matplotlib(self):
        with open(DIFFERENCE_PATH, "r", encoding="utf-8") as handle:
            diff_src = handle.read()
        diff_tree = ast.parse(diff_src, filename=DIFFERENCE_PATH)
        for node in diff_tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                self.assertNotIn("matplotlib", ast.unparse(node))

        classes = {
            node.name: node
            for node in diff_tree.body
            if isinstance(node, ast.ClassDef)
        }
        self.assertIn("ScaledDifferenceDialog", classes)
        methods = {
            item.name
            for item in classes["ScaledDifferenceDialog"].body
            if isinstance(item, ast.FunctionDef)
        }
        for required in (
            "set_scales",
            "update_difference",
            "difference",
            "resampled_data_b",
            "add_to_project",
            "set_kinetics_scale",
            "reset_kinetics_zoom",
            "set_kinetics_box_zoom",
            "is_kinetics_box_zoom",
            "keyPressEvent",
        ):
            self.assertIn(required, methods)

        with open(APP_PATH, "r", encoding="utf-8") as handle:
            app_tree = ast.parse(handle.read(), filename=APP_PATH)
        qt_app = next(
            node for node in app_tree.body
            if isinstance(node, ast.ClassDef) and node.name == "QtApp"
        )
        ask_range_fn = next(
            item for item in qt_app.body
            if isinstance(item, ast.FunctionDef) and item.name == "_ask_range"
        )
        self.assertEqual(
            [a.arg for a in ask_range_fn.args.args],
            ["self", "title", "lo", "hi", "parent"],
        )

    def test_scaled_pair_math_with_negative_and_zero_scales(self):
        ds_a, ds_b = _make_pair_datasets()
        pair = prepare_pair(ds_a, ds_b)
        res = result_from_pair(pair, (ds_a, ds_b), {"scale_a": -1.5, "scale_b": 0.0})
        self.assertTrue(np.allclose(res["data"], -1.5 * ds_a.data))
        self.assertTrue(np.allclose(pair["data_b"], ds_b.data))


@unittest.skipUnless(_QT_AVAILABLE, _QT_SKIP_REASON)
class ScaledDifferenceDialogTests(_OffscreenAppMixin, unittest.TestCase):
    """Offscreen Qt regression suite for scaled curves and kinetics interactions."""

    def setUp(self):
        self.dialog = None
        self._boot_app(load_example=True)
        self.ds_a, self.ds_b = _make_pair_datasets()
        self.dialog = self.win.open_scaled_difference(datasets=[self.ds_a, self.ds_b])
        self.assertIsNotNone(self.dialog)
        self._pump()

    @staticmethod
    def _legend_texts(plot_widget):
        legend = plot_widget.getPlotItem().legend
        return [label.text for _sample, label in legend.items]

    @staticmethod
    def _axis_band_point(plot_item, axis_name):
        vb_rect = plot_item.getViewBox().sceneBoundingRect()
        if axis_name == "x":
            geom = plot_item.getAxis("bottom").geometry()
            offset = max(4.0, float(geom.height()) * 0.5)
            return QtCore.QPointF(vb_rect.center().x(), vb_rect.bottom() + offset)
        geom = plot_item.getAxis("left").geometry()
        offset = max(4.0, float(geom.width()) * 0.5)
        return QtCore.QPointF(vb_rect.left() - offset, vb_rect.center().y())

    def test_scaled_curves_legends_spectrum_autorange_and_reference_heatmaps(self):
        dlg = self.dialog
        unit = dlg._state.view.unit_scale
        wl_idx = dlg._state.data.wl_idx
        t_idx = dlg._state.data.t_idx

        self.assertEqual(self._legend_texts(dlg.spectrum_plot), ["A", "B", "Difference"])
        self.assertEqual(self._legend_texts(dlg.kinetics_plot), ["A", "B", "Difference"])

        # Set scale_a=2.0, scale_b=0.5 (without calling update_difference first).
        dlg.set_scales(2.0, 0.5)
        self.assertTrue(np.allclose(dlg.difference(), self.ds_a.data - self.ds_b.data))
        dlg.update_difference()
        self._pump()

        self.assertEqual(
            self._legend_texts(dlg.spectrum_plot), ["A × 2", "B × 0.5", "Difference"]
        )
        self.assertEqual(
            self._legend_texts(dlg.kinetics_plot), ["A × 2", "B × 0.5", "Difference"]
        )

        expected_spec = (
            2.0 * self.ds_a.data[:, t_idx] * unit,
            0.5 * self.ds_b.data[:, t_idx] * unit,
            (2.0 * self.ds_a.data[:, t_idx] - 0.5 * self.ds_b.data[:, t_idx]) * unit,
        )
        for curve, exp in zip(dlg.spectrum_curves, expected_spec):
            _x, y = curve.getData()
            self.assertTrue(np.allclose(y, exp, rtol=1e-12, atol=1e-12))

        expected_kin = (
            2.0 * self.ds_a.data[wl_idx, :] * unit,
            0.5 * self.ds_b.data[wl_idx, :] * unit,
            (2.0 * self.ds_a.data[wl_idx, :] - 0.5 * self.ds_b.data[wl_idx, :]) * unit,
        )
        for curve, exp in zip(dlg.kinetics_curves, expected_kin):
            _x, y = curve.getData()
            self.assertTrue(np.allclose(y, exp, rtol=1e-12, atol=1e-12))

        # Spectrum Y range must cover all three scaled curves.
        all_spec_y = np.concatenate(expected_spec)
        spec_yr = dlg.spectrum_plot.getPlotItem().getViewBox().viewRange()[1]
        self.assertLessEqual(spec_yr[0], float(np.min(all_spec_y)))
        self.assertGreaterEqual(spec_yr[1], float(np.max(all_spec_y)))

        # Negative and zero scales: B curve goes to 0, reference heatmap B stays intact.
        dlg.set_scales(-1.5, 0.0)
        dlg.update_difference()
        self._pump()

        self.assertEqual(
            self._legend_texts(dlg.spectrum_plot), ["A × -1.5", "B × 0", "Difference"]
        )
        self.assertEqual(
            self._legend_texts(dlg.kinetics_plot), ["A × -1.5", "B × 0", "Difference"]
        )
        _x, spec_b_y = dlg.spectrum_curves[1].getData()
        _x, kin_b_y = dlg.kinetics_curves[1].getData()
        self.assertTrue(np.allclose(spec_b_y, np.zeros_like(spec_b_y)))
        self.assertTrue(np.allclose(kin_b_y, np.zeros_like(kin_b_y)))
        self.assertTrue(np.allclose(dlg.preview_a._dataset.data, self.ds_a.data))
        self.assertTrue(np.allclose(dlg.preview_b._dataset.data, self.ds_b.data))

        # Move crosshair and ensure spectrum Y auto-ranges to the new slice.
        new_t_idx = 3
        dlg._select_sample(0, new_t_idx)
        self._pump()
        slice_a = -1.5 * self.ds_a.data[:, new_t_idx] * unit
        spec_yr2 = dlg.spectrum_plot.getPlotItem().getViewBox().viewRange()[1]
        self.assertLessEqual(spec_yr2[0], float(np.min(slice_a)))
        self.assertGreaterEqual(spec_yr2[1], float(np.max(slice_a)))

        # Invalid scale input triggers error dialog without crashing.
        dlg.scale_a_edit.setText("not_a_number")
        with mock.patch("ta_analyzer.ui_qt.dialogs.difference.show_error") as err_mock:
            res = dlg.update_difference()
        self.assertIsNone(res)
        err_mock.assert_called_once()

    def test_kinetics_linear_log_switching_ticks_marker_picking_and_nonpositive_edge(self):
        ds_a, ds_b = _make_pair_datasets(with_neg_outlier=True)
        self.dialog.close()
        self.dialog = self.win.open_scaled_difference(datasets=[ds_a, ds_b])
        self._pump()
        dlg = self.dialog

        # Select wavelength 1 (contains huge outlier at t <= 0) and t_idx=0 (t=-2.0).
        dlg._select_sample(1, 0)
        self._pump()

        x0, _y0 = dlg.kinetics_curves[0].getData()
        self.assertEqual(len(x0), 6)
        self.assertTrue(dlg._kinetics_marker.isVisible())
        self.assertAlmostEqual(float(dlg._kinetics_marker.value()), -2.0, places=6)
        self.assertIsNone(dlg.kinetics_plot.getPlotItem().getAxis("bottom")._tickLevels)

        lin_yr = dlg.kinetics_plot.getPlotItem().getViewBox().viewRange()[1]
        self.assertGreater(lin_yr[1], 4000.0)  # 5.0 * 1000 mOD

        # Switch to Log mode via combo box.
        dlg.kinetics_scale_combo.setCurrentIndex(1)
        self._pump()
        self.assertEqual(dlg._kinetics_scale, "log")

        x_log, _y_log = dlg.kinetics_curves[0].getData()
        self.assertEqual(len(x_log), 4)
        self.assertTrue(np.allclose(x_log, np.log10([0.5, 2.0, 10.0, 100.0])))
        # Marker at t <= 0 must be hidden in Log mode.
        self.assertFalse(dlg._kinetics_marker.isVisible())
        # Log ticks (10^k) applied on bottom axis.
        ticks = dlg.kinetics_plot.getPlotItem().getAxis("bottom")._tickLevels
        self.assertIsNotNone(ticks)
        # Auto-Y refit excludes the t <= 0 outlier!
        log_yr = dlg.kinetics_plot.getPlotItem().getViewBox().viewRange()[1]
        self.assertLess(log_yr[1], 100.0)

        # Select a positive time -> marker becomes visible at log10(t).
        dlg._select_sample(1, 3)  # t = 2.0
        self._pump()
        self.assertTrue(dlg._kinetics_marker.isVisible())
        self.assertAlmostEqual(float(dlg._kinetics_marker.value()), np.log10(2.0), places=6)

        # Sample picking in Log mode maps 10**x back to nearest time index (t=10.0 -> idx=4).
        vb = dlg.kinetics_plot.getPlotItem().getViewBox()
        pick_scene = vb.mapViewToScene(QtCore.QPointF(np.log10(10.0), 0.0))
        dlg._on_kinetics_pressed(pick_scene)
        self._pump()
        self.assertEqual(dlg._state.data.t_idx, 4)

        # Log-mode click near 0.01 ps (within visible X range) must pick nearest
        # positive time (0.5 ps, idx=2), NOT invisible 0.0 ps (idx=1).
        dlg._kinetics_xlim = (0.005, 100.0)
        dlg._update_kinetics_profile()
        self._pump()
        y_mid = 0.5 * sum(vb.viewRange()[1])
        pick_near_zero = vb.mapViewToScene(QtCore.QPointF(np.log10(0.01), y_mid))
        self.assertTrue(vb.sceneBoundingRect().contains(pick_near_zero))
        vp_pos = QtCore.QPointF(dlg.kinetics_plot.mapFromScene(pick_near_zero))
        global_pos = QtCore.QPointF(
            dlg.kinetics_plot.viewport().mapToGlobal(vp_pos.toPoint())
        )
        for etype, btn, btns in (
            (QtCore.QEvent.MouseButtonPress, QtCore.Qt.LeftButton, QtCore.Qt.LeftButton),
            (QtCore.QEvent.MouseButtonRelease, QtCore.Qt.LeftButton, QtCore.Qt.NoButton),
        ):
            ev = QtGui.QMouseEvent(
                etype, vp_pos, global_pos, btn, btns, QtCore.Qt.NoModifier
            )
            QtCore.QCoreApplication.sendEvent(dlg.kinetics_plot.viewport(), ev)
        self._pump()
        self.assertEqual(dlg._state.data.t_idx, 2)
        self.assertTrue(dlg._kinetics_marker.isVisible())
        dlg.reset_kinetics_zoom()
        self._pump()

        # Switch back to Linear -> all 6 points restored and ticks cleared.
        dlg.kinetics_scale_combo.setCurrentIndex(0)
        self._pump()
        self.assertEqual(dlg._kinetics_scale, "linear")
        x_back, _ = dlg.kinetics_curves[0].getData()
        self.assertEqual(len(x_back), 6)
        self.assertIsNone(dlg.kinetics_plot.getPlotItem().getAxis("bottom")._tickLevels)

        # Edge case: dataset with all non-positive times in Log mode does not crash,
        # preserves current selection on click, and respects valid positive manual X range.
        neg_times = np.array([-5.0, -2.0, 0.0], dtype=float)
        wls = np.array([450.0, 500.0], dtype=float)
        mat = np.ones((2, 3), dtype=float)
        neg_a = Dataset.derived(neg_times, wls, mat, "neg_A.csv")
        neg_b = Dataset.derived(neg_times, wls, mat * 0.5, "neg_B.csv")
        dlg.close()
        self.dialog = self.win.open_scaled_difference(datasets=[neg_a, neg_b])
        self._pump()
        self.dialog.set_kinetics_scale("log")
        self._pump()
        for c in self.dialog.kinetics_curves:
            cx, cy = c.getData()
            self.assertEqual(0 if cx is None else len(cx), 0)
            self.assertEqual(0 if cy is None else len(cy), 0)
        self.assertFalse(self.dialog._kinetics_marker.isVisible())
        xr_neg = self.dialog.kinetics_plot.getPlotItem().getViewBox().viewRange()[0]
        self.assertAlmostEqual(xr_neg[0], -1.0, places=6)
        self.assertAlmostEqual(xr_neg[1], 1.0, places=6)

        orig_neg_t = self.dialog._state.data.t_idx
        neg_center = self.dialog.kinetics_plot.getPlotItem().getViewBox().sceneBoundingRect().center()
        self.dialog._on_kinetics_pressed(neg_center)
        self.dialog._on_kinetics_released(neg_center)
        self.assertEqual(self.dialog._state.data.t_idx, orig_neg_t)

        # Manual positive X range on all-non-positive data takes precedence over fallback.
        neg_x_pt = self._axis_band_point(self.dialog.kinetics_plot.getPlotItem(), "x")
        with mock.patch.object(self.win, "_ask_range", return_value=(2.0, 3.0)):
            self.dialog._on_kinetics_double_click(neg_x_pt)
        self._pump()
        self.assertEqual(self.dialog._kinetics_xlim, (2.0, 3.0))
        self.assertFalse(self.dialog.kinetics_auto_x_btn.isChecked())
        xr_neg_man = self.dialog.kinetics_plot.getPlotItem().getViewBox().viewRange()[0]
        self.assertAlmostEqual(xr_neg_man[0], np.log10(2.0), places=6)
        self.assertAlmostEqual(xr_neg_man[1], np.log10(3.0), places=6)

        # Edge case: single positive time sample in Log mode shows point symbol,
        # and switching back to Linear restores line-only style.
        one_pos_times = np.array([-5.0, -2.0, 1.0], dtype=float)
        one_a = Dataset.derived(one_pos_times, wls, mat, "one_A.csv")
        one_b = Dataset.derived(one_pos_times, wls, mat * 0.5, "one_B.csv")
        self.dialog.close()
        self.dialog = self.win.open_scaled_difference(datasets=[one_a, one_b])
        self._pump()
        self.dialog.set_kinetics_scale("log")
        self._pump()
        for c in self.dialog.kinetics_curves:
            cx, _cy = c.getData()
            self.assertEqual(len(cx), 1)
            self.assertEqual(c.opts.get("symbol"), "o")
        self.dialog.set_kinetics_scale("linear")
        self._pump()
        for c in self.dialog.kinetics_curves:
            self.assertIsNone(c.opts.get("symbol"))

    def test_kinetics_internal_nan_preserved_and_log_xlim_sync(self):
        # Internal NaN must stay in plotted Y data so connect="finite" breaks the line.
        ds_a, ds_b = _make_pair_datasets()
        data_with_nan = ds_a.data.copy()
        data_with_nan[0, 3] = np.nan  # t = 2.0 ps
        ds_a_nan = Dataset.derived(ds_a.times, ds_a.wavelengths, data_with_nan, "nan_A.csv")
        self.dialog.close()
        self.dialog = self.win.open_scaled_difference(datasets=[ds_a_nan, ds_b])
        self._pump()
        dlg = self.dialog
        dlg._select_sample(0, 2)
        self._pump()
        cx, cy = dlg.kinetics_curves[0].getData()
        self.assertEqual(len(cx), 6)
        self.assertTrue(np.isnan(cy[3]))
        self.assertTrue(np.isfinite(cy[2]) and np.isfinite(cy[4]))

        # Linear negative manual X range [-2, -1] cleared when switching to Log,
        # syncing Auto X button and edit dialog prefill to actual positive range.
        item = dlg.kinetics_plot.getPlotItem()
        x_axis_pt = self._axis_band_point(item, "x")
        with mock.patch.object(self.win, "_ask_range", return_value=(-2.0, -1.0)):
            dlg._on_kinetics_double_click(x_axis_pt)
        self._pump()
        self.assertEqual(dlg._kinetics_xlim, (-2.0, -1.0))
        self.assertFalse(dlg.kinetics_auto_x_btn.isChecked())

        dlg.set_kinetics_scale("log")
        self._pump()
        self.assertIsNone(dlg._kinetics_xlim)
        self.assertTrue(dlg.kinetics_auto_x_btn.isChecked())
        with mock.patch.object(self.win, "_ask_range", return_value=None) as ask_prefill:
            dlg._on_kinetics_double_click(x_axis_pt)
        ask_prefill.assert_called_once()
        prefill_lo, prefill_hi = ask_prefill.call_args[0][1], ask_prefill.call_args[0][2]
        self.assertGreater(prefill_lo, 0.0)
        self.assertGreater(prefill_hi, prefill_lo)

        # Partially negative range [-2, 10] normalized to [floor=0.5, 10] on Log switch.
        dlg.set_kinetics_scale("linear")
        self._pump()
        with mock.patch.object(self.win, "_ask_range", return_value=(-2.0, 10.0)):
            dlg._on_kinetics_double_click(x_axis_pt)
        self._pump()
        dlg.set_kinetics_scale("log")
        self._pump()
        self.assertEqual(dlg._kinetics_xlim, (0.5, 10.0))
        self.assertFalse(dlg.kinetics_auto_x_btn.isChecked())

    def test_kinetics_axis_range_editing_buttons_wheel_zoom_and_double_click_reset(self):
        dlg = self.dialog
        item = dlg.kinetics_plot.getPlotItem()
        vb = item.getViewBox()

        self.assertTrue(dlg.kinetics_auto_y_btn.isChecked())
        self.assertTrue(dlg.kinetics_auto_x_btn.isChecked())

        # Double-click X axis band -> edit time range in real ps.
        x_axis_pt = self._axis_band_point(item, "x")
        with mock.patch.object(self.win, "_ask_range", return_value=(0.5, 25.0)) as ask_mock:
            dlg._on_kinetics_double_click(x_axis_pt)
        self._pump()
        ask_mock.assert_called_once()
        self.assertEqual(ask_mock.call_args[0][0], "Kinetics Time Range (ps)")
        self.assertEqual(ask_mock.call_args[1].get("parent"), dlg)
        self.assertEqual(dlg._kinetics_xlim, (0.5, 25.0))
        self.assertFalse(dlg.kinetics_auto_x_btn.isChecked())
        xr = vb.viewRange()[0]
        self.assertAlmostEqual(xr[0], 0.5, places=6)
        self.assertAlmostEqual(xr[1], 25.0, places=6)

        # Double-click Y axis band -> edit signal range.
        y_axis_pt = self._axis_band_point(item, "y")
        with mock.patch.object(self.win, "_ask_range", return_value=(-3.0, 5.0)) as ask_y:
            dlg._on_kinetics_double_click(y_axis_pt)
        self._pump()
        ask_y.assert_called_once()
        self.assertEqual(ask_y.call_args[0][0], "Kinetics Signal Range")
        self.assertEqual(dlg._kinetics_ylim, (-3.0, 5.0))
        self.assertFalse(dlg.kinetics_auto_y_btn.isChecked())

        # Manual Y range must be preserved across scale updates & crosshair moves.
        dlg.set_scales(5.0, 1.0)
        dlg.update_difference()
        dlg._select_sample(1, 2)
        self._pump()
        yr_manual = vb.viewRange()[1]
        self.assertAlmostEqual(yr_manual[0], -3.0, places=6)
        self.assertAlmostEqual(yr_manual[1], 5.0, places=6)

        # Clicking Auto Y resets manual Y and refits; subsequent scale changes refit Y.
        dlg.kinetics_auto_y_btn.click()
        self._pump()
        self.assertIsNone(dlg._kinetics_ylim)
        self.assertTrue(dlg.kinetics_auto_y_btn.isChecked())
        yr_auto1 = vb.viewRange()[1]
        self.assertGreater(yr_auto1[1], 5.0)

        dlg.set_scales(10.0, 1.0)
        dlg.update_difference()
        self._pump()
        yr_auto2 = vb.viewRange()[1]
        self.assertGreater(yr_auto2[1], yr_auto1[1])

        # Clicking Auto X resets manual X.
        dlg.kinetics_auto_x_btn.click()
        self._pump()
        self.assertIsNone(dlg._kinetics_xlim)
        self.assertTrue(dlg.kinetics_auto_x_btn.isChecked())

        # Log mode X axis editing & hi <= 0 rejection.
        dlg.set_kinetics_scale("log")
        self._pump()
        with mock.patch.object(self.win, "_ask_range", return_value=(-5.0, 0.0)), \
                mock.patch("ta_analyzer.ui_qt.dialogs.difference.show_error") as err_log:
            dlg._on_kinetics_double_click(x_axis_pt)
        err_log.assert_called_once()
        self.assertIsNone(dlg._kinetics_xlim)

        with mock.patch.object(self.win, "_ask_range", return_value=(1.0, 50.0)) as ask_log:
            dlg._on_kinetics_double_click(x_axis_pt)
        self._pump()
        self.assertEqual(ask_log.call_args[0][0], "Kinetics Time Range (ps)")
        self.assertEqual(dlg._kinetics_xlim, (1.0, 50.0))
        xr_log = vb.viewRange()[0]
        self.assertAlmostEqual(xr_log[0], np.log10(1.0), places=6)
        self.assertAlmostEqual(xr_log[1], np.log10(50.0), places=6)

        # Wheel zoom in both Log and Linear modes.
        dlg.reset_kinetics_zoom()
        self._pump()
        for scale_mode in ("log", "linear"):
            dlg.set_kinetics_scale(scale_mode)
            dlg.reset_kinetics_zoom()
            self._pump()
            center = vb.sceneBoundingRect().center()
            xr0, yr0 = vb.viewRange()
            # Plain wheel inside plot zooms both X and Y.
            dlg._on_kinetics_wheel_zoom(center, 2.0, QtCore.Qt.NoModifier)
            self._pump()
            xr1, yr1 = vb.viewRange()
            self.assertLess(xr1[1] - xr1[0], xr0[1] - xr0[0])
            self.assertLess(yr1[1] - yr1[0], yr0[1] - yr0[0])
            # Shift+Wheel zooms X only.
            dlg._on_kinetics_wheel_zoom(center, 1.0, QtCore.Qt.ShiftModifier)
            self._pump()
            xr2, yr2 = vb.viewRange()
            self.assertLess(xr2[1] - xr2[0], xr1[1] - xr1[0])
            self.assertAlmostEqual(yr2[0], yr1[0], places=6)
            self.assertAlmostEqual(yr2[1], yr1[1], places=6)
            # Ctrl+Wheel zooms Y only.
            dlg._on_kinetics_wheel_zoom(center, 1.0, QtCore.Qt.ControlModifier)
            self._pump()
            xr3, yr3 = vb.viewRange()
            self.assertAlmostEqual(xr3[0], xr2[0], places=6)
            self.assertAlmostEqual(xr3[1], xr2[1], places=6)
            self.assertLess(yr3[1] - yr3[0], yr2[1] - yr2[0])
            # Wheel over X axis band zooms X only; over Y axis band zooms Y only.
            dlg._on_kinetics_wheel_zoom(x_axis_pt, 1.0, QtCore.Qt.NoModifier)
            xr4, yr4 = vb.viewRange()
            self.assertLess(xr4[1] - xr4[0], xr3[1] - xr3[0])
            self.assertAlmostEqual(yr4[0], yr3[0], places=6)
            self.assertAlmostEqual(yr4[1], yr3[1], places=6)
            dlg._on_kinetics_wheel_zoom(y_axis_pt, 1.0, QtCore.Qt.NoModifier)
            xr5, yr5 = vb.viewRange()
            self.assertAlmostEqual(xr5[0], xr4[0], places=6)
            self.assertAlmostEqual(xr5[1], xr4[1], places=6)
            self.assertLess(yr5[1] - yr5[0], yr4[1] - yr4[0])

        # Double-click interior resets zoom AND preserves t_idx via real Qt mouse events.
        dlg._select_sample(1, 2)
        self._pump()
        orig_t = dlg._state.data.t_idx
        cur_rect = vb.sceneBoundingRect()
        click_scene = QtCore.QPointF(
            cur_rect.left() + cur_rect.width() * 0.85,
            cur_rect.center().y(),
        )
        vp_pos = QtCore.QPointF(dlg.kinetics_plot.mapFromScene(click_scene))
        global_pos = QtCore.QPointF(
            dlg.kinetics_plot.viewport().mapToGlobal(vp_pos.toPoint())
        )
        for etype, btn, btns in (
            (QtCore.QEvent.MouseButtonPress, QtCore.Qt.LeftButton, QtCore.Qt.LeftButton),
            (QtCore.QEvent.MouseButtonRelease, QtCore.Qt.LeftButton, QtCore.Qt.NoButton),
            (QtCore.QEvent.MouseButtonDblClick, QtCore.Qt.LeftButton, QtCore.Qt.LeftButton),
            (QtCore.QEvent.MouseButtonRelease, QtCore.Qt.LeftButton, QtCore.Qt.NoButton),
        ):
            ev = QtGui.QMouseEvent(
                etype, vp_pos, global_pos, btn, btns, QtCore.Qt.NoModifier
            )
            QtCore.QCoreApplication.sendEvent(dlg.kinetics_plot.viewport(), ev)
        self._pump()
        self.assertIsNone(dlg._kinetics_xlim)
        self.assertIsNone(dlg._kinetics_ylim)
        self.assertTrue(dlg.kinetics_auto_x_btn.isChecked())
        self.assertTrue(dlg.kinetics_auto_y_btn.isChecked())
        self.assertEqual(dlg._state.data.t_idx, orig_t)

    def test_kinetics_box_zoom_tiny_drag_axis_click_and_escape(self):
        dlg = self.dialog
        item = dlg.kinetics_plot.getPlotItem()
        vb = item.getViewBox()
        vb_rect = vb.sceneBoundingRect()
        orig_t = dlg._state.data.t_idx
        p0 = vb_rect.center()

        # Tiny 4 px drag disarms box mode without zooming or picking.
        dlg.kinetics_box_btn.click()
        self._pump()
        self.assertTrue(dlg.is_kinetics_box_zoom())
        self.assertTrue(dlg.kinetics_box_btn.isChecked())
        p4 = QtCore.QPointF(p0.x() + 4.0, p0.y() + 4.0)
        dlg._on_kinetics_pressed(p0)
        self.assertIsNotNone(dlg._kinetics_box_rect)
        dlg._on_kinetics_dragged(p4)
        dlg._on_kinetics_released(p4)
        self._pump()
        self.assertIsNone(dlg._kinetics_box_rect)
        self.assertFalse(dlg.is_kinetics_box_zoom())
        self.assertFalse(dlg.kinetics_box_btn.isChecked())
        self.assertIsNone(dlg._kinetics_xlim)
        self.assertIsNone(dlg._kinetics_ylim)
        self.assertEqual(dlg._state.data.t_idx, orig_t)

        # Axis-band click disarms box mode without zooming or picking.
        dlg.kinetics_box_btn.click()
        self._pump()
        axis_pt = self._axis_band_point(item, "y")
        dlg._on_kinetics_pressed(axis_pt)
        dlg._on_kinetics_released(axis_pt)
        self._pump()
        self.assertFalse(dlg.is_kinetics_box_zoom())
        self.assertFalse(dlg.kinetics_box_btn.isChecked())
        self.assertIsNone(dlg._kinetics_xlim)
        self.assertEqual(dlg._state.data.t_idx, orig_t)

        # Valid drag > 4 px in Linear mode zooms X and Y and auto-releases box mode.
        p1 = QtCore.QPointF(
            vb_rect.left() + vb_rect.width() * 0.20,
            vb_rect.top() + vb_rect.height() * 0.25,
        )
        p2 = QtCore.QPointF(
            vb_rect.left() + vb_rect.width() * 0.70,
            vb_rect.top() + vb_rect.height() * 0.75,
        )
        dlg.kinetics_box_btn.click()
        self._pump()
        expected_v1 = vb.mapSceneToView(p1)
        expected_v2 = vb.mapSceneToView(p2)
        vr_before_wheel = [list(ax) for ax in vb.viewRange()]
        dlg._on_kinetics_pressed(p1)
        self.assertIsNotNone(dlg._kinetics_box_rect)
        self.assertEqual(dlg._state.data.t_idx, orig_t)
        dlg._on_kinetics_dragged(p2)
        # Wheel events during an active box drag must be ignored so bounds do not drift.
        dlg._on_kinetics_wheel_zoom(p2, 2.0, QtCore.Qt.NoModifier)
        self._pump()
        self.assertEqual([list(ax) for ax in vb.viewRange()], vr_before_wheel)
        dlg._on_kinetics_released(p2)
        self._pump()
        self.assertFalse(dlg.is_kinetics_box_zoom())
        self.assertFalse(dlg.kinetics_box_btn.isChecked())
        self.assertIsNotNone(dlg._kinetics_xlim)
        self.assertIsNotNone(dlg._kinetics_ylim)
        self.assertAlmostEqual(
            dlg._kinetics_xlim[0], min(expected_v1.x(), expected_v2.x()), places=6
        )
        self.assertAlmostEqual(
            dlg._kinetics_xlim[1], max(expected_v1.x(), expected_v2.x()), places=6
        )
        self.assertEqual(dlg._state.data.t_idx, orig_t)

        # Valid drag > 4 px in Log mode zooms positive ps X and Y and auto-releases.
        dlg.reset_kinetics_zoom()
        dlg.set_kinetics_scale("log")
        self._pump()
        dlg.kinetics_box_btn.click()
        self._pump()
        dlg._on_kinetics_pressed(p1)
        dlg._on_kinetics_dragged(p2)
        dlg._on_kinetics_released(p2)
        self._pump()
        self.assertFalse(dlg.is_kinetics_box_zoom())
        self.assertIsNotNone(dlg._kinetics_xlim)
        self.assertGreater(dlg._kinetics_xlim[0], 0.0)
        self.assertIsNotNone(dlg._kinetics_ylim)

        # Press-drag -> Esc -> release must cancel box WITHOUT shifting t_idx or closing.
        dlg.reset_kinetics_zoom()
        dlg.set_kinetics_scale("linear")
        dlg._select_sample(0, 1)
        self._pump()
        orig_drag_t = dlg._state.data.t_idx
        dlg.kinetics_box_btn.click()
        self._pump()
        vp_p1 = QtCore.QPointF(dlg.kinetics_plot.mapFromScene(p1))
        vp_p2 = QtCore.QPointF(dlg.kinetics_plot.mapFromScene(p2))
        gl_p1 = QtCore.QPointF(
            dlg.kinetics_plot.viewport().mapToGlobal(vp_p1.toPoint())
        )
        gl_p2 = QtCore.QPointF(
            dlg.kinetics_plot.viewport().mapToGlobal(vp_p2.toPoint())
        )
        QtCore.QCoreApplication.sendEvent(
            dlg.kinetics_plot.viewport(),
            QtGui.QMouseEvent(
                QtCore.QEvent.MouseButtonPress, vp_p1, gl_p1,
                QtCore.Qt.LeftButton, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier,
            ),
        )
        QtCore.QCoreApplication.sendEvent(
            dlg.kinetics_plot.viewport(),
            QtGui.QMouseEvent(
                QtCore.QEvent.MouseMove, vp_p2, gl_p2,
                QtCore.Qt.NoButton, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier,
            ),
        )
        self._pump()
        self.assertIsNotNone(dlg._kinetics_box_rect)
        esc_mid = QtGui.QKeyEvent(
            QtCore.QEvent.KeyPress, QtCore.Qt.Key_Escape, QtCore.Qt.NoModifier
        )
        dlg.keyPressEvent(esc_mid)
        QtCore.QCoreApplication.sendEvent(
            dlg.kinetics_plot.viewport(),
            QtGui.QMouseEvent(
                QtCore.QEvent.MouseButtonRelease, vp_p2, gl_p2,
                QtCore.Qt.LeftButton, QtCore.Qt.NoButton, QtCore.Qt.NoModifier,
            ),
        )
        self._pump()
        self.assertFalse(dlg.is_kinetics_box_zoom())
        self.assertIsNone(dlg._kinetics_box_rect)
        self.assertTrue(dlg.isVisible())
        self.assertEqual(dlg._state.data.t_idx, orig_drag_t)

        # Pressing Esc while box mode is armed (idle) disarms box without closing dialog.
        dlg.kinetics_box_btn.click()
        self._pump()
        self.assertTrue(dlg.is_kinetics_box_zoom())
        self.assertTrue(dlg.isVisible())
        esc1 = QtGui.QKeyEvent(
            QtCore.QEvent.KeyPress, QtCore.Qt.Key_Escape, QtCore.Qt.NoModifier
        )
        dlg.keyPressEvent(esc1)
        self._pump()
        self.assertFalse(dlg.is_kinetics_box_zoom())
        self.assertFalse(dlg.kinetics_box_btn.isChecked())
        self.assertTrue(dlg.isVisible())

        # Second Esc closes/hides the dialog.
        esc2 = QtGui.QKeyEvent(
            QtCore.QEvent.KeyPress, QtCore.Qt.Key_Escape, QtCore.Qt.NoModifier
        )
        dlg.keyPressEvent(esc2)
        self._pump()
        self.assertFalse(dlg.isVisible())


if __name__ == "__main__":
    unittest.main()
