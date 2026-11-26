# -*- coding: utf-8 -*-
"""背景扣除（v1 main.py:1614-1622 原样语义）。

v3.4.0 新增 dataset 模式：第二个输入是一条背景数据集（背景矫正文件）；扣除
前若背景的时间轴与数据不同，则把背景按时间轴线性插值到数据的时间轴（波长
轴必须完全一致）。默认仍是 v1 的 first_n（前 N 条光谱均值），旧记录/旧
配方逐字节不变。
"""
import os

import numpy as np

from .. import kernel


def apply(op, source, params):
    params = params if isinstance(params, dict) else {}
    mode = params.get("mode")
    mode = "first_n" if mode is None else str(mode).strip().lower()
    estimator = params.get("estimator")
    estimator = "mean" if estimator is None else str(estimator).strip().lower()
    if mode == "first_n" and estimator == "mean":
        cleaned = kernel.background_subtract_matrix(
            source.data, params.get("n_first", 0))
    else:
        cleaned = kernel.background_subtract_robust(
            source.times,
            source.data,
            mode=mode,
            n_first=params.get("n_first"),
            t_min=params.get("t_min"),
            t_max=params.get("t_max"),
            estimator=estimator,
        )
    return {
        "op": op,
        "times": np.asarray(source.times, dtype=float).copy(),
        "wavelengths": np.asarray(source.wavelengths, dtype=float).copy(),
        "data": cleaned,
        "name": kernel.append_name_suffix(source.name, kernel.PIPELINE_OP_SUFFIX[op]),
        "suffix": kernel.PIPELINE_OP_SUFFIX[op],
    }


def apply_dataset(op, inputs, params):
    """Subtract a background dataset from the signal (v3.4.0 batch binding).

    inputs = [signal, background].  The wavelength axis must match exactly;
    a different time axis is linearly interpolated onto the signal axis
    (values outside the background span stay NaN, never invented).  This is
    the same interpolation used by combine(..., resample="linear").
    """
    if len(inputs) < 2:
        raise ValueError(
            "Background subtraction with a background file needs two inputs: "
            "the signal and the background dataset.")
    signal, background = inputs[0], inputs[1]
    times = np.asarray(signal.times, dtype=float).copy()
    wavelengths = np.asarray(signal.wavelengths, dtype=float).copy()
    data = np.asarray(signal.data, dtype=float)
    bg_times = np.asarray(background.times, dtype=float).ravel()
    bg_data = np.asarray(background.data, dtype=float)
    bg_name = os.path.basename(getattr(background, "name", "") or "?")

    grid = kernel.check_grid(background, signal, times, wavelengths)
    resampled = []
    if grid is None:
        background_matrix = bg_data.copy()
    elif grid.get("kind") == "time":
        background_matrix = kernel.resample_matrix_onto_times(
            bg_times, bg_data, times)
        resampled = [bg_name]
    else:
        raise ValueError(
            "Background file '%s' cannot be subtracted from '%s': %s"
            % (bg_name, os.path.basename(getattr(signal, "name", "") or "?"),
               grid.get("message") or "the grids are incompatible"))

    if background_matrix.shape != data.shape:
        raise ValueError(
            "Background file '%s' produced a %s matrix, but the data is %s."
            % (bg_name, "x".join(str(value) for value in background_matrix.shape),
               "x".join(str(value) for value in data.shape)))
    with np.errstate(invalid="ignore"):
        cleaned = data - background_matrix
    return {
        "op": op,
        "times": times,
        "wavelengths": wavelengths,
        "data": cleaned,
        "name": kernel.append_name_suffix(signal.name, kernel.PIPELINE_OP_SUFFIX[op]),
        "suffix": kernel.PIPELINE_OP_SUFFIX[op],
        "resampled": resampled,
    }
