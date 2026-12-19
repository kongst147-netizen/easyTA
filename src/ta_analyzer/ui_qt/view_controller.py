# -*- coding: utf-8 -*-
"""Display settings, theme/language sync, plot rendering, ranges, colorbar, and zoom controller."""
import os
import time
from functools import partial

import numpy as np

from ..io import prefs as prefs_mod
from . import normalization as normalization_mod
from .dialogs.onboarding_layout import find_sample_csv_path
from .i18n import L
from .menus_shortcuts import retranslate_menus
from .plotting import (
    PLOT_STYLE_NAMES,
    UNIT_MOD,
    UNIT_OD,
    default_linlog_threshold,
    full_range,
    normalize_time_scale,
    plot_theme_spec,
    plot_to_data_y,
    robust_range,
    sanitize_linlog_threshold,
)
from .state import CURRENT_CURVE_KEY, compatible_curves, ratio_label, signal_scale
from .strings import STRINGS, ui_text
from .theme import CMAP_CHOICES, apply_theme, normalize_theme


def _apply_plot_palette(app):
    """Apply current plot colors to pyqtgraph, panels, controls, and open fit dialogs."""
    import pyqtgraph as pg

    colors = app._plot_spec()
    pg.setConfigOptions(background=colors["axes_bg"], foreground=colors["text"])
    app.heat_panel.apply_plot_colors(colors)
    app.tr_panel.apply_plot_colors(colors)
    app.bl_panel.apply_plot_colors(colors)
    app.controls_panel.apply_colors(colors)
    for dlg in (app._kinetics_fit_dialog, app._global_kinetics_fit_dialog,
                app._peak_tracking_dialog):
        if dlg is not None:
            dlg.set_theme(colors)


def set_theme(app, mode, persist=True):
    """Switch theme in place and refresh QSS, plots, panels, and dialogs."""
    from PySide6 import QtWidgets

    qt_app = QtWidgets.QApplication.instance()
    if qt_app is None:
        raise RuntimeError("QtApp needs a QApplication before changing themes")
    app.theme_mode = normalize_theme(mode)
    app.state.theme = app.theme_mode
    app._sync_dialog_color_attrs()
    apply_theme(qt_app, app.theme_mode, persist=persist)
    _apply_plot_palette(app)
    app._sync_theme_actions()
    popup = getattr(app, "_quick_help_popup", None)
    if popup is not None and callable(getattr(popup, "set_theme", None)):
        try:
            popup.set_theme(app.theme_mode)
        except RuntimeError:
            pass
    overlay = getattr(app, "_onboarding_overlay", None)
    if overlay is not None:
        overlay.set_theme(app.theme_mode)
    app.redraw_all()
    app._resync_avg_band()
    app._update_window_title()
    if app.isVisible():
        app._apply_native_title_bar()


def on_theme_action(app, mode, _checked=False):
    """Handle theme menu action selection."""
    app.set_theme(mode)


def sync_theme_actions(app):
    """Check only the active theme menu action."""
    for mode, action in app._theme_actions.items():
        action.setChecked(mode == app.theme_mode)


def plot_spec(app):
    """Return Plot Style + UI theme color specification dict."""
    return plot_theme_spec(app.theme_mode, app.plot_style)


def sync_plot_style_actions(app):
    """Check only the active plot style menu action."""
    for style_name, action in getattr(app, "_plot_style_actions", {}).items():
        action.setChecked(style_name == app.plot_style)


def on_plot_style_action(app, style_name, _checked=False):
    """Handle plot style menu action selection."""
    app.set_plot_style(style_name)


def set_plot_style(app, style_name, persist=True):
    """Switch Plot Style and trigger full plot redraw."""
    if style_name not in PLOT_STYLE_NAMES:
        return
    app.plot_style = style_name
    if persist:
        prefs_mod.write_prefs(plot_style=app.plot_style)
    app._sync_plot_style_actions()
    _apply_plot_palette(app)
    app.redraw_all()
    app._resync_avg_band()
    app._update_window_title()


def on_language_action(app, code, _checked=False):
    """Handle language menu action selection."""
    app.set_language(code)


def set_language(app, lang, persist=True):
    """Switch interface language and persist preference when requested."""
    if lang not in L:
        return
    app.lang = lang
    app.state.lang = lang
    if persist:
        prefs_mod.write_prefs(lang=app.lang)
    app._retranslate()


def toggle_language(app):
    """Toggle between English and Chinese interface languages."""
    app.set_language("ZH" if app.lang == "EN" else "EN")


def sync_language_actions(app):
    """Check only the active language menu action."""
    for code, action in app._language_actions.items():
        action.setChecked(code == app.lang)


def reset_hover_hint(app):
    """Clear displayed hover hint and reset all panel hover emitter caches."""
    app._hover_hint_text = ""
    app._hover_hint_dataset = getattr(getattr(app, "data", None), "dataset", None)
    emitters = (
        getattr(app, "heat_panel", None),
        getattr(app, "tr_panel", None),
        getattr(getattr(app, "tr_panel", None), "legend_widget", None),
        getattr(app, "bl_panel", None),
        getattr(getattr(app, "bl_panel", None), "legend_widget", None),
        getattr(app, "controls_panel", None),
    )
    for emitter in emitters:
        clear_fn = getattr(emitter, "clear_hover_hint_cache", None)
        if callable(clear_fn):
            clear_fn()


def retranslate(app):
    """Refresh all language-dependent texts across panels, menus, and dialogs."""
    reset_hover_hint(app)
    app._update_window_title()
    app.heat_panel.retranslate(app.lang)
    app.tr_panel.retranslate(app.lang)
    app.bl_panel.retranslate(app.lang)
    retranslate_menus(app)
    app.controls_panel.set_language(app.lang)
    app._sync_language_actions()
    app._update_status()
    app.lang_button.setText(app.LANG_BUTTON_TEXT.get(app.lang, "EN"))
    app.lang_button.setToolTip(
        "Switch language / 切换语言 (current: %s)" % app.lang)
    app.lang_button.setAccessibleName(
        "Language switch (current: %s)" % app.lang)
    popup = getattr(app, "_quick_help_popup", None)
    if popup is not None and callable(getattr(popup, "set_language", None)):
        try:
            popup.set_language(app.lang)
        except RuntimeError:
            pass
    for dlg in (app._kinetics_fit_dialog, app._global_kinetics_fit_dialog,
                app._peak_tracking_dialog):
        if dlg is not None and callable(getattr(dlg, "set_language", None)):
            try:
                dlg.set_language(app.lang)
            except RuntimeError:
                pass
    if app.data.dataset is not None:
        app.redraw_all()
    else:
        app._sync_toolbars()
    app._resync_avg_band()
    overlay = getattr(app, "_onboarding_overlay", None)
    if overlay is not None:
        overlay.set_language(app.lang)


def should_auto_show_onboarding(app):
    """Allow one startup check and keep automated runs opt-in."""
    from .project_io import _smoke_guard_active

    skip = os.environ.get("TA_QT_SKIP_ONBOARDING", "").strip().lower()
    offscreen = os.environ.get("QT_QPA_PLATFORM", "").strip().lower() == "offscreen"
    return not (
        getattr(app, "_onboarding_seen", False)
        or getattr(app, "_onboarding_auto_checked", False)
        or skip in {"1", "true", "yes", "on"}
        or _smoke_guard_active()
        or (offscreen and os.environ.get("TA_QT_FORCE_ONBOARDING") != "1")
    )


def maybe_schedule_onboarding(app):
    """Schedule the first tour after the initial window layout settles."""
    if not should_auto_show_onboarding(app):
        return
    from PySide6 import QtCore

    app._onboarding_auto_checked = True

    def show_if_ready():
        if app.isVisible() and not app.isMinimized() and not app._onboarding_seen:
            show_onboarding_overlay(app)

    QtCore.QTimer.singleShot(80, app, show_if_ready)


def is_onboarding_visible(app):
    overlay = getattr(app, "_onboarding_overlay", None)
    return overlay is not None and overlay.isVisible()


