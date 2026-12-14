"""Local optical setups only. Sample-specific cross sections stay in projects."""
from PySide6 import QtCore, QtWidgets as Q

from ...io import prefs
from ...core import power


class BeamPresets(Q.QWidget):
    keys = ("profile", "meter", "wavelength_nm", "hz", "pump_um", "probe_um", "transmission", "duty")

    def __init__(self, dialog):
        super().__init__()
        self.d = dialog
        t = dialog.t
        self.edited = False
        self.choices = Q.QComboBox()
        self.choices.setSizeAdjustPolicy(Q.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.choices.setMinimumContentsLength(6)
        self.choices.activated.connect(self.load)
        layout = Q.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.choices, 1)
        layout.addWidget(dialog.button(t("存为光路", "Save setup"), self.save))
        layout.addWidget(dialog.button(t("删除", "Delete"), self.delete))
        self.reload()
        if "_last" in self.configs:
            self.load(self.choices.findData("_last"))
        for key in self.keys:
            w = dialog.fields[key]
            signal = w.currentIndexChanged if isinstance(w, Q.QComboBox) else w.textChanged
            signal.connect(self.mark_edited)
        self.edited = False

    def mark_edited(self):
        self.edited = True
        self.choices.setCurrentIndex(0)

    def reload(self):
        t = self.d.t
        self.configs = prefs.read_prefs().get("power_beams", {})
        self.choices.clear()
        self.choices.addItem(t("自定义光路", "Custom setup"), "")
        for name in sorted(self.configs):
            title = t("上次使用", "Last used") if name == "_last" else name
            self.choices.addItem(title, name)

    def load(self, index):
        name = self.choices.itemData(index)
        if not name:
            return
        for key, value in self.configs[name].items():
            w = self.d.fields[key]
            with QtCore.QSignalBlocker(w):
                if isinstance(w, Q.QComboBox):
                    w.setCurrentIndex(w.findData(value))
                else:
                    w.setText(value)
        self.choices.setCurrentIndex(index)
        self.edited = True
        self.d.invalidate()

    def snapshot(self):
        fields = self.d.read_fields()
        config = {key: fields[key] for key in self.keys}
        if config["profile"] != "probe":
            config["probe_um"] = ""
        if config["meter"] != "after":
            config["duty"] = "0.5"
        try:
            power.beam_factors(float(config["wavelength_nm"]), float(config["hz"]),
                               float(config["pump_um"]), profile=config["profile"],
                               probe_um=float(config["probe_um"] or 0),
                               after=config["meter"] == "after", duty=float(config["duty"]),
                               transmission=float(config["transmission"]))
        except (ValueError, ArithmeticError):
            return None
        return config

    def store(self, name, config):
        configs = prefs.read_prefs().get("power_beams", {})
        if config is None:
            configs.pop(name, None)
        else:
            configs[name] = config
        if not prefs.write_prefs(power_beams=configs):
            self.d.status.setText(self.d.t("光路设置保存失败", "Could not save beam settings"))
            return False
        self.reload()
        self.choices.setCurrentIndex(max(0, self.choices.findData(name)))
        return True

    def remember(self):
        if self.edited:
            config = self.snapshot()
            if config and self.store("_last", config):
                self.edited = False

    def save(self):
        t = self.d.t
        config = self.snapshot()
        if not config:
            self.d.status.setText(self.d.issue("beam"))
            return
        name, ok = Q.QInputDialog.getText(self, t("保存光路", "Save setup"), t("光路名称", "Name"))
        name = name.strip()
        if not ok:
            return
        if not name or len(name) > 60 or name == "_last":
            self.d.status.setText(t("请填写 1–60 字的光路名称", "Use a name of 1–60 characters"))
            return
        if name in self.configs and Q.QMessageBox.question(
                self, self.d.windowTitle(), t("覆盖同名光路？", "Replace this setup?")) != Q.QMessageBox.Yes:
            return
        self.store(name, config)

    def delete(self):
        name = self.choices.currentData()
        if name and Q.QMessageBox.question(
                self, self.d.windowTitle(), self.d.t("删除选中的光路？", "Delete the selected setup?")) == Q.QMessageBox.Yes:
            self.store(name, None)
            self.edited = False
