import json
import os
import tempfile
import unittest

import numpy as np

from ta_analyzer.core import spin
from ta_analyzer.core.data import Dataset
from ta_analyzer.core.ops.difference import prepare_pair, apply
from test_difference_dialog import _OffscreenAppMixin, _QT_AVAILABLE, _QT_SKIP_REASON


def example(mode="circular", offset=0., lag=.25, noisy=False):
    times = np.r_[np.arange(-10., 0.), np.linspace(0, 100, 101)]
    k = 1 if mode == "circular" else 2
    q = offset + .34 * np.exp(-times / 16.)
    total = np.where(times < 0., 0., -.02 * np.exp(-times / 65))
    a = (1 + k*q) * total / (1+k)
    b = (1 - q) * total / (1+k)
    if noisy:
        rng = np.random.default_rng(39)
        a += rng.normal(0, .00002, a.size)
        b += rng.normal(0, .00003, b.size)
    wl = np.array([500., 510.])
    return (Dataset.derived(times, wl, np.array([a, a]), "first"),
            Dataset.derived(times+lag, wl, np.array([b, b]), "second"))


class SpinTests(unittest.TestCase):
    def test_alignment_and_replay(self):
        a, b = example()
        original = b.times.copy()
        params = dict(mode="circular", output="polarization", t0_b_ps=.25)
        result = apply([a, b], params)
        self.assertAlmostEqual(result["data"][0, 10], .34)
        np.testing.assert_array_equal(original, b.times)
        pair = prepare_pair(a, b, t0_b_ps=.75)
        self.assertTrue(np.isnan(pair["data_b"][:, -1]).all())
        for value in (np.nan, np.inf, 500):
            with self.assertRaises(ValueError):
                prepare_pair(a, b, t0_b_ps=value)

    def test_decimal_endpoint_and_missing_neighbor(self):
        wl = np.array([500., 510.])
        a = Dataset.derived(np.array([0., .1, .2]), wl, np.ones((2, 3)), "A")
        b = Dataset.derived(np.array([.1, .2, .3]), wl,
                            np.array([[2., np.nan, 4.], [1., 2., 3.]]), "B")
        pair = prepare_pair(a, b, t0_b_ps=.1)
        np.testing.assert_allclose(pair["data_b"], b.data)
        pair = prepare_pair(a, b, t0_b_ps=.15)
        self.assertTrue(np.isnan(pair["data_b"][0]).all())
        np.testing.assert_allclose(pair["data_b"][1], [1.5, 2.5, np.nan])

    def test_joint_models(self):
        for mode in ("circular", "linear"):
            for offset in (0., .04):
                pair = prepare_pair(*example(mode, offset), t0_b_ps=.25)
                trace = spin.analyze_trace(pair, dict(mode=mode), (500, 510), (-10, -1))
                result = spin.fit_joint(trace, (2., 80.), offset=bool(offset))
                self.assertAlmostEqual(result["tau"], 16., places=5)
                self.assertAlmostEqual(result["offset"], offset, places=6)
                self.assertAlmostEqual(result["amplitude"], .34 * np.exp(-2/16))
                self.assertFalse(result["weighted"])
                self.assertTrue(np.isnan(result["fitted"][-1]))

    def test_propagation_and_export(self):
        pair = prepare_pair(*example(noisy=True), t0_b_ps=.25)
        trace = spin.analyze_trace(pair, dict(mode="circular", threshold_od=.001),
                                   (500, 510), (-10, -1))
        self.assertEqual(trace["n"], 10)
        self.assertTrue(np.isnan(trace["error"][0]))
        i = 15
        x, y = trace["x"][i], trace["y"][i]
        sigma = 2*np.hypot(y*trace["sx"], x*trace["sy"]) / (x+y)**2
        self.assertAlmostEqual(trace["error"][i], sigma)
        result = spin.fit_joint(trace, (1, 90))
        self.assertTrue(result["weighted"])
        self.assertGreater(result["se"], 0.)
        self.assertLess(abs(result["tau"] - 16), 1)
        with tempfile.TemporaryDirectory() as path:
            filename = os.path.join(path, "spin.csv")
            spin.write_trace(filename, trace, result, dict(t0_b_ps=.25))
            with open(filename, encoding="utf-8-sig") as stream:
                self.assertEqual(json.loads(stream.readline()[2:])["fit"]["tau"], result["tau"])
                self.assertIn("sigma_P,fit_P,residual_P", stream.readline())
                self.assertEqual(len(stream.readlines()), trace["times"].size)

    def test_weak_signal_and_bad_windows(self):
        pair = prepare_pair(*example(), t0_b_ps=.25)
        for baseline in ((-1, 1), (-1, -2)):
            with self.assertRaises(ValueError):
                spin.analyze_trace(pair, {}, (500, 510), baseline)
        trace = spin.analyze_trace(pair, dict(mode="linear", threshold_od=.1),
                                   (500, 510), (-2, -1))
        self.assertTrue(np.isnan(trace["sigma_diff"]))
        with self.assertRaises(ValueError):
            spin.fit_joint(trace, (0, 100))
        pair["data_b"] = pair["data_a"].copy()
        trace = spin.analyze_trace(pair, dict(mode="circular"), (500, 510), (-5, -1))
        with self.assertRaises(ValueError):
            spin.fit_joint(trace, (0, 100))