def show_onboarding_overlay(app):
    """Open the tour at step one and record that it has been seen."""
    from .dialogs.onboarding_overlay import OnboardingOverlay

    popup = getattr(app, "_quick_help_popup", None)
    if popup is not None and popup.isVisible():
        popup.hide_programmatic()
    overlay = app._onboarding_overlay
    if overlay is None:
        overlay = OnboardingOverlay(app, lang=app.lang, theme_mode=app.theme_mode)
        overlay.dismissed.connect(partial(hide_onboarding_overlay, app))
        overlay.sample_requested.connect(partial(load_onboarding_sample, app))
        overlay.shortcuts_requested.connect(partial(toggle_quick_help, app))
        overlay.language_requested.connect(partial(toggle_language, app))
        app._onboarding_overlay = overlay
    if not overlay.isVisible():
        for panel in (app.tr_panel, app.bl_panel):
            legend = getattr(panel, "legend_window", None)
            if legend is not None and legend.isVisible():
                app._onboarding_hidden_legends.append(legend)
                legend.hide()
    overlay.sample_path = find_sample_csv_path()
    overlay.set_step(0)
    overlay.show()
    sync_onboarding_overlay_geometry(app)
    overlay.setFocus()
    if not app._onboarding_seen:
        app._onboarding_seen = True
        prefs_mod.write_prefs(onboarding_seen=True)
    return overlay


def hide_onboarding_overlay(app, *, dispose=False):
    """Close the tour and restore the floating legends it temporarily hid."""
    overlay = getattr(app, "_onboarding_overlay", None)
    if overlay is None:
        return
    overlay.hide()
    if dispose:
        app._onboarding_overlay = None
        overlay.deleteLater()
    elif app.isVisible() and not app.isMinimized():
        for legend in app._onboarding_hidden_legends:
            legend.show()
    app._onboarding_hidden_legends.clear()


def sync_onboarding_overlay_geometry(app):
    if not is_onboarding_visible(app):
        return
    overlay = app._onboarding_overlay
    overlay.setGeometry(app.rect())
    overlay.set_sample_available(overlay.sample_path is not None and app.data.dataset is None)
    overlay.reposition()
    overlay.raise_()


def load_onboarding_sample(app):
    """Load the bundled synthetic data behind the open tour."""
    if not is_onboarding_visible(app) or app.data.dataset is not None:
        return
    path = app._onboarding_overlay.sample_path
    if path is not None:
        app.load_paths([path], show_errors=False)
        if app.data.dataset is not None:
            app._mark_workspace_clean()
    sync_onboarding_overlay_geometry(app)


def toggle_quick_help(app, from_anchor_click=False):
    """Toggle the floating ? quick-reference card anchored below help_button."""
    from .dialogs.quick_help import QuickHelpPopup

    if is_onboarding_visible(app):
        hide_onboarding_overlay(app)
    popup = getattr(app, "_quick_help_popup", None)
    if popup is None:
        popup = QuickHelpPopup(
            app,
            lang=getattr(app, "lang", "EN"),
            theme_mode=getattr(app, "theme_mode", "light"),
        )
        app._quick_help_popup = popup
        sig = getattr(popup, "tour_requested", None)
        if sig is not None and callable(getattr(sig, "connect", None)):
            sig.connect(partial(show_onboarding_overlay, app))
    else:
        if from_anchor_click:
            if popup.consume_anchor_dismissal():
                return popup
        else:
            clear_fn = getattr(popup, "clear_anchor_dismissal", None)
            if callable(clear_fn):
                clear_fn()
            else:
                popup.consume_anchor_dismissal()
        if popup.isVisible():
            popup.hide_programmatic()
            return popup
    popup.set_language(getattr(app, "lang", "EN"))
    popup.set_theme(getattr(app, "theme_mode", "light"))
    anchor = getattr(app, "help_button", None) or getattr(app, "lang_button", None)
    if anchor is not None:
        popup.show_anchored(anchor)
    else:
        popup.show()
    return popup


def _fit_status_right_text(app, status_right, full_text):
    """Elide status_right text to its available width so it never clips or squeezes status_label."""
    if not full_text or not hasattr(status_right, "fontMetrics"):
        return full_text
    from PySide6 import QtCore

    w = int(status_right.width()) if hasattr(status_right, "width") else 0
    cw = (
        int(status_right.contentsRect().width())
        if hasattr(status_right, "contentsRect")
        else w
    )
    actual_w = 0
    if w > 0:
        actual_w = (cw - 24) if cw >= w - 2 else (cw - 4)
    est_w = 0
    bar_fn = getattr(app, "statusBar", None)
    bar = bar_fn() if callable(bar_fn) else None
    left_lbl = getattr(app, "status_label", None)
    if bar is not None and left_lbl is not None and bar.width() > 0:
        left_w = max(int(left_lbl.width()), int(left_lbl.sizeHint().width()))
        est_w = int(bar.width()) - left_w - 36
    if actual_w > 0 and est_w > 0:
        avail_w = min(actual_w, est_w)
    else:
        avail_w = max(actual_w, est_w)
    if avail_w <= 0:
        return full_text
    fm = status_right.fontMetrics()
    if fm.horizontalAdvance(full_text) <= avail_w:
        return full_text
    return fm.elidedText(full_text, QtCore.Qt.ElideRight, avail_w)


def refresh_status_right(app):
    """Update only status_right based on dataset state and active hover hint."""
    status_right = getattr(app, "status_right", None)
    if status_right is None:
        return
    table = L.get(app.lang) or L["EN"]
    if app.data.dataset is not None:
        hint = getattr(app, "_hover_hint_text", "")
        if hint:
            full_text = hint
        else:
            full_text = table["status_data"].format(
                name=app.data.dataset.name,
                n_wl=len(app.data.dataset.wavelengths),
                n_t=len(app.data.dataset.times),
            )
    else:
        full_text = table["open_hint"]
    app._status_right_full_text = full_text
    display_text = _fit_status_right_text(app, status_right, full_text)
    if status_right.text() != display_text:
        status_right.setText(display_text)
    set_tip = getattr(status_right, "setToolTip", None)
    if callable(set_tip):
        tip = full_text if display_text != full_text else ""
        if getattr(status_right, "toolTip", lambda: "")() != tip:
            set_tip(tip)


def set_hover_hint(app, hint_key_or_text=""):
    """Update right-column contextual hint without altering status_label."""
    app._hover_hint_dataset = getattr(getattr(app, "data", None), "dataset", None)
    if not hint_key_or_text:
        app._hover_hint_text = ""
    else:
        key = str(hint_key_or_text)
        if key in STRINGS.get(app.lang, {}) or key in STRINGS.get("EN", {}):
            app._hover_hint_text = ui_text(app.lang, key)
        else:
            app._hover_hint_text = key
    refresh_status_right(app)


def sync_dialog_color_attrs(app):
    """Synchronize legacy COLOR_* instance attributes from active theme palette."""
    from . import theme as theme_mod

    palette = theme_mod.PALETTES[app.theme_mode]
    app.COLOR_APP_BG = palette["APP_BG"]
    app.COLOR_PANEL_BG = palette["PANEL_BG"]
    app.COLOR_PLOT_BG = palette["PLOT_BG"]
    app.COLOR_BORDER = palette["BORDER"]
    app.COLOR_TEXT = palette["TEXT"]
    app.COLOR_MUTED = palette["MUTED"]
    app.COLOR_ACCENT = palette["ACCENT"]
    app.COLOR_LOCK_ACTIVE = palette["LOCK_ACTIVE"]
    app.COLOR_FIELD_BG = palette["FIELD_BG"]
    app.COLOR_FIELD_ALT = palette["FIELD_ALT"]
    app.COLOR_TR_CUR = palette["TR_CUR"]
    app.COLOR_BL_CUR = palette["BL_CUR"]
    app.COLOR_MARKER = palette["MARKER"]
    app.COLOR_RETAINED = palette["RETAINED"]


def style_preview_axes(app, ax, title=None):
    """Style a matplotlib preview Axes using the current Plot Style spec."""
    spec = app._plot_spec()
    ax.figure.set_facecolor(spec["figure_bg"])
    ax.set_facecolor(spec["axes_bg"])
    for side in ("top", "right", "left", "bottom"):
        ax.spines[side].set_visible(
            bool(spec["boxed"]) or side in ("left", "bottom"))
        ax.spines[side].set_color(spec["axis"])
        ax.spines[side].set_linewidth(spec["spine_width"])
    ax.tick_params(colors=spec["text"], labelsize=8.5, direction="out",
                   length=3.0, width=0.8, top=bool(spec["boxed"]),
                   right=bool(spec["boxed"]))
    ax.xaxis.label.set_color(spec["text"])
    ax.yaxis.label.set_color(spec["text"])
    ax.set_title("")
    ax.set_axisbelow(True)
    if spec["grid"]:
        ax.grid(True, color=spec["grid_color"], alpha=0.65, linewidth=0.55)
    else:
        ax.grid(False)
    return ax


