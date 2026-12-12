"""Power analysis tests with analytic reference curves, in OD, µW and ps."""
import unittest
import numpy as np

from ta_analyzer.core import power
from ta_analyzer.core.data import Dataset


class PowerTests(unittest.TestCase):
    def test_power_and_repeats(self):
        for name, value in [("sample_510nm_20μW.csv", 20), ("1.25 mW.UFS", 1250),
                            ("r_10uW_rep2.csv", 10), ("r_10µW.csv", 10),
                            ("0.01mW_run1.csv", 10), ("500nW.csv", .5),
                            ("1mW_2mW.csv", None), ("trial3.csv", None),
                            ("1MW.csv", None)]:
            self.assertEqual(power.read_power(name), value)
        rows = [dict(power_uW=x, signal=y, include=ok, visible=False)
                for x, y, ok in [(20, 1, True), (10, -1, True), (10, -3, True),
                                 (10, 100, False), (None, 2, True)]]
        a, b = power.group(rows)
        self.assertEqual((a["mean"], a["n"], b["sd"]), (-2, 2, None))
        self.assertAlmostEqual(a["sd"], np.sqrt(2))
        self.assertEqual(power.group(rows, (10, 15)), [a])
        self.assertEqual(power.read_power("0.25 mW", entry=True), 250)
        for bad in ("-1 mW", "1-5 uW", "abc12mW", "1e-3mW"):
            self.assertIsNone(power.read_power(bad, entry=True))
        self.assertIsNone(power.read_power("sample_1-5uW.csv"))

    def test_windows_background_chirp_t0(self):
        ds = Dataset.derived(np.array([3., 2., 1., 0., -1., -2.]),
                             np.array([504., 501., 500.]),
                             np.array([[8., 6., 4., 2., 2., 2.],
                                       [9., 7., 5., 3., 3., 3.],
                                       [2., 2., 2., 2., 2., 2.]]), "first.csv")
        old = ds.data.copy()
        prepared = power.prepare(ds, [-2., -1.], [1., 0., 0.])
        result = power.extract(prepared, (500, 504), (0, 0), "area", shift=1.)
        self.assertEqual(result["signal"], 14.)
        self.assertEqual(result["count"], 3)
        self.assertTrue(np.isnan(result["trace"][-1]))
        self.assertEqual(power.extract(prepared, (500, 504), (0, 1),
                                       "peak", bleach=True)["signal"], -3.)
        np.testing.assert_array_equal(ds.data, old)
        with self.assertRaisesRegex(ValueError, "coverage"):
            power.extract(prepared, (499, 501), (0, 0))
        with self.assertRaisesRegex(ValueError, "empty"):
            power.extract(prepared, (500, 501), (3, 3))
        with self.assertRaisesRegex(ValueError, "area"):
            power.extract(prepared, (500, 500), (0, 0), "area")

    def test_chopper_and_probabilities(self):
        before = power.beam_factors(510, 1000, 200, duty=.5)
        after = power.beam_factors(510, 1000, 200, duty=.5, after=True)
        a = power.densities(20, before, 1e-14)
        self.assertEqual(a, power.densities(10, after, 1e-14))
        self.assertAlmostEqual(a["pulse_nJ"], 20)
        self.assertAlmostEqual(a["fluence_uJ_cm2"], 2*.02/(np.pi*.02**2))
        self.assertAlmostEqual(a["p0"]+a["p1"]+a["p_ge2"], 1)
        self.assertAlmostEqual(a["p2"], a["mean_N"]**2*np.exp(-a["mean_N"])/2)
        with self.assertRaises(ValueError):
            power.beam_factors(510, 1000, 0)
        with self.assertRaises(ValueError):
            power.beam_factors(510, 1000, 200, "probe")
        with self.assertRaises(ValueError):
            power.beam_factors(510, 1000, 200, duty=0, after=True)

    def test_spatial_average(self):
        from scipy.integrate import quad
        for ratio in (.01, .5, 1., 4., 100.):
            for mu in (.0001, .5, 10., 80.):
                ref = quad(lambda x: np.exp(-x)*(-np.expm1(-mu*np.exp(-x/ratio))),
                           0, 40, epsabs=1e-13)[0]
                self.assertAlmostEqual(float(power.excitation(mu, ratio)), ref, places=9)
                q0, q1, q2, qmulti = power.excitation(mu, ratio, True)
                self.assertAlmostEqual(q0+q1+qmulti, 1., places=10)
                self.assertLessEqual(q2, qmulti+1e-13)

    def test_recover_saturation_and_sigma(self):
        p = np.geomspace(.1, 150, 20)
        for mode in ("uniform", "center", "probe"):
            beam = power.beam_factors(510, 1000, 200, mode, 200)
            mu = 2e-14*p*beam["photons_cm2"]
            # Equal radii give a uniform distribution of local fluence on [0,F0].
            y = -.004*(1+np.expm1(-mu)/mu if mode == "probe" else -np.expm1(-mu))
            fit = power.fit_groups([dict(power_uW=x, mean=v) for x, v in zip(p, y)],
                                   "poisson", beam)
            np.testing.assert_allclose(fit["params"], [-.004, 2e-14], rtol=1e-6)
            np.testing.assert_allclose(power.predict(p, fit), y, atol=1e-10)

    def test_models_and_unresolved(self):
        p = np.array([0., 1., 2., 4., 8., 16., 32.])
        for model, y, ref in [("linear", -.02*p+.1, [-.02, .1]),
                              ("power", .2*p**.7, [.2, .7]),
                              ("saturation", -.5*(1-np.exp(-p/5)), [-.5, 5.])]:
            fit = power.fit_groups([dict(power_uW=x, mean=v) for x, v in zip(p, y)], model)
            np.testing.assert_allclose(fit["params"], ref, rtol=1e-6)
            self.assertLess(fit["rms"], 1e-9)
        with self.assertRaisesRegex(ValueError, "weak"):
            power.fit_groups([dict(power_uW=x, mean=x) for x in p], "saturation")
        with self.assertRaisesRegex(ValueError, "points"):
            power.fit_groups([], "power")
