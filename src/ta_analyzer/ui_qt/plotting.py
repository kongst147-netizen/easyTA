# -*- coding: utf-8 -*-
"""B2 绘图底层：纯函数 + pyqtgraph 桥（b2-plan.md §2.2）。

分三类，方便单测与复用：

1. **数值/单位纯函数**（无 Qt）：单位与波长标签、eV 刻度文本换算（v1 语义：
   数据始终是 nm）、v1 的
   full_range/robust_range/safe_axis_limits、pcolormesh(`shading="nearest"`)
   的网格边界、热图 Z 的 v1 口径；
2. **渲染缓冲**（只有 numpy）：把「非均匀网格 + NaN」的 pcolormesh 语义栅格化
   成显示像素的 RGBA 图。v1 用 matplotlib 的 Agg 路径绘制 QuadMesh，屏幕渲染
   本质也是栅格化；pyqtgraph 的 ImageItem 只能表示「均匀像素网格」，因此这里
   按当前绘图区的像素尺寸把每个 cell 的边界算准后再落成像素（见
   docs/b2-plan.md §6 风险与取舍）。

3. **pyqtgraph 桥**：主题配色、LUT→ColorMap、log/波长轴的刻度。

模块级不 import matplotlib：B1 的约束是 ui_qt 导入时不得拉起 matplotlib
（docs/b1-plan.md §6）。v3.2.4 起 make_lut() 优先读 ui_qt/_colormap_luts.py
冻结表（15 个已知色图，启动零 matplotlib）；仅未知色图才回退 import matplotlib。
"""
import math
import sys
from functools import lru_cache

import numpy as np

try:
    import pyqtgraph as pg
    from pyqtgraph.Qt import QtCore
    _AXIS_ITEM_BASE = pg.AxisItem
except Exception:       # noqa: BLE001 - allows pure-numpy imports when Qt DLLs fail
    pg = None
    QtCore = None
    _AXIS_ITEM_BASE = object

from . import theme as theme_mod

# v1 TAApp 常量（docs/b1-ui-surface.md §12「交互/绘图单位」）
UNIT_OD = 1.0
UNIT_MOD = 1000.0
DEFAULT_CROSSHAIR_WL = 510.0
DEFAULT_CROSSHAIR_T = 1.0
# v1 _apply_wl_ticks 的 h*c 常数（1239.84193）：eV 模式只格式化刻度文本，
# 底层数据与坐标范围仍是 nm（v1 语义，见 b2-plan §2.2 修订与实现报告）。
EV_NM_FACTOR = 1239.84193
LUT_SIZE = 256
# 保留曲线配色：v1 _plot_theme_spec()["palette"]（Original Modern，固定色板）
RETAINED_PALETTE = ("#1F77B4", "#FF7F0E", "#2CA02C", "#D62728", "#9467BD")


# --------------------------------------------------------------------------- #
# 单位 / 标签 / 波长刻度（v1：eV 模式只换刻度文本，数据始终是 nm）
# --------------------------------------------------------------------------- #
def signal_label(unit_scale):
    """信号单位标签：mOD=1000 → "mOD"，其余（OD/1.0）→ "ΔA"（v1 _signal_ylabel）。"""
    return "mOD" if float(unit_scale) == UNIT_MOD else "ΔA"


def wl_axis_label(wl_mode):
    """波长轴标签（v1 _wl_axis_label，固定英文、不随界面语言变化）。"""
    return "Energy (eV)" if str(wl_mode).lower() == "ev" else "Wavelength (nm)"


def wl_mode_is_ev(wl_mode):
    """波长单位是否为 eV（v1 的判断口径：wl_mode == "eV"）。"""
    return str(wl_mode).strip().lower() == "ev"


class WavelengthAxisItem(_AXIS_ITEM_BASE):
    """v1 `_apply_wl_ticks` 语义的 X 轴：

    * 轴位置/数据/范围始终是**波长 nm**；
    * eV 模式只把主刻度文本格式化为 `1239.84193 / nm`（%.3f，同 v1）；
    * 切回 nm 模式时恢复 pyqtgraph 默认刻度文本（等价 v1 的 ScalarFormatter）。

    这样 BL 图与热图的 EV 显示口径、十字线/状态栏坐标（nm）与 v1 完全一致。
    """

    def __init__(self, orientation="bottom", **kwargs):
        if pg is None:
            raise RuntimeError("pyqtgraph is required for WavelengthAxisItem")
        super().__init__(orientation=orientation, **kwargs)
        self.wl_mode = "nm"

    def set_wl_mode(self, wl_mode):
        mode = "eV" if wl_mode_is_ev(wl_mode) else "nm"
        if mode != self.wl_mode:
            self.wl_mode = mode
            self.picture = None
            self.update()

    def tickStrings(self, values, scale, spacing):
        if self.wl_mode == "eV":
            return ["%.3f" % (EV_NM_FACTOR / float(value))
                    if float(value) > 0 else "" for value in values]
        return super().tickStrings(values, scale, spacing)


# --------------------------------------------------------------------------- #
# v1 范围纯函数（ui/app.py:5969-6010 原样移植）
# --------------------------------------------------------------------------- #
def full_range(a, pad_ratio=0.08):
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


def robust_range(a, p_lo=2.0, p_hi=98.0):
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


def safe_axis_limits(candidate, fallback=(-1.0, 1.0)):
    """v1 _safe_axis_limits：有限、有序、不退化的 (lo, hi)。"""
    def as_pair(value):
        try:
            lo, hi = float(value[0]), float(value[1])
        except (TypeError, ValueError, IndexError):
            return None
        if not (math.isfinite(lo) and math.isfinite(hi)):
            return None
        return (min(lo, hi), max(lo, hi))

    chosen = as_pair(candidate) or as_pair(fallback) or (-1.0, 1.0)
    lo, hi = chosen
    if lo == hi:
        pad = max(abs(lo) * 0.05, 0.5)
        return (lo - pad, hi + pad)
    return (lo, hi)


def zoom_interval(lo, hi, anchor, steps, gamma=1.18, bounds=None, min_span=None):
    """Zoom 1D interval [lo, hi] around ``anchor`` by wheel ``steps``.

    Scale factor s = gamma ** (-steps); anchor fraction alpha is preserved
    until clamped to ``min_span`` or ``bounds``.
    """
    lo = float(lo)
    hi = float(hi)
    if lo > hi:
        lo, hi = hi, lo
    span = hi - lo
    if not (math.isfinite(lo) and math.isfinite(hi)) or span <= 0.0:
        return (lo, hi)
    steps = float(steps)
    gamma = float(gamma)
    if not (math.isfinite(steps) and math.isfinite(gamma)) or gamma <= 1.0 or steps == 0.0:
        return (lo, hi)

    if anchor is None or not math.isfinite(float(anchor)):
        u_c = 0.5 * (lo + hi)
    else:
        u_c = min(max(float(anchor), lo), hi)
    alpha = (u_c - lo) / span
    scale = gamma ** (-steps)
    new_span = span * scale

    b_pair = None
    if bounds is not None:
        try:
            b_lo, b_hi = sorted((float(bounds[0]), float(bounds[1])))
            if math.isfinite(b_lo) and math.isfinite(b_hi) and b_hi > b_lo:
                b_pair = (b_lo, b_hi)
        except (TypeError, ValueError, IndexError):
            b_pair = None

    if min_span is not None:
        try:
            ms = float(min_span)
        except (TypeError, ValueError):
            ms = 0.0
        if math.isfinite(ms) and ms > 0.0:
            if b_pair is not None:
                ms = min(ms, b_pair[1] - b_pair[0])
            if new_span < ms:
                new_span = ms

    new_lo = u_c - alpha * new_span
    new_hi = u_c + (1.0 - alpha) * new_span

    if b_pair is not None:
        b_lo, b_hi = b_pair
        b_span = b_hi - b_lo
        if new_span >= b_span:
            return (b_lo, b_hi)
        if new_lo < b_lo:
            shift = b_lo - new_lo
            new_lo += shift
            new_hi += shift
        if new_hi > b_hi:
            shift = b_hi - new_hi
            new_lo += shift
            new_hi += shift
        new_lo = max(b_lo, new_lo)
        new_hi = min(b_hi, new_hi)
    return (float(new_lo), float(new_hi))


