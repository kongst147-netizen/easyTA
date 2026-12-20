# -*- coding: utf-8 -*-
"""Single-curve kinetics fit, global kinetics fit, and peak-tracking controller."""
import numpy as np

from ..core.global_kinetics import input_matrix_sha256, reconstruct_global_fit
from ..core.kernel import VIEW_OPS, json_safe
from ..core.kinetics import default_tail_range
from . import pipeline as pipeline_helpers
from .state import CURRENT_CURVE_KEY, compatible_curves, ratio_label, signal_scale
from .strings import ui_text


def _signal_label(unit_scale):
    return "mOD" if float(unit_scale) == 1000.0 else "ΔA"


def visible_kinetics_fit_curves(app):
    """Yield the actual plot samples and the provenance of each visible curve."""
    dataset = app._tr_view_dataset()
    if dataset is None:
        return
    index = app._tr_wl_index()
    if (index is not None and app.view.show_current_tr
            and not app._current_curve_hidden("tr")):
        label = app._current_tr_label()
        recipe = app._current_curve_recipe("tr")
        indiv_fn = getattr(app, "_individual_times_available_for", None)
        has_indiv = (indiv_fn(dataset) if callable(indiv_fn)
                     else getattr(dataset, "chirp_individual_times", None) is not None)
        if not has_indiv:
            recipe["mode"] = "common"
        times, values = pipeline_helpers.curve_slice(
            dataset, "tr", index, recipe["mode"])
        yield CURRENT_CURVE_KEY, label, times, values, recipe
    for times, values, label in compatible_curves(app, "tr"):
        if label not in app.retained.tr_hidden:
            recipe = app.retained.recipes["tr"].get(label) or {}
            yield label, label, times, values, recipe


def fit_processing_steps(app, node):
    """Return ordered non-view ancestor pipeline steps for ``node``."""
    ancestors = {node} if node else set()
    processing = []
    for step in reversed(app.pipeline):
        if step.get("id") in ancestors and step.get("op") not in VIEW_OPS:
            processing.append(step)
            ancestors.update(step.get("inputs") or ())
    return list(reversed(processing))


def kinetics_fit_candidates(app, curve_key):
    """Build candidate curve payloads for the single-curve kinetics fit dialog."""
    curves = list(app._visible_kinetics_fit_curves())
    if curve_key is not None:
        preferred = [curve for curve in curves if curve[0] == curve_key]
    else:
        selected = app.retained.tr_selected
        preferred = [curve for curve in curves if curve[0] in selected or
                     (curve[0] == CURRENT_CURVE_KEY and curve[1] in selected)]
    preferred_keys = {curve[0] for curve in preferred}
    curves = preferred + [curve for curve in curves if curve[0] not in preferred_keys]
    plot_range = app.tr_panel.plot_item.viewRange()[0]
    from .plotting import plot_to_data_y

    visible_lo, visible_hi = plot_to_data_y(
        plot_range, app.view.tr_scale,
        linlog_threshold_ps=getattr(app.view, "linlog_threshold_ps", 1.0))
    nodes = {getattr(dataset, "node_id", None): dataset for dataset in app.data.files}
    candidates = []
    for key, label, times, values, recipe in curves:
        times = np.asarray(times, dtype=float)
        finite = times[np.isfinite(times)]
        if not finite.size:
            continue
        factor = app._curve_norm_factor(
            "tr", None if key == CURRENT_CURVE_KEY else label)
        scale = float(signal_scale(app))
        values = np.asarray(values, dtype=float) * scale
        if factor is not None:
            values = values * factor
        lo = max(float(visible_lo), float(finite.min()))
        hi = min(float(visible_hi), float(finite.max()))
        default_bounds = default_tail_range(times, values, bounds=(visible_lo, visible_hi))
        if default_bounds is not None:
            lo, hi = default_bounds
        node = recipe.get("target")
        dataset = nodes.get(node)
        kind = "current" if key == CURRENT_CURVE_KEY else "retained"
        if "range" in recipe:
            kind = "average"
        source = {
            "label": label, "legend_key": key, "kind": kind, "node": node,
            "dataset": getattr(dataset, "name", ""),
            "origin": app.retained.tr_origins.get(label)
            if kind != "current" else app._dataset_source_tip(dataset),
            "extraction": recipe, "chirp_mode": (
                "common" if kind == "average" else recipe.get("mode")),
            "time_unit": "ps", "unit_scale": scale,
            "signal_unit": "a.u." if factor is not None else (ratio_label(app) or _signal_label(scale)),
            "normalized": factor is not None,
            "normalization_factor": 1.0 if factor is None else factor,
            "normalization_reference_ps": app.kinetics_norm.get("coordinate")
            if factor is not None else None,
            "normalization_mode": app.kinetics_norm.get("mode")
            if factor is not None else None,
            "normalization_sign": app.kinetics_norm.get("sign_mode")
            if factor is not None else None,
            "processing": app._fit_processing_steps(node),
        }
        candidates.append({
            "label": label, "source": json_safe(source),
            "times": np.where(np.isfinite(times), times, np.nan),
            "values": np.where(np.isfinite(values), values, np.nan),
            "range_ps": (lo, hi),
        })
    return candidates


