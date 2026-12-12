# -*- coding: utf-8 -*-
"""B4 headless 导出渲染器：matplotlib Agg 逐行复刻 v1 三图（b4-plan.md §2.1）。

v1 的 PNG/PPTX 导出就是对 Tk 界面里的三张 matplotlib Figure 调 savefig；
B4 的 Qt 界面不再有 matplotlib Figure，因此这里用 Agg 重新画出同样的三张图：

* figure 参数（figsize 5.4x4.2、dpi=100、subplots_adjust、facecolor）、
  axes 矩形（v1 _sync_plot_boxes 的像素口径）、标题/刻度/网格/legend/
  色标/保留曲线/主题/单位/log 轴/NaN 口径全部按 v1 逐行移植；
* 不 import Qt/Tk，也不 import v1 的 ui/app.py（B6 已删除 Tk 层）；只依赖
  numpy + matplotlib(Agg) 与纯数据模块（ui_qt.theme.PALETTES / i18n）；
* 目标：同一状态、同一 .venv/matplotlib 下，figure_png_bytes() 的字节与
  v1 _plot_png_bytes()/savefig 完全一致（自测见 v2/tmp/b4/）。

导出图是"一次性"的：v1 导出前会隐藏十字线/标记线/图例复选框，这里直接
不创建这些交互图元（不可见图元不参与 Agg 输出与 tight bbox），效果等价。

导出基准口径（与 tools/b4_reference.py 一致）
--------------------------------------------
v1 的 Figure 在隐藏 Tk 窗口且未处理 Tk 布局时保持创建参数 5.4x4.2 in @100dpi；
一旦窗口处理过布局（或 dark 主题走 rebuild_ui 重建控件），画布会被 Tk 缩放成
面板像素尺寸，v1 导出的 PNG 尺寸也随之变化。B4 的字节级基准统一取"隐藏窗口、
未布局"的稳定口径；dark 主题必须在 TAApp 构造前注入 prefs（等价于用户上次
使用深色启动），不要在隐藏窗口里调 rebuild_ui。

接口（b4-plan.md §2.1）::

    state = ExportState(dataset=ds, wl_idx=..., ...)
    fig = render_heat(state)          # Figure
    png = figure_png_bytes(fig)       # v1 _plot_png_bytes 口径（dpi=180, tight）
    figs = render_all(state)          # {"heat": ..., "tr": ..., "bl": ...}
"""
import io
import types
from dataclasses import dataclass, field

import matplotlib

matplotlib.use("Agg")      # 本模块只做离屏导出；Qt 进程里也固定 Agg
from matplotlib import font_manager, rcParams
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.colors import TwoSlopeNorm
from matplotlib.figure import Figure
from matplotlib.legend_handler import HandlerBase
from matplotlib.lines import Line2D
from matplotlib.patches import FancyBboxPatch
from matplotlib.scale import FuncScale
from matplotlib.ticker import AutoMinorLocator, FuncFormatter, Locator
import numpy as np
from numpy import ma

from . import normalization as normalization_mod
from .i18n import L
from .normalization import current_spectrum_key, resolve_color_levels
from .plotting import (
    _format_linlog_tick,
    linlog_forward,
    linlog_inverse,
    linlog_tick_pairs,
    nearest_edges,
    normalize_time_scale,
    sanitize_linlog_threshold,
)
from .state import CURRENT_CURVE_KEY, compatible_curves, signal_scale
from .strings import ui_text
from .theme import PALETTES

# --------------------------------------------------------------------------- #
# v1 main.py:46-64 的全局字体设置（字节一致的前提之一）
# --------------------------------------------------------------------------- #
# 界面默认英文、图表用 Arial；Arial 必须排在首位以保证导出兼容性。
_CJK_FONT_CANDIDATES = ("Microsoft YaHei", "SimHei", "Noto Sans SC",
                        "Noto Sans CJK SC", "Source Han Sans SC",
                        "Source Han Serif SC", "PingFang SC", "DengXian")
try:
    _INSTALLED_FONTS = {entry.name for entry in font_manager.fontManager.ttflist}
except Exception:  # pragma: no cover - 字体缓存损坏不应阻断导出
    _INSTALLED_FONTS = set()
_CJK_FALLBACK_FONTS = [name for name in _CJK_FONT_CANDIDATES
                       if name in _INSTALLED_FONTS]
rcParams["font.family"] = ["Arial"] + _CJK_FALLBACK_FONTS
rcParams["font.sans-serif"] = ["Arial"] + _CJK_FALLBACK_FONTS + [
    f for f in rcParams["font.sans-serif"]
    if f not in ("Arial",) + tuple(_CJK_FALLBACK_FONTS)
]
rcParams["axes.unicode_minus"] = False

# --------------------------------------------------------------------------- #
# v1 TAApp 常量（ui/app.py 类体）
# --------------------------------------------------------------------------- #
UNIT_OD = 1.0
UNIT_MOD = 1000.0
# 三张图共用的 Figure 几何：figsize / dpi / PLOT_BOX / subplots_adjust
FIG_SIZE = (5.4, 4.2)
FIG_DPI = 100.0
PLOT_BOX = (0.13, 0.13, 0.88 - 0.13, 0.975 - 0.13)
SUBPANEL = dict(left=0.13, right=0.88, top=0.97, bottom=0.14)
EV_NM_FACTOR = 1239.84193
# v1 导出 savefig 口径：三图 dpi=180 + tight bbox；热图另存 dpi=300
PLOT_PNG_DPI = 180
HEATMAP_PNG_DPI = 300
RETAINED_PALETTE = ("#1F77B4", "#FF7F0E", "#2CA02C", "#D62728", "#9467BD")
PLOT_KEYS = ("heat", "tr", "bl")

__all__ = ["ExportState", "render_heat", "render_tr", "render_bl",
           "render_all", "render_kinetics_fit", "render_global_kinetics_fit",
           "render_peak_tracking", "figure_png_bytes"]


# --------------------------------------------------------------------------- #
# 导出状态（b4-plan.md §2.1；纯数据，不依赖 Qt/Tk）
# --------------------------------------------------------------------------- #
@dataclass
class ExportState:
    """渲染三张导出图所需要的全部状态（字段名对齐 v1 TAApp 属性）。

    前 20 个字段是 b4-plan.md §2.1 的契约；后面的扩展字段对应 B2/B3 落地的
    AppState 分组与 v1 的显示模式，默认值取自 v1 TAApp.__init__。
    """

    # ---- b4-plan §2.1 契约字段 ----
    dataset: object = None                  # core.data.Dataset
    wl_idx: int = 0                         # 当前波长索引
    t_idx: int = 0                          # 当前时间索引
    unit_scale: float = UNIT_MOD            # 1.0=OD，1000.0=mOD
    wl_mode: str = "nm"                     # "nm" / "eV"（只换刻度文本）
    cmap_name: str = "RdBu_r"
    vmin: object = None                     # 色标下限（None=自动）
    vmax: object = None                     # 色标上限（None=自动）
    color_center_zero: bool = True          # 中间色固定在 0（TwoSlopeNorm）
    plot_theme: str = "Original Modern"     # Settings -> Plot Style
    lang: str = "EN"                        # "EN" / "ZH"
    retained: list = field(default_factory=list)     # [(t, raw_y, label)]
    retained_bl: list = field(default_factory=list)  # [(wl, raw_y, label)]
    trace_colors: dict = field(default_factory=dict)
    tr_scale: str = "linear"                # "linear" / "log" / "linlog"
    tr_plot_style: str = "line"             # "line" / "line_marker" / "marker"
    tr_hidden: set = field(default_factory=set)
    bl_hidden: set = field(default_factory=set)
    tr_selected: set = field(default_factory=set)
    bl_selected: set = field(default_factory=set)
    show_current_tr: bool = True
    show_current_bl: bool = True
    # v3.7.3：右上动力学独立视图（None = 沿用 dataset / wl_idx / t_idx）
    tr_dataset: object = None
    tr_wl_idx: object = None
    tr_t_idx: object = None
    # ---- 扩展字段（B1/B2/B3 状态；缺省值同 v1 TAApp.__init__）----
    theme: str = "light"                    # UI 主题 light/dark（PALETTES 键）
    heatmap_mode: str = "common"            # "common" / "individual"
    heatmap_time_scale: str = "log"         # "log" / "linear" / "linlog"
    linlog_threshold_ps: float = 1.0        # Lin-Log piecewise boundary (ps)
    chirp_kinetics_mode: str = "common"     # "common" / "individual"
    tr_xlim: object = None
    tr_ylim: object = None
    bl_xlim: object = None
    bl_ylim: object = None
    auto_x_tr: bool = False                 # X Cur（动力学）锁定
    auto_x_bl: bool = False                 # X Cur（光谱）锁定
    lock_all_x_tr: bool = False             # X All（动力学）锁定
    lock_all_x_bl: bool = False             # X All（光谱）锁定
    kinetics_norm: dict = field(
        default_factory=lambda: {"mode": "none", "factors": {}})
    spectrum_norm: dict = field(
        default_factory=lambda: {"mode": "none", "factors": {}})
    tr_fit_overlays: tuple = ()

    @classmethod
    def from_app_state(cls, state, **overrides):
        """从 ui_qt.state.AppState 组装（app 侧可选；额外字段用 overrides 传）。

        例：ExportState.from_app_state(app.state, plot_theme="Nature Classic",
        chirp_kinetics_mode=app.chirp_kinetics_mode)
        """
        data = getattr(state, "data", None)
        view = getattr(state, "view", None)
        ranges = getattr(state, "ranges", None)
        retained = getattr(state, "retained", None)
        values = dict(
            dataset=getattr(data, "dataset", None),
            wl_idx=getattr(data, "wl_idx", 0) or 0,
            t_idx=getattr(data, "t_idx", 0) or 0,
            tr_dataset=getattr(data, "tr_dataset", None),
            tr_wl_idx=getattr(data, "tr_wl_idx", None),
            tr_t_idx=getattr(data, "tr_t_idx", None),
            unit_scale=signal_scale(state),
            wl_mode=getattr(view, "wl_mode", "nm"),
            cmap_name=getattr(view, "cmap_name", "RdBu_r"),
            vmin=getattr(ranges, "vmin", None),
            vmax=getattr(ranges, "vmax", None),
            color_center_zero=bool(
                getattr(ranges, "color_center_zero", True)),
            lang=getattr(state, "lang", "EN"),
            theme=getattr(state, "theme", "light"),
            retained=compatible_curves(state, "tr"),
            retained_bl=compatible_curves(state, "bl"),
            trace_colors={(kind, label): recipe["color"]
                          for kind, entries in getattr(retained, "recipes", {}).items()
                          for label, recipe in entries.items() if "color" in recipe},
            tr_scale=getattr(view, "tr_scale", "linear"),
            tr_plot_style=getattr(view, "tr_plot_style", "line"),
            tr_hidden=set(getattr(retained, "tr_hidden", set()) or set()),
            bl_hidden=set(getattr(retained, "bl_hidden", set()) or set()),
            tr_selected=set(getattr(retained, "tr_selected", set()) or set()),
            bl_selected=set(getattr(retained, "bl_selected", set()) or set()),
            show_current_tr=bool(getattr(view, "show_current_tr", True)),
            show_current_bl=bool(getattr(view, "show_current_bl", True)),
            heatmap_mode=getattr(view, "heatmap_mode", "common"),
            heatmap_time_scale=getattr(view, "heatmap_time_scale", "log"),
            linlog_threshold_ps=sanitize_linlog_threshold(
                getattr(view, "linlog_threshold_ps", 1.0), 1.0),
            tr_xlim=getattr(ranges, "tr_xlim", None),
            tr_ylim=getattr(ranges, "tr_ylim", None),
            bl_xlim=getattr(ranges, "bl_xlim", None),
            bl_ylim=getattr(ranges, "bl_ylim", None),
            auto_x_tr=getattr(ranges, "auto_x_tr", False),
            auto_x_bl=getattr(ranges, "auto_x_bl", False),
            lock_all_x_tr=getattr(ranges, "lock_all_x_tr", False),
            lock_all_x_bl=getattr(ranges, "lock_all_x_bl", False),
            tr_fit_overlays=getattr(state, "tr_fit_overlays", ()) or (),
        )
        values.update(overrides)
        raw_overlays = values.get("tr_fit_overlays") or ()
        normalized_overlays = []
        for entry in raw_overlays:
            if not entry or len(entry) < 3:
                continue
            ov_t, ov_y, ov_label = entry[0], entry[1], entry[2]
            normalized_overlays.append((
                np.asarray(ov_t, dtype=float),
                np.asarray(ov_y, dtype=float),
                str(ov_label),
            ))
        values["tr_fit_overlays"] = tuple(normalized_overlays)
        return cls(**values)


