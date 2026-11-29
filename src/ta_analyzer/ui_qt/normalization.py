# -*- coding: utf-8 -*-
"""Curve normalization kernel supporting live rule-based and legacy frozen modes.

Supported modes:
- ``reference``: normalize by the interpolated value at one selected coordinate;
- ``window``: normalize by the arithmetic mean inside a coordinate window;
- ``peak_range``: normalize by the extremum inside a locked coordinate range;
- ``peak_full``: normalize by the extremum across the full finite curve.

Supported sign modes:
- ``preserve`` (default): divide by ``|ref|`` so GSB remains negative and ESA positive;
- ``flip_positive``: divide by signed ``ref`` so negative signals flip to ``+1``.

Supported scopes:
- ``all``: dynamically normalize every visible curve (including sweeps & live averages);
- ``selected``: normalize only curves belonging to the active target key set.
"""
import math

import numpy as np

from ..core.kernel import sample_curve_at
from .state import CURRENT_CURVE_KEY

MODE_NONE = "none"
# 沿用旧记录里的 mode 字符串，旧项目/旧操作日志仍能读。
MODE_TIME = "reference"
MODE_WINDOW = "window"
MODE_PEAK_RANGE = "peak_range"
MODE_PEAK_FULL = "peak_full"
VALID_MODES = (
    MODE_NONE,
    MODE_TIME,
    MODE_WINDOW,
    MODE_PEAK_RANGE,
    MODE_PEAK_FULL,
)

SIGN_PRESERVE = "preserve"
SIGN_FLIP_POSITIVE = "flip_positive"
VALID_SIGN_MODES = (SIGN_PRESERVE, SIGN_FLIP_POSITIVE)

SCOPE_ALL = "all"
SCOPE_SELECTED = "selected"
VALID_SCOPES = (SCOPE_ALL, SCOPE_SELECTED)

_ZERO_EPS = 1e-30


def empty_state():
    """空归一化状态（mode=none，无参考时间/比例）。"""
    return {
        "mode": MODE_NONE,
        "sign_mode": SIGN_PRESERVE,
        "scope": SCOPE_ALL,
        "targets": [],
        "live": False,
        "coordinate": None,
        "x_range": None,
        "label": None,
        "factors": {},
        "unit_scale": None,
    }


def _clean_range(x_range):
    if not isinstance(x_range, (list, tuple)) or len(x_range) != 2:
        return None
    try:
        lo = float(x_range[0])
        hi = float(x_range[1])
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(lo) and math.isfinite(hi)):
        return None
    if lo > hi:
        lo, hi = hi, lo
    return [lo, hi]


def _clean_targets(targets):
    seen = set()
    cleaned = []
    for item in targets or ():
        if item is None:
            continue
        key = str(item)
        if key not in seen:
            seen.add(key)
            cleaned.append(key)
    return cleaned


def copy_state(state):
    """复制为可安全存进快照/导出状态的规范字典（兼容旧版静态快照）。"""
    state = state if isinstance(state, dict) else {}
    mode = state.get("mode", MODE_NONE)
    if mode not in VALID_MODES or mode == MODE_NONE:
        return empty_state()

    has_live = "live" in state
    live = bool(state.get("live", False))
    is_legacy_ref = (mode == MODE_TIME and not has_live and not live)

    sign_mode = state.get("sign_mode")
    if sign_mode not in VALID_SIGN_MODES:
        sign_mode = SIGN_FLIP_POSITIVE if is_legacy_ref else SIGN_PRESERVE

    scope = state.get("scope")
    if scope not in VALID_SCOPES:
        scope = SCOPE_SELECTED if is_legacy_ref else SCOPE_ALL

    coordinate = state.get("coordinate")
    try:
        coordinate = None if coordinate is None else float(coordinate)
        if coordinate is not None and not math.isfinite(coordinate):
            coordinate = None
    except (TypeError, ValueError):
        coordinate = None

    x_range = _clean_range(state.get("x_range"))

    factors = {}
    for key, value in (state.get("factors") or {}).items():
        try:
            num = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(num):
            factors[str(key)] = num

    targets = _clean_targets(state.get("targets")) if scope == SCOPE_SELECTED else []

    try:
        unit_scale = state.get("unit_scale")
        unit_scale = None if unit_scale is None else float(unit_scale)
        if unit_scale is not None and (not math.isfinite(unit_scale) or unit_scale <= 0.0):
            unit_scale = None
    except (TypeError, ValueError):
        unit_scale = None

    label = state.get("label")
    label = None if label is None else str(label)

    return {
        "mode": mode,
        "sign_mode": sign_mode,
        "scope": scope,
        "targets": targets,
        "live": live,
        "coordinate": coordinate,
        "x_range": x_range,
        "label": label,
        "factors": factors,
        "unit_scale": unit_scale,
    }


