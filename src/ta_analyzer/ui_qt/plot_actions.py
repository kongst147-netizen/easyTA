# -*- coding: utf-8 -*-
"""Plot normalization, TSV clipboard copy, plot context menus, and processing dialog launchers."""
import numpy as np

from ..core.kernel import (
    CHIRP_HIGH_ORDER_DEFAULTS,
    VIEW_OPS,
    chirp_correct_common,
    chirp_correct_high_order,
    chirp_t0_curve,
    json_safe,
)
from . import normalization as normalization_mod
from .plotting import plot_to_data_y
from .state import CURRENT_CURVE_KEY
from .strings import ui_text


def norm_state(app, which):
    """Return active normalization state dict for 'tr' or 'bl'."""
    return app.kinetics_norm if which == "tr" else app.spectrum_norm


def norm_active(app, which):
    """Return True when normalization is active on 'tr' or 'bl'."""
    return normalization_mod.is_active(app._norm_state(which))


def norm_reference_text(app, which):
    """Format the reference coordinate label for active normalization."""
    state = app._norm_state(which)
    return state.get("label") or str(state.get("coordinate"))


def normalization_time(app):
    """Return finite delay time (ps) at the current TR marker, or None."""
    times = app._current_tr_times()
    index = app._tr_t_index()
    if index is not None and 0 <= index < times.size:
        coordinate = float(times[index])
        if np.isfinite(coordinate):
            return coordinate
    return None


def normalization_wavelength(app):
    """Return finite wavelength (nm) at the current BL marker, or None."""
    dataset, index = app.data.dataset, app.data.wl_idx
    if dataset is not None and index is not None:
        if 0 <= index < len(dataset.wavelengths):
            coordinate = float(dataset.wavelengths[index])
            if np.isfinite(coordinate):
                return coordinate
    return None


def individual_times_available_for(dataset):
    """Return True if ``dataset`` provides per-wavelength chirp-corrected times."""
    return (dataset is not None
            and getattr(dataset, "chirp_individual_times", None) is not None)


def individual_times_available(app):
    """Return True if the active dataset has per-wavelength chirp times."""
    return app._individual_times_available_for(app.data.dataset)


def curve_norm_scale(app, which, y, x, label):
    """Return frozen normalization multiplier for one curve (1.0 when unnormalized)."""
    factor = app._curve_norm_factor(which, label)
    return 1.0 if factor is None else factor


def curve_norm_factor(app, which, label):
    """Look up stored normalization scale factor for ``which`` and ``label``."""
    state = app._norm_state(which)
    if not normalization_mod.is_active(state):
        return None
    unit_scale = app.view.unit_scale
    keys = []
    if which == "tr":
        current_label = (None if app.data.dataset is None
                         else app._current_tr_label())
        if label is None or (current_label is not None
                             and str(label) == str(current_label)):
            keys.append(CURRENT_CURVE_KEY)
    if label is not None:
        keys.append(str(label))
    keys.append("__unnamed__")
    for key in keys:
        scale = normalization_mod.factor_for(state, key, unit_scale)
        if scale is not None:
            return float(scale)
    return None


def apply_tr_norm(app, y, t=None, label=None):
    """Apply active kinetics normalization multiplier to ``y``."""
    if t is None:
        t = app._current_tr_times()
    y = np.asarray(y, dtype=float)
    if not app._norm_active("tr"):
        return y
    if label is None and app.data.dataset is not None:
        label = app._current_tr_label()
    return y * app._curve_norm_scale("tr", y, t, label)


def current_spectrum_key(app):
    """Return canonical key identifying the active spectrum trace."""
    return normalization_mod.current_spectrum_key(
        app.data.dataset, app.data.t_idx, app.view.heatmap_mode)


def spectrum_norm_factor(app, label=None):
    """Look up active spectrum normalization factor for ``label`` or current."""
    if not app._norm_active("bl"):
        return None
    key = app._current_spectrum_key() if label is None else str(label)
    return normalization_mod.factor_for(
        app.spectrum_norm, key, app.view.unit_scale)


