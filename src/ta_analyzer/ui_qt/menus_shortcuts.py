# -*- coding: utf-8 -*-
"""Menu construction, Open Recent MRU submenu, and keyboard/shortcut dispatch."""
from functools import partial
import os

import numpy as np

from ..io import prefs as prefs_mod
from .state import CURRENT_CURVE_KEY
from .strings import ui_text

SWITCH_LOCKS = ("color", "zoom", "tr", "bl", "avg")


def _power_series(app, _checked=False):
    from .dialogs.power_series import open_power

    selected = app.controls_panel.visible_selected_indices()
    return open_power(app, selected if len(selected) > 1 else None)


def _compare_selection(app, _checked=False):
    from .multi_dataset import compare_maps

    compare_maps(app, app.controls_panel.visible_selected_indices())


def new_menu(app, key, visible=True):
    """Create a menu; visible=False builds a hidden QMenu with actions."""
    from PySide6 import QtWidgets

    if visible:
        menu = app.menuBar().addMenu(app.MENU_TITLES[key])
    else:
        menu = QtWidgets.QMenu(app)
        menu.setTitle(app.MENU_TITLES[key])
    menu.setObjectName("menu_" + key)
    app._menus[key] = menu
    return menu


def add_action(app, menu, menu_key, slug, label, handler=None,
               checkable=False, group=None, checked=False, shortcut=None):
    """Add one QAction with the action_<menu>_<slug> objectName contract."""
    from PySide6 import QtCore, QtGui

    action = QtGui.QAction(label, app)
    action.setObjectName("action_%s_%s" % (menu_key, slug))
    if shortcut:
        if isinstance(shortcut, (list, tuple)):
            action.setShortcuts([QtGui.QKeySequence(s) for s in shortcut])
        else:
            action.setShortcut(QtGui.QKeySequence(shortcut))
        action.setShortcutContext(QtCore.Qt.WindowShortcut)
    if checkable:
        action.setCheckable(True)
        if group is not None:
            group.addAction(action)
        action.setChecked(checked)
    if handler is None:
        handler = partial(app._not_implemented, label)
    action.triggered.connect(handler)
    menu.addAction(action)
    app._actions[action.objectName()] = action
    app._action_wiring[action.objectName()] = handler
    return action


def add_cascade(app, menu, menu_key, slug, label):
    """Add a cascade QMenu and register both submenu_<k>_<s> and action_<k>_<s>."""
    from PySide6 import QtWidgets

    submenu = QtWidgets.QMenu(label, menu)
    submenu.setObjectName("submenu_%s_%s" % (menu_key, slug))
    cascade = menu.addMenu(submenu)
    cascade.setObjectName("action_%s_%s" % (menu_key, slug))
    app._actions[cascade.objectName()] = cascade
    return submenu


def add_radio_options(app, submenu, menu_key, slug_prefix, options,
                      checked_index=0, handlers=None):
    """Add an exclusive checkable QActionGroup; options is [(label, slug), ...]."""
    from PySide6 import QtGui

    group = QtGui.QActionGroup(app)
    group.setExclusive(True)
    actions = []
    for index, (label, slug) in enumerate(options):
        handler = handlers[index] if handlers is not None else None
        action = app._add_action(
            submenu, menu_key, slug_prefix + "_" + slug, label,
            handler=handler, checkable=True, group=group,
            checked=(index == checked_index))
        actions.append(action)
    return actions


def open_recent_path(app, kind, path):
    """Open a recent file or project, cleaning up missing entries gracefully."""
    if not path or not os.path.isfile(path):
        from PySide6 import QtWidgets

        key = (prefs_mod.RECENT_PROJECTS_KEY if kind == "project"
               else prefs_mod.RECENT_FILES_KEY)
        prefs_mod.remove_recent_path(key, path)
        rebuild_recent_menu(app)
        lang = getattr(app, "lang", "EN")
        QtWidgets.QMessageBox.warning(
            app,
            ui_text(lang, "recent_missing_title"),
            ui_text(lang, "recent_missing_body").format(path=str(path)),
        )
        return None
    if kind == "project":
        return app.open_project(path)
    return app.load_paths([path])


def clear_recent_paths(app, _checked=False):
    """Clear persisted MRU file/project lists and rebuild the Open Recent menu."""
    prefs_mod.clear_recent_paths()
    rebuild_recent_menu(app)


def rebuild_recent_menu(app):
    """Populate File -> Open Recent submenu from prefs MRU lists."""
    from PySide6 import QtGui

    submenu = getattr(app, "_recent_menu", None)
    if submenu is None:
        return
    submenu.clear()
    lang = getattr(app, "lang", "EN")
    recent_projects = prefs_mod.get_recent_list(prefs_mod.RECENT_PROJECTS_KEY)
    recent_files = prefs_mod.get_recent_list(prefs_mod.RECENT_FILES_KEY)

    idx_counter = 0

    def _numbered_label(path):
        nonlocal idx_counter
        idx_counter += 1
        name = os.path.basename(path) or path
        if idx_counter <= 9:
            return "&%d  %s" % (idx_counter, name)
        return "%d  %s" % (idx_counter, name)

    if recent_projects:
        hdr = submenu.addAction(ui_text(lang, "recent_projects_header"))
        hdr.setEnabled(False)
        for path in recent_projects:
            act = QtGui.QAction(_numbered_label(path), submenu)
            act.setToolTip(path)
            act.setStatusTip(path)
            act.triggered.connect(
                lambda _checked=False, p=path: open_recent_path(app, "project", p))
            submenu.addAction(act)

    if recent_projects and recent_files:
        submenu.addSeparator()

    if recent_files:
        hdr = submenu.addAction(ui_text(lang, "recent_files_header"))
        hdr.setEnabled(False)
        for path in recent_files:
            act = QtGui.QAction(_numbered_label(path), submenu)
            act.setToolTip(path)
            act.setStatusTip(path)
            act.triggered.connect(
                lambda _checked=False, p=path: open_recent_path(app, "file", p))
            submenu.addAction(act)

    has_any = bool(recent_projects or recent_files)
    if not has_any:
        empty_act = submenu.addAction(ui_text(lang, "recent_empty"))
        empty_act.setObjectName("action_file_recent_empty")
        empty_act.setEnabled(False)

    submenu.addSeparator()
    clear_act = QtGui.QAction(ui_text(lang, "clear_recent"), submenu)
    clear_act.setObjectName("action_file_clear_recent")
    clear_act.setEnabled(has_any)
    clear_act.triggered.connect(lambda checked=False: clear_recent_paths(app, checked))
    submenu.addAction(clear_act)
    app._actions["action_file_clear_recent"] = clear_act


def _set_actions_enabled(app, names, enabled):
    actions = getattr(app, "_actions", {})
    flag = bool(enabled)
    for name in names:
        act = actions.get(name)
        if act is not None:
            act.setEnabled(flag)


def can_reset_all_zoom(app):
    """Return True when any plot panel has active zoom or custom axis locks."""
    heat = getattr(app, "heat_panel", None)
    return bool(
        app.can_reset_profile_zoom("tr")
        or app.can_reset_profile_zoom("bl")
        or (heat is not None and heat.can_reset_zoom())
    )


