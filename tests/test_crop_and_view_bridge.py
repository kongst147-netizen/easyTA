# -*- coding: utf-8 -*-
"""Tests for crop/edge-noise op, view-state bridge control, smooth/t0, and dialogs."""
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ta_analyzer.batch_cli import run_batch_cli
from ta_analyzer.bridge.client import BridgeClient
from ta_analyzer.bridge.server import BridgeServer
from ta_analyzer.core.data import Dataset, write_dataset_csv
from ta_analyzer.core.kernel import pipeline_step_summary
from ta_analyzer.core.ops import crop as crop_op
from ta_analyzer.core.ops import run_pipeline_op
from ta_analyzer.core.pipeline import apply_pipeline_steps
from ta_analyzer.io import prefs as prefs_mod

try:
    from ta_analyzer.ui_qt.app import create_app
    _QT_OK = True
except Exception:
    _QT_OK = False


def _write_csv(path, wl, times, data):
    write_dataset_csv(str(path), Dataset.derived(times, wl, data, Path(path).name))
    return str(path)


def _noisy_edge_dataset(seed=7, *, with_negative=True, nan_edges=False, noiseless=False):
    rng = np.random.default_rng(seed)
    wl = np.linspace(380.0, 780.0, 81)
    if with_negative:
        times = np.concatenate([np.linspace(-3.0, -0.2, 14), np.linspace(0.0, 2.0, 21), np.geomspace(2.5, 40.0, 15)])
    else:
        times = np.linspace(0.1, 40.0, 40)
    data = np.zeros((wl.size, times.size), dtype=float)
    for j, t in enumerate(times):
        if t >= 0.0:
            data[:, j] = -0.012 * np.exp(-((wl - 560.0) / 35.0) ** 2) * np.exp(-t / 12.0)
    if not noiseless:
        data += rng.normal(0.0, 0.00025, size=data.shape)
        # Inject loud noise on the blue (first 8 rows) and red (last 7 rows) edges.
        data[:8, :] += rng.normal(0.0, 0.015, size=(8, times.size))
        data[-7:, :] += rng.normal(0.0, 0.012, size=(7, times.size))
    if nan_edges:
        data[:5, :] = np.nan
        data[-4:, :] = np.nan
    return wl, times, data


def _run_in_thread(qt_app, fn):
    box = {}

    def _worker():
        try:
            box["value"] = fn()
        except Exception as exc:
            box["error"] = exc

    th = threading.Thread(target=_worker)
    th.start()
    while th.is_alive():
        qt_app.processEvents()
        th.join(timeout=0.01)
    qt_app.processEvents()
    if "error" in box:
        raise box["error"]
    return box["value"]