def apply_bl_norm(app, y, label=None):
    """Apply active spectrum normalization multiplier to ``y``."""
    y = np.asarray(y, dtype=float)
    factor = app._spectrum_norm_factor(label)
    return y if factor is None else y * factor


def normalize_targets(app, which):
    """Return [(key, axis, values), ...] targets for normalization."""
    if which == "tr":
        selected, hidden = app.retained.tr_selected, app.retained.tr_hidden
        retained = app.retained.curves
        current_visible = app.view.show_current_tr
        current_selected = app._current_tr_label() in selected
    else:
        selected, hidden = app.retained.bl_selected, app.retained.bl_hidden
        retained = app.retained.spectra
        current_visible = app.view.show_current_bl
        current_selected = False
    targets = []
    if (current_visible and not app._current_curve_hidden(which)
            and (not selected or CURRENT_CURVE_KEY in selected
                 or current_selected)):
        if which == "tr":
            axis = app._current_tr_times()
            values = app._current_tr_values()
        else:
            axis = app.data.dataset.wavelengths
            values = app._current_bl_values() * app.view.unit_scale
        targets.append((CURRENT_CURVE_KEY, axis, values))
    for axis, values, label in retained:
        key = str(label)
        if key not in hidden and (not selected or key in selected):
            targets.append((key, axis, np.asarray(values, dtype=float)
                            * app.view.unit_scale))
    return targets


def freeze_kinetics_view(app):
    """Freeze current TR X/Y limits and disable auto-locks during normalization."""
    xlim, ylim = app.tr_panel.plot_item.viewRange()
    time_limits = app._tr_xlim()
    if app.tr_panel._map_range(time_limits, app.state) != tuple(xlim):
        time_limits = tuple(float(v) for v in plot_to_data_y(
            xlim, app.view.tr_scale,
            linlog_threshold_ps=getattr(app.view, "linlog_threshold_ps", 1.0)))
    app.ranges.tr_xlim = time_limits
    app.ranges.auto_x_tr = False
    app.ranges.lock_all_x_tr = False
    app.ranges.tr_ylim = tuple(float(v) for v in ylim)
    app.ranges.auto_lock_tr = False
    app.ranges.lock_all_tr = False


def normalize_kinetics_at_selection(app):
    """Normalize selected/visible kinetics curves to 1 at current delay time."""
    app._normalize_profile_at_selection("tr")


def normalize_spectrum_at_selection(app):
    """Normalize selected/visible spectra to 1 at current wavelength."""
    app._normalize_profile_at_selection("bl")


def freeze_spectrum_view(app):
    """Freeze current BL X/Y limits and disable auto-locks during normalization."""
    xlim, ylim = app.bl_panel.plot_item.viewRange()
    app.ranges.bl_xlim = tuple(xlim)
    app.ranges.bl_ylim = tuple(ylim)
    app.ranges.auto_x_bl = app.ranges.lock_all_x_bl = False
    app.ranges.auto_lock_bl = app.ranges.lock_all_bl = False


