"""TA power series. Meter power in µW, axes in nm and ps, signals in OD."""
from collections import defaultdict
import csv
from functools import lru_cache
import json
import os
import re

import numpy as np

from . import kernel


_POWER = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?|\.\d+)\s*([uµμmn]?)W(?![a-zA-Z])",
                    re.IGNORECASE)


def read_power(name, *, entry=False):
    """Read a single unambiguous power, ignoring unitless numbers."""
    stem = name.strip() if entry else os.path.splitext(os.path.basename(name))[0]
    if entry and not _POWER.fullmatch(stem):
        return None
    matches = list(_POWER.finditer(stem))
    if len(matches) != 1:
        return None
    match = matches[0]
    if (match[2] == "M" or re.search(r"\d([eE][+-]?|[-–,])$", stem[:match.start()])
            or re.match(r"\s*/", stem[match.end():])):
        return None
    scale = {"": 1e6, "m": 1e3, "u": 1., "μ": 1., "µ": 1., "n": .001}
    value = float(match[1])*scale[match[2].lower()]
    return float(f"{value:.14g}") if np.isfinite(value) else None


def _window(axis, limits):
    lo, hi = limits
    if not np.isfinite(limits).all() or lo > hi:
        raise ValueError("range")
    if not axis.size or lo < axis[0] or hi > axis[-1]:
        raise ValueError("coverage")
    if lo == hi:
        return np.array([np.argmin(abs(axis-lo))])
    indices = np.flatnonzero((axis >= lo) & (axis <= hi))
    if not indices.size:
        raise ValueError("coverage")
    return indices


def _mean(data, axis):
    count = np.isfinite(data).sum(axis=axis)
    return np.divide(np.nansum(data, axis=axis), count,
                     out=np.full(count.shape, np.nan), where=count > 0)


def prepare(ds, background=None, chirp=None):
    """Sort the grids and apply shared corrections without altering the dataset."""
    if getattr(ds, "ratio_label", ""):
        raise ValueError("ratio")
    w, t = np.asarray(ds.wavelengths, float), np.asarray(ds.times, float)
    if not w.size or not t.size or not np.isfinite(w).all() or not np.isfinite(t).all():
        raise ValueError("grid")
    data = np.asarray(ds.data, float)
    if np.any(np.diff(w) < 0) or np.any(np.diff(t) < 0):
        i, j = np.argsort(w), np.argsort(t)
        w, t = w[i], t[j]
        data = data[np.ix_(i, j)]
    if np.isinf(data).any():
        data = np.where(np.isfinite(data), data, np.nan)
    if background is not None:
        _window(t, background)
        data = kernel.background_subtract_robust(
            t, data, mode="time_window", t_min=background[0], t_max=background[1])
    if chirp is not None:
        if not np.isfinite(chirp).all() or np.any(w <= 0) or np.any(np.diff(t) <= 0):
            raise ValueError("grid")
        data = kernel.chirp_correct_common(w, t, data, *chirp)
    return w, t, data


def extract(prepared, band, window, method="mean", shift=0., bleach=False):
    """Reduce the selected time interval before extracting the spectral feature."""
    w, t, data = prepared
    if not np.isfinite(shift):
        raise ValueError("shift")
    t = kernel.shifted_time_axis(t, shift)
    iw, it = _window(w, band), _window(t, window)
    selected = data[np.ix_(iw, it)]
    n = int(np.isfinite(selected).sum())
    if not n:
        raise ValueError("empty")
    trace = _mean(data[iw], 0)
    spectrum = _mean(data[:, it], 1)
    y = spectrum[iw]
    if method == "area":
        if iw.size < 2 or not np.isfinite(y).all() or np.any(np.diff(w[iw]) <= 0):
            raise ValueError("area")
        value = np.trapezoid(y, w[iw])
    elif method == "peak":
        value = y[np.nanargmax(abs(y))]
    elif method == "mean":
        value = np.nanmean(y)
    else:
        raise ValueError("method")
    return dict(times=t, wavelengths=w, trace=trace, spectrum=spectrum,
                raw=float(value), signal=float(-value if bleach else value), count=n,
                actual_nm=w[iw[[0, -1]]].tolist(), actual_ps=t[it[[0, -1]]].tolist())


