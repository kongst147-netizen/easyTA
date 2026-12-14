# -*- coding: utf-8 -*-
"""Chirp 校正（v1 main.py:1666-1709 原样语义）。

支持普通公共时间轴、高阶模式与 per-wavelength 三种输出。
"""
import numpy as np

from .. import kernel


def apply(op, source, params):
    wavelengths = np.asarray(source.wavelengths, dtype=float).copy()
    times = np.asarray(source.times, dtype=float).copy()
    source_data = np.asarray(source.data, dtype=float).copy()
    fit = params.get("fit") if isinstance(params.get("fit"), dict) else {}
    missing = [key for key in ("a", "b", "c") if fit.get(key) is None]
    if missing and not fit.get("model"):
        raise ValueError("Chirp step is missing fitted coefficient(s): %s"
                         % ", ".join(missing))
    a, b, c = (float(fit.get(key, 0.)) for key in ("a", "b", "c"))
    wl_bounds = params.get("wl_bounds")
    t0_curve = kernel.chirp_t0_curve(wavelengths, a, b, c, wl_bounds,
                                     model=fit.get("model"))
    t0_curve += float(fit.get("offset_ps", 0.))
    output_mode = params.get("output_mode", "common")
    if output_mode not in kernel.CHIRP_OUTPUT_MODES:
        output_mode = "common"
    if output_mode == "high_order":
        common_times, common_data = kernel.chirp_correct_high_order(
            wavelengths, times, source_data, a, b, c,
            start=float(params.get("start", kernel.CHIRP_HIGH_ORDER_DEFAULTS["start"])),
            stop=float(params.get("stop", kernel.CHIRP_HIGH_ORDER_DEFAULTS["stop"])),
            extra_points=int(params.get(
                "extra_points", kernel.CHIRP_HIGH_ORDER_DEFAULTS["extra_points"])),
            wl_bounds=wl_bounds, t0=t0_curve)
    else:
        common_times = times
        common_data = kernel.chirp_correct_common(
            wavelengths, times, source_data, a, b, c, wl_bounds=wl_bounds, t0=t0_curve)
    heatmap_mode = ("individual" if output_mode != "high_order"
                    and params.get("heatmap_mode") == "individual" else "common")
    return {
        "op": op,
        "times": common_times,
        "wavelengths": wavelengths,
        "data": common_data,
        "name": kernel.append_name_suffix(source.name, kernel.PIPELINE_OP_SUFFIX[op]),
        "suffix": kernel.PIPELINE_OP_SUFFIX[op],
        "chirp_common_data": common_data.copy(),
        "chirp_individual_data": source_data,
        "chirp_individual_times": times[None, :] - t0_curve[:, None],
        "chirp_t0_curve": t0_curve,
        "chirp_kinetics_mode": ("individual" if output_mode == "per_wavelength"
                                else "common"),
        "heatmap_mode": heatmap_mode,
    }
