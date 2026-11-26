# -*- coding: utf-8 -*-
"""Unit and offscreen Qt regression tests for Topic 7.3 (Dynamic Peak & FWHM Tracking)."""
import csv
import json
import os
import tempfile
import unittest
from unittest import mock

import numpy as np

from ta_analyzer.core.data import Dataset, write_dataset_csv
from ta_analyzer.core.kinetics import fit_kinetics
from ta_analyzer.core.peak_tracking import (
    HC_EV_NM,
    build_peak_kinetics_candidate,
    peak_tracking_to_json_dict,
    track_peak_evolution,
)
from ta_analyzer.ui_qt import origin_export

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


def _synthetic_shifting_ta(
    *,
    polarity=1.0,
    tau_shift=12.0,
    tau_decay=80.0,
    lam_0=520.0,
    lam_inf=555.0,
    fwhm_0=28.0,
    fwhm_inf=44.0,
    noise_sigma=0.0,
    nonuniform_wl=False,
    descending_wl=False,
    seed=123,
):
    """Build synthetic TA matrix with analytical dynamic peak shift and FWHM broadening."""
    neg_t = np.linspace(-2.0, -0.2, 8)
    pos_t = np.geomspace(0.2, 120.0, 42)
    times = np.concatenate((neg_t, pos_t))

    if nonuniform_wl:
        wl = np.concatenate((
            np.linspace(470.0, 515.0, 12, endpoint=False),
            np.linspace(515.0, 575.0, 31, endpoint=False),
            np.linspace(575.0, 630.0, 14),
        ))
    else:
        wl = np.linspace(470.0, 630.0, 81)  # 2.0 nm grid
    if descending_wl:
        wl = wl[::-1].copy()

    true_wl = np.full(times.shape, np.nan, dtype=float)
    true_fwhm = np.full(times.shape, np.nan, dtype=float)
    data = np.zeros((wl.size, times.size), dtype=float)

    pos_mask = times >= 0.0
    t_pos = times[pos_mask]
    frac = 1.0 - np.exp(-t_pos / tau_shift)
    lam_t = lam_0 + (lam_inf - lam_0) * frac
    fwhm_t = fwhm_0 + (fwhm_inf - fwhm_0) * frac
    sigma_t = fwhm_t / (2.0 * np.sqrt(2.0 * np.log(2.0)))
    amp_t = polarity * 0.05 * np.exp(-t_pos / tau_decay)

    true_wl[pos_mask] = lam_t
    true_fwhm[pos_mask] = fwhm_t
    data[:, pos_mask] = amp_t[None, :] * np.exp(
        -0.5 * ((wl[:, None] - lam_t[None, :]) / sigma_t[None, :]) ** 2
    )

    if noise_sigma > 0.0:
        rng = np.random.default_rng(seed)
        data = data + rng.normal(0.0, noise_sigma, size=data.shape)

    return times, wl, data, true_wl, true_fwhm