def reset_all_zoom(app):
    """Reset zoom on kinetics, spectrum, and heatmap panels."""
    did_reset = False
    if app.can_reset_profile_zoom("tr"):
        app.reset_profile_zoom("tr")
        did_reset = True
    if app.can_reset_profile_zoom("bl"):
        app.reset_profile_zoom("bl")
        did_reset = True
    heat = getattr(app, "heat_panel", None)
    if heat is not None and heat.can_reset_zoom():
        heat.reset_zoom()
        did_reset = True
    sync = getattr(app, "_sync_menu_states", None)
    if callable(sync):
        sync()
    return did_reset


def _sync_file_menu(app):
    has_data = app.data.dataset is not None
    origin_ok = has_data and not bool(getattr(app, "_origin_export_busy", False))
    _set_actions_enabled(app, (
        "action_file_export_full_dataset",
        "action_file_export_spectrum",
        "action_file_export_kinetics",
        "action_file_save_heatmap",
        "action_file_save_kinetics",
        "action_file_save_spectrum",
        "action_file_export_plots_new_ppt",
        "action_file_export_plots_existing_ppt",
    ), has_data)
    _set_actions_enabled(app, (
        "action_file_origin_heatmap",
        "action_file_origin_kinetics",
        "action_file_origin_spectrum",
    ), origin_ok)


def _sync_edit_menu(app):
    sync_undo = getattr(app, "_sync_undo_actions", None)
    if callable(sync_undo):
        sync_undo()
    has_data = app.data.dataset is not None
    _set_actions_enabled(app, (
        "action_edit_copy_selection",
        "action_edit_copy_kinetics",
        "action_edit_copy_spectrum",
        "action_edit_copy_heatmap",
        "action_edit_copy_image_heatmap",
        "action_edit_copy_image_kinetics",
        "action_edit_copy_image_spectrum",
    ), has_data)
    _set_actions_enabled(
        app,
        ("action_edit_delete_dataset",),
        len(getattr(app.data, "files", ()) or ()) > 0,
    )


def _sync_view_menu(app):
    for attr in ("_sync_unit_actions", "_sync_wl_actions", "_sync_heatmap_actions"):
        fn = getattr(app, attr, None)
        if callable(fn):
            fn()
    _set_actions_enabled(app, ("action_view_reset_all_zoom",),
                         can_reset_all_zoom(app))


def _populate_view_colorbar_submenu(app):
    sub = getattr(app, "_view_colorbar_menu", None)
    pop = getattr(app, "_populate_colorbar_menu", None)
    if sub is not None and callable(pop):
        pop(sub)


def _sync_process_menu(app):
    has_data = app.data.dataset is not None
    _set_actions_enabled(app, (
        "action_analysis_background_correction",
        "action_analysis_chirp_correction",
        "action_analysis_manual_chirp_fit",
        "action_analysis_time_zero_correction",
        "action_analysis_smooth_data",
        "action_analysis_crop_data",
    ), has_data)
    _set_actions_enabled(
        app,
        ("action_process_scaled_difference",),
        len(getattr(app.data, "files", ()) or ()) >= 2,
    )


def _sync_analysis_menu(app):
    has_data = app.data.dataset is not None
    _set_actions_enabled(app, (
        "action_analysis_average_kinetics",
        "action_analysis_average_spectrum",
    ), has_data)
    # Refresh only the action. Reloading fit records on a menu refresh
    # resets the wavelength selected in the open residual map.
    can_fit = getattr(app, "_global_kinetics_fit_enabled", None)
    _set_actions_enabled(app, ("action_analysis_global_kinetics_fit",),
                         can_fit() if callable(can_fit) else has_data)
    for attr in ("_sync_kinetics_fit_actions", "_sync_peak_tracking_dialog"):
        fn = getattr(app, attr, None)
        if callable(fn):
            fn()


def _sync_curves_menu(app):
    has_data = app.data.dataset is not None
    has_tr = bool(getattr(app.retained, "curves", ()))
    has_bl = bool(getattr(app.retained, "spectra", ()))
    _set_actions_enabled(app, (
        "action_retain_retain_kinetics",
        "action_retain_retain_spectrum",
        "action_retain_remove_current_kinetics",
        "action_retain_remove_current_spectrum",
    ), has_data)
    _set_actions_enabled(app, (
        "action_retain_remove_last_kinetics",
        "action_retain_clear_kinetics",
    ), has_tr)
    _set_actions_enabled(app, (
        "action_retain_remove_last_spectrum",
        "action_retain_clear_spectra",
    ), has_bl)


def _populate_curves_norm_submenu(app, which):
    attr = "_curves_norm_tr_menu" if which == "tr" else "_curves_norm_bl_menu"
    sub = getattr(app, attr, None)
    pop = getattr(app, "_populate_normalization_menu", None)
    if sub is not None and callable(pop):
        sub.clear()
        pop(sub, which)


def sync_menu_states(app):
    """Synchronize enabled/checked states across all top-level menus."""
    _sync_file_menu(app)
    _sync_edit_menu(app)
    _sync_view_menu(app)
    _sync_process_menu(app)
    _sync_analysis_menu(app)
    _sync_curves_menu(app)


