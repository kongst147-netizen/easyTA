"""Shared-lifetime exponential fits of wavelength-by-time TA matrices."""

import hashlib
import struct

import numpy as np

from .kinetics import FitCancelled, _at_bound, _basis, _design, _parameters, _starts


def _interval(value, axis_name):
    lo, hi = map(float, value)
    if not (np.isfinite(lo) and np.isfinite(hi) and lo <= hi):
        raise ValueError(f"{axis_name} intervals require finite, ordered endpoints.")
    return lo, hi


def _selection(axis, bounds, exclusions, axis_name):
    domain = np.isfinite(axis)
    if bounds is not None:
        lo, hi = _interval(bounds, axis_name)
        domain &= (axis >= lo) & (axis <= hi)
    selected = domain.copy()
    for interval in exclusions:
        lo, hi = _interval(interval, axis_name)
        selected &= (axis < lo) | (axis > hi)
    return domain, selected


def _groups(times, values, mask, weights, linear_count, check_cancel):
    """Group rows with identical valid samples and weights for multi-RHS solves."""
    groups = {}
    for row in np.flatnonzero(mask.any(axis=1)):
        check_cancel()
        columns = np.flatnonzero(mask[row])
        sqrt_weight = (np.ones(columns.size) if weights is None
                       else np.sqrt(weights[row, columns]))
        key = columns.tobytes(), sqrt_weight.tobytes()
        if key not in groups:
            if np.unique(times[columns]).size < linear_count:
                raise ValueError("A wavelength has too few distinct time points for this model.")
            groups[key] = ([], columns, sqrt_weight)
        groups[key][0].append(row)
    return [(rows, columns, sqrt_weight, values[np.ix_(rows, columns)].T * sqrt_weight[:, None])
            for rows, columns, sqrt_weight in groups.values()]


def _uncertainty(times, best, count, background, free, design, coefficients, groups,
                 scaled_rss, dof, absolute_weights, scale, active, signal_norm, check_cancel):
    """Compute the shared covariance after eliminating the linear nuisance terms."""
    step = np.cbrt(np.finfo(float).eps)
    indices = np.array([int(p.name[3:]) - 1 for p in free], dtype=int)
    derivatives = []
    for parameter, index in zip(free, indices):
        name = parameter.name
        high = _design(times, {**best, name: best[name] * np.exp(step)}, count, background)
        low = _design(times, {**best, name: best[name] * np.exp(-step)}, count, background)
        derivatives.append((high[:, index] - low[:, index]) / (2.0 * step))
    jacobian = np.column_stack(derivatives) if derivatives else np.empty((times.size, 0))
    information = np.zeros((len(free), len(free)))
    for rows, columns, sqrt_weight, _target in groups:
        check_cancel()
        linear = design[columns] * sqrt_weight[:, None]
        left, singular, _right = np.linalg.svd(linear, full_matrices=False)
        if singular[-1] <= 1e-8 * singular[0]:
            return {}, None, True
        weighted = jacobian[columns] * (sqrt_weight / scale)[:, None]
        projected = weighted - left @ (left.T @ weighted)
        spectral = coefficients[np.ix_(indices, rows)]
        information += (projected.T @ projected) * (spectral @ spectral.T)
    if not free:
        return {}, None, False
    norms = np.sqrt(np.diag(information))
    if not np.all(np.isfinite(norms) & (norms > max(signal_norm, 1.0) * 1e-10)):
        return {}, None, True
    eigenvalues, eigenvectors = np.linalg.eigh(information / norms[:, None] / norms)
    if eigenvalues[0] <= 1e-14 * eigenvalues[-1]:
        return {}, None, True
    inverse = (eigenvectors / np.sqrt(eigenvalues)) / norms[:, None]
    covariance = inverse @ inverse.T
    deviations = np.sqrt(np.diag(covariance))
    correlation = covariance / deviations[:, None] / deviations
    multiplier = 1.0 / scale if absolute_weights else np.sqrt(scaled_rss / dof)
    return ({p.name: float(error * multiplier * best[p.name])
             for p, error in zip(free, deviations) if p.name not in active}, correlation, False)