def redraw_all(app):
    """Redraw heatmap, TR kinetics, BL spectrum, toolbars, and status."""
    if app.data.dataset is None:
        reset_hover_hint(app)
        if app.is_avg_band_active():
            app.cancel_avg_band()
        app.heat_panel.set_placeholder()
        app.heat_panel.set_color_center_zero(
            bool(app.ranges.color_center_zero))
        app.tr_panel.set_placeholder()
        app.tr_panel.set_current_source(None)
        app.tr_panel.render_fit_overlays((), app.state, app._plot_spec())
        app.bl_panel.set_placeholder()
        app.tr_panel._marker.setVisible(False)
        app.bl_panel._marker.setVisible(False)
        app.bl_panel.set_sync_scale_enabled(not app._norm_active("bl"))
        for panel in (app.tr_panel, app.bl_panel):
            if hasattr(panel, "set_can_reset_zoom"):
                panel.set_can_reset_zoom(False)
            if hasattr(panel, "set_retain_enabled"):
                panel.set_retain_enabled(False)
        app._sync_kinetics_fit_actions()
        app._sync_kinetics_fit_history()
        app._sync_global_kinetics_fit()
        app._sync_peak_tracking_dialog()
        sync_menus = getattr(app, "_sync_menu_states", None)
        if callable(sync_menus):
            sync_menus()
        app._update_status()
        sync_onboarding_overlay_geometry(app)
        return
    if app.data.dataset is not getattr(app, "_hover_hint_dataset", None):
        reset_hover_hint(app)
    app.redraw_heatmap()
    app.redraw_tr()
    app.redraw_bl()
    app._sync_toolbars()
    app._sync_sel_entries()
    app._update_status()


def redraw_heatmap(app):
    """Render the 2D TA heatmap panel."""
    app.heat_panel.render(app.data.dataset, app.state, app._plot_spec())


def tr_xlim(app):
    """Return active TR X-axis range (ps), falling back to full dataset range."""
    if app.ranges.tr_xlim is not None:
        return app.ranges.tr_xlim
    return app._current_tr_xlim_default()


def current_tr_xlim_default(app):
    """Compute default TR X-axis limits in ps respecting log scale."""
    times = app._current_tr_times()
    if times.size == 0:
        return (0.0, 1.0)
    if app.view.tr_scale == "log":
        positive = times[times > 0]
        lo = float(positive.min()) if positive.size else 1e-3
        hi = float(times.max()) if times.max() > 0 else 1.0
    else:
        lo, hi = float(times.min()), float(times.max())
    return (lo, hi)


def bl_xlim(app):
    """Return active spectrum X-axis range (nm)."""
    if app.ranges.bl_xlim is not None:
        return app.ranges.bl_xlim
    wavelengths = np.asarray(app.data.dataset.wavelengths, dtype=float)
    return (float(wavelengths.min()), float(wavelengths.max()))


def retained_tr_for_plot(app):
    """Scale and normalize retained kinetics curves for display."""
    scale = signal_scale(app)
    active = app._norm_active("tr")
    result = []
    for times, values, label in compatible_curves(app, "tr"):
        times = np.asarray(times, dtype=float)
        values = np.asarray(values, dtype=float) * scale
        label = str(label)
        if active:
            values = values * float(
                app._curve_norm_scale("tr", values, times, label))
        result.append((times, values, label))
    return result


def _visible_y_slice(axis, values, x_range=None, *, log_x=False):
    """Filter Y values to points inside the visible X range (fallback: all finite)."""
    x = np.asarray(axis, dtype=float).ravel()
    y = np.asarray(values, dtype=float).ravel()
    if x.size != y.size or not x.size:
        return y[np.isfinite(y)]
    mask = np.isfinite(x) & np.isfinite(y)
    if log_x:
        mask = mask & (x > 0.0)
    if x_range is not None and len(x_range) == 2:
        try:
            lo, hi = sorted((float(x_range[0]), float(x_range[1])))
        except (TypeError, ValueError):
            lo, hi = None, None
        if lo is not None and np.isfinite(lo) and np.isfinite(hi):
            tol = max(1e-12, abs(hi - lo) * 1e-12)
            in_win = mask & (x >= lo - tol) & (x <= hi + tol)
            if np.any(in_win):
                return y[in_win]
    return y[mask]


def retained_bl_for_plot(app):
    """Scale and normalize retained spectra for display."""
    scale = signal_scale(app)
    active = app._norm_active("bl")
    result = []
    for wavelengths, values, label in compatible_curves(app, "bl"):
        wavelengths = np.asarray(wavelengths, dtype=float)
        values = np.asarray(values, dtype=float) * scale
        label = str(label)
        if active:
            values = values * float(
                app._curve_norm_scale("bl", values, wavelengths, label))
        result.append((wavelengths, values, label))
    return result


def tr_target_ylim(app):
    """Compute auto Y-axis range for TR plot, or None if unlocked."""
    if not (app.ranges.auto_lock_tr or app.ranges.lock_all_tr):
        return None
    times = app._current_tr_times()
    values = app._apply_tr_norm(
        app._current_tr_values(), times, CURRENT_CURVE_KEY)
    norm_active = app._norm_active("tr")
    xlim = app._tr_xlim() if norm_active else None
    log_x = (getattr(app.view, "tr_scale", "linear") == "log")
    parts = []
    if app.view.show_current_tr and not app._current_curve_hidden("tr"):
        parts.append(
            _visible_y_slice(times, values, xlim, log_x=log_x)
            if norm_active else values)
    if app.ranges.auto_lock_tr:
        return full_range(parts[0]) if parts else None
    for ret_times, retained_values, label in app._retained_tr_for_plot():
        if str(label) in app.retained.tr_hidden:
            continue
        arr = np.asarray(retained_values, dtype=float)
        parts.append(
            _visible_y_slice(ret_times, arr, xlim, log_x=log_x)
            if norm_active else arr)
    if not parts:
        return None
    return full_range(np.concatenate(parts))


def bl_target_ylim(app):
    """Compute auto Y-axis range for spectrum plot, or None if unlocked."""
    if not (app.ranges.auto_lock_bl or app.ranges.lock_all_bl):
        return None
    wavelengths = np.asarray(app.data.dataset.wavelengths, dtype=float)
    norm_active = app._norm_active("bl")
    xlim = app._bl_xlim() if norm_active else None
    parts = []
    if app.view.show_current_bl and not app._current_curve_hidden("bl"):
        cur_vals = app._current_bl_values() * signal_scale(app)
        if norm_active:
            cur_vals = cur_vals * float(
                app._curve_norm_scale(
                    "bl", cur_vals, wavelengths, CURRENT_CURVE_KEY))
            parts.append(_visible_y_slice(wavelengths, cur_vals, xlim))
        else:
            parts.append(cur_vals)
    if app.ranges.auto_lock_bl:
        return full_range(parts[0]) if parts else None
    for ret_wl, retained_values, label in app._retained_bl_for_plot():
        if str(label) in app.retained.bl_hidden:
            continue
        arr = np.asarray(retained_values, dtype=float)
        parts.append(
            _visible_y_slice(ret_wl, arr, xlim) if norm_active else arr)
    if not parts:
        return None
    return full_range(np.concatenate(parts))


def redraw_tr(app):
    """Render TR kinetics curve, retained traces, fit overlays, and marker."""
    if app.data.dataset is None:
        return
    times = app._current_tr_times()
    values = app._apply_tr_norm(
        app._current_tr_values(), times, CURRENT_CURVE_KEY)
    label = app._current_tr_label()
    ylim = app._tr_target_ylim()
    if ylim is not None:
        app.ranges.tr_ylim = ylim
    spec = app._plot_spec()
    app.tr_panel.ylabel_override = app._tr_ylabel()
    norm_tips = (app._curve_norm_tips("tr")
                 if (app._norm_active("tr") and hasattr(app, "_curve_norm_tips"))
                 else None)
    render_kwargs = {"xlim": app._tr_xlim(), "ylim": app.ranges.tr_ylim}
    if norm_tips:
        render_kwargs["norm_tips"] = norm_tips
    app.tr_panel.render(times, values, app._retained_tr_for_plot(),
                        app.state, spec, label, **render_kwargs)
    if hasattr(app.tr_panel, "set_norm_guide"):
        app.tr_panel.set_norm_guide(app._norm_state("tr"), app.state)
    app.tr_panel.set_current_source(app._tr_view_dataset(), label)
    app.tr_panel.update_marker(
        app.data.tr_t_idx if app.data.tr_dataset is not None
        else app.data.t_idx)
    app._render_kinetics_fit_overlays(spec)
    app._sync_kinetics_fit_history()
    app._sync_toolbars()


