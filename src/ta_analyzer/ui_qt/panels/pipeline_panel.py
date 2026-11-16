# -*- coding: utf-8 -*-
"""Project operation history and batch chirp, with advanced workflow controls."""
import json
import os

import pyqtgraph  # noqa: F401  - 保证 B2 的 pyqtgraph 配置先于 QSS/图表生效
from PySide6 import QtCore, QtWidgets

from ...core import batch as batch_core
from ...core import journal as journal_core
from ...io.prefs import read_prefs, write_prefs
from .. import pipeline as pipeline_helpers
from .chirp_batch import ChirpBatch

BACKGROUND_MODE_ITEMS = (
    ("recorded", "Recorded setting"),
    ("first_n", "First N of each file"),
    ("file", "Background file per row"),
)
HISTORY_FILTERS = (
    ("all", "All"),
    ("pipeline", "Pipeline"),
    ("batch", "Batch"),
    ("average", "Averages"),
    ("view", "Views"),
    ("export", "Exports"),
    ("project", "Project"),
    ("input", "Input"),
)
HISTORY_FILTER_GROUPS = {
    "all": None,
    "pipeline": ("pipeline",),
    "batch": ("batch",),
    "average": ("average",),
    "view": ("view", "retain"),
    "export": ("export",),
    "project": ("project", "recipe", "undo"),
    "input": ("input",),
}
RECIPE_MRU_KEY = "batch_recipes"
RECIPE_MRU_LIMIT = 8