def fit_global_kinetics(times, wavelengths, values, settings, *, weights=None,
                        is_cancelled=None, progress=None):
    """Fit common lifetimes with signed wavelength-dependent amplitudes.

    The input, prediction, residuals, weights, and mask are wavelength by time.
    DADS are component by wavelength in ascending lifetime order. Weights are
    inverse variances up to a common factor unless absolute_weights is set.
    """
    from scipy.optimize import least_squares

    def check_cancel():
        if is_cancelled is not None and is_cancelled():
            raise FitCancelled()

    check_cancel()
    times = np.asarray(times, dtype=float)
    wavelengths = np.asarray(wavelengths, dtype=float)
    values = np.asarray(values, dtype=float)
    if (times.ndim != 1 or wavelengths.ndim != 1
            or values.shape != (wavelengths.size, times.size)):
        raise ValueError("The signal matrix must have one row per wavelength and one column per time point.")

    params = {name: options for name, options in settings.get("params", {}).items()
              if name.startswith("tau") or name in ("t0", "fwhm")}
    parameters = [p for p in _parameters({**settings, "params": params})
                  if p.name in ("t0", "fwhm") or p.name.startswith("tau")]
    if any(not p.fixed for p in parameters if not p.name.startswith("tau")):
        raise ValueError("Enter a fixed time zero and, when enabled, a fixed IRF width.")
    count = int(settings.get("components", 1))
    background = bool(settings.get("background", False))
    irf = bool(settings.get("irf", False))
    t0 = next(p.initial for p in parameters if p.name == "t0")
    range_ps = settings.get("range_ps")
    range_nm = settings.get("range_nm")
    exclude_ps = list(settings.get("exclude_ps", ()))
    exclude_nm = list(settings.get("exclude_nm", ()))
    time_domain, time_mask = _selection(times, range_ps, exclude_ps, "Time")
    wavelength_domain, wavelength_mask = _selection(wavelengths, range_nm, exclude_nm, "Wavelength")
    if not irf and range_ps is None:
        time_domain &= times >= t0
        time_mask &= times >= t0
    mask = wavelength_mask[:, None] & time_mask & np.isfinite(values)
    if not irf and np.any(mask[:, times < t0]):
        raise ValueError("Tail fitting starts at or after time zero. Adjust the range or enable IRF.")
    time_domain &= irf | (times >= t0)
    fitted_rows = mask.any(axis=1)
    if not fitted_rows.any():
        raise ValueError("No usable samples in the fitting range.")

    free = [p for p in parameters if not p.fixed]
    linear_count = count + int(background)
    n_points = int(mask.sum())
    n_free = int(fitted_rows.sum()) * linear_count + len(free)
    if n_points <= n_free:
        raise ValueError("Too few usable samples for the free parameters.")
    if weights is None:
        weights = settings.get("weights")
    if weights is not None:
        weights = np.asarray(weights, dtype=float)
        if weights.shape != values.shape or not np.all(np.isfinite(weights[mask]) & (weights[mask] > 0)):
            raise ValueError("Weights must match the matrix and be finite and positive at fitted samples.")
    absolute_weights = weights is not None and bool(settings.get("absolute_weights", False))

    # Compact the time axis for the solve, preserving each row's sample mask.
    used_times = mask.any(axis=0)
    times_used = times[used_times]
    groups = _groups(times_used, values[:, used_times], mask[:, used_times],
                     None if weights is None else weights[:, used_times], linear_count, check_cancel)
    signal_scale = max(float(np.max(np.abs(target))) for _, _, _, target in groups)
    scale = signal_scale if signal_scale > 0.0 else 1.0
    groups = [(rows, columns, sqrt_weight, target / scale)
              for rows, columns, sqrt_weight, target in groups]

    def solve_linear(candidate, return_coefficients=False):
        check_cancel()
        design = _design(times_used, candidate, count, background)
        if return_coefficients:
            coefficients = np.full((linear_count, wavelengths.size), np.nan)
        residual_vectors = []
        for rows, columns, sqrt_weight, target in groups:
            check_cancel()
            matrix = design[columns] * sqrt_weight[:, None]
            scaled_coefficients = np.linalg.lstsq(matrix, target, rcond=None)[0]
            residual_vectors.append((matrix @ scaled_coefficients - target).ravel())
            if return_coefficients:
                coefficients[:, rows] = scaled_coefficients * scale
        residual = np.concatenate(residual_vectors)
        return (residual, coefficients, design) if return_coefficients else residual

    lower = [np.log(p.lower) if p.lower > 0 else np.log(np.finfo(float).tiny) for p in free]
    upper = [np.log(p.upper) if np.isfinite(p.upper) else np.log(np.finfo(float).max) for p in free]
    ranked = []
    seen = set()
    for seed in _starts(parameters, times_used):
        point = tuple(np.log(seed[p.name]) for p in free)
        if point in seen:
            continue
        seen.add(point)
        residual = solve_linear(seed)
        ranked.append((float(residual @ residual), point, seed))
    starts = [ranked[0], *sorted(ranked[1:], key=lambda run: run[0])[:7]]
    runs = []
    best_run = None
    for index, (_, point, seed) in enumerate(starts, start=1):
        def candidate_at(position):
            return {**seed, **{p.name: float(np.exp(x)) for p, x in zip(free, position)}}

        if free:
            solved = least_squares(lambda position: solve_linear(candidate_at(position)), point,
                                   bounds=(lower, upper), method="trf", x_scale="jac", max_nfev=120,
                                   ftol=1e-10, xtol=1e-10, gtol=1e-12)
            candidate = candidate_at(solved.x)
            converged, message, evaluations = bool(solved.success), solved.message, int(solved.nfev)
            active = {p.name for p, flag in zip(free, solved.active_mask) if flag}
        else:
            candidate, converged, message, evaluations = seed, True, "Linear solution or fixed model.", 1
            active = set()
        residual = solve_linear(candidate)
        rss = float(residual @ residual)
        score = (not converged, rss)
        if best_run is None or score < best_run[0]:
            best_run = score, candidate, message, active
        runs.append({"initial": seed, "weighted_rss": rss * scale ** 2, "converged": converged,
                     "lifetimes_ps": sorted(candidate[f"tau{i}"] for i in range(1, count + 1)),
                     "evaluations": evaluations, "message": message})
        if progress is not None:
            progress(index, len(starts))

    score, best, message, active = best_run
    converged, scaled_rss = not score[0], score[1]
    _, coefficients, design = solve_linear(best, return_coefficients=True)
    active.update(p.name for p in free if _at_bound(p, best[p.name]))
    errors, correlation, singular = _uncertainty(
        times_used, best, count, background, free, design, coefficients, groups, scaled_rss,
        n_points - n_free, absolute_weights, scale, active,
        np.sqrt(sum(np.sum(target ** 2) for _, _, _, target in groups)), check_cancel)

    lifetimes = parameters[:count]
    order = sorted(range(count), key=lambda i: best[lifetimes[i].name])
    sorted_taus = np.array([best[lifetimes[i].name] for i in order])
    ordered = [lifetimes[i] for i in order] + parameters[count:]
    rows = [{"name": f"tau{i + 1}" if i < count else p.name, "parameter": p.name,
             "value": best[p.name], "initial": p.initial, "stderr": errors.get(p.name) if converged else None,
             "fixed": p.fixed, "lower": p.lower, "upper": p.upper, "at_bound": p.name in active}
            for i, p in enumerate(ordered)]
    ordered_correlation = np.full((len(rows), len(rows)), np.nan)
    if converged and correlation is not None:
        free_indices = {p.name: i for i, p in enumerate(free)}
        row_indices = [i for i, row in enumerate(rows) if row["stderr"] is not None]
        corr_indices = [free_indices[rows[i]["parameter"]] for i in row_indices]
        ordered_correlation[np.ix_(row_indices, row_indices)] = correlation[np.ix_(corr_indices, corr_indices)]

    predicted = np.full(values.shape, np.nan)
    predicted[np.ix_(fitted_rows, time_domain)] = (
        coefficients[:, fitted_rows].T @ _design(times[time_domain], best, count, background).T)
    residuals = np.full(values.shape, np.nan)
    raw_residual = values[mask] - predicted[mask]
    residuals[mask] = raw_residual
    warnings = []
    if not converged:
        warnings.append("The solver did not converge within the search budget.")
    if singular:
        warnings.append("The parameters are poorly distinguished by these samples.")
    if active:
        warnings.append("One or more parameters are at a bound.")
    if np.any(sorted_taus[1:] < 1.25 * sorted_taus[:-1]):
        warnings.append("Some lifetimes are close together.")
    if sorted_taus[-1] > np.ptp(times_used):
        warnings.append("The slowest lifetime exceeds the observation span.")
    if np.any(wavelength_mask & ~fitted_rows):
        warnings.append("Some selected wavelengths have no usable samples.")
    if np.any(np.abs(ordered_correlation[np.triu_indices(len(rows), 1)]) > 0.98):
        warnings.append("Some fitted parameters are strongly correlated.")
    alternatives = [run["lifetimes_ps"] for run in runs
                    if run["converged"] and run["weighted_rss"] <= (1.05 * scaled_rss + 1e-12) * scale ** 2]
    if alternatives and np.any(np.max(alternatives, axis=0) > 1.5 * np.min(alternatives, axis=0)):
        warnings.append("Similar residual costs were found with different lifetimes.")

    k = n_free + int(not absolute_weights)
    weighted_rss = scaled_rss * scale ** 2
    log_variances = 0.0 if weights is None else -float(np.log(weights[mask]).sum())
    deviance = np.nan
    if converged and absolute_weights:
        deviance = weighted_rss + n_points * np.log(2.0 * np.pi) + log_variances
    elif converged and scaled_rss > n_points * np.finfo(float).eps ** 2:
        log_variance = np.log(scaled_rss / n_points) + 2.0 * np.log(scale)
        deviance = n_points * (1.0 + np.log(2.0 * np.pi) + log_variance) + log_variances
    if converged and not np.isfinite(deviance):
        warnings.append("AIC and BIC are unavailable for a degenerate residual likelihood.")

    normalized = {
        "components": count, "background": background, "irf": irf,
        "range_ps": list(range_ps) if range_ps is not None else
        [float(times[time_domain].min()), float(times[time_domain].max())],
        "range_nm": list(range_nm) if range_nm is not None else
        [float(wavelengths[wavelength_domain].min()), float(wavelengths[wavelength_domain].max())],
        "exclude_ps": [list(interval) for interval in exclude_ps],
        "exclude_nm": [list(interval) for interval in exclude_nm],
        "params": {p.name: {"initial": p.initial, "lower": p.lower, "upper": p.upper,
                            "fixed": p.fixed} for p in parameters},
        "weights": weights, "absolute_weights": absolute_weights,
    }
    check_cancel()
    return {
        "parameters": rows, "dads": coefficients[order],
        "background_spectrum": coefficients[count] if background else None,
        "predicted": predicted, "residuals": residuals, "mask": mask,
        "rmse": float(np.sqrt(np.mean(raw_residual ** 2))), "weighted_rss": weighted_rss,
        "aic": float(deviance + 2 * k) if np.isfinite(deviance) else None,
        "bic": float(deviance + np.log(n_points) * k) if np.isfinite(deviance) else None,
        "n_points": n_points, "n_wavelengths": int(fitted_rows.sum()), "n_free": n_free, "aic_parameters": k,
        "converged": converged, "message": message, "warnings": warnings,
        "settings": normalized, "correlation": ordered_correlation, "starts": runs,
        "uncertainty_method": "Local Jacobian with the per-wavelength linear parameters projected out",
    }