def build_menu(app):
    """Build the 7 visible menus (plus hidden project menu) and corner bar."""
    from PySide6 import QtCore, QtGui, QtWidgets

    menubar = app.menuBar()
    menubar.setObjectName("menubar")
    menubar.setNativeMenuBar(False)
    lang = getattr(app, "lang", "EN")

    # ---- 1. File ----
    menu_file = app._new_menu("file")
    app._add_action(menu_file, "file", "open", ui_text(lang, "act_file_open"),
                    handler=lambda _checked=False: app.open_files(),
                    shortcut="Ctrl+O")
    menu_file.addSeparator()
    app._add_action(menu_file, "file", "new_project",
                    ui_text(lang, "act_file_new_project"),
                    handler=lambda _checked=False: app.new_project())
    app._add_action(menu_file, "file", "open_pipeline",
                    ui_text(lang, "act_file_open_pipeline"),
                    handler=lambda _checked=False: app.open_project(),
                    shortcut="Ctrl+Shift+O")
    app._recent_menu = app._add_cascade(
        menu_file, "file", "open_recent", ui_text(lang, "open_recent"))
    app._recent_menu.setToolTipsVisible(True)
    app._add_action(menu_file, "file", "save_pipeline",
                    ui_text(lang, "act_file_save_pipeline"),
                    handler=lambda _checked=False: app.save_project(),
                    shortcut="Ctrl+Shift+S")
    app._add_action(menu_file, "file", "save_pipeline_as",
                    ui_text(lang, "save_pipeline_as"),
                    handler=lambda _checked=False: app.save_project_as(),
                    shortcut="Ctrl+Alt+S")
    menu_file.addSeparator()

    export_csv = app._add_cascade(
        menu_file, "file", "export_csv", ui_text(lang, "act_file_export_csv"))
    app._add_action(export_csv, "file", "export_full_dataset",
                    ui_text(lang, "act_file_export_full_dataset"),
                    handler=lambda _checked=False: app.export_full_dataset())
    app._add_action(export_csv, "file", "export_spectrum",
                    ui_text(lang, "act_file_export_spectrum"),
                    handler=lambda _checked=False: app.export_spectrum())
    app._add_action(export_csv, "file", "export_kinetics",
                    ui_text(lang, "act_file_export_kinetics"),
                    handler=lambda _checked=False: app.export_kinetics())

    export_figs = app._add_cascade(
        menu_file, "file", "export_figures",
        ui_text(lang, "act_file_export_figures"))
    app._add_action(export_figs, "file", "save_heatmap",
                    ui_text(lang, "act_file_save_heatmap"),
                    handler=lambda _checked=False: app.save_heatmap_image())
    app._add_action(
        export_figs, "file", "save_kinetics",
        ui_text(lang, "act_file_save_kinetics"),
        handler=lambda _checked=False: app._save_plot_image(
            "kinetics", png_only=False))
    app._add_action(
        export_figs, "file", "save_spectrum",
        ui_text(lang, "act_file_save_spectrum"),
        handler=lambda _checked=False: app._save_plot_image(
            "spectrum", png_only=False))
    export_figs.addSeparator()
    app._add_action(
        export_figs, "file", "export_plots_new_ppt",
        ui_text(lang, "act_file_export_plots_new_ppt"),
        handler=lambda _checked=False: app.export_plots_to_new_ppt())
    app._add_action(
        export_figs, "file", "export_plots_existing_ppt",
        ui_text(lang, "act_file_export_plots_existing_ppt"),
        handler=lambda _checked=False: app.export_plots_to_existing_ppt())

    send_origin = app._add_cascade(
        menu_file, "file", "send_origin",
        ui_text(lang, "act_file_send_origin"))
    app._add_action(
        send_origin, "file", "origin_heatmap",
        ui_text(lang, "act_file_origin_heatmap"),
        handler=lambda _checked=False: app._export_data_to_origin("heatmap"))
    app._add_action(
        send_origin, "file", "origin_kinetics",
        ui_text(lang, "act_file_origin_kinetics"),
        handler=lambda _checked=False: app._export_data_to_origin("kinetics"))
    app._add_action(
        send_origin, "file", "origin_spectrum",
        ui_text(lang, "act_file_origin_spectrum"),
        handler=lambda _checked=False: app._export_data_to_origin("spectrum"))

    menu_file.addSeparator()
    app._add_action(menu_file, "file", "exit", ui_text(lang, "act_file_exit"),
                    handler=lambda _checked=False: app.close())

    rebuild_recent_menu(app)
    for m in (menu_file, export_csv, export_figs, send_origin):
        m.aboutToShow.connect(lambda: _sync_file_menu(app))

    # ---- Hidden Project menu (retained for programmatic callers) ----
    menu_project = app._new_menu("project", visible=False)
    app._add_action(menu_project, "project", "new",
                    ui_text(lang, "act_project_new"),
                    handler=lambda _checked=False: app.new_project())
    app._add_action(menu_project, "project", "open",
                    ui_text(lang, "act_project_open"),
                    handler=lambda _checked=False: app.open_project())
    app._add_action(menu_project, "project", "save",
                    ui_text(lang, "act_project_save"),
                    handler=lambda _checked=False: app.save_project())
    app._add_action(menu_project, "project", "save_as",
                    ui_text(lang, "act_project_save_as"),
                    handler=lambda _checked=False: app.save_project_as())

    # ---- 2. Edit ----
    menu_edit = app._new_menu("edit")
    app._undo_action = app._add_action(
        menu_edit, "pipeline", "undo", ui_text(lang, "act_pipeline_undo"),
        handler=app.undo_workspace, shortcut="Ctrl+Z")
    app._redo_action = app._add_action(
        menu_edit, "pipeline", "redo", ui_text(lang, "act_pipeline_redo"),
        handler=app.redo_workspace, shortcut=["Ctrl+Y", "Ctrl+Shift+Z"])
    app._undo_action.setEnabled(False)
    app._redo_action.setEnabled(False)
    menu_edit.addSeparator()

    copy_data = app._add_cascade(
        menu_edit, "edit", "copy_data", ui_text(lang, "act_edit_copy_data"))
    app._add_action(copy_data, "edit", "copy_selection",
                    ui_text(lang, "act_edit_copy_selection"),
                    handler=lambda _checked=False: app._copy_selection())
    app._add_action(copy_data, "edit", "copy_kinetics",
                    ui_text(lang, "act_edit_copy_kinetics"),
                    handler=lambda _checked=False: app._copy_kinetics())
    app._add_action(copy_data, "edit", "copy_spectrum",
                    ui_text(lang, "act_edit_copy_spectrum"),
                    handler=lambda _checked=False: app._copy_spectrum())
    app._add_action(copy_data, "edit", "copy_heatmap",
                    ui_text(lang, "act_edit_copy_heatmap"),
                    handler=lambda _checked=False: app._copy_heatmap())

    copy_img = app._add_cascade(
        menu_edit, "edit", "copy_image", ui_text(lang, "act_edit_copy_image"))
    app._add_action(
        copy_img, "edit", "copy_image_heatmap",
        ui_text(lang, "act_edit_copy_image_heatmap"),
        handler=lambda _checked=False: app._copy_plot_image("heatmap"))
    app._add_action(
        copy_img, "edit", "copy_image_kinetics",
        ui_text(lang, "act_edit_copy_image_kinetics"),
        handler=lambda _checked=False: app._copy_plot_image("kinetics"))
    app._add_action(
        copy_img, "edit", "copy_image_spectrum",
        ui_text(lang, "act_edit_copy_image_spectrum"),
        handler=lambda _checked=False: app._copy_plot_image("spectrum"))

    menu_edit.addSeparator()
    app._add_action(
        menu_edit, "edit", "delete_dataset",
        ui_text(lang, "act_edit_delete_dataset"),
        handler=lambda _checked=False: app.delete_selected_dataset())
    app._add_action(
        menu_edit, "pipeline", "show_panel",
        ui_text(lang, "act_pipeline_show_panel"),
        handler=lambda _checked=False: app.show_pipeline_panel("history"))
    for m in (menu_edit, copy_data, copy_img):
        m.aboutToShow.connect(lambda: _sync_edit_menu(app))

    # ---- 3. View ----
    menu_view = app._new_menu("view")
    menu_view.setToolTipsVisible(True)
    submenu = app._add_cascade(
        menu_view, "settings", "signal_unit",
        ui_text(lang, "act_settings_signal_unit"))
    app._unit_actions = app._add_radio_options(
        submenu, "settings", "signal_unit", [
            (ui_text(lang, "act_settings_signal_unit_od"), "od"),
            (ui_text(lang, "act_settings_signal_unit_mod"), "mod"),
        ], checked_index=1, handlers=[
            partial(app._on_unit_action, "OD"),
            partial(app._on_unit_action, "mOD"),
        ])
    submenu = app._add_cascade(
        menu_view, "settings", "wavelength_unit",
        ui_text(lang, "act_settings_wavelength_unit"))
    app._wl_actions = app._add_radio_options(
        submenu, "settings", "wavelength_unit", [
            (ui_text(lang, "act_settings_wavelength_unit_nm"), "nm"),
            (ui_text(lang, "act_settings_wavelength_unit_ev"), "ev"),
        ], handlers=[
            partial(app._on_wl_mode_action, "nm"),
            partial(app._on_wl_mode_action, "eV"),
        ])
    heat_scale = app._add_cascade(
        menu_view, "analysis", "heatmap_time_axis_scale",
        ui_text(lang, "act_analysis_heatmap_time_axis_scale"))
    app._heatmap_scale_actions = app._add_radio_options(
        heat_scale, "analysis", "heatmap_time_axis_scale", [
            (ui_text(lang, "act_analysis_heatmap_time_axis_scale_logarithmic"),
             "logarithmic"),
            (ui_text(lang, "act_analysis_heatmap_time_axis_scale_linear"),
             "linear"),
            (ui_text(lang, "act_analysis_heatmap_time_axis_scale_linlog"),
             "linlog"),
        ], handlers=[
            partial(app._on_heatmap_scale_action, "log"),
            partial(app._on_heatmap_scale_action, "linear"),
            partial(app._on_heatmap_scale_action, "linlog"),
        ])
    heatmap_mode = app._add_cascade(
        menu_view, "analysis", "heatmap_mode",
        ui_text(lang, "act_analysis_heatmap_mode"))
    app._heatmap_mode_actions = app._add_radio_options(
        heatmap_mode, "analysis", "heatmap_mode", [
            (ui_text(lang, "act_analysis_heatmap_mode_common"), "common"),
            (ui_text(lang, "act_analysis_heatmap_mode_per_wavelength"),
             "per_wavelength"),
        ], handlers=[
            partial(app._on_heatmap_mode_action, "common"),
            partial(app._on_heatmap_mode_action, "per_wavelength"),
        ])
    menu_view.addSeparator()

    cbar_sub = app._add_cascade(
        menu_view, "view", "colorbar", ui_text(lang, "act_view_colorbar"))
    app._view_colorbar_menu = cbar_sub
    cbar_sub.aboutToShow.connect(lambda: _populate_view_colorbar_submenu(app))
    _populate_view_colorbar_submenu(app)

    locks = app._add_cascade(
        menu_view, "view", "switch_locks", ui_text(lang, "switch_locks"))
    for key in SWITCH_LOCKS:
        app._add_action(
            locks, "view", "switch_" + key, ui_text(lang, "switch_" + key),
            checkable=True, checked=(key in ("color", "avg")),
            handler=lambda _checked: None)
    app._add_action(
        menu_view, "view", "compare_maps", ui_text(lang, "compare_maps"),
        handler=partial(_compare_selection, app))

    app._legend_action = app._add_action(
        menu_view, "settings", "show_legend",
        ui_text(lang, "act_settings_show_legend"),
        handler=app._on_legend_visibility_action,
        checkable=True, checked=True)
    app._legend_action.setToolTip(
        ui_text(lang, "act_settings_show_legend_tooltip"))
    menu_view.addSeparator()
    app._add_action(
        menu_view, "view", "reset_all_zoom",
        ui_text(lang, "act_view_reset_all_zoom"),
        handler=lambda _checked=False: app.reset_all_zoom())
    menu_view.aboutToShow.connect(lambda: _sync_view_menu(app))

    # ---- 4. Process ----
    menu_process = app._new_menu("process")
    app._menus["pipeline"] = menu_process
    app._add_action(
        menu_process, "analysis", "background_correction",
        ui_text(lang, "act_analysis_background_correction"),
        handler=lambda _checked=False: app.open_background_dialog())
    app._add_action(
        menu_process, "analysis", "chirp_correction",
        ui_text(lang, "act_analysis_chirp_correction"),
        handler=lambda _checked=False: app.open_chirp_dialog())
    app._add_action(
        menu_process, "analysis", "manual_chirp_fit",
        ui_text(lang, "act_analysis_manual_chirp_fit"),
        handler=lambda _checked=False: app.open_manual_fit_dialog())
    app._add_action(
        menu_process, "analysis", "time_zero_correction",
        ui_text(lang, "act_analysis_time_zero_correction"),
        handler=lambda _checked=False: app.open_t0_dialog())
    app._add_action(
        menu_process, "analysis", "smooth_data",
        ui_text(lang, "act_analysis_smooth_data"),
        handler=lambda _checked=False: app.open_smooth_dialog())
    app._add_action(
        menu_process, "analysis", "crop_data",
        ui_text(lang, "act_analysis_crop_data"),
        handler=lambda _checked=False: app.open_crop_dialog())
    menu_process.addSeparator()
    app._add_action(
        menu_process, "process", "scaled_difference",
        ui_text(lang, "act_process_scaled_difference"),
        handler=lambda _checked=False: app.open_scaled_difference())

    combine_sub = app._add_cascade(
        menu_process, "process", "combine_csvs",
        ui_text(lang, "act_process_combine_csvs"))
    app._add_action(
        combine_sub, "analysis", "average_multiple",
        ui_text(lang, "act_analysis_average_multiple"),
        handler=lambda _checked=False: app.average_multiple_datasets())
    app._add_action(
        combine_sub, "analysis", "sum_multiple",
        ui_text(lang, "act_analysis_sum_multiple"),
        handler=lambda _checked=False: app.sum_multiple_datasets())
    app._add_action(
        combine_sub, "analysis", "subtract_multiple",
        ui_text(lang, "act_analysis_subtract_multiple"),
        handler=lambda _checked=False: app.subtract_multiple_datasets())

    menu_process.addSeparator()
    app._add_action(
        menu_process, "pipeline", "apply_chirp",
        ui_text(lang, "act_pipeline_apply_chirp"),
        handler=lambda _checked=False: app.show_pipeline_panel("chirp"))

    recipes_sub = app._add_cascade(
        menu_process, "process", "pipeline_recipes",
        ui_text(lang, "act_process_pipeline_recipes"))
    app._menus["pipeline_advanced"] = recipes_sub
    app._add_action(
        recipes_sub, "pipeline", "apply_to_new_files",
        ui_text(lang, "act_pipeline_apply_to_new_files"),
        handler=lambda _checked=False: app.batch_apply_pipeline())
    app._add_action(
        recipes_sub, "pipeline", "replay",
        ui_text(lang, "act_pipeline_replay"),
        handler=lambda _checked=False: app.replay_pipeline(keep_view=True))
    recipes_sub.addSeparator()
    app._add_action(
        recipes_sub, "pipeline", "clear",
        ui_text(lang, "act_pipeline_clear"),
        handler=lambda _checked=False: app.clear_pipeline())
    menu_process.aboutToShow.connect(lambda: _sync_process_menu(app))

    # ---- 5. Analysis ----
    menu_analysis = app._new_menu("analysis")
    app._add_action(
        menu_analysis, "analysis", "average_kinetics",
        ui_text(lang, "act_analysis_average_kinetics"),
        handler=lambda _checked=False: app.average_kinetics())
    app._add_action(
        menu_analysis, "analysis", "average_spectrum",
        ui_text(lang, "act_analysis_average_spectrum"),
        handler=lambda _checked=False: app.average_spectrum())
    menu_analysis.addSeparator()
    app._kinetics_fit_action = app._add_action(
        menu_analysis, "analysis", "kinetics_fit", ui_text(lang, "kinetics_fit"),
        handler=app.open_kinetics_fit_dialog)
    app._kinetics_fit_action.setEnabled(False)
    app._global_kinetics_fit_action = app._add_action(
        menu_analysis, "analysis", "global_kinetics_fit",
        ui_text(lang, "global_kinetics_fit"),
        handler=app.open_global_kinetics_fit_dialog)
    app._global_kinetics_fit_action.setEnabled(False)
    app._peak_tracking_action = app._add_action(
        menu_analysis, "analysis", "peak_tracking",
        ui_text(lang, "peak_tracking"),
        handler=app.open_peak_tracking_dialog)
    app._peak_tracking_action.setEnabled(False)
    app._add_action(menu_analysis, "analysis", "power_series",
                    ui_text(lang, "power_series"), handler=partial(_power_series, app))
    menu_analysis.aboutToShow.connect(lambda: _sync_analysis_menu(app))

    # ---- 6. Curves ----
    menu_curves = app._new_menu("curves")
    app._menus["retain"] = menu_curves
    app._add_action(
        menu_curves, "retain", "retain_kinetics",
        ui_text(lang, "act_retain_retain_kinetics"),
        handler=app.retain_kinetics, shortcut="Ctrl+X")
    app._add_action(
        menu_curves, "retain", "retain_spectrum",
        ui_text(lang, "act_retain_retain_spectrum"),
        handler=app.retain_spectrum, shortcut="Ctrl+S")
    menu_curves.addSeparator()

    norm_tr = app._add_cascade(
        menu_curves, "curves", "norm_kinetics",
        ui_text(lang, "act_curves_norm_kinetics"))
    app._curves_norm_tr_menu = norm_tr
    norm_tr.aboutToShow.connect(
        lambda: _populate_curves_norm_submenu(app, "tr"))
    _populate_curves_norm_submenu(app, "tr")

    norm_bl = app._add_cascade(
        menu_curves, "curves", "norm_spectra",
        ui_text(lang, "act_curves_norm_spectra"))
    app._curves_norm_bl_menu = norm_bl
    norm_bl.aboutToShow.connect(
        lambda: _populate_curves_norm_submenu(app, "bl"))
    _populate_curves_norm_submenu(app, "bl")

    menu_curves.addSeparator()
    app._add_action(
        menu_curves, "retain", "show_all",
        ui_text(lang, "act_retain_show_all"),
        handler=app.show_all_curves)

    remove_hide = app._add_cascade(
        menu_curves, "curves", "remove_hide",
        ui_text(lang, "act_curves_remove_hide"))
    app._add_action(
        remove_hide, "retain", "remove_last_kinetics",
        ui_text(lang, "act_retain_remove_last_kinetics"),
        handler=lambda _checked=False: app.remove_last_retained_kinetics())
    app._add_action(
        remove_hide, "retain", "remove_last_spectrum",
        ui_text(lang, "act_retain_remove_last_spectrum"),
        handler=lambda _checked=False: app.remove_last_retained_spectrum())
    remove_hide.addSeparator()
    app._add_action(
        remove_hide, "retain", "remove_current_kinetics",
        ui_text(lang, "act_retain_remove_current_kinetics"),
        handler=lambda _checked=False: app.remove_current_kinetics())
    app._add_action(
        remove_hide, "retain", "remove_current_spectrum",
        ui_text(lang, "act_retain_remove_current_spectrum"),
        handler=lambda _checked=False: app.remove_current_spectrum())

    app._add_action(
        menu_curves, "retain", "clear_kinetics",
        ui_text(lang, "act_retain_clear_kinetics"),
        handler=app.clear_retained_kinetics)
    app._add_action(
        menu_curves, "retain", "clear_spectra",
        ui_text(lang, "act_retain_clear_spectra"),
        handler=app.clear_retained_spectra)
    menu_curves.aboutToShow.connect(lambda: _sync_curves_menu(app))
    remove_hide.aboutToShow.connect(lambda: _sync_curves_menu(app))

    # ---- 7. Settings ----
    menu_settings = app._new_menu("settings")
    submenu = app._add_cascade(
        menu_settings, "settings", "plot_style",
        ui_text(lang, "act_settings_plot_style"))
    style_options = [
        (ui_text(lang, "act_settings_plot_style_original_modern"),
         "original_modern", "Original Modern"),
        (ui_text(lang, "act_settings_plot_style_nature_classic"),
         "nature_classic", "Nature Classic"),
        (ui_text(lang, "act_settings_plot_style_nature_bright"),
         "nature_bright", "Nature Bright"),
        (ui_text(lang, "act_settings_plot_style_nature_muted"),
         "nature_muted", "Nature Muted"),
    ]
    app._plot_style_actions = {}
    app._plot_style_group = QtGui.QActionGroup(app)
    app._plot_style_group.setExclusive(True)
    for label, slug, style_name in style_options:
        action = app._add_action(
            submenu, "settings", "plot_style_" + slug, label,
            handler=partial(app._on_plot_style_action, style_name),
            checkable=True, group=app._plot_style_group)
        app._plot_style_actions[style_name] = action

    submenu = app._add_cascade(
        menu_settings, "settings", "theme", ui_text(lang, "act_settings_theme"))
    theme_group = QtGui.QActionGroup(app)
    theme_group.setExclusive(True)
    app._theme_actions = {}
    for mode, label_key in (("light", "act_settings_theme_light"),
                            ("dark", "act_settings_theme_dark")):
        action = app._add_action(
            submenu, "settings", "theme_" + mode, ui_text(lang, label_key),
            handler=partial(app._on_theme_action, mode),
            checkable=True, group=theme_group)
        app._theme_actions[mode] = action

    submenu = app._add_cascade(
        menu_settings, "settings", "language",
        ui_text(lang, "act_settings_language"))
    language_group = QtGui.QActionGroup(app)
    language_group.setExclusive(True)
    app._language_actions = {}
    for code, label_key in (("EN", "act_settings_language_en"),
                            ("ZH", "act_settings_language_zh")):
        action = app._add_action(
            submenu, "settings", "language_" + code.lower(),
            ui_text(lang, label_key),
            handler=partial(app._on_language_action, code),
            checkable=True, group=language_group)
        app._language_actions[code] = action

    menu_settings.addSeparator()
    help_action = QtGui.QAction(ui_text(lang, "help_action_label"), app)
    help_action.setObjectName("action_help_quick_ref")
    help_action.setShortcut(QtGui.QKeySequence("F1"))
    help_action.setShortcutContext(QtCore.Qt.WindowShortcut)
    help_action.triggered.connect(
        lambda _checked=False: app.toggle_quick_help(from_anchor_click=False))
    menu_settings.addAction(help_action)
    app._actions[help_action.objectName()] = help_action
    app._action_wiring[help_action.objectName()] = app.toggle_quick_help

    corner_bar = QtWidgets.QWidget(menubar)
    corner_bar.setObjectName("menubar_corner_bar")
    corner_layout = QtWidgets.QHBoxLayout(corner_bar)
    corner_layout.setContentsMargins(6, 6, 10, 4)
    corner_layout.setSpacing(8)

    app.help_button = QtWidgets.QToolButton(corner_bar)
    app.help_button.setObjectName("help_button")
    app.help_button.setText("?")
    app.help_button.setAutoRaise(True)
    app.help_button.setCursor(QtCore.Qt.PointingHandCursor)
    help_tip = ui_text(lang, "help_button_tooltip")
    app.help_button.setAccessibleName(help_tip)
    app.help_button.setToolTip(help_tip)
    app.help_button.clicked.connect(
        lambda _checked=False: app.toggle_quick_help(from_anchor_click=True))

    app.lang_button = QtWidgets.QToolButton(corner_bar)
    app.lang_button.setObjectName("lang_button")
    app.lang_button.setAutoRaise(True)
    app.lang_button.setCursor(QtCore.Qt.PointingHandCursor)
    app.lang_button.setAccessibleName("Language switch")
    app.lang_button.setToolTip("Switch language / 切换语言 (current: EN)")
    app.lang_button.clicked.connect(
        lambda _checked=False: app._toggle_language())

    corner_layout.addWidget(app.help_button, 0, QtCore.Qt.AlignVCenter)
    corner_layout.addWidget(app.lang_button, 0, QtCore.Qt.AlignVCenter)
    menubar.setCornerWidget(corner_bar, QtCore.Qt.TopRightCorner)
    app._menubar_corner_bar = corner_bar

    sync_menu_states(app)


