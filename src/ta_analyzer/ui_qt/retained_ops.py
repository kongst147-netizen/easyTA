# -*- coding: utf-8 -*-
"""Retained curves, legend interactions, and live interval averaging controller."""
import math
import os

import numpy as np

from ..core import averages as averages_core
from . import normalization as normalization_mod
from . import pipeline as pipeline_helpers
from .plotting import (
    linlog_forward,
    linlog_inverse,
    normalize_time_scale,
    sanitize_linlog_threshold,
)
from .state import CURRENT_CURVE_KEY, ratio_label, signal_scale
from .strings import ui_text

EV_NM_FACTOR = 1239.84193


def dedupe_retained_labels(items):
    """Ensure retained curve labels in a collection are unique."""
    seen = set()
    result = []
    for x, y, label in items or ():
        base = str(label)
        unique = base
        index = 2
        while unique in seen:
            unique = "%s (%d)" % (base, index)
            index += 1
        seen.add(unique)
        result.append((x, y, unique))
    return result


def dataset_source_tip(dataset):
    """Return full file path or dataset name for legend tooltips."""
    if dataset is None:
        return ""
    path = getattr(dataset, "path", None)
    if path:
        return str(path)
    return str(getattr(dataset, "name", "") or "")


def dataset_tag(dataset):
    """Short dataset stem used to disambiguate duplicate retained curve labels."""
    name = str(getattr(dataset, "name", "") or "dataset")
    stem = os.path.splitext(name)[0] or name
    return stem if len(stem) <= 24 else stem[:23] + "\u2026"


def unique_retained_label(app, which, base, dataset):
    """Return a unique retained label, appending dataset tag/index only on collision."""
    curves = (app.retained.curves if which == "tr"
              else app.retained.spectra)
    existing = {str(label) for _x, _y, label in curves}
    if which == "bl":
        for step in app.pipeline:
            if step.get("op") != "normalize_spectrum":
                continue
            params = step.get("params")
            if isinstance(params, dict) and params.get("coordinate_unit") == "nm":
                factors = params.get("factors")
                if isinstance(factors, dict):
                    existing.update(factors)
    if str(base) not in existing:
        return str(base)
    candidate = "%s \u00b7 %s" % (base, dataset_tag(dataset))
    if candidate not in existing:
        return candidate
    index = 2
    while "%s (%d)" % (candidate, index) in existing:
        index += 1
    return "%s (%d)" % (candidate, index)


def _tr_source_dataset(app):
    getter = getattr(app, "_tr_view_dataset", None)
    ds = getter() if callable(getter) else None
    return ds or app.data.dataset


def current_curve_recipe(app, which):
    """Build extraction recipe dict for the current TR or BL curve."""
    if which == "tr":
        dataset = app._tr_view_dataset()
        index = app._tr_wl_index()
        mode = app.chirp_kinetics_mode
        coordinate = {"wavelength_nm": float(dataset.wavelengths[index])}
    else:
        dataset = app.data.dataset
        index = app.data.t_idx
        mode = app.view.heatmap_mode
        coordinate = {"time_ps": app._current_crosshair_time()}
    return {
        "profile": which, "target": app._ensure_node_id(dataset),
        "index": int(index), "mode": mode, "unit_scale": signal_scale(app),
        **({"ratio_label": ratio_label(app)} if ratio_label(app) else {}),
        **coordinate,
    }


def curve_recipe_with_factor(app, recipe):
    """Attach active normalization factor/reference to a curve recipe if active."""
    which = recipe["profile"]
    if not app._norm_active(which):
        return recipe
    if which == "bl":
        factor = app._spectrum_norm_factor()
    else:
        factor = app._curve_norm_factor("tr", None)
    if factor is None:
        return recipe
    state = app._norm_state(which)
    return {
        **recipe,
        "factor": float(factor),
        "normalization_reference": state.get("coordinate"),
        "normalization_mode": state.get("mode"),
        "normalization_sign": state.get("sign_mode"),
    }


def rebuild_retained_curves(app):
    """Rebuild retained curves from recorded extraction recipes."""
    nodes = {item.node_id: item for item in app.data.files}
    unavailable = []
    for which, curves in (("tr", app.retained.curves),
                          ("bl", app.retained.spectra)):
        recipes = app.retained.recipes[which]
        for index, (_x, _y, label) in enumerate(curves):
            recipe = recipes.get(label)
            if recipe is None:
                continue
            try:
                source = nodes[recipe["target"]]
                x, y = pipeline_helpers.rebuild_curve(source, recipe)
            except (IndexError, KeyError, TypeError, ValueError):
                unavailable.append(label)
            else:
                curves[index] = (x.copy(), y.copy(), label)
    return unavailable


def add_batch_curves(app, products):
    """Append batch average curves to the main-window retained plots."""
    products = [item for item in (products or []) if item is not None]
    if not products:
        return 0
    app._push_undo("Add Batch Averages")
    added = 0
    for product in products:
        try:
            x = np.asarray(product.get("x"), dtype=float).ravel()
            y = np.asarray(product.get("y"), dtype=float).ravel()
            kind = str(product.get("kind") or "kinetics")
            label = str(product.get("label") or "batch average")
            source = os.path.splitext(os.path.basename(
                str(product.get("source") or "")))[0]
            base = ("%s | %s" % (source, label)) if source else label
            origin = str(product.get("source") or "") or base
            if kind == "spectrum":
                unique = app._unique_retained_label("bl", base, None)
                app.retained.spectra.append((x.copy(), y.copy(), unique))
                app.retained.bl_origins[unique] = origin
            else:
                unique = app._unique_retained_label("tr", base, None)
                app.retained.curves.append((x.copy(), y.copy(), unique))
                app.retained.tr_origins[unique] = origin
            added += 1
        except (TypeError, ValueError):
            continue
    if added:
        app.redraw_tr()
        app.redraw_bl()
    return added