def wheel_zoom_axes(axis_band, inside_plot, shift=False, ctrl=False):
    """Return (zoom_x, zoom_y) for wheel event position and modifiers."""
    if axis_band == "x":
        return (True, False)
    if axis_band == "y":
        return (False, True)
    if not inside_plot:
        return (False, False)
    if shift and not ctrl:
        return (True, False)
    if ctrl and not shift:
        return (False, True)
    return (True, True)


# --------------------------------------------------------------------------- #
# 热图数据与网格（v1 ui/panels/heat.py 数值口径）
# --------------------------------------------------------------------------- #
def heat_values(dataset, unit_scale, heatmap_mode):
    """返回 (Z, x_axis, y_axis, use_individual)。

    * Z 与 v1 一致：`dataset.data.T * unit_scale`（形状 n_t×n_wl，NaN 原样保留）；
    * x_axis = 波长（nm）；y_axis = 时间（ps），per-wavelength 模式下是二维
      `chirp_individual_times.T`（形状同 Z）；
    * use_individual 与 v1 redraw_heatmap 的判定完全一致。
    """
    times = np.asarray(dataset.times, dtype=float)
    wavelengths = np.asarray(dataset.wavelengths, dtype=float)
    data = np.asarray(dataset.data, dtype=float)
    ind_times = getattr(dataset, "chirp_individual_times", None)
    ind_data = getattr(dataset, "chirp_individual_data", None)
    use_individual = (heatmap_mode == "individual"
                      and ind_times is not None and ind_data is not None
                      and np.asarray(ind_times).ndim == 2
                      and np.asarray(ind_times).shape == data.shape)
    if use_individual:
        ind_times = np.asarray(ind_times, dtype=float)
        ind_data = np.asarray(ind_data, dtype=float)
        z = ind_data.T * unit_scale
        y_axis = ind_times.T
    else:
        z = data.T * unit_scale
        y_axis = times
    return z, wavelengths, y_axis, use_individual


def nearest_edges(values):
    """pcolormesh(`shading="nearest"`) 的 1D 边界：中心→中点，首尾外扩半个间隔。"""
    v = np.asarray(values, dtype=float)
    edges = np.empty(v.size + 1, dtype=float)
    if v.size == 0:
        return edges
    if v.size == 1:
        edges[0] = v[0] - 0.5
        edges[1] = v[0] + 0.5
        return edges
    edges[0] = v[0] - (v[1] - v[0]) / 2.0
    edges[-1] = v[-1] + (v[-1] - v[-2]) / 2.0
    edges[1:-1] = (v[:-1] + v[1:]) / 2.0
    return edges


def _interp_corners(values):
    """matplotlib pcolormesh(shading="nearest") 的 _interp_grid（沿 axis=1）。

    Cell centers -> cell corners: 相邻中心取中点，首尾各外扩半个间隔。
    长度 1 的轴按 matplotlib 的做法重复一份（退化网格）。
    """
    v = np.asarray(values, dtype=float)
    if v.shape[1] > 1:
        delta = np.diff(v, axis=1) * 0.5
        return np.hstack((v[:, [0]] - delta[:, [0]],
                          v[:, :-1] + delta,
                          v[:, [-1]] + delta[:, [-1]]))
    return np.hstack((v, v))


def heat_edges(x_axis, y_axis, use_individual):
    """热图 cell 边界（与 v1 pcolormesh(shading="auto") 的角点逐值一致）。

    返回 (x_edges, y_edges)：x_edges 恒为 1D；y_edges 在 common 模式是 1D，
    在 per-wavelength 模式是 (n_t+1, n_wl+1) 的二维角点网格。
    v1 对 2D 坐标调用 pcolormesh(X2d, Y2d, Z) 时 matplotlib 走 nearest 分支：
    先按行取中点（每列自己的时间轴），再在列方向取相邻列角点的中点，
    边界同样外扩半个间隔。因此每个 cell 是四边形而非独立矩形。
    """
    x_edges = nearest_edges(x_axis)
    if not use_individual:
        return x_edges, nearest_edges(y_axis)
    y2 = np.asarray(y_axis, dtype=float)               # (n_t, n_wl)
    row_edges = _interp_corners(y2.T).T                # (n_t+1, n_wl)
    corners = _interp_corners(row_edges)               # (n_t+1, n_wl+1)
    return x_edges, corners


_MAX_SAFE_EXP = 709.0


def is_log_scale(time_scale):
    """`time_scale` 既可能是 "log"/"linear"/"linlog" 字符串，也可能是布尔 log 标志。"""
    return time_scale is True or str(time_scale).strip().lower() == "log"


def is_linlog_scale(time_scale):
    """Return True when ``time_scale`` selects the piecewise Lin-Log scale."""
    if isinstance(time_scale, bool) or time_scale is None:
        return False
    return str(time_scale).strip().lower() in ("linlog", "lin-log", "lin_log")


def normalize_time_scale(time_scale, default="linear"):
    """Normalize a time-axis scale specification to 'linear', 'log', or 'linlog'."""
    if time_scale is True:
        return "log"
    if time_scale is False:
        return "linear"
    if time_scale is not None:
        text = str(time_scale).strip().lower()
        if text == "log":
            return "log"
        if text in ("linlog", "lin-log", "lin_log"):
            return "linlog"
        if text in ("linear", "lin"):
            return "linear"
    if default in ("linear", "log", "linlog"):
        return default
    return "linear"


def sanitize_linlog_threshold(value, default=1.0):
    """Return a finite strictly positive Lin-Log threshold in ps."""
    try:
        fallback = float(default)
    except (TypeError, ValueError):
        fallback = 1.0
    if not math.isfinite(fallback) or fallback <= 0.0:
        fallback = 1.0
    if value is None or isinstance(value, bool):
        return fallback
    try:
        num = float(value)
    except (TypeError, ValueError):
        return fallback
    if not math.isfinite(num) or num <= 0.0:
        return fallback
    return num


def linlog_forward(values, threshold_ps=1.0):
    """Map physical times t (ps) to C1-continuous piecewise Lin-Log coords u.

    u = t / t_lin for t <= t_lin; u = 1 + ln(t / t_lin) for t > t_lin.
    """
    t_lin = sanitize_linlog_threshold(threshold_ps, 1.0)
    arr = np.asarray(values, dtype=float)
    out = np.full(arr.shape, np.nan, dtype=float)
    pos_inf = np.isposinf(arr)
    neg_inf = np.isneginf(arr)
    if np.any(pos_inf):
        out[pos_inf] = np.inf
    if np.any(neg_inf):
        out[neg_inf] = -np.inf
    finite = np.isfinite(arr)
    if np.any(finite):
        vals = arr[finite]
        lin_mask = vals <= t_lin
        res = np.empty_like(vals, dtype=float)
        res[lin_mask] = vals[lin_mask] / t_lin
        if np.any(~lin_mask):
            res[~lin_mask] = 1.0 + np.log(vals[~lin_mask]) - math.log(t_lin)
        out[finite] = res
    return out


def linlog_inverse(values, threshold_ps=1.0):
    """Map piecewise Lin-Log coordinates u back to physical times t (ps).

    t = u * t_lin for u <= 1; t = t_lin * exp(u - 1) for u > 1.
    """
    t_lin = sanitize_linlog_threshold(threshold_ps, 1.0)
    arr = np.asarray(values, dtype=float)
    out = np.full(arr.shape, np.nan, dtype=float)
    pos_inf = np.isposinf(arr)
    neg_inf = np.isneginf(arr)
    if np.any(pos_inf):
        out[pos_inf] = np.inf
    if np.any(neg_inf):
        out[neg_inf] = -np.inf
    finite = np.isfinite(arr)
    if np.any(finite):
        vals = arr[finite]
        lin_mask = vals <= 1.0
        res = np.empty_like(vals, dtype=float)
        with np.errstate(over="ignore", invalid="ignore"):
            res[lin_mask] = vals[lin_mask] * t_lin
            if np.any(~lin_mask):
                log_tlin = math.log(t_lin)
                ln_max = math.log(sys.float_info.max)
                max_log = ln_max - log_tlin
                tol = 1e-11 * max(1.0, abs(max_log))
                exponents = vals[~lin_mask] - 1.0
                in_range = exponents <= max_log + tol
                safe_exp = np.full(exponents.shape, np.inf, dtype=float)
                if np.any(in_range):
                    log_res = exponents[in_range] + log_tlin
                    computed = np.exp(np.minimum(log_res, ln_max))
                    computed = np.where(
                        np.isfinite(computed), computed, sys.float_info.max
                    )
                    safe_exp[in_range] = computed
                res[~lin_mask] = safe_exp
        out[finite] = res
    return out


