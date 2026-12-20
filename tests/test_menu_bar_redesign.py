# -*- coding: utf-8 -*-
"""Contract, AST, and offscreen Qt integration tests for the 7-menu bar redesign."""
import ast
from functools import partial
import inspect
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

import numpy as np

from ta_analyzer.core.data import Dataset
from ta_analyzer.io import prefs as prefs_mod
from ta_analyzer.ui_qt import (
    menus_shortcuts,
    normalization as normalization_mod,
    plot_actions,
    strings,
    view_controller,
)
from ta_analyzer.ui_qt.state import AppState
from tests.test_app_decoupling import (
    APP_PATH,
    SYNTHETIC_CSV,
    UI_QT_DIR,
    _imported_modules,
    _parse_ast,
    _undefined_module_globals,
)

_QT_AVAILABLE = False
_QT_SKIP_REASON = "PySide6.QtWidgets is unavailable"
try:
    from PySide6 import QtCore, QtGui, QtWidgets

    _QT_AVAILABLE = True
except Exception as _exc:  # pragma: no cover - depends on host Qt DLLs
    _QT_SKIP_REASON = f"PySide6 unavailable in this environment: {_exc}"


_MENU_REDESIGN_KEYS = (
    "menu_file",
    "menu_project",
    "menu_edit",
    "menu_view",
    "menu_process",
    "menu_analysis",
    "menu_curves",
    "menu_settings",
    "act_file_open",
    "act_file_new_project",
    "act_file_open_pipeline",
    "open_recent",
    "act_file_save_pipeline",
    "save_pipeline_as",
    "act_file_export_csv",
    "act_file_export_full_dataset",
    "act_file_export_spectrum",
    "act_file_export_kinetics",
    "act_file_export_figures",
    "act_file_save_heatmap",
    "act_file_save_kinetics",
    "act_file_save_spectrum",
    "act_file_export_plots_new_ppt",
    "act_file_export_plots_existing_ppt",
    "act_file_send_origin",
    "act_file_origin_heatmap",
    "act_file_origin_kinetics",
    "act_file_origin_spectrum",
    "act_file_exit",
    "act_pipeline_undo",
    "act_pipeline_redo",
    "act_edit_copy_data",
    "act_edit_copy_selection",
    "act_edit_copy_kinetics",
    "act_edit_copy_spectrum",
    "act_edit_copy_heatmap",
    "act_edit_copy_image",
    "act_edit_copy_image_heatmap",
    "act_edit_copy_image_kinetics",
    "act_edit_copy_image_spectrum",
    "act_edit_delete_dataset",
    "act_pipeline_show_panel",
    "act_view_colorbar",
    "act_view_reset_all_zoom",
    "act_process_scaled_difference",
    "act_process_combine_csvs",
    "act_process_pipeline_recipes",
    "act_curves_norm_kinetics",
    "act_curves_norm_spectra",
    "act_curves_remove_hide",
    "help_action_label",
)


def _make_dataset(name, seed=0):
    rng = np.random.default_rng(seed)
    times = np.array([-1.0, 0.0, 0.5, 2.0, 10.0, 50.0], dtype=float)
    wavelengths = np.array([450.0, 500.0, 550.0, 600.0, 650.0], dtype=float)
    data = 0.01 * rng.standard_normal((wavelengths.size, times.size))
    data[2, 2:] += 0.04 * np.exp(-np.maximum(times[2:], 0.0) / 10.0)
    return Dataset.derived(times, wavelengths, data, name)


class MenuBarContractTests(unittest.TestCase):
    def test_strings_en_zh_parity_and_menu_keys(self):
        en = strings.STRINGS["EN"]
        zh = strings.STRINGS["ZH"]
        self.assertEqual(set(en.keys()), set(zh.keys()))
        for lang_code, table in (("EN", en), ("ZH", zh)):
            for key, val in table.items():
                self.assertTrue(
                    str(val).strip(), f"Empty string for {lang_code}.{key}"
                )
        for key in _MENU_REDESIGN_KEYS:
            self.assertIn(key, en)
            self.assertIn(key, zh)

    def test_menu_order_titles_and_ast_boundaries(self):
        app_src, app_tree = _parse_ast(APP_PATH)
        qt_app_cls = next(
            node
            for node in app_tree.body
            if isinstance(node, ast.ClassDef) and node.name == "QtApp"
        )
        class_consts = {}
        for item in qt_app_cls.body:
            if isinstance(item, ast.Assign):
                for target in item.targets:
                    if isinstance(target, ast.Name) and target.id in (
                        "MENU_ORDER",
                        "MENU_TITLES",
                    ):
                        class_consts[target.id] = ast.literal_eval(item.value)

        menu_order = class_consts["MENU_ORDER"]
        menu_titles = class_consts["MENU_TITLES"]
        self.assertEqual(
            menu_order,
            ("file", "edit", "view", "process", "analysis", "curves", "settings"),
        )
        for key in menu_order + ("project",):
            self.assertIn(key, menu_titles)

        self.assertLessEqual(len(app_src.splitlines()), 2200)
        self.assertEqual(_undefined_module_globals(app_tree), [])

        for rel in ("menus_shortcuts.py", "view_controller.py"):
            path = os.path.join(UI_QT_DIR, rel)
            _src, tree = _parse_ast(path)
            for node in tree.body:
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    self.assertNotIn("PySide6", ast.unparse(node))
            for imp_name, lineno in _imported_modules(tree):
                self.assertNotIn(
                    "app", imp_name.split("."), f"{rel}:{lineno} imports {imp_name}"
                )
            self.assertEqual(_undefined_module_globals(tree), [])


def _invoke_slot(slot, args):
    try:
        sig = inspect.signature(slot)
    except (TypeError, ValueError):
        return slot(*args)
    params = sig.parameters.values()
    has_var = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
    pos = [
        p
        for p in params
        if p.kind
        in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        )
    ]
    if has_var:
        fn = slot.func if isinstance(slot, partial) else slot
        if isinstance(fn, mock.NonCallableMock) or type(fn).__name__ in (
            "Mock",
            "MagicMock",
        ):
            return slot()
        return slot(*args)
    return slot(*args[: len(pos)])


class _FakeSignal:
    def __init__(self):
        self._slots = []

    def connect(self, slot):
        self._slots.append(slot)

    def emit(self, *args):
        for slot in list(self._slots):
            _invoke_slot(slot, args)


class _FakeKeySequence:
    PortableText = 1

    def __init__(self, text=""):
        self._text = text._text if isinstance(text, _FakeKeySequence) else str(text or "")

    def toString(self, _fmt=None):
        return self._text


class _FakeActionGroup:
    def __init__(self, parent=None):
        self._parent = parent
        self._exclusive = False
        self._actions = []

    def setExclusive(self, value):
        self._exclusive = bool(value)

    def addAction(self, action):
        action._group = self
        if action not in self._actions:
            self._actions.append(action)