def retain_kinetics(app, _checked=False):
    """Retain the current TR kinetics curve into retained.curves."""
    dataset = app._tr_view_dataset()
    wl_idx = app._tr_wl_index()
    if dataset is None or wl_idx is None:
        return
    app._push_undo("Retain Kinetics")
    times = app._current_tr_times()
    values = app._current_tr_values() / signal_scale(app)
    wavelengths = np.asarray(dataset.wavelengths, dtype=float)
    label = app._unique_retained_label(
        "tr", "%.1f nm" % float(wavelengths[wl_idx]), dataset)
    app.retained.curves.append((times.copy(), values.copy(), label))
    app.retained.tr_origins[label] = app._dataset_source_tip(dataset)
    recipe = app._current_curve_recipe("tr")
    app.retained.recipes["tr"][label] = recipe
    app._register_norm_factor("tr", label, CURRENT_CURVE_KEY)
    app._record_data_selection("tr", "retained", label)
    app._journal("retain", "retain_kinetics",
                 "Retained kinetics %s" % label,
                 {"label": label,
                  "wavelength": float(wavelengths[wl_idx]),
                  "extraction": app._curve_recipe_with_factor(recipe),
                  "points": int(np.asarray(times).size)},
                 targets=[{"kind": "dataset",
                           "ref": str(getattr(dataset, "node_id", "") or ""),
                           "name": dataset.name}])
    app.redraw_tr()


def retain_spectrum(app, _checked=False):
    """Retain the current BL spectrum curve into retained.spectra."""
    if app.data.dataset is None:
        return
    app._push_undo("Retain Spectrum")
    wavelengths = np.asarray(app.data.dataset.wavelengths, dtype=float)
    values = app._current_bl_values()
    label = app._unique_retained_label(
        "bl", "%.2f ps" % app._current_crosshair_time(),
        app.data.dataset)
    app.retained.spectra.append(
        (wavelengths.copy(), values.copy(), label))
    app.retained.bl_origins[label] = app._dataset_source_tip(
        app.data.dataset)
    recipe = app._current_curve_recipe("bl")
    app.retained.recipes["bl"][label] = recipe
    app._register_norm_factor("bl", label, app._current_spectrum_key())
    app._record_data_selection("bl", "retained", label)
    app._journal("retain", "retain_spectrum",
                 "Retained spectrum %s" % label,
                 {"label": label,
                  "time": float(app._current_crosshair_time()),
                  "extraction": app._curve_recipe_with_factor(recipe),
                  "points": int(np.asarray(wavelengths).size)},
                 targets=[{"kind": "dataset",
                           "ref": str(getattr(app.data.dataset,
                                              "node_id", "") or ""),
                           "name": app.data.dataset.name}])
    app.redraw_bl()


def remove_current_kinetics(app):
    """Hide the current TR curve from the plot."""
    app._push_undo("Hide Current Kinetics")
    app.view.show_current_tr = False
    app.retained.tr_hidden.add(CURRENT_CURVE_KEY)
    if app.data.dataset is not None:
        app.redraw_tr()
    app._update_window_title()


def remove_current_spectrum(app):
    """Hide the current BL curve from the plot."""
    app._push_undo("Hide Current Spectrum")
    app.view.show_current_bl = False
    app.retained.bl_hidden.add(CURRENT_CURVE_KEY)
    if app.data.dataset is not None:
        app.redraw_bl()
    app._update_window_title()


def remove_last_retained_kinetics(app):
    """Remove the most recently retained kinetics curve."""
    if not app.retained.curves:
        return
    app._remove_retained_kinetics_at(
        -1, "Remove Last Retained Kinetics", "remove_last_kinetics")


def remove_retained_kinetics_at(app, index, undo_label, operation):
    """Remove one retained kinetics curve at ``index`` with undo/journal."""
    app._push_undo(undo_label)
    _times, _values, label = app.retained.curves.pop(index)
    app.retained.tr_origins.pop(str(label), None)
    app.retained.recipes["tr"].pop(str(label), None)
    app.retained.tr_selected.discard(label)
    app.retained.tr_hidden.discard(label)
    app._drop_norm_scale("tr", label)
    app._sync_recorded_norm_factors("tr")
    app._journal("retain", operation,
                 "Removed retained kinetics %s" % label,
                 {"label": label})
    if app.data.dataset is not None:
        app.redraw_tr()
    app._update_window_title()


def remove_last_retained_spectrum(app):
    """Remove the most recently retained spectrum curve."""
    if not app.retained.spectra:
        return
    app._remove_retained_spectrum_at(
        -1, "Remove Last Retained Spectrum", "remove_last_spectrum")


