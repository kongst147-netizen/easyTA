"""Time registration and lifetime models for paired TA. Times are ps."""
import numpy as np

from .kinetics import _basis


def estimate_shift(a, b, band, window=(-2., 2.), max_shift=1.):
    """Positive lag: B arrives later. Compare on an equally spaced physical grid."""
    from scipy.optimize import minimize_scalar
    from scipy.ndimage import gaussian_filter1d
    from .ops.difference import _interpolate_wavelength_axis

    lo, hi = window
    if not np.isfinite([lo, hi, max_shift]).all() or hi <= lo or max_shift <= 0:
        raise ValueError("registration")
    wa = np.asarray(a.wavelengths)
    select = (wa >= band[0]) & (wa <= band[1])
    if not select.any():
        raise ValueError("registration")
    ya = np.asarray(a.data)[select]
    yb = (_interpolate_wavelength_axis(b.data, b.wavelengths, wa[select])
          if not np.array_equal(a.wavelengths, b.wavelengths) else b.data[select])
    # Compare the same spectral band even if one channel has missing rows
    # or a narrower detector range. Unpaired onsets can mimic a time shift.
    in_a = (a.times >= lo) & (a.times <= hi)
    in_b = (b.times >= lo-max_shift) & (b.times <= hi+max_shift)
    common = np.isfinite(ya[:, in_a]).any(axis=1) & np.isfinite(yb[:, in_b]).any(axis=1)
    if not common.any():
        raise ValueError("registration")

    def extract(times, matrix):
        count = np.isfinite(matrix).sum(axis=0)
        values = np.divide(np.nansum(matrix, axis=0), count,
                           out=np.full(count.size, np.nan), where=count > 0)
        axis, ix = np.unique(times, return_index=True)
        return axis, values[ix]

    ta, va = extract(a.times, ya[common])
    tb, vb = extract(b.times, yb[common])
    grid = np.linspace(lo, hi, 401)
    x = np.interp(grid, ta, va, left=np.nan, right=np.nan)
    if np.isfinite(va[(ta >= lo) & (ta <= hi)]).sum() < 5:
        raise ValueError("registration")

    # Match derivatives, so the long-lived contrast after a common edge
    # contributes less to the estimated delay. Drop kernel edges around gaps.
    def edge(v):
        return gaussian_filter1d(v, 2., order=1, mode="constant", cval=np.nan)

    dx = edge(x)
    def score(shift):
        y = np.interp(grid + shift, tb, vb, left=np.nan, right=np.nan)
        dy = edge(y)
        use = np.isfinite(dx) & np.isfinite(dy)
        if use.sum() < .68 * grid.size:
            return -1.
        u, v = dx[use], dy[use]
        if (np.std(u) < 1e-8*np.ptp(x[use]) or np.std(v) < 1e-8*np.ptp(y[use])):
            return -1.
        u, v = u-u.mean(), v-v.mean()
        scale = np.linalg.norm(u)*np.linalg.norm(v)
        if not scale or not np.isfinite(scale):
            return -1.
        return float(u @ v / scale)

    shifts = np.linspace(-max_shift, max_shift, 161)
    values = np.array([score(delta) for delta in shifts])
    i = int(np.argmax(values))
    if i == 0 or i == shifts.size-1 or values[i] < .8:
        raise ValueError("registration")
    result = minimize_scalar(lambda dt: -score(dt), bounds=(shifts[i-1], shifts[i+1]),
                             method="bounded", options={"xatol": 1e-8})
    delay = float(result.x)
    # Reject flat objectives (e.g., a linear ramp) and competing separated peaks.
    competitors = values[abs(shifts-delay) > .25*max_shift]
    valid_b = (tb >= lo+delay) & (tb <= hi+delay) & np.isfinite(vb)
    if (not result.success or valid_b.sum() < 5 or not competitors.size
            or -result.fun - competitors.max() < .002):
        raise ValueError("registration")
    return dict(method="onset_derivative_correlation", shift=delay, score=float(-result.fun), window_ps=list(window),
                limit_ps=float(max_shift), band_nm=list(band))