def redraw_bl(app):
    """Render BL spectrum curve, retained traces, and marker."""
    if app.data.dataset is None:
        return
    wavelengths = np.asarray(app.data.dataset.wavelengths, dtype=float)
    cur_vals = app._current_bl_values() * signal_scale(app)
    if app._norm_active("bl"):
        cur_vals = cur_vals * float(
            app._curve_norm_scale(
                "bl", cur_vals, wavelengths, CURRENT_CURVE_KEY))
    values = cur_vals
    label = app._current_bl_label()
    ylim = app._bl_target_ylim()
    if ylim is not None:
        app.ranges.bl_ylim = ylim
    spec = app._plot_spec()
    app.bl_panel.ylabel_override = app._bl_ylabel()
    norm_tips = (app._curve_norm_tips("bl")
                 if (app._norm_active("bl") and hasattr(app, "_curve_norm_tips"))
                 else None)
    render_kwargs = {"xlim": app._bl_xlim(), "ylim": app.ranges.bl_ylim}
    if norm_tips:
        render_kwargs["norm_tips"] = norm_tips
    app.bl_panel.render(wavelengths, values, app._retained_bl_for_plot(),
                        app.state, spec, label, **render_kwargs)
    if hasattr(app.bl_panel, "set_norm_guide"):
        app.bl_panel.set_norm_guide(app._norm_state("bl"), app.state)
    app.bl_panel.update_marker(app.data.wl_idx)
    app._sync_toolbars()


def sync_toolbars(app):
    """Sync ViewState/RangeState into panel toolbars, menus, and fit actions."""
    for panel in (app.tr_panel, app.bl_panel):
        panel.set_view_state(app.state)
    app.tr_panel.set_tool_state("y_cur", app.ranges.auto_lock_tr)
    app.tr_panel.set_tool_state("y_all", app.ranges.lock_all_tr)
    app.tr_panel.set_tool_state("x_cur", app.ranges.auto_x_tr)
    app.tr_panel.set_tool_state("x_all", app.ranges.lock_all_x_tr)
    app.bl_panel.set_tool_state("y_cur", app.ranges.auto_lock_bl)
    app.bl_panel.set_tool_state("y_all", app.ranges.lock_all_bl)
    app.bl_panel.set_tool_state("x_cur", app.ranges.auto_x_bl)
    app.bl_panel.set_tool_state("x_all", app.ranges.lock_all_x_bl)
    app.tr_panel.set_tool_state("avg", app.is_avg_band_active("tr"))
    app.bl_panel.set_tool_state("avg", app.is_avg_band_active("bl"))
    lang = getattr(app, "lang", "EN")
    has_data = app.data.dataset is not None
    for which, panel, unit in (("tr", app.tr_panel, "ps"),
                               ("bl", app.bl_panel, "nm")):
        if hasattr(panel, "set_norm_state"):
            active = app._norm_active(which)
            if active:
                summary = normalization_mod.format_state_summary(
                    app._norm_state(which), lang=lang, unit_suffix=unit)
                tip = ui_text(lang, "range_tip_norm_active").format(
                    summary=summary)
            else:
                idle_fn = getattr(app, "_norm_idle_tooltip", None)
                tip = idle_fn(which) if callable(idle_fn) else None
            try:
                panel.set_norm_state(
                    active, tooltip=tip, enabled=(has_data or active))
            except TypeError:
                panel.set_norm_state(active, tooltip=tip)
    app.bl_panel.set_sync_scale_enabled(not app._norm_active("bl"))
    can_reset_fn = getattr(app, "can_reset_profile_zoom", None)
    for which, panel in (("tr", app.tr_panel), ("bl", app.bl_panel)):
        if hasattr(panel, "set_can_reset_zoom"):
            can_reset = (can_reset_fn(which) if callable(can_reset_fn)
                         else can_reset_profile_zoom(app, which))
            panel.set_can_reset_zoom(bool(can_reset))
        if hasattr(panel, "set_retain_enabled"):
            panel.set_retain_enabled(has_data)
    app.controls_panel.set_cmap(app.view.cmap_name)
    app._sync_kinetics_fit_actions()
    app._global_kinetics_fit_action.setEnabled(app._global_kinetics_fit_enabled())
    app._sync_peak_tracking_dialog()
    app._sync_unit_actions()
    app._sync_wl_actions()
    app._sync_heatmap_actions()
    sync_menus = getattr(app, "_sync_menu_states", None)
    if callable(sync_menus):
        sync_menus()
    app._update_window_title()
    sync_onboarding_overlay_geometry(app)


def on_cmap_selected(app, name):
    """Update heatmap colormap, persist pref, and refresh heatmap + peak tracking."""
    app.view.cmap_name = str(name)
    prefs_mod.write_prefs(default_cmap=app.view.cmap_name)
    app.controls_panel.set_cmap(app.view.cmap_name)
    app.heat_panel.set_cmap(app.view.cmap_name)
    if app.data.dataset is not None:
        app.redraw_heatmap()
    app._sync_peak_tracking_dialog()
    app._update_window_title()


def on_unit_action(app, unit_label, _checked=False):
    """Switch signal unit between OD and mOD and rescale stored Y/color ranges."""
    new_scale = UNIT_MOD if unit_label == "mOD" else UNIT_OD
    old_scale = app.view.unit_scale
    if new_scale == old_scale:
        return
    ratio = new_scale / old_scale
    app.view.unit_scale = new_scale
    prefs_mod.write_prefs(unit_scale=app.view.unit_scale)
    color_store = getattr(app, "_last_color_range", None)
    if isinstance(color_store, dict) and "" in color_store:
        lo, hi = color_store[""]
        color_store[""] = (float(lo) * ratio, float(hi) * ratio)
    if ratio_label(app):
        app._sync_unit_actions()
        app.redraw_all()
        app._update_window_title()
        return
    ranges = app.ranges
    if ranges.vmin is not None:
        ranges.vmin *= ratio
    if ranges.vmax is not None:
        ranges.vmax *= ratio
    if ranges.tr_ylim is not None and not app._norm_active("tr"):
        ranges.tr_ylim = (ranges.tr_ylim[0] * ratio,
                          ranges.tr_ylim[1] * ratio)
    if ranges.bl_ylim is not None and not app._norm_active("bl"):
        ranges.bl_ylim = (ranges.bl_ylim[0] * ratio,
                          ranges.bl_ylim[1] * ratio)
    pre_norm = getattr(app, "_pre_norm_view", None)
    if isinstance(pre_norm, dict):
        for entry in pre_norm.values():
            if isinstance(entry, dict) and entry.get("ylim") is not None:
                ylo, yhi = entry["ylim"]
                entry["ylim"] = (float(ylo) * ratio, float(yhi) * ratio)
    app._sync_unit_actions()
    app.redraw_all()
    app._resync_avg_band()
    app._update_window_title()


def sync_unit_actions(app):
    """Check only the active signal unit menu action."""
    for action, unit in zip(app._unit_actions, ("OD", "mOD")):
        action.setChecked(
            (app.view.unit_scale == UNIT_MOD) == (unit == "mOD"))


def sync_wl_actions(app):
    """Check only the active wavelength/energy mode menu action."""
    for action, mode in zip(app._wl_actions, ("nm", "eV")):
        action.setChecked(
            str(app.view.wl_mode).lower() == mode.lower())


def on_wl_mode_action(app, mode, _checked=False):
    """Switch wavelength axis display between nm and eV."""
    app.view.wl_mode = "eV" if str(mode).lower() == "ev" else "nm"
    prefs_mod.write_prefs(wl_mode=app.view.wl_mode)
    app._sync_wl_actions()
    if app.data.dataset is not None:
        app.redraw_heatmap()
        app.redraw_bl()
    app._resync_avg_band()
    app._update_window_title()


