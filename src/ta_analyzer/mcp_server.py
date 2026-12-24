# -*- coding: utf-8 -*-
"""Zero-dependency MCP stdio server (`easyTA mcp`).

Implements JSON-RPC 2.0 over stdio using Python's standard library only:
- Auto-detects framing: newline-delimited JSON (standard MCP stdio transport)
  OR `Content-Length:` LSP-style headers, replying in the matching format.
- Forwards interactive GUI tools to `BridgeClient` (localhost HTTP+Token bridge).
- Runs `ta_batch_run` directly via headless `batch_cli` without launching Qt.
"""
import base64
import io
import json
import os
import sys

from . import APP_NAME, __version__
from .bridge.client import BridgeClient
from .core.kernel import json_safe

SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")

TOOLS = [
    {
        "name": "ta_open_data",
        "description": "Launch/focus easyTA GUI and open CSV, UFS, or TAS project file(s). Returns workspace state, dataset diagnostics, and suggested polarization pairs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "paths": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Absolute or relative paths to .csv, .ufs, or .tas files.",
                },
                "clear": {"type": "boolean", "default": False, "description": "Reset workspace before opening."},
                "focus": {"type": "boolean", "default": True, "description": "Bring easyTA window to front."},
            },
            "required": ["paths"],
        },
    },
    {
        "name": "ta_get_state",
        "description": "Read live easyTA workspace state (open files/nodes, active node, recorded pipeline, open preview dialogs, dirty flag). Call before applying after any pause so manual GUI edits are respected.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "ta_inspect_dataset",
        "description": "Inspect diagnostic metrics of a loaded dataset (shape, wavelength/time span, negative-delay baseline mean/RMS in mOD, peak signal, NaN fraction).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {"type": "string", "description": "Dataset node id (defaults to active dataset)."},
            },
        },
    },
    {
        "name": "ta_background",
        "description": "Preview (default: apply=false, opens Background Correction dialog) or commit (apply=true) background subtraction.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {"type": "string"},
                "mode": {"type": "string", "enum": ["time_window", "first_n", "dataset"]},
                "estimator": {"type": "string", "enum": ["mean", "median", "trimmed_3sigma"]},
                "t_min": {"type": "number"},
                "t_max": {"type": "number"},
                "n_first": {"type": "integer"},
                "bg_node_id": {"type": "string"},
                "apply": {"type": "boolean", "default": False},
                "show_dialog": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "ta_chirp",
        "description": "Preview (default: apply=false, opens Chirp Correction dialog and runs auto_chirp) or commit (apply=true) chirp correction. Supports batch applying confirmed chirp to additional nodes.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {"type": "string"},
                "method": {"type": "string", "enum": ["auto", "half_peak", "noise_jump"], "default": "auto"},
                "signal": {"type": "string", "enum": ["auto", "step", "pulse", "bipolar", "artifact"], "default": "auto"},
                "model_choice": {"type": "string", "enum": ["auto", "inverse", "quadratic", "cubic", "spline"], "default": "auto"},
                "monotone": {"type": "string", "enum": ["increasing", "decreasing", "auto", "none"], "default": "increasing"},
                "excluded": {
                    "type": "array",
                    "items": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "description": "Excluded wavelength bands in nm, e.g. [[500, 515]].",
                },
                "output_mode": {"type": "string", "enum": ["common", "high_order", "per_wavelength"]},
                "heatmap_mode": {"type": "string", "enum": ["common", "individual"]},
                "apply": {"type": "boolean", "default": False},
                "show_dialog": {"type": "boolean", "default": True},
                "show_corrected_preview": {"type": "boolean", "default": False},
                "batch_node_ids": {"type": "array", "items": {"type": "string"}},
                "use_reference_offset": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "ta_polarization",
        "description": "Preview (default: apply=false, opens Scaled Difference / Polarization dialog) or commit (apply=true) two-channel circular polarization, linear anisotropy/isotropic, or scaled difference.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_a": {"type": "string"},
                "node_b": {"type": "string"},
                "mode": {"type": "string", "enum": ["normal", "circular", "linear"], "default": "circular"},
                "output": {"type": "string", "enum": ["difference", "sum", "average", "polarization", "anisotropy", "isotropic"]},
                "scale_a": {"type": "number"},
                "scale_b": {"type": "number"},
                "t0_b_ps": {"type": "number"},
                "threshold_od": {"type": "number"},
                "calibrate_region": {
                    "type": "array",
                    "items": {"type": "number"},
                    "minItems": 4,
                    "maxItems": 4,
                    "description": "[wl_min, wl_max, t_min, t_max] gain calibration region.",
                },
                "calibrate_method": {"type": "string", "enum": ["mean", "least_squares"], "default": "mean"},
                "apply": {"type": "boolean", "default": False},
                "show_dialog": {"type": "boolean", "default": True},
                "close_dialog": {"type": "boolean", "default": True},
            },
            "required": ["node_a", "node_b"],
        },
    },
    {
        "name": "ta_workspace_action",
        "description": "Select active dataset, undo/redo workspace steps, or apply a generic operator (t0_shift, smooth, crop, average, sum, subtract).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["select", "undo", "redo", "t0_shift", "smooth", "crop", "average", "sum", "subtract"]},
                "node_id": {"type": "string"},
                "node_ids": {"type": "array", "items": {"type": "string"}},
                "index": {"type": "integer"},
                "params": {"type": "object"},
                "apply": {"type": "boolean"},
                "show_dialog": {"type": "boolean"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "ta_crop",
        "description": "Preview (default: apply=false, opens Crop dialog), auto-detect noisy spectral edges, clip view only (view_only=true), or commit (apply=true) wavelength/time cropping.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {"type": "string"},
                "wl_min": {"type": "number"},
                "wl_max": {"type": "number"},
                "t_min": {"type": "number"},
                "t_max": {"type": "number"},
                "auto_edge_noise": {"type": "boolean", "default": False},
                "noise_ratio": {"type": "number"},
                "view_only": {"type": "boolean", "default": False},
                "recolor": {"type": "boolean", "default": True},
                "apply": {"type": "boolean", "default": False},
                "show_dialog": {"type": "boolean", "default": True},
                "close_dialog": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "ta_set_view",
        "description": "Update live easyTA display ranges (wavelength/time/Y axes, colorbar limits or presets), switch time scale (linear/log/linlog + threshold), auto-exclude noisy edges in view, change unit/wl_mode/colormap, move crosshair, or apply curve normalization.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {"type": "string"},
                "wl_range": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                "time_range": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                "tr_ylim": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                "bl_ylim": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                "time_scale": {"type": "string", "enum": ["linear", "log", "linlog", "mixed", "hybrid"]},
                "heatmap_time_scale": {"type": "string", "enum": ["linear", "log", "linlog", "mixed", "hybrid"]},
                "tr_scale": {"type": "string", "enum": ["linear", "log", "linlog", "mixed", "hybrid"]},
                "linlog_threshold_ps": {"type": "number"},
                "color_range": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                "color_preset": {"type": "string", "enum": ["auto", "symmetric", "symmetric_robust", "robust", "visible_robust", "visible_symmetric_robust"]},
                "color_center_zero": {"type": "boolean"},
                "cmap": {"type": "string"},
                "unit": {"type": "string", "enum": ["OD", "mOD"]},
                "wl_mode": {"type": "string", "enum": ["nm", "eV"]},
                "heatmap_mode": {"type": "string", "enum": ["common", "per_wavelength"]},
                "auto_exclude_edge_noise": {"type": "boolean", "default": False},
                "noise_ratio": {"type": "number"},
                "recolor": {"type": "boolean"},
                "crosshair_wl": {"type": "number"},
                "crosshair_t": {"type": "number"},
                "reset_wl": {"type": "boolean", "default": False},
                "reset_time": {"type": "boolean", "default": False},
                "reset_zoom": {"type": "boolean", "default": False},
                "normalize": {"type": "object"},
            },
        },
    },
    {
        "name": "ta_open_dialog",
        "description": "Open any interactive easyTA dialog non-blockingly (manual_chirp, compare_maps, pipeline_history, batch_chirp, batch_pipeline, crop, smooth, t0, background, chirp, polarization, kinetics_fit, global_fit, peak_tracking, power, multiexciton, spin).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "dialog": {
                    "type": "string",
                    "enum": [
                        "background", "chirp", "polarization", "crop", "smooth", "t0",
                        "manual_chirp", "compare_maps", "pipeline_history", "batch_chirp",
                        "batch_pipeline", "kinetics_fit", "global_fit", "peak_tracking",
                        "power", "multiexciton", "spin",
                    ],
                },
                "node_id": {"type": "string"},
                "node_ids": {"type": "array", "items": {"type": "string"}},
                "node_a": {"type": "string"},
                "node_b": {"type": "string"},
                "params": {"type": "object"},
            },
            "required": ["dialog"],
        },
    },
    {
        "name": "ta_capture_view",
        "description": "Capture a PNG snapshot of a plot panel, main window, or open preview dialog. Optionally returns an MCP image content block.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "enum": ["heatmap", "kinetics", "spectrum", "window", "dialog"], "default": "window"},
                "include_image": {"type": "boolean", "default": True},
                "out_path": {"type": "string"},
            },
        },
    },
    {
        "name": "ta_export_workflow",
        "description": "Export processed CSV, reproducible .tas project recipe, _workflow.md report (with links back to raw data), and _log.txt into both the source directory and a processed/ mirror subdirectory.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {"type": "string"},
                "output_dir": {"type": "string"},
                "stem": {"type": "string"},
                "keep_processed_copy": {"type": "boolean", "default": True},
                "export_csv": {"type": "boolean", "default": True},
                "export_tas": {"type": "boolean", "default": True},
                "export_md": {"type": "boolean", "default": True},
                "export_log": {"type": "boolean", "default": True},
                "export_all_derived": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "ta_batch_run",
        "description": "Run headless bulk TA processing (no GUI) with background subtraction, auto_chirp or validated reference chirp, optional paired polarization manifest, dual-location export, and quality triage summary.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "inputs": {"type": "array", "items": {"type": "string"}},
                "recursive": {"type": "boolean", "default": False},
                "pairs_manifest": {"type": "string"},
                "bg_mode": {"type": "string", "enum": ["none", "time_window", "first_n", "file"], "default": "time_window"},
                "bg_estimator": {"type": "string", "enum": ["mean", "median", "trimmed_3sigma"], "default": "trimmed_3sigma"},
                "bg_t_min": {"type": "number"},
                "bg_t_max": {"type": "number"},
                "bg_n_first": {"type": "integer"},
                "bg_file": {"type": "string"},
                "chirp": {"type": "string", "enum": ["none", "auto", "ref"], "default": "auto"},
                "chirp_signal": {"type": "string", "enum": ["auto", "step", "pulse", "bipolar", "artifact"], "default": "auto"},
                "chirp_model": {"type": "string", "enum": ["auto", "inverse", "quadratic", "cubic", "spline"], "default": "auto"},
                "chirp_monotone": {"type": "string", "enum": ["increasing", "decreasing", "auto", "none"], "default": "increasing"},
                "chirp_exclude": {"type": "string"},
                "chirp_ref": {"type": "string"},
                "chirp_ref_offset": {"type": "boolean", "default": False},
                "crop_auto": {"type": "boolean", "default": False},
                "crop_noise_ratio": {"type": "number"},
                "crop_wl": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                "out_dir": {"type": "string"},
                "summary_dir": {"type": "string"},
                "keep_processed_copy": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "ta_average_curve",
        "description": "Extract or retain an interval-averaged kinetics curve (wavelength range in nm) or spectrum (time range in ps).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {"type": "string"},
                "kind": {"type": "string", "enum": ["kinetics", "spectrum"], "default": "kinetics"},
                "lo": {"type": "number"},
                "hi": {"type": "number"},
                "retain": {"type": "boolean", "default": True},
                "show_band": {"type": "boolean", "default": False},
                "out_csv": {"type": "string"},
                "include_arrays": {"type": "boolean", "default": False},
            },
            "required": ["lo", "hi"],
        },
    },
    {
        "name": "ta_fit_kinetics",
        "description": "Run single-curve multi-exponential kinetics fit (scope='single') or SVD/global multi-wavelength kinetics fit (scope='global'), saving results into the workspace.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "scope": {"type": "string", "enum": ["single", "global"], "default": "single"},
                "node_id": {"type": "string"},
                "wavelength": {"type": "number"},
                "wl_range": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                "components": {"type": "integer", "enum": [1, 2, 3], "default": 1},
                "range_ps": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                "range_nm": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                "exclude_ps": {"type": "array", "items": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}},
                "exclude_nm": {"type": "array", "items": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}},
                "irf": {"type": "boolean", "default": False},
                "background": {"type": "boolean", "default": False},
                "t0": {"type": "number", "default": 0.0},
                "fwhm": {"type": "number"},
                "fix_t0": {"type": "boolean", "default": True},
                "fix_fwhm": {"type": "boolean", "default": False},
                "svd_only": {"type": "boolean", "default": False},
                "overlay": {"type": "boolean", "default": False},
                "save_to_workspace": {"type": "boolean", "default": True},
                "show_dialog": {"type": "boolean", "default": False},
                "out_csv": {"type": "string"},
            },
        },
    },
    {
        "name": "ta_fit_spin",
        "description": "Run joint or spectral-resolved two-channel polarization/anisotropy decay fitting.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_a": {"type": "string"},
                "node_b": {"type": "string"},
                "mode": {"type": "string", "enum": ["normal", "circular", "linear"], "default": "circular"},
                "wavelength_range": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                "baseline": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                "fit_window": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                "scale_a": {"type": "number", "default": 1.0},
                "scale_b": {"type": "number", "default": 1.0},
                "t0_b_ps": {"type": "number", "default": 0.0},
                "threshold_od": {"type": "number", "default": 0.0},
                "components": {"type": "integer", "enum": [1, 2], "default": 1},
                "offset": {"type": "boolean", "default": False},
                "fwhm": {"type": "number", "default": 0.0},
                "irf_zero": {"type": "number", "default": 0.0},
                "spectral": {"type": "boolean", "default": False},
                "independent": {"type": "boolean", "default": False},
                "show_dialog": {"type": "boolean", "default": False},
                "out_csv": {"type": "string"},
            },
            "required": ["node_a", "node_b", "wavelength_range", "baseline", "fit_window"],
        },
    },
    {
        "name": "ta_analyze_advanced",
        "description": "Run advanced TA analyses: peak shift/FWHM tracking (kind='peak_tracking'), power dependence (kind='power'), or multiexciton/Auger lifetime analysis (kind='multiexciton').",
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["peak_tracking", "power", "multiexciton"]},
                "node_id": {"type": "string"},
                "node_ids": {"type": "array", "items": {"type": "string"}},
                "powers_uW": {"type": "array", "items": {"type": "number"}},
                "wl_range": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                "time_range": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                "band": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                "window": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                "tail": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                "polarity": {"type": "string"},
                "method": {"type": "string"},
                "model": {"type": "string"},
                "mode": {"type": "string"},
                "reference": {"type": "number"},
                "target": {"type": "number"},
                "factor": {"type": "number"},
                "zero": {"type": "number"},
                "fwhm": {"type": "number"},
                "seeds": {"type": "array", "items": {"type": "number"}},
                "refine": {"type": "boolean"},
                "spectral": {"type": "boolean"},
                "qy": {"type": "number"},
                "radiative_ps": {"type": "number"},
                "other_rate": {"type": "number"},
                "beam": {"type": "object"},
                "sigma": {"type": "number"},
                "min_amplitude": {"type": "number"},
                "baseline_t_max": {"type": "number"},
                "snr_sigma": {"type": "number"},
                "shift": {"type": "number"},
                "bleach": {"type": "boolean"},
                "show_dialog": {"type": "boolean", "default": False},
                "out_csv": {"type": "string"},
                "include_arrays": {"type": "boolean", "default": False},
            },
            "required": ["kind"],
        },
    },
    {
        "name": "ta_export_external",
        "description": "Export current plots to PowerPoint (.pptx, new or append) or to Origin via the isolated COM helper subprocess (supports plot_key='selftest').",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "enum": ["pptx", "origin"]},
                "node_id": {"type": "string"},
                "path": {"type": "string", "description": "Output .pptx path (for target='pptx')."},
                "append": {"type": "boolean", "default": False},
                "plot_key": {"type": "string", "enum": ["all", "spectrum", "kinetics", "heatmap", "selftest"], "default": "all"},
            },
            "required": ["target"],
        },
    },
]