def remove_retained_spectrum_at(app, index, undo_label, operation):
    """Remove one retained spectrum curve at ``index`` with undo/journal."""
    app._push_undo(undo_label)
    _wavelengths, _values, label = app.retained.spectra.pop(index)
    app.retained.bl_origins.pop(str(label), None)
    app.retained.recipes["bl"].pop(str(label), None)
    app.retained.bl_selected.discard(label)
    app.retained.bl_hidden.discard(label)
    app._drop_norm_scale("bl", label)
    app._sync_recorded_norm_factors("bl")
    app._journal("retain", operation,
                 "Removed retained spectrum %s" % label,
                 {"label": label})
    if app.data.dataset is not None:
        app.redraw_bl()
    app._update_window_title()


def show_all_curves(app, _checked=False):
    """Restore visibility of current and all hidden retained curves."""
    app._push_undo("Show All Curves")
    app.view.show_current_tr = True
    app.view.show_current_bl = True
    app.retained.tr_hidden.clear()
    app.retained.bl_hidden.clear()
    if app.data.dataset is not None:
        app.redraw_tr()
        app.redraw_bl()
    app._update_window_title()


def clear_retained_kinetics(app, _checked=False):
    """Clear all retained kinetics curves."""
    count = len(app.retained.curves)
    old_labels = [str(lbl) for _t, _v, lbl in app.retained.curves]
    app._push_undo("Clear Retained Kinetics")
    app.retained.curves = []
    app.retained.tr_origins = {}
    app.retained.recipes["tr"].clear()
    app.retained.tr_selected.clear()
    app.retained.tr_hidden.clear()
    for lbl in old_labels:
        app._drop_norm_scale("tr", lbl)
    app._sync_recorded_norm_factors("tr")
    if count:
        app._journal("retain", "clear_kinetics",
                     "Cleared %d retained kinetics" % count,
                     {"count": count})
    if app.data.dataset is not None:
        app.redraw_tr()
    app._update_window_title()


def clear_retained_spectra(app, _checked=False):
    """Clear all retained spectrum curves."""
    count = len(app.retained.spectra)
    app._push_undo("Clear Retained Spectra")
    for _wavelengths, _values, label in app.retained.spectra:
        app._drop_norm_scale("bl", label)
    app._sync_recorded_norm_factors("bl")
    app.retained.spectra = []
    app.retained.bl_origins = {}
    app.retained.recipes["bl"].clear()
    app.retained.bl_selected.clear()
    app.retained.bl_hidden.clear()
    if count:
        app._journal("retain", "clear_spectra",
                     "Cleared %d retained spectra" % count,
                     {"count": count})
    if app.data.dataset is not None:
        app.redraw_bl()
    app._update_window_title()


def remove_selected_retained_curves(app, which):
    """Batch remove legend-selected retained curves (supports undo)."""
    kinetics = which == "tr"
    selected_set = (app.retained.tr_selected if kinetics
                    else app.retained.bl_selected)
    targets = set(selected_set) - {CURRENT_CURVE_KEY}
    if not targets:
        return 0
    curves = app.retained.curves if kinetics else app.retained.spectra
    matched = [str(lbl) for _x, _y, lbl in curves if str(lbl) in targets]
    if not matched:
        return 0
    profile = "Kinetics" if kinetics else "Spectrum"
    app._push_undo("Remove Selected Retained %s" % profile)
    remaining = []
    removed_labels = []
    for item in curves:
        lbl = str(item[2])
        if lbl in targets:
            removed_labels.append(lbl)
            if kinetics:
                app.retained.tr_origins.pop(lbl, None)
                app.retained.recipes["tr"].pop(lbl, None)
                app.retained.tr_selected.discard(lbl)
                app.retained.tr_hidden.discard(lbl)
                app._drop_norm_scale("tr", lbl)
            else:
                app.retained.bl_origins.pop(lbl, None)
                app.retained.recipes["bl"].pop(lbl, None)
                app.retained.bl_selected.discard(lbl)
                app.retained.bl_hidden.discard(lbl)
                app._drop_norm_scale("bl", lbl)
        else:
            remaining.append(item)
    if kinetics:
        app.retained.curves = remaining
        app._sync_recorded_norm_factors("tr")
        if app.data.dataset is not None:
            app.redraw_tr()
    else:
        app.retained.spectra = remaining
        app._sync_recorded_norm_factors("bl")
        if app.data.dataset is not None:
            app.redraw_bl()
    for lbl in removed_labels:
        app._journal(
            "retain",
            "remove_" + ("kinetics" if kinetics else "spectrum"),
            "Removed retained %s %s" % (profile.lower(), lbl),
            {"label": lbl},
        )
    app._update_window_title()
    app.show_toast(ui_text(app.lang, "toast_removed_retained_curves").format(
        n=len(removed_labels)))
    return len(removed_labels)


def average_kinetics(app):
    """Activate interactive wavelength-band averaging on BL and focus From input."""
    if app.data.dataset is None:
        app.show_toast(ui_text(getattr(app, "lang", "EN"), "open_csv_first"))
        return None
    return start_avg_band(app, "bl", focus_input=True)


