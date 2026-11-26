# -*- coding: utf-8 -*-
"""Dynamic peak wavelength, energy shift, and FWHM tracking (pure NumPy)."""
import numpy as np

from .kernel import json_safe

HC_EV_NM = 1239.841984
PEAK_POLARITIES = ("max", "min")
PEAK_METHODS = ("parabolic", "centroid", "discrete")
PEAK_OBSERVABLES = (
    "peak_wl_nm",
    "peak_shift_mev",
    "peak_energy_ev",
    "fwhm_nm",
    "fwhm_mev",
)


def _validate_interval(pair, name):
    try:
        lo, hi = float(pair[0]), float(pair[1])
    except (TypeError, ValueError, IndexError) as exc:
        raise ValueError(f"{name} must be a (min, max) pair of numbers.") from exc
    if not (np.isfinite(lo) and np.isfinite(hi)) or lo > hi:
        raise ValueError(f"{name} must be finite and ordered (min <= max).")
    return lo, hi


def _half_max_crossings(wl_band, col, i_star, half):
    """Find interpolated left/right half-maximum wavelengths inside wl_band."""
    n_band = wl_band.size
    if not np.isfinite(col[i_star]) or float(col[i_star]) < half:
        return np.nan, np.nan

    wl_l = np.nan
    for idx in range(i_star - 1, -1, -1):
        val = col[idx]
        if not np.isfinite(val):
            break
        if val <= half:
            v_hi = float(col[idx + 1])
            v_lo = float(val)
            if v_hi == v_lo:
                wl_l = float(wl_band[idx])
            else:
                frac = (half - v_lo) / (v_hi - v_lo)
                wl_l = float(wl_band[idx] + frac * (wl_band[idx + 1] - wl_band[idx]))
            break

    wl_r = np.nan
    for idx in range(i_star + 1, n_band):
        val = col[idx]
        if not np.isfinite(val):
            break
        if val <= half:
            v_hi = float(col[idx - 1])
            v_lo = float(val)
            if v_hi == v_lo:
                wl_r = float(wl_band[idx])
            else:
                frac = (v_hi - half) / (v_hi - v_lo)
                wl_r = float(wl_band[idx - 1] + frac * (wl_band[idx] - wl_band[idx - 1]))
            break

    return wl_l, wl_r


def _lobe_integrated_centroid(wl_band, col, i_star, half):
    """Compute wavelength-interval-integrated centroid over the contiguous >= half lobe."""
    n_band = wl_band.size
    left_idx = i_star
    while left_idx > 0 and np.isfinite(col[left_idx - 1]) and col[left_idx - 1] >= half:
        left_idx -= 1
    right_idx = i_star
    while right_idx < n_band - 1 and np.isfinite(col[right_idx + 1]) and col[right_idx + 1] >= half:
        right_idx += 1

    xs = [float(v) for v in wl_band[left_idx : right_idx + 1]]
    ws = [float(abs(v)) for v in col[left_idx : right_idx + 1]]

    # Include exact linear half-maximum boundary crossings when available so
    # non-uniform sampling at lobe edges does not skew the centroid.
    wl_l, wl_r = _half_max_crossings(wl_band, col, i_star, half)
    if np.isfinite(wl_l) and wl_l < xs[0]:
        xs.insert(0, float(wl_l))
        ws.insert(0, float(abs(half)))
    if np.isfinite(wl_r) and wl_r > xs[-1]:
        xs.append(float(wl_r))
        ws.append(float(abs(half)))

    if len(xs) < 2:
        return float(wl_band[i_star])

    x_arr = np.asarray(xs, dtype=float)
    w_arr = np.asarray(ws, dtype=float)
    dx = np.diff(x_arr)
    area = 0.5 * (w_arr[:-1] + w_arr[1:]) * dx
    # Exact first moment of piecewise-linear interpolant on each [x_k, x_{k+1}]:
    # integral(x * w(x) dx) = (dx / 6) * [w_k*(2*x_k + x_{k+1}) + w_{k+1}*(x_k + 2*x_{k+1})]
    moment = (dx / 6.0) * (
        w_arr[:-1] * (2.0 * x_arr[:-1] + x_arr[1:])
        + w_arr[1:] * (x_arr[:-1] + 2.0 * x_arr[1:])
    )
    total_area = float(np.sum(area))
    if total_area > 0.0 and np.isfinite(total_area):
        return float(np.sum(moment) / total_area)
    return float(wl_band[i_star])