class _FakeAction:
    def __init__(self, text="", parent=None, *, submenu=None, separator=False):
        self._text = str(text)
        self._parent = parent
        self._submenu = submenu
        self._separator = bool(separator)
        self._object_name = ""
        self._tool_tip = ""
        self._status_tip = ""
        self._enabled = True
        self._checkable = False
        self._checked = False
        self._shortcuts = []
        self._shortcut_context = None
        self._group = None
        self.triggered = _FakeSignal()

    def setObjectName(self, name):
        self._object_name = str(name)

    def objectName(self):
        return self._object_name

    def setText(self, text):
        self._text = str(text)

    def text(self):
        return self._text

    def setToolTip(self, text):
        self._tool_tip = str(text)

    def toolTip(self):
        return self._tool_tip

    def setStatusTip(self, text):
        self._status_tip = str(text)

    def setEnabled(self, value):
        self._enabled = bool(value)

    def isEnabled(self):
        return self._enabled

    def setCheckable(self, value):
        self._checkable = bool(value)

    def isCheckable(self):
        return self._checkable

    def setChecked(self, value):
        self._checked = bool(value)

    def isChecked(self):
        return self._checked

    def setShortcut(self, seq):
        self._shortcuts = [seq] if seq is not None else []

    def setShortcuts(self, seqs):
        self._shortcuts = list(seqs)

    def shortcuts(self):
        return list(self._shortcuts)

    def setShortcutContext(self, ctx):
        self._shortcut_context = ctx

    def menu(self):
        return self._submenu

    def isSeparator(self):
        return self._separator

    def trigger(self):
        if not self._enabled or self._separator:
            return
        if self._checkable:
            if self._group is not None and self._group._exclusive:
                for sibling in self._group._actions:
                    if sibling is not self:
                        sibling._checked = False
                self._checked = True
            else:
                self._checked = not self._checked
            self.triggered.emit(self._checked)
        else:
            self.triggered.emit()


class _FakeMenu:
    def __init__(self, title_or_parent="", parent=None):
        if isinstance(title_or_parent, str):
            self._title = title_or_parent
            self._parent = parent
        else:
            self._title = ""
            self._parent = title_or_parent
        self._object_name = ""
        self._tool_tips_visible = False
        self._actions = []
        self.aboutToShow = _FakeSignal()

    def setTitle(self, title):
        self._title = str(title)

    def title(self):
        return self._title

    def setObjectName(self, name):
        self._object_name = str(name)

    def objectName(self):
        return self._object_name

    def setToolTipsVisible(self, visible):
        self._tool_tips_visible = bool(visible)

    def addAction(self, first, slot=None):
        if isinstance(first, _FakeAction):
            act = first
            if slot is not None:
                act.triggered.connect(slot)
        else:
            act = _FakeAction(str(first), parent=self)
            if slot is not None:
                act.triggered.connect(slot)
        self._actions.append(act)
        return act

    def addMenu(self, menu_or_title):
        if isinstance(menu_or_title, _FakeMenu):
            act = _FakeAction(
                menu_or_title.title(), parent=self, submenu=menu_or_title
            )
            self._actions.append(act)
            return act
        sub = _FakeMenu(str(menu_or_title), parent=self)
        act = _FakeAction(sub.title(), parent=self, submenu=sub)
        self._actions.append(act)
        return sub

    def addSeparator(self):
        sep = _FakeAction("", parent=self, separator=True)
        self._actions.append(sep)
        return sep

    def clear(self):
        self._actions.clear()

    def actions(self):
        return list(self._actions)


class _FakeMenuBar:
    def __init__(self):
        self._object_name = ""
        self._native = True
        self._actions = []
        self._corner_widgets = {}

    def setObjectName(self, name):
        self._object_name = str(name)

    def objectName(self):
        return self._object_name

    def setNativeMenuBar(self, value):
        self._native = bool(value)

    def addMenu(self, title):
        sub = _FakeMenu(str(title), parent=self)
        act = _FakeAction(sub.title(), parent=self, submenu=sub)
        self._actions.append(act)
        return sub

    def actions(self):
        return list(self._actions)

    def setCornerWidget(self, widget, corner=None):
        self._corner_widgets[corner] = widget


class _FakeWidget:
    def __init__(self, *_args):
        self._object_name = ""

    def setObjectName(self, name):
        self._object_name = str(name)

    def objectName(self):
        return self._object_name


class _FakeHBoxLayout:
    def __init__(self, *_args):
        self._widgets = []

    def setContentsMargins(self, *_args):
        pass

    def setSpacing(self, _spacing):
        pass

    def addWidget(self, widget, *_args):
        self._widgets.append(widget)


class _FakeToolButton(_FakeWidget):
    def __init__(self, *args):
        super().__init__(*args)
        self._text = ""
        self._tool_tip = ""
        self._accessible_name = ""
        self.clicked = _FakeSignal()

    def setText(self, text):
        self._text = str(text)

    def text(self):
        return self._text

    def setToolTip(self, tip):
        self._tool_tip = str(tip)

    def toolTip(self):
        return self._tool_tip

    def setAccessibleName(self, name):
        self._accessible_name = str(name)

    def accessibleName(self):
        return self._accessible_name

    def setAutoRaise(self, _value):
        pass

    def setCursor(self, _cursor):
        pass


def _fake_pyside_modules():
    qt_ns = types.SimpleNamespace(
        WindowShortcut=1,
        PointingHandCursor=2,
        AlignVCenter=3,
        TopRightCorner=4,
        ArrowCursor=0,
    )
    qtcore = types.SimpleNamespace(Qt=qt_ns)
    qtgui = types.SimpleNamespace(
        QAction=_FakeAction,
        QActionGroup=_FakeActionGroup,
        QKeySequence=_FakeKeySequence,
    )
    qtwidgets = types.SimpleNamespace(
        QMenu=_FakeMenu,
        QWidget=_FakeWidget,
        QHBoxLayout=_FakeHBoxLayout,
        QToolButton=_FakeToolButton,
    )
    pyside = types.SimpleNamespace(QtCore=qtcore, QtGui=qtgui, QtWidgets=qtwidgets)
    return {
        "PySide6": pyside,
        "PySide6.QtCore": qtcore,
        "PySide6.QtGui": qtgui,
        "PySide6.QtWidgets": qtwidgets,
    }


