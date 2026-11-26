# -*- coding: utf-8 -*-
"""Dialog for editing Lin-Log piecewise threshold t_lin and visible time range."""
import math

from PySide6 import QtCore, QtGui, QtWidgets

from ..i18n import L
from ..strings import ui_text


def _fmt_num(value):
    val = float(value)
    if val == 0.0:
        return "0"
    for fmt in ("%.6g", "%.12g", "%.17g"):
        text = fmt % val
        if float(text) == val:
            return text
    return repr(val)


class LinLogRangeDialog(QtWidgets.QDialog):
    """Modal dialog for editing t_lin (ps) and visible [t_min, t_max] (ps)."""

    OBJECT_NAME = "linlog_range_dialog"

    def __init__(self, parent, threshold_ps, t_min, t_max, *, lang="EN"):
        super().__init__(parent)
        self.setObjectName(self.OBJECT_NAME)
        self.setModal(True)
        self._lang = str(lang or "EN")
        self._result = None

        self.setWindowTitle(ui_text(self._lang, "linlog_dlg_title"))

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        hint = QtWidgets.QLabel(ui_text(self._lang, "linlog_dlg_hint"), self)
        hint.setWordWrap(True)
        root.addWidget(hint)

        mono = QtGui.QFont()
        mono.setFamilies(["Cascadia Mono", "Consolas", "monospace"])
        mono.setStyleHint(QtGui.QFont.Monospace)

        form = QtWidgets.QFormLayout()
        form.setSpacing(8)

        self.threshold_edit = QtWidgets.QLineEdit(_fmt_num(threshold_ps), self)
        self.threshold_edit.setObjectName("linlog_threshold_edit")
        self.threshold_edit.setProperty("role", "numeric")
        self.threshold_edit.setFont(mono)
        self.threshold_edit.setAlignment(QtCore.Qt.AlignRight)

        self.tmin_edit = QtWidgets.QLineEdit(_fmt_num(t_min), self)
        self.tmin_edit.setObjectName("linlog_tmin_edit")
        self.tmin_edit.setProperty("role", "numeric")
        self.tmin_edit.setFont(mono)
        self.tmin_edit.setAlignment(QtCore.Qt.AlignRight)

        self.tmax_edit = QtWidgets.QLineEdit(_fmt_num(t_max), self)
        self.tmax_edit.setObjectName("linlog_tmax_edit")
        self.tmax_edit.setProperty("role", "numeric")
        self.tmax_edit.setFont(mono)
        self.tmax_edit.setAlignment(QtCore.Qt.AlignRight)

        form.addRow(ui_text(self._lang, "linlog_dlg_threshold"), self.threshold_edit)
        form.addRow(ui_text(self._lang, "linlog_dlg_tmin"), self.tmin_edit)
        form.addRow(ui_text(self._lang, "linlog_dlg_tmax"), self.tmax_edit)
        root.addLayout(form)

        self.error_label = QtWidgets.QLabel("", self)
        self.error_label.setObjectName("linlog_range_error")
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color: #DC2626;")
        root.addWidget(self.error_label)

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel,
            self,
        )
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

        for edit in (self.threshold_edit, self.tmin_edit, self.tmax_edit):
            edit.textEdited.connect(lambda _t="": self.error_label.setText(""))
            edit.returnPressed.connect(self._accept)

        self.setMinimumWidth(380)
        self.adjustSize()

    def _accept(self):
        try:
            t_lin = float(self.threshold_edit.text().strip())
        except ValueError:
            self.error_label.setText(
                ui_text(self._lang, "linlog_dlg_err_threshold")
            )
            return
        if not math.isfinite(t_lin) or t_lin <= 0.0:
            self.error_label.setText(
                ui_text(self._lang, "linlog_dlg_err_threshold")
            )
            return
        try:
            t_min = float(self.tmin_edit.text().strip())
            t_max = float(self.tmax_edit.text().strip())
        except ValueError:
            self.error_label.setText(
                ui_text(self._lang, "linlog_dlg_err_range")
            )
            return
        if not (math.isfinite(t_min) and math.isfinite(t_max)) or t_min >= t_max:
            self.error_label.setText(
                ui_text(self._lang, "linlog_dlg_err_range")
            )
            return
        self._result = (float(t_lin), float(t_min), float(t_max))
        self.accept()

    def result_values(self):
        return self._result

    def threshold_value(self):
        if self._result is not None:
            return self._result[0]
        try:
            return float(self.threshold_edit.text().strip())
        except ValueError:
            return None

    def range_values(self):
        if self._result is not None:
            return (self._result[1], self._result[2])
        try:
            return (
                float(self.tmin_edit.text().strip()),
                float(self.tmax_edit.text().strip()),
            )
        except ValueError:
            return None
