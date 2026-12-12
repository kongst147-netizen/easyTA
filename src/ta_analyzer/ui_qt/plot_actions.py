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
from .plotting import full_range, plot_to_data_y
from .state import CURRENT_CURVE_KEY, compatible_curves, ratio_label, signal_scale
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
    if state.get("label"):
        return str(state["label"])
    if state.get("x_range") is not None:
        unit = "ps" if which == "tr" else "nm"
        return normalization_mod.format_range_label(
            state["x_range"][0], state["x_range"][1], unit)
    if state.get("coordinate") is not None:
        return str(state["coordinate"])
    return ""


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


def current_spectrum_key(app):
    """Return canonical key identifying the active spectrum trace."""
    return normalization_mod.current_spectrum_key(
        app.data.dataset, app.data.t_idx, app.view.heatmap_mode)


def _resolve_curve_data(app, which, label, y=None, x=None):
    """Resolve (key, aliases, display_y, axis_x) for current or retained curves."""
    unit_scale = float(signal_scale(app))
    if which == "tr":
        current_label = (None if app.data.dataset is None
                         else app._current_tr_label())
        is_current = (label is None or str(label) == CURRENT_CURVE_KEY)
        retained = list(compatible_curves(app, "tr"))
        if not is_current:
            key = str(label)
            matched = next((item for item in retained if str(item[2]) == key), None)
            if matched is not None:
                rx, ry, _rlabel = matched
                y_arr = (np.asarray(ry, dtype=float) * unit_scale
                         if y is None else np.asarray(y, dtype=float))
                x_arr = np.asarray(rx, dtype=float) if x is None else np.asarray(x, dtype=float)
                aliases = ((CURRENT_CURVE_KEY,)
                           if (current_label is not None
                               and key == str(current_label)
                               and not app._norm_state("tr").get("live", False))
                           else ())
                return key, aliases, y_arr, x_arr
            if current_label is not None and key == str(current_label):
                is_current = True
            else:
                y_arr = None if y is None else np.asarray(y, dtype=float)
                x_arr = None if x is None else np.asarray(x, dtype=float)
                return key, (), y_arr, x_arr
        key = CURRENT_CURVE_KEY
        aliases = (() if app._norm_state("tr").get("live", False)
                   else ((str(current_label),) if current_label else ()))
        y_arr = (app._current_tr_values() if (y is None and app.data.dataset is not None)
                 else (None if y is None else np.asarray(y, dtype=float)))
        x_arr = (app._current_tr_times() if (x is None and app.data.dataset is not None)
                 else (None if x is None else np.asarray(x, dtype=float)))
        return key, aliases, y_arr, x_arr

    spec_key = app._current_spectrum_key()
    current_label = (None if app.data.dataset is None
                     else app._current_bl_label())
    is_current = (label is None
                  or str(label) == CURRENT_CURVE_KEY
                  or (spec_key is not None and str(label) == str(spec_key)))
    if not is_current:
        key = str(label)
        retained = list(compatible_curves(app, "bl"))
        matched = next((item for item in retained if str(item[2]) == key), None)
        if matched is not None:
            rx, ry, _rlabel = matched
            y_arr = (np.asarray(ry, dtype=float) * unit_scale
                     if y is None else np.asarray(y, dtype=float))
            x_arr = np.asarray(rx, dtype=float) if x is None else np.asarray(x, dtype=float)
            return key, (), y_arr, x_arr
        if current_label is not None and key == str(current_label):
            is_current = True
        else:
            y_arr = None if y is None else np.asarray(y, dtype=float)
            x_arr = None if x is None else np.asarray(x, dtype=float)
            return key, (), y_arr, x_arr
    key = CURRENT_CURVE_KEY
    aliases = (() if app._norm_state("bl").get("live", False)
               else tuple(str(k) for k in (spec_key, current_label) if k))
    y_arr = ((app._current_bl_values() * unit_scale)
             if (y is None and app.data.dataset is not None)
             else (None if y is None else np.asarray(y, dtype=float)))
    x_arr = (np.asarray(app.data.dataset.wavelengths, dtype=float)
             if (x is None and app.data.dataset is not None)
             else (None if x is None else np.asarray(x, dtype=float)))
    return key, aliases, y_arr, x_arr


def curve_norm_eval(app, which, y, x, label):
    """Evaluate active normalization factor & provenance dict for one curve."""
    state = app._norm_state(which)
    if not normalization_mod.is_active(state):
        return {
            "active": False,
            "eligible": False,
            "factor": None,
            "ref_value": None,
            "reason": None,
        }
    key, aliases, y_arr, x_arr = _resolve_curve_data(app, which, label, y=y, x=x)
    if state.get("live", False) and (y_arr is None or x_arr is None):
        return {
            "active": True,
            "eligible": False,
            "factor": None,
            "ref_value": None,
            "reason": "invalid_ref",
        }
    return normalization_mod.evaluate_curve(
        state,
        np.array([], dtype=float) if y_arr is None else y_arr,
        np.array([], dtype=float) if x_arr is None else x_arr,
        key,
        signal_scale(app),
        aliases=aliases,
    )


def curve_norm_scale(app, which, y, x, label):
    """Return normalization multiplier for one curve (1.0 when unnormalized/skipped)."""
    info = curve_norm_eval(app, which, y, x, label)
    factor = info.get("factor")
    return 1.0 if factor is None else float(factor)


def curve_norm_factor(app, which, label, y=None, x=None):
    """Look up active normalization scale factor for ``which`` and ``label``."""
    info = curve_norm_eval(app, which, y, x, label)
    return info.get("factor")


