"""Modal TA power analysis. Only saved snapshots are added to project history."""
from collections import Counter
from datetime import datetime

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets as Q

from ...core import analysis_tables as tables, power
from .copy_data import CopyDataButton
from .analysis_plot import task_bar, snapped
from .beam_presets import BeamPresets
from ..multi_dataset import _gradient
from ..strings import ui_text
from .power_plots import PowerResults


def open_power(app, indices=None, _checked=False):
    selected = app.data.files if indices is None else [app.data.files[i] for i in indices]
    dialog = PowerDialog(app, selected)
    app._polish_dialog(dialog)
    dialog.show()
    return dialog


def _number(text, default=None):
    if not text.strip():
        return default
    value = float(text)
    if not np.isfinite(value):
        raise ValueError("number")
    return value


def _format(value):
    return "" if value is None else str(value)


class PowerDialog(Q.QDialog):
    def __init__(self, app, datasets):
        super().__init__(app)
        self.app = app
        self.setWindowModality(QtCore.Qt.WindowModal)
        self.setWindowFlag(QtCore.Qt.WindowMaximizeButtonHint)
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        self.setObjectName("power_series_dialog")
        self.setWindowTitle(ui_text(app.lang, "power_series").rstrip("…"))
        self.resize(1320, 810)
        self.entries, self.datasets, self.cache = [], {}, {}
        self.fields = {}
        self.fit = self.record = None
        self.timer = QtCore.QTimer(self, singleShot=True, interval=160)
        self.timer.timeout.connect(self.refresh)
        t = self.t
        root = Q.QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        header = Q.QHBoxLayout()
        root.addLayout(header)
        header.addWidget(self.button(t("导入 CSV / UFS", "Import CSV / UFS"), self.add_files))
        header.addWidget(self.button(t("加入项目数据", "Add project data"), self.add_project))
        self.mx_page = None
        self.tasks = task_bar([t("功率对比", "Compare"), t("吸收截面", "Cross section"),
                               t("多激子 / Auger", "Multiexciton / Auger")], app._plot_spec())
        header.insertWidget(0, self.tasks)
        header.addStretch()
        self.history = Q.QComboBox()
        self.history.setMinimumWidth(230)
        self.history.activated.connect(self.restore)
        self.reload_history()
        header.addWidget(self.history)
        header.addWidget(self.button(t("删除记录", "Delete record"), self.delete_record))

        self.workspace = Q.QStackedWidget()
        root.addWidget(self.workspace, 1)
        self.main_page = Q.QWidget()
        self.workspace.addWidget(self.main_page)
        root = Q.QVBoxLayout(self.main_page)
        root.setContentsMargins(0, 0, 0, 0)
        split = Q.QSplitter()
        root.addWidget(split, 1)
        left = Q.QWidget()
        left.setMinimumWidth(300)
        col = Q.QVBoxLayout(left)
        col.setContentsMargins(0, 0, 6, 0)
        split.addWidget(left)
        bar = Q.QHBoxLayout()
        self.counter = Q.QLabel()
        bar.addWidget(self.counter, 1)
        bar.addWidget(self.button(t("移出序列", "Remove rows"), self.remove_rows))
        col.addLayout(bar)
        self.table = Q.QTableWidget(0, 5)
        self.table.verticalHeader().hide()
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(Q.QAbstractItemView.SelectRows)
        self.table.setHorizontalHeaderLabels([t("显示", "Show"), t("拟合", "Use"),
                                              t("文件", "File"), "µW", "T₀ (ps)"])
        self.table.horizontalHeader().setMinimumSectionSize(34)
        for i, width in enumerate((48, 46, 148, 72, 75)):
            self.table.setColumnWidth(i, width)
        self.table.horizontalHeader().setSectionResizeMode(2, Q.QHeaderView.Stretch)
        self.table.setMinimumHeight(125)
        self.table.itemChanged.connect(self.edit)
        col.addWidget(self.table, 3)
        note = Q.QLabel(t("双击编辑功率。可输入 0.2 mW 或 200 µW。",
                          "Double-click to edit power, e.g. 0.2 mW or 200 µW."))
        note.setWordWrap(True)
        col.addWidget(note)
        self.selection = Q.QFormLayout()
        self.selection.setFieldGrowthPolicy(Q.QFormLayout.AllNonFixedFieldsGrow)
        col.addLayout(self.selection)
        self.advanced = Q.QCheckBox(t("更多设置 · T₀ 与预处理", "More settings · T₀ and processing"))
        col.addWidget(self.advanced)
        self.tabs = Q.QTabWidget()
        col.addWidget(self.tabs, 6)
        self.controls()
        self.results = PowerResults(app._plot_spec(), t)
        self.results.tabBar().hide()
        self.results.setDocumentMode(True)
        self.table_toggle = Q.QCheckBox(t("结果表", "Results table"))
        self.table_toggle.setToolTip(self.results.tabText(1))
        self.table_toggle.toggled.connect(lambda checked: self.results.setCurrentIndex(int(checked)))
        self.results.currentChanged.connect(lambda index: self.table_toggle.setChecked(index == 1))
        bar.insertWidget(1, self.table_toggle)
        self.results.picked.connect(self.pick)
        self.results.bind(self)
        split.addWidget(self.results)
        split.setStretchFactor(1, 1)
        split.setSizes([342, 920])
        self.summary = Q.QLabel()
        self.summary.setTextFormat(QtCore.Qt.PlainText)
        self.summary.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.summary.setWordWrap(True)
        self.summary.setMinimumHeight(38)
        root.addWidget(self.summary)
        footer = Q.QHBoxLayout()
        root.addLayout(footer)
        self.status = Q.QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(QtCore.Qt.PlainText)
        footer.addWidget(self.status, 1)
        self.copy_button = CopyDataButton(self, app.lang, self.copy_table, [
            ("files", "逐文件结果与激发密度", "Acquisitions and excitation"),
            ("groups", "逐功率均值、拟合与残差", "By power, fit and residuals"),
            ("kinetics", "可见动力学", "Visible kinetics"),
            ("normalized", "可见归一化动力学", "Visible normalized kinetics"),
            ("spectrum", "可见光谱", "Visible spectra"),
            ("fit", "拟合曲线", "Fit curve"),
            ("parameters", "拟合参数与标准误", "Fit parameters and SE"),
        ], table=self.results.table, table_key="files")
        footer.addWidget(self.copy_button)
        for text, callback in [(t("导出 CSV", "Export CSV"), self.export),
                               (t("存入项目", "Add to project"), self.save),
                               (t("拟合", "Fit"), self.run_fit),
                               (t("关闭", "Close"), self.close)]:
            button = self.button(text, callback)
            if callback == self.run_fit:
                self.fit_button = button
                button.setProperty("primary", True)
            footer.addWidget(button)
        self.beams = BeamPresets(self)
        self.beam_form.insertRow(0, self.beams)
        self.tasks.currentChanged.connect(self.change_task)
        self.advanced.toggled.connect(self.show_options)
        self.show_options()
        self.append(datasets)

    def show_options(self):
        cross = self.tasks.currentIndex() == 1
        expanded = self.advanced.isChecked()
        self.table.setColumnHidden(4, not expanded)
        self.tabs.setVisible(expanded or cross)
        self.tabs.setTabVisible(0, expanded)
        self.tabs.setTabVisible(3, expanded)
        self.tabs.setTabVisible(1, expanded or cross)
        self.tabs.setTabVisible(2, expanded or cross)
        if cross and not expanded:
            self.tabs.setCurrentIndex(2)
        self.selection.setRowVisible(self.fields["norm"], not cross)
        self.show_reference()

    def change_task(self, index):
        if index == 2:
            if self.mx_page is None:
                self.mx_page = self.open_multiexciton(embedded=True)
                if self.mx_page is None:
                    with QtCore.QSignalBlocker(self.tasks):
                        self.tasks.setCurrentIndex(int(self.results.cross))
                    return
                self.workspace.addWidget(self.mx_page)
            self.workspace.setCurrentWidget(self.mx_page)
            return
        self.workspace.setCurrentWidget(self.main_page)
        cross = index == 1
        self.results.change_layout(cross)
        self.results.setCurrentIndex(0)
        self.show_options()
        if cross:
            self.tabs.setCurrentIndex(2)
            if not self.fit and self.fields["model"].currentData() == "linear":
                self.fields["model"].setCurrentIndex(self.fields["model"].findData("poisson"))
        self.refresh()

    def discard_mx(self):
        if self.mx_page is None:
            return
        child, self.mx_page = self.mx_page, None
        self.workspace.removeWidget(child)
        child.done(0)
        child.deleteLater()
        if self.tasks.currentIndex() == 2:
            with QtCore.QSignalBlocker(self.tasks):
                self.tasks.setCurrentIndex(int(self.results.cross))
            self.workspace.setCurrentWidget(self.main_page)

    def done(self, code):
        self.beams.remember()
        self.discard_mx()
        super().done(code)

    def t(self, zh, en):
        return zh if self.app.lang == "ZH" else en

    @staticmethod
    def button(text, callback):
        button = Q.QPushButton(text)
        button.setAutoDefault(False)
        button.clicked.connect(callback)
        return button

    def page(self, title):
        scroll = Q.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(Q.QFrame.NoFrame)
        content = Q.QWidget()
        self.form = Q.QFormLayout(content)
        self.form.setContentsMargins(8, 8, 8, 8)
        self.form.setFieldGrowthPolicy(Q.QFormLayout.AllNonFixedFieldsGrow)
        scroll.setWidget(content)
        self.tabs.addTab(scroll, title)

    def field(self, key, initial, hint=""):
        if isinstance(initial, list):
            widget = Q.QComboBox()
            for code, text in initial:
                widget.addItem(text, code)
            widget.currentIndexChanged.connect(self.invalidate)
        elif isinstance(initial, bool):
            widget = Q.QCheckBox(hint)
            widget.setChecked(initial)
            widget.toggled.connect(self.invalidate)
        else:
            widget = Q.QLineEdit(_format(initial))
            widget.setMinimumWidth(55)
            widget.setPlaceholderText(hint)
            widget.textChanged.connect(self.invalidate)
        widget.setObjectName("power_"+key)
        self.fields[key] = widget
        return widget

    def pair(self, key, label, lo, hi):
        box = Q.QHBoxLayout()
        box.addWidget(self.field(key+"_lo", lo))
        box.addWidget(Q.QLabel("–"))
        box.addWidget(self.field(key+"_hi", hi))
        self.form.addRow(label, box)

    def hint(self, text):
        label = Q.QLabel(text)
        label.setWordWrap(True)
        self.form.addRow(label)

    def controls(self):
        t = self.t
        self.form = self.selection
        wl, delay = self.app._current_selection_values()
        ds = self.app.data.dataset
        if ds is not None and min(ds.times) <= 1000 <= max(ds.times):
            delay = 1000.
        self.pair("band", t("波长 (nm)", "Band (nm)"), wl, wl)
        self.pair("window", t("延迟 (ps)", "Delay (ps)"), delay, delay)
        self.page(t("提取", "Signal"))
        self.form.addRow(t("时间轴", "Time axis"), self.field("time_scale", [
            ("linlog", "Lin-Log"), ("linear", "Lin")]))
        self.form.addRow(t("特征", "Feature"), self.field("method", [
            ("mean", t("波段均值", "Band mean")), ("peak", t("绝对峰值（保留符号）", "Signed peak")),
            ("area", t("波长积分", "Spectral integral"))]))
        self.form.addRow(self.field("bleach", True, t("漂白取 −ΔA", "Bleach as −ΔA")))
        self.selection.addRow(t("归一化", "Normalize"), self.field("norm", [
            ("peak", t("绝对峰对应值", "Signed peak")), ("time", t("指定延迟", "At time")),
            ("power", t("功率", "Power"))]))
        self.selection.addRow(t("参考 (ps)", "Reference (ps)"), self.field("ref", delay))
        self.fields["norm"].currentIndexChanged.connect(self.show_reference)
        self.show_reference()
        self.hint(t("点击光谱或动力学选点，Shift + 点击扩展区间。两端相同取最近采样点。",
                    "Click a spectrum or trace to pick a sample. Shift-click to extend the interval."))

        self.page(t("拟合", "Fit"))
        self.selection.addRow(t("模型", "Model"), self.field("model", [
            ("linear", t("线性", "Linear")), ("power", t("幂律", "Power law")),
            ("saturation", t("经验饱和", "Saturation")), ("poisson", t("泊松饱和", "Poisson saturation"))]))
        self.pair("limits", t("读数 (µW)", "Range (µW)"), 0, None)
        self.form.addRow(self.field("log", False, t("双对数显示", "Log–log display")))
        self.hint(t("上限留空表示不限。○ 单次测量，× 排除，◆ 均值 ± 样本标准差。每档功率等权，按原始尺度拟合。",
                    "Leave upper limit blank for no cap. ○ Individual, × excluded, ◆ mean ± sample SD. Equal weight per power in linear space."))
        self.hint(t("泊松模型需填写光束参数。请用相邻延迟窗检查 σ 的稳定性。",
                    "Poisson requires beam settings. Check σ using neighboring delays."))

        self.page(t("光束", "Beam"))
        self.beam_form = self.form
        self.form.addRow(t("光斑模型", "Profile"), self.field("profile", [
            ("center", t("高斯泵浦中心", "Gaussian center")),
            ("probe", t("高斯探测光加权", "Probe-weighted Gaussian")),
            ("uniform", t("均匀圆斑", "Uniform disk"))]))
        self.form.addRow(t("读数方式", "Meter"), self.field("meter", [
            ("before", t("斩波前 / 已校正", "Before / corrected")),
            ("after", t("斩波后含关断时段", "After, including off time"))]))
        for key, label, default in [
                ("wavelength_nm", t("泵浦 (nm)", "Pump (nm)"), None),
                ("hz", t("重复频率 (Hz)", "Rate (Hz)"), None),
                ("pump_um", t("泵浦半径 (µm)", "Pump radius (µm)"), None),
                ("probe_um", t("探测半径 (µm)", "Probe radius (µm)"), None),
                ("transmission", t("透过率 (0–1)", "Transmission"), 1),
                ("duty", t("占空比 (0–1)", "Duty fraction"), .5),
                ("sigma", t("手动 σ (cm²)", "Manual σ (cm²)"), None)]:
            self.form.addRow(label, self.field(key, default))
        self.hint(t("高斯半径取光强 1/e² 处。拟合得到的 σ 优先。能量和概率见右侧数据表。",
                    "Use 1/e² intensity radii. Fitted σ takes precedence. See the results table for energies and probabilities."))

        self.page(t("预处理", "Process"))
        self.form.addRow(self.field("background", False, t("批量扣除背景", "Subtract background")))
        self.pair("base", t("原始延迟 (ps)", "Raw delay (ps)"), -5, -1)
        self.form.addRow(self.field("chirp", False, t("批量 chirp 校正", "Apply chirp correction")))
        for name in "abc":
            self.form.addRow(name, self.field(name, 0))
        self.hint(t("沿用项目 chirp 模型 a + b/λ² + c/λ⁴（nm、ps）。最后逐文件减去表中 T₀。处理仅作用于本窗口。",
                    "Project chirp model a + b/λ² + c/λ⁴ (nm, ps). Subtract each T₀ last. Source files are unchanged."))

    def show_reference(self):
        show = self.tasks.currentIndex() != 1 and self.fields["norm"].currentData() == "time"
        self.selection.setRowVisible(self.fields["ref"], show)

    def read_fields(self):
        result = {}
        for k, w in self.fields.items():
            if isinstance(w, Q.QComboBox):
                result[k] = w.currentData()
            elif isinstance(w, Q.QCheckBox):
                result[k] = w.isChecked()
            else:
                result[k] = w.text().strip()
        return result

    def options(self):
        f = self.read_fields()
        def num(key, default=None):
            val = _number(f[key], default)
            if val is None:
                raise ValueError("number")
            return val
        def bounds(key):
            lo, hi = num(key+"_lo"), num(key+"_hi")
            if lo > hi:
                raise ValueError("range")
            return lo, hi
        opts = {k: f[k] for k in ("method", "norm", "bleach", "log", "model", "time_scale")}
        opts.update(band=bounds("band"), window=bounds("window"),
                    ref=num("ref") if f["norm"] == "time" else None,
                    limits=(num("limits_lo", 0.), _number(f["limits_hi"])),
                    background=bounds("base") if f["background"] else None,
                    chirp=tuple(num(k) for k in "abc") if f["chirp"] else None)
        opts["beam"] = None
        opts["sigma"] = _number(f["sigma"])
        if opts["sigma"] is not None and opts["sigma"] <= 0:
            raise ValueError("sigma")
        keys = ("wavelength_nm", "hz", "pump_um")
        opts["partial_beam"] = (any(f[k] for k in keys) or opts["sigma"] is not None) and not all(f[k] for k in keys)
        if all(f[k] for k in keys):
            after = f["meter"] == "after"
            opts["beam"] = power.beam_factors(
                *(num(k) for k in keys), profile=f["profile"], after=after,
                probe_um=_number(f["probe_um"]) if f["profile"] == "probe" else None,
                transmission=num("transmission"), duty=num("duty") if after else 1.)
        return opts

    def append(self, datasets):
        existing = {row["node"] for row in self.entries}
        for ds in datasets:
            if getattr(ds, "ratio_label", ""):
                continue
            node = self.app._ensure_node_id(ds)
            if node in existing:
                continue
            existing.add(node)
            self.datasets[node] = ds
            self.entries.append(dict(node=node, name=ds.name, visible=True, include=True,
                                     power_uW=power.read_power(ds.name), shift_ps=0.))
        if self.entries and not self.fields["band_lo"].text():
            ds = self.datasets[self.entries[0]["node"]]
            for key, val in (("band", ds.wavelengths[len(ds.wavelengths)//2]),
                             ("window", min(max(1000., min(ds.times)), max(ds.times)))):
                for side in ("lo", "hi"):
                    self.fields[key+"_"+side].setText(str(val))
            self.fields["ref"].setText(self.fields["window_lo"].text())
        self.invalidate()
        self.refresh()

    def add_project(self):
        self.append(self.app.data.files)

    def add_files(self):
        files, _ = Q.QFileDialog.getOpenFileNames(self, self.windowTitle(), "", "TA (*.csv *.ufs)")
        if not files:
            return
        first = len(self.app.data.files)
        errors = self.app.load_paths(files, show_errors=False)
        self.append(self.app.data.files[first:])
        if errors:
            self.status.setText(" · ".join(f"{name}: {error}" for name, error in errors))

    def remove_rows(self):
        for i in sorted((item.row() for item in self.table.selectionModel().selectedRows()),
                        reverse=True):
            node = self.entries.pop(i)["node"]
            self.cache.pop(node, None)
        self.invalidate()
        self.refresh()

    def edit(self, item):
        i, col = item.row(), item.column()
        row = self.entries[i]
        if col in (0, 1):
            row["visible" if col == 0 else "include"] = item.checkState() == QtCore.Qt.Checked
        elif col == 3:
            text = item.text().strip()
            try:
                value = _number(text)
            except ValueError:
                value = power.read_power(text, entry=True)
            row["power_uW"] = value if value is not None and value >= 0 else None
        elif col == 4:
            try:
                row["shift_ps"] = _number(item.text(), 0.)
            except ValueError:
                row["shift_ps"] = None
        else:
            return
        self.invalidate(keep_fit=(col == 0))

    def pick(self, key, value, extend):
        if not self.entries:
            return
        first = self.entries[0]
        source = self.datasets[first["node"]]
        axis = (source.wavelengths if key == "band" else
                source.times - (first["shift_ps"] or 0.))
        snapped = float(axis[np.argmin(abs(axis-value))])
        anchor = snapped
        if extend:
            try:
                anchor = _number(self.fields[key+"_lo"].text(), snapped)
            except ValueError:
                pass
        lo, hi = sorted((snapped, anchor))
        self.fields[key+"_lo"].setText(str(lo))
        self.fields[key+"_hi"].setText(str(hi))
        if self.advanced.isChecked():
            self.tabs.setCurrentIndex(0)

    def select_window(self, key, a, b):
        if not self.entries:
            return
        first = self.entries[0]
        source = self.datasets[first["node"]]
        axis = source.wavelengths if key == "band" else source.times - (first["shift_ps"] or 0.)
        lo, hi = snapped(axis, a, b)
        self.fields[key+"_lo"].setText(str(lo))
        self.fields[key+"_hi"].setText(str(hi))

    def populate(self, rows, colors):
        self.counter.setText(self.t("功率序列", "Power series")+f" · {len(rows)}")
        with QtCore.QSignalBlocker(self.table):
            self.table.setRowCount(len(rows))
            for i, row in enumerate(rows):
                p = row["power_uW"]
                color = QtGui.QColor(colors[p])
                name = row["name"]
                if row.get("issue"):
                    name = "⚠ "+name
                for j, text in enumerate(("", "", name, _format(p), _format(row["shift_ps"]))):
                    item = Q.QTableWidgetItem(text)
                    if j < 3:
                        flags = QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsSelectable
                        if j < 2:
                            flags |= QtCore.Qt.ItemIsUserCheckable
                            checked = row["visible" if j == 0 else "include"]
                            item.setCheckState(QtCore.Qt.Checked if checked else QtCore.Qt.Unchecked)
                        item.setFlags(flags)
                    if j == 2:
                        pixmap = QtGui.QPixmap(10, 10)
                        pixmap.fill(color)
                        item.setIcon(QtGui.QIcon(pixmap))
                    if (j == 3 and p is None) or (j == 4 and row["shift_ps"] is None):
                        item.setBackground(QtGui.QColor(230, 150, 38, 90))
                    item.setToolTip(row["name"]+"\n"+self.issue(row.get("issue")))
                    self.table.setItem(i, j, item)

    def issue(self, code):
        messages = {
            "coverage": ("数据未覆盖选区", "Window outside data"),
            "empty": ("选区无有效信号", "No valid signal"),
            "area": ("积分需要至少两个不同波长且无缺失", "Integral needs ≥2 wavelengths without gaps"),
            "power": ("请确认功率", "Confirm power"),
            "shift": ("请确认 T₀", "Check T₀"),
            "number": ("请完整输入有限数值", "Enter finite values"),
            "grid": ("请检查波长和时间轴", "Check both axes"),
            "range": ("请检查区间上下限", "Check interval bounds"),
            "points": ("至少需要三档有效功率", "Use at least three distinct powers"),
            "weak": ("参数无法可靠区分。请检查功率范围与饱和程度。", "Unresolved parameters. Check range and saturation."),
            "beam": ("请检查波长、频率、泵浦半径、透过率和占空比", "Check wavelength, rate, pump radius, transmission and duty"),
            "probe": ("请输入探测光半径", "Enter the probe radius"),
            "sigma": ("σ 应大于零", "Enter a positive σ"),
            "process": ("请检查背景区间和校正参数", "Check preprocessing settings"),
        }
        if not code:
            return ""
        return self.t(*messages.get(code, messages["number"]))

    def invalidate(self, *args, keep_fit=False):
        self.discard_mx()
        sender = self.sender()
        if not keep_fit and sender not in (self.fields["log"], self.fields["norm"],
                                           self.fields["ref"], self.fields["time_scale"]):
            self.fit = None
        self.record = None
        self.copy_button.setEnabled(False)
        self.copy_traces = {}
        self.summary.clear()
        self.results.reset()
        self.status.clear()
        self.timer.start()

    def extract_rows(self, opts):
        rows, traces = [], {}
        corrections = (opts["background"], opts["chirp"])
        repeats = Counter()
        for entry in self.entries:
            row = dict(entry)
            node, p = row["node"], row["power_uW"]
            if p is not None:
                repeats[p] += 1
                row["repeat"] = repeats[p]
            rows.append(row)
            try:
                if row["shift_ps"] is None:
                    raise ValueError("shift")
                if node not in self.cache or self.cache[node][0] != corrections:
                    self.cache[node] = corrections, power.prepare(self.datasets[node], *corrections)
                data = power.extract(self.cache[node][1], opts["band"], opts["window"],
                                     opts["method"], row["shift_ps"], opts["bleach"])
                traces[node] = data
                for key in ("raw", "signal", "count", "actual_nm", "actual_ps"):
                    row[key] = data[key]
                if p is None:
                    row["issue"] = "power"
            except ValueError as exc:
                code = str(exc)
                row["issue"] = code if code in ("shift", "area", "empty", "grid", "coverage") else "process"
        return rows, traces

    def run_fit(self):
        self.discard_mx()
        self.fit = None
        ok = self.refresh(fitting=True)
        if ok:
            self.beams.remember()
        elif self.fields["model"].currentData() == "poisson":
            self.advanced.setChecked(True)
            self.tabs.setCurrentIndex(2)
        return ok

    def copy_table(self, key):
        if not self.record:
            return None
        if key in ("files", "groups"):
            return tables.power_table(self.record, grouped=key == "groups")
        if key in ("fit", "parameters"):
            return tables.power_fit(self.record, curve=key == "fit")
        return tables.power_curves(self.record, self.copy_traces, key)

    def open_multiexciton(self, _checked=False, *, saved=None, embedded=False):
        from .multiexciton import open_analysis
        return open_analysis(self, saved, embedded=embedded)

    def refresh(self, fitting=False):
        self.timer.stop()
        if self.table.state() == Q.QAbstractItemView.EditingState:
            self.timer.start()
            return False
        self.record = None
        self.copy_button.setEnabled(False)
        self.copy_traces = {}
        self.results.reset()
        self.summary.clear()
        self.entries.sort(key=lambda r: (r["power_uW"] is None, r["power_uW"] or 0))
        powers = sorted(set(r["power_uW"] for r in self.entries if r["power_uW"] is not None))
        colors = {p: _gradient(i, len(powers)) for i, p in enumerate(powers)}
        colors[None] = "#9097a1"
        t = self.t
        self.fields["probe_um"].setEnabled(self.fields["profile"].currentData() == "probe")
        self.fields["duty"].setEnabled(self.fields["meter"].currentData() == "after")
        self.fields["ref"].setEnabled(self.fields["norm"].currentData() == "time")
        for key in ("a", "b", "c", "base_lo", "base_hi"):
            self.fields[key].setEnabled(self.fields["background" if key.startswith("base_") else "chirp"].isChecked())
        if not self.entries:
            self.populate([], colors)
            self.status.setText(t("请导入 ΔA 数据，或从项目加入文件。", "Import ΔA files or add project data."))
            return False
        try:
            opts = self.options()
            rows, traces = self.extract_rows(opts)
            groups = power.group(rows, opts["limits"])
        except (ValueError, ArithmeticError) as exc:
            self.fit = None
            self.populate(self.entries, colors)
            self.status.setText(self.issue(str(exc)))
            return False
        self.populate(rows, colors)
        notes = []
        if opts["partial_beam"] and not (fitting and opts["model"] == "poisson"):
            notes.append(t("光束参数不全，暂不计算激发密度", "Incomplete beam settings. Excitation unavailable."))
        if fitting:
            try:
                self.fit = power.fit_groups(groups, opts["model"], opts["beam"])
            except (ValueError, ArithmeticError, np.linalg.LinAlgError) as exc:
                notes.append(self.issue(str(exc)))
        sigma = opts["sigma"]
        if self.fit and self.fit["model"] == "poisson":
            sigma = self.fit["params"][1]
        by_power = {g["power_uW"]: g for g in groups}
        for row in rows:
            p = row["power_uW"]
            if p is not None and opts["beam"]:
                row.update(power.densities(p, opts["beam"], sigma))
            row["used"] = bool(row["include"] and p in by_power and "signal" in row)
            if row["used"]:
                row.update(by_power[p])
                if self.fit:
                    row["fit"] = float(power.predict(p, self.fit))
                    row["residual"] = row["signal"] - row["fit"]
        omitted, skipped = self.results.render(rows, groups, traces, opts, self.fit, colors, self.issue)
        unit = "OD nm" if opts["method"] == "area" else "OD"
        if self.fit:
            f = self.fit
            labels = {"sigma_cm2": "σ (cm²)", "P0_uW": "P₀ (µW)"}
            values = [f"{labels.get(k, k)} = {v:.6g} ± {s:.3g}"
                      for k, v, s in zip(f["labels"], f["params"], f["se"])]
            self.summary.setText(f"{self.fields['model'].currentText()}   ·   {unit}, µW     "
                                 + "     ".join(values) + f"     RMS = {f['rms']:.4g} {unit}")
        elif self.results.cross:
            self.summary.setText(t("核对光束参数，选择泊松饱和并拟合，得到吸收截面 σ。",
                                   "Check beam settings and fit Poisson saturation to estimate σ."))
        else:
            self.summary.setText(t("点击选点，拖选波段或时间窗。    ○ 单次测量    × 未入选    ◆ 均值 ± SD",
                                   "Click a point or drag a band or delay window.    ○ Acquisition    × Excluded    ◆ Mean ± SD"))
        issues = Counter(r["issue"] for r in rows if r.get("issue"))
        notes.extend(f"{self.issue(k)} × {n}" for k, n in issues.items())
        if omitted:
            notes.append(t("对数图隐藏非正点", "Nonpositive points hidden")+f" × {omitted}")
        if skipped:
            notes.append(t("无法归一化", "Normalization skipped")+f" × {skipped}")
        notes.append(t("入选功率档数", "Distinct powers")+f" {len(groups)}")
        self.status.setText("  ·  ".join(notes))
        if traces:
            self.record = dict(settings=self.read_fields(), rows=rows, fit=self.fit,
                               signal_unit=unit, power_unit="µW", sigma_cm2=sigma)
            self.copy_traces = traces
            self.copy_button.setEnabled(True)
            self.copy_button.choices["groups"].setEnabled(bool(groups))
            for key in ("fit", "parameters"):
                self.copy_button.choices[key].setEnabled(self.fit is not None)
        return bool(self.record) and (not fitting or self.fit is not None)

    def reload_history(self):
        self.history.clear()
        self.history.addItem(self.t("打开项目记录…", "Open saved series…"))
        for item in self.app.state.power_series:
            self.history.addItem(str(item.get("title", "Power")))

    def restore(self, index):
        if index <= 0:
            return
        record = self.app.state.power_series[index-1]
        lookup = {ds.node_id: ds for ds in self.app.data.files if not getattr(ds, "ratio_label", "")}
        rows = record["rows"]
        if not all(r["node"] in lookup for r in rows):
            self.status.setText(self.t("原数据缺失，无法回放。", "Source datasets unavailable."))
            return
        try:
            entries = []
            for r in rows:
                p, shift = r["power_uW"], r["shift_ps"]
                if p is not None and (not np.isfinite(p) or p < 0):
                    raise ValueError()
                if shift is not None and not np.isfinite(shift):
                    raise ValueError()
                entries.append(dict(node=r["node"], name=lookup[r["node"]].name,
                                    power_uW=p, shift_ps=shift, visible=bool(r["visible"]),
                                    include=bool(r["include"])))
            settings = record["settings"]
            for key, w in self.fields.items():
                val = settings[key]
                if isinstance(w, Q.QComboBox) and w.findData(val) < 0:
                    raise ValueError()
        except (KeyError, ValueError, TypeError):
            self.status.setText(self.t("记录无效", "Invalid series"))
            return
        self.discard_mx()
        self.entries, self.datasets = entries, lookup
        for key, w in self.fields.items():
            val = settings[key]
            with QtCore.QSignalBlocker(w):
                if isinstance(w, Q.QComboBox):
                    w.setCurrentIndex(w.findData(val))
                elif isinstance(w, Q.QCheckBox):
                    w.setChecked(bool(val))
                else:
                    w.setText(str(val))
        self.fit = None
        self.beams.edited = False
        self.beams.choices.setCurrentIndex(0)
        self.show_reference()
        self.refresh(fitting=bool(record.get("fit")))
        saved = record.get("multiexciton")
        if isinstance(saved, dict):
            self.mx_page = self.open_multiexciton(saved=saved, embedded=True)
            if self.mx_page is not None:
                self.workspace.addWidget(self.mx_page)
                self.tasks.setCurrentIndex(2)

    def save(self):
        if self.record is None and not self.refresh():
            return False
        f = self.record["settings"]
        title = (datetime.now().strftime("%m-%d %H:%M:%S") + " · " +
                 f["window_lo"]+" ps · "+self.fields["model"].currentText())
        self.save_record(title)
        self.status.setText(self.t("已存入工作区。请保存 .tas 项目。", "Added to workspace. Save the .tas project."))
        return True

    def save_record(self, title, multiexciton=None):
        # A kinetic window can be available even when the scalar delay is outside the grid.
        snapshot = dict(self.record or dict(settings=self.read_fields(),
                                            rows=[dict(row) for row in self.entries],
                                            fit=self.fit), title=title)
        if multiexciton is not None:
            snapshot["multiexciton"] = multiexciton
        self.app._push_undo(self.windowTitle())
        self.app.state.power_series.insert(0, snapshot)
        self.app._update_window_title()
        self.reload_history()
        self.history.setCurrentIndex(1)

    def delete_record(self):
        index = self.history.currentIndex()
        if index > 0:
            self.app._push_undo(self.windowTitle())
            self.app.state.power_series.pop(index-1)
            self.reload_history()
            self.app._update_window_title()
            self.status.setText(self.t("记录已移除，可在主窗口撤销。", "Record removed. Undo in the main window."))

    def configure(self, *, powers_uW=None, band=None, window=None, task_index=None):
        """Programmatically configure power-series controls and optionally switch task tab."""
        if powers_uW is not None and len(powers_uW) == len(self.entries):
            with QtCore.QSignalBlocker(self.table):
                for row_idx, val in enumerate(powers_uW):
                    if val is None:
                        continue
                    fval = float(val)
                    self.entries[row_idx]["power_uW"] = fval
                    item = self.table.item(row_idx, 3)
                    if item is not None:
                        item.setText(f"{fval:g}")
        if band is not None and len(band) == 2:
            lo, hi = sorted((float(band[0]), float(band[1])))
            self.fields["band_lo"].setText(f"{lo:g}")
            self.fields["band_hi"].setText(f"{hi:g}")
        if window is not None and len(window) == 2:
            lo, hi = sorted((float(window[0]), float(window[1])))
            self.fields["window_lo"].setText(f"{lo:g}")
            self.fields["window_hi"].setText(f"{hi:g}")
        self.timer.stop()
        try:
            self.refresh()
        except Exception:               # noqa: BLE001
            pass
        if task_index is not None:
            idx = int(task_index)
            if 0 <= idx < self.tasks.count():
                self.tasks.setCurrentIndex(idx)
        return {
            "task_index": int(self.tasks.currentIndex()),
            "n_entries": len(self.entries),
            "mx_open": self.mx_page is not None,
        }

    def export(self):
        if self.record is None and not self.refresh():
            return False
        path, _ = Q.QFileDialog.getSaveFileName(self, self.windowTitle(), "power-series.csv", "CSV (*.csv)")
        if not path:
            return False
        try:
            power.write_csv(path if path.lower().endswith(".csv") else path+".csv", self.record)
        except (OSError, ValueError) as exc:
            self.status.setText(str(exc))
            return False
        self.status.setText(self.t("已导出", "Exported"))
        return True
