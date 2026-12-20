# -*- coding: utf-8 -*-
"""Main PySide6 window shell: four-quadrant layout, signal wiring, and controller delegates."""
import os
import sys
import time

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from .. import APP_NAME
from ..core.data import Dataset
from ..io import prefs as prefs_mod
from ..io.sources import source_file_record
from . import (
    export_actions,
    fit_controller,
    menus_shortcuts,
    multi_dataset,
    normalization as normalization_mod,
    origin_controller,
    origin_export,
    pipeline as pipeline_helpers,
    pipeline_controller,
    plot_actions,
    project_io,
    retained_ops,
    smoke_hooks,
    undo as undo_mod,
    view_controller,
)
from .i18n import L
from .panels.controls import ControlsPanel
from .panels.heat import HeatPanel
from .panels.kinetics import KineticsPanel
from .panels.spectrum import SpectrumPanel
from .plotting import (
    DEFAULT_CROSSHAIR_T,
    DEFAULT_CROSSHAIR_WL,
    plot_theme_spec,
    signal_label,
    wl_axis_label,
)
from .state import CURRENT_CURVE_KEY, ratio_label, signal_scale, AppState
from .strings import ui_text
from .theme import normalize_theme

PANEL_MIN_SIZE = (420, 260)

# Preserved module-level export for diagnostic scripts and legacy contracts.
OriginNotReadyError = origin_export.OriginNotReadyError


