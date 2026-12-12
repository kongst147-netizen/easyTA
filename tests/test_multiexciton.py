"""Independent references for multiexciton analysis."""
import csv
import json
import os
import tempfile
import unittest
import numpy as np
from scipy.linalg import expm
from scipy.special import ndtr
from scipy.stats import poisson

from ta_analyzer.core import multiexciton as mx, power

BAND = (500., 504.)
WINDOW = (0., 1600.)
TAIL = (1100., 1600.)
BEAM = power.beam_factors(510, 1000, 200)
SIGMA = 1.e-14


def inputs(cascade=False, fwhm=0., zero=0.):
    t = np.r_[np.linspace(-.5, 1., 31), np.geomspace(1.1, 1600., 120)]
    wl = np.array([500., 502., 504.])
    p = np.array([1., 3., 6., 10., 15.])
    x = np.exp(-np.maximum(t, 0)/1200)
    x[t < 0] = 0.
    if cascade:
        rates = 1/np.array([1200., 94., 18.])
        ladder = np.diag(-rates)+np.diag(rates[1:], 1)
        operators = np.stack([expm(ladder*v) if v >= 0 else np.zeros((3, 3)) for v in t])
        spectra = .001*np.array([[-1., -2., -1.], [-3., -3.7, -1.4], [-6., -5., .85]])
    else:
        if fwhm:
            s = fwhm/np.sqrt(8*np.log(2))
            fast = np.exp(.5*(s/5)**2-(t-zero)/5)*ndtr((t-zero)/s-s/5)
        else:
            fast = np.exp(-np.maximum(t, 0)/25)
            fast[t < 0] = 0.
    rows = []
    for v in p:
        if cascade:
            mu = v*BEAM["photons_cm2"]*SIGMA
            init = np.r_[poisson.pmf([1, 2], mu), poisson.sf(2, mu)]
            data = ((operators @ init) @ spectra).T
        else:
            data = np.tile(-.001*v*x - .00001*v*(v-1)*fast, (3, 1))
        rows.append((float(v), 0., (wl, t, data)))
    return rows


