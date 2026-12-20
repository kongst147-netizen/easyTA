import unittest

import numpy as np
from scipy.integrate import quad

from ta_analyzer.core.kernel import json_safe
from ta_analyzer.core.kinetics import (
    FitCancelled,
    default_tail_range,
    fit_kinetics,
    preview_kinetics,
)


def _parameter(initial, *, fixed=False, lower=None, upper=None):
    return {"initial": initial, "fixed": fixed, "lower": lower, "upper": upper}


class KineticsTests(unittest.TestCase):
    def test_one_to_three_exponentials_with_missing_and_excluded_samples(self):
        times = np.geomspace(0.2, 200.0, 240)
        times = np.concatenate((times[1::2], times[::2]))
        taus = [2.0, 12.0, 65.0]
        amplitudes = [0.6, -0.35, 0.22]
        for count in range(1, 4):
            with self.subTest(count=count):
                clean = np.exp(-times[:, None] / taus[:count]) @ amplitudes[:count] + 0.04
                signal = clean.copy()
                signal[3] = np.nan
                signal[9] = 999
                result = fit_kinetics(times, signal, {
                    "components": count, "background": True,
                    "exclude_ps": [(times[9], times[9])],
                })
                self.assertTrue(result["converged"])
                self.assertEqual(result["n_points"], times.size - 2)
                np.testing.assert_allclose(
                    [row["value"] for row in result["parameters"] if row["name"].startswith("tau")],
                    taus[:count], rtol=0.01)
                np.testing.assert_allclose(result["predicted"], clean, atol=1e-8)
                np.testing.assert_allclose(
                    result["residuals"][result["mask"]],
                    signal[result["mask"]] - result["predicted"][result["mask"]])
                self.assertTrue(np.isnan(result["residuals"][[3, 9]]).all())
                self.assertEqual(result["n_free"], 2 * count + 1)
                self.assertEqual(result["aic_parameters"], 2 * count + 2)

    def test_fixed_parameters_and_bounded_amplitude(self):
        times = np.geomspace(0.1, 60, 100)
        values = -2 * np.exp(-times / 4) + 0.2
        settings = {"background": True, "params": {
            "tau1": _parameter(4, fixed=True),
            "A1": _parameter(-0.7, lower=-1, upper=0),
            "C": _parameter(0.2, fixed=True),
        }}
        result = fit_kinetics(times, values, settings, weights=np.full(times.size, 25.0))
        rows = {row["name"]: row for row in result["parameters"]}
        self.assertEqual(rows["tau1"]["value"], 4)
        self.assertEqual(rows["C"]["value"], 0.2)
        self.assertEqual(rows["A1"]["value"], -1)
        self.assertTrue(rows["A1"]["at_bound"])
        self.assertIsNone(rows["A1"]["stderr"])
        settings["params"]["A1"] = _parameter(-2, fixed=True)
        result = fit_kinetics(times, values, settings)
        self.assertEqual(result["n_free"], 0)
        np.testing.assert_allclose(result["predicted"], values)

    def test_gaussian_response_against_quadrature_and_parameter_recovery(self):
        times = np.concatenate((np.linspace(-1, 2, 100), np.geomspace(2.1, 80, 60)))
        tau, center, fwhm = 5.0, 0.12, 0.36
        sigma = fwhm / np.sqrt(8 * np.log(2))

        def response(time):
            delay = time - center
            lo, hi = max(0, delay - 12 * sigma), max(0, delay + 12 * sigma)
            return quad(lambda t: np.exp(-t / tau - ((delay - t) / sigma) ** 2 / 2),
                        lo, hi)[0] / (sigma * np.sqrt(2 * np.pi))

        values = 0.04 - 0.8 * np.array([response(time) for time in times])
        exact = {"background": True, "irf": True, "params": {
            "tau1": _parameter(tau), "A1": _parameter(-0.8), "C": _parameter(0.04),
            "t0": _parameter(center, fixed=True), "fwhm": _parameter(fwhm, fixed=True),
        }}
        np.testing.assert_allclose(preview_kinetics(times, values, exact), values, atol=1e-11)
        exact["params"] = {"t0": _parameter(0, lower=-0.3, upper=0.3),
                           "fwhm": _parameter(0.2, lower=0.03, upper=0.8)}
        result = fit_kinetics(times, values, exact)
        rows = {row["name"]: row for row in result["parameters"]}
        self.assertTrue(result["converged"])
        np.testing.assert_allclose([rows[key]["value"] for key in ("tau1", "t0", "fwhm")],
                                   [tau, center, fwhm], rtol=0.01)

    def test_narrow_irf_limit_and_absolute_weights_round_trip(self):
        times = np.array([-100, -1, 0, 0.1, 1, 10, 100])
        exact = {"irf": True, "params": {
            "tau1": _parameter(3, fixed=True), "A1": _parameter(1, fixed=True),
            "fwhm": _parameter(1e-9, fixed=True),
        }}
        expected = np.exp(-np.maximum(times, 0) / 3)
        expected[times < 0] = 0
        expected[times == 0] = 0.5
        np.testing.assert_allclose(preview_kinetics(times, expected, exact), expected, atol=1e-9)
        signal = expected + 0.001
        result = fit_kinetics(times, signal, {**exact, "absolute_weights": True},
                              weights=np.linspace(10, 50, times.size))
        self.assertEqual(result["aic_parameters"], 0)
        self.assertIsNotNone(result["aic"])
        repeated = fit_kinetics(times, signal, json_safe(result["settings"]))
        self.assertEqual(repeated["aic"], result["aic"])

    def test_free_tail_time_zero_requires_a_fixed_amplitude(self):
        times = np.linspace(2, 20, 100)
        values = -0.8 * np.exp(-(times - 1.2) / 4)
        settings = {"range_ps": [2, 20], "params": {
            "t0": {**_parameter(2, lower=0), "range_start": True},
        }}
        with self.assertRaisesRegex(ValueError, "fixed nonzero amplitude"):
            fit_kinetics(times, values, settings)
        settings["params"]["A1"] = _parameter(-0.8, fixed=True)
        result = fit_kinetics(times, values, settings)
        rows = {row["name"]: row for row in result["parameters"]}
        self.assertTrue(result["converged"])
        self.assertFalse(rows["t0"]["fixed"])
        self.assertAlmostEqual(rows["t0"]["value"], 1.2, places=6)
        self.assertTrue(result["settings"]["params"]["t0"]["range_start"])

    def test_mask_validation_cancellation_and_unidentifiable_lifetime(self):
        times = np.linspace(-1, 8, 80)
        signal = np.ones_like(times)
        with self.assertRaisesRegex(ValueError, "after time zero"):
            fit_kinetics(times, signal, {"range_ps": [-1, 8]})
        with self.assertRaises(FitCancelled):
            fit_kinetics(times, signal, {}, is_cancelled=lambda: True)
        result = fit_kinetics(times, signal, {
            "background": True,
            "params": {"A1": _parameter(0, fixed=True), "C": _parameter(1, fixed=True)},
        })
        self.assertTrue(np.all(~result["mask"][times < 0]))
        self.assertIsNone(result["parameters"][0]["stderr"])
        self.assertIn("The parameters are poorly distinguished by these samples.", result["warnings"])

    def test_default_tail_range_starts_at_peak_with_fallbacks(self):
        # Negative bleach peak with pre-zero baseline
        times = np.array([-1.0, -0.5, 0.0, 0.15, 0.35, 1.0, 5.0, 20.0])
        bleach = np.array([0.0, 0.0, -0.2, -0.6, -1.5, -1.0, -0.5, -0.1])
        self.assertEqual(default_tail_range(times, bleach), (0.35, 20.0))

        # Positive PIA peak
        pia = np.array([0.0, 0.0, 0.1, 0.4, 0.8, 1.2, 0.5, 0.2])
        self.assertEqual(default_tail_range(times, pia), (1.0, 20.0))

        # bounds windowing & min_time constraint
        self.assertEqual(default_tail_range(times, bleach, bounds=(-0.5, 5.0)), (0.35, 5.0))
        self.assertEqual(default_tail_range(times, pia, min_time=5.0), (5.0, 20.0))

        # Peak at right edge falls back to earliest finite sample
        rising = np.array([0.0, 0.2, 0.5, 0.9, 1.5])
        self.assertEqual(default_tail_range(np.array([0.0, 1.0, 2.0, 3.0, 4.0]), rising), (0.0, 4.0))

        # All-NaN values fall back to (min(t), max(t))
        all_nan = np.full_like(times, np.nan)
        self.assertEqual(default_tail_range(times, all_nan), (-1.0, 20.0))

        # analysis_runner.run_kinetics_fit defaults range_ps[0] to peak time and irf=False
        from ta_analyzer.core import analysis_runner
        from ta_analyzer.core.data import Dataset

        ds = Dataset.derived(times, np.array([500.0, 510.0]), np.vstack([bleach, bleach]), "peak_demo")
        summary, _parts = analysis_runner.run_kinetics_fit(ds, wavelength=500.0, components=1, range_ps=None, irf=False)
        self.assertFalse(summary["irf"])
        self.assertAlmostEqual(summary["range_ps"][0], 0.35)
        self.assertAlmostEqual(summary["range_ps"][1], 20.0)


if __name__ == "__main__":
    unittest.main()