class QtApp(QtWidgets.QMainWindow):
    """Main window shell: four plots, selection/crosshair state, and controller delegates."""

    OBJECT_NAME = "TAQtMainWindow"
    CENTRAL_NAME = "central"
    BASE_WINDOW = (1700, 960)
    MIN_WINDOW_WIDTH = 1040
    MIN_WINDOW_HEIGHT = 743
    GRID_SPACING = 8
    MENU_ORDER = ("file", "edit", "view", "process", "analysis", "curves", "settings")
    MENU_TITLES = {
        "file": "File",
        "project": "Project",
        "edit": "Edit",
        "view": "View",
        "process": "Process",
        "analysis": "Analysis",
        "curves": "Curves",
        "settings": "Settings",
    }
    LANG_BUTTON_TEXT = {"EN": "中", "ZH": "EN"}
    NOT_IMPLEMENTED_SUFFIX = " — planned for a later B phase"
    UNIT_OD = 1.0
    UNIT_MOD = 1000.0
    CHIRP_T0_WINDOW = 5.0
    CHIRP_WINDOW_LO = -1.0
    CHIRP_WINDOW_HI = 10.0
    COLOR_CHIRP_PREVIEW = "#EAB308"
    COLOR_CHIRP_ONSET = "#D946EF"
    COLOR_CHIRP_FIT = "#10B981"
    COLOR_CHIRP_MANUAL = "#06B6D4"
    CSV_FILTER = "CSV files (*.csv)"
    IMAGE_FILTER = "PNG images (*.png);;PDF (*.pdf);;SVG (*.svg)"
    PNG_FILTER = "PNG images (*.png)"
    PPTX_FILTER = "PowerPoint presentation (*.pptx)"
    PROJECT_SAVE_FILTER = project_io.PROJECT_SAVE_FILTER
    PROJECT_OPEN_FILTER = project_io.PROJECT_OPEN_FILTER
    UNDO_LIMIT = undo_mod.UNDO_LIMIT

    _ORIGIN_TRANSIENT_HRESULTS = origin_export.TRANSIENT_HRESULTS
    _ORIGIN_RETRY_DELAYS = origin_export.RETRY_DELAYS
    _ORIGIN_MAX_ATTEMPTS = origin_export.MAX_ATTEMPTS
    _ORIGIN_READY_TIMEOUT = origin_export.READY_TIMEOUT
    _ORIGIN_READY_INTERVAL = origin_export.READY_INTERVAL
    _ORIGIN_HELPER_TIMEOUT = origin_controller.ORIGIN_HELPER_TIMEOUT
    _ORIGIN_HELPER_ENV = origin_controller.ORIGIN_HELPER_ENV
    _ORIGIN_REQUEST_ENV = origin_controller.ORIGIN_REQUEST_ENV
    _ORIGIN_RESULT_ENV = origin_controller.ORIGIN_RESULT_ENV
    _ORIGIN_LOG_ENV = origin_controller.ORIGIN_LOG_ENV

    origin_export_finished = QtCore.Signal(object)

    def __init__(self, parent=None, theme_mode=None, lang=None, load_paths=None):
        super().__init__(parent)
        self.state = AppState()
        self.data = self.state.data
        self.view = self.state.view
        self.ranges = self.state.ranges
        self.retained = self.state.retained
        self.pipeline_state = self.state.pipeline
        self.L = L
        user_prefs = prefs_mod.load_user_prefs()
        self._startup_prefs = user_prefs
        resolved_lang = user_prefs["lang"] if lang is None else lang
        self.lang = resolved_lang if resolved_lang in L else "EN"
        self.state.lang = self.lang
        initial_theme = user_prefs["theme"] if theme_mode is None else theme_mode
        self.theme_mode = normalize_theme(initial_theme)
        self.state.theme = self.theme_mode
        self.view.unit_scale = user_prefs["unit_scale"]
        self.view.wl_mode = user_prefs["wl_mode"]
        from .theme import CMAP_CHOICES
        if user_prefs["default_cmap"] in CMAP_CHOICES:
            self.view.cmap_name = user_prefs["default_cmap"]
        self._actions = {}
        self._menus = {}
        self._theme_actions = {}
        self._language_actions = {}
        self._unit_actions = {}
        self._wl_actions = {}
        self._heatmap_mode_actions = {}
        self._heatmap_scale_actions = {}
        self._action_wiring = {}
        self._pipeline_dialog = None
        self._kinetics_fit_dialog = None
        self._global_kinetics_fit_dialog = None
        self._global_kinetics_fit_dataset = None
        self._peak_tracking_dialog = None
        self._chirp_wl_bounds = None
        self._chirp_fit_info = None
        self._chirp_main_view_snapshot = None
        self._batch_dialog = None
        self._toast_text = None
        self._hover_hint_text = ""
        self._hover_hint_dataset = None
        self._status_right_full_text = ""
        self._quick_help_popup = None
        self._onboarding_overlay = None
        self._onboarding_seen = user_prefs["onboarding_seen"]
        self._onboarding_auto_checked = False
        self._onboarding_hidden_legends = []
        self._legend_visible = bool(user_prefs["show_legends"])
        self.plot_style = user_prefs["plot_style"]
        self._plot_style_actions = {}
        self.kinetics_norm = normalization_mod.empty_state()
        self.spectrum_norm = normalization_mod.empty_state()
        self._pre_norm_view = {"tr": None, "bl": None}
        self._norm_flip_pref = {"tr": False, "bl": False}
        self._norm_mode_pref = {
            "tr": normalization_mod.MODE_TIME,
            "bl": normalization_mod.MODE_TIME,
        }
        self._norm_range_pref = {"tr": None, "bl": None}
        self._last_norm_menu = None
        self._undo_stack = []
        self._redo_stack = []
        self._restoring_undo = False
        self._key_scanning = False
        self._pre_press_selection = None
        self._clean_fingerprint = None
        self._last_colorbar_menu = None
        self._last_dataset_menu = None
        self._recent_menu = None
        self.tr_box_zoom = False
        self.bl_box_zoom = False
        self._avg_band_state = None
        self._last_avg_range = {}
        self._last_color_range = {}
        self._export_smoke_result = None
        self._origin_export_busy = False
        self._origin_last_result = None
        self._origin_attach_warnings = []
        self._origin_log_actual = None
        self._origin_last_attempts = 0
        self._last_drag_curve_time = 0.0
        self._linlog_threshold_customized = False
        self.origin_export_finished.connect(self._origin_export_finished)
        self.chirp_kinetics_mode = "common"
        self.setObjectName(self.OBJECT_NAME)
        self._set_window_icon()
        self.setAcceptDrops(True)
        self._syncing_file_list = False
        colors = self._plot_spec()
        pg.setConfigOptions(antialias=True, background=colors["axes_bg"],
                            foreground=colors["text"])
        self._build_ui()
        self._build_menu()
        self._sync_undo_actions()
        self._build_statusbar()
        self._apply_initial_geometry()
        self._connect_panels()
        menus_shortcuts.install_shortcuts(self)
        self.set_theme(self.theme_mode, persist=False)
        self.controls_panel.set_cmap(self.view.cmap_name)
        self._sync_unit_actions()
        self._sync_wl_actions()
        self._sync_plot_style_actions()
        self._sync_language_actions()
        self._sync_heatmap_actions()
        self.set_legends_visible(self._legend_visible, persist=False)
        self._retranslate()
        self._sync_menu_states()
        self.redraw_all()
        if load_paths:
            self.load_paths(list(load_paths), show_errors=False)
        self._mark_workspace_clean()
        smoke_hooks.attach(self)
        self._bridge_server = None
        self._bridge_bg_dialog = None
        self._bridge_diff_dialog = None
        self._maybe_start_bridge()

    def _maybe_start_bridge(self):
        """Start localhost agent-control bridge unless disabled or in smoke mode."""
        try:
            from ..bridge import is_bridge_disabled
            if is_bridge_disabled():
                return
            import atexit
            from ..bridge.server import BridgeServer
            server = BridgeServer(self)
            server.start()
            self._bridge_server = server
            atexit.register(server.stop)
        except Exception:               # noqa: BLE001 - never block GUI launch
            self._bridge_server = None

    def _stop_bridge(self):
        server = getattr(self, "_bridge_server", None)
        if server is not None:
            try:
                server.stop()
            except Exception:           # noqa: BLE001
                pass
            self._bridge_server = None

    # ------------------------------------------------------------------ #
    # Window assembly, geometry, native title bar, and floating legends
    # ------------------------------------------------------------------ #
    def _set_window_icon(self):
        candidates = [
            os.path.join(os.path.dirname(os.path.dirname(__file__)),
                         "assets", "ta_icon.ico"),
        ]
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(os.path.join(meipass, "assets", "ta_icon.ico"))
        for path in candidates:
            if not os.path.isfile(path):
                continue
            icon = QtGui.QIcon(path)
            if not icon.isNull():
                self.setWindowIcon(icon)
                return

    def _build_ui(self):
        """Create the four-quadrant central widget (equal cells, 7px gaps)."""
        central = QtWidgets.QWidget(self)
        central.setObjectName(self.CENTRAL_NAME)
        central.setAttribute(QtCore.Qt.WA_StyledBackground, True)
        grid = QtWidgets.QGridLayout(central)
        grid.setContentsMargins(8, 8, 8, 8)
        grid.setSpacing(self.GRID_SPACING)
        self.heat_panel = HeatPanel(central, self.lang)
        self.tr_panel = KineticsPanel(central, self.lang)
        self.bl_panel = SpectrumPanel(central, self.lang)
        self.controls_panel = ControlsPanel(central, self.lang)
        grid.addWidget(self.heat_panel, 0, 0)
        grid.addWidget(self.tr_panel, 0, 1)
        grid.addWidget(self.bl_panel, 1, 0)
        grid.addWidget(self.controls_panel, 1, 1)
        for row in (0, 1):
            grid.setRowStretch(row, 1)
        for column in (0, 1):
            grid.setColumnStretch(column, 1)
        self.central_widget = central
        self.grid = grid
        self.setCentralWidget(central)

    def _new_menu(self, key, visible=True):
        return menus_shortcuts.new_menu(self, key, visible=visible)

    def _add_action(self, menu, menu_key, slug, label, handler=None,
                    checkable=False, group=None, checked=False, shortcut=None):
        return menus_shortcuts.add_action(
            self, menu, menu_key, slug, label, handler=handler,
            checkable=checkable, group=group, checked=checked, shortcut=shortcut)

    def _add_cascade(self, menu, menu_key, slug, label):
        return menus_shortcuts.add_cascade(self, menu, menu_key, slug, label)

    def _add_radio_options(self, submenu, menu_key, slug_prefix, options,
                           checked_index=0, handlers=None):
        return menus_shortcuts.add_radio_options(
            self, submenu, menu_key, slug_prefix, options,
            checked_index=checked_index, handlers=handlers)

    def _build_menu(self):
        return menus_shortcuts.build_menu(self)

    def _rebuild_recent_menu(self):
        return menus_shortcuts.rebuild_recent_menu(self)

    def _sync_menu_states(self):
        return menus_shortcuts.sync_menu_states(self)

    def can_reset_all_zoom(self):
        return menus_shortcuts.can_reset_all_zoom(self)

    def reset_all_zoom(self, _checked=False):
        return menus_shortcuts.reset_all_zoom(self)

    def closeEvent(self, event):
        """Prompt to save unsaved changes, persist geometry, and close modeless dialogs."""
        if not self._confirm_discard_or_save():
            event.ignore()
            return
        view_controller.hide_onboarding_overlay(self, dispose=True)
        try:
            maximized = bool(self.isMaximized())
            rect = self.normalGeometry() if maximized else self.geometry()
            if not rect.isValid() or rect.width() <= 0 or rect.height() <= 0:
                rect = QtCore.QRect(self.pos(), self.size())
            prefs_mod.write_prefs(window_geometry={
                "x": int(rect.x()),
                "y": int(rect.y()),
                "width": int(rect.width()),
                "height": int(rect.height()),
                "maximized": maximized,
            })
        except Exception:               # noqa: BLE001
            pass
        self._close_kinetics_fit_dialog()
        self._close_global_kinetics_fit_dialog()
        self._close_peak_tracking_dialog()
        popup = getattr(self, "_quick_help_popup", None)
        if popup is not None:
            popup.hide_programmatic()
            popup.close()
        for panel in (getattr(self, "tr_panel", None),
                      getattr(self, "bl_panel", None)):
            hide = getattr(panel, "hide_floating_legend", None)
            if callable(hide):
                hide()
        self._stop_bridge()
        super().closeEvent(event)

    def _build_statusbar(self):
        """Two status labels: left message + right open hint."""
        bar = self.statusBar()
        bar.setObjectName("statusbar")
        bar.setSizeGripEnabled(False)
        bar.setFixedHeight(32)
        self.status_label = QtWidgets.QLabel("", self)
        self.status_label.setObjectName("status_label")
        self.status_label.setAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter)
        self.status_label.setSizePolicy(
            QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Preferred)
        self.status_label.setMinimumWidth(0)
        self.status_right = QtWidgets.QLabel("", self)
        self.status_right.setObjectName("status_right")
        self.status_right.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        self.status_right.setSizePolicy(
            QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        self.status_right.setMinimumWidth(0)
        bar.addWidget(self.status_label, 0)
        bar.addPermanentWidget(self.status_right, 1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "status_right", None) is not None:
            self._refresh_status_right()
        self._sync_onboarding_overlay_geometry()

    @classmethod
    def _ratio_height(cls, width):
        base_w, base_h = cls.BASE_WINDOW
        return max(1, int(round(width * float(base_h) / float(base_w))))

    @classmethod
    def _initial_size(cls):
        screen = QtGui.QGuiApplication.primaryScreen()
        if screen is None:
            return cls.BASE_WINDOW
        avail = screen.availableGeometry()
        if (avail.width() >= cls.MIN_WINDOW_WIDTH
                and avail.height() >= cls.MIN_WINDOW_HEIGHT):
            width = max(
                cls.MIN_WINDOW_WIDTH,
                min(cls.BASE_WINDOW[0], int(avail.width() * 0.96)),
            )
            height = max(
                cls.MIN_WINDOW_HEIGHT,
                min(cls.BASE_WINDOW[1], int(avail.height() * 0.94)),
            )
            return width, height
        return cls.MIN_WINDOW_WIDTH, cls.MIN_WINDOW_HEIGHT

    def _apply_initial_geometry(self):
        self.setMinimumSize(self.MIN_WINDOW_WIDTH, self.MIN_WINDOW_HEIGHT)
        geom = getattr(self, "_startup_prefs", {}).get("window_geometry")
        if self._geometry_fits_any_screen(geom):
            w = max(self.MIN_WINDOW_WIDTH, int(geom["width"]))
            h = max(self.MIN_WINDOW_HEIGHT, int(geom["height"]))
            self.setGeometry(int(geom["x"]), int(geom["y"]), w, h)
            self._frame_centered = True
            if geom.get("maximized"):
                self.setWindowState(self.windowState() | QtCore.Qt.WindowMaximized)
            return
        width, height = self._initial_size()
        self.resize(width, height)
        self._frame_centered = False
        self._center_frame()

    @staticmethod
    def _geometry_fits_any_screen(geom):
        if not isinstance(geom, dict):
            return False
        try:
            rect = QtCore.QRect(
                int(geom["x"]), int(geom["y"]),
                int(geom["width"]), int(geom["height"]),
            )
        except (KeyError, TypeError, ValueError):
            return False
        if rect.width() < 320 or rect.height() < 240:
            return False
        screens = QtGui.QGuiApplication.screens() or []
        if not screens:
            return True
        for screen in screens:
            avail = screen.availableGeometry()
            inter = avail.intersected(rect)
            if inter.width() >= 100 and inter.height() >= 80:
                return True
        return False

    def _center_frame(self):
        """Center the native frame on the usable screen."""
        screen = self.screen() or QtGui.QGuiApplication.primaryScreen()
        if screen is None:
            return
        frame = self.frameGeometry()
        frame.moveCenter(screen.availableGeometry().center())
        self.move(frame.topLeft())

    def showEvent(self, event):
        """Re-center once after the native window frame exists."""
        super().showEvent(event)
        if not getattr(self, "_frame_centered", False):
            self._frame_centered = True
            self._center_frame()
        self._apply_native_title_bar()
        self._sync_floating_legends(defer=True)
        self._maybe_schedule_onboarding()

    def changeEvent(self, event):
        super().changeEvent(event)
        etype = event.type()
        if etype == QtCore.QEvent.WindowStateChange:
            if self.isMinimized():
                for panel in (getattr(self, "tr_panel", None),
                              getattr(self, "bl_panel", None)):
                    hide = getattr(panel, "hide_floating_legend", None)
                    if callable(hide):
                        hide()
            else:
                self._sync_floating_legends(defer=True)
        elif etype == QtCore.QEvent.ActivationChange:
            if self.isActiveWindow() and not self.isMinimized():
                self._sync_floating_legends(defer=True)

    def _sync_floating_legends(self, defer=False):
        for panel in (getattr(self, "tr_panel", None),
                      getattr(self, "bl_panel", None)):
            if panel is None or getattr(panel, "legend_window", None) is None:
                continue
            if defer:
                sched = getattr(panel, "_schedule_floating_legend_sync", None)
                if callable(sched):
                    sched()
            else:
                place = getattr(panel, "_place_floating_legend", None)
                if callable(place):
                    place()

    def _apply_native_title_bar(self):
        """Sync dark title bar attribute on Windows 10/11 when available."""
        if sys.platform != "win32":
            return
        try:
            hwnd = int(self.winId())
        except Exception:               # noqa: BLE001
            return
        if not hwnd:
            return
        try:
            import ctypes
            import ctypes.wintypes

            dark = 1 if self.theme_mode == "dark" else 0
            value = ctypes.c_int(dark)
            for attribute in (20, 19):
                try:
                    result = ctypes.windll.dwmapi.DwmSetWindowAttribute(
                        ctypes.wintypes.HWND(hwnd), int(attribute),
                        ctypes.byref(value), ctypes.sizeof(value))
                except Exception:       # noqa: BLE001
                    result = -1
                if result == 0:
                    break
            FLAGS = 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020
            ctypes.windll.user32.SetWindowPos(
                ctypes.wintypes.HWND(hwnd), None, 0, 0, 0, 0, FLAGS)
            try:
                ctypes.windll.dwmapi.DwmFlush()
            except Exception:           # noqa: BLE001
                pass
            self.setWindowTitle(self.windowTitle())
        except Exception:               # noqa: BLE001
            pass

    def _on_legend_visibility_action(self, checked=False):
        """Settings -> Show Legends toggle."""
        self.set_legends_visible(bool(checked))

    def set_legends_visible(self, visible, persist=True, reset_closed=True):
        """Show or hide both floating legend windows."""
        self._legend_visible = bool(visible)
        if persist:
            prefs_mod.write_prefs(show_legends=self._legend_visible)
        action = self._actions.get("action_settings_show_legend")
        if action is not None and action.isChecked() != self._legend_visible:
            action.blockSignals(True)
            action.setChecked(self._legend_visible)
            action.blockSignals(False)
        for panel in (self.tr_panel, self.bl_panel):
            setter = getattr(panel, "set_legend_visible", None)
            if callable(setter):
                try:
                    setter(self._legend_visible, reset_closed=reset_closed)
                except TypeError:
                    setter(self._legend_visible)

    def show_legend_window(self, which="tr"):
        """Restore global legend visibility and raise the selected legend window."""
        panel = self.tr_panel if which == "tr" else self.bl_panel
        if getattr(panel, "legend_window", None) is None:
            return
        self.set_legends_visible(
            True, persist=not self._legend_visible, reset_closed=False)
        panel.show_floating_legend()

    # ------------------------------------------------------------------ #
    # Panel signal wiring
    # ------------------------------------------------------------------ #
    def _connect_panels(self):
        self.heat_panel.picked.connect(self._on_heat_picked)
        self.heat_panel.before_pick.connect(
            lambda seq: self._capture_pre_press_selection("heat", seq))
        self.heat_panel.double_click_reset.connect(
            self._on_heat_double_click_reset)
        self.heat_panel.scale_changed.connect(self._on_heatmap_scale_action)
        self.heat_panel.linlog_threshold_changed.connect(
            lambda t: self._on_linlog_threshold_changed(t, final=False))
        self.heat_panel.linlog_threshold_finished.connect(
            lambda t: self._on_linlog_threshold_changed(t, final=True))
        self.heat_panel.linlog_edit_requested.connect(
            lambda: self._edit_linlog_range(source="heat"))
        self.heat_panel.color_range_requested.connect(self._edit_color_range)
        self.heat_panel.context_menu_requested.connect(
            lambda pos: self._show_plot_context_menu("heatmap", pos))
        self.heat_panel.colorbar_context_menu_requested.connect(
            self._show_colorbar_context_menu)
        self.heat_panel.axis_range_requested.connect(self._edit_heat_axis)

        self.tr_panel.picked.connect(self._on_tr_picked)
        self.tr_panel.before_pick.connect(
            lambda seq: self._capture_pre_press_selection("tr", seq))
        self.tr_panel.reset_zoom_requested.connect(
            lambda: self._on_profile_double_click_reset("tr"))
        self.tr_panel.wheel_zoom_requested.connect(
            lambda xlim, ylim: self._apply_wheel_zoom("tr", xlim, ylim))
        self.tr_panel.scale_changed.connect(self._on_tr_scale_changed)
        self.tr_panel.linlog_threshold_changed.connect(
            lambda t: self._on_linlog_threshold_changed(t, final=False))
        self.tr_panel.linlog_threshold_finished.connect(
            lambda t: self._on_linlog_threshold_changed(t, final=True))
        self.tr_panel.linlog_edit_requested.connect(
            lambda: self._edit_linlog_range(source="tr"))
        self.tr_panel.style_changed.connect(self._on_tr_style_changed)
        self.tr_panel.fit_requested.connect(self.open_kinetics_fit_dialog)
        self.tr_panel.show_changed.connect(self._on_show_tr_changed)
        self.tr_panel.retain_requested.connect(self.retain_kinetics)
        self.tr_panel.selection_entered.connect(self._select_wavelength)
        self.tr_panel.auto_y_current.connect(self._toggle_tr_lock)
        self.tr_panel.auto_y_all.connect(self._toggle_tr_all)
        self.tr_panel.auto_x_current.connect(self._toggle_tr_x_cur)
        self.tr_panel.auto_x_all.connect(self._toggle_tr_x_all)
        self.tr_panel.context_menu_requested.connect(
            lambda pos: self._show_plot_context_menu("kinetics", pos))
        self.tr_panel.axis_range_requested.connect(
            lambda axis: self._edit_axis_range("tr", axis))
        self.tr_panel.box_zoom_toggled.connect(
            lambda: self._toggle_box_zoom("tr"))
        self.tr_panel.box_zoom_chosen.connect(
            lambda xlo, xhi, ylo, yhi: self._apply_box_zoom(
                "tr", xlo, xhi, ylo, yhi))
        self.tr_panel.box_zoom_finished.connect(
            lambda: self._on_box_zoom_finished("tr"))
        self.tr_panel.avg_band_toggled.connect(
            lambda: self.toggle_avg_band("tr"))
        self.tr_panel.avg_band_changed.connect(
            lambda lo, hi: self._on_avg_band_changed("tr", lo, hi))
        self.tr_panel.avg_band_retain_requested.connect(self.retain_avg_band)
        self.tr_panel.avg_band_cancel_requested.connect(self.cancel_avg_band)
        self.tr_panel.norm_quick_requested.connect(
            lambda: self.quick_toggle_normalization("tr"))
        self.tr_panel.norm_menu_requested.connect(
            lambda pos: self._show_norm_menu("tr", pos))
        self.tr_panel.legend_hidden_changed.connect(
            lambda label, hidden: self._on_legend_hidden("tr", label, hidden))
        self.tr_panel.legend_selected_changed.connect(
            lambda label, selected: self._on_legend_selected(
                "tr", label, selected))
        self.tr_panel.legend_export_requested.connect(
            lambda key: self._export_kinetics_by_label(
                self._legend_export_label("tr", key)))
        self.tr_panel.legend_widget.retained_context_requested.connect(
            lambda label, pos: self._show_retained_curve_menu("tr", label, pos))
        self.tr_panel.legend_widget.current_context_requested.connect(
            lambda key, pos: self._show_current_kinetics_menu(key, pos))

        self.bl_panel.picked.connect(self._select_wavelength)
        self.bl_panel.before_pick.connect(
            lambda seq: self._capture_pre_press_selection("bl", seq))
        self.bl_panel.reset_zoom_requested.connect(
            lambda: self._on_profile_double_click_reset("bl"))
        self.bl_panel.wheel_zoom_requested.connect(
            lambda xlim, ylim: self._apply_wheel_zoom("bl", xlim, ylim))
        self.bl_panel.show_changed.connect(self._on_show_bl_changed)
        self.bl_panel.retain_requested.connect(self.retain_spectrum)
        self.bl_panel.selection_entered.connect(self._select_time)
        self.bl_panel.auto_y_current.connect(self._toggle_bl_lock)
        self.bl_panel.auto_y_all.connect(self._toggle_bl_all)
        self.bl_panel.auto_x_current.connect(self._toggle_bl_x_cur)
        self.bl_panel.auto_x_all.connect(self._toggle_bl_x_all)
        self.bl_panel.sync_scale.connect(self._toggle_bl_scale_sync)
        self.bl_panel.context_menu_requested.connect(
            lambda pos: self._show_plot_context_menu("spectrum", pos))
        self.bl_panel.axis_range_requested.connect(
            lambda axis: self._edit_axis_range("bl", axis))
        self.bl_panel.box_zoom_toggled.connect(
            lambda: self._toggle_box_zoom("bl"))
        self.bl_panel.box_zoom_chosen.connect(
            lambda xlo, xhi, ylo, yhi: self._apply_box_zoom(
                "bl", xlo, xhi, ylo, yhi))
        self.bl_panel.box_zoom_finished.connect(
            lambda: self._on_box_zoom_finished("bl"))
        self.bl_panel.avg_band_toggled.connect(
            lambda: self.toggle_avg_band("bl"))
        self.bl_panel.avg_band_changed.connect(
            lambda lo, hi: self._on_avg_band_changed("bl", lo, hi))
        self.bl_panel.avg_band_retain_requested.connect(self.retain_avg_band)
        self.bl_panel.avg_band_cancel_requested.connect(self.cancel_avg_band)
        self.bl_panel.norm_quick_requested.connect(
            lambda: self.quick_toggle_normalization("bl"))
        self.bl_panel.norm_menu_requested.connect(
            lambda pos: self._show_norm_menu("bl", pos))
        self.bl_panel.legend_hidden_changed.connect(
            lambda label, hidden: self._on_legend_hidden("bl", label, hidden))
        self.bl_panel.legend_selected_changed.connect(
            lambda label, selected: self._on_legend_selected(
                "bl", label, selected))
        self.bl_panel.legend_export_requested.connect(
            self._export_spectrum_by_label)
        self.bl_panel.legend_widget.retained_context_requested.connect(
            lambda label, pos: self._show_retained_curve_menu("bl", label, pos))

        self.controls_panel.open_requested.connect(self.open_files)
        self.controls_panel.chirp_requested.connect(self.open_chirp_dialog)
        self.controls_panel.file_selected.connect(self._on_file_selected)
        self.controls_panel.cmap_changed.connect(self._on_cmap_selected)
        self.controls_panel.delete_requested.connect(
            self.delete_selected_dataset)
        self.controls_panel.difference_requested.connect(
            self.open_scaled_difference)
        self.controls_panel.context_menu_requested.connect(
            self._show_dataset_list_context_menu)

        self.heat_panel.interaction_finished.connect(self._finish_interaction)
        self.tr_panel.interaction_finished.connect(self._finish_interaction)
        self.bl_panel.interaction_finished.connect(self._finish_interaction)

        self.heat_panel.hover_hint_changed.connect(self.set_hover_hint)
        self.tr_panel.hover_hint_changed.connect(self.set_hover_hint)
        self.tr_panel.legend_widget.hover_hint_changed.connect(self.set_hover_hint)
        self.bl_panel.hover_hint_changed.connect(self.set_hover_hint)
        self.bl_panel.legend_widget.hover_hint_changed.connect(self.set_hover_hint)
        self.controls_panel.hover_hint_changed.connect(self.set_hover_hint)

    # ------------------------------------------------------------------ #
    # Data loading, current selection, curve slices, and crosshair sync
    # ------------------------------------------------------------------ #
    def open_files(self, _checked=False, paths=None):
        """File->Open: load one or more CSV/UFS datasets."""
        if paths is None:
            start_dir = prefs_mod.get_pref_dir("last_open_dir")
            paths, _selected = QtWidgets.QFileDialog.getOpenFileNames(
                self, ui_text(self.lang, "open_csv_file_title"), start_dir,
                "Data files (*.csv *.ufs);;CSV files (*.csv);;"
                "UFS files (*.ufs);;All files (*.*)")
            if paths:
                prefs_mod.remember_pref_dir("last_open_dir", paths[0])
        return self.load_paths(paths)

    def load_paths(self, paths, show_errors=True):
        """Load data files sequentially and return [(filename, error), ...]."""
        self._reset_undo_history()
        errors = []
        loaded = []
        first_index = len(self.data.files)
        for path in paths or ():
            name = os.path.basename(str(path))
            try:
                dataset = Dataset(str(path))
                dataset.source_record = source_file_record(dataset.path)
                self._ensure_node_id(dataset)
                self.data.files.append(dataset)
                loaded.append(str(path))
            except Exception as exc:       # noqa: BLE001
                errors.append((name, str(exc)))
                if show_errors:
                    QtWidgets.QMessageBox.critical(
                        self, "Load Error", "%s\n%s" % (name, exc))
        if first_index < len(self.data.files):
            self.set_current(first_index)
        else:
            self._sync_file_list()
        if loaded:
            for item_path in loaded:
                prefs_mod.add_recent_path(prefs_mod.RECENT_FILES_KEY, item_path)
            self._rebuild_recent_menu()
            self._journal("input", "open_files",
                          "Opened %d data file(s)" % len(loaded),
                          {"count": len(loaded), "errors": len(errors)},
                          targets=(self._file_targets(loaded) + [
                              self._dataset_target(item)
                              for item in self.data.files[first_index:]]))
        elif errors:
            self._journal("input", "open_files", "Open failed",
                          {"errors": len(errors)}, status="failed",
                          detail="; ".join(name for name, _exc in errors[:3]))
        self._update_window_title()
        return errors

    def _current_selection_values(self):
        """Return current crosshair (wavelength, time) or (None, None)."""
        dataset = self.data.dataset
        if dataset is None:
            return (None, None)
        wavelengths = np.asarray(dataset.wavelengths, dtype=float)
        times = np.asarray(dataset.times, dtype=float)
        wl_value = None
        t_value = None
        if (self.data.wl_idx is not None
                and 0 <= int(self.data.wl_idx) < wavelengths.size):
            wl_value = float(wavelengths[int(self.data.wl_idx)])
        if (self.data.t_idx is not None
                and 0 <= int(self.data.t_idx) < times.size):
            t_value = float(times[int(self.data.t_idx)])
        return (wl_value, t_value)

    def _pin_tr_view(self, wl_idx=None, t_idx=None):
        """Bind the independent top-right kinetics panel to the active dataset."""
        prev_tr = getattr(self.data, "tr_dataset", None)
        dataset = self.data.dataset
        self.data.tr_dataset = dataset
        if dataset is not prev_tr and self.is_avg_band_active("tr"):
            self.cancel_avg_band()
        if dataset is None:
            self.data.tr_wl_idx = None
            self.data.tr_t_idx = None
            return None
        n_wl = int(np.asarray(dataset.wavelengths, dtype=float).size)
        n_t = int(np.asarray(dataset.times, dtype=float).size)
        wl = self.data.wl_idx if wl_idx is None else wl_idx
        t = self.data.t_idx if t_idx is None else t_idx
        self.data.tr_wl_idx = (
            int(min(max(int(wl or 0), 0), n_wl - 1)) if n_wl else None)
        self.data.tr_t_idx = (
            int(min(max(int(t or 0), 0), n_t - 1)) if n_t else None)
        return dataset

    def _tr_view_dataset(self):
        """Return dataset displayed in the top-right kinetics plot."""
        dataset = getattr(self.data, "tr_dataset", None)
        if dataset is None or not any(item is dataset
                                      for item in self.data.files):
            return self._pin_tr_view()
        return dataset

    def _tr_wl_index(self):
        dataset = self._tr_view_dataset()
        if dataset is None:
            return None
        index = getattr(self.data, "tr_wl_idx", None)
        n_wl = int(np.asarray(dataset.wavelengths, dtype=float).size)
        if index is None or not (0 <= int(index) < n_wl):
            index = int(min(max(int(index or 0), 0), max(n_wl - 1, 0)))
            self.data.tr_wl_idx = index
        return int(index) if n_wl else None

    def _tr_t_index(self):
        dataset = self._tr_view_dataset()
        if dataset is None:
            return None
        index = getattr(self.data, "tr_t_idx", None)
        n_t = int(np.asarray(dataset.times, dtype=float).size)
        if index is None or not (0 <= int(index) < n_t):
            index = int(min(max(int(index or 0), 0), max(n_t - 1, 0)))
            self.data.tr_t_idx = index
        return int(index) if n_t else None

    def set_current(self, index, keep_tr=False):
        """Switch active dataset while optionally keeping the TR kinetics view independent."""
        if not (0 <= int(index) < len(self.data.files)):
            return
        saved = multi_dataset.capture_switch(self)
        target_ratio = getattr(self.data.files[int(index)], "ratio_label", "")
        if ratio_label(self) != target_ratio:
            keep_tr = False
            for key in ("color", "tr", "bl"):
                saved.pop(key, None)
            if multi_dataset.locked(self, "color"):
                remembered = (getattr(self, "_last_color_range", None) or {}).get(target_ratio)
                if remembered is not None:
                    saved["color"] = remembered
        if self.is_avg_band_active():
            self.cancel_avg_band()
        previous_wl, previous_t = self._current_selection_values()
        self.data.dataset = self.data.files[int(index)]
        self._reset_hover_hint()
        dataset = self.data.dataset
        self.view.show_crosshair = True
        if getattr(dataset, "chirp_individual_times", None) is None:
            self.chirp_kinetics_mode = "common"
            if self.view.heatmap_mode == "individual":
                self.view.heatmap_mode = "common"
                self._sync_heatmap_actions()
        wavelengths = np.asarray(dataset.wavelengths, dtype=float)
        times = np.asarray(dataset.times, dtype=float)
        target_wl = (DEFAULT_CROSSHAIR_WL
                     if wavelengths[0] <= DEFAULT_CROSSHAIR_WL <= wavelengths[-1]
                     else (wavelengths[0] + wavelengths[-1]) / 2.0)
        if previous_wl is not None:
            target_wl = min(max(previous_wl, float(wavelengths[0])),
                            float(wavelengths[-1]))
        self.data.wl_idx = int(np.argmin(np.abs(wavelengths - target_wl)))
        target_t = (DEFAULT_CROSSHAIR_T if times[-1] >= DEFAULT_CROSSHAIR_T
                    else (times[0] + times[-1]) / 2.0)
        if previous_t is not None:
            target_t = min(max(previous_t, float(times[0])), float(times[-1]))
        self.data.t_idx = int(np.argmin(np.abs(times - target_t)))
        saved_tr_ylim = saved.get("tr", self.ranges.tr_ylim if keep_tr else None)
        self._pin_tr_view()
        self.ranges.vmin, self.ranges.vmax = saved.get("color", (None, None))
        self.ranges.bl_ylim = saved.get("bl")
        if not keep_tr:
            self.ranges.tr_ylim = None
        if (self.view.tr_scale == "linlog"
                or self.view.heatmap_time_scale == "linlog"):
            self._ensure_linlog_threshold()
        self._sync_file_list()
        self.redraw_heatmap()
        self.redraw_bl()
        self.redraw_tr()
        if saved_tr_ylim is not None:
            self.ranges.tr_ylim = tuple(float(v) for v in saved_tr_ylim)
            self.tr_panel.update_ylim(self.ranges.tr_ylim)
        if "bl" in saved:
            self.ranges.bl_ylim = saved["bl"]
            self.bl_panel.update_ylim(self.ranges.bl_ylim)
        multi_dataset.restore_switch(self, saved)
        self._sync_toolbars()
        self._sync_sel_entries()
        self._update_status()
        self._refresh_pipeline_history()
        self._update_window_title()

    def _current_tr_times(self):
        """Return active TR kinetics time axis (common or per-wavelength)."""
        dataset = self._tr_view_dataset()
        if dataset is None:
            return np.array([], dtype=float)
        wl_idx = self._tr_wl_index()
        if wl_idx is None:
            return np.asarray(dataset.times, dtype=float)
        return pipeline_helpers.curve_slice(
            dataset, "tr", wl_idx, self.chirp_kinetics_mode)[0]

    def _current_tr_values(self):
        """Return active TR kinetics values scaled by unit_scale."""
        dataset = self._tr_view_dataset()
        if dataset is None:
            return np.array([], dtype=float)
        wl_idx = self._tr_wl_index()
        if wl_idx is None:
            return np.array([], dtype=float)
        _times, values = pipeline_helpers.curve_slice(
            dataset, "tr", wl_idx, self.chirp_kinetics_mode)
        return values * signal_scale(self)

    def _current_bl_values(self):
        """Return active BL spectrum values (unscaled)."""
        if self.data.dataset is None:
            return np.array([], dtype=float)
        _wavelengths, values = pipeline_helpers.curve_slice(
            self.data.dataset, "bl", self.data.t_idx, self.view.heatmap_mode)
        return values.copy()

    def _current_crosshair_time(self):
        """Return crosshair delay time (ps) respecting per-wavelength heatmap mode."""
        dataset = self.data.dataset
        if dataset is None:
            return 0.0
        times = np.asarray(dataset.times, dtype=float)
        individual_times = getattr(dataset, "chirp_individual_times", None)
        if (self.view.heatmap_mode == "individual"
                and individual_times is not None
                and np.asarray(individual_times).ndim == 2
                and np.asarray(individual_times).shape[0]
                == np.asarray(dataset.wavelengths).size):
            row = np.asarray(individual_times, dtype=float)[self.data.wl_idx]
            if 0 <= int(self.data.t_idx) < row.size:
                return float(row[int(self.data.t_idx)])
        if 0 <= int(self.data.t_idx) < times.size:
            return float(times[int(self.data.t_idx)])
        return 0.0

    def _current_tr_label(self):
        dataset = self._tr_view_dataset()
        wl_idx = self._tr_wl_index()
        if dataset is None or wl_idx is None:
            return ""
        wavelengths = np.asarray(dataset.wavelengths, dtype=float)
        return "%.2f nm" % float(wavelengths[wl_idx])

    def _current_bl_label(self):
        if self.data.dataset is None:
            return ""
        return "%.3f ps" % self._current_crosshair_time()

    def _tr_ylabel(self):
        label = normalization_mod.format_axis_label(
            self._norm_state("tr"), "ps")
        return label or self._signal_ylabel()

    def _bl_ylabel(self):
        label = normalization_mod.format_axis_label(
            self._norm_state("bl"), "nm")
        return label or self._signal_ylabel()

    def _wl_axis_label(self):
        return wl_axis_label(self.view.wl_mode)

    def _on_heat_picked(self, wl_idx, t_idx):
        self.view.show_crosshair = True
        self.data.wl_idx = int(wl_idx)
        self.data.t_idx = int(t_idx)
        self._pin_tr_view(self.data.wl_idx, self.data.t_idx)
        self._update_selection_views()

    def _on_tr_picked(self, time_value):
        self._select_time(time_value, current_axis=True)

    def _select_time(self, time_value, current_axis=False):
        if self.data.dataset is None or time_value is None:
            return
        if not np.isfinite(time_value):
            return
        self.view.show_crosshair = True
        pinned = self._tr_view_dataset()
        if current_axis:
            times = self._current_tr_times()
            index = int(np.argmin(np.abs(times - float(time_value))))
            self.data.tr_t_idx = index
            if pinned is self.data.dataset:
                self.data.t_idx = index
        else:
            times = np.asarray(self.data.dataset.times, dtype=float)
            index = int(np.argmin(np.abs(times - float(time_value))))
            self.data.t_idx = index
            if pinned is self.data.dataset:
                self.data.tr_t_idx = index
        self._update_selection_views()

    def _select_wavelength(self, wavelength_value):
        if self.data.dataset is None or wavelength_value is None:
            return
        if not np.isfinite(wavelength_value):
            return
        self.view.show_crosshair = True
        wavelengths = np.asarray(self.data.dataset.wavelengths, dtype=float)
        self.data.wl_idx = int(
            np.argmin(np.abs(wavelengths - float(wavelength_value))))
        if self._tr_view_dataset() is self.data.dataset:
            self.data.tr_wl_idx = int(self.data.wl_idx)
        else:
            self._pin_tr_view(self.data.wl_idx, self.data.t_idx)
        self._update_selection_views()

    def select_nearest(self, wavelength_value=None, time_value=None):
        """Move crosshair indices to nearest wavelength and/or time sample."""
        if self.data.dataset is None:
            return
        self.view.show_crosshair = True
        if wavelength_value is not None and np.isfinite(wavelength_value):
            wavelengths = np.asarray(self.data.dataset.wavelengths, dtype=float)
            self.data.wl_idx = int(
                np.argmin(np.abs(wavelengths - float(wavelength_value))))
        if time_value is not None and np.isfinite(time_value):
            times = np.asarray(self.data.dataset.times, dtype=float)
            self.data.t_idx = int(
                np.argmin(np.abs(times - float(time_value))))
        self._pin_tr_view(self.data.wl_idx, self.data.t_idx)
        self._update_selection_views()

    def _is_dragging(self):
        return (self.heat_panel.is_dragging()
                or self.tr_panel.is_dragging()
                or self.bl_panel.is_dragging()
                or bool(getattr(self, "_key_scanning", False)))

    def _update_selection_views(self):
        """Update markers/crosshair immediately and throttle curve redraws during drags."""
        if self.data.dataset is None:
            return
        self.heat_panel.update_crosshair(self.data.wl_idx, self.data.t_idx)
        self.tr_panel.update_marker(
            self.data.tr_t_idx if self.data.tr_dataset is not None
            else self.data.t_idx)
        self.bl_panel.update_marker(self.data.wl_idx)
        self._sync_sel_entries()
        self._update_status()
        if self.project_path:
            self._update_window_title()
        if self._is_dragging():
            now = time.monotonic()
            if now - self._last_drag_curve_time >= 1.0 / 12.0:
                self._last_drag_curve_time = now
                self._refresh_current_curves()
            return
        self._last_drag_curve_time = 0.0
        self._refresh_current_curves()
        self._sync_kinetics_fit_history()

    def _refresh_current_curves(self):
        """Recompute current TR/BL traces, overlays, and locked Y ranges."""
        if self.data.dataset is None:
            return
        tr_times = self._current_tr_times()
        tr_label = self._current_tr_label()
        tr_values = self._apply_tr_norm(self._current_tr_values(),
                                        tr_times, CURRENT_CURVE_KEY)
        tr_tip = (self._curve_norm_tips("tr").get(CURRENT_CURVE_KEY)
                  if self._norm_active("tr") else None)
        if tr_tip is not None:
            self.tr_panel.update_current(
                tr_times, tr_values, tr_label, norm_tip=tr_tip)
        else:
            self.tr_panel.update_current(tr_times, tr_values, tr_label)
        self.tr_panel.set_current_source(self._tr_view_dataset(), tr_label)
        self._render_kinetics_fit_overlays(self._plot_spec())
        wavelengths = np.asarray(self.data.dataset.wavelengths, dtype=float)
        bl_label = self._current_bl_label()
        bl_values = self._apply_bl_norm(
            self._current_bl_values() * signal_scale(self),
            CURRENT_CURVE_KEY, x=wavelengths)
        bl_tip = (self._curve_norm_tips("bl").get(CURRENT_CURVE_KEY)
                  if self._norm_active("bl") else None)
        if bl_tip is not None:
            self.bl_panel.update_current(
                wavelengths, bl_values, bl_label, norm_tip=bl_tip)
        else:
            self.bl_panel.update_current(wavelengths, bl_values, bl_label)
        ylim_tr = self._tr_target_ylim()
        if ylim_tr is not None:
            self.ranges.tr_ylim = ylim_tr
            self.tr_panel.update_ylim(ylim_tr)
        ylim_bl = self._bl_target_ylim()
        if ylim_bl is not None:
            self.ranges.bl_ylim = ylim_bl
            self.bl_panel.update_ylim(ylim_bl)
        self._sync_sel_entries()
        self._update_status()

    def _finish_interaction(self):
        self._last_drag_curve_time = 0.0
        self._refresh_current_curves()
        self._sync_kinetics_fit_history()

    def _sync_sel_entries(self):
        if self.data.dataset is None:
            self._update_status()
            return
        tr_dataset = self._tr_view_dataset()
        tr_wl_idx = self._tr_wl_index()
        if tr_dataset is not None and tr_wl_idx is not None:
            tr_wavelengths = np.asarray(tr_dataset.wavelengths, dtype=float)
            self.tr_panel.set_selection_text(float(tr_wavelengths[tr_wl_idx]))
        self.bl_panel.set_selection_text(self._current_crosshair_time())

    # ------------------------------------------------------------------ #
    # Status bar
    # ------------------------------------------------------------------ #
    def _status_text(self):
        table = L.get(self.lang) or L["EN"]
        if self.data.dataset is None:
            return table["status_ready"]
        try:
            wavelengths = np.asarray(self.data.dataset.wavelengths, dtype=float)
            data = np.asarray(self.data.dataset.data, dtype=float)
            wl_value = float(wavelengths[self.data.wl_idx])
            delay = float(self._current_crosshair_time())
            value = float(data[self.data.wl_idx, self.data.t_idx]) \
                * signal_scale(self)
            unit_label = self._signal_ylabel()
        except Exception:               # noqa: BLE001
            return table["status_ready"]
        return table["status_pos"].format(
            wl="%.1f" % wl_value, t="%.3f" % delay,
            unit=unit_label, val="%+.3f" % value)

    def _refresh_status_right(self):
        return view_controller.refresh_status_right(self)

    def _reset_hover_hint(self):
        return view_controller.reset_hover_hint(self)

    def set_hover_hint(self, hint_key_or_text=""):
        """Update right-column contextual hint without altering status_label."""
        return view_controller.set_hover_hint(self, hint_key_or_text)

    def _update_status(self, left=None):
        """Refresh both status bar labels."""
        self.status_label.setText(self._status_text() if left is None else left)
        self._refresh_status_right()

    def _not_implemented(self, name, _checked=False):
        self._update_status("%s%s" % (name, self.NOT_IMPLEMENTED_SUFFIX))

    # ------------------------------------------------------------------ #
    # Drag and drop (.csv / .ufs / .tas)
    # ------------------------------------------------------------------ #
    @staticmethod
    def _drop_paths_from_event(event):
        mime = event.mimeData()
        if not mime.hasUrls():
            return ([], [])
        tas_paths = []
        data_paths = []
        for url in mime.urls():
            if not url.isLocalFile():
                continue
            path = os.path.abspath(url.toLocalFile())
            lower = str(path).lower()
            if lower.endswith(".tas"):
                tas_paths.append(path)
            elif lower.endswith((".csv", ".ufs")):
                data_paths.append(path)
        return (tas_paths, data_paths)

    @staticmethod
    def _csv_paths_from_event(event):
        _tas, data_paths = QtApp._drop_paths_from_event(event)
        return data_paths

    def dragEnterEvent(self, event):
        tas_paths, data_paths = self._drop_paths_from_event(event)
        if tas_paths or data_paths:
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event):
        tas_paths, data_paths = self._drop_paths_from_event(event)
        if tas_paths:
            result = self.open_project(tas_paths[0])
            if result is not None and len(tas_paths) > 1:
                self.show_toast(
                    ui_text(self.lang, "drop_extra_tas_ignored").format(
                        name=os.path.basename(tas_paths[0]),
                        n=len(tas_paths) - 1,
                    ),
                    duration=4000,
                )
            event.acceptProposedAction()
        elif data_paths:
            self.load_paths(data_paths)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)

    # ------------------------------------------------------------------ #
    # Pipeline state properties, node IDs, and dialog host helpers
    # ------------------------------------------------------------------ #
    @property
    def pipeline(self):
        return self.state.pipeline.steps

    @pipeline.setter
    def pipeline(self, steps):
        self.state.pipeline.steps = list(steps or [])

    @property
    def _node_ids(self):
        return self.state.pipeline.node_ids

    @_node_ids.setter
    def _node_ids(self, value):
        self.state.pipeline.node_ids = set(value or ())

    @property
    def _node_seq(self):
        return self.state.pipeline.node_seq

    @_node_seq.setter
    def _node_seq(self, value):
        self.state.pipeline.node_seq = dict(value or {"s": 0, "n": 0, "v": 0})

    @property
    def project_path(self):
        return self.state.pipeline.project_path

    @project_path.setter
    def project_path(self, value):
        self.state.pipeline.project_path = value

    def _new_node_id(self, prefix):
        return pipeline_helpers.new_node_id(prefix, self._node_seq, self._node_ids)

    def _ensure_node_id(self, dataset):
        return pipeline_helpers.ensure_node_id(dataset, self._node_seq, self._node_ids)

    def _seed_node_ids(self, ids):
        pipeline_helpers.seed_node_ids(ids, self._node_seq, self._node_ids)

    def _reset_pipeline_state(self):
        self.pipeline = []
        self.kinetics_norm = normalization_mod.empty_state()
        self.spectrum_norm = normalization_mod.empty_state()
        self._pre_norm_view = {"tr": None, "bl": None}
        self._norm_flip_pref = {"tr": False, "bl": False}
        self._norm_mode_pref = {
            "tr": normalization_mod.MODE_TIME,
            "bl": normalization_mod.MODE_TIME,
        }
        self._norm_range_pref = {"tr": None, "bl": None}
        self._last_norm_menu = None
        self._node_ids = set()
        self._node_seq = {"s": 0, "n": 0, "v": 0}
        self._refresh_pipeline_panel()

    @property
    def unit_scale(self):
        return self.view.unit_scale

    @unit_scale.setter
    def unit_scale(self, value):
        self.view.unit_scale = float(value)

    def show_toast(self, text, duration=2500):
        self._toast_text = str(text)
        self._update_status(str(text))
        return None

    def _signal_ylabel(self):
        return ratio_label(self) or signal_label(self.view.unit_scale)

    def _get_cmap(self):
        import matplotlib

        cmap = matplotlib.colormaps.get_cmap(self.view.cmap_name).copy()
        cmap.set_bad("none")
        return cmap

    def _style_axes(self, ax, title=None):
        return self._style_preview_axes(ax, title)

    def _ask_range(self, title, lo, hi=None, parent=None):
        if hi is None and hasattr(lo, "__len__") and len(lo) == 2:
            lo, hi = float(lo[0]), float(lo[1])
        dialog = _RangeDialog(parent or self, title, float(lo), float(hi), lang=self.lang)
        self._polish_dialog(dialog)
        if dialog.exec() != QtWidgets.QDialog.Accepted:
            return None
        return (dialog.low_value(), dialog.high_value())

    def _open_qt_dialog(self, module_name, function_name, *args, **kwargs):
        from importlib import import_module

        module = import_module("ta_analyzer.ui_qt.dialogs." + module_name)
        dialog = getattr(module, function_name)(self, *args, **kwargs)
        self._polish_dialog(dialog)
        if isinstance(dialog, QtWidgets.QDialog) and not dialog.isVisible():
            dialog.show()
        return dialog

    def _polish_dialog(self, dialog):
        if dialog is None:
            return
        try:
            for button in dialog.findChildren(QtWidgets.QPushButton):
                if button.property("primary") or button.isDefault():
                    button.setProperty("primary", True)
                button.setCursor(QtCore.Qt.PointingHandCursor)
                style = button.style()
                style.unpolish(button)
                style.polish(button)
        except Exception:               # noqa: BLE001
            pass

    def _require_dataset(self, title):
        if self.data.dataset is None:
            self.show_toast("%s: open a CSV file first." % title)
            return False
        return True

    # ------------------------------------------------------------------ #
    # Controller delegates: view_controller
    # ------------------------------------------------------------------ #
    def set_theme(self, mode, persist=True): return view_controller.set_theme(self, mode, persist=persist)
    def _on_theme_action(self, mode, _checked=False): return view_controller.on_theme_action(self, mode, _checked=_checked)
    def _sync_theme_actions(self): return view_controller.sync_theme_actions(self)
    def _plot_spec(self): return view_controller.plot_spec(self)
    def _sync_plot_style_actions(self): return view_controller.sync_plot_style_actions(self)
    def _on_plot_style_action(self, style_name, _checked=False): return view_controller.on_plot_style_action(self, style_name, _checked=_checked)
    def set_plot_style(self, style_name, persist=True): return view_controller.set_plot_style(self, style_name, persist=persist)
    def _on_language_action(self, code, _checked=False): return view_controller.on_language_action(self, code, _checked=_checked)
    def set_language(self, lang, persist=True): return view_controller.set_language(self, lang, persist=persist)
    def _toggle_language(self): return view_controller.toggle_language(self)
    def _sync_language_actions(self): return view_controller.sync_language_actions(self)
    def _retranslate(self): return view_controller.retranslate(self)
    def _maybe_schedule_onboarding(self): return view_controller.maybe_schedule_onboarding(self)
    def _sync_onboarding_overlay_geometry(self): return view_controller.sync_onboarding_overlay_geometry(self)
    def toggle_quick_help(self, _checked=False, *, from_anchor_click=False):
        return view_controller.toggle_quick_help(self, from_anchor_click=from_anchor_click)
    def _sync_dialog_color_attrs(self): return view_controller.sync_dialog_color_attrs(self)
    def _style_preview_axes(self, ax, title=None): return view_controller.style_preview_axes(self, ax, title=title)
    def redraw_all(self): return view_controller.redraw_all(self)
    def redraw_heatmap(self): return view_controller.redraw_heatmap(self)
    def _tr_xlim(self): return view_controller.tr_xlim(self)
    def _current_tr_xlim_default(self): return view_controller.current_tr_xlim_default(self)
    def _bl_xlim(self): return view_controller.bl_xlim(self)
    def _retained_tr_for_plot(self): return view_controller.retained_tr_for_plot(self)
    def _retained_bl_for_plot(self): return view_controller.retained_bl_for_plot(self)
    def _tr_target_ylim(self): return view_controller.tr_target_ylim(self)
    def _bl_target_ylim(self): return view_controller.bl_target_ylim(self)
    def redraw_tr(self): return view_controller.redraw_tr(self)
    def redraw_bl(self): return view_controller.redraw_bl(self)
    def _sync_toolbars(self): return view_controller.sync_toolbars(self)
    def _on_cmap_selected(self, name): return view_controller.on_cmap_selected(self, name)
    def _on_unit_action(self, unit_label, _checked=False): return view_controller.on_unit_action(self, unit_label, _checked=_checked)
    def _sync_unit_actions(self): return view_controller.sync_unit_actions(self)
    def _sync_wl_actions(self): return view_controller.sync_wl_actions(self)
    def _on_wl_mode_action(self, mode, _checked=False): return view_controller.on_wl_mode_action(self, mode, _checked=_checked)
    def _ensure_linlog_threshold(self): return view_controller.ensure_linlog_threshold(self)
    def _on_tr_scale_changed(self, scale): return view_controller.on_tr_scale_changed(self, scale)
    def _on_tr_style_changed(self, style): return view_controller.on_tr_style_changed(self, style)
    def _on_show_tr_changed(self, visible): return view_controller.on_show_tr_changed(self, visible)
    def _on_show_bl_changed(self, visible): return view_controller.on_show_bl_changed(self, visible)
    def _on_heatmap_mode_action(self, mode, _checked=False): return view_controller.on_heatmap_mode_action(self, mode, _checked=_checked)
    def _on_chirp_mode_action(self, mode, _checked=False): return view_controller.on_chirp_mode_action(self, mode, _checked=_checked)
    def _on_heatmap_scale_action(self, scale, _checked=False): return view_controller.on_heatmap_scale_action(self, scale, _checked=_checked)
    def _on_linlog_threshold_changed(self, threshold_ps, final=False): return view_controller.on_linlog_threshold_changed(self, threshold_ps, final=final)
    def _edit_linlog_range(self, source=None): return view_controller.edit_linlog_range(self, source=source)
    def _sync_heatmap_actions(self): return view_controller.sync_heatmap_actions(self)
    def _apply_profile_x_lock(self, which): return view_controller.apply_profile_x_lock(self, which)
    def _locked_profile_x_range(self, which): return view_controller.locked_profile_x_range(self, which)
    def _sync_profile_range_to_heatmap(self): return view_controller.sync_profile_range_to_heatmap(self)
    def _toggle_tr_lock(self): return view_controller.toggle_tr_lock(self)
    def _toggle_tr_all(self): return view_controller.toggle_tr_all(self)
    def _toggle_bl_lock(self): return view_controller.toggle_bl_lock(self)
    def _toggle_bl_all(self): return view_controller.toggle_bl_all(self)
    def _toggle_tr_x_cur(self): return view_controller.toggle_tr_x_cur(self)
    def _toggle_tr_x_all(self): return view_controller.toggle_tr_x_all(self)
    def _toggle_bl_x_cur(self): return view_controller.toggle_bl_x_cur(self)
    def _toggle_bl_x_all(self): return view_controller.toggle_bl_x_all(self)
    def auto_tr(self): return view_controller.auto_tr(self)
    def auto_tr_y(self): return view_controller.auto_tr_y(self)
    def auto_bl(self): return view_controller.auto_bl(self)
    def auto_color(self): return view_controller.auto_color(self)
    def set_color_levels(self, vmin, vmax): return view_controller.set_color_levels(self, vmin, vmax)
    def set_color_center_zero(self, enabled=True): return view_controller.set_color_center_zero(self, enabled=enabled)
    def clear_color_range(self): return view_controller.clear_color_range(self)
    def _edit_color_range(self): return view_controller.edit_color_range(self)
    def set_colorbar_symmetric(self): return view_controller.set_colorbar_symmetric(self)
    def set_colorbar_symmetric_robust(self): return view_controller.set_colorbar_symmetric_robust(self)
    def set_colorbar_robust(self): return view_controller.set_colorbar_robust(self)
    def reset_colorbar_auto(self): return view_controller.reset_colorbar_auto(self)
    def _populate_colorbar_menu(self, menu): return view_controller.populate_colorbar_menu(self, menu)
    def _build_colorbar_menu(self): return view_controller.build_colorbar_menu(self)
    def _show_colorbar_context_menu(self, global_pos): return view_controller.show_colorbar_context_menu(self, global_pos)
    def _toggle_bl_scale_sync(self): return view_controller.toggle_bl_scale_sync(self)
    def _edit_axis_range(self, which, axis): return view_controller.edit_axis_range(self, which, axis)
    def _edit_heat_axis(self, axis): return view_controller.edit_heat_axis(self, axis)
    def _toggle_box_zoom(self, which): return view_controller.toggle_box_zoom(self, which)
    def _apply_box_zoom(self, which, xlo, xhi, ylo, yhi): return view_controller.apply_box_zoom(self, which, xlo, xhi, ylo, yhi)
    def _on_box_zoom_finished(self, which): return view_controller.on_box_zoom_finished(self, which)
    def can_reset_profile_zoom(self, which): return view_controller.can_reset_profile_zoom(self, which)
    def reset_profile_zoom(self, which): return view_controller.reset_profile_zoom(self, which)
    def _capture_pre_press_selection(self, which, seq): return view_controller.capture_pre_press_selection(self, which, seq)
    def _on_profile_double_click_reset(self, which): return view_controller.on_profile_double_click_reset(self, which)
    def _on_heat_double_click_reset(self, seq): return view_controller.on_heat_double_click_reset(self, seq)
    def _apply_wheel_zoom(self, which, xlim, ylim): return view_controller.apply_wheel_zoom(self, which, xlim, ylim)

    # ------------------------------------------------------------------ #
    # Controller delegates: pipeline_controller
    # ------------------------------------------------------------------ #
    def _dataset_groups(self): return pipeline_controller.dataset_groups(self)
    def _sync_file_list(self): return pipeline_controller.sync_file_list(self)
    def _on_file_selected(self, index): return pipeline_controller.on_file_selected(self, index)
    def _build_dataset_list_menu(self, target_index=None, selected_indices=None):
        return pipeline_controller.build_dataset_list_menu(
            self, target_index=target_index, selected_indices=selected_indices)
    def _show_dataset_list_context_menu(self, global_pos, target_index, selected_indices):
        return pipeline_controller.show_dataset_list_context_menu(
            self, global_pos, target_index, selected_indices)
    def add_batch_results(self, results): return pipeline_controller.add_batch_results(self, results)
    def _journal(self, kind, action, label, params=None, targets=None, status="ok", detail="", refresh=True):
        return pipeline_controller.journal(
            self, kind, action, label, params=params, targets=targets,
            status=status, detail=detail, refresh=refresh)
    def _refresh_pipeline_history(self): return pipeline_controller.refresh_pipeline_history(self)
    @staticmethod
    def _file_targets(paths, kind="file"): return pipeline_controller.file_targets(paths, kind=kind)
    @staticmethod
    def _dataset_target(dataset): return pipeline_controller.dataset_target(dataset)
    def journal_entries(self): return pipeline_controller.journal_entries(self)
    def clear_journal(self, confirm=True): return pipeline_controller.clear_journal(self, confirm=confirm)
    def save_journal(self, path=None): return pipeline_controller.save_journal(self, path=path)
    def batch_records(self): return pipeline_controller.batch_records(self)
    def last_batch_record(self): return pipeline_controller.last_batch_record(self)
    def restore_batch_record(self, record): return pipeline_controller.restore_batch_record(record)
    def clear_batch_history(self, confirm=True): return pipeline_controller.clear_batch_history(self, confirm=confirm)
    def _store_batch_record(self, record): return pipeline_controller.store_batch_record(self, record)
    def chirp_references(self): return pipeline_controller.chirp_references(self)
    def _add_shared_chirp_results(self, results): return pipeline_controller.add_shared_chirp_results(self, results)
    def run_batch_workflow(self, rows, options, name="", progress=None, reference=None):
        return pipeline_controller.run_batch_workflow(
            self, rows, options, name=name, progress=progress, reference=reference)
    def last_average_ranges(self): return pipeline_controller.last_average_ranges(self)
    def recipe_payload(self, rows, options, name="", chirp_step=None):
        return pipeline_controller.recipe_payload(self, rows, options, name=name, chirp_step=chirp_step)
    def save_batch_recipe(self, path, rows, options, name="", chirp_step=None):
        return pipeline_controller.save_batch_recipe(self, path, rows, options, name=name, chirp_step=chirp_step)
    def load_batch_recipe(self, path): return pipeline_controller.load_batch_recipe(path)
    def apply_batch_recipe(self, recipe, confirm=True): return pipeline_controller.apply_batch_recipe(self, recipe, confirm=confirm)
    def _selected_dataset_indices(self): return pipeline_controller.selected_dataset_indices(self)
    def delete_selected_datasets(self, indices, confirm=True): return pipeline_controller.delete_selected_datasets(self, indices, confirm=confirm)
    def delete_selected_dataset(self, confirm=True): return pipeline_controller.delete_selected_dataset(self, confirm=confirm)
    def _record_op(self, op, inputs, params, dataset, refresh=True): return pipeline_controller.record_op(self, op, inputs, params, dataset, refresh=refresh)
    def _record_view_op(self, op, params, replace_existing=False, coalesce=True):
        return pipeline_controller.record_view_op(self, op, params, replace_existing=replace_existing, coalesce=coalesce)
    def _recorded_view_state(self): return pipeline_controller.recorded_view_state(self)
    def _kinetics_selection(self): return pipeline_controller.kinetics_selection(self)
    def _restore_kinetics_selection(self, selection): return pipeline_controller.restore_kinetics_selection(self, selection)
    def _restore_recorded_view_state(self, spectrum_selection=None, kinetics_selection=None):
        return pipeline_controller.restore_recorded_view_state(
            self, spectrum_selection=spectrum_selection, kinetics_selection=kinetics_selection)
    def _apply_op_result(self, result): return pipeline_controller.apply_op_result(self, result)
    def _pipeline_source_ids(self): return pipeline_controller.pipeline_source_ids(self)
    def _pipeline_suffix_chain(self): return pipeline_controller.pipeline_suffix_chain(self)
    def _pipeline_step_summary(self, step): return pipeline_controller.pipeline_step_summary(self, step)
    def show_pipeline_panel(self, tab=None): return pipeline_controller.show_pipeline_panel(self, tab=tab)
    def _refresh_pipeline_panel(self): return pipeline_controller.refresh_pipeline_panel(self)
    def _apply_pipeline_display_modes(self): return pipeline_controller.apply_pipeline_display_modes(self)
    def replay_pipeline(self, silent=False, keep_view=False): return pipeline_controller.replay_pipeline(self, silent=silent, keep_view=keep_view)
    def _show_pipeline_report(self, report, title="Pipeline Replay"): return pipeline_controller.show_pipeline_report(self, report, title=title)
    def _remove_selected_pipeline_step(self, confirm=True): return pipeline_controller.remove_selected_pipeline_step(self, confirm=confirm)
    def clear_pipeline(self, confirm=True): return pipeline_controller.clear_pipeline(self, confirm=confirm)
    def batch_apply_pipeline(self, paths=None): return pipeline_controller.batch_apply_pipeline(self, paths=paths)
    def _open_batch_dialog(self, paths, source_ids): return pipeline_controller.open_batch_dialog(self, paths, source_ids)
    @staticmethod
    def _group_paths(paths, source_count, group_mode): return pipeline_controller.group_paths(paths, source_count, group_mode)
    def _run_pipeline_group(self, group, source_ids, outdir,
                            time_tolerance=pipeline_controller.TIME_AXIS_TOLERANCE_PS,
                            resample=False):
        return pipeline_controller.run_pipeline_group(
            self, group, source_ids, outdir, time_tolerance=time_tolerance, resample=resample)
    def _run_batch(self, paths, source_ids, group_mode, outdir,
                   time_tolerance=pipeline_controller.TIME_AXIS_TOLERANCE_PS,
                   resample=False, progress=None):
        return pipeline_controller.run_batch(
            self, paths, source_ids, group_mode, outdir,
            time_tolerance=time_tolerance, resample=resample, progress=progress)
    @staticmethod
    def _batch_summary_lines(result, resample): return pipeline_controller.batch_summary_lines(result, resample)
    def _pick_csv_files(self, title): return pipeline_controller.pick_csv_files(self, title)
    def average_multiple_datasets(self): return pipeline_controller.average_multiple_datasets(self)
    def sum_multiple_datasets(self): return pipeline_controller.sum_multiple_datasets(self)
    def subtract_multiple_datasets(self): return pipeline_controller.subtract_multiple_datasets(self)
    def _combine_from_dialog(self, op, title, dialog_title, verb, note):
        return pipeline_controller.combine_from_dialog(self, op, title, dialog_title, verb, note)
    @staticmethod
    def _time_mismatch_summary(items, ref_t, ref_wl): return pipeline_controller.time_mismatch_summary(items, ref_t, ref_wl)
    def _combine_datasets(self, op, paths, title="", verb="Combined",
                          note="", allow_interpolation=True, force_resample=False):
        return pipeline_controller.combine_datasets(
            self, op, paths, title=title, verb=verb, note=note,
            allow_interpolation=allow_interpolation, force_resample=force_resample)
    def _record_data_selection(self, which, source, curve_label=None):
        return pipeline_controller.record_data_selection(self, which, source, curve_label=curve_label)

    # ------------------------------------------------------------------ #
    # Controller delegates: fit_controller
    # ------------------------------------------------------------------ #
    def _visible_kinetics_fit_curves(self): return fit_controller.visible_kinetics_fit_curves(self)
    def _fit_processing_steps(self, node): return fit_controller.fit_processing_steps(self, node)
    def _kinetics_fit_candidates(self, curve_key): return fit_controller.kinetics_fit_candidates(self, curve_key)
    def _kinetics_fit_overlay(self, record, curves): return fit_controller.kinetics_fit_overlay(self, record, curves)
    def _active_kinetics_fit_overlays(self): return fit_controller.active_kinetics_fit_overlays(self)
    def _render_kinetics_fit_overlays(self, colors): return fit_controller.render_kinetics_fit_overlays(self, colors)
    def _kinetics_fit_history(self): return fit_controller.kinetics_fit_history(self)
    def _sync_kinetics_fit_history(self): return fit_controller.sync_kinetics_fit_history(self)
    def _kinetics_fit_enabled(self): return fit_controller.kinetics_fit_enabled(self)
    def _sync_kinetics_fit_actions(self): return fit_controller.sync_kinetics_fit_actions(self)
    def open_kinetics_fit_dialog(self, _checked=False, *, curve_key=None, candidate=None):
        return fit_controller.open_kinetics_fit_dialog(self, _checked, curve_key=curve_key, candidate=candidate)
    def _forget_kinetics_fit_dialog(self, dialog): return fit_controller.forget_kinetics_fit_dialog(self, dialog)
    def _close_kinetics_fit_dialog(self): return fit_controller.close_kinetics_fit_dialog(self)
    def _add_kinetics_fits(self, records): return fit_controller.add_kinetics_fits(self, records)
    def _remove_kinetics_fit(self, key): return fit_controller.remove_kinetics_fit(self, key)
    def _toggle_kinetics_fit_overlay(self, record): return fit_controller.toggle_kinetics_fit_overlay(self, record)
    @staticmethod
    def _read_kinetics_fit_records(records): return fit_controller.read_kinetics_fit_records(records)
    def _global_kinetics_fit_enabled(self): return fit_controller.global_kinetics_fit_enabled(self)
    def _global_kinetics_fit_source(self): return fit_controller.global_kinetics_fit_source(self)
    def open_global_kinetics_fit_dialog(self, _checked=False): return fit_controller.open_global_kinetics_fit_dialog(self, _checked)
    def _forget_global_kinetics_fit_dialog(self, dialog): return fit_controller.forget_global_kinetics_fit_dialog(self, dialog)
    def _close_global_kinetics_fit_dialog(self): return fit_controller.close_global_kinetics_fit_dialog(self)
    def _sync_global_kinetics_fit(self): return fit_controller.sync_global_kinetics_fit(self)
    def _add_global_kinetics_fits(self, records): return fit_controller.add_global_kinetics_fits(self, records)
    def _remove_global_kinetics_fit(self, key): return fit_controller.remove_global_kinetics_fit(self, key)
    @staticmethod
    def _read_global_kinetics_fit_records(records, global_fit_inputs=None, node_map=None):
        return fit_controller.read_global_kinetics_fit_records(
            records, global_fit_inputs=global_fit_inputs, node_map=node_map)
    def _peak_tracking_enabled(self): return fit_controller.peak_tracking_enabled(self)
    def _peak_tracking_source(self): return fit_controller.peak_tracking_source(self)
    def open_peak_tracking_dialog(self, _checked=False): return fit_controller.open_peak_tracking_dialog(self, _checked)
    def _forget_peak_tracking_dialog(self, dialog): return fit_controller.forget_peak_tracking_dialog(self, dialog)
    def _close_peak_tracking_dialog(self): return fit_controller.close_peak_tracking_dialog(self)
    def _sync_peak_tracking_dialog(self): return fit_controller.sync_peak_tracking_dialog(self)

    # ------------------------------------------------------------------ #
    # Controller delegates: plot_actions
    # ------------------------------------------------------------------ #
    def _norm_state(self, which): return plot_actions.norm_state(self, which)
    def _norm_active(self, which): return plot_actions.norm_active(self, which)
    def _norm_reference_text(self, which): return plot_actions.norm_reference_text(self, which)
    def _normalization_time(self): return plot_actions.normalization_time(self)
    def _normalization_wavelength(self): return plot_actions.normalization_wavelength(self)
    @staticmethod
    def _individual_times_available_for(dataset): return plot_actions.individual_times_available_for(dataset)
    def _individual_times_available(self): return plot_actions.individual_times_available(self)
    def _curve_norm_scale(self, which, y, x, label): return plot_actions.curve_norm_scale(self, which, y, x, label)
    def _curve_norm_eval(self, which, y, x, label): return plot_actions.curve_norm_eval(self, which, y, x, label)
    def _curve_norm_factor(self, which, label, y=None, x=None): return plot_actions.curve_norm_factor(self, which, label, y=y, x=x)
    def _curve_norm_tips(self, which): return plot_actions.curve_norm_tips(self, which)
    def _apply_tr_norm(self, y, t=None, label=None): return plot_actions.apply_tr_norm(self, y, t=t, label=label)
    def _current_spectrum_key(self): return plot_actions.current_spectrum_key(self)
    def _spectrum_norm_factor(self, label=None, y=None, x=None): return plot_actions.spectrum_norm_factor(self, label=label, y=y, x=x)
    def _apply_bl_norm(self, y, label=None, x=None): return plot_actions.apply_bl_norm(self, y, label=label, x=x)
    def _normalize_targets(self, which): return plot_actions.normalize_targets(self, which)
    def _freeze_kinetics_view(self): return plot_actions.freeze_kinetics_view(self)
    def normalize_kinetics_at_selection(self): return plot_actions.normalize_kinetics_at_selection(self)
    def normalize_spectrum_at_selection(self): return plot_actions.normalize_spectrum_at_selection(self)
    def normalize_peak_visible(self, which): return plot_actions.normalize_peak_visible(self, which)
    def normalize_peak_full(self, which): return plot_actions.normalize_peak_full(self, which)
    def toggle_norm_flip_sign(self, which): return plot_actions.toggle_norm_flip_sign(self, which)
    def open_normalization_window_dialog(self, which): return plot_actions.open_normalization_window_dialog(self, which)
    def quick_toggle_normalization(self, which): return plot_actions.quick_toggle_normalization(self, which)
    def _norm_idle_tooltip(self, which): return plot_actions.norm_idle_tooltip(self, which)
    def _freeze_spectrum_view(self): return plot_actions.freeze_spectrum_view(self)
    def _normalize_profile_at_selection(self, which): return plot_actions.normalize_profile_at_selection(self, which)
    def _show_normalization_skips(self, which, summary, skipped): return plot_actions.show_normalization_skips(self, which, summary, skipped)
    def clear_kinetics_normalization(self): return plot_actions.clear_kinetics_normalization(self)
    def clear_spectrum_normalization(self): return plot_actions.clear_spectrum_normalization(self)
    def _clear_norm_action(self, which): return plot_actions.clear_norm_action(self, which)
    def _register_norm_factor(self, which, label, source_label): return plot_actions.register_norm_factor(self, which, label, source_label)
    def _drop_norm_scale(self, which, label): return plot_actions.drop_norm_scale(self, which, label)
    def _sync_recorded_norm_factors(self, which): return plot_actions.sync_recorded_norm_factors(self, which)
    @staticmethod
    def _make_tsv(headers, cols): return plot_actions.make_tsv(headers, cols)
    @staticmethod
    def _set_clipboard(text): return plot_actions.set_clipboard(text)
    def _copy_kinetics(self, include_current=True): return plot_actions.copy_kinetics(self, include_current=include_current)
    def _copy_spectrum(self, include_current=True): return plot_actions.copy_spectrum(self, include_current=include_current)
    def _copy_heatmap(self): return plot_actions.copy_heatmap(self)
    def _copy_selection(self): return plot_actions.copy_selection(self)
    def _build_plot_menu(self, which): return plot_actions.build_plot_menu(self, which)
    def _add_plot_image_actions(self, menu, plot_key): return plot_actions.add_plot_image_actions(self, menu, plot_key)
    def _populate_normalization_menu(self, menu, which): return plot_actions.populate_normalization_menu(self, menu, which)
    def _add_normalization_menu(self, menu, which): return plot_actions.add_normalization_menu(self, menu, which)
    def _show_norm_menu(self, which, global_pos): return plot_actions.show_norm_menu(self, which, global_pos)
    def _show_plot_context_menu(self, which, global_pos): return plot_actions.show_plot_context_menu(self, which, global_pos)
    def open_background_dialog(self, on_applied=None): return plot_actions.open_background_dialog(self, on_applied=on_applied)
    def open_smooth_dialog(self, profile=None): return plot_actions.open_smooth_dialog(self, profile=profile)
    def open_crop_dialog(self): return plot_actions.open_crop_dialog(self)
    def open_t0_dialog(self): return plot_actions.open_t0_dialog(self)
    def open_chirp_dialog(self): return plot_actions.open_chirp_dialog(self)
    def open_manual_fit_dialog(self): return plot_actions.open_manual_fit_dialog(self)
    def open_scaled_difference(self, datasets=None): return plot_actions.open_scaled_difference(self, datasets=datasets)
    def _add_scaled_difference(self, inputs, params, result): return plot_actions.add_scaled_difference(self, inputs, params, result)
    def _open_manual_fit_window(self, host_win=None, host_fit_state=None, host_refresh=None):
        return plot_actions.open_manual_fit_window(self, host_win=host_win, host_fit_state=host_fit_state, host_refresh=host_refresh)
    def chirp_t0(self, wavelengths, a, b, c, wl_bounds=None): return plot_actions.chirp_t0(self, wavelengths, a, b, c, wl_bounds=wl_bounds)
    def apply_chirp_correction(self, wavelengths, times, data, a, b, c):
        return plot_actions.apply_chirp_correction(self, wavelengths, times, data, a, b, c)
    def apply_chirp_correction_high_order(self, wavelengths, times, data, a, b, c, start=-2.0, stop=10.0, extra_points=60):
        return plot_actions.apply_chirp_correction_high_order(self, wavelengths, times, data, a, b, c, start=start, stop=stop, extra_points=extra_points)
    def _chirp_step_params(self, fit_state, output_mode, heatmap_label):
        return plot_actions.chirp_step_params(self, fit_state, output_mode, heatmap_label)
    @staticmethod
    def _uniformly_reduce_chirp_points(points, min_points=3): return plot_actions.uniformly_reduce_chirp_points(points, min_points=min_points)
    def _capture_chirp_main_view(self): return plot_actions.capture_chirp_main_view(self)
    def _restore_chirp_main_view(self, view): return plot_actions.restore_chirp_main_view(self, view)

    # ------------------------------------------------------------------ #
    # Controller delegates: retained_ops
    # ------------------------------------------------------------------ #
    def add_batch_curves(self, products): return retained_ops.add_batch_curves(self, products)
    @staticmethod
    def _dedupe_retained_labels(items): return retained_ops.dedupe_retained_labels(items)
    @staticmethod
    def _dataset_source_tip(dataset): return retained_ops.dataset_source_tip(dataset)
    @staticmethod
    def _dataset_tag(dataset): return retained_ops.dataset_tag(dataset)
    def _unique_retained_label(self, which, base, dataset): return retained_ops.unique_retained_label(self, which, base, dataset)
    def _current_curve_recipe(self, which): return retained_ops.current_curve_recipe(self, which)
    def _curve_recipe_with_factor(self, recipe): return retained_ops.curve_recipe_with_factor(self, recipe)
    def _rebuild_retained_curves(self): return retained_ops.rebuild_retained_curves(self)
    def retain_kinetics(self, _checked=False): return retained_ops.retain_kinetics(self, _checked=_checked)
    def retain_spectrum(self, _checked=False): return retained_ops.retain_spectrum(self, _checked=_checked)
    def remove_current_kinetics(self): return retained_ops.remove_current_kinetics(self)
    def remove_current_spectrum(self): return retained_ops.remove_current_spectrum(self)
    def remove_last_retained_kinetics(self): return retained_ops.remove_last_retained_kinetics(self)
    def _remove_retained_kinetics_at(self, index, undo_label, operation): return retained_ops.remove_retained_kinetics_at(self, index, undo_label, operation)
    def remove_last_retained_spectrum(self): return retained_ops.remove_last_retained_spectrum(self)
    def _remove_retained_spectrum_at(self, index, undo_label, operation): return retained_ops.remove_retained_spectrum_at(self, index, undo_label, operation)
    def show_all_curves(self, _checked=False): return retained_ops.show_all_curves(self, _checked=_checked)
    def clear_retained_kinetics(self, _checked=False): return retained_ops.clear_retained_kinetics(self, _checked=_checked)
    def clear_retained_spectra(self, _checked=False): return retained_ops.clear_retained_spectra(self, _checked=_checked)
    def _remove_selected_retained_curves(self, which): return retained_ops.remove_selected_retained_curves(self, which)
    def average_kinetics(self): return retained_ops.average_kinetics(self)
    def average_kinetics_range(self, lo, hi): return retained_ops.average_kinetics_range(self, lo, hi)
    def average_spectrum(self): return retained_ops.average_spectrum(self)
    def average_spectrum_range(self, lo, hi): return retained_ops.average_spectrum_range(self, lo, hi)
    def _current_curve_hidden(self, which): return retained_ops.current_curve_hidden(self, which)
    def _legend_export_label(self, which, key): return retained_ops.legend_export_label(self, which, key)
    def _on_legend_hidden(self, which, label, hidden): return retained_ops.on_legend_hidden(self, which, label, hidden)
    def _on_legend_selected(self, which, label, selected): return retained_ops.on_legend_selected(self, which, label, selected)
    def _record_curve_pick(self, which, label, source="exported"): return retained_ops.record_curve_pick(self, which, label, source=source)
    def _show_current_kinetics_menu(self, key, global_pos): return retained_ops.show_current_kinetics_menu(self, key, global_pos)
    def _show_retained_curve_menu(self, which, label, global_pos): return retained_ops.show_retained_curve_menu(self, which, label, global_pos)
    def _copy_retained_kinetics(self, label): return retained_ops.copy_retained_kinetics(self, label)
    def _export_kinetics_by_label(self, label): return retained_ops.export_kinetics_by_label(self, label)
    def _copy_retained_spectrum(self, label): return retained_ops.copy_retained_spectrum(self, label)
    def _export_spectrum_by_label(self, key): return retained_ops.export_spectrum_by_label(self, key)
    def toggle_avg_band(self, which): return retained_ops.toggle_avg_band(self, which)
    def start_avg_band(self, which, focus_input=False): return retained_ops.start_avg_band(self, which, focus_input=focus_input)
    def cancel_avg_band(self): return retained_ops.cancel_avg_band(self)
    def retain_avg_band(self): return retained_ops.retain_avg_band(self)
    def is_avg_band_active(self, which=None): return retained_ops.is_avg_band_active(self, which=which)
    def _on_avg_band_changed(self, which, lo, hi): return retained_ops.on_avg_band_changed(self, which, lo, hi)
    def _resync_avg_band(self): return retained_ops.resync_avg_band(self)

    # ------------------------------------------------------------------ #
    # Controller delegates: undo, smoke_hooks, export_actions, project_io
    # ------------------------------------------------------------------ #
    def _reset_undo_history(self): return undo_mod.reset_undo_history(self)
    def _sync_undo_actions(self): return undo_mod.sync_undo_actions(self)
    def _workspace_snapshot(self, label=""): return undo_mod.workspace_snapshot(self, label=label)
    def _restore_workspace(self, snapshot): return undo_mod.restore_workspace(self, snapshot)
    def _push_undo(self, label): return undo_mod.push_undo(self, label)
    def undo_workspace(self, _checked=False): return undo_mod.undo_workspace(self, _checked=_checked)
    def redo_workspace(self, _checked=False): return undo_mod.redo_workspace(self, _checked=_checked)

    def _export_smoke_target(self): return smoke_hooks.export_smoke_target()
    def _export_smoke_once(self, target=None): return smoke_hooks.export_smoke_once(self, target=target)
    def _run_export_smoke(self): return smoke_hooks.run_export_smoke(self)
    def _maybe_schedule_export_smoke(self): return smoke_hooks.maybe_schedule_export_smoke(self)
    def _run_difference_smoke(self): return smoke_hooks.run_difference_smoke(self)
    def _maybe_schedule_difference_smoke(self): return smoke_hooks.maybe_schedule_difference_smoke(self)
    def _origin_smoke_keys(self): return smoke_hooks.origin_smoke_keys()
    def _finish_origin_smoke(self, code): return smoke_hooks.finish_origin_smoke(code)
    def _write_origin_smoke_payload(self, out_path, payload): return smoke_hooks.write_origin_smoke_payload(self, out_path, payload)
    def _run_origin_smoke(self): return smoke_hooks.run_origin_smoke(self)
    def _maybe_schedule_origin_smoke(self): return smoke_hooks.maybe_schedule_origin_smoke(self)

    def _default_dataset_stem(self): return export_actions.default_dataset_stem(self)
    def _ask_save_path(self, title, default_name, filters, default_suffix): return export_actions.ask_save_path(self, title, default_name, filters, default_suffix)
    def _ask_open_path(self, title, filters): return export_actions.ask_open_path(self, title, filters)
    def _operation_log_text(self, output_path=None): return export_actions.operation_log_text(self, output_path=output_path)
    def _write_operation_log(self, output_path): return export_actions.write_operation_log(self, output_path)
    def _toast_saved(self, message, path=None, duration=2500): return export_actions.toast_saved(self, message, path=path, duration=duration)
    @staticmethod
    def _write_recorded_curve(path, dataset, recipe): return export_actions.write_recorded_curve(path, dataset, recipe)
    def export_recorded_curve(self, entry): return export_actions.export_recorded_curve(self, entry)
    def export_spectrum(self, path=None): return export_actions.export_spectrum(self, path=path)
    def export_kinetics(self, path=None): return export_actions.export_kinetics(self, path=path)
    def export_full_dataset(self, path=None): return export_actions.export_full_dataset(self, path=path)
    def _export_state(self): return export_actions.export_state(self)
    def _export_figures(self): return export_actions.export_figures(self)
    @staticmethod
    def _figure_from_map(figures, plot_key): return export_actions.figure_from_map(figures, plot_key)
    @staticmethod
    def _figure_png_bytes(figure, dpi=180): return export_actions.figure_png_bytes(figure, dpi=dpi)
    def _plot_png_bytes(self, plot_key): return export_actions.plot_png_bytes(self, plot_key)
    def _collect_plot_pngs(self): return export_actions.collect_plot_pngs(self)
    def _render_plot_view(self, plot_key): return export_actions.render_plot_view(self, plot_key)
    def _save_plot_image(self, plot_key, png_only=True, path=None, *, current_view=False):
        return export_actions.save_plot_image(self, plot_key, png_only=png_only, path=path, current_view=current_view)
    def _copy_plot_image(self, plot_key): return export_actions.copy_plot_image(self, plot_key)
    def save_heatmap_image(self, path=None): return export_actions.save_heatmap_image(self, path=path)
    def export_plots_to_new_ppt(self, path=None): return export_actions.export_plots_to_new_ppt(self, path=path)
    def export_plots_to_existing_ppt(self, path=None): return export_actions.export_plots_to_existing_ppt(self, path=path)

    def _window_title_default(self): return project_io.window_title_default()
    def _set_window_title_for_project(self, path): return project_io.set_window_title_for_project(self, path)
    def _update_window_title(self): return project_io.update_window_title(self)
    def is_workspace_dirty(self): return project_io.is_workspace_dirty(self)
    def _mark_workspace_clean(self): return project_io.mark_workspace_clean(self)
    def _confirm_discard_or_save(self, confirm=True): return project_io.confirm_discard_or_save(self, confirm=confirm)
    def _project_payload(self, target_path=None): return project_io.project_payload(self, target_path=target_path)
    def _set_project_settings(self, settings): return project_io.set_project_settings(self, settings)
    def _restore_project_views(self, settings): return project_io.restore_project_views(self, settings)
    def _write_project(self, path): return project_io.write_project(self, path)
    def new_project(self, confirm=True): return project_io.new_project(self, confirm=confirm)
    def save_project(self, path=None): return project_io.save_project(self, path=path)
    def save_project_as(self, path=None): return project_io.save_project_as(self, path=path)
    def open_project(self, path=None, show_notes=True): return project_io.open_project(self, path=path, show_notes=show_notes)
    def _open_project_payload(self, payload, path, show_notes=True): return project_io.open_project_payload(self, payload, path, show_notes=show_notes)
    @staticmethod
    def _resolve_source_path(entry, base_dir): return project_io.resolve_source_path(entry, base_dir)

    # ------------------------------------------------------------------ #
    # Controller delegates: origin_controller
    # ------------------------------------------------------------------ #
    @staticmethod
    def _origin_unique_labels(labels): return origin_controller.origin_unique_labels(labels)
    def _origin_write_columns(self, op, title, columns, labels, units, axes):
        return origin_controller.origin_write_columns(op, title, columns, labels, units, axes)
    @staticmethod
    def _origin_same_axis(curves): return origin_controller.origin_same_axis(curves)
    def _origin_curve_columns(self, curves, axis_name): return origin_controller.origin_curve_columns(self, curves, axis_name)
    def _prepare_origin_export(self, plot_key): return origin_controller.prepare_origin_export(self, plot_key)
    def _origin_log_path(self): return origin_controller.origin_log_path()
    def _origin_log(self, text): return origin_controller.origin_log(self, text)
    @staticmethod
    def _origin_error_details(exc): return origin_controller.origin_error_details(exc)
    @classmethod
    def _origin_is_transient(cls, exc): return origin_controller.origin_is_transient(exc)
    def _origin_probe_ready(self, op): return origin_controller.origin_probe_ready(op)
    def _origin_wait_until_ready(self, op, timeout=None, interval=None):
        return origin_controller.origin_wait_until_ready(self, op, timeout=timeout, interval=interval)
    def _origin_run_with_retry(self, action, label="Origin export"): return origin_controller.origin_run_with_retry(self, action, label=label)
    def _origin_ensure_application(self, op): return origin_controller.origin_ensure_application(self, op)
    def _origin_write_with_launch(self, op, payload): return origin_controller.origin_write_with_launch(self, op, payload)
    def _origin_export_sync(self, plot_key, payload=None): return origin_controller.origin_export_sync(self, plot_key, payload=payload)
    def _origin_release(self, label="Origin"): return origin_controller.origin_release(self, label=label)
    @staticmethod
    def _origin_helper_source_dir(): return origin_controller.origin_helper_source_dir()
    def _origin_helper_command(self): return origin_controller.origin_helper_command()
    def _origin_helper_environment(self, request_path, result_path): return origin_controller.origin_helper_environment(self, request_path, result_path)
    @staticmethod
    def _origin_helper_exit_text(code): return origin_controller.origin_helper_exit_text(code)
    @staticmethod
    def _origin_default_result(log_path): return origin_controller.origin_default_result(log_path)
    def _origin_run_helper(self, request, timeout=None): return origin_controller.origin_run_helper(self, request, timeout=timeout)
    def _origin_export_isolated_sync(self, plot_key, payload=None, selftest=False):
        return origin_controller.origin_export_isolated_sync(self, plot_key, payload=payload, selftest=selftest)
    def _origin_helper_selftest_sync(self): return origin_controller.origin_helper_selftest_sync(self)
    def _origin_export_finished(self, result): return origin_controller.origin_export_finished(self, result)
    @staticmethod
    def _origin_payload_column_count(payload): return origin_controller.origin_payload_column_count(payload)
    def export_origin_payload(self, plot_key, payload, *, log_label=None):
        return origin_controller.export_origin_payload(self, plot_key, payload, log_label=log_label)
    def _export_data_to_origin(self, plot_key): return origin_controller.export_data_to_origin(self, plot_key)


