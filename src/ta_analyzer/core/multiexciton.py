"""Paired tail subtraction and sequential multiexciton kinetics (OD, µW, ps)."""
from collections import defaultdict
import csv
import json

import numpy as np

from . import kernel, power
from .kinetics import _basis


def collect(inputs, band, spectral=False):
    """Each input is (power, time shift, prepared dataset). Never extrapolate."""
    grouped = defaultdict(list)
    for p, shift, (wl, t, data) in sorted(inputs, key=lambda row: row[0]):
        if p <= 0 or not np.isfinite([p, shift]).all():
            raise ValueError("powers")
        t = t-shift
        if np.any(np.diff(t) <= 0) or np.any(np.diff(wl) <= 0):
            raise ValueError("grid")
        ix = power._window(wl, band)
        if not grouped:
            times = t
            axis = wl[ix] if spectral else np.array([wl[ix].mean()])
        if spectral:
            if axis[0] < wl[0] or axis[-1] > wl[-1]:
                raise ValueError("coverage")
            if np.array_equal(wl[ix], axis):
                values = data[ix]
            else:
                values = kernel.resample_matrix_onto_times(wl, data.T, axis).T
        else:
            values = power._mean(data[ix], 0)[None, :]
        if not np.array_equal(t, times):
            values = kernel.resample_matrix_onto_times(t, values, times)
        if not np.isfinite(values).any():
            raise ValueError("coverage")
        grouped[p].append(values.T)
    if len(grouped) < 2:
        raise ValueError("powers")
    return dict(times=times, wl=axis, powers=np.array(list(grouped), float),
                data=np.stack([power._mean(np.stack(v), 0) for v in grouped.values()]),
                repeats=[len(v) for v in grouped.values()])


def auger(tau, qy=None, radiative_ps=None, other_rate=0.):
    """Independent XX branching fraction or radiative lifetime, never X PLQY."""
    if qy is None and radiative_ps is None:
        return None
    if (not np.isfinite([tau, other_rate]).all() or tau <= 0 or other_rate < 0
            or (qy is not None and radiative_ps is not None)):
        raise ValueError("branch")
    if radiative_ps is not None:
        if not np.isfinite(radiative_ps) or radiative_ps <= 0:
            raise ValueError("branch")
        qy = tau/radiative_ps
    if not np.isfinite(qy) or not 0 <= qy < 1:
        raise ValueError("branch")
    rate = (1.-qy)/tau-other_rate
    if rate <= np.finfo(float).eps/tau:
        raise ValueError("branch")
    return dict(tau_ps=float(1/rate), rate_ps=float(rate), qy=float(qy))


def _decays(t, taus, zero, fwhm):
    if fwhm:
        return _basis(t, taus, zero, fwhm)
    out = np.zeros((len(t), len(taus)))
    post = t >= zero
    out[post] = _basis(t[post], taus, zero)
    return out


def _check(cancel):
    if cancel and cancel():
        raise InterruptedError()


def _selection(t, window, zero, fwhm):
    lo, hi = window
    if (not np.isfinite([lo, hi, zero, fwhm]).all() or hi <= lo or fwhm < 0
            or hi <= zero or (not fwhm and lo < zero)):
        raise ValueError("range")
    inside = (t >= lo) & (t <= hi)
    valid = t[inside & (t >= zero)]
    if len(valid) < 4:
        raise ValueError("points")
    step = np.min(np.diff(valid))
    return inside, step/20, (valid[-1]-zero)*100


def _solve(residual, seeds, bounds, linear_count, cancel):
    """Variable projection. Standard errors condition on the supplied calibration."""
    from scipy.optimize import least_squares

    def fun(log_values):
        _check(cancel)
        return residual(np.exp(log_values))

    lower, upper = np.log(bounds)
    best = None
    for seed in seeds:
        start = np.clip(np.log(seed), lower+.001, upper-.001)
        opt = least_squares(fun, start, bounds=(lower, upper), max_nfev=250,
                            ftol=1e-11, xtol=1e-11, gtol=1e-11)
        if opt.success and (best is None or opt.cost < best.cost):
            best = opt
            if best.cost < 1e-21:
                break
    if best is None or best.active_mask.any() or np.any(
            np.minimum(upper-best.x, best.x-lower) < 1e-4):
        raise ValueError("weak")
    dof = best.fun.size-linear_count-best.x.size
    if dof <= 0:
        raise ValueError("points")
    _, singular, vt = np.linalg.svd(best.jac, full_matrices=False)
    if singular[-1] < max(1e-10, singular[0]*1e-8):
        raise ValueError("weak")
    cov = (vt.T/singular**2) @ vt * (2*best.cost/dof)
    values = np.exp(best.x)
    return values, values*np.sqrt(np.maximum(0., np.diag(cov)))