@unittest.skipUnless(_QT_AVAILABLE, _QT_SKIP_REASON)
class SpinDialogTests(_OffscreenAppMixin, unittest.TestCase):
    def setUp(self):
        from ta_analyzer.core.data import write_dataset_csv

        self._boot_app(lang="ZH", load_example=False)
        paths = []
        for ds in example(noisy=True):
            path = os.path.join(self._tmp_dir.name, ds.name + ".csv")
            write_dataset_csv(path, ds)
            paths.append(path)
        self.win.load_paths(paths, show_errors=False)
        self.dialog = self.win.open_scaled_difference(datasets=self.win.data.files[:2])
        self.dialog.tools.mode.setCurrentIndex(1)
        self.dialog.tools.output.setCurrentIndex(3)

    def test_normal_mode_noise_only(self):
        d = self.dialog
        d.tools.mode.setCurrentIndex(0)
        s = d.open_analysis()
        self.assertFalse(s.ratio)
        s.shift.setValue(.25)
        self.assertTrue(s.refresh())
        np.testing.assert_allclose(s.trace["value"], s.trace["difference"])
        self.assertGreater(s.trace["sigma_diff"], 0.)
        s.apply()
        self.assertEqual(d._pair["t0_b_ps"], .25)
        d.swap_channels()
        self.assertEqual(d._pair["t0_b_ps"], 0.)
        self.assertIsNone(d.tools.analysis)

    def test_cancel_and_invalid_settings(self):
        d = self.dialog
        old = d.update_difference()
        s = d.open_analysis()
        s.shift.setValue(-500)
        s.apply()
        self.assertIsNone(s.trace)
        self.assertTrue(s.isVisible())
        s.shift.setValue(.25)
        s.pre_hi.setValue(.2)
        self.assertFalse(s.fit_now())
        s.pre_hi.setValue(-.1)
        self.assertTrue(s.fit_now())
        s.window_hi.setValue(1)
        self.assertIsNone(s.fit)
        self.assertFalse(s.fit_now())
        s.cancel()
        np.testing.assert_allclose(d.difference(), old)
        self.assertEqual(d._pair["t0_b_ps"], 0)

    def test_apply_alignment_fit_export_replay(self):
        from unittest.mock import patch

        d = self.dialog
        d.tools.intervals["wl"] = (500., 510.)
        d.tools.set_region((500., 510., 70., 90.))
        self.assertTrue(d.tools.calibrate())
        d.set_scales(1, 1)
        s = d.open_analysis()
        self.assertEqual(s.band, (500., 510.))
        s.shift.setValue(.25)
        self.assertTrue(s.refresh())
        s.use_sigma()
        self.assertGreater(s.floor.value(), 0)
        self.assertTrue(s.fit_now())
        self.assertLess(abs(s.fit["tau"] - 16), 1)
        s.toggle_zoom()
        path = os.path.join(self._tmp_dir.name, "spin.csv")
        with patch("PySide6.QtWidgets.QFileDialog.getSaveFileName", return_value=(path, "")):
            s.export()
        with open(path, encoding="utf-8-sig") as stream:
            info = json.loads(stream.readline()[2:])
        self.assertEqual(info["t0_b_ps"], .25)
        self.assertEqual(info["fit"]["n"], s.fit["n"])
        expected = s.trace["value"]
        s.apply()
        self.assertIsNone(d.tools.calibration)
        self.assertEqual(d._applied_scales["t0_b_ps"], .25)
        np.testing.assert_allclose(d.tools.profile(True)[2], expected)
        self.assertIsNotNone(d.tools.matching_analysis(d._applied_scales))
        d.tools.intervals["wl"] = None
        self.assertIsNone(d.tools.matching_analysis(d._applied_scales))
        d.tools.intervals["wl"] = (500., 510.)
        d.add_to_project()
        d.close()
        win = self.win
        path = os.path.join(self._tmp_dir.name, "spin.tas")
        win.save_project(path)
        win.new_project(confirm=False)
        win.open_project(path, show_notes=False)
        np.testing.assert_allclose(win.data.files[2].data[0], expected)
        step = next(s for s in win.pipeline if s["op"] == "scaled_difference")
        self.assertAlmostEqual(step["params"]["trace_analysis"]["fit"]["tau"],
                               info["fit"]["tau"])
