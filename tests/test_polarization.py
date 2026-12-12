"""Two-channel TA calculations and end-to-end replay."""
import os
import unittest
from unittest import mock

import numpy as np

from ta_analyzer.core.data import Dataset, write_dataset_csv
from ta_analyzer.core.ops import polarization as pol
from test_difference_dialog import (_OffscreenAppMixin, _QT_AVAILABLE,
                                    SYNTHETIC_CSV, _QT_SKIP_REASON)


class ChannelTests(unittest.TestCase):
    def test_outputs_and_masks(self):
        for output, expected in [("sum", -4), ("difference", -2), ("average", -2),
                                 ("isotropic", -5/3), ("anisotropy", .4),
                                 ("polarization", .5)]:
            mode = "circular" if output == "polarization" else "linear"
            p = dict(mode=mode, output=output, scale_a=3, scale_b=.5)
            np.testing.assert_allclose(pol.calculate([-1], [-2], p), [expected])
        p = dict(mode="circular", output="polarization", threshold_od=.125)
        np.testing.assert_allclose(pol.calculate([1, 1, 1, np.nan], [-1, -.875, -.5, 1], p),
                                   [np.nan, np.nan, 3., np.nan])
        with self.assertRaises(ValueError):
            pol.calculate([1], [1], dict(p, mode="linear"))

    def test_windows_use_mean_channels_even_after_alignment(self):
        from ta_analyzer.core import averages
        from ta_analyzer.core.ops import run_pipeline_op
        from ta_analyzer.core.pipeline import dataset_from_op_result

        times = np.array([1., 2., 3.])
        a = Dataset.derived(times, np.array([500., 510., 520.]),
                            np.array([[1., 5., 1.], [5., 1., 1.], [8., 9., 1.]]), "A")
        b = Dataset.derived(times[:2], np.array([500., 510.]),
                            np.ones((2, 2)), "B")
        params = dict(mode="circular", output="polarization")
        out = run_pipeline_op("scaled_difference", [a, b], params)
        ds = dataset_from_op_result(out)
        self.assertTrue(np.isnan(ds.data[2]).all())
        self.assertTrue(np.isnan(ds.data[:, 2]).all())
        for product in (averages.average_dataset_kinetics(ds, 500, 520),
                        averages.average_dataset_spectrum(ds, 1, 3)):
            np.testing.assert_allclose(product["y"], [.5, .5, np.nan])
        with self.assertRaises(ValueError):
            run_pipeline_op("scaled_difference", [ds, a], params)

    def test_calibration_and_paired_support(self):
        pair = dict(wavelengths=np.array([500, 501]), times=np.array([0, 10, 20]),
                    data_a=np.array([[99, -2, np.nan], [0, -5, 1]]),
                    data_b=np.array([[1, -1, -1], [0, -2, np.nan]]))
        region = (500, 501, 10, 20)
        self.assertAlmostEqual(pol.calibrate(pair, region, "mean"), 7/3)
        self.assertAlmostEqual(pol.calibrate(pair, region, "least_squares", 2), 4.8)
        np.testing.assert_allclose(pol.residual_stats(pair, region, 1, 2),
                                   [2, -.5, np.sqrt(.5)])
        a, b = pol.paired_mean(pair["data_a"], pair["data_b"], 0)
        np.testing.assert_allclose(a, [49.5, -3.5, np.nan])
        np.testing.assert_allclose(b, [.5, -1.5, np.nan])
        for method in ("mean", "least_squares"):
            for bad in [(500, 501, 50, 60), (501, 501, 0, 0)]:
                with self.assertRaises(ValueError):
                    pol.calibrate(pair, bad, method)
        pair["data_b"][1, 1] = 1.
        with self.assertRaises(ValueError):
            pol.calibrate(pair, region, "mean")