def default_linlog_threshold(times):
    """Return a clean positive default t_lin strictly inside (0, t_max)."""
    arr = np.asarray(times, dtype=float)
    pos = arr[np.isfinite(arr) & (arr > 0.0)]
    if pos.size == 0:
        return 1.0
    t_max = float(np.max(pos))
    if not math.isfinite(t_max) or t_max <= 0.0:
        return 1.0
    if t_max >= 10.0:
        return 1.0
    target = 0.1 * t_max
    if target > 0.0:
        exp = int(math.floor(math.log10(target)))
        if exp >= -307:
            for mult in (5, 2, 1):
                cand = float(f"{mult}e{exp}")
                if 0.0 < cand <= target * (1.0 + 1e-9) and cand < t_max:
                    return cand
            cand = float(f"5e{exp - 1}")
            if 0.0 < cand < t_max:
                return cand
    if 0.0 < target < t_max:
        return float(target)
    half = 0.5 * t_max
    return float(half) if 0.0 < half < t_max else float(t_max)


def linlog_threshold_bounds(times):
    """Return (t_min_bound, t_max_bound) for dragging the Lin-Log threshold."""
    arr = np.asarray(times, dtype=float)
    pos = arr[np.isfinite(arr) & (arr > 0.0)]
    if pos.size == 0:
        return (1e-3, 1.0)
    t_max = float(np.max(pos))
    t_min_pos = float(np.min(pos))
    t_max_bound = 0.9 * t_max
    if not math.isfinite(t_max_bound) or t_max_bound <= 0.0:
        return (1e-3, 1.0)
    floor = max(sys.float_info.min, 1e-12 * t_max_bound)
    t_min_bound = max(floor, min(0.1 * t_min_pos, 0.01 * t_max, 0.1))
    if t_min_bound >= t_max_bound:
        t_min_bound = max(sys.float_info.min, 0.1 * t_max_bound)
    return (float(t_min_bound), float(t_max_bound))


def transform_heat_y(y_edges, time_scale, linlog_threshold_ps=1.0):
    """Map heatmap time cell edges to plot coordinates ('linear', 'log', or 'linlog')."""
    edges = np.asarray(y_edges, dtype=float)
    scale = normalize_time_scale(time_scale)
    if scale == "linlog":
        return linlog_forward(edges, linlog_threshold_ps)
    if scale != "log":
        return edges.copy()
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(edges > 0, np.log10(edges), np.nan)


def transform_time_axes(times, time_scale, linlog_threshold_ps=1.0):
    """Map TR time coordinates to plot coordinates ('linear', 'log', or 'linlog')."""
    arr = np.asarray(times, dtype=float)
    scale = normalize_time_scale(time_scale)
    if scale == "linlog":
        return linlog_forward(arr, linlog_threshold_ps)
    if scale != "log":
        return arr.copy()
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(arr > 0, np.log10(arr), np.nan)


# --------------------------------------------------------------------------- #
# 栅格化：非均匀网格 + NaN → 像素 RGBA（pcolormesh 语义，Agg 同款路径）
# --------------------------------------------------------------------------- #
def cell_lut_indices(z, levels, n_lut=LUT_SIZE, vcenter=None):
    """把 Z 映射到 LUT 下标；非有限值记为 -1（显示时透明，同 v1 masked_invalid）。"""
    z = np.asarray(z, dtype=float)
    lo, hi = float(levels[0]), float(levels[1])
    indices = np.full(z.shape, -1, dtype=np.int32)
    finite = np.isfinite(z)
    if vcenter is not None:
        vc = float(vcenter)
        if (math.isfinite(lo) and math.isfinite(hi) and math.isfinite(vc)
                and lo < vc < hi):
            zf = z[finite]
            # Exact match to matplotlib.colors.TwoSlopeNorm.__call__ (np.interp)
            # and Colormap.__call__ bin quantization (floor(u * n_lut)).
            u = np.interp(zf, (lo, vc, hi), (0.0, 0.5, 1.0))
            indices[finite] = np.clip(
                np.floor(u * n_lut), 0, n_lut - 1
            ).astype(np.int32)
            return indices
    rng = hi - lo
    if not math.isfinite(rng) or rng == 0:
        rng = 1.0
    with np.errstate(invalid="ignore", over="ignore"):
        scaled = (z[finite] - lo) * ((n_lut - 1) / rng)
    indices[finite] = np.clip(np.rint(scaled), 0, n_lut - 1).astype(np.int32)
    return indices


def _finite_extent(edges):
    """Finite, non-degenerate (lo, hi) span for the drawn image rectangle."

    transform_heat_y turns non-positive times into NaN on a logarithmic axis,
    so the leading cell edges can be missing.  The image rectangle is built
    from the finite edges only (HeatPanel._compute_image_rect uses the same
    rule), therefore the pixel->cell mapping must use exactly that span too.
    """
    finite = np.asarray(edges, dtype=float)
    finite = finite[np.isfinite(finite)]
    if finite.size == 0:
        return (-1.0, 1.0)
    lo = float(np.min(finite))
    hi = float(np.max(finite))
    if hi <= lo:
        hi = lo + 1.0
    return (lo, hi)


def clip_span(span, ext_lo, ext_hi):
    """把请求的可见范围裁剪到数据范围 [ext_lo, ext_hi] 内（v3.3.2）。

    用于“按当前可见范围栅格化”：调用方传 view range，数据边界兜底；
    无交集/非法输入时回退到完整数据范围，避免空跨度导致除零或空白图。
    """
    if span is None:
        return float(ext_lo), float(ext_hi)
    try:
        lo = float(span[0])
        hi = float(span[1])
    except (TypeError, ValueError, IndexError):
        return float(ext_lo), float(ext_hi)
    if not (math.isfinite(lo) and math.isfinite(hi)):
        return float(ext_lo), float(ext_hi)
    if hi < lo:
        lo, hi = hi, lo
    lo = max(lo, float(ext_lo))
    hi = min(hi, float(ext_hi))
    if not (hi > lo):
        return float(ext_lo), float(ext_hi)
    return lo, hi


def _rows_for_edges(edges, px_h, lo, hi):
    """Map pixel centers inside the (lo, hi) image span to cell rows.

    lo/hi 是当前图像矩形的跨度（v3.3.2 起 = view ∩ 数据边界，见 clip_span），
    不再是整段数据范围；这样缩放到很窄的时间窗时，像素行数会重新分配到可见
    范围，而不是把整张全量栅格放大。

    edges is one increasing 1D edge vector that may contain leading NaN entries
    (logarithmic axis, non-positive times).  A cell is visible when its upper
    edge is finite: like matplotlib pcolormesh on a log axis, cells crossing
    zero keep their positive half and are drawn down to the image bottom; cells
    whose upper edge is still non-positive are transparent (-1).
    """
    edges = np.asarray(edges, dtype=float)
    n_y = edges.size - 1
    if n_y <= 0:
        return np.full(px_h, -1, dtype=np.int32)
    valid_edge = np.isfinite(edges)
    if not np.any(valid_edge):
        return np.full(px_h, -1, dtype=np.int32)
    centers = lo + (np.arange(px_h) + 0.5) * (hi - lo) / px_h
    # NaN edges only occur at the non-positive end of a log axis; -inf keeps
    # the search array monotonic.
    search_edges = np.where(valid_edge, edges, -np.inf)
    row = np.searchsorted(search_edges, centers, side="right") - 1
    row = np.clip(row, 0, n_y - 1)
    # 可见性看 cell 的上边界：matplotlib 对跨 0 的四边形只裁掉非正部分、
    # 仍画正半段，因此上边界有限的 cell 要一直画到图像下沿。
    cell_valid = valid_edge[1:]
    return np.where(cell_valid[row], row, -1).astype(np.int32)


