# -*- coding: utf-8 -*-
"""Bridge RPC handlers that drive a live QtApp on the Qt main thread."""
import os
import re
import tempfile

import numpy as np
from PySide6 import QtCore, QtWidgets

from .. import APP_NAME, __version__
from ..core import auto_chirp, journal as journal_core
from ..core.kernel import (
    CHIRP_MODE_BY_LABEL,
    VIEW_OPS,
    compute_background_preview,
    json_safe,
    pipeline_suffix_chain,
)
from ..core.ops import background as bg_op
from ..core.ops import crop as crop_op
from ..core.ops import difference as diff_op
from ..core.ops import polarization as pol_op
from ..core.ops import run_pipeline_op
from ..core.workflow_export import export_workflow_bundle, normalize_source_records
from ..io.sources import source_file_record
from ..ui_qt import chirp_ops, normalization as norm_mod, plot_actions, project_io
from ..ui_qt.dialogs import apply_pipeline_step
from ..ui_qt.plotting import UNIT_MOD, UNIT_OD, normalize_time_scale, robust_range
from ..ui_qt.state import ratio_label, signal_scale


def _is_alive(widget):
    if widget is None:
        return False
    try:
        import shiboken6
        return bool(shiboken6.isValid(widget))
    except Exception:
        return True


def _bring_to_front(widget):
    if not _is_alive(widget):
        return
    try:
        if widget.isMinimized():
            widget.showNormal()
        else:
            widget.show()
        widget.raise_()
        widget.activateWindow()
    except Exception:                   # noqa: BLE001
        pass


def _process_events():
    try:
        QtWidgets.QApplication.processEvents()
    except Exception:                   # noqa: BLE001
        pass


def inspect_dataset(dataset):
    """Return compact diagnostic statistics for one Dataset."""
    if dataset is None:
        return None
    times = np.asarray(dataset.times, dtype=float).ravel()
    wl = np.asarray(dataset.wavelengths, dtype=float).ravel()
    data = np.asarray(dataset.data, dtype=float)
    finite_t = times[np.isfinite(times)]
    finite_wl = wl[np.isfinite(wl)]
    neg_mask = np.isfinite(times) & (times < 0.0)
    neg_times = times[neg_mask]

    baseline_mean_od = None
    baseline_std_od = None
    baseline_rms_od = None
    if neg_times.size > 0:
        sub = data[:, neg_mask]
        vals = sub[np.isfinite(sub)]
        if vals.size:
            baseline_mean_od = float(np.mean(vals))
            baseline_std_od = float(np.std(vals, ddof=1)) if vals.size >= 2 else 0.0
            baseline_rms_od = float(np.sqrt(np.mean(vals ** 2)))

    finite_mask = np.isfinite(data)
    nan_fraction = float(1.0 - finite_mask.sum() / data.size) if data.size else 1.0
    peak_abs_od = None
    peak_wl = None
    peak_t = None
    if finite_mask.any():
        abs_data = np.where(finite_mask, np.abs(data), -np.inf)
        idx = np.unravel_index(int(np.argmax(abs_data)), data.shape)
        peak_abs_od = float(data[idx])
        peak_wl = float(wl[idx[0]]) if idx[0] < wl.size else None
        peak_t = float(times[idx[1]]) if idx[1] < times.size else None

    suggested_clean_wl = None
    if wl.size >= 5 and times.size >= 2 and data.ndim == 2:
        try:
            suggested_clean_wl = crop_op.detect_edge_noise_bounds(wl, times, data)
        except Exception:               # noqa: BLE001
            suggested_clean_wl = None

    return {
        "node_id": getattr(dataset, "node_id", None),
        "name": str(getattr(dataset, "name", "")),
        "path": getattr(dataset, "path", None),
        "is_derived": bool(getattr(dataset, "is_derived", False)),
        "parent_id": getattr(dataset, "parent_id", None),
        "op": getattr(dataset, "op", None),
        "ratio_label": getattr(dataset, "ratio_label", ""),
        "n_wavelengths": int(wl.size),
        "n_times": int(times.size),
        "shape": [int(data.shape[0]), int(data.shape[1])] if data.ndim == 2 else list(data.shape),
        "wl_min": float(finite_wl.min()) if finite_wl.size else None,
        "wl_max": float(finite_wl.max()) if finite_wl.size else None,
        "t_min": float(finite_t.min()) if finite_t.size else None,
        "t_max": float(finite_t.max()) if finite_t.size else None,
        "neg_delay_count": int(neg_times.size),
        "neg_t_range": [float(neg_times.min()), float(neg_times.max())] if neg_times.size else None,
        "baseline_mean_od": baseline_mean_od,
        "baseline_std_od": baseline_std_od,
        "baseline_rms_od": baseline_rms_od,
        "baseline_mean_mod": baseline_mean_od * 1000.0 if baseline_mean_od is not None else None,
        "baseline_rms_mod": baseline_rms_od * 1000.0 if baseline_rms_od is not None else None,
        "peak_abs_od": peak_abs_od,
        "peak_wl_nm": peak_wl,
        "peak_t_ps": peak_t,
        "nan_fraction": nan_fraction,
        "suggested_clean_wl_range": suggested_clean_wl,
    }


def _view_state_summary(app):
    """Return a JSON-safe snapshot of current display ranges, scales, and cursor."""
    ds = app.data.dataset
    wl_range = None
    time_range = None
    color_levels = None
    crosshair_wl = None
    crosshair_t = None
    if ds is not None:
        try:
            lo, hi = app._bl_xlim()
            wl_range = [float(lo), float(hi)]
        except Exception:               # noqa: BLE001
            wl_range = None
        try:
            lo, hi = app._tr_xlim()
            time_range = [float(lo), float(hi)]
        except Exception:               # noqa: BLE001
            time_range = None
        try:
            lo, hi = app.heat_panel.levels()
            color_levels = [float(lo), float(hi)]
        except Exception:               # noqa: BLE001
            color_levels = None
        try:
            wl_arr = np.asarray(ds.wavelengths, dtype=float)
            idx = int(np.clip(app.data.wl_idx or 0, 0, wl_arr.size - 1)) if wl_arr.size else None
            crosshair_wl = float(wl_arr[idx]) if idx is not None else None
        except Exception:               # noqa: BLE001
            crosshair_wl = None
        try:
            t_arr = np.asarray(ds.times, dtype=float)
            idx = int(np.clip(app.data.t_idx or 0, 0, t_arr.size - 1)) if t_arr.size else None
            crosshair_t = float(t_arr[idx]) if idx is not None else None
        except Exception:               # noqa: BLE001
            crosshair_t = None
    return {
        "wl_range": wl_range,
        "time_range": time_range,
        "tr_ylim": [float(v) for v in app.ranges.tr_ylim] if app.ranges.tr_ylim is not None else None,
        "bl_ylim": [float(v) for v in app.ranges.bl_ylim] if app.ranges.bl_ylim is not None else None,
        "tr_scale": str(getattr(app.view, "tr_scale", "linear")),
        "heatmap_time_scale": str(getattr(app.view, "heatmap_time_scale", "linear")),
        "linlog_threshold_ps": float(getattr(app.view, "linlog_threshold_ps", 1.0)),
        "color_levels": color_levels,
        "color_manual": app.ranges.vmin is not None or app.ranges.vmax is not None,
        "color_center_zero": bool(getattr(app.ranges, "color_center_zero", True)),
        "cmap_name": str(getattr(app.view, "cmap_name", "RdBu_r")),
        "unit": "mOD" if float(getattr(app.view, "unit_scale", UNIT_MOD)) == float(UNIT_MOD) else "OD",
        "wl_mode": str(getattr(app.view, "wl_mode", "nm")),
        "heatmap_mode": str(getattr(app.view, "heatmap_mode", "common")),
        "crosshair_wl": crosshair_wl,
        "crosshair_t": crosshair_t,
        "kinetics_norm_active": bool(app._norm_active("tr")),
        "spectrum_norm_active": bool(app._norm_active("bl")),
    }


def _dialog_open_entry(widget, extra=None):
    if _is_alive(widget) and widget.isVisible():
        entry = {"open": True}
        if extra:
            entry.update(extra)
        return entry
    return {"open": False}


def _open_dialogs_state(app):
    info = {}
    bg_win = getattr(app, "_bridge_bg_dialog", None)
    if _is_alive(bg_win) and bg_win.isVisible():
        info["background"] = {"open": True, "summary": bg_win.preview_summary()}
    else:
        info["background"] = {"open": False}
    chirp_win = getattr(app, "_chirp_window", None)
    if _is_alive(chirp_win) and chirp_win.isVisible():
        has_fit = bool(chirp_win.fit_state.get("model") or "a" in chirp_win.fit_state)
        info["chirp"] = {
            "open": True,
            "has_fit": has_fit,
            "quality": (chirp_win.fit_state.get("detect") or {}).get("quality") if has_fit else None,
        }
    else:
        info["chirp"] = {"open": False}
    diff_win = getattr(app, "_bridge_diff_dialog", None)
    if _is_alive(diff_win) and diff_win.isVisible():
        info["polarization"] = {
            "open": True,
            "mode": diff_win.tools.mode.currentData(),
            "output": diff_win.tools.output.currentData(),
        }
    else:
        info["polarization"] = {"open": False}
    crop_win = getattr(app, "_bridge_crop_dialog", None)
    info["crop"] = _dialog_open_entry(
        crop_win,
        {"summary": crop_win.preview_summary()} if _is_alive(crop_win) and crop_win.isVisible() else None,
    )
    smooth_win = getattr(app, "_bridge_smooth_dialog", None)
    info["smooth"] = _dialog_open_entry(smooth_win)
    t0_win = getattr(app, "_bridge_t0_dialog", None)
    info["t0"] = _dialog_open_entry(t0_win)
    info["manual_chirp"] = _dialog_open_entry(getattr(app, "_bridge_manual_chirp_dialog", None))
    info["kinetics_fit"] = _dialog_open_entry(getattr(app, "_kinetics_fit_dialog", None))
    info["global_fit"] = _dialog_open_entry(getattr(app, "_global_kinetics_fit_dialog", None))
    info["peak_tracking"] = _dialog_open_entry(getattr(app, "_peak_tracking_dialog", None))
    info["spin"] = _dialog_open_entry(getattr(app, "_bridge_spin_dialog", None))
    info["power"] = _dialog_open_entry(getattr(app, "_bridge_power_dialog", None))
    info["compare_maps"] = _dialog_open_entry(getattr(app, "_bridge_compare_dialog", None))
    info["pipeline_panel"] = _dialog_open_entry(getattr(app, "_pipeline_dialog", None))
    info["batch_pipeline"] = _dialog_open_entry(getattr(app, "_batch_dialog", None))
    return info


