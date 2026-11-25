# -*- coding: utf-8 -*-
"""B2：PySide6 主窗口（数据与交互）。

在 B1 壳层（6 菜单 / 四象限 / 状态栏 / 主题 / 语言）之上接上：

* 数据：Open CSV（多选/拖放）、数据集列表与切换、加载错误提示；
* 三图：热图（色标/十字线/log 时间轴/common 与 per-wavelength 模式）、
  TR 动力学、BL 光谱（保留曲线、标记线、图例、工具条）；
* 显示控制：OD/mOD、nm/eV、Lin/Log、Line/L+Pt/Points、色图选择；
* 范围控制：Y Cur / Y All / X Cur / X All 与色标范围；
* 保留曲线：Retain 菜单全部动作 + Ctrl+X / Ctrl+S；
* 主题切换后重绘全部图元（B1 差异 D2 收口）。

与 v1 的边界（b2-plan.md §1「不做」）：流水线面板、5 个对话框、归一化右键
菜单、框选缩放、导出/项目读写仍走 B3/B4；这些动作继续只提示不弹窗。
"""
import importlib.util
import io
import json
import os
import pickle
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import warnings
from datetime import datetime
from functools import partial

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from ..core import averages as averages_core
from ..core import batch as batch_core
from ..core import journal as journal_core
from ..core.data import Dataset, write_dataset_csv
from ..core.kernel import (CHIRP_HIGH_ORDER_DEFAULTS, PIPELINE_OP_LABELS,
                           TIME_AXIS_TOLERANCE_PS, VIEW_OPS, check_grid,
                           chirp_correct_common, chirp_correct_high_order,
                           chirp_t0_curve, ensure_not_source_file, json_safe,
                           sample_curve_at)
from ..core.ops import run_pipeline_op
from ..core.pipeline import apply_pipeline_steps, dataset_from_op_result
from ..export.pptx import _ppt_append_slide, _ppt_write_new
from ..io.sources import _relative_or_absolute, source_file_record
from . import normalization as normalization_mod
from . import origin_export
from . import pipeline as pipeline_helpers
from .i18n import L
from .panels.controls import ControlsPanel
from .panels.heat import HeatPanel
from .panels.kinetics import KineticsPanel
from .panels.spectrum import SpectrumPanel
from .plotting import (DEFAULT_CROSSHAIR_T, DEFAULT_CROSSHAIR_WL, UNIT_MOD,
                       UNIT_OD, full_range, plot_theme_spec, plot_to_data_y,
                       robust_range, safe_axis_limits, signal_label,
                       wl_axis_label)
from .state import CURRENT_CURVE_KEY, AppState
from .strings import ui_text
from .theme import apply_theme, normalize_theme, preferred_theme

PANEL_MIN_SIZE = (420, 260)


# v3.3.9：Origin COM 逻辑迁到 ui_qt/origin_export.py（GUI 与 helper 子进程
# 共用）。这个名字保留导出，历史工具/门禁仍可从 app 导入。
OriginNotReadyError = origin_export.OriginNotReadyError


