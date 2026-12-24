"""Joint chirp estimation. Only the recorded model is needed for replay."""
from hashlib import blake2b

import numpy as np
from scipy.interpolate import BSpline
from scipy.optimize import lsq_linear

from .chirp_detection import edge_seeds, mad, measure, observations, ordered_data, relative_lags
from .chirp_peaks import peak_hint, track

MONOTONE_MODES = ("increasing", "decreasing", "auto", "none")


def _normalize_monotone(monotone):
    if monotone is None:
        return "increasing"
    value = str(monotone).strip().lower()
    if value not in MONOTONE_MODES:
        raise ValueError("Unknown monotone mode: %s" % monotone)
    return value


def _monotone_constraint(kind, center, scale, w_lo, w_hi, direction, n_cols):
    """Linear reparameterization beta = M @ theta with box bounds enforcing monotonicity."""
    if direction is None:
        return None
    if kind == "inverse":
        u_lo = (center / w_hi) ** 2
        u_hi = (center / w_lo) ** 2
        du = u_hi - u_lo
        if du <= 0:
            raise ValueError("Insufficient wavelength span.")
        M = np.array([
            [1.0, 0.0, 0.0],
            [0.0, u_hi / du, -u_lo / du],
            [0.0, -0.5 / du, 0.5 / du],
        ], dtype=float)
        # u = (center/w)^2 decreases as w increases, so df/dw and df/du have opposite signs.
        if direction > 0:
            return M, np.array([-np.inf, -np.inf, -np.inf]), np.array([np.inf, 0.0, 0.0])
        return M, np.array([-np.inf, 0.0, 0.0]), np.array([np.inf, np.inf, np.inf])
    if kind == "quadratic":
        M = np.array([
            [1.0, 0.0, 0.0],
            [0.0, 0.5, 0.5],
            [0.0, -0.25, 0.25],
        ], dtype=float)
        if direction > 0:
            return M, np.array([-np.inf, 0.0, 0.0]), np.array([np.inf, np.inf, np.inf])
        return M, np.array([-np.inf, -np.inf, -np.inf]), np.array([np.inf, 0.0, 0.0])
    if kind == "cubic":
        # Degree-3 Bernstein-to-monomial map on x in [-1, 1], composed with cumulative sum.
        C = np.array([
            [1, 3, 3, 1],
            [-3, -3, 3, 3],
            [3, -3, -3, 3],
            [-1, 3, -3, 1],
        ], dtype=float) / 8.0
        M = C @ np.tril(np.ones((4, 4), dtype=float))
        if direction > 0:
            return M, np.array([-np.inf, 0.0, 0.0, 0.0]), np.full(4, np.inf)
        return M, np.full(4, -np.inf), np.array([np.inf, 0.0, 0.0, 0.0])
    if kind == "spline":
        M = np.tril(np.ones((n_cols, n_cols), dtype=float))
        if direction > 0:
            return M, np.r_[-np.inf, np.zeros(n_cols - 1)], np.full(n_cols, np.inf)
        return M, np.full(n_cols, -np.inf), np.r_[np.inf, np.zeros(n_cols - 1)]
    raise ValueError("Unknown chirp model: %s" % kind)


def _basis(w, kind, center, scale):
    x = (w-center)/scale
    if kind == "inverse":
        return np.vander((center/w)**2, 3, increasing=True)
    if kind in ("quadratic", "cubic"):
        return np.vander(x, 3 if kind == "quadratic" else 4, increasing=True)
    if kind == "spline":
        knots = np.r_[[-1.]*4, np.linspace(-1, 1, 7)[1:-1], [1.]*4]
        return BSpline.design_matrix(np.clip(x, -1, 1), knots, 3).toarray()
    raise ValueError("Unknown chirp model: %s" % kind)


def evaluate(wavelengths, model, bounds):
    w = np.asarray(wavelengths, float)
    if bounds is not None:
        w = np.clip(w, *sorted(bounds))
    basis = _basis(w, model["kind"], model["center"], model["scale"])
    result = basis @ np.asarray(model["coefficients"], float)
    if not np.all(np.isfinite(result)):
        raise ValueError("Non-finite chirp correction.")
    return result