def get_state(app):
    files = []
    for index, ds in enumerate(app.data.files):
        shape = list(np.asarray(ds.data).shape)
        files.append({
            "index": index,
            "node_id": getattr(ds, "node_id", None),
            "name": str(getattr(ds, "name", "")),
            "path": getattr(ds, "path", None),
            "is_derived": bool(getattr(ds, "is_derived", False)),
            "parent_id": getattr(ds, "parent_id", None),
            "op": getattr(ds, "op", None),
            "ratio_label": getattr(ds, "ratio_label", ""),
            "shape": shape,
        })
    current_ds = app.data.dataset
    return {
        "app": APP_NAME,
        "version": __version__,
        "project_path": getattr(app, "project_path", None),
        "dirty": bool(app.is_workspace_dirty()),
        "current_node": getattr(current_ds, "node_id", None) if current_ds is not None else None,
        "current_name": str(getattr(current_ds, "name", "")) if current_ds is not None else None,
        "files": files,
        "pipeline": json_safe(list(app.pipeline or [])),
        "open_dialogs": _open_dialogs_state(app),
        "view": _view_state_summary(app),
        "journal_count": len(app.state.journal),
    }


def _resolve_dataset(app, node_id=None, index=None):
    files = list(app.data.files)
    if node_id is not None:
        key = str(node_id)
        for idx, ds in enumerate(files):
            if str(getattr(ds, "node_id", "")) == key:
                return idx, ds
        raise ValueError(f"Dataset node '{key}' not found.")
    if index is not None:
        idx = int(index)
        if 0 <= idx < len(files):
            return idx, files[idx]
        raise ValueError(f"Dataset index {idx} out of range (0..{len(files) - 1}).")
    ds = app.data.dataset
    if ds is None:
        raise ValueError("No dataset is currently loaded.")
    for idx, item in enumerate(files):
        if item is ds:
            return idx, ds
    return None, ds


def _select_dataset(app, node_id=None, index=None):
    idx, ds = _resolve_dataset(app, node_id=node_id, index=index)
    if idx is not None and app.data.dataset is not ds:
        app.set_current(idx)
    return ds


def _root_source_dataset(app, dataset):
    by_id = {
        str(getattr(item, "node_id", "")): item
        for item in app.data.files
        if getattr(item, "node_id", None)
    }
    cur = dataset
    seen = set()
    while cur is not None and getattr(cur, "is_derived", False):
        parent_id = str(getattr(cur, "parent_id", "") or "")
        if not parent_id or parent_id in seen or parent_id not in by_id:
            break
        seen.add(parent_id)
        cur = by_id[parent_id]
    return cur


_PAIR_PATTERNS = (
    ("circular", re.compile(r"(?:^|[_\-\s])(co|cross)(?:[_\-\s.]|$)", re.I)),
    ("linear", re.compile(r"(?:^|[_\-\s])(para(?:llel)?|perp(?:endicular)?)(?:[_\-\s.]|$)", re.I)),
)


def _suggest_pairs(files):
    suggestions = []
    buckets = {"circular": {}, "linear": {}}
    for item in files:
        if item.get("is_derived"):
            continue
        name = os.path.splitext(item.get("name") or "")[0]
        for mode, pattern in _PAIR_PATTERNS:
            match = pattern.search(name)
            if not match:
                continue
            token = match.group(1).lower()
            canon = (
                "co" if token == "co" else
                "cross" if token == "cross" else
                "parallel" if token.startswith("para") else
                "perpendicular"
            )
            stem_key = (name[:match.start(1)] + "{CH}" + name[match.end(1):]).lower()
            buckets[mode].setdefault(stem_key, {})[canon] = item["node_id"]
    for mode, groups in buckets.items():
        first_key, second_key = ("co", "cross") if mode == "circular" else ("parallel", "perpendicular")
        for mapping in groups.values():
            if first_key in mapping and second_key in mapping:
                suggestions.append({
                    "mode": mode,
                    "output": "polarization" if mode == "circular" else "anisotropy",
                    "node_a": mapping[first_key],
                    "node_b": mapping[second_key],
                })
    return suggestions


def _handle_open(app, params):
    paths = params.get("paths") or []
    if isinstance(paths, str):
        paths = [paths]
    abs_paths = [os.path.abspath(str(p)) for p in paths if p]
    if not abs_paths:
        raise ValueError("'paths' must be a non-empty list of file paths.")
    missing = [p for p in abs_paths if not os.path.isfile(p)]
    if missing:
        raise FileNotFoundError(f"File(s) not found: {', '.join(missing)}")

    if params.get("clear"):
        app.new_project(confirm=False)

    tas_paths = [p for p in abs_paths if p.lower().endswith((".tas", ".json"))]
    data_paths = [p for p in abs_paths if p not in tas_paths]
    for path in tas_paths:
        app.open_project(path, show_notes=False)
    if data_paths:
        app.load_paths(data_paths, show_errors=False)

    if params.get("focus", True):
        _bring_to_front(app)
    _process_events()

    state = get_state(app)
    inspections = [inspect_dataset(ds) for ds in app.data.files if not getattr(ds, "is_derived", False)]
    return {
        "state": state,
        "inspections": inspections,
        "suggested_pairs": _suggest_pairs(state["files"]),
    }


