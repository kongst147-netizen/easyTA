"""Paired kinetics on the A grid. Signals are OD, times ps."""
import csv

import numpy as np

from .spin_models import fit_shared
from .analysis_tables import spin_curves
from .ops import polarization as pol


def analyze_trace(pair, params, wavelength_range, baseline):
    """Use the actual scaled, averaged traces to measure pre-pump noise."""
    t, wl = pair["times"], pair["wavelengths"]
    lo, hi = wavelength_range
    mask = (wl >= lo) & (wl <= hi)
    if not mask.any():
        raise ValueError("empty")
    a, b = pol.paired_mean(pair["data_a"][mask], pair["data_b"][mask], 0)
    x, y = a * params.get("scale_a", 1.), b * params.get("scale_b", 1.)
    valid = np.isfinite(x) & np.isfinite(y)
    if not valid.any():
        raise ValueError("empty")
    lo, hi = baseline
    if not np.isfinite([lo, hi]).all() or lo > hi or hi >= 0:
        raise ValueError("baseline")
    pre = valid & (t >= lo) & (t <= hi)
    n = int(pre.sum())
    sx, sy = (float(np.std(v[pre], ddof=1)) if n >= 3 else np.nan for v in (x, y))
    mode = params.get("mode", "normal")
    output = dict(circular="polarization", linear="anisotropy").get(mode, "difference")
    values = pol.calculate(a, b, dict(params, output=output))
    k = 2 if mode == "linear" else 1
    sigma_d = float(np.hypot(sx, sy))
    sigma_sum = float(np.hypot(sx, k * sy))
    if mode == "normal":
        error = np.where(valid, sigma_d, np.nan)
    else:
        # R = (X-Y)/(X+kY). Differentiate w.r.t. the independent channels,
        # not numerator and denominator, which share both measurements.
        with np.errstate(invalid="ignore", divide="ignore", over="ignore"):
            error = (1+k) * np.hypot(y*sx, x*sy) / (x + k*y)**2
        error[~np.isfinite(values) | ~np.isfinite(error)] = np.nan
    return dict(times=t, x=x, y=y, difference=x-y, value=values, error=error,
                mode=mode, label=pol.RATIOS.get(output, "ΔA"), k=k,
                n=n, sx=sx, sy=sy, sigma_diff=sigma_d, sigma_sum=sigma_sum)


def fit_joint(trace, bounds, **settings):
    """Fit the two raw channels from one wavelength or one averaged band."""
    return fit_shared([trace], bounds, **settings)[0]


def fit_spectral(pair, params, band, baseline, window, *, independent=False,
                 cancelled=None, **settings):
    """Keep individual rows in a wavelength band. Never average before fitting."""
    wl = np.asarray(pair["wavelengths"])
    selected = np.flatnonzero((wl >= band[0]) & (wl <= band[1]))
    if selected.size < 2:
        raise ValueError("band")
    traces, wavelengths, excluded = [], [], []
    minimum = 2*settings.get("components", 1)+3+int(settings.get("offset", False))
    times = pair["times"]
    inside = (times >= window[0]) & (times <= window[1])
    if settings.get("fwhm"):
        inside &= times >= settings.get("irf_zero", 0.) - 3*settings["fwhm"]
    for i in selected:
        if cancelled and cancelled():
            raise InterruptedError()
        try:
            trace = analyze_trace(pair, params, (wl[i], wl[i]), baseline)
        except ValueError as exc:
            if str(exc) != "empty":
                raise
            excluded.append(float(wl[i]))
            continue
        valid = inside & np.isfinite(trace["value"])
        if np.unique(times[valid]).size < minimum:
            excluded.append(float(wl[i]))
            continue
        traces.append(trace)
        wavelengths.append(float(wl[i]))
    if len(traces) < 2:
        raise ValueError("points")
    if independent:
        results = []
        for trace in traces:
            try:
                results.append(fit_joint(trace, window, cancelled=cancelled, **settings))
            except (ValueError, np.linalg.LinAlgError) as exc:
                if str(exc) in ("initial", "mode", "range", "components"):
                    raise
                results.append(None)
        if not any(results):
            raise ValueError("unresolved")
    else:
        results = fit_shared(traces, window, cancelled=cancelled, **settings)
    return dict(wavelengths=wavelengths, traces=traces, results=results,
                excluded=excluded, independent=independent)


def analysis_record(trace, fit, metadata):
    """Small immutable-by-convention snapshot, without per-delay arrays."""
    info = dict(metadata, mode=trace["mode"], baseline_n=trace["n"])
    for key in ("sx", "sy", "sigma_diff", "sigma_sum"):
        if np.isfinite(trace[key]):
            info[key + "_OD"] = trace[key]
    if fit:
        info["fit"] = {key: val for key, val in fit.items() if key not in ("fitted", "residual")}
    return info


def spectral_record(series, metadata):
    rows = [analysis_record(trace, fit, dict(wavelength_nm=wl))
            for wl, trace, fit in zip(series["wavelengths"], series["traces"], series["results"])]
    return dict(metadata, mode=series["traces"][0]["mode"], rows=rows,
                excluded_nm=series["excluded"],
                scope="independent" if series["independent"] else "shared")


def write_trace(path, trace, fit, metadata, *, series=None):
    """Write a commented CSV with a self-contained analysis record."""
    import json
    info = (analysis_record(trace, fit, metadata) if series is None
            else spectral_record(series, metadata))
    names, rows = spin_curves(trace, fit, series, unit="OD")
    header = json.dumps(info, ensure_ascii=False, allow_nan=False)
    with open(path, "w", encoding="utf-8-sig", newline="") as stream:
        stream.write("# " + header + "\n")
        writer = csv.writer(stream)
        writer.writerow(names)
        for row in rows:
            writer.writerow([format(v, ".16g") if np.isfinite(v) else "" for v in row])
