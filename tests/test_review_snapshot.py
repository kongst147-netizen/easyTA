# -*- coding: utf-8 -*-
"""Synthetic-data unit tests for `easyTA batch preview` (zero Qt, quality gates, snapshots)."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from ta_analyzer.batch_cli import run_batch_cli
from ta_analyzer.cli import run_recipe_cli
from ta_analyzer.core.data import Dataset, write_dataset_csv


def _write_synthetic_ta(path, *, scale=1.0, spin_amp=0.0, spin_tau_ps=3.0, bg_offset=0.0015, seed=7):
    rng = np.random.default_rng(seed)
    wl = np.linspace(460.0, 580.0, 41)
    times = np.concatenate([
        np.linspace(-1.2, -0.25, 12),
        np.linspace(-0.2, 1.8, 36),
        np.geomspace(2.0, 450.0, 38),
    ])
    x = (wl - 520.0) / 60.0
    t0 = 0.05 + 0.14 * x + 0.05 * x ** 2
    dt = times[None, :] - t0[:, None]
    rise = 0.5 * (1.0 + np.tanh(dt / 0.04))
    pos_dt = np.maximum(dt, 0.0)
    exc = 0.35 * np.exp(-pos_dt / 12.0) + 0.65 * np.exp(-pos_dt / 220.0)
    spin = spin_amp * np.exp(-pos_dt / spin_tau_ps)
    band = np.exp(-((wl[:, None] - 520.0) / 28.0) ** 2)
    noise = rng.normal(0.0, 1.0e-4, size=(wl.size, times.size))
    data = scale * (-0.025 * rise * (exc + spin) * band) + noise + bg_offset
    write_dataset_csv(str(path), Dataset.derived(times, wl, data, path.name))
    return path


class ReviewSnapshotTests(unittest.TestCase):
    def test_preview_imports_without_pyside6(self):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC)
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys, ta_analyzer.batch_cli, ta_analyzer.core.review_snapshot; "
                "assert 'PySide6' not in sys.modules; "
                "assert 'matplotlib.pyplot' not in sys.modules",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)

    def test_packaged_spec_registers_review_snapshot(self):
        spec_text = (ROOT / "packaging" / "main_onedir.spec").read_text(encoding="utf-8")
        self.assertIn('"ta_analyzer.core.review_snapshot"', spec_text)

    def test_preview_execution_never_imports_pyplot_or_pyside6(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            raw_csv = _write_synthetic_ta(tmp_path / "run.csv", seed=3)
            snap_dir = tmp_path / "snaps"
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC)
            code = (
                "import sys; "
                "from ta_analyzer.batch_cli import run_batch_cli; "
                f"rc = run_batch_cli(['preview', r'{raw_csv}', '--snapshot-dir', r'{snap_dir}', '--bg-t-max', '-0.25', '--fit-exciton']); "
                "assert rc == 0; "
                "assert 'PySide6' not in sys.modules, 'PySide6 loaded'; "
                "assert 'matplotlib.pyplot' not in sys.modules, 'matplotlib.pyplot loaded'"
            )
            proc = subprocess.run(
                [sys.executable, "-c", code],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)

    def test_single_channel_preview_and_skip_scans(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            raw_dir = tmp_path / "raw"
            raw_dir.mkdir()
            snap_dir = tmp_path / "snaps"
            _write_synthetic_ta(raw_dir / "sample.csv", seed=1)
            _write_synthetic_ta(raw_dir / "sample_scan1.csv", seed=2)
            (raw_dir / "notes.txt").write_text("skip me", encoding="utf-8")
            before_files = set(os.listdir(raw_dir))

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = run_batch_cli([
                    "preview", str(raw_dir),
                    "--snapshot-dir", str(snap_dir),
                    "--bg-t-max", "-0.25",
                    "--fit-exciton",
                ])
            self.assertEqual(code, 0, msg=buf.getvalue())
            payload = json.loads(buf.getvalue())
            self.assertIn(payload["gate_status"], ("green", "yellow"))
            self.assertEqual(payload["stages"]["chirp"][0]["monotone"], "increasing")
            self.assertEqual(len(payload["stage0"]["selected"]), 1)
            self.assertEqual(len(payload["stage0"]["skipped"]), 2)
            self.assertEqual(len(payload["stages"]["ta_overview"]), 1)
            self.assertTrue((snap_dir / "01_background.png").is_file())
            self.assertTrue((snap_dir / "02_chirp.png").is_file())
            self.assertTrue((snap_dir / "03_ta_overview.png").is_file())
            self.assertTrue((snap_dir / "04_exciton_fit.png").is_file())
            self.assertTrue((snap_dir / "preview_workflow.tas").is_file())
            self.assertTrue((snap_dir / "preview_summary.json").is_file())
            # Zero files written into the raw data directory
            self.assertEqual(set(os.listdir(raw_dir)), before_files)
            # Also verify --chirp-monotone none passes through preview cleanly
            snap_none = tmp_path / "snaps_none"
            buf_none = io.StringIO()
            with contextlib.redirect_stdout(buf_none):
                code_none = run_batch_cli([
                    "preview", str(raw_dir),
                    "--snapshot-dir", str(snap_none),
                    "--bg-t-max", "-0.25",
                    "--chirp-monotone", "none",
                ])
            self.assertEqual(code_none, 0, msg=buf_none.getvalue())
            payload_none = json.loads(buf_none.getvalue())
            self.assertEqual(payload_none["stages"]["chirp"][0]["monotone"], "none")
            # Preview .tas replays cleanly
            replay_dir = tmp_path / "replay"
            self.assertEqual(
                run_recipe_cli(["--recipe", str(snap_dir / "preview_workflow.tas"), "--out", str(replay_dir)]),
                0,
            )

    def test_paired_circular_preview_full_diagnostics(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            raw_dir = tmp_path / "pair"
            raw_dir.mkdir()
            snap_dir = tmp_path / "snaps"
            # Intentionally put weaker Cross channel first to verify auto Co/Cross ordering
            f_cross = _write_synthetic_ta(raw_dir / "angle_224.csv", scale=1.0 / 1.2, spin_amp=-0.12, spin_tau_ps=3.0, seed=11)
            f_co = _write_synthetic_ta(raw_dir / "angle_314.csv", scale=1.0, spin_amp=0.12, spin_tau_ps=3.0, seed=12)
            before_files = set(os.listdir(raw_dir))

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = run_batch_cli([
                    "preview", str(f_cross), str(f_co),
                    "--snapshot-dir", str(snap_dir),
                    "--mode", "circular",
                    "--bg-t-max", "-0.25",
                    "--fit-exciton",
                    "--fit-spin",
                ])
            self.assertEqual(code, 0, msg=buf.getvalue())
            payload = json.loads(buf.getvalue())
            self.assertIn(payload["gate_status"], ("green", "yellow"))
            for key in (
                "background",
                "chirp",
                "ta_overview",
                "exciton_fit",
                "circular_spectra",
                "circular_norm_kinetics",
                "spin_fit",
            ):
                self.assertTrue(Path(payload["snapshots"][key]).is_file(), msg=f"missing snapshot {key}")

            pol = payload["stages"]["polarization"]
            self.assertTrue(pol["pair_evidence"]["swapped"])
            self.assertEqual(len(payload["stages"]["ta_overview"]), 3)
            ov_ids = {item["node_id"] for item in payload["stages"]["ta_overview"]}
            expected_ids = {c["node_id"] for c in payload["stages"]["chirp"]} | {pol["nodes"]["average"]}
            self.assertEqual(ov_ids, expected_ids)
            self.assertAlmostEqual(pol["scale_b"], 1.2, delta=0.08)
            self.assertEqual(pol["calibrate_region"][2], 100.0)
            self.assertAlmostEqual(pol["calibrate_region"][3], 450.0, delta=1.0)
            self.assertIn("residual_stats", pol)
            self.assertIn("drift_check", pol)

            exc_models = payload["stages"]["fits"]["exciton"]["models"]
            self.assertTrue(any(m.get("summary", {}).get("converged") for m in exc_models))
            conv_exc = next(m for m in exc_models if m.get("summary", {}).get("converged") and m["model"] == "2-exp")
            self.assertIsNotNone(conv_exc["summary"]["average_lifetimes"]["amplitude_weighted_ps"])
            self.assertEqual(len(conv_exc["amplitude_pct"]), 2)
            self.assertAlmostEqual(sum(conv_exc["amplitude_pct"]), 100.0, places=3)
            self.assertEqual(len(conv_exc["diagnostics"]["segments"]), 3)

            spin_models = payload["stages"]["fits"]["spin"]["ratio_models"]
            conv_spin = [m for m in spin_models if m.get("diagnostics") is not None]
            self.assertTrue(conv_spin)
            for sm in conv_spin:
                self.assertTrue(sm["amplitude_pct"])
                self.assertAlmostEqual(sum(sm["amplitude_pct"]), 100.0, places=3)
            diff_models = payload["stages"]["fits"]["spin"]["difference_models"]
            conv_diff = [m for m in diff_models if m.get("summary", {}).get("converged")]
            self.assertTrue(conv_diff)
            for dm in conv_diff:
                self.assertTrue(dm["amplitude_pct"])
                self.assertAlmostEqual(sum(dm["amplitude_pct"]), 100.0, places=3)
            self.assertEqual(set(os.listdir(raw_dir)), before_files)

    def test_red_flag_circuit_breaker_stops_before_downstream(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            raw_dir = tmp_path / "pair"
            raw_dir.mkdir()
            snap_dir = tmp_path / "snaps"
            f1 = _write_synthetic_ta(raw_dir / "ch1.csv", scale=1.0, spin_amp=0.1, seed=21)
            f2 = _write_synthetic_ta(raw_dir / "ch2.csv", scale=0.9, spin_amp=-0.1, seed=22)
            before_files = set(os.listdir(raw_dir))

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = run_batch_cli([
                    "preview", str(f1), str(f2),
                    "--snapshot-dir", str(snap_dir),
                    "--mode", "circular",
                    "--bg-t-max", "-0.25",
                    "--max-chirp-rms-fs", "0.0001",
                    "--fit-exciton",
                    "--fit-spin",
                ])
            self.assertEqual(code, 2)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["gate_status"], "red")
            self.assertEqual(payload["stopped_at"], "chirp")
            self.assertTrue((snap_dir / "preview_workflow.tas").is_file())
            self.assertNotIn("circular_spectra", payload["snapshots"])
            self.assertNotIn("ta_overview", payload["snapshots"])
            self.assertNotIn("exciton_fit", payload["snapshots"])
            self.assertNotIn("spin_fit", payload["snapshots"])
            self.assertEqual(set(os.listdir(raw_dir)), before_files)


if __name__ == "__main__":
    unittest.main()