def is_active(state):
    """当前是否处于归一化显示状态。"""
    return bool(state) and state.get("mode", MODE_NONE) in VALID_MODES and state.get("mode", MODE_NONE) != MODE_NONE


def make_time_state(
    coordinate,
    label,
    factors,
    unit_scale,
    *,
    sign_mode=SIGN_FLIP_POSITIVE,
    scope=SCOPE_SELECTED,
    targets=None,
    live=False,
):
    """构造参考点归一化状态；保留旧 4 位置参数口径以兼容历史静态快照。"""
    clean_factors = {}
    for key, value in (factors or {}).items():
        try:
            num = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(num):
            clean_factors[str(key)] = num
    resolved_scope = scope if scope in VALID_SCOPES else SCOPE_SELECTED
    resolved_sign = sign_mode if sign_mode in VALID_SIGN_MODES else SIGN_FLIP_POSITIVE
    resolved_targets = (
        _clean_targets(clean_factors.keys() if targets is None else targets)
        if resolved_scope == SCOPE_SELECTED
        else []
    )
    return {
        "mode": MODE_TIME,
        "sign_mode": resolved_sign,
        "scope": resolved_scope,
        "targets": resolved_targets,
        "live": bool(live),
        "coordinate": None if coordinate is None else float(coordinate),
        "x_range": None,
        "label": None if label is None else str(label),
        "factors": clean_factors,
        "unit_scale": None if unit_scale is None else float(unit_scale),
    }


def make_rule_state(
    mode,
    *,
    sign_mode=SIGN_PRESERVE,
    scope=SCOPE_ALL,
    targets=None,
    coordinate=None,
    x_range=None,
    label=None,
    factors=None,
    unit_scale=None,
    live=True,
):
    """Build a canonical rule-based normalization state dict."""
    if mode not in VALID_MODES or mode == MODE_NONE:
        return empty_state()
    resolved_sign = sign_mode if sign_mode in VALID_SIGN_MODES else SIGN_PRESERVE
    resolved_scope = scope if scope in VALID_SCOPES else SCOPE_ALL
    resolved_targets = _clean_targets(targets) if resolved_scope == SCOPE_SELECTED else []
    clean_range = _clean_range(x_range) if mode in (MODE_WINDOW, MODE_PEAK_RANGE) else None
    clean_coord = None
    if mode == MODE_TIME and coordinate is not None:
        val = float(coordinate)
        if math.isfinite(val):
            clean_coord = val
    clean_factors = {}
    for key, value in (factors or {}).items():
        try:
            num = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(num):
            clean_factors[str(key)] = num
    clean_unit = None
    if unit_scale is not None:
        u = float(unit_scale)
        if math.isfinite(u) and u > 0.0:
            clean_unit = u
    return {
        "mode": mode,
        "sign_mode": resolved_sign,
        "scope": resolved_scope,
        "targets": resolved_targets,
        "live": bool(live),
        "coordinate": clean_coord,
        "x_range": clean_range,
        "label": None if label is None else str(label),
        "factors": clean_factors,
        "unit_scale": clean_unit,
    }


def factor_for(state, label, display_unit_scale):
    """曲线的显示比例；已启用归一化但该曲线未参与时返回 None。"""
    if not is_active(state):
        return 1.0
    key = str(label) if label else "__unnamed__"
    factor = (state.get("factors") or {}).get(key)
    if factor is None:
        return None
    factor = float(factor)
    stored = state.get("unit_scale")
    try:
        stored = None if stored is None else float(stored)
    except (TypeError, ValueError):
        stored = None
    current = None if display_unit_scale is None else float(display_unit_scale)
    if stored and current:
        factor *= stored / current
    return factor


def current_spectrum_key(dataset, time_index, heatmap_mode):
    """当前光谱比例的项目内身份，与图例文案和显示波长单位无关。"""
    node_id = getattr(dataset, "node_id", None)
    if (not node_id or time_index is None
            or not 0 <= time_index < len(dataset.times)):
        return None
    return "%s:%s:%d:%r:%s" % (CURRENT_CURVE_KEY, node_id, time_index,
                              float(dataset.times[time_index]), heatmap_mode)