def ensure_linlog_threshold(app):
    """Initialize a clean dataset-aware t_lin when entering Lin-Log uncustomized."""
    if not getattr(app, "_linlog_threshold_customized", False):
        times = np.array([], dtype=float)
        if app.data.dataset is not None:
            times = app._current_tr_times()
            if times.size == 0:
                times = np.asarray(app.data.dataset.times, dtype=float)
        if times.size > 0:
            app.view.linlog_threshold_ps = default_linlog_threshold(times)
    app.view.linlog_threshold_ps = sanitize_linlog_threshold(
        getattr(app.view, "linlog_threshold_ps", 1.0), 1.0)
    return app.view.linlog_threshold_ps


def on_tr_scale_changed(app, scale):
    """Handle TR kinetics time-axis scale changes (linear / log / linlog)."""
    normalized = normalize_time_scale(scale, default="linear")
    app.view.tr_scale = normalized
    if normalized == "linlog":
        app.view.heatmap_time_scale = "linlog"
        app._ensure_linlog_threshold()
        app._sync_heatmap_actions()
    if app.data.dataset is not None:
        app.redraw_tr()
        if normalized == "linlog":
            app.redraw_heatmap()
    app._sync_toolbars()
    app._resync_avg_band()
    app._update_window_title()


def on_tr_style_changed(app, style):
    """Update TR curve drawing style (Line / Line+Points / Points)."""
    app.view.tr_plot_style = str(style)
    if app.data.dataset is not None:
        app.redraw_tr()
    app._update_window_title()


def on_show_tr_changed(app, visible):
    """Toggle visibility of the current TR kinetics curve."""
    visible = bool(visible)
    app.view.show_current_tr = visible
    if visible:
        app.retained.tr_hidden.discard(CURRENT_CURVE_KEY)
    else:
        app.retained.tr_hidden.add(CURRENT_CURVE_KEY)
    if app.data.dataset is not None:
        app.redraw_tr()
    app._update_window_title()


def on_show_bl_changed(app, visible):
    """Toggle visibility of the current BL spectrum curve."""
    visible = bool(visible)
    app.view.show_current_bl = visible
    if visible:
        app.retained.bl_hidden.discard(CURRENT_CURVE_KEY)
    else:
        app.retained.bl_hidden.add(CURRENT_CURVE_KEY)
    if app.data.dataset is not None:
        app.redraw_bl()
    app._update_window_title()


def on_heatmap_mode_action(app, mode, _checked=False):
    """Switch heatmap time-axis mode between common and per-wavelength."""
    app.view.heatmap_mode = ("individual" if mode == "per_wavelength"
                             else "common")
    app._sync_heatmap_actions()
    if app.data.dataset is not None:
        app.redraw_heatmap()
        app.redraw_bl()
    app._resync_avg_band()
    app._update_window_title()


def on_chirp_mode_action(app, mode, _checked=False):
    """Switch TR kinetics time-axis mode between common and individual."""
    if mode not in ("common", "individual"):
        return
    if mode == "individual" and not app._individual_times_available():
        return
    app.chirp_kinetics_mode = mode
    app.ranges.tr_ylim = None
    if app.data.dataset is not None:
        app.redraw_tr()
    app._resync_avg_band()
    app._update_window_title()


def on_heatmap_scale_action(app, scale, _checked=False):
    """Handle heatmap time-axis scale changes (linear / log / linlog)."""
    normalized = normalize_time_scale(scale, default="linear")
    app.view.heatmap_time_scale = normalized
    if normalized == "linlog":
        app.view.tr_scale = "linlog"
        app._ensure_linlog_threshold()
    app._sync_heatmap_actions()
    if app.data.dataset is not None:
        app.redraw_heatmap()
        if normalized == "linlog":
            app.redraw_tr()
    app._sync_toolbars()
    if normalized == "linlog":
        app._resync_avg_band()
    app._update_window_title()


def on_linlog_threshold_changed(app, threshold_ps, final=False):
    """Apply live or finalized Lin-Log threshold edits to TR and heatmap."""
    t_lin = sanitize_linlog_threshold(
        threshold_ps, getattr(app.view, "linlog_threshold_ps", 1.0))
    app.view.linlog_threshold_ps = t_lin
    app._linlog_threshold_customized = True
    if app.data.dataset is not None:
        app.redraw_tr()
        app.redraw_heatmap()
    app._resync_avg_band()
    if final:
        app._update_window_title()


def edit_linlog_range(app, source=None):
    """Open LinLogRangeDialog to edit t_lin and visible time range together."""
    if app.data.dataset is None:
        return None
    from PySide6 import QtWidgets
    from .dialogs.linlog_range import LinLogRangeDialog

    t_lin = sanitize_linlog_threshold(
        getattr(app.view, "linlog_threshold_ps", 1.0), 1.0)
    cur = None
    if source == "heat":
        cur = app.heat_panel.visible_time_limits()
    else:
        x_cur = app.tr_panel.current_xlim()
        if x_cur and len(x_cur) == 2:
            vals = plot_to_data_y(
                x_cur, app.view.tr_scale, linlog_threshold_ps=t_lin)
            if np.all(np.isfinite(vals)) and float(vals[1]) > float(vals[0]):
                cur = (float(vals[0]), float(vals[1]))
    if (cur is None
            or not np.all(np.isfinite(cur))
            or float(cur[1]) <= float(cur[0])):
        cur = app.ranges.tr_xlim or app._current_tr_xlim_default()
    cur_lo, cur_hi = float(cur[0]), float(cur[1])
    dialog = LinLogRangeDialog(
        app, t_lin, cur_lo, cur_hi, lang=app.lang)
    app._polish_dialog(dialog)
    if dialog.exec() != QtWidgets.QDialog.Accepted:
        return None
    new_t_lin, new_tmin, new_tmax = dialog.result_values()
    new_tmin = float(new_tmin)
    new_tmax = float(new_tmax)
    app.view.linlog_threshold_ps = sanitize_linlog_threshold(
        new_t_lin, t_lin)
    app._linlog_threshold_customized = True
    range_changed = (new_tmin != cur_lo) or (new_tmax != cur_hi)
    if range_changed:
        app.ranges.tr_xlim = (new_tmin, new_tmax)
        app.ranges.auto_x_tr = False
        app.ranges.lock_all_x_tr = False
        app.heat_panel._zoom_limits = None
    app.redraw_tr()
    app.redraw_heatmap()
    app._resync_avg_band()
    app._sync_toolbars()
    app._update_window_title()
    return (app.view.linlog_threshold_ps, new_tmin, new_tmax)


def sync_heatmap_actions(app):
    """Sync heatmap mode/time-scale radio actions and HeatPanel flags."""
    indiv_fn = getattr(app, "_individual_times_available", None)
    indiv_avail = bool(indiv_fn()) if callable(indiv_fn) else False
    for action, mode in zip(app._heatmap_mode_actions,
                            ("common", "per_wavelength")):
        action.setChecked(
            (app.view.heatmap_mode == "individual") == (mode == "per_wavelength"))
        if mode == "per_wavelength":
            action.setEnabled(indiv_avail)
    for action, scale in zip(app._heatmap_scale_actions,
                             ("log", "linear", "linlog")):
        action.setChecked(app.view.heatmap_time_scale == scale)
    if hasattr(app, "heat_panel"):
        app.heat_panel.set_color_center_zero(
            bool(app.ranges.color_center_zero))
        app.heat_panel.set_time_scale(app.view.heatmap_time_scale)


def apply_profile_x_lock(app, which):
    """Apply active X-Cur or X-All range lock to TR or BL and sync heatmap."""
    limits = app._locked_profile_x_range(which)
    if limits is None:
        return
    if which == "tr":
        app.ranges.tr_xlim = limits
        app.redraw_tr()
    else:
        app.ranges.bl_xlim = limits
        app.redraw_bl()
    app._sync_profile_range_to_heatmap()


