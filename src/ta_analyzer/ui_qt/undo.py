# -*- coding: utf-8 -*-
"""Workspace undo/redo snapshot controller (Qt-free)."""
import json

import numpy as np

from ..core.kernel import json_safe
from . import normalization as normalization_mod

UNDO_LIMIT = 30


def reset_undo_history(app):
    """Drop undo/redo history (new project / open project / load datasets)."""
    app._undo_stack = []
    app._redo_stack = []
    app._sync_undo_actions()


def sync_undo_actions(app):
    """Enable/disable undo and redo actions based on stack depth."""
    undo_action = getattr(app, "_undo_action", None)
    if undo_action is not None:
        undo_action.setEnabled(bool(getattr(app, "_undo_stack", None)))
    redo_action = getattr(app, "_redo_action", None)
    if redo_action is not None:
        redo_action.setEnabled(bool(getattr(app, "_redo_stack", None)))


def workspace_snapshot(app, label=""):
    """Capture a lightweight undo snapshot (Datasets by ref, arrays copied)."""
    return {
        "label": str(label or ""),
        "files": list(app.data.files),
        "current": app.data.dataset,
        "pipeline": json.loads(json.dumps(json_safe(app.pipeline))),
        "node_ids": set(app._node_ids),
        "wl_idx": app.data.wl_idx,
        "t_idx": app.data.t_idx,
        "tr_dataset": app.data.tr_dataset,
        "tr_wl_idx": app.data.tr_wl_idx,
        "tr_t_idx": app.data.tr_t_idx,
        "retained_curves": [
            (np.array(x, dtype=float, copy=True),
             np.array(y, dtype=float, copy=True), str(name))
            for x, y, name in app.retained.curves],
        "retained_spectra": [
            (np.array(x, dtype=float, copy=True),
             np.array(y, dtype=float, copy=True), str(name))
            for x, y, name in app.retained.spectra],
        "tr_origins": dict(app.retained.tr_origins),
        "bl_origins": dict(app.retained.bl_origins),
        "curve_recipes": json_safe(app.retained.recipes),
        "tr_selected": set(app.retained.tr_selected),
        "tr_hidden": set(app.retained.tr_hidden),
        "bl_selected": set(app.retained.bl_selected),
        "bl_hidden": set(app.retained.bl_hidden),
        "kinetics_norm": normalization_mod.copy_state(app.kinetics_norm),
        "kinetics_fits": list(app.state.kinetics_fits),
        "global_kinetics_fits": list(app.state.global_kinetics_fits),
        "power_series": list(getattr(app.state, "power_series", ())),
        "spectrum_norm": normalization_mod.copy_state(app.spectrum_norm),
        "pre_norm_view": {
            key: (dict(val) if isinstance(val, dict) else None)
            for key, val in (
                getattr(app, "_pre_norm_view", None)
                or {"tr": None, "bl": None}
            ).items()
        },
        "norm_flip_pref": dict(
            getattr(app, "_norm_flip_pref", None)
            or {"tr": False, "bl": False}
        ),
        "norm_mode_pref": dict(
            getattr(app, "_norm_mode_pref", None)
            or {"tr": normalization_mod.MODE_TIME,
                "bl": normalization_mod.MODE_TIME}
        ),
        "norm_range_pref": {
            key: (list(val) if isinstance(val, (list, tuple)) and len(val) == 2
                  else None)
            for key, val in (
                getattr(app, "_norm_range_pref", None)
                or {"tr": None, "bl": None}
            ).items()
        },
        "chirp_kinetics_mode": app.chirp_kinetics_mode,
        "view": {
            "show_crosshair": bool(app.view.show_crosshair),
            "show_current_tr": bool(app.view.show_current_tr),
            "show_current_bl": bool(app.view.show_current_bl),
            "heatmap_mode": str(app.view.heatmap_mode),
        },
        "ranges": {
            "vmin": app.ranges.vmin,
            "vmax": app.ranges.vmax,
            "color_center_zero": bool(
                getattr(app.ranges, "color_center_zero", True)),
            "tr_xlim": app.ranges.tr_xlim,
            "tr_ylim": app.ranges.tr_ylim,
            "bl_xlim": app.ranges.bl_xlim,
            "bl_ylim": app.ranges.bl_ylim,
            "auto_lock_tr": bool(app.ranges.auto_lock_tr),
            "auto_lock_bl": bool(app.ranges.auto_lock_bl),
            "lock_all_tr": bool(app.ranges.lock_all_tr),
            "lock_all_bl": bool(app.ranges.lock_all_bl),
            "auto_x_tr": bool(app.ranges.auto_x_tr),
            "auto_x_bl": bool(app.ranges.auto_x_bl),
            "lock_all_x_tr": bool(app.ranges.lock_all_x_tr),
            "lock_all_x_bl": bool(app.ranges.lock_all_x_bl),
        },
    }