def compute_svd_preview(times, wavelengths, values, settings=None, *, max_components=10):
    """Compute pre-fit SVD rank diagnostics and leading singular vectors on selected data."""
    times = np.asarray(times, dtype=float)
    wavelengths = np.asarray(wavelengths, dtype=float)
    values = np.asarray(values, dtype=float)
    if (times.ndim != 1 or wavelengths.ndim != 1
            or values.shape != (wavelengths.size, times.size)):
        raise ValueError("The signal matrix must have one row per wavelength and one column per time point.")

    cfg = settings or {}
    _, time_mask = _selection(times, cfg.get("range_ps"), cfg.get("exclude_ps", ()), "Time")
    _, wl_mask = _selection(wavelengths, cfg.get("range_nm"), cfg.get("exclude_nm", ()), "Wavelength")
    active = wl_mask[:, None] & time_mask[None, :] & np.isfinite(values)
    row_active = active.any(axis=1)
    col_active = active.any(axis=0)
    if not row_active.any() or not col_active.any():
        raise ValueError("No usable samples in the selected range.")

    sub_wl = wavelengths[row_active]
    sub_t = times[col_active]
    wl_order = np.argsort(sub_wl, kind="stable")
    t_order = np.argsort(sub_t, kind="stable")
    sub_wl = sub_wl[wl_order]
    sub_t = sub_t[t_order]

    matrix = values[np.ix_(row_active, col_active)][np.ix_(wl_order, t_order)].astype(float, copy=True)
    sub_mask = active[np.ix_(row_active, col_active)][np.ix_(wl_order, t_order)]
    imputed_points = int(np.count_nonzero(~sub_mask))
    had_missing = imputed_points > 0
    if had_missing:
        for row_idx in range(matrix.shape[0]):
            valid_row = sub_mask[row_idx]
            if valid_row.all():
                continue
            n_valid = int(np.count_nonzero(valid_row))
            if n_valid >= 2:
                matrix[row_idx, ~valid_row] = np.interp(
                    sub_t[~valid_row], sub_t[valid_row], matrix[row_idx, valid_row]
                )
            elif n_valid == 1:
                matrix[row_idx, ~valid_row] = matrix[row_idx, valid_row][0]
            else:
                matrix[row_idx, :] = 0.0

    U, s, Vt = np.linalg.svd(matrix, full_matrices=False)
    for k in range(s.size):
        anchor = int(np.argmax(np.abs(U[:, k])))
        if U[anchor, k] < 0.0:
            U[:, k] *= -1.0
            Vt[k, :] *= -1.0

    total_rank = int(s.size)
    tol = max(matrix.shape) * np.finfo(float).eps * (float(s[0]) if s.size else 0.0)
    numerical_rank = int(np.sum(s > tol)) if s.size else 0
    k_keep = min(max(int(max_components), 0), total_rank)
    k_vec = min(3, total_rank)
    sq = s ** 2
    energy = float(np.sum(sq))
    evr = (sq / energy) if (energy > 0.0 and np.isfinite(energy)) else np.zeros_like(s)
    cum = np.cumsum(evr)
    return {
        "singular_values": s[:k_keep],
        "total_rank": total_rank,
        "numerical_rank": numerical_rank,
        "explained_variance_ratio": evr[:k_keep],
        "cumulative_variance_ratio": cum[:k_keep],
        "left_vectors": U[:, :k_vec],
        "right_vectors": Vt[:k_vec, :],
        "wavelengths": sub_wl,
        "times": sub_t,
        "matrix_shape": (int(matrix.shape[0]), int(matrix.shape[1])),
        "had_missing": had_missing,
        "imputed_points": imputed_points,
    }