# --------------------------------------------------------------------------- #
# 颜色 / 主题（v1 _plot_theme_spec / _style_axes / _style_plot_legend）
# --------------------------------------------------------------------------- #
def _palette(state):
    """v1 _apply_palette 之后实例上的 COLOR_* 颜色（PALETTES[theme]）。"""
    theme = str(getattr(state, "theme", "light") or "light").lower()
    return PALETTES.get(theme, PALETTES["light"])


def _plot_theme_spec(state):
    """v1 TAApp._plot_theme_spec()：四种 Plot Style 的完整配色字典。"""
    palette = _palette(state)
    themes = {
        "Original Modern": {
            "figure_bg": palette["PANEL_BG"], "axes_bg": palette["PLOT_BG"],
            "axis": palette["AXIS"], "text": palette["MUTED"], "grid": True,
            "grid_color": palette["GRID"], "boxed": True,
            "spine_width": 0.8, "tick_direction": "out", "tick_length": 3.0,
            "tr": palette["TR_CUR"], "bl": palette["BL_CUR"],
            "marker": palette["MARKER"],
            "palette": RETAINED_PALETTE,
            "legend_bg": palette["PANEL_BG"], "legend_edge": palette["BORDER"],
            "empty_title": palette["TEXT"], "empty_hint": palette["MUTED"],
        },
        "Nature Classic": {
            "figure_bg": "#FFFFFF", "axes_bg": "#FFFFFF",
            "axis": "#202020", "text": "#202020", "grid": False,
            "grid_color": "#D9D9D9", "boxed": False,
            "spine_width": 0.8, "tick_direction": "in", "tick_length": 3.5,
            "tr": "#3C5488", "bl": "#00A087",
            "marker": "#E64B35",
            "palette": ("#4DBBD5", "#E64B35", "#00A087", "#3C5488", "#F39B7F"),
            "legend_bg": "#FFFFFF", "legend_edge": "#B8B8B8",
            "empty_title": "#202020", "empty_hint": "#6B6B6B",
        },
        "Nature Bright": {
            "figure_bg": "#FFFFFF", "axes_bg": "#FFFFFF",
            "axis": "#111111", "text": "#111111", "grid": False,
            "grid_color": "#D9D9D9", "boxed": True,
            "spine_width": 0.75, "tick_direction": "in", "tick_length": 3.5,
            "tr": "#0072B5", "bl": "#00A087",
            "marker": "#DC0000",
            "palette": ("#00A087", "#E64B35", "#4DBBD5", "#3C5488", "#F39B7F"),
            "legend_bg": "#FFFFFF", "legend_edge": "#969696",
            "empty_title": "#111111", "empty_hint": "#6B6B6B",
        },
        "Nature Muted": {
            "figure_bg": "#FFFFFF", "axes_bg": "#FAFAFA",
            "axis": "#4A4A4A", "text": "#3F3F3F", "grid": True,
            "grid_color": "#D8D8D8", "boxed": False,
            "spine_width": 0.8, "tick_direction": "in", "tick_length": 3.5,
            "tr": "#6A6599", "bl": "#238B8E",
            "marker": "#B24745",
            "palette": ("#8491B4", "#91D1C2", "#DCB0F2", "#B09C85", "#7E6148"),
            "legend_bg": "#FFFFFF", "legend_edge": "#BEBEBE",
            "empty_title": "#3F3F3F", "empty_hint": "#7A7A7A",
        },
    }
    return themes.get(str(state.plot_theme), themes["Original Modern"])


def _style_axes(ax, theme):
    """v1 TAApp._style_axes：科学绘图观感（坐标轴/刻度/网格/题注留白）。"""
    ax.figure.set_facecolor(theme["figure_bg"])
    ax.set_facecolor(theme["axes_bg"])
    for side in ("top", "right", "left", "bottom"):
        ax.spines[side].set_visible(theme["boxed"] or side in ("left", "bottom"))
        ax.spines[side].set_color(theme["axis"])
        ax.spines[side].set_linewidth(theme["spine_width"])
    ax.tick_params(colors=theme["text"], labelsize=8.5,
                   direction=theme["tick_direction"],
                   length=theme["tick_length"], width=0.8,
                   top=theme["boxed"], right=theme["boxed"])
    ax.tick_params(which="minor", top=theme["boxed"],
                   right=theme["boxed"])
    ax.xaxis.label.set_color(theme["text"])
    ax.yaxis.label.set_color(theme["text"])
    ax.set_title("")
    ax.set_axisbelow(True)
    if theme["grid"]:
        ax.grid(True, color=theme["grid_color"],
                alpha=0.65, linewidth=0.55)
    else:
        ax.grid(False)


def _style_plot_legend(legend, theme, accent_color, emphasize_current=True):
    """v1 TAApp._style_plot_legend：无边框图例 + 当前曲线高亮。"""
    frame = legend.get_frame()
    frame.set_visible(False)
    texts = legend.get_texts()
    for text in texts:
        text.set_color(theme["text"])
        text.set_fontsize(8.5)
    if texts and emphasize_current:
        texts[-1].set_color(accent_color)
        texts[-1].set_fontweight("semibold")


class _LinLogLocator(Locator):
    """Matplotlib tick locator matching ``plotting.linlog_tick_pairs``."""

    def __init__(self, threshold_ps=1.0, is_major=True):
        self._t_lin = sanitize_linlog_threshold(threshold_ps, 1.0)
        self._is_major = bool(is_major)

    def __call__(self):
        vmin, vmax = self.axis.get_view_interval()
        return self.tick_values(vmin, vmax)

    def tick_values(self, vmin, vmax):
        lo, hi = sorted((float(vmin), float(vmax)))
        if not (np.isfinite(lo) and np.isfinite(hi)) or hi <= lo:
            return []
        u_pair = linlog_forward([lo, hi], self._t_lin)
        pairs = linlog_tick_pairs(
            float(u_pair[0]), float(u_pair[1]), threshold_ps=self._t_lin
        )
        if not pairs:
            return []
        entries = pairs[0] if self._is_major else pairs[1]
        if not entries:
            return []
        t_vals = linlog_inverse([float(pos) for pos, _lbl in entries], self._t_lin)
        return [float(v) for v in t_vals if np.isfinite(v)]


def _apply_linlog_axis(ax, axis_name, threshold_ps, theme, bounds=None):
    """Configure Matplotlib FuncScale, locators, formatter, and subtle breakpoint line."""
    t_lin = sanitize_linlog_threshold(threshold_ps, 1.0)
    fwd = lambda x, _tl=t_lin: linlog_forward(x, _tl)
    inv = lambda u, _tl=t_lin: linlog_inverse(u, _tl)
    axis = ax.xaxis if axis_name == "x" else ax.yaxis
    if axis_name == "x":
        ax.set_xscale(FuncScale(axis, (fwd, inv)))
    else:
        ax.set_yscale(FuncScale(axis, (fwd, inv)))
    axis.set_major_locator(_LinLogLocator(t_lin, is_major=True))
    axis.set_minor_locator(_LinLogLocator(t_lin, is_major=False))
    axis.set_major_formatter(
        FuncFormatter(lambda val, _pos, _tl=t_lin: _format_linlog_tick(val, _tl))
    )
    color = theme.get("tr", "#2563EB")
    saved_datalim = ax.dataLim.frozen()
    if axis_name == "x":
        ax.axvline(t_lin, color=color, linestyle=":", linewidth=0.9,
                   alpha=0.55, zorder=3, clip_on=True)
    else:
        ax.axhline(t_lin, color=color, linestyle=":", linewidth=0.9,
                   alpha=0.55, zorder=3, clip_on=True)
    ax.dataLim.set_points(saved_datalim.get_points())