def normalize(trace, times, mode, ref, power):
    if mode == "power":
        scale = power
    elif mode == "time":
        if ref < times[0] or ref > times[-1]:
            return None
        scale = trace[np.argmin(abs(times-ref))]
    else:
        scale = trace[np.nanargmax(abs(trace))]
    if not scale or not np.isfinite(scale):
        return None
    return trace/scale


def group(rows, limits=(0., None)):
    """Equal weight per distinct power. Hidden rows still participate."""
    low, high = limits
    if low < 0 or (high is not None and high < low):
        raise ValueError("range")
    by_power = defaultdict(list)
    for row in rows:
        p = row.get("power_uW")
        if (p is not None and np.isfinite(p) and p >= low and (high is None or p <= high)
                and row["include"] and row.get("signal") is not None
                and np.isfinite(row["signal"])):
            by_power[p].append(row["signal"])
    return [dict(power_uW=p, mean=float(np.mean(v)), n=len(v),
                 sd=float(np.std(v, ddof=1)) if len(v) > 1 else None)
            for p, v in sorted(by_power.items())]


def beam_factors(wavelength_nm, hz, pump_um, profile="center", probe_um=None,
                 transmission=1., duty=1., after=False):
    """Per µW of meter reading. Duty applies only to a chopped time average."""
    if (not np.isfinite([wavelength_nm, hz, pump_um, transmission, duty]).all()
            or min(wavelength_nm, hz, pump_um, transmission, duty) <= 0
            or transmission > 1 or duty > 1 or profile not in ("uniform", "center", "probe")):
        raise ValueError("beam")
    ratio = None
    if profile == "probe":
        if not probe_um or not np.isfinite(probe_um) or probe_um < 0:
            raise ValueError("probe")
        ratio = (pump_um/probe_um)**2
    pulse = 1e-6*transmission/(hz*(duty if after else 1.))
    fluence = pulse*(1 if profile == "uniform" else 2)/(np.pi*(pump_um*1e-4)**2)
    photons = fluence*wavelength_nm*1e-9/(6.62607015e-34*299792458.)
    return dict(pulse_J=pulse, fluence_J_cm2=fluence, photons_cm2=photons, ratio=ratio)


@lru_cache(maxsize=12)
def _radial(ratio):
    # x = 2r²/w_pump². Probe measure is ratio * exp(-ratio*x) dx.
    # exp(-x) attenuates the local excitation. Integrate the excited fraction,
    # so a wide probe's unexcited outer tail need not be sampled.
    nodes, weights = np.polynomial.legendre.leggauss(128)
    half = 20./max(1., ratio)
    x = (nodes+1)*half
    return np.exp(-x), weights*half*ratio*np.exp(-ratio*x)


def excitation(mu, ratio=None, probabilities=False):
    """Average local Poisson probabilities, never exponentiate the mean fluence."""
    mu = np.asarray(mu, dtype=float)
    if np.any(mu < 0) or not np.isfinite(mu).all():
        raise ValueError("beam")
    factor, weights = (np.ones(1), np.ones(1)) if ratio is None else _radial(ratio)
    z = mu[..., None]*factor
    hit = -np.expm1(-z) @ weights
    if not probabilities:
        return hit
    from scipy.special import gammainc
    single = z*np.exp(-z)
    return (np.exp(-mu) if ratio is None else np.maximum(0., 1-hit),
            single @ weights, (.5*z*single) @ weights, gammainc(2., z) @ weights)


def densities(power, beam, sigma=None):
    ratio = beam["ratio"]
    weight = 1. if ratio is None else ratio/(1+ratio)
    peak = power*beam["photons_cm2"]
    result = dict(pulse_nJ=power*beam["pulse_J"]*1e9,
                  fluence_uJ_cm2=power*beam["fluence_J_cm2"]*1e6*weight,
                  photons_cm2=peak*weight)
    if sigma is not None:
        if not np.isfinite(sigma) or sigma <= 0:
            raise ValueError("sigma")
        result["mean_N"] = peak*weight*sigma
        probs = excitation(peak*sigma, ratio, True)
        result.update(zip(("p0", "p1", "p2", "p_ge2"), map(float, probs)))
    return result