class CropCoreTests(unittest.TestCase):
    def test_detect_edge_noise_with_and_without_negative_delays(self):
        wl, times, data = _noisy_edge_dataset(with_negative=True)
        det = crop_op.detect_edge_noise_bounds(wl, times, data, noise_ratio=4.0)
        self.assertTrue(det["trimmed"])
        self.assertTrue(det["used_pre_zero"])
        self.assertGreaterEqual(det["trimmed_left_count"], 6)
        self.assertGreaterEqual(det["trimmed_right_count"], 5)
        self.assertGreater(det["wl_min"], 400.0)
        self.assertLess(det["wl_max"], 760.0)

        wl2, times2, data2 = _noisy_edge_dataset(with_negative=False)
        det2 = crop_op.detect_edge_noise_bounds(wl2, times2, data2, noise_ratio=4.0)
        self.assertTrue(det2["trimmed"])
        self.assertFalse(det2["used_pre_zero"])
        self.assertGreaterEqual(det2["trimmed_left_count"], 6)
        self.assertGreaterEqual(det2["trimmed_right_count"], 5)

    def test_detect_edge_noise_nan_edges_and_noiseless(self):
        wl, times, data = _noisy_edge_dataset(nan_edges=True)
        det = crop_op.detect_edge_noise_bounds(wl, times, data, noise_ratio=4.0, max_nan_fraction=0.25)
        self.assertTrue(det["trimmed"])
        self.assertGreaterEqual(det["trimmed_left_count"], 5)
        self.assertGreaterEqual(det["trimmed_right_count"], 4)

        wl0, t0, d0 = _noisy_edge_dataset(noiseless=True)
        det0 = crop_op.detect_edge_noise_bounds(wl0, t0, d0)
        self.assertFalse(det0["trimmed"])
        self.assertEqual(det0["wl_min"], float(wl0.min()))
        self.assertEqual(det0["wl_max"], float(wl0.max()))

    def test_crop_op_slices_chirp_metadata_and_replays_exact(self):
        wl, times, data = _noisy_edge_dataset()
        ds = Dataset.derived(
            times, wl, data, "sample",
            chirp_common_data=data.copy(),
            chirp_individual_data=data.copy(),
            chirp_individual_times=np.tile(times, (wl.size, 1)),
            chirp_t0_curve=np.linspace(-0.2, 0.2, wl.size),
        )
        res = run_pipeline_op("crop", [ds], {"wl_min": 440.0, "wl_max": 720.0, "t_min": -1.0, "t_max": 20.0})
        self.assertEqual(res["op"], "crop")
        self.assertGreaterEqual(res["wavelengths"].min(), 440.0)
        self.assertLessEqual(res["wavelengths"].max(), 720.0)
        self.assertEqual(res["chirp_common_data"].shape, res["data"].shape)
        self.assertEqual(res["chirp_individual_data"].shape, res["data"].shape)
        self.assertEqual(res["chirp_individual_times"].shape, res["data"].shape)
        self.assertEqual(res["chirp_t0_curve"].shape, (res["wavelengths"].size,))
        self.assertIn("440", pipeline_step_summary({"op": "crop", "params": {"wl_min": 440.0, "wl_max": 720.0}}))

        created, report = apply_pipeline_steps(
            {"s1": ds},
            [{"id": "n1", "op": "crop", "inputs": ["s1"], "params": {"wl_min": 440.0, "wl_max": 720.0}}],
            check=False,
        )
        self.assertEqual(len(created), 1)
        self.assertEqual(created[0].data.shape[0], res["wavelengths"].size)
        self.assertEqual(report[0]["status"], "unchecked")

    def test_batch_cli_crop_auto_and_crop_wl_without_qt(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            wl, times, data = _noisy_edge_dataset()
            csv_path = _write_csv(tmp_path / "noisy.csv", wl, times, data)
            buf = io.StringIO()
            old_out = sys.stdout
            try:
                sys.stdout = buf
                code = run_batch_cli([
                    "run", csv_path,
                    "--bg-mode", "time_window",
                    "--bg-t-max", "-0.5",
                    "--crop-auto",
                    "--chirp", "none",
                ])
            finally:
                sys.stdout = old_out
            self.assertEqual(code, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["counts"]["failed"], 0)
            tas_path = tmp_path / "processed" / "noisy_workflow.tas"
            self.assertTrue(tas_path.is_file())
            tas = json.loads(tas_path.read_text(encoding="utf-8"))
            self.assertIn("crop", [s["op"] for s in tas["pipeline"]])

            # Also verify explicit --crop-wl
            buf2 = io.StringIO()
            old_out2 = sys.stdout
            try:
                sys.stdout = buf2
                code2 = run_batch_cli([
                    "run", csv_path,
                    "--bg-mode", "none",
                    "--crop-wl", "450", "680",
                    "--chirp", "none",
                    "--out-dir", str(tmp_path / "explicit_out"),
                ])
            finally:
                sys.stdout = old_out2
            self.assertEqual(code2, 0)
            tas2 = json.loads((tmp_path / "explicit_out" / "processed" / "noisy_workflow.tas").read_text(encoding="utf-8"))
            crop_steps = [s for s in tas2["pipeline"] if s["op"] == "crop"]
            self.assertEqual(len(crop_steps), 1)
            self.assertEqual(crop_steps[0]["params"]["wl_min"], 450.0)
            self.assertEqual(crop_steps[0]["params"]["wl_max"], 680.0)


@unittest.skipUnless(_QT_OK, "PySide6 unavailable")
class BridgeViewCropAndDialogsTests(unittest.TestCase):
    def test_view_crop_smooth_t0_combine_and_open_dialogs(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            state_path = tmp_path / "bridge.json"
            prefs_path = tmp_path / "prefs.json"
            wl, times, data = _noisy_edge_dataset(seed=11)
            csv_a = _write_csv(tmp_path / "a.csv", wl, times, data)
            csv_b = _write_csv(tmp_path / "b.csv", wl, times, data * 0.9)

            with mock.patch.dict(os.environ, {
                "TA_BRIDGE": "0",
                "TA_BRIDGE_STATE_PATH": str(state_path),
                prefs_mod.PREFS_ENV_VAR: str(prefs_path),
            }):
                qt_app, win = create_app(["easyTA"])
                server = BridgeServer(win, state_path=str(state_path)).start()
                try:
                    client = BridgeClient(state_path=str(state_path))
                    opened = _run_in_thread(qt_app, lambda: client.call("open", {"paths": [csv_a, csv_b]}, auto_launch=False))
                    node_a = opened["state"]["files"][0]["node_id"]
                    node_b = opened["state"]["files"][1]["node_id"]

                    # Inspect includes suggested_clean_wl_range
                    insp = _run_in_thread(qt_app, lambda: client.call("inspect", {"node_id": node_a}, auto_launch=False))
                    self.assertIsNotNone(insp["suggested_clean_wl_range"])
                    self.assertTrue(insp["suggested_clean_wl_range"]["trimmed"])

                    # View controls: time scale, threshold, ranges, presets, unit, wl_mode, crosshair, normalize
                    vres = _run_in_thread(qt_app, lambda: client.call("view", {
                        "time_scale": "hybrid",
                        "linlog_threshold_ps": 2.0,
                        "auto_exclude_edge_noise": True,
                        "time_range": [-1.0, 25.0],
                        "unit": "OD",
                        "wl_mode": "eV",
                        "crosshair_wl": 560.0,
                        "crosshair_t": 2.0,
                        "normalize": {"which": "kinetics", "mode": "peak_full"},
                    }, auto_launch=False))
                    v = vres["view"]
                    self.assertEqual(v["heatmap_time_scale"], "linlog")
                    self.assertEqual(v["tr_scale"], "linlog")
                    self.assertAlmostEqual(v["linlog_threshold_ps"], 2.0)
                    self.assertEqual(v["unit"], "OD")
                    self.assertEqual(v["wl_mode"], "eV")
                    self.assertTrue(v["kinetics_norm_active"])
                    self.assertTrue(v["color_manual"])
                    self.assertGreater(v["wl_range"][0], 400.0)
                    self.assertLess(v["wl_range"][1], 760.0)

                    # Switch back to log, reset zoom, clear norm
                    vres2 = _run_in_thread(qt_app, lambda: client.call("view", {
                        "time_scale": "log",
                        "color_preset": "auto",
                        "unit": "mOD",
                        "wl_mode": "nm",
                        "reset_zoom": True,
                        "normalize": {"which": "kinetics", "mode": "none"},
                    }, auto_launch=False))
                    self.assertEqual(vres2["view"]["heatmap_time_scale"], "log")
                    self.assertFalse(vres2["view"]["color_manual"])
                    self.assertFalse(vres2["view"]["kinetics_norm_active"])

                    # Crop view-only (does not create derived dataset)
                    n_before = len(win.data.files)
                    c_view = _run_in_thread(qt_app, lambda: client.call("crop", {
                        "node_id": node_a, "auto_edge_noise": True, "view_only": True,
                    }, auto_launch=False))
                    self.assertTrue(c_view["view_only"])
                    self.assertEqual(len(win.data.files), n_before)

                    # Crop dialog preview + apply + undo
                    c_prev = _run_in_thread(qt_app, lambda: client.call("crop", {
                        "node_id": node_a, "wl_min": 440.0, "wl_max": 700.0, "apply": False, "show_dialog": True,
                    }, auto_launch=False))
                    self.assertTrue(c_prev["dialog_open"])
                    win._bridge_crop_dialog.wl_min_edit.setText("450")
                    c_app = _run_in_thread(qt_app, lambda: client.call("crop", {"apply": True}, auto_launch=False))
                    self.assertTrue(c_app["applied"])
                    self.assertGreaterEqual(float(win.data.dataset.wavelengths.min()), 450.0)
                    _run_in_thread(qt_app, lambda: client.call("undo", {}, auto_launch=False))

                    # Smooth dialog preview + apply preserving manual edit
                    s_prev = _run_in_thread(qt_app, lambda: client.call("smooth", {
                        "node_id": node_a, "axis": "wavelength", "method": "adjacent", "window": 5, "apply": False,
                    }, auto_launch=False))
                    self.assertTrue(s_prev["dialog_open"])
                    win._bridge_smooth_dialog.window_edit.setText("7")
                    s_app = _run_in_thread(qt_app, lambda: client.call("smooth", {"apply": True}, auto_launch=False))
                    self.assertTrue(s_app["applied"])
                    self.assertEqual(win.pipeline[-1]["params"]["window"], 7)

                    # Time zero dialog preview + apply preserving manual edit
                    t_prev = _run_in_thread(qt_app, lambda: client.call("t0", {
                        "node_id": node_a, "t0": 0.2, "apply": False,
                    }, auto_launch=False))
                    self.assertTrue(t_prev["dialog_open"])
                    win._bridge_t0_dialog.value_edit.setText("0.5")
                    t_app = _run_in_thread(qt_app, lambda: client.call("t0", {"apply": True}, auto_launch=False))
                    self.assertTrue(t_app["applied"])
                    self.assertAlmostEqual(win.pipeline[-1]["params"]["t0"], 0.5)

                    # Multi-input combine op (average)
                    avg_res = _run_in_thread(qt_app, lambda: client.call("run_op", {
                        "op": "average", "node_ids": [node_a, node_b],
                    }, auto_launch=False))
                    self.assertTrue(avg_res["applied"])
                    self.assertEqual(avg_res["op"], "average")

                    # Open interactive dialogs non-blockingly
                    for dlg_name, extra in (
                        ("manual_chirp", {"node_id": node_a}),
                        ("compare_maps", {"node_ids": [node_a, node_b]}),
                        ("pipeline_history", {}),
                        ("batch_chirp", {}),
                        ("batch_pipeline", {"params": {"paths": [csv_a]}}),
                        ("peak_tracking", {"node_id": node_a, "params": {"wl_range": [480, 620], "polarity": "min"}}),
                        ("power", {"node_ids": [node_a, node_b], "params": {"powers_uW": [10, 50], "band": [540, 580], "window": [1, 5]}}),
                        ("spin", {"node_a": node_a, "node_b": node_b, "params": {"mode": "circular"}}),
                    ):
                        resp = _run_in_thread(qt_app, lambda n=dlg_name, e=extra: client.call("open_dialog", {"dialog": n, **e}, auto_launch=False))
                        self.assertTrue(resp["opened"], f"dialog {dlg_name} failed to open")

                    state = _run_in_thread(qt_app, lambda: client.call("get_state", {}, auto_launch=False))
                    self.assertIn("view", state)
                    for key in ("manual_chirp", "compare_maps", "pipeline_panel", "batch_pipeline", "peak_tracking", "power", "spin"):
                        self.assertTrue(state["open_dialogs"][key]["open"], f"{key} should report open")
                finally:
                    for attr in (
                        "_bridge_spin_dialog", "_bridge_power_dialog", "_peak_tracking_dialog",
                        "_bridge_compare_dialog", "_bridge_manual_chirp_dialog", "_bridge_crop_dialog",
                        "_bridge_smooth_dialog", "_bridge_t0_dialog", "_bridge_bg_dialog",
                        "_bridge_diff_dialog", "_chirp_window", "_pipeline_dialog", "_batch_dialog",
                    ):
                        dlg = getattr(win, attr, None)
                        if dlg is not None:
                            try:
                                dlg.close()
                            except Exception:
                                pass
                    server.stop()
                    win.new_project(confirm=False)
                    win.close()
                    qt_app.processEvents()


if __name__ == "__main__":
    unittest.main()