def _solve(X, times, weights, pairs, mask, dt, penalty, constraint=None):
    """IRLS with absolute measurements and differences of basis rows."""
    design, target, base = X[mask], times[mask], weights[mask]
    if len(target) < 4 or np.linalg.matrix_rank(design) < min(3, X.shape[1]):
        raise ValueError("Insufficient wavelength support.")
    active = [(i, j, lag, weight) for i, j, lag, weight in pairs if mask[i] and mask[j]]
    if active:
        i, j, lag, weight = np.array(active).T
        design = np.vstack((design, X[j.astype(int)] - X[i.astype(int)]))
        target = np.r_[target, lag]
        base = np.r_[base, .5*weight]
    # Discrete second differences penalize bending of the B-spline control points.
    reg = np.diff(np.eye(X.shape[1]), n=2, axis=0) * np.sqrt(penalty*mask.sum())
    robust = np.ones_like(base)
    for _ in range(10):
        s = np.sqrt(base*robust)
        if constraint is None:
            beta = np.linalg.lstsq(np.vstack((design*s[:, None], reg)),
                                   np.r_[target*s, np.zeros(len(reg))], rcond=None)[0]
        else:
            M, lb, ub = constraint
            A_raw = design * s[:, None]
            rhs = target * s
            if penalty > 0:
                A_raw = np.vstack((A_raw, reg))
                rhs = np.r_[rhs, np.zeros(len(reg))]
            theta = lsq_linear(A_raw @ M, rhs, bounds=(lb, ub), lsq_solver="exact").x
            beta = M @ theta
        error = design @ beta - target
        limit = max(2.5*mad(error[:mask.sum()]), dt*.65)
        updated = 1/(1+(error/limit)**2)
        if np.max(np.abs(updated-robust)) < 1e-4:
            break
        robust = updated
    return beta


def _models_for_direction(w, times, weights, pairs, dt, choice, center, scale, w_lo, w_hi, direction):
    kinds = ["inverse", "quadratic", "cubic", "spline"] if choice == "auto" else [choice]
    best = None
    scores = {}
    # Leave out contiguous bands, including all relative constraints touching them.
    folds = np.array_split(np.arange(len(w)), min(6, len(w)))
    for kind in kinds:
        if len(w) < (24 if kind == "spline" else 12 if kind != "inverse" else 6):
            continue
        X = _basis(w, kind, center, scale)
        constraint = _monotone_constraint(kind, center, scale, w_lo, w_hi, direction, X.shape[1])
        for penalty in ([.0002, .002, .02] if kind == "spline" else [0.]):
            predictions = []
            losses = []
            mask = np.ones(len(w), bool)
            for fold in folds:
                mask[fold] = False
                pred = X @ _solve(X, times, weights, pairs, mask, dt, penalty, constraint)
                mask[fold] = True
                predictions.append(pred)
                losses.append(np.median(np.abs(pred[fold]-times[fold])))
            score = float(np.mean(losses))
            scores[kind] = min(scores.get(kind, np.inf), score)
            # Keep the simpler curve unless blocked validation materially improves.
            if best is not None and score + max(.1*dt, .15*best[0]) >= best[0]:
                continue
            beta = _solve(X, times, weights, pairs, mask, dt, penalty, constraint)
            model = dict(kind=kind, center=float(center), scale=float(scale),
                         penalty=penalty, coefficients=beta.tolist())
            best = score, model, np.std(predictions, axis=0)
            if kind == "inverse" and choice == "auto" and len(w) >= 12:
                # Validate against untouched bands before skipping other models.
                # A large internal gap or a poor tail still merits comparison.
                limit = np.clip(.85*dt, .006, .035)
                residuals = np.abs(times-X @ beta)
                if (score <= limit and max(losses) <= 2.5*limit
                        and np.quantile(residuals, .9) <= 2*limit
                        and np.max(best[2]) <= 2*limit
                        and np.max(np.diff(w)) <= .25*np.ptp(w)):
                    return *best, scores, direction, True
    if best is None:
        raise ValueError("Too few wavelengths for this model. Try Auto or inverse.")
    return *best, scores, direction, False


