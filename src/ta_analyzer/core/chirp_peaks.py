"""Follow short, signed coherent-artifact peaks across the measured spectrum."""
from dataclasses import dataclass

import numpy as np

from .chirp_detection import mad


def peak_hint(w, t, data, excluded):
    """Cheap routing hint. Require adjacent wavelengths with moving reversals."""
    window = (t >= -3.) & (t <= 3.)
    if window.sum() < 9:
        return False
    ids = np.argsort(w)
    for lo, hi in excluded:
        ids = ids[(w[ids] < lo) | (w[ids] > hi)]
    y = data[:, window][ids]
    valid = np.isfinite(y).sum(axis=1) >= 9
    if valid.sum() < 8:
        return False
    y = y[valid]
    # Include a wider stencil for a peak resolved over several frames.
    for stride in (1, 3):
        times = t[window]
        dy = y[:, stride:]-y[:, :-stride]
        dy[:, times[stride:]-times[:-stride] > .2] = np.nan
        usable = np.isfinite(dy).sum(axis=1) >= 4
        if usable.sum() < 8:
            continue
        dy = dy[usable]
        noise = np.nanmedian(np.abs(dy), axis=1)
        a, b = dy[:, :-stride], dy[:, stride:]
        rev = np.where(a*b < 0, np.minimum(abs(a), abs(b)), 0.)
        strong = rev.max(axis=1) > 8*np.maximum(noise, 1e-12)
        frame = rev.argmax(axis=1)
        near = strong[1:] & strong[:-1] & (abs(np.diff(frame)) <= 2)
        if near.sum() >= 5 and np.ptp(frame[1:][near]) >= 2:
            return True
    return False


@dataclass
class Peak:
    index: int
    time: float
    step: float
    sign: int
    snr: float
    frame: int


def _candidates(index, t, y):
    # Adjacent differences estimate noise without assuming that t < 0 is flat.
    valid = np.isfinite(y)
    if valid.sum() < 9:
        return []
    delta = np.diff(t)
    adjacent = valid[1:] & valid[:-1] & (delta <= .25)
    if adjacent.sum() < 6:
        return []
    noise = max(mad(np.diff(y)[adjacent])/np.sqrt(2),
                np.ptp(y[valid])*1e-6, 1e-14)
    # Preserve the actual extrema. Time filtering can invert a one-frame peak.
    left = y[1:-1]-y[:-2]
    right = y[1:-1]-y[2:]
    indices = np.flatnonzero((left*right >= 0) & ((left != 0) | (right != 0))
                             & (delta[:-1] <= .2) & (delta[1:] <= .2)) + 1
    peaks = []
    for j in indices:
        dt = max(delta[j-1], delta[j])
        # Compare both shoulders, also for peaks spanning several delay samples.
        radius = max(dt, .12)
        a = np.searchsorted(t, t[j]-radius-1e-9)
        b = np.searchsorted(t, t[j]+radius+1e-9, side="right")
        sign = 1 if left[j-1]+right[j-1] > 0 else -1
        before = np.nanmax(sign*(y[j]-y[a:j]))
        after = np.nanmax(sign*(y[j]-y[j+1:b]))
        snr = min(before, after)/noise
        if snr < 5:
            continue
        # For well-sampled extrema, refine only within the adjacent half-steps.
        time = t[j]
        if dt <= .05 and dt < 2*min(delta[j-1], delta[j]):
            slope_l = left[j-1]/delta[j-1]
            slope_r = -right[j-1]/delta[j]
            shift = .5*(slope_l*delta[j]+slope_r*delta[j-1])/(slope_l-slope_r)
            time += np.clip(shift, -.5*delta[j-1], .5*delta[j])
        peaks.append(Peak(index, time, dt, sign, snr, j))
    return sorted(peaks, key=lambda p: -p.snr)[:6]


def _path(w, peaks, spacing):
    """Highest-scoring path through ordered bins. Allow gaps and polarity reversals."""
    scores = np.zeros(len(peaks))
    parent = np.full(len(peaks), -1, int)
    for j, p in enumerate(peaks):
        best = 0.
        for i in range(j-1, -1, -1):
            prev = peaks[i]
            gap = w[p.index]-w[prev.index]
            if gap > max(60., 6*spacing):
                break
            if gap <= 0:
                continue
            # Distances are physical (nm, ps), not frame or pixel counts.
            jump = abs(p.time-prev.time)
            tolerance = .012*gap + max(.025, p.step, prev.step)
            if jump > tolerance:
                continue
            cost = (jump/tolerance)**2 + .2*max(0., gap/spacing-1)
            if p.sign != prev.sign:
                cost += .55
            if scores[i]-cost > best:
                parent[j], best = i, scores[i]-cost
        scores[j] = best + min(3., np.log(p.snr/3))
    path = []
    if peaks:
        i = np.argmax(scores)
        while i >= 0:
            path.append(peaks[i])
            i = parent[i]
    return path[::-1]


def track(w, t, data, excluded):
    """Return independent spectral-bin observations on the original wavelength grid."""
    use = (t >= -3.) & (t <= 3.)
    t, data = t[use], data[:, use]
    if t.size < 9 or w.size < 8:
        raise ValueError("Not enough samples near time zero to track peaks.")
    order = np.argsort(w)
    spacing = max(4., float(np.median(np.diff(w[order]))))
    available = np.isfinite(data).sum(axis=1) >= 9
    for lo, hi in excluded:
        available &= (w < lo) | (w > hi)
    ids = order[available[order]]
    if len(ids) < 8:
        raise ValueError("Not enough valid wavelengths for a peak ridge.")
    # Never average across an exclusion or smooth along time.
    group = np.floor(w[ids]/spacing)
    cuts = np.diff(group) != 0
    for lo, hi in excluded:
        cuts |= (w[ids[:-1]] < lo) & (w[ids[1:]] > hi)
    bins = np.split(ids, np.flatnonzero(cuts)+1)
    peaks = []
    for band in bins:
        values = data[band]
        usable = np.isfinite(values).sum(axis=0) > len(band)/2
        trace = np.full(t.size, np.nan)
        samples = values[:, usable]
        trace[usable] = np.nanmedian(np.where(np.isfinite(samples), samples, np.nan), axis=0)
        peaks.extend(_candidates(band[len(band)//2], t, trace))
    path = _path(w, peaks, spacing)
    if len(path) < 8 or sum(p.snr >= 8 for p in path) < 5:
        raise ValueError("No continuous peak ridge. Try Sample edge or a reference.")
    # A shared one-frame glitch has no measurable dispersion.
    if max(np.unique([p.frame for p in path], return_counts=True)[1]) > .8*len(path):
        raise ValueError("Most peaks fall in one frame. Check for a common spike.")
    return path, len(bins)