def _run_batch_tool(args):
    from .batch_cli import run_batch_cli

    argv = ["run"]
    for item in args.get("inputs") or ():
        argv.append(str(item))
    if args.get("recursive"):
        argv.append("--recursive")
    if args.get("pairs_manifest"):
        argv.extend(["--pairs-manifest", str(args["pairs_manifest"])])
    if args.get("bg_mode"):
        argv.extend(["--bg-mode", str(args["bg_mode"])])
    if args.get("bg_estimator"):
        argv.extend(["--bg-estimator", str(args["bg_estimator"])])
    if args.get("bg_t_min") is not None:
        argv.extend(["--bg-t-min", str(args["bg_t_min"])])
    if args.get("bg_t_max") is not None:
        argv.extend(["--bg-t-max", str(args["bg_t_max"])])
    if args.get("bg_n_first") is not None:
        argv.extend(["--bg-n-first", str(args["bg_n_first"])])
    if args.get("bg_file"):
        argv.extend(["--bg-file", str(args["bg_file"])])
    if args.get("chirp"):
        argv.extend(["--chirp", str(args["chirp"])])
    if args.get("chirp_signal"):
        argv.extend(["--chirp-signal", str(args["chirp_signal"])])
    if args.get("chirp_model"):
        argv.extend(["--chirp-model", str(args["chirp_model"])])
    if args.get("chirp_monotone"):
        argv.extend(["--chirp-monotone", str(args["chirp_monotone"])])
    if args.get("chirp_exclude"):
        argv.extend(["--chirp-exclude", str(args["chirp_exclude"])])
    if args.get("chirp_ref"):
        argv.extend(["--chirp-ref", str(args["chirp_ref"])])
    if args.get("chirp_ref_offset"):
        argv.append("--chirp-ref-offset")
    if args.get("crop_auto"):
        argv.append("--crop-auto")
    if args.get("crop_noise_ratio") is not None:
        argv.extend(["--crop-noise-ratio", str(args["crop_noise_ratio"])])
    if args.get("crop_wl") is not None and len(args["crop_wl"]) == 2:
        argv.extend(["--crop-wl", str(args["crop_wl"][0]), str(args["crop_wl"][1])])
    if args.get("out_dir"):
        argv.extend(["--out-dir", str(args["out_dir"])])
    if args.get("summary_dir"):
        argv.extend(["--summary-dir", str(args["summary_dir"])])
    if args.get("keep_processed_copy") is False:
        argv.append("--no-processed-copy")

    buf = io.StringIO()
    err_buf = io.StringIO()
    old_out, old_err = sys.stdout, sys.stderr
    try:
        sys.stdout, sys.stderr = buf, err_buf
        code = run_batch_cli(argv)
    finally:
        sys.stdout, sys.stderr = old_out, old_err
    raw = buf.getvalue().strip() or err_buf.getvalue().strip()
    if raw:
        data = json.loads(raw)
    else:
        data = {"ok": code == 0}
    if code != 0 and not data.get("items"):
        raise RuntimeError(data.get("error") or f"batch run failed with exit code {code}")
    return data