def kinetics_fit_overlay(app, record, curves):
    """Match a saved single-curve fit record to a currently plotted curve."""
    source = record["source"]
    key = source.get("legend_key")
    if key not in curves:
        return None
    label, times, values, recipe = curves[key]
    if source.get("node") != recipe.get("target"):
        return None
    extraction = source.get("extraction") or {}
    for field in ("index", "range", "mode", "factor"):
        if extraction.get(field) != recipe.get(field):
            return None
    times = np.asarray(times, dtype=float)
    values = np.asarray(values, dtype=float)
    scale = signal_scale(app) * app._curve_norm_scale(
        "tr", None, None, None if key == CURRENT_CURVE_KEY else label)
    try:
        saved_scale = (float(source["unit_scale"])
                       * float(source["normalization_factor"]))
        saved_times = np.asarray(record["input"]["times"], dtype=float)
        saved_values = np.asarray(record["input"]["values"], dtype=float)
        result = record["result"]
        predicted = np.asarray(result["predicted"], dtype=float)
        mask = np.asarray(result["mask"], dtype=bool)
    except (KeyError, TypeError, ValueError):
        return None
    if (not np.isfinite(saved_scale) or not saved_scale
            or not (times.shape == values.shape == saved_times.shape
                    == saved_values.shape == predicted.shape == mask.shape)
            or not np.array_equal(np.where(np.isfinite(times), times, np.nan),
                                 saved_times, equal_nan=True)
            or not np.allclose(
                np.where(np.isfinite(values), values, np.nan),
                saved_values / saved_scale, rtol=1e-12, atol=0, equal_nan=True)):
        return None
    return times, np.where(mask, predicted * (scale / saved_scale), np.nan), label


def active_kinetics_fit_overlays(app):
    """Build active fit overlay (times, y, label) tuples shared by screen & export."""
    active = [record for record in app.state.kinetics_fits if record.get("overlay")]
    if not active:
        return []
    curves = {key: rest for key, *rest in app._visible_kinetics_fit_curves()}
    return [item for record in active
            if (item := app._kinetics_fit_overlay(record, curves)) is not None]


def render_kinetics_fit_overlays(app, colors):
    """Render active single-curve fit overlays onto the kinetics panel."""
    overlays = app._active_kinetics_fit_overlays()
    app.tr_panel.render_fit_overlays(overlays, app.state, colors)


def kinetics_fit_history(app):
    """Return single-curve fit records annotated with current overlay availability."""
    if not app.state.kinetics_fits:
        return []
    curves = {key: rest for key, *rest in app._visible_kinetics_fit_curves()}
    return [{**record, "source": {**record["source"], "overlay_available":
             app._kinetics_fit_overlay(record, curves) is not None}}
            for record in app.state.kinetics_fits]


def sync_kinetics_fit_history(app):
    """Push updated fit history records into an open KineticsFitDialog."""
    if app._kinetics_fit_dialog is not None:
        app._kinetics_fit_dialog.set_records(app._kinetics_fit_history())


def kinetics_fit_enabled(app):
    """Return True when single-curve kinetics fitting has curves or saved fits."""
    return (bool(app.state.kinetics_fits)
            or (app.data.dataset is not None and (
                (app.view.show_current_tr and not app._current_curve_hidden("tr"))
                or any(label not in app.retained.tr_hidden
                       for _, _, label in compatible_curves(app, "tr")))))