class PipelinePanel(QtWidgets.QDialog):
    """Non-modal processing-pipeline panel (v1 BaseDialog 的 Qt 版）。"""

    OBJECT_NAME = "pipeline_panel"
    TITLE = "Processing Pipeline"
    BATCH_COLUMNS = ("source", "data", "background", "chirp", "out")
    BATCH_HEADERS = ("Source", "Data file", "Background", "Chirp", "Out name")
    HISTORY_COLUMNS = ("Time", "Operation", "Input", "Result", "Status")

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self._batch_rows = []
        self._options_loaded = False
        self._refreshing_table = False
        self._refreshing_history = False
        self.setObjectName(self.OBJECT_NAME)
        self.setWindowTitle(self.TITLE)
        self.setModal(False)
        self.resize(980, 670)

        layout = QtWidgets.QVBoxLayout(self)
        title = QtWidgets.QLabel(self.TITLE, self)
        title.setObjectName("pipeline_panel_title")
        title.setStyleSheet("font-size: 14pt; font-weight: 600;")
        layout.addWidget(title)
        steps_tab = self._build_steps_tab()
        self.replay_button = self._button(
            "Rebuild Results", "pipeline_replay_button",
            lambda: self.app.replay_pipeline(keep_view=True))
        self.apply_button = self._button(
            "\u25b6 Apply to New Files...", "pipeline_apply_button",
            self._apply_to_new_files)
        self.remove_button = self._button(
            "\u2715 Remove Step", "pipeline_remove_button",
            lambda: self.app._remove_selected_pipeline_step())
        self.clear_button = self._button(
            "Clear Pipeline", "pipeline_clear_button",
            lambda: self.app.clear_pipeline())
        self.save_button = self._button(
            "Save Pipeline...", "pipeline_save_button",
            lambda: self.app.save_project_as())
        self.save_button.setToolTip("Save the pipeline and its history in a .tas project.")
        self.close_button = self._button(
            "Close", "pipeline_close_button", self.close)
        step_actions = QtWidgets.QHBoxLayout()
        for button in (self.apply_button, self.remove_button):
            step_actions.addWidget(button)
        step_actions.addStretch()
        steps_tab.layout().addLayout(step_actions)

        self.tabs = QtWidgets.QTabWidget(self)
        self.tabs.setObjectName("pipeline_tabs")
        operations, self.advanced_steps = self._with_advanced(
            self._build_history_tab(), steps_tab, "Advanced steps")
        self.tabs.addTab(operations, "Operation History")
        self.chirp_batch = ChirpBatch(self)
        batch, self.advanced_batch = self._with_advanced(
            self.chirp_batch, self._build_batch_tab(), "Advanced batch")
        self.tabs.addTab(batch, "Batch Apply Chirp")
        layout.addWidget(self.tabs, 1)
        footer = QtWidgets.QHBoxLayout()
        footer.addWidget(self.clear_button)
        footer.addStretch()
        footer.addWidget(self.save_button)
        footer.addWidget(self.close_button)
        layout.addLayout(footer)
        self.refresh()

    def _with_advanced(self, basic, advanced, label):
        tab = QtWidgets.QWidget(self)
        layout = QtWidgets.QVBoxLayout(tab)
        toggle = QtWidgets.QCheckBox(label, tab)
        layout.addWidget(toggle, 0, QtCore.Qt.AlignRight)
        stack = QtWidgets.QStackedWidget(tab)
        stack.addWidget(basic)
        scroller = QtWidgets.QScrollArea(tab)
        scroller.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroller.setWidgetResizable(True)
        scroller.setWidget(advanced)
        stack.addWidget(scroller)
        toggle.toggled.connect(lambda checked: stack.setCurrentIndex(int(checked)))
        layout.addWidget(stack, 1)
        return tab, toggle

    # ------------------------------------------------------------------ #
    # Pipeline Steps（v1 布局）
    # ------------------------------------------------------------------ #
    def _build_steps_tab(self):
        tab = QtWidgets.QWidget(self)
        layout = QtWidgets.QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)

        self.tree = QtWidgets.QTreeWidget(tab)
        self.tree.setObjectName("pipeline_tree")
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionMode(
            QtWidgets.QAbstractItemView.SingleSelection)
        self.tree.setColumnCount(len(pipeline_helpers.PIPELINE_COLUMNS))
        self.tree.setHeaderLabels([
            pipeline_helpers.PIPELINE_COLUMN_TITLES[column]
            for column in pipeline_helpers.PIPELINE_COLUMNS])
        for index, width in enumerate((50, 190, 90, 480, 130)):
            self.tree.setColumnWidth(index, width)
        self.tree.itemSelectionChanged.connect(self._update_details)
        layout.addWidget(self.tree, 3)

        detail_title = QtWidgets.QLabel("Selected Step Settings", tab)
        detail_title.setObjectName("pipeline_details_title")
        layout.addWidget(detail_title)
        self.details = QtWidgets.QPlainTextEdit(tab)
        self.details.setObjectName("pipeline_details")
        self.details.setReadOnly(True)
        self.details.setMinimumHeight(150)
        layout.addWidget(self.details, 1)
        return tab

    # ------------------------------------------------------------------ #
    # Batch（v3.7.0）
    # ------------------------------------------------------------------ #
    def _build_batch_tab(self):
        tab = QtWidgets.QWidget(self)
        layout = QtWidgets.QVBoxLayout(tab)
        layout.setContentsMargins(0, 6, 0, 0)
        layout.setSpacing(8)

        # ---- 配方栏 ----
        recipe_row = QtWidgets.QHBoxLayout()
        recipe_row.addWidget(QtWidgets.QLabel("Batch recipe:", tab))
        self.recipe_combo = QtWidgets.QComboBox(tab)
        self.recipe_combo.setObjectName("pipeline_batch_recipe_combo")
        self.recipe_combo.setMinimumWidth(280)
        self.recipe_combo.addItem("Current session", None)
        self.recipe_combo.currentIndexChanged.connect(
            lambda _index: self._on_recipe_selected())
        recipe_row.addWidget(self.recipe_combo, 1)
        self.load_recipe_button = QtWidgets.QPushButton("Load Recipe...", tab)
        self.load_recipe_button.setObjectName(
            "pipeline_batch_load_recipe_button")
        self.load_recipe_button.clicked.connect(
            lambda _checked=False: self.load_recipe())
        recipe_row.addWidget(self.load_recipe_button)
        self.save_recipe_button = QtWidgets.QPushButton("Save Recipe...", tab)
        self.save_recipe_button.setObjectName(
            "pipeline_batch_save_recipe_button")
        self.save_recipe_button.clicked.connect(
            lambda _checked=False: self.save_recipe())
        recipe_row.addWidget(self.save_recipe_button)
        layout.addLayout(recipe_row)

        # ---- 将要套用的步骤摘要 ----
        summary_box = QtWidgets.QGroupBox("Steps applied to every file", tab)
        summary_layout = QtWidgets.QVBoxLayout(summary_box)
        self.batch_summary = QtWidgets.QLabel("", summary_box)
        self.batch_summary.setObjectName("pipeline_batch_summary")
        self.batch_summary.setWordWrap(True)
        self.batch_summary.setTextInteractionFlags(
            QtCore.Qt.TextSelectableByMouse)
        summary_layout.addWidget(self.batch_summary)
        edit_steps = QtWidgets.QPushButton("Edit steps (Pipeline Steps tab)",
                                           summary_box)
        edit_steps.setObjectName("pipeline_batch_edit_steps_button")
        edit_steps.clicked.connect(lambda _checked=False: self.show_tab("steps"))
        summary_layout.addWidget(edit_steps, 0, QtCore.Qt.AlignLeft)
        layout.addWidget(summary_box)

        # ---- 整批背景 / chirp 控制 ----
        settings_box = QtWidgets.QGroupBox("Background & Chirp", tab)
        grid = QtWidgets.QGridLayout(settings_box)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        grid.addWidget(QtWidgets.QLabel("Background:", settings_box), 0, 0)
        self.bg_mode_combo = QtWidgets.QComboBox(settings_box)
        self.bg_mode_combo.setObjectName("pipeline_batch_bg_mode_combo")
        for mode, label in BACKGROUND_MODE_ITEMS:
            self.bg_mode_combo.addItem(label, mode)
        grid.addWidget(self.bg_mode_combo, 0, 1)
        self.firstn_spin = QtWidgets.QSpinBox(settings_box)
        self.firstn_spin.setObjectName("pipeline_batch_firstn_spin")
        self.firstn_spin.setRange(1, 9999)
        self.firstn_spin.setValue(self._default_first_n())
        self.firstn_spin.setFixedWidth(72)
        self.firstn_spin.setToolTip(
            "Subtract the mean of each file's own first N spectra")
        grid.addWidget(self.firstn_spin, 0, 2)
        self.bg_apply_button = QtWidgets.QPushButton("Apply to all rows",
                                                     settings_box)
        self.bg_apply_button.setObjectName("pipeline_batch_bg_apply_button")
        self.bg_apply_button.clicked.connect(
            lambda _checked=False: self._apply_background_to_all())
        grid.addWidget(self.bg_apply_button, 0, 3)
        self.bg_hint = QtWidgets.QLabel("", settings_box)
        self.bg_hint.setObjectName("pipeline_batch_bg_hint")
        self.bg_hint.setStyleSheet("color: #64748B;")
        self.bg_hint.setWordWrap(True)
        grid.addWidget(self.bg_hint, 0, 4)

        grid.addWidget(QtWidgets.QLabel("Chirp curve:", settings_box), 1, 0)
        self.chirp_combo = QtWidgets.QComboBox(settings_box)
        self.chirp_combo.setObjectName("pipeline_batch_chirp_combo")
        self.chirp_combo.setMinimumWidth(360)
        grid.addWidget(self.chirp_combo, 1, 1, 1, 2)
        self.chirp_apply_button = QtWidgets.QPushButton("Apply to all rows",
                                                        settings_box)
        self.chirp_apply_button.setObjectName(
            "pipeline_batch_chirp_apply_button")
        self.chirp_apply_button.clicked.connect(
            lambda _checked=False: self._apply_chirp_to_all())
        grid.addWidget(self.chirp_apply_button, 1, 3)
        self.chirp_hint = QtWidgets.QLabel(
            "The curve comes from a recorded Chirp Correction step and is "
            "applied to every chirp step.", settings_box)
        self.chirp_hint.setObjectName("pipeline_batch_chirp_hint")
        self.chirp_hint.setStyleSheet("color: #64748B;")
        self.chirp_hint.setWordWrap(True)
        grid.addWidget(self.chirp_hint, 1, 4)
        grid.setColumnStretch(4, 1)
        layout.addWidget(settings_box)

        # ---- 文件 / 绑定表 ----
        self.batch_table = QtWidgets.QTableWidget(0, self.BATCH_COLUMNS.__len__(),
                                                  tab)
        self.batch_table.setObjectName("pipeline_batch_table")
        self.batch_table.setHorizontalHeaderLabels(list(self.BATCH_HEADERS))
        self.batch_table.verticalHeader().setVisible(False)
        self.batch_table.verticalHeader().setDefaultSectionSize(30)
        self.batch_table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectRows)
        self.batch_table.setEditTriggers(
            QtWidgets.QAbstractItemView.DoubleClicked
            | QtWidgets.QAbstractItemView.EditKeyPressed)
        self.batch_table.itemChanged.connect(self._on_table_item_changed)
        header = self.batch_table.horizontalHeader()
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        header.setSectionResizeMode(2, QtWidgets.QHeaderView.Stretch)
        header.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeToContents)
        layout.addWidget(self.batch_table, 1)

        buttons_row = QtWidgets.QHBoxLayout()
        self.add_button = QtWidgets.QPushButton("Add Files...", tab)
        self.add_button.setObjectName("pipeline_batch_add_button")
        self.add_button.clicked.connect(self._choose_add_files)
        self.remove_button_batch = QtWidgets.QPushButton(
            "Remove Selected", tab)
        self.remove_button_batch.setObjectName("pipeline_batch_remove_button")
        self.remove_button_batch.clicked.connect(self.remove_selected_rows)
        self.refresh_loaded_button = QtWidgets.QPushButton(
            "Refresh Loaded", tab)
        self.refresh_loaded_button.setObjectName(
            "pipeline_batch_refresh_button")
        self.refresh_loaded_button.clicked.connect(
            lambda _checked=False: self.refresh_loaded_rows())
        self.use_selection_button = QtWidgets.QPushButton(
            "Use Selected Files", tab)
        self.use_selection_button.setObjectName(
            "pipeline_batch_use_selection_button")
        self.use_selection_button.setToolTip(
            "Fill the table with the files selected in the dataset list only")
        self.use_selection_button.clicked.connect(
            lambda: self.refresh_loaded_rows(use_selection=True))
        self.load_manifest_button = QtWidgets.QPushButton(
            "Load Manifest...", tab)
        self.load_manifest_button.setObjectName(
            "pipeline_batch_load_manifest_button")
        self.load_manifest_button.clicked.connect(
            lambda: self.load_manifest())
        self.save_manifest_button = QtWidgets.QPushButton(
            "Save Manifest...", tab)
        self.save_manifest_button.setObjectName(
            "pipeline_batch_save_manifest_button")
        self.save_manifest_button.clicked.connect(
            lambda: self.save_manifest())
        for button in (self.add_button, self.remove_button_batch,
                       self.refresh_loaded_button, self.use_selection_button,
                       self.load_manifest_button, self.save_manifest_button):
            buttons_row.addWidget(button)
        buttons_row.addStretch(1)
        layout.addLayout(buttons_row)

        # ---- 输出 ----
        outputs_box = QtWidgets.QGroupBox("Outputs", tab)
        outputs_layout = QtWidgets.QVBoxLayout(outputs_box)
        dest_row = QtWidgets.QHBoxLayout()
        self.write_check = QtWidgets.QCheckBox("Write CSV files", outputs_box)
        self.write_check.setToolTip(
            "Save processed datasets and enabled average curves as CSV files.")
        self.write_check.setObjectName("pipeline_batch_write_check")
        self.write_check.setChecked(True)
        dest_row.addWidget(self.write_check)
        self.outdir_edit = QtWidgets.QLineEdit(outputs_box)
        self.outdir_edit.setObjectName("pipeline_batch_outdir_edit")
        dest_row.addWidget(self.outdir_edit, 1)
        self.outdir_button = QtWidgets.QPushButton("Browse...", outputs_box)
        self.outdir_button.setObjectName("pipeline_batch_outdir_button")
        self.outdir_button.clicked.connect(self._choose_outdir)
        dest_row.addWidget(self.outdir_button)
        outputs_layout.addLayout(dest_row)
        self.workspace_check = QtWidgets.QCheckBox(
            "Add processed datasets to the main-window workspace",
            outputs_box)
        self.workspace_check.setObjectName(
            "pipeline_batch_workspace_check")
        self.workspace_check.setChecked(False)
        outputs_layout.addWidget(self.workspace_check)

        avg_kinetics_row = QtWidgets.QHBoxLayout()
        self.avg_kinetics_check = QtWidgets.QCheckBox(
            "Average kinetics over wavelengths", outputs_box)
        self.avg_kinetics_check.setObjectName(
            "pipeline_batch_average_kinetics_check")
        avg_kinetics_row.addWidget(self.avg_kinetics_check)
        avg_kinetics_row.addWidget(QtWidgets.QLabel("from", outputs_box))
        self.avg_kinetics_lo = QtWidgets.QLineEdit(outputs_box)
        self.avg_kinetics_lo.setObjectName(
            "pipeline_batch_average_kinetics_lo")
        self.avg_kinetics_lo.setFixedWidth(72)
        avg_kinetics_row.addWidget(self.avg_kinetics_lo)
        avg_kinetics_row.addWidget(QtWidgets.QLabel("to", outputs_box))
        self.avg_kinetics_hi = QtWidgets.QLineEdit(outputs_box)
        self.avg_kinetics_hi.setObjectName(
            "pipeline_batch_average_kinetics_hi")
        self.avg_kinetics_hi.setFixedWidth(72)
        avg_kinetics_row.addWidget(self.avg_kinetics_hi)
        avg_kinetics_row.addWidget(QtWidgets.QLabel("nm", outputs_box))
        self.avg_kinetics_use_button = QtWidgets.QPushButton(
            "Use recorded", outputs_box)
        self.avg_kinetics_use_button.setObjectName(
            "pipeline_batch_average_kinetics_use_button")
        self.avg_kinetics_use_button.clicked.connect(
            lambda _checked=False: self._use_recorded_range("kinetics"))
        avg_kinetics_row.addWidget(self.avg_kinetics_use_button)
        avg_kinetics_row.addStretch(1)
        outputs_layout.addLayout(avg_kinetics_row)

        avg_spectrum_row = QtWidgets.QHBoxLayout()
        self.avg_spectrum_check = QtWidgets.QCheckBox(
            "Average spectrum over times", outputs_box)
        self.avg_spectrum_check.setObjectName(
            "pipeline_batch_average_spectrum_check")
        avg_spectrum_row.addWidget(self.avg_spectrum_check)
        avg_spectrum_row.addWidget(QtWidgets.QLabel("from", outputs_box))
        self.avg_spectrum_lo = QtWidgets.QLineEdit(outputs_box)
        self.avg_spectrum_lo.setObjectName(
            "pipeline_batch_average_spectrum_lo")
        self.avg_spectrum_lo.setFixedWidth(72)
        avg_spectrum_row.addWidget(self.avg_spectrum_lo)
        avg_spectrum_row.addWidget(QtWidgets.QLabel("to", outputs_box))
        self.avg_spectrum_hi = QtWidgets.QLineEdit(outputs_box)
        self.avg_spectrum_hi.setObjectName(
            "pipeline_batch_average_spectrum_hi")
        self.avg_spectrum_hi.setFixedWidth(72)
        avg_spectrum_row.addWidget(self.avg_spectrum_hi)
        avg_spectrum_row.addWidget(QtWidgets.QLabel("ps", outputs_box))
        self.avg_spectrum_use_button = QtWidgets.QPushButton(
            "Use recorded", outputs_box)
        self.avg_spectrum_use_button.setObjectName(
            "pipeline_batch_average_spectrum_use_button")
        self.avg_spectrum_use_button.clicked.connect(
            lambda _checked=False: self._use_recorded_range("spectrum"))
        avg_spectrum_row.addWidget(self.avg_spectrum_use_button)
        avg_spectrum_row.addStretch(1)
        outputs_layout.addLayout(avg_spectrum_row)

        self.average_hint = QtWidgets.QLabel("", outputs_box)
        self.average_hint.setObjectName("pipeline_batch_average_hint")
        self.average_hint.setStyleSheet("color: #64748B;")
        self.average_hint.setWordWrap(True)
        outputs_layout.addWidget(self.average_hint)
        layout.addWidget(outputs_box)

        # ---- 运行 ----
        run_row = QtWidgets.QHBoxLayout()
        self.batch_status = QtWidgets.QLabel(
            "Rows follow the dataset list; bind backgrounds/chirp per row or "
            "apply them to all rows, then press Run Batch.", tab)
        self.batch_status.setObjectName("pipeline_batch_status")
        self.batch_status.setWordWrap(True)
        run_row.addWidget(self.batch_status, 1)
        self.batch_run_button = QtWidgets.QPushButton(
            "\u25b6 Run Batch", tab)
        self.batch_run_button.setObjectName("pipeline_batch_run_button")
        self.batch_run_button.setToolTip(
            "Run the recorded pipeline with the Outputs settings above")
        self.batch_run_button.setDefault(True)
        self.batch_run_button.clicked.connect(
            lambda _checked=False: self.run_batch_configured())
        run_row.addWidget(self.batch_run_button)
        # 兼容 v3.4.3 的旧测试/脚本入口：默认隐藏，仍可程序化调用。
        self.batch_run_workspace_button = QtWidgets.QPushButton(
            "Run \u2192 Workspace only", tab)
        self.batch_run_workspace_button.setObjectName(
            "pipeline_batch_run_workspace_button")
        self.batch_run_workspace_button.clicked.connect(
            lambda _checked=False: self.run_batch_workspace())
        self.batch_run_workspace_button.setVisible(False)
        run_row.addWidget(self.batch_run_workspace_button)
        layout.addLayout(run_row)

        last_row = QtWidgets.QHBoxLayout()
        self.batch_last_label = QtWidgets.QLabel(
            "No batch has been run in this project yet.", tab)
        self.batch_last_label.setObjectName("pipeline_batch_last_label")
        self.batch_last_label.setWordWrap(True)
        self.batch_last_label.setStyleSheet("color: #64748B;")
        last_row.addWidget(self.batch_last_label, 1)
        self.batch_reuse_button = QtWidgets.QPushButton(
            "Reuse last batch", tab)
        self.batch_reuse_button.setObjectName("pipeline_batch_reuse_button")
        self.batch_reuse_button.clicked.connect(
            lambda _checked=False: self.reuse_record(
                self.app.last_batch_record()))
        last_row.addWidget(self.batch_reuse_button)
        layout.addLayout(last_row)
        return tab

    # ------------------------------------------------------------------ #
    # History（v3.7.0）
    # ------------------------------------------------------------------ #
    def _build_history_tab(self):
        tab = QtWidgets.QWidget(self)
        layout = QtWidgets.QVBoxLayout(tab)
        layout.setContentsMargins(0, 6, 0, 0)
        layout.setSpacing(8)

        filter_row = QtWidgets.QHBoxLayout()
        self.history_scope = QtWidgets.QComboBox(tab)
        self.history_scope.addItem("Current dataset", True)
        self.history_scope.addItem("Entire project", False)
        self.history_scope.currentIndexChanged.connect(self.refresh_history)
        filter_row.addWidget(self.history_scope)
        self.history_filter = QtWidgets.QComboBox(tab)
        self.history_filter.setObjectName("pipeline_history_filter_combo")
        for key, label in HISTORY_FILTERS:
            self.history_filter.addItem(label, key)
        self.history_filter.currentIndexChanged.connect(
            lambda _index: self.refresh_history())
        filter_row.addWidget(self.history_filter)
        self.history_search = QtWidgets.QLineEdit(tab)
        self.history_search.setObjectName("pipeline_history_search")
        self.history_search.setPlaceholderText(
            "Search operations…")
        self.history_search.textChanged.connect(
            lambda _text: self.refresh_history())
        filter_row.addWidget(self.history_search, 1)
        self.history_save_button = QtWidgets.QPushButton("Save Journal...", tab)
        self.history_save_button.setObjectName("pipeline_history_save_button")
        self.history_save_button.clicked.connect(
            lambda _checked=False: self.app.save_journal())
        self.history_copy_button = QtWidgets.QPushButton("Copy", tab)
        self.history_copy_button.setObjectName("pipeline_history_copy_button")
        self.history_copy_button.clicked.connect(
            lambda _checked=False: self._copy_history())
        self.history_clear_button = QtWidgets.QPushButton(
            "Clear Journal...", tab)
        self.history_clear_button.setObjectName(
            "pipeline_history_clear_button")
        self.history_clear_button.clicked.connect(
            lambda _checked=False: self._clear_history())
        more = QtWidgets.QToolButton(tab)
        more.setText("More")
        more.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        menu = QtWidgets.QMenu(more)
        for button in (self.history_save_button, self.history_copy_button,
                       self.history_clear_button):
            menu.addAction(button.text(), button.click)
            button.hide()
        more.setMenu(menu)
        filter_row.addWidget(more)
        layout.addLayout(filter_row)

        self.history_table = QtWidgets.QTableWidget(
            0, len(self.HISTORY_COLUMNS), tab)
        self.history_table.setObjectName("pipeline_history_table")
        self.history_table.setHorizontalHeaderLabels(
            list(self.HISTORY_COLUMNS))
        self.history_table.verticalHeader().setVisible(False)
        self.history_table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectRows)
        self.history_table.setSelectionMode(
            QtWidgets.QAbstractItemView.SingleSelection)
        self.history_table.setEditTriggers(
            QtWidgets.QAbstractItemView.NoEditTriggers)
        self.history_table.itemSelectionChanged.connect(
            self._update_history_details)
        history_header = self.history_table.horizontalHeader()
        for index, width in enumerate((75, 220, 225, 190, 75)):
            history_header.setSectionResizeMode(
                index, (QtWidgets.QHeaderView.Stretch if index in (2, 3)
                        else QtWidgets.QHeaderView.Interactive))
            self.history_table.setColumnWidth(index, width)
        layout.addWidget(self.history_table, 3)

        self.history_details = QtWidgets.QPlainTextEdit(tab)
        self.history_details.setObjectName("pipeline_history_details")
        self.history_details.setReadOnly(True)
        self.history_details.setMaximumHeight(160)
        self.history_details.hide()
        layout.addWidget(self.history_details, 1)

        bottom = QtWidgets.QHBoxLayout()
        self.history_details_toggle = QtWidgets.QCheckBox("Details", tab)
        self.history_details_toggle.toggled.connect(self.history_details.setVisible)
        self.history_table.itemDoubleClicked.connect(
            lambda _item: self.history_details_toggle.setChecked(True))
        bottom.addWidget(self.history_details_toggle)
        self.history_curve_button = QtWidgets.QPushButton(
            "Export Recorded Curve…", tab)
        self.history_curve_button.clicked.connect(
            lambda: self.app.export_recorded_curve(self._selected_history_entry()))
        bottom.addWidget(self.history_curve_button)
        self.history_reuse_button = QtWidgets.QPushButton(
            "Reuse Selected Batch", tab)
        self.history_reuse_button.setObjectName(
            "pipeline_history_reuse_button")
        self.history_reuse_button.clicked.connect(
            lambda _checked=False: self._reuse_selected_history())
        self.history_reuse_button.setEnabled(False)
        bottom.addWidget(self.history_reuse_button)
        bottom.addStretch(1)
        bottom.addWidget(self.replay_button)
        layout.addLayout(bottom)
        return tab

    def _button(self, text, name, handler):
        button = QtWidgets.QPushButton(text, self)
        button.setObjectName(name)
        button.setCursor(QtCore.Qt.PointingHandCursor)
        button.clicked.connect(lambda _checked=False: handler())
        return button

    # ------------------------------------------------------------------ #
    # 刷新入口
    # ------------------------------------------------------------------ #
    def refresh(self):
        """Rebuild the step tree, batch bindings and history."""
        self.clear_button.setEnabled(bool(self.app.pipeline))
        self._refresh_tree()
        self._sync_loaded_rows(use_selection=self._selection_use())
        self._refresh_recipe_combo()
        self._refresh_chirp_combo()
        self._refresh_batch_table()
        self._sync_outputs_from_state()
        self._ensure_outdir_default()
        self._refresh_batch_summary()
        self._refresh_last_batch()
        self.chirp_batch.refresh_references()
        self.refresh_history()

    def show_tab(self, name):
        """Open either main view, or its advanced tools."""
        name = str(name or "").strip().lower()
        if name in ("history", "steps", "pipeline"):
            self.advanced_steps.setChecked(name != "history")
            self.tabs.setCurrentIndex(0)
        elif name in ("chirp", "batch"):
            self.advanced_batch.setChecked(name == "batch")
            self.tabs.setCurrentIndex(1)
        else:
            return False
        return True

    def _selection_use(self):
        panel = getattr(self.app, "controls_panel", None)
        getter = getattr(panel, "selected_indices", None)
        try:
            return bool(getter and len(getter()) >= 2)
        except Exception:       # noqa: BLE001 - 面板尚未建好
            return False

    # ------------------------------------------------------------------ #
    # 步骤树
    # ------------------------------------------------------------------ #
    def _refresh_tree(self):
        previous = self.selected_index()
        was_blocked = self.tree.blockSignals(True)
        try:
            self.tree.clear()
            for index, step in enumerate(self.app.pipeline):
                item = QtWidgets.QTreeWidgetItem(
                    list(pipeline_helpers.step_row(index, step)))
                item.setData(0, QtCore.Qt.UserRole, index)
                self.tree.addTopLevelItem(item)
            if self.tree.topLevelItemCount():
                target = 0 if previous is None else min(
                    previous, self.tree.topLevelItemCount() - 1)
                self.tree.setCurrentItem(self.tree.topLevelItem(target))
        finally:
            self.tree.blockSignals(was_blocked)
        self._update_details()

    def selected_index(self):
        item = self.tree.currentItem()
        if item is None:
            return None
        index = self.tree.indexOfTopLevelItem(item)
        return None if index < 0 else int(index)

    def _update_details(self):
        index = self.selected_index()
        step = None
        if index is not None and 0 <= index < len(self.app.pipeline):
            step = self.app.pipeline[index]
        self.details.setPlainText(pipeline_helpers.step_details(step))

    def _apply_to_new_files(self):
        source_ids = getattr(self.app, "_pipeline_source_ids", lambda: [])()
        if len(source_ids) > 1:
            return self.app.batch_apply_pipeline()
        self.show_tab("batch")
        self.refresh_loaded_rows()
        self.batch_status.setText(
            "Choose the files to process in the Batch tab, then Run Batch.")
        return None

    # ------------------------------------------------------------------ #
    # 批处理行：来源 / 同步
    # ------------------------------------------------------------------ #
    def _loaded_source_paths(self, use_selection=False):
        data = getattr(self.app, "data", None)
        if data is None:
            state = getattr(self.app, "state", None)
            data = getattr(state, "data", None) if state is not None else None
        items = list(getattr(data, "files", None) or [])
        if use_selection:
            panel = getattr(self.app, "controls_panel", None)
            getter = getattr(panel, "selected_indices", None)
            if callable(getter):
                indices = [int(value) for value in getter()
                           if 0 <= int(value) < len(items)]
                if indices:
                    by_node = {}
                    for item in items:
                        node = str(getattr(item, "node_id", "") or "")
                        if node:
                            by_node[node] = item
                    items = [self._root_source(items[index], by_node)
                             for index in indices]
        paths, seen = [], set()
        for item in items:
            if getattr(item, "is_derived", False):
                continue
            path = getattr(item, "path", None)
            if not path:
                continue
            path = os.path.abspath(str(path))
            if path in seen:
                continue
            seen.add(path)
            paths.append(path)
        return paths

    @staticmethod
    def _root_source(dataset, by_node):
        seen = set()
        current = dataset
        while getattr(current, "is_derived", False):
            parent_id = str(getattr(current, "parent_id", "") or "")
            parent = by_node.get(parent_id)
            if parent is None or id(parent) in seen:
                break
            seen.add(id(parent))
            current = parent
        return current

    def _sync_loaded_rows(self, use_selection=False):
        loaded_paths = self._loaded_source_paths(use_selection=use_selection)
        loaded_set = set(loaded_paths)
        source_tag = "Selected" if use_selection else "Loaded"
        # 保留已有行的顺序与行内绑定（配方/重用导入的行顺序不能被打乱）；
        # 只把「已加载文件」补到末尾，并丢掉已不存在文件的历史自动行。
        merged = []
        seen = set()
        for row in self._batch_rows:
            data = str(row.get("data") or "")
            row = dict(row)
            if data in loaded_set:
                row["source"] = source_tag
                seen.add(data)
                merged.append(row)
            elif row.get("source") not in ("Loaded", "Selected"):
                merged.append(row)
        for path in loaded_paths:
            if path in seen:
                continue
            seen.add(path)
            merged.append({"source": source_tag, "data": path, "bg": "",
                           "bg_mode": "recorded", "first_n": None,
                           "chirp": None, "out": ""})
        self._batch_rows = merged

    def reset_project_state(self):
        """Drop project-specific batch rows/options (called by New Project)."""
        self._batch_rows = []
        self.chirp_batch.reset()
        self._options_loaded = False
        self.outdir_edit.setText("")
        self.write_check.setChecked(True)
        self.workspace_check.setChecked(False)
        for check in (self.avg_kinetics_check, self.avg_spectrum_check):
            check.setChecked(False)
        for edit in (self.avg_kinetics_lo, self.avg_kinetics_hi,
                     self.avg_spectrum_lo, self.avg_spectrum_hi):
            edit.setText("")
        self._refresh_batch_table()
        self._refresh_last_batch()

    def refresh_loaded_rows(self, use_selection=None):
        """Re-sync rows from the files loaded in the app."""
        if use_selection is None:
            panel = getattr(self.app, "controls_panel", None)
            getter = getattr(panel, "selected_indices", None)
            selected = getter() if callable(getter) else []
            use_selection = len(selected) >= 2
        self._sync_loaded_rows(use_selection=bool(use_selection))
        self._refresh_batch_table()
        self._ensure_outdir_default()
        loaded = sum(1 for row in self._batch_rows
                     if row.get("source") in ("Loaded", "Selected"))
        selected = sum(1 for row in self._batch_rows
                       if row.get("source") == "Selected")
        extras = sum(1 for row in self._batch_rows
                     if row.get("source") not in ("Loaded", "Selected"))
        scope = ("%d selected file(s)" % selected if use_selection
                 else "%d loaded file(s)" % loaded)
        self.batch_status.setText(
            "%s and %d extra row(s) in the table." % (scope, extras))
        return len(self._batch_rows)

    # ------------------------------------------------------------------ #
    # 批处理行：公开 API（兼容 v3.4.x 测试/脚本）
    # ------------------------------------------------------------------ #
    def batch_rows(self):
        """Current rows as copies (source-tag included)."""
        return [dict(row) for row in self._batch_rows]

    def set_batch_rows(self, rows):
        """Replace the table rows (legacy rows are normalized)."""
        result = []
        for row in rows or []:
            source = str((row or {}).get("source") or "Added")
            try:
                normalized = batch_core.normalize_row(row)
            except ValueError:
                normalized = dict(row or {})
                normalized.setdefault("bg_mode", "recorded")
                normalized.setdefault("bg", "")
                normalized.setdefault("first_n", None)
                normalized.setdefault("chirp", None)
                normalized.setdefault("out", "")
            normalized["source"] = source
            result.append(normalized)
        self._batch_rows = result
        self._refresh_batch_table()
        self._ensure_outdir_default()
        return len(result)

    def set_batch_background(self, row_index, path):
        if not (0 <= int(row_index) < len(self._batch_rows)):
            return False
        row = self._batch_rows[int(row_index)]
        row["bg_mode"] = "file"
        row["bg"] = os.path.abspath(str(path)) if path else ""
        row["first_n"] = None
        self._refresh_batch_table()
        return True

    def set_batch_first_n(self, row_index, value):
        if not (0 <= int(row_index) < len(self._batch_rows)):
            return False
        row = self._batch_rows[int(row_index)]
        if value in (None, ""):
            row["bg_mode"] = "recorded"
            row["first_n"] = None
            row["bg"] = ""
        else:
            try:
                number = int(value)
            except (TypeError, ValueError):
                return False
            if number < 1:
                return False
            row["bg_mode"] = "first_n"
            row["first_n"] = number
            row["bg"] = ""
        self._refresh_batch_table()
        return True

    def add_batch_files(self, paths):
        existing = {str(row.get("data") or "") for row in self._batch_rows}
        added = 0
        for path in paths or ():
            if not path:
                continue
            absolute = os.path.abspath(str(path))
            if absolute in existing:
                continue
            self._batch_rows.append({
                "source": "Added", "data": absolute, "bg": "",
                "bg_mode": "recorded", "first_n": None, "chirp": None,
                "out": ""})
            existing.add(absolute)
            added += 1
        if added:
            self._refresh_batch_table()
            self._ensure_outdir_default()
        return added

    def remove_selected_rows(self):
        rows = sorted({index.row() for index in self.batch_table.selectedIndexes()},
                      reverse=True)
        if not rows:
            return 0
        for index in rows:
            if 0 <= index < len(self._batch_rows):
                self._batch_rows.pop(index)
        self._refresh_batch_table()
        return len(rows)

    def _choose_add_files(self):
        paths, _selected = QtWidgets.QFileDialog.getOpenFileNames(
            self, "Select Data Files for the Batch", "",
            "Data files (*.csv *.ufs);;CSV files (*.csv);;UFS files (*.ufs);;"
            "All files (*.*)")
        if paths:
            self.add_batch_files(paths)

    def _choose_background(self, row):
        path, _selected = QtWidgets.QFileDialog.getOpenFileName(
            self, "Select Background Correction File", "",
            "Data files (*.csv *.ufs);;CSV files (*.csv);;UFS files (*.ufs);;"
            "All files (*.*)")
        if path:
            row["bg_mode"] = "file"
            row["bg"] = os.path.abspath(path)
            row["first_n"] = None
            self._refresh_batch_table()

    def _choose_outdir(self):
        directory = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Batch Output Folder", self.outdir_edit.text().strip())
        if directory:
            self.outdir_edit.setText(directory)

    def _ensure_outdir_default(self):
        if self.outdir_edit.text().strip() or not self._batch_rows:
            return
        first = self._batch_rows[0].get("data") or ""
        if first:
            self.outdir_edit.setText(os.path.dirname(first))

    def load_manifest(self, path=None):
        """Replace the table with the rows of a CSV manifest."""
        if path is None:
            path, _selected = QtWidgets.QFileDialog.getOpenFileName(
                self, "Load Batch Manifest", "",
                "Batch manifest (*.csv);;All files (*.*)")
        if not path:
            return None
        try:
            rows = batch_core.load_manifest(path)
        except Exception as exc:      # noqa: BLE001 - show the message in the UI
            self.batch_status.setText("Manifest error: %s" % exc)
            return None
        self.set_batch_rows(rows)
        for row in self._batch_rows:
            row["source"] = "Manifest"
        steps = {row.get("chirp") for row in rows
                 if row.get("chirp") not in (None, "")}
        note = ""
        if len(steps) == 1:
            chosen = next(iter(steps))
            note = ("; chirp curve = step %d" % chosen
                    if self.set_batch_chirp_step(chosen) else "")
        elif len(steps) > 1:
            note = "; rows use different chirp curves (per-row kept)"
        manifest_dir = os.path.dirname(os.path.abspath(path))
        self.outdir_edit.setText(manifest_dir)
        self._refresh_batch_table()
        self.batch_status.setText(
            "Loaded %d row(s) from %s%s; output folder: %s"
            % (len(rows), os.path.basename(path), note, manifest_dir))
        return rows

    def save_manifest(self, path=None):
        """Write the current table as a CSV manifest."""
        if path is None:
            path, _selected = QtWidgets.QFileDialog.getSaveFileName(
                self, "Save Batch Manifest", "batch-manifest.csv",
                "Batch manifest (*.csv);;All files (*.*)")
        if not path:
            return None
        try:
            batch_core.save_manifest(path, self.batch_rows(),
                                     chirp_step=self.selected_chirp_step())
        except Exception as exc:      # noqa: BLE001 - show the message in the UI
            self.batch_status.setText("Manifest save error: %s" % exc)
            return None
        self.batch_status.setText(
            "Saved %d row(s) to %s" % (len(self._batch_rows), path))
        return path

    def selected_history_entry(self):
        """Public alias of the selected journal entry (tests / scripts)."""
        return self._selected_history_entry()


    def _default_first_n(self):
        value = batch_core.recorded_first_n(self.app.pipeline)
        return batch_core.DEFAULT_FIRST_N if value is None else value

    def _recorded_first_n(self):
        return batch_core.recorded_first_n(self.app.pipeline)

    # ------------------------------------------------------------------ #
    # 批处理行：整批应用
    # ------------------------------------------------------------------ #
    def _apply_background_to_all(self):
        if not self._batch_rows:
            self.batch_status.setText("Add at least one data file first.")
            return 0
        mode = self.bg_mode_combo.currentData()
        path = None
        if mode == "file":
            path, _selected = QtWidgets.QFileDialog.getOpenFileName(
                self, "Select a Background File for Every Row", "",
                "Data files (*.csv *.ufs);;All files (*.*)")
            if not path:
                return 0
        try:
            updated = batch_core.apply_background_mode(
                self._batch_rows, mode, self.firstn_spin.value(), path)
        except ValueError as exc:
            self.batch_status.setText(str(exc))
            return 0
        for old, new in zip(self._batch_rows, updated):
            new["source"] = old.get("source", "Added")
        self._batch_rows = updated
        self._refresh_batch_table()
        self.batch_status.setText(
            "Applied background mode '%s' to %d row(s)."
            % (dict(BACKGROUND_MODE_ITEMS).get(mode, mode),
               len(self._batch_rows)))
        return len(self._batch_rows)

    def _apply_chirp_to_all(self):
        if not self._batch_rows:
            self.batch_status.setText("Add at least one data file first.")
            return 0
        try:
            updated = batch_core.apply_chirp_step(
                self._batch_rows, self.selected_chirp_step())
        except ValueError as exc:
            self.batch_status.setText(str(exc))
            return 0
        for old, new in zip(self._batch_rows, updated):
            new["source"] = old.get("source", "Added")
        self._batch_rows = updated
        self._refresh_batch_table()
        step = self.selected_chirp_step()
        self.batch_status.setText(
            "Applied chirp curve %s to %d row(s)."
            % ("of step %d" % step if step else "recorded per row",
               len(self._batch_rows)))
        return len(self._batch_rows)

    # ------------------------------------------------------------------ #
    # 批处理表：渲染 / 行内绑定
    # ------------------------------------------------------------------ #
    def _refresh_batch_table(self):
        self._refreshing_table = True
        self.batch_table.blockSignals(True)
        try:
            self.batch_table.setRowCount(0)
            self.batch_table.setRowCount(len(self._batch_rows))
            for index, row in enumerate(self._batch_rows):
                view = pipeline_helpers.batch_row_view(row, self.app.pipeline)
                source_item = QtWidgets.QTableWidgetItem(view["source"])
                source_item.setFlags(source_item.flags()
                                     & ~QtCore.Qt.ItemIsEditable)
                self.batch_table.setItem(index, 0, source_item)

                data_text = view["data_name"] or view["data"]
                data_item = QtWidgets.QTableWidgetItem(data_text)
                data_item.setToolTip(view["data"])
                data_item.setFlags(data_item.flags()
                                   & ~QtCore.Qt.ItemIsEditable)
                self.batch_table.setItem(index, 1, data_item)

                self.batch_table.setCellWidget(
                    index, 2, self._background_cell(index, row, view))
                self.batch_table.setCellWidget(
                    index, 3, self._chirp_cell(index, row))
                out_item = QtWidgets.QTableWidgetItem(view["out"])
                out_item.setToolTip("Output file name (empty = automatic)")
                self.batch_table.setItem(index, 4, out_item)
        finally:
            self.batch_table.blockSignals(False)
            self._refreshing_table = False
        has_rows = bool(self._batch_rows)
        self.bg_apply_button.setEnabled(has_rows)
        self.chirp_apply_button.setEnabled(
            has_rows and self.chirp_combo.count() > 1)

    def _background_cell(self, index, row, view):
        cell = QtWidgets.QWidget(self.batch_table)
        cell_layout = QtWidgets.QHBoxLayout(cell)
        cell_layout.setContentsMargins(2, 0, 2, 0)
        cell_layout.setSpacing(4)
        mode_combo = QtWidgets.QComboBox(cell)
        mode_combo.setObjectName("pipeline_batch_bg_mode_%d" % index)
        for mode, label in BACKGROUND_MODE_ITEMS:
            mode_combo.addItem(label, mode)
        position = mode_combo.findData(view["bg_mode"])
        if position >= 0:
            mode_combo.setCurrentIndex(position)
        mode_combo.currentIndexChanged.connect(
            lambda _index, combo=mode_combo, target=row:
            self._on_row_background_mode(target, combo.currentData()))
        cell_layout.addWidget(mode_combo)

        spin = QtWidgets.QSpinBox(cell)
        spin.setObjectName("pipeline_batch_firstn_%d" % index)
        spin.setRange(1, 9999)
        spin.setFixedWidth(64)
        spin.setValue(int(view["first_n"] or self._default_first_n()))
        spin.setVisible(view["bg_mode"] == "first_n")
        spin.valueChanged.connect(
            lambda value, target=row:
            target.__setitem__("first_n", int(value)))
        cell_layout.addWidget(spin)

        path_edit = QtWidgets.QLineEdit(cell)
        path_edit.setObjectName("pipeline_batch_bg_path_%d" % index)
        path_edit.setReadOnly(True)
        path_edit.setText(os.path.basename(view["bg_path"]))
        path_edit.setToolTip(view["bg_path"])
        path_edit.setVisible(view["bg_mode"] == "file")
        cell_layout.addWidget(path_edit, 1)

        browse = QtWidgets.QPushButton("...", cell)
        browse.setObjectName("pipeline_batch_bg_button_%d" % index)
        browse.setFixedWidth(28)
        browse.setVisible(view["bg_mode"] == "file")
        browse.clicked.connect(
            lambda _checked=False, target=row: self._choose_background(target))
        cell_layout.addWidget(browse)
        return cell

    def _chirp_cell(self, index, row):
        cell = QtWidgets.QWidget(self.batch_table)
        cell_layout = QtWidgets.QHBoxLayout(cell)
        cell_layout.setContentsMargins(2, 0, 2, 0)
        combo = QtWidgets.QComboBox(cell)
        combo.setObjectName("pipeline_batch_chirp_%d" % index)
        combo.addItem("Recorded", None)
        for choice in batch_core.chirp_curve_choices(self.app.pipeline):
            combo.addItem("Step %d" % choice["step"], choice["step"])
        position = combo.findData(row.get("chirp"))
        combo.setCurrentIndex(position if position >= 0 else 0)
        combo.currentIndexChanged.connect(
            lambda _index, widget=combo, target=row:
            target.__setitem__("chirp", widget.currentData()))
        cell_layout.addWidget(combo)
        return cell

    def _on_row_background_mode(self, row, mode):
        mode = str(mode or "recorded")
        if mode == "file":
            path, _selected = QtWidgets.QFileDialog.getOpenFileName(
                self, "Select Background Correction File", "",
                "Data files (*.csv *.ufs);;All files (*.*)")
            if not path:
                self._refresh_batch_table()
                return
            row["bg_mode"] = "file"
            row["bg"] = os.path.abspath(path)
            row["first_n"] = None
        elif mode == "first_n":
            row["bg_mode"] = "first_n"
            row["bg"] = ""
            if row.get("first_n") is None:
                row["first_n"] = self._default_first_n()
        else:
            row["bg_mode"] = "recorded"
            row["bg"] = ""
            row["first_n"] = None
        self._refresh_batch_table()
        self.batch_status.setText(
            "Row background: %s" % pipeline_helpers.batch_row_view(
                row, self.app.pipeline)["background"])

    def _on_table_item_changed(self, item):
        if self._refreshing_table or item is None:
            return
        if item.column() != 4:
            return
        index = item.row()
        if 0 <= index < len(self._batch_rows):
            self._batch_rows[index]["out"] = str(item.text() or "").strip()

    # ------------------------------------------------------------------ #
    # chirp 曲线 / 输出选项 / 配方
    # ------------------------------------------------------------------ #
    def _refresh_chirp_combo(self):
        current = self.chirp_combo.currentData()
        self.chirp_combo.blockSignals(True)
        try:
            self.chirp_combo.clear()
            self.chirp_combo.addItem("Use recorded pipeline curve", None)
            for choice in batch_core.chirp_curve_choices(self.app.pipeline):
                self.chirp_combo.addItem(
                    pipeline_helpers.chirp_choice_label(choice),
                    choice["step"])
            if current is not None:
                index = self.chirp_combo.findData(current)
                if index >= 0:
                    self.chirp_combo.setCurrentIndex(index)
        finally:
            self.chirp_combo.blockSignals(False)
        has_curve = self.chirp_combo.count() > 1
        self.chirp_combo.setEnabled(has_curve)
        self.chirp_apply_button.setEnabled(has_curve and bool(self._batch_rows))
        self.chirp_combo.setToolTip(
            "" if has_curve else
            "Record a Chirp Correction step first to reuse its fitted curve.")

    def selected_chirp_step(self):
        value = self.chirp_combo.currentData()
        try:
            return None if value in (None, "") else int(value)
        except (TypeError, ValueError):
            return None

    def set_batch_chirp_step(self, step):
        index = self.chirp_combo.findData(step)
        if index >= 0:
            self.chirp_combo.setCurrentIndex(index)
            return True
        return False

    def _sync_outputs_from_state(self, force=False):
        if self._options_loaded and not force:
            return
        options = batch_core.normalize_options(
            getattr(self.app.state.pipeline, "batch_options", {}) or {})
        self.write_check.setChecked(bool(options["write_csv"]))
        self.workspace_check.setChecked(bool(options["add_to_workspace"]))
        if options.get("outdir") and os.path.isdir(options["outdir"]):
            self.outdir_edit.setText(options["outdir"])
        ranges = self.app.last_average_ranges()
        for kind, check, lo_edit, hi_edit in (
                ("kinetics", self.avg_kinetics_check,
                 self.avg_kinetics_lo, self.avg_kinetics_hi),
                ("spectrum", self.avg_spectrum_check,
                 self.avg_spectrum_lo, self.avg_spectrum_hi)):
            entry = options["averages"][kind]
            check.setChecked(bool(entry["enabled"]))
            if entry["lo"] is not None:
                lo_edit.setText("%g" % entry["lo"])
            elif ranges.get(kind):
                lo_edit.setText("%g" % ranges[kind][0])
            if entry["hi"] is not None:
                hi_edit.setText("%g" % entry["hi"])
            elif ranges.get(kind):
                hi_edit.setText("%g" % ranges[kind][1])
        self._refresh_average_hint()
        self._options_loaded = True

    def _refresh_average_hint(self):
        ranges = self.app.last_average_ranges()
        parts = []
        if ranges.get("kinetics"):
            parts.append("kinetics %g-%g nm"
                         % (ranges["kinetics"][0], ranges["kinetics"][1]))
        if ranges.get("spectrum"):
            parts.append("spectrum %g-%g ps"
                         % (ranges["spectrum"][0], ranges["spectrum"][1]))
        if parts:
            self.average_hint.setText(
                "Recorded average selection: " + "; ".join(parts)
                + ". Use 'Use recorded' to fill the boxes.")
        else:
            self.average_hint.setText(
                "No recorded average selection yet: type the ranges, or run "
                "Analysis > Average Wavelength Kinetics / Average Time "
                "Spectrum in the main window first.")

    def _refresh_batch_summary(self):
        pipeline = list(self.app.pipeline or [])
        summary = pipeline_helpers.pipeline_recipe_summary(pipeline)
        source_ids = pipeline_helpers.source_ids(pipeline)
        pieces = []
        if summary:
            pieces.append(summary)
        else:
            pieces.append(
                "With no processing steps, average curves use each input file directly.")
        if len(source_ids) > 1:
            pieces.append(
                "This pipeline consumes %d source files per run; use Apply to "
                "New Files (grouped) for it." % len(source_ids))
        recorded_mode, recorded_n = batch_core.recorded_background_mode(pipeline)
        if recorded_mode == "first_n":
            pieces.append("Recorded background: first %s spectra."
                          % (recorded_n if recorded_n is not None else "N"))
        elif recorded_mode == "dataset":
            pieces.append(
                "Recorded background: a background file (bind one per row or "
                "use first N instead).")
        self.batch_summary.setText("\n".join(pieces))

    def _refresh_last_batch(self):
        record = self.app.last_batch_record()
        if record:
            self.batch_last_label.setText(
                "Last batch: %s  %s" % (
                    record.get("id") or "?",
                    batch_core.summarize_batch_record(record)))
            self.batch_reuse_button.setEnabled(True)
        else:
            self.batch_last_label.setText(
                "No batch has been run in this project yet.")
            self.batch_reuse_button.setEnabled(False)

    def _use_recorded_range(self, kind):
        ranges = self.app.last_average_ranges()
        values = ranges.get(kind)
        if not values:
            self.batch_status.setText(
                "No recorded %s average yet; use the main-window Average "
                "action first or type the range." % kind)
            return False
        if kind == "kinetics":
            self.avg_kinetics_lo.setText("%g" % values[0])
            self.avg_kinetics_hi.setText("%g" % values[1])
        else:
            self.avg_spectrum_lo.setText("%g" % values[0])
            self.avg_spectrum_hi.setText("%g" % values[1])
        self.batch_status.setText(
            "Filled the recorded %s range." % kind)
        return True

    @staticmethod
    def _range_value(edit):
        text = str(edit.text() or "").strip()
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            raise ValueError("The average range must be a number, got %r."
                             % text)

    def batch_options(self):
        """Collect the Outputs card as a batch options dict."""
        return {
            "write_csv": bool(self.write_check.isChecked()),
            "outdir": self.outdir_edit.text().strip(),
            "add_to_workspace": bool(self.workspace_check.isChecked()),
            "averages": {
                "kinetics": {
                    "enabled": bool(self.avg_kinetics_check.isChecked()),
                    "lo": self._range_value(self.avg_kinetics_lo),
                    "hi": self._range_value(self.avg_kinetics_hi)},
                "spectrum": {
                    "enabled": bool(self.avg_spectrum_check.isChecked()),
                    "lo": self._range_value(self.avg_spectrum_lo),
                    "hi": self._range_value(self.avg_spectrum_hi)},
            },
        }

    def set_batch_options(self, options):
        options = batch_core.normalize_options(options)
        self.write_check.setChecked(bool(options["write_csv"]))
        self.workspace_check.setChecked(bool(options["add_to_workspace"]))
        if options.get("outdir"):
            self.outdir_edit.setText(options["outdir"])
        for kind, check, lo_edit, hi_edit in (
                ("kinetics", self.avg_kinetics_check,
                 self.avg_kinetics_lo, self.avg_kinetics_hi),
                ("spectrum", self.avg_spectrum_check,
                 self.avg_spectrum_lo, self.avg_spectrum_hi)):
            entry = options["averages"][kind]
            check.setChecked(bool(entry["enabled"]))
            if entry["lo"] is not None:
                lo_edit.setText("%g" % entry["lo"])
            if entry["hi"] is not None:
                hi_edit.setText("%g" % entry["hi"])
        self._options_loaded = True
        return options

    # ---- 配方 ----
    def _recipe_mru(self):
        try:
            values = read_prefs().get(RECIPE_MRU_KEY) or []
        except Exception:       # noqa: BLE001 - prefs must not break the panel
            values = []
        result = []
        for value in values:
            try:
                path = os.path.abspath(str(value))
            except (TypeError, ValueError):
                continue
            if path not in result:
                result.append(path)
        return result[:RECIPE_MRU_LIMIT]

    def _remember_recipe(self, path):
        values = self._recipe_mru()
        path = os.path.abspath(str(path))
        values = [value for value in values if value != path]
        values.insert(0, path)
        try:
            write_prefs(**{RECIPE_MRU_KEY: values[:RECIPE_MRU_LIMIT]})
        except Exception:       # noqa: BLE001 - MRU is best effort
            pass
        self._refresh_recipe_combo()

    def _refresh_recipe_combo(self):
        previous = self.recipe_combo.currentData()
        self.recipe_combo.blockSignals(True)
        try:
            self.recipe_combo.clear()
            self.recipe_combo.addItem("Current session", None)
            for path in self._recipe_mru():
                self.recipe_combo.addItem(os.path.basename(path), path)
            if previous:
                index = self.recipe_combo.findData(previous)
                if index >= 0:
                    self.recipe_combo.setCurrentIndex(index)
        finally:
            self.recipe_combo.blockSignals(False)

    def _on_recipe_selected(self):
        path = self.recipe_combo.currentData()
        if path:
            self.load_recipe(path)

    def _recipe_name(self):
        path = self.recipe_combo.currentData()
        if path:
            return os.path.splitext(os.path.basename(str(path)))[0]
        return ""

    def save_recipe(self, path=None):
        if path is None:
            path, _selected = QtWidgets.QFileDialog.getSaveFileName(
                self, "Save Batch Recipe", "batch-recipe.json",
                "Batch recipe (*.json);;All files (*.*)")
        if not path:
            return None
        try:
            saved = self.app.save_batch_recipe(
                str(path), self.batch_rows(), self.batch_options(),
                name=os.path.splitext(os.path.basename(str(path)))[0],
                chirp_step=self.selected_chirp_step())
        except Exception as exc:      # noqa: BLE001 - show the message in the UI
            self.batch_status.setText("Recipe save failed: %s" % exc)
            return None
        self._remember_recipe(saved)
        self.batch_status.setText("Saved batch recipe: %s" % saved)
        self.refresh_history()
        return saved

    def load_recipe(self, path=None):
        if path is None:
            path, _selected = QtWidgets.QFileDialog.getOpenFileName(
                self, "Load Batch Recipe", "",
                "Batch recipe (*.json);;All files (*.*)")
        if not path:
            return None
        try:
            recipe = self.app.load_batch_recipe(str(path))
            applied = self.app.apply_batch_recipe(recipe, confirm=True)
        except Exception as exc:      # noqa: BLE001 - show the message in the UI
            self.batch_status.setText("Recipe load failed: %s" % exc)
            return None
        if applied is None:
            self.batch_status.setText("Batch recipe was not applied.")
            self.recipe_combo.blockSignals(True)
            self.recipe_combo.setCurrentIndex(0)
            self.recipe_combo.blockSignals(False)
            return None
        self.set_batch_rows(applied.get("rows") or [])
        self.set_batch_options(applied.get("options") or {})
        chirp = applied.get("chirp_step")
        self.set_batch_chirp_step(chirp if chirp is not None else None)
        self._remember_recipe(path)
        self.refresh()
        self.batch_status.setText(
            "Applied batch recipe: %s (%d row(s), %d step(s))."
            % (os.path.basename(str(path)),
               len(applied.get("rows") or []),
               len(applied.get("pipeline") or [])))
        return applied

    def apply_recipe(self, recipe):
        try:
            applied = self.app.apply_batch_recipe(recipe, confirm=True)
        except Exception as exc:      # noqa: BLE001
            self.batch_status.setText("Recipe load failed: %s" % exc)
            return None
        if applied is None:
            return None
        self.set_batch_rows(applied.get("rows") or [])
        self.set_batch_options(applied.get("options") or {})
        self.set_batch_chirp_step(applied.get("chirp_step"))
        self.refresh()
        return applied

    def reuse_record(self, record):
        """Reload the rows/options/chirp of a recorded batch run."""
        if not record:
            self.batch_status.setText("There is no recorded batch to re-use.")
            return None
        if isinstance(record.get("shared_chirp"), dict):
            self.chirp_batch.reuse(record)
            self.show_tab("chirp")
            return record
        try:
            restored = self.app.restore_batch_record(record)
        except Exception as exc:      # noqa: BLE001
            self.batch_status.setText("Unable to reuse the batch: %s" % exc)
            return None
        self.set_batch_rows(restored.get("rows") or [])
        self.set_batch_options(restored.get("options") or {})
        self.set_batch_chirp_step(restored.get("chirp_step"))
        self.show_tab("batch")
        self._refresh_batch_table()
        self._refresh_batch_summary()
        message = ("Re-used batch %s: %d row(s) restored; press Run Batch "
                   "to apply it." % (record.get("id") or "?",
                                     len(restored.get("rows") or [])))
        self.batch_status.setText(message)
        self.history_details.setPlainText(message)
        return restored

    # ------------------------------------------------------------------ #
    # 运行
    # ------------------------------------------------------------------ #
    def _batch_progress(self, index, total, label):
        self.batch_status.setText(
            "Processing %d/%d: %s" % (index, total, label))
        QtWidgets.QApplication.processEvents()

    def _set_run_buttons_enabled(self, enabled):
        self.batch_run_button.setEnabled(bool(enabled))
        self.batch_run_workspace_button.setEnabled(bool(enabled))

    def _run_workflow(self, options):
        rows = self.batch_rows()
        if not rows:
            self.batch_status.setText("Add at least one data file first.")
            return None
        # 整批 chirp 曲线是显式选择：运行时覆盖每一行的 chirp（未选整批曲线时
        # 仍可用逐行下拉单独指定）。
        chirp_step = self.selected_chirp_step()
        if chirp_step is not None:
            try:
                rows = batch_core.apply_chirp_step(rows, chirp_step)
            except ValueError as exc:
                self.batch_status.setText(str(exc))
                return None
        self._set_run_buttons_enabled(False)
        self.batch_status.setText("Starting ...")
        try:
            outcome = self.app.run_batch_workflow(
                rows, options, name=self._recipe_name(),
                progress=self._batch_progress)
        except Exception as exc:      # noqa: BLE001 - report, keep the panel open
            self.batch_status.setText("Batch failed: %s" % exc)
            self._refresh_last_batch()
            self.refresh_history()
            return None
        finally:
            self._set_run_buttons_enabled(True)
        result = outcome.get("result") or {}
        lines = []
        if result.get("written"):
            lines.append("Wrote %d file(s) to %s"
                         % (len(result["written"]), result.get("outdir") or ""))
        if result.get("curve_files"):
            lines.append("Wrote %d average curve CSV(s)."
                         % len(result["curve_files"]))
        if outcome.get("added"):
            lines.append("Added %d result dataset(s) to the workspace."
                         % outcome["added"])
        if outcome.get("curves"):
            lines.append("Added %d averaged curve(s) to the main window."
                         % outcome["curves"])
        if result.get("failed"):
            lines.append("Failed: %d" % len(result["failed"]))
            lines.extend("  - " + item for item in result["failed"][:5])
        else:
            lines.append("No failures.")
        self.batch_status.setText("\n".join(lines))
        self._refresh_last_batch()
        self._refresh_chirp_combo()
        self._refresh_batch_summary()
        self.refresh_history()
        return result

    def run_batch_configured(self):
        """Primary Run button: honour the Outputs card (CSV/workspace/averages)."""
        try:
            options = self.batch_options()
        except ValueError as exc:
            self.batch_status.setText(str(exc))
            return None
        return self._run_workflow(options)

    def run_batch(self):
        """Legacy entry: CSV output only (kept for v3.4.x tests/scripts)."""
        options = {"write_csv": True, "add_to_workspace": False,
                   "outdir": self.outdir_edit.text().strip(),
                   "averages": {}}
        return self._run_workflow(options)

    def run_batch_workspace(self):
        """Legacy entry: workspace only (kept for v3.4.x tests/scripts)."""
        options = {"write_csv": False, "add_to_workspace": True,
                   "outdir": "", "averages": {}}
        return self._run_workflow(options)

    # ------------------------------------------------------------------ #
    # History 日志
    # ------------------------------------------------------------------ #
    def _journal_entries(self):
        getter = getattr(self.app, "journal_entries", None)
        if callable(getter):
            try:
                return list(getter())
            except Exception:       # noqa: BLE001 - panel must not break
                return []
        return []

    def refresh_history(self, *_args):
        if self._refreshing_history:
            return
        self._refreshing_history = True
        try:
            entries = self._journal_entries()
            current = (getattr(self.app.data.dataset, "node_id", None)
                       if self.history_scope.currentData() else None)
            rows = pipeline_helpers.operation_rows(
                entries, self.app.data.files, self.app.pipeline, current)
            key = self.history_filter.currentData()
            kinds = HISTORY_FILTER_GROUPS.get(key)
            search = self.history_search.text().strip().lower()
            visible = []
            previous = self._selected_history_entry()
            for entry, row in rows:
                if kinds is not None and str(entry.get("kind")) not in kinds:
                    continue
                if search:
                    haystack = (" ".join(str(value) for value in row)
                                + journal_core.entry_detail_text(entry)).lower()
                    if search not in haystack:
                        continue
                visible.append((entry, row))
            self.history_table.blockSignals(True)
            try:
                self.history_table.setRowCount(0)
                self.history_table.setRowCount(len(visible))
                for index, (entry, row) in enumerate(visible):
                    for column, value in enumerate(row):
                        item = QtWidgets.QTableWidgetItem(str(value))
                        item.setFlags(item.flags() & ~QtCore.Qt.ItemIsEditable)
                        if column == 0:
                            item.setData(QtCore.Qt.UserRole, entry)
                        self.history_table.setItem(index, column, item)
                if visible:
                    selected = next((i for i, (entry, _row) in enumerate(visible)
                                     if entry == previous), len(visible) - 1)
                    self.history_table.selectRow(selected)
            finally:
                self.history_table.blockSignals(False)
            self._update_history_details()
        finally:
            self._refreshing_history = False

    def _selected_history_entry(self):
        item = self.history_table.item(self.history_table.currentRow(), 0)
        if item is None:
            return None
        value = item.data(QtCore.Qt.UserRole)
        return value if isinstance(value, dict) else None

    def _update_history_details(self):
        entry = self._selected_history_entry()
        self.history_reuse_button.setEnabled(
            bool(entry) and str(entry.get("kind")) == "batch")
        self.history_curve_button.setEnabled(
            bool(entry) and isinstance((entry.get("params") or {}).get("extraction"),
                                       dict))
        if entry is None:
            self.history_details.setPlainText(
                "Select a recorded operation to see every recorded field.")
            return
        text = pipeline_helpers.journal_detail_text(entry)
        record_id = (entry.get("params") or {}).get("record")
        if record_id:
            text += "\n\nRelated batch record: %s" % record_id
        self.history_details.setPlainText(text)

    def _reuse_selected_history(self):
        entry = self._selected_history_entry()
        if not entry or str(entry.get("kind")) != "batch":
            self.batch_status.setText(
                "Select a batch entry in History to reuse it.")
            return None
        record_id = (entry.get("params") or {}).get("record")
        record = None
        for candidate in self.app.batch_records():
            if str(candidate.get("id")) == str(record_id):
                record = candidate
                break
        if record is None:
            self.batch_status.setText(
                "That batch run is not in the recorded history.")
            return None
        return self.reuse_record(record)

    def _copy_history(self):
        entries = self._journal_entries()
        text = journal_core.journal_text(entries)
        QtWidgets.QApplication.clipboard().setText(text)
        self.batch_status.setText(
            "Copied %d journal entr(y/ies) to the clipboard." % len(entries))
        return text

    def _clear_history(self):
        clearer = getattr(self.app, "clear_journal", None)
        if callable(clearer):
            clearer(confirm=True)
        self.refresh_history()

    def closeEvent(self, event):
        if getattr(self.app, "_pipeline_dialog", None) is self:
            self.app._pipeline_dialog = None
        super().closeEvent(event)