def _sequential_transform_matrix(taus, *, min_ratio=1.01):
    """Build lower-triangular Bateman matrix B mapping exponential basis to sequential species."""
    taus = np.asarray(taus, dtype=float).ravel()
    if taus.ndim != 1 or taus.size == 0 or not np.all(np.isfinite(taus)) or np.any(taus <= 0.0):
        raise ValueError("Sequential EADS requires positive finite lifetimes.")
    n = int(taus.size)
    if n >= 2:
        if np.any(taus[1:] <= taus[:-1]):
            raise ValueError("Sequential EADS requires strictly ascending lifetimes.")
        if np.any(taus[1:] / taus[:-1] < float(min_ratio)):
            raise ValueError("Lifetimes are too close for a well-conditioned sequential EADS transformation.")
    rates = 1.0 / taus
    B = np.zeros((n, n), dtype=float)
    B[0, 0] = 1.0
    for m in range(1, n):
        numerator = float(np.prod(rates[:m]))
        for j in range(m + 1):
            denom = float(np.prod([rates[l] - rates[j] for l in range(m + 1) if l != j]))
            if denom == 0.0 or not np.isfinite(denom):
                raise ValueError("Sequential EADS transformation is singular for these lifetimes.")
            B[m, j] = numerator / denom
    cond = float(np.linalg.cond(B))
    if not np.isfinite(cond) or cond > 1e8:
        raise ValueError("Sequential EADS transformation is ill-conditioned for these lifetimes.")
    return B, cond