def sync_kinetics_fit_actions(app):
    """Enable/disable single-curve kinetics fit triggers."""
    enabled = app._kinetics_fit_enabled()
    app.tr_panel.fit_button.setEnabled(enabled)
    app._kinetics_fit_action.setEnabled(enabled)


def open_kinetics_fit_dialog(app, _checked=False, *, curve_key=None, candidate=None):
    """Open or focus the modeless KineticsFitDialog (including Peak Tracking bridge)."""
    dialog = app._kinetics_fit_dialog
    if dialog is None:
        candidates = app._kinetics_fit_candidates(curve_key)
        records = app._kinetics_fit_history()
        if not candidates and not records and candidate is None:
            return None
        from PySide6 import QtCore
        from .dialogs.kinetics_fit import KineticsFitDialog

        dialog = KineticsFitDialog(
            app, candidates, lang=app.lang, theme=app._plot_spec(), records=records)
        app._kinetics_fit_dialog = dialog
        dialog.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        dialog.finished.connect(lambda _result: app._forget_kinetics_fit_dialog(dialog))
        dialog.records_added.connect(app._add_kinetics_fits)
        dialog.remove_requested.connect(app._remove_kinetics_fit)
        dialog.overlay_requested.connect(app._toggle_kinetics_fit_overlay)
        if candidate is not None:
            dialog.select_candidate(candidate)
    elif candidate is not None:
        dialog.select_candidate(candidate)
    elif curve_key is not None:
        candidates = app._kinetics_fit_candidates(curve_key)
        if candidates and candidates[0]["source"]["legend_key"] == curve_key:
            dialog.select_candidate(candidates[0])
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    return dialog


def forget_kinetics_fit_dialog(app, dialog):
    """Clear the cached KineticsFitDialog reference when closed."""
    if app._kinetics_fit_dialog is dialog:
        app._kinetics_fit_dialog = None


def close_kinetics_fit_dialog(app):
    """Cancel any running fit and close an open KineticsFitDialog."""
    dialog = app._kinetics_fit_dialog
    if dialog is not None:
        app._forget_kinetics_fit_dialog(dialog)
        dialog.cancel_fit()
        dialog.close()


def add_kinetics_fits(app, records):
    """Prepend saved single-curve kinetics fit records with undo support."""
    saved = json_safe(records)
    for record in saved:
        record["source"].pop("overlay_available", None)
    app._push_undo(ui_text(app.lang, "fit_save"))
    app.state.kinetics_fits = saved + app.state.kinetics_fits
    app._sync_kinetics_fit_actions()
    app._sync_kinetics_fit_history()
    app._update_window_title()


def remove_kinetics_fit(app, key):
    """Remove a saved single-curve kinetics fit record by id."""
    previous = app.state.kinetics_fits
    remaining = [record for record in previous if record["id"] != key]
    if len(remaining) == len(previous):
        return
    app._push_undo(ui_text(app.lang, "fit_remove"))
    app.state.kinetics_fits = remaining
    app._render_kinetics_fit_overlays(app._plot_spec())
    app._sync_kinetics_fit_actions()
    app._sync_kinetics_fit_history()
    app._update_window_title()


def toggle_kinetics_fit_overlay(app, record):
    """Toggle main-plot overlay visibility for one saved single-curve fit."""
    records = app.state.kinetics_fits
    existing = next((item for item in records if item["id"] == record["id"]), None)
    if existing is None:
        return
    if not existing.get("overlay"):
        curves = {key: rest for key, *rest in app._visible_kinetics_fit_curves()}
        if app._kinetics_fit_overlay(existing, curves) is None:
            app.show_toast(ui_text(app.lang, "fit_overlay_unavailable"))
            return
    app._push_undo(ui_text(app.lang, "fit_overlay"))
    updated = {**existing, "overlay": not existing.get("overlay")}
    app.state.kinetics_fits = [updated if item is existing else item for item in records]
    app._render_kinetics_fit_overlays(app._plot_spec())
    app._sync_kinetics_fit_history()
    app._update_window_title()