def _make_fake_app(lang="EN"):
    state = AppState()
    menubar = _FakeMenuBar()
    heat_panel = types.SimpleNamespace(
        can_reset=False,
        _zoom_limits=None,
        can_reset_zoom=lambda: heat_panel.can_reset,
        reset_zoom=mock.Mock(
            side_effect=lambda: setattr(heat_panel, "can_reset", False)
        ),
        _zoom_to=mock.Mock(),
        set_color_center_zero=mock.Mock(),
        set_time_scale=mock.Mock(),
    )
    app = types.SimpleNamespace(
        state=state,
        data=state.data,
        view=state.view,
        ranges=state.ranges,
        retained=state.retained,
        lang=lang,
        MENU_TITLES={
            "file": "File",
            "project": "Project",
            "edit": "Edit",
            "view": "View",
            "process": "Process",
            "analysis": "Analysis",
            "curves": "Curves",
            "settings": "Settings",
        },
        _menus={},
        _actions={},
        _action_wiring={},
        _undo_stack=[],
        _redo_stack=[],
        _origin_export_busy=False,
        _norm_mode_pref={
            "tr": normalization_mod.MODE_TIME,
            "bl": normalization_mod.MODE_TIME,
        },
        _norm_range_pref={"tr": None, "bl": None},
        _norm_flip_pref={"tr": False, "bl": False},
        kinetics_norm=normalization_mod.empty_state(),
        spectrum_norm=normalization_mod.empty_state(),
        _pre_norm_view={"tr": None, "bl": None},
        added_actions=[],
        heat_panel=heat_panel,
        tr_panel=None,
        bl_panel=None,
        menuBar=lambda: menubar,
        addAction=lambda act: app.added_actions.append(act),
        open_files=mock.Mock(),
        new_project=mock.Mock(),
        open_project=mock.Mock(),
        save_project=mock.Mock(),
        save_project_as=mock.Mock(),
        export_full_dataset=mock.Mock(),
        export_spectrum=mock.Mock(),
        export_kinetics=mock.Mock(),
        save_heatmap_image=mock.Mock(),
        _save_plot_image=mock.Mock(),
        export_plots_to_new_ppt=mock.Mock(),
        export_plots_to_existing_ppt=mock.Mock(),
        _export_data_to_origin=mock.Mock(),
        close=mock.Mock(),
        undo_workspace=mock.Mock(),
        redo_workspace=mock.Mock(),
        _copy_selection=mock.Mock(),
        _copy_kinetics=mock.Mock(),
        _copy_spectrum=mock.Mock(),
        _copy_heatmap=mock.Mock(),
        _copy_plot_image=mock.Mock(),
        delete_selected_dataset=mock.Mock(),
        show_pipeline_panel=mock.Mock(),
        open_background_dialog=mock.Mock(),
        open_chirp_dialog=mock.Mock(),
        open_manual_fit_dialog=mock.Mock(),
        open_t0_dialog=mock.Mock(),
        open_smooth_dialog=mock.Mock(),
        open_crop_dialog=mock.Mock(),
        open_scaled_difference=mock.Mock(),
        average_multiple_datasets=mock.Mock(),
        sum_multiple_datasets=mock.Mock(),
        subtract_multiple_datasets=mock.Mock(),
        batch_apply_pipeline=mock.Mock(),
        replay_pipeline=mock.Mock(),
        clear_pipeline=mock.Mock(),
        average_kinetics=mock.Mock(),
        average_spectrum=mock.Mock(),
        open_kinetics_fit_dialog=mock.Mock(),
        open_global_kinetics_fit_dialog=mock.Mock(),
        open_peak_tracking_dialog=mock.Mock(),
        retain_kinetics=mock.Mock(),
        retain_spectrum=mock.Mock(),
        show_all_curves=mock.Mock(),
        remove_last_retained_kinetics=mock.Mock(),
        remove_last_retained_spectrum=mock.Mock(),
        remove_current_kinetics=mock.Mock(),
        remove_current_spectrum=mock.Mock(),
        clear_retained_kinetics=mock.Mock(),
        clear_retained_spectra=mock.Mock(),
        _on_unit_action=mock.Mock(),
        _on_wl_mode_action=mock.Mock(),
        _on_heatmap_scale_action=mock.Mock(),
        _on_heatmap_mode_action=mock.Mock(),
        _on_legend_visibility_action=mock.Mock(),
        _on_plot_style_action=mock.Mock(),
        _on_theme_action=mock.Mock(),
        _on_language_action=mock.Mock(),
        toggle_quick_help=mock.Mock(),
        _toggle_language=mock.Mock(),
        set_colorbar_symmetric=mock.Mock(),
        set_colorbar_symmetric_robust=mock.Mock(),
        set_colorbar_robust=mock.Mock(),
        reset_colorbar_auto=mock.Mock(),
        _edit_color_range=mock.Mock(),
        set_color_center_zero=mock.Mock(),
        _on_cmap_selected=mock.Mock(),
        _not_implemented=mock.Mock(),
        _push_undo=mock.Mock(),
        _record_view_op=mock.Mock(),
        _journal=mock.Mock(),
        _dataset_target=lambda ds: {"name": getattr(ds, "name", "ds")},
        _ensure_node_id=lambda ds: getattr(ds, "name", "ds0"),
        redraw_tr=mock.Mock(),
        redraw_bl=mock.Mock(),
        redraw_heatmap=mock.Mock(),
        _resync_avg_band=mock.Mock(),
        _update_window_title=mock.Mock(),
        show_toast=mock.Mock(),
    )
    app._new_menu = lambda key, visible=True: menus_shortcuts.new_menu(
        app, key, visible=visible
    )
    app._add_action = (
        lambda menu, menu_key, slug, label, handler=None, checkable=False, group=None, checked=False, shortcut=None: menus_shortcuts.add_action(
            app,
            menu,
            menu_key,
            slug,
            label,
            handler=handler,
            checkable=checkable,
            group=group,
            checked=checked,
            shortcut=shortcut,
        )
    )
    app._add_cascade = lambda menu, menu_key, slug, label: menus_shortcuts.add_cascade(
        app, menu, menu_key, slug, label
    )
    app._add_radio_options = (
        lambda submenu, menu_key, slug_prefix, options, checked_index=0, handlers=None: menus_shortcuts.add_radio_options(
            app,
            submenu,
            menu_key,
            slug_prefix,
            options,
            checked_index=checked_index,
            handlers=handlers,
        )
    )
    app._sync_menu_states = lambda: menus_shortcuts.sync_menu_states(app)
    app._sync_toolbars = lambda: menus_shortcuts.sync_menu_states(app)
    app.can_reset_all_zoom = lambda: menus_shortcuts.can_reset_all_zoom(app)
    app.reset_all_zoom = lambda _checked=False: menus_shortcuts.reset_all_zoom(app)
    app._sync_unit_actions = lambda: view_controller.sync_unit_actions(app)
    app._sync_wl_actions = lambda: view_controller.sync_wl_actions(app)
    app._sync_heatmap_actions = lambda: view_controller.sync_heatmap_actions(app)
    app._populate_colorbar_menu = lambda menu: view_controller.populate_colorbar_menu(
        app, menu
    )
    app.can_reset_profile_zoom = lambda which: view_controller.can_reset_profile_zoom(
        app, which
    )
    app.reset_profile_zoom = lambda which: view_controller.reset_profile_zoom(
        app, which
    )
    app._populate_normalization_menu = (
        lambda menu, which: plot_actions.populate_normalization_menu(app, menu, which)
    )
    app._individual_times_available_for = (
        lambda ds: plot_actions.individual_times_available_for(ds)
    )
    app._individual_times_available = lambda: plot_actions.individual_times_available(
        app
    )
    app._norm_state = lambda which: plot_actions.norm_state(app, which)
    app._norm_active = lambda which: plot_actions.norm_active(app, which)
    app._normalize_targets = lambda which: plot_actions.normalize_targets(app, which)
    app._normalization_time = lambda: plot_actions.normalization_time(app)
    app._normalization_wavelength = lambda: plot_actions.normalization_wavelength(app)
    app._tr_view_dataset = lambda: app.data.dataset
    app._current_tr_times = lambda: (
        np.asarray(app.data.dataset.times, dtype=float)
        if app.data.dataset is not None
        else np.array([], dtype=float)
    )
    app._tr_t_index = lambda: int(app.data.t_idx or 0)
    app._current_tr_values = lambda: (
        np.asarray(app.data.dataset.data[int(app.data.wl_idx or 0), :], dtype=float)
        * float(app.view.unit_scale)
    )
    app._current_bl_values = lambda: (
        np.asarray(app.data.dataset.data[:, int(app.data.t_idx or 0)], dtype=float)
    )
    app._current_tr_label = lambda: "550 nm"
    app._current_bl_label = lambda: "2 ps"
    app._current_spectrum_key = lambda: "2 ps"
    app._current_curve_hidden = lambda _which: False
    app._current_tr_xlim_default = lambda: (
        (float(app.data.dataset.times.min()), float(app.data.dataset.times.max()))
        if app.data.dataset is not None
        else (0.0, 1.0)
    )
    app._tr_xlim = lambda: app.ranges.tr_xlim or app._current_tr_xlim_default()
    app._bl_xlim = lambda: app.ranges.bl_xlim or (
        (
            float(app.data.dataset.wavelengths.min()),
            float(app.data.dataset.wavelengths.max()),
        )
        if app.data.dataset is not None
        else (400.0, 700.0)
    )
    app._normalize_profile_at_selection = (
        lambda which: plot_actions.normalize_profile_at_selection(app, which)
    )
    app.normalize_kinetics_at_selection = (
        lambda: plot_actions.normalize_kinetics_at_selection(app)
    )
    app.clear_kinetics_normalization = lambda: plot_actions.clear_kinetics_normalization(
        app
    )
    app.normalize_spectrum_at_selection = (
        lambda: plot_actions.normalize_spectrum_at_selection(app)
    )
    app.clear_spectrum_normalization = lambda: plot_actions.clear_spectrum_normalization(
        app
    )
    app._clear_norm_action = lambda which: plot_actions.clear_norm_action(app, which)
    app._sync_undo_actions = lambda: (
        app._undo_action.setEnabled(bool(app._undo_stack)),
        app._redo_action.setEnabled(bool(app._redo_stack)),
    )
    app._sync_kinetics_fit_actions = lambda: app._kinetics_fit_action.setEnabled(
        app.data.dataset is not None
    )
    app._sync_global_kinetics_fit = lambda: app._global_kinetics_fit_action.setEnabled(
        app.data.dataset is not None
    )
    app._sync_peak_tracking_dialog = lambda: app._peak_tracking_action.setEnabled(
        app.data.dataset is not None
    )
    return app