def _call_tool(client, name, arguments, *, auto_launch=True):
    args = arguments if isinstance(arguments, dict) else {}
    if name == "ta_open_data":
        result = client.call("open", args, auto_launch=auto_launch)
    elif name == "ta_get_state":
        result = client.call("get_state", {}, auto_launch=auto_launch)
    elif name == "ta_inspect_dataset":
        result = client.call("inspect", args, auto_launch=auto_launch)
    elif name == "ta_background":
        result = client.call("background", args, auto_launch=auto_launch)
    elif name == "ta_chirp":
        result = client.call("chirp", args, auto_launch=auto_launch)
    elif name == "ta_polarization":
        result = client.call("polarization", args, auto_launch=auto_launch)
    elif name == "ta_crop":
        result = client.call("crop", args, auto_launch=auto_launch)
    elif name == "ta_set_view":
        result = client.call("view", args, auto_launch=auto_launch)
    elif name == "ta_open_dialog":
        result = client.call("open_dialog", args, auto_launch=auto_launch)
    elif name == "ta_workspace_action":
        action = args.get("action")
        if action in ("select", "undo", "redo"):
            result = client.call(action, args, auto_launch=auto_launch)
        elif action == "smooth" and (args.get("show_dialog") or args.get("apply") is False):
            merged = dict(args.get("params") or {})
            if args.get("node_id") is not None:
                merged["node_id"] = args["node_id"]
            merged["apply"] = bool(args.get("apply", False))
            merged["show_dialog"] = bool(args.get("show_dialog", True))
            result = client.call("smooth", merged, auto_launch=auto_launch)
        elif action == "t0_shift" and (args.get("show_dialog") or args.get("apply") is False):
            merged = dict(args.get("params") or {})
            if args.get("node_id") is not None:
                merged["node_id"] = args["node_id"]
            merged["apply"] = bool(args.get("apply", False))
            merged["show_dialog"] = bool(args.get("show_dialog", True))
            result = client.call("t0", merged, auto_launch=auto_launch)
        elif action in ("t0_shift", "smooth", "crop", "average", "sum", "subtract"):
            result = client.call(
                "run_op",
                {
                    "op": action,
                    "node_id": args.get("node_id"),
                    "node_ids": args.get("node_ids"),
                    "params": args.get("params") or {},
                },
                auto_launch=auto_launch,
            )
        else:
            raise ValueError(f"Unsupported workspace action: {action}")
    elif name == "ta_capture_view":
        include_image = bool(args.get("include_image", True))
        snap = client.call(
            "snapshot",
            {"target": args.get("target", "window"), "out_path": args.get("out_path")},
            auto_launch=auto_launch,
        )
        content = [{"type": "text", "text": json.dumps(json_safe(snap), ensure_ascii=False, indent=2)}]
        if include_image and snap.get("path") and os.path.isfile(snap["path"]):
            with open(snap["path"], "rb") as handle:
                encoded = base64.b64encode(handle.read()).decode("ascii")
            content.append({
                "type": "image",
                "data": encoded,
                "mimeType": "image/png",
            })
        return {"content": content, "isError": False}
    elif name == "ta_export_workflow":
        result = client.call("export_workflow", args, auto_launch=auto_launch)
    elif name == "ta_batch_run":
        result = _run_batch_tool(args)
    elif name == "ta_average_curve":
        result = client.call("average", args, auto_launch=auto_launch)
    elif name == "ta_fit_kinetics":
        scope = str(args.get("scope") or "single").strip().lower()
        action = "global_fit" if scope == "global" else "kinetics_fit"
        result = client.call(action, args, auto_launch=auto_launch)
    elif name == "ta_fit_spin":
        result = client.call("spin_fit", args, auto_launch=auto_launch)
    elif name == "ta_analyze_advanced":
        kind = str(args.get("kind") or "").strip().lower()
        mapping = {
            "peak_tracking": "peak_tracking",
            "power": "power_analysis",
            "multiexciton": "multiexciton",
        }
        if kind not in mapping:
            raise ValueError(f"Unsupported analysis kind: {kind!r}")
        result = client.call(mapping[kind], args, auto_launch=auto_launch)
    elif name == "ta_export_external":
        target = str(args.get("target") or "").strip().lower()
        if target == "pptx":
            result = client.call("export_ppt", args, auto_launch=auto_launch)
        elif target == "origin":
            result = client.call("export_origin", args, auto_launch=auto_launch)
        else:
            raise ValueError(f"Unsupported external export target: {target!r}")
    else:
        raise ValueError(f"Unknown MCP tool: {name}")

    return {
        "content": [{"type": "text", "text": json.dumps(json_safe(result), ensure_ascii=False, indent=2)}],
        "isError": False,
    }


