"""Dataset switching, multi-selection extraction and comparison commands."""
from functools import partial
import os

import numpy as np

from . import normalization, pipeline, plot_actions, retained_ops
from .state import ratio_label, signal_scale
from .strings import ui_text


def locked(app, key):
    action = app._actions.get("action_view_switch_" + key)
    return action is not None and action.isChecked()


def capture_switch(app):
    """Capture actual displayed limits, including auto-scaled plots."""
    saved = {}
    if app.data.dataset is None:
        return saved
    if locked(app, "color"):
        levels = app.heat_panel.levels()
        saved["color"] = levels
        if (isinstance(levels, (tuple, list)) and len(levels) == 2
                and all(v is not None and np.isfinite(float(v)) for v in levels)
                and float(levels[0]) < float(levels[1])):
            store = getattr(app, "_last_color_range", None)
            if not isinstance(store, dict):
                store = {}
                app._last_color_range = store
            store[ratio_label(app)] = (float(levels[0]), float(levels[1]))
    if locked(app, "zoom"):
        saved["zoom"] = app.heat_panel.physical_limits()
    for key, panel in (("tr", app.tr_panel), ("bl", app.bl_panel)):
        if locked(app, key):
            saved[key] = panel.current_ylim()
    if locked(app, "avg") and app.is_avg_band_active():
        which = app._avg_band_state["which"]
        panel = getattr(app, which + "_panel")
        if panel.sync_avg_band_for_retain():
            saved["avg"] = (which, panel.avg_band_range())
    return saved


def restore_switch(app, saved):
    failed = []
    if "zoom" in saved and not app.heat_panel.restore_physical_limits(saved["zoom"]):
        failed.append("zoom")
    if "avg" in saved:
        which, (lo, hi) = saved["avg"]
        ds = app.data.dataset
        axis = np.asarray(ds.wavelengths if which == "bl" else ds.times)
        if (axis.min() <= lo <= hi <= axis.max() and
                np.any((axis >= lo) & (axis <= hi))):
            app._avg_band_state = {"which": which, "dataset": ds, "range": (lo, hi)}
            app._resync_avg_band()
        else:
            failed.append("avg")
    if failed:
        names = ", ".join(ui_text(app.lang, "switch_" + k) for k in failed)
        app.show_toast(ui_text(app.lang, "switch_unavailable").format(items=names))


def compare_maps(app, indices):
    if not 2 <= len(indices) <= 6:
        app.show_toast(ui_text(app.lang, "compare_count"))
        return
    from .dialogs.compare_maps import CompareMapsDialog

    datasets = [app.data.files[i] for i in indices]
    if len({getattr(ds, "ratio_label", "") for ds in datasets}) > 1:
        app.show_toast(ui_text(app.lang, "compare_units"))
        return
    dialog = CompareMapsDialog(app, datasets)
    app._polish_dialog(dialog)
    dialog.show()
    return dialog


def add_comparison_actions(app, menu, indices):
    lang = app.lang
    from .dialogs.power_series import open_power
    power = menu.addAction(ui_text(lang, "power_series"), partial(open_power, app, indices))
    power.setObjectName("action_ds_power_series")
    action = menu.addAction(ui_text(lang, "compare_maps"),
                            partial(compare_maps, app, indices))
    action.setObjectName("action_ds_compare_maps")
    action.setEnabled(len(indices) <= 6)
    action.setToolTip(ui_text(lang, "compare_count"))
    group = menu.addMenu(ui_text(lang, "overlay_group"))
    group.setObjectName("dataset_overlay_menu")
    wl, _ = app._current_selection_values()
    delay = app._current_crosshair_time()
    datasets = [app.data.files[i] for i in indices]
    def populate(submenu, average, normalize):
        for which, value in (("tr", wl), ("bl", delay)):
            key = "overlay_" + ("avg_" if average else "") + which
            title = ui_text(lang, key).format(value=f"{value:.7g}")
            act = submenu.addAction(title)
            act.setObjectName("action_ds_" + key + ("_normalized" if normalize else ""))
            act.triggered.connect(
                lambda _checked=False, w=which, v=value, label=title:
                _request_overlay(app, datasets, w, v, average, label, normalize))

    populate(group, False, False)
    populate(group, True, False)
    group.addSeparator()
    normalized = group.addMenu(ui_text(lang, "overlay_normalize"))
    populate(normalized, False, True)
    populate(normalized, True, True)