def _models(w, times, weights, pairs, dt, choice, monotone="increasing"):
    w_lo, w_hi = float(w.min()), float(w.max())
    center, scale = (w_lo + w_hi) / 2, (w_hi - w_lo) / 2
    if monotone == "none":
        return _models_for_direction(w, times, weights, pairs, dt, choice, center, scale, w_lo, w_hi, None)[:5]
    if monotone == "increasing":
        return _models_for_direction(w, times, weights, pairs, dt, choice, center, scale, w_lo, w_hi, 1)[:5]
    if monotone == "decreasing":
        return _models_for_direction(w, times, weights, pairs, dt, choice, center, scale, w_lo, w_hi, -1)[:5]
    # "auto": quickly order (+1, -1) by full-mask robust residual, then run blocked CV.
    order = [1, -1]
    probe_kind = "inverse" if choice == "auto" else choice
    try:
        X_probe = _basis(w, probe_kind, center, scale)
        full_mask = np.ones(len(w), bool)
        probe_pen = .002 if probe_kind == "spline" else 0.
        probe_errors = {}
        for d in order:
            c = _monotone_constraint(probe_kind, center, scale, w_lo, w_hi, d, X_probe.shape[1])
            beta = _solve(X_probe, times, weights, pairs, full_mask, dt, probe_pen, c)
            probe_errors[d] = float(np.median(np.abs(X_probe @ beta - times)))
        if probe_errors[-1] < probe_errors[1]:
            order = [-1, 1]
    except ValueError:
        pass
    first = _models_for_direction(w, times, weights, pairs, dt, choice, center, scale, w_lo, w_hi, order[0])
    if first[5]:
        return first[:5]
    second = _models_for_direction(w, times, weights, pairs, dt, choice, center, scale, w_lo, w_hi, order[1])
    return first[:5] if first[0] <= second[0] else second[:5]


def _cache_for(cache, w, t, y, mode, excluded):
    """One dataset per caller-owned cache. Changing only the model is cheap."""
    if cache is None:
        return {}
    digest = blake2b(digest_size=16)
    for arr in (w, t, y):
        digest.update(np.ascontiguousarray(arr))
    key = (y.shape, digest.digest(), mode, tuple(map(tuple, excluded)))
    if cache.get("key") != key:
        cache.clear()
        cache["key"] = key
    return cache


def fit(wavelengths, times, data, mode="auto", excluded=(), choice="auto", *,
        monotone="increasing", cache=None):
    """Route by signal shape, retaining explicit detector, model and monotonicity choices."""
    monotone = _normalize_monotone(monotone)
    w, t, y = ordered_data(wavelengths, times, data)
    if mode not in ("auto", "step", "pulse", "bipolar", "artifact"):
        raise ValueError("Unknown signal type.")
    memo = _cache_for(cache, w, t, y, mode, excluded)
    if mode == "artifact":
        return _fit_peaks(w, t, y, excluded, choice, mode, monotone, memo)
    if mode != "auto":
        return _fit_edges(w, t, y, mode, excluded, choice, monotone, memo)

    if "peak_hint" not in memo:
        memo["peak_hint"] = peak_hint(w, t, y, excluded)
    prefer_peaks = memo["peak_hint"]
    if prefer_peaks:
        try:
            return _fit_peaks(w, t, y, excluded, choice, mode, monotone, memo)
        except ValueError:
            pass
    try:
        result = _fit_edges(w, t, y, "step", excluded, choice, monotone, memo)
    except ValueError:
        if prefer_peaks:
            raise
        return _fit_peaks(w, t, y, excluded, choice, mode, monotone, memo)

    result["detect"]["requested_signal"] = mode
    # Incomplete coverage alone need not invalidate a dense, consistent
    # sub-band. It still carries the review flag and clipped endpoints.
    d = result["detect"]
    if not prefer_peaks and (d["count"] < 12 or d["max_gap"] > .25*d["coverage"]
                             or result["rms"] > .05 or d["cv_ps"][result["model"]["kind"]] > .05):
        try:
            return _fit_peaks(w, t, y, excluded, choice, mode, monotone, memo)
        except ValueError:
            pass
    return result