def handle_rpc_message(msg, client, *, auto_launch=True):
    """Handle one parsed JSON-RPC 2.0 request/notification; return response dict or None."""
    if not isinstance(msg, dict):
        return {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32600, "message": "Invalid Request"},
        }
    req_id = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}

    if method == "notifications/initialized" or req_id is None:
        return None

    try:
        if method == "initialize":
            requested = params.get("protocolVersion")
            version = (
                requested if requested in SUPPORTED_PROTOCOL_VERSIONS
                else SUPPORTED_PROTOCOL_VERSIONS[0]
            )
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": version,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": APP_NAME, "version": __version__},
                },
            }
        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
        if method == "tools/call":
            tool_name = params.get("name")
            arguments = params.get("arguments") or {}
            try:
                tool_result = _call_tool(client, tool_name, arguments, auto_launch=auto_launch)
            except Exception as exc:    # noqa: BLE001
                tool_result = {
                    "content": [{"type": "text", "text": json.dumps({
                        "ok": False,
                        "error": str(exc),
                        "error_type": type(exc).__name__,
                    }, ensure_ascii=False)}],
                    "isError": True,
                }
            return {"jsonrpc": "2.0", "id": req_id, "result": tool_result}
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }
    except Exception as exc:            # noqa: BLE001
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32603, "message": str(exc)},
        }