@unittest.skipUnless(_QT_AVAILABLE, _QT_SKIP_REASON)
class PairDialogTests(_OffscreenAppMixin, unittest.TestCase):
    def setUp(self):
        win = self._boot_app(lang="ZH")
        ds = Dataset(SYNTHETIC_CSV)
        ds.data = ds.data * .5
        path = os.path.join(self._tmp_dir.name, "Cross.csv")
        write_dataset_csv(path, ds)
        win.load_paths([path], show_errors=False)
        self.dialog = win.open_scaled_difference(datasets=win.data.files[:2])
        self.tools = self.dialog.tools
        self.tools.mode.setCurrentIndex(self.tools.mode.findData("circular"))
        self.tools.set_region((500., 550., 1., 30.))
        self.assertTrue(self.tools.calibrate())
        self.assertAlmostEqual(self.dialog._active_scales()[1], 2.)

    def test_drag_region_linked_zoom_and_swap(self):
        from PySide6.QtCore import QPointF
        d, tools = self.dialog, self.tools
        self._pump()
        p = d.preview_a
        tools.region_btn.click()
        start = p.view_box.mapViewToScene(QPointF(520., 10.))
        end = p.view_box.mapViewToScene(QPointF(610., 70.))
        p._on_pressed(start)
        p._on_dragged(end)
        p._on_released(end)
        np.testing.assert_allclose(tools.region, [520., 610., 10., 70.])
        self.assertTrue(all(r.isVisible() for r in tools.rectangles))
        limits = ((510., 610.), (1., 80.))
        d.preview_b._zoom_to(limits)
        d.update_difference()
        self.assertTrue(all(m._zoom_limits == limits for m in d._maps))
        tools.output.setCurrentIndex(tools.output.findData("polarization"))
        d.swap_btn.click()
        self.assertIsNone(tools.region)
        self.assertEqual(d._active_scales(), (1., 1.))
        np.testing.assert_allclose(d.difference(), -1/3, atol=2e-7)
        tools.mode.setCurrentIndex(tools.mode.findData("linear"))
        tools.output.setCurrentIndex(tools.output.findData("anisotropy"))
        np.testing.assert_allclose(d.update_difference(), -.2, atol=2e-7)
        tools.threshold.setValue(100)
        self.assertTrue(np.isnan(d.update_difference()).all())

    def test_live_adjust_sensitivity_and_invalid_commit(self):
        from PySide6.QtTest import QTest
        d, tools = self.dialog, self.tools
        tools.slider.setValue(10)
        QTest.qWait(160)
        self.assertAlmostEqual(d._active_scales()[1], 2.01)
        tools.sensitivity.setChecked(True)
        tools.intervals["wl"] = (500, 550)
        d.set_kinetics_scale("linlog")
        d.update_difference()
        lo, hi, mid = tools.profile(True)
        np.testing.assert_allclose((lo + hi) / 2, mid, atol=1e-12)
        self.assertGreater(np.max(abs(lo - hi)), 0.)
        d.scale_b_edit.setText("nan")
        with mock.patch("ta_analyzer.ui_qt.dialogs.difference.show_error") as error:
            d.add_to_project()
            error.assert_called_once()
        self.assertEqual(len(self.win.data.files), 2)

    def test_dimensionless_preview_units_and_project_replay(self):
        win, d, tools = self.win, self.dialog, self.tools
        tools.output.setCurrentIndex(tools.output.findData("polarization"))
        d.set_scales(1, 1)
        p = d.update_difference()
        np.testing.assert_allclose(p, 1/3, atol=2e-7)
        np.testing.assert_allclose(d.preview_diff.image_values(), 1/3, atol=2e-7)
        d.add_to_project()
        d.close()
        self.assertEqual(len(win.data.files), 3)
        for unit in ("OD", "mOD"):
            win._on_unit_action(unit)
            self.assertEqual(win.data.dataset.ratio_label, "P")
            np.testing.assert_allclose(win.heat_panel.image_values(), 1/3, atol=2e-7)
            np.testing.assert_allclose(win._current_tr_values(), 1/3, atol=2e-7)
        self.assertEqual(win._export_state().unit_scale, 1)
        win.undo_workspace()
        self.assertEqual(len(win.data.files), 2)
        win.redo_workspace()
        self.assertEqual(win.data.dataset.ratio_label, "P")
        win.retain_kinetics()
        path = os.path.join(self._tmp_dir.name, "test.tas")
        win.save_project(path)
        win.new_project(confirm=False)
        win.open_project(path, show_notes=False)
        self.assertEqual(len(win.data.files), 3)
        self.assertEqual(win.data.files[2].ratio_label, "P")
        np.testing.assert_allclose(win.data.files[2].data, p)
        from ta_analyzer.ui_qt.state import compatible_curves
        win.set_current(2)
        self.assertEqual(len(compatible_curves(win, "tr")), 1)
        win.set_current(0)
        self.assertEqual(compatible_curves(win, "tr"), [])
        np.testing.assert_allclose(win._current_tr_values(),
                                   win.data.files[0].data[win.data.wl_idx] * 1000)