def locked_profile_x_range(app, which):
    """Compute X-axis bounds for X Cur / X All, or None when unlocked."""
    if app.data.dataset is None:
        return None
    if which == "tr":
        if not (app.ranges.auto_x_tr or app.ranges.lock_all_x_tr):
            return None
        arrays = [app._current_tr_times()]
        if app.ranges.lock_all_x_tr:
            arrays.extend(
                np.asarray(times, dtype=float)
                for times, _values, label in compatible_curves(app, "tr")
                if str(label) not in app.retained.tr_hidden)
        values = np.concatenate(arrays) if arrays else np.array([])
        if app.view.tr_scale == "log":
            values = values[values > 0]
        if values.size == 0:
            return None
        return (float(values.min()), float(values.max()))
    if not (app.ranges.auto_x_bl or app.ranges.lock_all_x_bl):
        return None
    arrays = [np.asarray(app.data.dataset.wavelengths, dtype=float)]
    if app.ranges.lock_all_x_bl:
        arrays.extend(
            np.asarray(wavelengths, dtype=float)
            for wavelengths, _values, label in compatible_curves(app, "bl")
            if str(label) not in app.retained.bl_hidden)
    values = np.concatenate(arrays) if arrays else np.array([])
    if values.size == 0:
        return None
    return (float(values.min()), float(values.max()))


def sync_profile_range_to_heatmap(app):
    """Sync profile X-range updates into the heatmap view."""
    if app.data.dataset is not None:
        app.heat_panel.reset_zoom()
        app.redraw_heatmap()


def toggle_tr_lock(app):
    """Toggle Y Cur auto-fit lock for the TR kinetics panel."""
    app.ranges.lock_all_tr = False
    app.ranges.auto_lock_tr = not app.ranges.auto_lock_tr
    if app.ranges.auto_lock_tr:
        app.auto_tr_y()
    app._sync_toolbars()


def toggle_tr_all(app):
    """Toggle Y All auto-fit lock for the TR kinetics panel."""
    app.ranges.auto_lock_tr = False
    app.ranges.lock_all_tr = not app.ranges.lock_all_tr
    if app.ranges.lock_all_tr:
        app.auto_tr_y()
    app._sync_toolbars()


def toggle_bl_lock(app):
    """Toggle Y Cur auto-fit lock for the BL spectrum panel."""
    app.ranges.lock_all_bl = False
    app.ranges.auto_lock_bl = not app.ranges.auto_lock_bl
    if app.data.dataset is not None:
        app.redraw_bl()
    app._sync_toolbars()


def toggle_bl_all(app):
    """Toggle Y All auto-fit lock for the BL spectrum panel."""
    app.ranges.auto_lock_bl = False
    app.ranges.lock_all_bl = not app.ranges.lock_all_bl
    if app.data.dataset is not None:
        app.redraw_bl()
    app._sync_toolbars()


def toggle_tr_x_cur(app):
    """Toggle X Cur auto-fit lock for the TR kinetics panel."""
    app.ranges.lock_all_x_tr = False
    app.ranges.auto_x_tr = not app.ranges.auto_x_tr
    if app.ranges.auto_x_tr:
        app._apply_profile_x_lock("tr")
    app._sync_toolbars()


def toggle_tr_x_all(app):
    """Toggle X All auto-fit lock for the TR kinetics panel."""
    app.ranges.auto_x_tr = False
    app.ranges.lock_all_x_tr = not app.ranges.lock_all_x_tr
    if app.ranges.lock_all_x_tr:
        app._apply_profile_x_lock("tr")
    app._sync_toolbars()


def toggle_bl_x_cur(app):
    """Toggle X Cur auto-fit lock for the BL spectrum panel."""
    app.ranges.lock_all_x_bl = False
    app.ranges.auto_x_bl = not app.ranges.auto_x_bl
    if app.ranges.auto_x_bl:
        app._apply_profile_x_lock("bl")
    app._sync_toolbars()


def toggle_bl_x_all(app):
    """Toggle X All auto-fit lock for the BL spectrum panel."""
    app.ranges.auto_x_bl = False
    app.ranges.lock_all_x_bl = not app.ranges.lock_all_x_bl
    if app.ranges.lock_all_x_bl:
        app._apply_profile_x_lock("bl")
    app._sync_toolbars()


def auto_tr(app):
    """Reset TR kinetics X-axis limits to the active dataset's time span."""
    if app.data.dataset is None:
        return
    times = app._current_tr_times()
    if app.view.tr_scale == "log":
        positive = times[times > 0]
        lo = float(positive.min()) if positive.size else 1e-3
    else:
        lo = float(times.min())
    app.ranges.tr_xlim = (lo, float(times.max()))
    app.redraw_tr()
    app._sync_profile_range_to_heatmap()


def auto_tr_y(app):
    """Reset TR kinetics Y-axis limits to cover visible current + retained curves."""
    if app.data.dataset is None:
        return
    parts = []
    if app.view.show_current_tr and not app._current_curve_hidden("tr"):
        times = app._current_tr_times()
        parts.append(app._apply_tr_norm(
            app._current_tr_values(), times, CURRENT_CURVE_KEY))
    for _times, values, label in app._retained_tr_for_plot():
        if str(label) in app.retained.tr_hidden:
            continue
        parts.append(np.asarray(values, dtype=float))
    if not parts:
        return
    app.ranges.tr_ylim = full_range(np.concatenate(parts))
    app.redraw_tr()


def auto_bl(app):
    """Reset BL spectrum X-axis limits to the active dataset's wavelength span."""
    if app.data.dataset is None:
        return
    wavelengths = np.asarray(app.data.dataset.wavelengths, dtype=float)
    app.ranges.bl_xlim = (float(wavelengths.min()), float(wavelengths.max()))
    app.redraw_bl()
    app._sync_profile_range_to_heatmap()


def auto_color(app):
    """Reset heatmap color levels to full data range."""
    if app.data.dataset is None:
        return
    data = np.asarray(app.data.dataset.data, dtype=float)
    lo, hi = full_range(data.ravel() * signal_scale(app))
    app.ranges.vmin, app.ranges.vmax = lo, hi
    app.heat_panel.set_color_levels(lo, hi)


def set_color_levels(app, vmin, vmax):
    """Programmatically set heatmap color levels and refresh display."""
    app.ranges.vmin = None if vmin is None else float(vmin)
    app.ranges.vmax = None if vmax is None else float(vmax)
    store = getattr(app, "_last_color_range", None)
    if not isinstance(store, dict):
        store = {}
        app._last_color_range = store
    key = ratio_label(app)
    if (app.ranges.vmin is not None and app.ranges.vmax is not None
            and np.isfinite(app.ranges.vmin) and np.isfinite(app.ranges.vmax)
            and app.ranges.vmin < app.ranges.vmax):
        store[key] = (app.ranges.vmin, app.ranges.vmax)
    elif app.ranges.vmin is None and app.ranges.vmax is None:
        store.pop(key, None)
    if app.data.dataset is not None:
        app.heat_panel.set_color_levels(
            app.ranges.vmin, app.ranges.vmax,
            center_zero=bool(app.ranges.color_center_zero))
    app._update_window_title()


def set_color_center_zero(app, enabled=True):
    """Toggle symmetric-around-zero color normalization on the heatmap colorbar."""
    enabled = bool(enabled)
    if enabled == bool(app.ranges.color_center_zero):
        app.heat_panel.set_color_center_zero(enabled)
        return enabled
    app._push_undo("Toggle Colorbar Center at 0")
    app.ranges.color_center_zero = enabled
    app.heat_panel.set_color_center_zero(enabled)
    app._update_window_title()
    return enabled


def clear_color_range(app):
    """Clear manual colorbar limits and return to automatic scaling."""
    app.ranges.vmin = None
    app.ranges.vmax = None
    store = getattr(app, "_last_color_range", None)
    if isinstance(store, dict):
        store.pop(ratio_label(app), None)
    if app.data.dataset is not None:
        app.redraw_heatmap()
    app._sync_peak_tracking_dialog()
    app._update_window_title()


def _heat_display_values(app):
    z = app.heat_panel.image_values()
    if z is None:
        z = np.asarray(app.data.dataset.data, dtype=float) * signal_scale(app)
    return z


def edit_color_range(app):
    """Open ColorbarRangeDialog to edit heatmap Min/Max levels."""
    if app.data.dataset is None:
        return None
    from PySide6 import QtWidgets
    from .dialogs.colorbar_range import ColorbarRangeDialog

    lo, hi = app.heat_panel.levels()
    z_display = _heat_display_values(app)
    dialog = ColorbarRangeDialog(
        app, z_display, lo, hi,
        unit_scale=signal_scale(app), lang=app.lang, quantity=ratio_label(app),
        center_zero=bool(app.ranges.color_center_zero),
        is_auto=(app.ranges.vmin is None and app.ranges.vmax is None))
    app._polish_dialog(dialog)
    if dialog.exec() != QtWidgets.QDialog.Accepted:
        return None
    new_lo, new_hi, is_auto = dialog.result_range()
    app._push_undo("Set Colorbar Range")
    app.ranges.color_center_zero = bool(dialog.is_center_zero())
    if is_auto:
        app.clear_color_range()
        return None
    if new_lo is not None and new_hi is not None and new_lo < new_hi:
        app.set_color_levels(new_lo, new_hi)
        return (new_lo, new_hi)
    app.heat_panel.set_color_center_zero(bool(app.ranges.color_center_zero))
    app._update_window_title()
    return None