class MenuBarControllerQtFreeTests(unittest.TestCase):
    """Qt-free controller tests verifying menus_shortcuts + view_controller + plot_actions."""

    def setUp(self):
        self._tmp_dir = tempfile.TemporaryDirectory()
        self._prefs_file = os.path.join(self._tmp_dir.name, "prefs.json")
        self._env_patch = mock.patch.dict(
            os.environ,
            {prefs_mod.PREFS_ENV_VAR: self._prefs_file},
            clear=False,
        )
        self._env_patch.start()
        self._pyside_patch = mock.patch.dict(sys.modules, _fake_pyside_modules())
        self._pyside_patch.start()

    def tearDown(self):
        self._pyside_patch.stop()
        self._env_patch.stop()
        self._tmp_dir.cleanup()

    def test_build_menu_structure_aliases_dedup_shortcuts_and_retranslate(self):
        app = _make_fake_app(lang="EN")
        menus_shortcuts.build_menu(app)

        bar_menus = [act.menu() for act in app.menuBar().actions() if act.menu()]
        self.assertEqual(
            [m.objectName() for m in bar_menus],
            [
                "menu_file",
                "menu_edit",
                "menu_view",
                "menu_process",
                "menu_analysis",
                "menu_curves",
                "menu_settings",
            ],
        )
        self.assertEqual(
            [m.title() for m in bar_menus],
            ["File", "Edit", "View", "Process", "Analysis", "Curves", "Settings"],
        )

        # Hidden project menu & compatibility aliases
        self.assertIn("project", app._menus)
        self.assertNotIn(app._menus["project"], bar_menus)
        self.assertIs(app._menus["pipeline"], app._menus["process"])
        self.assertIs(app._menus["retain"], app._menus["curves"])
        self.assertIs(
            app._menus["pipeline_advanced"],
            app._actions["action_process_pipeline_recipes"].menu(),
        )

        # Settings deduplication and F1 shortcut placement (never app.addAction)
        self.assertNotIn("action_settings_clear_spectra", app._actions)
        self.assertNotIn("action_settings_clear_kinetics", app._actions)
        help_act = app._actions["action_help_quick_ref"]
        self.assertIn(help_act, app._menus["settings"].actions())
        self.assertNotIn(help_act, app.added_actions)
        self.assertEqual(app._actions["action_view_reset_all_zoom"].shortcuts(), [])

        # Shortcut uniqueness across all actions
        seen = {}
        for name, act in app._actions.items():
            for seq in act.shortcuts():
                txt = seq.toString(1)
                self.assertNotIn(txt, seen, f"Duplicate shortcut {txt}: {name}")
                seen[txt] = name
        self.assertEqual(
            seen,
            {
                "Ctrl+O": "action_file_open",
                "Ctrl+Shift+O": "action_file_open_pipeline",
                "Ctrl+Shift+S": "action_file_save_pipeline",
                "Ctrl+Alt+S": "action_file_save_pipeline_as",
                "Ctrl+Z": "action_pipeline_undo",
                "Ctrl+Y": "action_pipeline_redo",
                "Ctrl+Shift+Z": "action_pipeline_redo",
                "Ctrl+X": "action_retain_retain_kinetics",
                "Ctrl+S": "action_retain_retain_spectrum",
                "F1": "action_help_quick_ref",
            },
        )

        # Process ordering & strictly 5 Analysis actions
        proc_names = [
            a.objectName()
            for a in app._menus["process"].actions()
            if not a.isSeparator()
        ]
        self.assertEqual(
            proc_names,
            [
                "action_analysis_background_correction",
                "action_analysis_chirp_correction",
                "action_analysis_manual_chirp_fit",
                "action_analysis_time_zero_correction",
                "action_analysis_smooth_data",
                "action_analysis_crop_data",
                "action_process_scaled_difference",
                "action_process_combine_csvs",
                "action_pipeline_apply_chirp",
                "action_process_pipeline_recipes",
            ],
        )
        analysis_names = [
            a.objectName()
            for a in app._menus["analysis"].actions()
            if not a.isSeparator()
        ]
        self.assertEqual(
            analysis_names,
            [
                "action_analysis_average_kinetics",
                "action_analysis_average_spectrum",
                "action_analysis_kinetics_fit",
                "action_analysis_global_kinetics_fit",
                "action_analysis_peak_tracking",
                "action_analysis_power_series",
            ],
        )

        # Retranslation updates all 8 menus, 19 cascade submenus, tooltips, and help button
        cascade_keys = (
            ("action_file_open_recent", "open_recent"),
            ("action_file_export_csv", "act_file_export_csv"),
            ("action_file_export_figures", "act_file_export_figures"),
            ("action_file_send_origin", "act_file_send_origin"),
            ("action_edit_copy_data", "act_edit_copy_data"),
            ("action_edit_copy_image", "act_edit_copy_image"),
            ("action_settings_signal_unit", "act_settings_signal_unit"),
            ("action_settings_wavelength_unit", "act_settings_wavelength_unit"),
            (
                "action_analysis_heatmap_time_axis_scale",
                "act_analysis_heatmap_time_axis_scale",
            ),
            ("action_analysis_heatmap_mode", "act_analysis_heatmap_mode"),
            ("action_view_colorbar", "act_view_colorbar"),
            ("action_process_combine_csvs", "act_process_combine_csvs"),
            ("action_process_pipeline_recipes", "act_process_pipeline_recipes"),
            ("action_curves_norm_kinetics", "act_curves_norm_kinetics"),
            ("action_curves_norm_spectra", "act_curves_norm_spectra"),
            ("action_curves_remove_hide", "act_curves_remove_hide"),
            ("action_settings_plot_style", "act_settings_plot_style"),
            ("action_settings_theme", "act_settings_theme"),
            ("action_settings_language", "act_settings_language"),
        )
        for target_lang, expected_titles in (
            ("ZH", ["文件", "编辑", "视图", "预处理", "分析", "曲线", "设置"]),
            ("EN", ["File", "Edit", "View", "Process", "Analysis", "Curves", "Settings"]),
        ):
            app.lang = target_lang
            menus_shortcuts.retranslate_menus(app)
            self.assertEqual([m.title() for m in bar_menus], expected_titles)
            self.assertEqual(
                app._menus["project"].title(),
                strings.ui_text(target_lang, "menu_project"),
            )
            for obj_name, text_key in cascade_keys:
                act = app._actions[obj_name]
                expected = strings.ui_text(target_lang, text_key)
                self.assertEqual(act.text(), expected)
                self.assertEqual(act.menu().title(), expected)
            self.assertEqual(
                app._actions["action_settings_show_legend"].toolTip(),
                strings.ui_text(target_lang, "act_settings_show_legend_tooltip"),
            )
            self.assertEqual(
                app.help_button.toolTip(),
                strings.ui_text(target_lang, "help_button_tooltip"),
            )
            self.assertEqual(
                app.help_button.accessibleName(),
                strings.ui_text(target_lang, "help_button_tooltip"),
            )

    def test_empty_single_dual_busy_and_retained_enablement_via_about_to_show(self):
        app = _make_fake_app(lang="EN")
        menus_shortcuts.build_menu(app)

        always_enabled = (
            "action_file_open",
            "action_file_new_project",
            "action_file_open_pipeline",
            "action_file_save_pipeline",
            "action_file_save_pipeline_as",
            "action_file_exit",
            "action_pipeline_show_panel",
            "action_analysis_average_multiple",
            "action_analysis_sum_multiple",
            "action_analysis_subtract_multiple",
            "action_pipeline_apply_chirp",
            "action_pipeline_apply_to_new_files",
            "action_pipeline_replay",
            "action_pipeline_clear",
            "action_help_quick_ref",
        )
        for name in always_enabled:
            self.assertTrue(app._actions[name].isEnabled(), f"{name} should be enabled")

        empty_disabled = (
            "action_file_export_full_dataset",
            "action_file_export_spectrum",
            "action_file_export_kinetics",
            "action_file_save_heatmap",
            "action_file_save_kinetics",
            "action_file_save_spectrum",
            "action_file_export_plots_new_ppt",
            "action_file_export_plots_existing_ppt",
            "action_file_origin_heatmap",
            "action_file_origin_kinetics",
            "action_file_origin_spectrum",
            "action_edit_copy_selection",
            "action_edit_copy_kinetics",
            "action_edit_copy_spectrum",
            "action_edit_copy_heatmap",
            "action_edit_copy_image_heatmap",
            "action_edit_copy_image_kinetics",
            "action_edit_copy_image_spectrum",
            "action_edit_delete_dataset",
            "action_view_reset_all_zoom",
            "action_analysis_background_correction",
            "action_analysis_chirp_correction",
            "action_analysis_manual_chirp_fit",
            "action_analysis_time_zero_correction",
            "action_analysis_smooth_data",
            "action_process_scaled_difference",
            "action_analysis_average_kinetics",
            "action_analysis_average_spectrum",
            "action_analysis_kinetics_fit",
            "action_analysis_global_kinetics_fit",
            "action_analysis_peak_tracking",
            "action_retain_retain_kinetics",
            "action_retain_retain_spectrum",
            "action_retain_remove_current_kinetics",
            "action_retain_remove_current_spectrum",
            "action_retain_remove_last_kinetics",
            "action_retain_remove_last_spectrum",
            "action_retain_clear_kinetics",
            "action_retain_clear_spectra",
            "action_analysis_heatmap_mode_per_wavelength",
        )
        for name in empty_disabled:
            self.assertFalse(
                app._actions[name].isEnabled(),
                f"{name} should be disabled when empty",
            )

        # 1 dataset loaded
        ds1 = _make_dataset("first.csv", seed=1)
        app.data.dataset = ds1
        app.data.files = [ds1]
        app._menus["file"].aboutToShow.emit()
        app._menus["edit"].aboutToShow.emit()
        app._menus["view"].aboutToShow.emit()
        app._menus["process"].aboutToShow.emit()
        app._menus["analysis"].aboutToShow.emit()
        app._menus["curves"].aboutToShow.emit()

        for name in (
            "action_file_export_full_dataset",
            "action_file_origin_heatmap",
            "action_edit_copy_selection",
            "action_edit_delete_dataset",
            "action_analysis_background_correction",
            "action_analysis_kinetics_fit",
            "action_retain_retain_kinetics",
            "action_retain_remove_current_spectrum",
        ):
            self.assertTrue(app._actions[name].isEnabled())
        self.assertFalse(app._actions["action_process_scaled_difference"].isEnabled())
        self.assertFalse(
            app._actions["action_analysis_heatmap_mode_per_wavelength"].isEnabled()
        )

        # Per-wavelength times become available after chirp correction
        ds1.chirp_individual_times = np.zeros_like(ds1.data)
        app._menus["view"].aboutToShow.emit()
        self.assertTrue(
            app._actions["action_analysis_heatmap_mode_per_wavelength"].isEnabled()
        )

        # Origin export busy flag toggles the 3 Origin items on File aboutToShow
        app._origin_export_busy = True
        app._menus["file"].aboutToShow.emit()
        for name in (
            "action_file_origin_heatmap",
            "action_file_origin_kinetics",
            "action_file_origin_spectrum",
        ):
            self.assertFalse(app._actions[name].isEnabled())
        app._origin_export_busy = False
        app._menus["file"].aboutToShow.emit()
        for name in (
            "action_file_origin_heatmap",
            "action_file_origin_kinetics",
            "action_file_origin_spectrum",
        ):
            self.assertTrue(app._actions[name].isEnabled())

        # 2 datasets enable Scaled Difference on Process aboutToShow
        ds2 = _make_dataset("second.csv", seed=2)
        app.data.files = [ds1, ds2]
        app._menus["process"].aboutToShow.emit()
        self.assertTrue(app._actions["action_process_scaled_difference"].isEnabled())

        # Retained curves enable remove_last_* and clear_* on Curves aboutToShow
        app.retained.curves = [(ds1.times, ds1.data[0], "450 nm")]
        app.retained.spectra = [(ds1.wavelengths, ds1.data[:, 0], "0 ps")]
        app._menus["curves"].aboutToShow.emit()
        for name in (
            "action_retain_remove_last_kinetics",
            "action_retain_clear_kinetics",
            "action_retain_remove_last_spectrum",
            "action_retain_clear_spectra",
        ):
            self.assertTrue(app._actions[name].isEnabled())

        # Reset back to empty disables dataset/retained items again
        app.data.dataset = None
        app.data.files = []
        app.retained.curves = []
        app.retained.spectra = []
        menus_shortcuts.sync_menu_states(app)
        for name in empty_disabled:
            self.assertFalse(app._actions[name].isEnabled())

    def test_triggers_dynamic_submenus_and_reset_all_zoom(self):
        app = _make_fake_app(lang="EN")
        ds = _make_dataset("sample.csv", seed=3)
        app.data.dataset = ds
        app.data.files = [ds]
        app.data.wl_idx = 2
        app.data.t_idx = 3
        menus_shortcuts.build_menu(app)

        # File -> Export Figures & PPT + Send to Origin + Edit copy actions
        app._actions["action_file_save_kinetics"].trigger()
        app._actions["action_file_save_spectrum"].trigger()
        self.assertEqual(
            app._save_plot_image.call_args_list,
            [
                mock.call("kinetics", png_only=False),
                mock.call("spectrum", png_only=False),
            ],
        )
        app._actions["action_file_origin_heatmap"].trigger()
        app._actions["action_file_origin_kinetics"].trigger()
        app._actions["action_file_origin_spectrum"].trigger()
        self.assertEqual(
            app._export_data_to_origin.call_args_list,
            [mock.call("heatmap"), mock.call("kinetics"), mock.call("spectrum")],
        )
        app._actions["action_edit_copy_selection"].trigger()
        app._actions["action_edit_copy_kinetics"].trigger()
        app._actions["action_edit_copy_spectrum"].trigger()
        app._actions["action_edit_copy_heatmap"].trigger()
        app._actions["action_edit_copy_image_heatmap"].trigger()
        app._actions["action_edit_copy_image_kinetics"].trigger()
        app._actions["action_edit_copy_image_spectrum"].trigger()
        app._copy_selection.assert_called_once_with()
        app._copy_kinetics.assert_called_once_with()
        app._copy_spectrum.assert_called_once_with()
        app._copy_heatmap.assert_called_once_with()
        self.assertEqual(
            app._copy_plot_image.call_args_list,
            [mock.call("heatmap"), mock.call("kinetics"), mock.call("spectrum")],
        )

        # Settings -> Shortcuts & Mouse Gestures (F1)
        app._actions["action_help_quick_ref"].trigger()
        app.toggle_quick_help.assert_called_once_with(from_anchor_click=False)

        # View -> Heatmap Colorbar Range dynamic aboutToShow
        cbar_menu = app._actions["action_view_colorbar"].menu()
        cbar_menu.aboutToShow.emit()
        sym_act = next(
            a
            for a in cbar_menu.actions()
            if a.text() == strings.ui_text("EN", "cbar_sym_max")
        )
        self.assertTrue(sym_act.isEnabled())
        sym_act.trigger()
        app.set_colorbar_symmetric.assert_called_once_with()
        center_act = next(
            a
            for a in cbar_menu.actions()
            if a.objectName() == "action_colorbar_center_zero"
        )
        self.assertTrue(center_act.isChecked())
        center_act.trigger()
        app.set_color_center_zero.assert_called_once_with(False)
        cmap_act = next(
            a
            for a in cbar_menu.actions()
            if a.menu() is not None and a.menu().objectName() == "colorbar_cmap_menu"
        )
        viridis_act = next(a for a in cmap_act.menu().actions() if a.text() == "viridis")
        viridis_act.trigger()
        app._on_cmap_selected.assert_called_once_with("viridis")

        # Curves -> Normalize Kinetics & Normalize Spectra dynamic aboutToShow
        for menu_key, which in (
            ("action_curves_norm_kinetics", "tr"),
            ("action_curves_norm_spectra", "bl"),
        ):
            norm_menu = app._actions[menu_key].menu()
            norm_menu.aboutToShow.emit()
            peak_full = next(
                a
                for a in norm_menu.actions()
                if a.text() == strings.ui_text("EN", "ctx_norm_peak_full")
            )
            self.assertTrue(peak_full.isEnabled())
            peak_full.trigger()
            self.assertTrue(app._norm_active(which))

            norm_menu.aboutToShow.emit()
            clear_act = next(
                a
                for a in norm_menu.actions()
                if a.text() == strings.ui_text("EN", "ctx_norm_clear")
            )
            self.assertTrue(clear_act.isEnabled())
            clear_act.trigger()
            self.assertFalse(app._norm_active(which))

        # View -> Reset All Zoom (Esc) + handle_escape fallback
        app.ranges.tr_xlim = (0.0, 20.0)
        app.ranges.bl_xlim = (450.0, 650.0)
        app.heat_panel.can_reset = True
        app._menus["view"].aboutToShow.emit()
        reset_act = app._actions["action_view_reset_all_zoom"]
        self.assertTrue(app.can_reset_all_zoom())
        self.assertTrue(reset_act.isEnabled())
        reset_act.trigger()
        self.assertFalse(app.can_reset_all_zoom())
        self.assertFalse(reset_act.isEnabled())
        app.heat_panel.reset_zoom.assert_called_once_with()

        # Re-zoom and verify menus_shortcuts.handle_escape resets all three via reset_all_zoom
        app.ranges.tr_xlim = (0.5, 10.0)
        app.ranges.bl_xlim = (480.0, 620.0)
        app.heat_panel.can_reset = True
        with mock.patch(
            "ta_analyzer.ui_qt.menus_shortcuts._focused_panel_key", return_value=None
        ):
            self.assertTrue(menus_shortcuts.handle_escape(app))
        self.assertFalse(app.can_reset_all_zoom())



