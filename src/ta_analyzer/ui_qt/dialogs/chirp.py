# -*- coding: utf-8 -*-
"""Chirp 校正对话框（Qt 版；v1 main.py:9518-9896 / ui/dialogs/chirp.py 移植）。

布局与 v1 一致：DETECTION（Half-Peak / Baseline-Jump 两组检测参数 + 按钮）、
OUTPUT（kinetics 时间轴 common/high-order/per-wavelength + heatmap common/
per-wavelength）、中间是当前数据热图预览（叠加检测点/拟合曲线/校正后热图），
footer 左侧状态栏显示拟合系数，右侧 Background Correction / Manual Fit /
Preview / Cancel / Apply。

应用路径（数值口径与 v1 逐项一致）：
fit_state + 输出模式 → chirp_ops._chirp_step_params(...) → params →
run_pipeline_op("chirp_correct", [source], params) → app._apply_op_result →
app._record_op。检测/拟合/校正数学全部调用 ui_qt/chirp_ops.py（v1 逐行移植，
已与 v1 方法做过 bit-exact 差分），本文件只做 UI 与状态编排。
"""
import numpy as np
from numpy import ma
from PySide6 import QtWidgets

from ...core.kernel import CHIRP_MODE_BY_LABEL, CHIRP_MODE_LABELS, CHIRP_OUTPUT_MODES
from . import (DialogBase, apply_pipeline_step, current_dataset, show_error,
               show_info, show_toast, strings, theme_name, view_state)
from ..preview import FigurePreview, preview_theme_spec
from ..strings import ui_text
from .. import chirp_ops

TITLE = "Chirp Correction (T0)"
HEATMAP_MODE_LABELS = ("Common interpolated", "Per-wavelength")

_CHIRP_MODE_KEYS = {
    "common": "chirp_mode_common",
    "high_order": "chirp_mode_high_order",
    "per_wavelength": "chirp_mode_per_wl",
}
_HEAT_MODE_ITEMS = (
    ("Common interpolated", "chirp_heat_common"),
    ("Per-wavelength", "chirp_heat_per_wl"),
)