def track_peak_evolution(
    times,
    wavelengths,
    data,
    *,
    wl_range=None,
    polarity="max",
    method="parabolic",
    min_amplitude=None,
    baseline_t_max=0.0,
    snr_sigma=3.0,
    time_range=None,
):
    """Track peak position (nm / eV), amplitude, and FWHM (nm / meV) over delay time.

    Matrix shape convention matches ``Dataset.data``: ``(wavelengths.size, times.size)``.
    Wavelengths inside ``wl_range`` are sorted ascending internally while the output
    1D arrays preserve the caller's ``times`` ordering.
    """
    times = np.asarray(times, dtype=float)
    wavelengths = np.asarray(wavelengths, dtype=float)
    data = np.asarray(data, dtype=float)

    if times.ndim != 1 or times.size == 0:
        raise ValueError("times must be a non-empty 1D array.")
    if wavelengths.ndim != 1 or wavelengths.size == 0:
        raise ValueError("wavelengths must be a non-empty 1D array.")
    if data.ndim != 2 or data.shape != (wavelengths.size, times.size):
        raise ValueError(
            f"data shape {data.shape} must match (wavelengths.size, times.size) "
            f"= ({wavelengths.size}, {times.size})."
        )
    if polarity not in PEAK_POLARITIES:
        raise ValueError(f"polarity must be one of {PEAK_POLARITIES}, got {polarity!r}.")
    if method not in PEAK_METHODS:
        raise ValueError(f"method must be one of {PEAK_METHODS}, got {method!r}.")

    try:
        baseline_t_max_f = float(baseline_t_max)
    except (TypeError, ValueError) as exc:
        raise ValueError("baseline_t_max must be a finite number.") from exc
    if not np.isfinite(baseline_t_max_f):
        raise ValueError("baseline_t_max must be a finite number.")

    try:
        snr_sigma_f = float(snr_sigma)
    except (TypeError, ValueError) as exc:
        raise ValueError("snr_sigma must be a finite non-negative number.") from exc
    if not np.isfinite(snr_sigma_f) or snr_sigma_f < 0.0:
        raise ValueError("snr_sigma must be a finite non-negative number.")

    min_amp_f = None
    if min_amplitude is not None:
        try:
            min_amp_f = float(min_amplitude)
        except (TypeError, ValueError) as exc:
            raise ValueError("min_amplitude must be a finite non-negative number.") from exc
        if not np.isfinite(min_amp_f) or min_amp_f < 0.0:
            raise ValueError("min_amplitude must be a finite non-negative number.")

    finite_wl = wavelengths[np.isfinite(wavelengths)]
    if finite_wl.size == 0:
        raise ValueError("wavelengths contains no finite values.")
    if wl_range is None:
        wl_lo, wl_hi = float(np.min(finite_wl)), float(np.max(finite_wl))
    else:
        wl_lo, wl_hi = _validate_interval(wl_range, "wl_range")

    band_mask = np.isfinite(wavelengths) & (wavelengths >= wl_lo) & (wavelengths <= wl_hi)
    band_indices = np.flatnonzero(band_mask)
    if band_indices.size == 0:
        raise ValueError("No wavelengths fall inside the selected wl_range.")

    wl_order = np.argsort(wavelengths[band_indices], kind="stable")
    band_indices = band_indices[wl_order]
    wl_band = np.array(wavelengths[band_indices], dtype=float, copy=True)
    sub_data = np.array(data[band_indices, :], dtype=float, copy=True)

    if time_range is None:
        t_lo_hi = None
        in_time_range = np.isfinite(times)
    else:
        t_lo, t_hi = _validate_interval(time_range, "time_range")
        t_lo_hi = [t_lo, t_hi]
        in_time_range = np.isfinite(times) & (times >= t_lo) & (times <= t_hi)

    warnings_list = []
    neg_t_mask = np.isfinite(times) & (times < baseline_t_max_f)
    if np.any(neg_t_mask):
        base_vals = sub_data[:, neg_t_mask]
        finite_base = base_vals[np.isfinite(base_vals)]
        if finite_base.size > 0:
            med = float(np.median(finite_base))
            mad = float(np.median(np.abs(finite_base - med)))
            baseline_sigma = 1.4826 * mad
            if baseline_sigma == 0.0:
                baseline_sigma = float(np.std(finite_base))
        else:
            baseline_sigma = 0.0
    else:
        baseline_sigma = 0.0
        if min_amp_f is None:
            warnings_list.append(
                "No negative-delay samples found for baseline noise estimation; baseline_sigma set to 0.0."
            )

    effective_threshold = min_amp_f if min_amp_f is not None else snr_sigma_f * baseline_sigma

    sign = 1.0 if polarity == "max" else -1.0
    signed_sub = sign * sub_data
    n_band, n_t = signed_sub.shape

    peak_wl = np.full(n_t, np.nan, dtype=float)
    peak_ev = np.full(n_t, np.nan, dtype=float)
    peak_shift_mev = np.full(n_t, np.nan, dtype=float)
    peak_amp = np.full(n_t, np.nan, dtype=float)
    peak_amp_raw = np.full(n_t, np.nan, dtype=float)
    fwhm_nm = np.full(n_t, np.nan, dtype=float)
    fwhm_mev = np.full(n_t, np.nan, dtype=float)
    valid_mask = np.zeros(n_t, dtype=bool)

    for j in range(n_t):
        col = signed_sub[:, j]
        finite_mask = np.isfinite(col)
        if not np.any(finite_mask):
            continue
        finite_idx = np.flatnonzero(finite_mask)
        i_star = int(finite_idx[int(np.argmax(col[finite_idx]))])
        s_peak = float(col[i_star])
        raw_amp = float(sub_data[i_star, j])

        wl_p = float(wl_band[i_star])
        amp_p = raw_amp

        if method == "parabolic" and 0 < i_star < n_band - 1:
            if np.isfinite(col[i_star - 1]) and np.isfinite(col[i_star + 1]):
                x0 = float(wl_band[i_star - 1])
                x1 = float(wl_band[i_star])
                x2 = float(wl_band[i_star + 1])
                y0 = float(col[i_star - 1])
                y1 = float(col[i_star])
                y2 = float(col[i_star + 1])
                dx0 = x0 - x1
                dx2 = x2 - x1
                span = x2 - x0
                if dx0 < 0.0 and dx2 > 0.0 and span > 0.0:
                    d01 = (y1 - y0) / (x1 - x0)
                    d12 = (y2 - y1) / (x2 - x1)
                    a = (d12 - d01) / span
                    b = d01 - a * dx0
                    if np.isfinite(a) and np.isfinite(b) and a < 0.0:
                        dx_v = -b / (2.0 * a)
                        if np.isfinite(dx_v):
                            dx_c = float(np.clip(dx_v, dx0, dx2))
                            wl_p = float(x1 + dx_c)
                            s_interp = float(y1 + b * dx_c + a * dx_c * dx_c)
                            amp_p = float(sign * s_interp)
        elif method == "centroid" and s_peak > 0.0:
            wl_p = _lobe_integrated_centroid(wl_band, col, i_star, 0.5 * s_peak)

        peak_amp[j] = amp_p
        peak_amp_raw[j] = raw_amp

        if not (bool(in_time_range[j]) and s_peak > 0.0 and abs(amp_p) >= effective_threshold):
            continue

        valid_mask[j] = True
        peak_wl[j] = wl_p
        peak_ev[j] = HC_EV_NM / wl_p if wl_p > 0.0 else np.nan

        s_ref = float(sign * amp_p)
        if not np.isfinite(s_ref) or s_ref <= 0.0:
            s_ref = s_peak
        wl_l, wl_r = _half_max_crossings(wl_band, col, i_star, 0.5 * s_ref)
        if np.isfinite(wl_l) and np.isfinite(wl_r) and wl_r >= wl_l:
            fwhm_nm[j] = float(wl_r - wl_l)
            if wl_l > 0.0 and wl_r > 0.0:
                fwhm_mev[j] = float(abs(HC_EV_NM / wl_l - HC_EV_NM / wl_r) * 1000.0)

    valid_idx = np.flatnonzero(valid_mask & np.isfinite(peak_ev) & np.isfinite(times))
    if valid_idx.size > 0:
        pos_valid = valid_idx[times[valid_idx] >= 0.0]
        ref_pool = pos_valid if pos_valid.size > 0 else valid_idx
        ref_idx = int(ref_pool[int(np.argmin(times[ref_pool]))])
        ref_ev = float(peak_ev[ref_idx])
        peak_shift_mev[valid_idx] = (peak_ev[valid_idx] - ref_ev) * 1000.0

    n_valid = int(np.count_nonzero(valid_mask))
    n_fwhm_valid = int(np.count_nonzero(np.isfinite(fwhm_nm)))
    if n_valid == 0:
        warnings_list.append("No time points passed the amplitude/sign threshold.")
    elif n_fwhm_valid < n_valid:
        warnings_list.append(
            f"FWHM could not be resolved at {n_valid - n_fwhm_valid} valid point(s) "
            "due to band boundaries or missing values."
        )

    return {
        "times": np.array(times, dtype=float, copy=True),
        "wavelengths": wl_band,
        "band_data": sub_data,
        "wl_range": [float(wl_lo), float(wl_hi)],
        "time_range": t_lo_hi,
        "polarity": polarity,
        "method": method,
        "peak_wl": peak_wl,
        "peak_ev": peak_ev,
        "peak_shift_mev": peak_shift_mev,
        "peak_amp": peak_amp,
        "peak_amp_raw": peak_amp_raw,
        "fwhm_nm": fwhm_nm,
        "fwhm_mev": fwhm_mev,
        "valid_mask": valid_mask,
        "baseline_sigma": float(baseline_sigma),
        "baseline_t_max": baseline_t_max_f,
        "snr_sigma": snr_sigma_f,
        "min_amplitude": min_amp_f,
        "effective_threshold": float(effective_threshold),
        "n_total": int(n_t),
        "n_valid": n_valid,
        "n_fwhm_valid": n_fwhm_valid,
        "warnings": warnings_list,
    }