def contrast_basis(times, taus, start, fwhm=0., population_ps=0.):
    """Observed contrast after Gaussian convolution of BOTH channel signals.

    Model the common amplitude as a causal step or a specified population decay.
    A spin component in the numerator then decays at the sum of both rates.
    """
    times = np.asarray(times, dtype=float)
    taus = np.asarray(taus, dtype=float)
    if not fwhm:
        return _basis(times, taus, start)
    from scipy.special import erfcx, ndtr

    # Completing the square shifts the Gaussian by sigma² / population_ps.
    # The common population factor cancels before it can underflow to 0/0.
    sigma = fwhm / np.sqrt(8*np.log(2))
    delay = times - start
    if population_ps:
        delay = delay - sigma**2 / population_ps
    z = delay[:, None] / sigma
    early = delay < 0
    result = np.empty((times.size, taus.size))
    # For a very short population even the shifted step can underflow.
    # Cancel the common exp(-z²/2) in the two Gaussian tails as well.
    u = -z[early] / np.sqrt(2)
    result[early] = erfcx(u + sigma / (np.sqrt(2)*taus)) / erfcx(u)
    result[~early] = _basis(delay[~early], taus, 0., fwhm) / ndtr(z[~early])
    return result


def _seeds(n, step, span, initial):
    if initial is not None:
        values = np.sort(np.asarray(initial, float))
        if (values.shape != (n,) or not np.isfinite(values).all()
                or values[0] <= step/20 or values[-1] >= span*100
                or np.any(np.diff(values) <= 0)):
            raise ValueError("initial")
        yield values
    if n == 1:
        for value in np.geomspace(step, span, 5):
            yield np.array([value])
    else:
        for first, last in ((step, span*.25), (span*.02, span*.5),
                            (max(step*.5, span*.001), span), (span*.08, span*1.5),
                            (step*.3, span*.06)):
            if last > first:
                yield np.geomspace(first, last, n)


