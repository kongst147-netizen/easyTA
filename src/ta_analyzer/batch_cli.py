# -*- coding: utf-8 -*-
"""Headless bulk CLI (`easyTA batch ...`) for large TA datasets (zero Qt).

Supports:
- `batch run <inputs...>`: background subtraction + auto-chirp (or validated
  reference chirp from a `.tas` workflow with optional per-file `t0` offset) +
  optional two-channel polarization/difference pairing + dual-location export
  (original dir + `processed/` mirror with source links) + `batch_summary.json`
  and `batch_summary.csv`.
- `batch review-list <batch_summary.json>`: list items flagged `review` or
  `failed` so only suspect files need to be opened in the GUI (`ctl open`).
"""
import argparse
import csv
import glob
import json
import os
import sys

import numpy as np

from .cli import load_recipe_payload
from .core import auto_chirp
from .core import batch as batch_core
from .core.data import Dataset
from .core.kernel import (
    CHIRP_HIGH_ORDER_DEFAULTS,
    VIEW_OPS,
    compute_background_preview,
    ensure_not_source_file,
    json_safe,
    matrix_fingerprint,
    pipeline_suffix_chain,
)
from .core.ops import crop as crop_op
from .core.ops import difference as diff_op
from .core.ops import polarization as pol_op
from .core.pipeline import apply_pipeline_steps
from .core.workflow_export import (
    _write_json_file,
    build_headless_project_payload,
    export_workflow_bundle,
    normalize_source_records,
)


class _StageError(Exception):
    """Carry completed upstream steps when a later pipeline stage fails."""

    def __init__(self, stage, steps, current_node, diag, cause):
        super().__init__(str(cause))
        self.stage = str(stage)
        self.steps = list(steps or [])
        self.current_node = current_node
        self.diag = dict(diag or {})
        self.cause = cause


def _write_checkpoint_tas(primary_dir, stem, source_records, steps, current_node):
    """Save completed upstream steps as a resumable `<stem>_checkpoint.tas`."""
    if not steps:
        return None
    norm_sources = normalize_source_records(source_records)
    source_paths = [rec["path"] for rec in norm_sources if rec.get("path")]
    target = os.path.join(os.path.abspath(str(primary_dir)), f"{stem}_checkpoint.tas")
    ensure_not_source_file(target, source_paths)
    payload = build_headless_project_payload(
        norm_sources, steps, target, current_node=current_node,
    )
    _write_json_file(target, payload)
    return os.path.abspath(target)

SUPPORTED_EXTS = (".csv", ".ufs")


def _emit(payload, *, stream=None):
    target = stream or sys.stdout
    target.write(json.dumps(json_safe(payload), ensure_ascii=False, indent=2) + "\n")
    target.flush()


def _parse_excluded(text):
    if not text:
        return ()
    items = []
    for part in str(text).replace("，", ",").split(","):
        part = part.strip()
        if not part:
            continue
        lo_s, hi_s = part.replace("–", "-").split("-", 1)
        items.append([float(lo_s), float(hi_s)])
    return items


def _build_auto_chirp_params(fit_state, output_mode="common", heatmap_mode="common"):
    """Match `ui_qt/chirp_ops._chirp_step_params` without importing Qt."""
    bounds = fit_state.get("bounds")
    params = {
        "method": "auto",
        "detect": json_safe(fit_state.get("detect")),
        "fit": {
            **{k: float(fit_state[k]) for k in ("a", "b", "c") if k in fit_state},
            "rms": float(fit_state.get("rms", 0.0)),
            "manual_points": None,
            "model": json_safe(fit_state["model"]),
        },
        "wl_bounds": [float(bounds[0]), float(bounds[1])] if bounds else None,
        "output_mode": str(output_mode or "common"),
        "heatmap_mode": "individual" if heatmap_mode == "individual" else "common",
    }
    params.update(CHIRP_HIGH_ORDER_DEFAULTS)
    return params


def _load_reference_chirp_step(tas_path, step_number=None):
    payload, _base = load_recipe_payload(tas_path)
    steps = [s for s in (payload.get("pipeline") or []) if isinstance(s, dict)]
    if step_number is not None:
        idx = int(step_number) - 1
        if 0 <= idx < len(steps) and steps[idx].get("op") == "chirp_correct":
            return json_safe(steps[idx].get("params") or {})
        raise ValueError(f"Step {step_number} in {tas_path} is not a chirp_correct step.")
    chirp_steps = [s for s in steps if s.get("op") == "chirp_correct"]
    if not chirp_steps:
        raise ValueError(f"No chirp_correct step found in {tas_path}.")
    return json_safe(chirp_steps[-1].get("params") or {})