def _apply_wl_ticks(ax, wl_mode):
    """v1 TAApp._apply_wl_ticks：eV 模式只格式化主刻度文本（数据仍是 nm）。"""
    if str(wl_mode).lower() == "ev":

        def fmt(v, _pos):
            if v <= 0:
                return ""
            return f"{EV_NM_FACTOR / v:.3f}"

        ax.xaxis.set_major_formatter(FuncFormatter(fmt))
    else:
        ax.xaxis.set_major_formatter(matplotlib.ticker.ScalarFormatter())


def _signal_ylabel(unit_scale):
    """v1 _signal_ylabel：mOD=1000，其余（OD/1.0）为 ΔA。"""
    return "mOD" if float(unit_scale) == UNIT_MOD else "ΔA"


def _norm_active(norm_state):
    return (norm_state or {}).get("mode", "none") != "none"


def _norm_label(norm_state):
    return (norm_state or {}).get("label") or "max"


def _tr_ylabel(state):
    """归一化（非冻结轴模式）时导出 a.u. 归一化坐标。"""
    norm_state = state.kinetics_norm or {}
    if _norm_active(norm_state) and not norm_state.get("keep_axis"):
        return (normalization_mod.format_axis_label(norm_state, "ps")
                or ("Norm. @ %s (a.u.)" % _norm_label(norm_state)))
    return getattr(state.dataset, "ratio_label", "") or _signal_ylabel(state.unit_scale)


def _bl_ylabel(state):
    """归一化（非冻结轴模式）时导出 a.u. 归一化坐标。"""
    norm_state = state.spectrum_norm or {}
    if _norm_active(norm_state) and not norm_state.get("keep_axis"):
        return (normalization_mod.format_axis_label(norm_state, "nm")
                or ("Norm. @ %s (a.u.)" % _norm_label(norm_state)))
    return getattr(state.dataset, "ratio_label", "") or _signal_ylabel(state.unit_scale)


def _curve_norm_scale(norm_state, label, unit_scale=None):
    """v1 _curve_norm_scale：冻结的曲线归一化比例。

    v3.7.2 起归一化默认逐曲线（factors 按 label 各一份）；共享比例模式
    （norm_state["factor"]）作为兜底，避免缺 label 的曲线在导出里没归一化。
    比例记录在“归一化时的显示单位”下；导出值用当前单位时按 stored/current
    换算（与主界面 _norm_unit_factor 同一口径）。
    """
    if not _norm_active(norm_state):
        return 1.0
    key = str(label) if label else "__unnamed__"
    factor = (norm_state.get("factors") or {}).get(key)
    if factor is None:
        factor = norm_state.get("factor")
    if factor is None:
        return 1.0
    factor = float(factor)
    try:
        stored = float(norm_state.get("unit_scale"))
    except (TypeError, ValueError):
        stored = None
    current = None if unit_scale is None else float(unit_scale)
    if stored and current:
        factor *= stored / current
    return factor


def _apply_norm(norm_state, y, label, unit_scale=None):
    """v1 _apply_tr_norm/_apply_bl_norm 的公共实现（只乘冻结比例）。"""
    y = np.asarray(y, dtype=float)
    if not _norm_active(norm_state):
        return y
    return y * _curve_norm_scale(norm_state, label, unit_scale)


def _apply_norm_curve(norm_state, y, x, key, unit_scale=None, *, aliases=()):
    """Apply live-rule or legacy-frozen normalization to an exported curve."""
    y_arr = np.asarray(y, dtype=float)
    if not _norm_active(norm_state):
        return y_arr
    if norm_state.get("live", False):
        scaled, _factor = normalization_mod.apply_curve(
            norm_state, y_arr, x, key, unit_scale, aliases=())
        return scaled
    scaled, factor = normalization_mod.apply_curve(
        norm_state, y_arr, x, key, unit_scale, aliases=aliases)
    if factor is not None:
        return scaled
    if norm_state.get("factor") is not None:
        return _apply_norm(norm_state, y_arr, key, unit_scale)
    return y_arr


# --------------------------------------------------------------------------- #
# 当前曲线取值（v1 _current_tr_times / _current_tr_values / _current_bl_values）
# --------------------------------------------------------------------------- #
def _tr_source(state):
    """右上动力学独立视图的数据集（None / 缺省 = 当前数据集）。"""
    dataset = getattr(state, "tr_dataset", None)
    return state.dataset if dataset is None else dataset


def _tr_wl(state):
    value = getattr(state, "tr_wl_idx", None)
    return state.wl_idx if value is None else int(value)


def _current_tr_times(state):
    """v1 _current_tr_times：右上动力学的 X 值（v3.7.3：独立数据集）。"""
    dataset = _tr_source(state)
    if dataset is None:
        return np.array([], dtype=float)
    wl_idx = _tr_wl(state)
    individual = getattr(dataset, "chirp_individual_times", None)
    if (state.chirp_kinetics_mode == "individual" and individual is not None
            and np.asarray(individual).ndim == 2):
        arr = np.asarray(individual[wl_idx], dtype=float)
        if arr.size == np.asarray(dataset.data[wl_idx]).size:
            return arr
    return np.asarray(dataset.times, dtype=float)


def _current_tr_values(state):
    """v1 _current_tr_values：与 _current_tr_times 配对的信号值（已乘单位）。"""
    dataset = _tr_source(state)
    if dataset is None:
        return np.array([], dtype=float)
    wl_idx = _tr_wl(state)
    individual = getattr(dataset, "chirp_individual_data", None)
    if (state.chirp_kinetics_mode == "individual" and individual is not None
            and np.asarray(individual).ndim == 2):
        arr = np.asarray(individual[wl_idx], dtype=float)
        if arr.size == np.asarray(dataset.times).size:
            return arr * state.unit_scale
    return (np.asarray(dataset.data[wl_idx, :], dtype=float)
            * state.unit_scale)


def _current_bl_values(state):
    """v1 _current_bl_values：当前时间列的光谱值（未乘单位）。"""
    if state.dataset is None:
        return np.array([], dtype=float)
    individual = getattr(state.dataset, "chirp_individual_data", None)
    if (state.heatmap_mode == "individual" and individual is not None
            and np.asarray(individual).ndim == 2):
        arr = np.asarray(individual, dtype=float)
        if arr.shape[1] == np.asarray(state.dataset.times).size:
            return arr[:, state.t_idx].copy()
    return np.asarray(state.dataset.data[:, state.t_idx], dtype=float).copy()


def _current_crosshair_time(state):
    """v1 _current_crosshair_time：当前十字线的时间坐标。"""
    if state.dataset is None:
        return 0.0
    times = np.asarray(state.dataset.times, dtype=float)
    individual_times = getattr(state.dataset, "chirp_individual_times", None)
    if (state.heatmap_mode == "individual" and individual_times is not None
            and np.asarray(individual_times).ndim == 2
            and np.asarray(individual_times).shape[0] ==
            np.asarray(state.dataset.wavelengths).size):
        row = np.asarray(individual_times, dtype=float)[state.wl_idx]
        if 0 <= state.t_idx < row.size:
            return float(row[state.t_idx])
    if 0 <= state.t_idx < times.size:
        return float(times[state.t_idx])
    return 0.0


def _current_tr_label(state):
    """v1 _current_tr_label：右上动力学图例标签（独立数据集）。"""
    dataset = _tr_source(state)
    if dataset is None:
        return ""
    wl = dataset.wavelengths
    return f"{wl[_tr_wl(state)]:.2f} nm"


def _current_bl_label(state):
    """v1 _current_bl_label：当前光谱图例标签。"""
    if state.dataset is None:
        return ""
    return f"{_current_crosshair_time(state):.3f} ps"


def _tr_plot_kwargs(state):
    """v1 _tr_plot_kwargs：Line / L+Pt / Points 三种曲线样式。"""
    if state.tr_plot_style == "line_marker":
        return {"linestyle": "-", "marker": "o", "markersize": 3.2,
                "markeredgewidth": 0.4}
    if state.tr_plot_style == "marker":
        return {"linestyle": "None", "marker": "o", "markersize": 3.8,
                "markeredgewidth": 0.4}
    return {"linestyle": "-", "marker": None}


# --------------------------------------------------------------------------- #
# 范围（v1 _full_range / _robust_range / _safe_axis_limits / _locked_profile_x_range）
# --------------------------------------------------------------------------- #
def _full_range(a, pad_ratio=0.08):
    """v1 _full_range：有限值 min/max 再按 pad_ratio 留边。"""
    a = np.asarray(a, dtype=float)
    a = a[np.isfinite(a)]
    if a.size == 0:
        return (-1.0, 1.0)
    lo = float(np.nanmin(a))
    hi = float(np.nanmax(a))
    if lo == hi:
        lo -= 1e-6
        hi += 1e-6
    else:
        pad = (hi - lo) * pad_ratio
        lo -= pad
        hi += pad
    return (lo, hi)


def _robust_range(a, p_lo=2.0, p_hi=98.0):
    """v1 _robust_range：2%/98% 分位数范围。"""
    a = np.asarray(a, dtype=float)
    a = a[np.isfinite(a)]
    if a.size == 0:
        return (-1.0, 1.0)
    lo = float(np.nanpercentile(a, p_lo))
    hi = float(np.nanpercentile(a, p_hi))
    if lo == hi:
        lo -= 1e-6
        hi += 1e-6
    return (lo, hi)


def _safe_axis_limits(candidate, fallback=(-1.0, 1.0)):
    """v1 _safe_axis_limits：有限、有序、不退化的 (lo, hi)。"""

    def as_pair(value):
        try:
            lo, hi = float(value[0]), float(value[1])
        except (TypeError, ValueError, IndexError):
            return None
        if not (np.isfinite(lo) and np.isfinite(hi)):
            return None
        return (min(lo, hi), max(lo, hi))

    chosen = as_pair(candidate) or as_pair(fallback) or (-1.0, 1.0)
    lo, hi = chosen
    if lo == hi:
        pad = max(abs(lo) * 0.05, 0.5)
        return (lo - pad, hi + pad)
    return (lo, hi)


