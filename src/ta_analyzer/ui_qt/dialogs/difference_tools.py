"""Controls shared by scaled subtraction and two-channel polarization analysis."""
import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtWidgets

from ...core.ops import polarization as pol
from ..panels.heat import HeatPanel
from ..strings import ui_text


class PairHeat(HeatPanel):
    region_selected = QtCore.Signal(object)

    def _navigate(self, scene_pos, finished=False):
        self._drawing_region = finished and self._navigation_mode == "box"
        try:
            super()._navigate(scene_pos, finished)
        finally:
            self._drawing_region = False

    def _zoom_to(self, limits):
        if getattr(self, "_drawing_region", False):
            # The pair maps deliberately keep a linear, common ps axis.
            self.region_selected.emit((*limits[0], *limits[1]))
        else:
            super()._zoom_to(limits)


class GainEdit(QtWidgets.QLineEdit):
    step = 0.001

    def adjust(self, count):
        try:
            value = float(self.text())
        except ValueError:
            return
        self.setText(f"{value + count * self.step:.14g}")

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta:
            self.adjust(1 if delta > 0 else -1)
            event.accept()

    def keyPressEvent(self, event):
        if event.key() in (QtCore.Qt.Key_Up, QtCore.Qt.Key_Down):
            self.adjust(1 if event.key() == QtCore.Qt.Key_Up else -1)
            return
        super().keyPressEvent(event)


