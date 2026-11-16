# -*- coding: utf-8 -*-
"""平均 / 求和 / 相减（v1 main.py:1595-1610 原样语义）。"""
from .. import kernel


def apply(op, inputs, params):
    tolerance = params.get("time_tolerance")
    tolerance = (kernel.TIME_AXIS_TOLERANCE_PS if tolerance is None
                 else float(tolerance))
    times, wavelengths, data, resampled = kernel.combine_dataset_matrices(
        inputs, kernel.COMBINE_MODES[op], tolerance, params.get("resample", "off"))
    return {
        "op": op,
        "times": times,
        "wavelengths": wavelengths,
        "data": data,
        "name": "%s (%d files)" % (kernel.COMBINE_METHOD_LABELS[op].split(" (")[0],
                                   len(inputs)),
        "suffix": kernel.PIPELINE_OP_SUFFIX[op],
        "resampled": resampled,
    }
