# -*- coding: utf-8 -*-
"""手动 Chirp 拟合对话框（Qt 版；v1 main.py:9910-10362 / ui/dialogs/manual_fit.py 移植）。

布局与 v1 一致：左上热图（波长 x 时间，叠加校正点/拟合曲线/当前点十字线）、
右上所选波长的动力学（时间标尺），下方校正点表格；顶部按钮行
Add Point / Delete Selected / Less Points / Fit & Preview，footer 依次
Apply / Close，footer 左侧固定显示"W x nm, t y ps"或拟合系数。

数据流：
* 点击热图/动力学 → 选中最近的采样点（十字线，v1 _pick_point/_pick_time）；
* Add Point 把当前 (wl, t) 加入表格；Delete Selected / Less Points 管理点集；
* Fit & Preview 用 chirp_ops.fit_chirp_from_onsets 做同一套鲁棒拟合，
  若由 Chirp 对话框打开（host_fit_state）则把 a/b/c/rms/manual_pts 写回
  宿主并触发 host_refresh（v1 单向往返），否则只在窗口内显示；
* Apply：有宿主 → 确认写回并关闭；独立打开（Analysis 菜单）→ 用
  chirp_ops._chirp_step_params(manual) 直接应用一次 chirp_correct 到当前数据
  （B3 扩展，v1 独立窗口只做拟合不落数据）。

交互（与 v1 对齐）：单击热图/动力学选中最近采样点；按住左键拖动时持续移动
选中点（FigurePreview.dragged，v1 _on_heat_motion/_on_kin_motion 语义，拖出
Axes 暂停更新）；双击热图**数据区**直接加点（B3 扩展）；双击坐标轴刻度/轴带
或热图色标改显示范围（v3.3.8 补齐 v1 _handle_axis_click_win：热图波长/时间轴、
动力学时间轴、热图色标；动力学信号轴按 v1 不弹范围框）；
Add Point / Delete Selected / Less Points 维持 v1 点集管理。
"""
import numpy as np
from numpy import ma
from PySide6 import QtCore, QtGui, QtWidgets

from .. import chirp_ops
from . import (DialogBase, apply_pipeline_step, current_dataset, show_error,
               show_info, show_toast, strings, theme_name, view_state)
from ..preview import FigurePreview, preview_theme_spec
from ..strings import ui_text

TITLE = "Manual Chirp Fit (T0) - Correction Points"