def set_colorbar_symmetric(app):
    """Set colorbar limits to [-M, +M] around zero."""
    if app.data.dataset is None:
        return None
    if app.ranges.vmin is not None or app.ranges.vmax is not None:
        lo, hi = app.heat_panel.levels()
        mag = max(abs(float(lo)), abs(float(hi)))
    else:
        finite = np.asarray(_heat_display_values(app), dtype=float)
        finite = finite[np.isfinite(finite)]
        mag = float(np.max(np.abs(finite))) if finite.size else 1.0
    if not np.isfinite(mag) or mag <= 0.0:
        mag = 1.0
    app._push_undo("Symmetric Colorbar (±Max)")
    app.set_color_levels(-mag, mag)
    return (-mag, mag)


def set_colorbar_symmetric_robust(app):
    """Set colorbar limits to [-M, +M] from 2%–98% quantiles."""
    if app.data.dataset is None:
        return None
    p2, p98 = robust_range(_heat_display_values(app), 2.0, 98.0)
    mag = max(abs(float(p2)), abs(float(p98)))
    if not np.isfinite(mag) or mag <= 0.0:
        mag = 1.0
    app._push_undo("Symmetric 2%–98% Robust Colorbar")
    app.set_color_levels(-mag, mag)
    return (-mag, mag)


def set_colorbar_robust(app):
    """Set colorbar limits to 2%–98% robust quantile range."""
    if app.data.dataset is None:
        return None
    lo, hi = robust_range(_heat_display_values(app), 2.0, 98.0)
    app._push_undo("2%–98% Robust Colorbar")
    app.set_color_levels(lo, hi)
    return (lo, hi)


def reset_colorbar_auto(app):
    """Reset colorbar to automatic min–max range."""
    if app.data.dataset is None:
        return None
    app._push_undo("Reset Colorbar Auto Range")
    app.clear_color_range()
    return app.heat_panel.levels()


def populate_colorbar_menu(app, menu):
    """Populate a QMenu with heatmap colorbar presets, center-0 toggle, and colormaps."""
    menu.clear()
    has_data = app.data.dataset is not None
    act_sym = menu.addAction(
        ui_text(app.lang, "cbar_sym_max"), app.set_colorbar_symmetric)
    act_sym_r = menu.addAction(
        ui_text(app.lang, "cbar_sym_robust"),
        app.set_colorbar_symmetric_robust)
    act_rob = menu.addAction(
        ui_text(app.lang, "cbar_robust"), app.set_colorbar_robust)
    act_rst = menu.addAction(
        ui_text(app.lang, "cbar_reset_auto"), app.reset_colorbar_auto)
    menu.addSeparator()
    act_edit = menu.addAction(
        ui_text(app.lang, "cbar_edit_range"), app._edit_color_range)
    act_center = menu.addAction(ui_text(app.lang, "cbar_center_zero"))
    act_center.setObjectName("action_colorbar_center_zero")
    act_center.setCheckable(True)
    act_center.setChecked(bool(app.ranges.color_center_zero))
    act_center.triggered.connect(
        lambda checked: app.set_color_center_zero(bool(checked)))
    menu.addSeparator()
    cmap_menu = menu.addMenu(ui_text(app.lang, "cbar_colormap"))
    cmap_menu.setObjectName("colorbar_cmap_menu")
    for name in CMAP_CHOICES:
        act = cmap_menu.addAction(name)
        act.setCheckable(True)
        act.setChecked(name == app.view.cmap_name)
        act.triggered.connect(partial(app._on_cmap_selected, name))
    for action in (act_sym, act_sym_r, act_rob, act_rst, act_edit):
        action.setEnabled(has_data)
    return menu


def build_colorbar_menu(app):
    """Build the heatmap colorbar context menu."""
    from PySide6 import QtWidgets

    menu = QtWidgets.QMenu(app)
    menu.setObjectName("colorbar_menu")
    return populate_colorbar_menu(app, menu)


def show_colorbar_context_menu(app, global_pos):
    """Display the colorbar context menu at ``global_pos``."""
    menu = app._build_colorbar_menu()
    app._last_colorbar_menu = menu
    app._last_plot_menu = menu
    menu.exec_(global_pos)


def toggle_bl_scale_sync(app):
    """Sync the current spectrum Y range onto the heatmap colorbar levels."""
    if app.data.dataset is None or app._norm_active("bl"):
        return
    low, high = app.bl_panel.current_ylim()
    low, high = sorted((float(low), float(high)))
    if not (np.isfinite(low) and np.isfinite(high)) or low >= high:
        return
    app.set_color_levels(low, high)


def edit_axis_range(app, which, axis):
    """Prompt for numeric axis limits on the TR or BL plot."""
    if app.data.dataset is None:
        return None
    if which == "tr":
        if axis == "x":
            cur = (app.ranges.tr_xlim
                   or app._current_tr_xlim_default())
            title = "Kinetics Time Range (ps)"
        else:
            cur = (app.ranges.tr_ylim
                   or robust_range(app._apply_tr_norm(
                       app._current_tr_values(),
                       app._current_tr_times())))
            title = "Kinetics Signal Range"
    else:
        if axis == "x":
            cur = (app.ranges.bl_xlim or app._bl_xlim())
            title = "Spectrum Wavelength Range (nm)"
        else:
            cur = (app.ranges.bl_ylim
                   or robust_range(app._apply_bl_norm(
                       app._current_bl_values() * signal_scale(app))))
            title = "Spectrum Signal Range"
    value = app._ask_range(title, *cur)
    if value is None:
        return None
    if which == "tr":
        if axis == "x":
            app.ranges.tr_xlim = value
            app.ranges.auto_x_tr = False
            app.ranges.lock_all_x_tr = False
            app.redraw_tr()
            app._sync_profile_range_to_heatmap()
        else:
            app.ranges.tr_ylim = value
            app.ranges.auto_lock_tr = False
            app.ranges.lock_all_tr = False
            app.redraw_tr()
    else:
        if axis == "x":
            app.ranges.bl_xlim = value
            app.ranges.auto_x_bl = False
            app.ranges.lock_all_x_bl = False
            app.redraw_bl()
            app._sync_profile_range_to_heatmap()
        else:
            app.ranges.bl_ylim = value
            app.ranges.auto_lock_bl = False
            app.ranges.lock_all_bl = False
            app.redraw_bl()
    app._sync_toolbars()
    return value


def edit_heat_axis(app, axis):
    """Prompt for numeric wavelength or time limits on the heatmap axes."""
    if app.data.dataset is None:
        return None
    wavelengths = np.asarray(app.data.dataset.wavelengths, dtype=float)
    if axis == "x":
        cur = app.ranges.bl_xlim or (float(wavelengths.min()),
                                     float(wavelengths.max()))
        title = "Heatmap Wavelength Range (nm)"
    else:
        cur = app.ranges.tr_xlim or app._current_tr_xlim_default()
        title = "Heatmap Time Range (ps)"
    if app.heat_panel.can_reset_zoom():
        cur = (app.heat_panel.view_box.viewRange()[0] if axis == "x"
               else app.heat_panel.visible_time_limits())
    value = app._ask_range(title, *cur)
    if value is None:
        return None
    if axis == "x":
        app.ranges.bl_xlim = value
        app.ranges.auto_x_bl = False
        app.ranges.lock_all_x_bl = False
        app.redraw_bl()
    else:
        app.ranges.tr_xlim = value
        app.ranges.auto_x_tr = False
        app.ranges.lock_all_x_tr = False
        app.redraw_tr()
    app._sync_profile_range_to_heatmap()
    app._sync_toolbars()
    return value