def pixel_cell_maps(x_edges, y_edges, px_w, px_h,
                    x_span=None, y_span=None):
    """像素中心 → cell 下标的映射（列 map 1D；行 map 1D 或二维）。

    v3.3.2 起按可见范围栅格化：x_span/y_span 传当前视图范围（绘图坐标，
    log 轴为 log10 值），函数与数据边界求交后再铺像素。这样缩放时每个屏幕
    像素仍对应可见范围内最细的采样，而不是把“全量范围位图”放大（旧实现
    缺陷：时间范围 -5..10 ps 时可见区内只剩约 1 个栅格行）。

    返回 (col_map, row_map)：
    * col_map 形状 (px_w,)，值域 [0, n_wl)；
    * common 模式 row_map 形状 (px_h,)；per-wavelength 模式 shape (px_h, px_w)
      （每列的 cell 行边界不同）。

    NaN 边界（log 时间轴上的非正时间）不能参与跨度计算：旧实现直接用
    y_edges[0]，只要第一条边界是 NaN，整个 row_map 就会塌到最后一个 cell
    （热图显示成单行拉伸，chirp 校正后整张图全透明）。现在统一用有限边界
    的 (lo, hi) 作为图像矩形跨度，并把含 NaN 边界的 cell 标记为不可见。
    """
    x_edges = np.asarray(x_edges, dtype=float)
    y_edges = np.asarray(y_edges, dtype=float)
    n_x = x_edges.size - 1
    px_w = max(1, int(px_w))
    px_h = max(1, int(px_h))
    x_lo, x_hi = clip_span(x_span, float(x_edges[0]), float(x_edges[-1]))
    span_x = x_hi - x_lo
    if not math.isfinite(span_x) or span_x <= 0:
        span_x = 1.0
    x_centers = x_lo + (np.arange(px_w) + 0.5) * span_x / px_w
    col_map = np.clip(np.searchsorted(x_edges, x_centers, side="right") - 1,
                      0, max(0, n_x - 1))
    if y_edges.ndim == 1:
        y_lo, y_hi = clip_span(y_span, *_finite_extent(y_edges))
        return col_map, _rows_for_edges(y_edges, px_h, y_lo, y_hi)
    # per-wavelength：y_edges 是 (n_t+1, n_wl+1) 的角点网格（v1 pcolormesh
    # 语义）。每个 cell 是四边形，左右边界的 y 值随列变化，所以像素中心要
    # 先在当前 x 位置按左右两个角点线性插值，再在插值后的行边界上查找 cell。
    corners = y_edges
    n_rows = int(corners.shape[0]) - 1
    if n_rows <= 0:
        return col_map, np.full((px_h, px_w), -1, dtype=np.int32)
    lo, hi = clip_span(y_span, *_finite_extent(corners))
    centers = lo + (np.arange(px_h) + 0.5) * (hi - lo) / px_h
    left = x_edges[col_map]
    right = x_edges[col_map + 1]
    span = right - left
    frac = np.where(span > 0, (x_centers - left) / np.where(span > 0, span, 1.0),
                    0.5)
    frac = np.clip(frac, 0.0, 1.0)
    left_edges = corners[:, col_map]
    right_edges = corners[:, col_map + 1]
    interp = (left_edges * (1.0 - frac)[None, :]
              + right_edges * frac[None, :])           # (n_t+1, px_w)
    # log 轴：非正时间 -> NaN（只在序列前导），换成 -inf 保持搜索数组单调
    search_edges = np.where(np.isfinite(interp), interp, -np.inf)
    # cell 可见 = 插值后上边界有限（跨 0 的四边形按 matplotlib 语义只裁掉
    # 非正部分，正半段照画；只有上边界也非正时才整格丢弃）。
    valid = np.isfinite(interp[1:])
    rows = np.empty((px_h, px_w), dtype=np.int32)
    for column in range(px_w):
        row = np.searchsorted(search_edges[:, column], centers,
                              side="right") - 1
        rows[:, column] = np.clip(row, 0, n_rows - 1)
    valid_pixel = np.take_along_axis(valid, rows, axis=0)
    return col_map, np.where(valid_pixel, rows, -1).astype(np.int32)


def colorize_cells(cell_indices, row_map, col_map, lut):
    """把 cell 下标展开成像素 RGBA：-1 → 全透明，其余取 LUT 颜色。"""
    lut = np.asarray(lut, dtype=np.uint8)
    lut_aug = np.vstack([np.zeros((1, 4), dtype=np.uint8), lut])
    if np.asarray(row_map).ndim == 1:
        pix = cell_indices[row_map][:, col_map]
    else:
        rows = np.asarray(row_map, dtype=np.int64)
        columns = np.broadcast_to(np.asarray(col_map)[None, :], rows.shape).astype(np.int64)
        safe_rows = np.where(rows >= 0, rows, 0)
        pix = cell_indices[safe_rows, columns]
        pix = np.where(rows >= 0, pix, -1)
    return lut_aug[pix + 1]


def rasterize_heat(z, x_edges, y_edges, levels, lut, px_w, px_h,
                   x_span=None, y_span=None, vcenter=None):
    """一步到位：Z → 像素 RGBA（供 HeatPanel 首次渲染/改尺寸时使用）。"""
    cell_indices = cell_lut_indices(z, levels, vcenter=vcenter)
    col_map, row_map = pixel_cell_maps(x_edges, y_edges, px_w, px_h,
                                       x_span=x_span, y_span=y_span)
    return colorize_cells(cell_indices, row_map, col_map, lut), col_map, row_map


# --------------------------------------------------------------------------- #
# LUT / 色标
# --------------------------------------------------------------------------- #
@lru_cache(maxsize=32)
def make_lut(cmap_name):
    """colormap → (256, 4) uint8 LUT（b2-plan.md §2.2，带缓存）。

    v3.2.4 启动优化：15 个已知色图走冻结表（ui_qt/_colormap_luts.py，与
    matplotlib 3.9.4 逐字节一致），UI 启动不再 import matplotlib；未知色图
    仍按旧逻辑回退（未知/异常回落 DEFAULT_CMAP，matplotlib 不可用时给灰度 LUT）。
    """
    name = str(cmap_name or "")
    try:
        from ._colormap_luts import frozen_lut

        frozen = frozen_lut(name)
        if frozen is not None:
            return frozen
    except Exception:       # noqa: BLE001 - 冻结表异常时回退 matplotlib
        pass
    try:
        import matplotlib

        try:
            cmap = matplotlib.colormaps.get_cmap(name)
        except (ValueError, KeyError):
            cmap = matplotlib.colormaps.get_cmap(theme_mod.DEFAULT_CMAP)
    except Exception:       # matplotlib 不可用时给一张灰度 LUT，保证不崩
        ramp = np.linspace(0, 255, LUT_SIZE).astype(np.uint8)
        lut = np.empty((LUT_SIZE, 4), dtype=np.uint8)
        lut[:, 0] = lut[:, 1] = lut[:, 2] = ramp
        lut[:, 3] = 255
        return lut
    rgba = np.asarray(cmap(np.linspace(0.0, 1.0, LUT_SIZE)), dtype=float) * 255.0
    rgba = np.clip(np.rint(rgba), 0, 255).astype(np.uint8)
    rgba[:, 3] = 255
    return np.ascontiguousarray(rgba)


def _nice_step(span, target_steps=3):
    """Return a clean 1-2-5 tick spacing for a positive interval."""
    span = float(span)
    if not math.isfinite(span) or span <= 0.0:
        return 1.0
    raw = span / max(1.0, float(target_steps))
    if raw <= 0.0 or not math.isfinite(raw):
        return span
    exp = math.floor(math.log10(raw))
    base = 10.0 ** exp
    if base <= 0.0 or not math.isfinite(base):
        return span
    frac = raw / base
    for mult in (1.0, 2.0, 2.5, 5.0, 10.0):
        if frac <= mult + 1e-12:
            return mult * base
    return 10.0 * base


