# -*- coding: utf-8 -*-
"""Shared Qt-free runner wrappers for easyTA analysis engines.

Provides clean, JSON-safe entry points (with optional CSV export) for:
1. Interval-averaged kinetics / spectrum extraction (`core.averages`)
2. Single-curve multi-exponential kinetics fitting (`core.kinetics`)
3. Global multi-wavelength kinetics fitting & SVD preview (`core.global_kinetics`)
4. Two-channel polarization / anisotropy decay fitting (`core.spin`)
5. Peak shift & FWHM broadening tracking (`core.peak_tracking`)
6. Power dependence & fluence / cross-section fitting (`core.power`)
7. Multiexciton & Auger lifetime analysis (`core.multiexciton`)
"""
import csv
import os

import numpy as np

from . import averages as averages_core
from . import global_kinetics as global_core
from . import kinetics as kinetics_core
from . import multiexciton as mx_core
from . import peak_tracking as peak_core
from . import power as power_core
from . import spin as spin_core
from .kernel import json_safe
from .ops import difference as diff_op


def _ensure_parent_dir(path):
    abs_path = os.path.abspath(str(path))
    parent = os.path.dirname(abs_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    return abs_path


def _clean_float(val):
    if val is None:
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if np.isfinite(num) else None


def run_average_extract(dataset, *, kind="kinetics", lo, hi, out_csv=None, include_arrays=False):
    """Extract a wavelength-averaged kinetics or time-averaged spectrum curve."""
    norm_kind = str(kind or "kinetics").strip().lower()
    lo_f, hi_f = sorted((float(lo), float(hi)))
    if norm_kind in ("kinetics", "tr", "wavelength"):
        product = averages_core.average_dataset_kinetics(dataset, lo_f, hi_f)
        norm_kind = "kinetics"
    elif norm_kind in ("spectrum", "bl", "time"):
        product = averages_core.average_dataset_spectrum(dataset, lo_f, hi_f)
        norm_kind = "spectrum"
    else:
        raise ValueError(f"Unsupported average kind: {kind!r} (expected 'kinetics' or 'spectrum').")

    written = None
    if out_csv:
        written = _ensure_parent_dir(out_csv)
        averages_core.write_average_csv(written, product)

    x_arr = np.asarray(product["x"], dtype=float).ravel()
    y_arr = np.asarray(product["y"], dtype=float).ravel()
    summary = {
        "kind": norm_kind,
        "label": product["label"],
        "lo": lo_f,
        "hi": hi_f,
        "points": int(product["points"]),
        "n_samples": int(x_arr.size),
        "out_csv": written,
    }
    if include_arrays:
        summary["x"] = json_safe(x_arr)
        summary["y"] = json_safe(y_arr)
    return summary


def run_kinetics_fit(
    dataset,
    *,
    wavelength=None,
    wl_range=None,
    components=1,
    range_ps=None,
    exclude_ps=None,
    irf=False,
    background=False,
    t0=0.0,
    fwhm=None,
    fix_t0=True,
    fix_fwhm=False,
    params=None,
    out_csv=None,
    include_arrays=False,
):
    """Run single-curve 1-3 exponential kinetics fit on a Dataset."""
    wl_axis = np.asarray(dataset.wavelengths, dtype=float).ravel()
    t_axis = np.asarray(dataset.times, dtype=float).ravel()
    data = np.asarray(dataset.data, dtype=float)

    if wl_range is not None:
        lo_w, hi_w = sorted((float(wl_range[0]), float(wl_range[1])))
        product = averages_core.average_dataset_kinetics(dataset, lo_w, hi_w)
        times = np.asarray(product["x"], dtype=float).ravel()
        values = np.asarray(product["y"], dtype=float).ravel()
        trace_label = product["label"]
        extraction = {"profile": "tr", "range": [lo_w, hi_w], "points": int(product["points"])}
    else:
        if wavelength is None:
            idx = wl_axis.size // 2
        else:
            idx = int(np.argmin(np.abs(wl_axis - float(wavelength))))
        chosen_wl = float(wl_axis[idx])
        times = t_axis.copy()
        values = data[idx, :].copy()
        trace_label = f"{chosen_wl:.4g} nm"
        extraction = {"profile": "tr", "wavelength_nm": chosen_wl, "index": idx}

    t0_f = float(t0)
    fit_params = {"t0": {"initial": t0_f, "fixed": bool(fix_t0)}}
    if irf and fwhm is not None:
        fit_params["fwhm"] = {"initial": float(fwhm), "fixed": bool(fix_fwhm)}
    if isinstance(params, dict):
        for name, spec in params.items():
            if isinstance(spec, dict):
                fit_params[str(name)] = dict(spec)

    if range_ps is not None:
        eff_range = [float(range_ps[0]), float(range_ps[1])]
    elif not irf:
        eff_bounds = kinetics_core.default_tail_range(times, values, min_time=t0_f)
        if eff_bounds is None or eff_bounds[0] >= eff_bounds[1]:
            raise ValueError(f"No usable time points >= t0 ({t0_f} ps) for tail fit.")
        eff_range = [eff_bounds[0], eff_bounds[1]]
    else:
        valid_t = times[np.isfinite(times)]
        eff_range = [float(valid_t.min()), float(valid_t.max())]

    settings = {
        "components": int(components),
        "background": bool(background),
        "irf": bool(irf),
        "range_ps": eff_range,
        "exclude_ps": [list(map(float, pair)) for pair in (exclude_ps or ())],
        "params": fit_params,
    }
    result = kinetics_core.fit_kinetics(times, values, settings)

    written = None
    if out_csv:
        written = _ensure_parent_dir(out_csv)
        with open(written, "w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["time_ps", "signal", "predicted", "residual", "masked"])
            for t, y, pred, res, m in zip(
                times, values, result["predicted"], result["residuals"], result["mask"]
            ):
                writer.writerow([
                    f"{t:.12g}" if np.isfinite(t) else "",
                    f"{y:.12g}" if np.isfinite(y) else "",
                    f"{pred:.12g}" if np.isfinite(pred) else "",
                    f"{res:.12g}" if np.isfinite(res) else "",
                    "1" if m else "0",
                ])

    summary = {
        "converged": bool(result["converged"]),
        "message": result["message"],
        "trace_label": trace_label,
        "extraction": extraction,
        "components": int(components),
        "irf": bool(irf),
        "background": bool(background),
        "range_ps": eff_range,
        "parameters": json_safe(result["parameters"]),
        "average_lifetimes": json_safe(result["average_lifetimes"]),
        "rmse": _clean_float(result["rmse"]),
        "max_abs_residual": _clean_float(result["max_abs_residual"]),
        "lag1_residual_correlation": _clean_float(result["lag1_residual_correlation"]),
        "aic": _clean_float(result["aic"]),
        "bic": _clean_float(result["bic"]),
        "n_points": int(result["n_points"]),
        "n_free": int(result["n_free"]),
        "warnings": list(result["warnings"]),
        "out_csv": written,
    }
    if include_arrays:
        summary["times"] = json_safe(times)
        summary["values"] = json_safe(values)
        summary["predicted"] = json_safe(result["predicted"])
        summary["residuals"] = json_safe(result["residuals"])
    return summary, (times, values, trace_label, extraction, result)


def run_global_kinetics_fit(
    dataset,
    *,
    components=2,
    range_ps=None,
    range_nm=None,
    exclude_ps=None,
    exclude_nm=None,
    irf=False,
    background=False,
    t0=0.0,
    fwhm=None,
    svd_only=False,
    include_sequential=True,
    out_csv=None,
    include_arrays=False,
):
    """Run SVD preview and/or global multi-wavelength kinetics fit on a Dataset."""
    times = np.asarray(dataset.times, dtype=float).ravel()
    wavelengths = np.asarray(dataset.wavelengths, dtype=float).ravel()
    values = np.asarray(dataset.data, dtype=float)

    t0_f = float(t0)
    fit_params = {"t0": {"initial": t0_f, "fixed": True}}
    if irf and fwhm is not None:
        fit_params["fwhm"] = {"initial": float(fwhm), "fixed": True}

    if range_ps is not None:
        eff_t_range = [float(range_ps[0]), float(range_ps[1])]
    elif not irf:
        valid_t = times[np.isfinite(times) & (times >= t0_f)]
        if valid_t.size < 2:
            raise ValueError(f"No usable time points >= t0 ({t0_f} ps) for global tail fit.")
        eff_t_range = [float(valid_t.min()), float(valid_t.max())]
    else:
        valid_t = times[np.isfinite(times)]
        eff_t_range = [float(valid_t.min()), float(valid_t.max())]

    if range_nm is not None:
        eff_wl_range = [float(range_nm[0]), float(range_nm[1])]
    else:
        valid_w = wavelengths[np.isfinite(wavelengths)]
        eff_wl_range = [float(valid_w.min()), float(valid_w.max())]

    settings = {
        "components": int(components),
        "background": bool(background),
        "irf": bool(irf),
        "range_ps": eff_t_range,
        "range_nm": eff_wl_range,
        "exclude_ps": [list(map(float, pair)) for pair in (exclude_ps or ())],
        "exclude_nm": [list(map(float, pair)) for pair in (exclude_nm or ())],
        "params": fit_params,
    }

    svd = global_core.compute_svd_preview(times, wavelengths, values, settings)
    s_vals = np.asarray(svd.get("singular_values", []), dtype=float)
    energy = s_vals ** 2
    total_e = float(np.sum(energy)) if energy.size and np.sum(energy) > 0 else 1.0
    var_ratio = (energy / total_e).tolist() if energy.size else []
    cum_ratio = np.cumsum(energy / total_e).tolist() if energy.size else []
    svd_summary = {
        "singular_values": json_safe(s_vals),
        "variance_ratio": json_safe(var_ratio),
        "cumulative_ratio": json_safe(cum_ratio),
        "n_wavelengths": int(svd.get("n_wavelengths", wavelengths.size)),
        "n_times": int(svd.get("n_times", times.size)),
    }
    if svd_only:
        return {"svd_only": True, "svd": svd_summary, "range_ps": eff_t_range, "range_nm": eff_wl_range}, None

    result = global_core.fit_global_kinetics(times, wavelengths, values, settings)
    dads = np.asarray(result["dads"], dtype=float)
    dads_summary = []
    for idx in range(dads.shape[0]):
        row = dads[idx]
        finite = np.isfinite(row)
        if finite.any():
            peak_i = int(np.argmax(np.where(finite, np.abs(row), -np.inf)))
            peak_wl = float(wavelengths[peak_i])
            peak_amp = float(row[peak_i])
        else:
            peak_wl, peak_amp = None, None
        dads_summary.append({
            "component": idx + 1,
            "peak_wl_nm": peak_wl,
            "peak_amplitude": peak_amp,
        })

    sequential_info = None
    if include_sequential:
        try:
            seq = global_core.compute_sequential_view(times, result, result["settings"])
            sequential_info = {
                "available": bool(seq.get("available", True)),
                "message": seq.get("message"),
                "taus_ps": json_safe(seq.get("taus")),
            }
        except Exception as exc:        # noqa: BLE001
            sequential_info = {"available": False, "message": str(exc)}

    written = None
    if out_csv:
        written = _ensure_parent_dir(out_csv)
        with open(written, "w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            header = ["wavelength_nm"] + [f"DADS_{i + 1}" for i in range(dads.shape[0])]
            bg_spec = result.get("background_spectrum")
            if bg_spec is not None:
                header.append("background")
            writer.writerow(header)
            for j, wl in enumerate(wavelengths):
                row_vals = [f"{wl:.12g}"] + [
                    f"{dads[i, j]:.12g}" if np.isfinite(dads[i, j]) else ""
                    for i in range(dads.shape[0])
                ]
                if bg_spec is not None:
                    row_vals.append(f"{bg_spec[j]:.12g}" if np.isfinite(bg_spec[j]) else "")
                writer.writerow(row_vals)

    summary = {
        "svd_only": False,
        "converged": bool(result["converged"]),
        "message": result["message"],
        "components": int(components),
        "range_ps": result["settings"]["range_ps"],
        "range_nm": result["settings"]["range_nm"],
        "parameters": json_safe(result["parameters"]),
        "dads_summary": dads_summary,
        "sequential": sequential_info,
        "svd": svd_summary,
        "rmse": _clean_float(result["rmse"]),
        "aic": _clean_float(result["aic"]),
        "bic": _clean_float(result["bic"]),
        "n_points": int(result["n_points"]),
        "n_wavelengths": int(result["n_wavelengths"]),
        "n_free": int(result["n_free"]),
        "warnings": list(result["warnings"]),
        "out_csv": written,
    }
    if include_arrays:
        summary["wavelengths"] = json_safe(wavelengths)
        summary["dads"] = json_safe(dads)
    return summary, (times, wavelengths, values, result)


def run_spin_fit(
    dataset_a,
    dataset_b,
    *,
    mode="circular",
    scale_a=1.0,
    scale_b=1.0,
    t0_b_ps=0.0,
    threshold_od=0.0,
    wavelength_range,
    baseline,
    fit_window,
    components=1,
    offset=False,
    fwhm=0.0,
    irf_zero=0.0,
    spectral=False,
    independent=False,
    out_csv=None,
):
    """Run two-channel joint polarization/anisotropy decay fitting."""
    pair = diff_op.prepare_pair(dataset_a, dataset_b, t0_b_ps=float(t0_b_ps))
    params = {
        "mode": str(mode or "circular"),
        "scale_a": float(scale_a),
        "scale_b": float(scale_b),
        "threshold_od": float(threshold_od),
    }
    wl_band = tuple(sorted((float(wavelength_range[0]), float(wavelength_range[1]))))
    base_win = tuple(sorted((float(baseline[0]), float(baseline[1]))))
    fit_win = tuple(sorted((float(fit_window[0]), float(fit_window[1]))))
    fit_kwargs = {
        "components": int(components),
        "offset": bool(offset),
        "fwhm": float(fwhm or 0.0),
        "irf_zero": float(irf_zero or 0.0),
    }

    written = None
    if spectral:
        series = spin_core.fit_spectral(
            pair, params, wl_band, base_win, fit_win,
            independent=bool(independent), **fit_kwargs,
        )
        if out_csv:
            written = _ensure_parent_dir(out_csv)
            meta = json_safe({
                "mode": params["mode"],
                "wavelength_range": list(wl_band),
                "baseline": list(base_win),
                "fit_window": list(fit_win),
            })
            spin_core.write_trace(
                written, series["traces"][0], series["results"][0], meta, series=series,
            )
        rows = [
            {
                "wavelength_nm": float(w),
                "fit": json_safe({k: v for k, v in r.items() if k not in ("fitted", "residual")}),
            }
            for w, r in zip(series["wavelengths"], series["results"])
        ]
        return {
            "spectral": True,
            "independent": bool(independent),
            "mode": params["mode"],
            "wavelength_range": list(wl_band),
            "baseline": list(base_win),
            "fit_window": list(fit_win),
            "n_fitted": len(rows),
            "excluded_nm": json_safe(series["excluded"]),
            "rows": rows,
            "out_csv": written,
        }

    trace = spin_core.analyze_trace(pair, params, wl_band, base_win)
    fit = spin_core.fit_joint(trace, fit_win, **fit_kwargs)
    if out_csv:
        written = _ensure_parent_dir(out_csv)
        meta = json_safe({
            "mode": params["mode"],
            "wavelength_range": list(wl_band),
            "baseline": list(base_win),
            "fit_window": list(fit_win),
        })
        spin_core.write_trace(written, trace, fit, meta)
    return {
        "spectral": False,
        "mode": trace["mode"],
        "label": trace["label"],
        "wavelength_range": list(wl_band),
        "baseline": list(base_win),
        "fit_window": list(fit_win),
        "noise": {
            "n_baseline": int(trace["n"]),
            "sx_od": _clean_float(trace["sx"]),
            "sy_od": _clean_float(trace["sy"]),
            "sigma_diff_od": _clean_float(trace["sigma_diff"]),
            "sigma_sum_od": _clean_float(trace["sigma_sum"]),
        },
        "fit": json_safe({k: v for k, v in fit.items() if k not in ("fitted", "residual")}),
        "out_csv": written,
    }


def run_peak_tracking(
    dataset,
    *,
    wl_range=None,
    time_range=None,
    polarity="max",
    method="parabolic",
    min_amplitude=None,
    baseline_t_max=0.0,
    snr_sigma=3.0,
    out_csv=None,
    include_arrays=False,
):
    """Track spectral peak shift and FWHM broadening across delay time."""
    result = peak_core.track_peak_evolution(
        dataset.times,
        dataset.wavelengths,
        dataset.data,
        wl_range=tuple(wl_range) if wl_range is not None else None,
        time_range=tuple(time_range) if time_range is not None else None,
        polarity=str(polarity or "max"),
        method=str(method or "parabolic"),
        min_amplitude=None if min_amplitude is None else float(min_amplitude),
        baseline_t_max=float(baseline_t_max),
        snr_sigma=float(snr_sigma),
    )
    payload = peak_core.peak_tracking_to_json_dict(result)

    written = None
    if out_csv:
        written = _ensure_parent_dir(out_csv)
        with open(written, "w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["time_ps", "peak_nm", "peak_ev", "amplitude", "fwhm_nm", "fwhm_mev", "valid"])
            for t, pnm, pev, amp, fnm, fmev, ok in zip(
                result["times"], result["peak_wl"], result["peak_ev"],
                result["peak_amp"], result["fwhm_nm"], result["fwhm_mev"], result["valid_mask"],
            ):
                writer.writerow([
                    f"{t:.12g}" if np.isfinite(t) else "",
                    f"{pnm:.12g}" if np.isfinite(pnm) else "",
                    f"{pev:.12g}" if np.isfinite(pev) else "",
                    f"{amp:.12g}" if np.isfinite(amp) else "",
                    f"{fnm:.12g}" if np.isfinite(fnm) else "",
                    f"{fmev:.12g}" if np.isfinite(fmev) else "",
                    "1" if ok else "0",
                ])

    valid_mask = np.asarray(result["valid_mask"], dtype=bool)
    vt = np.asarray(result["times"], dtype=float)[valid_mask]
    vnm = np.asarray(result["peak_wl"], dtype=float)[valid_mask]
    vev = np.asarray(result["peak_ev"], dtype=float)[valid_mask]
    vfwhm = np.asarray(result["fwhm_nm"], dtype=float)[valid_mask]
    vfwhm_f = vfwhm[np.isfinite(vfwhm)]

    summary = {
        "n_total": int(len(result["times"])),
        "n_valid": int(np.sum(valid_mask)),
        "polarity": str(polarity or "max"),
        "method": str(method or "parabolic"),
        "wl_range": list(wl_range) if wl_range is not None else None,
        "time_range": list(time_range) if time_range is not None else None,
        "first_valid_time_ps": _clean_float(vt[0]) if vt.size else None,
        "last_valid_time_ps": _clean_float(vt[-1]) if vt.size else None,
        "initial_peak_nm": _clean_float(vnm[0]) if vnm.size else None,
        "final_peak_nm": _clean_float(vnm[-1]) if vnm.size else None,
        "total_shift_nm": _clean_float(vnm[-1] - vnm[0]) if vnm.size >= 2 else None,
        "total_shift_mev": _clean_float((vev[-1] - vev[0]) * 1000.0) if vev.size >= 2 else None,
        "fwhm_min_nm": _clean_float(np.min(vfwhm_f)) if vfwhm_f.size else None,
        "fwhm_max_nm": _clean_float(np.max(vfwhm_f)) if vfwhm_f.size else None,
        "out_csv": written,
    }
    if include_arrays:
        summary["series"] = json_safe(payload)
    return summary


def _resolve_power_entries(datasets_with_powers):
    resolved = []
    for power_uw, ds in datasets_with_powers:
        if power_uw is None:
            parsed = power_core.read_power(ds.name)
            if parsed is None:
                raise ValueError(f"Could not parse pump power from filename '{ds.name}'. Provide powers explicitly.")
            p_val = float(parsed)
        else:
            p_val = float(power_uw)
        resolved.append((p_val, ds))
    return resolved


def run_power_analysis(
    datasets_with_powers,
    *,
    band,
    window,
    method="mean",
    model="power",
    shift=0.0,
    bleach=False,
    beam_kwargs=None,
    out_csv=None,
):
    """Run power-dependence extraction, grouping, and model fitting."""
    entries = _resolve_power_entries(datasets_with_powers)
    band_t = tuple(sorted((float(band[0]), float(band[1]))))
    win_t = tuple(sorted((float(window[0]), float(window[1]))))
    rows = []
    for p_uw, ds in entries:
        prep = power_core.prepare(ds)
        ext = power_core.extract(prep, band_t, win_t, method=str(method), shift=float(shift), bleach=bool(bleach))
        rows.append({
            "name": ds.name,
            "node": getattr(ds, "node_id", ""),
            "power_uW": p_uw,
            "shift_ps": float(shift),
            "include": True,
            **ext,
        })
    groups = power_core.group(rows)
    beam = power_core.beam_factors(**beam_kwargs) if isinstance(beam_kwargs, dict) else None
    fit = power_core.fit_groups(groups, str(model), beam=beam)

    written = None
    if out_csv:
        written = _ensure_parent_dir(out_csv)
        record = json_safe({
            "model": str(model),
            "band_nm": list(band_t),
            "window_ps": list(win_t),
            "method": str(method),
            "fit": fit,
            "beam": beam,
            "rows": rows,
        })
        power_core.write_csv(written, record)

    return {
        "model": str(model),
        "band_nm": list(band_t),
        "window_ps": list(win_t),
        "n_datasets": len(entries),
        "n_groups": len(groups),
        "groups": json_safe(groups),
        "fit": json_safe(fit),
        "beam": json_safe(beam),
        "out_csv": written,
    }


def run_multiexciton_analysis(
    datasets_with_powers,
    *,
    band,
    mode="single",
    window,
    tail=None,
    reference=None,
    target=None,
    factor=1.0,
    zero=0.0,
    fwhm=0.0,
    seeds=None,
    refine=False,
    spectral=False,
    qy=None,
    radiative_ps=None,
    other_rate=0.0,
    beam_kwargs=None,
    sigma=None,
    out_csv=None,
):
    """Run multiexciton tail-subtraction or cascade analysis and Auger conversion."""
    entries = _resolve_power_entries(datasets_with_powers)
    band_t = tuple(sorted((float(band[0]), float(band[1]))))
    win_t = tuple(sorted((float(window[0]), float(window[1]))))
    settings = {
        "mode": str(mode),
        "window": win_t,
        "zero": float(zero),
        "fwhm": float(fwhm),
        "factor": float(factor),
        "refine": bool(refine),
        "spectral": bool(spectral),
        "other_rate": float(other_rate),
    }
    if tail is not None:
        settings["tail"] = tuple(sorted((float(tail[0]), float(tail[1]))))
    if reference is not None:
        settings["reference"] = float(reference)
    if target is not None:
        settings["target"] = float(target)
    if seeds is not None:
        settings["seeds"] = [float(s) for s in seeds]
    if qy is not None:
        settings["qy"] = float(qy)
    if radiative_ps is not None:
        settings["radiative_ps"] = float(radiative_ps)

    beam = power_core.beam_factors(**beam_kwargs) if isinstance(beam_kwargs, dict) else None
    mx_inputs = [(p_uw, 0.0, power_core.prepare(ds)) for p_uw, ds in entries]
    result = mx_core.analyze(mx_inputs, band_t, settings, beam=beam, sigma=sigma)

    written = None
    if out_csv:
        written = _ensure_parent_dir(out_csv)
        meta = json_safe({
            "mode": str(mode),
            "band_nm": list(band_t),
            "window_ps": list(win_t),
            "summary": result["summary"],
        })
        mx_core.write_csv(written, result, meta)

    return {
        "mode": str(mode),
        "band_nm": list(band_t),
        "window_ps": list(win_t),
        "summary": json_safe(result["summary"]),
        "out_csv": written,
    }