def _fit_edges(w, t, y, mode, excluded, choice, monotone, memo):
    if "seeds" not in memo:
        memo["seeds"] = edge_seeds(w, t, y, excluded)
    seeds = memo["seeds"]
    measured = memo.setdefault("measured", {})
    eligible = np.array(list(seeds), dtype=int)
    if len(eligible) < 6:
        raise ValueError("Fewer than 6 usable wavelengths. Check the baseline, signal and sampling.")
    # Thin only dense step data. Preserve both endpoints, and reuse every
    # attempted measurement if the coarse solution needs full resolution.
    if mode == "step" and len(eligible) >= max(160, .6*len(w)):
        stride = 8 if len(eligible) >= 512 else 4
        trial = np.unique(np.r_[np.arange(0, len(eligible), stride), len(eligible)-1])
        try:
            coarse = _edge_pass(w, t, y, eligible[trial], seeds, measured, mode,
                                excluded, choice, monotone, memo, sampled=True)
            # Include weak/absent rows from the original spectrum in the
            # support check, even though they were skipped before sampling.
            strong = np.count_nonzero(coarse["status"] == "strong")
            if (coarse["detect"]["quality"] == "good"
                    and strong*len(eligible) >= .6*len(w)*len(trial)):
                return coarse
        except ValueError:
            pass
    return _edge_pass(w, t, y, eligible, seeds, measured, mode,
                      excluded, choice, monotone, memo, sampled=False)


def _edge_pass(w, t, y, subset, seeds, measured, mode, excluded, choice, monotone, memo, sampled):
    for i in subset:
        if i not in measured:
            measured[i] = measure(t, y[i], mode, background=seeds[i])
    ids = np.array([i for i in subset if measured[i] is not None], dtype=int)
    if len(ids) < 6:
        raise ValueError("Fewer than 6 valid onsets. Check the baseline and sampling.")
    edges = [measured[i] for i in ids]
    raw = np.array([e.time for e in edges])
    widths = np.array([e.sigma for e in edges])
    weights = np.array([e.weight for e in edges])
    dt = np.median([e.step for e in edges])
    weights *= np.minimum(1., (2*np.median(widths)/widths)**2)
    pair_key = "sample_pairs" if sampled else "pairs"
    if pair_key not in memo:
        memo[pair_key] = relative_lags(t, y[ids], w[ids], edges)
    result = _fit_points(w, ids, raw, weights, dt, memo[pair_key], mode, excluded,
                         choice, monotone, total=len(subset) if sampled else None)
    result["detect"].update(sampled=sampled, eligible=len(seeds))
    return result


def _fit_peaks(w, t, y, excluded, choice, requested, monotone, memo):
    if "peaks" not in memo:
        memo["peaks"] = track(w, t, y, excluded)
    path, bins = memo["peaks"]
    ids = np.array([p.index for p in path])
    raw = np.array([p.time for p in path])
    steps = np.array([p.step for p in path])
    snr = np.array([p.snr for p in path])
    dt = np.median(steps)
    # The measured peak can be one frame wide. Do not apply step-width or
    # derivative-correlation constraints to a sign-changing ridge.
    weights = np.minimum(1., snr/15) * np.minimum(1., dt/steps)
    result = _fit_points(w, ids, raw, weights, dt, [], "artifact", excluded, choice,
                         monotone, total=bins)
    d = result["detect"]
    used = result["status"][ids] != "rejected"
    cv = d["cv_ps"][result["model"]["kind"]]
    if (used.sum() < 8 or d["max_gap"] > .4*d["coverage"]
            or cv > max(.075, 1.3*dt) or result["rms"] > max(.05, dt)):
        raise ValueError("Peak positions are inconsistent. Check the raw map.")
    # Require stronger evidence before overriding the normal step detector.
    if requested == "auto" and (used.sum() < 12 or np.sum(used & (snr >= 8)) < 8
                                or d["coverage"] < .25 or np.ptp(raw[used]) < 3*dt):
        raise ValueError("Limited peak support.")
    signs = np.array([p.sign for p in path])[used]
    d.update(requested_signal=requested, positive=int((signs > 0).sum()),
             negative=int((signs < 0).sum()), relative_only=True,
             median_step_ps=float(dt), quality="review")
    return result


