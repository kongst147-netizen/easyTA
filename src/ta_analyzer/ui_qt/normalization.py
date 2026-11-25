# -*- coding: utf-8 -*-
"""按选定时间或波长归一化。每条曲线除以带符号的参考值，在参考点等于 +1。

调用方保持坐标范围不变。比例按应用时的信号单位保存，显示时按 unit_scale 换算。
"""
import math

import numpy as np

from ..core.kernel import sample_curve_at
from .state import CURRENT_CURVE_KEY

MODE_NONE = "none"
# 沿用旧记录里的 mode 字符串，旧项目/旧操作日志仍能读。
MODE_TIME = "reference"


def empty_state():
    """空归一化状态（mode=none，无参考时间/比例）。"""
    return {"mode": MODE_NONE, "coordinate": None, "label": None,
            "factors": {}, "unit_scale": None}


def copy_state(state):
    """复制为可安全存进快照/导出状态的规范字典。"""
    state = state if isinstance(state, dict) else {}
    mode = state.get("mode", MODE_NONE)
    if mode not in (MODE_NONE, MODE_TIME):
        mode = MODE_NONE
    coordinate = state.get("coordinate")
    try:
        coordinate = None if coordinate is None else float(coordinate)
    except (TypeError, ValueError):
        coordinate = None
    factors = {}
    for key, value in (state.get("factors") or {}).items():
        try:
            factors[str(key)] = float(value)
        except (TypeError, ValueError):
            continue
    try:
        unit_scale = state.get("unit_scale")
        unit_scale = None if unit_scale is None else float(unit_scale)
    except (TypeError, ValueError):
        unit_scale = None
    if mode == MODE_NONE:
        return empty_state()
    return {"mode": MODE_TIME, "coordinate": coordinate,
            "label": state.get("label"), "factors": factors,
            "unit_scale": unit_scale}


def is_active(state):
    """当前是否处于归一化显示状态。"""
    return bool(state) and state.get("mode", MODE_NONE) == MODE_TIME


def make_time_state(coordinate, label, factors, unit_scale):
    """构造参考点归一化状态；factors 是归一化记录单位下的比例。"""
    return {"mode": MODE_TIME, "coordinate": float(coordinate),
            "label": str(label), "factors": dict(factors or {}),
            "unit_scale": float(unit_scale)}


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