class QtApp(QtWidgets.QMainWindow):
    """B2 main window: data loading, three plots, display controls, retained curves."""

    OBJECT_NAME = "TAQtMainWindow"
    CENTRAL_NAME = "central"
    BASE_WINDOW = (1400, 1000)
    MIN_WINDOW_WIDTH = 1040
    MIN_WINDOW_HEIGHT = 743              # round(1040*1000/1400)，同 v1 _ratio_height
    GRID_SPACING = 7                     # 同 v1 _build_figures 的 gap
    MENU_ORDER = ("file", "project", "pipeline", "analysis", "retain", "settings")
    MENU_TITLES = {
        "file": "File",
        "project": "Project",
        "pipeline": "Pipeline",
        "analysis": "Analysis",
        "retain": "Retain",
        "settings": "Settings",
    }
    LANG_BUTTON_TEXT = {"EN": "中", "ZH": "EN"}
    NOT_IMPLEMENTED_SUFFIX = " — planned for a later B phase"
    # v1 常量（对话框按 dialog-contracts 读取；b1-ui-surface.md §12）
    UNIT_OD = 1.0
    UNIT_MOD = 1000.0
    # v3.3.4：Chirp 对话框默认时间窗 = ±5 ps（用户要求；v1 常量为 15.0，
    # 现仅作对话框显示范围，不影响检测/拟合数值窗口 LO/HI）。
    CHIRP_T0_WINDOW = 5.0
    CHIRP_WINDOW_LO = -1.0
    CHIRP_WINDOW_HI = 10.0
    # v1 对话框用到的功能色（theme 切换时按 PALETTES 同步）
    COLOR_CHIRP_PREVIEW = "#EAB308"
    COLOR_CHIRP_ONSET = "#D946EF"
    COLOR_CHIRP_FIT = "#10B981"
    COLOR_CHIRP_MANUAL = "#06B6D4"
    # B4：导出/项目的对话框文案与过滤器（与 v1 filedialog 参数逐字一致）
    CSV_FILTER = "CSV files (*.csv)"
    IMAGE_FILTER = "PNG images (*.png);;PDF (*.pdf);;SVG (*.svg)"
    PNG_FILTER = "PNG images (*.png)"
    PPTX_FILTER = "PowerPoint presentation (*.pptx)"
    PROJECT_SAVE_FILTER = "TA Analyzer project (*.tas);;JSON files (*.json)"
    PROJECT_OPEN_FILTER = ("TA Analyzer project (*.tas);;JSON files (*.json);;"
                           "All files (*.*)")

    # Origin 导出在后台线程完成；用 Qt 信号回主线程收尾（跨线程安全）
    origin_export_finished = QtCore.Signal(object)

    def __init__(self, parent=None, theme_mode=None, lang="EN", load_paths=None):
        super().__init__(parent)
        self.state = AppState()
        self.data = self.state.data
        self.view = self.state.view
        self.ranges = self.state.ranges
        self.retained = self.state.retained
        self.pipeline_state = self.state.pipeline
        self.L = L                     # v1 对话框按 app.L[app.lang] 取文案
        self.lang = lang if lang in L else "EN"
        self.state.lang = self.lang
        initial_theme = preferred_theme() if theme_mode is None else theme_mode
        self.theme_mode = normalize_theme(initial_theme)
        self.state.theme = self.theme_mode
        self._actions = {}
        self._menus = {}
        self._theme_actions = {}
        self._language_actions = {}
        self._unit_actions = {}
        self._wl_actions = {}
        self._heatmap_mode_actions = {}
        self._heatmap_scale_actions = {}
        self._action_wiring = {}              # objectName -> 已连接 handler（冒烟/审计用）
        self._pipeline_dialog = None          # B3：Processing Pipeline 面板（懒构造）
        self._kinetics_fit_dialog = None
        self._global_kinetics_fit_dialog = None
        self._global_kinetics_fit_dataset = None
        self._chirp_wl_bounds = None          # B3 对话框：拟合用的波长范围
        self._chirp_fit_info = None           # B3 对话框：最近一次 chirp 拟合状态
        self._chirp_main_view_snapshot = None
        self._batch_dialog = None
        self._toast_text = None
        # v3.8.1：Settings -> Show Legends 全局图例开关（不写入项目/偏好）
        self._legend_visible = True
        # B6 gap-ui：Plot Style 四模式 + 归一化冻结比例缓存 + Box 框选状态
        self.plot_style = "Original Modern"
        self._plot_style_actions = {}
        # 动力学与光谱分别保存参考点及逐曲线比例。
        self.kinetics_norm = normalization_mod.empty_state()
        self.spectrum_norm = normalization_mod.empty_state()
        # v3.4.7：撤销/重做（快照栈；数据集对象只存引用，状态按需深拷贝）
        self._undo_stack = []
        self._redo_stack = []
        self._restoring_undo = False
        self.tr_box_zoom = False
        self.bl_box_zoom = False
        self._export_smoke_result = None
        self._origin_export_busy = False
        self._origin_last_result = None
        self._origin_attach_warnings = []
        self._origin_log_actual = None
        self._origin_last_attempts = 0
        self._last_drag_curve_time = 0.0
        self.origin_export_finished.connect(self._origin_export_finished)
        self.chirp_kinetics_mode = "common"   # B2 只支持共享时间轴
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
        self.set_theme(self.theme_mode, persist=False)
        self._retranslate()
        self.redraw_all()
        if load_paths:
            self.load_paths(list(load_paths), show_errors=False)
        self._sync_plot_style_actions()
        self._maybe_schedule_export_smoke()
        self._maybe_schedule_origin_smoke()
        self._maybe_schedule_difference_smoke()

    # ------------------------------------------------------------------ #
    # 组装：四象限 / 菜单 / 状态栏
    # ------------------------------------------------------------------ #
    def _set_window_icon(self):
        """应用图标（源码 `assets/ta_icon.ico` / 打包 `_internal/assets/ta_icon.ico`）。"""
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
        # v3.2.0：让 QSS 的窗口背景渐变作用在 central 上（普通 QWidget 需要）
        central.setAttribute(QtCore.Qt.WA_StyledBackground, True)
        grid = QtWidgets.QGridLayout(central)
        grid.setContentsMargins(0, 0, 0, 0)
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
        """建菜单；visible=False 时只建 QMenu/actions 不进菜单栏。

        v3.3.7：按用户要求菜单栏去掉 Project；但保留 menu_project 与
        action_project_* 供项目功能/门禁程序化调用（菜单栏不显示）。
        """
        if visible:
            menu = self.menuBar().addMenu(self.MENU_TITLES[key])
        else:
            menu = QtWidgets.QMenu(self)
            menu.setTitle(self.MENU_TITLES[key])
        menu.setObjectName("menu_" + key)
        self._menus[key] = menu
        return menu

    def _add_action(self, menu, menu_key, slug, label, handler=None,
                    checkable=False, group=None, checked=False, shortcut=None):
        """Add one QAction with the action_<menu>_<slug> objectName contract."""
        action = QtGui.QAction(label, self)
        action.setObjectName("action_%s_%s" % (menu_key, slug))
        if shortcut:
            action.setShortcut(QtGui.QKeySequence(shortcut))
            action.setShortcutContext(QtCore.Qt.WindowShortcut)
        if checkable:
            action.setCheckable(True)
            if group is not None:
                group.addAction(action)
            action.setChecked(checked)
        if handler is None:
            handler = partial(self._not_implemented, label)
        action.triggered.connect(handler)
        menu.addAction(action)
        self._actions[action.objectName()] = action
        self._action_wiring[action.objectName()] = handler
        return action

    def _add_cascade(self, menu, menu_key, slug, label):
        submenu = QtWidgets.QMenu(label, menu)
        submenu.setObjectName("submenu_%s_%s" % (menu_key, slug))
        cascade = menu.addMenu(submenu)
        cascade.setObjectName("action_%s_%s" % (menu_key, slug))
        self._actions[cascade.objectName()] = cascade
        return submenu

    def _add_radio_options(self, submenu, menu_key, slug_prefix, options,
                           checked_index=0, handlers=None):
        """Add a checkable action group; options is [(label, slug), ...]."""
        group = QtGui.QActionGroup(self)
        group.setExclusive(True)
        actions = []
        for index, (label, slug) in enumerate(options):
            handler = handlers[index] if handlers is not None else None
            action = self._add_action(
                submenu, menu_key, slug_prefix + "_" + slug, label,
                handler=handler, checkable=True, group=group,
                checked=(index == checked_index))
            actions.append(action)
        return actions

    def _build_menu(self):
        """Build the six menus; labels and separators follow v1 _build_menu."""
        menubar = self.menuBar()
        menubar.setObjectName("menubar")
        menubar.setNativeMenuBar(False)

        # ---- File ----
        menu = self._new_menu("file")
        self._add_action(menu, "file", "open", "Open file... (Ctrl+O)",
                         handler=self.open_files, shortcut="Ctrl+O")
        menu.addSeparator()
        self._add_action(menu, "file", "open_pipeline", "Open Pipeline...",
                         handler=lambda _checked=False: self.open_project())
        self._add_action(menu, "file", "save_pipeline", "Save Pipeline...",
                         handler=lambda _checked=False: self.save_project_as())
        menu.addSeparator()
        self._add_action(menu, "file", "export_spectrum",
                         "Export Current Spectrum to CSV",
                         handler=lambda _checked=False: self.export_spectrum())
        self._add_action(menu, "file", "export_kinetics",
                         "Export Current Kinetics to CSV",
                         handler=lambda _checked=False: self.export_kinetics())
        menu.addSeparator()
        self._add_action(menu, "file", "save_heatmap", "Save Heatmap Image...",
                         handler=lambda _checked=False: self.save_heatmap_image())
        menu.addSeparator()
        self._add_action(menu, "file", "export_plots_new_ppt",
                         "Export Plots to New PPT...",
                         handler=lambda _checked=False: self.export_plots_to_new_ppt())
        self._add_action(menu, "file", "export_plots_existing_ppt",
                         "Append Plots to Existing PPT...",
                         handler=lambda _checked=False: self.export_plots_to_existing_ppt())
        menu.addSeparator()
        self._add_action(menu, "file", "export_full_dataset",
                         "Export Full Dataset to CSV",
                         handler=lambda _checked=False: self.export_full_dataset())
        menu.addSeparator()
        self._add_action(menu, "file", "exit", "Exit",
                         handler=lambda _checked=False: self.close())

        # ---- Project：4 个命令、无分隔符。v3.3.7：菜单栏不显示 Project
        #      （用户要求）；actions 仍保留供项目功能/门禁直接调用。----
        menu = self._new_menu("project", visible=False)
        self._add_action(menu, "project", "new", "New Project",
                         handler=lambda _checked=False: self.new_project())
        self._add_action(menu, "project", "open", "Open Project...",
                         handler=lambda _checked=False: self.open_project())
        self._add_action(menu, "project", "save", "Save Project",
                         handler=lambda _checked=False: self.save_project())
        self._add_action(menu, "project", "save_as", "Save Project As...",
                         handler=lambda _checked=False: self.save_project_as())

        # ---- Pipeline ----
        menu = self._new_menu("pipeline")
        self._undo_action = self._add_action(
            menu, "pipeline", "undo", "Undo (Ctrl+Z)",
            handler=self.undo_workspace, shortcut="Ctrl+Z")
        self._redo_action = self._add_action(
            menu, "pipeline", "redo", "Redo (Ctrl+Y)",
            handler=self.redo_workspace, shortcut="Ctrl+Y")
        self._undo_action.setEnabled(False)
        self._redo_action.setEnabled(False)
        menu.addSeparator()
        self._add_action(menu, "pipeline", "show_panel", "Operation History...",
                         handler=lambda _checked=False: self.show_pipeline_panel("history"))
        self._add_action(menu, "pipeline", "apply_chirp", "Batch Apply Chirp...",
                         handler=lambda _checked=False: self.show_pipeline_panel("chirp"))
        self._add_action(menu, "pipeline", "clear", "Clear Pipeline",
                         handler=lambda _checked=False: self.clear_pipeline())
        advanced = menu.addMenu("Advanced")
        self._add_action(advanced, "pipeline", "replay", "Rebuild Results",
                         handler=lambda _checked=False: self.replay_pipeline(keep_view=True))
        self._add_action(advanced, "pipeline", "apply_to_new_files",
                         "Apply Pipeline to New Files...",
                         handler=lambda _checked=False: self.batch_apply_pipeline())

        # ---- Analysis：12 个命令（含 2 个级联）+ 3 个分隔符 ----
        menu = self._new_menu("analysis")
        self._add_action(menu, "analysis", "average_multiple",
                         "Average Multiple CSV Data...",
                         handler=lambda _checked=False: self.average_multiple_datasets())
        self._add_action(menu, "analysis", "sum_multiple",
                         "Sum Multiple CSV Data...",
                         handler=lambda _checked=False: self.sum_multiple_datasets())
        self._add_action(menu, "analysis", "subtract_multiple",
                         "Subtract Multiple CSV Data (first - rest)...",
                         handler=lambda _checked=False: self.subtract_multiple_datasets())
        menu.addSeparator()
        self._add_action(menu, "analysis", "average_kinetics",
                         "Average Wavelength Kinetics...",
                         handler=lambda _checked=False: self.average_kinetics())
        self._add_action(menu, "analysis", "average_spectrum",
                         "Average Time Spectrum...",
                         handler=lambda _checked=False: self.average_spectrum())
        self._kinetics_fit_action = self._add_action(
            menu, "analysis", "kinetics_fit", ui_text(self.lang, "kinetics_fit"),
            handler=self.open_kinetics_fit_dialog)
        self._kinetics_fit_action.setEnabled(False)
        self._global_kinetics_fit_action = self._add_action(
            menu, "analysis", "global_kinetics_fit", ui_text(self.lang, "global_kinetics_fit"),
            handler=self.open_global_kinetics_fit_dialog)
        self._global_kinetics_fit_action.setEnabled(False)
        menu.addSeparator()
        self._add_action(menu, "analysis", "chirp_correction",
                         "Chirp Correction (T0)...",
                         handler=lambda _checked=False: self.open_chirp_dialog())
        heatmap_mode = self._add_cascade(menu, "analysis", "heatmap_mode",
                                         "Heatmap Mode")
        self._heatmap_mode_actions = self._add_radio_options(
            heatmap_mode, "analysis", "heatmap_mode", [
                ("Common time axis (interpolated)", "common"),
                ("Per-wavelength time axis (no interpolation)", "per_wavelength"),
            ], handlers=[
                partial(self._on_heatmap_mode_action, "common"),
                partial(self._on_heatmap_mode_action, "per_wavelength"),
            ])
        heat_scale = self._add_cascade(menu, "analysis",
                                       "heatmap_time_axis_scale",
                                       "Heatmap Time Axis Scale")
        self._heatmap_scale_actions = self._add_radio_options(
            heat_scale, "analysis", "heatmap_time_axis_scale", [
                ("Logarithmic (default)", "logarithmic"),
                ("Linear", "linear"),
            ], handlers=[
                partial(self._on_heatmap_scale_action, "log"),
                partial(self._on_heatmap_scale_action, "linear"),
            ])
        self._add_action(menu, "analysis", "manual_chirp_fit",
                         "Manual Chirp Fit (T0)...",
                         handler=lambda _checked=False: self.open_manual_fit_dialog())
        menu.addSeparator()
        self._add_action(menu, "analysis", "background_correction",
                         "Background Correction...",
                         handler=lambda _checked=False: self.open_background_dialog())
        self._add_action(menu, "analysis", "time_zero_correction",
                         "Time Zero Correction...",
                         handler=lambda _checked=False: self.open_t0_dialog())
        self._add_action(menu, "analysis", "smooth_data",
                         "Smooth Data (Wavelength / Time)...",
                         handler=lambda _checked=False: self.open_smooth_dialog())

        # ---- Retain：9 个命令 + 4 个分隔符 ----
        menu = self._new_menu("retain")
        self._add_action(menu, "retain", "retain_kinetics",
                         "Retain Current Kinetics (Ctrl+X)",
                         handler=self.retain_kinetics, shortcut="Ctrl+X")
        self._add_action(menu, "retain", "retain_spectrum",
                         "Retain Current Spectrum (Ctrl+S)",
                         handler=self.retain_spectrum, shortcut="Ctrl+S")
        menu.addSeparator()
        self._add_action(menu, "retain", "remove_current_kinetics",
                         "Remove Current Kinetics from Plot",
                         handler=self.remove_current_kinetics)
        self._add_action(menu, "retain", "remove_current_spectrum",
                         "Remove Current Spectrum from Plot",
                         handler=self.remove_current_spectrum)
        menu.addSeparator()
        self._add_action(menu, "retain", "remove_last_kinetics",
                         "Remove Last Retained Kinetics",
                         handler=self.remove_last_retained_kinetics)
        self._add_action(menu, "retain", "remove_last_spectrum",
                         "Remove Last Retained Spectrum",
                         handler=self.remove_last_retained_spectrum)
        menu.addSeparator()
        self._add_action(menu, "retain", "clear_kinetics",
                         "Clear Retained Kinetics",
                         handler=self.clear_retained_kinetics)
        self._add_action(menu, "retain", "clear_spectra",
                         "Clear Retained Spectra",
                         handler=self.clear_retained_spectra)
        menu.addSeparator()
        self._add_action(menu, "retain", "show_all",
                         "Show All Curves Again",
                         handler=self.show_all_curves)

        # ---- Settings：5 个级联 + 2 个命令 + 1 个分隔符 ----
        menu = self._new_menu("settings")
        submenu = self._add_cascade(menu, "settings", "signal_unit",
                                    "Signal Unit")
        self._unit_actions = self._add_radio_options(
            submenu, "settings", "signal_unit", [
                ("OD", "od"),
                ("mOD", "mod"),
            ], checked_index=1, handlers=[
                partial(self._on_unit_action, "OD"),
                partial(self._on_unit_action, "mOD"),
            ])
        submenu = self._add_cascade(menu, "settings", "wavelength_unit",
                                    "Wavelength Unit")
        self._wl_actions = self._add_radio_options(
            submenu, "settings", "wavelength_unit", [
                ("Wavelength (nm)", "nm"),
                ("Energy (eV)", "ev"),
            ], handlers=[
                partial(self._on_wl_mode_action, "nm"),
                partial(self._on_wl_mode_action, "eV"),
            ])
        submenu = self._add_cascade(menu, "settings", "plot_style",
                                    "Plot Style")
        style_options = [
            ("Original Modern", "original_modern", "Original Modern"),
            ("Nature Classic", "nature_classic", "Nature Classic"),
            ("Nature Bright", "nature_bright", "Nature Bright"),
            ("Nature Muted", "nature_muted", "Nature Muted"),
        ]
        self._plot_style_actions = {}
        self._plot_style_group = QtGui.QActionGroup(self)
        self._plot_style_group.setExclusive(True)
        for label, slug, style_name in style_options:
            action = self._add_action(
                submenu, "settings", "plot_style_" + slug, label,
                handler=partial(self._on_plot_style_action, style_name),
                checkable=True, group=self._plot_style_group)
            self._plot_style_actions[style_name] = action
        submenu = self._add_cascade(menu, "settings", "theme", "Theme")
        theme_group = QtGui.QActionGroup(self)
        theme_group.setExclusive(True)
        self._theme_actions = {}
        for mode, label in (("light", "Light"), ("dark", "Dark")):
            action = self._add_action(
                submenu, "settings", "theme_" + mode, label,
                handler=partial(self._on_theme_action, mode),
                checkable=True, group=theme_group)
            self._theme_actions[mode] = action
        submenu = self._add_cascade(menu, "settings", "language", "Language")
        language_group = QtGui.QActionGroup(self)
        language_group.setExclusive(True)
        self._language_actions = {}
        for code, label in (("EN", "English"), ("ZH", "中文")):
            action = self._add_action(
                submenu, "settings", "language_" + code.lower(), label,
                handler=partial(self._on_language_action, code),
                checkable=True, group=language_group)
            self._language_actions[code] = action
        # v3.8.1：显示/隐藏两张图的图例（可勾选，默认显示）
        self._legend_action = self._add_action(
            menu, "settings", "show_legend", "Show Legends",
            handler=self._on_legend_visibility_action,
            checkable=True, checked=True)
        self._legend_action.setToolTip(
            "Show / hide the legend cards on the kinetics and spectrum plots")
        menu.setToolTipsVisible(True)
        menu.addSeparator()
        self._add_action(menu, "settings", "clear_spectra",
                         "Clear Retained Spectra",
                         handler=self.clear_retained_spectra)
        self._add_action(menu, "settings", "clear_kinetics",
                         "Clear Retained Kinetics",
                         handler=self.clear_retained_kinetics)

        # 菜单栏右端：语言切换按钮，文字是"将要切换到的语言"（同 v1）
        self.lang_button = QtWidgets.QToolButton(self)
        self.lang_button.setObjectName("lang_button")
        self.lang_button.setAutoRaise(True)
        self.lang_button.setCursor(QtCore.Qt.PointingHandCursor)
        self.lang_button.setAccessibleName("Language switch")
        self.lang_button.setToolTip("Switch language / 切换语言 (current: EN)")
        self.lang_button.clicked.connect(
            lambda _checked=False: self._toggle_language())
        menubar.setCornerWidget(self.lang_button, QtCore.Qt.TopRightCorner)

    def closeEvent(self, event):
        """关闭主窗口时一并收起右上角的独立图例浮窗（避免残留顶层窗口）。"""
        self._close_kinetics_fit_dialog()
        self._close_global_kinetics_fit_dialog()
        for panel in (getattr(self, "tr_panel", None),
                      getattr(self, "bl_panel", None)):
            hide = getattr(panel, "hide_floating_legend", None)
            if callable(hide):
                hide()
        super().closeEvent(event)

    def _build_statusbar(self):
        """Two status labels: left message + right open hint (v1 layout)."""
        bar = self.statusBar()
        bar.setObjectName("statusbar")
        bar.setSizeGripEnabled(False)
        bar.setFixedHeight(32)
        self.status_label = QtWidgets.QLabel("", self)
        self.status_label.setObjectName("status_label")
        self.status_label.setAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter)
        self.status_right = QtWidgets.QLabel("", self)
        self.status_right.setObjectName("status_right")
        self.status_right.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        bar.addWidget(self.status_label, 1)
        bar.addPermanentWidget(self.status_right)

    # ------------------------------------------------------------------ #
    # 窗口尺寸：基准 1400x1000，按屏幕可用区等比缩小（简化版 v1 思路）
    # ------------------------------------------------------------------ #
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
            scale = min(1.0,
                        avail.width() / float(cls.BASE_WINDOW[0]),
                        avail.height() / float(cls.BASE_WINDOW[1]))
            width = max(cls.MIN_WINDOW_WIDTH, int(cls.BASE_WINDOW[0] * scale))
            return width, cls._ratio_height(width)
        return cls.MIN_WINDOW_WIDTH, cls.MIN_WINDOW_HEIGHT

    def _apply_initial_geometry(self):
        width, height = self._initial_size()
        self.setMinimumSize(self.MIN_WINDOW_WIDTH, self.MIN_WINDOW_HEIGHT)
        self.resize(width, height)
        self._frame_centered = False
        self._center_frame()

    def _center_frame(self):
        """Center the native frame (not the client rect) on the usable screen."""
        screen = self.screen() or QtGui.QGuiApplication.primaryScreen()
        if screen is None:
            return
        frame = self.frameGeometry()
        frame.moveCenter(screen.availableGeometry().center())
        self.move(frame.topLeft())

    def showEvent(self, event):
        """Re-center once after the native window frame exists (N1)."""
        super().showEvent(event)
        if not getattr(self, "_frame_centered", False):
            self._frame_centered = True
            self._center_frame()
        self._apply_native_title_bar()

    def _apply_native_title_bar(self):
        """Windows 10/11：深色主题同步原生标题栏（失败静默，不影响跨平台/离屏）。"""
        if sys.platform != "win32":
            return
        try:
            hwnd = int(self.winId())
        except Exception:       # noqa: BLE001 - 离屏/未创建窗口
            return
        if not hwnd:
            return
        try:
            import ctypes
            import ctypes.wintypes

            dark = 1 if self.theme_mode == "dark" else 0
            value = ctypes.c_int(dark)
            for attribute in (20, 19):      # DWMWA_USE_IMMERSIVE_DARK_MODE
                try:
                    result = ctypes.windll.dwmapi.DwmSetWindowAttribute(
                        ctypes.wintypes.HWND(hwnd), int(attribute),
                        ctypes.byref(value), ctypes.sizeof(value))
                except Exception:           # noqa: BLE001
                    result = -1
                if result == 0:
                    break
            # 触发非客户区重绘，让标题栏颜色立即生效（偶发抓帧时序差异）
            FLAGS = 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020  # NOSIZE|NOMOVE|NOZORDER|NOACTIVATE|FRAMECHANGED
            ctypes.windll.user32.SetWindowPos(
                ctypes.wintypes.HWND(hwnd), None, 0, 0, 0, 0, FLAGS)
            try:
                ctypes.windll.dwmapi.DwmFlush()
            except Exception:           # noqa: BLE001
                pass
            self.setWindowTitle(self.windowTitle())
        except Exception:       # noqa: BLE001 - 视觉辅助不得影响主流程
            pass

    # ------------------------------------------------------------------ #
    # 面板信号接线
    # ------------------------------------------------------------------ #
    def _connect_panels(self):
        self.heat_panel.picked.connect(self._on_heat_picked)
        self.heat_panel.scale_changed.connect(self._on_heatmap_scale_action)
        self.heat_panel.color_range_requested.connect(self._edit_color_range)
        self.heat_panel.context_menu_requested.connect(
            lambda pos: self._show_plot_context_menu("heatmap", pos))
        self.heat_panel.axis_range_requested.connect(self._edit_heat_axis)

        self.tr_panel.picked.connect(self._on_tr_picked)
        self.tr_panel.scale_changed.connect(self._on_tr_scale_changed)
        self.tr_panel.style_changed.connect(self._on_tr_style_changed)
        self.tr_panel.fit_requested.connect(self.open_kinetics_fit_dialog)
        self.tr_panel.show_changed.connect(self._on_show_tr_changed)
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
        self.bl_panel.show_changed.connect(self._on_show_bl_changed)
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
        self.controls_panel.file_selected.connect(self._on_file_selected)
        self.controls_panel.cmap_changed.connect(self._on_cmap_selected)
        self.controls_panel.delete_requested.connect(
            self.delete_selected_dataset)
        self.controls_panel.difference_requested.connect(
            self.open_scaled_difference)

        # 拖拽期间只动标记线/状态栏，松手后再补一次曲线的精确重绘（帧率优化）
        self.heat_panel.interaction_finished.connect(self._finish_interaction)
        self.tr_panel.interaction_finished.connect(self._finish_interaction)
        self.bl_panel.interaction_finished.connect(self._finish_interaction)

    # ------------------------------------------------------------------ #
    # 主题 / 语言
    # ------------------------------------------------------------------ #
    def set_theme(self, mode, persist=True):
        """Switch theme in place (B1 差异 D2)：重刷 QSS 与所有图元。"""
        app = QtWidgets.QApplication.instance()
        if app is None:
            raise RuntimeError("QtApp needs a QApplication before changing themes")
        self.theme_mode = normalize_theme(mode)
        self.state.theme = self.theme_mode
        self._sync_dialog_color_attrs()
        apply_theme(app, self.theme_mode, persist=persist)
        colors = self._plot_spec()
        pg.setConfigOptions(background=colors["axes_bg"],
                            foreground=colors["text"])
        self.heat_panel.apply_plot_colors(colors)
        self.tr_panel.apply_plot_colors(colors)
        self.bl_panel.apply_plot_colors(colors)
        self.controls_panel.apply_colors(colors)
        self._sync_theme_actions()
        if self._kinetics_fit_dialog is not None:
            self._kinetics_fit_dialog.set_theme(colors)
        if self._global_kinetics_fit_dialog is not None:
            self._global_kinetics_fit_dialog.set_theme(colors)
        self.redraw_all()
        if self.isVisible():
            self._apply_native_title_bar()

    def _on_theme_action(self, mode, _checked=False):
        self.set_theme(mode)

    def _sync_theme_actions(self):
        for mode, action in self._theme_actions.items():
            action.setChecked(mode == self.theme_mode)

    def _plot_spec(self):
        """v1 _plot_theme_spec：Plot Style 四模式 + 当前 UI 主题的 COLOR_*。"""
        return plot_theme_spec(self.theme_mode, self.plot_style)

    def _sync_plot_style_actions(self):
        for style_name, action in getattr(self, "_plot_style_actions", {}).items():
            action.setChecked(style_name == self.plot_style)

    def _on_plot_style_action(self, style_name, _checked=False):
        self.set_plot_style(style_name)

    def set_plot_style(self, style_name):
        """切换 Plot Style 并全量重绘（v1 _on_plot_theme_changed）。"""
        from .plotting import PLOT_STYLE_NAMES

        if style_name not in PLOT_STYLE_NAMES:
            return
        self.plot_style = style_name
        self._sync_plot_style_actions()
        colors = self._plot_spec()
        pg.setConfigOptions(background=colors["axes_bg"],
                            foreground=colors["text"])
        self.heat_panel.apply_plot_colors(colors)
        self.tr_panel.apply_plot_colors(colors)
        self.bl_panel.apply_plot_colors(colors)
        self.controls_panel.apply_colors(colors)
        if self._kinetics_fit_dialog is not None:
            self._kinetics_fit_dialog.set_theme(colors)
        if self._global_kinetics_fit_dialog is not None:
            self._global_kinetics_fit_dialog.set_theme(colors)
        self.redraw_all()

    def _on_language_action(self, code, _checked=False):
        self.set_language(code)

    def _on_legend_visibility_action(self, checked=False):
        """Settings -> Show Legends（v3.8.1）：勾选 = 显示图例。"""
        self.set_legends_visible(bool(checked))

    def set_legends_visible(self, visible):
        """显示或隐藏两张浮窗图例。"""
        self._legend_visible = bool(visible)
        action = self._actions.get("action_settings_show_legend")
        if action is not None and action.isChecked() != self._legend_visible:
            action.blockSignals(True)
            action.setChecked(self._legend_visible)
            action.blockSignals(False)
        for panel in (self.tr_panel, self.bl_panel):
            setter = getattr(panel, "set_legend_visible", None)
            if callable(setter):
                setter(self._legend_visible)

    def show_legend_window(self, which="tr"):
        """右键菜单 Show Legend Window：恢复全局显示并弹出该图例浮窗。"""
        panel = self.tr_panel if which == "tr" else self.bl_panel
        if getattr(panel, "legend_window", None) is None:
            return
        self.set_legends_visible(True)
        panel.show_floating_legend()

    def set_language(self, lang):
        """Switch interface language (menus stay English, difference D3)."""
        if lang not in L:
            return
        self.lang = lang
        self.state.lang = lang
        self._retranslate()

    def _toggle_language(self):
        self.set_language("ZH" if self.lang == "EN" else "EN")

    def _sync_language_actions(self):
        for code, action in self._language_actions.items():
            action.setChecked(code == self.lang)

    def _retranslate(self):
        """Refresh all language-dependent texts (title/status/count/headers)."""
        table = L.get(self.lang) or L["EN"]
        self.setWindowTitle(table["title"])
        self.heat_panel.retranslate(self.lang)
        self.tr_panel.retranslate(self.lang)
        self.bl_panel.retranslate(self.lang)
        self._kinetics_fit_action.setText(ui_text(self.lang, "kinetics_fit"))
        self._global_kinetics_fit_action.setText(ui_text(self.lang, "global_kinetics_fit"))
        self.controls_panel.set_language(self.lang)
        self._sync_language_actions()
        self._update_status()
        self.lang_button.setText(self.LANG_BUTTON_TEXT.get(self.lang, "EN"))
        # v3.3.0（U7）：按钮文字受 v1 parity 契约冻结（显示"将要切换到的语言"），
        # 用 tooltip / 可访问名补充"当前语言"，降低语义歧义。
        self.lang_button.setToolTip(
            "Switch language / 切换语言 (current: %s)" % self.lang)
        self.lang_button.setAccessibleName(
            "Language switch (current: %s)" % self.lang)
        if self.data.dataset is not None:
            self.redraw_all()

    # ------------------------------------------------------------------ #
    # 数据加载 / 切换
    # ------------------------------------------------------------------ #
    def open_files(self, _checked=False, paths=None):
        """File→Open：多选数据文件（CSV/UFS）；也可由拖放/测试传入 paths。"""
        if paths is None:
            paths, _selected = QtWidgets.QFileDialog.getOpenFileNames(
                self, "Select Transient Absorption Data File", "",
                "Data files (*.csv *.ufs);;CSV files (*.csv);;"
                "UFS files (*.ufs);;All files (*.*)")
        return self.load_paths(paths)

    def load_paths(self, paths, show_errors=True):
        """逐个载入 CSV；坏文件返回错误列表，不抛异常（b2-plan §4 #30）。"""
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
            except Exception as exc:       # noqa: BLE001 - 坏 CSV 是预期路径
                errors.append((name, str(exc)))
                if show_errors:
                    QtWidgets.QMessageBox.critical(
                        self, "Load Error", "%s\n%s" % (name, exc))
        if first_index < len(self.data.files):
            self.set_current(first_index)
        else:
            self._sync_file_list()
        # v3.7.0：载入动作写入操作日志（含失败文件数量）。
        if loaded:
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
        return errors

    def _dataset_groups(self):
        """v3.4.8/v3.5.0 折叠分组：[(显示的组头下标, [成员下标...])...]。

        两类分组：
        1. **处理链**：原文件 + 背景扣除/chirp 校正等连续数据步合成一行，组头
           是链尾（最后的 chirp 结果），展开顺序 chirp -> backsub -> 原文件
           （规则见 ui_qt/pipeline.py::folded_step_map）。
        2. **批处理结果**：按各自的原文件分组。共享 Chirp 批处理以最新 Chirp
           结果为组头，依次显示它的背景扣除结果和原文件。

        返回的成员表**按显示顺序**排列（第一个必须是组头）；列表组件不再重排。
        """
        index_of = {id(dataset): position
                    for position, dataset in enumerate(self.data.files)}
        chain_files = [dataset for dataset in self.data.files
                       if not getattr(dataset, "batch_source", None)]
        chain_index_of = {id(dataset): position
                          for position, dataset in enumerate(chain_files)}
        ordered = []            # [[head_index, [member indices...]], ...]
        position_of = {}        # dataset index -> ordered[position]
        try:
            pairs = pipeline_helpers.group_datasets(chain_files, self.pipeline)
        except Exception:       # noqa: BLE001 - 折叠只影响显示，不得影响流程
            pairs = []
        for head, members in pairs:
            chain_indices = {chain_index_of[id(item)] for item in members
                             if id(item) in chain_index_of}
            head_local = chain_index_of.get(id(head))
            if head_local is None or len(chain_indices) < 2:
                continue
            head_index = index_of[id(chain_files[head_local])]
            # 链尾（chirp）在上，其余按索引倒序：backsub -> 原文件
            others = sorted((index_of[id(chain_files[local])]
                             for local in chain_indices if local != head_local),
                            reverse=True)
            entry = [head_index, [head_index] + others]
            ordered.append(entry)
            for member in entry[1]:
                position_of[member] = entry
        # 批处理步骤按原文件分组。旧批处理结果只记录了 parent_id。
        by_node = {}
        for index, dataset in enumerate(self.data.files):
            node = str(getattr(dataset, "node_id", "") or "")
            if node:
                by_node[node] = index
        children = {}
        for index, dataset in enumerate(self.data.files):
            batch_source = getattr(dataset, "batch_source", None)
            if not batch_source:
                continue
            parent = str(getattr(dataset, "parent_id", "") or "")
            parent_index = by_node.get(batch_source, by_node.get(parent))
            if parent_index is None or parent_index == index:
                continue
            children.setdefault(parent_index, []).append(index)
        for parent_index, kids in children.items():
            entry = position_of.get(parent_index)
            if entry is None:
                entry = [parent_index, [parent_index]]
                ordered.append(entry)
            members = entry[1] + kids
            source_id = self.data.files[parent_index].node_id
            for kid in reversed(kids):
                result = self.data.files[kid]
                if result.op == "chirp_correct" and result.batch_source == source_id:
                    entry[0] = kid
                    bg_index = by_node.get(result.parent_id)
                    intermediates = [bg_index] if bg_index in kids else []
                    members = [kid] + intermediates + [parent_index] + members
                    break
            entry[1] = list(dict.fromkeys(members))
            for member in entry[1]:
                position_of[member] = entry
        return [(entry[0], entry[1]) for entry in ordered
                if len(entry[1]) >= 2]

    def _sync_file_list(self):
        current_index = None
        if self.data.dataset is not None:
            for index, dataset in enumerate(self.data.files):
                if dataset is self.data.dataset:
                    current_index = index
                    break
        self.controls_panel.set_files(self.data.files, current_index,
                                     groups=self._dataset_groups())
        self.controls_panel.set_cmap(self.view.cmap_name)

    def _on_file_selected(self, index):
        if self._syncing_file_list:
            return
        if 0 <= int(index) < len(self.data.files):
            if self.data.files[int(index)] is not self.data.dataset:
                # v3.7.3：右下角点选只换热图/光谱，右上动力学保持独立视图。
                self.set_current(int(index), keep_tr=True)

    def add_batch_results(self, results):
        """Add processed batch results to the main dataset list (v3.4.3).

        The GUI "Run Batch → Workspace" mode appends the in-memory result
        datasets here (right-bottom Data controls list).  They are derived,
        session-only entries: no CSV is written and they are not recorded as
        pipeline steps, so saving a .tas project will not recreate them unless
        the recorded pipeline produces the same data.

        v3.5.0：每个结果带上它来自哪个源文件（results = [(dataset, source
        path), ...] 或纯 dataset 列表）。源文件会被记成 parent_id，列表里
        结果折叠到各自的原文件下面（不同原文件的孩子不会并到同一组）。
        """
        pairs = []
        for entry in results or ():
            if isinstance(entry, (tuple, list)) and len(entry) == 2:
                pairs.append((entry[0], str(entry[1] or "")))
            elif entry is not None:
                pairs.append((entry, ""))
        items = [dataset for dataset, _source in pairs if dataset is not None]
        if not items:
            return 0
        by_path = {}
        for item in self.data.files:
            path = getattr(item, "path", None)
            if path and not getattr(item, "is_derived", False):
                by_path[os.path.normcase(os.path.abspath(str(path)))] = item
        for dataset, source in pairs:
            try:
                dataset.is_derived = True
                # 批处理结果是同一条记录的多次运行，节点 id 会全部相同；
                # 重分配成唯一 id，避免折叠分组把它们并成一组。
                dataset.node_id = self._new_node_id("n")
            except Exception:       # noqa: BLE001 - Dataset always writable
                pass
            if not source:
                continue
            key = os.path.normcase(os.path.abspath(str(source)))
            parent = by_path.get(key)
            if parent is None:
                continue
            try:
                dataset.parent_id = self._ensure_node_id(parent)
                dataset.batch_source = str(source)
            except Exception:       # noqa: BLE001 - 元数据只影响折叠显示
                pass
        self._push_undo("Run Batch (Workspace)")
        first_index = len(self.data.files)
        self.data.files.extend(items)
        self._sync_file_list()
        self.set_current(first_index)
        return len(items)

    # ================================================================== #
    # v3.7.0：操作日志 / 批处理运行记录 / 批处理配方
    # ================================================================== #
    def _journal(self, kind, action, label, params=None, targets=None,
                 status="ok", detail="", refresh=True):
        """Append one operation-journal entry (never break the real action)."""
        try:
            entry = journal_core.new_entry(
                kind, action, label, params=params, targets=targets,
                status=status, detail=detail)
            journal_core.append_entry(self.state.journal, entry)
        except Exception:       # noqa: BLE001 - audit must not break an action
            return None
        if refresh:
            self._refresh_pipeline_history()
        return entry

    def _refresh_pipeline_history(self):
        panel = getattr(self, "_pipeline_dialog", None)
        if panel is None or not panel.isVisible():
            return
        try:
            panel.refresh_history()
        except Exception:       # noqa: BLE001 - panel may be closing
            pass

    @staticmethod
    def _file_targets(paths, kind="file"):
        targets = []
        for path in paths or ():
            if not path:
                continue
            targets.append({"kind": kind, "ref": os.path.abspath(str(path)),
                            "name": os.path.basename(str(path))})
        return targets

    @staticmethod
    def _dataset_target(dataset):
        return {"kind": "dataset", "ref": dataset.node_id, "name": dataset.name}

    def journal_entries(self):
        """Copy of the operation journal (panel History tab / tests)."""
        return journal_core.entries_from_payload(self.state.journal)

    def clear_journal(self, confirm=True):
        count = len(self.state.journal)
        if not count:
            return 0
        if confirm and QtWidgets.QMessageBox.question(
                self, "Operation Journal",
                "Clear the recorded operation journal?") != \
                QtWidgets.QMessageBox.Yes:
            return 0
        self.state.journal = []
        self._journal("project", "clear_journal", "Operation journal cleared")
        return count

    def save_journal(self, path=None):
        """Write the operation journal as a text file."""
        if path is None:
            path = self._ask_save_path(
                "Save Operation Journal", "operation-journal.txt",
                "Text files (*.txt);;All files (*.*)", ".txt")
        if not path:
            return None
        try:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(journal_core.journal_text(self.state.journal))
        except OSError as exc:
            self.show_toast("Journal save failed: %s" % exc)
            return None
        self._journal("export", "save_journal", "Saved operation journal",
                      {"path": os.path.abspath(str(path))},
                      targets=self._file_targets([path]))
        return str(path)

    def batch_records(self):
        """Copy of the recorded batch runs (oldest first)."""
        return json.loads(json.dumps(
            [record for record in self.state.pipeline.batches
             if isinstance(record, dict)]))

    def last_batch_record(self):
        records = self.state.pipeline.batches
        if not records:
            return None
        return json.loads(json.dumps(records[-1]))

    def restore_batch_record(self, record):
        """Turn one batch record back into rows + options for re-use."""
        record = record if isinstance(record, dict) else {}
        rows = []
        for row in record.get("rows") or []:
            try:
                rows.append(batch_core.normalize_row(row))
            except ValueError:
                if not isinstance(row, dict):
                    continue
                fallback = dict(row)
                fallback.setdefault("bg_mode", "recorded")
                fallback.setdefault("bg", "")
                fallback.setdefault("first_n", None)
                fallback.setdefault("chirp", None)
                fallback.setdefault("out", "")
                rows.append(fallback)
        options = batch_core.normalize_options(record.get("options"))
        options["outdir"] = ""
        return {"rows": rows, "options": options,
                "chirp_step": record.get("chirp_step")}

    def clear_batch_history(self, confirm=True):
        count = len(self.state.pipeline.batches)
        if not count:
            return 0
        if confirm and QtWidgets.QMessageBox.question(
                self, "Batch History",
                "Clear the recorded batch runs?") != \
                QtWidgets.QMessageBox.Yes:
            return 0
        self.state.pipeline.batches = []
        self._journal("batch", "clear_history", "Batch history cleared")
        return count

    def _store_batch_record(self, record):
        self.state.pipeline.batches.append(record)

    def chirp_references(self):
        """Recorded fits with stable ids and the file that supplied each fit."""
        nodes = {item.node_id: item for item in self.data.files if item.node_id}
        references = []
        for choice in batch_core.chirp_curve_choices(self.pipeline):
            step = self.pipeline[choice["step"] - 1]
            params = step.get("params") or {}
            if params.get("batch_reference"):
                continue
            source = nodes.get(next(iter(step.get("inputs") or []), None))
            root = source
            while getattr(root, "parent_id", None) in nodes:
                root = nodes[root.parent_id]
            name = getattr(root, "name", None) or "Chirp"
            label = "%s · %s" % (name, choice["id"])
            bounds = choice["wl_bounds"]
            if bounds:
                label += " · %.6g–%.6g nm" % tuple(bounds)
            references.append({
                "id": choice["id"], "label": label,
                "source": getattr(root, "path", "") or "",
                "params": json_safe(params),
            })
        return references

    def _add_shared_chirp_results(self, results):
        chains = [item["chain"] for item in results if item.get("chain")]
        if not chains:
            return 0
        self._push_undo("Batch Apply Chirp")
        sources = {
            batch_core._path_key(item.path): item for item in self.data.files
            if not item.is_derived and item.path
        }
        last = None
        for source, steps, created in chains:
            key = batch_core._path_key(source.path)
            parent = sources.get(key)
            if parent is None:
                parent = sources[key] = source
                source.source_record = source_file_record(source.path)
                self.data.files.append(source)
                self._ensure_node_id(source)
                self._journal("input", "read_batch_source", "Read batch target",
                              targets=self._file_targets([source.path])
                              + [self._dataset_target(source)], refresh=False)
            source_id = self._ensure_node_id(parent)
            for step, dataset in zip(steps, created):
                dataset.batch_source = source_id
                self.data.files.append(dataset)
                self._record_op(step["op"], [parent], step["params"],
                                dataset, refresh=False)
                parent = dataset
            last = parent
        self._apply_pipeline_display_modes()
        self.set_current(self.data.files.index(last))
        return len(chains)

    def run_batch_workflow(self, rows, options, name="", progress=None,
                           reference=None):
        """Run the recorded pipeline over rows with v3.7.0 output options.

        Writes CSVs and/or adds datasets to the workspace, appends averaged
        kinetics/spectra to the main window, records a batch record + journal
        entry, and returns a summary dict.  Raises ValueError for invalid input
        so the panel can show one readable message.
        """
        shared_chirp = None
        sources = None
        if reference is None:
            pipeline = list(self.pipeline or [])
        else:
            shared_chirp = json_safe(reference["params"])
            shared_chirp["batch_reference"] = {
                key: reference.get(key) for key in ("id", "label", "source")
            }
            pipeline = batch_core.shared_chirp_steps(shared_chirp)
            sources = {
                batch_core._path_key(item.path): item for item in self.data.files
                if not item.is_derived and item.path
            }
        rows = [dict(row) for row in (rows or []) if isinstance(row, dict)]
        if not rows:
            raise ValueError("Add at least one data file first.")
        options = batch_core.normalize_options(options)
        if not (options["write_csv"] or options["add_to_workspace"]
                or batch_core.averages_enabled(options)):
            raise ValueError("Choose CSV files, workspace datasets, or average curves.")
        if options["write_csv"]:
            outdir = options.get("outdir") or ""
            if not outdir or not os.path.isdir(outdir):
                raise ValueError("Choose an existing output folder for the CSV "
                                 "output.")
            options["outdir"] = os.path.abspath(outdir)
        resolved = batch_core.resolve_average_ranges(pipeline, options)
        normalized = batch_core.normalize_rows(rows)
        chirp_values = {row.get("chirp") for row in normalized
                        if reference is None and row.get("chirp") is not None}
        chirp_step = next(iter(chirp_values)) if len(chirp_values) == 1 else None
        chirp_curve = (batch_core.chirp_curve(pipeline, chirp_step)
                       if chirp_step else None)
        try:
            result = batch_core.run_rows(
                normalized, pipeline, outdir=resolved.get("outdir") or None,
                options=resolved, progress=progress, shared_chirp=shared_chirp,
                sources=sources)
        except Exception as exc:
            record = batch_core.batch_record(
                {"results": [{"ok": False, "error": str(exc)}]
                 * len(normalized),
                 "written": [], "failed": [str(exc)], "datasets": [],
                 "products": []},
                normalized, pipeline, resolved, name=name,
                record_id=batch_core.next_batch_id(
                    self.state.pipeline.batches),
                chirp_step=chirp_step, chirp_curve=chirp_curve)
            if reference is not None:
                record["shared_chirp"] = json_safe(reference)
            self._store_batch_record(record)
            self._journal("batch", "run_batch_failed",
                          "Batch failed: %s" % (name or "run"),
                          {"record": record["id"], "error": str(exc)},
                          status="failed")
            raise
        pairs = []
        for item in result.get("results") or []:
            dataset = item.get("dataset")
            if item.get("ok") and dataset is not None:
                pairs.append((dataset, item.get("data") or ""))
        if reference is None:
            added = self.add_batch_results(pairs) if pairs else 0
        else:
            added = self._add_shared_chirp_results(result["results"])
        products = result.get("products") or []
        if products and self.data.dataset is None:
            self.load_paths([products[0]["source"]], show_errors=False)
        curves = self.add_batch_curves(products)
        record = batch_core.batch_record(
            result, normalized, pipeline, resolved, name=name,
            record_id=batch_core.next_batch_id(self.state.pipeline.batches),
            chirp_step=chirp_step, chirp_curve=chirp_curve)
        if reference is not None:
            record["shared_chirp"] = json_safe(reference)
        self._store_batch_record(record)
        self.state.pipeline.batch_options = resolved
        output_targets = self._file_targets(
            result["written"], "output" if reference is not None else "file")
        output_targets += self._file_targets(result["curve_files"], "output")
        detail = "; ".join(str(item) for item in (record.get("failed") or [])[:3])
        self._journal(
            "batch", "run_batch", "Batch: %s" % (name or record["id"]),
            {"record": record["id"], "rows": record["counts"]["rows"],
             "written": record["counts"]["written"],
             "curves": record["counts"]["curves"],
             "chirp_step": chirp_step,
             **({"reference": shared_chirp["batch_reference"]}
                if reference is not None else {}),
             "options": {
                 "write_csv": resolved["write_csv"],
                 "add_to_workspace": resolved["add_to_workspace"],
                 "averages": {
                     kind: resolved["averages"][kind]["enabled"]
                     for kind in batch_core.AVERAGE_KINDS}}},
            targets=(self._file_targets(row["data"] for row in normalized)
                     + output_targets if reference is not None else output_targets),
            status="ok" if not record["failed"] else "skipped",
            detail=detail)
        return {"result": result, "record": record, "added": added,
                "curves": curves}

    def add_batch_curves(self, products):
        """Append batch average curves to the main-window retained plots."""
        products = [item for item in (products or []) if item is not None]
        if not products:
            return 0
        self._push_undo("Add Batch Averages")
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
                    unique = self._unique_retained_label("bl", base, None)
                    self.retained.spectra.append((x.copy(), y.copy(), unique))
                    self.retained.bl_origins[unique] = origin
                else:
                    unique = self._unique_retained_label("tr", base, None)
                    self.retained.curves.append((x.copy(), y.copy(), unique))
                    self.retained.tr_origins[unique] = origin
                added += 1
            except (TypeError, ValueError):
                continue
        if added:
            self.redraw_tr()
            self.redraw_bl()
        return added

    def last_average_ranges(self):
        return batch_core.last_average_ranges(self.pipeline)

    def recipe_payload(self, rows, options, name="", chirp_step=None):
        """Build a portable batch recipe from the panel rows + options."""
        rows = [dict(row) for row in (rows or []) if isinstance(row, dict)]
        if chirp_step in (None, ""):
            try:
                normalized = batch_core.normalize_rows(rows)
            except ValueError:
                normalized = rows
            chirps = {row.get("chirp") for row in normalized
                      if isinstance(row, dict)
                      and row.get("chirp") is not None}
            chirp_step = next(iter(chirps)) if len(chirps) == 1 else None
        return batch_core.recipe_from_rows(rows, self.pipeline, options,
                                           name=name, chirp_step=chirp_step)

    def save_batch_recipe(self, path, rows, options, name="", chirp_step=None):
        recipe = self.recipe_payload(rows, options, name=name,
                                     chirp_step=chirp_step)
        path = batch_core.save_recipe(path, recipe)
        self._journal("recipe", "save_recipe", "Saved batch recipe",
                      {"path": str(path),
                       "rows": len(recipe.get("rows") or []),
                       "steps": len(recipe.get("pipeline") or [])},
                      targets=self._file_targets([path]))
        return str(path)

    def load_batch_recipe(self, path):
        """Read + validate a batch recipe (does not apply it)."""
        return batch_core.load_recipe(path)

    def apply_batch_recipe(self, recipe, confirm=True):
        """Apply a loaded batch recipe: pipeline (confirmed) + rows + options."""
        recipe = batch_core.validate_recipe(recipe or {})
        pipeline = list(recipe.get("pipeline") or [])
        if pipeline and pipeline != self.pipeline:
            if self.pipeline and confirm and QtWidgets.QMessageBox.question(
                    self, "Batch Recipe",
                    "Replace the current %d recorded step(s) with the recipe's "
                    "%d step(s)?" % (len(self.pipeline), len(pipeline))) != \
                    QtWidgets.QMessageBox.Yes:
                return None
            self._push_undo("Apply Batch Recipe")
            self.pipeline = pipeline
            self._seed_node_ids([step.get("id") for step in pipeline])
            try:
                self.replay_pipeline(silent=True)
            except Exception as exc:   # noqa: BLE001 - recipe may target other files
                self.show_toast(
                    "Recipe loaded, but replay failed: %s" % exc, duration=5000)
        options = batch_core.normalize_options(recipe.get("options"))
        rows = batch_core.normalize_rows(recipe.get("rows") or [])
        self.state.pipeline.batch_options = options
        self._journal("recipe", "apply_recipe", "Applied batch recipe",
                      {"name": recipe.get("name") or "",
                       "rows": len(rows), "steps": len(pipeline),
                       "chirp_step": recipe.get("chirp_step")},
                      targets=self._file_targets(
                          [row.get("data") for row in rows]))
        return {"rows": rows, "options": options,
                "chirp_step": recipe.get("chirp_step")}

    # ---------------------------------------------------------------- #
    # v3.4.8：折叠分组 / 批量删除
    # ---------------------------------------------------------------- #
    def _selected_dataset_indices(self):
        """右下列表当前选中的数据集下标（无多选时回退到当前行/当前数据集）。"""
        panel = self.controls_panel
        try:
            indices = panel.selected_indices()
        except AttributeError:
            indices = []
        if not indices:
            current = panel.current_index()
            if current is not None:
                indices = [int(current)]
        if not indices and self.data.dataset is not None:
            indices = [index for index, item in enumerate(self.data.files)
                       if item is self.data.dataset]
        # 折叠组：删除任意一行都当作删掉整组——但**原始文件保留**（只有用户
        # 明确选中源文件那一行时才删它），否则删掉 chirp 结果会把原文件也移出
        # 列表，得重新打开。
        explicit = {int(index) for index in indices}
        expanded = set(explicit)
        for index in explicit:
            if not (0 <= index < len(self.data.files)):
                continue
            for member in panel.group_members(index) or (index,):
                if member in explicit or getattr(self.data.files[member],
                                                 "is_derived", False):
                    expanded.add(int(member))
        return sorted({int(index) for index in expanded
                       if 0 <= int(index) < len(self.data.files)})

    def delete_selected_datasets(self, indices, confirm=True):
        """删除一组数据集（右下列表多选；v3.2.2 单删的批量版）。

        只从当前会话列表移除，**不删除磁盘文件**。若数据集参与处理流水线，
        引用它们的步骤及其依赖步骤一并移除，再从剩余源重建派生数据集；
        删除后选中剩余列表里最靠前的位置，列表为空时回到空状态。
        """
        targets = sorted({int(index) for index in (indices or ())
                          if 0 <= int(index) < len(self.data.files)})
        if not targets:
            return []
        datasets = [self.data.files[index] for index in targets]
        # 每个被删数据集节点 -> 引用它的步骤 + 下游闭包
        doomed = set()
        for dataset in datasets:
            doomed |= pipeline_helpers.removable_ids(
                {"id": self._ensure_node_id(dataset)}, self.pipeline)
        removed_steps = [step for step in self.pipeline
                         if str(step.get("id")) in doomed]
        if confirm:
            names = "\n".join("  - %s" % getattr(item, "name", "")
                              for item in datasets[:6])
            if len(datasets) > 6:
                names += "\n  ... and %d more" % (len(datasets) - 6)
            extra = ""
            if removed_steps:
                extra = ("\n\n%d recorded pipeline step(s) that use these "
                         "data sets (and their dependents) will also be "
                         "removed." % len(removed_steps))
            if len(datasets) == 1:
                question = ("Remove the selected dataset from the list?"
                            "\n\n%s%s\n\nThe source file on disk is not "
                            "deleted." % (names, extra))
            else:
                question = ("Remove %d selected data sets from the list?"
                            "\n\n%s%s\n\nThe source files on disk are not "
                            "deleted." % (len(datasets), names, extra))
            answer = QtWidgets.QMessageBox.question(
                self, "Delete Dataset", question)
            if answer != QtWidgets.QMessageBox.Yes:
                return []
        self._push_undo("Delete %d Dataset(s)" % len(datasets)
                        if len(datasets) > 1 else "Delete Dataset")
        for index in reversed(targets):
            self.data.files.pop(index)
        if removed_steps:
            self.pipeline = [step for step in self.pipeline
                             if str(step.get("id")) not in doomed]
            try:
                self.replay_pipeline(silent=True)
            except Exception as exc:        # noqa: BLE001 - 重放失败对用户可见
                QtWidgets.QMessageBox.critical(
                    self, "Delete Dataset",
                    "The recorded pipeline could not be replayed after "
                    "removing these data sets:\n%s" % exc)
        remaining = len(self.data.files)
        if remaining:
            self.set_current(min(targets[0], remaining - 1))
        else:
            self.data.dataset = None
            self.data.wl_idx = None
            self.data.t_idx = None
            self.view.show_crosshair = False
            self.ranges.vmin = None
            self.ranges.vmax = None
            self.ranges.tr_xlim = None
            self.ranges.tr_ylim = None
            self.ranges.bl_xlim = None
            self.ranges.bl_ylim = None
            self._sync_file_list()
            self.redraw_all()
        self._refresh_pipeline_panel()
        self._journal("pipeline", "remove_datasets", "Removed %d dataset(s)" %
                      len(datasets), targets=[self._dataset_target(item)
                                              for item in datasets])
        return datasets

    def delete_selected_dataset(self, confirm=True):
        """删除右下列表里选中的数据集（v3.2.2 单行语义；多选走批量版）。

        只从当前会话列表移除，**不删除磁盘文件**。若该数据集参与处理流水线，
        引用它的步骤及其依赖步骤一并移除，再从剩余源重建派生数据集；
        选中项删除后自动选相邻行，列表为空时回到空状态。
        """
        removed = self.delete_selected_datasets(
            self._selected_dataset_indices(), confirm=confirm)
        return removed[0] if removed else None

    def _current_selection_values(self):
        """当前十字线对应的 (wavelength, time) 坐标（无数据时 (None, None)）。"""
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

    # ------------------------------------------------------------------ #
    # v3.7.3：右上动力学独立视图
    # ------------------------------------------------------------------ #
    def _pin_tr_view(self, wl_idx=None, t_idx=None):
        """把右上动力学图绑定到当前数据集（可选指定坐标）。

        点在热图上选波长/时间、选波长输入框、程序化 set_current 都会调用；
        点右下角数据集行（keep_tr=True）不会调用 —— 右上角保持原样。
        """
        dataset = self.data.dataset
        self.data.tr_dataset = dataset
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
        """右上角当前显示的数据集（失效时自动绑定回当前数据集）。"""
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
        """切换当前数据集（v1 _set_current 语义：保留坐标、重置范围、重绘）。

        keep_tr=False（默认：加载文件、程序化切换、批处理结果）——右上动力学
        跟着载入新数据集；
        keep_tr=True（用户点右下角数据集列表）——热图/光谱切换，但右上角是
        独立视图、保持不动；之后点热图/选波长才把新数据集载入右上角。
        """
        if not (0 <= int(index) < len(self.data.files)):
            return
        previous_wl, previous_t = self._current_selection_values()
        self.data.dataset = self.data.files[int(index)]
        dataset = self.data.dataset
        # 切换数据集保留两张图的归一化状态。当前光谱按数据集和时间采样点匹配。
        # 用户可拖拽十字线：载入/切换数据后默认显示（Project→New 仍隐藏）
        self.view.show_crosshair = True
        # B2 只支持共享时间轴；per-wavelength 数据需要 chirp 校正（B3）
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
        saved_tr_ylim = self.ranges.tr_ylim
        if keep_tr:
            # v3.7.4：只让“当前曲线”跟随新数据集；保留曲线/图例/坐标范围不动。
            self._pin_tr_view()
        else:
            self._pin_tr_view()
            saved_tr_ylim = None
        self.ranges.vmin = None
        self.ranges.vmax = None
        self.ranges.bl_ylim = None
        # v3.7.3（用户要求）：所有图的横坐标范围都不随切换数据集/载入曲线/
        # 归一化刷新 —— 只有 X Cur/X All、框选、双击轴编辑才改它们：
        #   * tr_xlim：右上动力学 X + 左上热图时间轴
        #   * bl_xlim：左上热图 X + 左下光谱 X
        # 因此这里两个都不清空（仅首次载入/项目恢复时保持原值/默认）。
        if not keep_tr:
            self.ranges.tr_ylim = None
        self._sync_file_list()
        self.redraw_heatmap()
        self.redraw_bl()
        self.redraw_tr()
        if keep_tr and saved_tr_ylim is not None:
            # 只换当前曲线：Y 范围保持用户原有量程（不被新曲线的自动适配覆盖）。
            self.ranges.tr_ylim = tuple(float(v) for v in saved_tr_ylim)
            self.tr_panel.update_ylim(self.ranges.tr_ylim)
        self._sync_toolbars()
        self._sync_sel_entries()
        self._update_status()
        self._refresh_pipeline_history()

    # ------------------------------------------------------------------ #
    # 当前曲线取值（v1 _current_* 口径）
    # ------------------------------------------------------------------ #
    def _current_tr_times(self):
        """当前动力学时间轴，按视图选择共享或逐波长校正时间。"""
        dataset = self._tr_view_dataset()
        if dataset is None:
            return np.array([], dtype=float)
        wl_idx = self._tr_wl_index()
        if wl_idx is None:
            return np.asarray(dataset.times, dtype=float)
        return pipeline_helpers.curve_slice(
            dataset, "tr", wl_idx, self.chirp_kinetics_mode)[0]

    def _current_tr_values(self):
        """右上动力学 Y 值（v1 _current_tr_values：individual 数据 × unit_scale）。"""
        dataset = self._tr_view_dataset()
        if dataset is None:
            return np.array([], dtype=float)
        wl_idx = self._tr_wl_index()
        if wl_idx is None:
            return np.array([], dtype=float)
        _times, values = pipeline_helpers.curve_slice(
            dataset, "tr", wl_idx, self.chirp_kinetics_mode)
        return values * self.view.unit_scale

    def _current_bl_values(self):
        """当前光谱的 Y 值：data[:, t_idx]（未乘单位，v1 原样）。"""
        if self.data.dataset is None:
            return np.array([], dtype=float)
        _wavelengths, values = pipeline_helpers.curve_slice(
            self.data.dataset, "bl", self.data.t_idx, self.view.heatmap_mode)
        return values.copy()

    def _current_crosshair_time(self):
        """热图/光谱标记线显示的时间（individual 模式用当前波长的校正时间）。"""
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
        """动力学 y 轴标签：归一化显示时用 a.u.。"""
        state = self._norm_state("tr")
        if normalization_mod.is_active(state):
            return "Norm. @ %s (a.u.)" % (
                state.get("label") or self._norm_reference_text("tr"))
        return signal_label(self.view.unit_scale)

    def _bl_ylabel(self):
        if self._norm_active("bl"):
            return "Norm. @ %s (a.u.)" % self._norm_reference_text("bl")
        return signal_label(self.view.unit_scale)

    def _wl_axis_label(self):
        return wl_axis_label(self.view.wl_mode)

    # ------------------------------------------------------------------ #
    # 绘制
    # ------------------------------------------------------------------ #
    def redraw_all(self):
        """热图 + 两条曲线 + 工具条 + 状态栏（v1 redraw_all）。"""
        if self.data.dataset is None:
            self.heat_panel.set_placeholder()
            self.tr_panel.set_placeholder()
            self.tr_panel.set_current_source(None)
            self.tr_panel.render_fit_overlays((), self.state, self._plot_spec())
            self.bl_panel.set_placeholder()
            self.tr_panel._marker.setVisible(False)
            self.bl_panel._marker.setVisible(False)
            self.bl_panel.set_sync_scale_enabled(not self._norm_active("bl"))
            self._sync_kinetics_fit_actions()
            self._sync_kinetics_fit_history()
            self._sync_global_kinetics_fit()
            self._update_status()
            return
        self.redraw_heatmap()
        self.redraw_tr()
        self.redraw_bl()
        self._sync_toolbars()
        self._sync_sel_entries()
        self._update_status()

    def redraw_heatmap(self):
        self.heat_panel.render(self.data.dataset, self.state,
                               self._plot_spec())

    def _tr_xlim(self):
        if self.ranges.tr_xlim is not None:
            return self.ranges.tr_xlim
        return self._current_tr_xlim_default()

    def _current_tr_xlim_default(self):
        times = self._current_tr_times()
        if times.size == 0:
            return (0.0, 1.0)
        if self.view.tr_scale == "log":
            positive = times[times > 0]
            lo = float(positive.min()) if positive.size else 1e-3
            hi = float(times.max()) if times.max() > 0 else 1.0
        else:
            lo, hi = float(times.min()), float(times.max())
        return (lo, hi)

    def _bl_xlim(self):
        if self.ranges.bl_xlim is not None:
            return self.ranges.bl_xlim
        wavelengths = np.asarray(self.data.dataset.wavelengths, dtype=float)
        return (float(wavelengths.min()), float(wavelengths.max()))

    def _retained_tr_for_plot(self):
        """保留动力学：绘制时才乘 unit_scale 并应用冻结归一化比例。

        v3.7.2：默认每条曲线有自己的比例（各自除以选中时刻值/自身峰值），
        所以逐条走 _apply_tr_norm；共享比例模式由 state["factor"] 返回同一
        系数。缺比例的曲线（新 retain / 旧项目）在 _curve_norm_scale 里按
        自己的数据补算，保证“所有曲线都被归一化”。
        """
        scale = self.view.unit_scale
        active = self._norm_active("tr")
        result = []
        for times, values, label in self.retained.curves:
            times = np.asarray(times, dtype=float)
            values = np.asarray(values, dtype=float) * scale
            label = str(label)
            if active:
                values = values * float(
                    self._curve_norm_scale("tr", values, times, label))
            result.append((times, values, label))
        return result

    def _retained_bl_for_plot(self):
        return [(np.asarray(wavelengths, dtype=float),
                 self._apply_bl_norm(
                     np.asarray(values, dtype=float) * self.view.unit_scale,
                     label=label),
                 str(label))
                for wavelengths, values, label in self.retained.spectra]

    def _tr_target_ylim(self):
        """精确的自动 Y 范围；关闭自动缩放时返回 None（v1 _tr_target_ylim）。"""
        if not (self.ranges.auto_lock_tr or self.ranges.lock_all_tr):
            return None
        times = self._current_tr_times()
        values = self._apply_tr_norm(self._current_tr_values(), times)
        parts = []
        if not self._current_curve_hidden("tr"):
            parts.append(values)
        if self.ranges.auto_lock_tr:
            return full_range(parts[0]) if parts else None
        for _times, retained_values, label in self._retained_tr_for_plot():
            if str(label) in self.retained.tr_hidden:
                continue
            parts.append(np.asarray(retained_values, dtype=float))
        if not parts:
            return None
        return full_range(np.concatenate(parts))

    def _bl_target_ylim(self):
        """光谱自动 Y 范围只使用可见曲线的实际绘制值。"""
        if not (self.ranges.auto_lock_bl or self.ranges.lock_all_bl):
            return None
        parts = []
        if self.view.show_current_bl and not self._current_curve_hidden("bl"):
            parts.append(self._apply_bl_norm(
                self._current_bl_values() * self.view.unit_scale))
        if self.ranges.auto_lock_bl:
            return full_range(parts[0]) if parts else None
        for _wavelengths, retained_values, label in self._retained_bl_for_plot():
            if str(label) in self.retained.bl_hidden:
                continue
            parts.append(np.asarray(retained_values, dtype=float))
        if not parts:
            return None
        return full_range(np.concatenate(parts))

    def redraw_tr(self):
        if self.data.dataset is None:
            return
        times = self._current_tr_times()
        values = self._apply_tr_norm(self._current_tr_values(), times)
        label = self._current_tr_label()
        ylim = self._tr_target_ylim()
        if ylim is not None:
            self.ranges.tr_ylim = ylim
        spec = self._plot_spec()
        self.tr_panel.ylabel_override = self._tr_ylabel()
        self.tr_panel.render(times, values, self._retained_tr_for_plot(),
                             self.state, spec, label,
                             xlim=self._tr_xlim(), ylim=self.ranges.tr_ylim)
        self.tr_panel.set_current_source(self._tr_view_dataset(), label)
        self.tr_panel.update_marker(
            self.data.tr_t_idx if self.data.tr_dataset is not None
            else self.data.t_idx)
        self._render_kinetics_fit_overlays(spec)
        self._sync_kinetics_fit_history()
        self._sync_toolbars()

    def redraw_bl(self):
        if self.data.dataset is None:
            return
        wavelengths = np.asarray(self.data.dataset.wavelengths, dtype=float)
        values = self._apply_bl_norm(
            self._current_bl_values() * self.view.unit_scale)
        label = self._current_bl_label()
        ylim = self._bl_target_ylim()
        if ylim is not None:
            self.ranges.bl_ylim = ylim
        spec = self._plot_spec()
        self.bl_panel.ylabel_override = self._bl_ylabel()
        self.bl_panel.render(wavelengths, values, self._retained_bl_for_plot(),
                             self.state, spec, label,
                             xlim=self._bl_xlim(), ylim=self.ranges.bl_ylim)
        self.bl_panel.update_marker(self.data.wl_idx)
        self._sync_toolbars()

    def _sync_toolbars(self):
        """把 ViewState/RangeState 同步到面板工具条与高亮按钮。"""
        for panel in (self.tr_panel, self.bl_panel):
            panel.set_view_state(self.state)
        self.tr_panel.set_tool_state("y_cur", self.ranges.auto_lock_tr)
        self.tr_panel.set_tool_state("y_all", self.ranges.lock_all_tr)
        self.tr_panel.set_tool_state("x_cur", self.ranges.auto_x_tr)
        self.tr_panel.set_tool_state("x_all", self.ranges.lock_all_x_tr)
        self.bl_panel.set_tool_state("y_cur", self.ranges.auto_lock_bl)
        self.bl_panel.set_tool_state("y_all", self.ranges.lock_all_bl)
        self.bl_panel.set_tool_state("x_cur", self.ranges.auto_x_bl)
        self.bl_panel.set_tool_state("x_all", self.ranges.lock_all_x_bl)
        self.bl_panel.set_sync_scale_enabled(not self._norm_active("bl"))
        self.controls_panel.set_cmap(self.view.cmap_name)
        self._sync_kinetics_fit_actions()
        self._global_kinetics_fit_action.setEnabled(self._global_kinetics_fit_enabled())
        self._sync_unit_actions()
        self._sync_wl_actions()
        self._sync_heatmap_actions()

    # ------------------------------------------------------------------ #
    # 选择 / 十字线联动
    # ------------------------------------------------------------------ #
    def _on_heat_picked(self, wl_idx, t_idx):
        """热图点选/拖拽：显式选择坐标系 → 把当前数据集载入右上动力学。"""
        self.view.show_crosshair = True
        self.data.wl_idx = int(wl_idx)
        self.data.t_idx = int(t_idx)
        self._pin_tr_view(self.data.wl_idx, self.data.t_idx)
        self._update_selection_views()

    def _on_tr_picked(self, time_value):
        """TR 图点选：按当前动力学 X 轴（individual 时为该波长时间轴）取最近点。

        v1 _on_tr_press/_on_tr_motion 调 _select_time(xdata, current_axis=True)；
        individual 模式下共享时间轴与曲线 X 轴不同，这里必须走 current_axis。
        """
        self._select_time(time_value, current_axis=True)

    def _select_time(self, time_value, current_axis=False):
        if self.data.dataset is None or time_value is None:
            return
        if not np.isfinite(time_value):
            return
        self.view.show_crosshair = True
        pinned = self._tr_view_dataset()
        if current_axis:
            # 右上图自身点选：时间索引属于右上角绑定数据集。
            times = self._current_tr_times()
            index = int(np.argmin(np.abs(times - float(time_value))))
            self.data.tr_t_idx = index
            if pinned is self.data.dataset:
                self.data.t_idx = index
        else:
            # 光谱时间输入：属于当前数据集；右上角同数据集时才跟随。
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
            # v3.7.3：选波长/热图是“载入”动作 —— 把当前数据集载入右上角。
            self._pin_tr_view(self.data.wl_idx, self.data.t_idx)
        self._update_selection_views()

    def select_nearest(self, wavelength_value=None, time_value=None):
        """同时把 wl_idx / t_idx 移到最近采样点；None 表示该维不动（v1 语义）。

        v3.7.3：这是显式选择（热图/对话框/测试），会把当前数据集载入右上角。
        """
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
        """当前是否处于鼠标拖拽中（面板的标记线/十字线手势）。"""
        return (self.heat_panel.is_dragging()
                or self.tr_panel.is_dragging()
                or self.bl_panel.is_dragging())

    def _update_selection_views(self):
        """十字线/标记线/当前曲线/状态栏的增量更新（v1 update_profiles 增量路径）。

        拖拽期间只更新标记线、输入框与状态栏，曲线/自动范围留到松手后一次补全
        （pyqtgraph 的整图重绘比 v1 的 blitting 重，见 b2-plan.md §6 风险表）；
        单击/程序化选择立即走完整路径。
        """
        if self.data.dataset is None:
            return
        # 标记线/十字线/输入框/状态栏每帧同步；曲线与自动范围在拖动中
        # 限频刷新（约 12 Hz），松手时 _finish_interaction 再全量刷新。
        self.heat_panel.update_crosshair(self.data.wl_idx, self.data.t_idx)
        self.tr_panel.update_marker(
            self.data.tr_t_idx if self.data.tr_dataset is not None
            else self.data.t_idx)
        self.bl_panel.update_marker(self.data.wl_idx)
        self._sync_sel_entries()
        self._update_status()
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
        """按当前 wl_idx/t_idx 重算两条曲线与自动 Y 范围（v1 update_profiles 全量）。

        v3.7.1：增量更新路径也必须套用冻结的归一化比例。此前这里直接用原始
        数值重画当前曲线，导致归一化后一旦点选/拖动，曲线又回到原始幅度（只
        剩坐标轴标签与范围是归一化的），看起来像“只改了坐标”。
        """
        if self.data.dataset is None:
            return
        tr_times = self._current_tr_times()
        tr_label = self._current_tr_label()
        tr_values = self._apply_tr_norm(self._current_tr_values(),
                                        tr_times, tr_label)
        self.tr_panel.update_current(tr_times, tr_values, tr_label)
        self.tr_panel.set_current_source(self._tr_view_dataset(), tr_label)
        self._render_kinetics_fit_overlays(self._plot_spec())
        wavelengths = np.asarray(self.data.dataset.wavelengths, dtype=float)
        bl_label = self._current_bl_label()
        bl_values = self._apply_bl_norm(
            self._current_bl_values() * self.view.unit_scale)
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
        """一次拖拽结束：补全曲线数据与自动范围（拖拽期间被跳过/限频）。"""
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
    # 状态栏
    # ------------------------------------------------------------------ #
    def _status_text(self):
        """十字线读数（v1 _status_text，格式逐字一致）。"""
        table = L.get(self.lang) or L["EN"]
        if self.data.dataset is None:
            return table["status_ready"]
        try:
            wavelengths = np.asarray(self.data.dataset.wavelengths, dtype=float)
            data = np.asarray(self.data.dataset.data, dtype=float)
            wl_value = float(wavelengths[self.data.wl_idx])
            delay = float(self._current_crosshair_time())
            value = float(data[self.data.wl_idx, self.data.t_idx]) \
                * self.view.unit_scale
            unit_label = signal_label(self.view.unit_scale)
            if self._norm_active("tr"):
                factor = self._curve_norm_scale(
                    "tr", np.asarray([value], dtype=float),
                    np.asarray([delay], dtype=float), None)
                value *= float(factor)
                unit_label = "a.u."
        except Exception:       # noqa: BLE001 - 索引被外部改坏时退回就绪文案
            return table["status_ready"]
        return table["status_pos"].format(
            wl="%.1f" % wl_value, t="%.3f" % delay,
            unit=unit_label, val="%+.3f" % value)

    def _update_status(self, left=None):
        """Refresh both status labels (v1 _update_status)."""
        table = L.get(self.lang) or L["EN"]
        self.status_label.setText(self._status_text() if left is None else left)
        if self.data.dataset is not None:
            self.status_right.setText(table["status_data"].format(
                name=self.data.dataset.name,
                n_wl=len(self.data.dataset.wavelengths),
                n_t=len(self.data.dataset.times)))
        else:
            self.status_right.setText(table["open_hint"])

    def _not_implemented(self, name, _checked=False):
        """Placeholder for B3/B4 actions: status-bar hint only, never a dialog."""
        self._update_status("%s%s" % (name, self.NOT_IMPLEMENTED_SUFFIX))

    # ------------------------------------------------------------------ #
    # 显示控制：单位 / 波长 / 色图 / 标度 / 样式 / 热图模式
    # ------------------------------------------------------------------ #
    def _on_cmap_selected(self, name):
        self.view.cmap_name = str(name)
        self.controls_panel.set_cmap(self.view.cmap_name)
        self.heat_panel.set_cmap(self.view.cmap_name)
        if self.data.dataset is not None:
            self.redraw_heatmap()

    def _on_unit_action(self, unit_label, _checked=False):
        new_scale = UNIT_MOD if unit_label == "mOD" else UNIT_OD
        old_scale = self.view.unit_scale
        if new_scale == old_scale:
            return
        ratio = new_scale / old_scale
        self.view.unit_scale = new_scale
        ranges = self.ranges
        if ranges.vmin is not None:
            ranges.vmin *= ratio
        if ranges.vmax is not None:
            ranges.vmax *= ratio
        if ranges.tr_ylim is not None:
            ranges.tr_ylim = (ranges.tr_ylim[0] * ratio,
                              ranges.tr_ylim[1] * ratio)
        if ranges.bl_ylim is not None and not self._norm_active("bl"):
            ranges.bl_ylim = (ranges.bl_ylim[0] * ratio,
                              ranges.bl_ylim[1] * ratio)
        self._sync_unit_actions()
        self.redraw_all()

    def _sync_unit_actions(self):
        for action, unit in zip(self._unit_actions, ("OD", "mOD")):
            action.setChecked(
                (self.view.unit_scale == UNIT_MOD) == (unit == "mOD"))

    def _sync_wl_actions(self):
        for action, mode in zip(self._wl_actions, ("nm", "eV")):
            action.setChecked(
                str(self.view.wl_mode).lower() == mode.lower())

    def _on_wl_mode_action(self, mode, _checked=False):
        self.view.wl_mode = "eV" if str(mode).lower() == "ev" else "nm"
        self._sync_wl_actions()
        if self.data.dataset is not None:
            self.redraw_heatmap()
            self.redraw_bl()

    def _on_tr_scale_changed(self, scale):
        self.view.tr_scale = "log" if scale == "log" else "linear"
        if self.data.dataset is not None:
            self.redraw_tr()

    def _on_tr_style_changed(self, style):
        self.view.tr_plot_style = str(style)
        if self.data.dataset is not None:
            self.redraw_tr()

    def _on_show_tr_changed(self, visible):
        self.view.show_current_tr = bool(visible)
        if self.data.dataset is not None:
            self.redraw_tr()

    def _on_show_bl_changed(self, visible):
        self.view.show_current_bl = bool(visible)
        if self.data.dataset is not None:
            self.redraw_bl()

    def _on_heatmap_mode_action(self, mode, _checked=False):
        self.view.heatmap_mode = ("individual" if mode == "per_wavelength"
                                  else "common")
        self._sync_heatmap_actions()
        if self.data.dataset is not None:
            self.redraw_heatmap()
            self.redraw_bl()

    def _on_chirp_mode_action(self, mode, _checked=False):
        """右键 Kinetics Time Axis：Common t / Per-wavelength t（v1 同）。"""
        if mode not in ("common", "individual"):
            return
        if mode == "individual" and not self._individual_times_available():
            return
        self.chirp_kinetics_mode = mode
        self.ranges.tr_ylim = None
        if self.data.dataset is not None:
            self.redraw_tr()

    def _on_heatmap_scale_action(self, scale, _checked=False):
        self.view.heatmap_time_scale = "log" if scale == "log" else "linear"
        self._sync_heatmap_actions()
        if self.data.dataset is not None:
            self.redraw_heatmap()

    def _sync_heatmap_actions(self):
        """把热图模式/时间轴标度的单选菜单项同步到当前状态。"""
        for action, mode in zip(self._heatmap_mode_actions,
                                ("common", "per_wavelength")):
            action.setChecked(
                (self.view.heatmap_mode == "individual") == (mode == "per_wavelength"))
        for action, scale in zip(self._heatmap_scale_actions,
                                 ("log", "linear")):
            action.setChecked(self.view.heatmap_time_scale == scale)

    # ------------------------------------------------------------------ #
    # 范围 / 自动缩放 / 色标范围
    # ------------------------------------------------------------------ #
    def _apply_profile_x_lock(self, which):
        limits = self._locked_profile_x_range(which)
        if limits is None:
            return
        if which == "tr":
            self.ranges.tr_xlim = limits
            self.redraw_tr()
        else:
            self.ranges.bl_xlim = limits
            self.redraw_bl()
        self._sync_profile_range_to_heatmap()

    def _locked_profile_x_range(self, which):
        """X Cur / X All 需要的 X 范围；未启用时返回 None（v1 同）。"""
        if self.data.dataset is None:
            return None
        if which == "tr":
            if not (self.ranges.auto_x_tr or self.ranges.lock_all_x_tr):
                return None
            arrays = [self._current_tr_times()]
            if self.ranges.lock_all_x_tr:
                arrays.extend(
                    np.asarray(times, dtype=float)
                    for times, _values, label in self.retained.curves
                    if str(label) not in self.retained.tr_hidden)
            values = np.concatenate(arrays) if arrays else np.array([])
            if self.view.tr_scale == "log":
                values = values[values > 0]
            if values.size == 0:
                return None
            return (float(values.min()), float(values.max()))
        if not (self.ranges.auto_x_bl or self.ranges.lock_all_x_bl):
            return None
        arrays = [np.asarray(self.data.dataset.wavelengths, dtype=float)]
        if self.ranges.lock_all_x_bl:
            arrays.extend(
                np.asarray(wavelengths, dtype=float)
                for wavelengths, _values, label in self.retained.spectra
                if str(label) not in self.retained.bl_hidden)
        values = np.concatenate(arrays) if arrays else np.array([])
        if values.size == 0:
            return None
        return (float(values.min()), float(values.max()))

    def _sync_profile_range_to_heatmap(self):
        """X 范围动作完成后同步热图 X 轴（v1 _sync_profile_range_to_heatmap）。"""
        if self.data.dataset is not None:
            self.heat_panel.reset_zoom()
            self.redraw_heatmap()

    def _toggle_tr_lock(self):
        self.ranges.lock_all_tr = False
        self.ranges.auto_lock_tr = not self.ranges.auto_lock_tr
        if self.ranges.auto_lock_tr:
            self.auto_tr_y()
        self._sync_toolbars()

    def _toggle_tr_all(self):
        self.ranges.auto_lock_tr = False
        self.ranges.lock_all_tr = not self.ranges.lock_all_tr
        if self.ranges.lock_all_tr:
            self.auto_tr_y()
        self._sync_toolbars()

    def _toggle_bl_lock(self):
        self.ranges.lock_all_bl = False
        self.ranges.auto_lock_bl = not self.ranges.auto_lock_bl
        if self.data.dataset is not None:
            self.redraw_bl()
        self._sync_toolbars()

    def _toggle_bl_all(self):
        self.ranges.auto_lock_bl = False
        self.ranges.lock_all_bl = not self.ranges.lock_all_bl
        if self.data.dataset is not None:
            self.redraw_bl()
        self._sync_toolbars()

    def _toggle_tr_x_cur(self):
        self.ranges.lock_all_x_tr = False
        self.ranges.auto_x_tr = not self.ranges.auto_x_tr
        if self.ranges.auto_x_tr:
            self._apply_profile_x_lock("tr")
        self._sync_toolbars()

    def _toggle_tr_x_all(self):
        self.ranges.auto_x_tr = False
        self.ranges.lock_all_x_tr = not self.ranges.lock_all_x_tr
        if self.ranges.lock_all_x_tr:
            self._apply_profile_x_lock("tr")
        self._sync_toolbars()

    def _toggle_bl_x_cur(self):
        self.ranges.lock_all_x_bl = False
        self.ranges.auto_x_bl = not self.ranges.auto_x_bl
        if self.ranges.auto_x_bl:
            self._apply_profile_x_lock("bl")
        self._sync_toolbars()

    def _toggle_bl_x_all(self):
        self.ranges.auto_x_bl = False
        self.ranges.lock_all_x_bl = not self.ranges.lock_all_x_bl
        if self.ranges.lock_all_x_bl:
            self._apply_profile_x_lock("bl")
        self._sync_toolbars()

    def auto_tr(self):
        """X 轴回到当前数据集的时间范围（v1 auto_tr）。"""
        if self.data.dataset is None:
            return
        times = self._current_tr_times()
        if self.view.tr_scale == "log":
            positive = times[times > 0]
            lo = float(positive.min()) if positive.size else 1e-3
        else:
            lo = float(times.min())
        self.ranges.tr_xlim = (lo, float(times.max()))
        self.redraw_tr()
        self._sync_profile_range_to_heatmap()

    def auto_tr_y(self):
        """Y 轴回到当前曲线 + 保留动力学的全范围（v1 auto_tr_y）。"""
        if self.data.dataset is None:
            return
        parts = []
        if not self._current_curve_hidden("tr"):
            parts.append(self._current_tr_values())
        for _times, values, label in self.retained.curves:
            if str(label) in self.retained.tr_hidden:
                continue
            parts.append(np.asarray(values, dtype=float) * self.view.unit_scale)
        if not parts:
            return
        self.ranges.tr_ylim = full_range(np.concatenate(parts))
        self.redraw_tr()

    def auto_bl(self):
        if self.data.dataset is None:
            return
        wavelengths = np.asarray(self.data.dataset.wavelengths, dtype=float)
        self.ranges.bl_xlim = (float(wavelengths.min()),
                               float(wavelengths.max()))
        self.redraw_bl()
        self._sync_profile_range_to_heatmap()

    def auto_color(self):
        """色标自动范围：v1 _full_range(所有数据 * unit_scale)。"""
        if self.data.dataset is None:
            return
        data = np.asarray(self.data.dataset.data, dtype=float)
        lo, hi = full_range(data.ravel() * self.view.unit_scale)
        self.ranges.vmin, self.ranges.vmax = lo, hi
        self.heat_panel.set_color_levels(lo, hi)

    def set_color_levels(self, vmin, vmax):
        """程序化设置色标范围（右键/对话框路径内部调用）。"""
        self.ranges.vmin = None if vmin is None else float(vmin)
        self.ranges.vmax = None if vmax is None else float(vmax)
        if self.data.dataset is not None:
            self.heat_panel.set_color_levels(self.ranges.vmin,
                                             self.ranges.vmax)

    def clear_color_range(self):
        """清除手动色标范围，回到自动（vmin/vmax = None）。"""
        self.ranges.vmin = None
        self.ranges.vmax = None
        if self.data.dataset is not None:
            self.redraw_heatmap()

    def _edit_color_range(self):
        """双击色标：弹两个数值输入框编辑色标范围（v1 _ask_range 语义）。"""
        if self.data.dataset is None:
            return
        lo, hi = self.heat_panel.levels()
        value, ok = QtWidgets.QInputDialog.getDouble(
            self, "Colorbar Range", "Min:", lo, -1e12, 1e12, 6)
        if not ok:
            return
        low = value
        value, ok = QtWidgets.QInputDialog.getDouble(
            self, "Colorbar Range", "Max:", hi, -1e12, 1e12, 6)
        if not ok:
            return
        high = value
        if low < high:
            self.set_color_levels(low, high)

    def _toggle_bl_scale_sync(self):
        """把当前光谱 Y 范围同步成热图色标范围（一次性动作，v1 同）。"""
        if self.data.dataset is None or self._norm_active("bl"):
            return
        low, high = self.bl_panel.current_ylim()
        low, high = sorted((float(low), float(high)))
        if not (np.isfinite(low) and np.isfinite(high)) or low >= high:
            return
        self.set_color_levels(low, high)

    # ------------------------------------------------------------------ #
    # 保留曲线（Retain 菜单 / Ctrl+X / Ctrl+S）
    # ------------------------------------------------------------------ #
    @staticmethod
    def _dedupe_retained_labels(items):
        """让一组保留曲线的标签互不相同（旧项目/异常路径的兜底）。"""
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

    @staticmethod
    def _dataset_source_tip(dataset):
        """曲线来源的完整文件名/路径（图例悬浮提示用）。"""
        if dataset is None:
            return ""
        path = getattr(dataset, "path", None)
        if path:
            return str(path)
        return str(getattr(dataset, "name", "") or "")

    @staticmethod
    def _dataset_tag(dataset):
        """保留曲线重名时用的数据集短标签（去掉扩展名，过长省略）。"""
        name = str(getattr(dataset, "name", "") or "dataset")
        stem = os.path.splitext(name)[0] or name
        return stem if len(stem) <= 24 else stem[:23] + "\u2026"

    def _unique_retained_label(self, which, base, dataset):
        """保留曲线的唯一标签：坐标 → 必要时追加数据集短名/序号。

        用户报告：两个数据集在同一波长（或同一时间）各保留一条曲线时，标签
        相同，勾选一行会把两条一起隐藏。这里只在**发生重名**时追加
        " · <数据集>"（仍重名再加 (2)、(3)…），普通场景保持 v1 的坐标文案。
        """
        curves = (self.retained.curves if which == "tr"
                  else self.retained.spectra)
        existing = {str(label) for _x, _y, label in curves}
        if which == "bl":
            # 较早的归一化记录仍可能被重放，避免给新行复用旧比例的键。
            for step in self.pipeline:
                if step.get("op") != "normalize_spectrum":
                    continue
                params = step.get("params")
                if isinstance(params, dict) and params.get("coordinate_unit") == "nm":
                    factors = params.get("factors")
                    if isinstance(factors, dict):
                        existing.update(factors)
        if str(base) not in existing:
            return str(base)
        candidate = "%s · %s" % (base, self._dataset_tag(dataset))
        if candidate not in existing:
            return candidate
        index = 2
        while "%s (%d)" % (candidate, index) in existing:
            index += 1
        return "%s (%d)" % (candidate, index)

    def _current_curve_recipe(self, which):
        if which == "tr":
            dataset = self._tr_view_dataset()
            index = self._tr_wl_index()
            mode = self.chirp_kinetics_mode
            coordinate = {"wavelength_nm": float(dataset.wavelengths[index])}
        else:
            dataset = self.data.dataset
            index = self.data.t_idx
            mode = self.view.heatmap_mode
            coordinate = {"time_ps": self._current_crosshair_time()}
        return {
            "profile": which, "target": self._ensure_node_id(dataset),
            "index": int(index), "mode": mode, "unit_scale": self.view.unit_scale,
            **coordinate,
        }

    def _visible_kinetics_fit_curves(self):
        """Yield the actual plot samples and the provenance of each visible curve."""
        dataset = self._tr_view_dataset()
        if dataset is None:
            return
        index = self._tr_wl_index()
        if (index is not None and self.view.show_current_tr
                and not self._current_curve_hidden("tr")):
            label = self._current_tr_label()
            recipe = self._current_curve_recipe("tr")
            if not self._individual_times_available_for(dataset):
                recipe["mode"] = "common"
            times, values = pipeline_helpers.curve_slice(
                dataset, "tr", index, recipe["mode"])
            yield CURRENT_CURVE_KEY, label, times, values, recipe
        for times, values, label in self.retained.curves:
            if label not in self.retained.tr_hidden:
                recipe = self.retained.recipes["tr"].get(label) or {}
                yield label, label, times, values, recipe

    def _fit_processing_steps(self, node):
        ancestors = {node} if node else set()
        processing = []
        for step in reversed(self.pipeline):
            if step.get("id") in ancestors and step.get("op") not in VIEW_OPS:
                processing.append(step)
                ancestors.update(step.get("inputs") or ())
        return list(reversed(processing))

    def _kinetics_fit_candidates(self, curve_key):
        curves = list(self._visible_kinetics_fit_curves())
        if curve_key is not None:
            preferred = [curve for curve in curves if curve[0] == curve_key]
        else:
            selected = self.retained.tr_selected
            preferred = [curve for curve in curves if curve[0] in selected or
                         (curve[0] == CURRENT_CURVE_KEY and curve[1] in selected)]
        preferred_keys = {curve[0] for curve in preferred}
        curves = preferred + [curve for curve in curves if curve[0] not in preferred_keys]
        plot_range = self.tr_panel.plot_item.viewRange()[0]
        visible_lo, visible_hi = plot_to_data_y(plot_range, self.view.tr_scale)
        nodes = {getattr(dataset, "node_id", None): dataset for dataset in self.data.files}
        candidates = []
        for key, label, times, values, recipe in curves:
            times = np.asarray(times, dtype=float)
            finite = times[np.isfinite(times)]
            if not finite.size:
                continue
            lo = max(float(visible_lo), float(finite.min()))
            hi = min(float(visible_hi), float(finite.max()))
            factor = self._curve_norm_factor(
                "tr", None if key == CURRENT_CURVE_KEY else label)
            scale = float(self.view.unit_scale)
            values = np.asarray(values, dtype=float) * scale
            if factor is not None:
                values = values * factor
            node = recipe.get("target")
            dataset = nodes.get(node)
            kind = "current" if key == CURRENT_CURVE_KEY else "retained"
            if "range" in recipe:
                kind = "average"
            source = {
                "label": label, "legend_key": key, "kind": kind, "node": node,
                "dataset": getattr(dataset, "name", ""),
                "origin": self.retained.tr_origins.get(label)
                if kind != "current" else self._dataset_source_tip(dataset),
                "extraction": recipe, "chirp_mode": (
                    "common" if kind == "average" else recipe.get("mode")),
                "time_unit": "ps", "unit_scale": scale,
                "signal_unit": "a.u." if factor is not None else signal_label(scale),
                "normalized": factor is not None,
                "normalization_factor": 1.0 if factor is None else factor,
                "normalization_reference_ps": self.kinetics_norm.get("coordinate")
                if factor is not None else None,
                "processing": self._fit_processing_steps(node),
            }
            candidates.append({
                "label": label, "source": json_safe(source),
                "times": np.where(np.isfinite(times), times, np.nan),
                "values": np.where(np.isfinite(values), values, np.nan),
                "range_ps": (lo, hi),
            })
        return candidates

    def _kinetics_fit_overlay(self, record, curves):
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
        scale = self.view.unit_scale * self._curve_norm_scale(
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

    def _render_kinetics_fit_overlays(self, colors):
        active = [record for record in self.state.kinetics_fits if record.get("overlay")]
        curves = ({key: rest for key, *rest in self._visible_kinetics_fit_curves()}
                  if active else {})
        overlays = [item for record in active
                    if (item := self._kinetics_fit_overlay(record, curves)) is not None]
        self.tr_panel.render_fit_overlays(overlays, self.state, colors)

    def _kinetics_fit_history(self):
        if not self.state.kinetics_fits:
            return []
        curves = {key: rest for key, *rest in self._visible_kinetics_fit_curves()}
        return [{**record, "source": {**record["source"], "overlay_available":
                 self._kinetics_fit_overlay(record, curves) is not None}}
                for record in self.state.kinetics_fits]

    def _sync_kinetics_fit_history(self):
        if self._kinetics_fit_dialog is not None:
            self._kinetics_fit_dialog.set_records(self._kinetics_fit_history())

    def _kinetics_fit_enabled(self):
        return (bool(self.state.kinetics_fits)
                or (self.data.dataset is not None and (
                    (self.view.show_current_tr and not self._current_curve_hidden("tr"))
                    or any(label not in self.retained.tr_hidden
                           for _, _, label in self.retained.curves))))

    def _sync_kinetics_fit_actions(self):
        enabled = self._kinetics_fit_enabled()
        self.tr_panel.fit_button.setEnabled(enabled)
        self._kinetics_fit_action.setEnabled(enabled)

    def open_kinetics_fit_dialog(self, _checked=False, *, curve_key=None):
        dialog = self._kinetics_fit_dialog
        if dialog is None:
            candidates = self._kinetics_fit_candidates(curve_key)
            records = self._kinetics_fit_history()
            if not candidates and not records:
                return None
            from .dialogs.kinetics_fit import KineticsFitDialog

            dialog = KineticsFitDialog(
                self, candidates, lang=self.lang, theme=self._plot_spec(), records=records)
            self._kinetics_fit_dialog = dialog
            dialog.setAttribute(QtCore.Qt.WA_DeleteOnClose)
            dialog.finished.connect(lambda _result: self._forget_kinetics_fit_dialog(dialog))
            dialog.records_added.connect(self._add_kinetics_fits)
            dialog.remove_requested.connect(self._remove_kinetics_fit)
            dialog.overlay_requested.connect(
                self._toggle_kinetics_fit_overlay)
        elif curve_key is not None:
            candidates = self._kinetics_fit_candidates(curve_key)
            if candidates and candidates[0]["source"]["legend_key"] == curve_key:
                dialog.select_candidate(candidates[0])
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        return dialog

    def _forget_kinetics_fit_dialog(self, dialog):
        if self._kinetics_fit_dialog is dialog:
            self._kinetics_fit_dialog = None

    def _close_kinetics_fit_dialog(self):
        dialog = self._kinetics_fit_dialog
        if dialog is not None:
            self._forget_kinetics_fit_dialog(dialog)
            dialog.cancel_fit()
            dialog.close()

    def _add_kinetics_fits(self, records):
        saved = json_safe(records)
        for record in saved:
            record["source"].pop("overlay_available", None)
        self._push_undo(ui_text(self.lang, "fit_save"))
        self.state.kinetics_fits = saved + self.state.kinetics_fits
        self._sync_kinetics_fit_actions()
        self._sync_kinetics_fit_history()

    def _remove_kinetics_fit(self, key):
        previous = self.state.kinetics_fits
        remaining = [record for record in previous if record["id"] != key]
        if len(remaining) == len(previous):
            return
        self._push_undo(ui_text(self.lang, "fit_remove"))
        self.state.kinetics_fits = remaining
        self._render_kinetics_fit_overlays(self._plot_spec())
        self._sync_kinetics_fit_actions()
        self._sync_kinetics_fit_history()

    def _toggle_kinetics_fit_overlay(self, record):
        records = self.state.kinetics_fits
        existing = next((item for item in records if item["id"] == record["id"]), None)
        if existing is None:
            return
        if not existing.get("overlay"):
            curves = {key: rest for key, *rest in self._visible_kinetics_fit_curves()}
            if self._kinetics_fit_overlay(existing, curves) is None:
                self.show_toast(ui_text(self.lang, "fit_overlay_unavailable"))
                return
        self._push_undo(ui_text(self.lang, "fit_overlay"))
        updated = {**existing, "overlay": not existing.get("overlay")}
        self.state.kinetics_fits = [updated if item is existing else item for item in records]
        self._render_kinetics_fit_overlays(self._plot_spec())
        self._sync_kinetics_fit_history()

    @staticmethod
    def _read_kinetics_fit_records(records):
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
                    or not isinstance(source.get("node"), (str, type(None)))):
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

    def _global_kinetics_fit_enabled(self):
        return self.data.dataset is not None or bool(self.state.global_kinetics_fits)

    def _global_kinetics_fit_source(self):
        dataset = self.data.dataset
        if dataset is None:
            return None
        node = self._ensure_node_id(dataset)
        name = str(dataset.name)
        processing = self._fit_processing_steps(node)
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
            "range_ps": visible_samples(times, self.heat_panel.visible_time_limits()),
            "range_nm": visible_samples(wavelengths, self.heat_panel.view_box.viewRange()[0]),
            "source": json_safe({
                "label": name, "dataset": name, "node": node,
                "origin": self._dataset_source_tip(dataset), "processing": processing,
                "chirp_mode": "common",
                "chirp_interpolation": (next(iter(interpolations)) if len(interpolations) == 1
                                        else "mixed" if interpolations else None),
                "heatmap_mode": "individual" if self.heat_panel.uses_individual_grid() else "common",
                "time_unit": "ps", "wavelength_unit": "nm",
                "signal_unit": signal_label(1.0), "unit_scale": 1.0, "normalized": False,
            }),
        }

    def open_global_kinetics_fit_dialog(self, _checked=False):
        if not self._global_kinetics_fit_enabled():
            return None
        dataset = self.data.dataset
        if self._global_kinetics_fit_dataset is not dataset:
            self._close_global_kinetics_fit_dialog()
        dialog = self._global_kinetics_fit_dialog
        if dialog is None:
            from .dialogs.global_kinetics_fit import GlobalKineticsFitDialog

            dialog = GlobalKineticsFitDialog(
                self, self._global_kinetics_fit_source(), lang=self.lang,
                theme=self._plot_spec(), records=self.state.global_kinetics_fits)
            self._global_kinetics_fit_dialog = dialog
            self._global_kinetics_fit_dataset = dataset
            dialog.finished.connect(lambda _result: self._forget_global_kinetics_fit_dialog(dialog))
            dialog.records_added.connect(self._add_global_kinetics_fits)
            dialog.record_deleted.connect(self._remove_global_kinetics_fit)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        return dialog

    def _forget_global_kinetics_fit_dialog(self, dialog):
        if self._global_kinetics_fit_dialog is dialog:
            self._global_kinetics_fit_dialog = None
            self._global_kinetics_fit_dataset = None

    def _close_global_kinetics_fit_dialog(self):
        dialog = self._global_kinetics_fit_dialog
        if dialog is not None:
            self._forget_global_kinetics_fit_dialog(dialog)
            dialog.close()

    def _sync_global_kinetics_fit(self):
        self._global_kinetics_fit_action.setEnabled(self._global_kinetics_fit_enabled())
        if self._global_kinetics_fit_dialog is not None:
            self._global_kinetics_fit_dialog.set_records(self.state.global_kinetics_fits)

    def _add_global_kinetics_fits(self, records):
        saved = self._read_global_kinetics_fit_records(records)
        if saved:
            self._push_undo(ui_text(self.lang, "global_fit_save"))
            saved_ids = {record["id"] for record in saved}
            self.state.global_kinetics_fits = saved + [
                record for record in self.state.global_kinetics_fits if record["id"] not in saved_ids]
            self._sync_global_kinetics_fit()

    def _remove_global_kinetics_fit(self, key):
        previous = self.state.global_kinetics_fits
        remaining = [record for record in previous if record["id"] != key]
        if len(remaining) != len(previous):
            self._push_undo(ui_text(self.lang, "global_fit_remove"))
            self.state.global_kinetics_fits = remaining
            self._sync_global_kinetics_fit()

    @staticmethod
    def _read_global_kinetics_fit_records(records):
        """Accept supported fits whose saved axes, matrices and spectra align."""
        if not isinstance(records, list):
            return []
        accepted = {}
        for record in records:
            if (not isinstance(record, dict) or record.get("version") != 1
                    or not isinstance(record.get("id"), str) or not record["id"]
                    or not all(isinstance(record.get(key), dict)
                               for key in ("source", "input", "settings", "result"))):
                continue
            source, raw, settings, result = (record[k] for k in ("source", "input", "settings", "result"))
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
                times, wavelengths = (np.asarray(raw[key], dtype=float)
                                      for key in ("times", "wavelengths"))
                if any(axis.ndim != 1 or not axis.size or not np.isfinite(axis).all()
                       for axis in (times, wavelengths)):
                    continue
                shape = (wavelengths.size, times.size)
                values, predicted, residuals = (np.asarray(matrix, dtype=float) for matrix in
                                                (raw["values"], result["predicted"], result["residuals"]))
                if any(matrix.shape != shape for matrix in (values, predicted, residuals)):
                    continue
                mask = np.asarray(result["mask"])
                if mask.shape != shape or mask.dtype.kind != "b":
                    continue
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
                ranges = {key: list(map(float, settings[key])) for key in ("range_ps", "range_nm")}
                exclusions = {key: [list(map(float, pair)) for pair in settings.get(key, ())]
                              for key in ("exclude_ps", "exclude_nm")}
                spans = [*ranges.values(), *exclusions["exclude_ps"], *exclusions["exclude_nm"]]
                if any(len(pair) != 2 or not np.isfinite(pair).all() for pair in spans):
                    continue
                scores = {key: None if result.get(key) is None else float(result[key])
                          for key in ("rmse", "aic", "bic")}
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
            if record["id"] not in accepted:
                matrix_results = {"predicted": predicted, "residuals": residuals,
                                  "mask": mask, "dads": dads, "background_spectrum": offset}
                # Keep fit-sized data as arrays until writing the project. The comparison
                # records can share their frozen input arrays in memory.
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

    def _curve_recipe_with_factor(self, recipe):
        which = recipe["profile"]
        if which == "bl":
            factor = self._spectrum_norm_factor()
        else:
            factor = (self._curve_norm_scale("tr", None, None, None)
                      if self._norm_active("tr") else None)
        if factor is None:
            return recipe
        return {**recipe, "factor": factor,
                "normalization_reference": self._norm_state(which)["coordinate"]}

    def _rebuild_retained_curves(self):
        nodes = {item.node_id: item for item in self.data.files}
        unavailable = []
        for which, curves in (("tr", self.retained.curves),
                              ("bl", self.retained.spectra)):
            recipes = self.retained.recipes[which]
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

    def retain_kinetics(self, _checked=False):
        """把右上角当前显示的动力学曲线加入保留曲线（v3.7.3：按右上视图取）。"""
        dataset = self._tr_view_dataset()
        wl_idx = self._tr_wl_index()
        if dataset is None or wl_idx is None:
            return
        self._push_undo("Retain Kinetics")
        times = self._current_tr_times()
        values = self._current_tr_values() / self.view.unit_scale
        wavelengths = np.asarray(dataset.wavelengths, dtype=float)
        label = self._unique_retained_label(
            "tr", "%.1f nm" % float(wavelengths[wl_idx]), dataset)
        self.retained.curves.append((times.copy(), values.copy(), label))
        self.retained.tr_origins[label] = self._dataset_source_tip(dataset)
        recipe = self._current_curve_recipe("tr")
        self.retained.recipes["tr"][label] = recipe
        self._register_norm_factor("tr", label, CURRENT_CURVE_KEY)
        # v1 retain_kinetics: 保留动作写入一条 source='retained' 的视图记录，
        # 这样 .tas pipeline 与操作日志都能复现"这条曲线是怎么来的"。
        self._record_data_selection("tr", "retained", label)
        self._journal("retain", "retain_kinetics",
                      "Retained kinetics %s" % label,
                      {"label": label,
                       "wavelength": float(wavelengths[wl_idx]),
                        "extraction": self._curve_recipe_with_factor(recipe),
                       "points": int(np.asarray(times).size)},
                      targets=[{"kind": "dataset",
                                "ref": str(getattr(dataset,
                                                   "node_id", "") or ""),
                                "name": dataset.name}])
        self.redraw_tr()

    def retain_spectrum(self, _checked=False):
        if self.data.dataset is None:
            return
        self._push_undo("Retain Spectrum")
        wavelengths = np.asarray(self.data.dataset.wavelengths, dtype=float)
        values = self._current_bl_values()
        label = self._unique_retained_label(
            "bl", "%.2f ps" % self._current_crosshair_time(),
            self.data.dataset)
        self.retained.spectra.append(
            (wavelengths.copy(), values.copy(), label))
        self.retained.bl_origins[label] = self._dataset_source_tip(
            self.data.dataset)
        recipe = self._current_curve_recipe("bl")
        self.retained.recipes["bl"][label] = recipe
        self._register_norm_factor("bl", label, self._current_spectrum_key())
        self._record_data_selection("bl", "retained", label)
        self._journal("retain", "retain_spectrum",
                      "Retained spectrum %s" % label,
                      {"label": label,
                       "time": float(self._current_crosshair_time()),
                        "extraction": self._curve_recipe_with_factor(recipe),
                       "points": int(np.asarray(wavelengths).size)},
                      targets=[{"kind": "dataset",
                                "ref": str(getattr(self.data.dataset,
                                                   "node_id", "") or ""),
                                "name": self.data.dataset.name}])
        self.redraw_bl()

    def remove_current_kinetics(self):
        self._push_undo("Hide Current Kinetics")
        self.view.show_current_tr = False
        if self.data.dataset is not None:
            self.redraw_tr()

    def remove_current_spectrum(self):
        self._push_undo("Hide Current Spectrum")
        self.view.show_current_bl = False
        if self.data.dataset is not None:
            self.redraw_bl()

    def remove_last_retained_kinetics(self):
        if not self.retained.curves:
            return
        self._remove_retained_kinetics_at(
            -1, "Remove Last Retained Kinetics", "remove_last_kinetics")

    def _remove_retained_kinetics_at(self, index, undo_label, operation):
        self._push_undo(undo_label)
        _times, _values, label = self.retained.curves.pop(index)
        self.retained.tr_origins.pop(str(label), None)
        self.retained.recipes["tr"].pop(str(label), None)
        self.retained.tr_selected.discard(label)
        self.retained.tr_hidden.discard(label)
        self._drop_norm_scale("tr", label)
        self._journal("retain", operation,
                      "Removed retained kinetics %s" % label,
                      {"label": label})
        if self.data.dataset is not None:
            self.redraw_tr()

    def remove_last_retained_spectrum(self):
        if not self.retained.spectra:
            return
        self._remove_retained_spectrum_at(
            -1, "Remove Last Retained Spectrum", "remove_last_spectrum")

    def _remove_retained_spectrum_at(self, index, undo_label, operation):
        self._push_undo(undo_label)
        _wavelengths, _values, label = self.retained.spectra.pop(index)
        self.retained.bl_origins.pop(str(label), None)
        self.retained.recipes["bl"].pop(str(label), None)
        self.retained.bl_selected.discard(label)
        self.retained.bl_hidden.discard(label)
        self._drop_norm_scale("bl", label)
        self._sync_recorded_norm_factors("bl")
        self._journal("retain", operation,
                      "Removed retained spectrum %s" % label,
                      {"label": label})
        if self.data.dataset is not None:
            self.redraw_bl()

    def show_all_curves(self, _checked=False):
        """恢复当前曲线与所有隐藏的保留曲线（v1 show_all_curves）。"""
        self._push_undo("Show All Curves")
        self.view.show_current_tr = True
        self.view.show_current_bl = True
        self.retained.tr_hidden.clear()
        self.retained.bl_hidden.clear()
        if self.data.dataset is not None:
            self.redraw_tr()
            self.redraw_bl()

    def clear_retained_kinetics(self, _checked=False):
        count = len(self.retained.curves)
        self._push_undo("Clear Retained Kinetics")
        self.retained.curves = []
        self.retained.tr_origins = {}
        self.retained.recipes["tr"].clear()
        self.retained.tr_selected.clear()
        self.retained.tr_hidden.clear()
        if count:
            self._journal("retain", "clear_kinetics",
                          "Cleared %d retained kinetics" % count,
                          {"count": count})
        if self.data.dataset is not None:
            self.redraw_tr()

    def clear_retained_spectra(self, _checked=False):
        count = len(self.retained.spectra)
        self._push_undo("Clear Retained Spectra")
        for _wavelengths, _values, label in self.retained.spectra:
            self._drop_norm_scale("bl", label)
        self._sync_recorded_norm_factors("bl")
        self.retained.spectra = []
        self.retained.bl_origins = {}
        self.retained.recipes["bl"].clear()
        self.retained.bl_selected.clear()
        self.retained.bl_hidden.clear()
        if count:
            self._journal("retain", "clear_spectra",
                          "Cleared %d retained spectra" % count,
                          {"count": count})
        if self.data.dataset is not None:
            self.redraw_bl()

    # ------------------------------------------------------------------ #
    # 拖放：把 .csv/.ufs 拖进窗口即载入（b2-plan.md §1 行 1）
    # ------------------------------------------------------------------ #
    @staticmethod
    def _csv_paths_from_event(event):
        mime = event.mimeData()
        if not mime.hasUrls():
            return []
        paths = []
        for url in mime.urls():
            if not url.isLocalFile():
                continue
            path = url.toLocalFile()
            if str(path).lower().endswith((".csv", ".ufs")):
                paths.append(path)
        return paths

    def dragEnterEvent(self, event):
        if self._csv_paths_from_event(event):
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event):
        paths = self._csv_paths_from_event(event)
        if paths:
            self.load_paths(paths)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)

    # ================================================================== #
    # B3：流水线（b3-plan.md §2.1/§2.2、v1 ui/app.py:2395-3041）
    # ================================================================== #
    @property
    def pipeline(self):
        """流水线记录列表（state.pipeline.steps 的便捷入口）。"""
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
        self.state.pipeline.node_seq = dict(
            value or {"s": 0, "n": 0, "v": 0})

    @property
    def project_path(self):
        return self.state.pipeline.project_path

    @project_path.setter
    def project_path(self, value):
        self.state.pipeline.project_path = value

    # ---- 节点 id / 状态重置（v1 _new_node_id/_ensure_node_id/_seed/_reset）----
    def _new_node_id(self, prefix):
        """Allocate a stable id: sources s*, data steps n*, view steps v*."""
        return pipeline_helpers.new_node_id(prefix, self._node_seq, self._node_ids)

    def _ensure_node_id(self, dataset):
        """Give a dataset a source-node id (s*) once and return it."""
        return pipeline_helpers.ensure_node_id(
            dataset, self._node_seq, self._node_ids)

    def _seed_node_ids(self, ids):
        """Reserve ids read from a project file so new ones never collide."""
        pipeline_helpers.seed_node_ids(ids, self._node_seq, self._node_ids)

    def _reset_pipeline_state(self):
        """Clear pipeline records and node counters (v1 _reset_pipeline_state)."""
        self.pipeline = []
        self.kinetics_norm = normalization_mod.empty_state()
        self.spectrum_norm = normalization_mod.empty_state()
        self._node_ids = set()
        self._node_seq = {"s": 0, "n": 0, "v": 0}
        self._refresh_pipeline_panel()

    # ---- 记录（v1 _record_op/_record_view_op）----
    def _record_op(self, op, inputs, params, dataset, refresh=True):
        """Append one pipeline record for a data-changing operation."""
        inputs = list(inputs)
        record = pipeline_helpers.record_op(
            op, inputs, params, dataset, self._node_seq, self._node_ids)
        self.pipeline.append(record)
        # v3.4.8：记录写完后折叠分组可能变化（bgsub -> chirp 合成一行），
        # 重画一次右下列表（set_current 发生在记录之前，那时还看不到新记录）。
        if refresh:
            self._refresh_pipeline_panel()
            self._sync_file_list()
        # v3.7.0：每个数据步骤同时写入操作日志（参数与流水线记录逐字段一致）。
        try:
            step_targets = [
                {"kind": "node", "ref": item.node_id, "name": item.name}
                for item in inputs + [dataset]]
            verify = record.get("verify") or {}
            self._journal(
                "pipeline", str(op),
                "%s (%s)" % (PIPELINE_OP_LABELS.get(op, op),
                             record.get("id")),
                params=record.get("params") or {},
                targets=step_targets,
                refresh=refresh,
                detail="output: %s   sha256: %s" % (
                    getattr(dataset, "name", ""),
                    str(verify.get("sha256") or "")[:12]))
        except Exception:       # noqa: BLE001 - 日志失败不影响记录
            pass
        return record

    def _record_view_op(self, op, params, replace_existing=False, coalesce=True):
        """Log a view step (v1 语义：coalesce / replace_existing / 去重）。"""
        safe_params = json_safe(params)
        if self.pipeline:
            last = self.pipeline[-1]
            if last.get("op") == op and last.get("params") == safe_params:
                return last
            if coalesce and last.get("op") == op:
                last["params"] = safe_params
                self._refresh_pipeline_panel()
                return last
            if replace_existing:
                updated = pipeline_helpers.view_records_replace(
                    self.pipeline, op, params)
                if updated is not None:
                    self._refresh_pipeline_panel()
                    return updated
        record, _created = pipeline_helpers.record_view_op(
            op, params, self._node_seq, self._node_ids)
        self.pipeline.append(record)
        self._refresh_pipeline_panel()
        return record

    # ---- 撤销 / 重做（v3.4.7：pipeline / 保留曲线 / 归一化 / 视图步）----
    UNDO_LIMIT = 30

    def _reset_undo_history(self):
        """Drop undo/redo history (new project / open project / load datasets)."""
        self._undo_stack = []
        self._redo_stack = []
        self._sync_undo_actions()

    def _sync_undo_actions(self):
        """Undo/Redo 菜单项按栈深度启用/禁用。"""
        undo_action = getattr(self, "_undo_action", None)
        if undo_action is not None:
            undo_action.setEnabled(bool(getattr(self, "_undo_stack", None)))
        redo_action = getattr(self, "_redo_action", None)
        if redo_action is not None:
            redo_action.setEnabled(bool(getattr(self, "_redo_stack", None)))

    def _workspace_snapshot(self, label=""):
        """Undo 快照：pipeline / 文件列表 / 保留曲线 / 归一化 / 视图步状态。

        数据集只存引用（派生数据集本来就在 data.files 里，撤销/重做只是换回
        旧列表，不复制大数组）；pipeline 记录与归一化状态深拷贝；保留曲线数组
        保存副本，避免后续操作原地改到快照。
        """
        return {
            "label": str(label or ""),
            "files": list(self.data.files),
            "current": self.data.dataset,
            "pipeline": json.loads(json.dumps(json_safe(self.pipeline))),
            "node_ids": set(self._node_ids),
            "wl_idx": self.data.wl_idx,
            "t_idx": self.data.t_idx,
            "tr_dataset": self.data.tr_dataset,
            "tr_wl_idx": self.data.tr_wl_idx,
            "tr_t_idx": self.data.tr_t_idx,
            "retained_curves": [
                (np.array(x, dtype=float, copy=True),
                 np.array(y, dtype=float, copy=True), str(name))
                for x, y, name in self.retained.curves],
            "retained_spectra": [
                (np.array(x, dtype=float, copy=True),
                 np.array(y, dtype=float, copy=True), str(name))
                for x, y, name in self.retained.spectra],
            "tr_origins": dict(self.retained.tr_origins),
            "bl_origins": dict(self.retained.bl_origins),
            "curve_recipes": json_safe(self.retained.recipes),
            "tr_selected": set(self.retained.tr_selected),
            "tr_hidden": set(self.retained.tr_hidden),
            "bl_selected": set(self.retained.bl_selected),
            "bl_hidden": set(self.retained.bl_hidden),
            "kinetics_norm": normalization_mod.copy_state(self.kinetics_norm),
            "kinetics_fits": list(self.state.kinetics_fits),
            "global_kinetics_fits": list(self.state.global_kinetics_fits),
            "spectrum_norm": normalization_mod.copy_state(self.spectrum_norm),
            "chirp_kinetics_mode": self.chirp_kinetics_mode,
            "view": {
                "show_crosshair": bool(self.view.show_crosshair),
                "show_current_tr": bool(self.view.show_current_tr),
                "show_current_bl": bool(self.view.show_current_bl),
                "heatmap_mode": str(self.view.heatmap_mode),
            },
            "ranges": {
                "vmin": self.ranges.vmin,
                "vmax": self.ranges.vmax,
                "tr_xlim": self.ranges.tr_xlim,
                "tr_ylim": self.ranges.tr_ylim,
                "bl_xlim": self.ranges.bl_xlim,
                "bl_ylim": self.ranges.bl_ylim,
                "auto_lock_tr": bool(self.ranges.auto_lock_tr),
                "auto_lock_bl": bool(self.ranges.auto_lock_bl),
                "lock_all_tr": bool(self.ranges.lock_all_tr),
                "lock_all_bl": bool(self.ranges.lock_all_bl),
                "auto_x_tr": bool(self.ranges.auto_x_tr),
                "auto_x_bl": bool(self.ranges.auto_x_bl),
                "lock_all_x_tr": bool(self.ranges.lock_all_x_tr),
                "lock_all_x_bl": bool(self.ranges.lock_all_x_bl),
            },
        }

    def _restore_workspace(self, snapshot):
        """恢复一个 undo 快照（纯内存换回，不写盘、不重新解析源文件）。"""
        self._restoring_undo = True
        try:
            self.data.files = list(snapshot.get("files") or [])
            tr_dataset = snapshot.get("tr_dataset")
            self.data.tr_dataset = (
                tr_dataset if any(item is tr_dataset
                                  for item in self.data.files) else None)
            self.data.tr_wl_idx = snapshot.get("tr_wl_idx")
            self.data.tr_t_idx = snapshot.get("tr_t_idx")
            self.pipeline = json.loads(json.dumps(snapshot.get("pipeline") or []))
            # The operation journal survives undo, so its node ids stay reserved.
            self._seed_node_ids(snapshot.get("node_ids") or ())
            self.retained.curves = [
                (np.array(x, dtype=float, copy=True),
                 np.array(y, dtype=float, copy=True), str(name))
                for x, y, name in (snapshot.get("retained_curves") or [])]
            self.retained.spectra = [
                (np.array(x, dtype=float, copy=True),
                 np.array(y, dtype=float, copy=True), str(name))
                for x, y, name in (snapshot.get("retained_spectra") or [])]
            self.retained.tr_origins = dict(snapshot.get("tr_origins") or {})
            self.retained.bl_origins = dict(snapshot.get("bl_origins") or {})
            self.retained.recipes = json_safe(
                snapshot.get("curve_recipes") or {"tr": {}, "bl": {}})
            self.retained.tr_selected = set(snapshot.get("tr_selected") or ())
            self.retained.tr_hidden = set(snapshot.get("tr_hidden") or ())
            self.retained.bl_selected = set(snapshot.get("bl_selected") or ())
            self.retained.bl_hidden = set(snapshot.get("bl_hidden") or ())
            self.kinetics_norm = normalization_mod.copy_state(
                snapshot.get("kinetics_norm"))
            self.state.kinetics_fits = list(snapshot.get("kinetics_fits") or ())
            self.state.global_kinetics_fits = list(snapshot.get("global_kinetics_fits") or ())
            self.spectrum_norm = normalization_mod.copy_state(
                snapshot.get("spectrum_norm"))
            view = snapshot.get("view") or {}
            self.view.show_crosshair = bool(view.get("show_crosshair", False))
            self.view.show_current_tr = bool(view.get("show_current_tr", True))
            self.view.show_current_bl = bool(view.get("show_current_bl", True))
            self.view.heatmap_mode = str(
                view.get("heatmap_mode") or "common")
            self.chirp_kinetics_mode = str(
                snapshot.get("chirp_kinetics_mode") or "common")
            ranges = snapshot.get("ranges") or {}
            for name in ("vmin", "vmax", "tr_xlim", "tr_ylim",
                         "bl_xlim", "bl_ylim"):
                setattr(self.ranges, name, ranges.get(name))
            for name in ("auto_lock_tr", "auto_lock_bl", "lock_all_tr",
                         "lock_all_bl", "auto_x_tr", "auto_x_bl",
                         "lock_all_x_tr", "lock_all_x_bl"):
                setattr(self.ranges, name, bool(ranges.get(name, False)))
            dataset = snapshot.get("current")
            if dataset is not None and any(
                    item is dataset for item in self.data.files):
                self.data.dataset = dataset
            else:
                self.data.dataset = (self.data.files[-1]
                                     if self.data.files else None)
            wl_idx = snapshot.get("wl_idx")
            t_idx = snapshot.get("t_idx")
            if self.data.dataset is not None:
                n_wl = np.asarray(self.data.dataset.wavelengths, dtype=float).size
                n_t = np.asarray(self.data.dataset.times, dtype=float).size
                try:
                    wl_ok = 0 <= int(wl_idx) < n_wl
                except (TypeError, ValueError):
                    wl_ok = False
                try:
                    t_ok = 0 <= int(t_idx) < n_t
                except (TypeError, ValueError):
                    t_ok = False
                self.data.wl_idx = (int(wl_idx) if wl_ok
                                    else min(max(int(wl_idx or 0), 0),
                                             max(n_wl - 1, 0)))
                self.data.t_idx = (int(t_idx) if t_ok
                                   else min(max(int(t_idx or 0), 0),
                                            max(n_t - 1, 0)))
            else:
                self.data.wl_idx = None
                self.data.t_idx = None
            self._sync_file_list()
            self._sync_heatmap_actions()
            self._sync_toolbars()
            if self.data.dataset is not None:
                self._sync_sel_entries()
            self.redraw_all()
            self._sync_global_kinetics_fit()
            self._refresh_pipeline_panel()
            self._update_status()
        finally:
            self._restoring_undo = False

    def _push_undo(self, label):
        """在改变可撤销状态前压栈（操作被取消时不会走到这里）。"""
        if getattr(self, "_restoring_undo", False):
            return
        self._undo_stack.append(self._workspace_snapshot(label))
        if len(self._undo_stack) > self.UNDO_LIMIT:
            self._undo_stack.pop(0)
        self._redo_stack = []
        self._sync_undo_actions()

    def undo_workspace(self, _checked=False):
        """Ctrl+Z：回退最后一次可撤销操作。"""
        if not getattr(self, "_undo_stack", None):
            self.show_toast("Nothing to undo.")
            return None
        snapshot = self._undo_stack.pop()
        self._redo_stack.append(
            self._workspace_snapshot(snapshot.get("label", "")))
        if len(self._redo_stack) > self.UNDO_LIMIT:
            self._redo_stack.pop(0)
        self._restore_workspace(snapshot)
        self._sync_undo_actions()
        label = snapshot.get("label") or ""
        self._journal("undo", "undo", "Undo: %s" % (label or "operation"),
                      {"label": label})
        self.show_toast(("Undo: %s" % label) if label else "Undone.")
        return snapshot

    def redo_workspace(self, _checked=False):
        """Ctrl+Y：重做被撤销的操作。"""
        if not getattr(self, "_redo_stack", None):
            self.show_toast("Nothing to redo.")
            return None
        snapshot = self._redo_stack.pop()
        self._undo_stack.append(
            self._workspace_snapshot(snapshot.get("label", "")))
        if len(self._undo_stack) > self.UNDO_LIMIT:
            self._undo_stack.pop(0)
        self._restore_workspace(snapshot)
        self._sync_undo_actions()
        label = snapshot.get("label") or ""
        self._journal("undo", "redo", "Redo: %s" % (label or "operation"),
                      {"label": label})
        self.show_toast(("Redo: %s" % label) if label else "Redone.")
        return snapshot

    def _recorded_view_state(self):
        return pipeline_helpers.recorded_view_state(self.pipeline)

    def _kinetics_selection(self):
        dataset = self._tr_view_dataset()
        if dataset is None:
            return None
        return {"node": dataset.node_id, "wl_idx": self._tr_wl_index(),
                "t_idx": self._tr_t_index()}

    def _restore_kinetics_selection(self, selection):
        if not isinstance(selection, dict) or not selection.get("node"):
            return
        for dataset in self.data.files:
            if dataset.node_id == selection["node"]:
                self.data.tr_dataset = dataset
                self.data.tr_wl_idx = selection.get("wl_idx")
                self.data.tr_t_idx = selection.get("t_idx")
                break

    def _restore_recorded_view_state(self, spectrum_selection=None,
                                     kinetics_selection=None):
        """Restore the view records and the project's last spectrum selection."""
        self.spectrum_norm = normalization_mod.empty_state()
        if self.data.dataset is None:
            return
        spectrum_selection = (spectrum_selection
                              if isinstance(spectrum_selection, dict) else {})
        state = self._recorded_view_state()
        current_id = getattr(self.data.dataset, "node_id", None)
        for op, key, attribute in (("select_kinetics", "wavelength", "wl_idx"),
                                   ("select_spectrum", "time", "t_idx")):
            params = state.get(op) or {}
            axis = np.asarray(
                getattr(self.data.dataset,
                        "wavelengths" if op == "select_kinetics" else "times"),
                dtype=float)
            index = spectrum_selection.get(attribute)
            if isinstance(index, int) and 0 <= index < axis.size:
                setattr(self.data, attribute, index)
                self.view.show_crosshair = True
                continue
            index = None
            target = params.get("target")
            if target and current_id and target == current_id:
                recorded = params.get("index")
                if isinstance(recorded, int) and 0 <= recorded < axis.size:
                    index = recorded
            if index is None and params.get(key) is not None:
                index = int(np.argmin(np.abs(axis - float(params[key]))))
            if index is not None:
                setattr(self.data, attribute, index)
                self.view.show_crosshair = True
        self._pin_tr_view()
        self._restore_kinetics_selection(kinetics_selection)
        # v3.9.0：旧项目里的归一化记录只恢复「在选定时间点归一化」；
        # 已删除的 mode=max / 共享比例 / keep axis 一律忽略（清空状态）。
        self.kinetics_norm = normalization_mod.empty_state()
        params = state.get("normalize_kinetics")
        if params and params.get("mode") == normalization_mod.MODE_TIME:
            target = params.get("target")
            if (kinetics_selection or not target or not current_id
                    or target == current_id):
                factors = {}
                recorded = params.get("factors")
                if isinstance(recorded, dict):
                    for curve, value in recorded.items():
                        try:
                            factors[str(curve)] = float(value)
                        except (TypeError, ValueError):
                            continue
                if not factors:
                    curve = params.get("curve")
                    factor = params.get("factor")
                    if curve is not None and factor is not None:
                        try:
                            factors[str(curve)] = float(factor)
                        except (TypeError, ValueError):
                            pass
                coordinate = params.get("coordinate")
                if coordinate is not None and factors:
                    try:
                        reference = float(coordinate)
                        unit_scale = params.get("unit_scale")
                        unit_scale = (1.0 if unit_scale is None
                                      else float(unit_scale))
                        self.kinetics_norm = normalization_mod.make_time_state(
                            reference,
                            params.get("reference_label")
                            or "%.4g ps" % reference,
                            factors, unit_scale)
                    except (TypeError, ValueError):
                        self.kinetics_norm = normalization_mod.empty_state()
        params = state.get("normalize_spectrum")
        if (isinstance(params, dict) and params.get("coordinate_unit") == "nm"
                and params.get("mode") == normalization_mod.MODE_TIME
                and isinstance(params.get("factors"), dict)):
            restored = normalization_mod.copy_state({
                **params, "label": params.get("reference_label")})
            coordinate = restored["coordinate"]
            factors = {key: factor for key, factor in restored["factors"].items()
                       if np.isfinite(factor) and factor != 0.0}
            if coordinate is not None and np.isfinite(coordinate) and factors:
                restored["label"] = restored["label"] or "%.6g nm" % coordinate
                restored["factors"] = factors
                self.spectrum_norm = restored
        self._update_selection_views()

    def _apply_op_result(self, result):
        """Append a pipeline result to the file list and select it (v1 同）。"""
        dataset = dataset_from_op_result(result)
        self.data.files.append(dataset)
        if result.get("chirp_kinetics_mode"):
            self.chirp_kinetics_mode = result["chirp_kinetics_mode"]
        if result.get("heatmap_mode"):
            self.view.heatmap_mode = (
                "individual" if result["heatmap_mode"] == "individual"
                else "common")
            self._sync_heatmap_actions()
        self.set_current(len(self.data.files) - 1)
        self._sync_file_list()
        return dataset

    # ---- 摘要 / 后缀链 / 面板 ----
    def _pipeline_source_ids(self):
        return pipeline_helpers.source_ids(self.pipeline)

    def _pipeline_suffix_chain(self):
        return pipeline_helpers.suffix_chain(self.pipeline)

    def _pipeline_step_summary(self, step):
        return pipeline_helpers.step_summary(step)

    def show_pipeline_panel(self, tab=None):
        """Open (or focus) the Processing Pipeline panel（v1 同，非阻塞）。

        v3.7.0：tab="steps" / "batch" / "history" 可直接切到对应标签页。
        """
        from .panels.pipeline_panel import PipelinePanel

        if self._pipeline_dialog is None:
            self._pipeline_dialog = PipelinePanel(self)
        self._pipeline_dialog.refresh()
        if tab:
            try:
                self._pipeline_dialog.show_tab(tab)
            except Exception:       # noqa: BLE001 - old panel without tabs
                pass
        if tab == "chirp":
            self._pipeline_dialog.chirp_batch.seed_selected()
        self._pipeline_dialog.show()
        self._pipeline_dialog.raise_()
        self._pipeline_dialog.activateWindow()
        return self._pipeline_dialog

    def _refresh_pipeline_panel(self):
        panel = getattr(self, "_pipeline_dialog", None)
        if panel is not None:
            try:
                panel.refresh()
            except RuntimeError:      # 面板已随窗口销毁
                self._pipeline_dialog = None

    def _apply_pipeline_display_modes(self):
        """Restore the chirp display modes of the last recorded chirp step."""
        modes = pipeline_helpers.display_modes(self.pipeline)
        self.chirp_kinetics_mode = modes["chirp_kinetics_mode"]
        self.view.heatmap_mode = modes["heatmap_mode"]
        self._sync_heatmap_actions()

    # ---- 重放（v1 replay_pipeline）----
    def replay_pipeline(self, silent=False, keep_view=False):
        """Rebuild every derived dataset from the source CSVs + the record."""
        sources = [item for item in self.data.files
                   if not getattr(item, "is_derived", False)]
        if not self.pipeline:
            self._rebuild_retained_curves()
            if not keep_view:
                self.kinetics_norm = normalization_mod.empty_state()
                self.spectrum_norm = normalization_mod.empty_state()
            self.data.files = sources
            if self.data.files:
                if not keep_view or self.data.dataset not in sources:
                    self.set_current(len(self.data.files) - 1)
                else:
                    self._sync_file_list()
                    self.redraw_all()
            else:
                self.data.dataset = None
                self._sync_file_list()
                self.redraw_all()
            self._refresh_pipeline_panel()
            if not silent:
                QtWidgets.QMessageBox.information(
                    self, "Pipeline",
                    "There is no recorded pipeline to replay.")
            return None
        current_id = getattr(self.data.dataset, "node_id", None)
        selection = (self.data.wl_idx, self.data.t_idx)
        kinetics_selection = self._kinetics_selection() if keep_view else None
        display_modes = (self.chirp_kinetics_mode, self.view.heatmap_mode)
        node_map = {}
        for item in sources:
            node_map[self._ensure_node_id(item)] = item
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            created, report = apply_pipeline_steps(
                node_map, self.pipeline, skip_missing=keep_view)
        except Exception as exc:      # noqa: BLE001 - 重放失败对用户可见
            if silent:
                raise
            QtWidgets.QMessageBox.critical(
                self, "Pipeline", "Replay failed:\n%s" % exc)
            return None
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        self.data.files = sources + created
        unavailable = self._rebuild_retained_curves()
        self._apply_pipeline_display_modes()
        index = len(self.data.files) - 1
        if keep_view:
            index = next((i for i, item in enumerate(self.data.files)
                          if item.node_id == current_id), index)
        self.set_current(index)
        if (keep_view and self.data.dataset is not None
                and self.data.dataset.node_id == current_id):
            self.data.wl_idx, self.data.t_idx = selection
            self._restore_kinetics_selection(kinetics_selection)
            self.chirp_kinetics_mode, self.view.heatmap_mode = display_modes
            self._sync_heatmap_actions()
            self._update_selection_views()
        else:
            self._restore_recorded_view_state()
        self._sync_file_list()
        self.redraw_all()
        self._refresh_pipeline_panel()
        if not silent:
            self._show_pipeline_report(report)
            if unavailable:
                self.show_toast(
                    "%d retained curve(s) kept from saved values; their "
                    "recorded input is unavailable." % len(unavailable))
        return report

    def _show_pipeline_report(self, report, title="Pipeline Replay"):
        """Show the replay fingerprint report（v1 同口径的 Qt 版）。"""
        exact = sum(1 for item in report if item["status"] == "exact")
        close = sum(1 for item in report if item["status"] == "close")
        changed = [item for item in report
                   if item["status"] in ("differs", "shape-differs")]
        unknown = sum(1 for item in report
                      if item["status"] in ("no-record", "unchecked"))
        missing = sum(1 for item in report if item["status"] == "missing-input")
        lines = ["Replayed %d step(s)." % (len(report) - missing),
                 "Bit-identical: %d    numerically close: %d    changed: %d"
                 % (exact, close, len(changed))]
        if unknown:
            lines.append("Without a stored fingerprint: %d" % unknown)
        if missing:
            lines.append("Skipped because an input is missing: %d" % missing)
        if changed:
            lines.append("")
            lines.append("Steps whose result differs from the recording:")
            for item in changed:
                lines.append("  - %s (%s): %s" % (
                    item["id"],
                    PIPELINE_OP_LABELS.get(item["op"], item["op"]),
                    item["status"]))
        lines.append("")
        lines.append("'close' means identical within 1e-9 relative tolerance; "
                     "'changed' means the input data or an algorithm differs "
                     "from the recording.")
        dialog = QtWidgets.QDialog(self)
        dialog.setObjectName("pipeline_report_dialog")
        dialog.setWindowTitle(title)
        layout = QtWidgets.QVBoxLayout(dialog)
        text = QtWidgets.QPlainTextEdit("\n".join(lines), dialog)
        text.setObjectName("pipeline_report_text")
        text.setReadOnly(True)
        layout.addWidget(text, 1)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Close, dialog)
        buttons.rejected.connect(dialog.close)
        layout.addWidget(buttons)
        dialog.resize(760, 480)
        dialog.show()
        return dialog

    def _remove_selected_pipeline_step(self, confirm=True):
        """Remove the selected step and its dependents, then replay (v1 同）。"""
        panel = getattr(self, "_pipeline_dialog", None)
        index = panel.selected_index() if panel is not None else None
        if index is None or not (0 <= index < len(self.pipeline)):
            if confirm:
                QtWidgets.QMessageBox.information(
                    self, "Pipeline", "Select a step to remove.")
            return
        target = self.pipeline[index]
        doomed = {target.get("id")}
        changed = True
        while changed:
            changed = False
            for step in self.pipeline:
                if step.get("id") in doomed:
                    continue
                if any(node in doomed for node in (step.get("inputs") or [])):
                    doomed.add(step.get("id"))
                    changed = True
        dependents = [step for step in self.pipeline
                      if step.get("id") in doomed and step is not target]
        if dependents and confirm:
            if QtWidgets.QMessageBox.question(
                    self, "Pipeline",
                    "Removing this step also removes %d dependent step(s). "
                    "Continue?" % len(dependents)) != \
                    QtWidgets.QMessageBox.Yes:
                return
        self._push_undo("Remove Pipeline Step")
        removed_ids = sorted(str(value) for value in doomed)
        self.pipeline = [step for step in self.pipeline
                         if step.get("id") not in doomed]
        self.replay_pipeline(silent=True)
        self._journal("pipeline", "remove_step",
                      "Removed pipeline step %s" % target.get("id"),
                      {"removed": removed_ids,
                       "remaining": len(self.pipeline)},
                      targets=[{"kind": "node", "ref": str(target.get("id")),
                                "name": str(target.get("id"))}])

    def clear_pipeline(self, confirm=True):
        """Clear the record and rebuild sources only (v1 clear_pipeline）。"""
        if not self.pipeline:
            return
        if confirm and QtWidgets.QMessageBox.question(
                self, "Clear Pipeline",
                "Clear all processing steps and remove derived datasets from "
                "the workspace? Source files and operation history are kept. "
                "You can undo this change.") != \
                QtWidgets.QMessageBox.Yes:
            return
        removed_count = len(self.pipeline)
        self._push_undo("Clear Pipeline")
        self.pipeline = []
        self.replay_pipeline(silent=True)
        self._refresh_pipeline_panel()
        self._journal("pipeline", "clear_pipeline",
                      "Cleared %d recorded step(s)" % removed_count,
                      {"removed": removed_count})

    # ---- 批处理（v1 batch_apply_pipeline/_group_paths/_run_batch）----
    def batch_apply_pipeline(self, paths=None):
        """Apply the recorded pipeline to a freshly selected set of CSVs."""
        if not self.pipeline:
            QtWidgets.QMessageBox.information(
                self, "Batch Pipeline", "There is no recorded pipeline yet.")
            return None
        source_ids = self._pipeline_source_ids()
        if not source_ids:
            QtWidgets.QMessageBox.information(
                self, "Batch Pipeline",
                "The pipeline does not reference any source CSV file.")
            return None
        if paths is None:
            paths, _selected = QtWidgets.QFileDialog.getOpenFileNames(
                self, "Select New Data Files for the Pipeline", "",
                "Data files (*.csv *.ufs);;CSV files (*.csv);;"
                "UFS files (*.ufs);;All files (*.*)")
        if not paths:
            return None
        return self._open_batch_dialog(list(paths), source_ids)

    def _open_batch_dialog(self, paths, source_ids):
        from .dialogs import batch as batch_dialog

        self._batch_dialog = batch_dialog.open_batch(
            self, paths=paths, source_ids=source_ids)
        return self._batch_dialog

    @staticmethod
    def _group_paths(paths, source_count, group_mode):
        return pipeline_helpers.group_paths(paths, source_count, group_mode)

    def _run_pipeline_group(self, group, source_ids, outdir,
                            time_tolerance=TIME_AXIS_TOLERANCE_PS,
                            resample=False):
        node_map = {}
        for node_id, path in zip(source_ids, group):
            node_map[node_id] = Dataset(path)
        created, _report = apply_pipeline_steps(
            node_map, self.pipeline, check=False,
            param_overrides={"*": {"time_tolerance": time_tolerance,
                                   "resample": "linear" if resample else "off"}})
        if not created:
            raise ValueError("the pipeline produced no output")
        stem = os.path.splitext(os.path.basename(group[0]))[0]
        target = os.path.join(
            outdir, "%s%s.csv" % (stem, self._pipeline_suffix_chain()))
        ensure_not_source_file(target, group)
        write_dataset_csv(target, created[-1])
        return target

    def _run_batch(self, paths, source_ids, group_mode, outdir,
                   time_tolerance=TIME_AXIS_TOLERANCE_PS, resample=False,
                   progress=None):
        """Run the recorded pipeline over all selected files (v1 _run_batch）。"""
        groups, notes = pipeline_helpers.group_paths(
            paths, len(source_ids), group_mode)
        if not groups:
            return {"written": [], "failed": [],
                    "notes": ["Nothing to run."], "outdir": outdir}
        written, failed = [], []
        total = len(groups)
        for index, group in enumerate(groups, 1):
            if progress is not None:
                try:
                    progress(index, total, os.path.basename(group[0]))
                except Exception:       # noqa: BLE001 - 进度回调不影响批处理
                    pass
            try:
                written.append(self._run_pipeline_group(
                    group, source_ids, outdir, time_tolerance, resample))
            except Exception as exc:   # noqa: BLE001 - 单组失败继续下一组
                failed.append("%s: %s" % (os.path.basename(group[0]), exc))
        result = {"written": written, "failed": failed, "notes": notes,
                  "outdir": outdir}
        self._journal(
            "batch", "run_batch_grouped",
            "Batch (%s grouping): %d written" % (group_mode, len(written)),
            {"group_mode": group_mode, "groups": len(groups),
             "written": len(written), "failed": len(failed),
             "outdir": outdir, "resample": bool(resample),
             "time_tolerance": time_tolerance},
            targets=self._file_targets(written),
            status="ok" if not failed else "skipped",
            detail="; ".join(failed[:3]))
        return result

    @staticmethod
    def _batch_summary_lines(result, resample):
        return pipeline_helpers.batch_summary_lines(result, resample)

    # ---- 合并 / 平均（v1 _combine_multiple_datasets/average_*）----
    def _pick_csv_files(self, title):
        paths, _selected = QtWidgets.QFileDialog.getOpenFileNames(
            self, title, "",
            "Data files (*.csv *.ufs);;CSV files (*.csv);;"
            "UFS files (*.ufs);;All files (*.*)")
        return list(paths or ())

    def average_multiple_datasets(self):
        return self._combine_from_dialog(
            "average", "Average Multiple Data", "Select CSV Files to Average",
            "Averaged", "")

    def sum_multiple_datasets(self):
        return self._combine_from_dialog(
            "sum", "Sum Multiple Data", "Select CSV Files to Sum",
            "Summed", "Every value is the sum of the selected files.")

    def subtract_multiple_datasets(self):
        return self._combine_from_dialog(
            "subtract", "Subtract Multiple Data",
            "Select CSV Files to Subtract", "Subtracted",
            "Every value is the first file minus the sum of the others.")

    def _combine_from_dialog(self, op, title, dialog_title, verb, note):
        paths = self._pick_csv_files(dialog_title)
        if not paths:
            return None
        if len(paths) < 2:
            QtWidgets.QMessageBox.information(
                self, title, "Select at least two data files (CSV/UFS).")
            return None
        return self._combine_datasets(op, paths, title=title, verb=verb,
                                      note=note)

    @staticmethod
    def _time_mismatch_summary(items, ref_t, ref_wl):
        """Worst deviation summary when only the time axis differs (v1 同）。"""
        reference = items[0]
        worst = 0.0
        names = []
        for item in items[1:]:
            grid = check_grid(item, reference, ref_t, ref_wl, 0.0)
            if grid is None:
                continue
            if grid["kind"] != "time":
                return None
            worst = max(worst, float(grid.get("deviation") or 0.0))
            names.append(item.name)
        if not names:
            return None
        return worst, names

    def _combine_datasets(self, op, paths, title="", verb="Combined",
                          note="", allow_interpolation=True,
                          force_resample=False):
        """Combine several CSVs into one derived dataset (v1 数值/记录口径）。

        force_resample=True 供程序化测试直接走「时间轴线性插值」分支，不弹确认框。
        """
        title = title or op.title()
        try:
            items = [Dataset(path) for path in paths]
        except Exception as exc:      # noqa: BLE001 - 载入失败给出可读错误
            if allow_interpolation:
                QtWidgets.QMessageBox.critical(self, title, str(exc))
                return None
            raise
        reference = items[0]
        ref_t = np.asarray(reference.times, dtype=float).ravel()
        ref_wl = np.asarray(reference.wavelengths, dtype=float).ravel()
        params = {"time_tolerance": TIME_AXIS_TOLERANCE_PS}
        if force_resample:
            params["resample"] = "linear"
        try:
            result = run_pipeline_op(op, items, params)
        except ValueError as exc:
            mismatch = None
            if allow_interpolation:
                mismatch = self._time_mismatch_summary(items, ref_t, ref_wl)
            if mismatch is None:
                if allow_interpolation:
                    QtWidgets.QMessageBox.critical(self, title, str(exc))
                    return None
                raise
            worst, names = mismatch
            if QtWidgets.QMessageBox.question(
                    self, title,
                    "The time axes do not match:\n\n"
                    "Largest difference from '%s': %.6g ps (tolerance %g ps) "
                    "in %d file(s).\n\n"
                    "Interpolate the time axis of every file onto the time "
                    "axis of '%s' with linear interpolation and continue?"
                    % (reference.name, worst, TIME_AXIS_TOLERANCE_PS,
                       len(names), reference.name)) != \
                    QtWidgets.QMessageBox.Yes:
                return None
            params["resample"] = "linear"
            try:
                result = run_pipeline_op(op, items, params)
            except Exception as retry_error:   # noqa: BLE001
                if allow_interpolation:
                    QtWidgets.QMessageBox.critical(
                        self, title, str(retry_error))
                    return None
                raise
        self._push_undo(title)
        known = {}
        for item in self.data.files:
            path = getattr(item, "path", None)
            if path and not getattr(item, "is_derived", False):
                known[os.path.abspath(path)] = item
        inputs = []
        for item in items:
            key = os.path.abspath(item.path)
            existing = known.get(key)
            if existing is None:
                self._ensure_node_id(item)
                self.data.files.append(item)
                known[key] = item
                existing = item
            inputs.append(existing)
        combined = self._apply_op_result(result)
        self._record_op(op, inputs, params, combined)
        self._sync_file_list()
        resampled = result.get("resampled") or []
        summary = ("%s %d files.  Axes were taken from the first file "
                   "(time-axis tolerance %g ps)."
                   % (verb, len(items), TIME_AXIS_TOLERANCE_PS))
        if resampled:
            summary += "  Interpolated %d file(s)." % len(resampled)
        if note:
            summary += "  " + note
        self.show_toast(summary, duration=4200)
        return combined

    def average_kinetics(self):
        """按输入的波长范围，对范围内波长求平均得到动力学（v1 同）。"""
        if self.data.dataset is None:
            return None
        wl = np.asarray(self.data.dataset.wavelengths, dtype=float)
        result = self._ask_range(
            "Average Kinetics: Wavelength Range (nm)", wl.min(), wl.max())
        if result is None:
            return None
        return self.average_kinetics_range(result[0], result[1])

    def average_kinetics_range(self, lo, hi):
        """程序化平均波长动力学（冒烟/对话框内部用；v1 average_kinetics 主体）。"""
        if self.data.dataset is None:
            return None
        dataset = self.data.dataset
        try:
            product = averages_core.average_dataset_kinetics(dataset, lo, hi)
        except ValueError as exc:
            self.show_toast(str(exc))
            return None
        label = self._unique_retained_label("tr", product["label"], dataset)
        self._push_undo("Average Wavelength Kinetics")
        self.retained.curves.append(
            (product["x"].copy(), product["y"].copy(), label))
        self.retained.tr_origins[label] = self._dataset_source_tip(dataset)
        recipe = {"profile": "tr", "target": self._ensure_node_id(dataset),
                  "range": [float(lo), float(hi)]}
        self.retained.recipes["tr"][label] = recipe
        self._record_view_op("select_kinetics", {
            "wavelength_min": float(lo), "wavelength_max": float(hi),
            "points": int(product["points"]), "curve": label,
            "source": "averaged",
            "target": getattr(dataset, "node_id", None),
        }, coalesce=False)
        self._journal("average", "average_kinetics",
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
        self.redraw_tr()
        return label

    def average_spectrum(self):
        """按输入的时间范围，对范围内时间求平均得到光谱（v1 同）。"""
        if self.data.dataset is None:
            return None
        times = np.asarray(self.data.dataset.times, dtype=float)
        result = self._ask_range(
            "Average Spectrum: Time Range (ps)", times.min(), times.max())
        if result is None:
            return None
        return self.average_spectrum_range(result[0], result[1])

    def average_spectrum_range(self, lo, hi):
        """程序化平均时间光谱（冒烟/对话框内部用；v1 average_spectrum 主体）。"""
        if self.data.dataset is None:
            return None
        dataset = self.data.dataset
        try:
            product = averages_core.average_dataset_spectrum(dataset, lo, hi)
        except ValueError as exc:
            self.show_toast(str(exc))
            return None
        label = self._unique_retained_label("bl", product["label"], dataset)
        self._push_undo("Average Time Spectrum")
        self.retained.spectra.append(
            (product["x"].copy(), product["y"].copy(), label))
        self.retained.bl_origins[label] = self._dataset_source_tip(dataset)
        recipe = {"profile": "bl", "target": self._ensure_node_id(dataset),
                  "range": [float(lo), float(hi)]}
        self.retained.recipes["bl"][label] = recipe
        self._record_view_op("select_spectrum", {
            "time_min": float(lo), "time_max": float(hi),
            "points": int(product["points"]), "curve": label,
            "source": "averaged",
            "target": getattr(dataset, "node_id", None),
        }, coalesce=False)
        self._journal("average", "average_spectrum",
                      "Average spectrum %s" % label,
                      {"time_min": float(lo), "time_max": float(hi),
                       "points": int(product["points"]), "curve": label,
                        "extraction": recipe,
                       "target": getattr(dataset, "node_id", None)},
                      targets=[{"kind": "dataset",
                                "ref": str(getattr(dataset, "node_id", "") or ""),
                                "name": dataset.name}])
        self.redraw_bl()
        return label

    # ================================================================== #
    # B3：对话框共用 helpers（b3-plan §2.2；dialog-dev 只调用）
    # ================================================================== #
    @property
    def unit_scale(self):
        """v1 平铺属性 app.unit_scale 的只读别名（对话框按此读取）。"""
        return self.view.unit_scale

    @unit_scale.setter
    def unit_scale(self, value):
        self.view.unit_scale = float(value)

    def _sync_dialog_color_attrs(self):
        """把当前主题色同步到 v1 对话框读取的 COLOR_* 实例属性。"""
        from . import theme as theme_mod

        palette = theme_mod.PALETTES[self.theme_mode]
        self.COLOR_APP_BG = palette["APP_BG"]
        self.COLOR_PANEL_BG = palette["PANEL_BG"]
        self.COLOR_PLOT_BG = palette["PLOT_BG"]
        self.COLOR_BORDER = palette["BORDER"]
        self.COLOR_TEXT = palette["TEXT"]
        self.COLOR_MUTED = palette["MUTED"]
        self.COLOR_ACCENT = palette["ACCENT"]
        self.COLOR_LOCK_ACTIVE = palette["LOCK_ACTIVE"]
        self.COLOR_FIELD_BG = palette["FIELD_BG"]
        self.COLOR_FIELD_ALT = palette["FIELD_ALT"]
        self.COLOR_TR_CUR = palette["TR_CUR"]
        self.COLOR_BL_CUR = palette["BL_CUR"]
        self.COLOR_MARKER = palette["MARKER"]
        self.COLOR_RETAINED = palette["RETAINED"]

    def show_toast(self, text, duration=2500):
        """轻提示：B3 Qt 版用状态栏左栏显示（v1 Toast → 状态栏，非阻塞）。"""
        self._toast_text = str(text)
        self._update_status(str(text))
        return None

    def _signal_ylabel(self):
        """信号单位标签：mOD / ΔA（v1 _signal_ylabel）。"""
        return signal_label(self.view.unit_scale)

    def _get_cmap(self):
        """matplotlib 色图（函数内 import：ui_qt 模块级不拉 matplotlib）。"""
        import matplotlib

        cmap = matplotlib.colormaps.get_cmap(self.view.cmap_name).copy()
        cmap.set_bad("none")
        return cmap

    def _style_preview_axes(self, ax, title=None):
        """对话框预览用的 matplotlib 轴样式（v1 _style_axes 的 Qt 主题版）。"""
        spec = self._plot_spec()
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

    def _style_axes(self, ax, title=None):
        """v1 名称别名（对话框移植时可能引用 _style_axes）。"""
        return self._style_preview_axes(ax, title)

    def _ask_range(self, title, lo, hi=None):
        """Ask for a numeric (min, max) pair; return it, or None on cancel.

        v1 的 BaseDialog 双输入框在 Qt 版用 _RangeDialog（两个 QDoubleSpinBox）；
        (title, (lo, hi)) 的调用形式也兼容。
        """
        if hi is None and hasattr(lo, "__len__") and len(lo) == 2:
            lo, hi = float(lo[0]), float(lo[1])
        dialog = _RangeDialog(self, title, float(lo), float(hi))
        self._polish_dialog(dialog)
        if dialog.exec() != QtWidgets.QDialog.Accepted:
            return None
        return (dialog.low_value(), dialog.high_value())

    # ---- 对话框懒加载入口（避免循环导入；dialog-dev 提供实现）----
    def _open_qt_dialog(self, module_name, function_name, *args, **kwargs):
        from importlib import import_module

        module = import_module("ta_analyzer.ui_qt.dialogs." + module_name)
        dialog = getattr(module, function_name)(self, *args, **kwargs)
        self._polish_dialog(dialog)
        # dialog-dev 的 open_* 约定返回 QDialog（非阻塞）；若实现方还没 show，
        # 这里兜底显示一次（已可见时 show() 是 no-op）。
        if isinstance(dialog, QtWidgets.QDialog) and not dialog.isVisible():
            dialog.show()
        return dialog

    def _polish_dialog(self, dialog):
        """v3.2.0：对话框打开前统一视觉态（主按钮强调色 / 手型光标）。

        DialogBase 也会给 primary 按钮打属性；这里覆盖 _RangeDialog 等直接
        构造的 QDialog，并保证 QSS 属性在 show 前完成 polish。
        """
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
        except Exception:       # noqa: BLE001 - 视觉辅助不得阻断对话框
            pass

    def _require_dataset(self, title):
        """对话框入口守卫：没有数据时状态栏提示并返回 None（不弹阻塞框）。"""
        if self.data.dataset is None:
            self.show_toast("%s: open a CSV file first." % title)
            return False
        return True

    def open_background_dialog(self, on_applied=None):
        if not self._require_dataset("Background Correction"):
            return None
        return self._open_qt_dialog("background", "open_background", on_applied)

    def open_smooth_dialog(self, profile=None):
        if not self._require_dataset("Smooth Data"):
            return None
        return self._open_qt_dialog("smooth", "open_smooth", profile=profile)

    def open_t0_dialog(self):
        if not self._require_dataset("Time Zero Correction"):
            return None
        return self._open_qt_dialog("t0", "open_t0")

    def open_chirp_dialog(self):
        if not self._require_dataset("Chirp Correction (T0)"):
            return None
        self._chirp_main_view_snapshot = self._capture_chirp_main_view()
        return self._open_qt_dialog("chirp", "open_chirp")

    def open_manual_fit_dialog(self):
        if not self._require_dataset("Manual Chirp Fit (T0)"):
            return None
        return self._open_qt_dialog("manual_fit", "open_manual_fit")

    def open_scaled_difference(self, datasets=None):
        """Choose two opened datasets and show the scaled-difference dialog.

        datasets=None lists the currently opened datasets (including derived
        ones) and asks the user to pick A and B; tests / the packaged smoke
        hook pass the two datasets directly.
        """
        from .dialogs import difference as difference_dialog

        if datasets is None:
            opened = list(self.data.files)
            if len(opened) < 2:
                QtWidgets.QMessageBox.information(
                    self, "Scaled Difference",
                    "Open at least two datasets first.")
                return None
            selection = difference_dialog.DifferenceSelectDialog(
                self, self, opened)
            if selection.exec() != QtWidgets.QDialog.Accepted:
                return None
            datasets = selection.selected_datasets()
            if datasets is None:
                return None
        datasets = list(datasets)
        if len(datasets) != 2:
            QtWidgets.QMessageBox.information(
                self, "Scaled Difference",
                "Select exactly two opened datasets.")
            return None
        return difference_dialog.open_difference(
            self, datasets[0], datasets[1])

    def _add_scaled_difference(self, inputs, params, result):
        """Add the displayed matrix and record it when its inputs can replay."""
        if any(source not in self.data.files for source in inputs):
            raise ValueError("The input datasets are no longer open in this "
                             "project. Reopen Scaled Difference to select them.")
        replayable = {item.node_id for item in self.data.files
                      if not item.is_derived and item.path and item.node_id}
        for step in self.pipeline:
            node = step.get("id")
            if (node and step.get("op") not in VIEW_OPS
                    and replayable.issuperset(step.get("inputs") or ())):
                replayable.add(node)
        record = all(item.node_id in replayable for item in inputs)

        self._push_undo("Add Scaled Difference")
        dataset = self._apply_op_result(result)
        if record:
            self._record_op(result["op"], inputs, params, dataset)
        else:
            # Legacy batch outputs without recorded steps live in the workspace.
            dataset.node_id = self._new_node_id("n")
        return record

    def _open_manual_fit_window(self, host_win=None, host_fit_state=None,
                                host_refresh=None):
        """v1 名称别名（dialog-contracts 中 manual fit 的调用名）。"""
        return self.open_manual_fit_dialog()

    # ---- chirp 数学包装（v1 7036-7137；对话框只调用这些）----
    def chirp_t0(self, wavelengths, a, b, c, wl_bounds=None):
        if wl_bounds is None:
            wl_bounds = getattr(self, "_chirp_wl_bounds", None)
        return chirp_t0_curve(wavelengths, a, b, c, wl_bounds)

    def apply_chirp_correction(self, wavelengths, times, data, a, b, c):
        return chirp_correct_common(
            wavelengths, times, data, a, b, c,
            getattr(self, "_chirp_wl_bounds", None))

    def apply_chirp_correction_high_order(self, wavelengths, times, data,
                                          a, b, c, start=-2.0, stop=10.0,
                                          extra_points=60):
        return chirp_correct_high_order(
            wavelengths, times, data, a, b, c, start=start, stop=stop,
            extra_points=extra_points,
            wl_bounds=getattr(self, "_chirp_wl_bounds", None))

    def _chirp_step_params(self, fit_state, output_mode, heatmap_label):
        """Collect everything needed to reproduce one chirp correction (v1 同）。"""
        if fit_state.get("manual_mode"):
            method = "manual"
        elif fit_state.get("method") == "Noise Jump Fit":
            method = "noise_jump"
        else:
            method = "half_peak"
        manual_points = [list(point)
                         for point in (fit_state.get("manual_pts") or [])]
        bounds = getattr(self, "_chirp_wl_bounds", None)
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

    @staticmethod
    def _uniformly_reduce_chirp_points(points, min_points=3):
        """Return an evenly spaced half-size wavelength subset (v1 同）。"""
        ordered = sorted((tuple(point) for point in points),
                         key=lambda point: point[0])
        count = len(ordered)
        minimum = max(1, int(min_points))
        if count <= minimum:
            return ordered
        target = max(minimum, (count + 1) // 2)
        indices = np.floor(np.linspace(0, count - 1, target) + 0.5).astype(int)
        return [ordered[int(index)] for index in indices]

    def _capture_chirp_main_view(self):
        """Snapshot the currently displayed main-window ranges for Chirp."""
        if self.data.dataset is None:
            return None
        dataset = self.data.dataset
        times = np.asarray(dataset.times, dtype=float)
        return {
            "vmin": self.ranges.vmin,
            "vmax": self.ranges.vmax,
            "bl_xlim": tuple(self._bl_xlim()),
            "tr_xlim": (tuple(self.ranges.tr_xlim)
                        if self.ranges.tr_xlim is not None
                        else (float(times.min()), float(times.max()))),
            "tr_ylim": self.ranges.tr_ylim,
            "bl_ylim": self.ranges.bl_ylim,
        }

    def _restore_chirp_main_view(self, view):
        """Restore the main-window snapshot (v1 同；B2 无范围输入框）。"""
        if not view or self.data.dataset is None:
            return
        self.ranges.vmin = view.get("vmin")
        self.ranges.vmax = view.get("vmax")
        self.ranges.bl_xlim = view.get("bl_xlim")
        self.ranges.tr_xlim = view.get("tr_xlim")
        self.ranges.tr_ylim = view.get("tr_ylim")
        self.ranges.bl_ylim = view.get("bl_ylim")
        self.redraw_all()


    # ================================================================== #
    # B4：导出（CSV / PNG / PPTX / Origin）与项目 .tas（b4-plan §2.2/§2.3）
    # ================================================================== #
    # ---- 通用：文件名 / 文件对话框（与 v1 filedialog 参数逐字一致）----
    def _default_dataset_stem(self):
        if self.data.dataset is None:
            return "TA_export"
        return os.path.splitext(self.data.dataset.name)[0]

    def _ask_save_path(self, title, default_name, filters, default_suffix):
        path, _selected = QtWidgets.QFileDialog.getSaveFileName(
            self, title, default_name, filters)
        if not path:
            return None
        if default_suffix and not os.path.splitext(path)[1]:
            path += default_suffix
        return path

    def _ask_open_path(self, title, filters):
        path, _selected = QtWidgets.QFileDialog.getOpenFileName(
            self, title, "", filters)
        return path or None

    # ---- 数据选择记录（v1 _record_data_selection；导出/保留会写进日志）----
    def _record_data_selection(self, which, source, curve_label=None):
        """Log the wavelength/time of data the user explicitly picked/exported.

        v3.7.3：动力学（tr）用右上独立视图绑定的数据集/波长记录；光谱（bl）
        仍用右下角当前数据集。
        """
        if self.data.dataset is None:
            return None
        self.view.show_crosshair = True
        if which == "tr":
            dataset = self._tr_view_dataset()
            wl_idx = self._tr_wl_index()
            if dataset is None or wl_idx is None:
                return None
            target = getattr(dataset, "node_id", None)
            wavelengths = np.asarray(dataset.wavelengths, dtype=float)
            if not (0 <= int(wl_idx) < wavelengths.size):
                return None
            params = {
                "wavelength": float(wavelengths[int(wl_idx)]),
                "index": int(wl_idx),
            }
            op = "select_kinetics"
        else:
            target = getattr(self.data.dataset, "node_id", None)
            times = np.asarray(self.data.dataset.times, dtype=float)
            if not (0 <= int(self.data.t_idx) < times.size):
                return None
            params = {
                "time": float(self._current_crosshair_time()),
                "index": int(self.data.t_idx),
            }
            kinetics_times = self._current_tr_times()
            if (0 <= int(self.data.t_idx) < kinetics_times.size):
                individual_time = float(kinetics_times[int(self.data.t_idx)])
                if abs(individual_time - params["time"]) > 1e-9:
                    params["kinetics_time"] = individual_time
            op = "select_spectrum"
        params["source"] = str(source)
        params["target"] = target
        if curve_label:
            params["curve"] = str(curve_label)
        record = self._record_view_op(op, params, coalesce=False)
        if str(source) != "retained":
            name = ("Selected kinetics" if which == "tr"
                    else "Selected spectrum")
            self._journal("view", op, name, params=params,
                          targets=[{"kind": "dataset",
                                    "ref": str(target or ""),
                                    "name": getattr(self.data.dataset,
                                                    "name", "")}])
        return record

    # ---- 操作日志（v1 _operation_log_text / _write_operation_log / _toast_saved）----
    def _operation_log_text(self, output_path=None):
        """Human-readable record of everything that was done to the data."""
        table = L.get(self.lang) or L["EN"]
        lines = [table["log_title"], "=" * 40, ""]
        lines.append("%s: %s" % (table["log_time"],
                                 datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
        if output_path:
            lines.append("%s: %s" % (table["log_output"],
                                     os.path.abspath(output_path)))
        lines.append("")
        lines.append(table["log_sources"])
        sources = [item for item in self.data.files
                   if not getattr(item, "is_derived", False)]
        if not sources:
            lines.append("  " + table["log_none"])
        for index, item in enumerate(sources, 1):
            lines.append("  [%d] %s" % (index, item.name))
            path = getattr(item, "path", None)
            if not path:
                continue
            try:
                record = source_file_record(path)
            except Exception:       # noqa: BLE001 - 源文件不可读时仍写日志
                record = {"path": os.path.abspath(path)}
            lines.append("      path  : %s" % record.get("path", path))
            if record.get("size") is not None:
                lines.append("      size  : %s bytes" % record["size"])
            if record.get("mtime") is not None:
                try:
                    stamp = datetime.fromtimestamp(
                        float(record["mtime"])).strftime("%Y-%m-%d %H:%M:%S")
                    lines.append("      mtime : %s" % stamp)
                except (TypeError, ValueError, OSError):
                    pass
            if record.get("sha256"):
                lines.append("      sha256: %s" % record["sha256"])
        lines.append("")
        if self.data.dataset is not None:
            lines.append("%s: %s   (%d wavelengths x %d delays)" % (
                table["log_dataset"], self.data.dataset.name,
                np.asarray(self.data.dataset.wavelengths).size,
                np.asarray(self.data.dataset.times).size))
            lines.append("")
        view_ops = tuple(VIEW_OPS)
        data_steps = [step for step in self.pipeline
                      if step.get("op") not in view_ops]
        view_steps = [step for step in self.pipeline
                      if step.get("op") in view_ops]
        lines.append("%s (%d)" % (table["log_steps"], len(data_steps)))
        if not data_steps:
            lines.append("  " + table["log_none"])
        for index, step in enumerate(data_steps, 1):
            params = (step.get("params")
                      if isinstance(step.get("params"), dict) else {})
            lines.append("  [%d] %s (%s)" % (
                index, PIPELINE_OP_LABELS.get(step.get("op"), step.get("op")),
                step.get("id")))
            lines.append("      summary: %s"
                         % pipeline_helpers.step_summary(step))
            lines.append("      inputs : %s" % ", ".join(
                str(value) for value in (step.get("inputs") or [])))
            lines.append("      params : %s" % json.dumps(
                params, ensure_ascii=False, sort_keys=True))
            verify = step.get("verify") or {}
            if verify.get("sha256"):
                lines.append("      sha256 : %s" % verify["sha256"])
        lines.append("")
        lines.append("%s (%d)" % (table["log_views"], len(view_steps)))
        if not view_steps:
            lines.append("  " + table["log_none"])
        for index, step in enumerate(view_steps, 1):
            params = (step.get("params")
                      if isinstance(step.get("params"), dict) else {})
            lines.append("  [%d] %s (%s)  %s" % (
                index, PIPELINE_OP_LABELS.get(step.get("op"), step.get("op")),
                step.get("id"),
                json.dumps(params, ensure_ascii=False, sort_keys=True)))
        lines.append("")
        lines.append(table["log_replay"])
        lines.append("  " + table["log_replay_hint"])
        lines.append("  " + table["log_source_note"])
        # v3.7.0：新增的批处理 / 操作日志区块附加在 v1 日志末尾，
        # 旧日志的 v1 oracle 前缀保持不变。
        batches = [record for record in self.state.pipeline.batches
                   if isinstance(record, dict)]
        lines.append("")
        lines.append("BATCH RUNS (%d)" % len(batches))
        if not batches:
            lines.append("  " + table["log_none"])
        for record in batches[-10:]:
            lines.append("  [%s] %s  %s" % (
                str(record.get("created_at") or ""),
                record.get("id") or "?",
                batch_core.summarize_batch_record(record)))
            for row in (record.get("rows") or [])[:40]:
                options = record.get("options") or {}
                target = row.get("target")
                if not target and not options.get("write_csv"):
                    target = "workspace"
                lines.append("      %s  bg=%s  chirp=%s  -> %s  %s" % (
                    os.path.basename(str(row.get("data") or "?")),
                    batch_core.background_summary(row, self.pipeline),
                    row.get("chirp") if row.get("chirp") is not None
                    else "recorded",
                    target or "-",
                    "ok" if row.get("ok")
                    else ("FAILED: %s" % (row.get("error") or ""))))
        lines.append("")
        recent = self.state.journal[-200:]
        heading = "OPERATION JOURNAL"
        if len(self.state.journal) > len(recent):
            heading += " (last %d of %d entries)" % (
                len(recent), len(self.state.journal))
        lines.append(journal_core.journal_text(recent, heading=heading))
        return "\n".join(lines) + "\n"

    def _write_operation_log(self, output_path):
        """Write the processing log next to a saved file; never raise."""
        try:
            stem, _ext = os.path.splitext(output_path)
            log_path = stem + "_log.txt"
            with open(log_path, "w", encoding="utf-8") as handle:
                handle.write(self._operation_log_text(output_path))
            return log_path
        except Exception:       # noqa: BLE001 - 日志失败不能破坏成功保存
            return None

    def _toast_saved(self, message, path=None, duration=2500):
        """成功保存提示：顺带写一份处理日志，并把它显示在提示里（v1 同）。"""
        log_path = self._write_operation_log(path) if path else None
        if log_path:
            table = L.get(self.lang) or L["EN"]
            message += "\n" + table["toast_log_saved"].format(path=log_path)
            duration = max(duration, 4000)
        self.show_toast(message, duration=duration)
        return log_path

    # ---- CSV 导出（v1 export_spectrum / export_kinetics / export_full_dataset）----
    @staticmethod
    def _write_recorded_curve(path, dataset, recipe):
        x, y = pipeline_helpers.rebuild_curve(dataset, recipe)
        axis = "time_ps" if recipe["profile"] == "tr" else "wavelength_nm"
        value = "normalized" if recipe.get("factor") is not None else "deltaA"
        np.savetxt(str(path), np.column_stack([x, y]), delimiter=",",
                   header="%s,%s" % (axis, value), comments="", fmt="%.8g")

    def export_recorded_curve(self, entry):
        params = entry.get("params") or {}
        recipe = params.get("extraction") or {}
        dataset = next((item for item in self.data.files
                        if item.node_id == recipe.get("target")), None)
        if dataset is None:
            self.show_toast("The recorded input is unavailable in this project.")
            return None
        default_name = os.path.splitext(
            os.path.basename(params.get("path") or "recorded_curve.csv"))[0]
        path = self._ask_save_path("Export Recorded Curve",
                                   default_name + "_rebuilt.csv",
                                   self.CSV_FILTER, ".csv")
        if not path:
            return None
        try:
            ensure_not_source_file(path, [item.path for item in self.data.files
                                          if not item.is_derived and item.path])
            self._write_recorded_curve(path, dataset, recipe)
        except (IndexError, KeyError, OSError, TypeError, ValueError) as exc:
            QtWidgets.QMessageBox.warning(self, "Export Recorded Curve", str(exc))
            return None
        self._journal("export", "export_recorded_curve", "Exported recorded curve",
                      {"path": os.path.abspath(str(path)), "extraction": recipe},
                      targets=self._file_targets([path]))
        return str(path)

    def export_spectrum(self, path=None):
        """导出当前光谱。只有该曲线参与归一化时才使用 normalized 列。"""
        if self.data.dataset is None:
            self.show_toast("Export Current Spectrum: open a CSV file first.")
            return None
        dataset = self.data.dataset
        wavelengths = np.asarray(dataset.wavelengths, dtype=float)
        time_value = float(np.asarray(dataset.times, dtype=float)[self.data.t_idx])
        default_name = ("%s_spectrum_t%.2fps.csv"
                        % (os.path.splitext(dataset.name)[0], time_value))
        if path is None:
            path = self._ask_save_path(
                "Export Current Spectrum", default_name,
                self.CSV_FILTER, ".csv")
        if not path:
            return None
        recipe = self._curve_recipe_with_factor(self._current_curve_recipe("bl"))
        self._write_recorded_curve(path, dataset, recipe)
        self._push_undo("Export Spectrum")
        self._record_data_selection("bl", "exported")
        self._journal("export", "export_spectrum", "Exported current spectrum",
                      {"path": os.path.abspath(str(path)),
                       "time_ps": time_value,
                       "extraction": recipe,
                       "points": int(wavelengths.size)},
                      targets=self._file_targets([path]))
        return str(path)

    def export_kinetics(self, path=None):
        """当前波长的动力学 CSV（time_ps,deltaA；%.8g）。"""
        if self.data.dataset is None:
            self.show_toast("Export Current Kinetics: open a CSV file first.")
            return None
        dataset = self._tr_view_dataset() or self.data.dataset
        default_name = "%s_kinetics.csv" % os.path.splitext(dataset.name)[0]
        if path is None:
            path = self._ask_save_path(
                "Export Current Kinetics", default_name,
                self.CSV_FILTER, ".csv")
        if not path:
            return None
        times = self._current_tr_times()
        recipe = self._curve_recipe_with_factor(self._current_curve_recipe("tr"))
        self._write_recorded_curve(path, dataset, recipe)
        self._push_undo("Export Kinetics")
        self._record_data_selection("tr", "exported")
        wavelength = float(np.asarray(dataset.wavelengths, dtype=float)[
            int(self._tr_wl_index() or 0)])
        self._journal("export", "export_kinetics", "Exported current kinetics",
                      {"path": os.path.abspath(str(path)),
                       "wavelength_nm": wavelength,
                       "extraction": recipe,
                       "points": int(np.asarray(times).size)},
                      targets=self._file_targets([path]))
        return str(path)

    def export_full_dataset(self, path=None):
        """当前完整数据矩阵 CSV + 同目录处理日志（v1 同）。"""
        if self.data.dataset is None:
            self.show_toast("Export Full Dataset: open a CSV file first.")
            return None
        dataset = self.data.dataset
        default_name = "%s_full.csv" % os.path.splitext(dataset.name)[0]
        if path is None:
            path = self._ask_save_path(
                "Export Full Dataset", default_name, self.CSV_FILTER, ".csv")
        if not path:
            return None
        write_dataset_csv(str(path), dataset)
        self._toast_saved("Exported full dataset: " + str(path), path=str(path))
        self._journal("export", "export_full_dataset",
                      "Exported full dataset",
                      {"path": os.path.abspath(str(path)),
                       "target": dataset.node_id,
                       "shape": [int(np.asarray(dataset.wavelengths).size),
                                 int(np.asarray(dataset.times).size)]},
                      targets=self._file_targets([path]))
        return str(path)

    # ---- PNG / PPTX：懒加载 ui_qt.export_figs（b4-render-dev 并行交付）----
    def _export_state(self):
        """Build the pure-data ExportState consumed by ui_qt.export_figs."""
        from . import export_figs

        state_cls = getattr(export_figs, "ExportState", None)
        if state_cls is None:
            raise RuntimeError("ui_qt.export_figs.ExportState is not available")
        # export_figs 提供 from_app_state：字段名与 AppState 分组对齐，这里只补
        # Qt 侧独有/派生字段（Plot Style 占位、chirp 动力学模式）。
        from_app_state = getattr(state_cls, "from_app_state", None)
        if callable(from_app_state):
            return from_app_state(
                self.state,
                plot_theme=self.plot_style,
                chirp_kinetics_mode=self.chirp_kinetics_mode,
                kinetics_norm=normalization_mod.copy_state(self.kinetics_norm),
                spectrum_norm=normalization_mod.copy_state(self.spectrum_norm))
        values = {
            "dataset": self.data.dataset,
            "wl_idx": self.data.wl_idx or 0,
            "t_idx": self.data.t_idx or 0,
            "unit_scale": self.view.unit_scale,
            "wl_mode": self.view.wl_mode,
            "cmap_name": self.view.cmap_name,
            "vmin": self.ranges.vmin,
            "vmax": self.ranges.vmax,
            "plot_theme": self.plot_style,
            "lang": self.lang,
            "retained": list(self.retained.curves),
            "retained_bl": list(self.retained.spectra),
            "tr_scale": self.view.tr_scale,
            "tr_plot_style": self.view.tr_plot_style,
            "tr_hidden": set(self.retained.tr_hidden),
            "bl_hidden": set(self.retained.bl_hidden),
            "tr_selected": set(self.retained.tr_selected),
            "bl_selected": set(self.retained.bl_selected),
            "show_current_tr": bool(self.view.show_current_tr),
            "show_current_bl": bool(self.view.show_current_bl),
            "spectrum_norm": normalization_mod.copy_state(self.spectrum_norm),
        }
        fields = getattr(state_cls, "__dataclass_fields__", None)
        if fields:
            values = {key: value for key, value in values.items()
                      if key in fields}
        return state_cls(**values)

    def _export_figures(self):
        """Return {'heat': Figure, 'tr': Figure, 'bl': Figure} from export_figs."""
        from . import export_figs

        state = self._export_state()
        render_all = getattr(export_figs, "render_all", None)
        if render_all is None:
            raise RuntimeError("ui_qt.export_figs.render_all is not available")
        return render_all(state)

    @staticmethod
    def _figure_from_map(figures, plot_key):
        candidates = {
            "heatmap": ("heat", "heatmap"),
            "kinetics": ("tr", "kinetics"),
            "spectrum": ("bl", "spectrum"),
        }.get(plot_key, (plot_key,))
        for key in candidates:
            if key in figures:
                return figures[key]
        return None

    @staticmethod
    def _figure_png_bytes(figure, dpi=180):
        """One figure -> PNG bytes exactly like v1 _plot_png_bytes."""
        from . import export_figs

        renderer = getattr(export_figs, "figure_png_bytes", None)
        if callable(renderer):
            return renderer(figure, dpi=dpi)
        buffer = io.BytesIO()
        figure.savefig(buffer, format="png", dpi=dpi,
                       bbox_inches="tight",
                       facecolor=figure.get_facecolor())
        return buffer.getvalue()

    def _plot_png_bytes(self, plot_key):
        """Render one plot to PNG bytes without interactive locator overlays."""
        if self.data.dataset is None:
            return None
        figures = self._export_figures()
        figure = self._figure_from_map(figures, plot_key)
        if figure is None:
            return None
        return self._figure_png_bytes(figure, dpi=180)

    def _collect_plot_pngs(self):
        """Return the three current quadrant plots in PPT column order."""
        images = [self._plot_png_bytes(key)
                  for key in ("heatmap", "kinetics", "spectrum")]
        return [image for image in images if image]

    def _render_plot_view(self, plot_key):
        """Render the visible axes of one panel using the image export style."""
        from . import export_figs

        panel, render = {
            "heatmap": (self.heat_panel, export_figs.render_heat),
            "kinetics": (self.tr_panel, export_figs.render_tr),
            "spectrum": (self.bl_panel, export_figs.render_bl),
        }[plot_key]
        xlim, ylim = panel.view_box.viewRange()
        # Qt uses log10 coordinates on logarithmic axes; Matplotlib takes ps.
        if plot_key == "heatmap":
            ylim = plot_to_data_y(ylim, self.view.heatmap_time_scale)
        elif plot_key == "kinetics":
            xlim = plot_to_data_y(xlim, self.view.tr_scale)
        figure = render(self._export_state())
        axes = figure.axes[0]
        axes.set_xlim(*xlim)
        axes.set_ylim(*ylim)
        return figure

    def _save_plot_image(self, plot_key, png_only=True, path=None, *,
                         current_view=False):
        """Save one plot (v1 _save_plot_image；PNG/PDF/SVG)。"""
        if self.data.dataset is None:
            self.show_toast("Save Image: open a CSV file first.")
            return None
        suffixes = {"heatmap": "heatmap", "kinetics": "kinetics",
                    "spectrum": "spectrum"}
        if plot_key not in suffixes:
            return None
        suffix = suffixes[plot_key]
        default_name = "%s_%s.png" % (self._default_dataset_stem(), suffix)
        if path is None:
            filters = (self.PNG_FILTER if png_only else self.IMAGE_FILTER)
            path = self._ask_save_path("Save %s Image" % suffix.title(),
                                       default_name, filters, ".png")
        if not path:
            return None
        try:
            if current_view:
                figure = self._render_plot_view(plot_key)
            else:
                figure = self._figure_from_map(self._export_figures(), plot_key)
            if figure is None:
                raise RuntimeError("plot renderer is not available")
            extension = os.path.splitext(str(path))[1].lower()
            if extension in ("", ".png"):
                from . import export_figs

                dpi = getattr(export_figs, "HEATMAP_PNG_DPI", 300)
                png = self._figure_png_bytes(figure, dpi=dpi)
                with open(str(path), "wb") as handle:
                    handle.write(png)
            else:
                figure.savefig(str(path), dpi=300, bbox_inches="tight",
                               facecolor=figure.get_facecolor())
            table = L.get(self.lang) or L["EN"]
            self._toast_saved(
                table["toast_image_saved"].format(path=str(path)),
                path=str(path))
            self._journal("export", "save_image", "Saved %s image" % suffix,
                          {"path": os.path.abspath(str(path)),
                           "plot": plot_key},
                          targets=self._file_targets([path]))
            return str(path)
        except Exception as exc:        # noqa: BLE001 - 用户可见的错误
            QtWidgets.QMessageBox.critical(
                self, "Save Image", "Unable to save image:\n%s" % exc)
            return None

    def _copy_plot_image(self, plot_key):
        if self.data.dataset is None:
            return
        try:
            from .export_figs import HEATMAP_PNG_DPI

            figure = self._render_plot_view(plot_key)
            png = self._figure_png_bytes(figure, dpi=HEATMAP_PNG_DPI)
            image = QtGui.QImage.fromData(png)
            if image.isNull():
                raise ValueError("PNG decoding failed")
            QtWidgets.QApplication.clipboard().setImage(image)
        except Exception as exc:        # noqa: BLE001 - 用户可见的错误
            QtWidgets.QMessageBox.critical(
                self, ui_text(self.lang, "copy_plot_image"),
                ui_text(self.lang, "copy_plot_image_error").format(error=exc))
        else:
            self.show_toast(ui_text(self.lang, "toast_plot_image_copied"))

    def save_heatmap_image(self, path=None):
        return self._save_plot_image("heatmap", png_only=False, path=path)

    def export_plots_to_new_ppt(self, path=None):
        """Create a new presentation containing the three current plots."""
        if self.data.dataset is None:
            self.show_toast("Export PPT: open a CSV file before exporting plots.")
            return None
        default_name = "%s_plots.pptx" % self._default_dataset_stem()
        if path is None:
            path = self._ask_save_path(
                "Export Plots to New PowerPoint", default_name,
                self.PPTX_FILTER, ".pptx")
        if not path:
            return None
        if not str(path).lower().endswith(".pptx"):
            path = str(path) + ".pptx"
        try:
            images = self._collect_plot_pngs()
            if len(images) != 3:
                raise RuntimeError(
                    "The three plot panels are not available yet.")
            _ppt_write_new(str(path), images)
            table = L.get(self.lang) or L["EN"]
            self._toast_saved(
                table["toast_ppt_new"].format(path=str(path)),
                path=str(path))
            self._journal("export", "export_ppt_new",
                          "Created PowerPoint with 3 plots",
                          {"path": os.path.abspath(str(path))},
                          targets=self._file_targets([path]))
            return str(path)
        except Exception as exc:        # noqa: BLE001
            QtWidgets.QMessageBox.critical(
                self, "Export PPT",
                "Unable to create presentation:\n%s" % exc)
            return None

    def export_plots_to_existing_ppt(self, path=None):
        """Append a slide containing the three current plots to a PPTX."""
        if self.data.dataset is None:
            self.show_toast("Export PPT: open a CSV file before exporting plots.")
            return None
        if path is None:
            path = self._ask_open_path("Append Plots to Existing PowerPoint",
                                       self.PPTX_FILTER)
        if not path:
            return None
        try:
            images = self._collect_plot_pngs()
            if len(images) != 3:
                raise RuntimeError(
                    "The three plot panels are not available yet.")
            _ppt_append_slide(str(path), images)
            table = L.get(self.lang) or L["EN"]
            self._toast_saved(
                table["toast_ppt_added"].format(path=str(path)),
                path=str(path))
            self._journal("export", "export_ppt_append",
                          "Appended a plot slide to PowerPoint",
                          {"path": os.path.abspath(str(path))},
                          targets=self._file_targets([path]))
            return str(path)
        except Exception as exc:        # noqa: BLE001
            QtWidgets.QMessageBox.critical(
                self, "Export PPT",
                "Unable to append presentation:\n%s" % exc)
            return None

    # ---- Origin 导出（不可用环境降级为状态栏提示，v1 4665-4726）----
    # 列名/写表实现 v3.3.9 迁到 ui_qt/origin_export.py（helper 子进程共用）；
    # 这里保留薄封装，历史工具/门禁可继续引用。
    @staticmethod
    def _origin_unique_labels(labels):
        return origin_export.unique_labels(labels)

    def _origin_write_columns(self, op, title, columns, labels, units, axes):
        return origin_export.write_columns(op, title, columns, labels, units,
                                           axes)

    @staticmethod
    def _origin_same_axis(curves):
        if not curves:
            return False
        first = np.asarray(curves[0][0], dtype=float).ravel()
        return all(
            np.asarray(x, dtype=float).size == first.size
            and np.allclose(np.asarray(x, dtype=float).ravel(), first,
                            equal_nan=True)
            for x, _y, _label, _unit in curves[1:]
        )

    def _origin_curve_columns(self, curves, axis_name):
        curves = [
            (np.asarray(x, dtype=float).ravel(),
             np.asarray(y, dtype=float).ravel(), str(label), unit)
            for x, y, label, unit in curves
            if np.asarray(x).size and np.asarray(y).size
        ]
        if not curves:
            return [], [], [], []
        labels = self._origin_unique_labels(
            [label for _x, _y, label, _unit in curves])
        axis_unit = "ps" if axis_name == "Time" else "nm"
        if self._origin_same_axis(curves):
            columns = [curves[0][0]] + [y for _x, y, _label, _unit in curves]
            names = [axis_name] + labels
            units = [axis_unit] + [unit for _x, _y, _label, unit in curves]
            axes = ["x"] + ["y"] * len(labels)
            return columns, names, units, axes
        columns, names, units, axes = [], [], [], []
        for (x, y, _label, unit), label in zip(curves, labels):
            columns.extend([x, y])
            names.extend(["%s (%s)" % (axis_name, label), label])
            units.extend([axis_unit, unit])
            axes.extend(["x", "y"])
        return columns, names, units, axes

    # ================================================================== #
    # 归一化：动力学用选定时间，光谱用选定波长。
    # ================================================================== #
    def _norm_state(self, which):
        return self.kinetics_norm if which == "tr" else self.spectrum_norm

    def _norm_active(self, which):
        return normalization_mod.is_active(self._norm_state(which))

    def _norm_reference_text(self, which):
        state = self._norm_state(which)
        return state.get("label") or str(state.get("coordinate"))

    def _normalization_time(self):
        times = self._current_tr_times()
        index = self._tr_t_index()
        if index is not None and 0 <= index < times.size:
            coordinate = float(times[index])
            if np.isfinite(coordinate):
                return coordinate
        return None

    def _normalization_wavelength(self):
        dataset, index = self.data.dataset, self.data.wl_idx
        if dataset is not None and index is not None:
            if 0 <= index < len(dataset.wavelengths):
                coordinate = float(dataset.wavelengths[index])
                if np.isfinite(coordinate):
                    return coordinate
        return None

    @staticmethod
    def _individual_times_available_for(dataset):
        return (dataset is not None
                and getattr(dataset, "chirp_individual_times", None) is not None)

    def _individual_times_available(self):
        return self._individual_times_available_for(self.data.dataset)

    def _curve_norm_scale(self, which, y, x, label):
        """一条曲线的归一化比例；只有归一化时被选中的曲线才有比例。

        v3.9.0：归一化是一次性动作——没参与归一化的曲线（未选中/之后才
        retain）保持原始幅度，不再自动补算，避免"只选了一条却全被归一化"。
        """
        factor = self._curve_norm_factor(which, label)
        return 1.0 if factor is None else factor

    def _curve_norm_factor(self, which, label):
        state = self._norm_state(which)
        if not normalization_mod.is_active(state):
            return None
        unit_scale = self.view.unit_scale
        keys = []
        if which == "tr":
            current_label = (None if self.data.dataset is None
                             else self._current_tr_label())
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

    def _apply_tr_norm(self, y, t=None, label=None):
        """给一条动力学曲线乘上冻结的归一化比例（v1 _apply_tr_norm）。"""
        if t is None:
            t = self._current_tr_times()
        y = np.asarray(y, dtype=float)
        if not self._norm_active("tr"):
            return y
        if label is None and self.data.dataset is not None:
            label = self._current_tr_label()
        return y * self._curve_norm_scale("tr", y, t, label)

    def _current_spectrum_key(self):
        return normalization_mod.current_spectrum_key(
            self.data.dataset, self.data.t_idx, self.view.heatmap_mode)

    def _spectrum_norm_factor(self, label=None):
        if not self._norm_active("bl"):
            return None
        key = self._current_spectrum_key() if label is None else str(label)
        return normalization_mod.factor_for(
            self.spectrum_norm, key, self.view.unit_scale)

    def _apply_bl_norm(self, y, label=None):
        y = np.asarray(y, dtype=float)
        factor = self._spectrum_norm_factor(label)
        return y if factor is None else y * factor

    def _normalize_targets(self, which):
        """归一化目标：图例里选中的曲线；没有选中则所有可见曲线。"""
        if which == "tr":
            selected, hidden = self.retained.tr_selected, self.retained.tr_hidden
            retained = self.retained.curves
            current_visible = self.view.show_current_tr
            current_selected = self._current_tr_label() in selected
        else:
            selected, hidden = self.retained.bl_selected, self.retained.bl_hidden
            retained = self.retained.spectra
            current_visible = self.view.show_current_bl
            current_selected = False
        targets = []
        if (current_visible and not self._current_curve_hidden(which)
                and (not selected or CURRENT_CURVE_KEY in selected
                     or current_selected)):
            if which == "tr":
                axis = self._current_tr_times()
                values = self._current_tr_values()
            else:
                axis = self.data.dataset.wavelengths
                values = self._current_bl_values() * self.view.unit_scale
            targets.append((CURRENT_CURVE_KEY, axis, values))
        for axis, values, label in retained:
            key = str(label)
            if key not in hidden and (not selected or key in selected):
                targets.append((key, axis, np.asarray(values, dtype=float)
                                * self.view.unit_scale))
        return targets

    def _freeze_kinetics_view(self):
        """记录当前视图的 X/Y 范围并锁住自动缩放（归一化/清除都不改坐标）。"""
        xlim, ylim = self.tr_panel.plot_item.viewRange()
        # viewRange 在 log 模式下返回 log10(t)，而 tr_xlim 始终用 ps。
        # 已有范围与视图吻合时，保留原值，避免往返换算引入舍入差。
        time_limits = self._tr_xlim()
        if self.tr_panel._map_range(time_limits, self.state) != tuple(xlim):
            time_limits = tuple(float(v) for v in
                                plot_to_data_y(xlim, self.view.tr_scale))
        self.ranges.tr_xlim = time_limits
        self.ranges.auto_x_tr = False
        self.ranges.lock_all_x_tr = False
        self.ranges.tr_ylim = tuple(float(v) for v in ylim)
        self.ranges.auto_lock_tr = False
        self.ranges.lock_all_tr = False

    def normalize_kinetics_at_selection(self):
        self._normalize_profile_at_selection("tr")

    def normalize_spectrum_at_selection(self):
        self._normalize_profile_at_selection("bl")

    def _freeze_spectrum_view(self):
        xlim, ylim = self.bl_panel.plot_item.viewRange()
        self.ranges.bl_xlim = tuple(xlim)
        self.ranges.bl_ylim = tuple(ylim)
        self.ranges.auto_x_bl = self.ranges.lock_all_x_bl = False
        self.ranges.auto_lock_bl = self.ranges.lock_all_bl = False

    def _normalize_profile_at_selection(self, which):
        if self.data.dataset is None:
            return
        kinetics = which == "tr"
        coordinate = (self._normalization_time() if kinetics
                      else self._normalization_wavelength())
        if coordinate is None:
            return
        targets = self._normalize_targets(which)
        if not targets:
            return
        profile = "Kinetics" if kinetics else "Spectrum"
        label = ("%.4g ps" if kinetics else "%.6g nm") % coordinate
        current_label = (self._current_tr_label() if kinetics
                         else self._current_bl_label())
        unit_scale = float(self.view.unit_scale)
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
            self._show_normalization_skips(
                which, "No curves were normalized at %s." % label, skipped)
            return
        self._push_undo("Normalize " + profile)
        if kinetics:
            target = self._ensure_node_id(self._tr_view_dataset())
            self._freeze_kinetics_view()
            self.kinetics_norm = normalization_mod.make_time_state(
                coordinate, label, factors, unit_scale)
        else:
            target = self._ensure_node_id(self.data.dataset)
            self._freeze_spectrum_view()
            if CURRENT_CURVE_KEY in factors:
                factors[self._current_spectrum_key()] = factors.pop(CURRENT_CURVE_KEY)
            self.spectrum_norm = normalization_mod.make_time_state(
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
        self._record_view_op(op, params)
        self._journal("view", op, "Normalized " + profile.lower(), params=params,
                      targets=[self._dataset_target(
                          self._tr_view_dataset() if kinetics else self.data.dataset)])
        if kinetics:
            self.redraw_tr()
        else:
            self.redraw_bl()
        summary = "%s: %d curve(s) set to 1 at %s." % (profile, len(factors), label)
        panel = self.tr_panel if kinetics else self.bl_panel
        ylo, yhi = panel.plot_item.viewRange()[1]
        if not ylo <= 1.0 <= yhi:
            summary += " Click Y All to see y = 1."
        if skipped:
            self._show_normalization_skips(which, summary, skipped)
        self.show_toast(summary, duration=4200)

    def _show_normalization_skips(self, which, summary, skipped):
        message = QtWidgets.QMessageBox(self)
        message.setIcon(QtWidgets.QMessageBox.Information)
        profile, axis = ("Kinetics", "time") if which == "tr" else ("Spectrum", "wavelength")
        message.setWindowTitle("Normalize " + profile)
        message.setText(summary)
        message.setInformativeText(
            "%d curve(s) skipped because the reference %s is outside "
            "their range or the value is missing or zero." % (len(skipped), axis))
        message.setDetailedText("\n".join(skipped))
        message.exec_()

    def clear_kinetics_normalization(self):
        self._clear_norm_action("tr")

    def clear_spectrum_normalization(self):
        self._clear_norm_action("bl")

    def _clear_norm_action(self, which):
        state = self._norm_state(which)
        if not normalization_mod.is_active(state) and not state.get("factors"):
            return
        self._push_undo("Clear Normalization")
        dataset = self._tr_view_dataset() if which == "tr" else self.data.dataset
        params = {"mode": normalization_mod.MODE_NONE,
                  "target": getattr(dataset, "node_id", None)}
        if which == "tr":
            self._freeze_kinetics_view()
            self.kinetics_norm = normalization_mod.empty_state()
            profile = "kinetics"
        else:
            self._freeze_spectrum_view()
            self.spectrum_norm = normalization_mod.empty_state()
            params["coordinate_unit"] = "nm"
            profile = "spectrum"
        op = "normalize_" + profile
        self._record_view_op(op, params)
        self._journal("view", op, "Cleared %s normalization" % profile, params=params,
                      targets=[self._dataset_target(dataset)] if dataset else [])
        if which == "tr":
            self.redraw_tr()
        elif self.data.dataset is None:
            self.bl_panel.set_sync_scale_enabled(True)
        else:
            self.redraw_bl()

    def _register_norm_factor(self, which, label, source_label):
        """把源曲线的归一化比例复制给新曲线（retain 当前曲线时用）。"""
        state = self._norm_state(which)
        if not normalization_mod.is_active(state) or source_label is None:
            return
        factors = state.setdefault("factors", {})
        factor = factors.get(str(source_label))
        if factor is None:
            return
        factors[str(label)] = float(factor)
        self._sync_recorded_norm_factors(which)

    def _drop_norm_scale(self, which, label):
        factors = self._norm_state(which).get("factors")
        if isinstance(factors, dict):
            factors.pop(str(label), None)

    def _sync_recorded_norm_factors(self, which):
        """Keep the latest view record in sync when retained rows change."""
        if not self._norm_active(which):
            return
        factors = self._norm_state(which)["factors"]
        op = "normalize_kinetics" if which == "tr" else "normalize_spectrum"
        for step in reversed(self.pipeline):
            if step.get("op") == op:
                params = step.get("params") or {}
                if params.get("mode") == normalization_mod.MODE_TIME:
                    params["factors"] = dict(factors)
                    self._refresh_pipeline_panel()
                break
        if not factors and which == "bl":
            self.spectrum_norm = normalization_mod.empty_state()

    # ================================================================== #
    # B6 gap-ui：复制 TSV（v1 _make_tsv / _copy_* 逐行移植）
    # ================================================================== #
    @staticmethod
    def _make_tsv(headers, cols):
        lines = ["\t".join(headers)]
        n = max((len(c) for c in cols), default=0)
        for i in range(n):
            vals = []
            for c in cols:
                vals.append("%.8g" % c[i] if i < len(c) else "")
            lines.append("\t".join(vals))
        return "\n".join(lines) + "\n"

    @staticmethod
    def _set_clipboard(text):
        QtWidgets.QApplication.clipboard().setText(str(text))

    def _current_curve_hidden(self, which):
        """当前曲线是否被图例勾掉（新键 + 旧项目里的坐标文案兼容）。"""
        hidden = (self.retained.tr_hidden if which == "tr"
                  else self.retained.bl_hidden)
        label = (self._current_tr_label() if which == "tr"
                 else self._current_bl_label())
        return CURRENT_CURVE_KEY in hidden or str(label) in hidden

    def _legend_export_label(self, which, key):
        """图例双击导出的身份键 -> 导出用的标签。"""
        if str(key) == CURRENT_CURVE_KEY:
            return (self._current_tr_label() if which == "tr"
                    else self._current_bl_label())
        return str(key)

    def _copy_kinetics(self, include_current=True):
        if self.data.dataset is None:
            return ""
        curves = []
        for rt, ry, label in self.retained.curves:
            if label not in self.retained.tr_hidden:
                curves.append((rt, self._apply_tr_norm(
                    np.asarray(ry).ravel() * self.view.unit_scale, rt, label),
                    label))
        current_label = self._current_tr_label()
        if (include_current and self.view.show_current_tr
                and not self._current_curve_hidden("tr")):
            times = self._current_tr_times()
            curves.append((times, self._apply_tr_norm(
                self._current_tr_values(), times), current_label))
        headers, cols = [], []
        for i, (x, y, label) in enumerate(curves, start=1):
            headers.extend(["time_ps_%d" % i, label])
            cols.extend([x, y])
        text = self._make_tsv(headers, cols)
        self._set_clipboard(text)
        return text

    def _copy_spectrum(self, include_current=True):
        if self.data.dataset is None:
            return ""
        curves = [(x, y.ravel(), label)
                  for x, y, label in self._retained_bl_for_plot()
                  if label not in self.retained.bl_hidden]
        current_label = self._current_bl_label()
        if (include_current and self.view.show_current_bl
                and not self._current_curve_hidden("bl")):
            wavelengths = np.asarray(self.data.dataset.wavelengths, dtype=float)
            curves.append((wavelengths, self._apply_bl_norm(
                self._current_bl_values() * self.view.unit_scale),
                current_label))
        headers, cols = [], []
        for i, (x, y, label) in enumerate(curves, start=1):
            headers.extend(["wavelength_nm_%d" % i, label])
            cols.extend([x, y])
        text = self._make_tsv(headers, cols)
        self._set_clipboard(text)
        return text

    def _copy_heatmap(self):
        if self.data.dataset is None:
            return ""
        nwl = np.asarray(self.data.dataset.wavelengths).size
        nt = np.asarray(self.data.dataset.times).size
        full = np.empty((nwl + 1, nt + 1))
        full[0, 0] = np.nan
        full[0, 1:] = np.asarray(self.data.dataset.times, dtype=float)
        full[1:, 0] = np.asarray(self.data.dataset.wavelengths, dtype=float)
        full[1:, 1:] = (np.asarray(self.data.dataset.data, dtype=float)
                        * self.view.unit_scale)
        text = "\n".join("\t".join("%.8g" % value for value in row)
                         for row in full) + "\n"
        self._set_clipboard(text)
        return text

    def _copy_selection(self):
        """Copy the current crosshair selection as a one-row TSV."""
        if self.data.dataset is None:
            return ""
        wavelengths = np.asarray(self.data.dataset.wavelengths, dtype=float)
        times = self._current_tr_times()
        wl = float(wavelengths[int(self.data.wl_idx)])
        t = float(times[int(self.data.t_idx)])
        values = self._current_tr_values()
        if self._norm_active("tr"):
            values = self._apply_tr_norm(values, times,
                                         self._current_tr_label())
            unit_label = "a.u."
        else:
            unit_label = self._signal_ylabel()
        y = float(values[int(self.data.t_idx)])
        text = self._make_tsv(
            ["wavelength_nm", "time_ps", unit_label],
            [np.asarray([wl]), np.asarray([t]), np.asarray([y])])
        self._set_clipboard(text)
        return text

    # ================================================================== #
    # B6 gap-ui：右键菜单（v1 _show_copy_menu / _add_norm_menu）
    # ================================================================== #
    def _build_plot_menu(self, which):
        menu = QtWidgets.QMenu(self)
        menu.setObjectName("plot_menu_" + str(which))
        if which == "kinetics":
            fit_action = menu.addAction(ui_text(self.lang, "kinetics_fit"),
                                        self.open_kinetics_fit_dialog)
            fit_action.setEnabled(self._kinetics_fit_enabled())
            menu.addAction("Retain Current Kinetics  (Ctrl+X)",
                           self.retain_kinetics)
            menu.addSeparator()
            self._add_normalization_menu(menu, "tr")
            axis_menu = menu.addMenu("Kinetics Time Axis")
            common = axis_menu.addAction("Common t")
            common.setCheckable(True)
            common.setChecked(self.chirp_kinetics_mode == "common")
            common.triggered.connect(
                lambda _checked=False: self._on_chirp_mode_action("common"))
            per = axis_menu.addAction("Per-wavelength t")
            per.setCheckable(True)
            per.setChecked(self.chirp_kinetics_mode == "individual")
            per.setEnabled(self._individual_times_available())
            per.triggered.connect(
                lambda _checked=False: self._on_chirp_mode_action("individual"))
            menu.addSeparator()
            if getattr(self.tr_panel, "legend_window", None) is not None:
                menu.addAction(
                    "Show Legend Window",
                    lambda _checked=False: self.show_legend_window("tr"))
        elif which == "spectrum":
            menu.addAction("Retain Current Spectrum  (Ctrl+S)",
                           self.retain_spectrum)
            menu.addSeparator()
            self._add_normalization_menu(menu, "bl")
            menu.addSeparator()
            menu.addAction("Show Legend Window",
                           lambda: self.show_legend_window("bl"))
        elif which == "heatmap":
            fit_action = menu.addAction(ui_text(self.lang, "global_kinetics_fit"),
                                        self.open_global_kinetics_fit_dialog)
            fit_action.setEnabled(self._global_kinetics_fit_enabled())
            reset_zoom = menu.addAction(ui_text(self.lang, "heat_reset_zoom"),
                                        self.heat_panel.reset_zoom)
            reset_zoom.setEnabled(self.heat_panel.can_reset_zoom())
            menu.addSeparator()
            axis_menu = menu.addMenu("Heatmap Time Axis")
            common = axis_menu.addAction("Common time axis (interpolated)")
            common.setCheckable(True)
            common.setChecked(self.view.heatmap_mode == "common")
            common.triggered.connect(
                lambda _checked=False: self._on_heatmap_mode_action("common"))
            per = axis_menu.addAction(
                "Per-wavelength time axis (no interpolation)")
            per.setCheckable(True)
            per.setChecked(self.view.heatmap_mode == "individual")
            per.setEnabled(self._individual_times_available())
            per.triggered.connect(
                lambda _checked=False: self._on_heatmap_mode_action(
                    "individual"))
            scale_menu = menu.addMenu("Time Axis Scale")
            log_action = scale_menu.addAction("Logarithmic (default)")
            log_action.setCheckable(True)
            log_action.setChecked(self.view.heatmap_time_scale == "log")
            log_action.triggered.connect(
                lambda _checked=False: self._on_heatmap_scale_action("log"))
            lin_action = scale_menu.addAction("Linear")
            lin_action.setCheckable(True)
            lin_action.setChecked(self.view.heatmap_time_scale == "linear")
            lin_action.triggered.connect(
                lambda _checked=False: self._on_heatmap_scale_action("linear"))
            menu.addSeparator()
            menu.addAction("Copy to Clipboard", self._copy_heatmap)
            menu.addAction("Copy Selection", self._copy_selection)
            menu.addSeparator()
            menu.addAction(
                "Export Data to Origin...",
                lambda: self._export_data_to_origin("heatmap"))
            self._add_plot_image_actions(menu, which)
            return menu
        else:
            return menu
        smooth_action = menu.addAction(
            "Smooth Data...", lambda _checked=False: self.open_smooth_dialog(which))
        smooth_action.setEnabled(self.data.dataset is not None)
        copy_method = (self._copy_kinetics if which == "kinetics"
                       else self._copy_spectrum)
        menu.addAction("Copy to Clipboard", copy_method)
        menu.addSeparator()
        menu.addAction(
            "Export Data to Origin...",
            lambda: self._export_data_to_origin(which))
        self._add_plot_image_actions(menu, which)
        return menu

    def _add_plot_image_actions(self, menu, plot_key):
        has_data = self.data.dataset is not None
        save = menu.addAction(
            ui_text(self.lang, "save_plot_png"),
            lambda: self._save_plot_image(plot_key, current_view=True))
        copy = menu.addAction(
            ui_text(self.lang, "copy_plot_image"),
            lambda: self._copy_plot_image(plot_key))
        save.setEnabled(has_data)
        copy.setEnabled(has_data)

    def _add_normalization_menu(self, menu, which):
        norm = QtWidgets.QMenu("Normalize", menu)
        menu.addMenu(norm)
        if which == "tr":
            coordinate = self._normalization_time()
            axis = "Time"
            selected = self.retained.tr_selected
            reference = "%.4g ps"
            apply = self.normalize_kinetics_at_selection
            clear = self.clear_kinetics_normalization
        else:
            coordinate = self._normalization_wavelength()
            axis = "Wavelength"
            selected = self.retained.bl_selected
            reference = "%.6g nm"
            apply = self.normalize_spectrum_at_selection
            clear = self.clear_spectrum_normalization
        if coordinate is None:
            action = norm.addAction(
                "Unavailable: No reference %s selected" % axis.lower())
            action.setEnabled(False)
        else:
            count = len(self._normalize_targets(which))
            scope = "selected" if selected else "visible"
            label = "At Selected %s (%s) — %d %s curve(s)" % (
                axis, reference % coordinate, count, scope)
            if count:
                norm.addAction(label, apply)
            else:
                reason = ("No selected curves are visible" if selected
                          else "No curves are visible")
                norm.addAction("%s — %s" % (label, reason)).setEnabled(False)
        norm.addSeparator()
        clear_action = norm.addAction("Clear Normalization", clear)
        clear_action.setEnabled(
            self._norm_active(which) or bool(self._norm_state(which).get("factors")))

    def _show_plot_context_menu(self, which, global_pos):
        menu = self._build_plot_menu(which)
        self._last_plot_menu = menu
        menu.exec_(global_pos)

    # ================================================================== #
    # B6 gap-ui：坐标范围编辑（v1 _handle_axis_click / _edit_axis / _ask_range）
    # ================================================================== #
    def _edit_axis_range(self, which, axis):
        if self.data.dataset is None:
            return None
        if which == "tr":
            if axis == "x":
                cur = (self.ranges.tr_xlim
                       or self._current_tr_xlim_default())
                title = "Kinetics Time Range (ps)"
            else:
                cur = (self.ranges.tr_ylim
                       or robust_range(self._apply_tr_norm(
                           self._current_tr_values(),
                           self._current_tr_times())))
                title = "Kinetics Signal Range"
        else:
            if axis == "x":
                cur = (self.ranges.bl_xlim or self._bl_xlim())
                title = "Spectrum Wavelength Range (nm)"
            else:
                cur = (self.ranges.bl_ylim
                       or robust_range(self._apply_bl_norm(
                           self._current_bl_values() * self.view.unit_scale)))
                title = "Spectrum Signal Range"
        value = self._ask_range(title, *cur)
        if value is None:
            return None
        if which == "tr":
            if axis == "x":
                self.ranges.tr_xlim = value
                self.ranges.auto_x_tr = False
                self.ranges.lock_all_x_tr = False
                self.redraw_tr()
                self._sync_profile_range_to_heatmap()
            else:
                self.ranges.tr_ylim = value
                self.ranges.auto_lock_tr = False
                self.ranges.lock_all_tr = False
                self.redraw_tr()
        else:
            if axis == "x":
                self.ranges.bl_xlim = value
                self.ranges.auto_x_bl = False
                self.ranges.lock_all_x_bl = False
                self.redraw_bl()
                self._sync_profile_range_to_heatmap()
            else:
                self.ranges.bl_ylim = value
                self.ranges.auto_lock_bl = False
                self.ranges.lock_all_bl = False
                self.redraw_bl()
        self._sync_toolbars()
        return value

    def _edit_heat_axis(self, axis):
        if self.data.dataset is None:
            return None
        wavelengths = np.asarray(self.data.dataset.wavelengths, dtype=float)
        if axis == "x":
            cur = self.ranges.bl_xlim or (float(wavelengths.min()),
                                          float(wavelengths.max()))
            title = "Heatmap Wavelength Range (nm)"
        else:
            cur = self.ranges.tr_xlim or self._current_tr_xlim_default()
            title = "Heatmap Time Range (ps)"
        if self.heat_panel.can_reset_zoom():
            cur = (self.heat_panel.view_box.viewRange()[0] if axis == "x"
                   else self.heat_panel.visible_time_limits())
        value = self._ask_range(title, *cur)
        if value is None:
            return None
        if axis == "x":
            self.ranges.bl_xlim = value
            self.ranges.auto_x_bl = False
            self.ranges.lock_all_x_bl = False
            self.redraw_bl()
        else:
            self.ranges.tr_xlim = value
            self.ranges.auto_x_tr = False
            self.ranges.lock_all_x_tr = False
            self.redraw_tr()
        self._sync_profile_range_to_heatmap()
        self._sync_toolbars()
        return value

    # ================================================================== #
    # B6 gap-ui：图例交互（v1 _on_tr_pick / _on_bl_pick / 按标签导出）
    # ================================================================== #
    def _on_legend_hidden(self, which, label, hidden):
        hidden_set = (self.retained.tr_hidden if which == "tr"
                      else self.retained.bl_hidden)
        if hidden:
            hidden_set.add(str(label))
        else:
            hidden_set.discard(str(label))
        if which == "tr":
            self.redraw_tr()
        else:
            self.redraw_bl()

    def _on_legend_selected(self, which, label, selected):
        selected_set = (self.retained.tr_selected if which == "tr"
                        else self.retained.bl_selected)
        if selected:
            selected_set.add(str(label))
        else:
            selected_set.discard(str(label))
        if which == "tr":
            self.redraw_tr()
        else:
            self.redraw_bl()

    def _record_curve_pick(self, which, label, source="exported"):
        if (label == CURRENT_CURVE_KEY
                or (which == "tr" and label == self._current_tr_label())):
            return self._record_data_selection(
                which, source, self._legend_export_label(which, label))
        return self._record_view_op(
            "select_kinetics" if which == "tr" else "select_spectrum",
            {"curve": str(label), "source": source,
             "target": getattr(self.data.dataset, "node_id", None)},
            coalesce=False)

    def _show_current_kinetics_menu(self, key, global_pos):
        menu = QtWidgets.QMenu(self)
        menu.setObjectName("current_kinetics_menu")
        fit = menu.addAction(ui_text(self.lang, "fit_this_curve"))
        fit.setEnabled(self.view.show_current_tr and not self._current_curve_hidden("tr"))
        if menu.exec_(global_pos) is fit:
            self.open_kinetics_fit_dialog(curve_key=key)
        menu.deleteLater()

    def _show_retained_curve_menu(self, which, label, global_pos):
        kinetics = which == "tr"
        profile = "kinetics" if kinetics else "spectrum"
        menu = QtWidgets.QMenu(self)
        menu.setObjectName("retained_%s_menu" % profile)
        fit_action = None
        if kinetics:
            fit_action = menu.addAction(ui_text(self.lang, "fit_this_curve"))
            fit_action.setEnabled(label not in self.retained.tr_hidden)
        copy_action = menu.addAction("Copy This Curve")
        remove_action = menu.addAction("Remove This Curve")
        chosen = menu.exec_(global_pos)
        menu.deleteLater()
        if kinetics and chosen is fit_action:
            self.open_kinetics_fit_dialog(curve_key=label)
        elif chosen is copy_action:
            copy = (self._copy_retained_kinetics if kinetics
                    else self._copy_retained_spectrum)
            if copy(label):
                self.show_toast("Copied %s %s" % (profile, label))
        elif chosen is remove_action:
            curves = self.retained.curves if kinetics else self.retained.spectra
            remove = (self._remove_retained_kinetics_at if kinetics
                      else self._remove_retained_spectrum_at)
            for index, (_x, _values, name) in enumerate(curves):
                if str(name) == label:
                    remove(index, "Remove Retained " + profile.capitalize(),
                           "remove_" + profile)
                    self.show_toast("Removed %s %s. Ctrl+Z to undo." % (profile, label))
                    break

    def _copy_retained_kinetics(self, label):
        for rt, ry, rlabel in self.retained.curves:
            if str(rlabel) == str(label):
                values = self._apply_tr_norm(
                    np.asarray(ry).ravel() * self.view.unit_scale, rt, rlabel)
                text = self._make_tsv(["time_ps", str(rlabel)], [rt, values])
                self._set_clipboard(text)
                return text
        return ""

    def _export_kinetics_by_label(self, label):
        if self.data.dataset is None:
            return ""
        self._push_undo("Export Kinetics")
        self._record_curve_pick("tr", label)
        text = self._copy_retained_kinetics(label)
        if text:
            return text
        if str(label) == self._current_tr_label():
            t = self._current_tr_times()
            y = self._apply_tr_norm(self._current_tr_values(), t)
            text = self._make_tsv(["time_ps", "current"], [t, y])
            self._set_clipboard(text)
            return text
        return ""

    def _copy_retained_spectrum(self, label):
        for rwl, ry, rlabel in self.retained.spectra:
            if str(rlabel) == str(label):
                values = self._apply_bl_norm(
                    np.asarray(ry).ravel() * self.view.unit_scale, label=rlabel)
                text = self._make_tsv(["wavelength_nm", str(rlabel)],
                                      [rwl, values])
                self._set_clipboard(text)
                return text
        return ""

    def _export_spectrum_by_label(self, key):
        if self.data.dataset is None:
            return ""
        self._push_undo("Export Spectrum")
        self._record_curve_pick("bl", key)
        if key != CURRENT_CURVE_KEY:
            return self._copy_retained_spectrum(key)
        wavelengths = np.asarray(self.data.dataset.wavelengths, dtype=float)
        y = self._apply_bl_norm(self._current_bl_values() * self.view.unit_scale)
        text = self._make_tsv(["wavelength_nm", "current"], [wavelengths, y])
        self._set_clipboard(text)
        return text

    # ================================================================== #
    # B6 gap-ui：框选缩放（v1 _toggle_*_box_zoom / _finish_profile_box）
    # ================================================================== #
    def _toggle_box_zoom(self, which):
        if which == "tr":
            self.tr_box_zoom = not self.tr_box_zoom
            armed = self.tr_box_zoom
            panel = self.tr_panel
            if armed:
                self.ranges.auto_lock_tr = False
                self.ranges.lock_all_tr = False
                self.ranges.auto_x_tr = False
                self.ranges.lock_all_x_tr = False
        else:
            self.bl_box_zoom = not self.bl_box_zoom
            armed = self.bl_box_zoom
            panel = self.bl_panel
            if armed:
                self.ranges.auto_lock_bl = False
                self.ranges.lock_all_bl = False
                self.ranges.auto_x_bl = False
                self.ranges.lock_all_x_bl = False
        panel.set_box_zoom(armed)
        panel.set_tool_state("box", armed)
        self._sync_toolbars()
        return armed

    def _apply_box_zoom(self, which, xlo, xhi, ylo, yhi):
        if self.data.dataset is None:
            return None
        if xlo > xhi:
            xlo, xhi = xhi, xlo
        if ylo > yhi:
            ylo, yhi = yhi, ylo
        if which == "tr":
            self.ranges.tr_xlim = (float(xlo), float(xhi))
            self.ranges.tr_ylim = (float(ylo), float(yhi))
            self.ranges.auto_lock_tr = False
            self.ranges.lock_all_tr = False
            self.ranges.auto_x_tr = False
            self.ranges.lock_all_x_tr = False
            self.redraw_tr()
        else:
            self.ranges.bl_xlim = (float(xlo), float(xhi))
            self.ranges.bl_ylim = (float(ylo), float(yhi))
            self.ranges.auto_lock_bl = False
            self.ranges.lock_all_bl = False
            self.ranges.auto_x_bl = False
            self.ranges.lock_all_x_bl = False
            self.redraw_bl()
        self._sync_profile_range_to_heatmap()
        self._sync_toolbars()
        return (float(xlo), float(xhi), float(ylo), float(yhi))

    # ================================================================== #
    # B6 gap-ui：TA_QT_EXPORT_SMOKE 打包导出冒烟钩子
    # ================================================================== #
    def _export_smoke_target(self):
        raw = os.environ.get("TA_QT_EXPORT_SMOKE")
        if not raw:
            return None
        target = str(raw)
        if not target.lower().endswith(".png"):
            target = os.path.join(target, "export_smoke_heatmap.png")
        return target

    def _export_smoke_once(self, target=None):
        """导出一次 heatmap PNG（供打包冒烟）；返回 PNG 路径或 None。"""
        target = target or self._export_smoke_target()
        if not target:
            return None
        csv_path = os.environ.get("TA_QT_EXPORT_SMOKE_CSV")
        if (self.data.dataset is None and csv_path
                and os.path.isfile(csv_path)):
            self.load_paths([csv_path], show_errors=False)
        if self.data.dataset is None:
            self._export_smoke_result = False
            return None
        directory = os.path.dirname(os.path.abspath(target))
        if directory:
            os.makedirs(directory, exist_ok=True)
        path = self._save_plot_image("heatmap", png_only=False, path=target)
        self._export_smoke_result = path is not None
        return path

    def _run_export_smoke(self):
        self._export_smoke_once()
        # PNG 已写完；测试钩子直接 os._exit，绕过解释器退出阶段 Qt/matplotlib
        # teardown 的偶发 access violation（0xC0000005，源码/打包均可复现；
        # 正常 GUI 关闭路径不变）。与 TA_QT_ORIGIN_SMOKE 的处理一致。
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:               # noqa: BLE001
            pass
        os._exit(0 if self._export_smoke_result else 1)

    def _maybe_schedule_export_smoke(self):
        if os.environ.get("TA_QT_EXPORT_SMOKE"):
            QtCore.QTimer.singleShot(0, self._run_export_smoke)

    # ---- TA_QT_DIFFERENCE_SMOKE（打包 exe 相减对话框冒烟；仅测试用）----
    def _run_difference_smoke(self):
        """Open the scaled-difference dialog from two env paths, report JSON."""
        raw = (os.environ.get("TA_QT_DIFFERENCE_SMOKE") or "").strip()
        out_path = os.environ.get("TA_QT_DIFFERENCE_SMOKE_OUT")
        payload = {"ok": False, "error": None}
        try:
            paths = [part for part in raw.split(os.pathsep) if part]
            if len(paths) != 2:
                raise ValueError(
                    "TA_QT_DIFFERENCE_SMOKE needs two paths separated by %r"
                    % os.pathsep)
            self.load_paths(paths, show_errors=False)
            opened = [item for item in self.data.files
                      if getattr(item, "path", None)]
            if len(opened) < 2:
                raise RuntimeError("loading the smoke files failed")
            dialog = self.open_scaled_difference(datasets=opened[-2:])
            if dialog is None:
                raise RuntimeError("the scaled-difference dialog did not open")
            dialog.set_scales(2.0, 0.0)
            difference = dialog.update_difference()
            QtWidgets.QApplication.processEvents()
            payload = {
                "ok": difference is not None,
                "error": None,
                "rows": int(difference.shape[0]) if difference is not None else 0,
                "cols": int(difference.shape[1]) if difference is not None else 0,
                "finite": int(np.isfinite(difference).sum())
                if difference is not None else 0,
                "title": dialog.difference_title.text(),
                "scale_a": dialog.scale_a_edit.text(),
                "scale_b": dialog.scale_b_edit.text(),
            }
            dialog.close()
        except Exception as exc:        # noqa: BLE001 - smoke must never hang
            payload = {"ok": False, "error": str(exc)}
        if out_path:
            try:
                with open(out_path, "w", encoding="utf-8") as handle:
                    json.dump(payload, handle, ensure_ascii=False)
            except Exception:           # noqa: BLE001
                pass
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:               # noqa: BLE001
            pass
        os._exit(0 if payload.get("ok") else 1)

    def _maybe_schedule_difference_smoke(self):
        if os.environ.get("TA_QT_DIFFERENCE_SMOKE"):
            QtCore.QTimer.singleShot(0, self._run_difference_smoke)


    def _prepare_origin_export(self, plot_key):
        """Snapshot plot data before handing the COM work to a worker thread."""
        if self.data.dataset is None:
            return None
        unit = self._signal_ylabel()
        stem = os.path.splitext(os.path.basename(self.data.dataset.name))[0]
        if plot_key == "heatmap":
            times = np.asarray(self.data.dataset.times, dtype=float).copy()
            wavelengths = np.asarray(self.data.dataset.wavelengths,
                                     dtype=float).copy()
            z = (np.asarray(self.data.dataset.data, dtype=float)
                 * self.view.unit_scale)
            columns = [wavelengths] + [z[:, idx] for idx in range(times.size)]
            names = ["Wavelength"] + ["%.6g ps" % value for value in times]
            units = ["nm"] + [unit] * times.size
            axes = ["x"] + ["y"] * times.size
            title = "%s_Heatmap" % stem
        elif plot_key == "kinetics":
            unit = ("a.u." if self._norm_active("tr")
                    else self._signal_ylabel())
            curves = []
            for x, y, label in self.retained.curves:
                if label not in self.retained.tr_hidden:
                    curves.append((
                        np.asarray(x).copy(),
                        self._apply_tr_norm(
                            np.asarray(y).copy() * self.view.unit_scale,
                            np.asarray(x).copy(), label),
                        label, unit))
            current_label = self._current_tr_label()
            if (self.view.show_current_tr
                    and not self._current_curve_hidden("tr")):
                current_times = self._current_tr_times().copy()
                curves.append((
                    current_times,
                    self._apply_tr_norm(self._current_tr_values().copy(),
                                        current_times),
                    current_label, unit))
            columns, names, units, axes = self._origin_curve_columns(curves, "Time")
            title = "%s_Kinetics" % stem
        elif plot_key == "spectrum":
            curves = [(x.copy(), y, label,
                       "a.u." if self._spectrum_norm_factor(label) is not None else unit)
                      for x, y, label in self._retained_bl_for_plot()
                      if label not in self.retained.bl_hidden]
            current_label = self._current_bl_label()
            if (self.view.show_current_bl
                    and not self._current_curve_hidden("bl")):
                current_wl = np.asarray(
                    self.data.dataset.wavelengths).copy()
                curves.append((
                    current_wl,
                    self._apply_bl_norm(
                        self._current_bl_values() * self.view.unit_scale),
                    current_label,
                    "a.u." if self._spectrum_norm_factor() is not None else unit))
            columns, names, units, axes = self._origin_curve_columns(
                curves, "Wavelength")
            title = "%s_Spectrum" % stem
        else:
            return None
        if not columns:
            return None
        return title, columns, names, units, axes

    # ---- Origin COM 诊断 / 重试（实现见 ui_qt/origin_export.py）----
    _ORIGIN_TRANSIENT_HRESULTS = origin_export.TRANSIENT_HRESULTS
    _ORIGIN_RETRY_DELAYS = origin_export.RETRY_DELAYS
    _ORIGIN_MAX_ATTEMPTS = origin_export.MAX_ATTEMPTS
    _ORIGIN_READY_TIMEOUT = origin_export.READY_TIMEOUT
    _ORIGIN_READY_INTERVAL = origin_export.READY_INTERVAL
    # v3.3.9：Origin COM 在隔离子进程执行，父进程只负责起进程/读结果。
    _ORIGIN_HELPER_TIMEOUT = 180.0
    _ORIGIN_HELPER_ENV = "TA_ORIGIN_HELPER"
    _ORIGIN_REQUEST_ENV = "TA_ORIGIN_HELPER_REQUEST"
    _ORIGIN_RESULT_ENV = "TA_ORIGIN_HELPER_RESULT"
    _ORIGIN_LOG_ENV = "TA_ORIGIN_HELPER_LOG"

    def _origin_log_path(self):
        """Origin 导出诊断日志：prefs 目录（用户可访问），否则 %TEMP%。"""
        return origin_export.default_log_path()

    def _origin_log(self, text):
        """Append one diagnostic line; fall back to %TEMP% when prefs is read-only."""
        path = origin_export.append_log(text, self._origin_log_path())
        if path:
            self._origin_log_actual = path
        return path

    @staticmethod
    def _origin_error_details(exc):
        """Exception -> {message,type,hresult}（pywintypes.com_error 带 .hresult）。"""
        return origin_export.error_details(exc)

    @classmethod
    def _origin_is_transient(cls, exc):
        """True for COM busy/rejected + Origin-not-ready errors worth retrying."""
        return origin_export.is_transient(exc)

    def _origin_probe_ready(self, op):
        """One non-invasive readiness probe: org_ver() + get_show()."""
        return origin_export.probe_ready(op)

    def _origin_wait_until_ready(self, op, timeout=None, interval=None):
        """Poll Origin readiness after launch; COM rejected counts as not ready."""
        return origin_export.wait_until_ready(
            op, self._origin_log, timeout=timeout, interval=interval,
            probe=self._origin_probe_ready)

    def _origin_run_with_retry(self, action, label="Origin export"):
        """Run one COM sequence; transient busy errors get retries (v3.1.2 口径)."""
        return origin_export.run_with_retry(action, self._origin_log,
                                            label=label)

    def _origin_ensure_application(self, op):
        """First export: attach + force lazy launch + wait ready（每次导出只跑一次）。"""
        warnings_made = origin_export.ensure_application(op, self._origin_log)
        self._origin_attach_warnings = list(warnings_made)
        return warnings_made

    def _origin_write_with_launch(self, op, payload):
        warnings_made = self._origin_ensure_application(op)
        worksheet = self._origin_write_columns(op, *payload)
        return warnings_made, worksheet

    def _origin_export_sync(self, plot_key, payload=None):
        """In-process COM export（**仅诊断/历史工具用**，GUI 生产路径不调用）。

        v3.3.9 起 GUI 导出统一走 :meth:`_origin_export_isolated_sync`：COM 在
        helper 子进程执行，`_OriginExt.pyd` 的 native crash 不再杀死主程序。
        本方法保留给 `tools/check_ui_qt_origin.py` 的历史断言（该工具本身是诊断
        进程，可接受 COM 崩溃风险）。
        """
        if payload is None:
            payload = self._prepare_origin_export(plot_key)
        result = origin_export.export(payload, plot_key,
                                      log_path=self._origin_log_path())
        self._origin_last_attempts = result.get("attempts") or 0
        self._origin_last_result = result
        if result.get("log"):
            self._origin_log_actual = result["log"]
        return result

    def _origin_release(self, label="Origin"):
        """Release the COM application reference before process/thread exit."""
        return origin_export.detach(self._origin_log)

    # ------------------------------------------------------------------ #
    # v3.3.9：Origin COM 进程隔离（GUI 内不再调用 COM）
    # ------------------------------------------------------------------ #
    @staticmethod
    def _origin_helper_source_dir():
        """源码模式 helper 的 package 根（.../v2/src）；打包模式不需要。"""
        return os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))))

    def _origin_helper_command(self):
        """helper 子进程命令：打包 exe 复用自身；源码用 python -m ta_analyzer。"""
        if getattr(sys, "frozen", False):
            return [sys.executable]
        return [sys.executable, "-m", "ta_analyzer"]

    def _origin_helper_environment(self, request_path, result_path):
        """helper 子进程环境：剥离 GUI/冒烟钩子，传入请求/结果/日志协议。"""
        env = os.environ.copy()
        for key in list(env):
            if key.startswith("TA_QT_") or key.startswith("TA_ORIGIN_HELPER"):
                env.pop(key, None)
        env["MPLBACKEND"] = "Agg"
        env[self._ORIGIN_HELPER_ENV] = "1"
        env[self._ORIGIN_REQUEST_ENV] = request_path
        env[self._ORIGIN_RESULT_ENV] = result_path
        env[self._ORIGIN_LOG_ENV] = self._origin_log_path()
        if not getattr(sys, "frozen", False):
            src_dir = self._origin_helper_source_dir()
            existing = env.get("PYTHONPATH") or ""
            env["PYTHONPATH"] = (src_dir + os.pathsep + existing
                                 if existing else src_dir)
        return env

    @staticmethod
    def _origin_helper_exit_text(code):
        """子进程退出码 -> 可读文本（Windows crash 按 0x 显示）。"""
        if code is None:
            return "unknown"
        if code < 0:
            return "0x%08X" % (code & 0xFFFFFFFF)
        if code > 0x7FFFFFFF:
            return "0x%08X" % code
        return str(code)

    @staticmethod
    def _origin_default_result(log_path):
        return {"ok": False, "error": None, "type": None, "hresult": None,
                "traceback": None, "title": None, "columns": None,
                "elapsed_ms": None, "attempts": 0, "log": log_path,
                "warnings": [], "helper": True, "helper_exit": None,
                "helper_output": None}

    def _origin_run_helper(self, request, timeout=None):
        """把 request 序列化后交给 helper 子进程，返回结果 dict（永不抛）。

        request = {plot_key, payload, selftest}；父进程不做任何 COM 调用。
        子进程崩溃/挂起/结果缺失都会合成可读失败结果（OriginHelper*）。
        """
        started = time.perf_counter()
        log_path = self._origin_log_path()
        result = self._origin_default_result(log_path)
        temp_dir = None
        try:
            temp_dir = tempfile.mkdtemp(prefix="ta_origin_export_")
            request_path = os.path.join(temp_dir, "request.pkl")
            result_path = os.path.join(temp_dir, "result.json")
            with open(request_path, "wb") as handle:
                pickle.dump(request, handle, protocol=4)
            env = self._origin_helper_environment(request_path, result_path)
            if timeout is None:
                timeout = float(self._ORIGIN_HELPER_TIMEOUT)
            creationflags = (subprocess.CREATE_NO_WINDOW
                             if os.name == "nt" else 0)
            try:
                # A descendant can keep a pipe open after the helper exits.
                # With file output the timeout only waits for the helper itself.
                with tempfile.TemporaryFile() as output:
                    try:
                        completed = subprocess.run(
                            self._origin_helper_command(), env=env,
                            timeout=float(timeout), stdout=output,
                            stderr=subprocess.STDOUT,
                            creationflags=creationflags)
                    finally:
                        try:
                            size = os.fstat(output.fileno()).st_size
                            output.seek(max(0, size - 4000))
                            result["helper_output"] = output.read(4000).decode(
                                "utf-8", "replace").strip() or None
                        except OSError:
                            pass  # Diagnostics must not mask the helper result.
            except subprocess.TimeoutExpired:
                result.update({
                    "type": "OriginHelperTimeout",
                    "error": ("Origin export helper timed out after %.0f s. "
                              "Origin may be busy or waiting for a dialog."
                              % float(timeout))})
                self._origin_log(
                    "Origin helper TIMEOUT after %.0fs (%s)"
                    % (float(timeout), request.get("plot_key")))
                return result
            except Exception as exc:        # noqa: BLE001 - 起子进程失败
                details = origin_export.error_details(exc)
                result.update({
                    "type": "OriginHelperStartError",
                    "error": "Unable to start Origin export helper: %s"
                             % (details["message"] or exc),
                    "traceback": traceback.format_exc()})
                self._origin_log("Origin helper start FAILED: %s"
                                 % (details["message"] or exc))
                return result
            result["helper_exit"] = completed.returncode
            payload = None
            if os.path.isfile(result_path):
                try:
                    with open(result_path, "r", encoding="utf-8") as handle:
                        payload = json.load(handle)
                except Exception as exc:    # noqa: BLE001 - 结果文件损坏
                    self._origin_log("Origin helper result unreadable: %s"
                                     % exc)
            if isinstance(payload, dict):
                merged = dict(payload)
                for key, default in (("warnings", []), ("attempts", 0),
                                     ("error", None), ("type", None),
                                     ("hresult", None), ("traceback", None),
                                     ("title", None), ("columns", None),
                                     ("elapsed_ms", None)):
                    merged.setdefault(key, default)
                if not merged.get("log"):
                    merged["log"] = log_path
                merged["helper"] = True
                merged["helper_exit"] = completed.returncode
                if result.get("helper_output"):
                    merged["helper_output"] = result["helper_output"]
                result = merged
            else:
                exit_text = self._origin_helper_exit_text(
                    completed.returncode)
                crashed = completed.returncode not in (0, 1, 2, 3)
                result.update({
                    "type": ("OriginHelperCrash" if crashed
                             else "OriginHelperError"),
                    "error": (
                        "Origin export helper crashed (exit code %s)."
                        % exit_text if crashed else
                        "Origin export helper exited without a result "
                        "(exit code %s)." % exit_text)})
            if not result.get("ok"):
                self._origin_log(
                    "Origin isolated export FAILED: type=%s exit=%s error=%s"
                    % (result.get("type"),
                       self._origin_helper_exit_text(completed.returncode),
                       result.get("error")))
            return result
        except Exception as exc:        # noqa: BLE001 - 父进程侧异常不外溢
            details = origin_export.error_details(exc)
            result.update({"type": "OriginHelperError",
                           "error": "Origin export helper failed: %s"
                                    % (details["message"] or exc),
                           "traceback": traceback.format_exc()})
            self._origin_log("Origin helper unexpected error: %s"
                             % (details["message"] or exc))
            return result
        finally:
            elapsed = round((time.perf_counter() - started) * 1000.0, 1)
            if result.get("elapsed_ms") is None:
                result["elapsed_ms"] = elapsed
            result["helper_elapsed_ms"] = elapsed
            if temp_dir is not None:
                shutil.rmtree(temp_dir, ignore_errors=True)

    def _origin_export_isolated_sync(self, plot_key, payload=None,
                                     selftest=False):
        """GUI 生产路径：把数据快照交给 helper 子进程导出（父进程无 COM）。"""
        if selftest:
            return self._origin_run_helper(
                {"plot_key": plot_key or "selftest",
                 "payload": None, "selftest": True})
        if payload is None:
            payload = self._prepare_origin_export(plot_key)
        return self._origin_run_helper(
            {"plot_key": plot_key, "payload": payload, "selftest": False})

    def _origin_helper_selftest_sync(self):
        """打包/冒烟用：验证 helper 启动-回传链路（不触碰 COM/Origin）。"""
        return self._origin_export_isolated_sync("selftest", selftest=True)

    def _origin_export_finished(self, result):
        """Restore the export state and report the result on the main thread."""
        self._origin_export_busy = False
        self._origin_last_result = result if isinstance(result, dict) else None
        if isinstance(result, dict) and result.get("ok"):
            suffix = ("  (new Origin window)" if result.get(
                "dedicated_instance") else "")
            self.show_toast("Origin Export: %s (%d columns, %.0f ms)%s"
                            % (result.get("title"), result.get("columns") or 0,
                               result.get("elapsed_ms") or 0.0, suffix))
            return
        if isinstance(result, dict):
            details = result
        else:
            details = {"error": str(result), "type": None, "hresult": None,
                       "traceback": None, "log": self._origin_log_path()}
        self.show_toast("Origin Export: failed.")
        error_text = str(details.get("error") or "Unknown error")
        lines = [error_text]
        if details.get("partial_worksheet") or details.get("type") in (
                "OriginHelperCrash", "OriginHelperTimeout", "OriginHelperError"):
            lines.append("Check Origin for an incomplete worksheet before retrying.")
        if details.get("type") in ("OriginNotReadyError", "OriginHelperTimeout"):
            lines.append("Wait for Origin to finish starting and close any "
                         "dialogs in Origin before retrying.")
        diagnostics = []
        if details.get("type") or details.get("hresult"):
            diagnostics.append("Error: %s%s" % (
                details.get("type") or "Error",
                (" (hresult %s)" % details["hresult"])
                if details.get("hresult") else ""))
        exit_text = details.get("helper_exit")
        if exit_text is not None:
            diagnostics.append("Helper exit code: %s"
                               % self._origin_helper_exit_text(exit_text))
        helper_output = str(details.get("helper_output") or "").strip()
        if helper_output:
            diagnostics.extend(["Helper output (tail):", helper_output])
        diagnostics.extend(["Export log:",
                            str(details.get("log") or self._origin_log_path())])
        if details.get("traceback"):
            diagnostics.append(details["traceback"])
        dialog = QtWidgets.QMessageBox(
            QtWidgets.QMessageBox.Warning, "Origin Export", "\n\n".join(lines),
            QtWidgets.QMessageBox.Ok, self)
        dialog.setTextFormat(QtCore.Qt.PlainText)
        dialog.setDetailedText("\n".join(diagnostics))
        dialog.setModal(False)
        dialog.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        dialog.show()

    def _export_data_to_origin(self, plot_key):
        """Send data to Origin without blocking the Qt event loop (v1 同）。"""
        if self.data.dataset is None:
            self.show_toast("Origin Export: open a CSV file first.")
            return False
        if self._origin_export_busy:
            self.show_toast("Origin Export: an export is still in progress.")
            return False
        # 先同步检查 originpro 是否可用：只查 import spec，**不 import**
        # （v3.3.9 起 GUI 进程不加载 OriginExt/_OriginExt.pyd，COM 只在 helper
        # 子进程执行）；不可用环境给出状态提示且不启动线程。
        try:
            origin_available = (
                importlib.util.find_spec("originpro") is not None)
        except (ImportError, ValueError):
            origin_available = False
        if not origin_available:
            self.show_toast(
                "Origin Export: the originpro package is not installed.")
            return False
        payload = self._prepare_origin_export(plot_key)
        if payload is None:
            self.show_toast("Origin Export: no visible data curves to export.")
            return False
        self._origin_export_busy = True
        self.show_toast("Origin Export: sending %s to Origin..." % plot_key,
                        duration=0)

        def worker():
            # v3.3.9：GUI 进程不做任何 COM 调用——只起 helper 子进程并读结果。
            # Origin/_OriginExt.pyd 的 native crash 因此不可能杀死主窗口。
            try:
                result = self._origin_export_isolated_sync(plot_key, payload)
            except Exception as exc:        # noqa: BLE001 - 兜底不外溢
                details = origin_export.error_details(exc)
                result = {
                    "ok": False,
                    "type": "OriginHelperError",
                    "error": "Origin export failed unexpectedly: %s"
                             % (details["message"] or exc),
                    "traceback": traceback.format_exc()}
            try:
                self.origin_export_finished.emit(result)
            except Exception:       # noqa: BLE001
                pass

        try:
            threading.Thread(target=worker, name="OriginExport",
                             daemon=True).start()
        except Exception as exc:        # noqa: BLE001 - worker could not start
            self._origin_export_finished({
                "ok": False, "type": "OriginHelperStartError",
                "error": "Unable to start the Origin export: %s" % exc,
                "traceback": traceback.format_exc()})
            return False
        self._journal("export", "export_origin",
                      "Export to Origin: %s" % plot_key,
                      {"plot": plot_key,
                       "curves": len((payload or {}).get("columns") or [])
                       if isinstance(payload, dict) else 0},
                      detail="background export started")
        return True

    # ---- TA_QT_ORIGIN_SMOKE（打包 exe Origin 导出冒烟；仅测试用）----
    def _origin_smoke_keys(self):
        raw = (os.environ.get("TA_QT_ORIGIN_SMOKE") or "").strip()
        if not raw:
            return []
        if raw.lower() in ("auto", "all", "auto_three", "1", "yes"):
            return ["spectrum", "kinetics", "heatmap"]
        return [raw]

    def _finish_origin_smoke(self, code):
        # 仅测试钩子：导出/JSON 已完成，直接 os._exit 规避 OriginExt 在
        # 解释器退出阶段 Detach 的 COM 偶发 access violation（Windows）。
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:       # noqa: BLE001
            pass
        os._exit(int(code))

    def _write_origin_smoke_payload(self, out_path, payload):
        """把冒烟结果 JSON 写盘（失败只记日志，不改变退出码）。"""
        if not out_path:
            out_path = os.path.join(tempfile.gettempdir(),
                                    "ta_origin_smoke.json")
        try:
            directory = os.path.dirname(os.path.abspath(out_path))
            if directory:
                os.makedirs(directory, exist_ok=True)
            with open(out_path, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
        except Exception as exc:        # noqa: BLE001
            self._origin_log("origin smoke JSON write failed: %s" % exc)
        return out_path

    def _run_origin_smoke(self):
        """自动导出一次/三条并把诊断 JSON 写盘，然后退出（打包实测用）。

        v3.3.9 起走隔离 runner（GUI 进程不调用 COM）；`selftest` 模式不触碰
        COM/Origin，只验证打包 exe 的 helper 启动/回传链路。
        """
        raw = (os.environ.get("TA_QT_ORIGIN_SMOKE") or "").strip()
        out_path = os.environ.get("TA_QT_ORIGIN_SMOKE_OUT")
        if raw.lower() == "selftest":
            result = self._origin_helper_selftest_sync()
            ok = bool(result.get("ok"))
            payload = {"ok": ok, "mode": "selftest", "selftest": True,
                       "result": result}
            payload.update(result)
            self._write_origin_smoke_payload(out_path, payload)
            self._finish_origin_smoke(0 if ok else 1)
            return
        keys = self._origin_smoke_keys()
        if not keys:
            return
        csv_path = os.environ.get("TA_QT_ORIGIN_SMOKE_CSV")
        if (self.data.dataset is None and csv_path
                and os.path.isfile(csv_path)):
            self.load_paths([csv_path], show_errors=False)
        results = []
        for key in keys:
            results.append(self._origin_export_isolated_sync(key))
        ok = bool(results) and all(item.get("ok") for item in results)
        payload = {"ok": ok, "mode": os.environ.get("TA_QT_ORIGIN_SMOKE"),
                   "results": results}
        if len(results) == 1:
            payload.update(results[0])
            payload["key"] = keys[0]
        self._write_origin_smoke_payload(out_path, payload)
        self._finish_origin_smoke(0 if ok else 1)

    def _maybe_schedule_origin_smoke(self):
        if os.environ.get("TA_QT_ORIGIN_SMOKE"):
            QtCore.QTimer.singleShot(0, self._run_origin_smoke)

    # ================================================================== #
    # B4：项目 .tas（v1 3047-3444 的 Qt 版）
    # ================================================================== #
    def _window_title_default(self):
        return "TA Data Viewer"

    def _set_window_title_for_project(self, path):
        if path:
            self.setWindowTitle("TA Data Viewer — %s" % os.path.basename(path))
        else:
            self.setWindowTitle(self._window_title_default())

    def _project_payload(self, target_path=None):
        """Build a portable snapshot for the project JSON writer."""
        target = (target_path or self.project_path
                  or os.path.join(os.getcwd(), "project.tas"))
        base_dir = os.path.dirname(os.path.abspath(target))

        def as_range(value):
            if value is None:
                return None
            try:
                return [float(value[0]), float(value[1])]
            except (TypeError, ValueError, IndexError):
                return None

        def curve_data(items, which, origins):
            result = []
            for x, y, label in items:
                x_arr = np.asarray(x, dtype=float).ravel()
                y_arr = np.asarray(y, dtype=float).ravel()
                result.append({
                    "x": [float(v) if np.isfinite(v) else None
                          for v in x_arr],
                    "y": [float(v) if np.isfinite(v) else None
                          for v in y_arr],
                    "label": str(label),
                })
                if origins and origins.get(label):
                    result[-1]["origin"] = origins[label]
                recipe = self.retained.recipes[which].get(label)
                if recipe is not None:
                    result[-1]["extraction"] = recipe
            return result

        source_files = [item for item in self.data.files
                        if not getattr(item, "is_derived", False)]
        sources = []
        for item in source_files:
            path = getattr(item, "path", None)
            if not path:
                continue
            node_id = self._ensure_node_id(item)
            record = getattr(item, "source_record", None) or source_file_record(path)
            sources.append({
                "id": node_id,
                "name": item.name,
                "path": record["path"],
                "rel_path": _relative_or_absolute(record["path"], base_dir),
                "size": record["size"],
                "mtime": record["mtime"],
                "sha256": record["sha256"],
            })
        current_node = None
        if self.data.dataset is not None:
            current_node = (getattr(self.data.dataset, "node_id", None)
                            or self._ensure_node_id(self.data.dataset))
        current_index = None
        if (self.data.dataset is not None
                and not getattr(self.data.dataset, "is_derived", False)):
            current_index = next(
                (i for i, item in enumerate(source_files)
                 if item is self.data.dataset), None)
        payload = {
            "format": "TA Analyzer Project",
            "version": "2.1",
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "files": [entry["rel_path"] for entry in sources],
            "sources": sources,
            "current_node": current_node,
            "current_index": current_index,
            "pipeline": self.pipeline,
            "journal": journal_core.entries_from_payload(self.state.journal),
            "batches": self.state.pipeline.batches,
            "kinetics_fits": self.state.kinetics_fits,
            "global_kinetics_fits": self.state.global_kinetics_fits,
            "batch_options": batch_core.normalize_options(
                self.state.pipeline.batch_options),
            "retained_kinetics": curve_data(
                self.retained.curves, "tr", self.retained.tr_origins),
            "retained_spectra": curve_data(
                self.retained.spectra, "bl", self.retained.bl_origins),
            "settings": {
                "cmap_name": self.view.cmap_name,
                "unit_scale": self.view.unit_scale,
                "wl_mode": self.view.wl_mode,
                "plot_theme": self.plot_style,
                "tr_scale": self.view.tr_scale,
                "tr_plot_style": self.view.tr_plot_style,
                "chirp_kinetics_mode": self.chirp_kinetics_mode,
                "heatmap_mode": self.view.heatmap_mode,
                "heatmap_time_scale": self.view.heatmap_time_scale,
                "vmin": self.ranges.vmin,
                "vmax": self.ranges.vmax,
                "tr_xlim": as_range(self.ranges.tr_xlim),
                "tr_ylim": as_range(self.ranges.tr_ylim),
                "bl_xlim": as_range(self.ranges.bl_xlim),
                "bl_ylim": as_range(self.ranges.bl_ylim),
                "show_current_kinetics": bool(self.view.show_current_tr),
                "show_current_spectrum": bool(self.view.show_current_bl),
            },
        }
        # 普通点选不写流水线，保存实际视图的采样点以便正确恢复比例。
        if self.data.dataset is not None and self._norm_active("bl"):
            payload["settings"]["spectrum_selection"] = {
                "wl_idx": int(self.data.wl_idx), "t_idx": int(self.data.t_idx),
            }
        if (self._norm_active("tr")
                or self._tr_view_dataset() is not self.data.dataset):
            payload["settings"]["kinetics_selection"] = self._kinetics_selection()
        return payload

    def _set_project_settings(self, settings):
        """Apply saved display settings and synchronize the Qt widgets."""
        settings = settings if isinstance(settings, dict) else {}
        from .theme import CMAP_CHOICES

        cmap_name = settings.get("cmap_name")
        if cmap_name:
            try:
                import matplotlib

                if cmap_name in matplotlib.colormaps:
                    self.view.cmap_name = str(cmap_name)
            except Exception:       # noqa: BLE001 - matplotlib 不可用就走白名单
                if cmap_name in CMAP_CHOICES:
                    self.view.cmap_name = str(cmap_name)
        if settings.get("unit_scale") in (UNIT_OD, UNIT_MOD):
            self.view.unit_scale = float(settings["unit_scale"])
        if settings.get("wl_mode") in ("nm", "eV"):
            self.view.wl_mode = settings["wl_mode"]
        if settings.get("plot_theme") in (
                "Original Modern", "Nature Classic", "Nature Bright",
                "Nature Muted"):
            self.plot_style = settings["plot_theme"]
            self._sync_plot_style_actions()
        if settings.get("tr_scale") in ("linear", "log"):
            self.view.tr_scale = settings["tr_scale"]
        if settings.get("tr_plot_style") in ("line", "line_marker", "marker"):
            self.view.tr_plot_style = settings["tr_plot_style"]
        if settings.get("chirp_kinetics_mode") in ("common", "individual"):
            self.chirp_kinetics_mode = settings["chirp_kinetics_mode"]
        if settings.get("heatmap_mode") in ("common", "individual"):
            self.view.heatmap_mode = settings["heatmap_mode"]
        if settings.get("heatmap_time_scale") in ("log", "linear"):
            self.view.heatmap_time_scale = settings["heatmap_time_scale"]
        # Qt 项目可携带（v1 payload 不含）主题/语言扩展键；缺省不改变当前值。
        theme = settings.get("theme")
        if theme in ("light", "dark"):
            self.set_theme(theme, persist=False)
        lang = settings.get("lang")
        if lang in ("EN", "ZH"):
            self.set_language(lang)
        self.view.show_current_tr = bool(
            settings.get("show_current_kinetics", True))
        self.view.show_current_bl = bool(
            settings.get("show_current_spectrum", True))
        self.controls_panel.set_cmap(self.view.cmap_name)
        self._sync_toolbars()
        self._update_status()

    def _restore_project_views(self, settings):
        settings = settings if isinstance(settings, dict) else {}

        def valid_range(value):
            try:
                pair = (float(value[0]), float(value[1]))
                return (pair if np.isfinite(pair).all() and pair[0] < pair[1]
                        else None)
            except (TypeError, ValueError, IndexError):
                return None

        self.ranges.vmin = settings.get("vmin")
        self.ranges.vmax = settings.get("vmax")
        for name in ("vmin", "vmax"):
            value = getattr(self.ranges, name)
            if value is not None:
                try:
                    finite = bool(np.isfinite(float(value)))
                except (TypeError, ValueError):
                    finite = False
                if not finite:
                    setattr(self.ranges, name, None)
        self.ranges.tr_xlim = valid_range(settings.get("tr_xlim"))
        self.ranges.tr_ylim = valid_range(settings.get("tr_ylim"))
        self.ranges.bl_xlim = valid_range(settings.get("bl_xlim"))
        self.ranges.bl_ylim = valid_range(settings.get("bl_ylim"))
        # 显式 Y 范围是用户保存的视图，恢复后关闭「自动跟随当前曲线」，
        # 否则紧随其后的 redraw_all 会立刻把它覆盖掉（v1 的 latent quirk）。
        if self.ranges.tr_ylim is not None:
            self.ranges.auto_lock_tr = False
            self.ranges.lock_all_tr = False
        if self.ranges.bl_ylim is not None:
            self.ranges.auto_lock_bl = False
            self.ranges.lock_all_bl = False

    def _write_project(self, path):
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(self._project_payload(path), handle, ensure_ascii=False,
                      indent=2, allow_nan=False, default=json_safe)
        self.project_path = os.path.abspath(path)
        self._set_window_title_for_project(self.project_path)
        self._journal("project", "save_project",
                      "Saved project %s" % os.path.basename(str(path)),
                      {"path": self.project_path,
                       "files": len(self.data.files),
                       "steps": len(self.pipeline),
                       "journal": len(self.state.journal),
                       "batches": len(self.state.pipeline.batches)},
                      targets=self._file_targets([path]))

    def new_project(self, confirm=True):
        """Clear current files/record and start from scratch（v1 new_project）。"""
        if ((self.data.files or self.state.kinetics_fits or self.state.global_kinetics_fits) and confirm
                and QtWidgets.QMessageBox.question(
                    self, "New Project",
                    "Clear the current files and start a new project?")
                != QtWidgets.QMessageBox.Yes):
            return None
        self._close_kinetics_fit_dialog()
        self._close_global_kinetics_fit_dialog()
        self.state.kinetics_fits = []
        self.state.global_kinetics_fits = []
        self.data.files = []
        self.data.dataset = None
        self.data.wl_idx = None
        self.data.t_idx = None
        self.data.tr_dataset = None
        self.data.tr_wl_idx = None
        self.data.tr_t_idx = None
        self.retained.curves = []
        self.retained.spectra = []
        self.retained.tr_origins = {}
        self.retained.bl_origins = {}
        self.retained.recipes = {"tr": {}, "bl": {}}
        self.retained.tr_selected.clear()
        self.retained.tr_hidden.clear()
        self.retained.bl_selected.clear()
        self.retained.bl_hidden.clear()
        self.project_path = None
        self._reset_pipeline_state()
        self.state.journal = []
        self.state.pipeline.batches = []
        self.state.pipeline.batch_options = {}
        self._reset_undo_history()
        self.view.show_crosshair = False
        self.ranges.vmin = None
        self.ranges.vmax = None
        self.ranges.tr_xlim = None
        self.ranges.tr_ylim = None
        self.ranges.bl_xlim = None
        self.ranges.bl_ylim = None
        self._sync_file_list()
        self.redraw_all()
        self._set_window_title_for_project(None)
        panel = getattr(self, "_pipeline_dialog", None)
        reset = getattr(panel, "reset_project_state", None)
        if callable(reset):
            try:
                reset()
            except Exception:       # noqa: BLE001 - panel may be closing
                pass
        self._journal("project", "new_project", "New project started")
        self._refresh_pipeline_history()
        return None

    def save_project(self, path=None):
        """Save to the current project path（无路径时转 Save As）。"""
        if path is None and self.project_path is None:
            return self.save_project_as()
        target = path or self.project_path
        try:
            self._write_project(target)
            table = L.get(self.lang) or L["EN"]
            self._toast_saved(
                table["toast_project_saved"].format(path=target),
                path=target)
            return target
        except Exception as exc:        # noqa: BLE001
            QtWidgets.QMessageBox.critical(
                self, "Project", "Unable to save project:\n%s" % exc)
            return None

    def save_project_as(self, path=None):
        if path is None:
            default_name = "TA_project.tas"
            if self.data.dataset is not None:
                default_name = ("%s_project.tas"
                                % self._default_dataset_stem())
            path = self._ask_save_path(
                "Save TA Project", default_name,
                self.PROJECT_SAVE_FILTER, ".tas")
        if not path:
            return None
        if not os.path.splitext(path)[1]:
            path += ".tas"
        return self.save_project(path)

    def open_project(self, path=None, show_notes=True):
        """Open a .tas project (v1 open_project 的 Qt 版）。"""
        if path is None:
            path = self._ask_open_path("Open TA Project",
                                       self.PROJECT_OPEN_FILTER)
        if not path:
            return None
        try:
            with open(path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
            if payload.get("format") != "TA Analyzer Project":
                raise ValueError("This file is not a TA Analyzer project.")
        except Exception as exc:        # noqa: BLE001
            QtWidgets.QMessageBox.critical(
                self, "Project", "Unable to open project:\n%s" % exc)
            return None
        return self._open_project_payload(payload, path,
                                          show_notes=show_notes)

    def _open_project_payload(self, payload, path, show_notes=True):
        """Restore files/pipeline/views/retained/settings from a payload."""
        self._close_kinetics_fit_dialog()
        self._close_global_kinetics_fit_dialog()
        base_dir = os.path.dirname(os.path.abspath(path))
        self._reset_pipeline_state()
        self._reset_undo_history()
        pipeline = [step for step in (payload.get("pipeline") or [])
                    if isinstance(step, dict)]
        source_meta = [entry for entry in (payload.get("sources") or [])
                       if isinstance(entry, dict)]
        self._seed_node_ids([step.get("id") for step in pipeline])
        self._seed_node_ids([entry.get("id") for entry in source_meta])
        self.state.kinetics_fits = self._read_kinetics_fit_records(
            payload.get("kinetics_fits"))
        self.state.global_kinetics_fits = self._read_global_kinetics_fit_records(
            payload.get("global_kinetics_fits"))
        self._seed_node_ids(record["source"].get("node") for records in
                            (self.state.kinetics_fits, self.state.global_kinetics_fits)
                            for record in records)

        loaded, missing, changed = [], [], []
        if source_meta:
            for entry in source_meta:
                csv_path = self._resolve_source_path(entry, base_dir)
                try:
                    dataset = Dataset(csv_path)
                except Exception:       # noqa: BLE001 - 文件缺失/损坏要可读
                    missing.append(csv_path)
                    continue
                dataset.node_id = entry.get("id") or self._new_node_id("s")
                dataset.source_record = source_file_record(
                    csv_path, use_cache=False)
                self._node_ids.add(dataset.node_id)
                loaded.append(dataset)
                recorded_hash = entry.get("sha256")
                if recorded_hash and dataset.source_record["sha256"] != recorded_hash:
                    changed.append(os.path.basename(csv_path))
        else:
            for saved_path in payload.get("files", []):
                csv_path = (saved_path if os.path.isabs(saved_path)
                            else os.path.join(base_dir, saved_path))
                csv_path = os.path.abspath(csv_path)
                try:
                    dataset = Dataset(csv_path)
                except Exception:       # noqa: BLE001
                    missing.append(csv_path)
                    continue
                dataset.node_id = self._new_node_id("s")
                dataset.source_record = source_file_record(csv_path)
                loaded.append(dataset)

        self.data.files = loaded
        self.data.dataset = None
        self.retained.recipes = {"tr": {}, "bl": {}}
        for which, key, attribute in (
                ("tr", "retained_kinetics", "curves"),
                ("bl", "retained_spectra", "spectra")):
            curves, metadata = [], []
            for item in payload.get(key) or []:
                if not isinstance(item, dict):
                    continue
                try:
                    curves.append((np.asarray(item["x"], dtype=float),
                                   np.asarray(item["y"], dtype=float),
                                   str(item.get("label", "retained"))))
                except (KeyError, TypeError, ValueError):
                    continue
                metadata.append(item)
            curves = self._dedupe_retained_labels(curves)
            setattr(self.retained, attribute, curves)
            origins = {}
            for (_x, _y, label), item in zip(curves, metadata):
                if item.get("origin"):
                    origins[label] = str(item["origin"])
                recipe = item.get("extraction")
                if isinstance(recipe, dict) and recipe.get("profile") == which:
                    self.retained.recipes[which][label] = recipe
            setattr(self.retained, which + "_origins", origins)
        self.retained.bl_selected.clear()
        self.retained.bl_hidden.clear()

        self.pipeline = list(pipeline)
        # v3.7.0：操作日志 / 批处理记录随项目保存和恢复（旧项目缺失时为空）。
        self.state.journal = journal_core.entries_from_payload(
            payload.get("journal"))
        self._seed_node_ids(
            target["ref"] for entry in self.state.journal
            for target in entry["targets"] if target["kind"] in ("dataset", "node"))
        self._seed_node_ids(
            recipe.get("target") for recipes in self.retained.recipes.values()
            for recipe in recipes.values())
        self.state.pipeline.batches = [
            record for record in (payload.get("batches") or [])
            if isinstance(record, dict)]
        self.state.pipeline.batch_options = batch_core.normalize_options(
            payload.get("batch_options"))
        stale_panel = getattr(self, "_pipeline_dialog", None)
        if stale_panel is not None and hasattr(stale_panel, "_options_loaded"):
            stale_panel.reset_project_state()
        replay_report, replay_error = [], None
        if self.pipeline:
            node_map = {item.node_id: item for item in loaded if item.node_id}
            try:
                created, replay_report = apply_pipeline_steps(
                    node_map, self.pipeline, skip_missing=bool(missing))
                self.data.files = loaded + created
            except Exception as exc:    # noqa: BLE001
                replay_error = str(exc)

        settings = payload.get("settings", {})
        unavailable_curves = self._rebuild_retained_curves()
        if self.data.files:
            index = len(self.data.files) - 1
            target_id = payload.get("current_node")
            if target_id:
                found = next(
                    (i for i, item in enumerate(self.data.files)
                     if getattr(item, "node_id", None) == target_id), None)
                if found is not None:
                    index = found
            elif payload.get("current_index") is not None:
                try:
                    index = int(payload.get("current_index"))
                except (TypeError, ValueError):
                    index = len(self.data.files) - 1
                index = max(0, min(index, len(self.data.files) - 1))
            self.set_current(index)
            self._set_project_settings(settings)
            spectrum_selection = None
            if (isinstance(settings, dict) and target_id
                    and target_id == self.data.dataset.node_id):
                spectrum_selection = settings.get("spectrum_selection")
            kinetics_selection = (settings.get("kinetics_selection")
                                  if isinstance(settings, dict) else None)
            self._restore_recorded_view_state(spectrum_selection, kinetics_selection)
            self._restore_project_views(settings)
            self.redraw_all()
        else:
            self._set_project_settings(settings)
            self._sync_file_list()
            self.redraw_all()

        self.project_path = os.path.abspath(path)
        self._set_window_title_for_project(self.project_path)
        self._refresh_pipeline_panel()

        notes = []
        if unavailable_curves:
            notes.append("%d retained curve(s) kept from saved values; their "
                         "recorded input is unavailable." % len(unavailable_curves))
        if missing:
            notes.append("%d CSV file(s) were not found." % len(missing))
            notes.extend("  " + str(item) for item in missing[:5])
        if changed:
            notes.append("Source file(s) changed since the recording:\n  "
                         + "\n  ".join(changed[:5]))
        if replay_error:
            notes.append("The recorded pipeline could not be replayed:\n%s"
                         % replay_error)
        elif replay_report:
            differing = [item for item in replay_report
                         if item["status"] in ("differs", "shape-differs")]
            if differing:
                notes.append(
                    "%d of %d pipeline step(s) replayed to a different "
                    "result: %s" % (
                        len(differing), len(replay_report),
                        ", ".join("%s(%s)" % (item["id"], item["status"])
                                  for item in differing)))
        if notes and show_notes:
            QtWidgets.QMessageBox.warning(
                self, "Project",
                "Project opened with notes:\n\n" + "\n\n".join(notes))
        self._journal(
            "project", "open_project",
            "Opened project %s" % os.path.basename(str(path)),
            {"path": os.path.abspath(str(path)), "files": len(loaded),
             "missing": len(missing), "changed": len(changed),
             "replay_error": replay_error},
            status="ok" if not missing and not replay_error else "skipped",
            detail="; ".join(str(item) for item in notes[:3]))
        self._refresh_pipeline_history()
        return {
            "path": os.path.abspath(path),
            "missing": missing,
            "changed": changed,
            "replay_error": replay_error,
            "replay_report": replay_report,
            "notes": notes,
        }

    @staticmethod
    def _resolve_source_path(entry, base_dir):
        """Prefer the recorded absolute path, fall back to the relative one."""
        absolute = entry.get("path")
        relative = entry.get("rel_path")
        candidates = []
        if absolute:
            candidates.append(absolute)
        if relative:
            candidates.append(os.path.join(base_dir, relative))
        for candidate in candidates:
            if candidate and os.path.isfile(candidate):
                return os.path.abspath(candidate)
        if absolute:
            return os.path.abspath(absolute)
        if relative:
            return os.path.abspath(os.path.join(base_dir, relative))
        return ""

class _RangeDialog(QtWidgets.QDialog):
    """v1 _ask_range 的 Qt 版：两个 QDoubleSpinBox + OK/Cancel（模态）。"""

    def __init__(self, parent, title, lo, hi):
        super().__init__(parent)
        self.setObjectName("range_dialog")
        self.setWindowTitle(str(title))
        layout = QtWidgets.QVBoxLayout(self)
        hint = QtWidgets.QLabel("Type the new limits and press OK.", self)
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
        form.addRow("Min:", self.low_box)
        form.addRow("Max:", self.high_box)
        layout.addLayout(form)
        self._status = QtWidgets.QLabel("", self)
        layout.addWidget(self._status)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel,
            self)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(360, 180)

    def _accept(self):
        if self.low_box.value() >= self.high_box.value():
            self._status.setText("Min must be smaller than Max.")
            return
        self.accept()

    def low_value(self):
        return float(self.low_box.value())

    def high_value(self):
        return float(self.high_box.value())


def create_app(argv=None, theme_mode=None, lang="EN", load_paths=None):
    """Create the QApplication (if needed) plus a QtApp window.

    Returns (app, window)；--qt 入口、冒烟与真实窗口检查共用。构造前固定
    MPLBACKEND=Agg（R1：ui_qt 现在会经 make_lut 延迟 import matplotlib）。
    """
    os.environ.setdefault("MPLBACKEND", "Agg")
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication(list(sys.argv if argv is None else argv))
        app.setApplicationName("TA Data Viewer")
        app.setOrganizationName("TA Analyzer")
        try:
            app.setStyle("Fusion")
        except Exception:       # 样式不可用时退回平台默认
            pass
    window = QtApp(theme_mode=theme_mode, lang=lang, load_paths=load_paths)
    return app, window
