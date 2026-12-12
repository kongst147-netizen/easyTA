# -*- coding: utf-8 -*-
"""Scaled difference of two datasets on the first dataset's grid."""
import os

import numpy as np

from .. import kernel
from . import polarization


def _interpolate_wavelength_axis(data, source, target):
    """Interpolate each time column without extrapolating."""
    valid = np.isfinite(source)
    if not valid.any():
        raise ValueError("The source wavelength axis has no finite points.")
    order = np.argsort(source[valid])
    xs = source[valid][order]
    keep = np.concatenate(([True], np.diff(xs) > 0))
    xs = xs[keep]
    rows = data[valid][order][keep]
    if xs.size < 2:
        raise ValueError("At least two distinct wavelengths are needed.")
    output = np.full((target.size, data.shape[1]), np.nan, dtype=float)
    for column in range(data.shape[1]):
        output[:, column] = np.interp(target, xs, rows[:, column],
                                      left=np.nan, right=np.nan)
    return output


def prepare_pair(dataset_a, dataset_b, *, t0_b_ps=0.):
    """Copy A and align B to A's wavelength and time axes for comparison."""
    if any(getattr(ds, "ratio_label", "") for ds in (dataset_a, dataset_b)):
        raise ValueError("Select two absorbance channels, not P or r.")
    times_a = np.asarray(dataset_a.times, dtype=float).ravel()
    wavelengths_a = np.asarray(dataset_a.wavelengths, dtype=float).ravel()
    data_a = np.asarray(dataset_a.data, dtype=float)
    times_b = np.asarray(dataset_b.times, dtype=float).ravel()
    shift = float(t0_b_ps)
    if not np.isfinite(shift):
        raise ValueError("Relative T0 must be finite.")
    wavelengths_b = np.asarray(dataset_b.wavelengths, dtype=float).ravel()
    data_b = np.asarray(dataset_b.data, dtype=float)
    if data_a.shape != (wavelengths_a.size, times_a.size):
        raise ValueError("Dataset A matrix does not match its axes.")
    if data_b.shape != (wavelengths_b.size, times_b.size):
        raise ValueError("Dataset B matrix does not match its axes.")
    if times_a.size < 2 or wavelengths_a.size < 2:
        raise ValueError("Dataset A needs at least two times and wavelengths.")

    if shift:
        times_b = kernel.shifted_time_axis(times_b, shift)
        # Avoid dropping a shared endpoint when e.g. 0.3 - 0.1 rounds below 0.2.
        ref = np.sort(times_a[np.isfinite(times_a)])
        if ref.size < 2 or times_b.size < 2:
            raise ValueError("No time overlap after shifting B.")
        adjacent = np.searchsorted(ref, times_b)
        for indices in (adjacent-1, adjacent):
            candidate = ref[np.clip(indices, 0, ref.size-1)]
            tolerance = 4 * np.finfo(float).eps * np.maximum(abs(shift), abs(candidate))
            same = abs(times_b - candidate) <= tolerance
            times_b[same] = candidate[same]
        if times_b.min() > ref[-1] or times_b.max() < ref[0]:
            raise ValueError("No time overlap after shifting B.")

    resampled = False
    if not np.array_equal(wavelengths_b, wavelengths_a):
        data_b = _interpolate_wavelength_axis(data_b, wavelengths_b, wavelengths_a)
        resampled = True
    if not np.array_equal(times_b, times_a):
        data_b = kernel.resample_matrix_onto_times(times_b, data_b, times_a)
        resampled = True
    else:
        data_b = data_b.copy()
    return {
        "times": times_a,
        "wavelengths": wavelengths_a,
        "data_a": data_a.copy(),
        "data_b": data_b,
        "t0_b_ps": shift,
        "resampled": resampled,
        "nan_cells": int(np.isnan(data_b).sum()),
        "total_cells": int(data_b.size),
    }


def difference_matrix(data_a, data_b, scale_a=1.0, scale_b=1.0):
    """Element-wise scale_a * A - scale_b * B (float64, NaN-preserving)."""
    left = np.asarray(data_a, dtype=float)
    right = np.asarray(data_b, dtype=float)
    if left.shape != right.shape:
        raise ValueError("The two matrices have different shapes.")
    try:
        factor_a = float(scale_a)
        factor_b = float(scale_b)
    except (TypeError, ValueError):
        raise ValueError("Scale factors must be numbers.")
    if not (np.isfinite(factor_a) and np.isfinite(factor_b)):
        raise ValueError("Scale factors must be finite numbers.")
    with np.errstate(invalid="ignore"):
        return factor_a * left - factor_b * right


def result_from_pair(pair, inputs, params):
    """Use the same calculation for the preview and a recorded step."""
    dataset_a, dataset_b = inputs
    if pair.get("t0_b_ps", 0.) != float(params.get("t0_b_ps", 0.)):
        raise ValueError("Pair and recorded T0 do not match.")
    scale_a = params.get("scale_a", 1.0)
    scale_b = params.get("scale_b", 1.0)
    output = params.get("output", "difference")
    if output not in polarization.OUTPUTS.get(params.get("mode", "normal"), ()):
        raise ValueError("Invalid mode or output.")
    if output == "difference":
        data = difference_matrix(pair["data_a"], pair["data_b"], scale_a, scale_b)
    else:
        data = polarization.calculate(pair["data_a"], pair["data_b"], params)
    name = "Scaled Difference (%g × %s − %g × %s).csv" % (
        float(scale_a), os.path.splitext(dataset_a.name)[0],
        float(scale_b), os.path.splitext(dataset_b.name)[0])
    if output != "difference" or params.get("mode", "normal") != "normal":
        name = "%s %s (%s, %s).csv" % (
            params.get("mode", "normal").title(), output, dataset_a.name, dataset_b.name)
    result = {
        "op": "scaled_difference",
        "ratio_label": polarization.RATIOS.get(output, ""),
        "times": pair["times"],
        "wavelengths": pair["wavelengths"],
        "data": data,
        "name": name,
        "suffix": kernel.PIPELINE_OP_SUFFIX["scaled_difference"],
        "resampled": [dataset_b.name] if pair["resampled"] else [],
    }
    if output in polarization.RATIOS:
        # Keep channel references for ratios of window means. Only an aligned
        # second channel needs extra storage. Replay rebuilds these references.
        result["ratio_channels"] = (
            dataset_a.data, pair["data_b"] if pair["resampled"] else dataset_b.data,
            dict(params))
    return result


def apply(inputs, params):
    if len(inputs) != 2:
        raise ValueError("Scaled difference needs two input datasets.")
    pair = prepare_pair(*inputs, t0_b_ps=params.get("t0_b_ps", 0.))
    return result_from_pair(pair, inputs, params)
