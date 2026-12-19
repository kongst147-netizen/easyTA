# -*- coding: utf-8 -*-
"""Tests for core.analysis_runner and Agent CLI/MCP analysis & export endpoints."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MPLBACKEND", "Agg")

from ta_analyzer.core import analysis_runner as runner
from ta_analyzer.core.data import Dataset, write_dataset_csv

try:
    from PySide6 import QtCore
    from ta_analyzer.bridge.client import BridgeClient
    from ta_analyzer.bridge.server import BridgeServer
    from ta_analyzer.io import prefs as prefs_mod
    from ta_analyzer.mcp_server import handle_rpc_message
    from ta_analyzer.ui_qt import fit_controller
    from ta_analyzer.ui_qt.app import create_app
    _QT_OK = True
except Exception:                           # pragma: no cover
    _QT_OK = False


def _make_biexp_dataset(name="biexp.csv", *, scale=1.0, tau1=2.0, tau2=15.0):
    wl = np.linspace(480.0, 620.0, 29)
    times = np.concatenate([np.linspace(-2.0, -0.2, 6), np.linspace(0.0, 40.0, 65)])
    g1 = np.exp(-((wl - 530.0) / 25.0) ** 2)[:, None]
    g2 = np.exp(-((wl - 570.0) / 30.0) ** 2)[:, None]
    pos = np.maximum(times, 0.0)[None, :]
    active = (times >= 0.0)[None, :]
    data = scale * active * (-0.015 * g1 * np.exp(-pos / tau1) - 0.010 * g2 * np.exp(-pos / tau2))
    return Dataset.derived(times, wl, data, name)


def _make_shifting_peak_dataset():
    wl = np.linspace(500.0, 600.0, 51)
    times = np.array([-1.0, 0.5, 1.0, 2.0, 5.0, 10.0])
    centers = np.array([540.0, 540.0, 542.0, 545.0, 548.0, 552.0])
    data = np.zeros((wl.size, times.size))
    for j, (t, c) in enumerate(zip(times, centers)):
        if t > 0:
            data[:, j] = 0.02 * np.exp(-((wl - c) / 10.0) ** 2)
    return Dataset.derived(times, wl, data, "shift.csv")


def _make_spin_pair():
    wl = np.linspace(500.0, 560.0, 13)
    times = np.concatenate([np.linspace(-2.0, -0.4, 8), np.linspace(0.2, 20.0, 40)])
    t_pos = np.maximum(times, 0.0)[None, :]
    pop = np.where(times[None, :] >= 0.0, -0.02 * np.exp(-t_pos / 25.0), 0.0)
    pol_decay = np.where(times[None, :] >= 0.0, 0.5 * np.exp(-t_pos / 6.0), 0.0)
    co = pop * (1.0 + pol_decay)
    cross = pop * (1.0 - pol_decay)
    return (
        Dataset.derived(times, wl, np.repeat(co, wl.size, axis=0), "s_Co.csv"),
        Dataset.derived(times, wl, np.repeat(cross, wl.size, axis=0), "s_Cross.csv"),
    )


def _make_power_series():
    powers = [10.0, 20.0, 40.0, 80.0]
    wl = np.linspace(500.0, 560.0, 13)
    times = np.concatenate([
        np.linspace(-1.0, -0.2, 4),
        np.linspace(0.4, 12.0, 24),
        np.linspace(15.0, 40.0, 12),
    ])
    datasets = []
    for p in powers:
        # Linear amplitude in P + tiny fast multiexciton term at higher P
        t_pos = np.maximum(times, 0.0)[None, :]
        sig = np.where(
            times[None, :] >= 0.0,
            -0.0005 * p * np.exp(-t_pos / 30.0)
            - 0.00001 * (p ** 2) * np.exp(-t_pos / 2.0),
            0.0,
        )
        datasets.append((p, Dataset.derived(times, wl, np.repeat(sig, wl.size, axis=0), f"sample_{int(p)}uW.csv")))
    return datasets


def _pump_until(app, thread):
    timer = QtCore.QTimer()
    timer.setInterval(10)
    timer.timeout.connect(lambda: None)
    timer.start()
    try:
        while thread.is_alive():
            app.processEvents()
            thread.join(timeout=0.01)
    finally:
        timer.stop()
        app.processEvents()


def _run_in_thread(qt_app, fn):
    box = {}

    def worker():
        try:
            box["result"] = fn()
        except Exception as exc:
            box["error"] = exc

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    _pump_until(qt_app, t)
    if "error" in box:
        raise box["error"]
    return box.get("result")


class AnalysisRunnerUnitTests(unittest.TestCase):
    def test_analysis_runner_imports_without_pyside6(self):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC)
        proc = subprocess.run(
            [sys.executable, "-c", "import sys, ta_analyzer.core.analysis_runner; assert 'PySide6' not in sys.modules"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)

    def test_all_seven_core_runners(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ds = _make_biexp_dataset()

            # 1. Average extract
            avg_csv = tmp_path / "avg.csv"
            avg = runner.run_average_extract(ds, kind="kinetics", lo=520.0, hi=540.0, out_csv=str(avg_csv), include_arrays=True)
            self.assertTrue(avg_csv.is_file())
            self.assertGreater(avg["points"], 0)
            self.assertEqual(len(avg["x"]), ds.times.size)

            # 2. Single-curve kinetics fit
            kfit_csv = tmp_path / "kfit.csv"
            k_sum, _k_parts = runner.run_kinetics_fit(
                ds, wavelength=530.0, components=2, range_ps=[0.0, 40.0], out_csv=str(kfit_csv),
            )
            self.assertTrue(k_sum["converged"])
            self.assertTrue(kfit_csv.is_file())
            taus = sorted(p["value"] for p in k_sum["parameters"] if p["name"].startswith("tau"))
            self.assertAlmostEqual(taus[0], 2.0, delta=0.5)
            self.assertAlmostEqual(taus[1], 15.0, delta=1.5)

            # 3. Global kinetics fit + SVD
            svd = runner.run_global_kinetics_fit(ds, svd_only=True)[0]
            self.assertTrue(svd["svd_only"])
            self.assertGreater(svd["svd"]["cumulative_ratio"][1], 0.99)
            gfit_csv = tmp_path / "gfit.csv"
            g_sum, _g_parts = runner.run_global_kinetics_fit(
                ds, components=2, range_ps=[0.0, 40.0], out_csv=str(gfit_csv),
            )
            self.assertTrue(g_sum["converged"])
            self.assertTrue(gfit_csv.is_file())
            g_taus = sorted(p["value"] for p in g_sum["parameters"] if p["name"].startswith("tau"))
            self.assertAlmostEqual(g_taus[0], 2.0, delta=0.3)
            self.assertAlmostEqual(g_taus[1], 15.0, delta=0.8)

            # 4. Spin joint fit
            co, cross = _make_spin_pair()
            spin_csv = tmp_path / "spin.csv"
            s_sum = runner.run_spin_fit(
                co, cross, mode="circular",
                wavelength_range=[510.0, 550.0],
                baseline=[-2.0, -0.4],
                fit_window=[0.2, 20.0],
                components=1,
                out_csv=str(spin_csv),
            )
            self.assertTrue(spin_csv.is_file())
            self.assertEqual(s_sum["mode"], "circular")
            self.assertAlmostEqual(s_sum["fit"]["taus"][0], 6.0, delta=1.0)

            # 5. Peak tracking
            pds = _make_shifting_peak_dataset()
            pk_csv = tmp_path / "peak.csv"
            pk_sum = runner.run_peak_tracking(pds, wl_range=[510.0, 590.0], out_csv=str(pk_csv))
            self.assertTrue(pk_csv.is_file())
            self.assertGreater(pk_sum["total_shift_nm"], 10.0)

            # 6. Power dependence
            pseries = _make_power_series()
            pw_csv = tmp_path / "power.csv"
            pw_sum = runner.run_power_analysis(
                pseries, band=[510.0, 550.0], window=[15.0, 40.0], model="linear", out_csv=str(pw_csv),
            )
            self.assertTrue(pw_csv.is_file())
            self.assertEqual(pw_sum["n_groups"], 4)

            # 7. Multiexciton single tail subtraction
            mx_csv = tmp_path / "mx.csv"
            mx_sum = runner.run_multiexciton_analysis(
                pseries, band=[510.0, 550.0], mode="single",
                window=[0.4, 12.0], tail=[15.0, 40.0],
                reference=10.0, target=80.0, out_csv=str(mx_csv),
            )
            self.assertTrue(mx_csv.is_file())
            self.assertAlmostEqual(mx_sum["summary"]["tau_xx"], 2.0, delta=0.8)


@unittest.skipUnless(_QT_OK, "PySide6 unavailable")
class BridgeAndMcpAnalysisIntegrationTests(unittest.TestCase):
    def test_bridge_and_mcp_expose_all_analysis_and_export_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            state_path = tmp_path / "bridge.json"
            prefs_path = tmp_path / "prefs.json"
            with mock.patch.dict(os.environ, {
                "TA_BRIDGE": "0",
                "TA_BRIDGE_STATE_PATH": str(state_path),
                prefs_mod.PREFS_ENV_VAR: str(prefs_path),
            }):
                qt_app, win = create_app(["easyTA"])
                server = BridgeServer(win, state_path=str(state_path)).start()
                try:
                    client = BridgeClient(state_path=str(state_path))
                    ds = _make_biexp_dataset()
                    csv_path = tmp_path / "biexp.csv"
                    write_dataset_csv(str(csv_path), ds)
                    co, cross = _make_spin_pair()
                    co_path, cross_path = tmp_path / "s_Co.csv", tmp_path / "s_Cross.csv"
                    write_dataset_csv(str(co_path), co)
                    write_dataset_csv(str(cross_path), cross)

                    opened = _run_in_thread(
                        qt_app,
                        lambda: client.call("open", {"paths": [str(csv_path), str(co_path), str(cross_path)]}, auto_launch=False),
                    )
                    nodes = {f["name"]: f["node_id"] for f in opened["state"]["files"]}
                    n_bi = nodes["biexp.csv"]
                    n_co = nodes["s_Co.csv"]
                    n_cr = nodes["s_Cross.csv"]

                    # Average retain via MCP tool
                    avg_r = _run_in_thread(
                        qt_app,
                        lambda: handle_rpc_message({
                            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                            "params": {"name": "ta_average_curve", "arguments": {"node_id": n_bi, "kind": "kinetics", "lo": 520.0, "hi": 540.0, "retain": True}},
                        }, client, auto_launch=False),
                    )
                    self.assertFalse(avg_r["result"]["isError"])
                    self.assertEqual(len(win.retained.curves), 1)

                    # Single-curve kinetics fit saved & passes schema validator
                    kf_r = _run_in_thread(
                        qt_app,
                        lambda: handle_rpc_message({
                            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                            "params": {"name": "ta_fit_kinetics", "arguments": {"scope": "single", "node_id": n_bi, "wavelength": 530.0, "components": 2, "range_ps": [0.0, 40.0]}},
                        }, client, auto_launch=False),
                    )
                    self.assertFalse(kf_r["result"]["isError"])
                    self.assertEqual(len(win.state.kinetics_fits), 1)
                    self.assertEqual(len(fit_controller.read_kinetics_fit_records(win.state.kinetics_fits)), 1)

                    # Global kinetics fit saved & passes schema validator
                    gf_r = _run_in_thread(
                        qt_app,
                        lambda: handle_rpc_message({
                            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
                            "params": {"name": "ta_fit_kinetics", "arguments": {"scope": "global", "node_id": n_bi, "components": 2, "range_ps": [0.0, 40.0]}},
                        }, client, auto_launch=False),
                    )
                    self.assertFalse(gf_r["result"]["isError"])
                    self.assertEqual(len(win.state.global_kinetics_fits), 1)
                    self.assertEqual(len(fit_controller.read_global_kinetics_fit_records(win.state.global_kinetics_fits)), 1)

                    # Spin fit via MCP tool
                    sp_r = _run_in_thread(
                        qt_app,
                        lambda: handle_rpc_message({
                            "jsonrpc": "2.0", "id": 4, "method": "tools/call",
                            "params": {"name": "ta_fit_spin", "arguments": {
                                "node_a": n_co, "node_b": n_cr, "mode": "circular",
                                "wavelength_range": [510.0, 550.0],
                                "baseline": [-2.0, -0.4], "fit_window": [0.2, 20.0],
                            }},
                        }, client, auto_launch=False),
                    )
                    self.assertFalse(sp_r["result"]["isError"])

                    # Peak tracking via MCP tool
                    pk_r = _run_in_thread(
                        qt_app,
                        lambda: handle_rpc_message({
                            "jsonrpc": "2.0", "id": 5, "method": "tools/call",
                            "params": {"name": "ta_analyze_advanced", "arguments": {"kind": "peak_tracking", "node_id": n_bi, "polarity": "min"}},
                        }, client, auto_launch=False),
                    )
                    self.assertFalse(pk_r["result"]["isError"])

                    # Power analysis & Multiexciton via Bridge using synthetic series
                    p_nodes = []
                    for p_uw, p_ds in _make_power_series():
                        p_file = tmp_path / p_ds.name
                        write_dataset_csv(str(p_file), p_ds)
                        res = _run_in_thread(
                            qt_app,
                            lambda pf=p_file: client.call("open", {"paths": [str(pf)]}, auto_launch=False),
                        )
                        p_nodes.append(res["state"]["files"][-1]["node_id"])

                    pw_r = _run_in_thread(
                        qt_app,
                        lambda: client.call("power_analysis", {
                            "node_ids": p_nodes, "band": [510.0, 550.0], "window": [15.0, 40.0], "model": "linear",
                        }, auto_launch=False),
                    )
                    self.assertEqual(pw_r["n_groups"], 4)

                    mx_r = _run_in_thread(
                        qt_app,
                        lambda: client.call("multiexciton", {
                            "node_ids": p_nodes, "band": [510.0, 550.0], "mode": "single",
                            "window": [0.4, 12.0], "tail": [15.0, 40.0], "reference": 10.0, "target": 80.0,
                        }, auto_launch=False),
                    )
                    self.assertAlmostEqual(mx_r["summary"]["tau_xx"], 2.0, delta=0.8)

                    # Export PPTX (new + append) verified via zipfile
                    ppt_path = tmp_path / "report.pptx"
                    ppt1 = _run_in_thread(
                        qt_app,
                        lambda: client.call("export_ppt", {"path": str(ppt_path), "append": False}, auto_launch=False),
                    )
                    self.assertTrue(Path(ppt1["path"]).is_file())
                    ppt2 = _run_in_thread(
                        qt_app,
                        lambda: client.call("export_ppt", {"path": str(ppt_path), "append": True}, auto_launch=False),
                    )
                    self.assertTrue(ppt2["append"])
                    with zipfile.ZipFile(ppt_path, "r") as zf:
                        slides = [n for n in zf.namelist() if n.startswith("ppt/slides/slide") and n.endswith(".xml")]
                    self.assertEqual(len(slides), 2)

                    # Export Origin isolated helper selftest (never touches COM)
                    org_r = _run_in_thread(
                        qt_app,
                        lambda: handle_rpc_message({
                            "jsonrpc": "2.0", "id": 6, "method": "tools/call",
                            "params": {"name": "ta_export_external", "arguments": {"target": "origin", "plot_key": "selftest"}},
                        }, client, auto_launch=False),
                    )
                    self.assertFalse(org_r["result"]["isError"])
                    org_data = json.loads(org_r["result"]["content"][0]["text"])
                    self.assertTrue(org_data["ok"])
                finally:
                    server.stop()
                    win.new_project(confirm=False)
                    win.close()
                    qt_app.processEvents()


if __name__ == "__main__":
    unittest.main()