def average_kinetics_range(app, lo, hi):
    """Compute and retain wavelength-averaged kinetics over [lo, hi] nm."""
    if app.data.dataset is None:
        return None
    dataset = app.data.dataset
    try:
        product = averages_core.average_dataset_kinetics(dataset, lo, hi)
    except ValueError as exc:
        app.show_toast(str(exc))
        return None
    label = app._unique_retained_label("tr", product["label"], dataset)
    _remember_avg_range(app, "bl", lo, hi)
    app._push_undo("Average Wavelength Kinetics")
    app.retained.curves.append(
        (product["x"].copy(), product["y"].copy(), label))
    app.retained.tr_origins[label] = app._dataset_source_tip(dataset)
    recipe = {"profile": "tr", "target": app._ensure_node_id(dataset),
              "range": [float(lo), float(hi)]}
    if ratio_label(app):
        recipe["ratio_label"] = ratio_label(app)
    app.retained.recipes["tr"][label] = recipe
    app._record_view_op("select_kinetics", {
        "wavelength_min": float(lo), "wavelength_max": float(hi),
        "points": int(product["points"]), "curve": label,
        "source": "averaged",
        "target": getattr(dataset, "node_id", None),
    }, coalesce=False)
    app._journal("average", "average_kinetics",
                 "Average kinetics %s" % label,
                 {"wavelength_min": float(lo),
                  "wavelength_max": float(hi),
                  "points": int(product["points"]),
                  "curve": label,
                  "extraction": recipe,
                  "target": getattr(dataset, "node_id", None)},
                 targets=[{"kind": "dataset",
                           "ref": str(getattr(dataset, "node_id", "") or ""),
                           "name": dataset.name}])
    app.redraw_tr()
    return label


def average_spectrum(app):
    """Activate interactive time-band averaging on TR and focus From input."""
    if _tr_source_dataset(app) is None:
        app.show_toast(ui_text(getattr(app, "lang", "EN"), "open_csv_first"))
        return None
    return start_avg_band(app, "tr", focus_input=True)


def average_spectrum_range(app, lo, hi):
    """Compute and retain time-averaged spectrum over [lo, hi] ps."""
    dataset = _tr_source_dataset(app)
    if dataset is None:
        return None
    try:
        product = averages_core.average_dataset_spectrum(dataset, lo, hi)
    except ValueError as exc:
        app.show_toast(str(exc))
        return None
    label = app._unique_retained_label("bl", product["label"], dataset)
    _remember_avg_range(app, "tr", lo, hi)
    app._push_undo("Average Time Spectrum")
    app.retained.spectra.append(
        (product["x"].copy(), product["y"].copy(), label))
    app.retained.bl_origins[label] = app._dataset_source_tip(dataset)
    recipe = {"profile": "bl", "target": app._ensure_node_id(dataset),
              "range": [float(lo), float(hi)]}
    if ratio_label(app):
        recipe["ratio_label"] = ratio_label(app)
    app.retained.recipes["bl"][label] = recipe
    app._record_view_op("select_spectrum", {
        "time_min": float(lo), "time_max": float(hi),
        "points": int(product["points"]), "curve": label,
        "source": "averaged",
        "target": getattr(dataset, "node_id", None),
    }, coalesce=False)
    app._journal("average", "average_spectrum",
                 "Average spectrum %s" % label,
                 {"time_min": float(lo), "time_max": float(hi),
                  "points": int(product["points"]), "curve": label,
                  "extraction": recipe,
                  "target": getattr(dataset, "node_id", None)},
                 targets=[{"kind": "dataset",
                           "ref": str(getattr(dataset, "node_id", "") or ""),
                           "name": dataset.name}])
    app.redraw_bl()
    return label


def current_curve_hidden(app, which):
    """Return True if the current curve on ``which`` is hidden via legend."""
    hidden = (app.retained.tr_hidden if which == "tr"
              else app.retained.bl_hidden)
    label = (app._current_tr_label() if which == "tr"
             else app._current_bl_label())
    return CURRENT_CURVE_KEY in hidden or str(label) in hidden


def legend_export_label(app, which, key):
    """Map legend entry key to its export label."""
    if str(key) == CURRENT_CURVE_KEY:
        return (app._current_tr_label() if which == "tr"
                else app._current_bl_label())
    return str(key)


def on_legend_hidden(app, which, label, hidden):
    """Toggle curve visibility from legend checkbox."""
    hidden_set = (app.retained.tr_hidden if which == "tr"
                  else app.retained.bl_hidden)
    key_str = str(label)
    is_hidden = bool(hidden)
    if is_hidden:
        hidden_set.add(key_str)
    else:
        hidden_set.discard(key_str)
    if key_str == CURRENT_CURVE_KEY:
        if which == "tr":
            app.view.show_current_tr = not is_hidden
        else:
            app.view.show_current_bl = not is_hidden
    if which == "tr":
        app.redraw_tr()
    else:
        app.redraw_bl()
    if key_str == CURRENT_CURVE_KEY:
        sync = getattr(app, "_sync_toolbars", None)
        if callable(sync):
            sync()
        app._update_window_title()


def on_legend_selected(app, which, label, selected):
    """Toggle curve highlight selection from legend row click."""
    selected_set = (app.retained.tr_selected if which == "tr"
                    else app.retained.bl_selected)
    if selected:
        selected_set.add(str(label))
    else:
        selected_set.discard(str(label))
    if which == "tr":
        app.redraw_tr()
    else:
        app.redraw_bl()