class MXTests(unittest.TestCase):
    def test_single_and_shared(self):
        series = mx.collect(inputs(), BAND)
        for target in (None, 3):
            fit = mx.difference(series, (1, 500), TAIL, target=target)
            self.assertAlmostEqual(fit["summary"]["tau_xx"], 25., places=6)
            for row in fit["summary"]["rows"]:
                self.assertAlmostEqual(row["scale"], row["power_uW"])
                self.assertAlmostEqual(row["tau_ps"], 25., places=6)
        irf = mx.collect(inputs(fwhm=.2, zero=.1), BAND)
        fit = mx.difference(irf, (-.2, 200), TAIL, zero=.1, fwhm=.2)
        self.assertAlmostEqual(fit["summary"]["tau_xx"], 5., places=6)

    def test_selected_powers_define_delay_grid(self):
        rows = inputs()
        wl, t, y = rows[0][2]
        rows[0] = (1., 0., (wl, t[:12], y[:, :12]))
        rows[2][2][2][:] = 2 * rows[1][2][2]
        settings = dict(mode="single", reference=3., target=10., window=(1, 500), tail=TAIL)
        result = mx.analyze(rows, BAND, settings)
        self.assertEqual(result["summary"]["repeats"], {"3.0": 1, "10.0": 1})
        self.assertAlmostEqual(result["summary"]["tau_xx"], 25., places=6)
        settings.update(mode="shared")
        shared = mx.analyze(rows, BAND, settings)
        self.assertIsNone(shared["summary"]["rows"][0]["tau_ps"])
        self.assertAlmostEqual(shared["summary"]["tau_xx"], 25., places=6)

    def test_nonuniform_missing_and_replicates(self):
        items = inputs()
        wl, t, y = items[1][2]
        y[:, 53] = np.nan
        items[1] = (3., .25, (wl, t+.25, y))
        items.append(items[-1])
        series = mx.collect(items, BAND)
        self.assertEqual(series["repeats"][-1], 2)
        fit = mx.difference(series, (1, 500), TAIL)
        self.assertAlmostEqual(fit["summary"]["tau_xx"], 25., places=6)
        self.assertTrue(np.isnan(fit["residual"][0, 53]))

    def test_ladder_against_matrix_exponential(self):
        rates = 1/np.array([2000., 125., 30., 9., 2.])
        op = np.diag(-rates)+np.diag(rates[1:], 1)
        t = np.array([-1., 0., 5., 60., 500.])
        init = np.eye(5)
        pop = mx.populations(t, init, 1/rates)
        self.assertTrue(np.all(pop[:, 0] == 0))
        for i, v in enumerate(t[1:], 1):
            np.testing.assert_allclose(pop[:, i], expm(op*v).T, atol=1e-12)

    def test_cascade_global_spectra_and_cross_section(self):
        items = inputs(True)
        items[1][2][2][0, 50] = np.nan
        series = mx.collect(items, BAND, spectral=True)
        for refine in (False, True):
            fit = mx.cascade(series, WINDOW, BEAM, .85*SIGMA if refine else SIGMA,
                             [900., 60., 12.], refine=refine)
            info = fit["summary"]
            np.testing.assert_allclose(info["taus"], [1200., 94., 18.], rtol=1e-5)
            self.assertAlmostEqual(info["sigma_cm2"]/SIGMA, 1., places=5)
            np.testing.assert_allclose(fit["spectra"][1], [-.003, -.0037, -.0014], atol=1e-10)
            self.assertTrue(np.isnan(fit["residual"][1, :, 0]).any())
        self.check_csv(fit, "pop_XXX")

    def test_gaussian_beam_and_irf(self):
        from scipy.integrate import quad
        initial, tail = mx.initial_populations([.8], 3, 1.)
        for j in (1, 2):
            self.assertAlmostEqual(initial[0, j-1], quad(lambda u: poisson.pmf(j, .8*u), 0., 1.)[0])
        self.assertAlmostEqual(tail[0], quad(lambda u: poisson.sf(3, .8*u), 0., 1.)[0])
        t = np.array([-.1, 0., .1, 1., 5.])
        result = mx.populations(t, np.array([[0., 1.]]), [10., 1.], .1, .2)
        s = .2/np.sqrt(8*np.log(2))
        for i, delay in enumerate(t):
            convolution = quad(lambda v: (np.exp(-v/10)-np.exp(-v))/.9 *
                               np.exp(-.5*((delay-.1-v)/s)**2)/(s*np.sqrt(2*np.pi)),
                               0., 10., points=[max(0., delay-.1)])[0]
            self.assertAlmostEqual(result[0, i, 0], convolution, places=8)

    def check_csv(self, result, label):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "mx.csv")
            mx.write_csv(path, result, result["summary"])
            with open(path, encoding="utf-8-sig") as stream:
                self.assertGreater(json.loads(stream.readline()[2:])["tau_xx"], 0)
                rows = csv.DictReader(stream)
                self.assertIn(label, rows.fieldnames)
                self.assertEqual(len(list(rows)), result["signal"].size)

    def test_auger_and_limits(self):
        self.assertIsNone(mx.auger(100))
        self.assertEqual(mx.auger(100, qy=.5)["tau_ps"], 200)
        self.assertAlmostEqual(mx.auger(100, radiative_ps=200, other_rate=.001)["tau_ps"], 250)
        for kwargs in (dict(qy=-1), dict(qy=1), dict(qy=.5, radiative_ps=300),
                       dict(qy=.5, other_rate=.006), dict(radiative_ps=100)):
            with self.assertRaisesRegex(ValueError, "branch"):
                mx.auger(100, **kwargs)
        series = mx.collect(inputs(), BAND)
        with self.assertRaisesRegex(ValueError, "tail"):
            mx.difference(series, (0, 500), (200, 800))
        with self.assertRaisesRegex(ValueError, "order"):
            mx.cascade(series, WINDOW, BEAM, 1e-13, [1000., 50.])
        with self.assertRaises(InterruptedError):
            mx.cascade(series, WINDOW, BEAM, SIGMA, [1000., 50., 10.], cancel=lambda: True)
        self.check_csv(mx.difference(series, (0, 500), TAIL), "scaled_reference_OD")