def apply_tr_norm(app, y, t=None, label=None):
    """Apply active kinetics normalization multiplier to ``y``."""
    if t is None:
        t = app._current_tr_times()
    y = np.asarray(y, dtype=float)
    if not app._norm_active("tr"):
        return y
    return y * app._curve_norm_scale("tr", y, t, label)


def spectrum_norm_factor(app, label=None, y=None, x=None):
    """Look up active spectrum normalization factor for ``label`` or current."""
    if not app._norm_active("bl"):
        return None
    return curve_norm_factor(app, "bl", label, y=y, x=x)


def apply_bl_norm(app, y, label=None, x=None):
    """Apply active spectrum normalization multiplier to ``y``."""
    y = np.asarray(y, dtype=float)
    if not app._norm_active("bl"):
        return y
    return y * app._curve_norm_scale("bl", y, x, label)


def curve_norm_tips(app, which):
    """Return {legend_key: tip_line} describing normalization for each curve."""
    state = app._norm_state(which)
    if not normalization_mod.is_active(state):
        return {}
    lang = getattr(app, "lang", "EN")
    unit_label = ratio_label(app) or ("mOD" if float(signal_scale(app)) == 1000.0 else "ΔA")
    sign_mode = state.get("sign_mode", normalization_mod.SIGN_PRESERVE)
    tips = {}
    if app.data.dataset is not None:
        info = curve_norm_eval(app, which, None, None, CURRENT_CURVE_KEY)
        tip = normalization_mod.format_curve_tip(info, unit_label, sign_mode, lang=lang)
        if tip:
            tips[CURRENT_CURVE_KEY] = tip
    retained = compatible_curves(app, which)
    for axis, values, label in retained:
        key = str(label)
        info = curve_norm_eval(
            app, which,
            np.asarray(values, dtype=float) * float(signal_scale(app)),
            np.asarray(axis, dtype=float),
            key,
        )
        tip = normalization_mod.format_curve_tip(info, unit_label, sign_mode, lang=lang)
        if tip:
            tips[key] = tip
    return tips


def normalize_targets(app, which):
    """Return [(key, axis, values), ...] targets for normalization."""
    if which == "tr":
        selected, hidden = app.retained.tr_selected, app.retained.tr_hidden
        retained = compatible_curves(app, "tr")
        current_visible = app.view.show_current_tr
        retained_labels = {str(lbl) for _ax, _v, lbl in retained}
        cur_lbl = (str(app._current_tr_label())
                   if app.data.dataset is not None else None)
        current_selected = (
            cur_lbl is not None and cur_lbl in selected
            and cur_lbl not in retained_labels
        )
    else:
        selected, hidden = app.retained.bl_selected, app.retained.bl_hidden
        retained = compatible_curves(app, "bl")
        current_visible = app.view.show_current_bl
        retained_labels = {str(lbl) for _ax, _v, lbl in retained}
        cur_lbl = (str(app._current_bl_label())
                   if app.data.dataset is not None else None)
        current_selected = (
            cur_lbl is not None and cur_lbl in selected
            and cur_lbl not in retained_labels
        )
    targets = []
    if (app.data.dataset is not None
            and current_visible and not app._current_curve_hidden(which)
            and (not selected or CURRENT_CURVE_KEY in selected
                 or current_selected)):
        if which == "tr":
            axis = app._current_tr_times()
            values = app._current_tr_values()
        else:
            axis = np.asarray(app.data.dataset.wavelengths, dtype=float)
            values = app._current_bl_values() * signal_scale(app)
        targets.append((CURRENT_CURVE_KEY, axis, values))
    for axis, values, label in retained:
        key = str(label)
        if key not in hidden and (not selected or key in selected):
            targets.append((key, np.asarray(axis, dtype=float),
                            np.asarray(values, dtype=float) * signal_scale(app)))
    return targets


def _visible_x_range(app, which):
    """Return currently visible physical X range (lo, hi) for 'tr' or 'bl'."""
    if app.data.dataset is None:
        return None
    panel = getattr(app, "%s_panel" % which, None)
    plot_item = getattr(panel, "plot_item", None) if panel is not None else None
    has_rendered = (panel is not None
                    and getattr(panel, "_x_raw", np.array([])).size > 0)
    if plot_item is not None and has_rendered and hasattr(plot_item, "viewRange"):
        try:
            x_raw = plot_item.viewRange()[0]
            if which == "tr":
                t_lin = float(getattr(app.view, "linlog_threshold_ps", 1.0))
                x_vals = plot_to_data_y(
                    x_raw, getattr(app.view, "tr_scale", "linear"),
                    linlog_threshold_ps=t_lin)
                lo, hi = sorted((float(x_vals[0]), float(x_vals[1])))
            else:
                lo, hi = sorted((float(x_raw[0]), float(x_raw[1])))
            if np.isfinite(lo) and np.isfinite(hi) and hi > lo:
                return (lo, hi)
        except Exception:               # noqa: BLE001
            pass
    if which == "tr":
        bounds = app.ranges.tr_xlim or app._current_tr_xlim_default()
    else:
        bounds = app.ranges.bl_xlim or app._bl_xlim()
    if bounds is not None and len(bounds) == 2:
        lo, hi = sorted((float(bounds[0]), float(bounds[1])))
        if np.isfinite(lo) and np.isfinite(hi) and hi > lo:
            return (lo, hi)
    return None


def _axis_data_bounds(app, which):
    """Return full finite data bounds (lo, hi) along X for 'tr' or 'bl'."""
    if app.data.dataset is None:
        return None
    axis = (app._current_tr_times() if which == "tr"
            else np.asarray(app.data.dataset.wavelengths, dtype=float))
    finite = axis[np.isfinite(axis)]
    if not finite.size:
        return None
    return (float(finite.min()), float(finite.max()))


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


