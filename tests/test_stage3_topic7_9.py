# -*- coding: utf-8 -*-
"""Stage 3 regression tests for Topic 7.1, Topic 7.2, and Topic 9."""
import csv
import json
import os
import tempfile
import unittest
from unittest import mock

import numpy as np

from ta_analyzer.core.data import Dataset, write_dataset_csv
from ta_analyzer.core.global_kinetics import (
    compute_sequential_view,
    compute_svd_preview,
    dads_to_eads,
    fit_global_kinetics,
    input_matrix_sha256,
    reconstruct_global_fit,
    sequential_concentrations,
)
from ta_analyzer.core.kernel import json_safe
from ta_analyzer.core.kinetics import compute_average_lifetimes, fit_kinetics
from ta_analyzer.io import prefs as prefs_mod
from ta_analyzer.ui_qt import origin_export

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SYNTHETIC_CSV = os.path.join(ROOT_DIR, "examples", "synthetic-ta.csv")

_MPL_AVAILABLE = False
_MPL_SKIP_REASON = "Matplotlib export unavailable"
export_figs = None
try:
    from ta_analyzer.ui_qt import export_figs as _export_figs

    export_figs = _export_figs
    _MPL_AVAILABLE = True
except Exception as _exc:  # pragma: no cover
    _MPL_SKIP_REASON = f"Matplotlib export unavailable: {_exc}"

_QT_AVAILABLE = False
_QT_SKIP_REASON = "PySide6.QtWidgets is unavailable"
try:
    from PySide6 import QtCore, QtWidgets  # noqa: F401

    _QT_AVAILABLE = True
except Exception as _exc:  # pragma: no cover
    _QT_SKIP_REASON = f"PySide6 unavailable: {_exc}"


def _pump_until(qapp, predicate, timeout_ms=10000):
    timer = QtCore.QElapsedTimer()
    timer.start()
    while not predicate():
        qapp.processEvents()
        if timer.elapsed() > timeout_ms:
            return False
        QtCore.QThread.msleep(10)
    return True


def _sequential_species_populations(times, taus, t0=0.0, fwhm=None):
    """Exact reference sequential population profiles S1 -> S2 -> ... -> GS."""
    return sequential_concentrations(times, taus, t0=t0, fwhm=fwhm, include_infinite=False)


class Topic71AverageLifetimeTests(unittest.TestCase):
    def test_two_and_three_exp_average_lifetimes_and_propagated_stderr(self):
        times = np.geomspace(0.2, 200.0, 220)
        taus = np.array([2.5, 18.0, 75.0])
        amps = np.array([0.55, 0.30, 0.15])
        clean = np.exp(-times[:, None] / taus) @ amps + 0.02
        rng = np.random.default_rng(42)
        noisy = clean + rng.normal(0.0, 1e-3, size=times.shape)

        res = fit_kinetics(times, noisy, {"components": 3, "background": True})
        self.assertTrue(res["converged"])
        avg = res["average_lifetimes"]
        self.assertIsNotNone(avg)

        p_by_name = {p["name"]: p["value"] for p in res["parameters"]}
        fit_taus = np.array([p_by_name["tau1"], p_by_name["tau2"], p_by_name["tau3"]])
        fit_amps = np.array([p_by_name["A1"], p_by_name["A2"], p_by_name["A3"]])
        expected_amp = np.sum(fit_amps * fit_taus) / np.sum(fit_amps)
        expected_int = np.sum(fit_amps * fit_taus ** 2) / np.sum(fit_amps * fit_taus)
        self.assertAlmostEqual(avg["amplitude_weighted_ps"], expected_amp, places=10)
        self.assertAlmostEqual(avg["intensity_weighted_ps"], expected_int, places=10)
        self.assertIsNotNone(avg["amplitude_weighted_stderr_ps"])
        self.assertIsNotNone(avg["intensity_weighted_stderr_ps"])
        self.assertGreater(avg["amplitude_weighted_stderr_ps"], 0.0)
        self.assertGreater(avg["intensity_weighted_stderr_ps"], 0.0)

        # Verify propagated stderr matches Monte Carlo standard deviation closely
        mc_amp, mc_int = [], []
        for _ in range(40):
            sample = clean + rng.normal(0.0, 1e-3, size=times.shape)
            r_mc = fit_kinetics(times, sample, {"components": 3, "background": True})
            if r_mc["converged"] and r_mc["average_lifetimes"] is not None:
                mc_amp.append(r_mc["average_lifetimes"]["amplitude_weighted_ps"])
                mc_int.append(r_mc["average_lifetimes"]["intensity_weighted_ps"])
        self.assertGreater(len(mc_amp), 30)
        self.assertAlmostEqual(
            avg["amplitude_weighted_stderr_ps"],
            float(np.std(mc_amp, ddof=1)),
            delta=0.6 * float(np.std(mc_amp, ddof=1)) + 0.05,
        )
        self.assertAlmostEqual(
            avg["intensity_weighted_stderr_ps"],
            float(np.std(mc_int, ddof=1)),
            delta=0.6 * float(np.std(mc_int, ddof=1)) + 0.2,
        )

        # All-negative amplitudes (e.g. GSB) also yield positive average lifetimes
        neg_res = fit_kinetics(times, -clean, {"components": 2, "background": True})
        self.assertIsNotNone(neg_res["average_lifetimes"])
        self.assertGreater(neg_res["average_lifetimes"]["amplitude_weighted_ps"], 0.0)

    def test_average_lifetime_guards_single_mixed_sign_and_bounds(self):
        times = np.geomspace(0.2, 150.0, 120)
        # Single component -> None
        res1 = fit_kinetics(times, 0.8 * np.exp(-times / 5.0), {"components": 1})
        self.assertIsNone(res1["average_lifetimes"])

        # Mixed-sign amplitudes (rise + decay) -> None
        mixed = -0.5 * np.exp(-times / 1.5) + 0.8 * np.exp(-times / 20.0)
        res_mix = fit_kinetics(times, mixed, {"components": 2})
        self.assertTrue(res_mix["converged"])
        self.assertIsNone(res_mix["average_lifetimes"])

        # Non-converged -> None
        self.assertIsNone(compute_average_lifetimes(
            [{"name": "tau1", "value": 2.0}, {"name": "A1", "value": 0.5},
             {"name": "tau2", "value": 10.0}, {"name": "A2", "value": 0.5}],
            converged=False,
        ))

        # Parameter at active bound -> value defined, stderr None
        sig2 = 0.6 * np.exp(-times / 3.0) + 0.4 * np.exp(-times / 20.0)
        res_bound = fit_kinetics(times, sig2, {
            "components": 2,
            "params": {"tau1": {"initial": 3.0, "lower": 3.0, "upper": 5.0}},
        })
        avg_bound = res_bound["average_lifetimes"]
        self.assertIsNotNone(avg_bound)
        self.assertIsNone(avg_bound["amplitude_weighted_stderr_ps"])
        self.assertIsNone(avg_bound["intensity_weighted_stderr_ps"])


