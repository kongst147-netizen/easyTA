"""Single-trace exponential kinetics and Gaussian-IRF fits, independent of Qt."""

from dataclasses import dataclass
from itertools import combinations

import numpy as np


class FitCancelled(Exception):
    """The caller stopped an in-progress fit."""


@dataclass(frozen=True)
class _Parameter:
    name: str
    initial: float | None
    lower: float
    upper: float
    fixed: bool

    @property
    def positive(self):
        return self.name.startswith("tau") or self.name == "fwhm"


def _interval(value):
    lo, hi = map(float, value)
    if not (np.isfinite(lo) and np.isfinite(hi) and lo <= hi):
        raise ValueError("Time intervals require finite, ordered endpoints.")
    return lo, hi


def _series(times, values):
    times = np.asarray(times, dtype=float)
    values = np.asarray(values, dtype=float)
    if times.ndim != 1 or times.shape != values.shape:
        raise ValueError("Time and signal must be one-dimensional arrays of equal length.")
    return times, values


def _time_zero(settings):
    value = settings.get("params", {}).get("t0", {}).get("initial")
    return 0.0 if value is None else float(value)


def _domain(times, settings):
    selection = np.isfinite(times)
    fit_range = settings.get("range_ps")
    if fit_range is not None:
        lo, hi = _interval(fit_range)
        selection &= (times >= lo) & (times <= hi)
    elif not settings.get("irf", False):
        selection &= times >= _time_zero(settings)
    return selection


def fit_mask(times, values, settings):
    """Return the fitting mask in the trace's original sampling order."""
    times, values = _series(times, values)
    mask = _domain(times, settings) & np.isfinite(values)
    for interval in settings.get("exclude_ps", ()):
        lo, hi = _interval(interval)
        mask &= (times < lo) | (times > hi)
    if not settings.get("irf", False) and np.any(times[mask] < _time_zero(settings)):
        raise ValueError("Tail fitting starts at or after time zero. Adjust the range or enable IRF.")
    return mask


def default_tail_range(times, values, bounds=None, *, min_time=None):
    """Return ``(start_ps, end_ps)`` starting at the peak magnitude ``argmax |y|``.

    Restricts candidate samples to finite ``(t, y)`` pairs within ``bounds``
    (if provided and non-empty) and ``t >= min_time`` (if provided and non-empty).
    Falls back to the earliest usable time when fewer than two finite samples
    exist at or after the peak (e.g. peak at the right boundary or all-NaN).
    """
    t, y = _series(times, values)
    valid_t = np.isfinite(t)
    if bounds is not None:
        b_lo, b_hi = sorted((float(bounds[0]), float(bounds[1])))
        in_bounds = valid_t & (t >= b_lo) & (t <= b_hi)
        if in_bounds.any():
            valid_t = in_bounds
    if min_time is not None:
        ge_min = valid_t & (t >= float(min_time))
        if ge_min.any():
            valid_t = ge_min
    if not valid_t.any():
        return None
    hi = float(t[valid_t].max())
    lo_fallback = float(t[valid_t].min())

    finite_pair = valid_t & np.isfinite(y)
    if not finite_pair.any():
        return (lo_fallback, hi)

    t_f = t[finite_pair]
    y_f = y[finite_pair]
    order = np.argsort(t_f)
    t_f = t_f[order]
    y_f = y_f[order]
    peak_idx = int(np.argmax(np.abs(y_f)))
    t_peak = float(t_f[peak_idx])
    if t_peak < hi and int(np.count_nonzero(t_f >= t_peak)) >= 2:
        return (t_peak, hi)
    return (float(t_f[0]), hi)