def read_kinetics_fit_records(records):
    """Accept versioned project entries whose saved curves share one sample axis."""
    if not isinstance(records, list):
        return []
    accepted = {}
    for record in records:
        if (not isinstance(record, dict) or record.get("version") != 1
                or not isinstance(record.get("id"), str) or not record["id"]
                or not all(isinstance(record.get(key), dict)
                           for key in ("source", "input", "settings", "result"))):
            continue
        source, settings = record["source"], record["settings"]
        if (not isinstance(settings.get("components"), int)
                or settings["components"] not in (1, 2, 3)
                or not isinstance(source.get("legend_key"), str)
                or not isinstance(source.get("extraction"), dict)
                or not isinstance(source.get("node"), (str, type(None)))
                or not isinstance(record.get("comparison_id"), (str, type(None)))
                or not isinstance(record.get("batch_fit_id"), (str, type(None)))):
            continue
        raw, result = record["input"], record["result"]
        try:
            times = np.asarray(raw["times"], dtype=float)
            aligned = [raw["values"], result["predicted"], result["residuals"],
                       result["mask"], *result["components"]]
            parameters = result["parameters"]
            if (times.ndim != 1 or not times.size
                    or any(np.asarray(array, dtype=float).shape != times.shape
                           for array in aligned)
                    or not all(isinstance(p, dict) and "name" in p and "value" in p
                               for p in parameters)):
                continue
        except (KeyError, TypeError, ValueError):
            continue
        accepted.setdefault(record["id"], record)
    return list(accepted.values())


def global_kinetics_fit_enabled(app):
    """Return True when global kinetics fitting has an active dataset or saved fits."""
    return app.data.dataset is not None or bool(app.state.global_kinetics_fits)


def global_kinetics_fit_source(app):
    """Freeze the active dataset and visible heatmap bounds for GlobalKineticsFitDialog."""
    dataset = app.data.dataset
    if dataset is None:
        return None
    node = app._ensure_node_id(dataset)
    name = str(dataset.name)
    processing = app._fit_processing_steps(node)
    interpolations = {
        "cubic" if (step.get("params") or {}).get("output_mode") == "high_order"
        else "linear" for step in processing if step.get("op") == "chirp_correct"
    }
    times = np.asarray(dataset.times, dtype=float)
    wavelengths = np.asarray(dataset.wavelengths, dtype=float)

    def visible_samples(axis, limits):
        lo, hi = sorted(limits)
        visible = axis[((axis >= lo) | np.isclose(axis, lo, rtol=1e-12, atol=0.0))
                       & ((axis <= hi) | np.isclose(axis, hi, rtol=1e-12, atol=0.0))]
        return (float(visible.min()), float(visible.max())) if visible.size else None

    return {
        "times": times, "wavelengths": wavelengths,
        "values": np.asarray(dataset.data, dtype=float),
        "range_ps": visible_samples(times, app.heat_panel.visible_time_limits()),
        "range_nm": visible_samples(wavelengths, app.heat_panel.view_box.viewRange()[0]),
        "source": json_safe({
            "label": name, "dataset": name, "node": node,
            "origin": app._dataset_source_tip(dataset), "processing": processing,
            "chirp_mode": "common",
            "chirp_interpolation": (next(iter(interpolations)) if len(interpolations) == 1
                                    else "mixed" if interpolations else None),
            "heatmap_mode": "individual" if app.heat_panel.uses_individual_grid() else "common",
            "time_unit": "ps", "wavelength_unit": "nm",
            "signal_unit": ratio_label(app) or _signal_label(1.0), "unit_scale": 1.0, "normalized": False,
        }),
    }


def open_global_kinetics_fit_dialog(app, _checked=False):
    """Open or focus the modeless GlobalKineticsFitDialog."""
    if not app._global_kinetics_fit_enabled():
        return None
    dataset = app.data.dataset
    if app._global_kinetics_fit_dataset is not dataset:
        app._close_global_kinetics_fit_dialog()
    dialog = app._global_kinetics_fit_dialog
    if dialog is None:
        from .dialogs.global_kinetics_fit import GlobalKineticsFitDialog

        dialog = GlobalKineticsFitDialog(
            app, app._global_kinetics_fit_source(), lang=app.lang,
            theme=app._plot_spec(), records=app.state.global_kinetics_fits)
        app._global_kinetics_fit_dialog = dialog
        app._global_kinetics_fit_dataset = dataset
        dialog.finished.connect(lambda _result: app._forget_global_kinetics_fit_dialog(dialog))
        dialog.records_added.connect(app._add_global_kinetics_fits)
        dialog.record_deleted.connect(app._remove_global_kinetics_fit)
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    return dialog