def record_factor(state, factor, display_unit_scale):
    """把「当前显示单位下算出的比例」换算成归一化记录单位下的比例。"""
    try:
        stored = float(state.get("unit_scale"))
    except (TypeError, ValueError):
        stored = None
    current = None if display_unit_scale is None else float(display_unit_scale)
    if stored and current:
        return float(factor) * current / stored
    return float(factor)


def sample_factor(values, axis, coordinate):
    """参考点的归一化比例；参考值缺失或为零时返回 None。"""
    values = np.asarray(values, dtype=float)
    axis = np.asarray(axis, dtype=float)
    if not values.size or not axis.size or coordinate is None:
        return None
    value = sample_curve_at(axis, values, float(coordinate))
    if value is None:
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(value) or value == 0.0:
        return None
    factor = 1.0 / value
    return factor if np.isfinite(factor) else None


def peak_signed_value(axis, values, x_range=None):
    """Return signed extremum value over finite samples (optionally inside x_range)."""
    axis = np.asarray(axis, dtype=float).ravel()
    values = np.asarray(values, dtype=float).ravel()
    if axis.size == 0 or values.size == 0 or axis.size != values.size:
        return None
    mask = np.isfinite(axis) & np.isfinite(values)
    if x_range is not None:
        clean = _clean_range(x_range)
        if clean is None:
            return None
        lo, hi = clean
        tol = max(1e-12, abs(hi - lo) * 1e-12)
        mask = mask & (axis >= lo - tol) & (axis <= hi + tol)
    if not np.any(mask):
        return None
    sub = values[mask]
    idx = int(np.argmax(np.abs(sub)))
    peak = float(sub[idx])
    if not math.isfinite(peak) or abs(peak) <= _ZERO_EPS:
        return None
    return peak


def window_mean_value(axis, values, x_range):
    """Return arithmetic mean inside x_range (falling back to midpoint interpolation)."""
    clean = _clean_range(x_range)
    if clean is None:
        return None
    axis = np.asarray(axis, dtype=float).ravel()
    values = np.asarray(values, dtype=float).ravel()
    if axis.size == 0 or values.size == 0 or axis.size != values.size:
        return None
    lo, hi = clean
    tol = max(1e-12, abs(hi - lo) * 1e-12)
    mask = np.isfinite(axis) & np.isfinite(values) & (axis >= lo - tol) & (axis <= hi + tol)
    if np.any(mask):
        mean_val = float(np.mean(values[mask]))
    else:
        interp = sample_curve_at(axis, values, 0.5 * (lo + hi))
        if interp is None:
            return None
        mean_val = float(interp)
    if not math.isfinite(mean_val) or abs(mean_val) <= _ZERO_EPS:
        return None
    return mean_val


def reference_value(state, values, axis):
    """Compute signed reference amplitude for one curve under ``state``."""
    if not is_active(state):
        return None
    mode = state.get("mode", MODE_NONE)
    if mode == MODE_TIME:
        coord = state.get("coordinate")
        if coord is None:
            return None
        val = sample_curve_at(axis, values, float(coord))
        if val is None:
            return None
        val = float(val)
        return val if math.isfinite(val) and abs(val) > _ZERO_EPS else None
    if mode == MODE_WINDOW:
        return window_mean_value(axis, values, state.get("x_range"))
    if mode == MODE_PEAK_RANGE:
        return peak_signed_value(axis, values, state.get("x_range"))
    if mode == MODE_PEAK_FULL:
        return peak_signed_value(axis, values, None)
    return None


def factor_from_ref(ref_val, sign_mode=SIGN_PRESERVE):
    """Convert a signed reference amplitude into a multiplicative normalization factor."""
    if ref_val is None or isinstance(ref_val, (bool, np.bool_)):
        return None
    try:
        val = float(ref_val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val) or abs(val) <= _ZERO_EPS:
        return None
    denom = val if sign_mode == SIGN_FLIP_POSITIVE else abs(val)
    factor = 1.0 / denom
    return float(factor) if math.isfinite(factor) else None


def applies_to_key(state, key, aliases=()):
    """Return True if ``key`` (or any alias) falls inside ``state``'s scope."""
    if not is_active(state):
        return False
    if state.get("scope", SCOPE_ALL) != SCOPE_SELECTED:
        return True
    targets = {str(item) for item in (state.get("targets") or ())}
    if not targets:
        return False
    if key is not None and str(key) in targets:
        return True
    return any(alias is not None and str(alias) in targets for alias in (aliases or ()))