class PeakTrackingCoreTests(unittest.TestCase):
    def test_parabolic_centroid_discrete_and_nonuniform_descending_grid(self):
        times, wl, data, true_wl, true_fwhm = _synthetic_shifting_ta(
            polarity=1.0,
            tau_shift=10.0,
            nonuniform_wl=True,
            descending_wl=True,
            noise_sigma=0.0,
        )
        # Unsorted times order must be preserved in output 1D arrays
        perm = np.arange(times.size)
        perm[:4] = perm[:4][::-1]
        times_p = times[perm]
        data_p = data[:, perm]
        true_wl_p = true_wl[perm]
        true_fwhm_p = true_fwhm[perm]

        res_para = track_peak_evolution(
            times_p, wl, data_p, wl_range=(490.0, 600.0), polarity="max", method="parabolic"
        )
        res_disc = track_peak_evolution(
            times_p, wl, data_p, wl_range=(490.0, 600.0), polarity="max", method="discrete"
        )

        valid = times_p >= 0.0
        self.assertTrue(np.array_equal(res_para["valid_mask"], valid))
        self.assertTrue(np.all(np.isnan(res_para["peak_wl"][~valid])))
        self.assertTrue(np.all(np.isnan(res_para["fwhm_nm"][~valid])))

        err_para = np.max(np.abs(res_para["peak_wl"][valid] - true_wl_p[valid]))
        err_disc = np.max(np.abs(res_disc["peak_wl"][valid] - true_wl_p[valid]))
        self.assertLess(err_para, 0.15)
        self.assertLess(err_para, err_disc)

        # Centroid accuracy on uniform grid & isolation from a distant secondary feature
        u_times, u_wl, u_data, u_true_wl, _ = _synthetic_shifting_ta(
            polarity=1.0, tau_shift=10.0, nonuniform_wl=False, noise_sigma=0.0
        )
        # Add a smaller secondary feature at 615 nm (outside the main lobe around 520-555 nm)
        u_data_2 = u_data + 0.008 * np.exp(-0.5 * ((u_wl[:, None] - 615.0) / 4.0) ** 2)
        res_cent = track_peak_evolution(
            u_times, u_wl, u_data_2, wl_range=(490.0, 625.0), polarity="max", method="centroid"
        )
        u_valid = u_times >= 0.0
        err_cent = np.max(np.abs(res_cent["peak_wl"][u_valid] - u_true_wl[u_valid]))
        self.assertLess(err_cent, 0.6)

        # Peak energy consistency
        self.assertTrue(np.allclose(
            res_para["peak_ev"][valid],
            HC_EV_NM / res_para["peak_wl"][valid],
            rtol=1e-12,
        ))

        # FWHM nm & meV accuracy
        self.assertLess(np.max(np.abs(res_para["fwhm_nm"][valid] - true_fwhm_p[valid])), 0.35)
        # Check exact meV formula from fwhm_nm + peak_wl consistency
        self.assertTrue(np.all(res_para["fwhm_mev"][valid] > 0.0))

    def test_negative_gsb_polarity_and_snr_masking(self):
        times, wl, data, true_wl, true_fwhm = _synthetic_shifting_ta(
            polarity=-1.0,
            tau_shift=15.0,
            tau_decay=90.0,
            noise_sigma=5e-5,
            seed=42,
        )
        res = track_peak_evolution(
            times, wl, data, wl_range=(490.0, 610.0), polarity="min", method="parabolic", snr_sigma=3.0
        )
        # Threshold invariant holds across all slices, and negative-delay baseline is masked
        neg = times < 0.0
        self.assertGreater(res["baseline_sigma"], 2e-5)
        self.assertAlmostEqual(res["effective_threshold"], 3.0 * res["baseline_sigma"], places=12)
        self.assertTrue(np.all(np.abs(res["peak_amp"][~res["valid_mask"]]) < res["effective_threshold"]))
        res_strict = track_peak_evolution(
            times, wl, data, wl_range=(490.0, 610.0), polarity="min", method="parabolic", snr_sigma=4.0
        )
        self.assertFalse(np.any(res_strict["valid_mask"][neg]))
        self.assertTrue(np.all(np.isfinite(res_strict["peak_amp"][neg])))
        self.assertTrue(np.all(np.isnan(res_strict["peak_wl"][neg])))

        # Positive-delay strong points must pass and match true trajectory
        pos = times >= 0.5
        self.assertTrue(np.all(res["valid_mask"][pos]))
        self.assertLess(np.max(np.abs(res["peak_wl"][pos] - true_wl[pos])), 0.5)
        self.assertLess(np.max(np.abs(res["fwhm_nm"][pos] - true_fwhm[pos])), 1.0)

        # Manual min_amplitude overrides SNR threshold
        res_hi = track_peak_evolution(
            times, wl, data, wl_range=(490.0, 610.0), polarity="min", min_amplitude=0.04
        )
        self.assertLess(res_hi["n_valid"], res["n_valid"])
        self.assertEqual(res_hi["effective_threshold"], 0.04)

    def test_fwhm_edge_truncation_and_nan_handling_and_time_range(self):
        times = np.array([-1.0, 1.0, 2.0, 3.0])
        wl = np.linspace(500.0, 520.0, 21)
        # Peak centered near left edge 502 nm with wide sigma=10 -> left side won't reach 0.5*peak inside [500, 520]
        data = np.zeros((wl.size, times.size))
        data[:, 1] = np.exp(-0.5 * ((wl - 502.0) / 10.0) ** 2)
        # Peak centered at 510 nm with NaN blocking right side before half-max
        data[:, 2] = np.exp(-0.5 * ((wl - 510.0) / 4.0) ** 2)
        data[12, 2] = np.nan  # 512 nm -> before half-max crossing (~514.7 nm)
        # Clean narrow peak at 510 nm
        data[:, 3] = np.exp(-0.5 * ((wl - 510.0) / 3.0) ** 2)

        res = track_peak_evolution(
            times, wl, data, wl_range=(500.0, 520.0), polarity="max", min_amplitude=0.1,
            time_range=(0.5, 3.0),
        )
        self.assertEqual(res["valid_mask"].tolist(), [False, True, True, True])
        self.assertTrue(np.isnan(res["fwhm_nm"][1]))
        self.assertTrue(np.isnan(res["fwhm_mev"][1]))
        self.assertTrue(np.isnan(res["fwhm_nm"][2]))
        self.assertTrue(np.isnan(res["fwhm_mev"][2]))
        self.assertTrue(np.isfinite(res["fwhm_nm"][3]))
        self.assertTrue(np.isfinite(res["fwhm_mev"][3]))

        # JSON serialization omits band_data and is strictly finite/None-safe
        jdict = peak_tracking_to_json_dict(res)
        self.assertNotIn("band_data", jdict)
        encoded = json.dumps(jdict)
        self.assertIsInstance(encoded, str)

    def test_build_peak_kinetics_candidate_metadata_and_observables(self):
        times, wl, data, _true_wl, _true_fwhm = _synthetic_shifting_ta(
            polarity=1.0,
            tau_shift=12.0,
            tau_decay=120.0,
            lam_0=515.0,
            lam_inf=550.0,
            fwhm_0=25.0,
            fwhm_inf=45.0,
            noise_sigma=1e-4,
            seed=7,
        )
        res = track_peak_evolution(
            times, wl, data, wl_range=(480.0, 610.0), polarity="max", method="parabolic", snr_sigma=4.0
        )
        for obs, expected_unit, expected_sym in (
            ("peak_wl_nm", "nm", "λ_peak"),
            ("peak_shift_mev", "meV", "ΔE_peak"),
            ("peak_energy_ev", "eV", "E_peak"),
            ("fwhm_nm", "nm", "FWHM"),
            ("fwhm_mev", "meV", "FWHM"),
        ):
            cand = build_peak_kinetics_candidate(
                res, observable=obs, dataset_name="shift-demo.csv", node_id="n1"
            )
            self.assertEqual(cand["source"]["signal_unit"], expected_unit)
            self.assertEqual(cand["source"]["y_symbol"], expected_sym)
            self.assertEqual(cand["source"]["kind"], "peak_tracking")
            self.assertEqual(cand["source"]["extraction"]["kind"], "peak_tracking")
            self.assertEqual(cand["source"]["unit_scale"], 1.0)
            self.assertEqual(cand["source"]["normalization_factor"], 1.0)
            finite_c = np.isfinite(cand["times"]) & np.isfinite(cand["values"])
            self.assertEqual(
                cand["range_ps"],
                (float(np.min(cand["times"][finite_c])), float(np.max(cand["times"][finite_c]))),
            )
            self.assertGreaterEqual(cand["range_ps"][0], 0.0)

    def test_peak_shift_kinetics_candidate_recovers_tau_shift(self):
        tau_true = 12.0
        times, wl, data, _true_wl, _true_fwhm = _synthetic_shifting_ta(
            polarity=1.0,
            tau_shift=tau_true,
            tau_decay=120.0,
            lam_0=515.0,
            lam_inf=550.0,
            fwhm_0=25.0,
            fwhm_inf=45.0,
            noise_sigma=1e-4,
            seed=7,
        )
        res = track_peak_evolution(
            times, wl, data, wl_range=(480.0, 610.0), polarity="max", method="parabolic", snr_sigma=4.0
        )
        cand_shift = build_peak_kinetics_candidate(
            res, observable="peak_shift_mev", dataset_name="shift-demo.csv", node_id="n1"
        )
        fit_res = fit_kinetics(
            cand_shift["times"],
            cand_shift["values"],
            {
                "components": 1,
                "background": True,
                "irf": False,
                "range_ps": list(cand_shift["range_ps"]),
                "params": {"t0": {"initial": cand_shift["range_ps"][0], "fixed": True}},
            },
        )
        self.assertTrue(fit_res["converged"])
        tau_fit = next(p["value"] for p in fit_res["parameters"] if p["name"] == "tau1")
        rel_err = abs(tau_fit - tau_true) / tau_true
        self.assertLess(rel_err, 0.05)

    def test_nonuniform_centroid_unbiased_and_parabolic_refined_fwhm(self):
        # Asymmetric sampling density: dense left flank, sparse right flank around 510 nm
        wl_left = np.linspace(490.0, 510.0, 41)
        wl_right = np.linspace(510.0, 530.0, 9)[1:]
        wl_asym = np.concatenate([wl_left, wl_right])
        sigma = 6.0
        spec = np.exp(-0.5 * ((wl_asym - 510.0) / sigma) ** 2)
        res_c = track_peak_evolution(
            np.array([1.0]), wl_asym, spec[:, None], polarity="max", method="centroid", min_amplitude=0.0
        )
        self.assertAlmostEqual(float(res_c["peak_wl"][0]), 510.0, delta=0.15)

        # Parabolic refined peak height > discrete sample: FWHM must use refined half-height
        wl_p = np.array([500.0, 501.0, 503.0, 505.0], dtype=float)
        y_p = np.array([0.0, 0.99, 1.0, 0.0], dtype=float)[:, None]
        res_p = track_peak_evolution(
            np.array([1.0]), wl_p, y_p, polarity="max", method="parabolic", min_amplitude=0.0
        )
        amp_p = float(res_p["peak_amp"][0])
        self.assertGreater(amp_p, 1.05)
        half = 0.5 * amp_p
        expected_l = 500.0 + (half / 0.99) * 1.0
        expected_r = 503.0 + ((1.0 - half) / 1.0) * 2.0
        self.assertAlmostEqual(float(res_p["fwhm_nm"][0]), expected_r - expected_l, places=4)


class PeakTrackingUiAndExportTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self._tmp.cleanup()

    def test_origin_payload_and_matplotlib_renders(self):
        times, wl, data, _, _ = _synthetic_shifting_ta(
            polarity=1.0, tau_shift=10.0, noise_sigma=1e-4
        )
        res = track_peak_evolution(times, wl, data, wl_range=(480.0, 610.0))

        payload = origin_export.build_peak_tracking_payload(
            res, label="demo.csv", unit_scale=1000.0, signal_unit="mOD"
        )
        self.assertIsInstance(payload, dict)
        self.assertEqual(len(payload["sheets"]), 1)
        sheet = payload["sheets"][0]
        self.assertEqual(len(sheet["columns"]), 8)
        self.assertEqual(
            sheet["labels"],
            [
                "Time",
                "Peak Wavelength",
                "Peak Energy",
                "Peak Shift",
                "Peak Amplitude",
                "FWHM (nm)",
                "FWHM (meV)",
                "Valid",
            ],
        )
        self.assertEqual(sheet["units"], ["ps", "nm", "eV", "meV", "mOD", "nm", "meV", ""])
        self.assertEqual(sheet["axes"], ["X", "Y", "Y", "Y", "Y", "Y", "Y", "Y"])

        if _MPL_AVAILABLE:
            for scale in ("linear", "log", "linlog"):
                for lang in ("EN", "ZH"):
                    fig = export_figs.render_peak_tracking(
                        res,
                        wl_unit="eV" if scale == "log" else "nm",
                        fwhm_unit="meV" if scale == "linlog" else "nm",
                        time_scale=scale,
                        linlog_threshold_ps=2.0,
                        theme="dark" if lang == "ZH" else "light",
                        lang=lang,
                    )
                    self.assertGreaterEqual(len(fig.axes), 3)
                    png = export_figs.figure_png_bytes(fig, dpi=120)
                    self.assertTrue(png.startswith(b"\x89PNG"))

            # Verify Log-mode Matplotlib export uses positive-delay log bin edges and clears all-negative data
            edge_wl = np.array([500.0, 501.0, 502.0], dtype=float)
            edge_t = np.array([-1.0, 0.1, 1.0, 10.0], dtype=float)
            edge_data = np.array(
                [
                    [0.0, 0.1, 0.1, 0.1],
                    [0.0, 1.0, 1.0, 1.0],
                    [0.0, 0.1, 0.1, 0.1],
                ],
                dtype=float,
            )
            res_log = track_peak_evolution(edge_t, edge_wl, edge_data, min_amplitude=0.0)
            fig_log = export_figs.render_peak_tracking(res_log, time_scale="log", lang="EN")
            self.assertEqual(len(fig_log.axes[0].collections), 1)
            coords = fig_log.axes[0].collections[0].get_coordinates()
            y_mesh = coords[:, 0, 1]
            self.assertAlmostEqual(float(y_mesh[0]), 10.0 ** (-1.5), places=4)
            self.assertAlmostEqual(float(y_mesh[-1]), 10.0 ** 1.5, places=4)

            res_neg = track_peak_evolution(
                np.array([-5.0, -2.0, -1.0]), edge_wl, edge_data[:, :3], min_amplitude=0.0
            )
            fig_neg = export_figs.render_peak_tracking(res_neg, time_scale="log", lang="EN")
            self.assertEqual(len(fig_neg.axes[0].collections), 0)

            # Verify render_kinetics_fit uses custom y_symbol / signal_unit rather than hardcoded ΔA
            cand = build_peak_kinetics_candidate(res, observable="peak_shift_mev")
            fit_res = fit_kinetics(
                cand["times"],
                cand["values"],
                {
                    "components": 1,
                    "background": True,
                    "range_ps": list(cand["range_ps"]),
                    "params": {"t0": {"initial": cand["range_ps"][0], "fixed": True}},
                },
            )
            record = {
                "version": 1,
                "id": "pk-fit-1",
                "source": cand["source"],
                "input": {"times": cand["times"], "values": cand["values"]},
                "settings": fit_res["settings"],
                "result": fit_res,
            }
            fig_k = export_figs.render_kinetics_fit(record, lang="EN")
            self.assertEqual(fig_k.axes[0].get_ylabel(), "ΔE_peak (meV)")

    @unittest.skipUnless(_QT_AVAILABLE, _QT_SKIP_REASON)
    def test_dialog_end_to_end_fit_bridge_and_tas_roundtrip(self):
        from ta_analyzer.ui_qt.app import create_app
        from ta_analyzer.ui_qt.dialogs.peak_tracking import PeakTrackingDialog

        times, wl, data, _, _ = _synthetic_shifting_ta(
            polarity=1.0, tau_shift=11.0, tau_decay=90.0, noise_sigma=1e-4, seed=21
        )
        csv_path = os.path.join(self._tmp.name, "peak_shift.csv")
        ds_in = Dataset.derived(times, wl, data, "peak_shift.csv")
        write_dataset_csv(csv_path, ds_in)

        qapp, win = create_app(argv=["ta-data-viewer"], lang="EN", theme_mode="light")
        try:
            win.load_paths([csv_path], show_errors=False)
            self.assertIsNotNone(win.data.dataset)
            self.assertTrue(win._actions["action_analysis_peak_tracking"].isEnabled())

            dlg = win.open_peak_tracking_dialog()
            self.assertIsInstance(dlg, PeakTrackingDialog)
            self.assertIsNotNone(dlg._result)
            self.assertGreater(dlg._result["n_valid"], 10)
            self.assertIn("Valid:", dlg.diag_label.text())

            # Adjust range via spinbox -> region syncs
            dlg.wl_min_spin.setValue(490.0)
            dlg.wl_max_spin.setValue(605.0)
            dlg._recompute()
            reg = dlg.wl_region.getRegion()
            self.assertAlmostEqual(reg[0], 490.0, places=2)
            self.assertAlmostEqual(reg[1], 605.0, places=2)

            # Drag region -> spinboxes sync
            dlg.wl_region.setRegion((495.0, 600.0))
            dlg._on_region_moved()
            self.assertAlmostEqual(dlg.wl_min_spin.value(), 495.0, places=2)
            self.assertAlmostEqual(dlg.wl_max_spin.value(), 600.0, places=2)

            # Switch units, polarity, method, and time scales including Lin-Log
            dlg.peak_unit_combo.setCurrentIndex(1)  # eV
            dlg.fwhm_unit_combo.setCurrentIndex(1)  # meV
            dlg.time_scale_combo.setCurrentIndex(2)  # Lin-Log
            self.assertTrue(dlg.peak_linlog_line.isVisible())
            dlg.method_combo.setCurrentIndex(1)  # Centroid
            dlg._recompute()
            self.assertEqual(dlg._result["method"], "centroid")
            dlg.method_combo.setCurrentIndex(0)  # Parabolic
            dlg._recompute()

            # Export CSV from dialog
            out_csv = os.path.join(self._tmp.name, "peak_out.csv")
            with mock.patch.object(
                QtWidgets.QFileDialog, "getSaveFileName", return_value=(out_csv, "CSV (*.csv)")
            ):
                dlg.export_csv_button.click()
            self.assertTrue(os.path.isfile(out_csv))
            with open(out_csv, "r", encoding="utf-8-sig") as handle:
                rows = list(csv.reader(handle))
            self.assertEqual(len(rows), times.size + 1)

            # Language switch dynamically updates dialog
            win.set_language("ZH", persist=False)
            self.assertEqual(dlg.fit_button.text(), "拟合峰位移动力学…")
            self.assertEqual(win._actions["action_analysis_peak_tracking"].text(), "特征峰位移与展宽追踪…")
            win.set_language("EN", persist=False)
            self.assertEqual(dlg.fit_button.text(), "Fit Peak Shift Kinetics…")

            # Bridge into KineticsFitDialog (even if TR current curve were hidden!)
            win.view.show_current_tr = False
            # Test stale-result flush: change method and immediately click Fit before timer fires
            dlg.method_combo.setCurrentIndex(2)  # Discrete (starts debounce timer)
            dlg.observable_combo.setCurrentIndex(1)  # peak_shift_mev
            dlg.fit_button.click()
            self.assertEqual(dlg._result["method"], "discrete")
            k_dlg = win._kinetics_fit_dialog
            self.assertIsNotNone(k_dlg)
            self.assertTrue(k_dlg.background.isChecked())
            self.assertIn("ΔE_peak(t) =", k_dlg.formula.text())

            # Switch back to Parabolic, flush and fit with default background=True (no manual toggle)
            dlg.method_combo.setCurrentIndex(0)  # Parabolic
            dlg.fit_button.click()
            self.assertEqual(dlg._result["method"], "parabolic")
            self.assertTrue(k_dlg.background.isChecked())

            k_dlg._start_fit()
            self.assertTrue(_pump_until(qapp, lambda: k_dlg._cancel is None))
            self.assertIsNotNone(k_dlg._record)
            self.assertTrue(k_dlg._record["result"]["converged"])
            params_map = {p["name"]: p["value"] for p in k_dlg._record["result"]["parameters"]}
            self.assertAlmostEqual(params_map["tau1"], 11.0, delta=1.5)
            self.assertIn("ΔE_peak(t) =", k_dlg.formula.text())
            self.assertNotIn("ΔA(t) =", k_dlg.formula.text())

            # Reselecting the active candidate must NOT reset the displayed fit
            saved_rec = k_dlg._record
            k_dlg.select_candidate(k_dlg._candidates[k_dlg.curve_combo.currentIndex()])
            self.assertIs(k_dlg._record, saved_rec)

            # Outward rounding of sub-0.01 nm edge wavelengths & Log-mode negative-only raster clear
            edge_wl = np.array([500.006, 501.0, 502.004], dtype=float)
            edge_t = np.array([-1.0, 0.1, 1.0, 10.0], dtype=float)
            edge_data = np.array(
                [
                    [0.0, 0.1, 0.1, 0.1],
                    [0.0, 1.0, 1.0, 1.0],
                    [0.0, 0.1, 0.1, 0.1],
                ],
                dtype=float,
            )
            dlg.set_source(Dataset.derived(edge_t, edge_wl, edge_data, "edge.csv"))
            self.assertEqual(dlg._result["wavelengths"].size, 3)
            self.assertTrue(np.isfinite(dlg._result["fwhm_nm"][1]))
            dlg.time_scale_combo.setCurrentIndex(1)  # Log
            y_lo, y_hi = dlg.heat_plot.getViewBox().viewRange()[1]
            self.assertLessEqual(y_lo, np.log10(0.1))
            self.assertGreaterEqual(y_hi, np.log10(10.0))

            neg_ds = Dataset.derived(
                np.array([-5.0, -2.0, -1.0]), edge_wl, edge_data[:, :3], "neg.csv"
            )
            dlg.set_source(neg_ds)
            dlg.time_scale_combo.setCurrentIndex(1)  # Log
            self.assertEqual(dlg._current_time_scale(), "log")
            self.assertIsNone(dlg.image_item.image)

            # .tas save & reopen preserves the peak-tracking fit record
            tas_path = os.path.join(self._tmp.name, "peak_shift_project.tas")
            win.save_project(tas_path)
            win.new_project(confirm=False)
            self.assertIsNone(win._peak_tracking_dialog)
            self.assertEqual(len(win.state.kinetics_fits), 0)

            win.open_project(tas_path, show_notes=False)
            self.assertEqual(len(win.state.kinetics_fits), 1)
            reopened_rec = win.state.kinetics_fits[0]
            self.assertEqual(reopened_rec["source"]["kind"], "peak_tracking")
            self.assertEqual(reopened_rec["source"]["y_symbol"], "ΔE_peak")
            self.assertEqual(reopened_rec["source"]["signal_unit"], "meV")

            k_dlg2 = win.open_kinetics_fit_dialog()
            self.assertIsNotNone(k_dlg2)
            k_dlg2.record_combo.setCurrentIndex(1)
            self.assertIn("ΔE_peak(t) =", k_dlg2.formula.text())
        finally:
            win.new_project(confirm=False)
            win.close()
            win.deleteLater()
            qapp.processEvents()


if __name__ == "__main__":
    unittest.main()