def record_curve_pick(app, which, label, source="exported"):
    """Record a view selection step when a legend curve is picked/exported."""
    if (label == CURRENT_CURVE_KEY
            or (which == "tr" and label == app._current_tr_label())):
        return app._record_data_selection(
            which, source, app._legend_export_label(which, label))
    return app._record_view_op(
        "select_kinetics" if which == "tr" else "select_spectrum",
        {"curve": str(label), "source": source,
         "target": getattr(app.data.dataset, "node_id", None)},
        coalesce=False)


def show_current_kinetics_menu(app, key, global_pos):
    """Show context menu for the current kinetics legend row."""
    from PySide6 import QtWidgets

    menu = QtWidgets.QMenu(app)
    menu.setObjectName("current_kinetics_menu")
    fit = menu.addAction(ui_text(app.lang, "fit_this_curve"))
    fit.setEnabled(app.view.show_current_tr and not app._current_curve_hidden("tr"))
    if menu.exec_(global_pos) is fit:
        app.open_kinetics_fit_dialog(curve_key=key)
    menu.deleteLater()


def show_retained_curve_menu(app, which, label, global_pos):
    """Show context menu for a retained curve legend row."""
    from PySide6 import QtWidgets

    kinetics = which == "tr"
    profile = "kinetics" if kinetics else "spectrum"
    profile_display = ui_text(
        app.lang, "diff_card_kin" if kinetics else "diff_card_spec")
    menu = QtWidgets.QMenu(app)
    menu.setObjectName("retained_%s_menu" % profile)
    fit_action = None
    if kinetics:
        fit_action = menu.addAction(ui_text(app.lang, "fit_this_curve"))
        fit_action.setEnabled(label not in app.retained.tr_hidden)
    copy_action = menu.addAction(ui_text(app.lang, "ctx_copy_curve"))
    remove_action = menu.addAction(ui_text(app.lang, "ctx_remove_curve"))
    chosen = menu.exec_(global_pos)
    menu.deleteLater()
    if kinetics and chosen is fit_action:
        app.open_kinetics_fit_dialog(curve_key=label)
    elif chosen is copy_action:
        copy = (app._copy_retained_kinetics if kinetics
                else app._copy_retained_spectrum)
        if copy(label):
            app.show_toast(ui_text(app.lang, "toast_copied_curve").format(
                profile=profile if app.lang == "EN" else profile_display,
                label=label))
    elif chosen is remove_action:
        curves = app.retained.curves if kinetics else app.retained.spectra
        remove = (app._remove_retained_kinetics_at if kinetics
                  else app._remove_retained_spectrum_at)
        for index, (_x, _values, name) in enumerate(curves):
            if str(name) == label:
                remove(index, "Remove Retained " + profile.capitalize(),
                       "remove_" + profile)
                app.show_toast(ui_text(app.lang, "toast_removed_curve").format(
                    profile=profile if app.lang == "EN" else profile_display,
                    label=label))
                break


def copy_retained_kinetics(app, label):
    """Copy a single retained kinetics curve as TSV to clipboard."""
    for rt, ry, rlabel in app.retained.curves:
        if str(rlabel) == str(label):
            values = app._apply_tr_norm(
                np.asarray(ry).ravel() * signal_scale(app), rt, rlabel)
            text = app._make_tsv(["time_ps", str(rlabel)], [rt, values])
            app._set_clipboard(text)
            return text
    return ""


def export_kinetics_by_label(app, label):
    """Copy a retained or current kinetics curve to clipboard and log selection."""
    if app.data.dataset is None:
        return ""
    app._push_undo("Export Kinetics")
    app._record_curve_pick("tr", label)
    text = app._copy_retained_kinetics(label)
    if text:
        return text
    if str(label) == app._current_tr_label():
        t = app._current_tr_times()
        y = app._apply_tr_norm(app._current_tr_values(), t)
        text = app._make_tsv(["time_ps", "current"], [t, y])
        app._set_clipboard(text)
        return text
    return ""


def copy_retained_spectrum(app, label):
    """Copy a single retained spectrum curve as TSV to clipboard."""
    for rwl, ry, rlabel in app.retained.spectra:
        if str(rlabel) == str(label):
            values = app._apply_bl_norm(
                np.asarray(ry).ravel() * signal_scale(app), label=rlabel)
            text = app._make_tsv(["wavelength_nm", str(rlabel)],
                                 [rwl, values])
            app._set_clipboard(text)
            return text
    return ""


def export_spectrum_by_label(app, key):
    """Copy a retained or current spectrum curve to clipboard and log selection."""
    if app.data.dataset is None:
        return ""
    app._push_undo("Export Spectrum")
    app._record_curve_pick("bl", key)
    if key != CURRENT_CURVE_KEY:
        return app._copy_retained_spectrum(key)
    wavelengths = np.asarray(app.data.dataset.wavelengths, dtype=float)
    y = app._apply_bl_norm(app._current_bl_values() * signal_scale(app))
    text = app._make_tsv(["wavelength_nm", "current"], [wavelengths, y])
    app._set_clipboard(text)
    return text


# --------------------------------------------------------------------------- #
# Topic 3: Interactive Dragged Shaded Band for Live Interval Averaging
# --------------------------------------------------------------------------- #
def _remember_avg_range(app, which, lo, hi):
    """Remember the latest physical averaging interval chosen on ``which``."""
    try:
        pair = tuple(sorted((float(lo), float(hi))))
    except (TypeError, ValueError):
        return
    if not all(np.isfinite(pair)):
        return
    store = getattr(app, "_last_avg_range", None)
    if not isinstance(store, dict):
        store = {}
        app._last_avg_range = store
    store[which] = pair