def _current_hidden(hidden_set, cur_label):
    """当前曲线是否被图例勾掉（新键 + 旧项目里的坐标文案兼容）。"""
    hidden = hidden_set or set()
    return CURRENT_CURVE_KEY in hidden or str(cur_label) in hidden


def _locked_profile_x_range(state, which):
    """v1 _locked_profile_x_range：X Cur / X All 的锁定范围。"""
    if state.dataset is None:
        return None
    if which == "tr":
        if not (state.auto_x_tr or state.lock_all_x_tr):
            return None
        arrays = [_current_tr_times(state)]
        if state.lock_all_x_tr:
            arrays.extend(np.asarray(rt, dtype=float)
                          for rt, _ry, _label in state.retained)
        values = np.concatenate(arrays)
        if normalize_time_scale(state.tr_scale) == "log":
            values = values[values > 0]
    else:
        if not (state.auto_x_bl or state.lock_all_x_bl):
            return None
        arrays = [np.asarray(state.dataset.wavelengths, dtype=float)]
        if state.lock_all_x_bl:
            arrays.extend(np.asarray(rwl, dtype=float)
                          for rwl, _ry, _label in state.retained_bl)
        values = np.concatenate(arrays)
    values = values[np.isfinite(values)]
    if values.size == 0:
        return None
    lo, hi = float(values.min()), float(values.max())
    if lo == hi:
        pad = max(abs(lo) * 1e-6, 1e-9)
        lo, hi = lo - pad, hi + pad
    return lo, hi


# --------------------------------------------------------------------------- #
# Figure / 色图 / 图例 handler（v1 对应实现的最小无 Tk 版本）
# --------------------------------------------------------------------------- #
def _sync_plot_box(fig, ax):
    """v1 TAApp._sync_plot_boxes 的单图等价实现（三图尺寸相同时结果一致）。

    v1 取三张画布的最小宽高算共用像素矩形；本模块每张 Figure 的 figsize/dpi
    完全相同（5.4x4.2 @100dpi → 540x420 px），因此单图计算即可复现
    [70/540, 55/420, 405/540, 355/420]。
    """
    try:
        fig_w = float(fig.bbox.width)
        fig_h = float(fig.bbox.height)
    except Exception:
        return
    if min(fig_w, fig_h) < 20:
        return
    left, bottom, width, height = PLOT_BOX
    box_w = max(1, int(round(fig_w * width)))
    box_h = max(1, int(round(fig_h * height)))
    bottom_px = int(round(fig_h * bottom))
    x0 = int(round(fig_w * left))
    ax.set_position([x0 / fig_w, bottom_px / fig_h, box_w / fig_w, box_h / fig_h])


def _new_figure(state):
    """v1 _build_figures 的 Figure 参数：figsize/dpi/facecolor + 共用绘图框。"""
    theme = _plot_theme_spec(state)
    fig = Figure(figsize=FIG_SIZE, dpi=FIG_DPI,
                 facecolor=theme["figure_bg"])
    FigureCanvasAgg(fig)
    ax = fig.add_subplot(111)
    fig.subplots_adjust(**SUBPANEL)
    _sync_plot_box(fig, ax)
    return fig, ax


def _get_cmap(state):
    """v1 TAApp._get_cmap：色图副本 + 非有限值透明（"none"）。"""
    cm = matplotlib.colormaps.get_cmap(state.cmap_name).copy()
    cm.set_bad("none")
    return cm


class _CheckboxLegendHandler(HandlerBase):
    """v1 ui/widgets.CheckboxLegendHandler 的无 Tk 副本（图例复选框）。

    导出时会隐藏所有 _legend_checkbox 图元（同 v1 _legend_checkbox_visibility），
    但 handler 生成的艺术对象数量会影响 legend 布局，必须逐行复刻。
    """

    def __init__(self, checked_cb, color="black"):
        self.checked_cb = checked_cb
        self.color = color
        super().__init__()

    def create_artists(self, legend, orig_handle, xdescent, ydescent,
                       width, height, fontsize, trans):
        size = min(10.0, max(8.0, height * 0.92))
        y0 = ydescent + (height - size) / 2.0
        box = FancyBboxPatch(
            (xdescent, y0), size, size,
            boxstyle="round,pad=0.05,rounding_size=1.2",
            facecolor="none", edgecolor=self.color,
            lw=1.0, transform=trans)
        box._legend_checkbox = True
        label = orig_handle.get_label()
        box._legend_label = label
        box.set_picker(True)

        artists = [box]
        if self.checked_cb(orig_handle):
            x = xdescent
            y = y0
            c1 = Line2D([x + 0.2 * size, x + 0.45 * size],
                        [y + 0.5 * size, y + 0.2 * size],
                        color=self.color, lw=1.45, solid_capstyle="round",
                        transform=trans)
            c2 = Line2D([x + 0.45 * size, x + 0.85 * size],
                        [y + 0.2 * size, y + 0.9 * size],
                        color=self.color, lw=1.45, solid_capstyle="round",
                        transform=trans)
            for c in (c1, c2):
                c._legend_checkbox = True
                c._legend_label = label
                c.set_picker(True)
            artists += [c1, c2]

        # 在复选框右侧绘制曲线线段，保持图例显示曲线样式。
        try:
            line_color = orig_handle.get_color()
            line_ls = orig_handle.get_linestyle()
            line_lw = orig_handle.get_linewidth()
        except Exception:
            line_color, line_ls, line_lw = "black", "-", 1.0
        line_x0 = xdescent + size + 3.0
        line_x1 = xdescent + width
        line_y = ydescent + height / 2.0
        sample = Line2D([line_x0, line_x1], [line_y, line_y],
                        color=line_color, linestyle=line_ls,
                        linewidth=line_lw, transform=trans)
        sample._legend_label = label
        sample.set_picker(True)
        artists.append(sample)
        return artists


def _hide_legend_checkboxes(legend):
    """v1 _legend_checkbox_visibility(False)：导出前隐藏所有复选框图元。"""
    states = []

    def visit(artist):
        if getattr(artist, "_legend_checkbox", False):
            states.append((artist, artist.get_visible()))
            artist.set_visible(False)
        try:
            children = artist.get_children()
        except Exception:
            children = ()
        for child in children:
            visit(child)

    visit(legend)
    return states


# --------------------------------------------------------------------------- #
# 热图（v1 ui/panels/heat.py redraw_heatmap）
# --------------------------------------------------------------------------- #
def _heat_use_individual(state):
    """v1 redraw_heatmap 的 use_individual 判定。"""
    if state.dataset is None or state.heatmap_mode != "individual":
        return False
    ind_times = getattr(state.dataset, "chirp_individual_times", None)
    ind_data = getattr(state.dataset, "chirp_individual_data", None)
    if ind_times is None or ind_data is None:
        return False
    data = np.asarray(state.dataset.data)
    return (np.asarray(ind_times).ndim == 2
            and np.asarray(ind_times).shape == data.shape)


def render_heat(state):
    """按 v1 redraw_heatmap 画热图（含右侧色标）并返回 Figure。"""
    if state.dataset is None:
        raise ValueError("ExportState.dataset is required")
    fig, ax = _new_figure(state)
    theme = _plot_theme_spec(state)
    palette = _palette(state)
    wl = np.asarray(state.dataset.wavelengths, dtype=float)
    t = np.asarray(state.dataset.times, dtype=float)
    cm = _get_cmap(state)
    use_individual = _heat_use_individual(state)
    if use_individual:
        ind_times = np.asarray(state.dataset.chirp_individual_times, dtype=float)
        ind_data = np.asarray(state.dataset.chirp_individual_data, dtype=float)
        z = ma.masked_invalid(ind_data.T * state.unit_scale)
        x2d = np.broadcast_to(wl[None, :], z.shape)
        y2d = ind_times.T
    else:
        z = ma.masked_invalid(np.asarray(state.dataset.data, dtype=float).T
                              * state.unit_scale)
    pm_kwargs = {"cmap": cm, "shading": "auto"}
    (lo, hi), vcenter = resolve_color_levels(
        z.data, state.vmin, state.vmax,
        center_zero=bool(getattr(state, "color_center_zero", True)),
    )
    if vcenter is not None:
        pm_kwargs["norm"] = TwoSlopeNorm(vmin=lo, vcenter=vcenter, vmax=hi)
    else:
        pm_kwargs["vmin"] = lo
        pm_kwargs["vmax"] = hi
    if use_individual:
        pm = ax.pcolormesh(x2d, y2d, z, **pm_kwargs)
    else:
        pm = ax.pcolormesh(wl, t, z, **pm_kwargs)
    ax.set_xlabel("Energy (eV)" if str(state.wl_mode).lower() == "ev"
                  else "Wavelength (nm)")
    ax.set_ylabel(L[state.lang]["time"])
    _style_axes(ax, theme)
    _apply_wl_ticks(ax, state.wl_mode)

    # 色标：v1 用独立的 figure 级 axes，位置 = 热图 axes 右侧预留区。
    heat_pos = ax.get_position()
    cax = fig.add_axes([heat_pos.x1 + 0.03, heat_pos.y0,
                        0.018, heat_pos.height])
    cbar = fig.colorbar(pm, cax=cax, label=getattr(state.dataset, "ratio_label", "") or _signal_ylabel(state.unit_scale))
    cbar_pos = cbar.ax.get_position()
    cbar.ax.set_position([
        heat_pos.x1 + 0.03, heat_pos.y0,
        cbar_pos.width, heat_pos.height,
    ])
    cbar.outline.set_edgecolor(palette["BORDER"])
    cbar.outline.set_linewidth(0.7)
    cbar.ax.set_facecolor(theme["figure_bg"])
    cbar.ax.tick_params(colors=theme["text"], labelsize=8, length=2)
    cbar.ax.yaxis.label.set_color(theme["text"])

    # 轴范围与 TR(时间) / BL(波长) 同步
    heat_scale = normalize_time_scale(state.heatmap_time_scale, default="log")
    t_lin = sanitize_linlog_threshold(
        getattr(state, "linlog_threshold_ps", 1.0), 1.0)
    xlim = _safe_axis_limits(state.bl_xlim,
                             (float(wl.min()), float(wl.max())))
    if use_individual:
        fallback_t = (float(np.nanmin(y2d)), float(np.nanmax(y2d)))
        t_lo, t_hi = (
            state.tr_xlim if state.tr_xlim is not None else fallback_t
        )
    else:
        fallback_t = (float(t.min()), float(t.max()))
        heat_tr_xlim = (
            state.tr_xlim
            if (heat_scale == "linlog" or state.chirp_kinetics_mode == "common")
            else None
        )
        t_lo, t_hi = (heat_tr_xlim if heat_tr_xlim is not None
                      else fallback_t)
    t_lo, t_hi = _safe_axis_limits((t_lo, t_hi), fallback_t)
    if heat_scale == "log":
        positive = t[np.isfinite(t) & (t > 0)]
        floor = float(positive.min()) if positive.size else 1e-3
        if not np.isfinite(t_lo) or t_lo <= 0:
            t_lo = floor
        if not np.isfinite(t_hi) or t_hi <= t_lo:
            t_hi = max(float(t.max()), t_lo * 10.0)
        ax.set_yscale("log")
    elif heat_scale == "linlog":
        _apply_linlog_axis(ax, "y", t_lin, theme, bounds=(t_lo, t_hi))
    else:
        ax.set_yscale("linear")
    ax.set_xlim(*xlim)
    ax.set_ylim(t_lo, t_hi)
    return fig