def freeze_spectrum_view(app):
    """Freeze current BL X/Y limits and disable auto-locks during normalization."""
    xlim, ylim = app.bl_panel.plot_item.viewRange()
    app.ranges.bl_xlim = tuple(xlim)
    app.ranges.bl_ylim = tuple(ylim)
    app.ranges.auto_x_bl = app.ranges.lock_all_x_bl = False
    app.ranges.auto_lock_bl = app.ranges.lock_all_bl = False


def _save_pre_norm_view(app, which):
    """Capture Y range & lock state before enabling normalization."""
    pre_map = getattr(app, "_pre_norm_view", None)
    if not isinstance(pre_map, dict):
        pre_map = {"tr": None, "bl": None}
        app._pre_norm_view = pre_map
    if pre_map.get(which) is not None:
        return
    if which == "tr":
        pre_map["tr"] = {
            "ylim": (tuple(float(v) for v in app.ranges.tr_ylim)
                     if app.ranges.tr_ylim is not None else None),
            "auto_lock": bool(app.ranges.auto_lock_tr),
            "lock_all": bool(app.ranges.lock_all_tr),
        }
    else:
        pre_map["bl"] = {
            "ylim": (tuple(float(v) for v in app.ranges.bl_ylim)
                     if app.ranges.bl_ylim is not None else None),
            "auto_lock": bool(app.ranges.auto_lock_bl),
            "lock_all": bool(app.ranges.lock_all_bl),
        }


def _has_visible_retained(app, which):
    if which == "tr":
        return any(str(lbl) not in app.retained.tr_hidden
                   for _x, _y, lbl in compatible_curves(app, "tr"))
    return any(str(lbl) not in app.retained.bl_hidden
               for _x, _y, lbl in compatible_curves(app, "bl"))


def _visible_y_values(axis, values, x_range=None, *, log_x=False):
    x = np.asarray(axis, dtype=float).ravel()
    y = np.asarray(values, dtype=float).ravel()
    if x.size != y.size or not x.size:
        return np.array([], dtype=float)
    mask = np.isfinite(x) & np.isfinite(y)
    if log_x:
        mask = mask & (x > 0.0)
    if x_range is not None:
        lo, hi = sorted((float(x_range[0]), float(x_range[1])))
        tol = max(1e-12, abs(hi - lo) * 1e-12)
        in_win = mask & (x >= lo - tol) & (x <= hi + tol)
        if np.any(in_win):
            return y[in_win]
    return y[mask]


def _fit_y_after_norm(app, which, state):
    """Auto-fit Y range to normalized curves without altering current X limits."""
    vis_x = _visible_x_range(app, which)
    log_x = (which == "tr" and getattr(app.view, "tr_scale", "linear") == "log")
    if state.get("scope", normalization_mod.SCOPE_ALL) == normalization_mod.SCOPE_ALL:
        has_ret = _has_visible_retained(app, which)
        if which == "tr":
            app.ranges.lock_all_tr = has_ret
            app.ranges.auto_lock_tr = not has_ret
        else:
            app.ranges.lock_all_bl = has_ret
            app.ranges.auto_lock_bl = not has_ret
        return

    parts = []
    if (app.data.dataset is not None
            and (app.view.show_current_tr if which == "tr" else app.view.show_current_bl)
            and not app._current_curve_hidden(which)):
        axis = (app._current_tr_times() if which == "tr"
                else np.asarray(app.data.dataset.wavelengths, dtype=float))
        vals = (app._current_tr_values() if which == "tr"
                else app._current_bl_values() * signal_scale(app))
        cur_lbl = app._current_tr_label() if which == "tr" else app._current_bl_label()
        if state.get("live", False):
            aliases = ()
        else:
            aliases = ((str(cur_lbl),) if which == "tr"
                       else tuple(str(k) for k in (app._current_spectrum_key(), cur_lbl) if k))
        scaled, factor = normalization_mod.apply_curve(
            state, vals, axis, CURRENT_CURVE_KEY, signal_scale(app), aliases=aliases)
        if factor is not None:
            parts.append(_visible_y_values(axis, scaled, vis_x, log_x=log_x))
    retained = compatible_curves(app, which)
    hidden = app.retained.tr_hidden if which == "tr" else app.retained.bl_hidden
    for axis, vals, label in retained:
        key = str(label)
        if key in hidden:
            continue
        scaled, factor = normalization_mod.apply_curve(
            state,
            np.asarray(vals, dtype=float) * float(signal_scale(app)),
            np.asarray(axis, dtype=float),
            key,
            signal_scale(app),
        )
        if factor is not None:
            parts.append(_visible_y_values(axis, scaled, vis_x, log_x=log_x))
    nonempty = [p for p in parts if p.size]
    if which == "tr":
        app.ranges.auto_lock_tr = False
        app.ranges.lock_all_tr = False
        if nonempty:
            app.ranges.tr_ylim = full_range(np.concatenate(nonempty))
    else:
        app.ranges.auto_lock_bl = False
        app.ranges.lock_all_bl = False
        if nonempty:
            app.ranges.bl_ylim = full_range(np.concatenate(nonempty))