def _saved_avg_range_if_valid(app, which, source_ds, bounds):
    """Return the remembered [lo, hi] interval if it fits ``source_ds``."""
    store = getattr(app, "_last_avg_range", None)
    saved = store.get(which) if isinstance(store, dict) else None
    if not saved or len(saved) != 2 or not bounds or len(bounds) != 2 or source_ds is None:
        return None
    try:
        lo, hi = sorted((float(saved[0]), float(saved[1])))
        data_lo, data_hi = float(bounds[0]), float(bounds[1])
    except (TypeError, ValueError):
        return None
    if not (np.isfinite(lo) and np.isfinite(hi) and np.isfinite(data_lo) and np.isfinite(data_hi)):
        return None
    tr_scale = normalize_time_scale(getattr(app.view, "tr_scale", "linear"))
    if which == "tr" and tr_scale == "log" and lo <= 0.0:
        return None
    if not (data_lo <= lo <= hi <= data_hi):
        return None
    axis = np.asarray(source_ds.wavelengths if which == "bl" else source_ds.times, dtype=float)
    if not np.any(np.isfinite(axis) & (axis >= lo) & (axis <= hi)):
        return None
    return (lo, hi)


def is_avg_band_active(app, which=None):
    """Return True if an interactive averaging band is active (optionally for ``which``)."""
    state = getattr(app, "_avg_band_state", None)
    if not isinstance(state, dict):
        return False
    active_which = state.get("which")
    if active_which not in ("bl", "tr"):
        return False
    if which is not None:
        return active_which == which
    return True


def _axis_bounds_and_initial_window(app, which, source_ds):
    """Compute valid physical bounds and initial [lo, hi] window for ``which``."""
    tr_scale = normalize_time_scale(getattr(app.view, "tr_scale", "linear"))
    is_log = (which == "tr" and tr_scale == "log")
    is_linlog = (which == "tr" and tr_scale == "linlog")
    raw_axis = np.asarray(
        source_ds.wavelengths if which == "bl" else source_ds.times,
        dtype=float)
    if is_log:
        valid = raw_axis[np.isfinite(raw_axis) & (raw_axis > 0)]
    else:
        valid = raw_axis[np.isfinite(raw_axis)]
    if valid.size == 0:
        return None, None
    data_lo = float(np.min(valid))
    data_hi = float(np.max(valid))
    bounds = (data_lo, data_hi)

    panel = getattr(app, "%s_panel" % which, None)
    vis = panel.current_xlim() if (panel is not None and hasattr(panel, "current_xlim")) else None

    if which == "bl":
        idx = getattr(app.data, "wl_idx", None)
        center = (float(raw_axis[int(idx)])
                  if idx is not None and 0 <= int(idx) < raw_axis.size else None)
    else:
        idx_fn = getattr(app, "_tr_t_index", None)
        idx = idx_fn() if callable(idx_fn) else getattr(app.data, "tr_t_idx", None)
        if idx is None and source_ds is app.data.dataset:
            idx = getattr(app.data, "t_idx", None)
        center = (float(raw_axis[int(idx)])
                  if idx is not None and 0 <= int(idx) < raw_axis.size else None)

    if is_log or is_linlog:
        t_lin = sanitize_linlog_threshold(
            getattr(app.view, "linlog_threshold_ps", 1.0), 1.0)
        if is_log:
            p_data_lo, p_data_hi = math.log10(data_lo), math.log10(data_hi)
            c_plot = (math.log10(center)
                      if center is not None and np.isfinite(center) and center > 0
                      else None)
        else:
            p_ends = linlog_forward([data_lo, data_hi], t_lin)
            p_data_lo, p_data_hi = float(p_ends[0]), float(p_ends[1])
            c_plot = (float(linlog_forward([center], t_lin)[0])
                      if center is not None and np.isfinite(center) else None)
        if vis is not None and len(vis) == 2 and all(np.isfinite(vis)):
            vp_lo = max(p_data_lo, min(float(vis[0]), float(vis[1])))
            vp_hi = min(p_data_hi, max(float(vis[0]), float(vis[1])))
        else:
            vp_lo, vp_hi = p_data_lo, p_data_hi
        if vp_hi <= vp_lo:
            vp_lo, vp_hi = p_data_lo, p_data_hi
        p_span = vp_hi - vp_lo
        p_half = 0.10 * p_span
        if c_plot is not None and vp_lo <= c_plot <= vp_hi:
            p_lo = max(p_data_lo, c_plot - p_half)
            p_hi = min(p_data_hi, c_plot + p_half)
        else:
            p_lo = vp_lo + 0.40 * p_span
            p_hi = vp_lo + 0.60 * p_span
        if p_hi < p_lo:
            p_lo, p_hi = p_hi, p_lo
        if is_log:
            lo = max(data_lo, min(data_hi, 10.0 ** p_lo))
            hi = max(data_lo, min(data_hi, 10.0 ** p_hi))
        else:
            inv_pair = linlog_inverse([p_lo, p_hi], t_lin)
            lo = max(data_lo, min(data_hi, float(inv_pair[0])))
            hi = max(data_lo, min(data_hi, float(inv_pair[1])))
        return bounds, (min(lo, hi), max(lo, hi))

    if vis is not None and len(vis) == 2 and all(np.isfinite(vis)):
        v_lo = max(data_lo, min(float(vis[0]), float(vis[1])))
        v_hi = min(data_hi, max(float(vis[0]), float(vis[1])))
    else:
        v_lo, v_hi = data_lo, data_hi
    if v_hi <= v_lo:
        v_lo, v_hi = data_lo, data_hi
    span = v_hi - v_lo
    half = 0.10 * span
    if center is not None and np.isfinite(center) and v_lo <= center <= v_hi:
        lo = max(data_lo, center - half)
        hi = min(data_hi, center + half)
    else:
        lo = v_lo + 0.40 * span
        hi = v_lo + 0.60 * span
    if hi < lo:
        lo, hi = hi, lo
    return bounds, (float(lo), float(hi))