def forget_global_kinetics_fit_dialog(app, dialog):
    """Clear cached GlobalKineticsFitDialog and bound dataset references."""
    if app._global_kinetics_fit_dialog is dialog:
        app._global_kinetics_fit_dialog = None
        app._global_kinetics_fit_dataset = None


def close_global_kinetics_fit_dialog(app):
    """Close an open GlobalKineticsFitDialog if present."""
    dialog = app._global_kinetics_fit_dialog
    if dialog is not None:
        app._forget_global_kinetics_fit_dialog(dialog)
        dialog.close()


def sync_global_kinetics_fit(app):
    """Sync global fit menu action state and push records to any open dialog."""
    app._global_kinetics_fit_action.setEnabled(app._global_kinetics_fit_enabled())
    if app._global_kinetics_fit_dialog is not None:
        app._global_kinetics_fit_dialog.set_records(app.state.global_kinetics_fits)


def add_global_kinetics_fits(app, records):
    """Save validated global kinetics fit records with undo support."""
    saved = app._read_global_kinetics_fit_records(records)
    if saved:
        app._push_undo(ui_text(app.lang, "global_fit_save"))
        saved_ids = {record["id"] for record in saved}
        app.state.global_kinetics_fits = saved + [
            record for record in app.state.global_kinetics_fits if record["id"] not in saved_ids]
        app._sync_global_kinetics_fit()
        app._update_window_title()


def remove_global_kinetics_fit(app, key):
    """Delete a saved global kinetics fit record by id."""
    previous = app.state.global_kinetics_fits
    remaining = [record for record in previous if record["id"] != key]
    if len(remaining) != len(previous):
        app._push_undo(ui_text(app.lang, "global_fit_remove"))
        app.state.global_kinetics_fits = remaining
        app._sync_global_kinetics_fit()
        app._update_window_title()