def _fmt_colorbar_tick(value, step=None):
    val = float(value)
    tol = 0.0 if step is None else abs(float(step)) * 1e-9
    if val == 0.0 or (tol > 0.0 and abs(val) <= tol):
        return "0"
    return "%.6g" % val


def two_slope_colorbar_ticks(lo, hi, vcenter=0.0):
    """Build PyQtGraph ``AxisItem.setTicks`` pairs for a [0, 1] two-slope bar.

    Maps ``[lo, vcenter]`` linearly onto ``[0.0, 0.5]`` and ``[vcenter, hi]``
    linearly onto ``[0.5, 1.0]`` so the full unwarped LUT stays visible even
    under extreme asymmetry (e.g. ``(-1, 10000)``), with ``vcenter`` pinned
    at ``0.5``.
    """
    lo = float(lo)
    hi = float(hi)
    vc = 0.0 if vcenter is None else float(vcenter)
    if not (math.isfinite(lo) and math.isfinite(hi) and math.isfinite(vc)
            and lo < vc < hi):
        return None
    min_gap = 0.08
    neg_span = vc - lo
    pos_span = hi - vc
    neg_step = _nice_step(neg_span, target_steps=2.5)
    pos_step = _nice_step(pos_span, target_steps=2.5)

    major = []
    # Negative half [lo, vc) -> [0.0, 0.5)
    k_start = math.ceil((lo - vc) / neg_step - 1e-9)
    neg_vals = []
    for k in range(int(k_start), 0):
        val = vc + k * neg_step
        if val < lo - 1e-9 * neg_span or val >= vc:
            continue
        u = 0.5 * (val - lo) / neg_span
        if 0.5 - u >= min_gap:
            neg_vals.append((u, val))
    if not neg_vals or neg_vals[0][0] > min_gap:
        neg_vals.insert(0, (0.0, lo))
    for u, val in neg_vals:
        major.append((float(u), _fmt_colorbar_tick(val, neg_step)))

    # Center strictly at 0.5
    major.append((0.5, _fmt_colorbar_tick(vc)))

    # Positive half (vc, hi] -> (0.5, 1.0]
    k_end = math.floor((hi - vc) / pos_step + 1e-9)
    pos_vals = []
    for k in range(1, int(k_end) + 1):
        val = vc + k * pos_step
        if val <= vc or val > hi + 1e-9 * pos_span:
            continue
        u = 0.5 + 0.5 * (val - vc) / pos_span
        if u - 0.5 >= min_gap:
            pos_vals.append((u, val))
    if not pos_vals or 1.0 - pos_vals[-1][0] > min_gap:
        pos_vals.append((1.0, hi))
    for u, val in pos_vals:
        major.append((float(u), _fmt_colorbar_tick(val, pos_step)))

    return [major, []]


def two_slope_lut_positions(n_lut, levels, vcenter=0.0):
    """Return normalized [0, 1] stop positions pinning LUT midpoint to vcenter."""
    n = max(2, int(n_lut))
    lo, hi = float(levels[0]), float(levels[1])
    vc = 0.0 if vcenter is None else float(vcenter)
    if not (math.isfinite(lo) and math.isfinite(hi) and math.isfinite(vc)
            and lo < vc < hi):
        return np.linspace(0.0, 1.0, n)
    p0 = float(np.clip((vc - lo) / (hi - lo), 1e-5, 1.0 - 1e-5))
    t = np.linspace(0.0, 1.0, n)
    pos = np.where(
        t <= 0.5,
        (t / 0.5) * p0,
        p0 + ((t - 0.5) / 0.5) * (1.0 - p0),
    )
    pos[0] = 0.0
    pos[-1] = 1.0
    return np.maximum.accumulate(np.clip(pos, 0.0, 1.0))


def make_color_map(lut, levels=None, vcenter=None):
    """numpy LUT → pyqtgraph ColorMap（ColorBarItem/CustomColorMap 用）。"""
    if levels is not None and vcenter is not None:
        pos = two_slope_lut_positions(len(lut), levels, vcenter=vcenter)
    else:
        pos = np.linspace(0.0, 1.0, len(lut))
    return pg.ColorMap(pos, np.asarray(lut, dtype=np.uint8))


def retained_color(index):
    """保留曲线循环色（v1 _plot_theme_spec()["palette"] 循环）。"""
    return RETAINED_PALETTE[int(index) % len(RETAINED_PALETTE)]


# --------------------------------------------------------------------------- #
# 主题配色（v1 _style_axes / _plot_theme_spec 的 Original Modern 口径）
# --------------------------------------------------------------------------- #
# v1 _plot_theme_spec 的四套 Plot Style（Nature 三套是固定色，不随 UI 主题）。
PLOT_STYLE_NAMES = ("Original Modern", "Nature Classic", "Nature Bright",
                    "Nature Muted")
NATURE_PLOT_STYLES = {
    "Nature Classic": {
        "figure_bg": "#FFFFFF", "axes_bg": "#FFFFFF",
        "axis": "#202020", "text": "#202020", "grid": False,
        "grid_color": "#D9D9D9", "boxed": False,
        "spine_width": 0.8, "tick_direction": "in", "tick_length": 3.5,
        "tr": "#3C5488", "bl": "#00A087", "marker": "#E64B35",
        "palette": ("#4DBBD5", "#E64B35", "#00A087", "#3C5488", "#F39B7F"),
        "legend_bg": "#FFFFFF", "legend_edge": "#B8B8B8",
        "empty_title": "#202020", "empty_hint": "#6B6B6B",
    },
    "Nature Bright": {
        "figure_bg": "#FFFFFF", "axes_bg": "#FFFFFF",
        "axis": "#111111", "text": "#111111", "grid": False,
        "grid_color": "#D9D9D9", "boxed": True,
        "spine_width": 0.75, "tick_direction": "in", "tick_length": 3.5,
        "tr": "#0072B5", "bl": "#00A087", "marker": "#DC0000",
        "palette": ("#00A087", "#E64B35", "#4DBBD5", "#3C5488", "#F39B7F"),
        "legend_bg": "#FFFFFF", "legend_edge": "#969696",
        "empty_title": "#111111", "empty_hint": "#6B6B6B",
    },
    "Nature Muted": {
        "figure_bg": "#FFFFFF", "axes_bg": "#FAFAFA",
        "axis": "#4A4A4A", "text": "#3F3F3F", "grid": True,
        "grid_color": "#D8D8D8", "boxed": False,
        "spine_width": 0.8, "tick_direction": "in", "tick_length": 3.5,
        "tr": "#6A6599", "bl": "#238B8E", "marker": "#B24745",
        "palette": ("#8491B4", "#91D1C2", "#DCB0F2", "#B09C85", "#7E6148"),
        "legend_bg": "#FFFFFF", "legend_edge": "#BEBEBE",
        "empty_title": "#3F3F3F", "empty_hint": "#7A7A7A",
    },
}


def plot_style_spec(plot_style, theme_name="light"):
    """v1 _plot_theme_spec(plot_theme)：四套 Plot Style。

    * Original Modern 沿用 UI 主题的 PALETTES（v1 的 COLOR_*，light/dark 都适用）；
    * Nature Classic / Bright / Muted 是固定配色（v1 同值），与 UI 主题无关。
    """
    style = str(plot_style or "Original Modern")
    palette = theme_mod.PALETTES[theme_mod.normalize_theme(theme_name)]
    if style in NATURE_PLOT_STYLES:
        spec = dict(NATURE_PLOT_STYLES[style])
        spec["muted"] = palette["MUTED"]
        spec["accent"] = palette["ACCENT"]
        # Nature 三套是固定白底配色（与 UI 主题无关），网格 alpha 用 light 档。
        spec.setdefault("grid_alpha", theme_mod.GRID_ALPHA["light"])
        return spec
    return plot_theme_spec(theme_name)