def _format_avg_info(app, which, source_ds, lo, hi, points):
    lang = getattr(app, "lang", "EN")
    pts_str = ui_text(lang, "avg_pill_pts").format(n=int(points))
    tip = dataset_source_tip(source_ds)
    if which == "bl":
        wl_mode = str(getattr(app.view, "wl_mode", "nm")).lower()
        if wl_mode == "ev" and lo > 0.0 and hi > 0.0:
            e_lo = EV_NM_FACTOR / float(hi)
            e_hi = EV_NM_FACTOR / float(lo)
            return ("nm (%.3f\u2013%.3f eV) %s" % (e_lo, e_hi, pts_str), tip)
        return ("nm %s" % pts_str, tip)
    info = "ps %s" % pts_str
    if source_ds is not None and source_ds is not app.data.dataset:
        name = str(getattr(source_ds, "name", "") or "")
        stem = os.path.splitext(name)[0] or name
        if len(stem) > 16:
            stem = stem[:15] + "\u2026"
        if stem:
            info = "%s \u00b7 %s" % (info, stem)
    return (info, tip)


def toggle_avg_band(app, which):
    """Toggle interactive averaging band on ``which`` ('bl' or 'tr')."""
    if is_avg_band_active(app, which):
        cancel_avg_band(app)
        return False
    return start_avg_band(app, which, focus_input=False)


def start_avg_band(app, which, focus_input=False):
    """Activate interactive interval averaging band on ``which`` ('bl' or 'tr')."""
    if which not in ("bl", "tr"):
        return False
    source_ds = app.data.dataset if which == "bl" else _tr_source_dataset(app)
    panel = getattr(app, "%s_panel" % which, None)
    if source_ds is None:
        if panel is not None and hasattr(panel, "set_tool_state"):
            panel.set_tool_state("avg", False)
        app.show_toast(ui_text(getattr(app, "lang", "EN"), "open_csv_first"))
        return False

    if is_avg_band_active(app) and not is_avg_band_active(app, which):
        cancel_avg_band(app)

    # Disarm Box zoom on this panel if armed
    box_attr = "bl_box_zoom" if which == "bl" else "tr_box_zoom"
    if getattr(app, box_attr, False) or (
            panel is not None and hasattr(panel, "is_box_zoom") and panel.is_box_zoom()):
        setattr(app, box_attr, False)
        if panel is not None and hasattr(panel, "set_box_zoom"):
            panel.set_box_zoom(False)
        if panel is not None and hasattr(panel, "set_tool_state"):
            panel.set_tool_state("box", False)

    bounds, initial = _axis_bounds_and_initial_window(app, which, source_ds)
    if bounds is None or initial is None:
        if panel is not None and hasattr(panel, "set_tool_state"):
            panel.set_tool_state("avg", False)
        if which == "tr" and str(getattr(app.view, "tr_scale", "linear")) == "log":
            app.show_toast(ui_text(getattr(app, "lang", "EN"), "avg_no_pos_times"))
        return False

    reused = _saved_avg_range_if_valid(app, which, source_ds, bounds)
    lo, hi = reused if reused is not None else initial
    if panel is not None and hasattr(panel, "start_avg_band"):
        ok = panel.start_avg_band(lo, hi, bounds=bounds, focus_input=focus_input)
        if not ok:
            if which == "tr" and str(getattr(app.view, "tr_scale", "linear")) == "log":
                app.show_toast(ui_text(getattr(app, "lang", "EN"), "avg_no_pos_times"))
            return False

    app._avg_band_state = {
        "which": which,
        "range": (float(lo), float(hi)),
        "dataset": source_ds,
    }
    on_avg_band_changed(app, which, lo, hi)
    sync = getattr(app, "_sync_toolbars", None)
    if callable(sync):
        sync()
    return True


