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
    p_op = sub.add_parser("op", help="Apply a generic pipeline op (e.g. t0_shift, smooth).")
    p_op.add_argument("op_name")
    p_op.add_argument("--node", dest="node_id", default=None)
    p_op.add_argument("--params", default="{}", help="JSON object of operator parameters.")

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
                {"op": args.op_name, "node_id": args.node_id, "params": op_params},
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
        else:
            raise ValueError(f"Unknown command: {cmd}")

        _emit({"ok": True, "result": result})
        return 0
    except Exception as exc:            # noqa: BLE001
        _emit({"ok": False, "error": str(exc), "error_type": type(exc).__name__}, stream=sys.stderr)
        return 1