def read_global_kinetics_fit_records(records, global_fit_inputs=None, node_map=None):
    """Accept v1 and v2 global fits, reconstructing v2 arrays losslessly."""
    if not isinstance(records, list):
        return []
    inputs_pool = global_fit_inputs if isinstance(global_fit_inputs, dict) else {}
    nodes = node_map if isinstance(node_map, dict) else {}
    accepted = {}
    for record in records:
        if (not isinstance(record, dict)
                or record.get("version") not in (1, 2)
                or not isinstance(record.get("id"), str) or not record["id"]
                or not all(isinstance(record.get(key), dict)
                           for key in ("source", "settings", "result"))):
            continue
        version = record["version"]
        if version == 1 and not isinstance(record.get("input"), dict):
            continue
        source, settings, result = (record[k] for k in ("source", "settings", "result"))
        count = settings.get("components")
        warnings = result.get("warnings", [])
        if (type(count) is not int or count not in (1, 2, 3)
                or not isinstance(source.get("node"), (str, type(None)))
                or not isinstance(record.get("comparison_id"), (str, type(None)))
                or not isinstance(result.get("converged"), bool)
                or not all(isinstance(result.get(key), int) and result[key] >= 0
                           for key in ("n_points", "n_free"))
                or not isinstance(warnings, (list, tuple))
                or not all(isinstance(warning, str) for warning in warnings)):
            continue
        try:
            ranges = {key: list(map(float, settings[key])) for key in ("range_ps", "range_nm")}
            exclusions = {key: [list(map(float, pair)) for pair in settings.get(key, ())]
                          for key in ("exclude_ps", "exclude_nm")}
            spans = [*ranges.values(), *exclusions["exclude_ps"], *exclusions["exclude_nm"]]
            if any(len(pair) != 2 or not np.isfinite(pair).all() for pair in spans):
                continue

            if version == 1:
                raw = record["input"]
                times, wavelengths = (np.asarray(raw[key], dtype=float)
                                      for key in ("times", "wavelengths"))
                if any(axis.ndim != 1 or not axis.size or not np.isfinite(axis).all()
                       for axis in (times, wavelengths)):
                    continue
                shape = (wavelengths.size, times.size)
                values, predicted, residuals = (
                    np.asarray(matrix, dtype=float)
                    for matrix in (raw["values"], result["predicted"], result["residuals"])
                )
                if any(matrix.shape != shape for matrix in (values, predicted, residuals)):
                    continue
                mask = np.asarray(result["mask"])
                if mask.shape != shape or mask.dtype.kind != "b":
                    continue
            else:
                times = wavelengths = values = None
                input_ref = record.get("input_ref")
                if isinstance(input_ref, dict) and input_ref.get("kind") == "node":
                    ds = nodes.get(input_ref.get("node"))
                    if ds is not None:
                        ds_t = np.asarray(ds.times, dtype=float)
                        ds_w = np.asarray(ds.wavelengths, dtype=float)
                        ds_v = np.asarray(ds.data, dtype=float)
                        t_lo, t_hi = ranges["range_ps"]
                        w_lo, w_hi = ranges["range_nm"]
                        t_sel = (ds_t >= t_lo) & (ds_t <= t_hi)
                        w_sel = (ds_w >= w_lo) & (ds_w <= w_hi)
                        if t_sel.any() and w_sel.any():
                            cand_t = ds_t[t_sel]
                            cand_w = ds_w[w_sel]
                            cand_v = ds_v[np.ix_(w_sel, t_sel)]
                            exp_sha = input_ref.get("sha256")
                            if not exp_sha or input_matrix_sha256(cand_t, cand_w, cand_v) == exp_sha:
                                times, wavelengths, values = cand_t, cand_w, cand_v
                if times is None and isinstance(record.get("input_id"), str):
                    entry = inputs_pool.get(record["input_id"])
                    if isinstance(entry, dict):
                        cand_t = np.asarray(entry.get("times"), dtype=float)
                        cand_w = np.asarray(entry.get("wavelengths"), dtype=float)
                        cand_v = np.asarray(entry.get("values"), dtype=float)
                        if (cand_t.ndim == 1 and cand_w.ndim == 1
                                and cand_t.size and cand_w.size
                                and np.isfinite(cand_t).all() and np.isfinite(cand_w).all()
                                and cand_v.shape == (cand_w.size, cand_t.size)):
                            exp_sha = entry.get("sha256")
                            if not exp_sha or input_matrix_sha256(cand_t, cand_w, cand_v) == exp_sha:
                                times, wavelengths, values = cand_t, cand_w, cand_v
                if times is None and isinstance(record.get("input"), dict):
                    raw = record["input"]
                    cand_t = np.asarray(raw.get("times"), dtype=float)
                    cand_w = np.asarray(raw.get("wavelengths"), dtype=float)
                    cand_v = np.asarray(raw.get("values"), dtype=float)
                    if (cand_t.ndim == 1 and cand_w.ndim == 1
                            and cand_t.size and cand_w.size
                            and np.isfinite(cand_t).all() and np.isfinite(cand_w).all()
                            and cand_v.shape == (cand_w.size, cand_t.size)):
                        times, wavelengths, values = cand_t, cand_w, cand_v
                if times is None:
                    continue
                shape = (wavelengths.size, times.size)

            dads = np.asarray(result["dads"], dtype=float)
            if dads.shape != (count, wavelengths.size):
                continue
            offset = result.get("background_spectrum")
            offset = None if offset is None else np.asarray(offset, dtype=float)
            if offset is not None and offset.shape != wavelengths.shape:
                continue
            weights = settings.get("weights")
            weights = None if weights is None else np.asarray(weights, dtype=float)
            if weights is not None and weights.shape != shape:
                continue
            parameters = result["parameters"]
            if not all(isinstance(p, dict) and isinstance(p.get("name"), str) for p in parameters):
                continue
            parameters = [{**p, "value": float(p["value"]),
                           "stderr": None if p.get("stderr") is None else float(p["stderr"])}
                          for p in parameters]
            if (not all(np.isfinite(p["value"]) for p in parameters)
                    or sum(p["name"].startswith("tau") for p in parameters) != count):
                continue
            scores = {key: None if result.get(key) is None else float(result[key])
                      for key in ("rmse", "aic", "bic")}
            if version == 2:
                reconstructed = reconstruct_global_fit(
                    times, wavelengths, values,
                    {**settings, **ranges, **exclusions},
                    {**result, "dads": dads, "background_spectrum": offset, "parameters": parameters},
                )
                predicted = reconstructed["predicted"]
                residuals = reconstructed["residuals"]
                mask = reconstructed["mask"]
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if record["id"] not in accepted:
            matrix_results = {"predicted": predicted, "residuals": residuals,
                              "mask": mask, "dads": dads, "background_spectrum": offset}
            accepted[record["id"]] = {
                "version": 1, "id": record["id"], "source": json_safe(source),
                "input": {"times": times, "wavelengths": wavelengths, "values": values},
                "settings": {**json_safe({k: v for k, v in settings.items() if k != "weights"}),
                             **ranges, **exclusions, "weights": weights},
                "result": {**json_safe({k: v for k, v in result.items() if k not in matrix_results}),
                           **json_safe(scores), "parameters": json_safe(parameters),
                           **matrix_results},
                **({"comparison_id": record["comparison_id"]} if record.get("comparison_id") else {}),
            }
    return list(accepted.values())