class Topic72SequentialAndSvdTests(unittest.TestCase):
    def test_sequential_eads_recovery_exact_and_noisy_with_irf(self):
        times = np.concatenate((np.linspace(-1.0, 1.5, 45), np.geomspace(1.6, 120.0, 75)))
        wavelengths = np.linspace(480.0, 680.0, 21)
        taus = np.array([1.2, 8.5, 45.0])
        t0, fwhm = 0.15, 0.28

        # Construct distinct ground-truth species spectra (S1 -> S2 -> S3 -> GS)
        eps1 = np.exp(-((wavelengths - 520.0) / 28.0) ** 2) - 0.35 * np.exp(-((wavelengths - 610.0) / 35.0) ** 2)
        eps2 = 0.8 * np.exp(-((wavelengths - 560.0) / 32.0) ** 2) + 0.25 * np.exp(-((wavelengths - 640.0) / 25.0) ** 2)
        eps3 = -0.6 * np.exp(-((wavelengths - 510.0) / 24.0) ** 2) + 0.9 * np.exp(-((wavelengths - 600.0) / 30.0) ** 2)
        true_eads = np.vstack((eps1, eps2, eps3))

        conc_gs = sequential_concentrations(times, taus, t0=t0, fwhm=fwhm, include_infinite=False)
        conc_all = sequential_concentrations(times, taus, t0=t0, fwhm=fwhm, include_infinite=True)
        # Sum of all species populations (including S_inf) equals H_irf(t)
        from scipy.special import ndtr
        sigma = fwhm / (2.0 * np.sqrt(2.0 * np.log(2.0)))
        np.testing.assert_allclose(np.sum(conc_all, axis=0), ndtr((times - t0) / sigma), atol=1e-12)

        clean_matrix = true_eads.T @ conc_gs
        settings = {
            "components": 3,
            "background": False,
            "irf": True,
            "params": {
                "t0": {"initial": t0, "fixed": True},
                "fwhm": {"initial": fwhm, "fixed": True},
            },
        }
        exact_fit = fit_global_kinetics(times, wavelengths, clean_matrix, settings)
        self.assertTrue(exact_fit["converged"])
        seq_exact = compute_sequential_view(times, exact_fit, exact_fit["settings"])
        self.assertTrue(seq_exact["available"])
        np.testing.assert_allclose(seq_exact["eads"], true_eads, atol=1e-8)
        self.assertIsNone(seq_exact["constant_offset"])
        # Identity: EADS_1 == sum(DADS_j)
        np.testing.assert_allclose(seq_exact["eads"][0], np.sum(exact_fit["dads"], axis=0), atol=1e-12)
        np.testing.assert_allclose(seq_exact["eads"].T @ seq_exact["concentrations"], exact_fit["predicted"], atol=1e-12)

        # With realistic measurement noise -> < 1% relative error against true species spectra
        rng = np.random.default_rng(7)
        noisy_matrix = clean_matrix + rng.normal(0.0, 5e-4, size=clean_matrix.shape)
        noisy_fit = fit_global_kinetics(times, wavelengths, noisy_matrix, settings)
        self.assertTrue(noisy_fit["converged"])
        seq_noisy = compute_sequential_view(times, noisy_fit, noisy_fit["settings"])
        self.assertTrue(seq_noisy["available"])
        rel_err = np.linalg.norm(seq_noisy["eads"] - true_eads) / np.linalg.norm(true_eads)
        self.assertLess(rel_err, 0.01)

    def test_sequential_eads_with_nonzero_background_reconstructs_predicted_at_all_times(self):
        times = np.concatenate((np.linspace(-0.8, 1.2, 25), np.geomspace(1.3, 60.0, 45)))
        wavelengths = np.linspace(490.0, 610.0, 9)
        taus = np.array([2.5, 16.0])
        t0, fwhm = 0.1, 0.3
        eps1 = np.linspace(1.0, 0.2, wavelengths.size)
        eps2 = np.linspace(-0.4, 0.8, wavelengths.size)
        bg = np.linspace(0.15, -0.1, wavelengths.size)
        conc = sequential_concentrations(times, taus, t0=t0, fwhm=fwhm, include_infinite=False)
        matrix = np.vstack((eps1, eps2)).T @ conc + bg[:, None]

        fit = fit_global_kinetics(times, wavelengths, matrix, {
            "components": 2,
            "background": True,
            "irf": True,
            "params": {"t0": {"initial": t0, "fixed": True}, "fwhm": {"initial": fwhm, "fixed": True}},
        })
        self.assertTrue(fit["converged"])
        seq = compute_sequential_view(times, fit, fit["settings"])
        self.assertTrue(seq["available"])
        np.testing.assert_allclose(seq["eads"][0], eps1, atol=1e-7)
        np.testing.assert_allclose(seq["eads"][1], eps2, atol=1e-7)
        np.testing.assert_allclose(seq["constant_offset"], bg, atol=1e-8)
        reconstructed = seq["eads"].T @ seq["concentrations"] + seq["constant_offset"][:, None]
        np.testing.assert_allclose(reconstructed, fit["predicted"], atol=1e-12)

    def test_eads_degeneracy_guard_and_nan_preservation(self):
        dads = np.array([[1.0, np.nan, 0.5], [0.2, np.nan, -0.3]])
        with self.assertRaisesRegex(ValueError, "too close"):
            dads_to_eads([5.0, 5.02], dads)
        out = dads_to_eads([2.0, 10.0], dads)
        self.assertTrue(np.all(np.isnan(out["eads"][:, 1])))
        np.testing.assert_allclose(out["eads"][0, [0, 2]], np.sum(dads[:, [0, 2]], axis=0), atol=1e-12)

    def test_compute_svd_preview_rank_and_missing_imputation(self):
        times = np.linspace(0.0, 50.0, 40)
        wl = np.linspace(450.0, 650.0, 25)
        u1 = np.exp(-((wl - 510.0) / 25.0) ** 2)
        u2 = np.exp(-((wl - 590.0) / 30.0) ** 2)
        v1 = np.exp(-times / 4.0)
        v2 = np.exp(-times / 22.0)
        mat = np.outer(u1, v1) + np.outer(u2, v2)

        svd_clean = compute_svd_preview(times, wl, mat, max_components=6)
        self.assertFalse(svd_clean["had_missing"])
        self.assertEqual(svd_clean["imputed_points"], 0)
        self.assertEqual(svd_clean["numerical_rank"], 2)
        self.assertEqual(svd_clean["singular_values"].size, 6)
        self.assertGreater(svd_clean["singular_values"][1], 100.0 * svd_clean["singular_values"][2])
        self.assertGreater(svd_clean["cumulative_variance_ratio"][1], 0.9999)

        mat_nan = mat.copy()
        mat_nan[5, 10] = np.nan
        mat_nan[12, 20] = np.nan
        svd_nan = compute_svd_preview(
            times, wl, mat_nan,
            {"range_ps": [0.0, 50.0], "range_nm": [450.0, 650.0],
             "exclude_ps": [[48.0, 50.0]], "exclude_nm": [[640.0, 650.0]]},
            max_components=5,
        )
        self.assertTrue(svd_nan["had_missing"])
        self.assertEqual(svd_nan["imputed_points"], 2)
        self.assertGreater(svd_nan["cumulative_variance_ratio"][1], 0.999)