def _parameters(settings):
    count = settings.get("components", 1)
    if count not in (1, 2, 3):
        raise ValueError("Choose one, two or three exponential components.")
    use_irf = bool(settings.get("irf", False))
    names = [name for i in range(1, int(count) + 1) for name in (f"tau{i}", f"A{i}")]
    if settings.get("background", False):
        names.append("C")
    names.append("t0")
    if use_irf:
        names.append("fwhm")
    configured = settings.get("params", {})
    parameters = []
    for name in names:
        options = configured.get(name, {})
        initial = options.get("initial")
        if name == "t0":
            initial = _time_zero(settings)
        elif initial is not None:
            initial = float(initial)
        positive = name.startswith("tau") or name == "fwhm"
        lower = options.get("lower")
        upper = options.get("upper")
        lower = (0.0 if positive else -np.inf) if lower is None else float(lower)
        upper = np.inf if upper is None else float(upper)
        fixed = bool(options.get("fixed", name in ("t0", "fwhm")))
        if not lower <= upper or (lower == upper and not fixed):
            raise ValueError(f"{name}: lower bound must be below the upper bound.")
        if positive and (lower < 0 or upper <= 0):
            raise ValueError(f"{name}: use bounds compatible with a positive value.")
        if initial is None and (fixed or name == "fwhm"):
            raise ValueError(f"{name}: enter a value.")
        if initial is not None and (not np.isfinite(initial)
                                    or not lower <= initial <= upper
                                    or (positive and initial <= 0)):
            raise ValueError(f"{name}: initial or fixed value is outside its valid range.")
        parameters.append(_Parameter(name, initial, lower, upper, fixed))
    return parameters


def _basis(times, taus, t0, fwhm=None):
    """Columns of unit-amplitude decays in the caller's component order."""
    taus = np.asarray(taus, dtype=float)
    delay = times[:, None] - t0
    if fwhm is None:
        with np.errstate(over="ignore", under="ignore"):
            return np.exp(-delay / taus)
    from scipy.special import erfcx, ndtr

    sigma = fwhm / (2.0 * np.sqrt(2.0 * np.log(2.0)))
    with np.errstate(over="ignore", under="ignore"):
        z, ratio = np.broadcast_arrays(delay / sigma, sigma / taus)
        early = z < ratio
        result = np.empty_like(z)
        # For early times combine the large exponential and Gaussian tail
        # algebraically before evaluation to avoid overflow and cancellation.
        result[early] = (0.5 * np.exp(-0.5 * z[early] ** 2)
                         * erfcx((ratio[early] - z[early]) / np.sqrt(2.0)))
        late = ~early
        delay_grid = np.broadcast_to(delay, z.shape)
        tau_grid = np.broadcast_to(taus, z.shape)
        exponent = (0.5 * sigma * ratio[late] - delay_grid[late]) / tau_grid[late]
        result[late] = np.exp(exponent) * ndtr(z[late] - ratio[late])
    return result


def _design(times, values, count, background):
    shape = _basis(times, [values[f"tau{i}"] for i in range(1, count + 1)],
                   values["t0"], values.get("fwhm"))
    if background:
        return np.column_stack((shape, np.ones(times.size)))
    return shape


def _search_limits(parameter, first, last):
    lo = max(parameter.lower, min(first, parameter.upper))
    hi = min(parameter.upper, max(last, parameter.lower))
    if lo == hi:
        if lo == parameter.lower:
            hi = min(parameter.upper, lo * 10.0)
        else:
            lo = max(parameter.lower, hi / 10.0)
    return lo, hi


def _starts(parameters, times):
    distinct = np.unique(times)
    span = float(np.ptp(distinct)) if distinct.size else 0.0
    span = span if span > 0 else 1.0
    gap = float(np.quantile(np.diff(distinct), 0.1)) if distinct.size > 1 else span
    lifetimes = [p for p in parameters if p.name.startswith("tau") and not p.fixed]
    base = {p.name: p.initial for p in parameters if p.initial is not None}
    limits = [_search_limits(p, max(gap * 0.5, span * 1e-9), span * 2.0)
              for p in lifetimes]
    grid = [np.geomspace(lo, hi, 9) for lo, hi in limits]
    first = base.copy()
    for index, (parameter, samples) in enumerate(zip(lifetimes, grid)):
        first.setdefault(parameter.name, float(samples[3 + index]))
    yield first
    if not lifetimes:
        return
    for indices in combinations(range(9), len(lifetimes)):
        yield {**base, **{p.name: float(samples[index])
                          for p, samples, index in zip(lifetimes, grid, indices)}}