def _ensure_norm_prefs(app):
    """Ensure split-button remembered normalization mode/range/sign dicts."""
    mode_pref = getattr(app, "_norm_mode_pref", None)
    if not isinstance(mode_pref, dict):
        mode_pref = {
            "tr": normalization_mod.MODE_TIME,
            "bl": normalization_mod.MODE_TIME,
        }
        app._norm_mode_pref = mode_pref
    else:
        for w in ("tr", "bl"):
            val = mode_pref.get(w)
            if (val not in normalization_mod.VALID_MODES
                    or val == normalization_mod.MODE_NONE):
                mode_pref[w] = normalization_mod.MODE_TIME
    range_pref = getattr(app, "_norm_range_pref", None)
    if not isinstance(range_pref, dict):
        range_pref = {"tr": None, "bl": None}
        app._norm_range_pref = range_pref
    flip_pref = getattr(app, "_norm_flip_pref", None)
    if not isinstance(flip_pref, dict):
        flip_pref = {"tr": False, "bl": False}
        app._norm_flip_pref = flip_pref
    return mode_pref, range_pref, flip_pref


def apply_normalization_rule(
    app,
    which,
    mode,
    *,
    x_range=None,
    coordinate=None,
    sign_mode=None,
    use_current_scope=True,
    existing_targets=None,
    existing_scope=None,
    remember_range=False,
    push_undo=True,
):
    """Activate or update a live normalization rule on 'tr' or 'bl'."""
    if app.data.dataset is None:
        return False
    kinetics = (which == "tr")
    unit = "ps" if kinetics else "nm"
    profile = "Kinetics" if kinetics else "Spectrum"
    lang = getattr(app, "lang", "EN")

    _mode_pref, _range_pref, flip_pref_map = _ensure_norm_prefs(app)
    if sign_mode is None:
        cur_state = app._norm_state(which)
        if normalization_mod.is_active(cur_state):
            sign_mode = cur_state.get("sign_mode", normalization_mod.SIGN_PRESERVE)
        else:
            flip_pref = flip_pref_map.get(which, False)
            sign_mode = (normalization_mod.SIGN_FLIP_POSITIVE if flip_pref
                         else normalization_mod.SIGN_PRESERVE)

    selected = app.retained.tr_selected if kinetics else app.retained.bl_selected
    if use_current_scope:
        target_rows = app._normalize_targets(which)
        if not target_rows:
            app.show_toast(ui_text(lang, "toast_norm_no_targets"), duration=3500)
            return False
        if selected:
            scope = normalization_mod.SCOPE_SELECTED
            targets = [key for key, _axis, _vals in target_rows]
        else:
            scope = normalization_mod.SCOPE_ALL
            targets = []
    else:
        scope = (existing_scope if existing_scope in normalization_mod.VALID_SCOPES
                 else normalization_mod.SCOPE_ALL)
        targets = list(existing_targets or ()) if scope == normalization_mod.SCOPE_SELECTED else []
        target_rows = []
        if ((app.view.show_current_tr if kinetics else app.view.show_current_bl)
                and not app._current_curve_hidden(which)):
            axis = (app._current_tr_times() if kinetics
                    else np.asarray(app.data.dataset.wavelengths, dtype=float))
            vals = (app._current_tr_values() if kinetics
                    else app._current_bl_values() * signal_scale(app))
            target_rows.append((CURRENT_CURVE_KEY, axis, vals))
        retained = compatible_curves(app, "tr") if kinetics else compatible_curves(app, "bl")
        hidden = app.retained.tr_hidden if kinetics else app.retained.bl_hidden
        for axis, vals, lbl in retained:
            if str(lbl) not in hidden:
                target_rows.append((
                    str(lbl),
                    np.asarray(axis, dtype=float),
                    np.asarray(vals, dtype=float) * float(signal_scale(app)),
                ))
        if not target_rows:
            app.show_toast(ui_text(lang, "toast_norm_no_targets"), duration=3500)
            return False

    if mode == normalization_mod.MODE_TIME:
        if coordinate is None:
            coordinate = (app._normalization_time() if kinetics
                          else app._normalization_wavelength())
        if coordinate is None:
            return False
        ref_label = ("%.4g ps" if kinetics else "%.6g nm") % float(coordinate)
        clean_range = None
    elif mode in (normalization_mod.MODE_PEAK_RANGE, normalization_mod.MODE_WINDOW):
        if x_range is None:
            x_range = _visible_x_range(app, which)
        if x_range is None:
            return False
        lo, hi = sorted((float(x_range[0]), float(x_range[1])))
        clean_range = [lo, hi]
        ref_label = normalization_mod.format_range_label(lo, hi, unit)
        coordinate = None
    elif mode == normalization_mod.MODE_PEAK_FULL:
        clean_range = None
        ref_label = None
        coordinate = None
    else:
        return False

    unit_scale = float(signal_scale(app))
    candidate_state = normalization_mod.make_rule_state(
        mode,
        sign_mode=sign_mode,
        scope=scope,
        targets=targets,
        coordinate=coordinate,
        x_range=clean_range,
        label=ref_label,
        unit_scale=unit_scale,
        live=True,
    )

    current_label = app._current_tr_label() if kinetics else app._current_bl_label()
    factors = {}
    skipped = []
    for key, axis, values in target_rows:
        if scope == normalization_mod.SCOPE_SELECTED and key not in targets:
            continue
        info = normalization_mod.evaluate_curve(
            candidate_state, values, axis, key, unit_scale)
        if info["factor"] is None:
            skipped.append("Current (%s)" % current_label
                           if key == CURRENT_CURVE_KEY else str(key))
            continue
        factors[key] = float(info["factor"])

    if not factors:
        msg_label = ref_label or ("full range" if mode == normalization_mod.MODE_PEAK_FULL else "selection")
        app._show_normalization_skips(
            which, "No curves were normalized (%s)." % msg_label, skipped)
        return False

    candidate_state["factors"] = dict(factors)
    if push_undo:
        app._push_undo("Normalize " + profile)
    if not norm_active(app, which):
        _save_pre_norm_view(app, which)

    if kinetics:
        target_ds = app._tr_view_dataset()
        target_id = app._ensure_node_id(target_ds)
        app.kinetics_norm = candidate_state
    else:
        target_ds = app.data.dataset
        target_id = app._ensure_node_id(target_ds)
        app.spectrum_norm = candidate_state

    mode_pref, range_pref, flip_pref = _ensure_norm_prefs(app)
    mode_pref[which] = mode
    flip_pref[which] = (sign_mode == normalization_mod.SIGN_FLIP_POSITIVE)
    if remember_range and clean_range is not None:
        range_pref[which] = list(clean_range)
    elif not remember_range and mode != normalization_mod.MODE_WINDOW:
        range_pref[which] = None

    _fit_y_after_norm(app, which, candidate_state)

    params = {
        "mode": mode,
        "sign_mode": sign_mode,
        "scope": scope,
        "targets": list(candidate_state["targets"]),
        "live": True,
        "coordinate": coordinate,
        "x_range": clean_range,
        "reference_label": ref_label,
        "curve": current_label,
        "factors": dict(factors),
        "unit_scale": unit_scale,
        "target": target_id,
    }
    if not kinetics:
        params["coordinate_unit"] = "nm"
    op = "normalize_" + profile.lower()
    app._record_view_op(op, params)
    app._journal("view", op, "Normalized " + profile.lower(), params=params,
                 targets=[app._dataset_target(target_ds)])

    if kinetics:
        app.redraw_tr()
    else:
        app.redraw_bl()
    app._resync_avg_band()
    app._sync_toolbars()
    app._update_window_title()

    summary = normalization_mod.format_state_summary(
        candidate_state, lang=lang, unit_suffix=unit)
    if skipped:
        summary += ui_text(lang, "toast_norm_skipped_suffix").format(n=len(skipped))
    app.show_toast(summary, duration=4200)
    return True