def plot_theme_spec(theme_name, plot_style="Original Modern"):
    """当前主题下的绘图配色（v1 Original Modern + 主题 PALETTES 的 COLOR_*）。"""
    if str(plot_style or "Original Modern") in NATURE_PLOT_STYLES:
        return plot_style_spec(plot_style, theme_name)
    mode = theme_mod.normalize_theme(theme_name)
    palette = theme_mod.PALETTES[mode]
    return {
        "figure_bg": palette["PANEL_BG"],
        "axes_bg": palette["PLOT_BG"],
        "axis": palette["AXIS"],
        "text": palette["TEXT"],
        "muted": palette["MUTED"],
        "grid": True,
        # v3.3.0：网格 alpha 按主题给（light 0.20 / dark 0.14，U14）。
        "grid_alpha": theme_mod.GRID_ALPHA[mode],
        "grid_color": palette["GRID"],
        "boxed": True,
        "spine_width": 0.8,
        "tr": palette["TR_CUR"],
        "bl": palette["BL_CUR"],
        "marker": palette["MARKER"],
        "palette": RETAINED_PALETTE,
        "legend_bg": palette["PANEL_BG"],
        "legend_edge": palette["BORDER"],
        "empty_title": palette["TEXT"],
        "empty_hint": palette["MUTED"],
        "accent": palette["ACCENT"],
    }


# v3.3.0 图表 chrome（评审 U14 / ui-plan-v3.3.0.md §1.5）：
# 刻度用等宽数字族，轴标题用正文字体；字号数值来自 theme 的 4 级字阶常量，
# 避免 QSS 与 pyqtgraph 各写一份。等宽族与 theme.MONO_FAMILY 同族。
MONO_FONT_FAMILIES = ("Cascadia Mono", "Consolas", "monospace")
# 色标刻度（T2 的 heat.py）复用 ui_tick_font()，与坐标轴刻度同族同字号。
UI_TICK_POINT_SIZE = theme_mod.AXIS_TICK_POINT_SIZE
UI_AXIS_LABEL_POINT_SIZE = theme_mod.AXIS_LABEL_POINT_SIZE


def _ui_font(point_size=9.0, bold=False):
    """v3.2.0 UI 字体：Segoe UI Variable / Segoe UI（pyqtgraph 轴标题用）。"""
    from PySide6 import QtGui

    font = QtGui.QFont()
    try:
        font.setFamilies(["Segoe UI Variable Text", "Segoe UI",
                          "Microsoft YaHei UI"])
    except AttributeError:      # 旧版 Qt 无多字体 API
        font.setFamily("Segoe UI")
    font.setPointSizeF(float(point_size))
    font.setBold(bool(bold))
    return font


def _mono_font(point_size=9.0, bold=False):
    """等宽数字字体（Cascadia Mono / Consolas）：图表刻度与数值显示用。"""
    from PySide6 import QtGui

    font = QtGui.QFont()
    try:
        font.setFamilies(list(MONO_FONT_FAMILIES))
    except AttributeError:      # 旧版 Qt 无多字体 API
        font.setFamily("Consolas")
    font.setPointSizeF(float(point_size))
    font.setBold(bool(bold))
    try:
        font.setStyleHint(QtGui.QFont.Monospace)
    except AttributeError:      # 防御：极旧绑定没有该枚举
        pass
    return font


def ui_tick_font(point_size=None):
    """公有 helper（v3.3.0）：图表刻度字体 = 等宽数字，默认 9pt。

    坐标轴刻度与热图色标刻度（T2 heat.py）共用同一字体，保证图表 chrome 一套。
    """
    if point_size is None:
        point_size = UI_TICK_POINT_SIZE
    return _mono_font(point_size)


def ui_axis_label_font():
    """公有 helper（v3.3.0）：轴/色标标题字体 = 9.5pt 正文字体（非等宽）。"""
    return _ui_font(UI_AXIS_LABEL_POINT_SIZE)


def item_scene_rects(item):
    """Collect non-null scene bounding rects for a pyqtgraph item.

    Handles composite items such as ``PlotDataItem`` (whose own
    ``boundingRect()`` is empty while geometry lives on ``.curve`` and
    ``.scatter``) and ``LinearRegionItem`` (whose child ``InfiniteLine``
    handles live in ``.lines``).
    """
    if item is None:
        return []
    try:
        if not item.isVisible():
            return []
    except Exception:       # noqa: BLE001 - 场景已销毁时不外溢
        return []

    rects = []

    def _collect(target):
        if target is None:
            return
        try:
            if not target.isVisible():
                return
            rect = QtCore.QRectF(target.sceneBoundingRect())
        except Exception:   # noqa: BLE001 - 场景未就绪或已销毁
            return
        if not rect.isNull():
            rects.append(rect)

    curve = getattr(item, "curve", None)
    scatter = getattr(item, "scatter", None)
    lines = getattr(item, "lines", None)
    if curve is not None or scatter is not None:
        _collect(curve)
        _collect(scatter)
        if not rects:
            _collect(item)
        return rects
    if lines is not None:
        _collect(item)
        try:
            line_iter = list(lines)
        except Exception:   # noqa: BLE001
            line_iter = ()
        for line in line_iter:
            _collect(line)
        return rects
    _collect(item)
    return rects


def invalidate_scene_rects(view, rects, margin=2):
    """显式重绘若干场景矩形（v3.3.3 十字线/标记线拖动残影修复）。

    背景：Qt 的 minimal viewport update 在「同一帧里另一个 QGraphicsView 改变
    视图范围」（拖热图十字线时 TR/BL 的自动 Y 范围刷新）时，偶尔会丢掉
    InfiniteLine 旧位置的脏矩形，旧虚线不重绘，拖动后留下残影。这里把移动前
    的场景矩形显式换算成 viewport 坐标再 update()，保证旧位置一定被擦掉；
    矩形只有几个像素宽/高，代价可忽略，不影响拖动节流与曲线刷新。
    """
    if not rects:
        return
    try:
        viewport = view.viewport()
    except Exception:       # noqa: BLE001 - 场景已销毁时不外溢
        return
    for rect in rects:
        if rect is None or rect.isNull():
            continue
        try:
            top_left = view.mapFromScene(rect.topLeft())
            bottom_right = view.mapFromScene(rect.bottomRight())
            viewport.update(QtCore.QRect(top_left, bottom_right)
                            .normalized()
                            .adjusted(-margin, -margin, margin, margin))
        except Exception:   # noqa: BLE001 - 旧版 Qt 无 mapFromScene(QRectF) 差异
            continue


def axis_band_at(plot_item, view_box, scene_pos, pad=6.0):
    """场景坐标命中的坐标轴带（"x" / "y" / None）。

    pyqtgraph 的 AxisItem.boundingRect 覆盖整个视图（刻度标签可外扩），直接
    用 sceneBoundingRect() 会把数据区的双击也算成轴双击；这里用 ViewBox 场景
    矩形 + AxisItem.geometry() 的轴带高度/宽度精确限定（v3.3.4 修复，坐标轴
    双击只在轴带上触发，热图/TR/BL 共用）。
    """
    try:
        vb_rect = view_box.sceneBoundingRect()
    except Exception:       # noqa: BLE001 - 场景未就绪
        return None
    for side, name in (("bottom", "x"), ("left", "y")):
        axis = plot_item.getAxis(side)
        if axis is None:
            continue
        try:
            geom = axis.geometry()
        except Exception:   # noqa: BLE001 - 轴几何未就绪
            continue
        if name == "x":
            rect = QtCore.QRectF(
                vb_rect.left() - pad, vb_rect.bottom() - pad,
                vb_rect.width() + 2.0 * pad,
                float(geom.height()) + 2.0 * pad)
        else:
            rect = QtCore.QRectF(
                vb_rect.left() - float(geom.width()) - pad,
                vb_rect.top() - pad,
                float(geom.width()) + 2.0 * pad,
                vb_rect.height() + 2.0 * pad)
        if rect.contains(scene_pos):
            return name
    return None