def fit_shared(traces, bounds, *, components=1, offset=False, fwhm=0.,
               irf_zero=0., population_ps=0., initial=None, cancelled=None):
    """Fit common log lifetimes and per-row amplitudes to paired observations."""
    from scipy.optimize import least_squares
    from scipy.sparse import csr_matrix, hstack

    def check():
        if cancelled and cancelled():
            raise InterruptedError()

    check()
    if not traces or traces[0]["mode"] not in ("circular", "linear"):
        raise ValueError("mode")
    lo, hi = bounds
    if components not in (1, 2, 3):
        raise ValueError("components")
    if (not np.isfinite([lo, hi, fwhm, irf_zero, population_ps]).all()
            or hi <= lo or (not fwhm and lo < 0) or fwhm < 0 or population_ps < 0):
        raise ValueError("range")
    times, k = traces[0]["times"], traces[0]["k"]
    if any(tr["k"] != k or tr["mode"] != traces[0]["mode"]
           or not np.array_equal(tr["times"], times) for tr in traces):
        raise ValueError("mode")
    # Before this point the assumed step response is below 1e-12.
    valid = (times >= lo) & (times <= hi)
    if fwhm:
        valid &= times >= irf_zero-3*fwhm
    def matrix(key):
        return np.array([tr[key] for tr in traces], dtype=float)

    masks = valid[None, :] & np.isfinite(matrix("value"))
    if any(np.unique(times[mask]).size < 2*components+3+int(offset) for mask in masks):
        raise ValueError("points")
    common = masks.any(axis=0)
    t = times[common]
    unique = np.unique(t)
    step = np.min(np.diff(unique))
    start = irf_zero if fwhm else unique[0]
    span = unique[-1] - max(start, unique[0])
    if span <= 0:
        raise ValueError("range")
    m, n = len(traces), components
    width = n + int(offset)
    row, col = np.nonzero(masks[:, common])
    x, y = matrix("x")[masks], matrix("y")[masks]
    den, diff = x+k*y, x-y
    noise = np.array([(tr["sx"], tr["sy"]) for tr in traces])
    weighted = np.isfinite(noise).all() and noise.min() > 0
    if not weighted:
        noise[:] = max(np.max(abs(x)), np.max(abs(y)), np.finfo(float).tiny)
    sx, sy = noise[row].T
    indices = np.r_[0, masks.sum(axis=1).cumsum()]
    sections = [slice(i, j) for i, j in zip(indices, indices[1:])]
    def basis(logtau):
        return contrast_basis(t, np.exp(logtau), start, fwhm, population_ps)

    def design(logtau):
        d = basis(logtau)
        if offset:
            d = np.column_stack([d, np.ones(t.size)])
        return d[col]

    def evaluate(params, jac=False):
        check()
        coef = params[n:].reshape(m, width)
        d = design(params[:n])
        q = np.einsum("ij,ij->i", d, coef[row])
        norm = np.hypot((1-q)*sx, (1+k*q)*sy)
        res = (diff - q*den) / norm
        if not jac:
            return res
        # Each basis column depends only on its own lifetime.
        eps = 1e-5
        derivative = (basis(params[:n]+eps)-basis(params[:n]-eps))/(2*eps)
        factor = -den/norm - res*((q-1)*sx**2 + k*(1+k*q)*sy**2)/norm**2
        shared = derivative[col] * coef[row, :n] * factor[:, None]
        local = d * factor[:, None]
        return shared, local

    sparse = m * width > 24
    def jacobian(params):
        shared, local = evaluate(params, True)
        if sparse:
            columns = (row[:, None]*width + np.arange(width)).ravel()
            blocks = csr_matrix((local.ravel(), columns, np.arange(row.size+1)*width),
                                shape=(row.size, m*width))
            return hstack((csr_matrix(shared), blocks), format="csr")
        jac = np.zeros((row.size, n+m*width))
        jac[:, :n] = shared
        for j, sl in enumerate(sections):
            jac[sl, n+j*width:n+(j+1)*width] = local[sl]
        return jac

    limits = (np.r_[np.full(n, np.log(step/20)), np.full(m*width, -np.inf)],
              np.r_[np.full(n, np.log(span*100)), np.full(m*width, np.inf)])
    best = None
    for taus in _seeds(n, step, span, initial):
        check()
        if taus.min() <= step/20 or taus.max() >= span*100:
            continue
        d = design(np.log(taus)) * den[:, None]
        coeff = [np.linalg.lstsq(d[sl], diff[sl], rcond=None)[0] for sl in sections]
        p0 = np.r_[np.log(taus), np.ravel(coeff)]
        opt = least_squares(evaluate, p0, jac=jacobian, bounds=limits,
                            max_nfev=220, x_scale="jac")
        if opt.success and np.isfinite(opt.cost) and (best is None or opt.cost < best.cost):
            best = opt
            if best.cost < 1e-20:
                break
    if best is None or best.active_mask[:n].any():
        raise ValueError("unresolved")
    coeff = best.x[n:].reshape(m, width)
    order = np.argsort(best.x[:n])
    taus = np.exp(best.x[order])
    if (np.any(np.max(abs(coeff[:, :n]), axis=0) < 1e-12)
            or np.any(taus[1:] < 1.01 * taus[:-1])):
        raise ValueError("unresolved")
    # Eliminate wavelength-specific nuisance parameters from the information
    # matrix instead of allocating a dense covariance for every spectral pixel.
    shared, local = evaluate(best.x, True)
    for sl in sections:
        projection, _, rank, _ = np.linalg.lstsq(local[sl], shared[sl], rcond=1e-10)
        if rank < width:
            raise ValueError("unresolved")
        shared[sl] -= local[sl] @ projection
    _, s, vt = np.linalg.svd(shared, full_matrices=False)
    if s[-1] <= 1e-10*s[0]:
        raise ValueError("unresolved")
    variance = 2*best.cost/(row.size-best.x.size)
    cov = (vt.T / s**2) @ vt
    errors = taus*np.sqrt(np.diag(cov)[order]*(max(1., variance) if weighted else variance))
    fitted = np.full(masks.shape, np.nan)
    fitted[masks] = np.einsum("ij,ij->i", design(best.x[:n]), coeff[row])
    results = []
    for i, tr in enumerate(traces):
        amps = coeff[i, order]
        result = dict(taus=taus.tolist(), errors=errors.tolist(), amplitudes=amps.tolist(),
                      offset=float(coeff[i, -1]) if offset else 0., n=int(masks[i].sum()),
                      start=float(start), weighted=bool(weighted), fitted=fitted[i],
                      residual=tr["value"]-fitted[i],
                      weak=bool(np.any(errors >= taus) or taus[-1] > span))
        if n == 1:
            result.update(tau=float(taus[0]), se=float(errors[0]), amplitude=float(amps[0]))
        results.append(result)
    return results
