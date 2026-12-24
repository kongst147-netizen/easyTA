# -*- coding: utf-8 -*-
"""End-to-end tests for Local Bridge RPC server + ctl CLI on offscreen Qt."""
import contextlib
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MPLBACKEND", "Agg")

try:
    from PySide6 import QtCore
    from ta_analyzer.bridge.client import BridgeClient
    from ta_analyzer.bridge.server import BridgeServer
    from ta_analyzer.cli import run_recipe_cli
    from ta_analyzer.core.data import Dataset, write_dataset_csv
    from ta_analyzer.ctl import run_ctl_cli
    from ta_analyzer.io import prefs as prefs_mod
    from ta_analyzer.ui_qt.app import create_app
    _QT_OK = True
except Exception as exc:                    # pragma: no cover
    _QT_OK = False
    _QT_ERR = str(exc)


def _write_chirped_pair(folder):
    wl = np.linspace(480.0, 620.0, 36)
    times = np.concatenate([
        np.linspace(-2.0, -0.3, 10),
        np.linspace(-0.2, 1.5, 45),
        np.linspace(1.8, 12.0, 15),
    ])
    x = (wl - 550.0) / 70.0
    t0 = 0.15 + 0.25 * x + 0.12 * x ** 2
    dt = times[None, :] - t0[:, None]
    rise = 0.5 * (1.0 + np.tanh(dt / 0.08))
    decay = np.exp(-np.maximum(dt, 0.0) / 6.0)
    band = np.exp(-((wl[:, None] - 550.0) / 65.0) ** 2) * 0.8 + 0.2
    base_sig = -0.02 * rise * decay * band + 0.0015  # +1.5 mOD pre-zero offset

    co_path = folder / "sample_Co.csv"
    cross_path = folder / "sample_Cross.csv"
    write_dataset_csv(str(co_path), Dataset.derived(times, wl, base_sig * 1.15, co_path.name))
    write_dataset_csv(str(cross_path), Dataset.derived(times, wl, base_sig * 0.85, cross_path.name))
    return co_path, cross_path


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