def apply_plot_style(plot_widget, spec, boxed=True, grid=None, show_axes=("left", "bottom")):
    """把主题配色落到一个 pyqtgraph PlotWidget 上（背景/轴线/刻度/网格）。"""
    if grid is None:
        grid = bool(spec.get("grid"))
    plot_widget.setBackground(spec["axes_bg"])
    plot_item = plot_widget.getPlotItem()
    axis_pen = pg.mkPen(spec["axis"], width=spec.get("spine_width", 0.8))
    text_pen = pg.mkPen(spec["text"])
    tick_font = ui_tick_font()
    for side in ("left", "bottom", "top", "right"):
        item = plot_item.getAxis(side)
        if item is None:
            continue
        item.setPen(axis_pen)
        item.setTextPen(text_pen)
        visible = side in show_axes or (boxed and side in ("top", "right"))
        plot_item.showAxis(side, visible)
        # v1 matplotlib 的 boxed 风格：上/右边只有刻度线，不重复显示数值标签
        if side in ("top", "right"):
            item.setStyle(showValues=False, tickFont=tick_font)
        else:
            item.setStyle(showValues=True, tickFont=tick_font)
    # 网格 alpha 按主题取（U14）：light 0.20 / dark 0.14（dark 深底上不再偏亮）；
    # spec 构建处（plot_theme_spec / plot_style_spec）负责给值，旧 spec 用 0.22 兜底。
    grid_alpha = float(spec.get("grid_alpha", 0.22))
    plot_item.showGrid(x=grid, y=grid, alpha=grid_alpha)
    view = plot_item.getViewBox()
    view.setMenuEnabled(False)
    view.setMouseEnabled(False, False)
    view.enableAutoRange(False, False)
    plot_item.setMenuEnabled(False)
    plot_item.hideButtons()


def set_axis_label(plot_item, side, text, spec):
    """设置轴标签并同步标签颜色/字体（v3.2.0 现代排版）。"""
    axis = plot_item.getAxis(side)
    if axis is None:
        return
    axis.setLabel(text=text, color=spec["text"])
    try:
        # v3.3.0：轴/色标标题 9.0 -> 9.5pt（4 级字阶 axis 档，U5）。
        axis.label.setFont(ui_axis_label_font())
    except Exception:       # noqa: BLE001 - 不同 pyqtgraph 版本的 LabelItem 差异
        pass


# --------------------------------------------------------------------------- #
# 刻度：log 时间轴 / eV 波长轴（v1 matplotlib 行为的等价实现）
# --------------------------------------------------------------------------- #
def format_log_tick(value):
    """log 轴主刻度文本：普通量级用十进制，极端量级用科学计数。"""
    value = float(value)
    if not math.isfinite(value) or value == 0:
        return ""
    magnitude = abs(value)
    if 1e-3 <= magnitude < 1e4:
        return ("%.6g" % value)
    exponent = int(math.floor(math.log10(magnitude)))
    if exponent < -308:
        return "%.1e" % value
    mantissa = value / (10.0 ** exponent)
    if abs(mantissa - 1.0) < 1e-9:
        return "1e%d" % exponent
    return "%.1fe%d" % (mantissa, exponent)


def log_tick_pairs(lo, hi):
    """log 轴刻度（坐标为 log10 值）：主刻度按 10 的整数次幂，次刻度 2..9。"""
    if not (math.isfinite(lo) and math.isfinite(hi)) or hi <= lo:
        return None
    majors = []
    start = int(math.ceil(lo - 1e-9))
    end = int(math.floor(hi + 1e-9))
    if end - start >= 1:
        majors = [(float(i), format_log_tick(10.0 ** i)) for i in range(start, end + 1)]
    else:
        base = int(math.floor(lo))
        candidates = []
        for mult in range(1, 10):
            value = math.log10(mult * 10.0 ** base)
            if lo <= value <= hi:
                candidates.append(value)
        if len(candidates) < 2:
            candidates = [lo, (lo + hi) / 2.0, hi]
        majors = [(value, format_log_tick(10.0 ** value)) for value in candidates]
    minors = []
    for decade in range(int(math.floor(lo)), int(math.ceil(hi))):
        for mult in (2, 3, 4, 5, 6, 7, 8, 9):
            value = math.log10(mult * 10.0 ** decade)
            if lo < value < hi and all(abs(value - pos) > 1e-9 for pos, _ in majors):
                minors.append((value, ""))
    ticks = [majors]
    if minors:
        ticks.append(minors)
    return ticks


def _format_linlog_tick(value, ref=None):
    """Format a physical time value (ps) cleanly for Lin-Log ticks."""
    val = float(value)
    if not math.isfinite(val):
        return ""
    if val == 0.0:
        return "0"
    if ref is not None:
        ref_val = float(ref)
        if (math.isfinite(ref_val) and ref_val > 0.0
                and abs(val) <= 1e-12 * abs(ref_val)):
            return "0"
    return format_log_tick(val)