_RETRANSLATABLE_MENUS = (
    ("file", "menu_file"),
    ("project", "menu_project"),
    ("edit", "menu_edit"),
    ("view", "menu_view"),
    ("process", "menu_process"),
    ("analysis", "menu_analysis"),
    ("curves", "menu_curves"),
    ("settings", "menu_settings"),
)

_RETRANSLATABLE_ACTIONS = (
    ("action_file_open", "act_file_open"),
    ("action_file_new_project", "act_file_new_project"),
    ("action_file_open_pipeline", "act_file_open_pipeline"),
    ("action_file_open_recent", "open_recent"),
    ("action_file_save_pipeline", "act_file_save_pipeline"),
    ("action_file_save_pipeline_as", "save_pipeline_as"),
    ("action_file_export_csv", "act_file_export_csv"),
    ("action_file_export_full_dataset", "act_file_export_full_dataset"),
    ("action_file_export_spectrum", "act_file_export_spectrum"),
    ("action_file_export_kinetics", "act_file_export_kinetics"),
    ("action_file_export_figures", "act_file_export_figures"),
    ("action_file_save_heatmap", "act_file_save_heatmap"),
    ("action_file_save_kinetics", "act_file_save_kinetics"),
    ("action_file_save_spectrum", "act_file_save_spectrum"),
    ("action_file_export_plots_new_ppt", "act_file_export_plots_new_ppt"),
    ("action_file_export_plots_existing_ppt", "act_file_export_plots_existing_ppt"),
    ("action_file_send_origin", "act_file_send_origin"),
    ("action_file_origin_heatmap", "act_file_origin_heatmap"),
    ("action_file_origin_kinetics", "act_file_origin_kinetics"),
    ("action_file_origin_spectrum", "act_file_origin_spectrum"),
    ("action_file_exit", "act_file_exit"),
    ("action_project_new", "act_project_new"),
    ("action_project_open", "act_project_open"),
    ("action_project_save", "act_project_save"),
    ("action_project_save_as", "act_project_save_as"),
    ("action_pipeline_undo", "act_pipeline_undo"),
    ("action_pipeline_redo", "act_pipeline_redo"),
    ("action_edit_copy_data", "act_edit_copy_data"),
    ("action_edit_copy_selection", "act_edit_copy_selection"),
    ("action_edit_copy_kinetics", "act_edit_copy_kinetics"),
    ("action_edit_copy_spectrum", "act_edit_copy_spectrum"),
    ("action_edit_copy_heatmap", "act_edit_copy_heatmap"),
    ("action_edit_copy_image", "act_edit_copy_image"),
    ("action_edit_copy_image_heatmap", "act_edit_copy_image_heatmap"),
    ("action_edit_copy_image_kinetics", "act_edit_copy_image_kinetics"),
    ("action_edit_copy_image_spectrum", "act_edit_copy_image_spectrum"),
    ("action_edit_delete_dataset", "act_edit_delete_dataset"),
    ("action_pipeline_show_panel", "act_pipeline_show_panel"),
    ("action_pipeline_apply_chirp", "act_pipeline_apply_chirp"),
    ("action_pipeline_clear", "act_pipeline_clear"),
    ("action_pipeline_replay", "act_pipeline_replay"),
    ("action_pipeline_apply_to_new_files", "act_pipeline_apply_to_new_files"),
    ("action_process_scaled_difference", "act_process_scaled_difference"),
    ("action_process_combine_csvs", "act_process_combine_csvs"),
    ("action_process_pipeline_recipes", "act_process_pipeline_recipes"),
    ("action_analysis_average_multiple", "act_analysis_average_multiple"),
    ("action_analysis_sum_multiple", "act_analysis_sum_multiple"),
    ("action_analysis_subtract_multiple", "act_analysis_subtract_multiple"),
    ("action_analysis_average_kinetics", "act_analysis_average_kinetics"),
    ("action_analysis_average_spectrum", "act_analysis_average_spectrum"),
    ("action_analysis_kinetics_fit", "kinetics_fit"),
    ("action_analysis_global_kinetics_fit", "global_kinetics_fit"),
    ("action_analysis_peak_tracking", "peak_tracking"),
    ("action_analysis_power_series", "power_series"),
    ("action_analysis_chirp_correction", "act_analysis_chirp_correction"),
    ("action_analysis_heatmap_mode", "act_analysis_heatmap_mode"),
    ("action_analysis_heatmap_mode_common", "act_analysis_heatmap_mode_common"),
    ("action_analysis_heatmap_mode_per_wavelength", "act_analysis_heatmap_mode_per_wavelength"),
    ("action_analysis_heatmap_time_axis_scale", "act_analysis_heatmap_time_axis_scale"),
    ("action_analysis_heatmap_time_axis_scale_logarithmic", "act_analysis_heatmap_time_axis_scale_logarithmic"),
    ("action_analysis_heatmap_time_axis_scale_linear", "act_analysis_heatmap_time_axis_scale_linear"),
    ("action_analysis_heatmap_time_axis_scale_linlog", "act_analysis_heatmap_time_axis_scale_linlog"),
    ("action_analysis_manual_chirp_fit", "act_analysis_manual_chirp_fit"),
    ("action_analysis_background_correction", "act_analysis_background_correction"),
    ("action_analysis_time_zero_correction", "act_analysis_time_zero_correction"),
    ("action_analysis_smooth_data", "act_analysis_smooth_data"),
    ("action_analysis_crop_data", "act_analysis_crop_data"),
    ("action_view_switch_locks", "switch_locks"),
    ("action_view_compare_maps", "compare_maps"),
    *(("action_view_switch_" + key, "switch_" + key) for key in SWITCH_LOCKS),
    ("action_view_colorbar", "act_view_colorbar"),
    ("action_view_reset_all_zoom", "act_view_reset_all_zoom"),
    ("action_retain_retain_kinetics", "act_retain_retain_kinetics"),
    ("action_retain_retain_spectrum", "act_retain_retain_spectrum"),
    ("action_curves_norm_kinetics", "act_curves_norm_kinetics"),
    ("action_curves_norm_spectra", "act_curves_norm_spectra"),
    ("action_curves_remove_hide", "act_curves_remove_hide"),
    ("action_retain_remove_current_kinetics", "act_retain_remove_current_kinetics"),
    ("action_retain_remove_current_spectrum", "act_retain_remove_current_spectrum"),
    ("action_retain_remove_last_kinetics", "act_retain_remove_last_kinetics"),
    ("action_retain_remove_last_spectrum", "act_retain_remove_last_spectrum"),
    ("action_retain_clear_kinetics", "act_retain_clear_kinetics"),
    ("action_retain_clear_spectra", "act_retain_clear_spectra"),
    ("action_retain_show_all", "act_retain_show_all"),
    ("action_settings_signal_unit", "act_settings_signal_unit"),
    ("action_settings_signal_unit_od", "act_settings_signal_unit_od"),
    ("action_settings_signal_unit_mod", "act_settings_signal_unit_mod"),
    ("action_settings_wavelength_unit", "act_settings_wavelength_unit"),
    ("action_settings_wavelength_unit_nm", "act_settings_wavelength_unit_nm"),
    ("action_settings_wavelength_unit_ev", "act_settings_wavelength_unit_ev"),
    ("action_settings_plot_style", "act_settings_plot_style"),
    ("action_settings_plot_style_original_modern", "act_settings_plot_style_original_modern"),
    ("action_settings_plot_style_nature_classic", "act_settings_plot_style_nature_classic"),
    ("action_settings_plot_style_nature_bright", "act_settings_plot_style_nature_bright"),
    ("action_settings_plot_style_nature_muted", "act_settings_plot_style_nature_muted"),
    ("action_settings_theme", "act_settings_theme"),
    ("action_settings_theme_light", "act_settings_theme_light"),
    ("action_settings_theme_dark", "act_settings_theme_dark"),
    ("action_settings_language", "act_settings_language"),
    ("action_settings_language_en", "act_settings_language_en"),
    ("action_settings_language_zh", "act_settings_language_zh"),
    ("action_settings_show_legend", "act_settings_show_legend"),
    ("action_help_quick_ref", "help_action_label"),
)


