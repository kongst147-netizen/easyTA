import unittest

import numpy as np
from scipy.stats import exponnorm

from ta_analyzer.core.global_kinetics import fit_global_kinetics
from ta_analyzer.core.kinetics import FitCancelled, fit_kinetics


def lifetimes(result):
    return [row for row in result["parameters"] if row["name"].startswith("tau")]


class GlobalKineticsTests(unittest.TestCase):
    def test_recovers_shared_lifetimes_and_signed_spectra_with_masked_data(self):
        times = np.geomspace(0.12, 180.0, 100)
        wavelengths = np.array([480, 510, 550, 590, 640, 700])
        taus = np.array([2.5, 29.0])
        dads = np.array([[0.6, 1.0, 0.4, -0.4, -0.7, -0.1],
                         [-0.3, -0.4, 0.4, 1.1, 1.0, 0.2]])
        background = np.linspace(-0.1, 0.1, wavelengths.size)
        clean = dads.T @ np.exp(-times / taus[:, None]) + background[:, None]
        values = clean.copy()
        expected_mask = np.ones_like(values, dtype=bool)
        expected_mask[[0, 3]] = False
        expected_mask[:, [0, 14]] = False
        expected_mask[2, [3, 11]] = False
        values[~expected_mask] = 999.0
        values[2, [3, 11]] = np.nan
        result = fit_global_kinetics(times, wavelengths, values, {
            "components": 2, "background": True, "range_nm": [500, 700],
            "range_ps": [times[1], times[-1]],
            "exclude_nm": [[590, 590]], "exclude_ps": [[times[14], times[14]]],
            "params": {"tau1": {"initial": 40.0}, "tau2": {"initial": 1.0}},
        })

        self.assertTrue(result["converged"])
        np.testing.assert_array_equal(result["mask"], expected_mask)
        self.assertEqual(result["n_points"], np.count_nonzero(expected_mask))
        self.assertEqual(result["n_free"], 2 + 4 * 3)
        np.testing.assert_allclose([row["value"] for row in lifetimes(result)], taus, rtol=1e-5)
        used = np.flatnonzero(expected_mask.any(axis=1))
        np.testing.assert_allclose(result["dads"][:, used], dads[:, used], atol=1e-6)
        np.testing.assert_allclose(result["background_spectrum"][used], background[used], atol=1e-6)
        np.testing.assert_allclose(result["predicted"][expected_mask], clean[expected_mask], atol=1e-6)
        self.assertTrue(np.isnan(result["residuals"][~expected_mask]).all())

    def test_single_wavelength_matches_weighted_single_trace_with_fixed_irf(self):
        times = np.concatenate((np.linspace(-1.0, 1.5, 56), np.geomspace(1.6, 48.0, 47)))
        tau, t0, fwhm = 3.7, 0.13, 0.35
        sigma = fwhm / np.sqrt(8 * np.log(2))
        values = 0.05 - 0.7 * tau * exponnorm.pdf(times, tau / sigma, loc=t0, scale=sigma)
        values += 0.001 * np.sin(0.8 * np.arange(times.size))
        weights = np.linspace(20, 90, times.size)
        settings = {"components": 1, "background": True, "irf": True, "absolute_weights": True,
                    "params": {"t0": {"initial": t0, "fixed": True},
                               "fwhm": {"initial": fwhm, "fixed": True}}}
        single = fit_kinetics(times, values, settings, weights=weights)
        result = fit_global_kinetics(times, [550.0], values[None, :], settings, weights=weights[None, :])

        self.assertTrue(result["converged"])
        self.assertAlmostEqual(lifetimes(result)[0]["value"], tau, delta=0.03)
        self.assertAlmostEqual(lifetimes(result)[0]["value"], lifetimes(single)[0]["value"], places=5)
        self.assertAlmostEqual(lifetimes(result)[0]["stderr"], lifetimes(single)[0]["stderr"], places=3)
        np.testing.assert_allclose(result["predicted"][0], single["predicted"], atol=1e-7)
        np.testing.assert_array_equal(result["mask"][0], single["mask"])
        self.assertAlmostEqual(result["aic"], single["aic"], places=6)
        self.assertAlmostEqual(result["bic"], single["bic"], places=6)

    def test_models_share_samples_and_count_local_linear_parameters(self):
        times = np.geomspace(0.15, 70.0, 45)
        wavelengths = [500.0, 550.0, 600.0]
        values = (np.array([[0.4], [-0.3], [0.8]]) * np.exp(-times / 4.0)
                  + np.array([[0.6], [0.3], [-0.2]]) * np.exp(-times / 18.0))
        values[:, 7] = np.nan
        values[2, 9] = np.nan
        weights = np.broadcast_to(np.linspace(5, 10, times.size), values.shape)
        for count in (1, 2, 3):
            with self.subTest(count=count):
                params = {f"tau{i}": {"initial": tau, "fixed": True}
                          for i, tau in enumerate((4.0, 18.0, 39.0)[:count], 1)}
                result = fit_global_kinetics(times, wavelengths, values, {
                    "components": count, "params": params, "absolute_weights": True,
                }, weights=weights)
                mask = np.isfinite(values)
                np.testing.assert_array_equal(result["mask"], mask)
                n_free = len(wavelengths) * count
                self.assertEqual(result["n_free"], n_free)
                rss = np.sum(weights[mask] * result["residuals"][mask] ** 2)
                deviance = rss + mask.sum() * np.log(2 * np.pi) - np.log(weights[mask]).sum()
                self.assertAlmostEqual(result["aic"], deviance + 2 * n_free)
                self.assertAlmostEqual(result["bic"], deviance + np.log(mask.sum()) * n_free)

    def test_unidentifiable_lifetime_and_cancellation(self):
        times = np.linspace(0.0, 20.0, 41)
        wavelengths = [500.0, 625.0]
        values = np.broadcast_to([[1.0], [-0.5]], (2, times.size))
        result = fit_global_kinetics(times, wavelengths, values, {"background": True})
        self.assertIsNone(lifetimes(result)[0]["stderr"])
        self.assertTrue(result["warnings"])
        with self.assertRaises(FitCancelled):
            fit_global_kinetics(times, wavelengths, values, {}, is_cancelled=lambda: True)


if __name__ == "__main__":
    unittest.main()
