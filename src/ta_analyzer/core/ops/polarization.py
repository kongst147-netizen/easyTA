"""Shared two-channel calculations. All input amplitudes and cutoffs are in OD."""
import numpy as np


ROLES = {"normal": ("A", "B"), "circular": ("Co", "Cross"),
         "linear": ("Parallel", "Perpendicular")}
COMMON = ("difference", "sum", "average")
OUTPUTS = {"normal": COMMON, "circular": COMMON + ("polarization",),
           "linear": COMMON + ("anisotropy", "isotropic")}
RATIOS = {"polarization": "P", "anisotropy": "r"}


def calculate(a, b, params):
    mode = params.get("mode", "normal")
    output = params.get("output", "difference")
    if output not in OUTPUTS.get(mode, ()):
        raise ValueError("Invalid mode or output.")
    sa, sb = float(params.get("scale_a", 1)), float(params.get("scale_b", 1))
    floor = float(params.get("threshold_od", 0))
    if not np.isfinite([sa, sb, floor]).all() or floor < 0:
        raise ValueError("Use finite coefficients and a non-negative threshold.")
    a, b = np.asarray(a, float), np.asarray(b, float)
    if a.shape != b.shape:
        raise ValueError("Mismatched channel shapes.")
    with np.errstate(invalid="ignore", over="ignore", divide="ignore"):
        x, y = a * sa, b * sb
        if output == "difference":
            result = x - y
        elif output in RATIOS:
            den = x + (2 * y if output == "anisotropy" else y)
            valid = np.isfinite(den) & (np.abs(den) > floor)
            result = np.divide(x - y, den, out=np.full_like(den, np.nan), where=valid)
        elif output == "isotropic":
            result = (x + 2 * y) / 3
        else:
            result = (x + y) / (2 if output == "average" else 1)
    return np.where(np.isfinite(result), result, np.nan)


def paired_mean(a, b, axis):
    """Use the same finite support for both channels before forming a ratio."""
    valid = np.isfinite(a) & np.isfinite(b)
    count = valid.sum(axis=axis)
    def mean(matrix):
        total = np.sum(matrix, where=valid, axis=axis, dtype=float)
        return np.divide(total, count, out=np.full_like(total, np.nan), where=count > 0)
    return mean(a), mean(b)


def region_samples(pair, region):
    """Select a closed rectangle in physical coordinates, without extrapolation."""
    wl0, wl1, t0, t1 = map(float, region)
    if not np.isfinite(region).all() or wl0 > wl1 or t0 > t1:
        raise ValueError("Invalid bounds.")
    wl, t = pair["wavelengths"], pair["times"]
    ix = np.ix_((wl >= wl0) & (wl <= wl1), (t >= t0) & (t <= t1))
    a, b = pair["data_a"][ix], pair["data_b"][ix]
    valid = np.isfinite(a) & np.isfinite(b)
    if not valid.any():
        raise ValueError("No paired samples.")
    return a[valid], b[valid]


def calibrate(pair, region, method, scale_a=1.):
    a, b = region_samples(pair, region)
    if method == "mean":
        numerator, denominator = a.sum(), b.sum()
        limit = 1e-12 * np.abs(b).sum()
    elif method == "least_squares":
        numerator, denominator = a @ b, b @ b
        limit = np.finfo(float).tiny
    else:
        raise ValueError("Unknown calibration method.")
    if not np.isfinite([scale_a, numerator, denominator]).all() or abs(denominator) <= limit:
        raise ValueError("Unstable calibration denominator.")
    value = float(scale_a * numerator / denominator)
    if not np.isfinite(value) or not scale_a:
        raise ValueError("Invalid gain.")
    return value


def residual_stats(pair, region, scale_a, scale_b):
    a, b = region_samples(pair, region)
    residual = scale_a * a - scale_b * b
    return int(a.size), float(residual.mean()), float(np.sqrt(np.mean(residual ** 2)))
