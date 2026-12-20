# -*- coding: utf-8 -*-
"""时间零点校正对话框（Qt 版；v1 main.py:10563-10606 / ui/app.py:7206 移植）。

v1 只有"输入一个时间点 → t0_shift"，没有预览；B3 按 b3-plan §2.4 "所有对话框
带 FigurePreview"补一张当前动力学预览（当前 0 ps 与新零点的两条竖线），输入
非法时只在 footer 状态栏提示（与 v1 _apply 的 set_status 分支一致）。

应用路径：params {"t0": t0} → run_pipeline_op("t0_shift") →
app._apply_op_result → app._record_op；toast 文案与 v1 相同
（format_param_number 格式化）。
"""
import numpy as np
from PySide6 import QtCore, QtWidgets

from ...core.kernel import format_param_number
from . import (DialogBase, apply_pipeline_step, current_dataset, data_state,
               show_error, show_info, show_toast, strings, theme_name,
               view_state)
from ..preview import FigurePreview, preview_theme_spec
from ..strings import ui_text

TITLE = "Time Zero Correction"


class TimeZeroDialog(DialogBase):
    """Use one time point as the new time zero (v1 open_t0_dialog)。"""

    OBJECT_NAME = "dialog_t0"
    PREVIEW_DEBOUNCE_MS = 150

    def __init__(self, parent, app):
        table = strings(app)
        lang = getattr(app, "lang", "EN")
        super().__init__(parent, ui_text(lang, "t0_title"), table.get("dlg_t0_sub"),
                         resizable=True, minsize=(760, 520))
        self.setObjectName(self.OBJECT_NAME)
        self.app = app
        self._lang = lang
        self._spec = preview_theme_spec(theme_name(app))
        self._table = table

        top = QtWidgets.QVBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(4)
        top.addWidget(QtWidgets.QLabel(ui_text(lang, "t0_prompt"), self))
        self.value_edit = QtWidgets.QLineEdit("0.0", self)
        self.value_edit.setObjectName("t0_value_edit")
        self.value_edit.setFixedWidth(140)
        top.addWidget(self.value_edit)
        self.body_layout.addLayout(top)

        self.preview_widget = FigurePreview(self, figsize=(6.8, 4.0))
        self.preview_widget.setObjectName("t0_preview")
        self.body_layout.addWidget(self.preview_widget, 1)
        self.ax = self.preview_widget.figure.add_subplot(111)
        # v3.2.0：弹窗留白加大后预览变矮，给 x 轴标签留出底部边距，
        # 避免 "Time (ps)" 被预览控件底边裁掉（只影响预览排版）。
        self.preview_widget.figure.subplots_adjust(
            left=0.10, right=0.97, top=0.90, bottom=0.18)

        self._timer = QtCore.QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(self.PREVIEW_DEBOUNCE_MS)
        self._timer.timeout.connect(self.refresh_preview)
        self.value_edit.textChanged.connect(lambda _text: self._timer.start())
        self.value_edit.returnPressed.connect(self.refresh_preview)

        self.add_footer_buttons([
            (table["cancel"], self.cancel, False),
            ("▶ " + table["apply"], self.apply, True),
        ])
        self.refresh_preview()

    # ------------------------------------------------------------------ #
    # 取值 / 预览
    # ------------------------------------------------------------------ #
    def value(self):
        """输入框里的 t0；非法时 None（不弹框，v1 同）。"""
        text = self.value_edit.text().strip()
        try:
            return float(text)
        except ValueError:
            return None

    def set_value(self, value):
        self.value_edit.setText(str(value))

    def configure(self, *, t0=None):
        """Programmatically set the new time-zero value and refresh preview."""
        if t0 is not None:
            self.set_value(float(t0))
        self._timer.stop()
        return self.preview_summary()

    def preview_summary(self):
        """Refresh preview and return a JSON-safe summary dict."""
        val = self.refresh_preview()
        return {
            "valid": val is not None,
            "t0": float(val) if val is not None else None,
            "params": {"t0": float(val)} if val is not None else None,
            "status": self.status_label.text() if getattr(self, "status_label", None) is not None else "",
        }

    def refresh_preview(self):
        """绘制当前动力学 + 当前零点/新零点两条竖线。"""
        app = self.app
        data = data_state(app)
        if data.dataset is None:
            return None
        times = np.asarray(app._current_tr_times(), dtype=float)
        values = np.asarray(app._current_tr_values(), dtype=float)
        if times.size == 0 or values.size != times.size:
            return None
        t0 = self.value()
        ax = self.ax
        ax.clear()
        ax.plot(times, values, lw=1.2, color=self._spec["tr"])
        ax.axvline(0.0, color=self._spec["muted"], lw=1.0, ls=":",
                   label=ui_text(self._lang, "t0_cur_zero"))
        if t0 is not None:
            ax.axvline(t0, color=self._spec["marker"], lw=1.4, ls="--",
                       label=ui_text(self._lang, "t0_new_zero").format(
                           t0=format_param_number(t0)))
        self._style_axes(ax)
        ax.set_xlabel(ui_text(self._lang, "t0_xlabel_ps"))
        ax.set_ylabel(self._ylabel())
        ax.set_title(ui_text(self._lang, "t0_preview_title"), fontsize=9)
        ax.legend(fontsize=8, loc="best")
        self.preview_widget.redraw()
        if t0 is None:
            self.set_status(self._table.get("invalid_number",
                                            "Please enter a valid number."))
            return None
        self.set_status(ui_text(self._lang, "t0_status_val").format(
            t0=format_param_number(t0)))
        return t0

    def _style_axes(self, ax):
        helper = getattr(self.app, "_style_preview_axes", None)
        if callable(helper):
            return helper(ax)
        from .. import preview as preview_mod
        return preview_mod.style_axes(ax, self._spec, None)

    def _ylabel(self):
        helper = getattr(self.app, "_signal_ylabel", None)
        if callable(helper):
            return helper()
        from ..plotting import signal_label
        return signal_label(view_state(self.app).unit_scale)

    # ------------------------------------------------------------------ #
    # 应用
    # ------------------------------------------------------------------ #
    def apply(self):
        """应用时间零点校正（v1 _apply：params 只含 t0）。"""
        t0 = self.value()
        if t0 is None:
            self.set_status(self._table.get("invalid_number",
                                            "Please enter a valid number."))
            return None
        source = current_dataset(self.app)
        if source is None:
            return None
        params = {"t0": t0}
        try:
            dataset = apply_pipeline_step(
                self.app, "t0_shift", source, params)
        except Exception as exc:        # noqa: BLE001 - 算子/流水线错误弹框
            show_error(self, ui_text(self._lang, "t0_title"), str(exc))
            return None
        self.cancel()
        show_toast(self.app, strings(self.app)["toast_t0"].format(
            t0=format_param_number(t0)))
        return dataset


def open_t0(app):
    """打开时间零点校正对话框；无数据时提示并返回 None。"""
    lang = getattr(app, "lang", "EN")
    if current_dataset(app) is None:
        show_info(None, ui_text(lang, "t0_title"),
                  ui_text(lang, "open_csv_first"))
        return None
    dialog = TimeZeroDialog(app if isinstance(app, QtWidgets.QWidget) else None, app)
    dialog.show()
    return dialog