def restore_workspace(app, snapshot):
    """Restore an in-memory undo snapshot without re-reading source files."""
    app._restoring_undo = True
    try:
        cancel_avg = getattr(app, "cancel_avg_band", None)
        if callable(cancel_avg):
            cancel_avg()
        app.data.files = list(snapshot.get("files") or [])
        tr_dataset = snapshot.get("tr_dataset")
        app.data.tr_dataset = (
            tr_dataset if any(item is tr_dataset
                              for item in app.data.files) else None)
        app.data.tr_wl_idx = snapshot.get("tr_wl_idx")
        app.data.tr_t_idx = snapshot.get("tr_t_idx")
        app.pipeline = json.loads(json.dumps(snapshot.get("pipeline") or []))
        # The operation journal survives undo, so its node ids stay reserved.
        app._seed_node_ids(snapshot.get("node_ids") or ())
        app.retained.curves = [
            (np.array(x, dtype=float, copy=True),
             np.array(y, dtype=float, copy=True), str(name))
            for x, y, name in (snapshot.get("retained_curves") or [])]
        app.retained.spectra = [
            (np.array(x, dtype=float, copy=True),
             np.array(y, dtype=float, copy=True), str(name))
            for x, y, name in (snapshot.get("retained_spectra") or [])]
        app.retained.tr_origins = dict(snapshot.get("tr_origins") or {})
        app.retained.bl_origins = dict(snapshot.get("bl_origins") or {})
        app.retained.recipes = json_safe(
            snapshot.get("curve_recipes") or {"tr": {}, "bl": {}})
        app.retained.tr_selected = set(snapshot.get("tr_selected") or ())
        app.retained.tr_hidden = set(snapshot.get("tr_hidden") or ())
        app.retained.bl_selected = set(snapshot.get("bl_selected") or ())
        app.retained.bl_hidden = set(snapshot.get("bl_hidden") or ())
        app.kinetics_norm = normalization_mod.copy_state(
            snapshot.get("kinetics_norm"))
        app.state.kinetics_fits = list(snapshot.get("kinetics_fits") or ())
        app.state.global_kinetics_fits = list(
            snapshot.get("global_kinetics_fits") or ())
        app.state.power_series = list(snapshot.get("power_series") or ())
        app.spectrum_norm = normalization_mod.copy_state(
            snapshot.get("spectrum_norm"))
        raw_pre = snapshot.get("pre_norm_view")
        if isinstance(raw_pre, dict):
            app._pre_norm_view = {
                key: (dict(raw_pre[key]) if isinstance(raw_pre.get(key), dict)
                      else None)
                for key in ("tr", "bl")
            }
        else:
            app._pre_norm_view = {"tr": None, "bl": None}
        raw_flip = snapshot.get("norm_flip_pref")
        if isinstance(raw_flip, dict):
            app._norm_flip_pref = {
                key: bool(raw_flip.get(key, False))
                for key in ("tr", "bl")
            }
        else:
            app._norm_flip_pref = {"tr": False, "bl": False}
        raw_modes = snapshot.get("norm_mode_pref")
        if isinstance(raw_modes, dict):
            app._norm_mode_pref = {
                key: (
                    raw_modes.get(key)
                    if raw_modes.get(key) in normalization_mod.VALID_MODES
                    and raw_modes.get(key) != normalization_mod.MODE_NONE
                    else normalization_mod.MODE_TIME
                )
                for key in ("tr", "bl")
            }
        else:
            app._norm_mode_pref = {
                "tr": normalization_mod.MODE_TIME,
                "bl": normalization_mod.MODE_TIME,
            }
        raw_ranges = snapshot.get("norm_range_pref")
        if isinstance(raw_ranges, dict):
            restored_ranges = {}
            for key in ("tr", "bl"):
                val = raw_ranges.get(key)
                if (isinstance(val, (list, tuple)) and len(val) == 2
                        and np.all(np.isfinite(np.asarray(val, dtype=float)))):
                    lo, hi = sorted((float(val[0]), float(val[1])))
                    restored_ranges[key] = [lo, hi]
                else:
                    restored_ranges[key] = None
            app._norm_range_pref = restored_ranges
        else:
            app._norm_range_pref = {"tr": None, "bl": None}
        view = snapshot.get("view") or {}
        app.view.show_crosshair = bool(view.get("show_crosshair", False))
        app.view.show_current_tr = bool(view.get("show_current_tr", True))
        app.view.show_current_bl = bool(view.get("show_current_bl", True))
        app.view.heatmap_mode = str(
            view.get("heatmap_mode") or "common")
        app.chirp_kinetics_mode = str(
            snapshot.get("chirp_kinetics_mode") or "common")
        ranges = snapshot.get("ranges") or {}
        for name in ("vmin", "vmax", "tr_xlim", "tr_ylim",
                     "bl_xlim", "bl_ylim"):
            setattr(app.ranges, name, ranges.get(name))
        for name in ("auto_lock_tr", "auto_lock_bl", "lock_all_tr",
                     "lock_all_bl", "auto_x_tr", "auto_x_bl",
                     "lock_all_x_tr", "lock_all_x_bl"):
            setattr(app.ranges, name, bool(ranges.get(name, False)))
        app.ranges.color_center_zero = bool(
            ranges.get("color_center_zero", True))
        dataset = snapshot.get("current")
        if dataset is not None and any(
                item is dataset for item in app.data.files):
            app.data.dataset = dataset
        else:
            app.data.dataset = (app.data.files[-1]
                                if app.data.files else None)
        wl_idx = snapshot.get("wl_idx")
        t_idx = snapshot.get("t_idx")
        if app.data.dataset is not None:
            n_wl = np.asarray(app.data.dataset.wavelengths, dtype=float).size
            n_t = np.asarray(app.data.dataset.times, dtype=float).size
            try:
                wl_ok = 0 <= int(wl_idx) < n_wl
            except (TypeError, ValueError):
                wl_ok = False
            try:
                t_ok = 0 <= int(t_idx) < n_t
            except (TypeError, ValueError):
                t_ok = False
            app.data.wl_idx = (int(wl_idx) if wl_ok
                               else min(max(int(wl_idx or 0), 0),
                                        max(n_wl - 1, 0)))
            app.data.t_idx = (int(t_idx) if t_ok
                              else min(max(int(t_idx or 0), 0),
                                       max(n_t - 1, 0)))
        else:
            app.data.wl_idx = None
            app.data.t_idx = None
        app._sync_file_list()
        app._sync_heatmap_actions()
        app._sync_toolbars()
        reset_hint = getattr(app, "_reset_hover_hint", None)
        if callable(reset_hint):
            reset_hint()
        if app.data.dataset is not None:
            app._sync_sel_entries()
        app.redraw_all()
        app._sync_global_kinetics_fit()
        app._refresh_pipeline_panel()
        app._update_status()
    finally:
        app._restoring_undo = False