def retranslate_menus(app):
    """Refresh all top-level menus, submenus, actions, tooltips, and MRU entries."""
    lang = getattr(app, "lang", "EN")
    for menu_key, text_key in _RETRANSLATABLE_MENUS:
        menu = getattr(app, "_menus", {}).get(menu_key)
        if menu is not None:
            menu.setTitle(ui_text(lang, text_key))
    actions = getattr(app, "_actions", {})
    for obj_name, text_key in _RETRANSLATABLE_ACTIONS:
        act = actions.get(obj_name)
        if act is not None:
            act.setText(ui_text(lang, text_key))
            sub = act.menu()
            if sub is not None:
                sub.setTitle(ui_text(lang, text_key))
    legend_act = actions.get("action_settings_show_legend")
    if legend_act is not None:
        legend_act.setToolTip(ui_text(lang, "act_settings_show_legend_tooltip"))
    help_btn = getattr(app, "help_button", None)
    if help_btn is not None:
        help_tip = ui_text(lang, "help_button_tooltip")
        help_btn.setToolTip(help_tip)
        help_btn.setAccessibleName(help_tip)
    recent_menu = getattr(app, "_recent_menu", None)
    if recent_menu is not None:
        recent_menu.setTitle(ui_text(lang, "open_recent"))
    rebuild_recent_menu(app)
    _populate_view_colorbar_submenu(app)
    _populate_curves_norm_submenu(app, "tr")
    _populate_curves_norm_submenu(app, "bl")