def normalize_kinetics_at_selection(app):
    """Normalize selected/visible kinetics curves at current delay time."""
    return app._normalize_profile_at_selection("tr")


def normalize_spectrum_at_selection(app):
    """Normalize selected/visible spectra at current wavelength."""
    return app._normalize_profile_at_selection("bl")


def normalize_profile_at_selection(app, which):
    """Normalize target kinetics or spectrum curves at the selected coordinate."""
    coordinate = (app._normalization_time() if which == "tr"
                  else app._normalization_wavelength())
    if coordinate is None:
        return False
    return apply_normalization_rule(
        app, which, normalization_mod.MODE_TIME, coordinate=coordinate)


def normalize_peak_visible(app, which):
    """Normalize target curves by their peak inside the current visible X range."""
    vis = _visible_x_range(app, which)
    if vis is None:
        return False
    return apply_normalization_rule(
        app, which, normalization_mod.MODE_PEAK_RANGE, x_range=vis)


def normalize_peak_full(app, which):
    """Normalize target curves by their full-range peak."""
    return apply_normalization_rule(app, which, normalization_mod.MODE_PEAK_FULL)


def toggle_norm_flip_sign(app, which):
    """Toggle 'Flip negative to +1' sign policy (live-updating if active)."""
    _mode_pref, range_pref, flip_pref = _ensure_norm_prefs(app)
    if norm_active(app, which):
        cur = normalization_mod.copy_state(app._norm_state(which))
        cur_flip = (cur.get("sign_mode") == normalization_mod.SIGN_FLIP_POSITIVE)
        new_flip = not cur_flip
        new_sign = (normalization_mod.SIGN_FLIP_POSITIVE if new_flip
                    else normalization_mod.SIGN_PRESERVE)
        flip_pref[which] = new_flip
        cur_mode = cur.get("mode", normalization_mod.MODE_PEAK_FULL)
        cur_xr = cur.get("x_range")
        keep_custom_range = (
            range_pref.get(which) is not None
            and cur_xr == range_pref.get(which)
        )
        targets = (list(cur.get("targets") or cur.get("factors", {}).keys())
                   if cur.get("scope") == normalization_mod.SCOPE_SELECTED else [])
        return apply_normalization_rule(
            app,
            which,
            cur_mode,
            x_range=cur_xr,
            coordinate=cur.get("coordinate"),
            sign_mode=new_sign,
            use_current_scope=False,
            existing_targets=targets,
            existing_scope=cur.get("scope", normalization_mod.SCOPE_ALL),
            remember_range=keep_custom_range,
        )
    flip_pref[which] = not bool(flip_pref.get(which, False))
    app._sync_toolbars()
    return flip_pref[which]


def quick_toggle_normalization(app, which):
    """Apply or re-apply normalization directly using remembered mode & sign.

    Clearing happens explicitly via Clear Normalization in the menu rather than
    toggling off on a second click.
    """
    if app.data.dataset is None:
        return False
    mode_pref, range_pref, _flip_pref = _ensure_norm_prefs(app)
    mode = mode_pref.get(which, normalization_mod.MODE_TIME)
    saved_range = range_pref.get(which)
    if mode == normalization_mod.MODE_TIME:
        return normalize_profile_at_selection(app, which)
    if mode == normalization_mod.MODE_PEAK_FULL:
        return normalize_peak_full(app, which)
    if mode == normalization_mod.MODE_PEAK_RANGE:
        if saved_range is not None:
            return apply_normalization_rule(
                app,
                which,
                normalization_mod.MODE_PEAK_RANGE,
                x_range=saved_range,
                remember_range=True,
            )
        return normalize_peak_visible(app, which)
    if mode == normalization_mod.MODE_WINDOW:
        if saved_range is not None:
            return apply_normalization_rule(
                app,
                which,
                normalization_mod.MODE_WINDOW,
                x_range=saved_range,
                remember_range=True,
            )
        return open_normalization_window_dialog(app, which)
    return normalize_profile_at_selection(app, which)


