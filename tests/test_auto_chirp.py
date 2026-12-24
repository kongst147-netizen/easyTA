"""Numerical and Qt regressions for Auto Chirp."""
import json
import os
from pathlib import Path
import sys
import unittest
from unittest import mock

import numpy as np
from scipy.special import ndtr

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ta_analyzer.core import auto_chirp, batch, chirp_detection
from ta_analyzer.core.data import Dataset
from ta_analyzer.core.ops.chirp import apply
from ta_analyzer.ui_qt import chirp_ops


def synthetic(mode="step", reverse=False, offset=0., irregular=False, size=48):
    rng = np.random.default_rng(7)
    w = np.linspace(450, 750, size)
    t = np.arange(-2, 3, .02)
    if irregular:
        t += rng.uniform(-.004, .004, len(t))
    zero = (.8 - 1.2*(450/w)**2) * (-1 if reverse else 1) + offset
    x = (t-zero[:, None]) / .065
    y = ndtr(x) if mode == "step" else np.exp(-x*x/2)*(x if mode == "bipolar" else 1)
    y[:size//2] *= -1
    y += rng.normal(0, .005, y.shape) + .05
    return Dataset.derived(t, w, y, "sim.csv"), zero


def parameters(ds, mode="step", choice="auto", output="common", monotone="increasing"):
    state = auto_chirp.fit(ds.wavelengths, ds.times, ds.data, mode, choice=choice,
                           monotone=monotone)
    params = chirp_ops._chirp_step_params(state, output, "Common interpolated", state["bounds"])
    return json.loads(json.dumps(params, allow_nan=False))


def artifact_sample():
    """Sparse, irregular delays with polarity reversals and slow population build-up."""
    w = np.linspace(420., 710., 581)
    t = np.r_[np.arange(-2., -.25, .4), np.arange(-.25, .24, .03),
              np.arange(.24, 1.6, .075), np.arange(1.6, 3., .15)]
    zero = 1.38 - 1.35*(430/w)**2
    x = (t-zero[:, None])/.041
    y = (1-x**2)*np.exp(-x**2/2)
    y *= np.where(w[:, None] < 550, -1., 1.)
    y += .19*ndtr((x-1)/1.8)
    y += np.random.default_rng(18).normal(0, .018, y.shape)
    y[35::21, 12] = 4.
    y[(w >= 506) & (w <= 513)] = np.nan
    return Dataset.derived(t, w, y, "peaks.csv"), zero


class PeakTests(unittest.TestCase):
    def test_symmetric_single_frame_peaks_are_preserved(self):
        ds, zero = synthetic(size=48)
        ds.data[:] = 0.
        frame = np.argmin(abs(ds.times-zero[:, None]), axis=1)
        ds.data[np.arange(len(zero)), frame] = 1.
        r = auto_chirp.fit(ds.wavelengths, ds.times, ds.data)
        self.assertEqual(r["detect"]["signal"], "artifact")
        self.assertGreater(r["detect"]["count"], 40)
        pred = auto_chirp.evaluate(ds.wavelengths, r["model"], r["bounds"])
        self.assertLess(np.max(abs(pred-zero)), .012)

    def test_signed_sparse_artifacts_and_replay(self):
        ds, zero = artifact_sample()
        params = parameters(ds, "auto", output="per_wavelength")
        d = params["detect"]
        self.assertEqual(d["signal"], "artifact")
        self.assertTrue(d["relative_only"])
        self.assertGreater(d["positive"], 12)
        self.assertGreater(d["negative"], 12)
        self.assertEqual(d["count"], d["positive"] + d["negative"])
        result = apply("chirp_correct", ds, params)
        self.assertLess(np.median(abs(result["chirp_t0_curve"]-zero)), .025)
        np.testing.assert_allclose(result["chirp_individual_data"], ds.data, equal_nan=True)
        curve = batch.chirp_curve(batch.shared_chirp_steps(params), 1)
        self.assertEqual(curve["fit"]["model"], params["fit"]["model"])

    def test_descending_axes_exclusion_and_reverse_dispersion(self):
        ds, zero = synthetic("pulse", reverse=True, irregular=True, size=151)
        w = ds.wavelengths[::-1]
        y = ds.data[::-1, ::-1].copy()
        skip = (w >= 510) & (w <= 532)
        y[skip] = 1e6
        r = auto_chirp.fit(w, ds.times[::-1], y, "artifact", [(510, 532)],
                           monotone="decreasing")
        self.assertTrue(np.all(r["status"][skip] == "excluded"))
        self.assertTrue(np.isnan(r["onset"][skip]).all())
        pred = auto_chirp.evaluate(w, r["model"], r["bounds"])
        self.assertLess(np.max(abs(pred-zero[::-1])), .02)
        self.assertTrue(np.all(np.diff(pred[::-1]) <= 1e-9))

    def test_reject_noise_spike_and_fallback_to_step(self):
        ds, _ = synthetic()
        self.assertEqual(parameters(ds, "auto")["detect"]["signal"], "step")
        with self.assertRaises(ValueError):
            parameters(ds, "artifact")
        ds.data = np.random.default_rng(42).normal(0, .003, ds.data.shape)
        for spike in (0., 2.):
            ds.data[:, 103] = spike
            with self.assertRaises(ValueError):
                parameters(ds, "artifact")

    def test_isolated_larger_peak_does_not_switch_ridges(self):
        ds, zero = synthetic("pulse", size=151)
        w = ds.wavelengths
        ds.data[(w >= 510) & (w <= 520), 150] = 10
        r = auto_chirp.fit(w, ds.times, ds.data, "artifact")
        pred = auto_chirp.evaluate(w, r["model"], r["bounds"])
        self.assertLess(np.max(abs(pred-zero)), .02)


class FastPathTests(unittest.TestCase):
    def test_batch_baseline_matches_individual_rows(self):
        ds, _ = synthetic(irregular=True)
        t, y = ds.times, ds.data
        y[::2, ::7] = np.nan
        y[1::3, :18] = 0.
        y[2, :125] = np.nan
        y[3] = .05
        batch_values = chirp_detection._batch_baseline(t, y)
        expected = []
        for row in y:
            valid = np.isfinite(row)
            expected.append(chirp_detection.baseline(t[valid], row[valid]))
        np.testing.assert_allclose(np.column_stack(batch_values), expected, rtol=1e-13)

    def test_auto_routes_without_running_both_detectors(self):
        ds, _ = artifact_sample()
        with mock.patch.object(auto_chirp, "measure", side_effect=AssertionError):
            self.assertEqual(parameters(ds, "auto")["detect"]["signal"], "artifact")
        with mock.patch.object(auto_chirp, "track", side_effect=AssertionError):
            for size, count in [(200, 51), (513, 65)]:
                ds, truth = synthetic(size=size)
                result = auto_chirp.fit(ds.wavelengths, ds.times, ds.data)
                d = result["detect"]
                self.assertTrue(d["sampled"])
                self.assertEqual(d["total"], count)
                self.assertEqual(d["eligible"], size)
                self.assertEqual(set(d["cv_ps"]), {"inverse"})
                curve = auto_chirp.evaluate(ds.wavelengths, result["model"], result["bounds"])
                np.testing.assert_allclose(curve, truth, atol=.002)

    def test_gap_causes_full_pass_without_duplicate_measurements(self):
        ds, _ = synthetic(size=300)
        with mock.patch.object(auto_chirp, "measure", wraps=auto_chirp.measure) as measure:
            result = auto_chirp.fit(ds.wavelengths, ds.times, ds.data, "step", [(550, 630)])
        d = result["detect"]
        self.assertFalse(d["sampled"])
        self.assertEqual(d["quality"], "review")
        self.assertIn("spline", d["cv_ps"])
        self.assertEqual(measure.call_count, d["eligible"])
        self.assertEqual(d["count"], d["eligible"])

    def test_cache_only_reuses_unchanged_measurements(self):
        ds, _ = synthetic()
        cache = {}
        args = ds.wavelengths, ds.times, ds.data
        first = auto_chirp.fit(*args, cache=cache)
        with mock.patch.object(auto_chirp, "measure", wraps=auto_chirp.measure) as measure:
            other = auto_chirp.fit(*args, cache=cache, choice="quadratic")
            self.assertEqual(other["model"]["kind"], "quadratic")
            np.testing.assert_equal(first["onset"], other["onset"])
            measure.assert_not_called()
            ds.data[0] = 0.
            changed = auto_chirp.fit(*args, cache=cache)
            self.assertTrue(np.isnan(changed["onset"][0]))
            self.assertGreater(measure.call_count, 0)
            measure.reset_mock()
            result = auto_chirp.fit(*args, cache=cache, excluded=[(490, 510)])
            self.assertIn("excluded", result["status"])
            self.assertGreater(measure.call_count, 0)


class NumericTests(unittest.TestCase):
    def test_bidirectional_and_irregular(self):
        ds_inc, expected_inc = synthetic(reverse=False, irregular=True)
        params_inc = parameters(ds_inc)
        self.assertEqual(params_inc["fit"]["model"]["kind"], "inverse")
        self.assertEqual(params_inc["detect"]["monotone"], "increasing")
        self.assertEqual(params_inc["detect"]["monotone_direction"], "increasing")
        self.assertGreater(params_inc["detect"]["pairs"], 10)
        actual_inc = apply("chirp_correct", ds_inc, params_inc)["chirp_t0_curve"]
        self.assertLess(np.max(abs(actual_inc-expected_inc)), .02)
        self.assertTrue(np.all(np.diff(actual_inc) >= -1e-9))
        self.assertEqual(params_inc["detect"]["quality"], "good")

        ds_dec, expected_dec = synthetic(reverse=True, irregular=True)
        for mode_mono in ("decreasing", "auto"):
            params = parameters(ds_dec, monotone=mode_mono)
            self.assertEqual(params["fit"]["model"]["kind"], "inverse")
            self.assertEqual(params["detect"]["monotone"], mode_mono)
            self.assertEqual(params["detect"]["monotone_direction"], "decreasing")
            self.assertGreater(params["detect"]["pairs"], 10)
            actual = apply("chirp_correct", ds_dec, params)["chirp_t0_curve"]
            self.assertLess(np.max(abs(actual-expected_dec)), .02)
            self.assertTrue(np.all(np.diff(actual) <= 1e-9))
            self.assertEqual(params["detect"]["quality"], "good")

    def test_noise_jump_can_start_before_zero(self):
        ds, _ = synthetic()
        raw = chirp_ops.detect_baseline_jump_onsets(ds.wavelengths, ds.times, ds.data,
                                                    threshold=10, start_threshold=5)
        self.assertLess(raw[0], -.4)
        self.assertGreater(raw[-1], 0.)

    def test_reference_modes(self):
        for mode in ["pulse", "bipolar"]:
            ds, expected = synthetic(mode)
            params = parameters(ds, mode)
            actual = apply("chirp_correct", ds, params)["chirp_t0_curve"]
            self.assertLess(np.max(abs(actual-expected)), .02)

    def test_spikes_missing_weak_and_delayed_band(self):
        ds, expected = synthetic()
        ds.data[5] = np.nan
        ds.data[6] = 0.
        ds.data[6, 100] = 100.
        ds.data[7] = np.random.default_rng(1).normal(size=ds.times.size)
        ds.data[21:24] = np.roll(ds.data[21:24], 14, axis=1)
        ds.data[21:24, :14] = .05
        fit = auto_chirp.fit(ds.wavelengths, ds.times, ds.data, excluded=[(600, 650)])
        self.assertTrue(np.all(fit["status"][5:8] == "missing"))
        self.assertTrue(np.all(fit["status"][21:24] == "rejected"))
        self.assertIn("excluded", fit["status"])
        self.assertEqual(fit["detect"]["quality"], "review")
        self.assertGreater(fit["detect"]["raw_rms_ps"], fit["rms"])
        pred = auto_chirp.evaluate(ds.wavelengths, fit["model"], fit["bounds"])
        self.assertLess(np.max(np.abs(pred-expected)), .02)

    def test_noise_only_fails_closed(self):
        ds, _ = synthetic()
        noise = np.random.default_rng(7).normal(size=ds.data.shape)
        noise[:, 100] = 1.e3
        with self.assertRaises(ValueError):
            auto_chirp.fit(ds.wavelengths, ds.times, noise)

    def test_all_models_replay_and_clipping(self):
        ds, expected = synthetic(reverse=True)
        for kind in ["inverse", "quadratic", "cubic", "spline"]:
            params = parameters(ds, choice=kind, monotone="decreasing")
            curve = batch.chirp_curve(batch.shared_chirp_steps(params), 1)
            self.assertEqual(curve["fit"]["model"]["kind"], kind)
            for output in ("common", "high_order", "per_wavelength"):
                result = apply("chirp_correct", ds, dict(params, output_mode=output))
                t0 = result["chirp_t0_curve"]
                np.testing.assert_allclose(result["chirp_individual_times"], ds.times-t0[:, None])
                self.assertLess(np.median(abs(t0-expected)), .02)
                self.assertLess(t0[-1], t0[0])
                self.assertTrue(np.all(np.diff(t0) <= 1e-9))
            ends = auto_chirp.evaluate([420., 800.], params["fit"]["model"], params["wl_bounds"])
            np.testing.assert_allclose(ends, t0[[0, -1]])

    def test_monotone_constraint_suppresses_bends_and_reuses_cache(self):
        rng = np.random.default_rng(19)
        w = np.linspace(450., 750., 60)
        t = np.arange(-2., 3., .02)
        base = -0.2 + 0.4 * (w - 450.) / 300.
        # Add a localized non-monotone dip large enough for spline to bend when unconstrained.
        dip = -0.22 * np.exp(-((w - 605.) / 35.) ** 2)
        zero = base + dip
        x = (t - zero[:, None]) / .055
        y = ndtr(x) + rng.normal(0., .004, (w.size, t.size)) + .05
        ds = Dataset.derived(t, w, y, "bent.csv")

        unconstrained = auto_chirp.fit(ds.wavelengths, ds.times, ds.data, choice="spline", monotone="none")
        self.assertEqual(unconstrained["detect"]["monotone"], "none")
        self.assertIsNone(unconstrained["detect"]["monotone_direction"])
        dense_w = np.linspace(unconstrained["bounds"][0], unconstrained["bounds"][1], 300)
        free_curve = auto_chirp.evaluate(dense_w, unconstrained["model"], unconstrained["bounds"])
        self.assertTrue(np.any(np.diff(free_curve) < -1e-4))

        cache = {}
        first = auto_chirp.fit(ds.wavelengths, ds.times, ds.data, choice="inverse", cache=cache)
        self.assertEqual(first["detect"]["monotone"], "increasing")
        self.assertEqual(first["detect"]["monotone_direction"], "increasing")
        with mock.patch.object(auto_chirp, "measure", side_effect=AssertionError):
            for kind in ("inverse", "quadratic", "cubic", "spline"):
                r = auto_chirp.fit(ds.wavelengths, ds.times, ds.data, choice=kind,
                                   monotone="increasing", cache=cache)
                self.assertEqual(r["detect"]["monotone"], "increasing")
                self.assertEqual(r["detect"]["monotone_direction"], "increasing")
                dw = np.linspace(r["bounds"][0], r["bounds"][1], 300)
                c = auto_chirp.evaluate(dw, r["model"], r["bounds"])
                self.assertTrue(np.all(np.diff(c) >= -1e-9), msg=f"{kind} not monotone increasing")
                params = chirp_ops._chirp_step_params(r, "common", "Common interpolated", r["bounds"])
                replayed = apply("chirp_correct", ds, json.loads(json.dumps(params)))["chirp_t0_curve"]
                self.assertTrue(np.all(np.diff(replayed) >= -1e-9), msg=f"{kind} replay not monotone")
            r_none = auto_chirp.fit(ds.wavelengths, ds.times, ds.data, choice="spline",
                                    monotone="none", cache=cache)
            self.assertEqual(r_none["detect"]["monotone"], "none")
            self.assertIsNone(r_none["detect"]["monotone_direction"])

        # Default increasing rejects clearly decreasing dispersion instead of silently flattening.
        ds_dec, _ = synthetic(reverse=True)
        with self.assertRaises(ValueError):
            auto_chirp.fit(ds_dec.wavelengths, ds_dec.times, ds_dec.data)

        # Invalid monotone mode raises ValueError.
        with self.assertRaises(ValueError):
            auto_chirp.fit(ds.wavelengths, ds.times, ds.data, monotone="invalid_mode")

    def test_old_inverse_replay_still_monotone(self):
        ds, _ = synthetic()
        result = apply("chirp_correct", ds, {"fit": dict(a=0, b=1.e5, c=0)})
        np.testing.assert_allclose(result["chirp_t0_curve"], 1.e5/450**2)

    def test_shifted_sample_needs_review_and_reference_preserves_delay(self):
        ref, zero = synthetic("pulse", size=151)
        ds, _ = synthetic(size=151)
        w, t = ds.wavelengths, ds.times
        delayed = .25*np.clip((w-550)/150, 0, 1)
        noise = np.random.default_rng(7).normal(0, .004, ds.data.shape)
        ds.data = noise - 1/(1+np.exp(-(t-zero[:, None]-delayed[:, None])/.035))
        self.assertEqual(parameters(ds)["detect"]["quality"], "review")
        corrected = apply("chirp_correct", ds, parameters(ref, "pulse"))["data"]
        window = (t > -.3) & (t < .6)
        t_half = t[window][np.argmax(corrected[:, window] < -.5, axis=1)]
        self.assertAlmostEqual(t_half[-1]-t_half[0], .25, delta=.025)

    def test_offset_is_opt_in_and_recorded(self):
        ref, _ = synthetic("pulse")
        ds, zero = synthetic(offset=.12)
        params = parameters(ref, "pulse")
        path = os.path.abspath("sim.csv")
        rows = [dict(data=path)]
        sources = {batch._path_key(path): ds}
        for enabled in (True, False):
            p = dict(params, estimate_offset=enabled)
            result = batch.run_rows(rows, [], write=False, shared_chirp=p, sources=sources)
            item = result["results"][0]
            self.assertTrue(item["ok"], item["error"])
            actual = item["dataset"].chirp_t0_curve
            np.testing.assert_allclose(actual, zero if enabled else zero-.12, atol=.005)
            self.assertNotIn("offset_ps", params["fit"])
            if enabled:
                self.assertAlmostEqual(item["offset_ps"], .12, delta=.005)
                record = batch.batch_record(result, rows, [], {})
                self.assertEqual(record["rows"][0]["offset_ps"], item["offset_ps"])
        ds.data[:] = 0
        with self.assertRaises(ValueError):
            auto_chirp.reference_offset(ds, params)


class DialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6 import QtWidgets
        cls.qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["test"])

    def test_peak_auto_selection_and_replay(self):
        from test_background_robust import _FakeApp
        from ta_analyzer.ui_qt.dialogs.chirp import ChirpDialog
        ds, _ = artifact_sample()
        app = _FakeApp(ds, lang="ZH")
        dlg = ChirpDialog(None, app)
        try:
            self.assertEqual(dlg.signal_combo.currentData(), "auto")
            mesh = dlg._heat_mesh
            result = dlg.detect_auto()
            self.assertIs(dlg._heat_mesh, mesh)
            self.assertTrue(dlg.ax.lines)
            dlg.model_combo.setCurrentIndex(dlg.model_combo.findData("quadratic"))
            self.assertFalse(dlg.ax.lines)
            self.assertEqual(len(dlg.ax.collections), 1)
            with mock.patch.object(auto_chirp, "track", side_effect=AssertionError):
                self.assertIsNotNone(dlg.detect_auto())
            self.assertIs(dlg._heat_mesh, mesh)
            self.assertEqual(result["detect"]["signal"], "artifact")
            self.assertIn("绝对零点", dlg.footer_status.text())
            dlg.show_diagnostics().close()
            dlg.signal_combo.setCurrentIndex(dlg.signal_combo.findData("artifact"))
            self.assertFalse(dlg.fit_state)
            self.assertIsNotNone(dlg.detect_auto())
            preview = dlg.preview_corrected()
            applied = dlg.apply()
            np.testing.assert_allclose(preview, applied.data, equal_nan=True)
            self.assertEqual(app.recorded_ops[-1][2]["detect"]["signal"], "artifact")
        finally:
            dlg.close()

    def test_diagnostics_preview_apply_and_invalidation(self):
        from test_background_robust import _FakeApp
        from ta_analyzer.ui_qt.dialogs.chirp import ChirpDialog
        ds, _ = synthetic(reverse=False)
        app = _FakeApp(ds, lang="ZH")
        dlg = ChirpDialog(None, app)
        try:
            self.assertEqual(dlg.monotone_combo.currentData(), "increasing")
            dlg.show()
            self.qapp.processEvents()
            from PySide6.QtCore import QEventLoop, QTimer
            loop = QEventLoop()
            dlg._auto_done.connect(loop.quit)
            QTimer.singleShot(15000, loop.quit)
            dlg.auto_button.click()
            self.assertFalse(dlg.auto_button.isEnabled())
            loop.exec()
            self.qapp.processEvents()
            self.assertTrue(dlg.auto_button.isEnabled())
            self.assertEqual(dlg.build_params()["method"], "auto")
            self.assertEqual(dlg.build_params()["detect"]["monotone"], "increasing")
            diag = dlg.show_diagnostics()
            self.assertIsNotNone(diag)
            diag.close()
            dlg.monotone_combo.setCurrentIndex(dlg.monotone_combo.findData("none"))
            self.assertFalse(dlg.fit_state)
            with mock.patch.object(auto_chirp, "measure", side_effect=AssertionError):
                res_none = dlg.detect_auto()
            self.assertIsNotNone(res_none)
            self.assertEqual(res_none["detect"]["monotone"], "none")
            dlg.exclude_edit.setText("450-750")
            self.assertFalse(dlg.fit_state)
            self.assertIsNone(dlg.detect_auto())
            self.assertFalse(dlg.fit_state)
            dlg.exclude_edit.setText("500-510")
            dlg.model_combo.setCurrentIndex(dlg.model_combo.findData("spline"))
            dlg.monotone_combo.setCurrentIndex(dlg.monotone_combo.findData("increasing"))
            self.assertIsNotNone(dlg.detect_auto())
            dlg.set_kinetics_mode("high_order")
            preview = dlg.preview_corrected()
            applied = dlg.apply()
            np.testing.assert_allclose(preview, applied.data, equal_nan=True)
            self.assertEqual(app.recorded_ops[-1][2]["fit"]["model"]["kind"], "spline")
            self.assertEqual(app.recorded_ops[-1][2]["detect"]["monotone"], "increasing")
        finally:
            dlg.close()


if __name__ == "__main__":
    unittest.main()