def _fit_points(all_w, ids, raw, weights, dt, pairs, mode, excluded, choice, monotone, total=None):
    w = all_w[ids]
    score, model, spread, scores, direction = _models(w, raw, weights, pairs, dt, choice, monotone)
    residual = raw - evaluate(w, model, None)
    keep = np.abs(residual) <= max(2*dt, 4*mad(residual))
    if keep.sum() < 6 or keep.sum() < .5*len(w):
        raise ValueError("Too few consistent timing measurements.")
    if not keep.all():
        X = _basis(w, model["kind"], model["center"], model["scale"])
        constraint = _monotone_constraint(model["kind"], model["center"], model["scale"],
                                          float(w.min()), float(w.max()), direction, X.shape[1])
        model["coefficients"] = _solve(X, raw, weights, pairs, keep, dt,
                                         model["penalty"], constraint).tolist()
    bounds = [float(w[keep][0]), float(w[keep][-1])]
    residual = raw - evaluate(w, model, bounds)
    rms = float(np.sqrt(np.mean(residual[keep]**2)))
    coverage = np.ptp(w[keep])/np.ptp(all_w)
    gap = np.max(np.diff(w[keep]))/np.ptp(all_w)
    strong = keep & (weights >= .45) & (np.abs(residual) <= max(dt, 2*mad(residual)))
    if rms > max(5*dt, .14) or score > max(8*dt, .25):
        raise ValueError("Inconsistent onsets. Check signal type or exclude contaminated bands.")
    review = (coverage < .8 or gap > .2 or strong.sum() < .6*(total or len(all_w))
              or rms > max(dt, .02) or score > max(1.5*dt, .03)
              or np.max(spread) > max(2*dt, .04) or len(w) < 12
              or dt > .08 or model["kind"] == "spline")
    status = np.full(len(all_w), "missing", dtype="U10")
    status[ids] = np.where(strong, "strong", np.where(keep, "weak", "rejected"))
    for lo, hi in excluded:
        status[(all_w >= lo) & (all_w <= hi)] = "excluded"
    onsets = np.full(len(all_w), np.nan)
    onsets[ids] = raw
    monotone_direction = ("increasing" if direction == 1
                          else "decreasing" if direction == -1 else None)
    summary = dict(kind="auto", signal=mode, excluded=list(excluded), selection=choice,
                   monotone=monotone, monotone_direction=monotone_direction,
                   quality="review" if review else "good", count=int(keep.sum()),
                   total=total or len(all_w), pairs=len(pairs), coverage=float(coverage),
                   max_gap=float(gap), cv_ps=scores, max_spread_ps=float(max(spread)),
                   raw_rms_ps=float(np.sqrt(np.mean(residual**2))))
    # Keep inverse coefficients in legacy units for readers of inverse fits.
    legacy = {}
    if model["kind"] == "inverse":
        a, b, c = model["coefficients"]
        legacy = dict(a=a, b=b*model["center"]**2, c=c*model["center"]**4)
    return dict(**legacy, model=model,
                rms=rms, method="Auto Chirp", detect=summary, bounds=bounds,
                onset=onsets, status=status, ids=ids, spread=spread, residual=residual)


def reference_offset(source, params):
    """One additive shift for the whole target, never a target-specific refit."""
    from .kernel import chirp_t0_curve
    f = params["fit"]
    w, _, _, ids, edges = observations(source.wavelengths, source.times, source.data,
                                      excluded=(params.get("detect") or {}).get("excluded", []))
    bounds = params.get("wl_bounds") or [min(w), max(w)]
    ref = chirp_t0_curve(w, f.get("a"), f.get("b"), f.get("c"), bounds,
                         model=f.get("model"))
    use = np.array([edge.weight >= .45 for edge in edges])
    use &= (w[ids] >= bounds[0]) & (w[ids] <= bounds[1])
    shifts = np.array([e.time for e in edges])[use] - ref[ids[use]]
    if len(shifts) < 6 or mad(shifts) > .06 or np.ptp(w[ids[use]]) < .5*np.ptp(bounds):
        raise ValueError("No consistent reference offset over the calibrated band.")
    return float(np.median(shifts))