def norm_idle_tooltip(app, which):
    """Describe what clicking the left half of [Norm | ▾] will apply."""
    lang = getattr(app, "lang", "EN")
    unit = "ps" if which == "tr" else "nm"
    mode_pref, range_pref, flip_pref = _ensure_norm_prefs(app)
    mode = mode_pref.get(which, normalization_mod.MODE_TIME)
    saved_range = range_pref.get(which)
    if mode == normalization_mod.MODE_TIME:
        mode_label = ui_text(
            lang,
            "norm_mode_short_reference_tr" if which == "tr"
            else "norm_mode_short_reference_bl",
        )
    elif mode == normalization_mod.MODE_PEAK_FULL:
        mode_label = ui_text(lang, "norm_mode_short_peak_full")
    elif mode == normalization_mod.MODE_PEAK_RANGE:
        if saved_range is not None:
            r_txt = normalization_mod.format_range_label(
                saved_range[0], saved_range[1], unit)
            mode_label = "%s [%s]" % (
                ui_text(lang, "norm_mode_short_peak_range"), r_txt)
        else:
            mode_label = ui_text(lang, "norm_mode_short_peak_range")
    elif mode == normalization_mod.MODE_WINDOW:
        if saved_range is not None:
            r_txt = normalization_mod.format_range_label(
                saved_range[0], saved_range[1], unit)
            mode_label = "%s [%s]" % (
                ui_text(lang, "norm_mode_short_window"), r_txt)
        else:
            mode_label = ui_text(lang, "norm_mode_short_window")
    else:
        mode_label = ui_text(
            lang,
            "norm_mode_short_reference_tr" if which == "tr"
            else "norm_mode_short_reference_bl",
        )
    sign_label = ui_text(
        lang,
        "norm_sign_short_flip" if flip_pref.get(which, False)
        else "norm_sign_short_preserve",
    )
    return ui_text(lang, "range_tip_norm_idle").format(
        mode=mode_label, sign=sign_label)


def open_normalization_window_dialog(app, which):
    """Open modal custom Window Mean / Peak-in-Range normalization dialog."""
    if app.data.dataset is None:
        return False
    from PySide6 import QtWidgets
    from .dialogs.normalization import NormalizationRangeDialog

    cur_state = app._norm_state(which)
    vis = _visible_x_range(app, which)
    bounds = _axis_data_bounds(app, which)
    selected_coord = (app._normalization_time() if which == "tr"
                      else app._normalization_wavelength())
    if normalization_mod.is_active(cur_state) and cur_state.get("x_range") is not None:
        default_lo, default_hi = cur_state["x_range"]
        initial_mode = (cur_state.get("mode")
                        if cur_state.get("mode") in (
                            normalization_mod.MODE_WINDOW,
                            normalization_mod.MODE_PEAK_RANGE)
                        else normalization_mod.MODE_WINDOW)
    elif vis is not None:
        default_lo, default_hi = vis
        initial_mode = normalization_mod.MODE_WINDOW
    elif bounds is not None:
        default_lo, default_hi = bounds
        initial_mode = normalization_mod.MODE_WINDOW
    else:
        return False

    if normalization_mod.is_active(cur_state):
        flip_positive = (cur_state.get("sign_mode") == normalization_mod.SIGN_FLIP_POSITIVE)
    else:
        flip_positive = bool(getattr(app, "_norm_flip_pref", {}).get(which, False))

    dialog = NormalizationRangeDialog(
        app,
        which,
        default_lo=default_lo,
        default_hi=default_hi,
        visible_range=vis,
        selected_coord=selected_coord,
        bounds=bounds,
        initial_mode=initial_mode,
        flip_positive=flip_positive,
        lang=getattr(app, "lang", "EN"),
    )
    polish = getattr(app, "_polish_dialog", None)
    if callable(polish):
        polish(dialog)
    if dialog.exec() != QtWidgets.QDialog.Accepted:
        return False
    spec = dialog.result_spec()
    if not spec:
        return False
    sign_mode = (normalization_mod.SIGN_FLIP_POSITIVE if spec.get("flip_positive")
                 else normalization_mod.SIGN_PRESERVE)
    return apply_normalization_rule(
        app,
        which,
        spec["mode"],
        x_range=spec["x_range"],
        sign_mode=sign_mode,
        remember_range=True,
    )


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
    """Clear normalization state for 'tr' or 'bl', restore Y view, and redraw."""
    state = app._norm_state(which)
    if not normalization_mod.is_active(state) and not state.get("factors"):
        return
    app._push_undo("Clear Normalization")
    dataset = app._tr_view_dataset() if which == "tr" else app.data.dataset
    params = {"mode": normalization_mod.MODE_NONE,
              "target": getattr(dataset, "node_id", None)}

    pre_map = getattr(app, "_pre_norm_view", None)
    pre = pre_map.pop(which, None) if isinstance(pre_map, dict) else None

    if which == "tr":
        app.kinetics_norm = normalization_mod.empty_state()
        if isinstance(pre, dict):
            app.ranges.auto_lock_tr = bool(pre.get("auto_lock", True))
            app.ranges.lock_all_tr = bool(pre.get("lock_all", False))
            app.ranges.tr_ylim = pre.get("ylim")
        else:
            has_ret = _has_visible_retained(app, "tr")
            app.ranges.lock_all_tr = has_ret
            app.ranges.auto_lock_tr = not has_ret
            app.ranges.tr_ylim = None
        profile = "kinetics"
    else:
        app.spectrum_norm = normalization_mod.empty_state()
        if isinstance(pre, dict):
            app.ranges.auto_lock_bl = bool(pre.get("auto_lock", True))
            app.ranges.lock_all_bl = bool(pre.get("lock_all", False))
            app.ranges.bl_ylim = pre.get("ylim")
        else:
            has_ret = _has_visible_retained(app, "bl")
            app.ranges.lock_all_bl = has_ret
            app.ranges.auto_lock_bl = not has_ret
            app.ranges.bl_ylim = None
        params["coordinate_unit"] = "nm"
        profile = "spectrum"

    op = "normalize_" + profile
    app._record_view_op(op, params)
    app._journal("view", op, "Cleared %s normalization" % profile, params=params,
                 targets=[app._dataset_target(dataset)] if dataset else [])
    if which == "tr":
        if app.data.dataset is not None:
            app.redraw_tr()
    elif app.data.dataset is None:
        app.bl_panel.set_sync_scale_enabled(True)
        app.bl_panel.set_norm_guide(app.spectrum_norm, app.state)
    else:
        app.redraw_bl()
    app._resync_avg_band()
    app._sync_toolbars()
    app._update_window_title()
    lang = getattr(app, "lang", "EN")
    prof_label = ui_text(lang, "norm_profile_" + profile)
    app.show_toast(ui_text(lang, "toast_norm_cleared").format(profile=prof_label))


