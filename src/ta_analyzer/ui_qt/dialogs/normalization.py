# -*- coding: utf-8 -*-
"""Compact modal dialog for custom window/range normalization."""
import math

from PySide6 import QtCore, QtGui, QtWidgets

from ..i18n import L
from ..normalization import MODE_PEAK_RANGE, MODE_WINDOW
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


class NormalizationRangeDialog(QtWidgets.QDialog):
    """Modal dialog to choose Window Mean or Peak-in-Range normalization."""

    OBJECT_NAME = "normalization_range_dialog"

    def __init__(
        self,
        parent,
        which,
        *,
        default_lo,
        default_hi,
        visible_range=None,
        selected_coord=None,
        bounds=None,
        initial_mode=MODE_WINDOW,
        flip_positive=False,
        lang="EN",
    ):
        super().__init__(parent)
        self.setObjectName(self.OBJECT_NAME)
        self.setModal(True)
        self._which = "tr" if which == "tr" else "bl"
        self._lang = str(lang or "EN")
        self._visible_range = (
            tuple(sorted((float(visible_range[0]), float(visible_range[1]))))
            if visible_range is not None
            else None
        )
        self._selected_coord = (
            None if selected_coord is None else float(selected_coord)
        )
        self._bounds = (
            tuple(sorted((float(bounds[0]), float(bounds[1]))))
            if bounds is not None
            else None
        )
        self._result = None

        unit = "ps" if self._which == "tr" else "nm"
        self.setWindowTitle(
            ui_text(
                self._lang,
                "norm_dlg_title_tr" if self._which == "tr" else "norm_dlg_title_bl",
            )
        )

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        hint = QtWidgets.QLabel(ui_text(self._lang, "norm_dlg_hint"), self)
        hint.setWordWrap(True)
        root.addWidget(hint)

        mode_row = QtWidgets.QHBoxLayout()
        mode_row.setContentsMargins(0, 0, 0, 0)
        mode_row.setSpacing(12)
        self.window_radio = QtWidgets.QRadioButton(
            ui_text(self._lang, "norm_dlg_mode_window"), self
        )
        self.window_radio.setObjectName("norm_mode_window_radio")
        self.peak_radio = QtWidgets.QRadioButton(
            ui_text(self._lang, "norm_dlg_mode_peak"), self
        )
        self.peak_radio.setObjectName("norm_mode_peak_radio")
        if initial_mode == MODE_PEAK_RANGE:
            self.peak_radio.setChecked(True)
        else:
            self.window_radio.setChecked(True)
        mode_row.addWidget(self.window_radio)
        mode_row.addWidget(self.peak_radio)
        mode_row.addStretch(1)
        root.addLayout(mode_row)

        mono = QtGui.QFont()
        mono.setFamilies(["Cascadia Mono", "Consolas", "monospace"])
        mono.setStyleHint(QtGui.QFont.Monospace)

        form = QtWidgets.QFormLayout()
        form.setSpacing(8)

        self.from_edit = QtWidgets.QLineEdit(_fmt_num(default_lo), self)
        self.from_edit.setObjectName("norm_from_edit")
        self.from_edit.setProperty("role", "numeric")
        self.from_edit.setFont(mono)
        self.from_edit.setAlignment(QtCore.Qt.AlignRight)

        self.to_edit = QtWidgets.QLineEdit(_fmt_num(default_hi), self)
        self.to_edit.setObjectName("norm_to_edit")
        self.to_edit.setProperty("role", "numeric")
        self.to_edit.setFont(mono)
        self.to_edit.setAlignment(QtCore.Qt.AlignRight)

        from_row = QtWidgets.QHBoxLayout()
        from_row.setContentsMargins(0, 0, 0, 0)
        from_row.setSpacing(6)
        from_row.addWidget(self.from_edit, 1)
        from_row.addWidget(QtWidgets.QLabel(unit, self))

        to_row = QtWidgets.QHBoxLayout()
        to_row.setContentsMargins(0, 0, 0, 0)
        to_row.setSpacing(6)
        to_row.addWidget(self.to_edit, 1)
        to_row.addWidget(QtWidgets.QLabel(unit, self))

        form.addRow(ui_text(self._lang, "norm_dlg_from"), from_row)
        form.addRow(ui_text(self._lang, "norm_dlg_to"), to_row)
        root.addLayout(form)

        chips = QtWidgets.QHBoxLayout()
        chips.setContentsMargins(0, 2, 0, 2)
        chips.setSpacing(6)

        self.sel_chip_btn = QtWidgets.QPushButton(
            ui_text(self._lang, "norm_dlg_chip_selected"), self
        )
        self.sel_chip_btn.setObjectName("norm_chip_selected")
        self.sel_chip_btn.setAutoDefault(False)
        self.sel_chip_btn.setCursor(QtCore.Qt.PointingHandCursor)
        self.sel_chip_btn.setEnabled(
            self._selected_coord is not None and math.isfinite(self._selected_coord)
        )
        self.sel_chip_btn.clicked.connect(self._fill_around_selected)

        self.vis_chip_btn = QtWidgets.QPushButton(
            ui_text(self._lang, "norm_dlg_chip_visible"), self
        )
        self.vis_chip_btn.setObjectName("norm_chip_visible")
        self.vis_chip_btn.setAutoDefault(False)
        self.vis_chip_btn.setCursor(QtCore.Qt.PointingHandCursor)
        self.vis_chip_btn.setEnabled(self._visible_range is not None)
        self.vis_chip_btn.clicked.connect(self._fill_visible_range)

        chips.addWidget(self.sel_chip_btn)
        chips.addWidget(self.vis_chip_btn)
        chips.addStretch(1)
        root.addLayout(chips)

        self.flip_check = QtWidgets.QCheckBox(
            ui_text(self._lang, "norm_flip_positive"), self
        )
        self.flip_check.setObjectName("norm_flip_check")
        self.flip_check.setChecked(bool(flip_positive))
        root.addWidget(self.flip_check)

        self.error_label = QtWidgets.QLabel("", self)
        self.error_label.setObjectName("norm_range_error")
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

        for edit in (self.from_edit, self.to_edit):
            edit.textEdited.connect(lambda _t="": self.error_label.setText(""))
            edit.returnPressed.connect(self._accept)

        self.setMinimumWidth(380)
        self.adjustSize()

    def _fill_around_selected(self):
        if self._selected_coord is None or not math.isfinite(self._selected_coord):
            return
        span = 0.0
        if self._bounds is not None:
            span = abs(self._bounds[1] - self._bounds[0])
        elif self._visible_range is not None:
            span = abs(self._visible_range[1] - self._visible_range[0])
        cap = 0.5 if self._which == "tr" else 5.0
        half = min(cap, 0.02 * span) if span > 0.0 else cap
        if half <= 0.0:
            half = cap
        lo = self._selected_coord - half
        hi = self._selected_coord + half
        if self._bounds is not None:
            b_lo, b_hi = self._bounds
            lo = max(b_lo, min(b_hi, lo))
            hi = max(b_lo, min(b_hi, hi))
        if hi <= lo:
            lo = self._selected_coord - half
            hi = self._selected_coord + half
        self.error_label.setText("")
        self.from_edit.setText(_fmt_num(lo))
        self.to_edit.setText(_fmt_num(hi))

    def _fill_visible_range(self):
        if self._visible_range is None:
            return
        lo, hi = self._visible_range
        self.error_label.setText("")
        self.from_edit.setText(_fmt_num(lo))
        self.to_edit.setText(_fmt_num(hi))

    def _accept(self):
        try:
            lo = float(self.from_edit.text().strip())
            hi = float(self.to_edit.text().strip())
        except ValueError:
            self.error_label.setText(ui_text(self._lang, "norm_dlg_err_range"))
            return
        if not (math.isfinite(lo) and math.isfinite(hi)) or lo >= hi:
            self.error_label.setText(ui_text(self._lang, "norm_dlg_err_range"))
            return
        mode = MODE_PEAK_RANGE if self.peak_radio.isChecked() else MODE_WINDOW
        self._result = {
            "mode": mode,
            "x_range": (float(lo), float(hi)),
            "flip_positive": bool(self.flip_check.isChecked()),
        }
        self.accept()

    def result_spec(self):
        """Return chosen spec dict on accept, or None."""
        return self._result