def _linear_fit(design, signal, sqrt_weight, linear, values):
    rhs = signal.copy()
    free = []
    for i, parameter in enumerate(linear):
        if parameter.fixed:
            rhs -= design[:, i] * values[parameter.name]
        else:
            free.append(i)
    if free:
        matrix = design[:, free] * sqrt_weight[:, None]
        target = rhs * sqrt_weight
        lower = [linear[i].lower for i in free]
        upper = [linear[i].upper for i in free]
        if np.any(np.isfinite(lower)) or np.any(np.isfinite(upper)):
            from scipy.optimize import lsq_linear

            result = lsq_linear(matrix, target, bounds=(lower, upper), method="bvls")
            if not result.success:
                raise RuntimeError("The bounded amplitude fit did not converge.")
            coefficients = result.x
        else:
            coefficients = np.linalg.lstsq(matrix, target, rcond=None)[0]
        values.update((linear[i].name, float(value)) for i, value in zip(free, coefficients))
    return design @ np.array([values[p.name] for p in linear])


def _problem(times, values, settings):
    times, values = _series(times, values)
    parameters = _parameters(settings)
    count = int(settings.get("components", 1))
    background = bool(settings.get("background", False))
    linear = [p for p in parameters if p.name.startswith("A") or p.name == "C"]
    mask = fit_mask(times, values, settings)
    return times, values, parameters, count, background, linear, mask


def _prediction_domain(times, settings, t0):
    domain = _domain(times, settings)
    if not settings.get("irf", False):
        domain &= times >= t0
    return domain


def preview_kinetics(times, values, settings):
    """Evaluate the initial model, estimating unspecified linear coefficients."""
    times, values, parameters, count, background, linear, mask = _problem(times, values, settings)
    if not np.any(mask):
        raise ValueError("No usable samples in the fitting range.")
    initial = next(_starts(parameters, times[mask]))
    for parameter in linear:
        if parameter.initial is not None:
            initial[parameter.name] = parameter.initial
    missing = [_Parameter(p.name, p.initial, p.lower, p.upper, p.name in initial)
               for p in linear]
    _linear_fit(_design(times[mask], initial, count, background), values[mask],
                np.ones(np.count_nonzero(mask)), missing, initial)
    domain = _prediction_domain(times, settings, initial["t0"])
    predicted = np.full(times.shape, np.nan)
    predicted[domain] = (_design(times[domain], initial, count, background)
                         @ [initial[p.name] for p in linear])
    return predicted


def _at_bound(parameter, value):
    if parameter.fixed:
        return False
    for bound in (parameter.lower, parameter.upper):
        if np.isfinite(bound) and abs(value - bound) <= 1e-7 * max(
                abs(value), abs(bound), np.finfo(float).eps):
            return True
    return False


def _uncertainty_details(times, best, parameters, linear, count, background,
                         sqrt_weight, weighted_rss, absolute_weights, active_bounds):
    free = [p for p in parameters if not p.fixed]
    if not free:
        return {}, [], False, None, []
    design = _design(times, best, count, background)
    coefficients = np.array([best[p.name] for p in linear])
    columns = {p.name: design[:, index] for index, p in enumerate(linear)}
    for parameter in free:
        name = parameter.name
        if name in columns:
            continue
        value = best[name]
        scale = value if parameter.positive else max(abs(value), np.ptp(times) / 100.0, 1e-6)
        step = np.cbrt(np.finfo(float).eps) * scale
        high = _design(times, {**best, name: value + step}, count, background)
        low = _design(times, {**best, name: value - step}, count, background)
        columns[name] = ((high - low) @ coefficients) / (2.0 * step)
    jacobian = np.column_stack([columns[p.name] * sqrt_weight for p in free])
    norms = np.linalg.norm(jacobian, axis=0)
    if not np.all(np.isfinite(norms) & (norms > 0.0)):
        return {}, [], True, None, []
    _, singular, vectors = np.linalg.svd(jacobian / norms, full_matrices=False)
    if singular[-1] <= 1e-8 * singular[0]:
        return {}, [], True, None, []
    scaled = (vectors.T / singular) / norms[:, None]
    covariance = scaled @ scaled.T
    errors = np.sqrt(np.diag(covariance))
    correlation = covariance / errors[:, None] / errors
    variance_scale = 1.0 if absolute_weights else (weighted_rss / (times.size - len(free)))
    full_covariance = covariance * variance_scale
    if not absolute_weights:
        errors = errors * np.sqrt(variance_scale)
    available = [i for i, p in enumerate(free) if p.name not in active_bounds]
    return ({free[i].name: float(errors[i]) for i in available},
            [{"first": free[i].name, "second": free[j].name, "value": float(correlation[i, j])}
             for i, j in combinations(available, 2)], False,
            full_covariance, [p.name for p in free])


