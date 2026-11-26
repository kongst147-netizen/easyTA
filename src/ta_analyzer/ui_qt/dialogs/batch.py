# -*- coding: utf-8 -*-
"""批处理对话框（Qt 版；v1 main.py:4884-5020 / ui/dialogs/batch.py:open_batch 移植）。

B6 功能收口：补齐 v1 的输入与默认值，分组 / 运行 / 摘要口径与 v1 一致。

* 分组（Grouping）：三选一（单选），默认 recorded（pipeline 需要 >1 个源文件时）
  否则 single；v1 的 recorded 传入 QtApp._run_batch/_group_paths 后按
  "每 N 个文件一组" 分组（与 v1 相同分支）；
* Grid Tolerance / Resampling：
  - tolerance 输入框可编辑，默认从流水线里记录的 combine 步 params.time_tolerance
    读取（无记录时 TIME_AXIS_TOLERANCE_PS = 0.01 ps）；
  - resample 勾选框默认 = 记录里任一 combine 步 params.resample == "linear"；
  - 运行前校验 tolerance 为 >= 0 的数字（v1 同）；
* 输出目录默认 = 第一个输入 CSV 所在目录（v1 os.path.dirname(paths[0])），
  且必须是已存在的目录（v1 不自动创建）；
* 运行：grouping -> app._group_paths 求组数，进度条/当前文件名/计数内联显示，
  然后 app._run_batch(paths, source_ids, mode, outdir, tolerance, resample,
  progress=...)，摘要 = app._batch_summary_lines(result, resample)（v1 同）；
  完成后标题改为 Done、Run 禁用、Cancel 改为 Close、状态栏清空；
* single 分组但 pipeline 需要 >1 个源文件时，先弹 v1 的"Continue?"确认框
  （程序化调用可用 run_now(confirm=False) 跳过，门禁使用）。

对话框只做 UI：分组/重放/写文件/摘要文案分别在 QtApp._group_paths /
_run_batch / _batch_summary_lines（v1 等价实现），本文件不改文件内容。
"""
import os

from PySide6 import QtWidgets

from ...core.kernel import COMBINE_OPS, TIME_AXIS_TOLERANCE_PS
from . import DialogBase, parent_window, strings
from ..strings import ui_text

TITLE = "Apply Pipeline to New Files"
RUN_LABEL = "▶ Run"


