"""Regression cases for IRF, shared spin lifetimes and delay registration."""
import json
import os
import tempfile
import unittest
import numpy as np

from ta_analyzer.core import spin
from ta_analyzer.core.data import Dataset
from ta_analyzer.core.ops.difference import prepare_pair
from ta_analyzer.core.spin_models import contrast_basis, estimate_shift

PARAMS = dict(mode="circular", threshold_od=1e-5)
BASE = (-2., -.8)
WINDOW = (.02, 100.)


def channels(taus=(1.5, 18.), fwhm=0., shift=0., population=0., rows=4,
             mode="circular", offset=0., irf_zero=0.):
    from scipy.special import ndtr
    t = np.r_[np.linspace(-2, 2, 161), np.geomspace(2.05, 100, 60)]
    wl = 500.+np.arange(rows)*2
    rates = np.array(taus, float)
    # Independent reference based on the closed form ex-Gaussian integral.
    def response(rate):
        z = t-irf_zero
        if fwhm == 0:
            return np.exp(-np.maximum(z, 0.)*rate)*(z >= 0)
        sigma = fwhm/np.sqrt(8*np.log(2.))
        return np.exp(.5*(rate*sigma)**2 - z*rate)*ndtr(z/sigma-rate*sigma)
    r = 1/population if population else 0.
    total = response(r)
    k = 1 if mode == "circular" else 2
    x, y = [], []
    for j in range(rows):
        amplitudes = [.23+.07*np.sin(j), -.12+.03*np.cos(j), .072+.02*np.sin(j)]
        diff = offset*total + sum(amplitudes[i]*response(r+1/tau)
                                  for i, tau in enumerate(rates))
        x.append(-.004*(total+k*diff)/(1+k))
        y.append(-.004*(total-diff)/(1+k))
    return (Dataset.derived(t, wl, np.array(x), "co"),
            Dataset.derived(t+shift, wl, np.array(y), "cross"))