# --------------------------------------------------------------------------- #
# 动力学（v1 ui/panels/kinetics.py redraw_tr）
# --------------------------------------------------------------------------- #
def render_tr(state):
    """按 v1 redraw_tr 画动力学（当前 + 保留曲线 + 图例）并返回 Figure。"""
    if _tr_source(state) is None:
        raise ValueError("ExportState.dataset is required")
    fig, ax = _new_figure(state)
    theme = _plot_theme_spec(state)
    t = _current_tr_times(state)
    cur_label = _current_tr_label(state)
    y = _apply_norm_curve(
        state.kinetics_norm,
        _current_tr_values(state),
        t,
        CURRENT_CURVE_KEY,
        state.unit_scale,
        aliases=(cur_label,),
    )
    tr_scale = normalize_time_scale(state.tr_scale, default="linear")
    log = (tr_scale == "log")
    linlog = (tr_scale == "linlog")
    t_lin = sanitize_linlog_threshold(
        getattr(state, "linlog_threshold_ps", 1.0), 1.0)
    plot_style = _tr_plot_kwargs(state)

    # 保留曲线（同样应用归一化，保证曲线之间可比）
    lines = {}
    for color_idx, (rt, ry, rlabel) in enumerate(state.retained):
        rt = np.asarray(rt)
        ry = np.asarray(ry)
        m = rt > 0 if log else np.isfinite(ry)
        if not np.any(m):
            continue
        lw = 2.5 if rlabel in state.tr_selected else 1.0
        ry_n = _apply_norm_curve(
            state.kinetics_norm,
            np.asarray(ry).ravel() * state.unit_scale,
            rt,
            rlabel,
            state.unit_scale,
        )
        line = ax.plot(rt[m], ry_n[m], lw=lw,
                       alpha=0.45, label=rlabel, picker=True,
                       color=state.trace_colors.get(
                           ("tr", rlabel), theme["palette"][color_idx % len(theme["palette"])]),
                       **plot_style)[0]
        line.set_visible(rlabel not in state.tr_hidden)
        lines[rlabel] = line

    # 当前曲线
    m = t > 0 if log else np.isfinite(y)
    cur_line = ax.plot(t[m], y[m], color=theme["tr"], lw=2,
                       label=cur_label, picker=True, **plot_style)[0]
    cur_line.set_visible(state.show_current_tr
                         and not _current_hidden(state.tr_hidden, cur_label))
    # 用独立 key 存当前曲线：保留曲线可能恰好与当前曲线同标签（同坐标），
    # 同一个 dict key 会互相覆盖、导致图例少一条。
    lines[("__current__", cur_label)] = cur_line

    # 动力学拟合叠加线：不进图例与保留计数，不扩大观测数据边界（与屏幕 ignoreBounds=True 一致）
    for entry in (getattr(state, "tr_fit_overlays", ()) or ()):
        if not entry or len(entry) < 3:
            continue
        ov_t, ov_y, _ov_label = entry[0], entry[1], entry[2]
        times_ov = np.asarray(ov_t, dtype=float).ravel()
        pred_ov = np.asarray(ov_y, dtype=float).ravel()
        if times_ov.size == 0 or pred_ov.size != times_ov.size:
            continue
        order = np.argsort(times_ov, kind="stable")
        t_s = times_ov[order]
        y_s = pred_ov[order]
        m_ov = np.isfinite(t_s) & (t_s > 0) if log else np.isfinite(t_s)
        if not np.any(m_ov):
            continue
        ax.plot(
            t_s[m_ov],
            y_s[m_ov],
            color=theme["marker"],
            linestyle="--",
            linewidth=1.8,
            zorder=4,
            label="_nolegend_",
            scalex=False,
            scaley=False,
        )

    ax.set_xlabel(L[state.lang]["time"])
    ax.set_ylabel(_tr_ylabel(state))
    _style_axes(ax, theme)

    # X 范围（同 v1：log 只取正时间；linlog 保留负延迟）
    if log:
        pos = t[t > 0]
        xlo = pos.min() if pos.size else 1e-3
        xhi = t.max() if t.max() > 0 else 1.0
    else:
        xlo, xhi = t.min(), t.max()
    locked_xlim = _locked_profile_x_range(state, "tr")
    xlim = (locked_xlim if locked_xlim is not None
            else (state.tr_xlim if state.tr_xlim is not None
                  else (xlo, xhi)))
    if log:
        ax.set_xscale("log")
    elif linlog:
        _apply_linlog_axis(ax, "x", t_lin, theme, bounds=xlim)
        ax.yaxis.set_minor_locator(AutoMinorLocator(2))
    else:
        # 线性标度下仅在每个主刻度区间中间添加一条次刻度线
        ax.xaxis.set_minor_locator(AutoMinorLocator(2))
        ax.yaxis.set_minor_locator(AutoMinorLocator(2))
    if xlim[0] > 0 or not log:
        ax.set_xlim(*xlim)
    ylim = state.tr_ylim if state.tr_ylim is not None else _full_range(y)
    ax.set_ylim(*ylim)

    def _tr_checked(handle):
        if handle is cur_line:
            return not _current_hidden(state.tr_hidden, cur_label)
        return handle.get_label() not in state.tr_hidden

    legend_handles = list(lines.values())
    if not state.show_current_tr:
        legend_handles = [h for h in legend_handles if h is not cur_line]
    if legend_handles:
        legend = ax.legend(
            handles=legend_handles, fontsize=8.5, loc="upper right",
            handlelength=3.0, handletextpad=0.65, borderpad=0.2,
            labelspacing=0.5, borderaxespad=0.7, frameon=False,
            handler_map={Line2D: _CheckboxLegendHandler(
                _tr_checked, color=theme["axis"])}
        )
        _style_plot_legend(legend, theme, theme["tr"], state.show_current_tr)
        _hide_legend_checkboxes(legend)
    return fig


# --------------------------------------------------------------------------- #
# 光谱（v1 ui/panels/spectrum.py redraw_bl）
# --------------------------------------------------------------------------- #
def render_bl(state):
    """按 v1 redraw_bl 画光谱（当前 + 保留曲线 + 图例）并返回 Figure。"""
    if state.dataset is None:
        raise ValueError("ExportState.dataset is required")
    fig, ax = _new_figure(state)
    theme = _plot_theme_spec(state)
    palette = _palette(state)
    wl = np.asarray(state.dataset.wavelengths, dtype=float)
    cur_label = _current_bl_label(state)
    current_key = current_spectrum_key(
        state.dataset, state.t_idx, state.heatmap_mode)
    cur_aliases = tuple(k for k in (current_key, cur_label) if k)
    y = _apply_norm_curve(
        state.spectrum_norm,
        _current_bl_values(state) * state.unit_scale,
        wl,
        CURRENT_CURVE_KEY,
        state.unit_scale,
        aliases=cur_aliases,
    )

    # 保留光谱按各自行键查找比例。
    lines = {}
    for color_idx, (rwl, ry, rlabel) in enumerate(state.retained_bl):
        lw = 2.5 if rlabel in state.bl_selected else 1.0
        rwl = np.asarray(rwl)
        ry_n = _apply_norm_curve(
            state.spectrum_norm,
            np.asarray(ry).ravel() * state.unit_scale,
            rwl,
            rlabel,
            state.unit_scale,
        )
        line = ax.plot(rwl, ry_n, lw=lw, alpha=0.45,
                       label=rlabel, picker=True,
                       color=state.trace_colors.get(
                           ("bl", rlabel), theme["palette"][color_idx % len(theme["palette"])]))[0]
        line.set_visible(rlabel not in state.bl_hidden)
        lines[rlabel] = line

    cur_line = ax.plot(wl, y, color=theme["bl"], lw=2,
                       label=cur_label, picker=True)[0]
    cur_line.set_visible(state.show_current_bl
                         and not _current_hidden(state.bl_hidden, cur_label))
    lines[("__current__", cur_label)] = cur_line

    # 线性标度下仅在每个主刻度区间中间添加一条次刻度线（波长轴与信号轴各一条）
    ax.xaxis.set_minor_locator(AutoMinorLocator(2))
    ax.yaxis.set_minor_locator(AutoMinorLocator(2))
    ax.set_xlabel("Energy (eV)" if str(state.wl_mode).lower() == "ev"
                  else "Wavelength (nm)")
    ax.set_ylabel(_bl_ylabel(state))
    _style_axes(ax, theme)
    _apply_wl_ticks(ax, state.wl_mode)
    if theme["grid"]:
        ax.grid(True, which="minor", color=theme["grid_color"],
                alpha=0.55, lw=0.45)
    else:
        ax.grid(False, which="minor")

    locked_xlim = _locked_profile_x_range(state, "bl")
    xlim = (locked_xlim if locked_xlim is not None
            else (state.bl_xlim if state.bl_xlim is not None
                  else (wl.min(), wl.max())))
    ax.set_xlim(*xlim)
    ylim = state.bl_ylim if state.bl_ylim is not None else _full_range(y)
    ax.set_ylim(*ylim)

    def _bl_checked(handle):
        if handle is cur_line:
            return not _current_hidden(state.bl_hidden, cur_label)
        return handle.get_label() not in state.bl_hidden

    legend_handles = list(lines.values())
    if not state.show_current_bl:
        legend_handles = [h for h in legend_handles if h is not cur_line]
    if legend_handles:
        legend = ax.legend(
            handles=legend_handles, fontsize=8.5, loc="upper right",
            handlelength=3.0, handletextpad=0.65, borderpad=0.2,
            labelspacing=0.5, borderaxespad=0.7, frameon=False,
            handler_map={Line2D: _CheckboxLegendHandler(
                _bl_checked, color=theme["axis"])}
        )
        _style_plot_legend(legend, theme, theme["bl"], state.show_current_bl)
        _hide_legend_checkboxes(legend)
    return fig