def _uncertainty(times, best, parameters, linear, count, background,
                 sqrt_weight, weighted_rss, absolute_weights, active_bounds):
    errors, correlations, singular, _cov, _names = _uncertainty_details(
        times, best, parameters, linear, count, background,
        sqrt_weight, weighted_rss, absolute_weights, active_bounds)
    return errors, correlations, singular


def compute_average_lifetimes(parameters, covariance=None, parameter_names=None, *, converged=True):
    """Compute amplitude- and intensity-weighted average lifetimes and propagated SEs.

    Returns ``None`` when the fit did not converge, has fewer than two exponential
    components, has non-positive/zero terms, or mixes positive and negative amplitudes.
    """
    if not converged:
        return None
    tau_rows = {}
    amp_rows = {}
    params = list(parameters or ())
    for row in params:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "")
        if name.startswith("tau") and name[3:].isdigit():
            tau_rows[int(name[3:])] = row
        elif name.startswith("A") and name[1:].isdigit():
            amp_rows[int(name[1:])] = row
    if len(tau_rows) < 2 or set(tau_rows.keys()) != set(amp_rows.keys()):
        return None

    pairs = [(tau_rows[idx], amp_rows[idx]) for idx in sorted(tau_rows)]
    taus = []
    amps = []
    for t_row, a_row in pairs:
        try:
            tv = float(t_row["value"])
            av = float(a_row["value"])
        except (KeyError, TypeError, ValueError):
            return None
        if not (np.isfinite(tv) and np.isfinite(av) and tv > 0.0 and av != 0.0):
            return None
        taus.append(tv)
        amps.append(av)

    if not (all(a > 0.0 for a in amps) or all(a < 0.0 for a in amps)):
        return None

    s0 = float(sum(amps))
    s1 = float(sum(a * t for a, t in zip(amps, taus)))
    s2 = float(sum(a * (t ** 2) for a, t in zip(amps, taus)))
    if not (np.isfinite(s0) and s0 != 0.0 and np.isfinite(s1) and s1 != 0.0 and np.isfinite(s2)):
        return None
    tau_amp = float(s1 / s0)
    tau_int = float(s2 / s1)
    if not (np.isfinite(tau_amp) and np.isfinite(tau_int)):
        return None

    stderr_amp = None
    stderr_int = None
    has_bound = any(bool(row.get("at_bound")) for pair in pairs for row in pair)
    if not has_bound and covariance is not None:
        cov = np.asarray(covariance, dtype=float)
        if (cov.ndim == 2 and cov.shape[0] == cov.shape[1]
                and cov.shape[0] > 0 and np.all(np.isfinite(cov))):
            if parameter_names is not None:
                names = [str(n) for n in parameter_names]
            elif cov.shape[0] == len(params):
                names = [str(p.get("parameter") or p.get("name") or "") for p in params]
            else:
                names = [str(p.get("parameter") or p.get("name") or "")
                         for p in params if not p.get("fixed")]
            if len(names) == cov.shape[0]:
                cov_idx = {name: i for i, name in enumerate(names)}
                grad_amp = np.zeros(cov.shape[0], dtype=float)
                grad_int = np.zeros(cov.shape[0], dtype=float)
                valid_grad = True
                has_free_term = False
                for t_row, a_row in pairs:
                    tv = float(t_row["value"])
                    av = float(a_row["value"])
                    if not t_row.get("fixed"):
                        key = str(t_row.get("parameter") or t_row.get("name") or "")
                        idx = cov_idx.get(key)
                        if idx is None:
                            idx = cov_idx.get(str(t_row.get("name") or ""))
                        if idx is None:
                            valid_grad = False
                            break
                        grad_amp[idx] = av / s0
                        grad_int[idx] = av * (2.0 * tv - tau_int) / s1
                        has_free_term = True
                    if not a_row.get("fixed"):
                        key = str(a_row.get("parameter") or a_row.get("name") or "")
                        idx = cov_idx.get(key)
                        if idx is None:
                            idx = cov_idx.get(str(a_row.get("name") or ""))
                        if idx is None:
                            valid_grad = False
                            break
                        grad_amp[idx] = (tv - tau_amp) / s0
                        grad_int[idx] = tv * (tv - tau_int) / s1
                        has_free_term = True
                if valid_grad and has_free_term:
                    var_amp = float(grad_amp @ cov @ grad_amp)
                    var_int = float(grad_int @ cov @ grad_int)
                    if np.isfinite(var_amp):
                        stderr_amp = float(np.sqrt(max(0.0, var_amp)))
                    if np.isfinite(var_int):
                        stderr_int = float(np.sqrt(max(0.0, var_int)))

    return {
        "amplitude_weighted_ps": tau_amp,
        "amplitude_weighted_stderr_ps": stderr_amp,
        "intensity_weighted_ps": tau_int,
        "intensity_weighted_stderr_ps": stderr_int,
    }


