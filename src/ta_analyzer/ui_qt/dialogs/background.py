# -*- coding: utf-8 -*-
"""背景校正对话框（Qt 版；v1 main.py:10428-10561 / ui/dialogs/background.py 移植）。

控件：前 n 条光谱条数输入（默认 15，输入自动预览，350 ms 防抖）+ FigurePreview
（前 n 条光谱叠加 + 平均背景曲线）。应用路径与 v1 完全一致：
params {"n_first": n} → run_pipeline_op("background_subtract") →
app._apply_op_result → app._record_op，成功后 toast + 关闭并回调 on_applied。

与 v1 的差异只在 UI 框架：无 Tk 模态 grab；"请输入数字/超范围"仍用
QMessageBox（静默自动预览路径只写 footer 状态，同 v1 silent 分支）。
"""
import warnings

import numpy as np
from PySide6 import QtCore, QtWidgets

from . import (DialogBase, apply_pipeline_step, current_dataset, show_error,
               show_info, show_toast, strings, theme_name)
from ..preview import FigurePreview, preview_theme_spec
from ..strings import ui_text

TITLE = "Background Correction"


class BackgroundDialog(DialogBase):
    """Average the first n spectra as the background (v1 open_background_dialog)."""

    OBJECT_NAME = "dialog_background"
    AUTO_PREVIEW_MS = 350

    def __init__(self, parent, app, on_applied=None):
        table = strings(app)
        lang = getattr(app, "lang", "EN")
        super().__init__(parent, ui_text(lang, "bg_title"), table.get("dlg_bg_sub"),
                         resizable=True, minsize=(780, 560))
        self.setObjectName(self.OBJECT_NAME)
        self.app = app
        self._lang = lang
        self._fit_state = {}
        self.on_applied = on_applied
        self._spec = preview_theme_spec(theme_name(app))

        top = QtWidgets.QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)
        top.addWidget(QtWidgets.QLabel(ui_text(lang, "bg_prompt")))
        self.n_edit = QtWidgets.QLineEdit("15", self)
        self.n_edit.setObjectName("bg_count_edit")
        self.n_edit.setFixedWidth(80)
        top.addWidget(self.n_edit)
        top.addStretch(1)
        self.body_layout.addLayout(top)

        self.preview_widget = FigurePreview(self, figsize=(6.2, 4.0))
        self.preview_widget.setObjectName("bg_preview")
        self.body_layout.addWidget(self.preview_widget, 1)
        self.ax = self.preview_widget.figure.add_subplot(111)

        self._auto_timer = QtCore.QTimer(self)
        self._auto_timer.setSingleShot(True)
        self._auto_timer.setInterval(self.AUTO_PREVIEW_MS)
        self._auto_timer.timeout.connect(self._auto_preview)
        self.n_edit.textChanged.connect(self._schedule_preview)

        self.add_footer_buttons([
            (table["preview"], self.refresh_preview, False),
            (table["cancel"], lambda: self._close(False), False),
            ("▶ " + table["apply"], self.apply, True),
        ])
        # 打开窗口时先按默认条数预览一次，之后输入数字自动重画（v1 同）。
        self.refresh_preview()

    # ------------------------------------------------------------------ #
    # 预览
    # ------------------------------------------------------------------ #
    def _schedule_preview(self, *_args):
        self._auto_timer.start()

    def _auto_preview(self):
        self._preview(silent=True)

    def _current_dataset(self):
        return current_dataset(self.app)

    def _preview(self, silent=False):
        """Redraw the average-background preview.

        silent=True is the path used by automatic previewing while typing:
        bad input just updates the footer hint instead of raising a modal
        error dialog for every partial keystroke.
        """
        dataset = self._current_dataset()
        if dataset is None:
            return None
        t = np.asarray(dataset.times, dtype=float)
        try:
            n = int(float(self.n_edit.text().strip()))
        except ValueError:
            if silent:
                self.set_status(ui_text(self._lang, "bg_err_need_count"))
                return None
            show_error(self, ui_text(self._lang, "bg_title"),
                       ui_text(self._lang, "bg_err_int"))
            return None
        if n <= 0 or n > t.size:
            msg = ui_text(self._lang, "bg_err_range").format(n=t.size)
            if silent:
                self.set_status(msg)
                return None
            show_error(self, ui_text(self._lang, "bg_title"), msg)
            return None
        wl = np.asarray(dataset.wavelengths, dtype=float)
        data = np.asarray(dataset.data, dtype=float)
        ax = self.ax
        ax.clear()
        # 前 n 条时间点的光谱
        for k in range(min(n, t.size)):
            ax.plot(wl, data[:, k], lw=0.6,
                    color=self._spec["retained"], alpha=0.5)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", category=RuntimeWarning)
            bg = np.nanmean(data[:, :n], axis=1)
        ax.plot(wl, bg, color=self._spec["marker"], lw=2,
                label=ui_text(self._lang, "bg_avg_legend").format(n=n))
        # 预览图与主图共用同一套坐标轴外观，切换绘图风格/主题时观感一致。
        self._style_axes(ax)
        ax.set_xlabel(ui_text(self._lang, "bg_xlabel_nm"))
        ax.set_ylabel(self._ylabel())
        ax.set_title(ui_text(self._lang, "bg_preview_title"), fontsize=9)
        ax.legend(fontsize=8)
        self.preview_widget.redraw()
        self._fit_state["bg"] = bg
        self._fit_state["n"] = n
        self.set_status(ui_text(self._lang, "bg_status_selected").format(n=n))
        return n

    def refresh_preview(self):
        """Preview 按钮 / 程序化预览入口（非静默错误提示）。"""
        return self._preview(silent=False)

    def _style_axes(self, ax):
        """套 v1 _style_axes 的预览外观（标题由调用方单独设置）。"""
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
        return signal_label(self.app.state.view.unit_scale)

    # ------------------------------------------------------------------ #
    # 关闭 / 应用
    # ------------------------------------------------------------------ #
    def _cleanup(self):
        if self._auto_timer.isActive():
            self._auto_timer.stop()
        if getattr(self.app, "_chirp_background_window", None) is self:
            self.app._chirp_background_window = None

    def _close(self, applied=False):
        if self.on_applied is not None and not applied:
            self.app._chirp_bg_pending = False
            self.app._chirp_main_view_snapshot = None
        self.cancel()

    def apply(self):
        """应用背景扣除（v1 _apply：参数只含 n_first，预览过才允许）。"""
        title = ui_text(self._lang, "bg_title")
        if "n" not in self._fit_state:
            show_info(self, title, ui_text(self._lang, "bg_preview_first"))
            return None
        source = self._current_dataset()
        if source is None:
            return None
        params = {"n_first": int(self._fit_state["n"])}
        try:
            dataset = apply_pipeline_step(
                self.app, "background_subtract", source, params)
        except Exception as exc:        # noqa: BLE001 - 算子/流水线错误弹框
            show_error(self, title, str(exc))
            return None
        applied_n = int(self._fit_state["n"])
        self._close(applied=True)
        show_toast(self.app, strings(self.app)["toast_bg"].format(n=applied_n))
        if self.on_applied:
            self.on_applied()
        return dataset


def open_background(app, on_applied=None):
    """打开背景校正对话框；无数据时提示并返回 None。"""
    lang = getattr(app, "lang", "EN")
    if current_dataset(app) is None:
        show_info(None, ui_text(lang, "bg_title"),
                  ui_text(lang, "open_csv_first"))
        return None
    dialog = BackgroundDialog(app if isinstance(app, QtWidgets.QWidget) else None,
                              app, on_applied=on_applied)
    if on_applied is not None:
        app._chirp_background_window = dialog
    dialog.show()
    return dialog