class BatchDialog(DialogBase):
    """Apply the recorded pipeline to newly selected CSV files (v1 同）。"""

    OBJECT_NAME = "batch_dialog"

    def __init__(self, parent, app, paths=None, source_ids=None):
        table = strings(app)
        lang = getattr(app, "lang", "EN")
        self._table = table
        self._lang = lang
        self.app = app
        self._paths = [str(path) for path in (paths or [])]
        self._source_ids = [str(value) for value in (source_ids or [])]
        need = len(self._source_ids)
        subtitle = ui_text(lang, "batch_sub").format(
            steps=len(app.pipeline), need=need)
        super().__init__(parent, ui_text(lang, "batch_title"), subtitle,
                         resizable=True, minsize=(700, 520))
        self.setObjectName(self.OBJECT_NAME)
        self._need = need

        # ---- Grouping（v1 三个单选；默认 recorded 当 need>1）----
        group_box = QtWidgets.QGroupBox(ui_text(lang, "batch_grouping"), self)
        group_layout = QtWidgets.QVBoxLayout(group_box)
        self._group_modes = {}
        self._group_buttons = {}
        group_default = "recorded" if need > 1 else "single"
        options = (
            ("single", ui_text(lang, "batch_group_single"), "batch_group_single"),
            ("recorded", ui_text(lang, "batch_group_recorded").format(need=need),
             "batch_group_recorded"),
            ("all", ui_text(lang, "batch_group_all"), "batch_group_all"),
        )
        self._group_group = QtWidgets.QButtonGroup(group_box)
        for mode, label, object_name in options:
            button = QtWidgets.QRadioButton(label, group_box)
            button.setObjectName(object_name)
            if mode == group_default:
                button.setChecked(True)
            self._group_group.addButton(button)
            self._group_modes[button] = mode
            self._group_buttons[mode] = button
            group_layout.addWidget(button)
        self.body_layout.addWidget(group_box)

        # ---- Grid Tolerance / Resampling（v1 默认值从 combine 记录读）----
        current_tolerance = TIME_AXIS_TOLERANCE_PS
        recorded_resample = False
        for step in app.pipeline:
            if step.get("op") not in COMBINE_OPS:
                continue
            params = step.get("params") or {}
            if params.get("time_tolerance") is not None:
                current_tolerance = params["time_tolerance"]
            if params.get("resample") == "linear":
                recorded_resample = True
        tolerance_box = QtWidgets.QGroupBox(
            ui_text(lang, "batch_tolerance_group"), self)
        tolerance_layout = QtWidgets.QVBoxLayout(tolerance_box)
        tolerance_row = QtWidgets.QHBoxLayout()
        tolerance_row.setContentsMargins(0, 0, 0, 0)
        tolerance_row.addWidget(QtWidgets.QLabel(
            ui_text(lang, "batch_tol_prompt"), tolerance_box))
        self.tolerance_edit = QtWidgets.QLineEdit(
            "%g" % current_tolerance, tolerance_box)
        self.tolerance_edit.setObjectName("batch_tolerance_edit")
        self.tolerance_edit.setFixedWidth(90)
        tolerance_row.addWidget(self.tolerance_edit)
        note = QtWidgets.QLabel(
            ui_text(lang, "batch_tol_note"), tolerance_box)
        note.setStyleSheet("color: #64748B;")
        tolerance_row.addWidget(note)
        tolerance_row.addStretch(1)
        tolerance_layout.addLayout(tolerance_row)
        self.resample_check = QtWidgets.QCheckBox(
            ui_text(lang, "batch_resample"), tolerance_box)
        self.resample_check.setObjectName("batch_resample_check")
        self.resample_check.setChecked(bool(recorded_resample))
        tolerance_layout.addWidget(self.resample_check)
        self.body_layout.addWidget(tolerance_box)

        # ---- Output Folder（v1 默认第一个输入文件的目录；必须已存在）----
        output_box = QtWidgets.QGroupBox(
            ui_text(lang, "batch_outdir_group"), self)
        output_layout = QtWidgets.QHBoxLayout(output_box)
        output_layout.setContentsMargins(8, 6, 8, 6)
        default_outdir = (os.path.dirname(self._paths[0])
                          if self._paths else "")
        self.outdir_edit = QtWidgets.QLineEdit(default_outdir, output_box)
        self.outdir_edit.setObjectName("batch_outdir_edit")
        output_layout.addWidget(self.outdir_edit, 1)
        self.browse_button = QtWidgets.QPushButton(
            ui_text(lang, "batch_browse"), output_box)
        self.browse_button.setObjectName("batch_browse_button")
        self.browse_button.clicked.connect(self._choose_outdir)
        output_layout.addWidget(self.browse_button)
        self.body_layout.addWidget(output_box)

        self.files_label = QtWidgets.QLabel(
            ui_text(lang, "batch_files_summary").format(
                n=len(self._paths),
                chain=app._pipeline_suffix_chain() or ui_text(lang, "batch_chain_none")),
            self)
        self.files_label.setObjectName("batch_files_label")
        self.body_layout.addWidget(self.files_label)

        # ---- Progress（v1 内联 determinate 进度条 + 当前文件名/计数）----
        progress_box = QtWidgets.QGroupBox(
            ui_text(lang, "batch_progress_group"), self)
        progress_layout = QtWidgets.QVBoxLayout(progress_box)
        self.progress_bar = QtWidgets.QProgressBar(progress_box)
        self.progress_bar.setObjectName("batch_progress_bar")
        self.progress_bar.setMinimum(0)
        self.progress_bar.setMaximum(max(1, len(self._paths)))
        self.progress_bar.setValue(0)
        progress_layout.addWidget(self.progress_bar)
        self.progress_label = QtWidgets.QLabel(
            ui_text(lang, "batch_idle"), progress_box)
        self.progress_label.setObjectName("batch_progress_label")
        self.progress_label.setWordWrap(True)
        progress_layout.addWidget(self.progress_label)
        self.body_layout.addWidget(progress_box, 1)

        run_label = ui_text(lang, "batch_run_btn")
        self.add_footer_buttons([
            (table["cancel"], self.cancel, False),
            (run_label, self.run_now, True),
        ])
        self._run_button = self.footer_buttons[run_label]
        self._cancel_button = self.footer_buttons[table["cancel"]]

    # ------------------------------------------------------------------ #
    # 控件读取 / 程序化设置（门禁用）
    # ------------------------------------------------------------------ #
    def paths(self):
        return list(self._paths)

    def source_ids(self):
        return list(self._source_ids)

    def group_mode(self):
        for button, mode in self._group_modes.items():
            if button.isChecked():
                return mode
        return "single"

    def outdir(self):
        return self.outdir_edit.text().strip()

    def set_outdir(self, path):
        self.outdir_edit.setText(str(path))

    def tolerance_text(self):
        return self.tolerance_edit.text().strip()

    def set_tolerance(self, text):
        self.tolerance_edit.setText(str(text))

    def tolerance_value(self):
        try:
            value = float(self.tolerance_text())
        except ValueError:
            return None
        return value

    def resample_enabled(self):
        return bool(self.resample_check.isChecked())

    def _choose_outdir(self):
        directory = QtWidgets.QFileDialog.getExistingDirectory(
            self, ui_text(self._lang, "batch_outdir_group"), self.outdir())
        if directory:
            self.outdir_edit.setText(directory)

    # ------------------------------------------------------------------ #
    # 执行（v1 run/_finish/_progress）
    # ------------------------------------------------------------------ #
    def _fail(self, message):
        self.set_status(message)
        return None

    def _on_progress(self, index, count, name):
        self.progress_bar.setMaximum(max(1, int(count)))
        self.progress_bar.setValue(max(0, int(index) - 1))
        self.progress_label.setText("%s   (%d/%d)"
                                    % (name, int(index), int(count)))
        QtWidgets.QApplication.processEvents()

    def _finish(self, mode, outdir, tolerance):
        result = self.app._run_batch(
            self._paths, self._source_ids, mode, outdir, tolerance,
            self.resample_enabled(), progress=self._on_progress)
        self.progress_bar.setValue(self.progress_bar.maximum())
        self.progress_label.setText(
            "\n".join(self.app._batch_summary_lines(
                result, self.resample_enabled())))
        self.set_title(self._table["done"])
        self._run_button.setEnabled(False)
        self._cancel_button.setText(self._table["close"])
        self.set_status("")
        return result

    def run_now(self, confirm=True):
        """Run the recorded pipeline over the selected files (v1 run)。"""
        if not self._paths:
            return self._fail(ui_text(self._lang, "batch_no_files"))
        outdir = self.outdir()
        if not outdir or not os.path.isdir(outdir):
            return self._fail(ui_text(self._lang, "batch_no_outdir"))
        tolerance = self.tolerance_value()
        if tolerance is None or tolerance < 0:
            return self._fail(ui_text(self._lang, "batch_bad_tol"))
        mode = self.group_mode()
        if mode == "single" and self._need > 1 and confirm:
            answer = QtWidgets.QMessageBox.question(
                self, ui_text(self._lang, "batch_confirm_title"),
                ui_text(self._lang, "batch_confirm_body").format(need=self._need))
            if answer != QtWidgets.QMessageBox.Yes:
                return None
        groups, _notes = self.app._group_paths(
            self._paths, self._need, mode)
        self.progress_bar.setMaximum(max(1, len(groups)))
        self.progress_bar.setValue(0)
        self.progress_label.setText(ui_text(self._lang, "batch_starting"))
        self.set_status("")
        return self._finish(mode, outdir, tolerance)

    def _cleanup(self):
        if getattr(self.app, "_batch_dialog", None) is self:
            self.app._batch_dialog = None


def open_batch(app, paths=None, source_ids=None):
    """Open the batch dialog（b3-plan §2.4 的 dialog API；v1 参数顺序）+ 显示。"""
    dialog = BatchDialog(parent_window(app), app, paths=paths,
                         source_ids=source_ids)
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    return dialog