def _read_message(stream):
    """Read one JSON-RPC message (supports newline-delimited JSON and Content-Length)."""
    while True:
        line = stream.readline()
        if not line:
            return None, None
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.lower().startswith(b"content-length:"):
            length = int(stripped.split(b":", 1)[1].strip())
            while True:
                header = stream.readline()
                if not header or not header.strip():
                    break
            body = stream.read(length)
            return json.loads(body.decode("utf-8")), "content-length"
        return json.loads(stripped.decode("utf-8")), "newline"


def _write_message(stream, payload, framing):
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if framing == "content-length":
        stream.write(f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii"))
        stream.write(raw)
    else:
        stream.write(raw + b"\n")
    stream.flush()


def run_mcp_stdio(argv=None):
    """Run the MCP stdio server loop until EOF."""
    state_path = None
    auto_launch = True
    args = list(argv or ())
    idx = 0
    while idx < len(args):
        token = args[idx]
        if token == "--state-path" and idx + 1 < len(args):
            state_path = args[idx + 1]
            idx += 2
            continue
        if token == "--no-launch":
            auto_launch = False
        idx += 1

    client = BridgeClient(state_path=state_path)
    in_stream = sys.stdin.buffer
    out_stream = sys.stdout.buffer

    while True:
        try:
            msg, framing = _read_message(in_stream)
        except Exception as exc:        # noqa: BLE001
            _write_message(out_stream, {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }, "newline")
            continue
        if msg is None:
            break
        response = handle_rpc_message(msg, client, auto_launch=auto_launch)
        if response is not None:
            _write_message(out_stream, response, framing or "newline")
    return 0
