# -*- coding: utf-8 -*-
"""Tests for zero-dependency stdio MCP server (`mcp_server.py`)."""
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

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MPLBACKEND", "Agg")

from ta_analyzer.bridge.client import BridgeClient
from ta_analyzer.core.data import Dataset, write_dataset_csv
from ta_analyzer.mcp_server import TOOLS, _read_message, _write_message, handle_rpc_message

try:
    from PySide6 import QtCore
    from ta_analyzer.bridge.server import BridgeServer
    from ta_analyzer.io import prefs as prefs_mod
    from ta_analyzer.ui_qt.app import create_app
    _QT_OK = True
except Exception:                           # pragma: no cover
    _QT_OK = False


def _make_csv(path):
    wl = np.linspace(480.0, 620.0, 30)
    times = np.concatenate([
        np.linspace(-2.0, -0.5, 8),
        np.linspace(-0.2, 2.0, 36),
        np.linspace(2.5, 10.0, 12),
    ])
    x = (wl - 550.0) / 70.0
    t0 = 0.2 + 0.2 * x
    dt = times[None, :] - t0[:, None]
    data = -0.02 * 0.5 * (1.0 + np.tanh(dt / 0.08)) * np.exp(-np.maximum(dt, 0.0) / 6.0) + 0.0015
    write_dataset_csv(str(path), Dataset.derived(times, wl, data, path.name))
    return path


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