# --------------------------------------------------------------------------- #
# 单曲线与全局动力学拟合组合图（Topic 5.1.2：纯 Agg 离屏渲染，复用 4 套样式）
# --------------------------------------------------------------------------- #
def _fmt_metric(value, fmt=".4g"):
    try:
        num = float(value)
    except (TypeError, ValueError):
        return "--"
    if not np.isfinite(num):
        return "--"
    return format(num, fmt)


def _style_fit_legend(legend, spec):
    if legend is None:
        return
    frame = legend.get_frame()
    frame.set_facecolor(spec["legend_bg"])
    frame.set_edgecolor(spec["legend_edge"])
    try:
        frame.set_alpha(0.92)
    except Exception:  # noqa: BLE001
        pass
    for text in legend.get_texts():
        text.set_color(spec["text"])


def _apply_fit_grid(ax, spec):
    if spec.get("grid"):
        ax.grid(True, which="major", color=spec["grid_color"],
                alpha=0.75, lw=0.6)
    else:
        ax.grid(False)


def render_kinetics_fit(record, *, plot_theme="Original Modern", theme="light",
                        lang="EN", log_time=False):
    """Render publication-quality single-curve kinetics fit + residual composite."""
    if not isinstance(record, dict):
        raise ValueError("Kinetics fit record dict is required.")
    lang_code = "ZH" if str(lang or "EN").strip().upper() == "ZH" else "EN"
    stub = types.SimpleNamespace(
        plot_theme=plot_theme or "Original Modern",
        theme=str(theme or "light").lower(),
    )
    spec = _plot_theme_spec(stub)
    fig = Figure(figsize=(6.8, 5.2), dpi=FIG_DPI)
    FigureCanvasAgg(fig)
    fig.set_facecolor(spec["figure_bg"])
    gs = fig.add_gridspec(2, 1, height_ratios=[3, 1], hspace=0.08)
    ax_top = fig.add_subplot(gs[0])
    ax_res = fig.add_subplot(gs[1], sharex=ax_top)

    source = record.get("source") or {}
    inp = record.get("input") or {}
    res = record.get("result") or {}
    settings = record.get("settings") or {}
    unit = str(source.get("signal_unit") or "mOD")
    curve_label = str(source.get("label") or "")

    times = np.asarray(inp.get("times", []), dtype=float).ravel()
    values = np.asarray(inp.get("values", []), dtype=float).ravel()
    predicted = np.asarray(res.get("predicted", []), dtype=float).ravel()
    residuals = np.asarray(res.get("residuals", []), dtype=float).ravel()
    raw_mask = res.get("mask")
    mask = (np.asarray(raw_mask, dtype=bool).ravel()
            if raw_mask is not None else np.isfinite(values))
    raw_comps = res.get("components")
    components = (
        [np.asarray(c, dtype=float).ravel() for c in raw_comps]
        if raw_comps is not None else []
    )

    order = np.argsort(times, kind="stable") if times.size else np.array([], dtype=int)
    t_s = times[order] if order.size else times
    v_s = values[order] if values.size == times.size else values
    p_s = predicted[order] if predicted.size == times.size else predicted
    r_s = residuals[order] if residuals.size == times.size else residuals
    m_s = mask[order] if mask.size == times.size else np.ones_like(t_s, dtype=bool)

    valid_x = ((np.isfinite(t_s) & (t_s > 0)) if log_time else np.isfinite(t_s))
    if np.any(valid_x):
        if v_s.size == t_s.size:
            obs_m = valid_x & np.isfinite(v_s)
            if np.any(obs_m):
                ax_top.plot(t_s[obs_m], v_s[obs_m], color=spec["axis"],
                            alpha=0.4, lw=1.0, ls=":",
                            label=ui_text(lang_code, "fit_fig_observed"))
            inc_m = valid_x & m_s & np.isfinite(v_s)
            if np.any(inc_m):
                ax_top.scatter(t_s[inc_m], v_s[inc_m], s=14,
                               color=spec["palette"][0], alpha=0.8, zorder=3,
                               label=ui_text(lang_code, "fit_fig_included"))

        taus = [p.get("value") for p in (res.get("parameters") or ())
                if str(p.get("name", "")).startswith("tau")]
        for idx, comp in enumerate(components, 1):
            if comp.size != times.size:
                continue
            comp_s = comp[order]
            cm = valid_x & np.isfinite(comp_s)
            if not np.any(cm):
                continue
            tau_str = _fmt_metric(taus[idx - 1]) if idx - 1 < len(taus) else "--"
            ax_top.plot(
                t_s[cm], comp_s[cm], ls="--", lw=1.25, alpha=0.85,
                color=spec["palette"][idx % len(spec["palette"])],
                label=ui_text(lang_code, "fit_fig_component").format(
                    n=idx, tau=tau_str),
            )

        if p_s.size == t_s.size:
            fit_m = valid_x & np.isfinite(p_s)
            if np.any(fit_m):
                ax_top.plot(t_s[fit_m], p_s[fit_m], color=spec["marker"],
                            lw=2.0, zorder=5,
                            label=ui_text(lang_code, "fit_fig_fit"))

        ax_res.axhline(0.0, color=spec["axis"], lw=0.9, ls="--", alpha=0.8)
        if r_s.size == t_s.size:
            res_m = valid_x & m_s & np.isfinite(r_s)
            if np.any(res_m):
                ax_res.scatter(t_s[res_m], r_s[res_m], s=12, color=spec["tr"],
                               alpha=0.85, zorder=3,
                               label=ui_text(lang_code, "fit_fig_residual"))

    if log_time and np.any(valid_x):
        ax_top.set_xscale("log")
        ax_res.set_xscale("log")
    else:
        ax_res.xaxis.set_minor_locator(AutoMinorLocator(2))
        ax_top.yaxis.set_minor_locator(AutoMinorLocator(2))
        ax_res.yaxis.set_minor_locator(AutoMinorLocator(2))

    taus_text = ", ".join(
        f"τ{idx}={_fmt_metric(p.get('value'))} ps"
        for idx, p in enumerate(
            [row for row in (res.get("parameters") or ())
             if str(row.get("name", "")).startswith("tau")], 1)
    )
    stats_parts = [
        f"RMSE={_fmt_metric(res.get('rmse'))} {unit}",
        f"AIC={_fmt_metric(res.get('aic'), '.1f')}",
        f"BIC={_fmt_metric(res.get('bic'), '.1f')}",
    ]
    n_comp = settings.get("components") or len(components) or 1
    model_tag = f"{n_comp}×exp"
    if settings.get("irf"):
        model_tag += " + IRF"
    if settings.get("background"):
        model_tag += " + C"
    title_top = f"{curve_label} · {model_tag}" if curve_label else model_tag
    subtitle = "  |  ".join(part for part in (taus_text, " · ".join(stats_parts)) if part)
    ax_top.set_title(f"{title_top}\n{subtitle}", fontsize=9.5,
                     color=spec["text"], pad=8)

    y_symbol = str(source.get("y_symbol") or "").strip()
    if y_symbol:
        top_ylabel = f"{y_symbol} ({unit})" if unit else y_symbol
    elif unit in ("mOD", "ΔA", "OD", "a.u."):
        top_ylabel = f"ΔA ({unit})"
    else:
        top_ylabel = unit or "y"
    ax_top.set_ylabel(top_ylabel)
    ax_res.set_ylabel(ui_text(lang_code, "fit_fig_residual"))
    ax_res.set_xlabel(ui_text(lang_code, "fit_fig_time_ps"))
    _style_axes(ax_top, spec)
    _style_axes(ax_res, spec)
    _apply_fit_grid(ax_top, spec)
    _apply_fit_grid(ax_res, spec)
    ax_top.tick_params(labelbottom=False)
    handles, _labels = ax_top.get_legend_handles_labels()
    if handles:
        _style_fit_legend(
            ax_top.legend(fontsize=8.0, loc="best", frameon=True), spec)
    fig.subplots_adjust(left=0.12, right=0.96, top=0.88, bottom=0.11)
    return fig


