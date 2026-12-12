# -*- coding: utf-8 -*-
"""平均曲线产物（v3.7.0）。

批处理的「平均动力学 / 平均光谱」与主界面的 Average Wavelength Kinetics /
Average Time Spectrum 共用这里的数值实现：在包含端点的轴范围内做 nanmean，
x 轴沿用完整轴（与 v1 average_* 的数值/标签逐字节一致）。

只依赖 numpy，可被 GUI、core.batch 与 headless CLI 共用。
"""
import warnings

import numpy as np

KINETICS = "kinetics"
SPECTRUM = "spectrum"
AVERAGE_KINDS = (KINETICS, SPECTRUM)


def _nanmean(values, axis):
    """nanmean without the all-NaN RuntimeWarning noise (same numbers)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        return np.nanmean(values, axis=axis)


def range_from_values(values, lo=None, hi=None):
    """Clamp an optional [lo, hi] request to the finite span of an axis.

    Used for defaults only (e.g. "use this dataset's range"); the recorded
    ranges stay exactly as the user entered them.
    """
    values = np.asarray(values, dtype=float).ravel()
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        raise ValueError("The axis has no finite points to average over.")
    low, high = float(np.min(finite)), float(np.max(finite))
    lo = low if lo is None else float(lo)
    hi = high if hi is None else float(hi)
    if lo > hi:
        lo, hi = hi, lo
    lo = max(lo, low)
    hi = min(hi, high)
    if lo > hi:
        raise ValueError("The requested range is outside the axis span.")
    return lo, hi


def average_kinetics_curve(times, wavelengths, data, wl_min, wl_max):
    """Kinetics averaged over a wavelength range (nanmean of the rows)."""
    times = np.asarray(times, dtype=float).ravel()
    wavelengths = np.asarray(wavelengths, dtype=float).ravel()
    data = np.asarray(data, dtype=float)
    lo, hi = float(wl_min), float(wl_max)
    if data.ndim != 2 or data.shape[0] != wavelengths.size:
        raise ValueError("The data matrix does not match its wavelength axis.")
    mask = (wavelengths >= lo) & (wavelengths <= hi)
    points = int(np.count_nonzero(mask))
    if points == 0:
        raise ValueError("No wavelength points between %g and %g nm."
                         % (lo, hi))
    return {
        "kind": KINETICS,
        "x": times.copy(),
        "y": _nanmean(data[mask, :], axis=0),
        "label": "%.1f\u2013%.1f nm avg" % (lo, hi),
        "points": points,
        "range": [lo, hi],
        "wavelength_min": lo,
        "wavelength_max": hi,
    }


def average_spectrum_curve(times, wavelengths, data, t_min, t_max):
    """Spectrum averaged over a time range (nanmean of the columns)."""
    times = np.asarray(times, dtype=float).ravel()
    wavelengths = np.asarray(wavelengths, dtype=float).ravel()
    data = np.asarray(data, dtype=float)
    lo, hi = float(t_min), float(t_max)
    if data.ndim != 2 or data.shape[1] != times.size:
        raise ValueError("The data matrix does not match its time axis.")
    mask = (times >= lo) & (times <= hi)
    points = int(np.count_nonzero(mask))
    if points == 0:
        raise ValueError("No time points between %g and %g ps." % (lo, hi))
    return {
        "kind": SPECTRUM,
        "x": wavelengths.copy(),
        "y": _nanmean(data[:, mask], axis=1),
        "label": "%.2f\u2013%.2f ps avg" % (lo, hi),
        "points": points,
        "range": [lo, hi],
        "time_min": lo,
        "time_max": hi,
    }


def _channel_average(dataset, product, axis):
    channels = getattr(dataset, "ratio_channels", None)
    if channels is not None:
        from .ops.polarization import calculate, paired_mean

        a, b, params = channels
        coords = dataset.wavelengths if axis == 0 else dataset.times
        lo, hi = product["range"]
        mask = (coords >= lo) & (coords <= hi)
        sl = (mask, slice(None)) if axis == 0 else (slice(None), mask)
        x, y = paired_mean(a[sl], b[sl], axis)
        product["y"] = calculate(x, y, params)
    return product


def average_dataset_kinetics(dataset, lo, hi):
    """Wrapper: average a Dataset over a wavelength range."""
    product = average_kinetics_curve(dataset.times, dataset.wavelengths,
                                     dataset.data, lo, hi)
    return _channel_average(dataset, product, 0)


def average_dataset_spectrum(dataset, lo, hi):
    """Wrapper: average a Dataset over a time range."""
    product = average_spectrum_curve(dataset.times, dataset.wavelengths,
                                     dataset.data, lo, hi)
    return _channel_average(dataset, product, 1)


def product_label(kind, lo, hi):
    """Default label of an average product (matches the recorded labels)."""
    if kind == KINETICS:
        return "%.1f\u2013%.1f nm avg" % (float(lo), float(hi))
    return "%.2f\u2013%.2f ps avg" % (float(lo), float(hi))


def write_average_csv(path, product):
    """Write one average with its own physical x axis and raw signal."""
    axis = "time_ps" if product["kind"] == KINETICS else "wavelength_nm"
    np.savetxt(path, np.column_stack((product["x"], product["y"])),
               delimiter=",", header=axis + ",deltaA", comments="", fmt="%.8g")


def write_curves_csv(path, curves):
    """Write average curves side by side in one CSV (NaN padded).

    Each item is a dict with x/y/label.  The first curve's x axis defines the
    rows; shorter/longer curves are aligned by index with NaN outside their
    span so no value is invented.
    """
    curves = [item for item in (curves or []) if item is not None]
    if not curves:
        raise ValueError("There are no curves to write.")
    x = np.asarray(curves[0].get("x"), dtype=float).ravel()
    rows = x.size
    column_labels = []
    columns = []
    for item in curves:
        y = np.asarray(item.get("y"), dtype=float).ravel()
        label = str(item.get("label") or "curve")
        column_labels.append(label)
        padded = np.full(rows, np.nan, dtype=float)
        shared = min(rows, y.size)
        padded[:shared] = y[:shared]
        columns.append(padded)
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        handle.write(",".join(["x"] + column_labels) + "\n")
        for index in range(rows):
            values = ["%.8g" % x[index]]
            for column in columns:
                value = column[index]
                values.append("" if not np.isfinite(value) else "%.8g" % value)
            handle.write(",".join(values) + "\n")
    return path