def _default_bg_params(dataset, mode, estimator, t_min, t_max, n_first):
    times = np.asarray(dataset.times, dtype=float).ravel()
    neg = times[np.isfinite(times) & (times < 0.0)]
    eff_mode = str(mode or "").strip().lower()
    if not eff_mode:
        eff_mode = "time_window" if neg.size > 0 else "first_n"
    eff_est = str(estimator or "trimmed_3sigma").strip().lower()
    if eff_mode == "time_window" and t_max is None:
        if neg.size > 0:
            t_max = float(neg.max())
        else:
            eff_mode = "first_n"
            if n_first is None:
                n_first = min(10, max(1, times.size // 5))
    if eff_mode == "first_n" and n_first is None:
        n_first = min(10, max(1, times.size // 5))
    return eff_mode, eff_est, t_min, t_max, n_first


def _handle_background(app, params):
    mode = params.get("mode")
    estimator = params.get("estimator", "trimmed_3sigma")
    t_min = params.get("t_min")
    t_max = params.get("t_max")
    n_first = params.get("n_first")
    bg_node_id = params.get("bg_node_id")
    apply_now = bool(params.get("apply", False))
    show_dialog = bool(params.get("show_dialog", True))
    explicit_override = any(
        params.get(k) is not None
        for k in ("mode", "estimator", "t_min", "t_max", "n_first")
    )

    if params.get("node_id") is not None:
        source = _select_dataset(app, node_id=params["node_id"])
    else:
        _idx, source = _resolve_dataset(app)

    if str(mode or "").strip().lower() == "dataset":
        if not bg_node_id:
            raise ValueError("Background mode 'dataset' requires 'bg_node_id'.")
        _bidx, bg_ds = _resolve_dataset(app, node_id=bg_node_id)
        if not apply_now:
            result = bg_op.apply_dataset("background_subtract", [source, bg_ds], {"mode": "dataset"})
            neg_mask = np.isfinite(source.times) & (source.times < 0.0)
            raw_neg = source.data[:, neg_mask] if neg_mask.any() else source.data
            res_neg = result["data"][:, neg_mask] if neg_mask.any() else result["data"]
            raw_f = raw_neg[np.isfinite(raw_neg)]
            res_f = res_neg[np.isfinite(res_neg)]
            return {
                "applied": False,
                "dialog_open": False,
                "summary": {
                    "mode": "dataset",
                    "bg_node_id": bg_ds.node_id,
                    "resampled": result.get("resampled") or [],
                    "before_mean_mod": float(np.mean(raw_f) * 1000.0) if raw_f.size else None,
                    "after_mean_mod": float(np.mean(res_f) * 1000.0) if res_f.size else None,
                    "after_rms_mod": float(np.sqrt(np.mean(res_f ** 2)) * 1000.0) if res_f.size else None,
                },
            }
        app._push_undo("Apply Background Subtraction")
        step_params = {"mode": "dataset"}
        result = run_pipeline_op("background_subtract", [source, bg_ds], step_params)
        dataset = app._apply_op_result(result)
        app._record_op("background_subtract", [source, bg_ds], step_params, dataset)
        _process_events()
        return {
            "applied": True,
            "new_node_id": dataset.node_id,
            "params": step_params,
            "state": get_state(app),
        }

    existing = getattr(app, "_bridge_bg_dialog", None)
    dialog_alive = _is_alive(existing) and existing.isVisible()

    if apply_now:
        if dialog_alive and not explicit_override:
            dataset, step_params, summary = existing.apply_silent()
            app._bridge_bg_dialog = None
            _process_events()
            return {
                "applied": True,
                "new_node_id": dataset.node_id,
                "params": step_params,
                "summary": summary,
                "state": get_state(app),
            }
        if dialog_alive:
            eff_mode, eff_est, t_min, t_max, n_first = _default_bg_params(
                source, mode, estimator, t_min, t_max, n_first
            )
            existing.configure(
                mode=eff_mode, estimator=eff_est,
                t_min=t_min, t_max=t_max, n_first=n_first,
            )
            dataset, step_params, summary = existing.apply_silent()
            app._bridge_bg_dialog = None
            _process_events()
            return {
                "applied": True,
                "new_node_id": dataset.node_id,
                "params": step_params,
                "summary": summary,
                "state": get_state(app),
            }
        eff_mode, eff_est, t_min, t_max, n_first = _default_bg_params(
            source, mode, estimator, t_min, t_max, n_first
        )
        step_params = (
            {"n_first": int(n_first)} if eff_mode == "first_n" and eff_est == "mean"
            else {"mode": "first_n", "n_first": int(n_first), "estimator": eff_est}
            if eff_mode == "first_n"
            else {"mode": "time_window", "t_max": float(t_max), "estimator": eff_est,
                  **({"t_min": float(t_min)} if t_min is not None else {})}
        )
        preview = compute_background_preview(
            source.times, source.wavelengths, source.data, mode=eff_mode,
            n_first=n_first, t_min=t_min, t_max=t_max, estimator=eff_est,
        )
        dataset = apply_pipeline_step(app, "background_subtract", source, step_params)
        _process_events()
        return {
            "applied": True,
            "new_node_id": dataset.node_id,
            "params": step_params,
            "summary": {
                "params": step_params,
                "mode": eff_mode,
                "estimator": preview["effective_estimator"],
                "n_frames": int(preview["n_frames"]),
                "outlier_count": int(preview["outlier_count"]),
                "before_mean_mod": float(preview["raw_mean"] * 1000.0) if np.isfinite(preview["raw_mean"]) else None,
                "after_mean_mod": float(preview["residual_mean"] * 1000.0) if np.isfinite(preview["residual_mean"]) else None,
                "after_rms_mod": float(preview["residual_rms"] * 1000.0) if np.isfinite(preview["residual_rms"]) else None,
            },
            "state": get_state(app),
        }

    eff_mode, eff_est, t_min, t_max, n_first = _default_bg_params(
        source, mode, estimator, t_min, t_max, n_first
    )
    if show_dialog:
        dialog = existing if dialog_alive else app.open_background_dialog()
        if dialog is None:
            raise RuntimeError("Failed to open Background Correction dialog.")
        app._bridge_bg_dialog = dialog
        res = dialog.configure(
            mode=eff_mode, estimator=eff_est,
            t_min=t_min, t_max=t_max, n_first=n_first,
        )
        if res is None:
            raise ValueError(dialog.status_label.text() or "Background preview failed.")
        _bring_to_front(dialog)
        _process_events()
        return {
            "applied": False,
            "dialog_open": True,
            "summary": dialog.preview_summary(),
        }

    preview = compute_background_preview(
        source.times, source.wavelengths, source.data, mode=eff_mode,
        n_first=n_first, t_min=t_min, t_max=t_max, estimator=eff_est,
    )
    step_params = (
        {"n_first": int(n_first)} if eff_mode == "first_n" and eff_est == "mean"
        else {"mode": "first_n", "n_first": int(n_first), "estimator": eff_est}
        if eff_mode == "first_n"
        else {"mode": "time_window", "t_max": float(t_max), "estimator": eff_est,
              **({"t_min": float(t_min)} if t_min is not None else {})}
    )
    return {
        "applied": False,
        "dialog_open": False,
        "summary": {
            "params": step_params,
            "mode": eff_mode,
            "estimator": preview["effective_estimator"],
            "n_frames": int(preview["n_frames"]),
            "outlier_count": int(preview["outlier_count"]),
            "before_mean_mod": float(preview["raw_mean"] * 1000.0) if np.isfinite(preview["raw_mean"]) else None,
            "after_mean_mod": float(preview["residual_mean"] * 1000.0) if np.isfinite(preview["residual_mean"]) else None,
            "after_rms_mod": float(preview["residual_rms"] * 1000.0) if np.isfinite(preview["residual_rms"]) else None,
        },
    }


def _chirp_summary_from_state(state, chirp_params, *, dialog_open=False):
    detect = state.get("detect") or {}
    model = state.get("model") or {}
    return {
        "dialog_open": bool(dialog_open),
        "quality": detect.get("quality"),
        "signal": detect.get("signal"),
        "model_kind": model.get("kind"),
        "monotone": detect.get("monotone"),
        "monotone_direction": detect.get("monotone_direction"),
        "rms_ps": float(state["rms"]) if state.get("rms") is not None else None,
        "rms_fs": float(state["rms"] * 1000.0) if state.get("rms") is not None else None,
        "bounds_nm": list(state["bounds"]) if state.get("bounds") else None,
        "count": detect.get("count"),
        "total": detect.get("total"),
        "coverage": detect.get("coverage"),
        "max_gap": detect.get("max_gap"),
        "params": json_safe(chirp_params),
    }


def _build_auto_chirp_params(fit_state, output_mode="common", heatmap_mode="common"):
    canonical = CHIRP_MODE_BY_LABEL.get(output_mode, output_mode) or "common"
    heat_label = "Per-wavelength" if heatmap_mode == "individual" else str(heatmap_mode or "Common interpolated")
    return chirp_ops._chirp_step_params(
        fit_state,
        canonical,
        heat_label,
        wl_bounds=fit_state.get("bounds"),
    )


def _handle_chirp(app, params):
    method = str(params.get("method") or "auto").strip().lower()
    signal = params.get("signal", "auto")
    model_choice = params.get("model_choice", "auto")
    monotone = params.get("monotone", "increasing")
    excluded = params.get("excluded")
    output_mode = params.get("output_mode", "common")
    heatmap_mode = params.get("heatmap_mode", "common")
    apply_now = bool(params.get("apply", False))
    show_dialog = bool(params.get("show_dialog", True))
    show_corrected_preview = bool(params.get("show_corrected_preview", False))
    batch_node_ids = list(params.get("batch_node_ids") or [])
    use_reference_offset = bool(params.get("use_reference_offset", False))
    explicit_params = params.get("params")

    if params.get("node_id") is not None:
        source = _select_dataset(app, node_id=params["node_id"])
    else:
        _idx, source = _resolve_dataset(app)

    dialog = getattr(app, "_chirp_window", None)
    dialog_alive = _is_alive(dialog) and dialog.isVisible()

    if apply_now:
        step_params = None
        summary = None
        if isinstance(explicit_params, dict):
            step_params = json_safe(explicit_params)
        elif dialog_alive and dialog._auto_current() and (
            dialog.fit_state.get("model") or "a" in dialog.fit_state
        ):
            if params.get("output_mode") is not None:
                dialog.set_kinetics_mode(output_mode)
            if params.get("heatmap_mode") is not None:
                dialog.set_heatmap_mode(heatmap_mode)
            step_params = dialog.build_params()
            summary = _chirp_summary_from_state(dialog.fit_state, step_params, dialog_open=False)
            dialog.close()
            if getattr(app, "_chirp_window", None) is dialog:
                app._chirp_window = None
            app._chirp_bg_pending = False
        else:
            fit_state = auto_chirp.fit(
                source.wavelengths, source.times, source.data,
                mode=signal, excluded=excluded or (), choice=model_choice,
                monotone=monotone,
            )
            step_params = _build_auto_chirp_params(fit_state, output_mode, heatmap_mode)
            summary = _chirp_summary_from_state(fit_state, step_params, dialog_open=False)

        dataset = apply_pipeline_step(app, "chirp_correct", source, step_params)

        batch_applied = []
        for target_id in batch_node_ids:
            if str(target_id) == str(source.node_id):
                continue
            _tidx, target_ds = _resolve_dataset(app, node_id=target_id)
            target_params = json_safe(step_params)
            offset_ps = 0.0
            if use_reference_offset:
                offset_ps = float(auto_chirp.reference_offset(target_ds, target_params))
                target_params.setdefault("fit", {})["offset_ps"] = offset_ps
            target_params["batch_reference"] = {
                "id": getattr(dataset, "node_id", None),
                "source": getattr(source, "path", "") or "",
            }
            out_ds = apply_pipeline_step(app, "chirp_correct", target_ds, target_params)
            batch_applied.append({
                "source_node_id": target_ds.node_id,
                "new_node_id": out_ds.node_id,
                "offset_ps": offset_ps,
            })

        _process_events()
        return {
            "applied": True,
            "new_node_id": dataset.node_id,
            "params": step_params,
            "summary": summary,
            "batch_applied": batch_applied,
            "state": get_state(app),
        }

    if show_dialog:
        if not dialog_alive:
            dialog = app.open_chirp_dialog()
            if dialog is None:
                raise RuntimeError("Failed to open Chirp Correction dialog.")
        dialog.configure_auto(
            signal=signal,
            model_choice=model_choice,
            monotone=monotone,
            excluded=excluded,
            output_mode=output_mode,
            heatmap_mode=heatmap_mode,
        )
        if method == "half_peak":
            state = dialog.detect_half_peak()
        elif method == "noise_jump":
            state = dialog.detect_noise_jump()
        else:
            state = dialog.detect_auto(background=False)
        if not state:
            raise ValueError(dialog.status_label.text() or "Chirp fitting failed.")
        if show_corrected_preview:
            dialog.preview_corrected()
        step_params = dialog.build_params()
        _bring_to_front(dialog)
        _process_events()
        return {
            "applied": False,
            "summary": _chirp_summary_from_state(dialog.fit_state, step_params, dialog_open=True),
        }

    fit_state = auto_chirp.fit(
        source.wavelengths, source.times, source.data,
        mode=signal, excluded=excluded or (), choice=model_choice,
        monotone=monotone,
    )
    step_params = _build_auto_chirp_params(fit_state, output_mode, heatmap_mode)
    return {
        "applied": False,
        "summary": _chirp_summary_from_state(fit_state, step_params, dialog_open=False),
    }


def _handle_polarization(app, params):
    node_a = params.get("node_a")
    node_b = params.get("node_b")
    if not node_a or not node_b:
        raise ValueError("Polarization/difference requires both 'node_a' and 'node_b'.")
    _ia, ds_a = _resolve_dataset(app, node_id=node_a)
    _ib, ds_b = _resolve_dataset(app, node_id=node_b)

    mode = str(params.get("mode") or "circular").strip().lower()
    output = params.get("output")
    if not output:
        output = (
            "polarization" if mode == "circular"
            else "anisotropy" if mode == "linear"
            else "difference"
        )
    scale_a = params.get("scale_a")
    scale_b = params.get("scale_b")
    t0_b_ps = params.get("t0_b_ps")
    threshold_od = params.get("threshold_od")
    calibrate_region = params.get("calibrate_region")
    calibrate_method = params.get("calibrate_method", "mean")
    apply_now = bool(params.get("apply", False))
    show_dialog = bool(params.get("show_dialog", True))
    close_dialog = bool(params.get("close_dialog", True))

    existing = getattr(app, "_bridge_diff_dialog", None)
    same_pair = (
        _is_alive(existing)
        and existing.isVisible()
        and existing._inputs[0] is ds_a
        and existing._inputs[1] is ds_b
    )

    if show_dialog and (not apply_now or not same_pair):
        if same_pair:
            dialog = existing
        else:
            from ..ui_qt.dialogs.difference import open_difference
            dialog = open_difference(app, ds_a, ds_b)
            if dialog is None:
                raise RuntimeError("Failed to open Scaled Difference / Polarization dialog.")
            app._bridge_diff_dialog = dialog
        summary = dialog.configure(
            mode=mode,
            output=output,
            scale_a=scale_a,
            scale_b=scale_b,
            t0_b_ps=t0_b_ps,
            threshold_od=threshold_od,
            calibrate_region=calibrate_region,
            calibrate_method=calibrate_method,
        )
        _bring_to_front(dialog)
        _process_events()
        if not apply_now:
            return {"applied": False, "dialog_open": True, "summary": summary}
        dataset, saved_with_project, applied_params = dialog.apply_silent()
        if close_dialog:
            dialog.close()
            app._bridge_diff_dialog = None
        _process_events()
        return {
            "applied": True,
            "new_node_id": getattr(dataset, "node_id", None),
            "saved_with_project": saved_with_project,
            "params": applied_params,
            "summary": summary,
            "state": get_state(app),
        }

    if apply_now and same_pair:
        has_explicit = any(
            params.get(k) is not None
            for k in ("scale_a", "scale_b", "t0_b_ps", "threshold_od", "calibrate_region")
        )
        if has_explicit:
            summary = existing.configure(
                mode=mode,
                output=output,
                scale_a=scale_a,
                scale_b=scale_b,
                t0_b_ps=t0_b_ps,
                threshold_od=threshold_od,
                calibrate_region=calibrate_region,
                calibrate_method=calibrate_method,
            )
        else:
            summary = None
        dataset, saved_with_project, applied_params = existing.apply_silent()
        if close_dialog:
            existing.close()
            app._bridge_diff_dialog = None
        _process_events()
        return {
            "applied": True,
            "new_node_id": getattr(dataset, "node_id", None),
            "saved_with_project": saved_with_project,
            "params": applied_params,
            "summary": summary,
            "state": get_state(app),
        }

    # Headless (no dialog) polarization calculation inside live app.
    pair = diff_op.prepare_pair(ds_a, ds_b, t0_b_ps=float(t0_b_ps or 0.0))
    sa = float(1.0 if scale_a is None else scale_a)
    sb = float(1.0 if scale_b is None else scale_b)
    calibration = None
    if calibrate_region is not None:
        sb = pol_op.calibrate(pair, tuple(map(float, calibrate_region)), calibrate_method, sa)
        calibration = {"method": calibrate_method, "scale_a": sa, "scale_b": sb}
    step_params = {
        "mode": mode,
        "output": output,
        "channels": list(pol_op.ROLES[mode]),
        "scale_a": sa,
        "scale_b": sb,
        "threshold_od": float(threshold_od or 0.0) if output in pol_op.RATIOS else 0.0,
    }
    if t0_b_ps:
        step_params["t0_b_ps"] = float(t0_b_ps)
    if calibrate_region is not None:
        step_params["region"] = [float(v) for v in calibrate_region]
        step_params["calibration"] = calibration
    result = diff_op.result_from_pair(pair, [ds_a, ds_b], step_params)
    arr = np.asarray(result["data"], dtype=float)
    summary = {
        "params": step_params,
        "mode": mode,
        "output": output,
        "scale_a": sa,
        "scale_b": sb,
        "t0_b_ps": float(pair.get("t0_b_ps", 0.0)),
        "resampled": bool(pair.get("resampled", False)),
        "nan_ratio": float(np.count_nonzero(~np.isfinite(arr)) / arr.size) if arr.size else 1.0,
        "ratio_label": result.get("ratio_label", ""),
        "calibration": calibration,
    }
    if not apply_now:
        return {"applied": False, "dialog_open": False, "summary": summary}
    saved = app._add_scaled_difference([ds_a, ds_b], step_params, result)
    _process_events()
    return {
        "applied": True,
        "new_node_id": getattr(app.data.dataset, "node_id", None),
        "saved_with_project": bool(saved),
        "params": step_params,
        "summary": summary,
        "state": get_state(app),
    }


_TIME_SCALE_ALIASES = {
    "linear": "linear",
    "lin": "linear",
    "log": "log",
    "logarithmic": "log",
    "linlog": "linlog",
    "lin-log": "linlog",
    "mixed": "linlog",
    "hybrid": "linlog",
}


def _normalize_scale_param(value):
    key = str(value or "").strip().lower()
    if key in _TIME_SCALE_ALIASES:
        return _TIME_SCALE_ALIASES[key]
    return normalize_time_scale(key, default="linear")


def _apply_visible_color_preset(app, symmetric=True):
    ds = app.data.dataset
    if ds is None:
        return None
    wl = np.asarray(ds.wavelengths, dtype=float)
    times = np.asarray(ds.times, dtype=float)
    mat = np.asarray(ds.data, dtype=float) * signal_scale(app)
    wl_mask = np.ones(wl.size, dtype=bool)
    t_mask = np.ones(times.size, dtype=bool)
    if app.ranges.bl_xlim is not None:
        lo, hi = sorted((float(app.ranges.bl_xlim[0]), float(app.ranges.bl_xlim[1])))
        wl_mask &= np.isfinite(wl) & (wl >= lo) & (wl <= hi)
    if app.ranges.tr_xlim is not None:
        lo, hi = sorted((float(app.ranges.tr_xlim[0]), float(app.ranges.tr_xlim[1])))
        t_mask &= np.isfinite(times) & (times >= lo) & (times <= hi)
    if not np.any(wl_mask):
        wl_mask[:] = True
    if not np.any(t_mask):
        t_mask[:] = True
    sub = mat[wl_mask, :][:, t_mask]
    p2, p98 = robust_range(sub, 2.0, 98.0)
    if symmetric:
        mag = max(abs(float(p2)), abs(float(p98)))
        if np.isfinite(mag) and mag > 0.0:
            app.set_color_levels(-mag, mag)
            return (-mag, mag)
    elif np.isfinite(p2) and np.isfinite(p98) and p2 < p98:
        app.set_color_levels(float(p2), float(p98))
        return (float(p2), float(p98))
    return None


def _handle_view(app, params):
    if params.get("node_id") is not None:
        _select_dataset(app, node_id=params["node_id"])
    if params.get("reset_zoom"):
        app.reset_all_zoom()

    if params.get("unit") is not None:
        u = str(params["unit"]).strip().upper()
        unit_label = "mOD" if u in ("MOD", "MA", "MILLIOD") else "OD"
        app._on_unit_action(unit_label)
    if params.get("wl_mode") is not None:
        wm = str(params["wl_mode"]).strip().lower()
        app._on_wl_mode_action("eV" if wm == "ev" else "nm")
    if params.get("heatmap_mode") is not None:
        hm = str(params["heatmap_mode"]).strip().lower()
        app._on_heatmap_mode_action("per_wavelength" if hm in ("per_wavelength", "individual") else "common")
    if params.get("cmap"):
        app._on_cmap_selected(str(params["cmap"]))

    if params.get("time_scale") is not None:
        norm = _normalize_scale_param(params["time_scale"])
        app._on_heatmap_scale_action(norm)
        app._on_tr_scale_changed(norm)
    if params.get("heatmap_time_scale") is not None:
        app._on_heatmap_scale_action(_normalize_scale_param(params["heatmap_time_scale"]))
    if params.get("tr_scale") is not None:
        app._on_tr_scale_changed(_normalize_scale_param(params["tr_scale"]))
    if params.get("linlog_threshold_ps") is not None:
        app._on_linlog_threshold_changed(float(params["linlog_threshold_ps"]), final=True)

    edge_det = None
    wl_range = params.get("wl_range")
    color_range = params.get("color_range")
    color_preset = params.get("color_preset")
    if params.get("auto_exclude_edge_noise") and app.data.dataset is not None:
        ds = app.data.dataset
        ratio = float(params.get("noise_ratio", 4.0))
        edge_det = crop_op.detect_edge_noise_bounds(
            ds.wavelengths, ds.times, ds.data, noise_ratio=ratio,
        )
        if wl_range is None and edge_det.get("wl_min") is not None and edge_det.get("wl_max") is not None:
            wl_range = [edge_det["wl_min"], edge_det["wl_max"]]
        recolor = bool(params.get("recolor", color_range is None and color_preset is None))
        if recolor and color_range is None and color_preset is None:
            color_preset = (
                "visible_symmetric_robust"
                if bool(params.get("color_center_zero", app.ranges.color_center_zero))
                else "visible_robust"
            )

    if params.get("reset_wl") and app.data.dataset is not None:
        app.ranges.bl_xlim = None
        app.ranges.auto_x_bl = False
        app.ranges.lock_all_x_bl = False
        app.redraw_bl()
        app._sync_profile_range_to_heatmap()
    elif wl_range is not None and len(wl_range) == 2 and app.data.dataset is not None:
        lo, hi = sorted((float(wl_range[0]), float(wl_range[1])))
        app.ranges.bl_xlim = (lo, hi)
        app.ranges.auto_x_bl = False
        app.ranges.lock_all_x_bl = False
        app.redraw_bl()
        app._sync_profile_range_to_heatmap()

    time_range = params.get("time_range")
    if params.get("reset_time") and app.data.dataset is not None:
        app.ranges.tr_xlim = None
        app.ranges.auto_x_tr = False
        app.ranges.lock_all_x_tr = False
        app.redraw_tr()
        app._sync_profile_range_to_heatmap()
    elif time_range is not None and len(time_range) == 2 and app.data.dataset is not None:
        lo, hi = sorted((float(time_range[0]), float(time_range[1])))
        app.ranges.tr_xlim = (lo, hi)
        app.ranges.auto_x_tr = False
        app.ranges.lock_all_x_tr = False
        app.redraw_tr()
        app._sync_profile_range_to_heatmap()

    if params.get("tr_ylim") is not None and len(params["tr_ylim"]) == 2 and app.data.dataset is not None:
        lo, hi = sorted((float(params["tr_ylim"][0]), float(params["tr_ylim"][1])))
        app.ranges.tr_ylim = (lo, hi)
        app.ranges.auto_lock_tr = False
        app.ranges.lock_all_tr = False
        app.redraw_tr()
    if params.get("bl_ylim") is not None and len(params["bl_ylim"]) == 2 and app.data.dataset is not None:
        lo, hi = sorted((float(params["bl_ylim"][0]), float(params["bl_ylim"][1])))
        app.ranges.bl_ylim = (lo, hi)
        app.ranges.auto_lock_bl = False
        app.ranges.lock_all_bl = False
        app.redraw_bl()

    if params.get("color_center_zero") is not None:
        app.set_color_center_zero(bool(params["color_center_zero"]))
    if color_range is not None and len(color_range) == 2:
        lo, hi = sorted((float(color_range[0]), float(color_range[1])))
        app.set_color_levels(lo, hi)
    elif color_preset is not None and app.data.dataset is not None:
        preset = str(color_preset).strip().lower()
        if preset == "auto":
            app.reset_colorbar_auto()
        elif preset == "symmetric":
            app.set_colorbar_symmetric()
        elif preset == "symmetric_robust":
            app.set_colorbar_symmetric_robust()
        elif preset == "robust":
            app.set_colorbar_robust()
        elif preset == "visible_symmetric_robust":
            _apply_visible_color_preset(app, symmetric=True)
        elif preset == "visible_robust":
            _apply_visible_color_preset(app, symmetric=False)
        else:
            raise ValueError(f"Unknown color_preset: {color_preset}")

    selection_changed = False
    if app.data.dataset is not None:
        ds = app.data.dataset
        if params.get("crosshair_wl") is not None:
            wl_arr = np.asarray(ds.wavelengths, dtype=float)
            target_wl = float(params["crosshair_wl"])
            finite = np.isfinite(wl_arr)
            if np.any(finite):
                dist = np.where(finite, np.abs(wl_arr - target_wl), np.inf)
                app.data.wl_idx = int(np.argmin(dist))
                selection_changed = True
        if params.get("crosshair_t") is not None:
            t_arr = np.asarray(ds.times, dtype=float)
            target_t = float(params["crosshair_t"])
            finite = np.isfinite(t_arr)
            if np.any(finite):
                dist = np.where(finite, np.abs(t_arr - target_t), np.inf)
                app.data.t_idx = int(np.argmin(dist))
                selection_changed = True
        if selection_changed:
            app._update_selection_views()

    norm_cfg = params.get("normalize")
    if isinstance(norm_cfg, dict) and app.data.dataset is not None:
        which_raw = str(norm_cfg.get("which") or "kinetics").strip().lower()
        which = "tr" if which_raw in ("tr", "kinetics") else "bl"
        mode_raw = str(norm_cfg.get("mode") or "none").strip().lower()
        if mode_raw in ("none", "clear", "off"):
            app._clear_norm_action(which)
        elif mode_raw == "peak_visible":
            plot_actions.normalize_peak_visible(app, which)
        else:
            mode_map = {
                "peak_full": norm_mod.MODE_PEAK_FULL,
                "max": norm_mod.MODE_PEAK_FULL,
                "peak_range": norm_mod.MODE_PEAK_RANGE,
                "window": norm_mod.MODE_WINDOW,
                "point": norm_mod.MODE_TIME,
                "reference": norm_mod.MODE_TIME,
            }
            if mode_raw not in mode_map:
                raise ValueError(f"Unknown normalization mode: {mode_raw}")
            sign_mode = None
            if norm_cfg.get("flip_positive") is not None:
                sign_mode = (
                    norm_mod.SIGN_FLIP_POSITIVE
                    if bool(norm_cfg["flip_positive"])
                    else norm_mod.SIGN_PRESERVE
                )
            x_range = (
                tuple(sorted((float(norm_cfg["range"][0]), float(norm_cfg["range"][1]))))
                if norm_cfg.get("range") is not None and len(norm_cfg["range"]) == 2
                else None
            )
            coord = float(norm_cfg["coordinate"]) if norm_cfg.get("coordinate") is not None else None
            plot_actions.apply_normalization_rule(
                app,
                which,
                mode_map[mode_raw],
                x_range=x_range,
                coordinate=coord,
                sign_mode=sign_mode,
            )

    app._sync_toolbars()
    _process_events()
    return {"view": _view_state_summary(app), "edge_detection": edge_det}


def _handle_crop(app, params):
    if params.get("node_id") is not None:
        source = _select_dataset(app, node_id=params["node_id"])
    else:
        _idx, source = _resolve_dataset(app)

    wl_min = params.get("wl_min")
    wl_max = params.get("wl_max")
    t_min = params.get("t_min")
    t_max = params.get("t_max")
    auto_edge = bool(params.get("auto_edge_noise", False))
    noise_ratio = params.get("noise_ratio")
    view_only = bool(params.get("view_only", False))
    apply_now = bool(params.get("apply", False))
    show_dialog = bool(params.get("show_dialog", True))
    close_dialog = bool(params.get("close_dialog", True))
    recolor = bool(params.get("recolor", True))

    if view_only:
        det = None
        if auto_edge and wl_min is None and wl_max is None:
            det = crop_op.detect_edge_noise_bounds(
                source.wavelengths, source.times, source.data,
                noise_ratio=float(4.0 if noise_ratio is None else noise_ratio),
            )
            wl_min, wl_max = det["wl_min"], det["wl_max"]
        v_params = {"recolor": recolor}
        if wl_min is not None and wl_max is not None:
            v_params["wl_range"] = [float(wl_min), float(wl_max)]
        if t_min is not None and t_max is not None:
            v_params["time_range"] = [float(t_min), float(t_max)]
        if recolor:
            v_params["color_preset"] = (
                "visible_symmetric_robust"
                if bool(getattr(app.ranges, "color_center_zero", True))
                else "visible_robust"
            )
        view_res = _handle_view(app, v_params)
        return {"applied": False, "view_only": True, "edge_detection": det, **view_res}

    existing = getattr(app, "_bridge_crop_dialog", None)
    same_source = _is_alive(existing) and existing.isVisible() and existing.source is source

    if show_dialog and (not apply_now or not same_source):
        dialog = existing if same_source else app.open_crop_dialog()
        if dialog is None:
            raise RuntimeError("Failed to open Crop dialog.")
        app._bridge_crop_dialog = dialog
        summary = dialog.configure(
            wl_min=wl_min,
            wl_max=wl_max,
            t_min=t_min,
            t_max=t_max,
            auto_edge_noise=auto_edge,
            noise_ratio=noise_ratio,
        )
        _bring_to_front(dialog)
        _process_events()
        if not apply_now:
            return {"applied": False, "dialog_open": True, "summary": summary}
        dataset = dialog.apply()
        if dataset is None:
            raise ValueError("Crop apply failed.")
        if close_dialog:
            dialog.close()
            app._bridge_crop_dialog = None
        _process_events()
        return {
            "applied": True,
            "new_node_id": getattr(dataset, "node_id", None),
            "summary": summary,
            "state": get_state(app),
        }

    if apply_now and same_source:
        has_explicit = any(v is not None for v in (wl_min, wl_max, t_min, t_max, noise_ratio)) or auto_edge
        summary = (
            existing.configure(
                wl_min=wl_min,
                wl_max=wl_max,
                t_min=t_min,
                t_max=t_max,
                auto_edge_noise=auto_edge,
                noise_ratio=noise_ratio,
            )
            if has_explicit
            else existing.preview_summary()
        )
        dataset = existing.apply()
        if dataset is None:
            raise ValueError("Crop apply failed.")
        if close_dialog:
            existing.close()
            app._bridge_crop_dialog = None
        _process_events()
        return {
            "applied": True,
            "new_node_id": getattr(dataset, "node_id", None),
            "summary": summary,
            "state": get_state(app),
        }

    step_params = {}
    if wl_min is not None:
        step_params["wl_min"] = float(wl_min)
    if wl_max is not None:
        step_params["wl_max"] = float(wl_max)
    if t_min is not None:
        step_params["t_min"] = float(t_min)
    if t_max is not None:
        step_params["t_max"] = float(t_max)
    if auto_edge:
        det = crop_op.detect_edge_noise_bounds(
            source.wavelengths, source.times, source.data,
            noise_ratio=float(4.0 if noise_ratio is None else noise_ratio),
        )
        step_params["auto_edge_noise"] = True
        step_params["noise_ratio"] = float(4.0 if noise_ratio is None else noise_ratio)
        step_params.setdefault("wl_min", det["wl_min"])
        step_params.setdefault("wl_max", det["wl_max"])
    else:
        det = None

    if not apply_now:
        return {"applied": False, "dialog_open": False, "params": step_params, "edge_detection": det}
    dataset = apply_pipeline_step(app, "crop", source, step_params)
    _process_events()
    return {
        "applied": True,
        "new_node_id": getattr(dataset, "node_id", None),
        "params": step_params,
        "edge_detection": det,
        "state": get_state(app),
    }


def _handle_smooth(app, params):
    if params.get("node_id") is not None:
        source = _select_dataset(app, node_id=params["node_id"])
    else:
        _idx, source = _resolve_dataset(app)

    axis = params.get("axis")
    method = params.get("method")
    window = params.get("window")
    polyorder = params.get("polyorder")
    apply_now = bool(params.get("apply", False))
    show_dialog = bool(params.get("show_dialog", True))
    close_dialog = bool(params.get("close_dialog", True))

    existing = getattr(app, "_bridge_smooth_dialog", None)
    same_source = _is_alive(existing) and existing.isVisible() and existing.source is source

    if show_dialog and (not apply_now or not same_source):
        dialog = existing if same_source else app.open_smooth_dialog()
        if dialog is None:
            raise RuntimeError("Failed to open Smooth dialog.")
        app._bridge_smooth_dialog = dialog
        summary = dialog.configure(axis=axis, method=method, window=window, polyorder=polyorder)
        _bring_to_front(dialog)
        _process_events()
        if not apply_now:
            return {"applied": False, "dialog_open": True, "summary": summary}
        dataset = dialog.apply()
        if dataset is None:
            raise ValueError("Smooth apply failed.")
        if close_dialog:
            dialog.close()
            app._bridge_smooth_dialog = None
        _process_events()
        return {"applied": True, "new_node_id": getattr(dataset, "node_id", None), "summary": summary, "state": get_state(app)}

    if apply_now and same_source:
        has_explicit = any(v is not None for v in (axis, method, window, polyorder))
        summary = (
            existing.configure(axis=axis, method=method, window=window, polyorder=polyorder)
            if has_explicit
            else existing.preview_summary()
        )
        dataset = existing.apply()
        if dataset is None:
            raise ValueError("Smooth apply failed.")
        if close_dialog:
            existing.close()
            app._bridge_smooth_dialog = None
        _process_events()
        return {"applied": True, "new_node_id": getattr(dataset, "node_id", None), "summary": summary, "state": get_state(app)}

    step_params = {
        "axis": str(axis or "time").strip().lower(),
        "method": str(method or "adjacent").strip().lower(),
        "window": int(5 if window is None else window),
    }
    if polyorder is not None:
        step_params["polyorder"] = int(polyorder)
    if not apply_now:
        return {"applied": False, "dialog_open": False, "params": step_params}
    dataset = apply_pipeline_step(app, "smooth", source, step_params)
    _process_events()
    return {"applied": True, "new_node_id": getattr(dataset, "node_id", None), "params": step_params, "state": get_state(app)}


def _handle_t0(app, params):
    if params.get("node_id") is not None:
        source = _select_dataset(app, node_id=params["node_id"])
    else:
        _idx, source = _resolve_dataset(app)

    t0_val = params.get("t0")
    apply_now = bool(params.get("apply", False))
    show_dialog = bool(params.get("show_dialog", True))
    close_dialog = bool(params.get("close_dialog", True))

    existing = getattr(app, "_bridge_t0_dialog", None)
    same_open = _is_alive(existing) and existing.isVisible()

    if show_dialog and (not apply_now or not same_open):
        dialog = existing if same_open else app.open_t0_dialog()
        if dialog is None:
            raise RuntimeError("Failed to open Time Zero dialog.")
        app._bridge_t0_dialog = dialog
        summary = dialog.configure(t0=t0_val)
        _bring_to_front(dialog)
        _process_events()
        if not apply_now:
            return {"applied": False, "dialog_open": True, "summary": summary}
        dataset = dialog.apply()
        if dataset is None:
            raise ValueError("Time zero apply failed.")
        if close_dialog:
            dialog.close()
            app._bridge_t0_dialog = None
        _process_events()
        return {"applied": True, "new_node_id": getattr(dataset, "node_id", None), "summary": summary, "state": get_state(app)}

    if apply_now and same_open:
        summary = existing.configure(t0=t0_val) if t0_val is not None else existing.preview_summary()
        dataset = existing.apply()
        if dataset is None:
            raise ValueError("Time zero apply failed.")
        if close_dialog:
            existing.close()
            app._bridge_t0_dialog = None
        _process_events()
        return {"applied": True, "new_node_id": getattr(dataset, "node_id", None), "summary": summary, "state": get_state(app)}

    step_params = {"t0": float(0.0 if t0_val is None else t0_val)}
    if not apply_now:
        return {"applied": False, "dialog_open": False, "params": step_params}
    dataset = apply_pipeline_step(app, "t0_shift", source, step_params)
    _process_events()
    return {"applied": True, "new_node_id": getattr(dataset, "node_id", None), "params": step_params, "state": get_state(app)}


def _open_spin_dialog(app, node_a, node_b, cfg=None):
    from ..ui_qt.dialogs.difference import open_difference
    from ..ui_qt.dialogs.spin_analysis import SpinAnalysisDialog

    if node_a and node_b:
        _ia, ds_a = _resolve_dataset(app, node_id=node_a)
        _ib, ds_b = _resolve_dataset(app, node_id=node_b)
    elif len(app.data.files) >= 2:
        ds_a, ds_b = app.data.files[0], app.data.files[1]
    else:
        raise ValueError("Spin analysis requires two loaded datasets (node_a, node_b).")

    diff_dlg = open_difference(app, ds_a, ds_b)
    if diff_dlg is None:
        raise RuntimeError("Failed to open Scaled Difference dialog.")
    app._bridge_diff_dialog = diff_dlg
    cfg = cfg or {}
    diff_dlg.configure(
        mode=str(cfg.get("mode") or "circular"),
        output=str(cfg.get("output") or ("anisotropy" if cfg.get("mode") == "linear" else "polarization")),
        scale_a=cfg.get("scale_a"),
        scale_b=cfg.get("scale_b"),
        t0_b_ps=cfg.get("t0_b_ps"),
        threshold_od=cfg.get("threshold_od"),
    )
    if diff_dlg.update_difference() is None:
        raise ValueError("Failed to compute pair difference before opening spin dialog.")
    spin_dlg = SpinAnalysisDialog(diff_dlg)
    spin_dlg.setWindowModality(QtCore.Qt.NonModal)
    app._bridge_spin_dialog = spin_dlg
    spin_dlg.show()
    _bring_to_front(spin_dlg)
    _process_events()
    return spin_dlg


def _open_power_dialog(app, node_ids=None, cfg=None, task_index=0):
    from ..ui_qt.dialogs.power_series import open_power

    if node_ids:
        indices = [_resolve_dataset(app, node_id=nid)[0] for nid in node_ids]
    else:
        indices = [i for i, ds in enumerate(app.data.files) if not getattr(ds, "is_derived", False)]
        if not indices:
            indices = list(range(len(app.data.files)))
    if not indices:
        raise ValueError("No datasets available for power analysis dialog.")
    dlg = open_power(app, indices)
    if dlg is None:
        raise RuntimeError("Failed to open Power Dependence dialog.")
    dlg.setWindowModality(QtCore.Qt.NonModal)
    app._bridge_power_dialog = dlg
    cfg = cfg or {}
    dlg.configure(
        powers_uW=cfg.get("powers_uW"),
        band=cfg.get("band"),
        window=cfg.get("window"),
        task_index=task_index,
    )
    _bring_to_front(dlg)
    _process_events()
    return dlg


def _handle_open_dialog(app, params):
    name = str(params.get("dialog") or "").strip().lower()
    if not name:
        raise ValueError("Missing 'dialog' name.")
    node_id = params.get("node_id")
    node_ids = params.get("node_ids")
    cfg = dict(params.get("params") or {})

    if node_id is not None:
        _select_dataset(app, node_id=node_id)

    dlg = None
    if name == "background":
        dlg = app.open_background_dialog()
        app._bridge_bg_dialog = dlg
    elif name == "chirp":
        dlg = app.open_chirp_dialog()
    elif name in ("polarization", "difference"):
        na = params.get("node_a") or cfg.get("node_a")
        nb = params.get("node_b") or cfg.get("node_b")
        if na and nb:
            _ia, ds_a = _resolve_dataset(app, node_id=na)
            _ib, ds_b = _resolve_dataset(app, node_id=nb)
            from ..ui_qt.dialogs.difference import open_difference
            dlg = open_difference(app, ds_a, ds_b)
        else:
            dlg = app.open_scaled_difference()
        app._bridge_diff_dialog = dlg
    elif name == "crop":
        dlg = app.open_crop_dialog()
        app._bridge_crop_dialog = dlg
        if dlg is not None and cfg:
            dlg.configure(**{k: cfg[k] for k in ("wl_min", "wl_max", "t_min", "t_max", "auto_edge_noise", "noise_ratio") if k in cfg})
    elif name == "smooth":
        dlg = app.open_smooth_dialog()
        app._bridge_smooth_dialog = dlg
        if dlg is not None and cfg:
            dlg.configure(**{k: cfg[k] for k in ("axis", "method", "window", "polyorder") if k in cfg})
    elif name == "t0":
        dlg = app.open_t0_dialog()
        app._bridge_t0_dialog = dlg
        if dlg is not None and "t0" in cfg:
            dlg.configure(t0=cfg["t0"])
    elif name in ("manual_chirp", "manual_fit"):
        dlg = app.open_manual_fit_dialog()
        app._bridge_manual_chirp_dialog = dlg
    elif name == "compare_maps":
        from ..ui_qt import multi_dataset
        if node_ids:
            indices = [_resolve_dataset(app, node_id=nid)[0] for nid in node_ids]
        else:
            indices = list(range(min(len(app.data.files), 6)))
        dlg = multi_dataset.compare_maps(app, indices)
        app._bridge_compare_dialog = dlg
    elif name in ("pipeline_history", "pipeline"):
        dlg = app.show_pipeline_panel("history")
    elif name == "batch_chirp":
        dlg = app.show_pipeline_panel("chirp")
    elif name == "batch_pipeline":
        paths = cfg.get("paths") or params.get("paths")
        if not paths:
            raise ValueError("batch_pipeline dialog requires 'paths' list to avoid blocking on a file picker.")
        dlg = app.batch_apply_pipeline(paths=[os.path.abspath(str(p)) for p in paths])
    elif name == "kinetics_fit":
        dlg = app.open_kinetics_fit_dialog()
    elif name == "global_fit":
        dlg = app.open_global_kinetics_fit_dialog()
    elif name == "peak_tracking":
        dlg = app.open_peak_tracking_dialog()
        if dlg is not None and cfg:
            dlg.configure(
                wl_range=cfg.get("wl_range"),
                polarity=cfg.get("polarity"),
                method=cfg.get("method"),
            )
    elif name == "power":
        dlg = _open_power_dialog(app, node_ids=node_ids, cfg=cfg, task_index=0)
    elif name == "multiexciton":
        dlg = _open_power_dialog(app, node_ids=node_ids, cfg=cfg, task_index=2)
    elif name == "spin":
        dlg = _open_spin_dialog(
            app,
            params.get("node_a") or cfg.get("node_a"),
            params.get("node_b") or cfg.get("node_b"),
            cfg=cfg,
        )
    else:
        raise ValueError(f"Unknown dialog name: {name}")

    if dlg is None:
        raise RuntimeError(f"Dialog '{name}' could not be opened (check dataset selection/requirements).")
    _bring_to_front(dlg)
    _process_events()
    return {"dialog": name, "opened": True, "open_dialogs": _open_dialogs_state(app)}


def _handle_run_op(app, params):
    op = str(params.get("op") or "").strip()
    if not op:
        raise ValueError("Missing 'op' name.")
    op_params = dict(params.get("params") or {})
    node_ids = params.get("node_ids")
    if node_ids:
        sources = [_resolve_dataset(app, node_id=nid)[1] for nid in node_ids]
        app._push_undo(f"Apply {op}")
        result = run_pipeline_op(op, sources, op_params)
        dataset = app._apply_op_result(result)
        app._record_op(op, sources, op_params, dataset)
    else:
        if params.get("node_id") is not None:
            source = _select_dataset(app, node_id=params["node_id"])
        else:
            _idx, source = _resolve_dataset(app)
        dataset = apply_pipeline_step(app, op, source, op_params)
    _process_events()
    return {
        "applied": True,
        "new_node_id": dataset.node_id,
        "op": op,
        "params": op_params,
        "state": get_state(app),
    }


def _handle_snapshot(app, params):
    target = str(params.get("target") or "window").strip().lower()
    out_path = params.get("out_path")
    if not out_path:
        fd, out_path = tempfile.mkstemp(prefix=f"easyta_{target}_", suffix=".png")
        os.close(fd)
    out_path = os.path.abspath(str(out_path))
    parent = os.path.dirname(out_path)
    if parent:
        os.makedirs(parent, exist_ok=True)

    _process_events()
    if target in ("heatmap", "kinetics", "spectrum"):
        png_bytes = app._plot_png_bytes(target)
        if not png_bytes:
            raise RuntimeError(f"Failed to render '{target}' snapshot.")
        with open(out_path, "wb") as handle:
            handle.write(png_bytes)
        from PySide6 import QtGui
        img = QtGui.QImage.fromData(png_bytes)
        return {"path": out_path, "target": target, "width": img.width(), "height": img.height()}

    if target == "dialog":
        widget = None
        for attr in (
            "_bridge_spin_dialog",
            "_bridge_power_dialog",
            "_peak_tracking_dialog",
            "_global_kinetics_fit_dialog",
            "_kinetics_fit_dialog",
            "_bridge_compare_dialog",
            "_bridge_manual_chirp_dialog",
            "_chirp_window",
            "_bridge_crop_dialog",
            "_bridge_smooth_dialog",
            "_bridge_t0_dialog",
            "_bridge_bg_dialog",
            "_bridge_diff_dialog",
            "_pipeline_dialog",
            "_batch_dialog",
        ):
            cand = getattr(app, attr, None)
            if _is_alive(cand) and cand.isVisible():
                widget = cand
                break
        if widget is None:
            widget = app
    else:
        widget = app

    pixmap = widget.grab()
    if pixmap.isNull() or not pixmap.save(out_path, "PNG"):
        raise RuntimeError(f"Failed to save '{target}' screenshot to {out_path}.")
    return {
        "path": out_path,
        "target": target,
        "width": int(pixmap.width()),
        "height": int(pixmap.height()),
    }


def _handle_export_workflow(app, params):
    keep_processed_copy = bool(params.get("keep_processed_copy", True))
    export_csv = bool(params.get("export_csv", True))
    export_tas = bool(params.get("export_tas", True))
    export_md = bool(params.get("export_md", True))
    export_log = bool(params.get("export_log", True))
    export_all_derived = bool(params.get("export_all_derived", False))
    diagnostics = params.get("diagnostics")

    if params.get("node_id") is not None:
        _idx, active_ds = _resolve_dataset(app, node_id=params["node_id"])
    else:
        _idx, active_ds = _resolve_dataset(app)

    root_ds = _root_source_dataset(app, active_ds)
    primary_dir = params.get("output_dir")
    if primary_dir:
        primary_dir = os.path.abspath(str(primary_dir))
    elif getattr(root_ds, "path", None):
        primary_dir = os.path.dirname(os.path.abspath(root_ds.path))
    else:
        raise ValueError("Cannot infer output_dir: source dataset has no file path.")

    source_files = [
        ds for ds in app.data.files
        if not getattr(ds, "is_derived", False) and getattr(ds, "path", None)
    ]
    source_records = []
    for ds in source_files:
        rec = dict(getattr(ds, "source_record", None) or source_file_record(ds.path))
        rec["id"] = getattr(ds, "node_id", None)
        rec["name"] = ds.name
        source_records.append(rec)

    raw_stem = os.path.splitext(os.path.basename(root_ds.path or root_ds.name))[0]
    stem = str(params.get("stem") or raw_stem)
    suffix = pipeline_suffix_chain(app.pipeline) or "_processed"

    if export_all_derived:
        parent_ids = {
            str(getattr(ds, "parent_id", ""))
            for ds in app.data.files
            if getattr(ds, "parent_id", None)
        }
        terminals = [
            ds for ds in app.data.files
            if getattr(ds, "is_derived", False) and str(getattr(ds, "node_id", "")) not in parent_ids
        ]
        datasets_to_export = [
            (ds, f"{os.path.splitext(ds.name)[0]}.csv") for ds in (terminals or [active_ds])
        ]
    else:
        datasets_to_export = [(active_ds, suffix)]

    def _build_tas(target_path):
        return app._project_payload(target_path)

    def _build_log(out_path):
        return app._operation_log_text(output_path=out_path)

    manifest = export_workflow_bundle(
        primary_dir=primary_dir,
        stem=stem,
        datasets_to_export=datasets_to_export,
        source_records=normalize_source_records(source_records),
        pipeline=list(app.pipeline or []),
        project_payload_builder=_build_tas,
        keep_processed_copy=keep_processed_copy,
        export_csv=export_csv,
        export_tas=export_tas,
        export_md=export_md,
        export_log=export_log,
        log_text_builder=_build_log,
        diagnostics=diagnostics,
        journal=journal_core.entries_from_payload(app.state.journal),
    )

    app._journal(
        "export",
        "export_workflow",
        f"Exported workflow bundle: {stem}",
        {
            "primary_dir": manifest["primary_dir"],
            "processed_dir": manifest["processed_dir"],
            "primary_count": len(manifest["primary_files"]),
            "processed_count": len(manifest["processed_files"]),
        },
        targets=app._file_targets(manifest["primary_files"] + manifest["processed_files"], "output"),
    )
    app.show_toast(f"Workflow exported: {primary_dir}")
    return manifest


def _handle_average(app, params):
    from ..core import analysis_runner

    kind = str(params.get("kind") or "kinetics").strip().lower()
    if kind in ("tr", "wavelength"):
        kind = "kinetics"
    elif kind in ("bl", "time"):
        kind = "spectrum"
    lo, hi = sorted((float(params["lo"]), float(params["hi"])))
    retain = bool(params.get("retain", True))
    show_band = bool(params.get("show_band", False))
    out_csv = params.get("out_csv")
    include_arrays = bool(params.get("include_arrays", False))

    if params.get("node_id") is not None:
        source = _select_dataset(app, node_id=params["node_id"])
    else:
        _idx, source = _resolve_dataset(app)

    if show_band and not retain:
        which = "bl" if kind == "kinetics" else "tr"
        app.start_avg_band(which)
        app._on_avg_band_changed(which, lo, hi)
        app._resync_avg_band()
        _process_events()
        extract = analysis_runner.run_average_extract(
            source, kind=kind, lo=lo, hi=hi, out_csv=out_csv, include_arrays=include_arrays,
        )
        return {"retained": False, "band_active": True, "which": which, **extract}

    retained_label = None
    if retain:
        if kind == "kinetics":
            retained_label = app.average_kinetics_range(lo, hi)
        else:
            retained_label = app.average_spectrum_range(lo, hi)
        _process_events()
    extract = analysis_runner.run_average_extract(
        source, kind=kind, lo=lo, hi=hi, out_csv=out_csv, include_arrays=include_arrays,
    )
    return {
        "retained": bool(retained_label),
        "retained_label": retained_label,
        **extract,
        "state": get_state(app) if retain else None,
    }


def _handle_kinetics_fit(app, params):
    import uuid
    from ..core import analysis_runner

    if params.get("node_id") is not None:
        source = _select_dataset(app, node_id=params["node_id"])
    else:
        _idx, source = _resolve_dataset(app)

    summary, parts = analysis_runner.run_kinetics_fit(
        source,
        wavelength=params.get("wavelength"),
        wl_range=params.get("wl_range"),
        components=int(params.get("components", 1)),
        range_ps=params.get("range_ps"),
        exclude_ps=params.get("exclude_ps"),
        irf=bool(params.get("irf", False)),
        background=bool(params.get("background", False)),
        t0=float(params.get("t0", 0.0)),
        fwhm=params.get("fwhm"),
        fix_t0=bool(params.get("fix_t0", True)),
        fix_fwhm=bool(params.get("fix_fwhm", False)),
        params=params.get("params"),
        out_csv=params.get("out_csv"),
        include_arrays=bool(params.get("include_arrays", False)),
    )

    saved_id = None
    if bool(params.get("save_to_workspace", True)):
        times, values, trace_label, extraction, result = parts
        fit_id = f"kfit_{uuid.uuid4().hex[:8]}"
        record = {
            "version": 1,
            "id": fit_id,
            "source": {
                "legend_key": trace_label,
                "node": getattr(source, "node_id", None),
                "extraction": extraction,
            },
            "comparison_id": None,
            "batch_fit_id": None,
            "overlay": bool(params.get("overlay", False)),
            "input": {"times": times, "values": values},
            "settings": result["settings"],
            "result": {k: v for k, v in result.items() if k != "settings"},
        }
        app._add_kinetics_fits([record])
        saved_id = fit_id

    if params.get("show_dialog"):
        dlg = app.open_kinetics_fit_dialog()
        _bring_to_front(dlg)
    _process_events()
    return {**summary, "saved_fit_id": saved_id}


def _handle_global_fit(app, params):
    import uuid
    from ..core import analysis_runner

    if params.get("node_id") is not None:
        source = _select_dataset(app, node_id=params["node_id"])
    else:
        _idx, source = _resolve_dataset(app)

    summary, parts = analysis_runner.run_global_kinetics_fit(
        source,
        components=int(params.get("components", 2)),
        range_ps=params.get("range_ps"),
        range_nm=params.get("range_nm"),
        exclude_ps=params.get("exclude_ps"),
        exclude_nm=params.get("exclude_nm"),
        irf=bool(params.get("irf", False)),
        background=bool(params.get("background", False)),
        t0=float(params.get("t0", 0.0)),
        fwhm=params.get("fwhm"),
        svd_only=bool(params.get("svd_only", False)),
        include_sequential=bool(params.get("include_sequential", True)),
        out_csv=params.get("out_csv"),
        include_arrays=bool(params.get("include_arrays", False)),
    )

    saved_id = None
    if parts is not None and bool(params.get("save_to_workspace", True)):
        times, wavelengths, values, result = parts
        fit_id = f"gfit_{uuid.uuid4().hex[:8]}"
        record = {
            "version": 1,
            "id": fit_id,
            "source": {"node": getattr(source, "node_id", None)},
            "comparison_id": None,
            "input": {"times": times, "wavelengths": wavelengths, "values": values},
            "settings": json_safe(result["settings"]),
            "result": json_safe({k: v for k, v in result.items() if k != "settings"}),
        }
        # Preserve boolean mask dtype in memory (read_global_kinetics_fit_records checks dtype.kind == "b").
        record["result"]["mask"] = np.asarray(result["mask"], dtype=bool)
        app._add_global_kinetics_fits([record])
        saved_id = fit_id

    if params.get("show_dialog"):
        dlg = app.open_global_kinetics_fit_dialog()
        _bring_to_front(dlg)
    _process_events()
    return {**summary, "saved_fit_id": saved_id}


def _handle_spin_fit(app, params):
    from ..core import analysis_runner

    node_a = params.get("node_a")
    node_b = params.get("node_b")
    if not node_a or not node_b:
        raise ValueError("spin_fit requires both 'node_a' and 'node_b'.")
    _ia, ds_a = _resolve_dataset(app, node_id=node_a)
    _ib, ds_b = _resolve_dataset(app, node_id=node_b)

    res = analysis_runner.run_spin_fit(
        ds_a,
        ds_b,
        mode=params.get("mode", "circular"),
        scale_a=float(params.get("scale_a", 1.0)),
        scale_b=float(params.get("scale_b", 1.0)),
        t0_b_ps=float(params.get("t0_b_ps", 0.0)),
        threshold_od=float(params.get("threshold_od", 0.0)),
        wavelength_range=params["wavelength_range"],
        baseline=params["baseline"],
        fit_window=params["fit_window"],
        components=int(params.get("components", 1)),
        offset=bool(params.get("offset", False)),
        fwhm=float(params.get("fwhm", 0.0)),
        irf_zero=float(params.get("irf_zero", 0.0)),
        spectral=bool(params.get("spectral", False)),
        independent=bool(params.get("independent", False)),
        out_csv=params.get("out_csv"),
    )
    if params.get("show_dialog"):
        _open_spin_dialog(app, node_a, node_b, cfg=params)
    return res


def _handle_peak_tracking(app, params):
    from ..core import analysis_runner

    if params.get("node_id") is not None:
        source = _select_dataset(app, node_id=params["node_id"])
    else:
        _idx, source = _resolve_dataset(app)

    summary = analysis_runner.run_peak_tracking(
        source,
        wl_range=params.get("wl_range"),
        time_range=params.get("time_range"),
        polarity=params.get("polarity", "max"),
        method=params.get("method", "parabolic"),
        min_amplitude=params.get("min_amplitude"),
        baseline_t_max=float(params.get("baseline_t_max", 0.0)),
        snr_sigma=float(params.get("snr_sigma", 3.0)),
        out_csv=params.get("out_csv"),
        include_arrays=bool(params.get("include_arrays", False)),
    )
    if params.get("show_dialog"):
        dlg = app.open_peak_tracking_dialog()
        if dlg is not None:
            dlg.configure(
                wl_range=params.get("wl_range"),
                polarity=params.get("polarity"),
                method=params.get("method"),
            )
            _bring_to_front(dlg)
        _process_events()
    return summary


def _resolve_power_datasets(app, params):
    node_ids = params.get("node_ids")
    powers = params.get("powers_uW")
    if node_ids:
        datasets = [_resolve_dataset(app, node_id=nid)[1] for nid in node_ids]
    else:
        datasets = [ds for ds in app.data.files if not getattr(ds, "is_derived", False)]
        if not datasets:
            datasets = list(app.data.files)
    if not datasets:
        raise ValueError("No datasets available for power/multiexciton analysis.")
    if powers is not None:
        if len(powers) != len(datasets):
            raise ValueError(f"powers_uW length ({len(powers)}) must match datasets count ({len(datasets)}).")
        return list(zip(powers, datasets))
    return [(None, ds) for ds in datasets]


def _handle_power_analysis(app, params):
    from ..core import analysis_runner

    pairs = _resolve_power_datasets(app, params)
    res = analysis_runner.run_power_analysis(
        pairs,
        band=params["band"],
        window=params["window"],
        method=params.get("method", "mean"),
        model=params.get("model", "power"),
        shift=float(params.get("shift", 0.0)),
        bleach=bool(params.get("bleach", False)),
        beam_kwargs=params.get("beam"),
        out_csv=params.get("out_csv"),
    )
    if params.get("show_dialog"):
        _open_power_dialog(app, node_ids=params.get("node_ids"), cfg=params, task_index=0)
    return res


def _handle_multiexciton(app, params):
    from ..core import analysis_runner

    pairs = _resolve_power_datasets(app, params)
    res = analysis_runner.run_multiexciton_analysis(
        pairs,
        band=params["band"],
        mode=params.get("mode", "single"),
        window=params["window"],
        tail=params.get("tail"),
        reference=params.get("reference"),
        target=params.get("target"),
        factor=float(params.get("factor", 1.0)),
        zero=float(params.get("zero", 0.0)),
        fwhm=float(params.get("fwhm", 0.0)),
        seeds=params.get("seeds"),
        refine=bool(params.get("refine", False)),
        spectral=bool(params.get("spectral", False)),
        qy=params.get("qy"),
        radiative_ps=params.get("radiative_ps"),
        other_rate=float(params.get("other_rate", 0.0)),
        beam_kwargs=params.get("beam"),
        sigma=params.get("sigma"),
        out_csv=params.get("out_csv"),
    )
    if params.get("show_dialog"):
        _open_power_dialog(app, node_ids=params.get("node_ids"), cfg=params, task_index=2)
    return res


def _handle_export_ppt(app, params):
    from ..export.pptx import _ppt_append_slide, _ppt_write_new

    if params.get("node_id") is not None:
        _select_dataset(app, node_id=params["node_id"])
    if app.data.dataset is None:
        raise ValueError("No dataset is currently loaded.")
    path = params.get("path")
    if not path:
        raise ValueError("'path' is required for export_ppt.")
    abs_path = os.path.abspath(str(path))
    if not abs_path.lower().endswith(".pptx"):
        abs_path += ".pptx"
    parent = os.path.dirname(abs_path)
    if parent:
        os.makedirs(parent, exist_ok=True)

    append = bool(params.get("append", False))
    images = app._collect_plot_pngs()
    if len(images) != 3:
        raise RuntimeError("The three plot panels are not available yet.")
    if append:
        _ppt_append_slide(abs_path, images)
        action_name, label = "export_ppt_append", "Appended a plot slide to PowerPoint"
    else:
        _ppt_write_new(abs_path, images)
        action_name, label = "export_ppt_new", "Created PowerPoint with 3 plots"

    app._journal("export", action_name, label, {"path": abs_path}, targets=app._file_targets([abs_path]))
    app.show_toast(f"PPTX saved: {os.path.basename(abs_path)}")
    return {"path": abs_path, "append": append, "slides_added": 1}


def _handle_export_origin(app, params):
    if params.get("node_id") is not None:
        _select_dataset(app, node_id=params["node_id"])
    plot_key = str(params.get("plot_key") or "all").strip().lower()
    if plot_key == "selftest":
        res = app._origin_helper_selftest_sync()
        return {"ok": bool(res.get("ok")), "mode": "selftest", "result": json_safe(res)}
    if app.data.dataset is None:
        raise ValueError("No dataset is currently loaded.")
    keys = ["spectrum", "kinetics", "heatmap"] if plot_key in ("all", "auto", "auto_three") else [plot_key]
    results = []
    for key in keys:
        results.append(json_safe(app._origin_export_isolated_sync(key)))
    return {
        "ok": bool(results) and all(bool(item.get("ok")) for item in results),
        "mode": plot_key,
        "results": results,
    }


def dispatch(app, action, params=None):
    """Execute one RPC action on the Qt main thread."""
    params = params if isinstance(params, dict) else {}
    if action == "health":
        return {"ok": True, "app": APP_NAME, "version": __version__, "pid": os.getpid()}
    if action == "get_state":
        return get_state(app)
    if action == "open":
        return _handle_open(app, params)
    if action == "inspect":
        _idx, ds = _resolve_dataset(app, node_id=params.get("node_id"), index=params.get("index"))
        return inspect_dataset(ds)
    if action == "select":
        ds = _select_dataset(app, node_id=params.get("node_id"), index=params.get("index"))
        _process_events()
        return {"current_node": getattr(ds, "node_id", None), "state": get_state(app)}
    if action == "undo":
        app.undo_workspace()
        _process_events()
        return {"state": get_state(app)}
    if action == "redo":
        app.redo_workspace()
        _process_events()
        return {"state": get_state(app)}
    if action == "background":
        return _handle_background(app, params)
    if action == "chirp":
        return _handle_chirp(app, params)
    if action == "polarization":
        return _handle_polarization(app, params)
    if action == "view":
        return _handle_view(app, params)
    if action == "crop":
        return _handle_crop(app, params)
    if action == "smooth":
        return _handle_smooth(app, params)
    if action == "t0":
        return _handle_t0(app, params)
    if action == "open_dialog":
        return _handle_open_dialog(app, params)
    if action == "run_op":
        return _handle_run_op(app, params)
    if action == "snapshot":
        return _handle_snapshot(app, params)
    if action == "export_workflow":
        return _handle_export_workflow(app, params)
    if action == "average":
        return _handle_average(app, params)
    if action == "kinetics_fit":
        return _handle_kinetics_fit(app, params)
    if action == "global_fit":
        return _handle_global_fit(app, params)
    if action == "spin_fit":
        return _handle_spin_fit(app, params)
    if action == "peak_tracking":
        return _handle_peak_tracking(app, params)
    if action == "power_analysis":
        return _handle_power_analysis(app, params)
    if action == "multiexciton":
        return _handle_multiexciton(app, params)
    if action == "export_ppt":
        return _handle_export_ppt(app, params)
    if action == "export_origin":
        return _handle_export_origin(app, params)
    raise ValueError(f"Unknown bridge action: {action}")