def is_text_input_focused(widget=None):
    """Return True when keyboard focus is inside an editable/text widget or combo popup."""
    from PySide6 import QtWidgets

    if widget is None:
        widget = QtWidgets.QApplication.focusWidget()
    if widget is None:
        return False
    if QtWidgets.QApplication.activePopupWidget() is not None:
        return True
    cur = widget
    while cur is not None:
        if isinstance(cur, (QtWidgets.QLineEdit, QtWidgets.QAbstractSpinBox,
                            QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit)):
            return True
        if isinstance(cur, QtWidgets.QComboBox):
            view = cur.view()
            if view is not None and view.isVisible():
                return True
        if isinstance(cur, QtWidgets.QAbstractItemView):
            try:
                if cur.state() == QtWidgets.QAbstractItemView.EditingState:
                    return True
            except Exception:       # noqa: BLE001
                pass
        cur = cur.parentWidget()
    return False


def _widget_in(widget, container):
    if widget is None or container is None:
        return False
    return widget is container or container.isAncestorOf(widget)


def _focused_panel_key(app, watched=None):
    from PySide6 import QtWidgets

    focus = QtWidgets.QApplication.focusWidget() or watched
    for key, panel in (("heat", getattr(app, "heat_panel", None)),
                       ("tr", getattr(app, "tr_panel", None)),
                       ("bl", getattr(app, "bl_panel", None)),
                       ("controls", getattr(app, "controls_panel", None))):
        if panel is None:
            continue
        if _widget_in(focus, panel):
            return key
        legend_win = getattr(panel, "legend_window", None)
        if legend_win is not None and _widget_in(focus, legend_win):
            return key
    return None