@unittest.skipUnless(_QT_AVAILABLE, _QT_SKIP_REASON)
class MenuBarOffscreenTests(unittest.TestCase):
    def setUp(self):
        self._tmp_dir = tempfile.TemporaryDirectory()
        self._prefs_file = os.path.join(self._tmp_dir.name, "prefs.json")
        self._env_patch = mock.patch.dict(
            os.environ,
            {
                "QT_QPA_PLATFORM": "offscreen",
                "TA_QT_NO_SPLASH": "1",
                prefs_mod.PREFS_ENV_VAR: self._prefs_file,
            },
            clear=False,
        )
        self._env_patch.start()
        from ta_analyzer.ui_qt.app import create_app

        self.qapp, self.win = create_app(
            argv=["ta-data-viewer"], lang="EN", load_paths=None
        )
        self.win.resize(1280, 820)
        self.win.show()
        self._pump()

    def tearDown(self):
        try:
            popup = getattr(self.win, "_quick_help_popup", None)
            if popup is not None:
                popup.hide_programmatic()
                popup.close()
            self.win.new_project(confirm=False)
            self.win.close()
            self._pump()
        except Exception:
            pass
        self._env_patch.stop()
        self._tmp_dir.cleanup()

    def _pump(self):
        QtWidgets.QApplication.processEvents()
        QtWidgets.QApplication.processEvents()

    def test_top_level_seven_menus_retranslation_and_deduplication(self):
        win = self.win
        # PySide6 6.10.3 needs the QAction wrappers alive while using their menus.
        bar_actions = win.menuBar().actions()
        bar_menus = [menu for act in bar_actions if (menu := act.menu()) is not None]
        self.assertEqual(
            [m.objectName() for m in bar_menus],
            [
                "menu_file",
                "menu_edit",
                "menu_view",
                "menu_process",
                "menu_analysis",
                "menu_curves",
                "menu_settings",
            ],
        )
        self.assertEqual(
            [m.title() for m in bar_menus],
            ["File", "Edit", "View", "Process", "Analysis", "Curves", "Settings"],
        )

        # Hidden project menu & compatibility aliases stay intact
        self.assertIn("project", win._menus)
        self.assertNotIn(win._menus["project"], bar_menus)
        self.assertIs(win._menus["pipeline"], win._menus["process"])
        self.assertIs(win._menus["retain"], win._menus["curves"])
        self.assertIs(
            win._menus["pipeline_advanced"],
            win._actions["action_process_pipeline_recipes"].menu(),
        )

        # Settings deduplication and F1 shortcut placement
        self.assertNotIn("action_settings_clear_spectra", win._actions)
        self.assertNotIn("action_settings_clear_kinetics", win._actions)
        help_act = win._actions["action_help_quick_ref"]
        self.assertIn(help_act, win._menus["settings"].actions())
        self.assertNotIn(help_act, win.actions())
        self.assertEqual(win._actions["action_view_reset_all_zoom"].shortcuts(), [])

        # Every shortcut across win._actions is unique
        seen = {}
        for name, act in win._actions.items():
            for seq in act.shortcuts():
                txt = seq.toString(QtGui.QKeySequence.PortableText)
                if not txt:
                    continue
                self.assertNotIn(txt, seen, f"Duplicate shortcut {txt}: {name}")
                seen[txt] = name
        self.assertEqual(seen.get("F1"), "action_help_quick_ref")

        # Retranslation updates top-level menus and all cascade submenu titles
        cascade_keys = (
            ("action_file_open_recent", "open_recent"),
            ("action_file_export_csv", "act_file_export_csv"),
            ("action_file_export_figures", "act_file_export_figures"),
            ("action_file_send_origin", "act_file_send_origin"),
            ("action_edit_copy_data", "act_edit_copy_data"),
            ("action_edit_copy_image", "act_edit_copy_image"),
            ("action_settings_signal_unit", "act_settings_signal_unit"),
            ("action_settings_wavelength_unit", "act_settings_wavelength_unit"),
            (
                "action_analysis_heatmap_time_axis_scale",
                "act_analysis_heatmap_time_axis_scale",
            ),
            ("action_analysis_heatmap_mode", "act_analysis_heatmap_mode"),
            ("action_view_colorbar", "act_view_colorbar"),
            ("action_process_combine_csvs", "act_process_combine_csvs"),
            ("action_process_pipeline_recipes", "act_process_pipeline_recipes"),
            ("action_curves_norm_kinetics", "act_curves_norm_kinetics"),
            ("action_curves_norm_spectra", "act_curves_norm_spectra"),
            ("action_curves_remove_hide", "act_curves_remove_hide"),
            ("action_settings_plot_style", "act_settings_plot_style"),
            ("action_settings_theme", "act_settings_theme"),
            ("action_settings_language", "act_settings_language"),
        )

        win.set_language("ZH", persist=False)
        self._pump()
        self.assertEqual(
            [m.title() for m in bar_menus],
            ["文件", "编辑", "视图", "预处理", "分析", "曲线", "设置"],
        )
        for obj_name, text_key in cascade_keys:
            act = win._actions[obj_name]
            expected = strings.ui_text("ZH", text_key)
            self.assertEqual(act.text(), expected)
            self.assertEqual(act.menu().title(), expected)

        win.set_language("EN", persist=False)
        self._pump()
        self.assertEqual(
            [m.title() for m in bar_menus],
            ["File", "Edit", "View", "Process", "Analysis", "Curves", "Settings"],
        )
        for obj_name, text_key in cascade_keys:
            act = win._actions[obj_name]
            expected = strings.ui_text("EN", text_key)
            self.assertEqual(act.text(), expected)
            self.assertEqual(act.menu().title(), expected)

    def test_process_and_analysis_structure_and_empty_single_dual_enablement(self):
        win = self.win

        # Process preprocessing order: Background -> Chirp -> Manual -> Time Zero -> Smooth
        proc_names = [
            a.objectName()
            for a in win._menus["process"].actions()
            if not a.isSeparator()
        ]
        self.assertEqual(
            proc_names[:6],
            [
                "action_analysis_background_correction",
                "action_analysis_chirp_correction",
                "action_analysis_manual_chirp_fit",
                "action_analysis_time_zero_correction",
                "action_analysis_smooth_data",
                "action_analysis_crop_data",
            ],
        )
        self.assertEqual(
            proc_names[6:],
            [
                "action_process_scaled_difference",
                "action_process_combine_csvs",
                "action_pipeline_apply_chirp",
                "action_process_pipeline_recipes",
            ],
        )

        # Analysis has strictly 5 quantitative items
        analysis_names = [
            a.objectName()
            for a in win._menus["analysis"].actions()
            if not a.isSeparator()
        ]
        self.assertEqual(
            analysis_names,
            [
                "action_analysis_average_kinetics",
                "action_analysis_average_spectrum",
                "action_analysis_kinetics_fit",
                "action_analysis_global_kinetics_fit",
                "action_analysis_peak_tracking",
                "action_analysis_power_series",
            ],
        )

        # ---- Empty state ----
        always_enabled = (
            "action_file_open",
            "action_file_new_project",
            "action_file_open_pipeline",
            "action_file_save_pipeline",
            "action_file_save_pipeline_as",
            "action_file_exit",
            "action_pipeline_show_panel",
            "action_analysis_average_multiple",
            "action_analysis_sum_multiple",
            "action_analysis_subtract_multiple",
            "action_pipeline_apply_chirp",
            "action_pipeline_apply_to_new_files",
            "action_pipeline_replay",
            "action_pipeline_clear",
            "action_help_quick_ref",
        )
        for name in always_enabled:
            self.assertTrue(win._actions[name].isEnabled(), f"{name} should be enabled")

        empty_disabled = (
            "action_file_export_full_dataset",
            "action_file_export_spectrum",
            "action_file_export_kinetics",
            "action_file_save_heatmap",
            "action_file_save_kinetics",
            "action_file_save_spectrum",
            "action_file_export_plots_new_ppt",
            "action_file_export_plots_existing_ppt",
            "action_file_origin_heatmap",
            "action_file_origin_kinetics",
            "action_file_origin_spectrum",
            "action_edit_copy_selection",
            "action_edit_copy_kinetics",
            "action_edit_copy_spectrum",
            "action_edit_copy_heatmap",
            "action_edit_copy_image_heatmap",
            "action_edit_copy_image_kinetics",
            "action_edit_copy_image_spectrum",
            "action_edit_delete_dataset",
            "action_view_reset_all_zoom",
            "action_analysis_background_correction",
            "action_analysis_chirp_correction",
            "action_analysis_manual_chirp_fit",
            "action_analysis_time_zero_correction",
            "action_analysis_smooth_data",
            "action_analysis_crop_data",
            "action_process_scaled_difference",
            "action_analysis_average_kinetics",
            "action_analysis_average_spectrum",
            "action_analysis_kinetics_fit",
            "action_analysis_global_kinetics_fit",
            "action_analysis_peak_tracking",
            "action_retain_retain_kinetics",
            "action_retain_retain_spectrum",
            "action_retain_remove_current_kinetics",
            "action_retain_remove_current_spectrum",
            "action_retain_remove_last_kinetics",
            "action_retain_remove_last_spectrum",
            "action_retain_clear_kinetics",
            "action_retain_clear_spectra",
            "action_analysis_heatmap_mode_per_wavelength",
        )
        for name in empty_disabled:
            self.assertFalse(
                win._actions[name].isEnabled(), f"{name} should be disabled when empty"
            )

        # ---- 1 file loaded ----
        win.load_paths([SYNTHETIC_CSV], show_errors=False)
        self._pump()

        single_enabled = (
            "action_file_export_full_dataset",
            "action_file_export_spectrum",
            "action_file_export_kinetics",
            "action_file_save_heatmap",
            "action_file_save_kinetics",
            "action_file_save_spectrum",
            "action_file_export_plots_new_ppt",
            "action_file_export_plots_existing_ppt",
            "action_file_origin_heatmap",
            "action_file_origin_kinetics",
            "action_file_origin_spectrum",
            "action_edit_copy_selection",
            "action_edit_copy_kinetics",
            "action_edit_copy_spectrum",
            "action_edit_copy_heatmap",
            "action_edit_copy_image_heatmap",
            "action_edit_copy_image_kinetics",
            "action_edit_copy_image_spectrum",
            "action_edit_delete_dataset",
            "action_analysis_background_correction",
            "action_analysis_chirp_correction",
            "action_analysis_manual_chirp_fit",
            "action_analysis_time_zero_correction",
            "action_analysis_smooth_data",
            "action_analysis_crop_data",
            "action_analysis_average_kinetics",
            "action_analysis_average_spectrum",
            "action_analysis_kinetics_fit",
            "action_analysis_global_kinetics_fit",
            "action_analysis_peak_tracking",
            "action_retain_retain_kinetics",
            "action_retain_retain_spectrum",
            "action_retain_remove_current_kinetics",
            "action_retain_remove_current_spectrum",
        )
        for name in single_enabled:
            self.assertTrue(
                win._actions[name].isEnabled(),
                f"{name} should be enabled with 1 dataset",
            )
        self.assertFalse(win._actions["action_process_scaled_difference"].isEnabled())

        # Origin export busy flag disables Origin actions on aboutToShow
        win._origin_export_busy = True
        win._menus["file"].aboutToShow.emit()
        for name in (
            "action_file_origin_heatmap",
            "action_file_origin_kinetics",
            "action_file_origin_spectrum",
        ):
            self.assertFalse(win._actions[name].isEnabled())
        win._origin_export_busy = False
        win._menus["file"].aboutToShow.emit()
        for name in (
            "action_file_origin_heatmap",
            "action_file_origin_kinetics",
            "action_file_origin_spectrum",
        ):
            self.assertTrue(win._actions[name].isEnabled())

        # ---- 2 files loaded ----
        ds2 = _make_dataset("second.csv", seed=7)
        win._ensure_node_id(ds2)
        win.data.files.append(ds2)
        win._menus["process"].aboutToShow.emit()
        self.assertTrue(win._actions["action_process_scaled_difference"].isEnabled())

    def test_menu_triggers_dynamic_submenus_and_new_project_reset(self):
        win = self.win
        win.load_paths([SYNTHETIC_CSV], show_errors=False)
        self._pump()

        # View -> Heatmap Colorbar Range (aboutToShow + ±Max symmetric)
        cbar_menu = win._actions["action_view_colorbar"].menu()
        cbar_menu.aboutToShow.emit()
        sym_act = next(
            a
            for a in cbar_menu.actions()
            if a.text() == strings.ui_text("EN", "cbar_sym_max")
        )
        self.assertTrue(sym_act.isEnabled())
        sym_act.trigger()
        self._pump()
        self.assertIsNotNone(win.ranges.vmin)
        self.assertAlmostEqual(win.ranges.vmin, -win.ranges.vmax)

        # View -> Reset All Zoom (Esc)
        win._apply_box_zoom("tr", 1.0, 20.0, -0.01, 0.01)
        win._apply_box_zoom("bl", 450.0, 650.0, -0.01, 0.01)
        x_full, y_full = win.heat_panel._data_limits
        win.heat_panel._zoom_to(
            (
                (x_full[0] + 5.0, x_full[1] - 5.0),
                (y_full[0] + 0.1, y_full[1] - 0.1),
            )
        )
        win._menus["view"].aboutToShow.emit()
        reset_act = win._actions["action_view_reset_all_zoom"]
        self.assertTrue(reset_act.isEnabled())
        reset_act.trigger()
        self._pump()
        self.assertFalse(win.can_reset_all_zoom())
        self.assertFalse(reset_act.isEnabled())

        # Curves -> Normalize Kinetics & Normalize Spectra (aboutToShow)
        for menu_key, which in (
            ("action_curves_norm_kinetics", "tr"),
            ("action_curves_norm_spectra", "bl"),
        ):
            norm_menu = win._actions[menu_key].menu()
            norm_menu.aboutToShow.emit()
            peak_full = next(
                a
                for a in norm_menu.actions()
                if a.text() == strings.ui_text("EN", "ctx_norm_peak_full")
            )
            peak_full.trigger()
            self._pump()
            self.assertTrue(win._norm_active(which))

            norm_menu.aboutToShow.emit()
            clear_act = next(
                a
                for a in norm_menu.actions()
                if a.text() == strings.ui_text("EN", "ctx_norm_clear")
            )
            self.assertTrue(clear_act.isEnabled())
            clear_act.trigger()
            self._pump()
            self.assertFalse(win._norm_active(which))

        # Edit -> Copy Data to Clipboard (TSV) -> Copy Selected Point Reading
        win._actions["action_edit_copy_selection"].trigger()
        clip_txt = QtWidgets.QApplication.clipboard().text()
        self.assertIn("wavelength_nm", clip_txt)
        self.assertIn("time_ps", clip_txt)

        # File -> Export Figures & PPT (kinetics & spectrum vector/image export)
        with mock.patch.object(win, "_save_plot_image") as mock_save_img:
            win._actions["action_file_save_kinetics"].trigger()
            win._actions["action_file_save_spectrum"].trigger()
            self.assertEqual(
                mock_save_img.call_args_list,
                [
                    mock.call("kinetics", png_only=False),
                    mock.call("spectrum", png_only=False),
                ],
            )

        # File -> Send to Origin
        with mock.patch.object(win, "_export_data_to_origin") as mock_origin:
            win._actions["action_file_origin_heatmap"].trigger()
            win._actions["action_file_origin_kinetics"].trigger()
            win._actions["action_file_origin_spectrum"].trigger()
            self.assertEqual(
                mock_origin.call_args_list,
                [
                    mock.call("heatmap"),
                    mock.call("kinetics"),
                    mock.call("spectrum"),
                ],
            )

        # Settings -> Shortcuts & Mouse Gestures (F1) toggles QuickHelpPopup
        win._actions["action_help_quick_ref"].trigger()
        self._pump()
        self.assertIsNotNone(win._quick_help_popup)
        self.assertTrue(win._quick_help_popup.isVisible())
        win._actions["action_help_quick_ref"].trigger()
        self._pump()
        self.assertFalse(win._quick_help_popup.isVisible())

        # File -> New / Clear Project clears workspace and disables data actions
        win._mark_workspace_clean()
        win._actions["action_file_new_project"].trigger()
        self._pump()
        self.assertIsNone(win.data.dataset)
        self.assertEqual(len(win.data.files), 0)
        self.assertFalse(win._actions["action_file_export_full_dataset"].isEnabled())
        self.assertFalse(win._actions["action_edit_delete_dataset"].isEnabled())
        self.assertFalse(win._actions["action_retain_retain_kinetics"].isEnabled())


if __name__ == "__main__":
    unittest.main()