def evaluate_curve(state, values, axis, key, display_unit_scale=None, *, aliases=()):
    """Evaluate normalization factor and provenance for one curve."""
    if not is_active(state):
        return {
            "active": False,
            "eligible": False,
            "factor": None,
            "ref_value": None,
            "reason": None,
        }
    if not state.get("live", False):
        candidates = []
        if key is not None:
            candidates.append(str(key))
        for alias in (aliases or ()):
            if alias is not None and str(alias) not in candidates:
                candidates.append(str(alias))
        if not candidates:
            candidates.append("__unnamed__")
        for cand in candidates:
            factor = factor_for(state, cand, display_unit_scale)
            if factor is not None and math.isfinite(factor):
                return {
                    "active": True,
                    "eligible": True,
                    "factor": float(factor),
                    "ref_value": None,
                    "reason": None,
                }
        return {
            "active": True,
            "eligible": False,
            "factor": None,
            "ref_value": None,
            "reason": "unselected",
        }

    if not applies_to_key(state, key, aliases=aliases):
        return {
            "active": True,
            "eligible": False,
            "factor": None,
            "ref_value": None,
            "reason": "unselected",
        }
    ref_val = reference_value(state, values, axis)
    factor = factor_from_ref(ref_val, state.get("sign_mode", SIGN_PRESERVE))
    if factor is None:
        return {
            "active": True,
            "eligible": True,
            "factor": None,
            "ref_value": ref_val,
            "reason": "invalid_ref",
        }
    return {
        "active": True,
        "eligible": True,
        "factor": float(factor),
        "ref_value": float(ref_val),
        "reason": None,
    }


def apply_curve(state, values, axis, key, display_unit_scale=None, *, aliases=()):
    """Scale ``values`` according to ``state``; returns ``(scaled_y, factor_or_None)``."""
    y = np.asarray(values, dtype=float)
    info = evaluate_curve(state, y, axis, key, display_unit_scale, aliases=aliases)
    factor = info["factor"]
    if factor is None:
        return y, None
    return y * factor, float(factor)


def format_range_label(lo, hi, unit):
    """Format a compact [lo, hi] interval label with unit."""
    lo_f, hi_f = sorted((float(lo), float(hi)))
    fmt = "%.6g" if str(unit) == "nm" else "%.4g"
    return ("%s–%s %s" % (fmt, fmt, unit)) % (lo_f, hi_f)


def format_axis_label(state, unit_suffix="ps"):
    """Build Y-axis label describing the active normalization rule."""
    if not is_active(state):
        return None
    mode = state.get("mode", MODE_NONE)
    flip = state.get("sign_mode") == SIGN_FLIP_POSITIVE
    live = bool(state.get("live", False))
    flip_tag = " (+1)" if flip else ""

    if mode == MODE_TIME:
        ref = state.get("label")
        if not ref:
            coord = state.get("coordinate")
            if coord is not None:
                fmt = "%.6g %s" if unit_suffix == "nm" else "%.4g %s"
                ref = fmt % (float(coord), unit_suffix)
            else:
                ref = "ref"
        if live and flip:
            return "Norm. @ %s (+1) (a.u.)" % ref
        return "Norm. @ %s (a.u.)" % ref

    r_lbl = state.get("label")
    if not r_lbl and state.get("x_range") is not None:
        r_lbl = format_range_label(
            state["x_range"][0], state["x_range"][1], unit_suffix)

    if mode == MODE_PEAK_FULL:
        return "Norm. Peak%s (a.u.)" % flip_tag
    if mode == MODE_PEAK_RANGE:
        return ("Norm. Peak [%s]%s (a.u.)" % (r_lbl, flip_tag)
                if r_lbl else "Norm. Peak%s (a.u.)" % flip_tag)
    if mode == MODE_WINDOW:
        return ("Norm. Mean [%s]%s (a.u.)" % (r_lbl, flip_tag)
                if r_lbl else "Norm. Mean%s (a.u.)" % flip_tag)
    return "Norm. (a.u.)"