def normalize_profile_at_selection(app, which):
    """Normalize target kinetics or spectrum curves at the selected coordinate."""
    if app.data.dataset is None:
        return
    kinetics = which == "tr"
    coordinate = (app._normalization_time() if kinetics
                  else app._normalization_wavelength())
    if coordinate is None:
        return
    targets = app._normalize_targets(which)
    if not targets:
        return
    profile = "Kinetics" if kinetics else "Spectrum"
    label = ("%.4g ps" if kinetics else "%.6g nm") % coordinate
    current_label = (app._current_tr_label() if kinetics
                     else app._current_bl_label())
    unit_scale = float(app.view.unit_scale)
    factors = {}
    skipped = []
    for key, axis, values in targets:
        factor = normalization_mod.sample_factor(values, axis, coordinate)
        if factor is None:
            skipped.append("Current (%s)" % current_label
                           if key == CURRENT_CURVE_KEY else str(key))
            continue
        factors[key] = factor
    if not factors:
        app._show_normalization_skips(
            which, "No curves were normalized at %s." % label, skipped)
        return
    app._push_undo("Normalize " + profile)
    if kinetics:
        target = app._ensure_node_id(app._tr_view_dataset())
        app._freeze_kinetics_view()
        app.kinetics_norm = normalization_mod.make_time_state(
            coordinate, label, factors, unit_scale)
    else:
        target = app._ensure_node_id(app.data.dataset)
        app._freeze_spectrum_view()
        if CURRENT_CURVE_KEY in factors:
            factors[app._current_spectrum_key()] = factors.pop(CURRENT_CURVE_KEY)
        app.spectrum_norm = normalization_mod.make_time_state(
            coordinate, label, factors, unit_scale)
    params = {"mode": normalization_mod.MODE_TIME,
              "coordinate": coordinate,
              "reference_label": label,
              "curve": current_label,
              "factors": dict(factors),
              "unit_scale": unit_scale,
              "target": target}
    if not kinetics:
        params["coordinate_unit"] = "nm"
    op = "normalize_" + profile.lower()
    app._record_view_op(op, params)
    app._journal("view", op, "Normalized " + profile.lower(), params=params,
                 targets=[app._dataset_target(
                     app._tr_view_dataset() if kinetics else app.data.dataset)])
    if kinetics:
        app.redraw_tr()
    else:
        app.redraw_bl()
    summary = "%s: %d curve(s) set to 1 at %s." % (profile, len(factors), label)
    panel = app.tr_panel if kinetics else app.bl_panel
    ylo, yhi = panel.plot_item.viewRange()[1]
    if not ylo <= 1.0 <= yhi:
        summary += " Click Y All to see y = 1."
    if skipped:
        app._show_normalization_skips(which, summary, skipped)
    app._resync_avg_band()
    app.show_toast(summary, duration=4200)


def show_normalization_skips(app, which, summary, skipped):
    """Display an informative dialog listing curves skipped during normalization."""
    from PySide6 import QtWidgets

    message = QtWidgets.QMessageBox(app)
    message.setIcon(QtWidgets.QMessageBox.Information)
    profile, axis = ("Kinetics", "time") if which == "tr" else ("Spectrum", "wavelength")
    message.setWindowTitle("Normalize " + profile)
    message.setText(summary)
    message.setInformativeText(
        "%d curve(s) skipped because the reference %s is outside "
        "their range or the value is missing or zero." % (len(skipped), axis))
    message.setDetailedText("\n".join(skipped))
    message.exec_()


def clear_kinetics_normalization(app):
    """Clear active kinetics normalization."""
    app._clear_norm_action("tr")


def clear_spectrum_normalization(app):
    """Clear active spectrum normalization."""
    app._clear_norm_action("bl")


def clear_norm_action(app, which):
    """Clear normalization state for 'tr' or 'bl', record view op, and redraw."""
    state = app._norm_state(which)
    if not normalization_mod.is_active(state) and not state.get("factors"):
        return
    app._push_undo("Clear Normalization")
    dataset = app._tr_view_dataset() if which == "tr" else app.data.dataset
    params = {"mode": normalization_mod.MODE_NONE,
              "target": getattr(dataset, "node_id", None)}
    if which == "tr":
        app._freeze_kinetics_view()
        app.kinetics_norm = normalization_mod.empty_state()
        profile = "kinetics"
    else:
        app._freeze_spectrum_view()
        app.spectrum_norm = normalization_mod.empty_state()
        params["coordinate_unit"] = "nm"
        profile = "spectrum"
    op = "normalize_" + profile
    app._record_view_op(op, params)
    app._journal("view", op, "Cleared %s normalization" % profile, params=params,
                 targets=[app._dataset_target(dataset)] if dataset else [])
    if which == "tr":
        app.redraw_tr()
    elif app.data.dataset is None:
        app.bl_panel.set_sync_scale_enabled(True)
    else:
        app.redraw_bl()
    app._resync_avg_band()
    app._update_window_title()


