# -*- coding: utf-8 -*-
"""Project (.tas) serialization, loading, replay, and window-title helpers."""
import json
import math
import os
from datetime import datetime

import numpy as np

from .. import APP_NAME
from ..core import batch as batch_core
from ..core import journal as journal_core
from ..core.data import Dataset
from ..core.global_kinetics import input_matrix_sha256
from ..core.kernel import VIEW_OPS, json_safe
from ..core.pipeline import apply_pipeline_steps
from ..io import prefs as prefs_mod
from ..io.sources import _relative_or_absolute, source_file_record
from .i18n import L
from .plotting import sanitize_linlog_threshold
from .strings import ui_text

UNIT_OD = 1.0
UNIT_MOD = 1000.0

PROJECT_SAVE_FILTER = f"{APP_NAME} project (*.tas);;JSON files (*.json)"
PROJECT_OPEN_FILTER = PROJECT_SAVE_FILTER + ";;All files (*.*)"

_UNSET = object()
_SMOKE_GUARD_ENV_VARS = (
    "TA_QT_EXPORT_SMOKE",
    "TA_QT_ORIGIN_SMOKE",
    "TA_QT_DIFFERENCE_SMOKE",
    "TA_QT_AUTO_CLOSE_MS",
)


def window_title_default():
    """Return the default main-window title."""
    return APP_NAME


def _base_window_title(app):
    getter = getattr(app, "_window_title_default", None)
    return getter() if callable(getter) else window_title_default()


def _norm_state_float(val):
    if val is None:
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if np.isfinite(num) else None


def _norm_state_pair(pair):
    if pair is None:
        return None
    try:
        lo = float(pair[0])
        hi = float(pair[1])
    except (TypeError, ValueError, IndexError):
        return None
    if not (np.isfinite(lo) and np.isfinite(hi)):
        return None
    return [lo, hi]


def _retained_fingerprint(items, recipes):
    out = []
    for x, y, label in items or ():
        x_arr = np.asarray(x, dtype=float).ravel()
        y_arr = np.asarray(y, dtype=float).ravel()
        ysum = float(np.nansum(y_arr)) if y_arr.size else 0.0
        out.append({
            "label": str(label),
            "len": int(x_arr.size),
            "sum": round(ysum, 12) if np.isfinite(ysum) else None,
            "recipe": (recipes or {}).get(str(label)),
        })
    return out


def _clean_no_project_fingerprint():
    return json.dumps({
        "mode": "scratch",
        "data_steps": [],
        "derived_nodes": [],
        "retained_tr": [],
        "retained_bl": [],
        "kinetics_fits": [],
        "global_kinetics_fits": [],
        "power_series": [],
        "batches": [],
        "kinetics_norm": None,
        "spectrum_norm": None,
    }, sort_keys=True)