def peak_tracking_to_json_dict(result):
    """Convert a peak-tracking result dict to JSON-safe primitives."""
    if not isinstance(result, dict):
        raise ValueError("Peak tracking result dict is required.")
    compact = {k: v for k, v in result.items() if k != "band_data"}
    return json_safe(compact)


_OBSERVABLE_SPECS = {
    "peak_wl_nm": ("peak_wl", "nm", "λ_peak", "Peak λ"),
    "peak_shift_mev": ("peak_shift_mev", "meV", "ΔE_peak", "Peak ΔE"),
    "peak_energy_ev": ("peak_ev", "eV", "E_peak", "Peak E"),
    "fwhm_nm": ("fwhm_nm", "nm", "FWHM", "FWHM (nm)"),
    "fwhm_mev": ("fwhm_mev", "meV", "FWHM", "FWHM (meV)"),
}


def build_peak_kinetics_candidate(
    result,
    *,
    observable="peak_wl_nm",
    dataset_name="",
    node_id=None,
    processing=(),
    source_origin="file",
):
    """Build a single-curve KineticsFitDialog candidate from a peak-tracking result."""
    if not isinstance(result, dict):
        raise ValueError("Peak tracking result dict is required.")
    if observable not in _OBSERVABLE_SPECS:
        raise ValueError(
            f"Unsupported observable {observable!r}; expected one of {PEAK_OBSERVABLES}."
        )

    field_name, signal_unit, y_symbol, short_name = _OBSERVABLE_SPECS[observable]
    times = np.asarray(result.get("times", []), dtype=float).ravel()

    if observable == "peak_shift_mev" and "peak_shift_mev" not in result:
        peak_ev = np.asarray(result.get("peak_ev", []), dtype=float).ravel()
        valid_mask = np.asarray(
            result.get("valid_mask", np.isfinite(peak_ev)), dtype=bool
        ).ravel()
        values = np.full(times.shape, np.nan, dtype=float)
        valid_idx = np.flatnonzero(valid_mask & np.isfinite(peak_ev) & np.isfinite(times))
        if valid_idx.size > 0:
            pos_valid = valid_idx[times[valid_idx] >= 0.0]
            ref_pool = pos_valid if pos_valid.size > 0 else valid_idx
            ref_idx = int(ref_pool[int(np.argmin(times[ref_pool]))])
            values[valid_idx] = (peak_ev[valid_idx] - float(peak_ev[ref_idx])) * 1000.0
    else:
        values = np.asarray(result.get(field_name, []), dtype=float).ravel()

    if times.size == 0 or values.shape != times.shape:
        raise ValueError("Peak tracking result contains invalid or mismatched arrays.")

    finite = np.isfinite(times) & np.isfinite(values)
    if not np.any(finite):
        raise ValueError("No valid finite points for the selected observable.")

    wl_range = result.get("wl_range") or [float("nan"), float("nan")]
    wl_lo, wl_hi = float(wl_range[0]), float(wl_range[1])
    polarity = str(result.get("polarity") or "max")
    method = str(result.get("method") or "parabolic")
    label = f"{short_name} [{wl_lo:g}–{wl_hi:g} nm]"
    legend_key = f"peak_tracking:{observable}:{wl_lo:g}-{wl_hi:g}:{polarity}:{method}"
    extraction = {
        "kind": "peak_tracking",
        "observable": observable,
        "range": [wl_lo, wl_hi],
        "polarity": polarity,
        "method": method,
    }
    source = json_safe({
        "label": label,
        "legend_key": legend_key,
        "kind": "peak_tracking",
        "node": node_id,
        "dataset": str(dataset_name or ""),
        "origin": str(source_origin or "file"),
        "extraction": extraction,
        "chirp_mode": "common",
        "time_unit": "ps",
        "unit_scale": 1.0,
        "signal_unit": signal_unit,
        "y_symbol": y_symbol,
        "normalized": False,
        "normalization_factor": 1.0,
        "normalization_reference_ps": None,
        "processing": list(processing or ()),
    })

    finite_t = times[finite]
    range_ps = (float(np.min(finite_t)), float(np.max(finite_t)))
    return {
        "label": label,
        "source": source,
        "times": np.where(np.isfinite(times), times, np.nan),
        "values": np.where(np.isfinite(values), values, np.nan),
        "range_ps": range_ps,
        "default_background": True,
    }