class ManualFitDialog(DialogBase):
    """Pick correction points, fit them and apply the manual chirp model."""

    OBJECT_NAME = "dialog_manual_fit"

    def __init__(self, parent, app, host_win=None, host_fit_state=None,
                 host_refresh=None):
        table = strings(app)
        lang = getattr(app, "lang", "EN")
        # v3.2.0：QSS 弹窗留白加大后，热图/动力学预览需要更高的默认窗口，
        # 否则 matplotlib 的 x 轴标签会被预览控件底边裁切（仅尺寸调整）。
        super().__init__(parent, ui_text(lang, "manual_title"), table.get("dlg_manual_sub"),
                         resizable=True, minsize=(1000, 780))
        self.setObjectName(self.OBJECT_NAME)
        self.app = app
        self._lang = lang
        self._table = table
        self._spec = preview_theme_spec(theme_name(app))
        self.host_win = host_win
        self.host_fit_state = host_fit_state
        self.host_refresh = host_refresh
        self._wl_bounds = None

        dataset = current_dataset(app)
        if dataset is None:
            raise RuntimeError("Manual chirp fit needs a current dataset")
        wl_arr = np.asarray(dataset.wavelengths, dtype=float)
        t_arr = np.asarray(dataset.times, dtype=float)
        default_wl = float(getattr(app, "DEFAULT_CROSSHAIR_WL", 510.0))

        # Manual Fit receives a one-way snapshot from its parent Chirp view;
        # when opened directly from the menu it inherits the main heatmap.
        snapshot = {}
        if host_win is not None and hasattr(host_win, "_view"):
            host_view = host_win._view
            snapshot = {
                "bl_xlim": host_view.get("xlim"),
                "tr_xlim": (host_view.get("ylim")
                            or host_win._default_ylim),
                "vmin": None, "vmax": None,
            }
            host_clim = getattr(host_win, "_clim", {}).get("value")
            if host_clim is not None:
                snapshot["vmin"], snapshot["vmax"] = host_clim
        if not snapshot:
            capture = getattr(app, "_capture_chirp_main_view", None)
            snapshot = capture() if callable(capture) else {}
        manual_xlim = snapshot.get("bl_xlim")
        if not manual_xlim:
            manual_xlim = [float(wl_arr.min()), float(wl_arr.max())]
        manual_ylim = snapshot.get("tr_xlim")
        if not manual_ylim:
            manual_ylim = [float(t_arr.min()), float(t_arr.max())]
        values = np.asarray(dataset.data, dtype=float) \
            * view_state(app).unit_scale
        manual_clim = [snapshot.get("vmin"), snapshot.get("vmax")]
        if manual_clim[0] is None or manual_clim[1] is None:
            manual_clim = [float(np.nanmin(values)), float(np.nanmax(values))]

        # 从自动检测结果导入初始矫正点（若已执行 Detect & Fit）
        seed = []
        if host_fit_state is not None and "onset" in host_fit_state:
            on = np.asarray(host_fit_state["onset"], dtype=float)
            m = np.isfinite(on)
            seed = [(float(w), float(o)) for w, o in zip(wl_arr[m], on[m])]
        if host_fit_state is not None and host_fit_state.get("manual_pts"):
            seed = [tuple(point) for point in host_fit_state["manual_pts"]]

        if wl_arr[0] <= default_wl <= wl_arr[-1]:
            initial_wl_idx = int(np.argmin(np.abs(wl_arr - default_wl)))
        else:
            initial_wl_idx = 0
        self.state = {
            "wl_idx": initial_wl_idx,
            "t_idx": int(np.argmin(np.abs(t_arr - 0.0))),
            "points": seed,          # [(wl, time), ...]
            "xlim": list(manual_xlim),
            "ylim": list(manual_ylim),
            "clim": list(manual_clim),
            "fit": ({"a": host_fit_state["a"], "b": host_fit_state["b"],
                     "c": host_fit_state["c"],
                     "rms": host_fit_state.get("rms")}
                    if host_fit_state is not None and "a" in host_fit_state
                    else None),
            "highlight": None,
            "_dragging_heat": False,
            "_dragging_kin": False,
        }

        palette = self._palette()
        self._lock_active = palette["LOCK_ACTIVE"]
        self._text_color = palette["TEXT"]

        # ---- 操作按钮行（v1 tool_row）----
        tool_row = QtWidgets.QHBoxLayout()
        tool_row.setContentsMargins(0, 0, 0, 0)
        tool_row.setSpacing(6)
        self.add_point_button = QtWidgets.QPushButton(
            ui_text(self._lang, "manual_add_pt"), self)
        self.add_point_button.setObjectName("manual_add_point_button")
        self.add_point_button.clicked.connect(lambda: self.add_point())
        tool_row.addWidget(self.add_point_button)

        self.delete_button = QtWidgets.QPushButton(
            ui_text(self._lang, "manual_del_sel"), self)
        self.delete_button.setObjectName("manual_delete_button")
        self.delete_button.clicked.connect(lambda: self.delete_selected())
        tool_row.addWidget(self.delete_button)

        self.less_button = QtWidgets.QPushButton(
            ui_text(self._lang, "manual_less_pts"), self)
        self.less_button.setObjectName("manual_less_button")
        self.less_button.clicked.connect(lambda: self.less_points())
        tool_row.addWidget(self.less_button)

        self.fit_button = QtWidgets.QPushButton(
            ui_text(self._lang, "manual_fit_preview"), self)
        self.fit_button.setObjectName("manual_fit_button")
        self.fit_button.clicked.connect(lambda: self.fit())
        tool_row.addWidget(self.fit_button)
        tool_row.addStretch(1)
        self.body_layout.addLayout(tool_row)

        # ---- 两张预览图（v1 top frame：左热图 weight 3、右动力学 weight 2）----
        top = QtWidgets.QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)
        self.heat_preview = FigurePreview(self, figsize=(5.6, 4.4))
        self.heat_preview.setObjectName("manual_heat_preview")
        self.ax_heat = self.heat_preview.figure.add_subplot(111)
        self.heat_preview.figure.subplots_adjust(left=0.12, right=0.84,
                                                 top=0.95, bottom=0.13)
        top.addWidget(self.heat_preview, 3)
        self.kinetics_preview = FigurePreview(self, figsize=(4.4, 4.4))
        self.kinetics_preview.setObjectName("manual_kinetics_preview")
        self.ax_kin = self.kinetics_preview.figure.add_subplot(111)
        top.addWidget(self.kinetics_preview, 2)
        self.body_layout.addLayout(top, 1)
        self._cbar = None
        # v3.3.8：一次双击先经 FigurePreview.doubleClickedFigure 命中轴/色标，
        # 命中后置位，避免同一次双击再被 doubleClicked（数据区加点）处理。
        self._double_click_consumed = False

        # ---- 校正点表格（v1 Treeview columns wl/t）----
        self.points_table = QtWidgets.QTableWidget(0, 2, self)
        self.points_table.setObjectName("manual_points_table")
        self.points_table.setHorizontalHeaderLabels(
            [ui_text(self._lang, "manual_col_wl"),
             ui_text(self._lang, "manual_col_t")])
        self.points_table.verticalHeader().setVisible(False)
        self.points_table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectRows)
        self.points_table.setSelectionMode(
            QtWidgets.QAbstractItemView.SingleSelection)
        self.points_table.setEditTriggers(
            QtWidgets.QAbstractItemView.NoEditTriggers)
        self.points_table.setMinimumHeight(120)
        self.points_table.horizontalHeader().setSectionResizeMode(
            QtWidgets.QHeaderView.Stretch)
        self.points_table.itemSelectionChanged.connect(self._on_tree_select)
        self.body_layout.addWidget(self.points_table)

        # Ctrl+S 只在本窗口内加点，避免触发主窗口的 Retain 快捷键（v1 同）。
        self._add_shortcut = QtGui.QShortcut(
            QtGui.QKeySequence("Ctrl+S"), self)
        self._add_shortcut.setContext(QtCore.Qt.WidgetWithChildrenShortcut)
        self._add_shortcut.activated.connect(lambda: self.add_point())

        self.heat_preview.clicked.connect(self._on_heat_clicked)
        self.heat_preview.doubleClicked.connect(self._on_heat_double_clicked)
        self.heat_preview.dragged.connect(self._on_heat_dragged)
        self.heat_preview.released.connect(self._on_heat_released)
        # v3.3.8：v1 _handle_axis_click_win 的预览交互——双击色标/坐标轴改
        # 显示范围（B3 未搬；Chirp 对话框 v3.3.4 已补，这里按同一口径补齐）。
        self.heat_preview.doubleClickedFigure.connect(
            self._on_heat_preview_double_click)
        self.kinetics_preview.clicked.connect(self._on_kinetics_clicked)
        self.kinetics_preview.doubleClickedFigure.connect(
            self._on_kinetics_preview_double_click)
        self.kinetics_preview.dragged.connect(self._on_kinetics_dragged)
        self.kinetics_preview.released.connect(self._on_kinetics_released)

        self.add_footer_buttons([
            (table["apply"], self.apply, True),
            (table["close"], self._on_close, False),
        ], status_text="")
        self._update_tree()
        self._plot()

    # ------------------------------------------------------------------ #
    # 调色板 / 轴样式
    # ------------------------------------------------------------------ #
    def _palette(self):
        from ..theme import PALETTES, normalize_theme
        state = getattr(self.app, "state", None)
        mode = getattr(self.app, "theme_mode", None) or getattr(
            state, "theme", "light")
        return PALETTES[normalize_theme(mode)]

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

    def _style_colorbar(self):
        """v3.2.0：色标轴跟随 UI 主题（深色主题下不再出现白底色标）。"""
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
        except Exception:       # noqa: BLE001 - matplotlib 版本差异
            pass
        self._cbar.set_label(self._ylabel(), color=spec["text"])

    def _dataset(self):
        return current_dataset(self.app)

    # ------------------------------------------------------------------ #
    # 绘图（v1 _plot 移植）
    # ------------------------------------------------------------------ #
    def _plot(self):
        dataset = self._dataset()
        if dataset is None:
            return
        wl_arr = np.asarray(dataset.wavelengths, dtype=float)
        t_arr = np.asarray(dataset.times, dtype=float)
        data = np.asarray(dataset.data, dtype=float)
        unit_scale = view_state(self.app).unit_scale

        ax = self.ax_heat
        ax.clear()
        self._style_axes(ax)
        Z = ma.masked_invalid(data.T * unit_scale)
        cm = self._cmap()
        pm = ax.pcolormesh(
            wl_arr, t_arr, Z, cmap=cm, shading="auto",
            vmin=self.state["clim"][0], vmax=self.state["clim"][1])
        if self._cbar is None:
            heat_pos = ax.get_position()
            cax = self.heat_preview.figure.add_axes(
                [heat_pos.x1 + 0.025, heat_pos.y0, 0.025, heat_pos.height])
            self._cbar = self.heat_preview.figure.colorbar(pm, cax=cax)
        else:
            self._cbar.mappable = pm
            self._cbar.update_normal(pm)
        heat_pos = ax.get_position()
        cbar_pos = self._cbar.ax.get_position()
        self._cbar.ax.set_position([
            heat_pos.x1 + 0.025, heat_pos.y0,
            cbar_pos.width, heat_pos.height])
        self._cbar.set_label(self._ylabel())
        self._cbar.ax.tick_params(labelsize=8, length=2)
        self._style_colorbar()
        ax.set_xlabel("Wavelength (nm)")
        ax.set_ylabel("Time (ps)")
        ax.set_xlim(*self.state["xlim"])
        ax.set_ylim(*self.state["ylim"])

        wv = float(wl_arr[self.state["wl_idx"]])
        tv = float(t_arr[self.state["t_idx"]])
        ax.axvline(wv, color="white", lw=1, ls="--")
        ax.axhline(tv, color="white", lw=1, ls="--")
        ax.plot([wv], [tv], "o", color="cyan", ms=7, zorder=6)

        if self.state["points"]:
            pts = np.asarray(self.state["points"], dtype=float)
            ax.plot(pts[:, 0], pts[:, 1], "o",
                    color=self._spec["chirp_onset"], ms=5, zorder=5)

        highlight = self.state["highlight"]
        if highlight is not None and 0 <= highlight < len(self.state["points"]):
            hx, hy = self.state["points"][highlight]
            ax.plot([hx], [hy], "o", ms=11, mfc="none", mec="red",
                    mew=2.2, color="red", zorder=7)

        info_text = ""
        fit = self.state["fit"]
        if fit is not None:
            wl_f = np.linspace(float(wl_arr.min()), float(wl_arr.max()), 300)
            t0_f = chirp_ops.chirp_t0(wl_f, fit["a"], fit["b"], fit["c"],
                                      self._wl_bounds)
            ax.plot(wl_f, t0_f, color=self._spec["chirp_fit"], lw=2,
                    ls="--", zorder=6)
            info_text = ("a=%.4g  b=%.4g  c=%.4g  RMS=%.4g ps"
                         % (fit["a"], fit["b"], fit["c"],
                            fit["rms"] if fit["rms"] is not None else 0.0))
        else:
            info_text = (
                "Wavelength = %.2f nm,  Time = %.3f ps.  "
                "Click heatmap / kinetics to pick a point, then Add Point."
                % (wv, tv))
        self.set_status(info_text)
        self.heat_preview.redraw()

        ak = self.ax_kin
        ak.clear()
        y = np.asarray(data[self.state["wl_idx"], :], dtype=float) * unit_scale
        ak.plot(t_arr, y, color=self._spec["tr"], lw=1.6)
        ak.axvline(tv, color=self._spec["marker"], lw=1, ls="--")
        ak.set_xlim(*self.state["ylim"])
        self._style_axes(ak)
        ak.set_xlabel("Time (ps)")
        ak.set_ylabel(self._ylabel())
        ak.set_title("Kinetics at λ=%.1f nm" % wv, fontsize=9)
        ak.grid(True, alpha=0.3)
        self.kinetics_preview.redraw()

    def _cmap(self):
        helper = getattr(self.app, "_get_cmap", None)
        if callable(helper):
            return helper()
        import matplotlib
        cmap = matplotlib.colormaps.get_cmap(
            view_state(self.app).cmap_name).copy()
        cmap.set_bad("none")
        return cmap

    # ------------------------------------------------------------------ #
    # 预览交互：色标/坐标轴双击改显示范围（v3.3.8 补齐 v1 canvas 语义）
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

    def _axis_hit(self, preview, ax, axis, axis_name, x_px, y_px):
        """双击是否命中某坐标轴：刻度文本 bbox 或轴带（v1 ticklabel 命中 + 放宽）。"""
        renderer = preview.figure.canvas.get_renderer()
        for label in axis.get_ticklabels():
            if not label.get_visible():
                continue
            try:
                bbox = label.get_window_extent(renderer)
            except Exception:       # noqa: BLE001 - 退化轴跳过
                continue
            if bbox is not None and bbox.contains(x_px, y_px):
                return True
        bbox = ax.bbox
        if axis_name == "y":
            # 数据区左侧的 Y 轴带（含刻度标签区域）
            return (bbox.x0 - 96.0 <= x_px <= bbox.x0 + 2.0
                    and bbox.y0 - 2.0 <= y_px <= bbox.y1 + 2.0)
        # 数据区下方的 X 轴带（含刻度标签区域）
        return (bbox.y0 - 44.0 <= y_px <= bbox.y0 + 2.0
                and bbox.x0 - 2.0 <= x_px <= bbox.x1 + 2.0)

    def _on_heat_preview_double_click(self, x_px, y_px):
        """热图预览双击：色标改上下限；波长/时间轴改显示范围（v1 同）。

        v1 的 :func:`_handle_axis_click_win(event, "heat")` 逐项对应：
        色标命中 -> Manual Heatmap Colorbar Range；X 轴 -> Heatmap Wavelength
        Range (nm)；Y 轴 -> Heatmap Time Range (ps)。数据区双击不在此消费，
        继续走 B3 扩展的"加点"路径。
        """
        if self._dataset() is None:
            self._double_click_consumed = False
            return False
        # 1) 色标任意位置 -> 色标上下限（v1 _on_dlg_colorbar_press 同口径）
        if self._cbar is not None:
            try:
                if self._cbar.ax.bbox.contains(x_px, y_px):
                    value = self._ask_range(
                        "Manual Heatmap Colorbar Range",
                        *self.state["clim"])
                    if value is not None:
                        self.state["clim"] = [value[0], value[1]]
                        self._plot()
                    self._double_click_consumed = True
                    return True
            except Exception:       # noqa: BLE001 - 色标未就绪时不外溢
                pass
        # 2) 热图 X/Y 轴刻度或轴带 -> 显示范围（v1 _handle_axis_click_win）
        for axis_name, axis in (("x", self.ax_heat.xaxis),
                                ("y", self.ax_heat.yaxis)):
            if not self._axis_hit(self.heat_preview, self.ax_heat, axis,
                                  axis_name, x_px, y_px):
                continue
            self._double_click_consumed = True
            if axis_name == "x":
                value = self._ask_range("Heatmap Wavelength Range (nm)",
                                        *self.state["xlim"])
                if value is not None:
                    self.state["xlim"] = [value[0], value[1]]
            else:
                value = self._ask_range("Heatmap Time Range (ps)",
                                        *self.state["ylim"])
                if value is not None:
                    self.state["ylim"] = [value[0], value[1]]
            self._plot()
            return True
        self._double_click_consumed = False
        return False

    def _on_kinetics_preview_double_click(self, x_px, y_px):
        """动力学预览双击：X（时间）轴改共享时间范围；Y 轴 v1 不弹框。"""
        if self._dataset() is None:
            return False
        for axis_name, axis in (("x", self.ax_kin.xaxis),
                                ("y", self.ax_kin.yaxis)):
            if not self._axis_hit(self.kinetics_preview, self.ax_kin, axis,
                                  axis_name, x_px, y_px):
                continue
            if axis_name == "x":
                value = self._ask_range("Kinetics Time Range (ps)",
                                        *self.state["ylim"])
                if value is not None:
                    self.state["ylim"] = [value[0], value[1]]
            # v1：动力学 Y 轴（信号）双击只重画，不弹范围框（自动量程）。
            self._plot()
            return True
        return False

    # ------------------------------------------------------------------ #
    # 选点 / 加点 / 删点
    # ------------------------------------------------------------------ #
    def _pick_point(self, xd, yd):
        dataset = self._dataset()
        wl_arr = np.asarray(dataset.wavelengths, dtype=float)
        t_arr = np.asarray(dataset.times, dtype=float)
        self.state["wl_idx"] = int(np.argmin(np.abs(wl_arr - float(xd))))
        self.state["t_idx"] = int(np.argmin(np.abs(t_arr - float(yd))))
        self._plot()

    def _pick_time(self, xd):
        dataset = self._dataset()
        t_arr = np.asarray(dataset.times, dtype=float)
        self.state["t_idx"] = int(np.argmin(np.abs(t_arr - float(xd))))
        self._plot()

    def _on_heat_clicked(self, ax, x, y):
        """热图按下：选点并进入拖动状态（v1 _on_heat_press）。"""
        if ax is self.ax_heat:
            self.state["_dragging_heat"] = True
            self._pick_point(x, y)

    def _on_heat_dragged(self, ax, x, y):
        """热图拖动：持续移动选中点（v1 _on_heat_motion）。"""
        if ax is self.ax_heat and self.state["_dragging_heat"]:
            self._pick_point(x, y)

    def _on_heat_released(self):
        self.state["_dragging_heat"] = False

    def _on_heat_double_clicked(self, ax, x, y):
        """双击热图数据区 = 选中最近采样点并加入校正点（B3 扩展）。

        v3.3.8：同一次双击若已命中轴/色标（FigurePreview 先发
        doubleClickedFigure），这里消费掉标志后不再加点，避免一次双击
        既改范围又加点。
        """
        consumed = self._double_click_consumed
        self._double_click_consumed = False
        if consumed:
            return None
        if ax is self.ax_heat:
            self._pick_point(x, y)
            return self.add_point()
        return None

    def _on_kinetics_clicked(self, ax, x, y):
        """动力学按下：移动时间标尺并进入拖动状态（v1 _on_kin_press）。"""
        if ax is self.ax_kin:
            self.state["_dragging_kin"] = True
            self._pick_time(x)

    def _on_kinetics_dragged(self, ax, x, y):
        """动力学拖动：持续移动时间标尺（v1 _on_kin_motion）。"""
        if ax is self.ax_kin and self.state["_dragging_kin"]:
            self._pick_time(x)

    def _on_kinetics_released(self):
        self.state["_dragging_kin"] = False

    def add_point(self):
        """把当前选中采样点加入校正点表格（v1 _add_point）。"""
        dataset = self._dataset()
        wl_arr = np.asarray(dataset.wavelengths, dtype=float)
        t_arr = np.asarray(dataset.times, dtype=float)
        self.state["points"].append(
            (float(wl_arr[self.state["wl_idx"]]),
             float(t_arr[self.state["t_idx"]])))
        self.state["highlight"] = None
        self._update_tree()
        self._plot()
        return self.state["points"][-1]

    def add_points(self, points):
        """程序化追加校正点（门禁/脚本入口，保持顺序）。"""
        for point in points:
            self.state["points"].append((float(point[0]), float(point[1])))
        self.state["highlight"] = None
        self._update_tree()
        self._plot()
        return list(self.state["points"])

    def delete_selected(self):
        """删除表格里选中的校正点（v1 _delete_selected）。"""
        rows = sorted({index.row() for index in
                       self.points_table.selectedIndexes()}, reverse=True)
        for index in rows:
            if 0 <= index < len(self.state["points"]):
                del self.state["points"][index]
        if rows:
            self.state["highlight"] = None
            self._update_tree()
            self._plot()
        return list(self.state["points"])

    def less_points(self):
        """均匀减半校正点（保留 >= 3 个，v1 _less_points）。"""
        old_count = len(self.state["points"])
        if old_count <= 3:
            self.set_status(
                "At least 3 correction points are retained for fitting.")
            return list(self.state["points"])
        points = [tuple(point) for point in self.state["points"]]
        helper = getattr(self.app, "_uniformly_reduce_chirp_points", None)
        if callable(helper):
            self.state["points"] = [tuple(point) for point in helper(points, 3)]
        else:
            self.state["points"] = chirp_ops._uniformly_reduce_chirp_points(
                points, min_points=3)
        self.state["highlight"] = None
        self.state["fit"] = None
        self._update_tree()
        self._plot()
        self.set_status(
            "Correction points reduced evenly: %d → %d. "
            "Run Fit & Preview to refit."
            % (old_count, len(self.state["points"])))
        return list(self.state["points"])

    # ------------------------------------------------------------------ #
    # 表格
    # ------------------------------------------------------------------ #
    def _update_tree(self):
        self.points_table.blockSignals(True)
        try:
            self.points_table.setRowCount(len(self.state["points"]))
            highlight = self.state["highlight"]
            for row, (point_wl, point_t) in enumerate(self.state["points"]):
                for column, value in enumerate((point_wl, point_t)):
                    item = QtWidgets.QTableWidgetItem(
                        ("%.2f" % value) if column == 0 else ("%.3f" % value))
                    item.setTextAlignment(QtCore.Qt.AlignCenter)
                    if highlight == row:
                        item.setBackground(QtGui.QColor(self._lock_active))
                        item.setForeground(QtGui.QColor(self._text_color))
                    self.points_table.setItem(row, column, item)
            if highlight is not None and 0 <= highlight < len(self.state["points"]):
                self.points_table.selectRow(highlight)
            else:
                self.points_table.clearSelection()
        finally:
            self.points_table.blockSignals(False)

    def _refresh_highlight(self):
        """仅更新行高亮，不重建表格，避免丢失选中状态（v1 同）。"""
        self._update_tree()

    def _keep_point_visible(self, limits, value, data_lo, data_hi):
        """Pan a fixed-width view only when the selected point is outside it."""
        lo, hi = map(float, limits)
        value = float(value)
        if lo <= value <= hi:
            return [lo, hi]
        span = max(hi - lo, 1e-12)
        full_span = max(float(data_hi) - float(data_lo), 1e-12)
        if span >= full_span:
            return [float(data_lo), float(data_hi)]
        new_lo = value - span / 2.0
        new_hi = value + span / 2.0
        if new_lo < data_lo:
            new_hi += float(data_lo) - new_lo
            new_lo = float(data_lo)
        if new_hi > data_hi:
            new_lo -= new_hi - float(data_hi)
            new_hi = float(data_hi)
        return [new_lo, new_hi]

    def _on_tree_select(self):
        rows = self.points_table.selectionModel().selectedRows()
        if not rows:
            return
        index = int(rows[0].row())
        if not (0 <= index < len(self.state["points"])):
            return
        dataset = self._dataset()
        wl_arr = np.asarray(dataset.wavelengths, dtype=float)
        t_arr = np.asarray(dataset.times, dtype=float)
        self.state["highlight"] = index
        point_wl, point_t = self.state["points"][index]
        self.state["wl_idx"] = int(np.argmin(np.abs(wl_arr - point_wl)))
        self.state["t_idx"] = int(np.argmin(np.abs(t_arr - point_t)))
        self.state["xlim"] = self._keep_point_visible(
            self.state["xlim"], point_wl, wl_arr.min(), wl_arr.max())
        self.state["ylim"] = self._keep_point_visible(
            self.state["ylim"], point_t, t_arr.min(), t_arr.max())
        self._refresh_highlight()
        self._plot()

    # ------------------------------------------------------------------ #
    # 拟合 / 应用
    # ------------------------------------------------------------------ #
    def fit(self):
        """Fit & Preview（v1 _do_fit）：鲁棒拟合并把结果写回宿主状态。"""
        if len(self.state["points"]) < 3:
            show_info(self, "Manual Fit",
                      "At least 3 points are required for fitting.")
            return None
        wl_p = np.asarray([point[0] for point in self.state["points"]],
                          dtype=float)
        t_p = np.asarray([point[1] for point in self.state["points"]],
                         dtype=float)
        try:
            a, b, c, rms, wl_pts, t0_pts = chirp_ops.fit_chirp_from_onsets(
                wl_p, t_p)
        except Exception as exc:        # noqa: BLE001 - 拟合错误弹框
            show_error(self, "Manual Fit", "Fit failed: %s" % exc)
            return None
        self.state["fit"] = {"a": a, "b": b, "c": c, "rms": rms}
        self._wl_bounds = (float(wl_pts.min()), float(wl_pts.max()))
        # v1 fit_chirp_from_onsets 的副作用（ui/app.py:7001）：把有效拟合波长
        # 范围写回 app._chirp_wl_bounds。宿主模式下再同步宿主 chirp 对话框的
        # _wl_bounds，后续 chirp apply 记录的 params.wl_bounds 才会与 v1 一致
        # （verification-b3 NB2）。
        self._publish_wl_bounds(sync_host=True)
        if self.host_fit_state is not None:
            self.host_fit_state.clear()
            self.host_fit_state["a"] = a
            self.host_fit_state["b"] = b
            self.host_fit_state["c"] = c
            self.host_fit_state["rms"] = rms
            self.host_fit_state["manual_mode"] = True
            self.host_fit_state["manual_pts"] = [
                tuple(point) for point in self.state["points"]]
        self._plot()
        if self.host_refresh is not None:
            try:
                self.host_refresh()
            except Exception:           # noqa: BLE001 - 宿主重画失败不影响拟合
                pass
        # 拟合系数已经写在 footer 左侧，这里只留一条自动消失的提示。
        show_toast(self.app, strings(self.app)["toast_manual_fit"])
        return self.state["fit"]

    def _publish_wl_bounds(self, sync_host=False):
        """把拟合波长范围写回 app（v1 fit_chirp_from_onsets 副作用）。

        宿主模式再由宿主 chirp 对话框的 _set_wl_bounds 同步其内部状态，
        保证随后宿主 Apply 的 params.wl_bounds 与 v1 相同（NB2）。
        """
        bounds = self._wl_bounds
        try:
            self.app._chirp_wl_bounds = bounds
        except Exception:               # noqa: BLE001 - FakeApp 兼容
            pass
        if not (sync_host and self.host_win is not None):
            return bounds
        setter = getattr(self.host_win, "_set_wl_bounds", None)
        if callable(setter):
            setter(bounds)
        else:
            try:
                self.host_win._wl_bounds = bounds
            except Exception:           # noqa: BLE001 - 宿主无该属性
                pass
        return bounds

    def build_params(self):
        """把当前手动拟合组装成 chirp_correct 的 params（manual 口径）。"""
        fit = self.state["fit"]
        if fit is None:
            return None
        fit_state = {
            "a": float(fit["a"]),
            "b": float(fit["b"]),
            "c": float(fit["c"]),
            "rms": float(fit["rms"]) if fit["rms"] is not None else 0.0,
            "manual_mode": True,
            "manual_pts": [tuple(point) for point in self.state["points"]],
        }
        return chirp_ops._chirp_step_params(
            fit_state, "common", "Common interpolated",
            wl_bounds=self._wl_bounds)

    def apply(self):
        """Apply：有宿主则写回宿主并关闭；独立打开则直接校正当前数据。"""
        if self.state["fit"] is None:
            show_info(self, "Manual Fit", "Please run Fit & Preview first.")
            return None
        if self.host_fit_state is not None:
            # 宿主 chirp 对话框的 fit_state 已在 fit() 里同步，这里只需刷新关闭。
            if self.host_refresh is not None:
                try:
                    self.host_refresh()
                except Exception:       # noqa: BLE001 - 宿主重绘失败不阻断关闭
                    pass
            self.close()
            return self.host_fit_state
        params = self.build_params()
        source = self._dataset()
        if source is None or params is None:
            return None
        try:
            dataset = apply_pipeline_step(
                self.app, "chirp_correct", source, params)
        except Exception as exc:        # noqa: BLE001 - 算子/流水线错误弹框
            show_error(self, "Manual Fit", str(exc))
            return None
        self.close()
        show_toast(self.app, strings(self.app)["toast_manual_fit"])
        return dataset

    def _on_close(self):
        """v1 的关闭回调：宿主 chirp 窗口重新接管焦点。"""
        self.close()
        if self.host_fit_state is not None and "a" in self.host_fit_state:
            if self.host_win is not None:
                try:
                    self.host_win.raise_()
                    self.host_win.activateWindow()
                except Exception:       # noqa: BLE001 - 宿主已销毁
                    pass


def open_manual_fit(app, host_win=None, host_fit_state=None,
                    host_refresh=None):
    """打开手动拟合对话框；无数据返回 None（v1 _open_manual_fit_window 签名兼容）。"""
    lang = getattr(app, "lang", "EN")
    if current_dataset(app) is None:
        show_info(None, ui_text(lang, "manual_title"),
                  ui_text(lang, "open_csv_first"))
        return None
    dialog = ManualFitDialog(
        app if isinstance(app, QtWidgets.QWidget) else None,
        app, host_win=host_win, host_fit_state=host_fit_state,
        host_refresh=host_refresh)
    dialog.show()
    return dialog