def _active_tool_cancelled(app):
    is_avg = getattr(app, "is_avg_band_active", None)
    if callable(is_avg) and is_avg():
        app.cancel_avg_band()
        return True
    cancelled = False
    heat = getattr(app, "heat_panel", None)
    if heat is not None:
        if (getattr(heat, "_box_rect", None) is not None
                or getattr(heat, "_navigation_start", None) is not None
                or getattr(heat, "_navigation_mode", None) in ("box", "drag")):
            from PySide6 import QtCore

            heat._set_navigation_mode(None)
            heat.plot.setCursor(QtCore.Qt.ArrowCursor)
            cancelled = True
    for which, attr in (("tr", "tr_box_zoom"), ("bl", "bl_box_zoom")):
        panel = getattr(app, "%s_panel" % which, None)
        if panel is None:
            continue
        if (getattr(panel, "_box_start", None) is not None
                or panel.is_box_zoom()
                or getattr(app, attr, False)):
            panel.set_box_zoom(False)
            setattr(app, attr, False)
            cancelled = True
    if cancelled:
        sync = getattr(app, "_sync_toolbars", None)
        if callable(sync):
            sync()
    return cancelled


def handle_escape(app, watched=None):
    """Hierarchical Esc: exit active box/drag tool first, else reset zoom."""
    if _active_tool_cancelled(app):
        return True
    key = _focused_panel_key(app, watched=watched)
    heat = getattr(app, "heat_panel", None)
    if key == "heat":
        if heat is not None and heat.can_reset_zoom():
            heat.reset_zoom()
            return True
        return False
    if key == "tr":
        if app.can_reset_profile_zoom("tr"):
            app.reset_profile_zoom("tr")
            return True
        return False
    if key == "bl":
        if app.can_reset_profile_zoom("bl"):
            app.reset_profile_zoom("bl")
            return True
        return False
    return reset_all_zoom(app)


def handle_delete(app, watched=None):
    """Focus-aware Delete: remove selected retained curves or selected datasets."""
    if is_text_input_focused():
        return False
    key = _focused_panel_key(app, watched=watched)
    if key == "tr":
        selected = set(app.retained.tr_selected) - {CURRENT_CURVE_KEY}
        if selected and app._remove_selected_retained_curves("tr"):
            return True
        return False
    if key == "bl":
        selected = set(app.retained.bl_selected) - {CURRENT_CURVE_KEY}
        if selected and app._remove_selected_retained_curves("bl"):
            return True
        return False
    if key == "controls":
        if app.controls_panel.selected_indices() or app.controls_panel.current_index() is not None:
            app.delete_selected_dataset()
            return True
    return False


def _step_wavelength_index(dataset, cur_idx, delta):
    wl = np.asarray(dataset.wavelengths, dtype=float)
    n_wl = wl.size
    if n_wl == 0:
        return None
    cur = int(min(max(int(cur_idx or 0), 0), n_wl - 1))
    if n_wl >= 2 and np.any(np.diff(wl) < 0):
        order = np.argsort(wl, kind="stable")
        pos = int(np.flatnonzero(order == cur)[0])
        new_pos = max(0, min(n_wl - 1, pos + int(delta)))
        return int(order[new_pos])
    return int(max(0, min(n_wl - 1, cur + int(delta))))