def _request_overlay(app, datasets, which, value, average, title, normalize):
    interval = None
    if average:
        source = "bl" if which == "tr" else "tr"
        if app.is_avg_band_active(source):
            bounds = app._avg_band_state["range"]
        else:
            axis_bounds, default_bounds = retained_ops._axis_bounds_and_initial_window(
                app, source, app.data.dataset)
            bounds = (retained_ops._saved_avg_range_if_valid(
                app, source, app.data.dataset, axis_bounds) or default_bounds)
        if not bounds:
            return
        interval = app._ask_range(title, bounds)
        if interval is None:
            return
    overlay(app, datasets, which, value, interval=interval, normalize=normalize)


def _extract(ds, which, value, interval):
    # Shared delay coordinates are essential for spectra from different chirp grids.
    axis = np.asarray(ds.wavelengths if which == "tr" else ds.times, dtype=float)
    unit = "nm" if which == "tr" else "ps"
    recipe = {"profile": which, "mode": "common"}
    if interval is None:
        if not axis.min() <= value <= axis.max():
            return None
        index = int(np.argmin(np.abs(axis - value)))
        actual = float(axis[index])
        recipe["index"] = index
        recipe["wavelength_nm" if which == "tr" else "time_ps"] = actual
        label = f"{actual:.7g} {unit}"
    else:
        lo, hi = sorted(interval)
        if not (axis.min() <= lo <= hi <= axis.max()
                and np.any((axis >= lo) & (axis <= hi))):
            return None
        recipe["range"] = [float(lo), float(hi)]
        label = f"{lo:.7g}–{hi:.7g} {unit}"
    x, y = pipeline.rebuild_curve(ds, recipe)
    stem = os.path.splitext(ds.name)[0] or ds.name
    return x.copy(), y.copy(), stem + " · " + label, recipe


def _gradient(index, count):
    stops = ((47, 104, 220), (11, 166, 151), (230, 147, 37), (206, 57, 99))
    pos = index * 3 / max(1, count - 1)
    i = min(2, int(pos))
    return "#" + "".join(f"{round(a + (b - a) * (pos - i)):02x}"
                         for a, b in zip(stops[i], stops[i + 1]))


def overlay(app, datasets, which, value, *, interval=None, normalize=False):
    kind = ratio_label(app)
    if any(getattr(ds, "ratio_label", "") != kind for ds in datasets):
        app.show_toast(ui_text(app.lang, "compare_units"))
        return 0
    rows, skipped = [], []
    for ds in datasets:
        row = _extract(ds, which, value, interval)
        if row is None or not np.any(np.isfinite(row[1])) or (
                normalize and normalization.peak_signed_value(
                    row[0], row[1] * signal_scale(app)) is None):
            skipped.append(ds.name)
        else:
            rows.append((ds, *row))
    if rows:
        app._push_undo("Overlay datasets")
        curves = app.retained.curves if which == "tr" else app.retained.spectra
        origins = getattr(app.retained, which + "_origins")
        labels = []
        for i, (ds, x, y, base, recipe) in enumerate(rows):
            label = app._unique_retained_label(which, base, ds)
            recipe.update(target=app._ensure_node_id(ds), color=_gradient(i, len(rows)))
            if kind:
                recipe["ratio_label"] = kind
            app.retained.recipes[which][label] = recipe
            curves.append((x, y, label))
            origins[label] = app._dataset_source_tip(ds)
            labels.append(label)
        app._journal("retain", "overlay", "Overlay datasets",
                     {"profile": which, "labels": labels, "skipped": skipped},
                     targets=[app._dataset_target(row[0]) for row in rows])
        if not normalize and not locked(app, which):
            setattr(app.ranges, "auto_lock_" + which, False)
            setattr(app.ranges, "lock_all_" + which, True)
        if normalize:
            plot_actions.apply_normalization_rule(
                app, which, normalization.MODE_PEAK_FULL,
                sign_mode=normalization.SIGN_PRESERVE, use_current_scope=False,
                existing_scope=normalization.SCOPE_ALL, push_undo=False)
        else:
            (app.redraw_tr if which == "tr" else app.redraw_bl)()
        app._update_window_title()
    message = ui_text(app.lang, "overlay_result").format(n=len(rows))
    if skipped:
        message += " · " + ui_text(app.lang, "overlay_skipped").format(
            names=", ".join(skipped))
    app.show_toast(message, duration=5000)
    return len(rows)