def toggle_box_zoom(app, which):
    """Arm or disarm box-zoom mode on the TR or BL panel."""
    if which == "tr":
        app.tr_box_zoom = not app.tr_box_zoom
        armed = app.tr_box_zoom
        panel = app.tr_panel
    else:
        app.bl_box_zoom = not app.bl_box_zoom
        armed = app.bl_box_zoom
        panel = app.bl_panel
    if armed and app.is_avg_band_active(which):
        app.cancel_avg_band()
    panel.set_box_zoom(armed)
    panel.set_tool_state("box", armed)
    app._sync_toolbars()
    return armed


def apply_box_zoom(app, which, xlo, xhi, ylo, yhi):
    """Commit box-zoom X/Y bounds to the TR or BL panel and sync heatmap."""
    if app.data.dataset is None:
        return None
    if xlo > xhi:
        xlo, xhi = xhi, xlo
    if ylo > yhi:
        ylo, yhi = yhi, ylo
    if which == "tr":
        app.tr_box_zoom = False
        app.ranges.tr_xlim = (float(xlo), float(xhi))
        app.ranges.tr_ylim = (float(ylo), float(yhi))
        app.ranges.auto_lock_tr = False
        app.ranges.lock_all_tr = False
        app.ranges.auto_x_tr = False
        app.ranges.lock_all_x_tr = False
        app.redraw_tr()
    else:
        app.bl_box_zoom = False
        app.ranges.bl_xlim = (float(xlo), float(xhi))
        app.ranges.bl_ylim = (float(ylo), float(yhi))
        app.ranges.auto_lock_bl = False
        app.ranges.lock_all_bl = False
        app.ranges.auto_x_bl = False
        app.ranges.lock_all_x_bl = False
        app.redraw_bl()
    app._sync_profile_range_to_heatmap()
    app._sync_toolbars()
    return (float(xlo), float(xhi), float(ylo), float(yhi))


def on_box_zoom_finished(app, which):
    """Reset box-zoom toolbar state after completion or cancellation."""
    if which == "tr":
        app.tr_box_zoom = False
        app.tr_panel.set_box_zoom(False)
        app.tr_panel.set_tool_state("box", False)
    else:
        app.bl_box_zoom = False
        app.bl_panel.set_box_zoom(False)
        app.bl_panel.set_tool_state("box", False)
    app._sync_toolbars()


def can_reset_profile_zoom(app, which):
    """Return True if the specified profile panel has custom zoom or non-default locks."""
    if app.data.dataset is None:
        return False
    if which == "tr":
        return bool(
            app.ranges.tr_xlim is not None
            or not app.ranges.auto_lock_tr
            or app.ranges.lock_all_tr
            or app.ranges.auto_x_tr
            or app.ranges.lock_all_x_tr
        )
    if which == "bl":
        return bool(
            app.ranges.bl_xlim is not None
            or not app.ranges.auto_lock_bl
            or app.ranges.lock_all_bl
            or app.ranges.auto_x_bl
            or app.ranges.lock_all_x_bl
        )
    return False


def reset_profile_zoom(app, which):
    """Reset profile X/Y zoom to default auto-fit without losing manual heatmap zoom."""
    if app.data.dataset is None:
        return False
    if which == "tr":
        old_xlim = app.ranges.tr_xlim
        old_auto_x = bool(app.ranges.auto_x_tr)
        old_lock_all_x = bool(app.ranges.lock_all_x_tr)
        x_changed = (old_xlim is not None) or old_auto_x or old_lock_all_x
        app.ranges.tr_xlim = None
        app.ranges.auto_x_tr = False
        app.ranges.lock_all_x_tr = False
        app.ranges.auto_lock_tr = True
        app.ranges.lock_all_tr = False
        app.ranges.tr_ylim = None
        app.redraw_tr()
    elif which == "bl":
        old_xlim = app.ranges.bl_xlim
        old_auto_x = bool(app.ranges.auto_x_bl)
        old_lock_all_x = bool(app.ranges.lock_all_x_bl)
        x_changed = (old_xlim is not None) or old_auto_x or old_lock_all_x
        app.ranges.bl_xlim = None
        app.ranges.auto_x_bl = False
        app.ranges.lock_all_x_bl = False
        app.ranges.auto_lock_bl = True
        app.ranges.lock_all_bl = False
        app.ranges.bl_ylim = None
        app.redraw_bl()
    else:
        return False
    if x_changed:
        if app.heat_panel.can_reset_zoom():
            saved_heat_zoom = app.heat_panel._zoom_limits
            app.redraw_heatmap()
            app.heat_panel._zoom_to(saved_heat_zoom)
        else:
            app.redraw_heatmap()
    app._sync_toolbars()
    return True


def capture_pre_press_selection(app, which, seq):
    """Snapshot crosshair indices before a mouse press so double-click can restore."""
    app._pre_press_selection = {
        "which": which,
        "seq": int(seq),
        "time": time.monotonic(),
        "wl_idx": app.data.wl_idx,
        "t_idx": app.data.t_idx,
        "tr_dataset": app.data.tr_dataset,
        "tr_wl_idx": app.data.tr_wl_idx,
        "tr_t_idx": app.data.tr_t_idx,
        "show_crosshair": bool(app.view.show_crosshair),
    }


def _double_click_max_age():
    try:
        from PySide6 import QtWidgets

        interval_ms = QtWidgets.QApplication.doubleClickInterval()
    except Exception:                   # noqa: BLE001
        interval_ms = 400
    return max(float(interval_ms) / 1000.0 + 0.25, 1.0)


def _restore_selection_snapshot(app, snap):
    app.data.wl_idx = snap["wl_idx"]
    app.data.t_idx = snap["t_idx"]
    app.data.tr_dataset = snap["tr_dataset"]
    app.data.tr_wl_idx = snap["tr_wl_idx"]
    app.data.tr_t_idx = snap["tr_t_idx"]
    app.view.show_crosshair = bool(snap["show_crosshair"])


def on_profile_double_click_reset(app, which):
    """Restore pre-press selection (if matching) and reset profile zoom on double-click."""
    snap = getattr(app, "_pre_press_selection", None)
    app._pre_press_selection = None
    panel = app.tr_panel if which == "tr" else app.bl_panel
    restored = False
    if snap is not None and snap.get("which") == which:
        max_age = _double_click_max_age()
        if (int(snap.get("seq", -1)) == int(panel.plot._press_seq)
                and (time.monotonic() - float(snap.get("time", 0.0))) <= max_age):
            _restore_selection_snapshot(app, snap)
            restored = True
    app.reset_profile_zoom(which)
    if restored and app.data.dataset is not None:
        if which == "tr":
            app.redraw_bl()
        else:
            app.redraw_tr()
        app._sync_sel_entries()
        app._update_status()


def on_heat_double_click_reset(app, seq):
    """Restore pre-press crosshair selection when double-clicking the heatmap."""
    snap = getattr(app, "_pre_press_selection", None)
    app._pre_press_selection = None
    if snap is None or snap.get("which") != "heat":
        return
    max_age = _double_click_max_age()
    if (int(snap.get("seq", -1)) == int(seq)
            and int(seq) == int(app.heat_panel.plot._press_seq)
            and (time.monotonic() - float(snap.get("time", 0.0))) <= max_age):
        _restore_selection_snapshot(app, snap)
        app._update_selection_views()
        app._finish_interaction()


def apply_wheel_zoom(app, which, xlim, ylim):
    """Apply cursor-anchored wheel zoom limits to TR or BL and sync heatmap."""
    if app.data.dataset is None:
        return
    if which == "tr":
        if xlim is not None:
            app.ranges.tr_xlim = (float(xlim[0]), float(xlim[1]))
            app.ranges.auto_x_tr = False
            app.ranges.lock_all_x_tr = False
        if ylim is not None:
            app.ranges.tr_ylim = (float(ylim[0]), float(ylim[1]))
            app.ranges.auto_lock_tr = False
            app.ranges.lock_all_tr = False
        app.redraw_tr()
    else:
        if xlim is not None:
            app.ranges.bl_xlim = (float(xlim[0]), float(xlim[1]))
            app.ranges.auto_x_bl = False
            app.ranges.lock_all_x_bl = False
        if ylim is not None:
            app.ranges.bl_ylim = (float(ylim[0]), float(ylim[1]))
            app.ranges.auto_lock_bl = False
            app.ranges.lock_all_bl = False
        app.redraw_bl()
    if xlim is not None:
        app._sync_profile_range_to_heatmap()
    app._sync_toolbars()