def dads_to_eads(taus, dads, background_spectrum=None, *, min_ratio=1.01):
    """Transform parallel DADS(tau_1 < ... < tau_n) algebraically into sequential EADS."""
    taus = np.asarray(taus, dtype=float).ravel()
    dads = np.asarray(dads, dtype=float)
    if dads.ndim != 2 or dads.shape[0] != taus.size:
        raise ValueError("DADS shape must match the number of lifetimes.")
    B, cond = _sequential_transform_matrix(taus, min_ratio=min_ratio)
    eads = np.full_like(dads, np.nan, dtype=float)
    valid_cols = np.all(np.isfinite(dads), axis=0)
    if np.any(valid_cols):
        eads[:, valid_cols] = np.linalg.solve(B.T, dads[:, valid_cols])
    eads_inf = (None if background_spectrum is None
                else np.asarray(background_spectrum, dtype=float).copy())
    return {
        "eads": eads,
        "eads_inf": eads_inf,
        "transform_matrix": B,
        "condition_number": cond,
    }


def sequential_concentrations(times, taus, t0=0.0, fwhm=None, *, include_infinite=False, min_ratio=1.01):
    """Evaluate normalized sequential species concentrations c_1..c_n (and optional c_inf)."""
    times = np.asarray(times, dtype=float).ravel()
    taus = np.asarray(taus, dtype=float).ravel()
    B, _cond = _sequential_transform_matrix(taus, min_ratio=min_ratio)
    basis = _basis(times, taus, float(t0), None if fwhm is None else float(fwhm))
    if fwhm is None:
        basis = np.where((times >= float(t0))[:, None], basis, 0.0)
    conc = B @ basis.T
    if include_infinite:
        if fwhm is not None:
            from scipy.special import ndtr

            sigma = float(fwhm) / (2.0 * np.sqrt(2.0 * np.log(2.0)))
            h_irf = ndtr((times - float(t0)) / sigma)
        else:
            h_irf = (times >= float(t0)).astype(float)
        c_inf = h_irf - np.sum(conc, axis=0)
        conc = np.vstack((conc, c_inf[None, :]))
    return conc