def format_state_summary(state, lang="EN", unit_suffix="ps"):
    """Build a short human-readable summary of the active normalization rule."""
    if not is_active(state):
        return ""
    zh = str(lang or "EN").upper() == "ZH"
    mode = state.get("mode", MODE_NONE)
    flip = state.get("sign_mode") == SIGN_FLIP_POSITIVE
    scope = state.get("scope", SCOPE_ALL)
    n_targets = len(state.get("targets") or ())

    r_lbl = state.get("label")
    if not r_lbl and state.get("x_range") is not None:
        r_lbl = format_range_label(
            state["x_range"][0], state["x_range"][1], unit_suffix)
    if not r_lbl and state.get("coordinate") is not None:
        fmt = "%.6g %s" if unit_suffix == "nm" else "%.4g %s"
        r_lbl = fmt % (float(state["coordinate"]), unit_suffix)

    if zh:
        if mode == MODE_PEAK_FULL:
            base = "全范围峰值归一化"
        elif mode == MODE_PEAK_RANGE:
            base = "区间峰值归一化 (%s)" % (r_lbl or "")
        elif mode == MODE_WINDOW:
            base = "窗口均值归一化 (%s)" % (r_lbl or "")
        else:
            base = "参考点归一化 (%s)" % (r_lbl or "")
        sign_txt = "翻正到 +1" if flip else "保持正负号"
        scope_txt = ("仅已选 %d 条" % n_targets) if scope == SCOPE_SELECTED else "全部可见"
        return "%s · %s · %s" % (base, sign_txt, scope_txt)

    if mode == MODE_PEAK_FULL:
        base = "Peak (full range)"
    elif mode == MODE_PEAK_RANGE:
        base = "Peak in %s" % (r_lbl or "range")
    elif mode == MODE_WINDOW:
        base = "Mean in %s" % (r_lbl or "window")
    else:
        base = "At %s" % (r_lbl or "selection")
    sign_txt = "flip to +1" if flip else "preserve sign"
    scope_txt = ("%d selected" % n_targets) if scope == SCOPE_SELECTED else "all visible"
    return "%s · %s · %s" % (base, sign_txt, scope_txt)


def format_curve_tip(eval_info, signal_unit, sign_mode, lang="EN"):
    """Format per-curve normalization detail appended to legend tooltips."""
    if not eval_info or not eval_info.get("active"):
        return ""
    zh = str(lang or "EN").upper() == "ZH"
    reason = eval_info.get("reason")
    if reason == "unselected":
        return ("归一化：未在选中范围内（原始单位）" if zh
                else "Norm: outside selection (raw units)")
    if reason == "invalid_ref":
        return ("归一化：已跳过（参考值缺失或为零）" if zh
                else "Norm: skipped (missing or zero reference)")
    factor = eval_info.get("factor")
    if factor is None:
        return ""
    ref_val = eval_info.get("ref_value")
    prefix = "归一化" if zh else "Norm"
    if ref_val is not None:
        denom = (
            "%+.4g %s" % (ref_val, signal_unit)
            if sign_mode == SIGN_FLIP_POSITIVE
            else "|%+.4g %s|" % (ref_val, signal_unit)
        )
        flip_note = (" → +1" if sign_mode == SIGN_FLIP_POSITIVE else "")
        return "%s: ÷ %s (×%.4g)%s" % (prefix, denom, factor, flip_note)
    return "%s: ×%.4g" % (prefix, factor)


def resolve_color_levels(z, vmin=None, vmax=None, *, center_zero=False):
    """Resolve effective ``((lo, hi), vcenter)`` identically for Qt & Matplotlib export.

    For constant non-zero data (e.g. all +0.25), pads by 10% so the range stays
    strictly on its own side of 0 rather than crossing 0 and falsely triggering
    two-slope zero-centering. Constant 0.0 pads symmetrically to (-0.5, 0.5).
    """
    arr = np.asarray(z, dtype=float)
    finite = arr[np.isfinite(arr)]
    if finite.size:
        auto_lo = float(np.min(finite))
        auto_hi = float(np.max(finite))
    else:
        auto_lo, auto_hi = -1.0, 1.0
    lo = auto_lo if vmin is None else float(vmin)
    hi = auto_hi if vmax is None else float(vmax)
    if not (math.isfinite(lo) and math.isfinite(hi)):
        lo, hi = auto_lo, auto_hi
    if lo > hi:
        lo, hi = hi, lo
    if lo == hi:
        if lo == 0.0:
            pad = 0.5
        else:
            pad = abs(lo) * 0.1
            if not (lo - pad < lo < hi + pad):
                pad = max(abs(lo) * 0.5, math.ulp(lo))
        lo -= pad
        hi += pad
    vcenter = (
        0.0
        if (bool(center_zero) and math.isfinite(lo) and math.isfinite(hi)
            and lo < 0.0 < hi)
        else None
    )
    return (lo, hi), vcenter