def register_norm_factor(app, which, label, source_label):
    """Extend selected normalization scope or legacy factor when a curve is retained."""
    state = app._norm_state(which)
    if not normalization_mod.is_active(state) or source_label is None:
        return
    if state.get("live", False):
        if state.get("scope") == normalization_mod.SCOPE_SELECTED:
            targets = state.setdefault("targets", [])
            src = str(source_label)
            if (src in targets or (src != CURRENT_CURVE_KEY
                                   and str(label) in targets)):
                if str(label) not in targets:
                    targets.append(str(label))
                app._sync_recorded_norm_factors(which)
        return
    factors = state.setdefault("factors", {})
    factor = factors.get(str(source_label))
    if factor is None:
        return
    factors[str(label)] = float(factor)
    app._sync_recorded_norm_factors(which)


def drop_norm_scale(app, which, label):
    """Remove a deleted retained curve from normalization factors and target list."""
    state = app._norm_state(which)
    factors = state.get("factors")
    if isinstance(factors, dict):
        factors.pop(str(label), None)
    targets = state.get("targets")
    if isinstance(targets, list):
        lbl = str(label)
        state["targets"] = [t for t in targets if str(t) != lbl]


def sync_recorded_norm_factors(app, which):
    """Keep the latest normalization view step in sync when retained rows change."""
    if not app._norm_active(which):
        return
    state = app._norm_state(which)
    factors = state.get("factors") or {}
    targets = state.get("targets") or []
    op = "normalize_kinetics" if which == "tr" else "normalize_spectrum"
    for step in reversed(app.pipeline):
        if step.get("op") == op:
            params = step.get("params") or {}
            if params.get("mode") not in (None, normalization_mod.MODE_NONE):
                params["factors"] = dict(factors)
                if "targets" in params or state.get("scope") == normalization_mod.SCOPE_SELECTED:
                    params["targets"] = list(targets)
                app._refresh_pipeline_panel()
            break
    empty_selected = (
        state.get("live", False)
        and state.get("scope") == normalization_mod.SCOPE_SELECTED
        and not targets
    )
    empty_legacy = (not state.get("live", False) and which == "bl" and not factors)
    if empty_selected or empty_legacy:
        if which == "tr":
            app.kinetics_norm = normalization_mod.empty_state()
        else:
            app.spectrum_norm = normalization_mod.empty_state()
        app._sync_toolbars()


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
    for rt, ry, label in compatible_curves(app, "tr"):
        if label not in app.retained.tr_hidden:
            curves.append((rt, app._apply_tr_norm(
                np.asarray(ry).ravel() * signal_scale(app), rt, label),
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
            app._current_bl_values() * signal_scale(app)),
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
                    * signal_scale(app))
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
        values = app._apply_tr_norm(values, times, CURRENT_CURVE_KEY)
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