def compute_sequential_view(times, result, settings, *, min_ratio=1.01):
    """Safely derive EADS and sequential concentration profiles from a global fit result."""
    times_arr = np.asarray(times, dtype=float).ravel()
    cfg = settings or {}
    params = {p.get("name"): p.get("value") for p in (result.get("parameters") or ())}
    count = int(cfg.get("components") or sum(1 for k in params if str(k).startswith("tau")))
    taus = [params.get(f"tau{i}") for i in range(1, count + 1)]
    if any(t is None for t in taus):
        return {
            "available": False,
            "reason": "Missing lifetime parameters for sequential EADS.",
            "eads": None,
            "eads_inf": None,
            "concentrations": None,
            "times": times_arr,
        }
    t0 = params.get("t0")
    if t0 is None:
        t0 = cfg.get("params", {}).get("t0", {}).get("initial", 0.0)
    irf = bool(cfg.get("irf", False))
    fwhm = params.get("fwhm") if irf else None
    if irf and fwhm is None:
        fwhm = cfg.get("params", {}).get("fwhm", {}).get("initial")
    try:
        eads_out = dads_to_eads(
            taus,
            result["dads"],
            background_spectrum=result.get("background_spectrum"),
            min_ratio=min_ratio,
        )
        conc = sequential_concentrations(
            times_arr,
            taus,
            t0=float(t0),
            fwhm=None if fwhm is None else float(fwhm),
            include_infinite=False,
            min_ratio=min_ratio,
        )
    except ValueError as exc:
        return {
            "available": False,
            "reason": str(exc),
            "eads": None,
            "eads_inf": None,
            "constant_offset": None,
            "concentrations": None,
            "times": times_arr,
        }
    return {
        "available": True,
        "reason": None,
        "eads": eads_out["eads"],
        "eads_inf": eads_out["eads_inf"],
        "constant_offset": eads_out["eads_inf"],
        "concentrations": conc,
        "times": times_arr,
        "taus": np.asarray(taus, dtype=float),
        "condition_number": eads_out["condition_number"],
    }


def _canonical_f64(arr):
    arr = np.asarray(arr, dtype="<f8")
    arr = np.where(np.isfinite(arr), arr, np.nan)
    arr = np.where(arr == 0.0, 0.0, arr)
    return np.ascontiguousarray(arr, dtype="<f8")


def input_matrix_sha256(times, wavelengths, values):
    """Return deterministic SHA-256 hex digest over canonical float64 (times, wavelengths, values)."""
    t_arr = _canonical_f64(times)
    w_arr = _canonical_f64(wavelengths)
    v_arr = _canonical_f64(values)
    if t_arr.ndim != 1 or w_arr.ndim != 1 or v_arr.shape != (w_arr.size, t_arr.size):
        raise ValueError("Invalid shapes for input_matrix_sha256.")
    digest = hashlib.sha256()
    digest.update(struct.pack("<QQ", w_arr.size, t_arr.size))
    digest.update(w_arr.tobytes())
    digest.update(t_arr.tobytes())
    digest.update(v_arr.tobytes())
    return digest.hexdigest()


