"""Local timing measurements. Times in ps, wavelengths in nm."""
from dataclasses import dataclass

import numpy as np
from scipy.ndimage import median_filter
from scipy.optimize import least_squares
from scipy.special import ndtr


def mad(values):
    return 1.4826 * np.median(np.abs(values - np.median(values)))


def baseline(t, y):
    """Grow a quiet prefix up to a sustained excursion, including negative delays."""
    n = min(16, max(4, len(t) // 12), max(4, np.count_nonzero(t < 0) // 3))
    floor = max(1e-14, np.max(np.abs(y)) * 1e-10)
    # Flat acquisition padding may precede the first noisy frame. Use the
    # typical adjacent difference as a floor in that case, not machine epsilon.
    if n >= 6 and mad(y[:n]) <= floor:
        floor = max(floor, mad(np.diff(y)) / np.sqrt(2))
    for _ in range(2):
        center = np.median(y[:n])
        noise = max(mad(y[:n]), mad(np.diff(y[:n])) / np.sqrt(2), floor)
        dev = np.abs(y - center) / noise
        sustained = (dev[:-2] > 3) & (dev[1:-1] > 3) & (dev[2:] > 3)
        hits = np.flatnonzero(sustained)
        # With no clear onset avoid folding the post-pump plateau into the baseline.
        end = int(hits[0]) if hits.size else max(n, np.searchsorted(t, 0.))
        n = max(4, end)
    return center, noise, n


def _batch_baseline(t, values):
    """Same two prefix refinements as baseline, with gaps packed per row."""
    finite = np.isfinite(values)
    counts = finite.sum(axis=1)
    negative = finite[:, t < 0].sum(axis=1)
    n = np.clip(np.minimum(counts//12, negative//3), 4, 16)
    if finite.all():
        y = values
    else:
        y = np.full_like(values, np.nan)
        rows, cols = np.nonzero(finite)
        y[rows, finite.cumsum(axis=1)[rows, cols]-1] = values[rows, cols]
    floor = np.maximum(1e-14, np.nanmax(np.abs(y), axis=1)*1e-10)
    columns = np.arange(y.shape[1])
    for iteration in range(2):
        prefix = np.where(columns < n[:, None], y, np.nan)
        center = np.nanmedian(prefix, axis=1)
        level = np.nanmedian(np.abs(prefix-center[:, None]), axis=1)
        if iteration == 0:
            padded = (n >= 6) & (1.4826*level <= floor)
            if padded.any():
                delta = np.diff(y[padded], axis=1)
                delta -= np.nanmedian(delta, axis=1, keepdims=True)
                floor[padded] = np.maximum(floor[padded],
                    1.4826*np.nanmedian(np.abs(delta), axis=1)/np.sqrt(2))
        diff = np.diff(prefix, axis=1)
        diff -= np.nanmedian(diff, axis=1, keepdims=True)
        noise = np.maximum(floor, np.maximum(1.4826*level,
                           1.4826*np.nanmedian(np.abs(diff), axis=1)/np.sqrt(2)))
        above = np.abs(y-center[:, None]) > 3*noise[:, None]
        sustained = above[:, :-2] & above[:, 1:-1] & above[:, 2:]
        n = np.where(sustained.any(axis=1), np.maximum(4, sustained.argmax(axis=1)),
                     np.maximum(n, negative))
    return center, noise, n


def edge_seeds(w, t, data, excluded):
    """Vectorized eligibility screen. Confirm actual jumps in measure()."""
    stop = np.searchsorted(t, 10., side="right")
    eligible = np.isfinite(data[:, :stop]).sum(axis=1) >= 9
    for lo, hi in excluded:
        eligible &= (w < lo) | (w > hi)
    ids = np.flatnonzero(eligible)
    ids = ids[np.argsort(w[ids])]
    seeds = {}
    for start in range(0, len(ids), 256):
        block = ids[start:start+256]
        y = data[block, :stop]
        center, noise, n = _batch_baseline(t[:stop], y)
        # Any valid three-point jump has at least one excursion >= 7 sigma.
        dev = np.nanmax(np.abs(y-center[:, None]), axis=1)
        for j in np.flatnonzero(dev >= 7*noise):
            seeds[block[j]] = (center[j], noise[j], n[j])
    return seeds


@dataclass
class Edge:
    time: float
    sigma: float
    weight: float
    step: float
    method: str


def _pulse(x, bipolar):
    g = np.exp(-0.5 * x**2)
    return x * g if bipolar else g


def measure(t, y, mode="step", upper=10., *, background=None):
    """Use a persistent jump as a seed, never as a half-height timestamp."""
    valid = np.isfinite(y) & (t <= upper)
    t, y = t[valid], y[valid]
    if len(t) < 9:
        return None
    center, noise, n = baseline(t, y) if background is None else background
    z = (y - center) / noise
    # Reject isolated spikes before measuring slopes, keep raw data for fitting.
    smooth = median_filter(z, size=3, mode="nearest")
    strong = np.abs(z) > 4
    hits = np.flatnonzero(strong[:-2] & strong[1:-1] & strong[2:]
                          & (np.abs(smooth[1:-1]) >= 7))
    hits = hits[hits >= max(4, n - 2)]
    if not hits.size:
        return None
    k = int(hits[0])
    dt = np.median(np.diff(t[k-3:k+5]))
    stop = max(k+3, np.searchsorted(t, t[k] + max(.4, 6*dt)))
    stop = min(len(t), stop)
    if mode == "bipolar":
        stop = min(len(t), max(stop, np.searchsorted(t, t[k]+1.)))
        peak = k + np.argmax(np.sign(smooth[k+1])*smooth[k:stop])
    else:
        peak = k + np.argmax(np.abs(smooth[k:stop]))
    amp = smooth[peak]
    if abs(amp) < 8 or t[k] - t[k-1] > 5*dt:
        return None
    start = max(0, k-3)
    signed = np.sign(amp) * smooth
    if mode == "step":
        crossings = np.flatnonzero(signed[start:peak+1] >= abs(amp)/2)
        j = start + int(crossings[0])
        if j <= start or j + 1 >= len(t):
            return None
        h = np.interp(abs(amp)/2, signed[j-1:j+1], t[j-1:j+1])
        slope = np.gradient(signed[start:peak+2], t[start:peak+2])
        p = start + np.argmax(slope)
        width = np.clip(abs(amp) / (2.507 * max(slope.max(), 1e-9)), dt*.45, .35)
        # The first significant lobe must establish a plateau, not a narrow spike.
        if np.count_nonzero(signed[j:stop] > .35*abs(amp)) < 3:
            return None
        weight = min(1., abs(amp)/25) / (1 + (abs(t[p]-h)/max(2*dt, 2*width))**2)
    else:
        h, width, weight = t[peak], max(dt, (t[peak]-t[k])/2), min(1., abs(amp)/25)
        if mode == "bipolar":
            opposite = peak + np.argmin(signed[peak:stop])
            if signed[opposite] > -.2*abs(amp):
                return None
            h, width = (t[peak]+t[opposite])/2, (t[opposite]-t[peak])/2
            amp *= np.sqrt(np.e) * (-1)
    radius = max(4*dt, 3.5*width)
    use = (np.abs(t-h) <= radius)
    x, obs = t[use], z[use] / abs(amp)
    if len(x) < 6 or np.max(np.diff(x)) > 5*dt:
        if mode == "step" and len(x) >= 4 and np.max(np.diff(x)) <= 5*dt:
            return Edge(h, width, .18*weight, dt, "half")
        return None

    def residual(params):
        a, t0, sigma, b = params
        u = (x-t0)/sigma
        shape = ndtr(u) if mode == "step" else _pulse(u, mode == "bipolar")
        return b + a*shape - obs

    def jacobian(params):
        a, t0, sigma, _ = params
        u = (x-t0)/sigma
        gaussian = np.exp(-.5*u**2)
        if mode == "step":
            shape, slope = ndtr(u), gaussian/np.sqrt(2*np.pi)
        elif mode == "bipolar":
            shape, slope = u*gaussian, (1-u**2)*gaussian
        else:
            shape, slope = gaussian, -u*gaussian
        dt0 = -a*slope/sigma
        return np.column_stack((shape, dt0, dt0*u, np.ones_like(u)))

    limit = max(2*dt, width)
    result = least_squares(
        residual, [np.sign(amp), h, width, 0.],
        bounds=([-3., h-limit, dt*.15, -.25],
                [3., h+limit, max(.6, 3*width), .25]),
        jac=jacobian, loss="soft_l1", f_scale=max(.02, 1/abs(amp)), max_nfev=40)
    a, t0, sigma, _ = result.x
    error = np.sqrt(np.mean(np.minimum(result.fun**2, 1.)))
    if (not result.success or abs(a) < .35 or error > .19 or
            abs(t0-h) > .98*limit or t0 <= x[1] or t0 >= x[-2]):
        return None
    weight /= 1 + (error/.075)**2
    if sigma < .4*dt or sigma > .25:
        weight *= .25
    return Edge(t0, sigma, weight, dt, "erf" if mode == "step" else mode)


def ordered_data(wavelengths, times, data):
    w, t, y = [np.asarray(a, float) for a in (wavelengths, times, data)]
    if (t.ndim != 1 or w.ndim != 1
            or y.shape != (w.size, t.size) or not np.isfinite(t).all()
            or not np.isfinite(w).all() or np.any(w <= 0)
            or np.unique(w).size != w.size or np.unique(t).size != t.size):
        raise ValueError("Expected finite, distinct axes and a wavelength × time matrix.")
    if np.all(np.diff(t) > 0):
        return w, t, y
    it = np.argsort(t)
    return w, t[it], y[:, it]


def observations(wavelengths, times, data, mode="step", excluded=()):
    if mode not in ("step", "pulse", "bipolar"):
        raise ValueError("Unknown signal type.")
    w, t, y = ordered_data(wavelengths, times, data)
    ids, edges = [], []
    for i, bg in edge_seeds(w, t, y, excluded).items():
        edge = measure(t, y[i], mode, background=bg)
        if edge is not None:
            ids.append(i)
            edges.append(edge)
    if len(ids) < 6:
        raise ValueError("Fewer than 6 usable wavelengths. Check the baseline, signal and sampling.")
    return w, t, y[ids], np.array(ids), edges


def relative_lags(t, y, w, edges):
    """Correlate local derivatives on a uniform grid. No sequential accumulation."""
    pairs = []
    spacing = np.median(np.diff(w))
    for i in range(len(w)-1):
        j = i+1
        a, b = edges[i], edges[j]
        dt = max(a.step, b.step)
        width = max(a.sigma, b.sigma, dt)
        radius = max(5*dt, 3*width)
        if w[j]-w[i] > 3*spacing or abs(a.time-b.time) > radius:
            continue
        mid = (a.time+b.time)/2
        grid = mid + np.linspace(-1.7*radius, 1.7*radius, 69)
        if grid[0] < t[0] or grid[-1] > t[-1]:
            continue
        u, v = [np.gradient(np.interp(grid, t, row)) for row in y[i:j+1]]
        if not np.isfinite([u, v]).all() or u @ v <= 0:
            continue
        # Fixed overlap for each candidate lag. Reject boundary and ambiguous peaks.
        windows = np.lib.stride_tricks.sliding_window_view(v, 45)
        ref = u[12:-12] - u[12:-12].mean()
        windows = windows - windows.mean(axis=1, keepdims=True)
        score = windows @ ref / np.maximum(
            np.linalg.norm(windows, axis=1) * np.linalg.norm(ref), 1e-30)
        k = np.argmax(score)
        if k in (0, len(score)-1) or score[k] < .82:
            continue
        if np.max(score[np.abs(np.arange(len(score))-k) > 4]) > score[k]-.025:
            continue
        left, top, right = score[k-1:k+2]
        frac = .5*(right-left) / max(2*top-left-right, 1e-12)
        lag = (k+frac-12) * (grid[1]-grid[0])
        if abs(lag-(b.time-a.time)) <= max(2*dt, width):
            pairs.append((i, j, lag, top**2 * min(a.weight, b.weight)))
    return pairs