def register_norm_factor(app, which, label, source_label):
    """Copy normalization scale factor from ``source_label`` to retained ``label``."""
    state = app._norm_state(which)
    if not normalization_mod.is_active(state) or source_label is None:
        return
    factors = state.setdefault("factors", {})
    factor = factors.get(str(source_label))
    if factor is None:
        return
    factors[str(label)] = float(factor)
    app._sync_recorded_norm_factors(which)


def drop_norm_scale(app, which, label):
    """Remove a deleted retained curve's normalization scale entry."""
    factors = app._norm_state(which).get("factors")
    if isinstance(factors, dict):
        factors.pop(str(label), None)


def sync_recorded_norm_factors(app, which):
    """Keep the latest normalization view step in sync when retained rows change."""
    if not app._norm_active(which):
        return
    factors = app._norm_state(which)["factors"]
    op = "normalize_kinetics" if which == "tr" else "normalize_spectrum"
    for step in reversed(app.pipeline):
        if step.get("op") == op:
            params = step.get("params") or {}
            if params.get("mode") == normalization_mod.MODE_TIME:
                params["factors"] = dict(factors)
                app._refresh_pipeline_panel()
            break
    if not factors and which == "bl":
        app.spectrum_norm = normalization_mod.empty_state()


def make_tsv(headers, cols):
    """Format parallel numeric columns and headers into tab-separated text."""
    lines = ["\t".join(headers)]
    n = max((len(c) for c in cols), default=0)
    for i in range(n):
        vals = []
        for c in cols:
            vals.append("%.8g" % c[i] if i < len(c) else "")
        lines.append("\t".join(vals))
    return "\n".join(lines) + "\n"


def set_clipboard(text):
    """Copy ``text`` onto the system clipboard."""
    from PySide6 import QtWidgets

    QtWidgets.QApplication.clipboard().setText(str(text))


def copy_kinetics(app, include_current=True):
    """Copy plotted kinetics curves as TSV to the clipboard."""
    if app.data.dataset is None:
        return ""
    curves = []
    for rt, ry, label in app.retained.curves:
        if label not in app.retained.tr_hidden:
            curves.append((rt, app._apply_tr_norm(
                np.asarray(ry).ravel() * app.view.unit_scale, rt, label),
                label))
    current_label = app._current_tr_label()
    if (include_current and app.view.show_current_tr
            and not app._current_curve_hidden("tr")):
        times = app._current_tr_times()
        curves.append((times, app._apply_tr_norm(
            app._current_tr_values(), times), current_label))
    headers, cols = [], []
    for i, (x, y, label) in enumerate(curves, start=1):
        headers.extend(["time_ps_%d" % i, label])
        cols.extend([x, y])
    text = app._make_tsv(headers, cols)
    app._set_clipboard(text)
    return text


def copy_spectrum(app, include_current=True):
    """Copy plotted spectra as TSV to the clipboard."""
    if app.data.dataset is None:
        return ""
    curves = [(x, y.ravel(), label)
              for x, y, label in app._retained_bl_for_plot()
              if label not in app.retained.bl_hidden]
    current_label = app._current_bl_label()
    if (include_current and app.view.show_current_bl
            and not app._current_curve_hidden("bl")):
        wavelengths = np.asarray(app.data.dataset.wavelengths, dtype=float)
        curves.append((wavelengths, app._apply_bl_norm(
            app._current_bl_values() * app.view.unit_scale),
            current_label))
    headers, cols = [], []
    for i, (x, y, label) in enumerate(curves, start=1):
        headers.extend(["wavelength_nm_%d" % i, label])
        cols.extend([x, y])
    text = app._make_tsv(headers, cols)
    app._set_clipboard(text)
    return text


def copy_heatmap(app):
    """Copy the full 2D dataset matrix as TSV to the clipboard."""
    if app.data.dataset is None:
        return ""
    nwl = np.asarray(app.data.dataset.wavelengths).size
    nt = np.asarray(app.data.dataset.times).size
    full = np.empty((nwl + 1, nt + 1))
    full[0, 0] = np.nan
    full[0, 1:] = np.asarray(app.data.dataset.times, dtype=float)
    full[1:, 0] = np.asarray(app.data.dataset.wavelengths, dtype=float)
    full[1:, 1:] = (np.asarray(app.data.dataset.data, dtype=float)
                    * app.view.unit_scale)
    text = "\n".join("\t".join("%.8g" % value for value in row)
                     for row in full) + "\n"
    app._set_clipboard(text)
    return text


