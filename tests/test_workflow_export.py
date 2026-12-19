# -*- coding: utf-8 -*-
"""Tests for core.workflow_export dual-location exports and source links."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from ta_analyzer.cli import run_recipe_cli
from ta_analyzer.core.data import Dataset, write_dataset_csv
from ta_analyzer.core.kernel import ensure_not_source_file
from ta_analyzer.core.pipeline import apply_pipeline_steps
from ta_analyzer.core.workflow_export import (
    build_headless_project_payload,
    export_workflow_bundle,
)


def _make_synthetic_csv(path):
    wl = np.linspace(450.0, 650.0, 21)
    times = np.array([-5.0, -3.0, -1.0, -0.5, 0.0, 0.5, 1.0, 2.0, 5.0, 10.0])
    t_grid = times[None, :]
    wl_grid = wl[:, None]
    data = 0.002 + np.where(
        t_grid >= 0.0,
        -0.01 * np.exp(-t_grid / 4.0) * np.exp(-((wl_grid - 550.0) / 40.0) ** 2),
        0.0,
    )
    ds = Dataset.derived(times, wl, data, path.name)
    write_dataset_csv(str(path), ds)
    return path


class WorkflowExportTests(unittest.TestCase):
    def test_export_workflow_bundle_dual_location_and_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            raw_csv = _make_synthetic_csv(tmp_path / "sample.csv")
            raw_ds = Dataset(str(raw_csv))
            steps = [
                {
                    "id": "n1",
                    "op": "background_subtract",
                    "inputs": ["s1"],
                    "params": {"n_first": 3},
                }
            ]
            created, _report = apply_pipeline_steps({"s1": raw_ds}, steps, check=False)
            out_ds = created[-1]

            manifest = export_workflow_bundle(
                primary_dir=str(tmp_path),
                stem="sample",
                datasets_to_export=[(out_ds, "_bgsub")],
                source_records=[{"id": "s1", "path": str(raw_csv), "name": raw_csv.name}],
                pipeline=steps,
                keep_processed_copy=True,
                diagnostics={"bg": {"n_frames": 3}},
            )

            primary_dir = Path(manifest["primary_dir"])
            processed_dir = Path(manifest["processed_dir"])
            self.assertEqual(primary_dir, tmp_path)
            self.assertEqual(processed_dir, tmp_path / "processed")

            for folder, expected_rel in (
                (primary_dir, "sample.csv"),
                (processed_dir, os.path.join("..", "sample.csv")),
            ):
                self.assertTrue((folder / "sample_bgsub.csv").is_file())
                tas_path = folder / "sample_workflow.tas"
                md_path = folder / "sample_workflow.md"
                log_path = folder / "sample_log.txt"
                self.assertTrue(tas_path.is_file())
                self.assertTrue(md_path.is_file())
                self.assertTrue(log_path.is_file())

                payload = json.loads(tas_path.read_text(encoding="utf-8"))
                self.assertEqual(payload["format"], "TA Analyzer Project")
                self.assertEqual(payload["sources"][0]["path"], os.path.abspath(str(raw_csv)))
                self.assertEqual(payload["sources"][0]["rel_path"], expected_rel)
                resolved = os.path.abspath(os.path.join(str(folder), payload["sources"][0]["rel_path"]))
                self.assertEqual(resolved, os.path.abspath(str(raw_csv)))

                md_text = md_path.read_text(encoding="utf-8")
                expected_posix = expected_rel.replace("\\", "/")
                self.assertIn(f"[{expected_rel}]({expected_posix})", md_text)
                self.assertIn("file:///", md_text)
                self.assertIn(payload["sources"][0]["sha256"], md_text)

            replay_out = tmp_path / "replay_out"
            code = run_recipe_cli([
                "--recipe", str(processed_dir / "sample_workflow.tas"),
                "--out", str(replay_out),
            ])
            self.assertEqual(code, 0)
            self.assertTrue((replay_out / "sample_bgsub.csv").is_file())

    def test_export_workflow_refuses_overwrite_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            raw_csv = _make_synthetic_csv(tmp_path / "sample.csv")
            raw_ds = Dataset(str(raw_csv))
            with self.assertRaises(ValueError):
                ensure_not_source_file(str(raw_csv), [str(raw_csv)])
            with self.assertRaises(ValueError):
                export_workflow_bundle(
                    primary_dir=str(tmp_path),
                    stem="sample",
                    datasets_to_export=[(raw_ds, "sample.csv")],
                    source_records=[str(raw_csv)],
                    pipeline=[],
                    keep_processed_copy=False,
                )

    def test_build_headless_project_payload_handles_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            raw_csv = _make_synthetic_csv(tmp_path / "data.csv")
            target = tmp_path / "processed" / "data_workflow.tas"
            payload = build_headless_project_payload([str(raw_csv)], [], str(target))
            self.assertEqual(payload["sources"][0]["rel_path"], os.path.join("..", "data.csv"))
            self.assertEqual(payload["current_node"], "s1")


if __name__ == "__main__":
    unittest.main()
