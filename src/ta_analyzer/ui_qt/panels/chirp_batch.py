"""Apply one recorded chirp fit to explicitly selected source files."""
import os

from PySide6 import QtCore, QtWidgets

from ...core import batch


class ChirpBatch(QtWidgets.QWidget):
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.app = panel.app
        self._recorded_reference = None
        self._references = []
        self._outdir = ""

        layout = QtWidgets.QVBoxLayout(self)
        reference_row = QtWidgets.QHBoxLayout()
        reference_row.addWidget(QtWidgets.QLabel("Reference chirp"))
        self.reference_combo = QtWidgets.QComboBox()
        self.reference_combo.setObjectName("shared_chirp_reference")
        self.reference_combo.setSizeAdjustPolicy(
            QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.reference_combo.setMinimumContentsLength(12)
        reference_row.addWidget(self.reference_combo, 1)
        layout.addLayout(reference_row)
        self.hint = QtWidgets.QLabel(
            "Apply a Chirp Correction to the reference file to make its fit available.")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        zh = getattr(self.app, "lang", "EN") == "ZH"
        self.auto_offset = QtWidgets.QCheckBox(
            "按样品上升沿估算各文件整体偏移" if zh else "Estimate one offset per file from sample edges")
        self.auto_offset.setToolTip(
            "可能消除样品的真实延迟。仅在各文件具有共同瞬时响应时启用。" if zh else
            "May remove real delays. Use only for samples with a common prompt response.")
        layout.addWidget(self.auto_offset)

        target_row = QtWidgets.QHBoxLayout()
        for text, callback in (
                ("Add selected", self.add_selected),
                ("Add files…", self.choose_files),
                ("Remove", self.remove_selected)):
            button = QtWidgets.QPushButton(text)
            button.clicked.connect(callback)
            target_row.addWidget(button)
        target_row.addStretch()
        self.first_n = self._first_n_spin(batch.DEFAULT_FIRST_N)
        self.first_n.setMaximumWidth(100)
        target_row.addWidget(self.first_n)
        apply_all = QtWidgets.QPushButton("Subtract first N for all")
        apply_all.clicked.connect(self.apply_background_to_all)
        target_row.addWidget(apply_all)
        layout.addLayout(target_row)

        self.targets = QtWidgets.QTableWidget(0, 3)
        self.targets.setObjectName("shared_chirp_targets")
        self.targets.setHorizontalHeaderLabels(
            ["Target file", "Subtract own background", "First N"])
        self.targets.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.targets.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.targets.verticalHeader().hide()
        header = self.targets.horizontalHeader()
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeToContents)
        layout.addWidget(self.targets, 1)

        output_row = QtWidgets.QHBoxLayout()
        self.workspace_check = QtWidgets.QCheckBox("Add to project")
        self.workspace_check.setChecked(True)
        self.csv_check = QtWidgets.QCheckBox("Export CSV")
        self.run_button = QtWidgets.QPushButton("Apply Chirp")
        self.run_button.setObjectName("shared_chirp_run")
        for widget in (self.workspace_check, self.csv_check):
            output_row.addWidget(widget)
            widget.toggled.connect(self._update_run)
        output_row.addStretch()
        output_row.addWidget(self.run_button)
        layout.addLayout(output_row)
        self.status = QtWidgets.QLabel()
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        layout.addWidget(self.status)
        self.reference_combo.currentIndexChanged.connect(self._update_run)
        self.run_button.clicked.connect(self.run)
        self._update_run()

    @staticmethod
    def _first_n_spin(value):
        spin = QtWidgets.QSpinBox()
        spin.setRange(1, 1000000)
        spin.setValue(value)
        spin.setAccessibleName("Number of initial spectra to subtract")
        return spin

    def refresh_references(self):
        references = self.app.chirp_references()
        if self._recorded_reference is not None:
            references.append(self._recorded_reference)
        if references != self._references:
            previous = self.reference_combo.currentData()
            self._references = references
            self.reference_combo.clear()
            for reference in references:
                if reference is self._recorded_reference:
                    self.reference_combo.addItem(
                        reference["label"] + " · Recorded run", "recorded")
                else:
                    self.reference_combo.addItem(reference["label"], reference["id"])
            index = self.reference_combo.findData(previous)
            if index < 0:
                current = getattr(self.app.data.dataset, "node_id", None)
                index = self.reference_combo.findData(current)
            self.reference_combo.setCurrentIndex(
                index if index >= 0 else len(references) - 1)
        self._update_run()

    def _update_run(self, *_args):
        has_reference = self.reference_combo.currentIndex() >= 0
        self.hint.setVisible(not has_reference)
        self.run_button.setEnabled(
            has_reference and self.targets.rowCount() > 0
            and (self.workspace_check.isChecked() or self.csv_check.isChecked()))

    def batch_rows(self):
        rows = []
        for row in range(self.targets.rowCount()):
            subtract = self.targets.cellWidget(row, 1).isChecked()
            rows.append({
                "data": self.targets.item(row, 0).data(QtCore.Qt.UserRole),
                "bg_mode": "first_n" if subtract else "recorded",
                "first_n": self.targets.cellWidget(row, 2).value() if subtract else None,
            })
        return rows

    def add_paths(self, paths):
        seen = {batch._path_key(row["data"]) for row in self.batch_rows()}
        for path in paths:
            path = os.path.abspath(str(path))
            key = batch._path_key(path)
            if key in seen:
                continue
            seen.add(key)
            row = self.targets.rowCount()
            self.targets.insertRow(row)
            item = QtWidgets.QTableWidgetItem(os.path.basename(path))
            item.setData(QtCore.Qt.UserRole, path)
            item.setToolTip(path)
            self.targets.setItem(row, 0, item)
            subtract = QtWidgets.QCheckBox("Subtract")
            self.targets.setCellWidget(row, 1, subtract)
            count = self._first_n_spin(self.first_n.value())
            count.setEnabled(False)
            self.targets.setCellWidget(row, 2, count)
            subtract.toggled.connect(count.setEnabled)
        self._update_run()

    def showEvent(self, event):
        super().showEvent(event)
        self.seed_selected()

    def seed_selected(self):
        if self.targets.rowCount() == 0:
            self.add_selected()

    def add_selected(self):
        if self.app.controls_panel.selected_indices():
            self.add_paths(self.panel._loaded_source_paths(use_selection=True))

    def choose_files(self):
        paths, _selected = QtWidgets.QFileDialog.getOpenFileNames(
            self, "Choose Chirp Targets", "",
            "TA data (*.csv *.tsv *.ufs);;All files (*.*)")
        self.add_paths(paths)

    def remove_selected(self):
        rows = self.targets.selectionModel().selectedRows()
        for row in sorted((index.row() for index in rows), reverse=True):
            self.targets.removeRow(row)
        self._update_run()

    def apply_background_to_all(self):
        for row in range(self.targets.rowCount()):
            self.targets.cellWidget(row, 1).setChecked(True)
            self.targets.cellWidget(row, 2).setValue(self.first_n.value())

    def reset(self):
        self._recorded_reference = None
        self._outdir = ""
        self.targets.setRowCount(0)
        self.auto_offset.setChecked(False)
        self.workspace_check.setChecked(True)
        self.csv_check.setChecked(False)
        self.status.clear()
        self.refresh_references()

    def reuse(self, record):
        self._recorded_reference = record["shared_chirp"]
        self.auto_offset.setChecked(bool(self._recorded_reference["params"].get("estimate_offset")))
        self.refresh_references()
        self.reference_combo.setCurrentIndex(self.reference_combo.findData("recorded"))
        self.targets.setRowCount(0)
        for row in record.get("rows", []):
            if not row.get("data"):
                continue
            index = self.targets.rowCount()
            self.add_paths([row["data"]])
            if index < self.targets.rowCount() and row.get("bg_mode") == "first_n":
                self.targets.cellWidget(index, 1).setChecked(True)
                self.targets.cellWidget(index, 2).setValue(
                    row.get("first_n") or batch.DEFAULT_FIRST_N)
        options = record["options"]
        self.workspace_check.setChecked(bool(options["add_to_workspace"]))
        self.csv_check.setChecked(bool(options["write_csv"]))
        self.status.setText("Loaded the settings from %s." % record["id"])
        self._update_run()

    def run(self):
        if not self.run_button.isEnabled():
            return None
        write = self.csv_check.isChecked()
        if write:
            outdir = QtWidgets.QFileDialog.getExistingDirectory(
                self, "Choose CSV Output Folder", self._outdir)
            if not outdir:
                return None
            self._outdir = outdir
        reference = self._references[self.reference_combo.currentIndex()]
        params = dict(reference["params"])
        if self.auto_offset.isChecked():
            params["estimate_offset"] = True
        else:
            params.pop("estimate_offset", None)
        reference = {**reference, "params": params}
        options = {"add_to_workspace": self.workspace_check.isChecked(),
                   "write_csv": write, "outdir": self._outdir if write else ""}
        self.setEnabled(False)
        try:
            outcome = self.app.run_batch_workflow(
                self.batch_rows(), options, name="Shared Chirp",
                reference=reference, progress=self._progress)
        except (KeyError, OSError, ValueError) as exc:
            self.status.setText(str(exc))
            return None
        finally:
            self.setEnabled(True)
        result = outcome["result"]
        lines = ["%d added to project · %d CSV exported · %d failed" %
                 (outcome["added"], len(result["written"]), len(result["failed"]))]
        lines.extend("%s  %+.1f fs" % (os.path.basename(r["data"]), 1000*r["offset_ps"])
                     for r in result["results"][:5] if "offset_ps" in r)
        lines.extend(result["failed"][:5])
        self.status.setText("\n".join(lines))
        self.panel.refresh()
        return outcome

    def _progress(self, index, total, name):
        self.status.setText("Processing %d of %d · %s" % (index, total, name))
        QtWidgets.QApplication.processEvents(QtCore.QEventLoop.ExcludeUserInputEvents)