def copy_selection(app):
    """Copy the current crosshair selection as a one-row TSV."""
    if app.data.dataset is None:
        return ""
    wavelengths = np.asarray(app.data.dataset.wavelengths, dtype=float)
    times = app._current_tr_times()
    wl = float(wavelengths[int(app.data.wl_idx)])
    t = float(times[int(app.data.t_idx)])
    values = app._current_tr_values()
    if app._norm_active("tr"):
        values = app._apply_tr_norm(values, times,
                                    app._current_tr_label())
        unit_label = "a.u."
    else:
        unit_label = app._signal_ylabel()
    y = float(values[int(app.data.t_idx)])
    text = app._make_tsv(
        ["wavelength_nm", "time_ps", unit_label],
        [np.asarray([wl]), np.asarray([t]), np.asarray([y])])
    app._set_clipboard(text)
    return text


def build_plot_menu(app, which):
    """Construct right-click QMenu for kinetics, spectrum, or heatmap plots."""
    from PySide6 import QtWidgets

    menu = QtWidgets.QMenu(app)
    menu.setObjectName("plot_menu_" + str(which))
    if which == "kinetics":
        fit_action = menu.addAction(ui_text(app.lang, "kinetics_fit"),
                                    app.open_kinetics_fit_dialog)
        fit_action.setEnabled(app._kinetics_fit_enabled())
        menu.addAction(ui_text(app.lang, "ctx_retain_kinetics"),
                       app.retain_kinetics)
        menu.addSeparator()
        app._add_normalization_menu(menu, "tr")
        axis_menu = menu.addMenu(ui_text(app.lang, "ctx_kinetics_time_axis"))
        common = axis_menu.addAction(ui_text(app.lang, "ctx_common_t"))
        common.setCheckable(True)
        common.setChecked(app.chirp_kinetics_mode == "common")
        common.triggered.connect(
            lambda _checked=False: app._on_chirp_mode_action("common"))
        per = axis_menu.addAction(ui_text(app.lang, "ctx_per_wl_t"))
        per.setCheckable(True)
        per.setChecked(app.chirp_kinetics_mode == "individual")
        per.setEnabled(app._individual_times_available())
        per.triggered.connect(
            lambda _checked=False: app._on_chirp_mode_action("individual"))
        menu.addSeparator()
        if getattr(app.tr_panel, "legend_window", None) is not None:
            menu.addAction(
                ui_text(app.lang, "ctx_show_legend_window"),
                lambda _checked=False: app.show_legend_window("tr"))
    elif which == "spectrum":
        menu.addAction(ui_text(app.lang, "ctx_retain_spectrum"),
                       app.retain_spectrum)
        menu.addSeparator()
        app._add_normalization_menu(menu, "bl")
        menu.addSeparator()
        menu.addAction(ui_text(app.lang, "ctx_show_legend_window"),
                       lambda: app.show_legend_window("bl"))
    elif which == "heatmap":
        fit_action = menu.addAction(ui_text(app.lang, "global_kinetics_fit"),
                                    app.open_global_kinetics_fit_dialog)
        fit_action.setEnabled(app._global_kinetics_fit_enabled())
        reset_zoom = menu.addAction(ui_text(app.lang, "heat_reset_zoom"),
                                    app.heat_panel.reset_zoom)
        reset_zoom.setEnabled(app.heat_panel.can_reset_zoom())
        menu.addSeparator()
        axis_menu = menu.addMenu(ui_text(app.lang, "ctx_heatmap_time_axis"))
        common = axis_menu.addAction(
            ui_text(app.lang, "act_analysis_heatmap_mode_common"))
        common.setCheckable(True)
        common.setChecked(app.view.heatmap_mode == "common")
        common.triggered.connect(
            lambda _checked=False: app._on_heatmap_mode_action("common"))
        per = axis_menu.addAction(
            ui_text(app.lang, "act_analysis_heatmap_mode_per_wavelength"))
        per.setCheckable(True)
        per.setChecked(app.view.heatmap_mode == "individual")
        per.setEnabled(app._individual_times_available())
        per.triggered.connect(
            lambda _checked=False: app._on_heatmap_mode_action(
                "individual"))
        scale_menu = menu.addMenu(ui_text(app.lang, "ctx_time_axis_scale"))
        for label_key, scale_key in (
            ("act_analysis_heatmap_time_axis_scale_logarithmic", "log"),
            ("act_analysis_heatmap_time_axis_scale_linear", "linear"),
            ("act_analysis_heatmap_time_axis_scale_linlog", "linlog"),
        ):
            act = scale_menu.addAction(ui_text(app.lang, label_key))
            act.setCheckable(True)
            act.setChecked(app.view.heatmap_time_scale == scale_key)
            act.triggered.connect(
                lambda _checked=False, s=scale_key: app._on_heatmap_scale_action(s))
        menu.addSeparator()
        menu.addAction(ui_text(app.lang, "ctx_copy_clipboard"), app._copy_heatmap)
        menu.addAction(ui_text(app.lang, "ctx_copy_selection"), app._copy_selection)
        menu.addSeparator()
        menu.addAction(
            ui_text(app.lang, "ctx_export_origin"),
            lambda: app._export_data_to_origin("heatmap"))
        app._add_plot_image_actions(menu, which)
        return menu
    else:
        return menu
    smooth_action = menu.addAction(
        ui_text(app.lang, "ctx_smooth_data"),
        lambda _checked=False: app.open_smooth_dialog(which))
    smooth_action.setEnabled(app.data.dataset is not None)
    copy_method = (app._copy_kinetics if which == "kinetics"
                   else app._copy_spectrum)
    menu.addAction(ui_text(app.lang, "ctx_copy_clipboard"), copy_method)
    menu.addSeparator()
    menu.addAction(
        ui_text(app.lang, "ctx_export_origin"),
        lambda: app._export_data_to_origin(which))
    app._add_plot_image_actions(menu, which)
    return menu