class Topic9SchemaV2StorageTests(unittest.TestCase):
    def test_reconstruct_and_v1_v2_tas_size_reduction_and_lossless_roundtrip(self):
        from tests.test_app_decoupling import _FakeApp

        # 500 x 300 matrix for realistic storage benchmark
        n_wl, n_t = 500, 300
        times = np.geomspace(0.2, 150.0, n_t)
        wavelengths = np.linspace(400.0, 750.0, n_wl)
        true_taus = np.array([2.2, 19.0])
        spec1 = np.exp(-((wavelengths - 500.0) / 35.0) ** 2)
        spec2 = -0.6 * np.exp(-((wavelengths - 600.0) / 40.0) ** 2)
        bg = 0.01 * np.sin(wavelengths / 40.0)
        values = (np.outer(spec1, np.exp(-times / true_taus[0]))
                  + np.outer(spec2, np.exp(-times / true_taus[1]))
                  + bg[:, None])

        # Build Compare 1-3 records directly with fast fixed/free fits
        pass

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            csv_path = os.path.join(tmp, "matrix500x300.csv")
            ds_orig = Dataset.derived(times, wavelengths, values, "matrix500x300.csv", node_id="s1")
            write_dataset_csv(csv_path, ds_orig)

            from ta_analyzer.ui_qt import project_io
            from ta_analyzer.ui_qt.app import QtApp

            fake = _FakeApp()
            fake.load_paths([csv_path], show_errors=False)
            fake.data.files[0].node_id = "s1"
            fake._read_global_kinetics_fit_records = QtApp._read_global_kinetics_fit_records
            csv_ds = fake.data.files[0]

            # Build Compare 1-3 records from the exact CSV-reloaded matrix
            records = []
            comp_id = "cmp-500x300"
            for count in (1, 2, 3):
                params = {f"tau{i}": {"initial": val, "fixed": True}
                          for i, val in enumerate((2.2, 19.0, 80.0)[:count], 1)}
                res = fit_global_kinetics(csv_ds.times, csv_ds.wavelengths, csv_ds.data, {
                    "components": count, "background": True, "params": params,
                })
                records.append({
                    "version": 1,
                    "id": f"gf-{count}",
                    "comparison_id": comp_id,
                    "source": {"label": "matrix500x300.csv", "dataset": "matrix500x300.csv",
                               "node": "s1", "signal_unit": "ΔA", "unit_scale": 1.0},
                    "input": {"times": csv_ds.times, "wavelengths": csv_ds.wavelengths, "values": csv_ds.data},
                    "settings": res.pop("settings"),
                    "result": res,
                })

            # Verify direct reconstruct_global_fit accuracy
            r2 = records[1]
            recon = reconstruct_global_fit(csv_ds.times, csv_ds.wavelengths, csv_ds.data, r2["settings"], r2["result"])
            np.testing.assert_array_equal(recon["mask"], r2["result"]["mask"])
            np.testing.assert_allclose(recon["predicted"], r2["result"]["predicted"], rtol=1e-13, atol=1e-13)
            np.testing.assert_allclose(recon["residuals"], r2["result"]["residuals"], rtol=1e-13, atol=1e-13)

            # Write v1 baseline payload (indented JSON with inline 2D matrices on every record)
            v1_path = os.path.join(tmp, "project_v1.tas")
            v1_payload = {
                "format": "TA Analyzer Project",
                "version": "2.1",
                "files": [os.path.basename(csv_path)],
                "sources": [{"id": "s1", "name": "matrix500x300.csv", "path": csv_path,
                             "rel_path": os.path.basename(csv_path)}],
                "current_node": "s1",
                "pipeline": [],
                "global_kinetics_fits": records,
                "settings": {},
            }
            with open(v1_path, "w", encoding="utf-8") as handle:
                json.dump(json_safe(v1_payload), handle, ensure_ascii=False, indent=2,
                          allow_nan=False)
            v1_size = os.path.getsize(v1_path)

            # Mode 1: v2 node-referenced + deduplicated fallback
            fake.state.global_kinetics_fits = records
            v2_node_path = os.path.join(tmp, "project_v2_node.tas")
            project_io.write_project(fake, v2_node_path)
            v2_node_size = os.path.getsize(v2_node_path)

            with open(v2_node_path, "r", encoding="utf-8") as handle:
                node_json = json.load(handle)
            self.assertIn("global_fit_inputs", node_json)
            self.assertEqual(len(node_json["global_fit_inputs"]), 1)
            self.assertEqual([r["version"] for r in node_json["global_kinetics_fits"]], [2, 2, 2])
            self.assertTrue(all("input_ref" in r and "input_id" in r for r in node_json["global_kinetics_fits"]))
            self.assertLess(v2_node_size, v1_size * 0.10)  # > 90% reduction

            # Mode 2: v2 shared global_fit_inputs only (orphan node)
            orphan_records = [
                {**r, "source": {**r["source"], "node": "s_missing"}}
                for r in records
            ]
            fake.state.global_kinetics_fits = orphan_records
            v2_pool_path = os.path.join(tmp, "project_v2_pool.tas")
            project_io.write_project(fake, v2_pool_path)
            v2_pool_size = os.path.getsize(v2_pool_path)

            with open(v2_pool_path, "r", encoding="utf-8") as handle:
                pool_json = json.load(handle)
            self.assertIn("global_fit_inputs", pool_json)
            self.assertEqual(len(pool_json["global_fit_inputs"]), 1)  # deduplicated across Compare 1-3!
            self.assertLess(v2_pool_size, v1_size * 0.10)  # > 90% reduction

            # Reopen v1, v2-node (with CSV present), v2-pool (CSV deleted), AND v2-node (CSV deleted -> fallback!)
            for label, tas_path, delete_csv in (
                ("v1", v1_path, False),
                ("v2_node_with_csv", v2_node_path, False),
                ("v2_node_missing_csv_fallback", v2_node_path, True),
                ("v2_pool_missing_csv", v2_pool_path, True),
            ):
                with self.subTest(mode=label):
                    if delete_csv and os.path.exists(csv_path):
                        os.remove(csv_path)
                    reopened = _FakeApp()
                    reopened._read_global_kinetics_fit_records = QtApp._read_global_kinetics_fit_records
                    reopened.open_project(tas_path, show_notes=False)
                    self.assertEqual(len(reopened.state.global_kinetics_fits), 3)
                    for orig, loaded_rec in zip(records, reopened.state.global_kinetics_fits):
                        np.testing.assert_array_equal(loaded_rec["result"]["mask"], orig["result"]["mask"])
                        np.testing.assert_allclose(
                            loaded_rec["result"]["predicted"], orig["result"]["predicted"],
                            rtol=1e-12, atol=1e-12, equal_nan=True,
                        )
                        np.testing.assert_allclose(
                            loaded_rec["result"]["residuals"], orig["result"]["residuals"],
                            rtol=1e-12, atol=1e-12, equal_nan=True,
                        )
                        np.testing.assert_allclose(
                            loaded_rec["result"]["dads"], orig["result"]["dads"],
                            rtol=1e-12, atol=1e-12, equal_nan=True,
                        )
                    self.assertFalse(project_io.is_workspace_dirty(reopened))

            # Verify pooled global fits with masked +/-inf survive JSON roundtrip cleanly
            inf_times = np.geomspace(0.5, 40.0, 25)
            inf_wls = np.array([500.0, 550.0, 600.0])
            inf_vals = np.outer([0.5, -0.3, 0.8], np.exp(-inf_times / 6.0))
            inf_vals[0, 3] = np.inf
            inf_vals[2, 7] = -np.inf
            inf_res = fit_global_kinetics(inf_times, inf_wls, inf_vals, {"components": 1})
            inf_rec = {
                "version": 1, "id": "gf-inf",
                "source": {"label": "inf.csv", "dataset": "inf.csv", "node": None},
                "input": {"times": inf_times, "wavelengths": inf_wls, "values": inf_vals},
                "settings": inf_res.pop("settings"), "result": inf_res,
            }
            fake.data.files = []
            fake.data.dataset = None
            fake.state.global_kinetics_fits = [inf_rec]
            v2_inf_path = os.path.join(tmp, "project_v2_inf.tas")
            project_io.write_project(fake, v2_inf_path)
            reopened_inf = _FakeApp()
            reopened_inf._read_global_kinetics_fit_records = QtApp._read_global_kinetics_fit_records
            reopened_inf.open_project(v2_inf_path, show_notes=False)
            self.assertEqual(len(reopened_inf.state.global_kinetics_fits), 1)
            np.testing.assert_array_equal(
                reopened_inf.state.global_kinetics_fits[0]["result"]["mask"],
                inf_rec["result"]["mask"],
            )

            # Verify out-of-order near-degenerate fixed lifetimes (20, 5.00001, 5) reconstruct bit-identically
            deg_times = np.geomspace(0.5, 40.0, 30)
            deg_wls = np.array([500.0, 560.0, 620.0])
            deg_vals = (
                np.outer([0.5, -0.3, 0.7], np.exp(-deg_times / 5.0))
                + np.outer([-0.2, 0.6, 0.1], np.exp(-deg_times / 20.0))
            )
            deg_res = fit_global_kinetics(deg_times, deg_wls, deg_vals, {
                "components": 3,
                "params": {
                    "tau1": {"initial": 20.0, "fixed": True},
                    "tau2": {"initial": 5.00001, "fixed": True},
                    "tau3": {"initial": 5.0, "fixed": True},
                },
            })
            deg_rec = {
                "version": 1, "id": "gf-deg-order",
                "source": {"label": "deg.csv", "dataset": "deg.csv", "node": None},
                "input": {"times": deg_times, "wavelengths": deg_wls, "values": deg_vals},
                "settings": deg_res.pop("settings"), "result": deg_res,
            }
            fake.state.global_kinetics_fits = [deg_rec]
            v2_deg_path = os.path.join(tmp, "project_v2_deg.tas")
            project_io.write_project(fake, v2_deg_path)
            reopened_deg = _FakeApp()
            reopened_deg._read_global_kinetics_fit_records = QtApp._read_global_kinetics_fit_records
            reopened_deg.open_project(v2_deg_path, show_notes=False)
            loaded_deg = reopened_deg.state.global_kinetics_fits[0]
            np.testing.assert_allclose(
                loaded_deg["result"]["predicted"], deg_rec["result"]["predicted"],
                rtol=1e-14, atol=1e-14, equal_nan=True,
            )
            np.testing.assert_allclose(
                loaded_deg["result"]["residuals"], deg_rec["result"]["residuals"],
                rtol=1e-14, atol=1e-14, equal_nan=True,
            )