def render_global_kinetics_fit(record, *, wavelength_index=None,
                               plot_theme="Original Modern", theme="light",
                               lang="EN", spectrum_mode="dads"):
    """Render composite global-fit figure: DADS/EADS/c(t) + trace + residuals."""
    if not isinstance(record, dict):
        raise ValueError("Global kinetics fit record dict is required.")
    mode = str(spectrum_mode or "dads").strip().lower()
    if mode not in ("dads", "eads", "concentrations"):
        mode = "dads"
    lang_code = "ZH" if str(lang or "EN").strip().upper() == "ZH" else "EN"
    stub = types.SimpleNamespace(
        plot_theme=plot_theme or "Original Modern",
        theme=str(theme or "light").lower(),
    )
    spec = _plot_theme_spec(stub)
    source = record.get("source") or {}
    inp = record.get("input") or {}
    res = record.get("result") or {}
    settings = record.get("settings") or {}
    unit = str(source.get("signal_unit") or "mOD")
    src_label = str(source.get("label") or "")

    times = np.asarray(inp.get("times", []), dtype=float).ravel()
    wavelengths = np.asarray(inp.get("wavelengths", []), dtype=float).ravel()
    values = np.asarray(inp.get("values", []), dtype=float)
    predicted = np.asarray(res.get("predicted", []), dtype=float)
    residuals = np.asarray(res.get("residuals", []), dtype=float)
    raw_mask = res.get("mask")
    mask = (np.asarray(raw_mask, dtype=bool)
            if raw_mask is not None else np.isfinite(values))

    n_wl = wavelengths.size
    if n_wl == 0 or times.size == 0:
        raise ValueError("Global kinetics fit record contains empty axes.")

    seq = None
    if mode in ("eads", "concentrations"):
        from ..core.global_kinetics import compute_sequential_view

        seq = compute_sequential_view(times, res, settings)
        if not seq["available"]:
            raise ValueError(seq["reason"] or "Sequential EADS view is unavailable.")

    if wavelength_index is not None and 0 <= int(wavelength_index) < n_wl:
        wl_row = int(wavelength_index)
    else:
        fitted_rows = np.flatnonzero(mask.any(axis=1)) if mask.ndim == 2 else np.array([], dtype=int)
        wl_row = int(fitted_rows[fitted_rows.size // 2]) if fitted_rows.size else n_wl // 2

    fig = Figure(figsize=(7.4, 6.8), dpi=FIG_DPI)
    FigureCanvasAgg(fig)
    fig.set_facecolor(spec["figure_bg"])
    outer = fig.add_gridspec(2, 1, height_ratios=[1.05, 1.55], hspace=0.34)
    ax_dads = fig.add_subplot(outer[0])
    inner = outer[1].subgridspec(2, 1, height_ratios=[2.4, 1.0], hspace=0.08)
    ax_trace = fig.add_subplot(inner[0])
    ax_res = fig.add_subplot(inner[1], sharex=ax_trace)

    # Panel A: DADS / EADS / sequential concentrations c(t)
    wl_order = np.argsort(wavelengths, kind="stable")
    wl_s = wavelengths[wl_order]
    valid_wl = np.isfinite(wl_s)
    t_order = np.argsort(times, kind="stable")
    t_s = times[t_order]
    taus = [p.get("value") for p in (res.get("parameters") or ())
            if str(p.get("name", "")).startswith("tau")]
    ax_dads.axhline(0.0, color=spec["axis"], lw=0.8, ls=":", alpha=0.7)
    raw_dads = res.get("dads")
    dads_list = (
        [np.asarray(dad, dtype=float).ravel() for dad in raw_dads]
        if raw_dads is not None else []
    )

    if mode == "concentrations":
        conc = np.asarray(seq["concentrations"], dtype=float)
        valid_t = np.isfinite(t_s)
        n_species = len(taus)
        for idx in range(min(n_species, conc.shape[0])):
            c_s = conc[idx, t_order]
            if not np.any(valid_t & np.isfinite(c_s)):
                continue
            tau_str = _fmt_metric(taus[idx])
            color = spec["palette"][idx % len(spec["palette"])]
            ax_dads.plot(t_s[valid_t], c_s[valid_t], color=color, lw=1.8,
                         label=f"S{idx + 1} (τ{idx + 1} = {tau_str} ps)")
        ax_dads.set_title(ui_text(lang_code, "global_mode_conc"),
                          fontsize=10.0, color=spec["text"], pad=5)
        ax_dads.set_xlabel(ui_text(lang_code, "fit_fig_time_ps"))
        ax_dads.set_ylabel(ui_text(lang_code, "fit_fig_population"))
    else:
        spectra_source = seq["eads"] if mode == "eads" else dads_list
        spectra_list = ([np.asarray(s, dtype=float).ravel() for s in spectra_source]
                        if spectra_source is not None else [])
        prefix = "EADS" if mode == "eads" else "DADS"
        for idx, spec_arr in enumerate(spectra_list, 1):
            if spec_arr.size != n_wl:
                continue
            spec_s = spec_arr[wl_order]
            if not np.any(valid_wl & np.isfinite(spec_s)):
                continue
            tau_str = _fmt_metric(taus[idx - 1]) if idx - 1 < len(taus) else "--"
            color = spec["palette"][(idx - 1) % len(spec["palette"])]
            ax_dads.plot(wl_s[valid_wl], spec_s[valid_wl], color=color, lw=1.8,
                         marker="o", markersize=3.0,
                         label=f"{prefix} τ{idx} = {tau_str} ps")
        bg_spec = seq["constant_offset"] if mode == "eads" else res.get("background_spectrum")
        bg_key = "fit_fig_background"
        if bg_spec is not None:
            bg_arr = np.asarray(bg_spec, dtype=float).ravel()
            if bg_arr.size == n_wl:
                bg_s = bg_arr[wl_order]
                if np.any(valid_wl & np.isfinite(bg_s)):
                    ax_dads.plot(wl_s[valid_wl], bg_s[valid_wl], color=spec["axis"],
                                 lw=1.3, ls="--",
                                 label=ui_text(lang_code, bg_key))
        panel_title = (ui_text(lang_code, "global_mode_eads")
                       if mode == "eads" else "DADS")
        ax_dads.set_title(panel_title, fontsize=10.0, color=spec["text"], pad=5)
        ax_dads.set_xlabel(ui_text(lang_code, "fit_fig_wavelength_nm"))
        ax_dads.set_ylabel(f"{prefix} ({unit})")

    # Panel B & C: representative wavelength trace + shared-X residuals
    row_obs = np.asarray(values[wl_row], dtype=float)[t_order]
    row_pred = np.asarray(predicted[wl_row], dtype=float)[t_order]
    row_res = np.asarray(residuals[wl_row], dtype=float)[t_order]
    row_mask = np.asarray(mask[wl_row], dtype=bool)[t_order]

    valid_obs = np.isfinite(t_s) & np.isfinite(row_obs)
    if np.any(valid_obs):
        ax_trace.plot(t_s[valid_obs], row_obs[valid_obs], color=spec["axis"],
                      alpha=0.4, lw=1.0, ls=":",
                      label=ui_text(lang_code, "fit_fig_observed"))
    valid_inc = valid_obs & row_mask
    if np.any(valid_inc):
        ax_trace.scatter(t_s[valid_inc], row_obs[valid_inc], s=14,
                         color=spec["palette"][0], alpha=0.8, zorder=3,
                         label=ui_text(lang_code, "fit_fig_included"))
    valid_pred = np.isfinite(t_s) & np.isfinite(row_pred)
    if np.any(valid_pred):
        ax_trace.plot(t_s[valid_pred], row_pred[valid_pred],
                      color=spec["marker"], lw=2.0, zorder=5,
                      label=ui_text(lang_code, "fit_fig_fit"))

    ax_res.axhline(0.0, color=spec["axis"], lw=0.9, ls="--", alpha=0.8)
    valid_res = np.isfinite(t_s) & row_mask & np.isfinite(row_res)
    if np.any(valid_res):
        ax_res.scatter(t_s[valid_res], row_res[valid_res], s=12,
                         color=spec["tr"], alpha=0.85, zorder=3)

    ax_trace.set_title(
        ui_text(lang_code, "fit_fig_rep_trace").format(wl=f"{wavelengths[wl_row]:.1f}"),
        fontsize=9.5, color=spec["text"], pad=5)
    ax_trace.set_ylabel(f"ΔA ({unit})")
    ax_res.set_ylabel(ui_text(lang_code, "fit_fig_residual"))
    ax_res.set_xlabel(ui_text(lang_code, "fit_fig_time_ps"))

    for axis in (ax_dads, ax_trace, ax_res):
        _style_axes(axis, spec)
        _apply_fit_grid(axis, spec)
        axis.yaxis.set_minor_locator(AutoMinorLocator(2))
    ax_dads.xaxis.set_minor_locator(AutoMinorLocator(2))
    ax_res.xaxis.set_minor_locator(AutoMinorLocator(2))
    ax_trace.tick_params(labelbottom=False)

    for axis in (ax_dads, ax_trace):
        handles, _ = axis.get_legend_handles_labels()
        if handles:
            _style_fit_legend(axis.legend(fontsize=8.0, loc="best", frameon=True), spec)

    n_comp = settings.get("components") or len(dads_list) or 1
    taus_summary = ", ".join(
        f"τ{idx}={_fmt_metric(tau)} ps" for idx, tau in enumerate(taus, 1)
    )
    stats_line = (
        f"RMSE={_fmt_metric(res.get('rmse'))} {unit} · "
        f"AIC={_fmt_metric(res.get('aic'), '.1f')} · "
        f"BIC={_fmt_metric(res.get('bic'), '.1f')}"
    )
    header = f"{src_label} · Global {n_comp}×exp" if src_label else f"Global {n_comp}×exp"
    sub = "  |  ".join(part for part in (taus_summary, stats_line) if part)
    fig.suptitle(f"{header}\n{sub}", fontsize=10.0, color=spec["text"], y=0.98)
    fig.subplots_adjust(left=0.11, right=0.96, top=0.88, bottom=0.08)
    return fig


def render_peak_tracking(
    result,
    *,
    wl_unit="nm",
    fwhm_unit="nm",
    time_scale="linear",
    linlog_threshold_ps=1.0,
    plot_theme="Original Modern",
    theme="light",
    lang="EN",
    cmap="RdBu_r",
    unit_scale=1000.0,
    signal_unit="mOD",
    title="",
):
    """Render composite dynamic peak & FWHM tracking figure (heatmap + peak + FWHM)."""
    if not isinstance(result, dict):
        raise ValueError("Peak tracking result dict is required.")
    lang_code = "ZH" if str(lang or "EN").strip().upper() == "ZH" else "EN"
    stub = types.SimpleNamespace(
        plot_theme=plot_theme or "Original Modern",
        theme=str(theme or "light").lower(),
        cmap_name=cmap or "RdBu_r",
    )
    spec = _plot_theme_spec(stub)
    palette = _palette(stub)

    scale = normalize_time_scale(time_scale, default="linear")
    t_lin = sanitize_linlog_threshold(linlog_threshold_ps, 1.0)
    wl_u = "eV" if str(wl_unit or "nm").strip().lower() == "ev" else "nm"
    fw_u = "meV" if str(fwhm_unit or "nm").strip().lower() == "mev" else "nm"

    times = np.asarray(result.get("times", []), dtype=float).ravel()
    wl = np.asarray(result.get("wavelengths", []), dtype=float).ravel()
    band_data = result.get("band_data")
    nan_t = np.full(times.shape, np.nan, dtype=float)
    peak_wl = np.asarray(result.get("peak_wl", nan_t), dtype=float).ravel()
    peak_ev = np.asarray(result.get("peak_ev", nan_t), dtype=float).ravel()
    fwhm_nm = np.asarray(result.get("fwhm_nm", nan_t), dtype=float).ravel()
    fwhm_mev = np.asarray(result.get("fwhm_mev", nan_t), dtype=float).ravel()

    t_order = np.argsort(times, kind="stable") if times.size else np.array([], dtype=int)
    t_s = times[t_order] if t_order.size else times
    valid_t = ((np.isfinite(t_s) & (t_s > 0.0)) if scale == "log" else np.isfinite(t_s))

    fig = Figure(figsize=(7.2, 7.6), dpi=FIG_DPI)
    FigureCanvasAgg(fig)
    fig.set_facecolor(spec["figure_bg"])
    gs = fig.add_gridspec(3, 1, height_ratios=[1.25, 1.0, 1.0], hspace=0.34)
    ax_heat = fig.add_subplot(gs[0])
    ax_peak = fig.add_subplot(gs[1])
    ax_fwhm = fig.add_subplot(gs[2], sharex=ax_peak)

    # Top: local heatmap + overlaid λ_peak(t) trajectory
    pm = None
    if band_data is not None and wl.size > 0 and t_s.size > 0:
        bd = np.asarray(band_data, dtype=float)
        if bd.shape == (wl.size, times.size):
            wl_order = np.argsort(wl, kind="stable")
            wl_s = wl[wl_order]
            z = bd[np.ix_(wl_order, t_order)].T * float(unit_scale)
            hm_mask = valid_t if scale == "log" else (valid_t if np.any(valid_t) else np.isfinite(t_s))
            t_hm = t_s[hm_mask]
            z_hm = z[hm_mask, :]
            if t_hm.size > 0 and wl_s.size > 0:
                cm = _get_cmap(stub)
                z_masked = ma.masked_invalid(z_hm)
                (lo, hi), vcenter = resolve_color_levels(
                    z_hm, None, None, center_zero=True
                )
                pm_kwargs = {"cmap": cm}
                if vcenter is not None:
                    pm_kwargs["norm"] = TwoSlopeNorm(vmin=lo, vcenter=vcenter, vmax=hi)
                else:
                    pm_kwargs["vmin"] = lo
                    pm_kwargs["vmax"] = hi
                if scale == "log":
                    x_edges = nearest_edges(wl_s)
                    y_edges = np.power(10.0, nearest_edges(np.log10(t_hm)))
                    pm = ax_heat.pcolormesh(
                        x_edges, y_edges, z_masked, shading="flat", **pm_kwargs
                    )
                else:
                    pm = ax_heat.pcolormesh(
                        wl_s, t_hm, z_masked, shading="auto", **pm_kwargs
                    )

    p_wl_s = peak_wl[t_order] if peak_wl.size == times.size else peak_wl
    traj_mask = valid_t & np.isfinite(p_wl_s) if p_wl_s.size == t_s.size else np.zeros(0, dtype=bool)
    if np.any(traj_mask):
        ax_heat.plot(
            p_wl_s[valid_t], t_s[valid_t],
            color=spec["marker"], lw=1.8, marker="o", markersize=2.8, zorder=5,
            label=ui_text(lang_code, "peak_track_traj_legend"),
        )

    _style_axes(ax_heat, spec)
    ax_heat.set_xlabel(ui_text(lang_code, "fit_fig_wavelength_nm"))
    ax_heat.set_ylabel(ui_text(lang_code, "fit_fig_time_ps"))
    ax_heat.set_title(
        ui_text(lang_code, "peak_track_fig_heat_title"),
        fontsize=9.5, color=spec["text"], pad=5,
    )
    if scale == "log" and np.any(valid_t):
        ax_heat.set_yscale("log")
    elif scale == "linlog" and np.any(valid_t):
        _apply_linlog_axis(ax_heat, "y", t_lin, spec)
    else:
        ax_heat.set_yscale("linear")
        ax_heat.yaxis.set_minor_locator(AutoMinorLocator(2))
    ax_heat.xaxis.set_minor_locator(AutoMinorLocator(2))
    handles_h, _ = ax_heat.get_legend_handles_labels()
    if handles_h:
        _style_fit_legend(ax_heat.legend(fontsize=8.0, loc="best", frameon=True), spec)

    # Middle: Peak position vs time
    y_pk = (peak_ev[t_order] if wl_u == "eV" else peak_wl[t_order]) if times.size else np.array([])
    pk_mask = valid_t & np.isfinite(y_pk) if y_pk.size == t_s.size else np.zeros(0, dtype=bool)
    if np.any(pk_mask):
        ax_peak.plot(
            t_s[valid_t], y_pk[valid_t],
            color=spec["tr"], lw=1.8, marker="o", markersize=3.2,
        )
    _style_axes(ax_peak, spec)
    _apply_fit_grid(ax_peak, spec)
    ax_peak.set_ylabel(
        ui_text(lang_code, "peak_track_ev_label" if wl_u == "eV" else "peak_track_wl_label")
    )
    ax_peak.set_title(
        ui_text(lang_code, "peak_track_fig_pos_title"),
        fontsize=9.5, color=spec["text"], pad=4,
    )

    # Bottom: FWHM vs time
    y_fw = (fwhm_mev[t_order] if fw_u == "meV" else fwhm_nm[t_order]) if times.size else np.array([])
    fw_mask = valid_t & np.isfinite(y_fw) if y_fw.size == t_s.size else np.zeros(0, dtype=bool)
    if np.any(fw_mask):
        ax_fwhm.plot(
            t_s[valid_t], y_fw[valid_t],
            color=spec["bl"], lw=1.8, marker="o", markersize=3.2,
        )
    _style_axes(ax_fwhm, spec)
    _apply_fit_grid(ax_fwhm, spec)
    ax_fwhm.set_ylabel(
        ui_text(lang_code, "peak_track_fwhm_mev_label" if fw_u == "meV" else "peak_track_fwhm_nm_label")
    )
    ax_fwhm.set_xlabel(ui_text(lang_code, "fit_fig_time_ps"))
    ax_fwhm.set_title(
        ui_text(lang_code, "peak_track_fig_fwhm_title"),
        fontsize=9.5, color=spec["text"], pad=4,
    )

    if scale == "log" and np.any(valid_t):
        ax_peak.set_xscale("log")
        ax_fwhm.set_xscale("log")
    elif scale == "linlog" and np.any(valid_t):
        _apply_linlog_axis(ax_peak, "x", t_lin, spec)
        _apply_linlog_axis(ax_fwhm, "x", t_lin, spec)
    else:
        ax_fwhm.xaxis.set_minor_locator(AutoMinorLocator(2))
    ax_peak.yaxis.set_minor_locator(AutoMinorLocator(2))
    ax_fwhm.yaxis.set_minor_locator(AutoMinorLocator(2))
    ax_peak.tick_params(labelbottom=False)

    if title:
        header = str(title)
    else:
        wl_rng = result.get("wl_range") or [0.0, 0.0]
        header = (
            f"{ui_text(lang_code, 'peak_track_title')} · "
            f"{wl_rng[0]:.1f}–{wl_rng[1]:.1f} nm · "
            f"{result.get('polarity', 'max')} · {result.get('method', 'parabolic')}"
        )
    fig.suptitle(header, fontsize=10.0, color=spec["text"], y=0.97)
    fig.subplots_adjust(left=0.11, right=0.88, top=0.90, bottom=0.07)

    if pm is not None:
        heat_pos = ax_heat.get_position()
        cax = fig.add_axes([heat_pos.x1 + 0.02, heat_pos.y0, 0.016, heat_pos.height])
        cbar = fig.colorbar(pm, cax=cax, label=str(signal_unit or "mOD"))
        cbar.outline.set_edgecolor(palette["BORDER"])
        cbar.outline.set_linewidth(0.7)
        cbar.ax.set_facecolor(spec["figure_bg"])
        cbar.ax.tick_params(colors=spec["text"], labelsize=8, length=2)
        cbar.ax.yaxis.label.set_color(spec["text"])

    return fig


# --------------------------------------------------------------------------- #
# 公共入口
# --------------------------------------------------------------------------- #
def render_all(state):
    """一次渲染三张图，返回 {"heat": Figure, "tr": Figure, "bl": Figure}。"""
    return {
        "heat": render_heat(state),
        "tr": render_tr(state),
        "bl": render_bl(state),
    }


def figure_png_bytes(fig, dpi=PLOT_PNG_DPI, **savefig_kwargs):
    """把 Figure 渲染成 PNG bytes（v1 _plot_png_bytes 的 savefig 口径）。

    默认 dpi=180 + bbox_inches="tight" + facecolor=fig.get_facecolor()，与
    v1 _plot_png_bytes 完全一致（三图导出/PPT 用）。热图另存图片用
    dpi=HEATMAP_PNG_DPI（300），同样传 bbox_inches="tight"。
    """
    options = dict(format="png", dpi=dpi, bbox_inches="tight",
                   facecolor=fig.get_facecolor())
    options.update(savefig_kwargs)
    buffer = io.BytesIO()
    fig.savefig(buffer, **options)
    return buffer.getvalue()
