# -*- coding: utf-8 -*-
"""Tests for headless bulk CLI (`batch_cli.py`): zero Qt, auto/ref chirp, pairing, triage."""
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


def _write_chirped_csv(path, *, offset_ps=0.0, scale=1.0, bg_offset=0.002):
    rng = np.random.default_rng(42)
    wl = np.linspace(480.0, 620.0, 36)
    times = np.concatenate([
        np.linspace(-2.0, -0.5, 16),
        np.linspace(-0.4, 1.8, 60),
        np.linspace(2.2, 12.0, 14),
    ])
    x = (wl - 550.0) / 70.0
    t0 = 0.25 + offset_ps + 0.22 * x + 0.08 * x ** 2
    dt = times[None, :] - t0[:, None]
    rise = 0.5 * (1.0 + np.tanh(dt / 0.05))
    decay = np.exp(-np.maximum(dt, 0.0) / 6.0)
    band = np.exp(-((wl[:, None] - 550.0) / 80.0) ** 2) * 0.7 + 0.3
    noise = rng.normal(0.0, 1.5e-4, size=(wl.size, times.size))
    data = scale * (-0.02 * rise * decay * band + noise) + bg_offset
    write_dataset_csv(str(path), Dataset.derived(times, wl, data, path.name))
    return path