class ChirpDialog(DialogBase):
    """Detect, fit and apply the chirp correction (v1 _open_chirp_dialog_inner)."""

    OBJECT_NAME = "dialog_chirp"

    def __init__(self, parent, app):
        table = strings(app)
        lang = getattr(app, "lang", "EN")
        super().__init__(parent, ui_text(lang, "chirp_title"), table.get("dlg_chirp_sub"),
                         resizable=True, minsize=(900, 620))
        self.setObjectName(self.OBJECT_NAME)
        # v3.2.0 QSS 让控制区更高（groupbox 卡片化 + 输出说明换行），
        # 默认窗口加高 70px，保证热图 x 轴标签/title 不被预览底边裁切。
        self.resize(980, 800)
        self.app = app
        self._lang = lang
        self._table = table
        self._spec = preview_theme_spec(theme_name(app))
        self.fit_state = {}
        self._wl_bounds = None
        self._cbar = None
        # v3.3.4：色标/坐标轴双击编辑后按当前视图（原始热图或校正预览）重画
        self._showing_preview = False
        self._preview_data = None
        dataset = current_dataset(app)
        times = np.asarray(dataset.times, dtype=float)
        wavelengths = np.asarray(dataset.wavelengths, dtype=float)
        # v3.3.4：默认时间窗 ±5 ps（用户要求；app.CHIRP_T0_WINDOW 已调为 5.0）。
        self._t0_window = float(getattr(app, "CHIRP_T0_WINDOW", 5.0))
        self._window_lo = float(getattr(app, "CHIRP_WINDOW_LO", -1.0))
        self._window_hi = float(getattr(app, "CHIRP_WINDOW_HI", 10.0))
        # v3.3.4：默认时间窗固定 ±5 ps（用户要求）。不按数据范围裁剪：
        # 即使数据从 -1 ps 开始，也显示 -5..5 ps，方便围绕 t0 看啁啾。
        self._default_ylim = (-self._t0_window, self._t0_window)

        # ---- DETECTION / OUTPUT 参数区（v1 同布局，两行 grid）----
        ctl = QtWidgets.QWidget(self)
        ctl_layout = QtWidgets.QGridLayout(ctl)
        ctl_layout.setContentsMargins(0, 0, 0, 0)
        ctl_layout.setHorizontalSpacing(8)
        ctl_layout.setVerticalSpacing(4)
        detection_label = QtWidgets.QLabel(ui_text(lang, "chirp_detection_hdr"), ctl)
        detection_label.setStyleSheet("font-weight: 600;")
        ctl_layout.addWidget(detection_label, 0, 0, 1, 2)

        peak_group = QtWidgets.QGroupBox(ui_text(lang, "chirp_half_peak_group"), ctl)
        peak_layout = QtWidgets.QHBoxLayout(peak_group)
        peak_layout.setContentsMargins(8, 5, 8, 5)
        peak_layout.setSpacing(4)
        peak_layout.addWidget(QtWidgets.QLabel(ui_text(lang, "chirp_peak_sigma")))
        self.thr_edit = QtWidgets.QLineEdit("9.0", peak_group)
        self.thr_edit.setObjectName("chirp_peak_sigma_edit")
        self.thr_edit.setFixedWidth(60)
        peak_layout.addWidget(self.thr_edit)
        self.half_peak_button = QtWidgets.QPushButton(
            ui_text(lang, "chirp_half_peak_btn"), peak_group)
        self.half_peak_button.setObjectName("chirp_half_peak_button")
        self.half_peak_button.clicked.connect(
            lambda _checked=False: self.detect_half_peak())
        peak_layout.addWidget(self.half_peak_button)
        peak_layout.addStretch(1)
        ctl_layout.addWidget(peak_group, 1, 0)

        jump_group = QtWidgets.QGroupBox(ui_text(lang, "chirp_jump_group"), ctl)
        jump_layout = QtWidgets.QHBoxLayout(jump_group)
        jump_layout.setContentsMargins(8, 5, 8, 5)
        jump_layout.setSpacing(4)
        jump_layout.addWidget(QtWidgets.QLabel(ui_text(lang, "chirp_jump_sigma")))
        self.jump_thr_edit = QtWidgets.QLineEdit("10.0", jump_group)
        self.jump_thr_edit.setObjectName("chirp_jump_sigma_edit")
        self.jump_thr_edit.setFixedWidth(50)
        jump_layout.addWidget(self.jump_thr_edit)
        jump_layout.addWidget(QtWidgets.QLabel(ui_text(lang, "chirp_start_sigma")))
        self.start_thr_edit = QtWidgets.QLineEdit("5.0", jump_group)
        self.start_thr_edit.setObjectName("chirp_start_sigma_edit")
        self.start_thr_edit.setFixedWidth(50)
        jump_layout.addWidget(self.start_thr_edit)
        jump_layout.addWidget(QtWidgets.QLabel(ui_text(lang, "chirp_points")))
        self.run_edit = QtWidgets.QLineEdit("3", jump_group)
        self.run_edit.setObjectName("chirp_run_edit")
        self.run_edit.setFixedWidth(40)
        jump_layout.addWidget(self.run_edit)
        self.noise_jump_button = QtWidgets.QPushButton(
            ui_text(lang, "chirp_noise_jump_btn"), jump_group)
        self.noise_jump_button.setObjectName("chirp_noise_jump_button")
        self.noise_jump_button.clicked.connect(
            lambda _checked=False: self.detect_noise_jump())
        jump_layout.addWidget(self.noise_jump_button)
        jump_layout.addStretch(1)
        ctl_layout.addWidget(jump_group, 1, 1)
        ctl_layout.setColumnStretch(0, 1)
        ctl_layout.setColumnStretch(1, 1)

        output_label = QtWidgets.QLabel(ui_text(lang, "chirp_output_hdr"), ctl)
        output_label.setStyleSheet("font-weight: 600;")
        ctl_layout.addWidget(output_label, 2, 0, 1, 2)

        output_group = QtWidgets.QGroupBox(ui_text(lang, "chirp_output_group"), ctl)
        output_layout = QtWidgets.QHBoxLayout(output_group)
        output_layout.setContentsMargins(8, 5, 8, 5)
        output_layout.setSpacing(5)
        output_layout.addWidget(QtWidgets.QLabel(ui_text(lang, "chirp_kin_axis")))
        self.apply_mode_combo = QtWidgets.QComboBox(output_group)
        self.apply_mode_combo.setObjectName("chirp_kinetics_mode_combo")
        for mode in CHIRP_OUTPUT_MODES:
            self.apply_mode_combo.addItem(
                ui_text(lang, _CHIRP_MODE_KEYS[mode], CHIRP_MODE_LABELS[mode]), mode)
        self.apply_mode_combo.setCurrentIndex(0)
        output_layout.addWidget(self.apply_mode_combo)
        output_layout.addWidget(QtWidgets.QLabel(ui_text(lang, "chirp_heat_axis")))
        self.heatmap_mode_combo = QtWidgets.QComboBox(output_group)
        self.heatmap_mode_combo.setObjectName("chirp_heatmap_mode_combo")
        for canonical, key in _HEAT_MODE_ITEMS:
            self.heatmap_mode_combo.addItem(ui_text(lang, key, canonical), canonical)
        view = view_state(app)
        self.heatmap_mode_combo.setCurrentIndex(
            1 if str(view.heatmap_mode) == "individual" else 0)
        output_layout.addWidget(self.heatmap_mode_combo)
        note = QtWidgets.QLabel(ui_text(lang, "chirp_per_wl_note"), output_group)
        note.setStyleSheet("color: %s;" % self._spec["muted"])
        # v3.2.0 QSS 加大了 groupbox 内边距；说明文字允许换行，避免 980px
        # 对话框右侧被裁切（只改视觉属性，文本不变）。
        note.setWordWrap(True)
        output_layout.addWidget(note, 1)
        ctl_layout.addWidget(output_group, 3, 0, 1, 2)
        self.body_layout.addWidget(ctl)

        # ---- 热图预览 ----
        self.preview_widget = FigurePreview(self, figsize=(6.2, 4.4))
        self.preview_widget.setObjectName("chirp_preview")
        self.body_layout.addWidget(self.preview_widget, 1)
        self.ax = self.preview_widget.figure.add_subplot(111)
        self.preview_widget.figure.subplots_adjust(left=0.12, right=0.86,
                                                   top=0.94, bottom=0.12)
        # v3.3.4：v1 预览交互——色标/时间轴/波长轴双击改范围（B3 未搬）
        self.preview_widget.doubleClickedFigure.connect(
            self._on_preview_double_click)

        # 初始范围/色标优先沿用主图快照（app.open_chirp_dialog 捕获），
        # 与 v1 的 ax_heat.get_xlim()/cbar.get_clim() 口径一致。
        snapshot = getattr(app, "_chirp_main_view_snapshot", None) or {}
        initial_xlim = snapshot.get("bl_xlim")
        if initial_xlim is None:
            initial_xlim = (float(wavelengths.min()), float(wavelengths.max()))
        initial_clim = (snapshot.get("vmin"), snapshot.get("vmax"))
        if initial_clim[0] is None or initial_clim[1] is None:
            values = np.asarray(dataset.data, dtype=float) * view.unit_scale
            initial_clim = (float(np.nanmin(values)), float(np.nanmax(values)))
        self._view = {"xlim": tuple(float(v) for v in initial_xlim),
                      "ylim": None, "with_overlay": False}
        self._clim = {"value": (float(initial_clim[0]),
                                float(initial_clim[1]))}

        self.add_footer_buttons([
            (ui_text(lang, "chirp_btn_bg"), self.open_background, False),
            (ui_text(lang, "chirp_btn_manual"), self.open_manual_fit, False),
            (table["preview"], self.preview_corrected, False),
            (table["cancel"], self.close, False),
            ("▶ " + table["apply"], self.apply, True),
        ], status_text=table.get("chirp_hint", ""))
        self.draw_heat(False)

    # ------------------------------------------------------------------ #
    # 热图 / 色标
    # ------------------------------------------------------------------ #
    def _dataset(self):
        return current_dataset(self.app)

    def _cmap(self):
        helper = getattr(self.app, "_get_cmap", None)
        if callable(helper):
            return helper()
        import matplotlib
        cmap = matplotlib.colormaps.get_cmap(
            view_state(self.app).cmap_name).copy()
        cmap.set_bad("none")
        return cmap

    def _ylabel(self):
        helper = getattr(self.app, "_signal_ylabel", None)
        if callable(helper):
            return helper()
        from ..plotting import signal_label
        return signal_label(view_state(self.app).unit_scale)

    def _style_axes(self, ax):
        """v3.2.0：预览轴跟随 UI 主题（深色主题下不再出现白底热图）。"""
        helper = getattr(self.app, "_style_preview_axes", None)
        if callable(helper):
            return helper(ax, None)
        from ..preview import style_axes
        return style_axes(ax, self._spec, None)

    def _style_colorbar(self):
        """色标轴跟随主题（色标由 _update_scale_bar 创建/更新）。"""
        if self._cbar is None:
            return
        spec = self._spec
        cax = self._cbar.ax
        cax.set_facecolor(spec["axes_bg"])
        cax.tick_params(colors=spec["text"], labelsize=8, length=2)
        for spine in cax.spines.values():
            spine.set_color(spec["axis"])
            spine.set_linewidth(spec.get("spine_width", 0.8))
        try:
            self._cbar.outline.set_edgecolor(spec["axis"])
        except Exception:       # noqa: BLE001 - 不同 matplotlib 版本的 outline 差异
            pass
        self._cbar.set_label(self._ylabel(), color=spec["text"])

    def _style_legend(self, legend):
        """图例跟随主题（检测点/拟合曲线叠加时使用）。"""
        if legend is None:
            return
        spec = self._spec
        frame = legend.get_frame()
        frame.set_facecolor(spec["legend_bg"])
        frame.set_edgecolor(spec["legend_edge"])
        try:
            frame.set_alpha(0.94)
        except Exception:       # noqa: BLE001
            pass
        for text in legend.get_texts():
            text.set_color(spec["text"])

    def _update_scale_bar(self, pm):
        """创建/更新色标（v1 _update_chirp_scale_bar 逐行移植）。"""
        if self._cbar is None:
            heat_pos = self.ax.get_position()
            cax = self.preview_widget.figure.add_axes(
                [heat_pos.x1 + 0.03, heat_pos.y0, 0.025, heat_pos.height])
            self._cbar = self.preview_widget.figure.colorbar(pm, cax=cax)
        else:
            self._cbar.mappable = pm
            self._cbar.update_normal(pm)
        if self._clim["value"] is not None:
            pm.set_clim(*self._clim["value"])
            self._cbar.update_normal(pm)
        heat_pos = self.ax.get_position()
        cbar_pos = self._cbar.ax.get_position()
        self._cbar.ax.set_position([
            heat_pos.x1 + 0.03, heat_pos.y0,
            cbar_pos.width, heat_pos.height])
        self._cbar.set_label(self._ylabel())
        self._cbar.ax.tick_params(labelsize=8, length=2)

    def draw_heat(self, with_overlay=False):
        """当前数据热图（可叠加检测点 + 拟合曲线，v1 _draw_heat）。"""
        self._view["with_overlay"] = with_overlay
        # 原始热图视图：任何新的检测/背景扣除/拟合都让旧的校正预览失效
        self._showing_preview = False
        self._preview_data = None
        dataset = self._dataset()
        if dataset is None:
            return None
        times = np.asarray(dataset.times, dtype=float)
        wavelengths = np.asarray(dataset.wavelengths, dtype=float)
        unit_scale = view_state(self.app).unit_scale
        ax = self.ax
        ax.clear()
        self._style_axes(ax)
        Z = ma.masked_invalid(np.asarray(dataset.data, dtype=float).T
                              * unit_scale)
        cm = self._cmap()
        pm = ax.pcolormesh(wavelengths, times, Z, cmap=cm, shading="auto")
        self._update_scale_bar(pm)
        self._style_colorbar()
        ax.set_xlabel(ui_text(self._lang, "bg_xlabel_nm"))
        ax.set_ylabel(ui_text(self._lang, "t0_xlabel_ps"))
        ax.set_title(ui_text(self._lang, "chirp_raw_title"))
        if self._view["xlim"] is not None:
            ax.set_xlim(*self._view["xlim"])
        if self._view["ylim"] is not None:
            ax.set_ylim(*self._view["ylim"])
        else:
            ax.set_ylim(*self._default_ylim)
        fit_state = self.fit_state
        if with_overlay and ("onset" in fit_state or "manual_pts" in fit_state):
            if fit_state.get("manual_mode") and fit_state.get("manual_pts"):
                pts = np.asarray(fit_state["manual_pts"])
                ax.scatter(pts[:, 0], pts[:, 1], s=24,
                           color=self._spec["chirp_manual"],
                           label=ui_text(self._lang, "chirp_legend_manual"), zorder=5)
            elif "onset" in fit_state:
                on = np.asarray(fit_state["onset"], dtype=float)
                m = np.isfinite(on)
                ax.scatter(wavelengths[m], on[m], s=20,
                           color=self._spec["chirp_onset"],
                           label=ui_text(self._lang, "chirp_legend_onset"), zorder=5)
            if "a" in fit_state:
                wl_fit = np.linspace(float(wavelengths.min()),
                                     float(wavelengths.max()), 400)
                t0_fit = chirp_ops.chirp_t0(
                    wl_fit, fit_state["a"], fit_state["b"], fit_state["c"],
                    self._wl_bounds)
                ax.plot(wl_fit, t0_fit, color=self._spec["chirp_fit"], lw=2,
                        label=ui_text(self._lang, "chirp_legend_fit"), zorder=6)
            self._style_legend(ax.legend(loc="upper right", fontsize=8))
        self.preview_widget.redraw()
        return pm

    # ------------------------------------------------------------------ #
    # 检测 / 拟合
    # ------------------------------------------------------------------ #
    def _fit_detected_onsets(self, onset, method_name):
        """Fit and display onset points produced by either detector."""
        dataset = self._dataset()
        wavelengths = np.asarray(dataset.wavelengths, dtype=float)
        times = np.asarray(dataset.times, dtype=float)
        onset, n_rejected = chirp_ops.filter_chirp_onset_outliers(
            wavelengths, times, onset,
            window_lo=self._window_lo, window_hi=self._window_hi)
        n_valid = int(np.isfinite(onset).sum())
        if n_valid < 3:
            show_info(
                self, "Chirp",
                "%s: not enough valid onsets (%d). "
                "Relax the corresponding threshold." % (method_name, n_valid))
            return None
        try:
            a, b, c, rms, wl_pts, t0_pts = chirp_ops.fit_chirp_from_onsets(
                wavelengths, onset)
        except Exception as exc:        # noqa: BLE001 - 拟合错误弹框
            show_error(self, "Chirp", "Fit failed: %s" % exc)
            return None
        self.fit_state["onset"] = onset
        self.fit_state["a"] = a
        self.fit_state["b"] = b
        self.fit_state["c"] = c
        self.fit_state["rms"] = rms
        self.fit_state["wl_pts"] = wl_pts
        self.fit_state["t0_pts"] = t0_pts
        self.fit_state["method"] = method_name
        self.fit_state["manual_mode"] = False
        self.fit_state.pop("manual_pts", None)
        self._set_wl_bounds((float(wl_pts.min()), float(wl_pts.max())))
        self.set_status(
            "%s: valid=%d, outliers removed=%d  a=%.4g  b=%.4g  "
            "c=%.4g  RMS=%.4g ps"
            % (method_name, n_valid, n_rejected, a, b, c, rms))
        self.draw_heat(True)
        return a, b, c, rms

    def _set_wl_bounds(self, bounds):
        """记录拟合波长范围，并同步到 app（v1 _chirp_wl_bounds 语义）。"""
        self._wl_bounds = None if bounds is None else (
            float(bounds[0]), float(bounds[1]))
        try:
            self.app._chirp_wl_bounds = self._wl_bounds
        except Exception:              # noqa: BLE001 - FakeApp 也允许
            pass

    def detect_half_peak(self):
        try:
            thr = float(self.thr_edit.text().strip())
        except ValueError:
            show_error(self, ui_text(self._lang, "chirp_title"),
                       ui_text(self._lang, "chirp_err_peak"))
            return None
        dataset = self._dataset()
        self.fit_state["detect"] = {"kind": "half_peak",
                                    "peak_sigma": float(thr)}
        onset = chirp_ops.detect_signal_onsets(
            np.asarray(dataset.wavelengths, dtype=float),
            np.asarray(dataset.times, dtype=float),
            np.asarray(dataset.data, dtype=float),
            threshold=thr, window_lo=self._window_lo,
            window_hi=self._window_hi)
        return self._fit_detected_onsets(onset, "Half-Peak Fit")

    def detect_noise_jump(self):
        try:
            thr = float(self.jump_thr_edit.text().strip())
            start_thr = float(self.start_thr_edit.text().strip())
            run = int(float(self.run_edit.text().strip()))
        except ValueError:
            show_error(self, ui_text(self._lang, "chirp_title"),
                       ui_text(self._lang, "chirp_err_jump"))
            return None
        dataset = self._dataset()
        self.fit_state["detect"] = {"kind": "noise_jump",
                                    "jump_sigma": float(thr),
                                    "start_sigma": float(start_thr),
                                    "run": int(run)}
        onset = chirp_ops.detect_baseline_jump_onsets(
            np.asarray(dataset.wavelengths, dtype=float),
            np.asarray(dataset.times, dtype=float),
            np.asarray(dataset.data, dtype=float),
            threshold=thr, min_above=run, start_threshold=start_thr,
            window_hi=self._window_hi)
        return self._fit_detected_onsets(onset, "Noise Jump Fit")

    # ------------------------------------------------------------------ #
    # 校正预览
    # ------------------------------------------------------------------ #
    def preview_corrected(self):
        """把拟合结果按当前输出模式画成校正后热图（v1 _preview_corrected）。"""
        if "a" not in self.fit_state:
            show_info(self, ui_text(self._lang, "chirp_title"), self._table.get(
                "detect_first", "Please run Detect & Fit first."))
            return None
        dataset = self._dataset()
        if dataset is None:
            return None
        wavelengths = np.asarray(dataset.wavelengths, dtype=float)
        times = np.asarray(dataset.times, dtype=float)
        data = np.asarray(dataset.data, dtype=float)
        fit = self.fit_state
        output_mode = (self.apply_mode_combo.currentData()
                       or CHIRP_MODE_BY_LABEL.get(
                           self.apply_mode_combo.currentText(), "common"))
        high_order = (output_mode == "high_order")
        if high_order:
            preview_times, corrected = (
                chirp_ops.apply_chirp_correction_high_order(
                    wavelengths, times, data,
                    fit["a"], fit["b"], fit["c"],
                    wl_bounds=self._wl_bounds))
        else:
            preview_times = times
            corrected = chirp_ops.apply_chirp_correction(
                wavelengths, times, data,
                fit["a"], fit["b"], fit["c"],
                wl_bounds=self._wl_bounds)
        self._draw_preview(preview_times, corrected, high_order)
        return corrected

    def _draw_preview(self, preview_times, corrected, high_order):
        """画校正后热图预览（与 draw_heat 共用坐标轴/色标/范围口径）。"""
        dataset = self._dataset()
        if dataset is None:
            return None
        wavelengths = np.asarray(dataset.wavelengths, dtype=float)
        unit_scale = view_state(self.app).unit_scale
        ax = self.ax
        ax.clear()
        Z = ma.masked_invalid(np.asarray(corrected, dtype=float).T
                              * unit_scale)
        cm = self._cmap()
        pm = ax.pcolormesh(wavelengths, preview_times, Z, cmap=cm,
                           shading="auto")
        self._update_scale_bar(pm)
        self._style_colorbar()
        ax.set_xlabel(ui_text(self._lang, "bg_xlabel_nm"))
        ax.set_ylabel(ui_text(self._lang, "t0_xlabel_ps"))
        ax.set_title(ui_text(
            self._lang,
            "chirp_preview_ho_title" if high_order else "chirp_preview_title"))
        if self._view["xlim"] is not None:
            ax.set_xlim(*self._view["xlim"])
        if self._view["ylim"] is not None:
            ax.set_ylim(*self._view["ylim"])
        else:
            ax.set_ylim(*self._default_ylim)
        self._showing_preview = True
        self._preview_data = (np.asarray(preview_times, dtype=float),
                              np.asarray(corrected, dtype=float),
                              bool(high_order))
        self.preview_widget.redraw()
        return pm

    # ------------------------------------------------------------------ #
    # 预览交互：色标/坐标轴双击改显示范围（v1 canvas button_press 语义）
    # ------------------------------------------------------------------ #
    def _ask_range(self, title, lo, hi):
        """弹 (min, max) 输入：复用主窗口 app._ask_range（v1 BaseDialog 同款）。"""
        helper = getattr(self.app, "_ask_range", None)
        if not callable(helper):
            return None
        value = helper(title, float(lo), float(hi))
        if value is None:
            return None
        try:
            low, high = float(value[0]), float(value[1])
        except (TypeError, ValueError, IndexError):
            return None
        if not (np.isfinite(low) and np.isfinite(high)) or high <= low:
            return None
        return (low, high)

    def _current_xlim(self):
        dataset = self._dataset()
        wavelengths = np.asarray(dataset.wavelengths, dtype=float)
        return (float(wavelengths.min()), float(wavelengths.max()))

    def _redraw_current(self):
        """按当前视图重画：预览态保持校正后热图，否则回到原始热图。"""
        if self._showing_preview and self._preview_data is not None:
            preview_times, corrected, high_order = self._preview_data
            self._draw_preview(preview_times, corrected, high_order)
        else:
            self.draw_heat(self._view["with_overlay"])

    def _axis_hit(self, axis, axis_name, x_px, y_px):
        """双击是否命中某坐标轴：刻度文本 bbox 或轴带（v1 ticklabel 命中 + 放宽）。"""
        renderer = self.preview_widget.figure.canvas.get_renderer()
        for label in axis.get_ticklabels():
            if not label.get_visible():
                continue
            try:
                bbox = label.get_window_extent(renderer)
            except Exception:       # noqa: BLE001 - 退化轴跳过
                continue
            if bbox is not None and bbox.contains(x_px, y_px):
                return True
        bbox = self.ax.bbox
        if axis_name == "y":
            # 数据区左侧的 Y 轴带（含刻度标签区域）
            return (bbox.x0 - 96.0 <= x_px <= bbox.x0 + 2.0
                    and bbox.y0 - 2.0 <= y_px <= bbox.y1 + 2.0)
        # 数据区下方的 X 轴带（含刻度标签区域）
        return (bbox.y0 - 44.0 <= y_px <= bbox.y0 + 2.0
                and bbox.x0 - 2.0 <= x_px <= bbox.x1 + 2.0)

    def _on_preview_double_click(self, x_px, y_px):
        """预览双击：色标改上下限；时间轴/波长轴改显示范围（v1 同）。"""
        if self._dataset() is None or self._cbar is None:
            return False
        # 1) 色标任意位置 -> 色标上下限（v1 _on_dlg_colorbar_press）
        try:
            if self._cbar.ax.bbox.contains(x_px, y_px):
                current = self._clim["value"]
                if current is None:
                    current = tuple(float(v)
                                    for v in self._cbar.mappable.get_clim())
                value = self._ask_range("Chirp Colorbar Range", *current)
                if value is not None:
                    self._clim["value"] = value
                self._redraw_current()
                return True
        except Exception:       # noqa: BLE001 - 色标未就绪时不外溢
            pass
        # 2) 主坐标轴刻度/轴带 -> 显示范围（v1 _on_dlg_axis_press）
        for axis_name, axis in (("x", self.ax.xaxis), ("y", self.ax.yaxis)):
            if not self._axis_hit(axis, axis_name, x_px, y_px):
                continue
            if axis_name == "y":
                limit = self._view["ylim"] or self._default_ylim
                value = self._ask_range("Time Range (ps)", *limit)
                if value is not None:
                    self._view["ylim"] = value
            else:
                limit = self._view["xlim"] or self._current_xlim()
                value = self._ask_range("Wavelength Range (nm)", *limit)
                if value is not None:
                    self._view["xlim"] = value
            self._redraw_current()
            return True
        return False

    # ------------------------------------------------------------------ #
    # 子对话框
    # ------------------------------------------------------------------ #
    def open_background(self):
        from .background import open_background
        return open_background(self.app, on_applied=self._on_background_applied)

    def _on_background_applied(self):
        """背景扣除改变了当前数据集：旧拟合作废，按新数据重画。"""
        if getattr(self, "_closed", False):
            return
        try:
            import shiboken6
            if not shiboken6.isValid(self):
                return
        except Exception:
            pass
        if not self.isVisible():
            return
        self.fit_state.clear()
        self._set_wl_bounds(None)
        dataset = self._dataset()
        if dataset is None:
            return
        self._default_ylim = (-self._t0_window, self._t0_window)
        self.set_status(ui_text(self._lang, "chirp_bg_done_status"))
        self.draw_heat(False)

    def open_manual_fit(self):
        from .manual_fit import open_manual_fit
        return open_manual_fit(
            self.app, host_win=self, host_fit_state=self.fit_state,
            host_refresh=lambda: self.draw_heat(True))

    # ------------------------------------------------------------------ #
    # 应用
    # ------------------------------------------------------------------ #
    def build_params(self):
        """按当前 fit_state + 输出模式组装 run_pipeline_op 的 params（v1 口径）。"""
        output_mode = (self.apply_mode_combo.currentData()
                       or CHIRP_MODE_BY_LABEL.get(
                           self.apply_mode_combo.currentText(), "common"))
        heatmap_label = (self.heatmap_mode_combo.currentData()
                         or self.heatmap_mode_combo.currentText())
        return chirp_ops._chirp_step_params(
            self.fit_state, output_mode, heatmap_label,
            wl_bounds=self._wl_bounds)

    def apply(self):
        """应用 chirp 校正（v1 do_apply：params 与 v1 完全一致）。"""
        if "a" not in self.fit_state:
            show_info(self, ui_text(self._lang, "chirp_title"), self._table.get(
                "detect_first", "Please run Detect & Fit first."))
            return None
        params = self.build_params()
        source = self._dataset()
        if source is None:
            return None
        try:
            dataset = apply_pipeline_step(
                self.app, "chirp_correct", source, params)
        except Exception as exc:        # noqa: BLE001 - 算子/流水线错误弹框
            show_error(self, ui_text(self._lang, "chirp_title"), str(exc))
            return None
        self.close()
        if getattr(self.app, "_chirp_window", None) is self:
            self.app._chirp_window = None
        self.app._chirp_bg_pending = False
        show_toast(self.app, strings(self.app)["toast_chirp"])
        return dataset

    def _cleanup(self):
        """关闭/销毁时清掉 app 上的窗口引用与背景挂起标志（v1 同）。"""
        self._closed = True
        bg_win = getattr(self.app, "_chirp_background_window", None)
        if bg_win is not None:
            try:
                if getattr(bg_win, "on_applied", None) == self._on_background_applied:
                    bg_win.on_applied = None
            except RuntimeError:
                pass
        if getattr(self.app, "_chirp_window", None) is self:
            self.app._chirp_window = None
        self.app._chirp_bg_pending = False

    # ------------------------------------------------------------------ #
    # 程序化入口（门禁/脚本用）
    # ------------------------------------------------------------------ #
    def set_fit(self, a, b, c, rms=0.0, method="Half-Peak Fit", detect=None,
                wl_bounds=None):
        """注入一组固定拟合系数（门禁用；等价于检测+拟合完成后的状态）。"""
        dataset = self._dataset()
        wavelengths = np.asarray(dataset.wavelengths, dtype=float)
        if wl_bounds is None:
            wl_bounds = (float(wavelengths.min()), float(wavelengths.max()))
        self.fit_state.clear()
        self.fit_state.update({"a": float(a), "b": float(b), "c": float(c),
                               "rms": float(rms), "method": str(method)})
        if detect is not None:
            self.fit_state["detect"] = detect
        self._set_wl_bounds(wl_bounds)
        self.set_status(
            "Fixed fit: a=%.4g  b=%.4g  c=%.4g  RMS=%.4g ps"
            % (float(a), float(b), float(c), float(rms)))
        self.draw_heat(True)
        return self.fit_state

    def set_kinetics_mode(self, mode_or_label):
        """程序化选择 kinetics 输出模式（mode 名或 v1 下拉文字）。"""
        canonical = CHIRP_MODE_BY_LABEL.get(mode_or_label, mode_or_label)
        index = self.apply_mode_combo.findData(canonical)
        if index < 0:
            label = CHIRP_MODE_LABELS.get(mode_or_label, mode_or_label)
            index = self.apply_mode_combo.findText(str(label))
        if index >= 0:
            self.apply_mode_combo.setCurrentIndex(index)
        return self.apply_mode_combo.currentText()

    def set_heatmap_mode(self, label):
        index = self.heatmap_mode_combo.findData(str(label))
        if index < 0:
            index = self.heatmap_mode_combo.findText(str(label))
        if index >= 0:
            self.heatmap_mode_combo.setCurrentIndex(index)
        return self.heatmap_mode_combo.currentText()


def open_chirp(app):
    """打开 Chirp 对话框（单实例，重复调用时前置已有窗口）；无数据返回 None。"""
    lang = getattr(app, "lang", "EN")
    if current_dataset(app) is None:
        show_info(None, ui_text(lang, "chirp_title"),
                  ui_text(lang, "open_csv_first"))
        return None
    existing = getattr(app, "_chirp_window", None)
    if isinstance(existing, QtWidgets.QDialog):
        try:
            if existing.isVisible():
                existing.raise_()
                existing.activateWindow()
                return existing
        except RuntimeError:            # 窗口已随主窗口销毁
            pass
        app._chirp_window = None
    dialog = ChirpDialog(app if isinstance(app, QtWidgets.QWidget) else None, app)
    app._chirp_window = dialog
    dialog.show()
    return dialog