def workspace_dirty_fingerprint(app):
    """Deterministic fingerprint of save-worthy workspace state."""
    norm_fn = getattr(app, "_norm_active", None)
    kin_norm_active = bool(norm_fn("tr")) if callable(norm_fn) else False
    spec_norm_active = bool(norm_fn("bl")) if callable(norm_fn) else False
    pipeline = list(getattr(app, "pipeline", None) or ())
    retained = getattr(app, "retained", None)
    recipes = getattr(retained, "recipes", None) or {"tr": {}, "bl": {}}
    retained_tr = _retained_fingerprint(
        getattr(retained, "curves", None), recipes.get("tr"))
    retained_bl = _retained_fingerprint(
        getattr(retained, "spectra", None), recipes.get("bl"))
    state = getattr(app, "state", None)
    kin_fits = [
        {"id": r.get("id"), "overlay": bool(r.get("overlay"))}
        for r in (getattr(state, "kinetics_fits", None) or ())
        if isinstance(r, dict)
    ]
    global_fits = [
        r.get("id")
        for r in (getattr(state, "global_kinetics_fits", None) or ())
        if isinstance(r, dict)
    ]
    pipe_state = getattr(state, "pipeline", None)
    batches = list(getattr(pipe_state, "batches", None) or ())
    data_state = getattr(app, "data", None)
    files = list(getattr(data_state, "files", None) or ())
    project_path = getattr(app, "project_path", None)

    if not project_path:
        data_steps = [s for s in pipeline if s.get("op") not in VIEW_OPS]
        derived_nodes = [
            str(getattr(item, "node_id", None) or getattr(item, "name", ""))
            for item in files if getattr(item, "is_derived", False)
        ]
        payload = {
            "mode": "scratch",
            "data_steps": data_steps,
            "derived_nodes": derived_nodes,
            "retained_tr": retained_tr,
            "retained_bl": retained_bl,
            "kinetics_fits": kin_fits,
            "global_kinetics_fits": global_fits,
            "power_series": getattr(state, "power_series", []),
            "batches": batches,
            "kinetics_norm": getattr(app, "kinetics_norm", None) if kin_norm_active else None,
            "spectrum_norm": getattr(app, "spectrum_norm", None) if spec_norm_active else None,
        }
        return json.dumps(json_safe(payload), sort_keys=True)

    sources = [
        {
            "node_id": getattr(item, "node_id", None),
            "path": getattr(item, "path", None),
            "derived": bool(getattr(item, "is_derived", False)),
        }
        for item in files
    ]
    cur_ds = getattr(data_state, "dataset", None)
    if cur_ds is None:
        current_node = None
    else:
        node_id = getattr(cur_ds, "node_id", None)
        if node_id is not None:
            current_node = node_id
        else:
            idx = next((i for i, item in enumerate(files) if item is cur_ds), None)
            current_node = {"index": idx, "path": getattr(cur_ds, "path", None)}
    wl_idx = getattr(data_state, "wl_idx", None)
    t_idx = getattr(data_state, "t_idx", None)
    spectrum_selection = (
        {"wl_idx": int(wl_idx), "t_idx": int(t_idx)}
        if (cur_ds is not None and spec_norm_active
            and wl_idx is not None and t_idx is not None)
        else None
    )
    tr_ds = getattr(data_state, "tr_dataset", None)
    if tr_ds is not None and not any(item is tr_ds for item in files):
        tr_ds = None
    if tr_ds is None:
        tr_ds = cur_ds
    kin_sel_fn = getattr(app, "_kinetics_selection", None)
    kinetics_selection = (
        kin_sel_fn()
        if (callable(kin_sel_fn)
            and (kin_norm_active or (tr_ds is not None and tr_ds is not cur_ds)))
        else None
    )
    ranges = getattr(app, "ranges", None)
    view = getattr(app, "view", None)
    auto_tr = bool(getattr(ranges, "auto_lock_tr", True))
    auto_bl = bool(getattr(ranges, "auto_lock_bl", True))
    payload = {
        "mode": "project",
        "sources": sources,
        "current_node": current_node,
        "pipeline": pipeline,
        "retained_tr": retained_tr,
        "retained_bl": retained_bl,
        "tr_hidden": sorted(str(v) for v in (getattr(retained, "tr_hidden", None) or ())),
        "bl_hidden": sorted(str(v) for v in (getattr(retained, "bl_hidden", None) or ())),
        "kinetics_fits": kin_fits,
        "global_kinetics_fits": global_fits,
        "power_series": getattr(state, "power_series", []),
        "batches": batches,
        "kinetics_norm": getattr(app, "kinetics_norm", None) if kin_norm_active else None,
        "spectrum_norm": getattr(app, "spectrum_norm", None) if spec_norm_active else None,
        "spectrum_selection": spectrum_selection,
        "kinetics_selection": kinetics_selection,
        "ranges": {
            "vmin": _norm_state_float(getattr(ranges, "vmin", None)),
            "vmax": _norm_state_float(getattr(ranges, "vmax", None)),
            "color_center_zero": bool(
                getattr(ranges, "color_center_zero", True)),
            "tr_xlim": _norm_state_pair(getattr(ranges, "tr_xlim", None)),
            "tr_ylim": None if auto_tr else _norm_state_pair(getattr(ranges, "tr_ylim", None)),
            "bl_xlim": _norm_state_pair(getattr(ranges, "bl_xlim", None)),
            "bl_ylim": None if auto_bl else _norm_state_pair(getattr(ranges, "bl_ylim", None)),
            "auto_lock_tr": auto_tr,
            "lock_all_tr": bool(getattr(ranges, "lock_all_tr", False)),
            "auto_lock_bl": auto_bl,
            "lock_all_bl": bool(getattr(ranges, "lock_all_bl", False)),
        },
        "view": {
            "cmap_name": getattr(view, "cmap_name", None),
            "unit_scale": _norm_state_float(getattr(view, "unit_scale", None)),
            "wl_mode": getattr(view, "wl_mode", None),
            "plot_style": getattr(app, "plot_style", None),
            "tr_scale": getattr(view, "tr_scale", None),
            "tr_plot_style": getattr(view, "tr_plot_style", None),
            "chirp_kinetics_mode": getattr(app, "chirp_kinetics_mode", None),
            "heatmap_mode": getattr(view, "heatmap_mode", None),
            "heatmap_time_scale": getattr(view, "heatmap_time_scale", None),
            "linlog_threshold_customized": bool(
                getattr(app, "_linlog_threshold_customized", False)),
            "linlog_threshold_ps": (
                _norm_state_float(getattr(view, "linlog_threshold_ps", 1.0))
                if (getattr(app, "_linlog_threshold_customized", False)
                    or getattr(view, "tr_scale", None) == "linlog"
                    or getattr(view, "heatmap_time_scale", None) == "linlog")
                else 1.0
            ),
            "show_current_tr": bool(getattr(view, "show_current_tr", True)),
            "show_current_bl": bool(getattr(view, "show_current_bl", True)),
        },
    }
    return json.dumps(json_safe(payload), sort_keys=True)


def mark_workspace_clean(app):
    """Record current state as clean and refresh the window title."""
    app._clean_fingerprint = workspace_dirty_fingerprint(app)
    update_window_title(app)


def is_workspace_dirty(app):
    """Return True when the workspace has unsaved meaningful work or project edits."""
    current = workspace_dirty_fingerprint(app)
    if not getattr(app, "project_path", None):
        return current != _clean_no_project_fingerprint()
    clean = getattr(app, "_clean_fingerprint", None)
    if clean is None:
        return False
    return current != clean


def update_window_title(app, path=_UNSET):
    """Update the main-window title including active project name and dirty '*'."""
    base = _base_window_title(app)
    effective_path = getattr(app, "project_path", None) if path is _UNSET else path
    if effective_path:
        title = "%s — %s" % (base, os.path.basename(effective_path))
    else:
        title = base
    if is_workspace_dirty(app):
        title = "%s *" % title
    app.setWindowTitle(title)
    return title


def set_window_title_for_project(app, path):
    """Set the main-window title from an active project path or default."""
    return update_window_title(app, path=path)


def _smoke_guard_active():
    return any(str(os.environ.get(key) or "").strip() for key in _SMOKE_GUARD_ENV_VARS)


