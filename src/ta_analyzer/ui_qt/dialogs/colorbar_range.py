# -*- coding: utf-8 -*-
"""Compact single-popup colorbar Min/Max dialog with quick-fill chips."""
import math

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from ..plotting import robust_range, signal_label
from ..strings import ui_text


def _fmt_bound(value):
    v = float(value)
    if v == 0.0:
        return "0"
    for fmt in ("%.6g", "%.12g", "%.17g"):
        text = fmt % v
        if float(text) == v:
            return text
    return repr(v)


class ColorbarRangeDialog(QtWidgets.QDialog):
    """Modal dialog for editing heatmap colorbar limits in one form."""

    OBJECT_NAME = "colorbar_range_dialog"

    def __init__(self, parent, z_display, vmin, vmax, *,
                 unit_scale=1000.0, lang="EN"):
        super().__init__(parent)
        self.setObjectName(self.OBJECT_NAME)
        self.setModal(True)
        self._lang = str(lang or "EN")
        self._unit_scale = float(unit_scale)
        self._z = np.asarray(z_display, dtype=float)
        self._auto_mode = False
        self._result = None

        self.setWindowTitle(ui_text(self._lang, "cbar_dialog_title"))

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        unit = signal_label(self._unit_scale)
        form = QtWidgets.QFormLayout()
        form.setSpacing(8)

        mono = QtGui.QFont()
        mono.setFamilies(["Cascadia Mono", "Consolas", "monospace"])
        mono.setStyleHint(QtGui.QFont.Monospace)

        self.min_edit = QtWidgets.QLineEdit(_fmt_bound(vmin), self)
        self.min_edit.setObjectName("colorbar_min_edit")
        self.min_edit.setProperty("role", "numeric")
        self.min_edit.setFont(mono)
        self.min_edit.setAlignment(QtCore.Qt.AlignRight)

        self.max_edit = QtWidgets.QLineEdit(_fmt_bound(vmax), self)
        self.max_edit.setObjectName("colorbar_max_edit")
        self.max_edit.setProperty("role", "numeric")
        self.max_edit.setFont(mono)
        self.max_edit.setAlignment(QtCore.Qt.AlignRight)

        min_row = QtWidgets.QHBoxLayout()
        min_row.setContentsMargins(0, 0, 0, 0)
        min_row.setSpacing(6)
        min_row.addWidget(self.min_edit, 1)
        min_row.addWidget(QtWidgets.QLabel(unit, self))

        max_row = QtWidgets.QHBoxLayout()
        max_row.setContentsMargins(0, 0, 0, 0)
        max_row.setSpacing(6)
        max_row.addWidget(self.max_edit, 1)
        max_row.addWidget(QtWidgets.QLabel(unit, self))

        form.addRow(ui_text(self._lang, "cbar_min") + ":", min_row)
        form.addRow(ui_text(self._lang, "cbar_max") + ":", max_row)
        root.addLayout(form)

        chips = QtWidgets.QHBoxLayout()
        chips.setContentsMargins(0, 2, 0, 2)
        chips.setSpacing(6)

        self.sym_btn = QtWidgets.QPushButton(
            ui_text(self._lang, "cbar_chip_sym"), self)
        self.sym_btn.setObjectName("colorbar_chip_sym")
        self.sym_btn.setAutoDefault(False)
        self.sym_btn.clicked.connect(self._fill_symmetric)

        self.robust_btn = QtWidgets.QPushButton(
            ui_text(self._lang, "cbar_chip_robust"), self)
        self.robust_btn.setObjectName("colorbar_chip_robust")
        self.robust_btn.setAutoDefault(False)
        self.robust_btn.clicked.connect(self._fill_robust)

        self.auto_btn = QtWidgets.QPushButton(
            ui_text(self._lang, "cbar_chip_auto"), self)
        self.auto_btn.setObjectName("colorbar_chip_auto")
        self.auto_btn.setAutoDefault(False)
        self.auto_btn.clicked.connect(self._fill_auto)

        for btn in (self.sym_btn, self.robust_btn, self.auto_btn):
            btn.setCursor(QtCore.Qt.PointingHandCursor)
            chips.addWidget(btn)
        root.addLayout(chips)

        self.error_label = QtWidgets.QLabel("", self)
        self.error_label.setObjectName("colorbar_range_error")
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color: #DC2626;")
        root.addWidget(self.error_label)

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel,
            self)
        ok_btn = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        if ok_btn is not None:
            ok_btn.setProperty("primary", True)
            ok_btn.setDefault(True)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self.min_edit.textEdited.connect(self._on_manual_edit)
        self.max_edit.textEdited.connect(self._on_manual_edit)
        self.min_edit.returnPressed.connect(self._accept)
        self.max_edit.returnPressed.connect(self._accept)

        self.setMinimumWidth(360)
        self.adjustSize()

    def _on_manual_edit(self, _text=""):
        self._auto_mode = False
        self.error_label.setText("")

    def _parse_fields(self):
        try:
            lo = float(self.min_edit.text().strip())
            hi = float(self.max_edit.text().strip())
        except ValueError:
            return None
        if not (math.isfinite(lo) and math.isfinite(hi)):
            return None
        return (lo, hi)

    def _finite_data(self):
        return self._z[np.isfinite(self._z)]

    def _fill_symmetric(self):
        parsed = self._parse_fields()
        if parsed is not None:
            mag = max(abs(parsed[0]), abs(parsed[1]))
        else:
            finite = self._finite_data()
            mag = float(np.max(np.abs(finite))) if finite.size else 1.0
        if not math.isfinite(mag) or mag <= 0.0:
            finite = self._finite_data()
            mag = float(np.max(np.abs(finite))) if finite.size else 1.0
        if not math.isfinite(mag) or mag <= 0.0:
            mag = 1.0
        self._auto_mode = False
        self.error_label.setText("")
        self.min_edit.setText(_fmt_bound(-mag))
        self.max_edit.setText(_fmt_bound(mag))

    def _fill_robust(self):
        lo, hi = robust_range(self._z, 2.0, 98.0)
        self._auto_mode = False
        self.error_label.setText("")
        self.min_edit.setText(_fmt_bound(lo))
        self.max_edit.setText(_fmt_bound(hi))

    def _fill_auto(self):
        finite = self._finite_data()
        if finite.size:
            lo = float(np.min(finite))
            hi = float(np.max(finite))
            if lo == hi:
                pad = max(abs(lo) * 0.05, 0.5)
                lo -= pad
                hi += pad
        else:
            lo, hi = -1.0, 1.0
        self._auto_mode = True
        self.error_label.setText("")
        self.min_edit.setText(_fmt_bound(lo))
        self.max_edit.setText(_fmt_bound(hi))

    def _accept(self):
        parsed = self._parse_fields()
        if parsed is None:
            self.error_label.setText(ui_text(self._lang, "cbar_invalid_number"))
            return
        lo, hi = parsed
        if lo >= hi:
            self.error_label.setText(ui_text(self._lang, "cbar_invalid_order"))
            return
        self._result = (float(lo), float(hi), bool(self._auto_mode))
        self.accept()

    def values(self):
        if self._result is not None:
            return (self._result[0], self._result[1])
        return self._parse_fields()

    def is_auto(self):
        return bool(self._result[2]) if self._result is not None else bool(self._auto_mode)

    def result_range(self):
        if self._result is not None:
            return self._result
        parsed = self._parse_fields()
        if parsed is None:
            return (None, None, bool(self._auto_mode))
        return (parsed[0], parsed[1], bool(self._auto_mode))
