# -*- coding: utf-8 -*-
"""Colour limits for scaled difference previews."""
import numpy as np

from ..core.ops.difference import difference_matrix, prepare_pair  # noqa: F401


def robust_limits(data, symmetric=False):
    """Colour limits for a heat map (1/99 percentiles of finite cells).

    symmetric=True returns (-lim, +lim) so the difference map is centred on 0.
    """
    values = np.asarray(data, dtype=float)
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return (-1.0, 1.0) if symmetric else (0.0, 1.0)
    low, high = np.percentile(finite, (1.0, 99.0))
    if symmetric:
        limit = float(max(abs(low), abs(high)))
        if not np.isfinite(limit) or limit <= 0.0:
            return (-1.0, 1.0)
        return (-limit, limit)
    low = float(low)
    high = float(high)
    if not np.isfinite(low) or not np.isfinite(high):
        return (float(finite.min()), float(finite.max()))
    if high <= low:
        span = max(abs(low), 1.0) * 1e-3
        return (low - span, high + span)
    return (low, high)