class BatchCliTests(unittest.TestCase):
    def test_batch_cli_imports_without_pyside6(self):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC)
        proc = subprocess.run(
            [sys.executable, "-c", "import sys, ta_analyzer.batch_cli; assert 'PySide6' not in sys.modules"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)

    def test_batch_auto_chirp_then_ref_chirp_with_offset(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            data_dir = tmp_path / "raw"
            data_dir.mkdir()
            f1 = _write_chirped_csv(data_dir / "s1.csv", offset_ps=0.0)
            f2 = _write_chirped_csv(data_dir / "s2.csv", offset_ps=0.12)

            # 1. Auto-chirp batch run over raw directory
            out_buf = io.StringIO()
            with contextlib.redirect_stdout(out_buf):
                code = run_batch_cli([
                    "run", str(data_dir),
                    "--bg-mode", "time_window",
                    "--bg-t-max", "-0.5",
                    "--bg-estimator", "trimmed_3sigma",
                    "--chirp", "auto",
                ])
            self.assertEqual(code, 0)
            payload = json.loads(out_buf.getvalue())
            self.assertEqual(payload["counts"]["total"], 2)
            self.assertEqual(payload["counts"]["failed"], 0)
            self.assertTrue(Path(payload["summary_json"]).is_file())
            self.assertTrue(Path(payload["summary_csv"]).is_file())

            # Dual-location export verified for f1
            self.assertTrue((data_dir / "s1_bgsub_chirpcorr.csv").is_file())
            self.assertTrue((data_dir / "s1_workflow.tas").is_file())
            self.assertTrue((data_dir / "s1_workflow.md").is_file())
            self.assertTrue((data_dir / "processed" / "s1_bgsub_chirpcorr.csv").is_file())
            processed_tas = data_dir / "processed" / "s1_workflow.tas"
            self.assertTrue(processed_tas.is_file())
            s1_tas_data = json.loads(processed_tas.read_text(encoding="utf-8"))
            chirp_step = next(s for s in s1_tas_data["pipeline"] if s["op"] == "chirp_correct")
            self.assertEqual(chirp_step["params"]["detect"]["monotone"], "increasing")
            processed_md = (data_dir / "processed" / "s1_workflow.md").read_text(encoding="utf-8")
            self.assertIn("../s1.csv", processed_md)
            self.assertIn("file:///", processed_md)

            # Verify --chirp-monotone none is recorded cleanly in .tas
            none_out_dir = tmp_path / "none_out"
            out_buf_none = io.StringIO()
            with contextlib.redirect_stdout(out_buf_none):
                code_none = run_batch_cli([
                    "run", str(f1),
                    "--bg-mode", "time_window",
                    "--bg-t-max", "-0.5",
                    "--chirp", "auto",
                    "--chirp-monotone", "none",
                    "--out-dir", str(none_out_dir),
                ])
            self.assertEqual(code_none, 0)
            none_tas = json.loads((none_out_dir / "s1_workflow.tas").read_text(encoding="utf-8"))
            none_chirp_step = next(s for s in none_tas["pipeline"] if s["op"] == "chirp_correct")
            self.assertEqual(none_chirp_step["params"]["detect"]["monotone"], "none")

            # Replay generated .tas via existing CLI
            replay_dir = tmp_path / "replay"
            self.assertEqual(
                run_recipe_cli(["--recipe", str(processed_tas), "--out", str(replay_dir)]),
                0,
            )

            # 2. Reuse validated chirp curve on f2 with per-file reference offset
            ref_out_dir = tmp_path / "ref_out"
            out_buf2 = io.StringIO()
            with contextlib.redirect_stdout(out_buf2):
                code2 = run_batch_cli([
                    "run", str(f2),
                    "--bg-mode", "time_window",
                    "--bg-t-max", "-0.5",
                    "--chirp", "ref",
                    "--chirp-ref", str(data_dir / "s1_workflow.tas"),
                    "--chirp-ref-offset",
                    "--out-dir", str(ref_out_dir),
                ])
            self.assertEqual(code2, 0)
            ref_payload = json.loads(out_buf2.getvalue())
            self.assertEqual(ref_payload["counts"]["failed"], 0)
            self.assertTrue((ref_out_dir / "s2_bgsub_chirpcorr.csv").is_file())
            self.assertTrue((ref_out_dir / "processed" / "s2_workflow.tas").is_file())

    def test_batch_pairs_manifest_and_review_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            co = _write_chirped_csv(tmp_path / "p_Co.csv", scale=1.2)
            cr = _write_chirped_csv(tmp_path / "p_Cross.csv", scale=0.8)
            manifest = tmp_path / "pairs.csv"
            manifest.write_text(
                "a,b,mode,output,calibrate_region,calibrate_method\n"
                f"{co.name},{cr.name},circular,polarization,500;580;2.0;10.0,mean\n",
                encoding="utf-8",
            )
            out_buf = io.StringIO()
            with contextlib.redirect_stdout(out_buf):
                code = run_batch_cli([
                    "run",
                    "--pairs-manifest", str(manifest),
                    "--bg-mode", "time_window",
                    "--bg-t-max", "-0.5",
                    "--chirp", "auto",
                ])
            self.assertEqual(code, 0)
            res = json.loads(out_buf.getvalue())
            self.assertEqual(res["counts"]["total"], 1)
            self.assertEqual(res["counts"]["failed"], 0)
            self.assertTrue((tmp_path / "processed" / "p_Co_polarization_workflow.tas").is_file())

            # Test review-list filters review/failed items cleanly
            fake_summary = tmp_path / "custom_summary.json"
            fake_summary.write_text(json.dumps({
                "items": [
                    {"source": "a.csv", "status": "ok"},
                    {"source": "b.csv", "status": "review"},
                    {"source": "c.csv", "status": "failed"},
                ]
            }), encoding="utf-8")
            rev_buf = io.StringIO()
            with contextlib.redirect_stdout(rev_buf):
                rc = run_batch_cli(["review-list", str(fake_summary)])
            self.assertEqual(rc, 0)
            rev = json.loads(rev_buf.getvalue())
            self.assertEqual(rev["count"], 2)
            self.assertEqual([i["source"] for i in rev["items"]], ["b.csv", "c.csv"])

    def test_batch_checkpoint_saved_on_chirp_failure_and_resumable(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            # 1. Single file: background succeeds, pure-noise signal fails auto_chirp.
            rng = np.random.default_rng(7)
            wl = np.linspace(480.0, 620.0, 25)
            times = np.linspace(-2.0, 5.0, 40)
            noise = rng.normal(0.003, 1e-4, size=(wl.size, times.size))
            noise_csv = tmp_path / "noisy_only.csv"
            write_dataset_csv(str(noise_csv), Dataset.derived(times, wl, noise, noise_csv.name))

            out_buf = io.StringIO()
            with contextlib.redirect_stdout(out_buf):
                code = run_batch_cli([
                    "run", str(noise_csv),
                    "--bg-mode", "time_window",
                    "--bg-t-max", "-0.5",
                    "--bg-estimator", "mean",
                    "--chirp", "auto",
                ])
            self.assertEqual(code, 1)
            payload = json.loads(out_buf.getvalue())
            item = payload["items"][0]
            self.assertEqual(item["status"], "failed")
            self.assertEqual(item["failed_stage"], "chirp")
            self.assertIsNotNone(item["bg_after_mod"])
            self.assertLess(abs(item["bg_after_mod"]), 0.05)

            ckpt_path = Path(item["checkpoint_tas"])
            self.assertTrue(ckpt_path.is_file())
            ckpt = json.loads(ckpt_path.read_text(encoding="utf-8"))
            self.assertEqual(ckpt["format"], "TA Analyzer Project")
            self.assertEqual(len(ckpt["pipeline"]), 1)
            self.assertEqual(ckpt["pipeline"][0]["op"], "background_subtract")
            self.assertEqual(ckpt["current_node"], "n1")

            # Checkpoint replays cleanly via existing --recipe CLI.
            replay_dir = tmp_path / "ckpt_replay"
            self.assertEqual(
                run_recipe_cli(["--recipe", str(ckpt_path), "--out", str(replay_dir)]),
                0,
            )

            # review-list exposes resume_target pointing to checkpoint_tas.
            rev_buf = io.StringIO()
            with contextlib.redirect_stdout(rev_buf):
                rc = run_batch_cli(["review-list", payload["summary_json"]])
            self.assertEqual(rc, 0)
            rev = json.loads(rev_buf.getvalue())
            self.assertEqual(rev["items"][0]["resume_target"], str(ckpt_path))

            # 2. Paired manifest: bg + chirp succeed, polarization calibration fails -> saves both channels.
            co = _write_chirped_csv(tmp_path / "pair_Co.csv", scale=1.2)
            cr = _write_chirped_csv(tmp_path / "pair_Cross.csv", scale=0.8)
            manifest = tmp_path / "bad_pairs.csv"
            # Calibration window far outside measured time range (100..200 ps) triggers failure.
            manifest.write_text(
                "a,b,mode,output,calibrate_region,calibrate_method\n"
                f"{co.name},{cr.name},circular,polarization,500;580;100.0;200.0,mean\n",
                encoding="utf-8",
            )
            pair_buf = io.StringIO()
            with contextlib.redirect_stdout(pair_buf):
                pcode = run_batch_cli([
                    "run",
                    "--pairs-manifest", str(manifest),
                    "--bg-mode", "time_window",
                    "--bg-t-max", "-0.5",
                    "--chirp", "auto",
                ])
            self.assertEqual(pcode, 1)
            pitem = json.loads(pair_buf.getvalue())["items"][0]
            self.assertEqual(pitem["failed_stage"], "polarization")
            pckpt_path = Path(pitem["checkpoint_tas"])
            self.assertTrue(pckpt_path.is_file())
            pckpt = json.loads(pckpt_path.read_text(encoding="utf-8"))
            self.assertEqual(len(pckpt["sources"]), 2)
            self.assertEqual([s["op"] for s in pckpt["pipeline"]], [
                "background_subtract", "chirp_correct",
                "background_subtract", "chirp_correct",
            ])


if __name__ == "__main__":
    unittest.main()
