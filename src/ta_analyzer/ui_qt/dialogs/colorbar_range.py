# -*- coding: utf-8 -*-
"""Compact single-popup colorbar Min/Max dialog with quick-fill chips."""
import math

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from ..i18n import L
from ..normalization import resolve_color_levels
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
                 unit_scale=1000.0, lang="EN", center_zero=True,
                 is_auto=False, quantity=None):
        super().__init__(parent)
        self.setObjectName(self.OBJECT_NAME)
        self.setModal(True)
        self._lang = str(lang or "EN")
        self._unit_scale = float(unit_scale)
        self._z = np.asarray(z_display, dtype=float)
        self._auto_mode = bool(is_auto)
        self._auto_explicit = False
        self._result = None

        self.setWindowTitle(ui_text(self._lang, "cbar_dialog_title"))

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        unit = quantity or signal_label(self._unit_scale)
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

        self.center_zero_btn = QtWidgets.QPushButton(
            ui_text(self._lang, "cbar_center_zero_btn"), self)
        self.center_zero_btn.setObjectName("colorbar_center_zero_btn")
        self.center_zero_btn.setCheckable(True)
        self.center_zero_btn.setChecked(bool(center_zero))
        self.center_zero_btn.setAutoDefault(False)
        self.center_zero_btn.setCursor(QtCore.Qt.PointingHandCursor)
        self.center_zero_btn.toggled.connect(self._on_center_zero_toggled)
        root.addWidget(self.center_zero_btn)

        self.center_zero_hint = QtWidgets.QLabel("", self)
        self.center_zero_hint.setObjectName("colorbar_center_zero_hint")
        self.center_zero_hint.setWordWrap(True)
        self.center_zero_hint.setStyleSheet("color: #64748B; font-size: 9pt;")
        self.center_zero_hint.setVisible(False)
        root.addWidget(self.center_zero_hint)

        self.error_label = QtWidgets.QLabel("", self)
        self.error_label.setObjectName("colorbar_range_error")
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color: #DC2626;")
        root.addWidget(self.error_label)

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel,
            self)
        table = L.get(self._lang) or L["EN"]
        ok_btn = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        if ok_btn is not None:
            ok_btn.setText(table["ok"])
            ok_btn.setProperty("primary", True)
            ok_btn.setDefault(True)
        cancel_btn = buttons.button(QtWidgets.QDialogButtonBox.Cancel)
        if cancel_btn is not None:
            cancel_btn.setText(table["cancel"])
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self.min_edit.textEdited.connect(self._on_manual_edit)
        self.max_edit.textEdited.connect(self._on_manual_edit)
        self.min_edit.textChanged.connect(self._update_center_zero_hint)
        self.max_edit.textChanged.connect(self._update_center_zero_hint)
        self.min_edit.returnPressed.connect(self._accept)
        self.max_edit.returnPressed.connect(self._accept)

        self._initial_texts = (self.min_edit.text(), self.max_edit.text())
        self._update_center_zero_hint()
        self.setMinimumWidth(360)
        self.adjustSize()

    def _on_manual_edit(self, _text=""):
        self._auto_mode = False
        self._auto_explicit = False
        self.error_label.setText("")
        self._update_center_zero_hint()

    def _on_center_zero_toggled(self, _checked=False):
        self._update_center_zero_hint()

    def _update_center_zero_hint(self, _text=""):
        if not self.center_zero_btn.isChecked():
            self.center_zero_hint.setText("")
            self.center_zero_hint.setVisible(False)
            return
        parsed = self._parse_fields()
        if parsed is not None and not (parsed[0] < 0.0 < parsed[1]):
            self.center_zero_hint.setText(
                ui_text(self._lang, "cbar_center_zero_one_sided_hint"))
            self.center_zero_hint.setVisible(True)
        else:
            self.center_zero_hint.setText("")
            self.center_zero_hint.setVisible(False)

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
        (lo, hi), _vc = resolve_color_levels(self._z)
        self._auto_mode = True
        self._auto_explicit = True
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
        auto_mode = bool(self._auto_mode)
        if auto_mode and not self._auto_explicit:
            if (self.min_edit.text(), self.max_edit.text()) != self._initial_texts:
                auto_mode = False
        self._auto_mode = auto_mode
        self._result = (float(lo), float(hi), auto_mode)
        self.accept()

    def values(self):
        if self._result is not None:
            return (self._result[0], self._result[1])
        return self._parse_fields()

    def is_auto(self):
        return bool(self._result[2]) if self._result is not None else bool(self._auto_mode)

    def is_center_zero(self):
        return bool(self.center_zero_btn.isChecked())

    def result_range(self):
        if self._result is not None:
            return self._result
        parsed = self._parse_fields()
        if parsed is None:
            return (None, None, bool(self._auto_mode))
        return (parsed[0], parsed[1], bool(self._auto_mode))
