# -*- coding: utf-8 -*-
"""平滑数据矩阵及对应的逐波长校正数据。"""
import numpy as np

from .. import kernel


def apply(op, source, params):
    axis = params.get("axis", "time")
    method = params.get("method", "adjacent")
    window = params.get("window", kernel.SMOOTH_DEFAULT_WINDOW)
    polyorder = params.get("polyorder", kernel.SMOOTH_DEFAULT_POLYORDER)
    suffix = kernel.smooth_op_suffix(params)
    times = np.asarray(source.times, dtype=float).copy()
    wavelengths = np.asarray(source.wavelengths, dtype=float).copy()
    smoothed = kernel.smooth_matrix(times, wavelengths, source.data,
                                    axis=axis, method=method, window=window,
                                    polyorder=polyorder)
    result = {
        "op": op,
        "times": times,
        "wavelengths": wavelengths,
        "data": smoothed,
        "name": kernel.append_name_suffix(source.name, suffix),
        "suffix": suffix,
    }
    individual = getattr(source, "chirp_individual_data", None)
    if individual is not None and np.asarray(individual).ndim == 2:
        individual = np.asarray(individual, dtype=float)
        if individual.shape == (wavelengths.size, times.size):
            result["chirp_common_data"] = smoothed.copy()
            result["chirp_individual_data"] = kernel.smooth_matrix(
                times, wavelengths, individual, axis=axis, method=method,
                window=window, polyorder=polyorder)
            result["chirp_individual_times"] = getattr(
                source, "chirp_individual_times", None)
            result["chirp_t0_curve"] = getattr(source, "chirp_t0_curve", None)
    return result