def populate_normalization_menu(app, menu, which):
    """Populate normalization mode, sign toggle, and clear actions on ``menu``."""
    lang = getattr(app, "lang", "EN")
    kinetics = (which == "tr")
    if kinetics:
        coordinate = app._normalization_time()
        axis = ui_text(lang, "ctx_norm_axis_time")
        unavail_key = "ctx_norm_unavail_time"
        selected = app.retained.tr_selected
        reference = "%.4g ps"
        apply_sel_fn = app.normalize_kinetics_at_selection
        clear_fn = app.clear_kinetics_normalization
        unit = "ps"
    else:
        coordinate = app._normalization_wavelength()
        axis = ui_text(lang, "ctx_norm_axis_wl")
        unavail_key = "ctx_norm_unavail_wl"
        selected = app.retained.bl_selected
        reference = "%.6g nm"
        apply_sel_fn = app.normalize_spectrum_at_selection
        clear_fn = app.clear_spectrum_normalization
        unit = "nm"

    targets = app._normalize_targets(which) if app.data.dataset is not None else []
    count = len(targets)
    if count:
        hdr_key = ("ctx_norm_scope_header_sel" if selected
                   else "ctx_norm_scope_header_all")
        header = menu.addAction(ui_text(lang, hdr_key).format(count=count))
    else:
        header = menu.addAction(ui_text(lang, "ctx_norm_scope_empty"))
    header.setEnabled(False)
    menu.addSeparator()

    state = app._norm_state(which)
    active = normalization_mod.is_active(state)
    cur_mode = state.get("mode") if active else normalization_mod.MODE_NONE
    mode_pref, range_pref, flip_pref = _ensure_norm_prefs(app)
    sel_mode = cur_mode if active else mode_pref.get(which, normalization_mod.MODE_TIME)
    saved_range = range_pref.get(which)
    is_custom_saved = (
        saved_range is not None
        and (not active or state.get("x_range") == saved_range)
    )

    if coordinate is None:
        act_sel = menu.addAction(ui_text(lang, unavail_key))
        act_sel.setEnabled(False)
    else:
        sel_label = ui_text(lang, "ctx_norm_at_selected_short").format(
            axis=axis, coord=reference % coordinate)
        act_sel = menu.addAction(sel_label, apply_sel_fn)
        act_sel.setCheckable(True)
        act_sel.setChecked(sel_mode == normalization_mod.MODE_TIME)
        act_sel.setEnabled(bool(count))

    vis_range = _visible_x_range(app, which)
    if vis_range is not None:
        vis_txt = normalization_mod.format_range_label(
            vis_range[0], vis_range[1], unit)
        peak_vis_label = ui_text(lang, "ctx_norm_peak_visible").format(
            range=vis_txt)
    else:
        peak_vis_label = ui_text(lang, "ctx_norm_peak_visible_plain")

    act_peak_vis = menu.addAction(
        peak_vis_label,
        lambda _checked=False, w=which: normalize_peak_visible(app, w))
    act_peak_vis.setCheckable(True)
    act_peak_vis.setChecked(
        sel_mode == normalization_mod.MODE_PEAK_RANGE and not is_custom_saved)
    act_peak_vis.setEnabled(bool(count and vis_range is not None))

    act_peak_full = menu.addAction(
        ui_text(lang, "ctx_norm_peak_full"),
        lambda _checked=False, w=which: normalize_peak_full(app, w))
    act_peak_full.setCheckable(True)
    act_peak_full.setChecked(sel_mode == normalization_mod.MODE_PEAK_FULL)
    act_peak_full.setEnabled(bool(count))

    act_win = menu.addAction(
        ui_text(lang, "ctx_norm_window_dialog"),
        lambda _checked=False, w=which: open_normalization_window_dialog(app, w))
    act_win.setCheckable(True)
    act_win.setChecked(
        sel_mode == normalization_mod.MODE_WINDOW
        or (sel_mode == normalization_mod.MODE_PEAK_RANGE and is_custom_saved)
    )
    act_win.setEnabled(bool(count))

    menu.addSeparator()
    if active:
        flip_checked = (state.get("sign_mode") == normalization_mod.SIGN_FLIP_POSITIVE)
    else:
        flip_checked = bool(flip_pref.get(which, False))
    act_flip = menu.addAction(
        ui_text(lang, "norm_flip_positive"),
        lambda _checked=False, w=which: toggle_norm_flip_sign(app, w))
    act_flip.setCheckable(True)
    act_flip.setChecked(flip_checked)

    menu.addSeparator()
    clear_action = menu.addAction(ui_text(lang, "ctx_norm_clear"), clear_fn)
    clear_action.setEnabled(active or bool(state.get("factors")))
    return menu


def add_normalization_menu(app, menu, which):
    """Append the Normalization submenu to a kinetics or spectrum context menu."""
    from PySide6 import QtWidgets

    norm = QtWidgets.QMenu(ui_text(app.lang, "ctx_norm_menu"), menu)
    norm.setObjectName("norm_submenu_" + str(which))
    menu.addMenu(norm)
    populate_normalization_menu(app, norm, which)
    return norm


def show_norm_menu(app, which, global_pos):
    """Show the toolbar Normalization popup menu at ``global_pos``."""
    from PySide6 import QtWidgets

    menu = QtWidgets.QMenu(app)
    menu.setObjectName("norm_toolbar_menu_" + str(which))
    populate_normalization_menu(app, menu, which)
    app._last_norm_menu = menu
    menu.exec_(global_pos)
    return menu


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
        panel = getattr(app, "controls_panel", None)
        sel_indices = []
        if panel is not None:
            getter = getattr(panel, "visible_selected_indices", None)
            if not callable(getter):
                getter = getattr(panel, "selected_indices", None)
            if callable(getter):
                try:
                    sel_indices = list(getter() or ())
                except Exception:       # noqa: BLE001
                    sel_indices = []
        selected_datasets = []
        seen_ids = set()
        for idx in sel_indices:
            try:
                pos = int(idx)
            except (TypeError, ValueError):
                continue
            if not (0 <= pos < len(opened)):
                continue
            ds = opened[pos]
            if id(ds) in seen_ids:
                continue
            seen_ids.add(id(ds))
            selected_datasets.append(ds)
        if len(selected_datasets) == 2 and selected_datasets[0] is not selected_datasets[1]:
            return difference_dialog.open_difference(
                app, selected_datasets[0], selected_datasets[1])
        default_a = 0
        if len(selected_datasets) == 1:
            for i, ds in enumerate(opened):
                if ds is selected_datasets[0]:
                    default_a = i
                    break
        elif getattr(app.data, "dataset", None) is not None:
            for i, ds in enumerate(opened):
                if ds is app.data.dataset:
                    default_a = i
                    break
        default_b = next((i for i in range(len(opened)) if i != default_a), 0)
        selection = difference_dialog.DifferenceSelectDialog(
            app, app, opened, default_a=default_a, default_b=default_b)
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
