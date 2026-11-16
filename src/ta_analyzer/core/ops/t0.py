# -*- coding: utf-8 -*-
"""时间零点平移（v1 main.py:1656-1665 原样语义）。"""
import os

import numpy as np

from .. import kernel


def apply(op, source, params):
    suffix = kernel.PIPELINE_OP_SUFFIX[op]
    return {
        "op": op,
        "times": kernel.shifted_time_axis(source.times, params.get("t0", 0.0)),
        "wavelengths": np.asarray(source.wavelengths, dtype=float).copy(),
        "data": np.asarray(source.data, dtype=float).copy(),
        "name": os.path.splitext(str(source.name))[0] + suffix,
        "suffix": suffix,
    }