class PairTools(QtWidgets.QWidget):
    def __init__(self, dialog):
        super().__init__(dialog.body)
        self.d = dialog
        self.intervals = {"wl": None, "t": None}
        self.region = None
        self.calibration = None
        self.analysis = None
        self.rectangles = []
        self.timer = QtCore.QTimer(self, singleShot=True, interval=85)
        self.timer.timeout.connect(lambda: dialog.update_difference(quiet=True))
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        top = QtWidgets.QHBoxLayout()
        layout.addLayout(top)
        self.mode = QtWidgets.QComboBox()
        self.mode.setObjectName("diff_mode")
        for key in pol.ROLES:
            self.mode.addItem(self.tr_key(key), key)
        self.output = QtWidgets.QComboBox()
        self.output.setObjectName("diff_output")
        self.output.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToContents)
        self.threshold = QtWidgets.QDoubleSpinBox()
        self.threshold.setDecimals(6)
        self.threshold.setRange(0, 1e6)
        self.threshold.setSingleStep(.01)
        self.threshold.setPrefix("|D| > ")
        self.threshold.setSuffix(" mOD")
        self.threshold.setFixedWidth(164)
        self.threshold.setToolTip(self.tr_key("floor_hint"))
        top.addWidget(self.threshold)
        self.profile_menu = QtWidgets.QPushButton(self.tr_key("profiles"))
        self.profile_menu.setAutoDefault(False)
        menu = QtWidgets.QMenu(self.profile_menu)
        for axis in ("wl", "t", "reset"):
            menu.addAction(self.tr_key(axis),
                           lambda _checked=False, k=axis: self.choose_interval(k))
        self.profile_menu.setMenu(menu)
        top.insertWidget(0, self.profile_menu)
        top.addStretch()
        self.sensitivity = QtWidgets.QCheckBox(self.tr_key("sensitivity"))
        self.sensitivity.setToolTip(self.tr_key("sensitivity_hint"))
        top.addWidget(self.sensitivity)
        self.percent = QtWidgets.QDoubleSpinBox()
        self.percent.setRange(.01, 100.)
        self.percent.setValue(1)
        self.percent.setPrefix("±")
        self.percent.setSuffix(" %")
        self.percent.setFixedWidth(96)
        self.percent.hide()
        top.addWidget(self.percent)
        self.region_btn = QtWidgets.QPushButton(self.tr_key("select"))
        self.region_btn.setCheckable(True)
        self.region_btn.setAutoDefault(False)
        self.region_btn.toggled.connect(self.arm)
        top.addWidget(self.region_btn)
        self.edit_btn = QtWidgets.QPushButton(self.tr_key("bounds"))
        self.edit_btn.setAutoDefault(False)
        self.edit_btn.clicked.connect(self.edit_region)
        top.addWidget(self.edit_btn)

        self.region_bar = QtWidgets.QWidget()
        bar = QtWidgets.QHBoxLayout(self.region_bar)
        bar.setContentsMargins(0, 0, 0, 0)
        self.bounds = QtWidgets.QLabel()
        self.bounds.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        bar.addWidget(self.bounds, 1)
        self.method = QtWidgets.QComboBox()
        for method in ("mean", "least_squares"):
            self.method.addItem(self.tr_key(method), method)
        bar.addWidget(self.method)
        for key, slot in (("apply", self.calibrate), ("clear", self.clear_region)):
            button = QtWidgets.QPushButton(self.tr_key(key))
            button.setAutoDefault(False)
            button.clicked.connect(slot)
            bar.addWidget(button)
        layout.addWidget(self.region_bar)
        self.region_bar.hide()

        for panel in dialog._maps:
            panel.region_selected.connect(self.set_region)
            panel.zoom_changed.connect(lambda limits, p=panel: self.sync_zoom(p, limits))
            panel.plot.released.connect(self.disarm)
            rect = QtWidgets.QGraphicsRectItem()
            rect.setPen(pg.mkPen("#059669", width=2, style=QtCore.Qt.DashLine))
            rect.setBrush(pg.mkBrush(5, 150, 105, 35))
            rect.setAcceptedMouseButtons(QtCore.Qt.NoButton)
            rect.setZValue(12)
            rect.hide()
            panel.plot_item.addItem(rect, ignoreBounds=True)
            self.rectangles.append(rect)
        self.step = QtWidgets.QComboBox()
        self.step.addItems(["0.01", "0.001", "0.0001"])
        self.step.setCurrentIndex(1)
        self.step.setToolTip(self.tr_key("step"))
        self.step.currentTextChanged.connect(self.set_step)
        self.slider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.slider.setRange(-100, 100)
        self.slider.setMinimumWidth(48)
        self.slider.setToolTip(self.tr_key("fine"))
        self.slider.valueChanged.connect(self.adjust_gain)
        self.slider.sliderReleased.connect(self.center_slider)
        self.center_slider()
        for edit in (dialog.scale_a_edit, dialog.scale_b_edit):
            edit.textChanged.connect(self.schedule)
        dialog.scale_b_edit.textChanged.connect(self.gain_edited)
        self.mode.currentIndexChanged.connect(self.mode_changed)
        self.output.currentIndexChanged.connect(self.output_changed)
        self.threshold.valueChanged.connect(self.schedule)
        self.sensitivity.toggled.connect(self.sensitivity_changed)
        self.percent.valueChanged.connect(self.schedule)
        self.mode_changed()

    def tr_key(self, key):
        return ui_text(self.d._lang, "pair_" + key)

    def schedule(self):
        self.timer.start()

    def set_step(self, value):
        self.center_slider()
        self.d.scale_a_edit.step = self.d.scale_b_edit.step = float(value)

    def center_slider(self):
        with QtCore.QSignalBlocker(self.slider):
            self.slider.setValue(0)
        try:
            self.anchor = float(self.d.scale_b_edit.text())
        except ValueError:
            self.anchor = 1.

    def gain_edited(self):
        if not self.d.scale_b_edit.hasFocus():
            self.d.scale_b_edit.setCursorPosition(0)
        if not getattr(self, "_adjusting", False):
            self.center_slider()

    def adjust_gain(self, count):
        self._adjusting = True
        try:
            self.d.scale_b_edit.setText(f"{self.anchor + count * self.d.scale_b_edit.step:.14g}")
        finally:
            self._adjusting = False

    def update_titles(self):
        mode = self.mode.currentData()
        roles = pol.ROLES[mode]
        for title, role, ds in zip(self.d.channel_titles, roles, self.d._inputs):
            shift = self.d._pair.get("t0_b_ps", 0.) if ds is self.d._inputs[1] else 0.
            offset = f" · ΔT₀ {shift:+g} ps" if shift else ""
            label = f"{role}{offset} · {ds.name}"
            title.setText(label)
            title.setToolTip(label)

    def mode_changed(self):
        mode = self.mode.currentData()
        self.update_titles()
        with QtCore.QSignalBlocker(self.output):
            self.output.clear()
            for key in pol.OUTPUTS[mode]:
                self.output.addItem(self.tr_key(key), key)
            if mode != "normal":
                self.output.setCurrentIndex(self.output.findData("polarization" if mode == "circular" else "anisotropy"))
        self.calibration = None
        self.output_changed()

    def output_changed(self):
        self.d._kinetics_ylim = None
        self.threshold.setVisible(self.output.currentData() in pol.RATIOS)
        if self.output.currentData() != "difference":
            self.sensitivity.setChecked(False)
        self.schedule()

    def sensitivity_changed(self, enabled):
        self.percent.setVisible(enabled)
        if enabled:
            self.output.setCurrentIndex(0)
        self.d._kinetics_ylim = None
        self.schedule()

    def sync_zoom(self, source, limits):
        for panel in self.d._maps:
            if panel is not source:
                panel.set_linked_zoom(limits)

    def arm(self, checked):
        for panel in self.d._maps:
            panel._set_navigation_mode("box" if checked else None)
        if checked:
            self.d.set_status(self.tr_key("draw_hint"))

    def disarm(self):
        self.region_btn.setChecked(False)

    def edit_region(self):
        wl, t = self.d._wavelengths, self.d._times
        bounds = self.region or (wl[0], wl[-1], t[0], t[-1])
        x = self.d._ask_range("λ (nm)", *bounds[:2])
        if x:
            y = self.d._ask_range("t (ps)", *bounds[2:])
            if y:
                self.set_region((*x, *y))

    def set_region(self, bounds):
        self.disarm()
        x0, x1, y0, y1 = self.region = tuple(map(float, bounds))
        self.calibration = None
        self.region_bar.show()
        self.bounds.setText(f"{x0:.6g}–{x1:.6g} nm   ·   {y0:.6g}–{y1:.6g} ps")
        self.bounds.setToolTip(self.bounds.text())
        for rect in self.rectangles:
            rect.setRect(x0, y0, x1 - x0, y1 - y0)
            rect.show()
        self.schedule()

    def clear_region(self):
        self.region = self.calibration = None
        self.region_bar.hide()
        for rect in self.rectangles:
            rect.hide()
        self.schedule()

    def calibrate(self):
        self.timer.stop()
        method = self.method.currentData()
        try:
            sa, _ = self.d._scales()
            b = pol.calibrate(self.d._pair, self.region, method, sa)
        except ValueError:
            self.d.set_status(self.tr_key("unstable"))
            return False
        self.calibration = dict(method=method, scale_a=sa, scale_b=b)
        self.d.scale_b_edit.setText(format(b, ".16g"))
        self.d.scale_b_edit.setCursorPosition(0)
        self.d.update_difference(quiet=True)
        return True

    def current_band(self):
        wl = float(self.d._wavelengths[self.d._state.data.wl_idx])
        return tuple(self.intervals["wl"] or (wl, wl))

    def parameters(self):
        sa, sb = self.d._scales()
        mode, output = self.mode.currentData(), self.output.currentData()
        params = dict(scale_a=sa, scale_b=sb)
        if self.d._pair.get("t0_b_ps"):
            params["t0_b_ps"] = self.d._pair["t0_b_ps"]
        if mode != "normal" or output != "difference" or self.region:
            params.update(mode=mode, output=output, channels=list(pol.ROLES[mode]),
                          threshold_od=self.threshold.value() / 1000 if output in pol.RATIOS else 0.)
        if self.region:
            params.update(region=list(self.region), calibration=self.calibration)
        return params

    def matching_analysis(self, params):
        record = self.analysis
        if (record and record.get("mode") == params.get("mode", "normal")
                and tuple(record["scales"]) == (params["scale_a"], params["scale_b"])
                and tuple(record["band_nm"]) == self.current_band()
                and record["t0_b_ps"] == params.get("t0_b_ps", 0.)
                and record["cutoff_mOD"] == self.threshold.value()):
            return record
        return None

    def stats(self, params):
        sa, sb = params["scale_a"], params["scale_b"]
        if not self.region:
            return ""
        try:
            n, mean, rms = pol.residual_stats(self.d._pair, self.region, sa, sb)
        except ValueError:
            return self.tr_key("empty")
        auto = f"{self.calibration['scale_b']:.7g}" if self.calibration else "—"
        return self.tr_key("stats").format(auto=auto, b=sb, n=n, mean=mean * 1000, rms=rms * 1000)

    def choose_interval(self, axis):
        if axis == "reset":
            self.intervals = {"wl": None, "t": None}
        else:
            values = self.d._wavelengths if axis == "wl" else self.d._times
            old = self.intervals[axis] or (values[0], values[-1])
            bounds = self.d._ask_range(self.tr_key(axis), *old)
            if bounds is None:
                return
            if not np.any((values >= bounds[0]) & (values <= bounds[1])):
                self.d.set_status(self.tr_key("empty"))
                return
            self.intervals[axis] = bounds
        self.d.update_difference(quiet=True)

    def profile(self, kinetics):
        axis = 0 if kinetics else 1
        bounds = self.intervals["wl" if kinetics else "t"]
        pair, params = self.d._pair, self.d._applied_scales
        if bounds:
            coords = self.d._wavelengths if kinetics else self.d._times
            mask = (coords >= bounds[0]) & (coords <= bounds[1])
            sl = (mask, slice(None)) if kinetics else (slice(None), mask)
            a, b = pol.paired_mean(pair["data_a"][sl], pair["data_b"][sl], axis)
            result = pol.calculate(a, b, params)
        else:
            selected = self.d._state.data
            sl = (selected.wl_idx, slice(None)) if kinetics else (slice(None), selected.t_idx)
            a, b = pair["data_a"][sl], pair["data_b"][sl]
            result = self.d._result["data"][sl]
        unit = self.d._state.view.unit_scale
        x, y = a * (params["scale_a"] * unit), b * (params["scale_b"] * unit)
        if kinetics and self.sensitivity.isChecked():
            eps = self.percent.value() / 100
            return x - y * (1 - eps), x - y * (1 + eps), x - y
        if self.d._result["ratio_label"]:
            return None, None, result
        return x, y, result * unit