def _fit_difference(t, diff, mask, zero, fwhm, low, high, cancel):
    if np.any(mask.sum(axis=1) < 4):
        raise ValueError("points")
    target = np.where(mask, diff, 0.)
    scale = np.max(abs(target))
    if scale == 0:
        raise ValueError("weak")

    def project(tau):
        basis = _decays(t, [tau], zero, fwhm)[:, 0]
        denom = mask @ (basis*basis)
        coef = np.divide(target @ basis, denom, out=np.zeros(len(diff)), where=denom > 1e-280)
        return coef, coef[:, None]*basis

    def residual(v):
        return (project(v[0])[1]-target)[mask]/scale

    seeds = np.geomspace(low*20, high/100, 5)[:, None]
    values, se = _solve(residual, seeds, ([low], [high]), len(diff), cancel)
    amp, model = project(values[0])
    return float(values[0]), float(se[0]), amp, np.where(mask, model, np.nan)


def difference(series, window, tail, reference=0, target=None, factor=1.,
               zero=0., fwhm=0., cancel=None):
    """Fit one or several scaled differences. Tau is an apparent XX lifetime."""
    t, p = series["times"], series["powers"]
    if series["data"].shape[2] != 1 or not 0 <= reference < len(p):
        raise ValueError("powers")
    indices = list(range(reference+1, len(p))) if target is None else [target]
    if (not indices or (target is None and len(indices) < 2)
            or any(i <= reference or i >= len(p) for i in indices)):
        raise ValueError("powers")
    inside, low, high = _selection(t, window, zero, fwhm)
    if (not np.isfinite([*tail, factor]).all() or tail[0] <= window[1]
            or tail[1] <= tail[0] or factor <= 0):
        raise ValueError("tail")
    ref = series["data"][reference, :, 0]
    raw = series["data"][indices, :, 0]
    valid = np.isfinite(raw) & np.isfinite(ref)
    use = valid & (t >= tail[0]) & (t <= tail[1])
    if np.any(use.sum(axis=1) < 2):
        raise ValueError("tail")
    weights = np.where(use, ref, 0.)
    den = np.sum(weights**2, axis=1)
    if np.any(den <= np.finfo(float).eps*np.nanmax(abs(ref))**2):
        raise ValueError("tail")
    ratios = factor*np.sum(weights*np.where(use, raw, 0.), axis=1)/den
    if not np.isfinite(ratios).all() or np.any(ratios <= 0):
        raise ValueError("tail")
    scaled = ratios[:, None]*ref
    diff = raw-scaled
    mask = valid & inside
    resolved = (np.max(np.where(mask, abs(diff), 0.), axis=1)
                > 1e-12*np.nanmax(abs(raw), axis=1))
    if not resolved.any():
        raise ValueError("weak")
    args = (zero, fwhm, low, high, cancel)
    tau, se, amp, model = _fit_difference(t, diff, mask, *args)
    rows = []
    for i, idx in enumerate(indices):
        row = dict(power_uW=float(p[idx]), scale=float(ratios[i]), amplitude=float(amp[i]),
                   tail_count=int(use[i].sum()), tail_rms=float(np.sqrt(np.mean(diff[i, use[i]]**2))),
                   n=int(mask[i].sum()), rms=float(np.nanmean((diff[i]-model[i])**2)**.5))
        if len(indices) == 1:
            row.update(tau_ps=tau, se_ps=se)
        elif not resolved[i]:
            row.update(tau_ps=None, se_ps=None)
        else:
            try:
                local = _fit_difference(t, diff[i:i+1], mask[i:i+1], *args)
                row.update(tau_ps=local[0], se_ps=local[1])
            except (ValueError, np.linalg.LinAlgError):
                row.update(tau_ps=None, se_ps=None)
        rows.append(row)
    summary = dict(tau_xx=tau, se_xx=se, rows=rows, reference_uW=float(p[reference]),
                   weak=bool(se >= tau or tau > window[1]-window[0]))
    return dict(summary=summary, times=t, powers=p[indices], raw=raw, scaled=scaled,
                signal=diff, model=model, residual=diff-model)