def reconstruct_global_fit(times, wavelengths, values, settings, result):
    """Losslessly reconstruct predicted, residuals, and mask from compact v2 global fit fields."""
    times = np.asarray(times, dtype=float)
    wavelengths = np.asarray(wavelengths, dtype=float)
    values = np.asarray(values, dtype=float)
    if (times.ndim != 1 or wavelengths.ndim != 1
            or values.shape != (wavelengths.size, times.size)):
        raise ValueError("The signal matrix must have one row per wavelength and one column per time point.")

    cfg = settings or {}
    count = int(cfg.get("components", 1))
    background = bool(cfg.get("background", False))
    irf = bool(cfg.get("irf", False))

    rows = [p for p in (result.get("parameters") or ()) if isinstance(p, dict)]
    by_name = {str(p.get("name")): float(p["value"]) for p in rows}
    t0 = by_name.get("t0")
    if t0 is None:
        t0 = float(cfg.get("params", {}).get("t0", {}).get("initial", 0.0))
    param_values = {"t0": float(t0)}
    tau_entries = []
    for idx in range(1, count + 1):
        tau_key = f"tau{idx}"
        if tau_key not in by_name:
            raise ValueError(f"Missing parameter {tau_key} for global fit reconstruction.")
        row = next((p for p in rows if str(p.get("name")) == tau_key), {})
        orig_name = str(row.get("parameter") or tau_key)
        orig_pos = (int(orig_name[3:]) - 1
                    if orig_name.startswith("tau") and orig_name[3:].isdigit()
                    else idx - 1)
        tau_entries.append((orig_pos, idx - 1, float(by_name[tau_key])))

    # Replay _design and BLAS multiplication in the solver's original parameter
    # order so near-degenerate lifetimes reconstruct bit-identical predictions.
    if sorted(entry[0] for entry in tau_entries) == list(range(count)):
        tau_entries.sort(key=lambda entry: entry[0])
    dads_order = [entry[1] for entry in tau_entries]
    for slot, (_orig_pos, _row_idx, tau_val) in enumerate(tau_entries, 1):
        param_values[f"tau{slot}"] = tau_val
    if irf:
        fwhm = by_name.get("fwhm")
        if fwhm is None:
            fwhm = cfg.get("params", {}).get("fwhm", {}).get("initial")
        if fwhm is None:
            raise ValueError("Missing parameter fwhm for IRF global fit reconstruction.")
        param_values["fwhm"] = float(fwhm)

    time_domain, time_mask = _selection(times, cfg.get("range_ps"), cfg.get("exclude_ps", ()), "Time")
    _wl_domain, wl_mask = _selection(wavelengths, cfg.get("range_nm"), cfg.get("exclude_nm", ()), "Wavelength")
    if not irf and cfg.get("range_ps") is None:
        time_domain &= times >= t0
        time_mask &= times >= t0
    mask = wl_mask[:, None] & time_mask & np.isfinite(values)
    time_domain &= irf | (times >= t0)
    fitted_rows = mask.any(axis=1)

    dads = np.asarray(result["dads"], dtype=float)
    if dads.shape != (count, wavelengths.size):
        raise ValueError("DADS shape does not match wavelengths and component count.")
    dads_for_design = dads[dads_order]
    bg = result.get("background_spectrum")
    if background:
        if bg is None:
            raise ValueError("Missing background_spectrum for global fit reconstruction.")
        bg_arr = np.asarray(bg, dtype=float)
        if bg_arr.shape != wavelengths.shape:
            raise ValueError("background_spectrum shape does not match wavelengths.")
        coefficients = np.vstack((dads_for_design, bg_arr[None, :]))
    else:
        bg_arr = None
        coefficients = dads_for_design

    predicted = np.full(values.shape, np.nan, dtype=float)
    if fitted_rows.any() and time_domain.any():
        predicted[np.ix_(fitted_rows, time_domain)] = (
            coefficients[:, fitted_rows].T
            @ _design(times[time_domain], param_values, count, background).T
        )
    residuals = np.full(values.shape, np.nan, dtype=float)
    residuals[mask] = values[mask] - predicted[mask]
    return {
        **result,
        "dads": dads,
        "background_spectrum": bg_arr,
        "predicted": predicted,
        "residuals": residuals,
        "mask": mask,
    }
