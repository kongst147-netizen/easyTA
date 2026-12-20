# -*- coding: utf-8 -*-
"""Wavelength/time cropping and automatic edge-noise detection (zero Qt)."""
import math
import os

import numpy as np

from .. import kernel


def wavelength_noise_profile(wavelengths, times, data, *, pre_zero_t_max=0.0):
    """Compute per-wavelength NaN fraction and robust noise estimate (OD).

    Always returns arrays sorted by ascending wavelength alongside the sorted
    wavelength indices mapping back to the original array.
    """
    wl = np.asarray(wavelengths, dtype=float).ravel()
    t = np.asarray(times, dtype=float).ravel()
    mat = np.asarray(data, dtype=float)
    if mat.ndim != 2 or mat.shape[0] != wl.size or mat.shape[1] != t.size:
        raise ValueError("Data matrix shape must match (len(wavelengths), len(times)).")
    if wl.size == 0:
        return {
            "order": np.array([], dtype=int),
            "wavelengths": np.array([], dtype=float),
            "nan_fraction": np.array([], dtype=float),
            "sigma_od": np.array([], dtype=float),
            "pre_zero_frames": 0,
            "used_pre_zero": False,
        }

    order = np.argsort(wl)
    wl_s = wl[order]
    mat_s = mat[order, :]
    nan_frac = np.mean(~np.isfinite(mat_s), axis=1) if t.size else np.ones(wl.size, dtype=float)

    pre_mask = np.isfinite(t) & (t < float(pre_zero_t_max))
    n_pre = int(np.count_nonzero(pre_mask))
    used_pre = n_pre >= 4
    sample = mat_s[:, pre_mask] if used_pre else mat_s
    sigma = np.full(wl_s.size, np.nan, dtype=float)

    for i in range(wl_s.size):
        row = sample[i]
        finite = row[np.isfinite(row)]
        if finite.size < 2:
            continue
        if used_pre:
            med = float(np.median(finite))
            mad_level = 1.4826 * float(np.median(np.abs(finite - med)))
            diffs = np.diff(finite)
            mad_diff = (1.4826 * float(np.median(np.abs(diffs - float(np.median(diffs))))) / math.sqrt(2.0)) if diffs.size else 0.0
            sigma[i] = max(mad_level, mad_diff)
        else:
            diffs = np.diff(finite)
            if diffs.size:
                sigma[i] = 1.4826 * float(np.median(np.abs(diffs - float(np.median(diffs))))) / math.sqrt(2.0)

    return {
        "order": order,
        "wavelengths": wl_s,
        "nan_fraction": nan_frac,
        "sigma_od": sigma,
        "pre_zero_frames": n_pre,
        "used_pre_zero": used_pre,
    }