def initial_populations(mu, order, ratio=None):
    """Poisson P(1)...P(order). Fold the reported upper tail into the top bin."""
    from scipy.special import gammainc
    mu = np.asarray(mu, float)
    if order not in range(2, 6) or not np.isfinite(mu).all() or np.any(mu <= 0):
        raise ValueError("beam")
    factor, weights = power._radial(ratio) if ratio is not None else (np.ones(1), np.ones(1))
    z = mu[:, None]*factor
    prob = np.exp(-z)
    columns = []
    for n in range(1, order):
        prob = prob*(z/n)
        columns.append(prob @ weights)
    columns.append(gammainc(order, z) @ weights)
    return np.column_stack(columns), gammainc(order+1, z) @ weights


def populations(times, initial, taus, zero=0., fwhm=0.):
    """Solve dP_n/dt = k_(n+1) P_(n+1) - k_n P_n by exponential expansion.

    Columns run from X to the highest state. Convolve the causal basis with
    the IRF after computing the coefficients of the full decay ladder.
    """
    rates = 1/np.asarray(taus, float)
    n = len(rates)
    coeff = np.zeros((len(initial), n, n))
    for j in reversed(range(n)):
        if j < n-1:
            gap = rates[j]-rates[j+1:]
            if np.any(abs(gap) < rates[j]*1e-6):
                raise ValueError("degenerate")
            coeff[:, j, j+1:] = coeff[:, j+1, j+1:]*rates[j+1]/gap
        coeff[:, j, j] = initial[:, j]-coeff[:, j, j+1:].sum(axis=1)
    decays = _decays(times, taus, zero, fwhm)
    return decays @ coeff.transpose(0, 2, 1)


def cascade(series, window, beam, sigma, seeds, zero=0., fwhm=0., refine=False,
            cancel=None):
    """All powers share lifetimes and one response per occupancy and wavelength."""
    from scipy.special import gammaincinv
    t, p = series["times"], series["powers"]
    inside, low, high = _selection(t, window, zero, fwhm)
    seeds = np.asarray(seeds, float)
    n = len(seeds)
    if n not in range(2, 6) or not np.isfinite(seeds).all() or np.any(seeds <= 0):
        raise ValueError("seeds")
    if np.unique(seeds).size != n:
        raise ValueError("degenerate")
    if not beam or not sigma or not np.isfinite(sigma) or sigma <= 0:
        raise ValueError("beam")
    if len(p) < (3 if refine else 2):
        raise ValueError("powers")
    photons = p*beam["photons_cm2"]
    ratio = beam["ratio"]
    initial, tail = initial_populations(photons*sigma, n, ratio)
    if tail.max() > .02:
        raise ValueError("order")
    if initial[:, -1].max() < 1e-7:
        raise ValueError("weak")
    times = t[inside]
    obs = series["data"][:, inside, :]
    nw = obs.shape[2]
    y = obs.reshape(-1, nw)
    good = np.isfinite(y)
    if np.any(good.sum(axis=0) <= n+1) or np.any(np.isfinite(obs).sum(axis=(1, 2)) < 4):
        raise ValueError("points")
    scale = np.nanmax(abs(y))
    if not scale:
        raise ValueError("weak")
    # Group wavelengths by missing-data pattern for multi-RHS least squares.
    masks, groups = np.unique(good.T, axis=0, return_inverse=True)
    blocks = [(mask, np.flatnonzero(groups.ravel() == j)) for j, mask in enumerate(masks)]

    def project(v):
        init = initial_populations(photons*v[-1], n, ratio)[0] if refine else initial
        pop = populations(times, init, v[:n], zero, fwhm)
        design = pop.reshape(-1, n)
        spectra = np.empty((n, nw))
        for mask, cols in blocks:
            _check(cancel)
            mat = design[mask]
            spectra[:, cols] = np.linalg.lstsq(mat, y[np.ix_(mask, cols)], rcond=1e-10)[0]
        return pop, spectra, design @ spectra

    def residual(v):
        try:
            prediction = project(v)[2]
        except ValueError as exc:
            if str(exc) != "degenerate":
                raise
            return np.full(int(good.sum()), 1e3)
        return (prediction-y)[good]/scale

    starts = [seeds, seeds*np.geomspace(.35, 2., n), seeds*np.geomspace(2., .4, n)]
    bounds = ([low]*n, [high]*n)
    if refine:
        # Never let a fitted cross section move beyond the allowed tail.
        max_mu = gammaincinv(n+1, .02)
        if ratio is not None:
            from scipy.optimize import brentq
            def excess(mu):
                return initial_populations([mu], n, ratio)[1][0]-.02
            ceiling = max(max_mu, sigma*photons.max())*100
            max_mu = brentq(excess, 0.000001, ceiling) if excess(ceiling) > 0 else ceiling
        bounds[0].append(sigma/100)
        bounds[1].append(min(100*sigma, max_mu/photons.max()))
        starts = [np.r_[s, sigma] for s in starts]
    v, errors = _solve(residual, starts, bounds, n*nw, cancel)
    taus = v[:n]
    if np.min(np.diff(np.sort(np.log(taus)))) < .01:
        raise ValueError("degenerate")
    pop, spectra, fitted = project(v)
    design = pop.reshape(-1, n)
    if any(np.linalg.cond(design[mask]) > 1e9 for mask, _ in blocks):
        raise ValueError("weak")
    sigma = float(v[-1]) if refine else float(sigma)
    initial, tail = initial_populations(photons*sigma, n, ratio)
    model = fitted.reshape(obs.shape)
    residuals = obs-model
    rows = [dict(power_uW=float(x), n=int(np.isfinite(obs[i]).sum()),
                 rms=float(np.nanmean(residuals[i]**2)**.5),
                 initial=initial[i].tolist(), tail=float(tail[i]))
            for i, x in enumerate(p)]
    summary = dict(tau_xx=float(taus[1]), se_xx=float(errors[1]), rows=rows,
                   taus=taus.tolist(), errors=errors[:n].tolist(), sigma_cm2=sigma,
                   sigma_se=float(errors[-1]) if refine else None,
                   weak=bool(np.any(errors[:n] >= taus) or np.any(taus > window[1]-window[0])
                             or (refine and errors[-1] >= sigma)))
    return dict(summary=summary, times=times, powers=p, signal=obs, model=model,
                residual=residuals, populations=pop, spectra=spectra, wl=series["wl"])