def predict(power, fit):
    p = np.asarray(power, float)
    a, b = fit["params"]
    if fit["model"] == "linear":
        return a*p + b
    if fit["model"] == "power":
        return a*p**b
    if fit["model"] == "saturation":
        return -a*np.expm1(-p/b)
    beam = fit["beam"]
    return a*excitation(p*b*beam["photons_cm2"], beam["ratio"])


def fit_groups(groups, model, beam=None):
    """Fit raw group means in linear space using scaled coordinates."""
    from scipy.optimize import least_squares
    if len(groups) < 3:
        raise ValueError("points")
    p = np.array([g["power_uW"] for g in groups], float)
    y = np.array([g["mean"] for g in groups], float)
    if (not np.isfinite(p+y).all() or p.min() < 0 or np.unique(p).size < 3
            or not np.max(abs(y))):
        raise ValueError("points")
    if model == "poisson" and beam is None:
        raise ValueError("beam")
    px, sy = p.max(), np.max(abs(y))
    x, z = p/px, y/sy
    ratio = beam["ratio"] if model == "poisson" else None
    if model == "linear":
        design = np.column_stack([x, np.ones_like(x)])
        beta = np.linalg.lstsq(design, z, rcond=None)[0]
        jac = design
        transform = np.diag([sy/px, sy])
        params = transform @ beta
        labels = ("a", "b")
    else:
        if model not in ("power", "saturation", "poisson"):
            raise ValueError("model")
        power_law = model == "power"
        def shape(k):
            return x**k if power_law else excitation(x*k, ratio)
        def cost(v):
            return v[0]*shape(np.exp(v[1]))-z
        best = None
        for seed in ((.5, 1., 2.) if power_law else (.1, 1., 10., 100.)):
            d = shape(seed)
            opt = least_squares(cost, [d@z/(d@d), np.log(seed)], x_scale="jac",
                                bounds=([-np.inf, -15], [np.inf, 5 if power_law else 16]),
                                gtol=1e-12, ftol=1e-12, xtol=1e-12)
            if opt.success and (best is None or opt.cost < best.cost):
                best = opt
        if best is None or best.active_mask.any():
            raise ValueError("weak")
        amp, k = best.x[0]*sy, np.exp(best.x[1])
        jac = best.jac
        if power_law:
            labels = ("a", "n")
            params = [amp/px**k, k]
            transform = np.array([[sy/px**k, -params[0]*np.log(px)*k], [0., k]])
        else:
            # In an essentially linear window only A * sigma is identifiable.
            if k < .01:
                raise ValueError("weak")
            labels = ("A", "P0_uW" if model == "saturation" else "sigma_cm2")
            b = px/k if model == "saturation" else k/(px*beam["photons_cm2"])
            params = [amp, b]
            transform = np.diag([sy, -b if model == "saturation" else b])
    if not np.isfinite(params).all() or np.linalg.cond(jac) > 1e9:
        raise ValueError("weak")
    result = dict(model=model, labels=list(labels), params=list(map(float, params)),
                  beam=beam if model == "poisson" else None)
    residual = y-predict(p, result)
    scaled = residual/sy
    projected = transform @ np.linalg.pinv(jac)
    se = np.linalg.norm(projected, axis=1)*np.sqrt(scaled@scaled/(len(p)-2))
    if not np.isfinite(se).all() or (model in ("poisson", "saturation") and se[1] >= params[1]):
        raise ValueError("weak")
    result.update(se=se.tolist(), residual=residual.tolist(), powers_uW=p.tolist(),
                  rms=float(np.sqrt(np.mean(residual**2))))
    return result


def write_csv(path, record):
    """The commented header captures the recipe. Each row is one acquisition."""
    columns = ("name", "node", "power_uW", "repeat", "shift_ps", "visible", "include",
               "used", "issue", "actual_nm", "actual_ps", "count", "raw", "signal",
               "n", "mean", "sd", "fit", "residual", "pulse_nJ", "fluence_uJ_cm2",
               "photons_cm2", "mean_N", "p0", "p1", "p2", "p_ge2")
    metadata = {k: v for k, v in record.items() if k != "rows"}
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        handle.write("# "+json.dumps(metadata, ensure_ascii=False, allow_nan=False)+"\n")
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(record["rows"])