def confirm_discard_or_save(app, confirm=True):
    """Prompt Save / Discard / Cancel if workspace is dirty; return True to proceed."""
    if not confirm or not is_workspace_dirty(app) or _smoke_guard_active():
        return True
    from PySide6 import QtWidgets

    lang = getattr(app, "lang", "EN")
    parent = app if isinstance(app, QtWidgets.QWidget) else None
    box = QtWidgets.QMessageBox(parent)
    box.setObjectName("unsaved_changes_dialog")
    box.setIcon(QtWidgets.QMessageBox.Warning)
    box.setWindowTitle(ui_text(lang, "unsaved_title"))
    box.setText(ui_text(lang, "unsaved_prompt"))
    save_btn = box.addButton(
        ui_text(lang, "unsaved_save"), QtWidgets.QMessageBox.AcceptRole)
    discard_btn = box.addButton(
        ui_text(lang, "unsaved_discard"), QtWidgets.QMessageBox.DestructiveRole)
    cancel_btn = box.addButton(
        ui_text(lang, "unsaved_cancel"), QtWidgets.QMessageBox.RejectRole)
    box.setDefaultButton(save_btn)
    box.setEscapeButton(cancel_btn)
    app._last_dirty_dialog = box
    box.exec()
    clicked = box.clickedButton()
    if clicked is save_btn:
        saved = app.save_project()
        return bool(saved) and not is_workspace_dirty(app)
    if clicked is discard_btn:
        return True
    return False


def _reproducible_node_map(app, source_files):
    """Map node_ids that are deterministically reproducible from saved sources + pipeline."""
    reproducible = {}
    for item in source_files:
        node_id = app._ensure_node_id(item)
        reproducible[node_id] = item
    files_by_id = {
        getattr(item, "node_id", None): item
        for item in (getattr(app.data, "files", None) or ())
        if getattr(item, "node_id", None)
    }
    for step in (getattr(app, "pipeline", None) or ()):
        if not isinstance(step, dict) or step.get("op") in VIEW_OPS:
            continue
        node_id = str(step.get("id") or "")
        inputs = [str(v) for v in (step.get("inputs") or ())]
        if node_id and all(inp in reproducible for inp in inputs):
            ds = files_by_id.get(node_id)
            if ds is not None:
                reproducible[node_id] = ds
    return reproducible


def _serialize_global_kinetics_fits(records, reproducible_nodes):
    """Serialize global kinetics fits in Schema v2 with node refs and shared input dedupe."""
    v2_records = []
    shared_inputs = {}
    for record in (records or ()):
        if not isinstance(record, dict):
            continue
        source = dict(record.get("source") or {})
        inp = record.get("input") or {}
        settings = dict(record.get("settings") or {})
        result = dict(record.get("result") or {})
        try:
            times = np.asarray(inp["times"], dtype=float)
            wavelengths = np.asarray(inp["wavelengths"], dtype=float)
            values = np.asarray(inp["values"], dtype=float)
            digest = input_matrix_sha256(times, wavelengths, values)
        except (KeyError, TypeError, ValueError):
            continue

        node_id = source.get("node")
        matched_node = False
        if node_id and node_id in reproducible_nodes:
            ds = reproducible_nodes[node_id]
            range_ps = settings.get("range_ps")
            range_nm = settings.get("range_nm")
            if (isinstance(range_ps, (list, tuple)) and len(range_ps) == 2
                    and isinstance(range_nm, (list, tuple)) and len(range_nm) == 2):
                try:
                    ds_t = np.asarray(ds.times, dtype=float)
                    ds_w = np.asarray(ds.wavelengths, dtype=float)
                    ds_v = np.asarray(ds.data, dtype=float)
                    t_sel = (ds_t >= float(range_ps[0])) & (ds_t <= float(range_ps[1]))
                    w_sel = (ds_w >= float(range_nm[0])) & (ds_w <= float(range_nm[1]))
                    if t_sel.any() and w_sel.any():
                        cand_digest = input_matrix_sha256(
                            ds_t[t_sel], ds_w[w_sel], ds_v[np.ix_(w_sel, t_sel)]
                        )
                        matched_node = (cand_digest == digest)
                except (TypeError, ValueError):
                    matched_node = False

        compact_result = {
            k: v for k, v in result.items()
            if k not in ("predicted", "residuals", "mask")
        }
        compact_settings = {
            k: v for k, v in settings.items()
            if k != "weights" or v is not None
        }
        entry = {
            "version": 2,
            "id": record["id"],
            "source": source,
            "settings": compact_settings,
            "result": compact_result,
        }
        if record.get("comparison_id"):
            entry["comparison_id"] = record["comparison_id"]
        input_id = digest[:16]
        if input_id not in shared_inputs:
            shared_inputs[input_id] = {
                "sha256": digest,
                "times": times,
                "wavelengths": wavelengths,
                "values": values,
            }
        entry["input_id"] = input_id
        if matched_node:
            entry["input_ref"] = {"kind": "node", "node": node_id, "sha256": digest}
        v2_records.append(entry)
    return v2_records, shared_inputs


def _is_compact_json_list(value):
    return isinstance(value, list) and all(
        item is None or isinstance(item, (bool, int, float)) for item in value
    )