class _RangeDialog(QtWidgets.QDialog):
    """Modal min/max numeric range editor dialog."""

    def __init__(self, parent, title, lo, hi, lang="EN"):
        super().__init__(parent)
        self._lang = lang if lang in L else "EN"
        self.setObjectName("range_dialog")
        self.setWindowTitle(str(title))
        layout = QtWidgets.QVBoxLayout(self)
        hint = QtWidgets.QLabel(ui_text(self._lang, "range_dlg_hint"), self)
        layout.addWidget(hint)
        form = QtWidgets.QFormLayout()
        self.low_box = QtWidgets.QDoubleSpinBox(self)
        self.low_box.setObjectName("range_low")
        self.low_box.setDecimals(6)
        self.low_box.setRange(-1e12, 1e12)
        self.low_box.setValue(float(lo))
        self.high_box = QtWidgets.QDoubleSpinBox(self)
        self.high_box.setObjectName("range_high")
        self.high_box.setDecimals(6)
        self.high_box.setRange(-1e12, 1e12)
        self.high_box.setValue(float(hi))
        form.addRow(ui_text(self._lang, "range_dlg_min"), self.low_box)
        form.addRow(ui_text(self._lang, "range_dlg_max"), self.high_box)
        layout.addLayout(form)
        self._status = QtWidgets.QLabel("", self)
        layout.addWidget(self._status)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel,
            self)
        table = L.get(self._lang) or L["EN"]
        ok_btn = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        if ok_btn is not None:
            ok_btn.setText(table["ok"])
        cancel_btn = buttons.button(QtWidgets.QDialogButtonBox.Cancel)
        if cancel_btn is not None:
            cancel_btn.setText(table["cancel"])
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(360, 180)

    def _accept(self):
        if self.low_box.value() >= self.high_box.value():
            self._status.setText(ui_text(self._lang, "range_dlg_invalid"))
            return
        self.accept()

    def low_value(self):
        return float(self.low_box.value())

    def high_value(self):
        return float(self.high_box.value())


def create_app(argv=None, theme_mode=None, lang=None, load_paths=None):
    """Create the QApplication (if needed) plus a QtApp window."""
    os.environ.setdefault("MPLBACKEND", "Agg")
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication(list(sys.argv if argv is None else argv))
        app.setApplicationName(APP_NAME)
        app.setOrganizationName("TA Analyzer")
        try:
            app.setStyle("Fusion")
        except Exception:
            pass
    window = QtApp(theme_mode=theme_mode, lang=lang, load_paths=load_paths)
    return app, window
