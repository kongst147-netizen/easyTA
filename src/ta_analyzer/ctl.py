# -*- coding: utf-8 -*-
"""Interactive CLI controller (`easyTA ctl ...`) talking to the live GUI bridge."""
import argparse
import json
import sys

from .bridge.client import BridgeClient, BridgeError
from .core.kernel import json_safe


def _emit(payload, *, stream=None):
    target = stream or sys.stdout
    target.write(json.dumps(json_safe(payload), ensure_ascii=False, indent=2) + "\n")
    target.flush()


def _parse_excluded(text):
    if not text:
        return None
    items = []
    for part in str(text).replace("，", ",").split(","):
        part = part.strip()
        if not part:
            continue
        lo_s, hi_s = part.replace("–", "-").split("-", 1)
        items.append([float(lo_s), float(hi_s)])
    return items or None


def _build_parser():
    parser = argparse.ArgumentParser(
        prog="easyTA ctl",
        description="Control a live easyTA GUI session via its local HTTP bridge.",
    )
    parser.add_argument("--state-path", default=None, help="Override bridge.json path.")
    parser.add_argument("--no-launch", action="store_true", help="Do not auto-launch GUI.")
    parser.add_argument("--timeout", type=float, default=120.0, help="RPC timeout in seconds.")

    sub = parser.add_subparsers(dest="command", required=True)

    # session
    p_sess = sub.add_parser("session", help="Inspect or ensure the live GUI session.")
    p_sess_sub = p_sess.add_subparsers(dest="session_cmd", required=True)
    p_sess_sub.add_parser("ensure", help="Launch GUI if not running and print health info.")
    p_sess_sub.add_parser("state", help="Print full workspace state JSON.")
    p_sess_sub.add_parser("info", help="Print bridge health info (no auto-launch).")

    # open
    p_open = sub.add_parser("open", help="Open CSV/UFS/TAS file(s) in the GUI.")
    p_open.add_argument("paths", nargs="+", help="File paths to load.")
    p_open.add_argument("--clear", action="store_true", help="Start a fresh workspace first.")
    p_open.add_argument("--no-focus", action="store_true", help="Do not bring window to front.")

    # inspect
    p_insp = sub.add_parser("inspect", help="Inspect diagnostics of a dataset.")
    p_insp.add_argument("--node", dest="node_id", default=None)
    p_insp.add_argument("--index", type=int, default=None)

    # select
    p_sel = sub.add_parser("select", help="Select active dataset by node id or index.")
    p_sel.add_argument("--node", dest="node_id", default=None)
    p_sel.add_argument("--index", type=int, default=None)

    # undo / redo
    sub.add_parser("undo", help="Undo last workspace operation.")
    sub.add_parser("redo", help="Redo last undone workspace operation.")

    # bg
    p_bg = sub.add_parser("bg", help="Preview or apply background subtraction.")
    p_bg.add_argument("--node", dest="node_id", default=None)
    p_bg.add_argument("--mode", choices=("time_window", "first_n", "dataset"), default=None)
    p_bg.add_argument("--estimator", choices=("mean", "median", "trimmed_3sigma"), default=None)
    p_bg.add_argument("--t-min", type=float, default=None)
    p_bg.add_argument("--t-max", type=float, default=None)
    p_bg.add_argument("--n-first", type=int, default=None)
    p_bg.add_argument("--bg-node", dest="bg_node_id", default=None)
    p_bg.add_argument("--apply", action="store_true", help="Commit background step.")
    p_bg.add_argument("--no-dialog", action="store_true", help="Skip opening dialog.")

    # chirp
    p_ch = sub.add_parser("chirp", help="Preview or apply chirp correction.")
    p_ch.add_argument("--node", dest="node_id", default=None)
    p_ch.add_argument("--method", choices=("auto", "half_peak", "noise_jump"), default="auto")
    p_ch.add_argument("--signal", choices=("auto", "step", "pulse", "bipolar", "artifact"), default="auto")
    p_ch.add_argument("--model", dest="model_choice", choices=("auto", "inverse", "quadratic", "cubic", "spline"), default="auto")
    p_ch.add_argument("--monotone", choices=("increasing", "decreasing", "auto", "none"), default="increasing", help="Monotonicity constraint for auto-chirp fitting.")
    p_ch.add_argument("--exclude", dest="excluded", default=None, help="Excluded nm bands, e.g. 500-515,620-630")
    p_ch.add_argument("--output-mode", choices=("common", "high_order", "per_wavelength"), default=None)
    p_ch.add_argument("--heatmap-mode", choices=("common", "individual"), default=None)
    p_ch.add_argument("--preview-corrected", action="store_true")
    p_ch.add_argument("--apply", action="store_true", help="Commit chirp step.")
    p_ch.add_argument("--no-dialog", action="store_true", help="Skip opening dialog.")
    p_ch.add_argument("--batch-nodes", nargs="*", default=None, help="Additional node IDs to apply the same chirp curve.")
    p_ch.add_argument("--ref-offset", action="store_true", help="Estimate per-file additive t0 offset for batch targets.")

    # polarization
    p_pol = sub.add_parser("polarization", help="Preview or apply two-channel polarization / difference.")
    p_pol.add_argument("--a", dest="node_a", required=True)
    p_pol.add_argument("--b", dest="node_b", required=True)
    p_pol.add_argument("--mode", choices=("normal", "circular", "linear"), default="circular")
    p_pol.add_argument("--output", choices=("difference", "sum", "average", "polarization", "anisotropy", "isotropic"), default=None)
    p_pol.add_argument("--scale-a", type=float, default=None)
    p_pol.add_argument("--scale-b", type=float, default=None)
    p_pol.add_argument("--t0-b", dest="t0_b_ps", type=float, default=None)
    p_pol.add_argument("--threshold-od", type=float, default=None)
    p_pol.add_argument("--calibrate-region", nargs=4, type=float, metavar=("WL0", "WL1", "T0", "T1"), default=None)
    p_pol.add_argument("--calibrate-method", choices=("mean", "least_squares"), default="mean")
    p_pol.add_argument("--apply", action="store_true", help="Commit polarization/difference result.")
    p_pol.add_argument("--no-dialog", action="store_true")
    p_pol.add_argument("--keep-dialog", action="store_true")

    # op
    p_op = sub.add_parser("op", help="Apply a generic pipeline op (e.g. t0_shift, smooth, crop, average).")
    p_op.add_argument("op_name")
    p_op.add_argument("--node", dest="node_id", default=None)
    p_op.add_argument("--nodes", nargs="*", dest="node_ids", default=None, help="Multiple input node IDs (for combine ops).")
    p_op.add_argument("--params", default="{}", help="JSON object of operator parameters.")

    # view
    p_view = sub.add_parser("view", help="Inspect or update live view ranges, colorbar, time scale, and cursor.")
    p_view.add_argument("--node", dest="node_id", default=None)
    p_view.add_argument("--wl-range", nargs=2, type=float, metavar=("LO", "HI"), default=None)
    p_view.add_argument("--time-range", nargs=2, type=float, metavar=("LO", "HI"), default=None)
    p_view.add_argument("--tr-ylim", nargs=2, type=float, metavar=("LO", "HI"), default=None)
    p_view.add_argument("--bl-ylim", nargs=2, type=float, metavar=("LO", "HI"), default=None)
    p_view.add_argument("--time-scale", choices=("linear", "lin", "log", "logarithmic", "linlog", "mixed", "hybrid"), default=None)
    p_view.add_argument("--heatmap-time-scale", choices=("linear", "lin", "log", "logarithmic", "linlog", "mixed", "hybrid"), default=None)
    p_view.add_argument("--tr-scale", choices=("linear", "lin", "log", "logarithmic", "linlog", "mixed", "hybrid"), default=None)
    p_view.add_argument("--linlog-threshold", dest="linlog_threshold_ps", type=float, default=None)
    p_view.add_argument("--color-range", nargs=2, type=float, metavar=("VMIN", "VMAX"), default=None)
    p_view.add_argument("--color-preset", choices=("auto", "symmetric", "symmetric_robust", "robust", "visible_robust", "visible_symmetric_robust"), default=None)
    p_view.add_argument("--center-zero", dest="color_center_zero", action="store_true", default=None)
    p_view.add_argument("--no-center-zero", dest="color_center_zero", action="store_false")
    p_view.add_argument("--cmap", default=None)
    p_view.add_argument("--unit", choices=("OD", "mOD"), default=None)
    p_view.add_argument("--wl-mode", choices=("nm", "eV"), default=None)
    p_view.add_argument("--heatmap-mode", choices=("common", "per_wavelength", "individual"), default=None)
    p_view.add_argument("--auto-exclude-edge-noise", action="store_true")
    p_view.add_argument("--noise-ratio", type=float, default=4.0)
    p_view.add_argument("--no-recolor", action="store_true")
    p_view.add_argument("--crosshair-wl", type=float, default=None)
    p_view.add_argument("--crosshair-t", type=float, default=None)
    p_view.add_argument("--reset-wl", action="store_true")
    p_view.add_argument("--reset-time", action="store_true")
    p_view.add_argument("--reset-zoom", action="store_true")
    p_view.add_argument("--norm-json", default=None, help="JSON normalization config object.")

    # crop
    p_crop = sub.add_parser("crop", help="Preview, auto-detect edge noise, hide edges in view, or crop dataset.")
    p_crop.add_argument("--node", dest="node_id", default=None)
    p_crop.add_argument("--wl-range", nargs=2, type=float, metavar=("LO", "HI"), default=None)
    p_crop.add_argument("--t-range", nargs=2, type=float, metavar=("LO", "HI"), default=None)
    p_crop.add_argument("--auto-edge-noise", action="store_true")
    p_crop.add_argument("--noise-ratio", type=float, default=None)
    p_crop.add_argument("--view-only", action="store_true", help="Clip plot view range only without mutating data.")
    p_crop.add_argument("--no-recolor", action="store_true")
    p_crop.add_argument("--apply", action="store_true", help="Commit crop to a derived dataset.")
    p_crop.add_argument("--no-dialog", action="store_true")
    p_crop.add_argument("--keep-dialog", action="store_true")

    # smooth
    p_smooth = sub.add_parser("smooth", help="Preview or apply smoothing dialog.")
    p_smooth.add_argument("--node", dest="node_id", default=None)
    p_smooth.add_argument("--axis", choices=("time", "wavelength"), default=None)
    p_smooth.add_argument("--method", choices=("adjacent", "fft", "savgol"), default=None)
    p_smooth.add_argument("--window", type=int, default=None)
    p_smooth.add_argument("--polyorder", type=int, default=None)
    p_smooth.add_argument("--apply", action="store_true")
    p_smooth.add_argument("--no-dialog", action="store_true")
    p_smooth.add_argument("--keep-dialog", action="store_true")

    # t0
    p_t0 = sub.add_parser("t0", help="Preview or apply time-zero shift dialog.")
    p_t0.add_argument("--node", dest="node_id", default=None)
    p_t0.add_argument("--t0", type=float, default=None)
    p_t0.add_argument("--apply", action="store_true")
    p_t0.add_argument("--no-dialog", action="store_true")
    p_t0.add_argument("--keep-dialog", action="store_true")

    # dialog
    p_dlg = sub.add_parser("dialog", help="Open any interactive easyTA dialog non-blockingly.")
    p_dlg.add_argument(
        "name",
        choices=(
            "background", "chirp", "polarization", "crop", "smooth", "t0",
            "manual_chirp", "compare_maps", "pipeline_history", "batch_chirp",
            "batch_pipeline", "kinetics_fit", "global_fit", "peak_tracking",
            "power", "multiexciton", "spin",
        ),
    )
    p_dlg.add_argument("--node", dest="node_id", default=None)
    p_dlg.add_argument("--nodes", nargs="*", dest="node_ids", default=None)
    p_dlg.add_argument("--a", dest="node_a", default=None)
    p_dlg.add_argument("--b", dest="node_b", default=None)
    p_dlg.add_argument("--params", default="{}", help="JSON object of optional dialog parameters.")

    # snapshot
    p_snap = sub.add_parser("snapshot", help="Capture a PNG screenshot of a plot, window, or dialog.")
    p_snap.add_argument("target", nargs="?", default="window", choices=("heatmap", "kinetics", "spectrum", "window", "dialog"))
    p_snap.add_argument("--out", dest="out_path", default=None)

    # export
    p_exp = sub.add_parser("export", help="Export processed data, .tas recipe, and workflow report.")
    p_exp.add_argument("--node", dest="node_id", default=None)
    p_exp.add_argument("--out-dir", dest="output_dir", default=None)
    p_exp.add_argument("--stem", default=None)
    p_exp.add_argument("--all-derived", action="store_true")
    p_exp.add_argument("--no-processed-copy", action="store_true")
    p_exp.add_argument("--no-csv", action="store_true")
    p_exp.add_argument("--no-tas", action="store_true")
    p_exp.add_argument("--no-md", action="store_true")
    p_exp.add_argument("--no-log", action="store_true")

    # avg
    p_avg = sub.add_parser("avg", help="Extract/retain interval-averaged kinetics or spectrum.")
    p_avg.add_argument("--kind", choices=("kinetics", "spectrum"), default="kinetics")
    p_avg.add_argument("--lo", type=float, required=True)
    p_avg.add_argument("--hi", type=float, required=True)
    p_avg.add_argument("--node", dest="node_id", default=None)
    p_avg.add_argument("--preview-only", action="store_true")
    p_avg.add_argument("--out", dest="out_csv", default=None)
    p_avg.add_argument("--include-arrays", action="store_true")

    # fit-kinetics
    p_fk = sub.add_parser("fit-kinetics", help="Run single-curve multi-exponential kinetics fit.")
    p_fk.add_argument("--node", dest="node_id", default=None)
    p_fk.add_argument("--wl", dest="wavelength", type=float, default=None)
    p_fk.add_argument("--wl-range", nargs=2, type=float, metavar=("LO", "HI"), default=None)
    p_fk.add_argument("--components", type=int, choices=(1, 2, 3), default=1)
    p_fk.add_argument("--range", dest="range_ps", nargs=2, type=float, metavar=("LO", "HI"), default=None)
    p_fk.add_argument("--exclude", dest="exclude_ps", nargs=2, type=float, action="append", metavar=("LO", "HI"), default=None)
    p_fk.add_argument("--irf", action="store_true")
    p_fk.add_argument("--t0", type=float, default=0.0)
    p_fk.add_argument("--fwhm", type=float, default=None)
    p_fk.add_argument("--free-t0", action="store_true")
    p_fk.add_argument("--fix-fwhm", action="store_true")
    p_fk.add_argument("--background", action="store_true")
    p_fk.add_argument("--overlay", action="store_true")
    p_fk.add_argument("--no-save", action="store_true")
    p_fk.add_argument("--show-dialog", action="store_true")
    p_fk.add_argument("--out", dest="out_csv", default=None)

    # fit-global
    p_fg = sub.add_parser("fit-global", help="Run SVD preview and/or global multi-wavelength kinetics fit.")
    p_fg.add_argument("--node", dest="node_id", default=None)
    p_fg.add_argument("--components", type=int, choices=(1, 2, 3), default=2)
    p_fg.add_argument("--range-ps", nargs=2, type=float, metavar=("LO", "HI"), default=None)
    p_fg.add_argument("--range-nm", nargs=2, type=float, metavar=("LO", "HI"), default=None)
    p_fg.add_argument("--irf", action="store_true")
    p_fg.add_argument("--t0", type=float, default=0.0)
    p_fg.add_argument("--fwhm", type=float, default=None)
    p_fg.add_argument("--background", action="store_true")
    p_fg.add_argument("--svd-only", action="store_true")
    p_fg.add_argument("--no-save", action="store_true")
    p_fg.add_argument("--show-dialog", action="store_true")
    p_fg.add_argument("--out", dest="out_csv", default=None)

    # fit-spin
    p_fs = sub.add_parser("fit-spin", help="Run two-channel polarization/anisotropy decay fitting.")
    p_fs.add_argument("--a", dest="node_a", required=True)
    p_fs.add_argument("--b", dest="node_b", required=True)
    p_fs.add_argument("--mode", choices=("normal", "circular", "linear"), default="circular")
    p_fs.add_argument("--wl-range", nargs=2, type=float, metavar=("LO", "HI"), required=True)
    p_fs.add_argument("--baseline", nargs=2, type=float, metavar=("LO", "HI"), required=True)
    p_fs.add_argument("--window", nargs=2, type=float, metavar=("LO", "HI"), required=True)
    p_fs.add_argument("--scale-a", type=float, default=1.0)
    p_fs.add_argument("--scale-b", type=float, default=1.0)
    p_fs.add_argument("--t0-b", dest="t0_b_ps", type=float, default=0.0)
    p_fs.add_argument("--threshold-od", type=float, default=0.0)
    p_fs.add_argument("--components", type=int, choices=(1, 2), default=1)
    p_fs.add_argument("--offset", action="store_true")
    p_fs.add_argument("--fwhm", type=float, default=0.0)
    p_fs.add_argument("--irf-zero", type=float, default=0.0)
    p_fs.add_argument("--spectral", action="store_true")
    p_fs.add_argument("--independent", action="store_true")
    p_fs.add_argument("--show-dialog", action="store_true")
    p_fs.add_argument("--out", dest="out_csv", default=None)

    # peak-track
    p_pt = sub.add_parser("peak-track", help="Track spectral peak shift and FWHM broadening over delay.")
    p_pt.add_argument("--node", dest="node_id", default=None)
    p_pt.add_argument("--wl-range", nargs=2, type=float, metavar=("LO", "HI"), default=None)
    p_pt.add_argument("--time-range", nargs=2, type=float, metavar=("LO", "HI"), default=None)
    p_pt.add_argument("--polarity", choices=("max", "min", "abs"), default="max")
    p_pt.add_argument("--method", choices=("parabolic", "gaussian", "argmax", "centroid"), default="parabolic")
    p_pt.add_argument("--min-amplitude", type=float, default=None)
    p_pt.add_argument("--baseline-t-max", type=float, default=0.0)
    p_pt.add_argument("--snr", dest="snr_sigma", type=float, default=3.0)
    p_pt.add_argument("--show-dialog", action="store_true")
    p_pt.add_argument("--out", dest="out_csv", default=None)

    # power
    p_pw = sub.add_parser("power", help="Run power-dependence extraction and model fitting.")
    p_pw.add_argument("--nodes", nargs="*", dest="node_ids", default=None)
    p_pw.add_argument("--powers", nargs="*", type=float, dest="powers_uW", default=None)
    p_pw.add_argument("--band", nargs=2, type=float, metavar=("LO", "HI"), required=True)
    p_pw.add_argument("--window", nargs=2, type=float, metavar=("LO", "HI"), required=True)
    p_pw.add_argument("--method", default="mean")
    p_pw.add_argument("--model", choices=("linear", "power", "saturation", "poisson"), default="power")
    p_pw.add_argument("--shift", type=float, default=0.0)
    p_pw.add_argument("--bleach", action="store_true")
    p_pw.add_argument("--beam-json", default=None, help="JSON object of beam_factors kwargs.")
    p_pw.add_argument("--show-dialog", action="store_true")
    p_pw.add_argument("--out", dest="out_csv", default=None)

    # multiexciton
    p_mx = sub.add_parser("multiexciton", help="Run multiexciton tail-subtraction or cascade Auger analysis.")
    p_mx.add_argument("--nodes", nargs="*", dest="node_ids", default=None)
    p_mx.add_argument("--powers", nargs="*", type=float, dest="powers_uW", default=None)
    p_mx.add_argument("--band", nargs=2, type=float, metavar=("LO", "HI"), required=True)
    p_mx.add_argument("--mode", choices=("single", "shared", "cascade"), default="single")
    p_mx.add_argument("--window", nargs=2, type=float, metavar=("LO", "HI"), required=True)
    p_mx.add_argument("--tail", nargs=2, type=float, metavar=("LO", "HI"), default=None)
    p_mx.add_argument("--reference", type=float, default=None)
    p_mx.add_argument("--target", type=float, default=None)
    p_mx.add_argument("--factor", type=float, default=1.0)
    p_mx.add_argument("--zero", type=float, default=0.0)
    p_mx.add_argument("--fwhm", type=float, default=0.0)
    p_mx.add_argument("--seeds", nargs="*", type=float, default=None)
    p_mx.add_argument("--refine", action="store_true")
    p_mx.add_argument("--spectral", action="store_true")
    p_mx.add_argument("--qy", type=float, default=None)
    p_mx.add_argument("--radiative-ps", type=float, default=None)
    p_mx.add_argument("--other-rate", type=float, default=0.0)
    p_mx.add_argument("--beam-json", default=None)
    p_mx.add_argument("--sigma", type=float, default=None)
    p_mx.add_argument("--show-dialog", action="store_true")
    p_mx.add_argument("--out", dest="out_csv", default=None)

    # export-ppt
    p_ppt = sub.add_parser("export-ppt", help="Export current 3 plots to a new or existing PowerPoint (.pptx).")
    p_ppt.add_argument("--path", required=True)
    p_ppt.add_argument("--append", action="store_true")
    p_ppt.add_argument("--node", dest="node_id", default=None)

    # export-origin
    p_org = sub.add_parser("export-origin", help="Export plots to Origin via isolated COM helper (or selftest).")
    p_org.add_argument("--plot", dest="plot_key", choices=("all", "spectrum", "kinetics", "heatmap", "selftest"), default="all")
    p_org.add_argument("--node", dest="node_id", default=None)

    return parser