def select_inputs(inputs, mode, reference=None, target=None):
    # Choose the participating powers before defining a common delay grid.
    if mode == "single":
        return [row for row in inputs if row[0] in (reference, target)]
    if mode == "shared":
        return [row for row in inputs if row[0] >= reference]
    return inputs


def analyze(inputs, band, settings, beam=None, sigma=None, cancel=None):
    """Run a single immutable selection. Fit ΔA directly, including its sign."""
    mode = settings["mode"]
    _check(cancel)
    inputs = select_inputs(inputs, mode, settings.get("reference"), settings.get("target"))
    series = collect(inputs, band, spectral=mode == "cascade" and settings.get("spectral"))
    p = series["powers"]
    common = dict(window=settings["window"], zero=settings.get("zero", 0.),
                  fwhm=settings.get("fwhm", 0.), cancel=cancel)
    if mode == "cascade":
        result = cascade(series, beam=beam, sigma=sigma, seeds=settings["seeds"],
                         refine=settings.get("refine", False), **common)
    elif mode in ("single", "shared"):
        def index(value):
            hits = np.flatnonzero(p == value)
            if not hits.size:
                raise ValueError("powers")
            return int(hits[0])
        result = difference(series, tail=settings["tail"], reference=index(settings["reference"]),
                            target=index(settings["target"]) if mode == "single" else None,
                            factor=settings.get("factor", 1.), **common)
    else:
        raise ValueError("mode")
    info = result["summary"]
    info["auger"] = auger(info["tau_xx"], settings.get("qy"), settings.get("radiative_ps"),
                          settings.get("other_rate", 0.))
    info["repeats"] = dict(zip(map(str, p), series["repeats"]))
    info["band_nm"] = list(band)
    return result


def write_csv(path, result, metadata):
    """Export the raw observations, model, residual, and state-resolved signals."""
    cascade_mode = "spectra" in result
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:
        handle.write("# "+json.dumps(metadata, ensure_ascii=False, allow_nan=False)+"\n")
        writer = csv.writer(handle)
        columns = ["power_uW", "delay_ps"]
        if cascade_mode:
            states = ["X"*i for i in range(1, len(result["spectra"])+1)]
            columns += ["wavelength_nm"]+["pop_"+s for s in states]+["OD_"+s for s in states]
        else:
            columns += ["raw_OD", "scaled_reference_OD"]
        writer.writerow(columns+["signal_OD", "model_OD", "residual_OD"])
        for i, p in enumerate(result["powers"]):
            for j, t in enumerate(result["times"]):
                for w in range(len(result["wl"]) if cascade_mode else 1):
                    row = [p, t]
                    if cascade_mode:
                        row += [result["wl"][w], *result["populations"][i, j],
                                *result["spectra"][:, w]]
                        key = i, j, w
                    else:
                        row += [result["raw"][i, j], result["scaled"][i, j]]
                        key = i, j
                    row += [result[field][key] for field in ("signal", "model", "residual")]
                    writer.writerow([format(x, ".16g") if np.isfinite(x) else "" for x in row])