def detect_edge_noise_bounds(
    wavelengths,
    times,
    data,
    *,
    noise_ratio=4.0,
    max_nan_fraction=0.25,
    pre_zero_t_max=0.0,
    min_keep_fraction=0.25,
    min_keep_points=5,
):
    """Detect noisy or NaN-heavy blue/red spectral edges and return clean bounds.

    Only trims from the left and right edges (never drops interior bands).
    """
    noise_ratio = float(noise_ratio)
    max_nan_fraction = float(max_nan_fraction)
    if not np.isfinite(noise_ratio) or noise_ratio <= 1.0:
        raise ValueError("noise_ratio must be a finite number > 1.0.")
    if not np.isfinite(max_nan_fraction) or not (0.0 <= max_nan_fraction <= 1.0):
        raise ValueError("max_nan_fraction must be between 0.0 and 1.0.")

    profile = wavelength_noise_profile(
        wavelengths, times, data, pre_zero_t_max=pre_zero_t_max
    )
    wl_s = profile["wavelengths"]
    nan_frac = profile["nan_fraction"]
    sigma = profile["sigma_od"]
    n_wl = int(wl_s.size)

    if n_wl == 0:
        return {
            "wl_min": None,
            "wl_max": None,
            "orig_wl_min": None,
            "orig_wl_max": None,
            "n_wavelengths_orig": 0,
            "n_wavelengths_kept": 0,
            "trimmed_left_count": 0,
            "trimmed_right_count": 0,
            "trimmed": False,
            "ref_noise_od": None,
            "ref_noise_mod": None,
            "noise_ratio": noise_ratio,
            "max_nan_fraction": max_nan_fraction,
            "pre_zero_frames": profile["pre_zero_frames"],
            "used_pre_zero": profile["used_pre_zero"],
            "reason": "empty",
        }

    orig_lo = float(wl_s[0])
    orig_hi = float(wl_s[-1])
    mat = np.asarray(data, dtype=float)
    finite_mat = mat[np.isfinite(mat)]
    max_abs = float(np.max(np.abs(finite_mat))) if finite_mat.size else 0.0

    valid_for_ref = (nan_frac <= max_nan_fraction) & np.isfinite(sigma)
    mid_lo = n_wl // 4
    mid_hi = max(mid_lo + 1, (3 * n_wl) // 4)
    mid_slice = valid_for_ref[mid_lo:mid_hi]
    if np.any(mid_slice):
        ref_noise = float(np.nanmedian(sigma[mid_lo:mid_hi][mid_slice]))
    elif np.any(valid_for_ref):
        ref_noise = float(np.nanmedian(sigma[valid_for_ref]))
    else:
        ref_noise = float("nan")

    if not np.isfinite(ref_noise):
        return {
            "wl_min": orig_lo,
            "wl_max": orig_hi,
            "orig_wl_min": orig_lo,
            "orig_wl_max": orig_hi,
            "n_wavelengths_orig": n_wl,
            "n_wavelengths_kept": n_wl,
            "trimmed_left_count": 0,
            "trimmed_right_count": 0,
            "trimmed": False,
            "ref_noise_od": None,
            "ref_noise_mod": None,
            "noise_ratio": noise_ratio,
            "max_nan_fraction": max_nan_fraction,
            "pre_zero_frames": profile["pre_zero_frames"],
            "used_pre_zero": profile["used_pre_zero"],
            "reason": "no_reference_noise",
        }

    floor = 1e-12 * max_abs if max_abs > 0.0 else 0.0
    eff_ref = max(ref_noise, floor)
    threshold = noise_ratio * eff_ref if eff_ref > 0.0 else float("inf")
    clean = (nan_frac <= max_nan_fraction) & np.isfinite(sigma) & (sigma <= threshold)

    run_len = min(3, max(1, n_wl // 20))

    left = None
    for i in range(0, n_wl - run_len + 1):
        if bool(np.all(clean[i:i + run_len])):
            left = i
            break

    right = None
    for i in range(n_wl - 1, run_len - 2, -1):
        if bool(np.all(clean[i - run_len + 1:i + 1])):
            right = i
            break

    min_keep = max(int(min_keep_points), int(math.ceil(n_wl * float(min_keep_fraction))))
    if left is None or right is None or right < left or (right - left + 1) < min_keep:
        return {
            "wl_min": orig_lo,
            "wl_max": orig_hi,
            "orig_wl_min": orig_lo,
            "orig_wl_max": orig_hi,
            "n_wavelengths_orig": n_wl,
            "n_wavelengths_kept": n_wl,
            "trimmed_left_count": 0,
            "trimmed_right_count": 0,
            "trimmed": False,
            "ref_noise_od": float(ref_noise),
            "ref_noise_mod": float(ref_noise * 1000.0),
            "noise_ratio": noise_ratio,
            "max_nan_fraction": max_nan_fraction,
            "pre_zero_frames": profile["pre_zero_frames"],
            "used_pre_zero": profile["used_pre_zero"],
            "reason": "insufficient_clean_span",
        }

    kept = int(right - left + 1)
    trimmed = (left > 0) or (right < n_wl - 1)
    return {
        "wl_min": float(wl_s[left]),
        "wl_max": float(wl_s[right]),
        "orig_wl_min": orig_lo,
        "orig_wl_max": orig_hi,
        "n_wavelengths_orig": n_wl,
        "n_wavelengths_kept": kept,
        "trimmed_left_count": int(left),
        "trimmed_right_count": int(n_wl - 1 - right),
        "trimmed": bool(trimmed),
        "ref_noise_od": float(ref_noise),
        "ref_noise_mod": float(ref_noise * 1000.0),
        "noise_ratio": noise_ratio,
        "max_nan_fraction": max_nan_fraction,
        "pre_zero_frames": profile["pre_zero_frames"],
        "used_pre_zero": profile["used_pre_zero"],
    }


def _optional_float(value, name):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a number.")
    val = float(value)
    if not np.isfinite(val):
        raise ValueError(f"{name} must be a finite number.")
    return val


def _slice_2d_opt(arr, wl_mask, t_mask):
    if arr is None:
        return None
    mat = np.asarray(arr, dtype=float)
    if mat.ndim == 2 and mat.shape[0] == wl_mask.size and mat.shape[1] == t_mask.size:
        return mat[wl_mask, :][:, t_mask].copy()
    return None


def _slice_1d_wl_opt(arr, wl_mask):
    if arr is None:
        return None
    vec = np.asarray(arr, dtype=float)
    if vec.ndim == 1 and vec.size == wl_mask.size:
        return vec[wl_mask].copy()
    return None


def apply(op, source, params):
    """Crop a dataset along wavelength and/or time axes."""
    params = params if isinstance(params, dict) else {}
    wavelengths = np.asarray(source.wavelengths, dtype=float)
    times = np.asarray(source.times, dtype=float)
    data = np.asarray(source.data, dtype=float)

    wl_min = _optional_float(params.get("wl_min"), "wl_min")
    wl_max = _optional_float(params.get("wl_max"), "wl_max")
    t_min = _optional_float(params.get("t_min"), "t_min")
    t_max = _optional_float(params.get("t_max"), "t_max")

    if bool(params.get("auto_edge_noise")) and wl_min is None and wl_max is None:
        det = detect_edge_noise_bounds(
            wavelengths,
            times,
            data,
            noise_ratio=float(params.get("noise_ratio", 4.0)),
            max_nan_fraction=float(params.get("max_nan_fraction", 0.25)),
            pre_zero_t_max=float(params.get("pre_zero_t_max", 0.0)),
        )
        wl_min = det["wl_min"]
        wl_max = det["wl_max"]

    if wl_min is not None and wl_max is not None and wl_min > wl_max:
        wl_min, wl_max = wl_max, wl_min
    if t_min is not None and t_max is not None and t_min > t_max:
        t_min, t_max = t_max, t_min

    wl_mask = np.ones(wavelengths.size, dtype=bool)
    if wl_min is not None:
        wl_mask &= np.isfinite(wavelengths) & (wavelengths >= wl_min)
    if wl_max is not None:
        wl_mask &= np.isfinite(wavelengths) & (wavelengths <= wl_max)

    t_mask = np.ones(times.size, dtype=bool)
    if t_min is not None:
        t_mask &= np.isfinite(times) & (times >= t_min)
    if t_max is not None:
        t_mask &= np.isfinite(times) & (times <= t_max)

    n_wl = int(np.count_nonzero(wl_mask))
    n_t = int(np.count_nonzero(t_mask))
    if n_wl < 2:
        raise ValueError(f"Crop leaves fewer than 2 wavelengths ({n_wl}).")
    if n_t < 2:
        raise ValueError(f"Crop leaves fewer than 2 time points ({n_t}).")

    suffix = kernel.PIPELINE_OP_SUFFIX[op]
    result = {
        "op": op,
        "times": times[t_mask].copy(),
        "wavelengths": wavelengths[wl_mask].copy(),
        "data": data[wl_mask, :][:, t_mask].copy(),
        "name": os.path.splitext(str(source.name))[0] + suffix,
        "suffix": suffix,
    }
    common = _slice_2d_opt(getattr(source, "chirp_common_data", None), wl_mask, t_mask)
    if common is not None:
        result["chirp_common_data"] = common
    indiv = _slice_2d_opt(getattr(source, "chirp_individual_data", None), wl_mask, t_mask)
    if indiv is not None:
        result["chirp_individual_data"] = indiv
    indiv_t = _slice_2d_opt(getattr(source, "chirp_individual_times", None), wl_mask, t_mask)
    if indiv_t is not None:
        result["chirp_individual_times"] = indiv_t
    t0_curve = _slice_1d_wl_opt(getattr(source, "chirp_t0_curve", None), wl_mask)
    if t0_curve is not None:
        result["chirp_t0_curve"] = t0_curve
    return result