def add_plot_image_actions(app, menu, plot_key):
    """Append Save PNG and Copy Image actions to a plot context menu."""
    has_data = app.data.dataset is not None
    save = menu.addAction(
        ui_text(app.lang, "save_plot_png"),
        lambda: app._save_plot_image(plot_key, current_view=True))
    copy = menu.addAction(
        ui_text(app.lang, "copy_plot_image"),
        lambda: app._copy_plot_image(plot_key))
    save.setEnabled(has_data)
    copy.setEnabled(has_data)


def add_normalization_menu(app, menu, which):
    """Append the Normalization submenu to a kinetics or spectrum context menu."""
    from PySide6 import QtWidgets

    norm = QtWidgets.QMenu(ui_text(app.lang, "ctx_norm_menu"), menu)
    menu.addMenu(norm)
    if which == "tr":
        coordinate = app._normalization_time()
        axis = ui_text(app.lang, "ctx_norm_axis_time")
        unavail_key = "ctx_norm_unavail_time"
        selected = app.retained.tr_selected
        reference = "%.4g ps"
        apply_fn = app.normalize_kinetics_at_selection
        clear_fn = app.clear_kinetics_normalization
    else:
        coordinate = app._normalization_wavelength()
        axis = ui_text(app.lang, "ctx_norm_axis_wl")
        unavail_key = "ctx_norm_unavail_wl"
        selected = app.retained.bl_selected
        reference = "%.6g nm"
        apply_fn = app.normalize_spectrum_at_selection
        clear_fn = app.clear_spectrum_normalization
    if coordinate is None:
        action = norm.addAction(ui_text(app.lang, unavail_key))
        action.setEnabled(False)
    else:
        count = len(app._normalize_targets(which))
        scope = ui_text(app.lang, "ctx_norm_scope_selected" if selected else "ctx_norm_scope_visible")
        label = ui_text(app.lang, "ctx_norm_at_selected").format(
            axis=axis, coord=reference % coordinate, count=count, scope=scope)
        if count:
            norm.addAction(label, apply_fn)
        else:
            reason = ui_text(app.lang, "ctx_norm_no_sel_vis" if selected else "ctx_norm_no_vis")
            norm.addAction("%s — %s" % (label, reason)).setEnabled(False)
    norm.addSeparator()
    clear_action = norm.addAction(ui_text(app.lang, "ctx_norm_clear"), clear_fn)
    clear_action.setEnabled(
        app._norm_active(which) or bool(app._norm_state(which).get("factors")))