class McpProtocolTests(unittest.TestCase):
    def test_handshake_tools_list_and_framing(self):
        client = BridgeClient(state_path=os.path.join(tempfile.gettempdir(), "unused_easyta_bridge.json"))
        init_resp = handle_rpc_message(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
            client,
            auto_launch=False,
        )
        self.assertEqual(init_resp["result"]["protocolVersion"], "2025-03-26")
        self.assertIn("tools", init_resp["result"]["capabilities"])

        notif = handle_rpc_message({"jsonrpc": "2.0", "method": "notifications/initialized"}, client, auto_launch=False)
        self.assertIsNone(notif)

        ping_resp = handle_rpc_message({"jsonrpc": "2.0", "id": 2, "method": "ping"}, client, auto_launch=False)
        self.assertEqual(ping_resp["result"], {})

        list_resp = handle_rpc_message({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}, client, auto_launch=False)
        names = [t["name"] for t in list_resp["result"]["tools"]]
        self.assertEqual(len(names), len(TOOLS))
        self.assertEqual(len(names), 18)
        for required in (
            "ta_open_data", "ta_get_state", "ta_background", "ta_crop", "ta_chirp",
            "ta_polarization", "ta_set_view", "ta_open_dialog", "ta_capture_view",
            "ta_export_workflow", "ta_batch_run",
            "ta_average_curve", "ta_fit_kinetics", "ta_fit_spin",
            "ta_analyze_advanced", "ta_export_external",
        ):
            self.assertIn(required, names)

        tools_by_name = {t["name"]: t for t in list_resp["result"]["tools"]}
        self.assertEqual(
            tools_by_name["ta_chirp"]["inputSchema"]["properties"]["monotone"]["default"],
            "increasing",
        )
        self.assertEqual(
            tools_by_name["ta_batch_run"]["inputSchema"]["properties"]["chirp_monotone"]["default"],
            "increasing",
        )

        # Verify both newline and Content-Length framing round-trip.
        buf = io.BytesIO()
        _write_message(buf, {"jsonrpc": "2.0", "id": 9, "method": "ping"}, "content-length")
        buf.seek(0)
        msg, framing = _read_message(buf)
        self.assertEqual(framing, "content-length")
        self.assertEqual(msg["id"], 9)

        buf2 = io.BytesIO()
        _write_message(buf2, {"jsonrpc": "2.0", "id": 10, "method": "ping"}, "newline")
        buf2.seek(0)
        msg2, framing2 = _read_message(buf2)
        self.assertEqual(framing2, "newline")
        self.assertEqual(msg2["id"], 10)

    def test_mcp_headless_batch_run_tool(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            csv_path = _make_csv(tmp_path / "m_sample.csv")
            client = BridgeClient(state_path=str(tmp_path / "none.json"))
            resp = handle_rpc_message(
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {
                        "name": "ta_batch_run",
                        "arguments": {
                            "inputs": [str(csv_path)],
                            "bg_mode": "time_window",
                            "bg_t_max": -0.5,
                            "chirp": "auto",
                            "chirp_monotone": "none",
                        },
                    },
                },
                client,
                auto_launch=False,
            )
            self.assertFalse(resp["result"]["isError"])
            data = json.loads(resp["result"]["content"][0]["text"])
            self.assertEqual(data["counts"]["failed"], 0)
            tas_path = tmp_path / "processed" / "m_sample_workflow.tas"
            self.assertTrue(tas_path.is_file())
            tas = json.loads(tas_path.read_text(encoding="utf-8"))
            chirp_step = next(s for s in tas["pipeline"] if s["op"] == "chirp_correct")
            self.assertEqual(chirp_step["params"]["detect"]["monotone"], "none")

    @unittest.skipUnless(_QT_OK, "PySide6 unavailable")
    def test_mcp_live_bridge_tools_and_image_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            state_path = tmp_path / "bridge.json"
            prefs_path = tmp_path / "prefs.json"
            csv_path = _make_csv(tmp_path / "live_sample.csv")
            with mock.patch.dict(os.environ, {
                "TA_BRIDGE": "0",
                "TA_BRIDGE_STATE_PATH": str(state_path),
                prefs_mod.PREFS_ENV_VAR: str(prefs_path),
            }):
                qt_app, win = create_app(["easyTA"])
                server = BridgeServer(win, state_path=str(state_path)).start()
                try:
                    client = BridgeClient(state_path=str(state_path))

                    open_resp = _run_in_thread(
                        qt_app,
                        lambda: handle_rpc_message({
                            "jsonrpc": "2.0", "id": 10, "method": "tools/call",
                            "params": {"name": "ta_open_data", "arguments": {"paths": [str(csv_path)]}},
                        }, client, auto_launch=False),
                    )
                    self.assertFalse(open_resp["result"]["isError"])

                    bg_prev = _run_in_thread(
                        qt_app,
                        lambda: handle_rpc_message({
                            "jsonrpc": "2.0", "id": 11, "method": "tools/call",
                            "params": {"name": "ta_background", "arguments": {"mode": "time_window", "t_max": -0.5, "apply": False, "show_dialog": True}},
                        }, client, auto_launch=False),
                    )
                    self.assertFalse(bg_prev["result"]["isError"])
                    bg_apply = _run_in_thread(
                        qt_app,
                        lambda: handle_rpc_message({
                            "jsonrpc": "2.0", "id": 12, "method": "tools/call",
                            "params": {"name": "ta_background", "arguments": {"apply": True}},
                        }, client, auto_launch=False),
                    )
                    self.assertFalse(bg_apply["result"]["isError"])

                    view_resp = _run_in_thread(
                        qt_app,
                        lambda: handle_rpc_message({
                            "jsonrpc": "2.0", "id": 121, "method": "tools/call",
                            "params": {
                                "name": "ta_set_view",
                                "arguments": {"time_scale": "linlog", "linlog_threshold_ps": 1.5, "wl_range": [450, 620]},
                            },
                        }, client, auto_launch=False),
                    )
                    self.assertFalse(view_resp["result"]["isError"])
                    vdata = json.loads(view_resp["result"]["content"][0]["text"])
                    self.assertEqual(vdata["view"]["heatmap_time_scale"], "linlog")
                    self.assertAlmostEqual(vdata["view"]["linlog_threshold_ps"], 1.5)

                    crop_prev = _run_in_thread(
                        qt_app,
                        lambda: handle_rpc_message({
                            "jsonrpc": "2.0", "id": 122, "method": "tools/call",
                            "params": {"name": "ta_crop", "arguments": {"wl_min": 460, "wl_max": 600, "apply": False, "show_dialog": True}},
                        }, client, auto_launch=False),
                    )
                    self.assertFalse(crop_prev["result"]["isError"])
                    crop_apply = _run_in_thread(
                        qt_app,
                        lambda: handle_rpc_message({
                            "jsonrpc": "2.0", "id": 123, "method": "tools/call",
                            "params": {"name": "ta_crop", "arguments": {"apply": True}},
                        }, client, auto_launch=False),
                    )
                    self.assertFalse(crop_apply["result"]["isError"])

                    snap_resp = _run_in_thread(
                        qt_app,
                        lambda: handle_rpc_message({
                            "jsonrpc": "2.0", "id": 13, "method": "tools/call",
                            "params": {"name": "ta_capture_view", "arguments": {"target": "heatmap", "include_image": True}},
                        }, client, auto_launch=False),
                    )
                    self.assertFalse(snap_resp["result"]["isError"])
                    content = snap_resp["result"]["content"]
                    self.assertEqual(len(content), 2)
                    self.assertEqual(content[1]["type"], "image")
                    self.assertEqual(content[1]["mimeType"], "image/png")
                    self.assertGreater(len(content[1]["data"]), 100)

                    exp_resp = _run_in_thread(
                        qt_app,
                        lambda: handle_rpc_message({
                            "jsonrpc": "2.0", "id": 14, "method": "tools/call",
                            "params": {"name": "ta_export_workflow", "arguments": {}},
                        }, client, auto_launch=False),
                    )
                    self.assertFalse(exp_resp["result"]["isError"])
                    self.assertTrue((tmp_path / "processed" / "live_sample_workflow.tas").is_file())
                finally:
                    server.stop()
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


if __name__ == "__main__":
    unittest.main()