@unittest.skipUnless(_QT_AVAILABLE, _QT_SKIP_REASON)
class OffscreenQtTopic7And9Tests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._prefs_file = os.path.join(self._tmp.name, "prefs.json")
        self._env = mock.patch.dict(
            os.environ,
            {
                "QT_QPA_PLATFORM": "offscreen",
                "TA_QT_NO_SPLASH": "1",
                prefs_mod.PREFS_ENV_VAR: self._prefs_file,
            },
            clear=False,
        )
        self._env.start()

    def tearDown(self):
        try:
            self._env.stop()
        finally:
            self._tmp.cleanup()

    def test_single_fit_batch_summary_avg_lifetime_and_comparison_id_persistence(self):
        from ta_analyzer.ui_qt.app import create_app
        from ta_analyzer.ui_qt.dialogs.kinetics_fit import KineticsFitDialog, build_kinetics_summary_rows

        qapp, win = create_app(argv=["ta-data-viewer"], lang="EN", theme_mode="light",
                               load_paths=[SYNTHETIC_CSV])
        try:
            # Retain two distinct curves so we have 3 visible candidates
            win.set_current(0)
            win.data.wl_idx = 5
            win.data.tr_wl_idx = 5
            win.retain_kinetics()
            win.data.wl_idx = 12
            win.data.tr_wl_idx = 12
            win.retain_kinetics()

            candidates = win._kinetics_fit_candidates(None)
            self.assertGreaterEqual(len(candidates), 2)
            dlg = KineticsFitDialog(win, candidates, lang="EN", theme=win._plot_spec(), records=[])
            win._kinetics_fit_dialog = dlg
            dlg.records_added.connect(win._add_kinetics_fits)
            dlg.remove_requested.connect(win._remove_kinetics_fit)

            # 1) Compare 1-3 assigns comparison_id and persists through .tas save/open
            dlg.model.setCurrentIndex(1)  # 2 exp
            dlg._start_fit(compare=True)
            self.assertTrue(_pump_until(qapp, lambda: dlg._cancel is None))
            self.assertGreaterEqual(len(win.state.kinetics_fits), 2)
            cids = {r.get("comparison_id") for r in win.state.kinetics_fits}
            self.assertEqual(len(cids), 1)
            self.assertIsNotNone(next(iter(cids)))
            diag_text = dlg.diagnostics.toPlainText()
            self.assertIn("ΔAIC", diag_text)
            self.assertIn("ΔBIC", diag_text)

            tas_path = os.path.join(self._tmp.name, "single_compare.tas")
            win.save_project(tas_path)
            win.new_project(confirm=False)
            win.open_project(tas_path, show_notes=False)
            self.assertGreaterEqual(len(win.state.kinetics_fits), 2)
            reopened_dlg = KineticsFitDialog(
                win, win._kinetics_fit_candidates(None), lang="EN",
                theme=win._plot_spec(), records=win._kinetics_fit_history(),
            )
            self.assertGreater(len(reopened_dlg._comparisons), 0)
            reopened_dlg.record_combo.setCurrentIndex(1)
            self.assertIn("ΔAIC", reopened_dlg.diagnostics.toPlainText())
            reopened_dlg.close()

            # 2) Batch fit selected curves with existing Compare 1-3 history ->
            # single undo step + active-batch-only Summary Table + Copy + CSV
            dlg2 = KineticsFitDialog(
                win, win._kinetics_fit_candidates(None), lang="EN",
                theme=win._plot_spec(), records=win._kinetics_fit_history(),
            )
            dlg2.records_added.connect(win._add_kinetics_fits)
            prior_count = len(win.state.kinetics_fits)
            undo_before = len(win._undo_stack)
            dlg2.select_all_button.click()
            dlg2.model.setCurrentIndex(1)  # 2 exp
            dlg2.batch_fit_button.click()
            self.assertTrue(_pump_until(qapp, lambda: dlg2._cancel is None))
            self.assertEqual(len(win._undo_stack), undo_before + 1)
            self.assertEqual(len(win.state.kinetics_fits), prior_count + len(dlg2._candidates))
            active_batch = [r for r in win.state.kinetics_fits if r.get("batch_fit_id") == dlg2._active_batch_id]
            self.assertEqual(len(active_batch), len(dlg2._candidates))

            # Summary table, clipboard, and CSV must include ONLY the active batch (not prior Compare 1-3!)
            self.assertEqual(dlg2.summary_table.rowCount(), len(active_batch))
            self.assertEqual(dlg2.summary_table.columnCount(), 16)
            headers, rows = build_kinetics_summary_rows(dlg2._summary_records(), lang="EN")
            self.assertEqual(len(headers), 16)
            self.assertEqual(len(rows), len(active_batch))

            dlg2.copy_summary_button.click()
            tsv = QtWidgets.QApplication.clipboard().text()
            self.assertIn("⟨τ⟩_amp ± SE", tsv)
            self.assertEqual(len(tsv.splitlines()), len(active_batch) + 1)

            sum_csv = os.path.join(self._tmp.name, "summary.csv")
            with mock.patch.object(
                QtWidgets.QFileDialog, "getSaveFileName",
                return_value=(sum_csv, "CSV (*.csv)"),
            ):
                dlg2.export_summary_button.click()
            self.assertTrue(os.path.isfile(sum_csv))
            with open(sum_csv, "r", encoding="utf-8-sig") as handle:
                parsed = list(csv.reader(handle))
            self.assertEqual(len(parsed), len(active_batch) + 1)

            # 3) If active candidate fails during batch while peer succeeds, do NOT plot peer onto active data
            bad_cand = {
                "label": "bad-all-nan",
                "source": {"label": "bad-all-nan", "legend_key": "bad", "node": None, "extraction": {}},
                "times": np.array([0.5, 1.0, 2.0, 5.0]),
                "values": np.full(4, np.nan),
                "range_ps": (0.5, 5.0),
            }
            good_cand = candidates[0]
            dlg3 = KineticsFitDialog(
                win, [bad_cand, good_cand], lang="EN",
                theme=win._plot_spec(), records=[],
            )
            dlg3.curve_combo.setCurrentIndex(0)  # active = bad_cand
            dlg3.select_all_button.click()
            dlg3.model.setCurrentIndex(0)
            dlg3.batch_fit_button.click()
            self.assertTrue(_pump_until(qapp, lambda: dlg3._cancel is None))
            self.assertIsNone(dlg3._record)
            self.assertEqual(len(dlg3._records), 1)
            dlg3.close()

            # 4) Disjoint curve ranges (0..10 vs 20..30 ps): default per-curve mode succeeds for both!
            t_early = np.linspace(0.5, 10.0, 25)
            t_late = np.linspace(20.0, 30.0, 25)
            disjoint_a = {
                "label": "early-0-10",
                "source": {"label": "early-0-10", "legend_key": "early", "node": None, "extraction": {}},
                "times": t_early,
                "values": 0.8 * np.exp(-t_early / 3.0),
                "range_ps": (0.5, 10.0),
            }
            disjoint_b = {
                "label": "late-20-30",
                "source": {"label": "late-20-30", "legend_key": "late", "node": None, "extraction": {}},
                "times": t_late,
                "values": 0.8 * np.exp(-t_late / 8.0),
                "range_ps": (20.0, 30.0),
            }
            dlg4 = KineticsFitDialog(
                win, [disjoint_a, disjoint_b], lang="EN",
                theme=win._plot_spec(), records=[],
            )
            self.assertEqual(dlg4.batch_range_mode.currentData(), "per_curve")
            dlg4.start_edit.setText("8")
            dlg4.end_edit.setText("2")
            dlg4.select_all_button.click()
            dlg4.model.setCurrentIndex(0)
            dlg4.batch_fit_button.click()
            self.assertTrue(_pump_until(qapp, lambda: dlg4._cancel is None))
            self.assertEqual(len(dlg4._records), 2)
            self.assertTrue(all(r["result"]["converged"] for r in dlg4._records))
            dlg4.close()

            # Dynamic language switch + mixed-sign label check
            dlg2.set_language("ZH")
            self.assertEqual(dlg2.batch_fit_button.text(), "批量拟合选中曲线…")
            self.assertEqual(dlg2.batch_range_mode.itemText(0), "区间：按各曲线")
            self.assertEqual(dlg2.result_tabs.tabText(2), "汇总对比表")
            dlg2.close()
        finally:
            win.new_project(confirm=False)
            win.close()
            win.deleteLater()
            qapp.processEvents()

    def test_global_fit_svd_preview_eads_switcher_and_exports(self):
        from ta_analyzer.ui_qt.app import create_app
        from ta_analyzer.ui_qt.dialogs.global_kinetics_fit import GlobalKineticsFitDialog

        times = np.geomspace(0.2, 100.0, 35)
        wavelengths = np.linspace(480.0, 620.0, 12)
        taus = np.array([2.0, 18.0])
        eps1 = np.exp(-((wavelengths - 510.0) / 25.0) ** 2)
        eps2 = -0.7 * np.exp(-((wavelengths - 580.0) / 25.0) ** 2)
        conc = _sequential_species_populations(times, taus, t0=0.0, fwhm=None)
        values = np.vstack((eps1, eps2)).T @ conc

        qapp, win = create_app(argv=["ta-data-viewer"], lang="EN", theme_mode="light")
        try:
            source = {
                "times": times,
                "wavelengths": wavelengths,
                "values": values,
                "range_ps": (float(times.min()), float(times.max())),
                "range_nm": (float(wavelengths.min()), float(wavelengths.max())),
                "source": {"label": "seq-demo.csv", "dataset": "seq-demo.csv",
                           "signal_unit": "mOD", "unit_scale": 1000.0},
            }
            gdlg = GlobalKineticsFitDialog(win, source, lang="EN", theme=win._plot_spec(), records=[])
            gdlg._show_input()
            self.assertIsNotNone(gdlg._svd_preview)
            self.assertIn("SVD preview", gdlg.diagnostics.toPlainText())
            self.assertTrue(gdlg.spectra_container.isVisibleTo(gdlg) or not gdlg.spectra_container.isHidden())

            # Run 2-exp fit
            gdlg.model.setCurrentIndex(1)
            gdlg._start_fit()
            self.assertTrue(_pump_until(qapp, lambda: gdlg._cancel is None))
            self.assertIsNotNone(gdlg._record)
            self.assertTrue(gdlg.mode_eads_btn.isEnabled())
            self.assertTrue(gdlg.mode_conc_btn.isEnabled())

            # Switch modes: DADS -> EADS -> Concentrations
            gdlg.mode_eads_btn.click()
            self.assertEqual(gdlg._spectrum_mode, "eads")
            gdlg.mode_conc_btn.click()
            self.assertEqual(gdlg._spectrum_mode, "concentrations")

            # Export DADS/EADS CSV includes both DADS and EADS columns
            spec_csv = os.path.join(self._tmp.name, "global_spectra.csv")
            with mock.patch.object(
                QtWidgets.QFileDialog, "getSaveFileName",
                return_value=(spec_csv, "CSV (*.csv)"),
            ):
                gdlg._export()
            self.assertTrue(os.path.isfile(spec_csv))
            with open(spec_csv, "r", encoding="utf-8-sig") as handle:
                header_row = next(csv.reader(handle))
            self.assertTrue(any(col.startswith("DADS1") for col in header_row))
            self.assertTrue(any(col.startswith("EADS1") for col in header_row))

            # Render figure & Origin payload in all 3 modes
            for mode in ("dads", "eads", "concentrations"):
                payload = origin_export.build_global_kinetics_fit_payload(
                    gdlg._record, wavelength_index=0, spectrum_mode=mode,
                )
                self.assertEqual(len(payload["sheets"]), 2)
                if _MPL_AVAILABLE:
                    fig = export_figs.render_global_kinetics_fit(
                        gdlg._record, wavelength_index=0, lang="EN", spectrum_mode=mode,
                    )
                    self.assertEqual(len(fig.axes), 3)

            # Degenerate record disables EADS / c(t) and shows diagnostic
            degen_rec = {
                **gdlg._record,
                "id": "degen-rec",
                "result": {
                    **gdlg._record["result"],
                    "parameters": [
                        {"name": "tau1", "value": 5.0, "stderr": None, "fixed": False, "at_bound": False},
                        {"name": "tau2", "value": 5.01, "stderr": None, "fixed": False, "at_bound": False},
                        {"name": "t0", "value": 0.0, "stderr": None, "fixed": True, "at_bound": False},
                    ],
                },
            }
            gdlg.set_records([degen_rec, gdlg._record])
            degen_idx = gdlg.record_combo.findData("degen-rec")
            self.assertGreater(degen_idx, 0)
            gdlg.record_combo.setCurrentIndex(degen_idx)
            self.assertFalse(gdlg.mode_eads_btn.isEnabled())
            self.assertFalse(gdlg.mode_conc_btn.isEnabled())
            self.assertEqual(gdlg._spectrum_mode, "dads")

            gdlg.set_language("ZH")
            self.assertEqual(gdlg.mode_eads_btn.text(), "EADS（串联模型）")
            self.assertEqual(gdlg.svd_preview_toggle.text(), "SVD 判阶预览")
            gdlg.close()
        finally:
            win.new_project(confirm=False)
            win.close()
            win.deleteLater()
            qapp.processEvents()

    def test_kinetics_dialog_defaults_to_peak_start_and_no_irf(self):
        from ta_analyzer.ui_qt.app import create_app
        from ta_analyzer.ui_qt.dialogs.kinetics_fit import KineticsFitDialog

        qapp, win = create_app(argv=["ta-data-viewer"], lang="EN", theme_mode="light",
                               load_paths=[SYNTHETIC_CSV])
        try:
            win.set_current(0)
            cands = win._kinetics_fit_candidates(None)
            self.assertTrue(cands)
            c0 = cands[0]
            valid = np.isfinite(c0["times"]) & np.isfinite(c0["values"])
            expected_peak_t = float(c0["times"][valid][np.argmax(np.abs(c0["values"][valid]))])
            self.assertAlmostEqual(c0["range_ps"][0], expected_peak_t, places=6)

            dlg = KineticsFitDialog(win, cands, lang="EN", theme=win._plot_spec(), records=[])
            self.assertFalse(dlg.irf.isChecked())
            self.assertAlmostEqual(float(dlg.start_edit.text()), expected_peak_t, places=4)
            dlg.close()

            # Omitting range_ps also defaults start_edit to the peak time and irf=False
            t_custom = np.array([-1.0, 0.0, 0.4, 2.0, 10.0])
            y_custom = np.array([0.0, -0.3, -2.5, -1.2, -0.2])
            cand_no_range = {
                "label": "no-range",
                "source": {"label": "no-range", "legend_key": "nr", "node": None, "extraction": {}},
                "times": t_custom,
                "values": y_custom,
            }
            dlg2 = KineticsFitDialog(win, [cand_no_range], lang="EN", theme=win._plot_spec(), records=[])
            self.assertFalse(dlg2.irf.isChecked())
            self.assertAlmostEqual(float(dlg2.start_edit.text()), 0.4, places=4)
            self.assertAlmostEqual(float(dlg2.end_edit.text()), 10.0, places=4)
            dlg2.close()
        finally:
            win.new_project(confirm=False)
            win.close()
            win.deleteLater()
            qapp.processEvents()


if __name__ == "__main__":
    unittest.main()