def _write_compact_json(value, handle, level=0):
    """Write readable indented JSON while keeping numeric/scalar vectors on single lines."""
    if _is_compact_json_list(value):
        handle.write(json.dumps(value, ensure_ascii=False, allow_nan=False,
                                separators=(",", ":")))
        return
    if isinstance(value, dict):
        if not value:
            handle.write("{}")
            return
        handle.write("{\n")
        indent = "  " * (level + 1)
        items = list(value.items())
        for idx, (key, item) in enumerate(items):
            handle.write(indent + json.dumps(str(key), ensure_ascii=False) + ": ")
            _write_compact_json(item, handle, level + 1)
            handle.write(",\n" if idx + 1 < len(items) else "\n")
        handle.write("  " * level + "}")
        return
    if isinstance(value, list):
        if not value:
            handle.write("[]")
            return
        handle.write("[\n")
        indent = "  " * (level + 1)
        for idx, item in enumerate(value):
            handle.write(indent)
            _write_compact_json(item, handle, level + 1)
            handle.write(",\n" if idx + 1 < len(value) else "\n")
        handle.write("  " * level + "]")
        return
    handle.write(json.dumps(value, ensure_ascii=False, allow_nan=False))


def project_payload(app, target_path=None):
    """Build a portable snapshot for the project JSON writer."""
    target = (target_path or app.project_path
              or os.path.join(os.getcwd(), "project.tas"))
    base_dir = os.path.dirname(os.path.abspath(target))

    def as_range(value):
        if value is None:
            return None
        try:
            return [float(value[0]), float(value[1])]
        except (TypeError, ValueError, IndexError):
            return None

    def curve_data(items, which, origins):
        result = []
        for x, y, label in items:
            x_arr = np.asarray(x, dtype=float).ravel()
            y_arr = np.asarray(y, dtype=float).ravel()
            result.append({
                "x": [float(v) if np.isfinite(v) else None
                      for v in x_arr],
                "y": [float(v) if np.isfinite(v) else None
                      for v in y_arr],
                "label": str(label),
            })
            if origins and origins.get(label):
                result[-1]["origin"] = origins[label]
            recipe = app.retained.recipes[which].get(label)
            if recipe is not None:
                result[-1]["extraction"] = recipe
        return result

    source_files = [item for item in app.data.files
                    if not getattr(item, "is_derived", False)]
    sources = []
    for item in source_files:
        path = getattr(item, "path", None)
        if not path:
            continue
        node_id = app._ensure_node_id(item)
        record = getattr(item, "source_record", None) or source_file_record(path)
        sources.append({
            "id": node_id,
            "name": item.name,
            "path": record["path"],
            "rel_path": _relative_or_absolute(record["path"], base_dir),
            "size": record["size"],
            "mtime": record["mtime"],
            "sha256": record["sha256"],
        })
    current_node = None
    if app.data.dataset is not None:
        current_node = (getattr(app.data.dataset, "node_id", None)
                        or app._ensure_node_id(app.data.dataset))
    current_index = None
    if (app.data.dataset is not None
            and not getattr(app.data.dataset, "is_derived", False)):
        current_index = next(
            (i for i, item in enumerate(source_files)
             if item is app.data.dataset), None)
    reproducible_nodes = _reproducible_node_map(app, source_files)
    v2_global_fits, shared_global_inputs = _serialize_global_kinetics_fits(
        app.state.global_kinetics_fits, reproducible_nodes
    )
    payload = {
        "format": "TA Analyzer Project",
        "version": "2.1",
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "files": [entry["rel_path"] for entry in sources],
        "sources": sources,
        "current_node": current_node,
        "current_index": current_index,
        "pipeline": app.pipeline,
        "journal": journal_core.entries_from_payload(app.state.journal),
        "batches": app.state.pipeline.batches,
        "kinetics_fits": app.state.kinetics_fits,
        "global_kinetics_fits": v2_global_fits,
        "power_series": getattr(app.state, "power_series", []),
        **({"global_fit_inputs": shared_global_inputs} if shared_global_inputs else {}),
        "batch_options": batch_core.normalize_options(
            app.state.pipeline.batch_options),
        "retained_kinetics": curve_data(
            app.retained.curves, "tr", app.retained.tr_origins),
        "retained_spectra": curve_data(
            app.retained.spectra, "bl", app.retained.bl_origins),
        "settings": {
            "cmap_name": app.view.cmap_name,
            "unit_scale": app.view.unit_scale,
            "wl_mode": app.view.wl_mode,
            "plot_theme": app.plot_style,
            "tr_scale": app.view.tr_scale,
            "tr_plot_style": app.view.tr_plot_style,
            "chirp_kinetics_mode": app.chirp_kinetics_mode,
            "heatmap_mode": app.view.heatmap_mode,
            "heatmap_time_scale": app.view.heatmap_time_scale,
            "linlog_threshold_customized": bool(
                getattr(app, "_linlog_threshold_customized", False)),
            "linlog_threshold_ps": (
                sanitize_linlog_threshold(
                    getattr(app.view, "linlog_threshold_ps", 1.0), 1.0)
                if (getattr(app, "_linlog_threshold_customized", False)
                    or app.view.tr_scale == "linlog"
                    or app.view.heatmap_time_scale == "linlog")
                else 1.0
            ),
            "vmin": app.ranges.vmin,
            "vmax": app.ranges.vmax,
            "color_center_zero": bool(
                getattr(app.ranges, "color_center_zero", True)),
            "tr_xlim": as_range(app.ranges.tr_xlim),
            "tr_ylim": as_range(app.ranges.tr_ylim),
            "bl_xlim": as_range(app.ranges.bl_xlim),
            "bl_ylim": as_range(app.ranges.bl_ylim),
            "show_current_kinetics": bool(app.view.show_current_tr),
            "show_current_spectrum": bool(app.view.show_current_bl),
        },
    }
    # 普通点选不写流水线，保存实际视图的采样点以便正确恢复比例。
    if app.data.dataset is not None and app._norm_active("bl"):
        payload["settings"]["spectrum_selection"] = {
            "wl_idx": int(app.data.wl_idx), "t_idx": int(app.data.t_idx),
        }
    if (app._norm_active("tr")
            or app._tr_view_dataset() is not app.data.dataset):
        payload["settings"]["kinetics_selection"] = app._kinetics_selection()
    return payload