def step_crosshair(app, axis, delta, auto_repeat=False, watched=None):
    """Step delay time ('t') or wavelength ('wl') by ``delta`` samples."""
    dataset = app.data.dataset
    if dataset is None:
        return False
    app._key_scanning = bool(auto_repeat)
    if axis == "t":
        times = np.asarray(dataset.times, dtype=float)
        n_t = times.size
        if n_t == 0:
            return False
        cur_t = int(app.data.t_idx if app.data.t_idx is not None else 0)
        new_t = max(0, min(n_t - 1, cur_t + int(delta)))
        app.view.show_crosshair = True
        app.data.t_idx = int(new_t)
        if app._tr_view_dataset() is dataset:
            app.data.tr_t_idx = int(new_t)
        app._update_selection_views()
        return True

    if axis == "wl":
        key = _focused_panel_key(app, watched=watched)
        tr_ds = app._tr_view_dataset()
        if key == "tr" and tr_ds is not None and tr_ds is not dataset:
            cur_tr_wl = app._tr_wl_index()
            new_tr_wl = _step_wavelength_index(tr_ds, cur_tr_wl, delta)
            if new_tr_wl is None:
                return False
            app.data.tr_wl_idx = int(new_tr_wl)
            app._update_selection_views()
            return True
        new_wl = _step_wavelength_index(dataset, app.data.wl_idx, delta)
        if new_wl is None:
            return False
        app.view.show_crosshair = True
        app.data.wl_idx = int(new_wl)
        pin_tr = getattr(app, "_pin_tr_view", None)
        if callable(pin_tr):
            pin_tr(wl_idx=int(new_wl))
        else:
            app.data.tr_dataset = dataset
            app.data.tr_wl_idx = int(new_wl)
        app._update_selection_views()
        return True
    return False


def _is_avg_pill_input(app, widget):
    if widget is None:
        return False
    for name in ("bl_panel", "tr_panel"):
        panel = getattr(app, name, None)
        if panel is None:
            continue
        for attr in ("_avg_from_edit", "_avg_to_edit"):
            edit = getattr(panel, attr, None)
            if edit is not None and _widget_in(widget, edit):
                return True
    return False


def handle_key_press(app, event, watched=None):
    """Dispatch Esc, Enter, Delete, and arrow scanning when no modal/text input blocks."""
    from PySide6 import QtCore, QtWidgets
    from .view_controller import is_onboarding_visible

    if QtWidgets.QApplication.activeModalWidget() is not None:
        return False
    if is_onboarding_visible(app):
        app._onboarding_overlay.handle_key_press(event)
        return True
    key = event.key()
    mods = event.modifiers()
    focus = QtWidgets.QApplication.focusWidget() or watched
    if _is_avg_pill_input(app, focus):
        if key == QtCore.Qt.Key_Escape:
            return handle_escape(app, watched=watched)
        if key in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
            is_avg = getattr(app, "is_avg_band_active", None)
            if callable(is_avg) and is_avg():
                app.retain_avg_band()
                return True
        return False
    if is_text_input_focused():
        return False
    if key == QtCore.Qt.Key_Escape:
        return handle_escape(app, watched=watched)
    if key in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
        if not (mods & (QtCore.Qt.ControlModifier | QtCore.Qt.AltModifier
                        | QtCore.Qt.MetaModifier)):
            is_avg = getattr(app, "is_avg_band_active", None)
            if callable(is_avg) and is_avg():
                app.retain_avg_band()
                return True
    if key in (QtCore.Qt.Key_Delete,):
        return handle_delete(app, watched=watched)
    if mods & (QtCore.Qt.ControlModifier | QtCore.Qt.AltModifier | QtCore.Qt.MetaModifier):
        return False
    step = 5 if (mods & QtCore.Qt.ShiftModifier) else 1
    if key == QtCore.Qt.Key_Left:
        return step_crosshair(app, "wl", -step, auto_repeat=event.isAutoRepeat(), watched=watched)
    if key == QtCore.Qt.Key_Right:
        return step_crosshair(app, "wl", step, auto_repeat=event.isAutoRepeat(), watched=watched)
    if key == QtCore.Qt.Key_Down:
        return step_crosshair(app, "t", -step, auto_repeat=event.isAutoRepeat(), watched=watched)
    if key == QtCore.Qt.Key_Up:
        return step_crosshair(app, "t", step, auto_repeat=event.isAutoRepeat(), watched=watched)
    return False


def handle_key_release(app, event, watched=None):
    """Flush deferred curve/fit sync when an auto-repeating arrow scan ends."""
    from PySide6 import QtCore

    if event.isAutoRepeat():
        return False
    if event.key() in (QtCore.Qt.Key_Left, QtCore.Qt.Key_Right,
                       QtCore.Qt.Key_Up, QtCore.Qt.Key_Down):
        if getattr(app, "_key_scanning", False):
            app._key_scanning = False
            app._finish_interaction()
            return True
    return False


def _make_shortcut_filter(app):
    from PySide6 import QtCore, QtWidgets
    from .view_controller import is_onboarding_visible

    class _ShortcutEventFilter(QtCore.QObject):
        def __init__(self, host):
            super().__init__(host)
            self._host = host
            self._in_filter = False

        def eventFilter(self, watched, event):
            etype = event.type()
            if etype == QtCore.QEvent.ShortcutOverride:
                if QtWidgets.QApplication.activeModalWidget() is not None:
                    return False
                if is_onboarding_visible(self._host):
                    event.accept()
                    return True
                if is_text_input_focused():
                    mods = event.modifiers()
                    ctrl = bool(mods & QtCore.Qt.ControlModifier)
                    alt = bool(mods & QtCore.Qt.AltModifier)
                    if ctrl and not alt and event.key() in (
                            QtCore.Qt.Key_Z, QtCore.Qt.Key_Y):
                        event.accept()
                        return True
                return False
            if etype not in (QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease):
                return False
            if self._in_filter:
                return False
            self._in_filter = True
            try:
                handled = (
                    handle_key_press(self._host, event, watched=watched)
                    if etype == QtCore.QEvent.KeyPress
                    else handle_key_release(self._host, event, watched=watched)
                )
            finally:
                self._in_filter = False
            if handled:
                event.accept()
                return True
            return False

    return _ShortcutEventFilter(app)


def install_shortcuts(app):
    """Install keyboard event filters on main window, plots, file list, and legends."""
    flt = _make_shortcut_filter(app)
    app._shortcut_filter = flt
    targets = [
        app,
        getattr(app, "heat_panel", None),
        getattr(getattr(app, "heat_panel", None), "plot", None),
        getattr(app, "tr_panel", None),
        getattr(getattr(app, "tr_panel", None), "plot", None),
        getattr(getattr(app, "tr_panel", None), "_avg_from_edit", None),
        getattr(getattr(app, "tr_panel", None), "_avg_to_edit", None),
        getattr(getattr(app, "tr_panel", None), "legend_window", None),
        getattr(app, "bl_panel", None),
        getattr(getattr(app, "bl_panel", None), "plot", None),
        getattr(getattr(app, "bl_panel", None), "_avg_from_edit", None),
        getattr(getattr(app, "bl_panel", None), "_avg_to_edit", None),
        getattr(getattr(app, "bl_panel", None), "legend_window", None),
        getattr(app, "controls_panel", None),
        getattr(getattr(app, "controls_panel", None), "file_list", None),
    ]
    for widget in targets:
        if widget is not None:
            widget.installEventFilter(flt)
    return flt