def on_avg_band_changed(app, which, lo, hi):
    """Recompute cross-panel preview curve, heat guides, and pill info for [lo, hi]."""
    if not is_avg_band_active(app, which):
        return
    source_ds = app.data.dataset if which == "bl" else _tr_source_dataset(app)
    if source_ds is None:
        cancel_avg_band(app)
        return
    lo, hi = sorted((float(lo), float(hi)))
    _remember_avg_range(app, which, lo, hi)
    app._avg_band_state["range"] = (lo, hi)
    app._avg_band_state["dataset"] = source_ds

    source_panel = getattr(app, "%s_panel" % which, None)
    target_panel = getattr(app, "tr_panel" if which == "bl" else "bl_panel", None)
    heat = getattr(app, "heat_panel", None)
    if heat is not None and hasattr(heat, "set_avg_band"):
        heat.set_avg_band("wl" if which == "bl" else "t", lo, hi)

    try:
        if which == "bl":
            product = averages_core.average_dataset_kinetics(source_ds, lo, hi)
        else:
            product = averages_core.average_dataset_spectrum(source_ds, lo, hi)
    except ValueError:
        if target_panel is not None and hasattr(target_panel, "clear_avg_preview"):
            target_panel.clear_avg_preview()
        info, tip = _format_avg_info(app, which, source_ds, lo, hi, 0)
        if source_panel is not None and hasattr(source_panel, "set_avg_pill_status"):
            source_panel.set_avg_pill_status(info, valid=False, tooltip=tip)
        return

    if target_panel is not None and hasattr(target_panel, "set_avg_preview"):
        target_which = "tr" if which == "bl" else "bl"
        norm_state = (app._norm_state(target_which)
                      if hasattr(app, "_norm_state") else None)
        if (normalization_mod.is_active(norm_state)
                and norm_state.get("live", False)
                and norm_state.get("scope") == normalization_mod.SCOPE_ALL):
            raw_disp = (np.asarray(product["y"], dtype=float)
                        * float(signal_scale(app)))
            scaled_y, _factor = normalization_mod.apply_curve(
                norm_state, raw_disp, product["x"],
                "__avg_preview__", signal_scale(app))
            target_panel.set_avg_preview(
                product["x"], scaled_y, app.state, y_is_display=True)
        else:
            target_panel.set_avg_preview(product["x"], product["y"], app.state)
    info, tip = _format_avg_info(app, which, source_ds, lo, hi, int(product["points"]))
    if source_panel is not None and hasattr(source_panel, "set_avg_pill_status"):
        source_panel.set_avg_pill_status(info, valid=True, tooltip=tip)


def retain_avg_band(app):
    """Flush pending user edits or region moves and retain the active interval curve."""
    if not is_avg_band_active(app):
        return None
    which = app._avg_band_state["which"]
    source_panel = getattr(app, "%s_panel" % which, None)
    if source_panel is not None and hasattr(source_panel, "sync_avg_band_for_retain"):
        if not source_panel.sync_avg_band_for_retain():
            return None
    elif source_panel is not None and hasattr(source_panel, "commit_avg_inputs"):
        if not source_panel.commit_avg_inputs():
            return None
    bounds_pair = (
        source_panel.avg_band_range()
        if (source_panel is not None and hasattr(source_panel, "avg_band_range"))
        else None
    ) or app._avg_band_state.get("range")
    if not bounds_pair or len(bounds_pair) != 2:
        return None
    lo, hi = sorted((float(bounds_pair[0]), float(bounds_pair[1])))
    if which == "bl":
        label = app.average_kinetics_range(lo, hi)
    else:
        label = app.average_spectrum_range(lo, hi)
    if label:
        app.show_toast(
            ui_text(getattr(app, "lang", "EN"), "avg_retained_toast").format(
                label=label))
    return label


def cancel_avg_band(app):
    """Dismiss the active averaging band, pill, preview curve, and heat guides."""
    app._avg_band_state = None
    for name in ("bl_panel", "tr_panel"):
        panel = getattr(app, name, None)
        if panel is None:
            continue
        if hasattr(panel, "stop_avg_band"):
            panel.stop_avg_band()
        if hasattr(panel, "clear_avg_preview"):
            panel.clear_avg_preview()
    heat = getattr(app, "heat_panel", None)
    if heat is not None and hasattr(heat, "clear_avg_band"):
        heat.clear_avg_band()
    sync = getattr(app, "_sync_toolbars", None)
    if callable(sync):
        sync()


def resync_avg_band(app):
    """Resynchronize active averaging band/preview/guides after view or theme changes."""
    if not is_avg_band_active(app):
        return False
    which = app._avg_band_state["which"]
    source_ds = app.data.dataset if which == "bl" else _tr_source_dataset(app)
    if source_ds is None:
        cancel_avg_band(app)
        return False
    bounds, initial = _axis_bounds_and_initial_window(app, which, source_ds)
    if bounds is None or initial is None:
        if which == "tr" and str(getattr(app.view, "tr_scale", "linear")) == "log":
            app.show_toast(ui_text(getattr(app, "lang", "EN"), "avg_no_pos_times"))
        cancel_avg_band(app)
        return False
    b_lo, b_hi = bounds
    cur = app._avg_band_state.get("range") or initial
    lo, hi = sorted((float(cur[0]), float(cur[1])))
    if hi < b_lo or lo > b_hi:
        lo, hi = initial
    else:
        lo = max(b_lo, min(b_hi, lo))
        hi = max(b_lo, min(b_hi, hi))
        if lo > hi:
            lo, hi = hi, lo
    panel = getattr(app, "%s_panel" % which, None)
    if panel is not None and hasattr(panel, "start_avg_band"):
        panel.start_avg_band(lo, hi, bounds=bounds, focus_input=False)
    on_avg_band_changed(app, which, lo, hi)
    return True