def linlog_tick_pairs(u_lo, u_hi, threshold_ps=1.0):
    """Build PyQtGraph ``setTicks`` [majors, minors] for a Lin-Log axis in u-space."""
    u_lo = float(u_lo)
    u_hi = float(u_hi)
    if not (math.isfinite(u_lo) and math.isfinite(u_hi)) or u_hi <= u_lo:
        return None
    t_lin = sanitize_linlog_threshold(threshold_ps, 1.0)
    total_span = u_hi - u_lo
    min_gap_u = 0.055 * total_span

    majors = []
    minors = []
    has_breakpoint = (u_lo - 1e-9 <= 1.0 <= u_hi + 1e-9)
    if has_breakpoint:
        majors.append((1.0, _format_linlog_tick(t_lin, ref=None)))

    # Linear segment: u <= 1.0 (t <= t_lin)
    lin_lo = u_lo
    lin_hi = min(u_hi, 1.0)
    if lin_hi > lin_lo + 1e-12:
        lin_span_u = lin_hi - lin_lo
        frac_lin = lin_span_u / total_span
        target_steps = max(1.5, 6.5 * frac_lin)
        t_lin_lo = lin_lo * t_lin
        t_lin_hi = lin_hi * t_lin
        use_u_ticks = (
            t_lin < 1e-300
            or t_lin > 1e300
            or not (
                math.isfinite(t_lin_lo)
                and math.isfinite(t_lin_hi)
                and math.isfinite(t_lin_hi - t_lin_lo)
            )
        )
        step_t = 0.0
        if not use_u_ticks:
            step_t = _nice_step(t_lin_hi - t_lin_lo, target_steps=target_steps)
            if not (math.isfinite(step_t) and step_t > 0.0):
                use_u_ticks = True
            else:
                k_lo = int(math.ceil(t_lin_lo / step_t - 1e-9))
                k_hi = int(math.floor(t_lin_hi / step_t + 1e-9))
                if k_hi - k_lo > 200:
                    use_u_ticks = True
        if not use_u_ticks:
            for k in range(k_lo, k_hi + 1):
                t_val = 0.0 if k == 0 else k * step_t
                u_val = t_val / t_lin
                if u_val < u_lo - 1e-9 or u_val > lin_hi + 1e-9:
                    continue
                if has_breakpoint and abs(u_val - 1.0) < 1e-9:
                    continue
                if has_breakpoint and k != 0 and (1.0 - u_val) < min_gap_u:
                    continue
                majors.append((float(u_val), _format_linlog_tick(t_val, step_t)))
            step_u = step_t / t_lin
            if step_u >= 0.08 * total_span:
                for k in range(k_lo - 1, k_hi + 1):
                    u_mid = (k + 0.5) * step_u
                    if u_lo + 1e-9 < u_mid < lin_hi - 1e-9:
                        minors.append((float(u_mid), ""))
        else:
            step_u = _nice_step(lin_span_u, target_steps=target_steps)
            k_lo = int(math.ceil(lin_lo / step_u - 1e-9))
            k_hi = int(math.floor(lin_hi / step_u + 1e-9))
            if k_hi - k_lo > 200:
                step_u = lin_span_u / max(1.0, target_steps)
                k_lo = int(math.ceil(lin_lo / step_u - 1e-9))
                k_hi = int(math.floor(lin_hi / step_u + 1e-9))
            for k in range(k_lo, k_hi + 1):
                u_val = 0.0 if k == 0 else k * step_u
                if u_val < u_lo - 1e-9 or u_val > lin_hi + 1e-9:
                    continue
                if has_breakpoint and abs(u_val - 1.0) < 1e-9:
                    continue
                if has_breakpoint and k != 0 and (1.0 - u_val) < min_gap_u:
                    continue
                t_val = 0.0 if k == 0 else u_val * t_lin
                if not math.isfinite(t_val):
                    continue
                majors.append((float(u_val), _format_linlog_tick(t_val, None)))
            if step_u >= 0.08 * total_span:
                for k in range(k_lo - 1, k_hi + 1):
                    u_mid = (k + 0.5) * step_u
                    if u_lo + 1e-9 < u_mid < lin_hi - 1e-9 and math.isfinite(u_mid * t_lin):
                        minors.append((float(u_mid), ""))
    if (u_lo - 1e-9 <= 0.0 <= u_hi + 1e-9
            and not any(abs(pos) <= 1e-9 for pos, _lbl in majors)):
        majors.append((0.0, "0"))

    # Log segment: u > 1.0 (t > t_lin)
    log_lo = max(u_lo, 1.0)
    log_hi = u_hi
    if log_hi > log_lo + 1e-12:
        ln10 = math.log(10.0)
        log_tlin = math.log(t_lin)
        log10_tlin = math.log10(t_lin)
        exp_lo = (log_lo - 1.0) / ln10 + log10_tlin
        exp_hi = (log_hi - 1.0) / ln10 + log10_tlin
        exp_span = exp_hi - exp_lo
        k_min_gt = int(math.floor(log10_tlin + 1e-9)) + 1
        k_start = max(-308, k_min_gt, int(math.ceil(exp_lo - 1e-9)))
        k_end = min(308, int(math.floor(exp_hi + 1e-9)))
        step_k = (
            max(1, int(math.ceil(max(1.0, k_end - k_start) / 12.0)))
            if exp_span > 20.0
            else 1
        )
        log_majors = []
        for k in range(k_start, k_end + 1, step_k):
            t_val = 10.0 ** k
            u_val = 1.0 + k * ln10 - log_tlin
            if not (log_lo - 1e-9 <= u_val <= log_hi + 1e-9):
                continue
            if has_breakpoint and (u_val - 1.0) < min_gap_u:
                if exp_span <= 20.0:
                    minors.append((float(u_val), ""))
                continue
            log_majors.append((float(u_val), _format_linlog_tick(t_val, t_val)))

        if ((exp_span < 1.0) or len(log_majors) == 0) and exp_span <= 20.0:
            sub_majors = []
            d_lo = max(-308, int(math.floor(exp_lo)))
            d_hi = min(308, int(math.floor(exp_hi)))
            for decade in range(d_lo, d_hi + 1):
                for mult in (1, 2, 5):
                    if decade == 308 and mult > 1:
                        continue
                    t_val = mult * (10.0 ** decade)
                    if t_val <= t_lin * (1.0 + 1e-9):
                        continue
                    u_val = 1.0 + math.log(mult) + decade * ln10 - log_tlin
                    if log_lo - 1e-9 <= u_val <= log_hi + 1e-9:
                        if has_breakpoint and (u_val - 1.0) < min_gap_u:
                            continue
                        sub_majors.append(
                            (float(u_val), _format_linlog_tick(t_val, t_val)))
            if sub_majors:
                log_majors = sub_majors
            elif len(log_majors) == 0:
                t_seg = linlog_inverse([log_lo, log_hi], t_lin)
                t_seg_lo, t_seg_hi = float(t_seg[0]), float(t_seg[1])
                if (math.isfinite(t_seg_lo) and math.isfinite(t_seg_hi)
                        and t_seg_hi > t_seg_lo):
                    seg_step = _nice_step(t_seg_hi - t_seg_lo, target_steps=3.0)
                    s_lo = int(math.ceil(t_seg_lo / seg_step - 1e-9))
                    s_hi = int(math.floor(t_seg_hi / seg_step + 1e-9))
                    for s in range(s_lo, s_hi + 1):
                        t_val = s * seg_step
                        if t_val > t_lin * (1.0 + 1e-9):
                            u_val = 1.0 + math.log(t_val) - log_tlin
                            if log_lo - 1e-9 <= u_val <= log_hi + 1e-9:
                                log_majors.append(
                                    (float(u_val),
                                     _format_linlog_tick(t_val, seg_step)))
        majors.extend(log_majors)

        if exp_span <= 20.0:
            major_positions = [pos for pos, _lbl in majors]
            d_lo = max(-308, int(math.floor(exp_lo)))
            d_hi = min(308, int(math.floor(exp_hi)))
            for decade in range(d_lo, d_hi + 1):
                for mult in (2, 3, 4, 5, 6, 7, 8, 9):
                    if decade == 308 and mult > 1:
                        continue
                    t_val = mult * (10.0 ** decade)
                    if t_val <= t_lin * (1.0 + 1e-9):
                        continue
                    u_val = 1.0 + math.log(mult) + decade * ln10 - log_tlin
                    if (log_lo < u_val < log_hi
                            and all(abs(u_val - pos) > 1e-9
                                    for pos in major_positions)):
                        minors.append((float(u_val), ""))

    majors.sort(key=lambda item: item[0])
    dedup_majors = []
    for pos, lbl in majors:
        if not dedup_majors or abs(pos - dedup_majors[-1][0]) > 1e-9:
            dedup_majors.append((pos, lbl))
    major_positions = [pos for pos, _lbl in dedup_majors]
    minors.sort(key=lambda item: item[0])
    dedup_minors = []
    for pos, lbl in minors:
        if (all(abs(pos - mpos) > 1e-9 for mpos in major_positions)
                and (not dedup_minors or abs(pos - dedup_minors[-1][0]) > 1e-9)):
            dedup_minors.append((pos, lbl))
    return [dedup_majors, dedup_minors]


def apply_time_axis(plot_item, lo, hi, time_scale, spec, side="bottom",
                    linlog_threshold_ps=1.0):
    """时间轴：线性用自动刻度；log 用 10 的整数次幂；linlog 用分段线性-对数刻度。"""
    axis = plot_item.getAxis(side)
    if axis is None:
        return
    scale = normalize_time_scale(time_scale)
    if scale == "log":
        ticks = log_tick_pairs(lo, hi)
        axis.setTicks(ticks)
    elif scale == "linlog":
        ticks = linlog_tick_pairs(lo, hi, threshold_ps=linlog_threshold_ps)
        axis.setTicks(ticks)
    else:
        axis.setTicks(None)
    axis.setPen(pg.mkPen(spec["axis"]))
    axis.setTextPen(pg.mkPen(spec["text"]))


def apply_wl_axis_mode(plot_item, wl_mode, spec, side="bottom"):
    """切波长轴的显示模式（v1 `_apply_wl_ticks`）：数据仍是 nm，只换刻度文本。"""
    axis = plot_item.getAxis(side)
    if axis is None:
        return
    if hasattr(axis, "set_wl_mode"):
        axis.set_wl_mode(wl_mode)
    # 自定义轴在 eV 模式下由 tickStrings 生成文本，清掉显式刻度交给自动刻度
    axis.setTicks(None)
    axis.setPen(pg.mkPen(spec["axis"]))
    axis.setTextPen(pg.mkPen(spec["text"]))


def plot_to_data_y(values, time_scale, linlog_threshold_ps=1.0):
    """绘图 Y/X 时间坐标 → 数据时间（ps）。"""
    arr = np.asarray(values, dtype=float)
    scale = normalize_time_scale(time_scale)
    if scale == "linlog":
        return linlog_inverse(arr, linlog_threshold_ps)
    if scale == "log":
        with np.errstate(over="ignore", invalid="ignore"):
            return np.power(10.0, arr)
    return arr


def data_to_plot_y(values, time_scale, linlog_threshold_ps=1.0):
    """数据时间（ps）→ 绘图 Y/X 时间坐标。"""
    return transform_time_axes(values, time_scale,
                               linlog_threshold_ps=linlog_threshold_ps)