def set_project_settings(app, settings):
    """Apply saved display settings and synchronize the Qt widgets."""
    settings = settings if isinstance(settings, dict) else {}
    from .theme import CMAP_CHOICES

    cmap_name = settings.get("cmap_name")
    if cmap_name:
        try:
            import matplotlib

            if cmap_name in matplotlib.colormaps:
                app.view.cmap_name = str(cmap_name)
        except Exception:       # noqa: BLE001 - matplotlib 不可用就走白名单
            if cmap_name in CMAP_CHOICES:
                app.view.cmap_name = str(cmap_name)
    if settings.get("unit_scale") in (UNIT_OD, UNIT_MOD):
        app.view.unit_scale = float(settings["unit_scale"])
    if settings.get("wl_mode") in ("nm", "eV"):
        app.view.wl_mode = settings["wl_mode"]
    if settings.get("plot_theme") in (
            "Original Modern", "Nature Classic", "Nature Bright",
            "Nature Muted"):
        app.plot_style = settings["plot_theme"]
        app._sync_plot_style_actions()
    if settings.get("tr_scale") in ("linear", "log", "linlog"):
        app.view.tr_scale = settings["tr_scale"]
    if settings.get("tr_plot_style") in ("line", "line_marker", "marker"):
        app.view.tr_plot_style = settings["tr_plot_style"]
    if settings.get("chirp_kinetics_mode") in ("common", "individual"):
        app.chirp_kinetics_mode = settings["chirp_kinetics_mode"]
    if settings.get("heatmap_mode") in ("common", "individual"):
        app.view.heatmap_mode = settings["heatmap_mode"]
    if settings.get("heatmap_time_scale") in ("log", "linear", "linlog"):
        app.view.heatmap_time_scale = settings["heatmap_time_scale"]
    raw_threshold = settings.get("linlog_threshold_ps")
    linlog_active = (
        app.view.tr_scale == "linlog"
        or app.view.heatmap_time_scale == "linlog"
    )
    has_flag = "linlog_threshold_customized" in settings
    flag_val = settings.get("linlog_threshold_customized")
    valid_threshold = None
    if raw_threshold is not None and not isinstance(raw_threshold, bool):
        try:
            num = float(raw_threshold)
            if math.isfinite(num) and num > 0.0:
                valid_threshold = num
        except (TypeError, ValueError):
            valid_threshold = None
    if flag_val is True and valid_threshold is not None:
        app.view.linlog_threshold_ps = valid_threshold
        app._linlog_threshold_customized = True
    elif not has_flag and linlog_active and valid_threshold is not None:
        app.view.linlog_threshold_ps = valid_threshold
        app._linlog_threshold_customized = True
    elif flag_val is False and linlog_active and valid_threshold is not None:
        app.view.linlog_threshold_ps = valid_threshold
        app._linlog_threshold_customized = False
    else:
        app.view.linlog_threshold_ps = 1.0
        app._linlog_threshold_customized = False
    # Qt 项目可携带（v1 payload 不含）主题/语言扩展键；缺省不改变当前值。
    theme = settings.get("theme")
    if theme in ("light", "dark"):
        app.set_theme(theme, persist=False)
    lang = settings.get("lang")
    if lang in ("EN", "ZH"):
        setter = getattr(app, "set_language", None)
        if callable(setter):
            try:
                setter(lang, persist=False)
            except TypeError:
                setter(lang)
    app.view.show_current_tr = bool(
        settings.get("show_current_kinetics", True))
    app.view.show_current_bl = bool(
        settings.get("show_current_spectrum", True))
    app.controls_panel.set_cmap(app.view.cmap_name)
    sync_unit = getattr(app, "_sync_unit_actions", None)
    if callable(sync_unit):
        sync_unit()
    sync_wl = getattr(app, "_sync_wl_actions", None)
    if callable(sync_wl):
        sync_wl()
    app._sync_toolbars()
    app._update_status()


def restore_project_views(app, settings):
    """Restore saved colorbar and axis ranges from project settings."""
    settings = settings if isinstance(settings, dict) else {}

    def valid_range(value):
        try:
            pair = (float(value[0]), float(value[1]))
            return (pair if np.isfinite(pair).all() and pair[0] < pair[1]
                    else None)
        except (TypeError, ValueError, IndexError):
            return None

    app.ranges.vmin = settings.get("vmin")
    app.ranges.vmax = settings.get("vmax")
    app.ranges.color_center_zero = bool(
        settings.get("color_center_zero", True))
    for name in ("vmin", "vmax"):
        value = getattr(app.ranges, name)
        if value is not None:
            try:
                finite = bool(np.isfinite(float(value)))
            except (TypeError, ValueError):
                finite = False
            if not finite:
                setattr(app.ranges, name, None)
    app.ranges.tr_xlim = valid_range(settings.get("tr_xlim"))
    app.ranges.tr_ylim = valid_range(settings.get("tr_ylim"))
    app.ranges.bl_xlim = valid_range(settings.get("bl_xlim"))
    app.ranges.bl_ylim = valid_range(settings.get("bl_ylim"))
    # 显式 Y 范围是用户保存的视图，恢复后关闭「自动跟随当前曲线」，
    # 否则紧随其后的 redraw_all 会立刻把它覆盖掉（v1 的 latent quirk）。
    if app.ranges.tr_ylim is not None:
        app.ranges.auto_lock_tr = False
        app.ranges.lock_all_tr = False
    if app.ranges.bl_ylim is not None:
        app.ranges.auto_lock_bl = False
        app.ranges.lock_all_bl = False