def _discover_inputs(items, recursive=False):
    paths = []
    seen = set()

    def _add(p):
        abs_p = os.path.abspath(str(p))
        if not os.path.isfile(abs_p):
            return
        if os.path.splitext(abs_p)[1].lower() not in SUPPORTED_EXTS:
            return
        key = os.path.normcase(abs_p)
        if key in seen:
            return
        seen.add(key)
        paths.append(abs_p)

    for raw in items or ():
        if os.path.isdir(raw):
            if recursive:
                for root, _dirs, files in os.walk(raw):
                    # Skip generated processed/ mirror directories during discovery.
                    _dirs[:] = [d for d in _dirs if d.lower() != "processed"]
                    for name in sorted(files):
                        _add(os.path.join(root, name))
            else:
                for name in sorted(os.listdir(raw)):
                    _add(os.path.join(raw, name))
        elif os.path.isfile(raw):
            _add(raw)
        else:
            for matched in sorted(glob.glob(raw, recursive=recursive)):
                _add(matched)
    return paths


def _default_bg_params(ds, bg_mode, bg_estimator, bg_t_min, bg_t_max, bg_n_first):
    times = np.asarray(ds.times, dtype=float).ravel()
    neg = times[np.isfinite(times) & (times < 0.0)]
    mode = str(bg_mode or "time_window").strip().lower()
    if mode == "none":
        return None
    if mode == "file":
        return {"mode": "dataset"}
    est = str(bg_estimator or "trimmed_3sigma").strip().lower()
    if mode == "time_window" and bg_t_max is None:
        if neg.size > 0:
            bg_t_max = float(neg.max())
        else:
            mode = "first_n"
            bg_n_first = bg_n_first or min(10, max(1, times.size // 5))
    if mode == "first_n":
        n_first = int(bg_n_first or min(10, max(1, times.size // 5)))
        if est == "mean":
            return {"n_first": n_first}
        return {"mode": "first_n", "n_first": n_first, "estimator": est}
    params = {"mode": "time_window", "t_max": float(bg_t_max), "estimator": est}
    if bg_t_min is not None:
        params["t_min"] = float(bg_t_min)
    return params


def _process_single_dataset(
    ds,
    source_id,
    *,
    bg_mode,
    bg_estimator,
    bg_t_min,
    bg_t_max,
    bg_n_first,
    bg_ds,
    chirp_mode,
    chirp_signal,
    chirp_model,
    chirp_excluded,
    chirp_output_mode,
    chirp_heatmap_mode,
    ref_chirp_params,
    chirp_ref_offset,
    chirp_monotone="increasing",
    crop_auto=False,
    crop_noise_ratio=4.0,
    crop_wl=None,
    node_seq_start=1,
):
    """Apply bg + optional crop + chirp steps to one Dataset; returns (out_ds, steps, diag, next_seq)."""
    node_map = {source_id: ds}
    steps = []
    diag = {}
    current_id = source_id
    seq = int(node_seq_start)

    # --- Background subtraction ---
    try:
        bg_params = _default_bg_params(ds, bg_mode, bg_estimator, bg_t_min, bg_t_max, bg_n_first)
        if bg_params is not None:
            node_id = f"n{seq}"
            seq += 1
            if bg_params.get("mode") == "dataset":
                if bg_ds is None:
                    raise ValueError("bg_mode='file' requires --bg-file.")
                bg_node_id = batch_core.BACKGROUND_NODE_ID
                node_map[bg_node_id] = bg_ds
                inputs = [current_id, bg_node_id]
            else:
                inputs = [current_id]
                preview = compute_background_preview(
                    ds.times, ds.wavelengths, ds.data,
                    mode=bg_params.get("mode", "first_n"),
                    n_first=bg_params.get("n_first"),
                    t_min=bg_params.get("t_min"),
                    t_max=bg_params.get("t_max"),
                    estimator=bg_params.get("estimator", "mean"),
                )
                diag["bg"] = {
                    "mode": bg_params.get("mode", "first_n"),
                    "estimator": preview["effective_estimator"],
                    "n_frames": int(preview["n_frames"]),
                    "outlier_count": int(preview["outlier_count"]),
                    "before_mean_mod": float(preview["raw_mean"] * 1000.0) if np.isfinite(preview["raw_mean"]) else None,
                    "after_mean_mod": float(preview["residual_mean"] * 1000.0) if np.isfinite(preview["residual_mean"]) else None,
                    "after_rms_mod": float(preview["residual_rms"] * 1000.0) if np.isfinite(preview["residual_rms"]) else None,
                }
            step = {"id": node_id, "op": "background_subtract", "inputs": inputs, "params": bg_params}
            created, _ = apply_pipeline_steps(node_map, [step], check=False)
            out = created[-1]
            step["verify"] = matrix_fingerprint(out.times, out.wavelengths, out.data)
            steps.append(step)
            current_id = node_id
    except Exception as exc:
        raise _StageError("background", steps, current_id, diag, exc) from exc

    # --- Optional wavelength crop / auto edge-noise exclusion ---
    if crop_wl is not None or crop_auto:
        try:
            cur_ds = node_map[current_id]
            if crop_wl is not None:
                c_lo, c_hi = sorted((float(crop_wl[0]), float(crop_wl[1])))
                crop_params = {"wl_min": c_lo, "wl_max": c_hi}
                det = None
            else:
                det = crop_op.detect_edge_noise_bounds(
                    cur_ds.wavelengths, cur_ds.times, cur_ds.data,
                    noise_ratio=float(crop_noise_ratio),
                )
                crop_params = {
                    "wl_min": det["wl_min"],
                    "wl_max": det["wl_max"],
                    "auto_edge_noise": True,
                    "noise_ratio": float(crop_noise_ratio),
                }
            diag["crop"] = dict(det or crop_params)
            if det is None or det.get("trimmed"):
                node_id = f"n{seq}"
                seq += 1
                step = {"id": node_id, "op": "crop", "inputs": [current_id], "params": crop_params}
                created, _ = apply_pipeline_steps(node_map, [step], check=False)
                out = created[-1]
                step["verify"] = matrix_fingerprint(out.times, out.wavelengths, out.data)
                steps.append(step)
                current_id = node_id
        except Exception as exc:
            raise _StageError("crop", steps, current_id, diag, exc) from exc

    # --- Chirp correction ---
    c_mode = str(chirp_mode or "auto").strip().lower()
    if c_mode != "none":
        try:
            cur_ds = node_map[current_id]
            node_id = f"n{seq}"
            seq += 1
            if c_mode == "auto":
                fit_state = auto_chirp.fit(
                    cur_ds.wavelengths, cur_ds.times, cur_ds.data,
                    mode=chirp_signal, excluded=chirp_excluded or (), choice=chirp_model,
                    monotone=chirp_monotone,
                )
                c_params = _build_auto_chirp_params(
                    fit_state, output_mode=chirp_output_mode, heatmap_mode=chirp_heatmap_mode,
                )
                detect = fit_state.get("detect") or {}
                diag["chirp"] = {
                    "mode": "auto",
                    "quality": detect.get("quality"),
                    "model_kind": (fit_state.get("model") or {}).get("kind"),
                    "monotone": detect.get("monotone"),
                    "monotone_direction": detect.get("monotone_direction"),
                    "rms_ps": float(fit_state["rms"]),
                    "coverage": float(detect.get("coverage")) if detect.get("coverage") is not None else None,
                    "count": detect.get("count"),
                    "total": detect.get("total"),
                }
            elif c_mode == "ref":
                if not isinstance(ref_chirp_params, dict):
                    raise ValueError("--chirp ref requires --chirp-ref <workflow.tas>.")
                c_params = json_safe(ref_chirp_params)
                offset_ps = 0.0
                if chirp_ref_offset:
                    offset_ps = float(auto_chirp.reference_offset(cur_ds, c_params))
                    c_params.setdefault("fit", {})["offset_ps"] = offset_ps
                diag["chirp"] = {
                    "mode": "ref",
                    "quality": "good",
                    "model_kind": ((c_params.get("fit") or {}).get("model") or {}).get("kind", "polynomial"),
                    "rms_ps": (c_params.get("fit") or {}).get("rms"),
                    "coverage": None,
                    "offset_ps": offset_ps,
                }
            else:
                raise ValueError(f"Unknown chirp mode: {chirp_mode}")

            step = {"id": node_id, "op": "chirp_correct", "inputs": [current_id], "params": c_params}
            created, _ = apply_pipeline_steps(node_map, [step], check=False)
            out = created[-1]
            step["verify"] = matrix_fingerprint(out.times, out.wavelengths, out.data)
            steps.append(step)
            current_id = node_id
        except Exception as exc:
            raise _StageError("chirp", steps, current_id, diag, exc) from exc

    return node_map[current_id], steps, diag, seq


def _load_pairs_manifest(path):
    abs_path = os.path.abspath(path)
    base_dir = os.path.dirname(abs_path)
    rows = []
    with open(abs_path, "r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for raw in reader:
            norm = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
            a_path = norm.get("a") or norm.get("data_a") or ""
            b_path = norm.get("b") or norm.get("data_b") or ""
            if not a_path or not b_path:
                continue
            if not os.path.isabs(a_path):
                a_path = os.path.abspath(os.path.join(base_dir, a_path))
            if not os.path.isabs(b_path):
                b_path = os.path.abspath(os.path.join(base_dir, b_path))
            cal_reg = None
            if norm.get("calibrate_region"):
                parts = [float(x) for x in norm["calibrate_region"].replace(";", ",").split(",") if x.strip()]
                if len(parts) == 4:
                    cal_reg = parts
            rows.append({
                "a": a_path,
                "b": b_path,
                "mode": norm.get("mode") or "circular",
                "output": norm.get("output") or "",
                "scale_a": float(norm["scale_a"]) if norm.get("scale_a") else 1.0,
                "scale_b": float(norm["scale_b"]) if norm.get("scale_b") else 1.0,
                "t0_b_ps": float(norm["t0_b_ps"]) if norm.get("t0_b_ps") else 0.0,
                "threshold_od": float(norm["threshold_od"]) if norm.get("threshold_od") else 0.0,
                "calibrate_region": cal_reg,
                "calibrate_method": norm.get("calibrate_method") or "mean",
            })
    return rows


def _write_summary(summary_dir, items):
    os.makedirs(summary_dir, exist_ok=True)
    json_path = os.path.join(summary_dir, "batch_summary.json")
    csv_path = os.path.join(summary_dir, "batch_summary.csv")
    with open(json_path, "w", encoding="utf-8") as handle:
        json.dump(json_safe({"items": items}), handle, ensure_ascii=False, indent=2)
        handle.write("\n")

    fieldnames = [
        "source", "status", "failed_stage", "bg_before_mod", "bg_after_mod",
        "chirp_mode", "chirp_quality", "chirp_model", "chirp_rms_ps",
        "chirp_coverage", "primary_csv", "processed_csv", "workflow_tas",
        "checkpoint_tas", "error",
    ]
    with open(csv_path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for item in items:
            writer.writerow({key: item.get(key) for key in fieldnames})
    return json_path, csv_path


def _cmd_run(args):
    ref_chirp_params = None
    if args.chirp == "ref":
        if not args.chirp_ref:
            raise ValueError("--chirp ref requires --chirp-ref <workflow.tas>.")
        ref_chirp_params = _load_reference_chirp_step(args.chirp_ref, step_number=args.chirp_ref_step)

    bg_ds = Dataset(os.path.abspath(args.bg_file)) if args.bg_file else None
    chirp_excluded = _parse_excluded(args.chirp_exclude)
    keep_processed = not args.no_processed_copy
    summary_items = []
    first_dir = None

    if args.pairs_manifest:
        pair_rows = _load_pairs_manifest(args.pairs_manifest)
        for row in pair_rows:
            label = f"{row['a']} + {row['b']}"
            first_dir = first_dir or os.path.dirname(row["a"])
            mode = row["mode"]
            output = row["output"] or (
                "polarization" if mode == "circular"
                else "anisotropy" if mode == "linear"
                else "difference"
            )
            primary_dir = os.path.abspath(args.out_dir) if args.out_dir else os.path.dirname(row["a"])
            stem = os.path.splitext(os.path.basename(row["a"]))[0] + f"_{output}"
            source_records = [
                {"id": "s1", "path": row["a"], "name": os.path.basename(row["a"])},
                {"id": "s2", "path": row["b"], "name": os.path.basename(row["b"])},
            ]
            completed_steps = []
            last_node = "s1"
            diag_a = {}
            try:
                ds_a = Dataset(row["a"])
                ds_b = Dataset(row["b"])
                out_a, steps_a, diag_a, seq = _process_single_dataset(
                    ds_a, "s1",
                    bg_mode=args.bg_mode, bg_estimator=args.bg_estimator,
                    bg_t_min=args.bg_t_min, bg_t_max=args.bg_t_max, bg_n_first=args.bg_n_first,
                    bg_ds=bg_ds, chirp_mode=args.chirp, chirp_signal=args.chirp_signal,
                    chirp_model=args.chirp_model, chirp_excluded=chirp_excluded,
                    chirp_output_mode=args.chirp_output_mode, chirp_heatmap_mode=args.chirp_heatmap_mode,
                    ref_chirp_params=ref_chirp_params, chirp_ref_offset=args.chirp_ref_offset,
                    chirp_monotone=args.chirp_monotone,
                    crop_auto=args.crop_auto, crop_noise_ratio=args.crop_noise_ratio, crop_wl=args.crop_wl,
                    node_seq_start=1,
                )
                completed_steps = list(steps_a)
                last_node = steps_a[-1]["id"] if steps_a else "s1"
                # For paired channel B, reuse channel A's chirp curve when auto-chirp was used.
                b_chirp_mode = "ref" if args.chirp == "auto" else args.chirp
                b_ref_params = (
                    steps_a[-1]["params"]
                    if args.chirp == "auto" and steps_a and steps_a[-1]["op"] == "chirp_correct"
                    else ref_chirp_params
                )
                out_b, steps_b, _diag_b, seq = _process_single_dataset(
                    ds_b, "s2",
                    bg_mode=args.bg_mode, bg_estimator=args.bg_estimator,
                    bg_t_min=args.bg_t_min, bg_t_max=args.bg_t_max, bg_n_first=args.bg_n_first,
                    bg_ds=bg_ds, chirp_mode=b_chirp_mode, chirp_signal=args.chirp_signal,
                    chirp_model=args.chirp_model, chirp_excluded=chirp_excluded,
                    chirp_output_mode=args.chirp_output_mode, chirp_heatmap_mode=args.chirp_heatmap_mode,
                    ref_chirp_params=b_ref_params, chirp_ref_offset=args.chirp_ref_offset,
                    chirp_monotone=args.chirp_monotone,
                    crop_auto=args.crop_auto, crop_noise_ratio=args.crop_noise_ratio, crop_wl=args.crop_wl,
                    node_seq_start=seq,
                )
                completed_steps = list(steps_a) + list(steps_b)
                last_node = steps_b[-1]["id"] if steps_b else "s2"
                try:
                    pair = diff_op.prepare_pair(out_a, out_b, t0_b_ps=row["t0_b_ps"])
                    sa, sb = row["scale_a"], row["scale_b"]
                    calibration = None
                    if row["calibrate_region"] is not None:
                        sb = pol_op.calibrate(pair, tuple(row["calibrate_region"]), row["calibrate_method"], sa)
                        calibration = {"method": row["calibrate_method"], "scale_a": sa, "scale_b": sb}
                    p_params = {
                        "mode": mode,
                        "output": output,
                        "channels": list(pol_op.ROLES[mode]),
                        "scale_a": sa,
                        "scale_b": sb,
                        "threshold_od": row["threshold_od"] if output in pol_op.RATIOS else 0.0,
                    }
                    if row["t0_b_ps"]:
                        p_params["t0_b_ps"] = row["t0_b_ps"]
                    if row["calibrate_region"] is not None:
                        p_params["region"] = row["calibrate_region"]
                        p_params["calibration"] = calibration

                    node_a_id = steps_a[-1]["id"] if steps_a else "s1"
                    node_b_id = steps_b[-1]["id"] if steps_b else "s2"
                    pol_node_id = f"n{seq}"
                    pol_step = {
                        "id": pol_node_id,
                        "op": "scaled_difference",
                        "inputs": [node_a_id, node_b_id],
                        "params": p_params,
                    }
                    node_map = {node_a_id: out_a, node_b_id: out_b}
                    created, _ = apply_pipeline_steps(node_map, [pol_step], check=False)
                    out_pol = created[-1]
                    pol_step["verify"] = matrix_fingerprint(out_pol.times, out_pol.wavelengths, out_pol.data)
                except Exception as exc:
                    raise _StageError("polarization", completed_steps, last_node, diag_a, exc) from exc

                full_steps = steps_a + steps_b + [pol_step]
                manifest = export_workflow_bundle(
                    primary_dir=primary_dir,
                    stem=stem,
                    datasets_to_export=[(out_pol, f"_{output}")],
                    source_records=source_records,
                    pipeline=full_steps,
                    keep_processed_copy=keep_processed,
                    diagnostics={"channel_a": diag_a, "polarization": p_params},
                )
                c_diag = diag_a.get("chirp") or {}
                status = "review" if c_diag.get("quality") == "review" else "ok"
                bg_d = diag_a.get("bg") or {}
                summary_items.append({
                    "source": label,
                    "status": status,
                    "failed_stage": None,
                    "bg_before_mod": bg_d.get("before_mean_mod"),
                    "bg_after_mod": bg_d.get("after_mean_mod"),
                    "chirp_mode": c_diag.get("mode"),
                    "chirp_quality": c_diag.get("quality"),
                    "chirp_model": c_diag.get("model_kind"),
                    "chirp_rms_ps": c_diag.get("rms_ps"),
                    "chirp_coverage": c_diag.get("coverage"),
                    "primary_csv": manifest["primary"]["csv_files"][0] if manifest["primary"]["csv_files"] else None,
                    "processed_csv": (
                        manifest["processed"]["csv_files"][0]
                        if manifest["processed"] and manifest["processed"]["csv_files"]
                        else None
                    ),
                    "workflow_tas": manifest["primary"]["tas_path"],
                    "checkpoint_tas": None,
                    "error": None,
                })
            except _StageError as exc:
                saved_steps = completed_steps + list(exc.steps) if exc.stage != "polarization" and completed_steps else list(exc.steps)
                checkpoint_path = _write_checkpoint_tas(
                    primary_dir, stem, source_records, saved_steps, exc.current_node,
                )
                bg_d = (diag_a or exc.diag).get("bg") or {}
                summary_items.append({
                    "source": label,
                    "status": "failed",
                    "failed_stage": exc.stage,
                    "bg_before_mod": bg_d.get("before_mean_mod"),
                    "bg_after_mod": bg_d.get("after_mean_mod"),
                    "checkpoint_tas": checkpoint_path,
                    "error": str(exc),
                })
            except Exception as exc:    # noqa: BLE001
                checkpoint_path = _write_checkpoint_tas(
                    primary_dir, stem, source_records, completed_steps, last_node,
                )
                bg_d = diag_a.get("bg") or {}
                summary_items.append({
                    "source": label,
                    "status": "failed",
                    "failed_stage": "load",
                    "bg_before_mod": bg_d.get("before_mean_mod"),
                    "bg_after_mod": bg_d.get("after_mean_mod"),
                    "checkpoint_tas": checkpoint_path,
                    "error": str(exc),
                })
    else:
        inputs = _discover_inputs(args.inputs, recursive=args.recursive)
        if not inputs:
            raise ValueError("No matching CSV/UFS input files found.")
        first_dir = os.path.dirname(inputs[0])
        for path in inputs:
            stem = os.path.splitext(os.path.basename(path))[0]
            primary_dir = os.path.abspath(args.out_dir) if args.out_dir else os.path.dirname(path)
            source_records = normalize_source_records([{"id": "s1", "path": path, "name": os.path.basename(path)}])
            try:
                ds = Dataset(path)
                out_ds, steps, diag, _seq = _process_single_dataset(
                    ds, "s1",
                    bg_mode=args.bg_mode, bg_estimator=args.bg_estimator,
                    bg_t_min=args.bg_t_min, bg_t_max=args.bg_t_max, bg_n_first=args.bg_n_first,
                    bg_ds=bg_ds, chirp_mode=args.chirp, chirp_signal=args.chirp_signal,
                    chirp_model=args.chirp_model, chirp_excluded=chirp_excluded,
                    chirp_output_mode=args.chirp_output_mode, chirp_heatmap_mode=args.chirp_heatmap_mode,
                    ref_chirp_params=ref_chirp_params, chirp_ref_offset=args.chirp_ref_offset,
                    chirp_monotone=args.chirp_monotone,
                    crop_auto=args.crop_auto, crop_noise_ratio=args.crop_noise_ratio, crop_wl=args.crop_wl,
                    node_seq_start=1,
                )
                suffix = pipeline_suffix_chain(steps) or "_processed"
                manifest = export_workflow_bundle(
                    primary_dir=primary_dir,
                    stem=stem,
                    datasets_to_export=[(out_ds, suffix)],
                    source_records=source_records,
                    pipeline=steps,
                    keep_processed_copy=keep_processed,
                    diagnostics=diag,
                )
                bg_d = diag.get("bg") or {}
                c_diag = diag.get("chirp") or {}
                status = "review" if c_diag.get("quality") == "review" else "ok"
                summary_items.append({
                    "source": path,
                    "status": status,
                    "failed_stage": None,
                    "bg_before_mod": bg_d.get("before_mean_mod"),
                    "bg_after_mod": bg_d.get("after_mean_mod"),
                    "chirp_mode": c_diag.get("mode"),
                    "chirp_quality": c_diag.get("quality"),
                    "chirp_model": c_diag.get("model_kind"),
                    "chirp_rms_ps": c_diag.get("rms_ps"),
                    "chirp_coverage": c_diag.get("coverage"),
                    "primary_csv": manifest["primary"]["csv_files"][0] if manifest["primary"]["csv_files"] else None,
                    "processed_csv": (
                        manifest["processed"]["csv_files"][0]
                        if manifest["processed"] and manifest["processed"]["csv_files"]
                        else None
                    ),
                    "workflow_tas": manifest["primary"]["tas_path"],
                    "checkpoint_tas": None,
                    "error": None,
                })
            except _StageError as exc:
                checkpoint_path = _write_checkpoint_tas(
                    primary_dir, stem, source_records, exc.steps, exc.current_node,
                )
                bg_d = exc.diag.get("bg") or {}
                summary_items.append({
                    "source": path,
                    "status": "failed",
                    "failed_stage": exc.stage,
                    "bg_before_mod": bg_d.get("before_mean_mod"),
                    "bg_after_mod": bg_d.get("after_mean_mod"),
                    "checkpoint_tas": checkpoint_path,
                    "error": str(exc),
                })
            except Exception as exc:    # noqa: BLE001
                summary_items.append({
                    "source": path,
                    "status": "failed",
                    "failed_stage": "load",
                    "checkpoint_tas": None,
                    "error": str(exc),
                })

    summary_dir = os.path.abspath(args.summary_dir or args.out_dir or first_dir or os.getcwd())
    summary_json, summary_csv = _write_summary(summary_dir, summary_items)
    n_ok = sum(1 for item in summary_items if item["status"] == "ok")
    n_review = sum(1 for item in summary_items if item["status"] == "review")
    n_failed = sum(1 for item in summary_items if item["status"] == "failed")
    result = {
        "ok": (n_failed == 0) and (not args.strict_review or n_review == 0),
        "counts": {"total": len(summary_items), "ok": n_ok, "review": n_review, "failed": n_failed},
        "summary_json": summary_json,
        "summary_csv": summary_csv,
        "items": summary_items,
    }
    _emit(result)
    return 0 if result["ok"] else 1


def _cmd_review_list(args):
    with open(args.summary_json, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    items = data.get("items") or []
    flagged = []
    for item in items:
        if item.get("status") in ("review", "failed"):
            entry = dict(item)
            entry["resume_target"] = (
                item.get("checkpoint_tas")
                or item.get("workflow_tas")
                or item.get("source")
            )
            flagged.append(entry)
    _emit({
        "ok": True,
        "summary_json": os.path.abspath(args.summary_json),
        "count": len(flagged),
        "items": flagged,
    })
    return 0


def _cmd_preview(args):
    from .core.review_snapshot import run_snapshot_preview

    ref_chirp_params = None
    if args.chirp == "ref":
        if not args.chirp_ref:
            raise ValueError("--chirp ref requires --chirp-ref <workflow.tas>.")
        ref_chirp_params = _load_reference_chirp_step(args.chirp_ref, step_number=args.chirp_ref_step)

    result = run_snapshot_preview(
        args.inputs,
        snapshot_dir=args.snapshot_dir,
        mode=args.mode,
        bg_mode=args.bg_mode,
        bg_estimator=args.bg_estimator,
        bg_t_min=args.bg_t_min,
        bg_t_max=args.bg_t_max,
        bg_n_first=args.bg_n_first,
        chirp_mode=args.chirp,
        chirp_signal=args.chirp_signal,
        chirp_model=args.chirp_model,
        chirp_monotone=args.chirp_monotone,
        chirp_excluded=_parse_excluded(args.chirp_exclude),
        ref_chirp_params=ref_chirp_params,
        chirp_ref_offset=args.chirp_ref_offset,
        chirp_independent=args.chirp_independent,
        calibrate_region=tuple(args.calibrate_region) if args.calibrate_region else None,
        calibrate_method=args.calibrate_method,
        auto_pair_order=not args.no_auto_pair_order,
        threshold_od=args.threshold_od,
        fit_exciton=args.fit_exciton,
        fit_spin=args.fit_spin,
        fit_wl=tuple(args.fit_wl) if args.fit_wl else None,
        fit_range=tuple(args.fit_range) if args.fit_range else None,
        spin_wl=tuple(args.spin_wl) if args.spin_wl else None,
        spin_window=tuple(args.spin_window) if args.spin_window else None,
        max_chirp_rms_fs=args.max_chirp_rms_fs,
        scale_b_bounds=tuple(args.scale_b_bounds),
        stem=args.stem,
    )
    _emit(result)
    return 2 if result.get("gate_status") == "red" else 0


def _build_parser():
    parser = argparse.ArgumentParser(
        prog="easyTA batch",
        description="Headless bulk TA processing CLI with auto/ref chirp and quality triage.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Batch-process CSV/UFS files without launching Qt.")
    p_run.add_argument("inputs", nargs="*", help="Files, directories, or glob patterns.")
    p_run.add_argument("--recursive", action="store_true")
    p_run.add_argument("--pairs-manifest", default=None, help="CSV manifest of paired A/B channels.")
    p_run.add_argument("--bg-mode", choices=("none", "time_window", "first_n", "file"), default="time_window")
    p_run.add_argument("--bg-estimator", choices=("mean", "median", "trimmed_3sigma"), default="trimmed_3sigma")
    p_run.add_argument("--bg-t-min", type=float, default=None)
    p_run.add_argument("--bg-t-max", type=float, default=None)
    p_run.add_argument("--bg-n-first", type=int, default=None)
    p_run.add_argument("--bg-file", default=None)
    p_run.add_argument("--chirp", choices=("none", "auto", "ref"), default="auto")
    p_run.add_argument("--chirp-signal", choices=("auto", "step", "pulse", "bipolar", "artifact"), default="auto")
    p_run.add_argument("--chirp-model", choices=("auto", "inverse", "quadratic", "cubic", "spline"), default="auto")
    p_run.add_argument("--chirp-monotone", choices=("increasing", "decreasing", "auto", "none"), default="increasing", help="Monotonicity constraint for auto-chirp fitting.")
    p_run.add_argument("--chirp-exclude", default=None)
    p_run.add_argument("--chirp-output-mode", choices=("common", "high_order", "per_wavelength"), default="common")
    p_run.add_argument("--chirp-heatmap-mode", choices=("common", "individual"), default="common")
    p_run.add_argument("--chirp-ref", default=None, help="Path to validated .tas workflow containing chirp fit.")
    p_run.add_argument("--chirp-ref-step", type=int, default=None)
    p_run.add_argument("--chirp-ref-offset", action="store_true")
    p_run.add_argument("--crop-auto", action="store_true", help="Auto-detect and crop noisy spectral edges.")
    p_run.add_argument("--crop-noise-ratio", type=float, default=4.0, help="Edge-noise threshold ratio vs interior median noise.")
    p_run.add_argument("--crop-wl", nargs=2, type=float, metavar=("LO", "HI"), default=None, help="Explicit wavelength crop range (nm).")
    p_run.add_argument("--out-dir", default=None)
    p_run.add_argument("--summary-dir", default=None)
    p_run.add_argument("--no-processed-copy", action="store_true")
    p_run.add_argument("--strict-review", action="store_true", help="Exit non-zero if any item needs review.")

    p_prev = sub.add_parser(
        "preview",
        help="Single-pass headless preview with quality gates and diagnostic PNG snapshots (never writes to raw data dir).",
    )
    p_prev.add_argument("inputs", nargs="+", help="One or two CSV/UFS files, or a single directory.")
    p_prev.add_argument("--snapshot-dir", default=None, help="Temporary directory for PNG snapshots, summary JSON, and preview .tas.")
    p_prev.add_argument("--mode", choices=("auto", "none", "circular", "linear", "normal"), default="auto")
    p_prev.add_argument("--bg-mode", choices=("none", "time_window", "first_n"), default="time_window")
    p_prev.add_argument("--bg-estimator", choices=("mean", "median", "trimmed_3sigma"), default="trimmed_3sigma")
    p_prev.add_argument("--bg-t-min", type=float, default=None)
    p_prev.add_argument("--bg-t-max", type=float, default=None)
    p_prev.add_argument("--bg-n-first", type=int, default=None)
    p_prev.add_argument("--chirp", choices=("none", "auto", "ref"), default="auto")
    p_prev.add_argument("--chirp-signal", choices=("auto", "step", "pulse", "bipolar", "artifact"), default="auto")
    p_prev.add_argument("--chirp-model", choices=("auto", "inverse", "quadratic", "cubic", "spline"), default="auto")
    p_prev.add_argument("--chirp-monotone", choices=("increasing", "decreasing", "auto", "none"), default="increasing", help="Monotonicity constraint for auto-chirp fitting.")
    p_prev.add_argument("--chirp-exclude", default=None)
    p_prev.add_argument("--chirp-ref", default=None)
    p_prev.add_argument("--chirp-ref-step", type=int, default=None)
    p_prev.add_argument("--chirp-ref-offset", action="store_true")
    p_prev.add_argument("--chirp-independent", action="store_true")
    p_prev.add_argument("--calibrate-region", nargs=4, type=float, metavar=("WL0", "WL1", "T0", "T1"), default=None)
    p_prev.add_argument("--calibrate-method", choices=("least_squares", "mean"), default="least_squares")
    p_prev.add_argument("--no-auto-pair-order", action="store_true")
    p_prev.add_argument("--threshold-od", type=float, default=0.0)
    p_prev.add_argument("--fit-exciton", action="store_true")
    p_prev.add_argument("--fit-spin", action="store_true")
    p_prev.add_argument("--fit-wl", nargs=2, type=float, metavar=("LO", "HI"), default=None)
    p_prev.add_argument("--fit-range", nargs=2, type=float, metavar=("LO", "HI"), default=None)
    p_prev.add_argument("--spin-wl", nargs=2, type=float, metavar=("LO", "HI"), default=None)
    p_prev.add_argument("--spin-window", nargs=2, type=float, metavar=("LO", "HI"), default=None)
    p_prev.add_argument("--max-chirp-rms-fs", type=float, default=50.0)
    p_prev.add_argument("--scale-b-bounds", nargs=2, type=float, metavar=("LO", "HI"), default=(0.5, 2.0))
    p_prev.add_argument("--stem", default=None)

    p_rev = sub.add_parser("review-list", help="List review/failed items from batch_summary.json.")
    p_rev.add_argument("summary_json")

    return parser


def run_batch_cli(argv):
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            return _cmd_run(args)
        if args.command == "preview":
            return _cmd_preview(args)
        if args.command == "review-list":
            return _cmd_review_list(args)
        raise ValueError(f"Unknown command: {args.command}")
    except Exception as exc:            # noqa: BLE001
        _emit({"ok": False, "error": str(exc), "error_type": type(exc).__name__}, stream=sys.stderr)
        return 1