def show_plot_context_menu(app, which, global_pos):
    """Show the right-click context menu for one plot panel."""
    menu = app._build_plot_menu(which)
    app._last_plot_menu = menu
    menu.exec_(global_pos)


def open_background_dialog(app, on_applied=None):
    """Open the Background Correction dialog if a dataset is loaded."""
    if not app._require_dataset("Background Correction"):
        return None
    return app._open_qt_dialog("background", "open_background", on_applied)


def open_smooth_dialog(app, profile=None):
    """Open the Smooth Data dialog if a dataset is loaded."""
    if not app._require_dataset("Smooth Data"):
        return None
    return app._open_qt_dialog("smooth", "open_smooth", profile=profile)


def open_t0_dialog(app):
    """Open the Time Zero Correction dialog if a dataset is loaded."""
    if not app._require_dataset("Time Zero Correction"):
        return None
    return app._open_qt_dialog("t0", "open_t0")


def open_chirp_dialog(app):
    """Snapshot main view and open the Chirp Correction dialog."""
    if not app._require_dataset("Chirp Correction (T0)"):
        return None
    app._chirp_main_view_snapshot = app._capture_chirp_main_view()
    return app._open_qt_dialog("chirp", "open_chirp")


def open_manual_fit_dialog(app):
    """Open the Manual Chirp Fit dialog if a dataset is loaded."""
    if not app._require_dataset("Manual Chirp Fit (T0)"):
        return None
    return app._open_qt_dialog("manual_fit", "open_manual_fit")


def open_scaled_difference(app, datasets=None):
    """Choose two opened datasets and show the scaled-difference dialog."""
    from PySide6 import QtWidgets
    from .dialogs import difference as difference_dialog

    if datasets is None:
        opened = list(app.data.files)
        if len(opened) < 2:
            QtWidgets.QMessageBox.information(
                app, "Scaled Difference",
                "Open at least two datasets first.")
            return None
        selection = difference_dialog.DifferenceSelectDialog(
            app, app, opened)
        if selection.exec() != QtWidgets.QDialog.Accepted:
            return None
        datasets = selection.selected_datasets()
        if datasets is None:
            return None
    datasets = list(datasets)
    if len(datasets) != 2:
        QtWidgets.QMessageBox.information(
            app, "Scaled Difference",
            "Select exactly two opened datasets.")
        return None
    return difference_dialog.open_difference(
        app, datasets[0], datasets[1])


def add_scaled_difference(app, inputs, params, result):
    """Add a scaled-difference dataset and record it if inputs are replayable."""
    if any(source not in app.data.files for source in inputs):
        raise ValueError("The input datasets are no longer open in this "
                         "project. Reopen Scaled Difference to select them.")
    replayable = {item.node_id for item in app.data.files
                  if not item.is_derived and item.path and item.node_id}
    for step in app.pipeline:
        node = step.get("id")
        if (node and step.get("op") not in VIEW_OPS
                and replayable.issuperset(step.get("inputs") or ())):
            replayable.add(node)
    record = all(item.node_id in replayable for item in inputs)

    app._push_undo("Add Scaled Difference")
    dataset = app._apply_op_result(result)
    if record:
        app._record_op(result["op"], inputs, params, dataset)
    else:
        dataset.node_id = app._new_node_id("n")
    return record