@unittest.skipUnless(_QT_OK, "PySide6 unavailable")
class BridgeAndCtlTests(unittest.TestCase):
    def test_bridge_auth_and_full_preview_first_workflow(self):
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
                    # 1. Unauthorized request -> 401 (bypass HTTP_PROXY for loopback)
                    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                    req = urllib.request.Request(f"{server.url}/health", method="GET")
                    with self.assertRaises(urllib.error.HTTPError) as ctx:
                        opener.open(req, timeout=5)
                    self.assertEqual(ctx.exception.code, 401)

                    client = BridgeClient(state_path=str(state_path))
                    health = client.health()
                    self.assertTrue(health and health["ok"])

                    co_path, cross_path = _write_chirped_pair(tmp_path)

                    # 2. Open paired files
                    opened = _run_in_thread(
                        qt_app,
                        lambda: client.call("open", {"paths": [str(co_path), str(cross_path)]}, auto_launch=False),
                    )
                    self.assertEqual(len(opened["state"]["files"]), 2)
                    self.assertTrue(opened["suggested_pairs"])
                    node_co = opened["suggested_pairs"][0]["node_a"]
                    node_cross = opened["suggested_pairs"][0]["node_b"]

                    # 3. Inspect via ctl CLI
                    stdout_buf = io.StringIO()
                    with contextlib.redirect_stdout(stdout_buf):
                        code = _run_in_thread(
                            qt_app,
                            lambda: run_ctl_cli(["--state-path", str(state_path), "--no-launch", "inspect", "--node", node_co]),
                        )
                    self.assertEqual(code, 0)
                    insp = json.loads(stdout_buf.getvalue())["result"]
                    self.assertGreater(insp["neg_delay_count"], 0)
                    self.assertGreater(insp["baseline_mean_mod"], 1.0)

                    # 4. Background PREVIEW (opens dialog, does NOT mutate pipeline)
                    bg_prev = _run_in_thread(
                        qt_app,
                        lambda: client.call(
                            "background",
                            {"node_id": node_co, "mode": "time_window", "t_max": -0.5, "estimator": "trimmed_3sigma", "apply": False, "show_dialog": True},
                            auto_launch=False,
                        ),
                    )
                    self.assertFalse(bg_prev["applied"])
                    self.assertTrue(bg_prev["dialog_open"])
                    self.assertLess(abs(bg_prev["summary"]["after_mean_mod"]), 0.05)
                    self.assertEqual(len(win.pipeline), 0)

                    # 5. Background APPLY (commits open dialog)
                    bg_app = _run_in_thread(
                        qt_app,
                        lambda: client.call("background", {"node_id": node_co, "apply": True}, auto_launch=False),
                    )
                    self.assertTrue(bg_app["applied"])
                    co_bg = bg_app["new_node_id"]
                    self.assertTrue(any(s["op"] == "background_subtract" for s in bg_app["state"]["pipeline"]))

                    bg_cross = _run_in_thread(
                        qt_app,
                        lambda: client.call(
                            "background",
                            {"node_id": node_cross, "mode": "time_window", "t_max": -0.5, "estimator": "trimmed_3sigma", "apply": True, "show_dialog": False},
                            auto_launch=False,
                        ),
                    )
                    cross_bg = bg_cross["new_node_id"]

                    # 6. Chirp PREVIEW (opens dialog, runs auto_chirp, does NOT mutate pipeline)
                    ch_prev = _run_in_thread(
                        qt_app,
                        lambda: client.call(
                            "chirp",
                            {"node_id": co_bg, "apply": False, "show_dialog": True},
                            auto_launch=False,
                        ),
                    )
                    self.assertFalse(ch_prev["applied"])
                    self.assertTrue(ch_prev["summary"]["dialog_open"])
                    self.assertIn(ch_prev["summary"]["quality"], ("good", "review"))
                    self.assertEqual(ch_prev["summary"]["monotone"], "increasing")
                    self.assertEqual(ch_prev["summary"]["monotone_direction"], "increasing")
                    self.assertIsNotNone(ch_prev["summary"]["rms_ps"])
                    self.assertFalse(any(s["op"] == "chirp_correct" for s in win.pipeline))

                    # 7. Chirp APPLY + batch apply to cross_bg
                    ch_app = _run_in_thread(
                        qt_app,
                        lambda: client.call(
                            "chirp",
                            {"node_id": co_bg, "apply": True, "batch_node_ids": [cross_bg]},
                            auto_launch=False,
                        ),
                    )
                    self.assertTrue(ch_app["applied"])
                    co_chirp = ch_app["new_node_id"]
                    cross_chirp = ch_app["batch_applied"][0]["new_node_id"]

                    # 8. Polarization PREVIEW dialog then APPLY
                    pol_prev = _run_in_thread(
                        qt_app,
                        lambda: client.call(
                            "polarization",
                            {"node_a": co_chirp, "node_b": cross_chirp, "mode": "circular", "output": "polarization", "apply": False, "show_dialog": True},
                            auto_launch=False,
                        ),
                    )
                    self.assertFalse(pol_prev["applied"])
                    self.assertTrue(pol_prev["dialog_open"])
                    self.assertEqual(pol_prev["summary"]["output"], "polarization")

                    pol_app = _run_in_thread(
                        qt_app,
                        lambda: client.call(
                            "polarization",
                            {"node_a": co_chirp, "node_b": cross_chirp, "mode": "circular", "output": "polarization", "apply": True},
                            auto_launch=False,
                        ),
                    )
                    self.assertTrue(pol_app["applied"])
                    self.assertTrue(pol_app["saved_with_project"])
                    pol_node = pol_app["new_node_id"]

                    # 9. Snapshot plot PNG
                    snap_path = tmp_path / "snap_heat.png"
                    snap = _run_in_thread(
                        qt_app,
                        lambda: client.call("snapshot", {"target": "heatmap", "out_path": str(snap_path)}, auto_launch=False),
                    )
                    self.assertTrue(Path(snap["path"]).is_file())
                    self.assertGreater(Path(snap["path"]).stat().st_size, 100)

                    # 10. Dual-location export_workflow via Bridge
                    manifest = _run_in_thread(
                        qt_app,
                        lambda: client.call("export_workflow", {"node_id": pol_node, "stem": "sample_pol"}, auto_launch=False),
                    )
                    primary_tas = Path(manifest["primary"]["tas_path"])
                    processed_tas = Path(manifest["processed"]["tas_path"])
                    processed_md = Path(manifest["processed"]["md_path"])
                    self.assertTrue(primary_tas.is_file())
                    self.assertTrue(processed_tas.is_file())
                    self.assertTrue(processed_md.is_file())
                    self.assertIsNone(win.project_path)

                    tas_payload = json.loads(processed_tas.read_text(encoding="utf-8"))
                    for src in tas_payload["sources"]:
                        self.assertTrue(src["rel_path"].startswith(".."))
                        resolved = os.path.abspath(os.path.join(str(processed_tas.parent), src["rel_path"]))
                        self.assertEqual(resolved, os.path.abspath(src["path"]))

                    md_text = processed_md.read_text(encoding="utf-8")
                    self.assertIn("../sample_Co.csv", md_text)
                    self.assertIn("file:///", md_text)

                    # Verify replay via existing headless CLI succeeds!
                    replay_dir = tmp_path / "replay"
                    replay_code = run_recipe_cli(["--recipe", str(processed_tas), "--out", str(replay_dir)])
                    self.assertEqual(replay_code, 0)
                finally:
                    server.stop()
                    self.assertFalse(state_path.exists())
                    for attr in ("_bridge_bg_dialog", "_chirp_window", "_bridge_diff_dialog"):
                        dlg = getattr(win, attr, None)
                        if dlg is not None:
                            try:
                                dlg.close()
                            except Exception:
                                pass
                    win.new_project(confirm=False)
                    win.close()
                    qt_app.processEvents()


    def test_ctl_chirp_monotone_parser(self):
        from ta_analyzer.ctl import _build_parser
        parser = _build_parser()
        default_args = parser.parse_args(["chirp"])
        self.assertEqual(default_args.monotone, "increasing")
        none_args = parser.parse_args(["chirp", "--monotone", "none"])
        self.assertEqual(none_args.monotone, "none")
        auto_args = parser.parse_args(["chirp", "--monotone", "auto"])
        self.assertEqual(auto_args.monotone, "auto")
        dec_args = parser.parse_args(["chirp", "--monotone", "decreasing"])
        self.assertEqual(dec_args.monotone, "decreasing")

    def test_launch_gui_injects_src_pythonpath(self):
        client = BridgeClient(state_path=str(Path(tempfile.gettempdir()) / "easyta_test_bridge.json"))
        env_without_pp = {k: v for k, v in os.environ.items() if k.upper() != "PYTHONPATH"}
        expected_src = os.path.normcase(os.path.abspath(str(SRC)))
        with mock.patch.dict(os.environ, env_without_pp, clear=True), \
                mock.patch("ta_analyzer.bridge.client.subprocess.Popen") as popen_mock:
            client.launch_gui()
            popen_mock.assert_called_once()
            spawned_env = popen_mock.call_args.kwargs["env"]
            self.assertEqual(spawned_env["TA_BRIDGE"], "1")
            self.assertEqual(spawned_env["TA_BRIDGE_STATE_PATH"], client.state_path)
            pp_entries = [
                os.path.normcase(os.path.abspath(p))
                for p in spawned_env.get("PYTHONPATH", "").split(os.pathsep)
                if p
            ]
            self.assertIn(expected_src, pp_entries)


if __name__ == "__main__":
    unittest.main()
