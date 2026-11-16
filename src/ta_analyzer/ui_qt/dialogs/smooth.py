# -*- coding: utf-8 -*-
"""Preview and apply smoothing along the time or wavelength axis."""
import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from ...core.kernel import (SMOOTH_AXES, SMOOTH_AXIS_LABELS, SMOOTH_DEFAULT_POLYORDER,
                           SMOOTH_DEFAULT_WINDOW, SMOOTH_METHODS, SMOOTH_METHOD_LABELS,
                           SMOOTH_MIN_WINDOW,
                           _odd_window, effective_smooth_window,
                           format_param_number, median_spacing, smooth_curve)
from . import (DialogBase, apply_pipeline_step, current_dataset, data_state,
               show_error, show_info, show_toast, strings, theme_name,
               view_state)
from ..pipeline import curve_slice
from ..plotting import EV_NM_FACTOR, signal_label, wl_axis_label, wl_mode_is_ev
from ..preview import FigurePreview, preview_theme_spec

TITLE = "Smooth Data"


class SmoothDialog(DialogBase):
    """Smooth the whole matrix along the time or the wavelength axis."""

    OBJECT_NAME = "dialog_smooth"

    def __init__(self, parent, app, source=None, profile=None):
        table = strings(app)
        source = source if source is not None else current_dataset(app)
        subtitle = table.get("dlg_smooth_sub", "")
        if source is not None:
            subtitle += "\n" + source.name
        super().__init__(parent, TITLE, subtitle,
                         resizable=True, minsize=(900, 640))
        self.setObjectName(self.OBJECT_NAME)
        if self.subtitle_label is not None:
            self.subtitle_label.setTextFormat(QtCore.Qt.PlainText)
        self.app = app
        self.source = source
        self._spec = preview_theme_spec(theme_name(app))
        data = data_state(app)
        self._t_idx = data.tr_t_idx if profile == "kinetics" else data.t_idx
        self._wl_idx = data.tr_wl_idx if profile == "kinetics" else data.wl_idx
        view = view_state(app)
        self._spectrum_mode = view.heatmap_mode
        self._kinetics_mode = getattr(app, "chirp_kinetics_mode", "common")
        self._axis_buttons = {}
        self._method_buttons = {}

        opts = QtWidgets.QHBoxLayout()
        opts.setContentsMargins(0, 0, 0, 0)
        opts.setSpacing(8)

        axis_box = QtWidgets.QGroupBox("Smooth along", self)
        axis_layout = QtWidgets.QVBoxLayout(axis_box)
        for axis in SMOOTH_AXES:
            button = QtWidgets.QRadioButton(SMOOTH_AXIS_LABELS[axis], axis_box)
            button.setObjectName("smooth_axis_" + axis)
            self._axis_buttons[axis] = button
            axis_layout.addWidget(button)
        self.set_axis("wavelength" if profile == "spectrum" else "time")
        opts.addWidget(axis_box, 1)

        method_box = QtWidgets.QGroupBox("Method", self)
        method_layout = QtWidgets.QVBoxLayout(method_box)
        for method in SMOOTH_METHODS:
            button = QtWidgets.QRadioButton(SMOOTH_METHOD_LABELS[method],
                                            method_box)
            button.setObjectName("smooth_method_" + method)
            self._method_buttons[method] = button
            method_layout.addWidget(button)
        self.set_method("adjacent")
        opts.addWidget(method_box, 1)

        window_box = QtWidgets.QGroupBox("Parameters", self)
        window_layout = QtWidgets.QFormLayout(window_box)
        self.window_edit = QtWidgets.QLineEdit(str(SMOOTH_DEFAULT_WINDOW),
                                               window_box)
        self.window_edit.setObjectName("smooth_window_edit")
        self.window_edit.setFixedWidth(80)
        validator = QtGui.QIntValidator(self.window_edit)
        validator.setBottom(SMOOTH_MIN_WINDOW)
        self.window_edit.setValidator(validator)
        self.window_edit.setToolTip(
            "Enter an odd number of points (3 or more). Even values round up. "
            "For FFT, this sets the cutoff period in samples.")
        window_label = QtWidgets.QLabel("Window points", window_box)
        window_layout.addRow(window_label, self.window_edit)
        self._method_buttons["fft"].toggled.connect(
            lambda selected: window_label.setText(
                "Cutoff period (points)" if selected else "Window points"))
        self.order_edit = QtWidgets.QSpinBox(window_box)
        self.order_edit.setObjectName("smooth_polyorder_edit")
        self.order_edit.setFixedWidth(80)
        max_order = (max(self.source.data.shape) - 1 if self.source is not None
                     else SMOOTH_DEFAULT_POLYORDER)
        self.order_edit.setRange(0, max_order)
        self.order_edit.setValue(SMOOTH_DEFAULT_POLYORDER)
        self.order_edit.setToolTip("The effective window must have at least two more points than the order.")
        self.order_edit.setEnabled(False)
        window_layout.addRow("Polynomial order", self.order_edit)
        self._method_buttons["savgol"].toggled.connect(self.order_edit.setEnabled)
        opts.addWidget(window_box, 0)
        self.body_layout.addLayout(opts)

        self.preview_widget = FigurePreview(self, figsize=(6.8, 4.0))
        self.preview_widget.setObjectName("smooth_preview")
        self.body_layout.addWidget(self.preview_widget, 1)
        self.ax = self.preview_widget.figure.add_subplot(111)
        # v3.2.0：弹窗留白加大后预览变矮，给 x 轴标签留出底部边距。
        self.preview_widget.figure.subplots_adjust(
            left=0.10, right=0.97, top=0.90, bottom=0.18)
        # Axis limits and scale are kept per previewed axis, so switching
        # between the kinetics and the spectrum preview does not carry a range
        # over to a different coordinate.
        self._view = {name: {"xlim": None, "ylim": None, "xlog": False}
                      for name in SMOOTH_AXES}
        if profile == "kinetics":
            self._view["time"]["xlog"] = view.tr_scale == "log"

        hint = QtWidgets.QLabel(
            "Preview compares one curve. Apply creates a new dataset with the full "
            "matrix smoothed along the selected axis. Missing points are preserved.", self)
        hint.setWordWrap(True)
        hint.setStyleSheet("color: %s;" % self._spec["muted"])
        self.body_layout.addWidget(hint)

        apply_label = "▶ " + table["apply"]
        self.add_footer_buttons([
            (table["preview"], self.refresh_preview, False),
            (table["cancel"], self.cancel, False),
            (apply_label, self.apply, True),
        ])
        self._apply_button = self.footer_buttons[apply_label]
        self._preview_timer = QtCore.QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(160)
        self._preview_timer.timeout.connect(self.refresh_preview)
        for button in (*self._axis_buttons.values(), *self._method_buttons.values()):
            button.toggled.connect(lambda checked: checked and self._schedule_preview())
        self.window_edit.textChanged.connect(self._schedule_preview)
        self.order_edit.valueChanged.connect(self._schedule_preview)
        self.refresh_preview()

    def keyPressEvent(self, event):
        if (event.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter)
                and not isinstance(self.focusWidget(), QtWidgets.QPushButton)):
            self.refresh_preview()
            event.accept()
        else:
            super().keyPressEvent(event)

    # ------------------------------------------------------------------ #
    # 选择 / 曲线
    # ------------------------------------------------------------------ #
    def _settings(self):
        """Current dialog selection as (axis, method)."""
        axis = next(key for key, button in self._axis_buttons.items() if button.isChecked())
        method = next(key for key, button in self._method_buttons.items() if button.isChecked())
        return axis, method

    def set_axis(self, axis):
        """程序化选择平滑轴（测试/脚本入口）。"""
        axis = axis if axis in SMOOTH_AXES else "time"
        self._axis_buttons[axis].setChecked(True)
        return axis

    def set_method(self, method):
        """程序化选择平滑方法（测试/脚本入口）。"""
        method = method if method in SMOOTH_METHODS else "adjacent"
        self._method_buttons[method].setChecked(True)
        return method

    def set_window(self, window):
        self.window_edit.setText(str(window))

    def _current_curve(self, axis):
        """Use the fixed source and the same calculation grid as the matrix step."""
        dataset = self.source
        view = view_state(self.app)
        if axis == "wavelength":
            index = int(np.clip(self._t_idx or 0, 0, dataset.times.size - 1))
            wavelengths, y = curve_slice(dataset, "bl", index, self._spectrum_mode)
            if wl_mode_is_ev(view.wl_mode):
                with np.errstate(divide="ignore", invalid="ignore"):
                    x = np.where(wavelengths > 0,
                                 EV_NM_FACTOR / wavelengths, np.nan)
            else:
                x = wavelengths
            return {"x": x, "y": y, "grid": wavelengths,
                    "xlabel": wl_axis_label(view.wl_mode), "unit": "nm",
                    "title": "Spectrum at %s ps" % format_param_number(dataset.times[index])}
        index = int(np.clip(self._wl_idx or 0, 0, dataset.wavelengths.size - 1))
        x, y = curve_slice(dataset, "tr", index, self._kinetics_mode)
        # Chirp shifts each displayed time axis by a constant. The smoothing
        # kernel uses the shared sampling grid for both representations.
        return {"x": x, "y": y, "grid": dataset.times,
                "xlabel": "Time (ps)", "unit": "ps",
                "title": "Kinetics at %s nm" % format_param_number(dataset.wavelengths[index])}

    # ------------------------------------------------------------------ #
    # 预览
    # ------------------------------------------------------------------ #
    def _parameters(self):
        if self.source is None or self.source not in data_state(self.app).files:
            raise ValueError("The source dataset is no longer open.")
        axis, method = self._settings()
        params = {"axis": axis, "method": method,
                  "window": _odd_window(self.window_edit.text().strip())}
        if method == "savgol":
            params["polyorder"] = self.order_edit.value()
        return params

    def _schedule_preview(self):
        self._apply_button.setEnabled(False)
        self.set_status("Updating preview…")
        self._preview_timer.start()

    def refresh_preview(self):
        self._preview_timer.stop()
        try:
            params = self._parameters()
            curve = self._current_curve(params["axis"])
            smoothed = smooth_curve(curve["grid"], curve["y"], **params)
        except (ValueError, np.linalg.LinAlgError) as exc:
            self._apply_button.setEnabled(False)
            self.set_status(str(exc))
            self.ax.clear()
            self._style_axes(self.ax)
            self.preview_widget.redraw()
            return None

        grid, x = curve["grid"], curve["x"]
        method, window = params["method"], params["window"]
        effective = effective_smooth_window(window, grid.size, method)
        state = self._view[params["axis"]]
        xlog = bool(state["xlog"])
        positive = np.isfinite(x) & (x > 0)
        if xlog and positive.sum() < 2:
            # Nothing to plot logarithmically - fall back to linear.
            xlog = False
        # Non-positive delays (or wavelengths) cannot be drawn on a log
        # axis, so they are blanked instead of rescaling the whole view.
        plot_x = np.where(positive, x, np.nan) if xlog else x

        scale = view_state(self.app).unit_scale
        ax = self.ax
        ax.clear()
        ax.plot(plot_x, curve["y"] * scale, lw=0.9, color=self._spec["muted"], label="Raw")
        ax.plot(plot_x, smoothed * scale, lw=1.8, color=self._spec["accent"],
                label=SMOOTH_METHOD_LABELS[method])
        self._style_axes(ax)
        # Set the scale explicitly in both directions: the preview reuses
        # one Axes object for two different coordinates.
        ax.set_xscale("log" if xlog else "linear")
        ax.set_xlabel(curve["xlabel"])
        ax.set_ylabel(signal_label(scale))
        ax.set_title(curve["title"], fontsize=9)
        ax.legend(fontsize=8, loc="best")
        if state["xlim"]:
            ax.set_xlim(*state["xlim"])
        elif xlog:
            ax.set_xlim(float(x[positive].min()), float(x[positive].max()))
        if state["ylim"]:
            ax.set_ylim(*state["ylim"])
        self.preview_widget.redraw()

        detail = "%d points" % effective
        if effective != window:
            detail += " (clipped from %d)" % window
        if method == "savgol":
            detail += " · Polynomial order %d" % params["polyorder"]
        if method == "fft":
            steps = np.diff(grid)
            delta = median_spacing(grid)
            if np.isfinite(delta) and np.allclose(
                    steps, np.copysign(delta, steps[0]), rtol=0.1, atol=0):
                detail += " · Half-gain period ≈ %.4g %s" % (effective * delta, curve["unit"])
            else:
                detail += " · FFT treats these uneven samples as equally spaced."
        else:
            span = np.abs(grid[effective - 1:] - grid[:1 - effective])
            span = span[np.isfinite(span)]
            if span.size:
                lo, hi = "%.4g" % span.min(), "%.4g" % span.max()
                full_span = lo if lo == hi else lo + "–" + hi
                detail += " · Full window spans %s %s" % (full_span, curve["unit"])
        self.set_status(detail)
        self._apply_button.setEnabled(True)
        return window

    def _style_axes(self, ax):
        helper = getattr(self.app, "_style_preview_axes", None)
        if callable(helper):
            return helper(ax)
        from .. import preview as preview_mod
        return preview_mod.style_axes(ax, self._spec, None)

    # ------------------------------------------------------------------ #
    # 应用
    # ------------------------------------------------------------------ #
    def apply(self):
        """Create a derived dataset from the source shown in the preview."""
        try:
            params = self._parameters()
            dataset = apply_pipeline_step(
                self.app, "smooth", self.source, params)
        except Exception as exc:        # noqa: BLE001 - 算子/流水线错误弹框
            show_error(self, TITLE, str(exc))
            return None
        self.cancel()
        show_toast(self.app, strings(self.app)["toast_smooth"])
        return dataset


def open_smooth(app, profile=None):
    """打开平滑对话框；无数据时提示并返回 None。"""
    source = app._tr_view_dataset() if profile == "kinetics" else current_dataset(app)
    if source is None:
        show_info(None, TITLE, "Please open a spectrum file first.")
        return None
    parent = app if isinstance(app, QtWidgets.QWidget) else None
    dialog = SmoothDialog(parent, app, source=source, profile=profile)
    dialog.show()
    return dialog