def fit_kinetics(times, values, settings, *, weights=None, is_cancelled=None, progress=None):
    """Fit a trace by bounded multi-start variable projection.

    Weights are inverse variances up to an overall factor, or absolute inverse
    variances if settings['absolute_weights'] is true.
    """
    from scipy.optimize import least_squares

    def check_cancel():
        if is_cancelled is not None and is_cancelled():
            raise FitCancelled()

    check_cancel()
    times, values, parameters, count, background, linear, mask = _problem(times, values, settings)
    t, y = times[mask], values[mask]
    free = [p for p in parameters if not p.fixed]
    if t.size <= len(free) or np.unique(t).size < len(free):
        raise ValueError("Too few usable or distinct time points for the free parameters.")
    if weights is None:
        weights = settings.get("weights")
    if weights is None:
        sqrt_weight = np.ones(t.size)
    else:
        weights = np.asarray(weights, dtype=float)
        if weights.shape != times.shape or np.any(~np.isfinite(weights[mask]) | (weights[mask] <= 0)):
            raise ValueError("Weights must match the trace and be finite and positive at fitted samples.")
        sqrt_weight = np.sqrt(weights[mask])
    absolute_weights = weights is not None and bool(settings.get("absolute_weights", False))
    signal_scale = float(np.max(np.abs(y) * sqrt_weight))
    optimization_scale = signal_scale if signal_scale > 0.0 else 1.0
    optimization_weight = sqrt_weight / optimization_scale
    nonlinear = [p for p in free if p not in linear]
    tail_t0_upper = None
    if not settings.get("irf", False):
        tail_t0 = next((p for p in nonlinear if p.name == "t0"), None)
        if tail_t0 is not None:
            if not any(p.name.startswith("A") and p.fixed and p.initial != 0 for p in linear):
                raise ValueError("A free t0 in a tail fit requires a fixed nonzero amplitude or IRF.")
            tail_t0_upper = min(tail_t0.upper, float(t.min()))
            if tail_t0.lower >= tail_t0_upper:
                raise ValueError("The lower bound of a free t0 must precede the first fitted sample.")

    def evaluate(candidate):
        check_cancel()
        return ((_linear_fit(_design(t, candidate, count, background), y,
                             optimization_weight, linear, candidate) - y)
                * optimization_weight)

    def encode(value, parameter):
        if not parameter.positive:
            return value
        if value == 0.0:
            value = np.finfo(float).tiny
        elif np.isposinf(value):
            value = np.finfo(float).max
        return np.log(value)

    lower = [encode(p.lower, p) for p in nonlinear]
    upper = [tail_t0_upper if p.name == "t0" and tail_t0_upper is not None else encode(p.upper, p)
             for p in nonlinear]
    ranked = []
    seen = set()
    for seed in _starts(parameters, t):
        point = tuple(encode(seed[p.name], p) for p in nonlinear)
        if point in seen:
            continue
        seen.add(point)
        residual = evaluate(seed.copy())
        ranked.append((float(residual @ residual), point, seed))
    selected = [ranked[0], *sorted(ranked[1:], key=lambda item: item[0])[:7]]
    runs = []
    best_run = None
    for index, (_, point, seed) in enumerate(selected, start=1):
        def candidate_at(position):
            return {**seed, **{p.name: float(np.exp(x) if p.positive else x)
                               for p, x in zip(nonlinear, position)}}

        def callback(_position):
            check_cancel()

        if nonlinear:
            solved = least_squares(lambda position: evaluate(candidate_at(position)), point,
                                   bounds=(lower, upper), method="trf", x_scale="jac",
                                   max_nfev=120, callback=callback,
                                   ftol=1e-10, xtol=1e-10, gtol=1e-12)
            candidate = candidate_at(solved.x)
            converged, message, evaluations = bool(solved.success), solved.message, solved.nfev
            active = {p.name for p, flag in zip(nonlinear, solved.active_mask) if flag}
        else:
            candidate = seed.copy()
            converged, message, evaluations = True, "Linear solution or fixed model.", 1
            active = set()
        residual = evaluate(candidate)
        rss = float(residual @ residual)
        runs.append({"initial": seed, "weighted_rss": rss * optimization_scale ** 2,
                     "converged": converged,
                     "lifetimes_ps": sorted(candidate[f"tau{i}"] for i in range(1, count + 1)),
                     "evaluations": int(evaluations), "message": message})
        score = (not converged, rss)
        if best_run is None or score < best_run[0]:
            best_run = (score, candidate, message, active)
        if progress is not None:
            progress(index, len(selected))
    check_cancel()
    score, best, message, active_bounds = best_run
    converged = not score[0]

    domain = _prediction_domain(times, settings, best["t0"])
    range_ps = settings.get("range_ps")
    if range_ps is None:
        range_ps = [float(times[domain].min()), float(times[domain].max())]
    order = sorted(range(1, count + 1), key=lambda i: best[f"tau{i}"])
    design = _design(times[domain], best, count, background)
    predictions = design @ [best[p.name] for p in linear]
    components = np.full((count, times.size), np.nan)
    for position, source in enumerate(order):
        components[position, domain] = design[:, source - 1] * best[f"A{source}"]
    predicted = np.full(times.shape, np.nan)
    predicted[domain] = predictions
    residuals = np.full(times.shape, np.nan)
    residuals[mask] = y - predicted[mask]
    raw_residual = residuals[mask]
    weighted = raw_residual * sqrt_weight
    weighted_rss = float(weighted @ weighted)
    active_bounds.update(p.name for p in free if _at_bound(p, best[p.name]))
    errors, correlations, singular, cov_matrix, free_names = _uncertainty_details(
        t, best, parameters, linear, count, background, sqrt_weight, weighted_rss,
        absolute_weights, active_bounds)
    names = {f"{key}{i}": f"{key}{rank}" for rank, i in enumerate(order, 1)
             for key in ("tau", "A")}
    ordered = [parameters[2 * (i - 1) + offset] for i in order for offset in (0, 1)]
    ordered.extend(parameters[2 * count:])
    rows = [{"name": names.get(p.name, p.name), "parameter": p.name, "value": best[p.name],
             "initial": p.initial, "stderr": errors.get(p.name) if converged else None,
             "fixed": p.fixed, "lower": p.lower, "upper": p.upper,
             "at_bound": p.name in active_bounds} for p in ordered]
    average_lifetimes = compute_average_lifetimes(
        rows, covariance=cov_matrix, parameter_names=free_names, converged=converged)
    correlation = np.full((len(rows), len(rows)), np.nan)
    indexes = {p.name: i for i, p in enumerate(ordered)}
    if converged:
        for pair in correlations:
            i, j = indexes[pair["first"]], indexes[pair["second"]]
            correlation[i, j] = correlation[j, i] = pair["value"]
        for name in errors:
            correlation[indexes[name], indexes[name]] = 1.0

    warnings = []
    if not converged:
        warnings.append("The solver did not converge within the search budget.")
    if singular:
        warnings.append("The parameters are poorly distinguished by these samples.")
    if any(row["at_bound"] for row in rows):
        warnings.append("One or more parameters are at a bound.")
    sorted_taus = np.array([best[f"tau{i}"] for i in order])
    if np.any(sorted_taus[1:] < 1.25 * sorted_taus[:-1]):
        warnings.append("Some lifetimes are close together.")
    if sorted_taus[-1] > np.ptp(t):
        warnings.append("The slowest lifetime exceeds the observation span.")
    completed = [run for run in runs if run["converged"]]
    if completed:
        comparable = min(run["weighted_rss"] for run in completed) * 1.05
        comparable += 1e-12 * optimization_scale ** 2
        alternatives = [run["lifetimes_ps"] for run in completed
                        if run["weighted_rss"] <= comparable]
        if len(alternatives) < len(completed):
            warnings.append("Different initial guesses led to different residual costs.")
        if np.any(np.max(alternatives, axis=0) > 1.5 * np.min(alternatives, axis=0)):
            warnings.append("Similar residual costs were found with different lifetimes.")
    if np.any(np.abs(correlation[np.triu_indices(len(rows), 1)]) > 0.98):
        warnings.append("Some fitted parameters are strongly correlated.")

    n = t.size
    lag1 = None
    residual_scale = float(np.max(np.abs(raw_residual)))
    if n >= 12 and residual_scale > 1e-8 * float(np.max(np.abs(y))):
        chronological = raw_residual[np.argsort(t, kind="stable")] / residual_scale
        if np.std(chronological[:-1]) > 0 and np.std(chronological[1:]) > 0:
            lag1 = float(np.corrcoef(chronological[:-1], chronological[1:])[0, 1])
            if abs(lag1) > 0.5:
                warnings.append("Residuals show substantial correlation between adjacent samples.")
    k = len(free) + int(not absolute_weights)
    aic = bic = None
    log_variances = -2.0 * float(np.sum(np.log(sqrt_weight)))
    if converged and absolute_weights:
        deviance = weighted_rss + n * np.log(2.0 * np.pi) + log_variances
    elif converged and weighted_rss > n * (np.finfo(float).eps * signal_scale) ** 2:
        deviance = n * (1.0 + np.log(2.0 * np.pi) + np.log(weighted_rss / n)) + log_variances
    else:
        deviance = np.nan
    if np.isfinite(deviance):
        aic, bic = float(deviance + 2 * k), float(deviance + np.log(n) * k)
    elif converged:
        warnings.append("AIC and BIC are unavailable for a degenerate residual likelihood.")

    normalized = {
        "components": count, "background": background, "irf": bool(settings.get("irf", False)),
        "range_ps": list(range_ps),
        "exclude_ps": [list(interval) for interval in settings.get("exclude_ps", ())],
        "params": {p.name: {"initial": p.initial, "lower": p.lower, "upper": p.upper,
                            "fixed": p.fixed} for p in parameters},
        "weights": weights, "absolute_weights": absolute_weights,
    }
    if settings.get("params", {}).get("t0", {}).get("range_start"):
        normalized["params"]["t0"]["range_start"] = True
    return {
        "parameters": rows, "predicted": predicted, "components": components,
        "residuals": residuals, "mask": mask, "rmse": float(np.sqrt(np.mean(raw_residual ** 2))),
        "max_abs_residual": residual_scale, "lag1_residual_correlation": lag1,
        "aic": aic, "bic": bic, "n_points": int(n), "n_free": len(free), "aic_parameters": k,
        "converged": converged, "message": message, "warnings": warnings,
        "average_lifetimes": average_lifetimes,
        "correlation": correlation, "starts": runs, "settings": normalized,
        "uncertainty_method": "Local Jacobian of the full model",
        "optimizer": {"method": "trf", "evaluations_per_start": 120, "screened": len(ranked),
                      "ftol": 1e-10, "xtol": 1e-10, "gtol": 1e-12},
    }