def _refresh_title(app):
    updater = getattr(app, "_update_window_title", None)
    if callable(updater):
        updater()


def push_undo(app, label):
    """Push a workspace snapshot before an undoable state change."""
    if getattr(app, "_restoring_undo", False):
        return
    app._undo_stack.append(app._workspace_snapshot(label))
    if len(app._undo_stack) > getattr(app, "UNDO_LIMIT", UNDO_LIMIT):
        app._undo_stack.pop(0)
    app._redo_stack = []
    app._sync_undo_actions()
    _refresh_title(app)


def undo_workspace(app, _checked=False):
    """Undo the last recorded workspace operation."""
    if not getattr(app, "_undo_stack", None):
        app.show_toast("Nothing to undo.")
        return None
    snapshot = app._undo_stack.pop()
    app._redo_stack.append(
        app._workspace_snapshot(snapshot.get("label", "")))
    if len(app._redo_stack) > getattr(app, "UNDO_LIMIT", UNDO_LIMIT):
        app._redo_stack.pop(0)
    app._restore_workspace(snapshot)
    app._sync_undo_actions()
    _refresh_title(app)
    label = snapshot.get("label") or ""
    app._journal("undo", "undo", "Undo: %s" % (label or "operation"),
                 {"label": label})
    app.show_toast(("Undo: %s" % label) if label else "Undone.")
    return snapshot


def redo_workspace(app, _checked=False):
    """Redo the last undone workspace operation."""
    if not getattr(app, "_redo_stack", None):
        app.show_toast("Nothing to redo.")
        return None
    snapshot = app._redo_stack.pop()
    app._undo_stack.append(
        app._workspace_snapshot(snapshot.get("label", "")))
    if len(app._undo_stack) > getattr(app, "UNDO_LIMIT", UNDO_LIMIT):
        app._undo_stack.pop(0)
    app._restore_workspace(snapshot)
    app._sync_undo_actions()
    _refresh_title(app)
    label = snapshot.get("label") or ""
    app._journal("undo", "redo", "Redo: %s" % (label or "operation"),
                 {"label": label})
    app.show_toast(("Redo: %s" % label) if label else "Redone.")
    return snapshot