def open_manual_fit_window(app, host_win=None, host_fit_state=None,
                           host_refresh=None):
    """Legacy dialog-contract alias for opening the manual chirp fit dialog."""
    return app.open_manual_fit_dialog()


def chirp_t0(app, wavelengths, a, b, c, wl_bounds=None):
    """Evaluate polynomial chirp t0(wavelength) curve."""
    if wl_bounds is None:
        wl_bounds = getattr(app, "_chirp_wl_bounds", None)
    return chirp_t0_curve(wavelengths, a, b, c, wl_bounds)


def apply_chirp_correction(app, wavelengths, times, data, a, b, c):
    """Apply common-grid chirp correction using current wavelength bounds."""
    return chirp_correct_common(
        wavelengths, times, data, a, b, c,
        getattr(app, "_chirp_wl_bounds", None))


def apply_chirp_correction_high_order(app, wavelengths, times, data,
                                      a, b, c, start=-2.0, stop=10.0,
                                      extra_points=60):
    """Apply high-order spline chirp correction using current bounds."""
    return chirp_correct_high_order(
        wavelengths, times, data, a, b, c, start=start, stop=stop,
        extra_points=extra_points,
        wl_bounds=getattr(app, "_chirp_wl_bounds", None))


def chirp_step_params(app, fit_state, output_mode, heatmap_label):
    """Collect reproducible chirp step parameters from a fit_state dict."""
    if fit_state.get("manual_mode"):
        method = "manual"
    elif fit_state.get("method") == "Noise Jump Fit":
        method = "noise_jump"
    else:
        method = "half_peak"
    manual_points = [list(point)
                     for point in (fit_state.get("manual_pts") or [])]
    bounds = getattr(app, "_chirp_wl_bounds", None)
    params = {
        "method": method,
        "detect": json_safe(fit_state.get("detect")),
        "fit": {
            "a": float(fit_state["a"]),
            "b": float(fit_state["b"]),
            "c": float(fit_state["c"]),
            "rms": float(fit_state.get("rms", 0.0)),
            "manual_points": json_safe(manual_points) or None,
        },
        "wl_bounds": ([float(bounds[0]), float(bounds[1])]
                      if bounds else None),
        "output_mode": output_mode,
        "heatmap_mode": ("individual" if heatmap_label == "Per-wavelength"
                         else "common"),
    }
    params.update(CHIRP_HIGH_ORDER_DEFAULTS)
    return params


def uniformly_reduce_chirp_points(points, min_points=3):
    """Return an evenly spaced half-size wavelength subset."""
    ordered = sorted((tuple(point) for point in points),
                     key=lambda point: point[0])
    count = len(ordered)
    minimum = max(1, int(min_points))
    if count <= minimum:
        return ordered
    target = max(minimum, (count + 1) // 2)
    indices = np.floor(np.linspace(0, count - 1, target) + 0.5).astype(int)
    return [ordered[int(index)] for index in indices]


def capture_chirp_main_view(app):
    """Snapshot displayed main-window ranges before chirp preview changes."""
    if app.data.dataset is None:
        return None
    dataset = app.data.dataset
    times = np.asarray(dataset.times, dtype=float)
    return {
        "vmin": app.ranges.vmin,
        "vmax": app.ranges.vmax,
        "bl_xlim": tuple(app._bl_xlim()),
        "tr_xlim": (tuple(app.ranges.tr_xlim)
                    if app.ranges.tr_xlim is not None
                    else (float(times.min()), float(times.max()))),
        "tr_ylim": app.ranges.tr_ylim,
        "bl_ylim": app.ranges.bl_ylim,
    }


def restore_chirp_main_view(app, view):
    """Restore main-window ranges from a chirp snapshot and redraw."""
    if not view or app.data.dataset is None:
        return
    app.ranges.vmin = view.get("vmin")
    app.ranges.vmax = view.get("vmax")
    app.ranges.bl_xlim = view.get("bl_xlim")
    app.ranges.tr_xlim = view.get("tr_xlim")
    app.ranges.tr_ylim = view.get("tr_ylim")
    app.ranges.bl_ylim = view.get("bl_ylim")
    app.redraw_all()