class ModelTests(unittest.TestCase):
    def test_irf_extreme_population_and_long_delays(self):
        sigma = .22 / np.sqrt(8*np.log(2))
        with np.errstate(invalid="raise", divide="raise"):
            late = contrast_basis([1000.], [18., 1000.], 0., .22, population_ps=1.)
            early = contrast_basis([0.], [1.], 0., .22, population_ps=.0001)
        # Far past the onset, both Gaussian cumulative factors are unity.
        rates = 1 / np.array([18., 1000.])
        expected = np.exp(-1000*rates + .5*sigma**2*(2*rates + rates**2))
        np.testing.assert_allclose(late[0], expected, rtol=1e-12)
        # The IRF is effectively flat over this very short population decay.
        self.assertAlmostEqual(early[0, 0], 1 / 1.0001, places=8)

    def test_noisy_shared_lifetimes_with_missing_data(self):
        for mode in ("circular", "linear"):
            with self.subTest(mode=mode):
                a, b = channels(fwhm=.22, shift=.2, population=40., rows=14, mode=mode)
                rng = np.random.default_rng(42)
                for ds, sigma in ((a, 3e-6), (b, 4e-6)):
                    ds.data += rng.normal(0, sigma, ds.data.shape)
                b.data[1, 99:117] = np.nan
                b.data[-1, :] = np.nan
                band = (500., 526.)
                lag = estimate_shift(a, b, band, (-.8, .8), .5)
                self.assertAlmostEqual(lag["shift"], .2, delta=.01)
                for shift, tolerance in ((.2, .03), (lag["shift"], .06)):
                    pair = prepare_pair(a, b, t0_b_ps=shift)
                    series = spin.fit_spectral(pair, dict(PARAMS, mode=mode), band, BASE,
                                               (-.1, 100.), components=2, fwhm=.22,
                                               population_ps=40.)
                    self.assertEqual(series["excluded"], [526.])
                    fit = series["results"][0]
                    self.assertTrue(fit["weighted"])
                    np.testing.assert_allclose(fit["taus"], [1.5, 18.], rtol=tolerance)

    def test_irf_and_double(self):
        pair = prepare_pair(*channels(fwhm=.22, population=8., offset=.03, irf_zero=.07))
        tr = spin.analyze_trace(pair, PARAMS, (500., 500.), BASE)
        f = spin.fit_joint(tr, (-.12, 100), fwhm=.22, irf_zero=.07,
                           population_ps=8., components=2, offset=True)
        np.testing.assert_allclose(f["taus"], [1.5, 18.], rtol=1e-5)
        np.testing.assert_allclose(f["amplitudes"], [.23, -.09], atol=1e-6)
        self.assertAlmostEqual(f["offset"], .03, places=6)
        # A constant contrast stays constant at onset if both channels are convolved.
        self.assertAlmostEqual(contrast_basis(np.array([0.]), [1e10], 0., .5)[0, 0],
                               1., places=7)

    def test_shared_sparse_three(self):
        pair = prepare_pair(*channels(taus=(.25, 3., 38.), rows=10, mode="linear"))
        pair["data_b"][0, :] = np.nan
        pair["data_b"][1, 93:100] = np.nan
        series = spin.fit_spectral(pair, dict(PARAMS, mode="linear"), (500, 520), BASE,
                                   WINDOW, components=3)
        self.assertEqual(series["excluded"], [500.])
        for f in series["results"]:
            np.testing.assert_allclose(f["taus"], [.25, 3., 38.], rtol=.001)
        self.assertTrue(np.isnan(series["results"][0]["residual"][95]))

    def test_independent_and_export(self):
        a, b = channels(taus=(2.,))
        c, d = channels(taus=(15.,))
        a.data[1], b.data[1] = c.data[1], d.data[1]
        pair = prepare_pair(a, b)
        series = spin.fit_spectral(pair, PARAMS, (500, 502), BASE, WINDOW, independent=True)
        np.testing.assert_allclose([f["tau"] for f in series["results"]], [2., 15.])
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "export.csv")
            spin.write_trace(path, series["traces"][0], None, {}, series=series)
            with open(path, encoding="utf-8-sig") as stream:
                self.assertEqual(len(json.loads(stream.readline()[2:])["rows"]), 2)
                self.assertIn("wavelength_nm,delay_ps", stream.readline())
                self.assertEqual(len(stream.readlines()), 2*a.times.size)
        with self.assertRaises(InterruptedError):
            spin.fit_spectral(pair, PARAMS, (500, 502), BASE, WINDOW, cancelled=lambda: True)

    def test_auto_lag(self):
        for shift in (.186, -.21):
            a, b = channels(fwhm=.18, shift=shift)
            b.data = 1.6*a.data + .02
            result = estimate_shift(a, b, (500, 506), (-.8, .8), .5)
            self.assertAlmostEqual(result["shift"], shift, places=4)
            self.assertGreater(result["score"], .99)
        b.data[:] = 1.
        with self.assertRaises(ValueError):
            estimate_shift(a, b, (500, 506))
        with self.assertRaises(ValueError):
            estimate_shift(a, a, (500, 506), (20, 20.1))

    def test_alignment_uses_common_wavelengths(self):
        a, b = channels(fwhm=.18, shift=.2)
        b.data[:] = a.data
        b.data[1:] = np.nan
        # A strong delayed feature outside B's usable range must not drive T0.
        a.data[1:] = 10 * np.roll(a.data[0], 12)
        result = estimate_shift(a, b, (500, 506), (-.8, .8), .5)
        self.assertAlmostEqual(result["shift"], .2, places=4)
        a.data[0] = np.nan
        with self.assertRaisesRegex(ValueError, "registration"):
            estimate_shift(a, b, (500, 506), (-.8, .8), .5)

    def test_reject_invalid(self):
        pair = prepare_pair(*channels())
        tr = spin.analyze_trace(pair, PARAMS, (500., 500.), BASE)
        for kwargs in [dict(components=4), dict(fwhm=-.4),
                       dict(components=2, initial=[1., 1.])]:
            with self.assertRaises(ValueError):
                spin.fit_joint(tr, WINDOW, **kwargs)
        with self.assertRaises(ValueError):
            spin.fit_spectral(pair, PARAMS, (500, 501), BASE, WINDOW)