def write_project_snapshot(app, path, *, update_project_path=False):
    """Serialize the current project payload without mutating workspace metadata."""
    abs_path = os.path.abspath(str(path))
    parent = os.path.dirname(abs_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    safe_payload = json_safe(app._project_payload(abs_path))
    with open(abs_path, "w", encoding="utf-8") as handle:
        _write_compact_json(safe_payload, handle)
        handle.write("\n")
    if update_project_path:
        app.project_path = abs_path
        mark_workspace_clean(app)
        prefs_mod.add_recent_path(prefs_mod.RECENT_PROJECTS_KEY, app.project_path)
        rebuild_recent = getattr(app, "_rebuild_recent_menu", None)
        if callable(rebuild_recent):
            rebuild_recent()
    return abs_path


def write_project(app, path):
    """Serialize the current project payload to disk and record the save."""
    write_project_snapshot(app, path, update_project_path=True)
    app._journal("project", "save_project",
                 "Saved project %s" % os.path.basename(str(path)),
                 {"path": app.project_path,
                  "files": len(app.data.files),
                  "steps": len(app.pipeline),
                  "journal": len(app.state.journal),
                  "batches": len(app.state.pipeline.batches)},
                 targets=app._file_targets([path]))


def new_project(app, confirm=True):
    """Clear current files/record and start from scratch."""
    if confirm and is_workspace_dirty(app):
        if not confirm_discard_or_save(app, confirm=True):
            return None
    cancel_avg = getattr(app, "cancel_avg_band", None)
    if callable(cancel_avg):
        cancel_avg()
    app._last_avg_range = {}
    app._last_color_range = {}
    app._close_kinetics_fit_dialog()
    app._close_global_kinetics_fit_dialog()
    close_peak = getattr(app, "_close_peak_tracking_dialog", None)
    if callable(close_peak):
        close_peak()
    app.state.kinetics_fits = []
    app.state.global_kinetics_fits = []
    app.state.power_series = []
    app.data.files = []
    app.data.dataset = None
    app.data.wl_idx = None
    app.data.t_idx = None
    app.data.tr_dataset = None
    app.data.tr_wl_idx = None
    app.data.tr_t_idx = None
    app.retained.curves = []
    app.retained.spectra = []
    app.retained.tr_origins = {}
    app.retained.bl_origins = {}
    app.retained.recipes = {"tr": {}, "bl": {}}
    app.retained.tr_selected.clear()
    app.retained.tr_hidden.clear()
    app.retained.bl_selected.clear()
    app.retained.bl_hidden.clear()
    app.project_path = None
    app._reset_pipeline_state()
    app.state.journal = []
    app.state.pipeline.batches = []
    app.state.pipeline.batch_options = {}
    app._reset_undo_history()
    app.view.show_crosshair = False
    app.view.linlog_threshold_ps = 1.0
    app._linlog_threshold_customized = False
    app.ranges.vmin = None
    app.ranges.vmax = None
    app.ranges.color_center_zero = True
    app.ranges.tr_xlim = None
    app.ranges.tr_ylim = None
    app.ranges.bl_xlim = None
    app.ranges.bl_ylim = None
    for panel_attr in ("tr_panel", "bl_panel"):
        panel = getattr(app, panel_attr, None)
        reset_dismissed = getattr(panel, "reset_legend_dismissed", None)
        if callable(reset_dismissed):
            reset_dismissed()
    app._sync_file_list()
    app.redraw_all()
    mark_workspace_clean(app)
    panel = getattr(app, "_pipeline_dialog", None)
    reset = getattr(panel, "reset_project_state", None)
    if callable(reset):
        try:
            reset()
        except Exception:       # noqa: BLE001 - panel may be closing
            pass
    app._journal("project", "new_project", "New project started")
    app._refresh_pipeline_history()
    return None


def save_project(app, path=None):
    """Save to the current project path (falling back to Save As if unset)."""
    if path is None and app.project_path is None:
        return app.save_project_as()
    target = path or app.project_path
    try:
        app._write_project(target)
        table = L.get(app.lang) or L["EN"]
        app._toast_saved(
            table["toast_project_saved"].format(path=target),
            path=target)
        return target
    except Exception as exc:        # noqa: BLE001
        from PySide6 import QtWidgets

        QtWidgets.QMessageBox.critical(
            app, "Project", "Unable to save project:\n%s" % exc)
        return None


def save_project_as(app, path=None):
    """Prompt for a project destination path and save the project."""
    if path is None:
        default_name = "TA_project.tas"
        if app.data.dataset is not None:
            default_name = ("%s_project.tas"
                            % app._default_dataset_stem())
        path = app._ask_save_path(
            "Save TA Project", default_name,
            getattr(app, "PROJECT_SAVE_FILTER", PROJECT_SAVE_FILTER), ".tas")
    if not path:
        return None
    if not os.path.splitext(path)[1]:
        path += ".tas"
    return app.save_project(path)


def open_project(app, path=None, show_notes=True):
    """Open a .tas project file."""
    if path is None:
        path = app._ask_open_path(
            "Open TA Project",
            getattr(app, "PROJECT_OPEN_FILTER", PROJECT_OPEN_FILTER))
    if not path:
        return None
    if not os.path.isfile(path):
        from PySide6 import QtWidgets

        QtWidgets.QMessageBox.critical(
            app, "Project",
            "Unable to open project:\nFile not found: %s" % path)
        return None
    if show_notes and is_workspace_dirty(app):
        if not confirm_discard_or_save(app, confirm=True):
            return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        if payload.get("format") != "TA Analyzer Project":
            raise ValueError(f"This file is not an {APP_NAME} project.")
    except Exception as exc:        # noqa: BLE001
        from PySide6 import QtWidgets

        QtWidgets.QMessageBox.critical(
            app, "Project", "Unable to open project:\n%s" % exc)
        return None
    return app._open_project_payload(payload, path,
                                     show_notes=show_notes)


def open_project_payload(app, payload, path, show_notes=True):
    """Restore files/pipeline/views/retained/settings from a payload."""
    cancel_avg = getattr(app, "cancel_avg_band", None)
    if callable(cancel_avg):
        cancel_avg()
    app._last_avg_range = {}
    app._last_color_range = {}
    app._close_kinetics_fit_dialog()
    app._close_global_kinetics_fit_dialog()
    close_peak = getattr(app, "_close_peak_tracking_dialog", None)
    if callable(close_peak):
        close_peak()
    base_dir = os.path.dirname(os.path.abspath(path))
    app._reset_pipeline_state()
    app._reset_undo_history()
    pipeline = [step for step in (payload.get("pipeline") or [])
                if isinstance(step, dict)]
    source_meta = [entry for entry in (payload.get("sources") or [])
                   if isinstance(entry, dict)]
    app._seed_node_ids([step.get("id") for step in pipeline])
    app._seed_node_ids([entry.get("id") for entry in source_meta])
    app.state.kinetics_fits = app._read_kinetics_fit_records(
        payload.get("kinetics_fits"))
    app._seed_node_ids(record["source"].get("node") for record in app.state.kinetics_fits)
    raw_global_fits = payload.get("global_kinetics_fits")
    if isinstance(raw_global_fits, list):
        app._seed_node_ids(
            node_id
            for record in raw_global_fits if isinstance(record, dict)
            for node_id in (
                (record.get("source") or {}).get("node")
                if isinstance(record.get("source"), dict) else None,
                (record.get("input_ref") or {}).get("node")
                if isinstance(record.get("input_ref"), dict) else None,
            )
            if node_id
        )
    app.state.global_kinetics_fits = []
    saved_series = payload.get("power_series")
    app.state.power_series = [
        record for record in (saved_series if isinstance(saved_series, list) else [])
        if isinstance(record, dict) and isinstance(record.get("settings"), dict)
        and isinstance(record.get("rows"), list) and record["rows"]
        and all(isinstance(row, dict) and isinstance(row.get("node"), str)
                for row in record["rows"])]
    app._seed_node_ids(row["node"] for record in app.state.power_series
                       for row in record["rows"])

    loaded, missing, changed = [], [], []
    if source_meta:
        for entry in source_meta:
            csv_path = app._resolve_source_path(entry, base_dir)
            try:
                dataset = Dataset(csv_path)
            except Exception:       # noqa: BLE001 - 文件缺失/损坏要可读
                missing.append(csv_path)
                continue
            dataset.node_id = entry.get("id") or app._new_node_id("s")
            dataset.source_record = source_file_record(
                csv_path, use_cache=False)
            app._node_ids.add(dataset.node_id)
            loaded.append(dataset)
            recorded_hash = entry.get("sha256")
            if recorded_hash and dataset.source_record["sha256"] != recorded_hash:
                changed.append(os.path.basename(csv_path))
    else:
        for saved_path in payload.get("files", []):
            csv_path = (saved_path if os.path.isabs(saved_path)
                        else os.path.join(base_dir, saved_path))
            csv_path = os.path.abspath(csv_path)
            try:
                dataset = Dataset(csv_path)
            except Exception:       # noqa: BLE001
                missing.append(csv_path)
                continue
            dataset.node_id = app._new_node_id("s")
            dataset.source_record = source_file_record(csv_path)
            loaded.append(dataset)

    app.data.files = loaded
    app.data.dataset = None
    app.retained.recipes = {"tr": {}, "bl": {}}
    for which, key, attribute in (
            ("tr", "retained_kinetics", "curves"),
            ("bl", "retained_spectra", "spectra")):
        curves, metadata = [], []
        for item in payload.get(key) or []:
            if not isinstance(item, dict):
                continue
            try:
                curves.append((np.asarray(item["x"], dtype=float),
                               np.asarray(item["y"], dtype=float),
                               str(item.get("label", "retained"))))
            except (KeyError, TypeError, ValueError):
                continue
            metadata.append(item)
        curves = app._dedupe_retained_labels(curves)
        setattr(app.retained, attribute, curves)
        origins = {}
        for (_x, _y, label), item in zip(curves, metadata):
            if item.get("origin"):
                origins[label] = str(item["origin"])
            recipe = item.get("extraction")
            if isinstance(recipe, dict) and recipe.get("profile") == which:
                app.retained.recipes[which][label] = recipe
        setattr(app.retained, which + "_origins", origins)
    app.retained.bl_selected.clear()
    app.retained.bl_hidden.clear()

    app.pipeline = list(pipeline)
    # v3.7.0：操作日志 / 批处理记录随项目保存和恢复（旧项目缺失时为空）。
    app.state.journal = journal_core.entries_from_payload(
        payload.get("journal"))
    app._seed_node_ids(
        target["ref"] for entry in app.state.journal
        for target in entry["targets"] if target["kind"] in ("dataset", "node"))
    app._seed_node_ids(
        recipe.get("target") for recipes in app.retained.recipes.values()
        for recipe in recipes.values())
    app.state.pipeline.batches = [
        record for record in (payload.get("batches") or [])
        if isinstance(record, dict)]
    app.state.pipeline.batch_options = batch_core.normalize_options(
        payload.get("batch_options"))
    stale_panel = getattr(app, "_pipeline_dialog", None)
    if stale_panel is not None and hasattr(stale_panel, "_options_loaded"):
        stale_panel.reset_project_state()
    replay_report, replay_error = [], None
    if app.pipeline:
        node_map = {item.node_id: item for item in loaded if item.node_id}
        try:
            created, replay_report = apply_pipeline_steps(
                node_map, app.pipeline, skip_missing=bool(missing))
            app.data.files = loaded + created
        except Exception as exc:    # noqa: BLE001
            replay_error = str(exc)

    node_map_after = {
        item.node_id: item for item in app.data.files
        if getattr(item, "node_id", None)
    }
    try:
        app.state.global_kinetics_fits = app._read_global_kinetics_fit_records(
            raw_global_fits,
            global_fit_inputs=payload.get("global_fit_inputs"),
            node_map=node_map_after,
        )
    except TypeError:
        app.state.global_kinetics_fits = app._read_global_kinetics_fit_records(
            raw_global_fits
        )
    app._seed_node_ids(
        record["source"].get("node")
        for record in app.state.global_kinetics_fits
        if isinstance(record.get("source"), dict)
    )

    settings = payload.get("settings", {})
    unavailable_curves = app._rebuild_retained_curves()
    for panel_attr in ("tr_panel", "bl_panel"):
        panel = getattr(app, panel_attr, None)
        reset_dismissed = getattr(panel, "reset_legend_dismissed", None)
        if callable(reset_dismissed):
            reset_dismissed()
    if app.data.files:
        index = len(app.data.files) - 1
        target_id = payload.get("current_node")
        if target_id:
            found = next(
                (i for i, item in enumerate(app.data.files)
                 if getattr(item, "node_id", None) == target_id), None)
            if found is not None:
                index = found
        elif payload.get("current_index") is not None:
            try:
                index = int(payload.get("current_index"))
            except (TypeError, ValueError):
                index = len(app.data.files) - 1
            index = max(0, min(index, len(app.data.files) - 1))
        app.set_current(index)
        app._set_project_settings(settings)
        spectrum_selection = None
        if (isinstance(settings, dict) and target_id
                and target_id == app.data.dataset.node_id):
            spectrum_selection = settings.get("spectrum_selection")
        kinetics_selection = (settings.get("kinetics_selection")
                              if isinstance(settings, dict) else None)
        app._restore_recorded_view_state(spectrum_selection, kinetics_selection)
        app._restore_project_views(settings)
        app.redraw_all()
    else:
        app._set_project_settings(settings)
        app._sync_file_list()
        app.redraw_all()

    app.project_path = os.path.abspath(path)
    mark_workspace_clean(app)
    prefs_mod.add_recent_path(prefs_mod.RECENT_PROJECTS_KEY, app.project_path)
    rebuild_recent = getattr(app, "_rebuild_recent_menu", None)
    if callable(rebuild_recent):
        rebuild_recent()
    app._refresh_pipeline_panel()

    notes = []
    if unavailable_curves:
        notes.append("%d retained curve(s) kept from saved values; their "
                     "recorded input is unavailable." % len(unavailable_curves))
    if missing:
        notes.append("%d CSV file(s) were not found." % len(missing))
        notes.extend("  " + str(item) for item in missing[:5])
    if changed:
        notes.append("Source file(s) changed since the recording:\n  "
                     + "\n  ".join(changed[:5]))
    if replay_error:
        notes.append("The recorded pipeline could not be replayed:\n%s"
                     % replay_error)
    elif replay_report:
        differing = [item for item in replay_report
                     if item["status"] in ("differs", "shape-differs")]
        if differing:
            notes.append(
                "%d of %d pipeline step(s) replayed to a different "
                "result: %s" % (
                    len(differing), len(replay_report),
                    ", ".join("%s(%s)" % (item["id"], item["status"])
                              for item in differing)))
    if notes and show_notes:
        from PySide6 import QtWidgets

        QtWidgets.QMessageBox.warning(
            app, "Project",
            "Project opened with notes:\n\n" + "\n\n".join(notes))
    app._journal(
        "project", "open_project",
        "Opened project %s" % os.path.basename(str(path)),
        {"path": os.path.abspath(str(path)), "files": len(loaded),
         "missing": len(missing), "changed": len(changed),
         "replay_error": replay_error},
        status="ok" if not missing and not replay_error else "skipped",
        detail="; ".join(str(item) for item in notes[:3]))
    app._refresh_pipeline_history()
    return {
        "path": os.path.abspath(path),
        "missing": missing,
        "changed": changed,
        "replay_error": replay_error,
        "replay_report": replay_report,
        "notes": notes,
    }


def resolve_source_path(entry, base_dir):
    """Prefer the recorded absolute path, fall back to the relative one."""
    absolute = entry.get("path")
    relative = entry.get("rel_path")
    candidates = []
    if absolute:
        candidates.append(absolute)
    if relative:
        candidates.append(os.path.join(base_dir, relative))
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return os.path.abspath(candidate)
    if absolute:
        return os.path.abspath(absolute)
    if relative:
        return os.path.abspath(os.path.join(base_dir, relative))
    return ""