def peak_tracking_enabled(app):
    """Return True when a dataset is active for dynamic peak tracking."""
    return app.data.dataset is not None


def peak_tracking_source(app):
    """Build the source snapshot dict consumed by PeakTrackingDialog."""
    dataset = app.data.dataset
    if dataset is None:
        return None
    node = app._ensure_node_id(dataset)
    processing = app._fit_processing_steps(node)
    return {
        "times": np.asarray(dataset.times, dtype=float),
        "wavelengths": np.asarray(dataset.wavelengths, dtype=float),
        "values": np.asarray(dataset.data, dtype=float),
        "unit_scale": float(signal_scale(app)),
        "signal_unit": ratio_label(app) or _signal_label(signal_scale(app)),
        "wl_mode": str(app.view.wl_mode or "nm"),
        "cmap_name": str(app.view.cmap_name or "RdBu_r"),
        "time_scale": str(app.view.heatmap_time_scale or "linear"),
        "linlog_threshold_ps": float(getattr(app.view, "linlog_threshold_ps", 1.0)),
        "source": json_safe({
            "label": str(dataset.name),
            "dataset": str(dataset.name),
            "node": node,
            "origin": app._dataset_source_tip(dataset),
            "processing": processing,
        }),
    }


def open_peak_tracking_dialog(app, _checked=False):
    """Open or focus the modeless PeakTrackingDialog for the current dataset."""
    if not app._peak_tracking_enabled():
        return None
    dialog = app._peak_tracking_dialog
    source = app._peak_tracking_source()
    if dialog is None:
        from .dialogs.peak_tracking import PeakTrackingDialog

        dialog = PeakTrackingDialog(
            app, source, lang=app.lang, theme=app._plot_spec())
        app._peak_tracking_dialog = dialog
        dialog.finished.connect(
            lambda _result: app._forget_peak_tracking_dialog(dialog))
    else:
        dialog.set_source(source, preserve_range=True)
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    return dialog


def forget_peak_tracking_dialog(app, dialog):
    """Clear the cached PeakTrackingDialog reference when closed."""
    if app._peak_tracking_dialog is dialog:
        app._peak_tracking_dialog = None


def close_peak_tracking_dialog(app):
    """Close an open PeakTrackingDialog if present."""
    dialog = app._peak_tracking_dialog
    if dialog is not None:
        app._forget_peak_tracking_dialog(dialog)
        dialog.close()


def sync_peak_tracking_dialog(app):
    """Sync the peak-tracking menu action and live dialog with workspace state."""
    action = getattr(app, "_peak_tracking_action", None)
    if action is not None:
        action.setEnabled(app._peak_tracking_enabled())
    dialog = app._peak_tracking_dialog
    if dialog is None:
        return
    if app.data.dataset is None:
        app._close_peak_tracking_dialog()
        return
    source = app._peak_tracking_source()
    sig = (
        (source.get("source") or {}).get("node"),
        (source.get("source") or {}).get("dataset"),
        source.get("unit_scale"),
        source.get("cmap_name"),
        source.get("wl_mode"),
        source.get("time_scale"),
        source.get("linlog_threshold_ps"),
    )
    if getattr(dialog, "_app_sync_sig", None) != sig:
        dialog._app_sync_sig = sig
        dialog.set_source(source, preserve_range=True)