def run_ctl_cli(argv):
    parser = _build_parser()
    args = parser.parse_args(argv)
    client = BridgeClient(state_path=args.state_path)
    auto_launch = not args.no_launch

    try:
        cmd = args.command
        if cmd == "session":
            if args.session_cmd == "info":
                info = client.health()
                if info is None:
                    raise BridgeError("easyTA GUI bridge is not running.")
                _emit({"ok": True, "result": info})
                return 0
            if args.session_cmd == "ensure":
                info = client.ensure_running(launch=auto_launch)
                _emit({"ok": True, "result": info})
                return 0
            result = client.call("get_state", timeout=args.timeout, auto_launch=auto_launch)
            _emit({"ok": True, "result": result})
            return 0

        if cmd == "open":
            params = {
                "paths": args.paths,
                "clear": bool(args.clear),
                "focus": not args.no_focus,
            }
            result = client.call("open", params, timeout=args.timeout, auto_launch=auto_launch)
        elif cmd == "inspect":
            result = client.call(
                "inspect",
                {"node_id": args.node_id, "index": args.index},
                timeout=args.timeout,
                auto_launch=auto_launch,
            )
        elif cmd == "select":
            result = client.call(
                "select",
                {"node_id": args.node_id, "index": args.index},
                timeout=args.timeout,
                auto_launch=auto_launch,
            )
        elif cmd in ("undo", "redo"):
            result = client.call(cmd, {}, timeout=args.timeout, auto_launch=auto_launch)
        elif cmd == "bg":
            params = {
                "node_id": args.node_id,
                "mode": args.mode,
                "estimator": args.estimator,
                "t_min": args.t_min,
                "t_max": args.t_max,
                "n_first": args.n_first,
                "bg_node_id": args.bg_node_id,
                "apply": bool(args.apply),
                "show_dialog": not args.no_dialog,
            }
            result = client.call("background", params, timeout=args.timeout, auto_launch=auto_launch)
        elif cmd == "chirp":
            params = {
                "node_id": args.node_id,
                "method": args.method,
                "signal": args.signal,
                "model_choice": args.model_choice,
                "monotone": args.monotone,
                "excluded": _parse_excluded(args.excluded),
                "output_mode": args.output_mode,
                "heatmap_mode": args.heatmap_mode,
                "apply": bool(args.apply),
                "show_dialog": not args.no_dialog,
                "show_corrected_preview": bool(args.preview_corrected),
                "batch_node_ids": args.batch_nodes or [],
                "use_reference_offset": bool(args.ref_offset),
            }
            result = client.call("chirp", params, timeout=args.timeout, auto_launch=auto_launch)
        elif cmd == "polarization":
            params = {
                "node_a": args.node_a,
                "node_b": args.node_b,
                "mode": args.mode,
                "output": args.output,
                "scale_a": args.scale_a,
                "scale_b": args.scale_b,
                "t0_b_ps": args.t0_b_ps,
                "threshold_od": args.threshold_od,
                "calibrate_region": args.calibrate_region,
                "calibrate_method": args.calibrate_method,
                "apply": bool(args.apply),
                "show_dialog": not args.no_dialog,
                "close_dialog": not args.keep_dialog,
            }
            result = client.call("polarization", params, timeout=args.timeout, auto_launch=auto_launch)
        elif cmd == "op":
            op_params = json.loads(args.params)
            result = client.call(
                "run_op",
                {"op": args.op_name, "node_id": args.node_id, "node_ids": args.node_ids, "params": op_params},
                timeout=args.timeout,
                auto_launch=auto_launch,
            )
        elif cmd == "view":
            params = {
                "node_id": args.node_id,
                "wl_range": args.wl_range,
                "time_range": args.time_range,
                "tr_ylim": args.tr_ylim,
                "bl_ylim": args.bl_ylim,
                "time_scale": args.time_scale,
                "heatmap_time_scale": args.heatmap_time_scale,
                "tr_scale": args.tr_scale,
                "linlog_threshold_ps": args.linlog_threshold_ps,
                "color_range": args.color_range,
                "color_preset": args.color_preset,
                "color_center_zero": args.color_center_zero,
                "cmap": args.cmap,
                "unit": args.unit,
                "wl_mode": args.wl_mode,
                "heatmap_mode": args.heatmap_mode,
                "auto_exclude_edge_noise": bool(args.auto_exclude_edge_noise),
                "noise_ratio": args.noise_ratio,
                "recolor": not args.no_recolor,
                "crosshair_wl": args.crosshair_wl,
                "crosshair_t": args.crosshair_t,
                "reset_wl": bool(args.reset_wl),
                "reset_time": bool(args.reset_time),
                "reset_zoom": bool(args.reset_zoom),
                "normalize": json.loads(args.norm_json) if args.norm_json else None,
            }
            result = client.call("view", params, timeout=args.timeout, auto_launch=auto_launch)
        elif cmd == "crop":
            params = {
                "node_id": args.node_id,
                "wl_min": args.wl_range[0] if args.wl_range else None,
                "wl_max": args.wl_range[1] if args.wl_range else None,
                "t_min": args.t_range[0] if args.t_range else None,
                "t_max": args.t_range[1] if args.t_range else None,
                "auto_edge_noise": bool(args.auto_edge_noise),
                "noise_ratio": args.noise_ratio,
                "view_only": bool(args.view_only),
                "recolor": not args.no_recolor,
                "apply": bool(args.apply),
                "show_dialog": not args.no_dialog,
                "close_dialog": not args.keep_dialog,
            }
            result = client.call("crop", params, timeout=args.timeout, auto_launch=auto_launch)
        elif cmd == "smooth":
            params = {
                "node_id": args.node_id,
                "axis": args.axis,
                "method": args.method,
                "window": args.window,
                "polyorder": args.polyorder,
                "apply": bool(args.apply),
                "show_dialog": not args.no_dialog,
                "close_dialog": not args.keep_dialog,
            }
            result = client.call("smooth", params, timeout=args.timeout, auto_launch=auto_launch)
        elif cmd == "t0":
            params = {
                "node_id": args.node_id,
                "t0": args.t0,
                "apply": bool(args.apply),
                "show_dialog": not args.no_dialog,
                "close_dialog": not args.keep_dialog,
            }
            result = client.call("t0", params, timeout=args.timeout, auto_launch=auto_launch)
        elif cmd == "dialog":
            dlg_params = json.loads(args.params or "{}")
            result = client.call(
                "open_dialog",
                {
                    "dialog": args.name,
                    "node_id": args.node_id,
                    "node_ids": args.node_ids,
                    "node_a": args.node_a,
                    "node_b": args.node_b,
                    "params": dlg_params,
                },
                timeout=args.timeout,
                auto_launch=auto_launch,
            )
        elif cmd == "snapshot":
            result = client.call(
                "snapshot",
                {"target": args.target, "out_path": args.out_path},
                timeout=args.timeout,
                auto_launch=auto_launch,
            )
        elif cmd == "export":
            params = {
                "node_id": args.node_id,
                "output_dir": args.output_dir,
                "stem": args.stem,
                "export_all_derived": bool(args.all_derived),
                "keep_processed_copy": not args.no_processed_copy,
                "export_csv": not args.no_csv,
                "export_tas": not args.no_tas,
                "export_md": not args.no_md,
                "export_log": not args.no_log,
            }
            result = client.call("export_workflow", params, timeout=args.timeout, auto_launch=auto_launch)
        elif cmd == "avg":
            params = {
                "kind": args.kind,
                "lo": args.lo,
                "hi": args.hi,
                "node_id": args.node_id,
                "retain": not args.preview_only,
                "show_band": bool(args.preview_only),
                "out_csv": args.out_csv,
                "include_arrays": bool(args.include_arrays),
            }
            result = client.call("average", params, timeout=args.timeout, auto_launch=auto_launch)
        elif cmd == "fit-kinetics":
            params = {
                "node_id": args.node_id,
                "wavelength": args.wavelength,
                "wl_range": args.wl_range,
                "components": args.components,
                "range_ps": args.range_ps,
                "exclude_ps": args.exclude_ps,
                "irf": bool(args.irf),
                "t0": args.t0,
                "fwhm": args.fwhm,
                "fix_t0": not args.free_t0,
                "fix_fwhm": bool(args.fix_fwhm),
                "background": bool(args.background),
                "overlay": bool(args.overlay),
                "save_to_workspace": not args.no_save,
                "show_dialog": bool(args.show_dialog),
                "out_csv": args.out_csv,
            }
            result = client.call("kinetics_fit", params, timeout=args.timeout, auto_launch=auto_launch)
        elif cmd == "fit-global":
            params = {
                "node_id": args.node_id,
                "components": args.components,
                "range_ps": args.range_ps,
                "range_nm": args.range_nm,
                "irf": bool(args.irf),
                "t0": args.t0,
                "fwhm": args.fwhm,
                "background": bool(args.background),
                "svd_only": bool(args.svd_only),
                "save_to_workspace": not args.no_save,
                "show_dialog": bool(args.show_dialog),
                "out_csv": args.out_csv,
            }
            result = client.call("global_fit", params, timeout=args.timeout, auto_launch=auto_launch)
        elif cmd == "fit-spin":
            params = {
                "node_a": args.node_a,
                "node_b": args.node_b,
                "mode": args.mode,
                "wavelength_range": args.wl_range,
                "baseline": args.baseline,
                "fit_window": args.window,
                "scale_a": args.scale_a,
                "scale_b": args.scale_b,
                "t0_b_ps": args.t0_b_ps,
                "threshold_od": args.threshold_od,
                "components": args.components,
                "offset": bool(args.offset),
                "fwhm": args.fwhm,
                "irf_zero": args.irf_zero,
                "spectral": bool(args.spectral),
                "independent": bool(args.independent),
                "show_dialog": bool(args.show_dialog),
                "out_csv": args.out_csv,
            }
            result = client.call("spin_fit", params, timeout=args.timeout, auto_launch=auto_launch)
        elif cmd == "peak-track":
            params = {
                "node_id": args.node_id,
                "wl_range": args.wl_range,
                "time_range": args.time_range,
                "polarity": args.polarity,
                "method": args.method,
                "min_amplitude": args.min_amplitude,
                "baseline_t_max": args.baseline_t_max,
                "snr_sigma": args.snr_sigma,
                "show_dialog": bool(args.show_dialog),
                "out_csv": args.out_csv,
            }
            result = client.call("peak_tracking", params, timeout=args.timeout, auto_launch=auto_launch)
        elif cmd == "power":
            params = {
                "node_ids": args.node_ids,
                "powers_uW": args.powers_uW,
                "band": args.band,
                "window": args.window,
                "method": args.method,
                "model": args.model,
                "shift": args.shift,
                "bleach": bool(args.bleach),
                "beam": json.loads(args.beam_json) if args.beam_json else None,
                "show_dialog": bool(args.show_dialog),
                "out_csv": args.out_csv,
            }
            result = client.call("power_analysis", params, timeout=args.timeout, auto_launch=auto_launch)
        elif cmd == "multiexciton":
            params = {
                "node_ids": args.node_ids,
                "powers_uW": args.powers_uW,
                "band": args.band,
                "mode": args.mode,
                "window": args.window,
                "tail": args.tail,
                "reference": args.reference,
                "target": args.target,
                "factor": args.factor,
                "zero": args.zero,
                "fwhm": args.fwhm,
                "seeds": args.seeds,
                "refine": bool(args.refine),
                "spectral": bool(args.spectral),
                "qy": args.qy,
                "radiative_ps": args.radiative_ps,
                "other_rate": args.other_rate,
                "beam": json.loads(args.beam_json) if args.beam_json else None,
                "sigma": args.sigma,
                "show_dialog": bool(args.show_dialog),
                "out_csv": args.out_csv,
            }
            result = client.call("multiexciton", params, timeout=args.timeout, auto_launch=auto_launch)
        elif cmd == "export-ppt":
            params = {
                "path": args.path,
                "append": bool(args.append),
                "node_id": args.node_id,
            }
            result = client.call("export_ppt", params, timeout=args.timeout, auto_launch=auto_launch)
        elif cmd == "export-origin":
            params = {
                "plot_key": args.plot_key,
                "node_id": args.node_id,
            }
            result = client.call("export_origin", params, timeout=args.timeout, auto_launch=auto_launch)
        else:
            raise ValueError(f"Unknown command: {cmd}")

        _emit({"ok": True, "result": result})
        return 0
    except Exception as exc:            # noqa: BLE001
        _emit({"ok": False, "error": str(exc), "error_type": type(exc).__name__}, stream=sys.stderr)
        return 1
