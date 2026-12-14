# -*- coding: utf-8 -*-
"""Legacy detectors, manual fitting and serialization for all chirp modes."""
import numpy as np

from ..core.kernel import (CHIRP_HIGH_ORDER_DEFAULTS, chirp_correct_common,
                           chirp_correct_high_order, chirp_dense_time_axis,
                           chirp_t0_curve, cubic_interpolate_1d, json_safe)

# v1 TAApp 类常量（main.py:2053-2055）；作为函数默认值，行为与 v1 相同。
CHIRP_T0_WINDOW = 15.0
CHIRP_WINDOW_LO = -1.0
CHIRP_WINDOW_HI = 10.0


def detect_signal_onsets(wavelengths, times, data, threshold=9.0, min_above=3,
                         window_lo=CHIRP_WINDOW_LO,
                         window_hi=CHIRP_WINDOW_HI):
    """自动检测每个波长的信号起始时间（上升沿达到峰值一半的时刻）。

    v1 main.py:9081-9175（TAApp.detect_signal_onsets）逐行移植；self 换成
    window_lo/window_hi 参数（v1 读 self.CHIRP_WINDOW_LO/HI）。

    用峰值比例（默认 50%）定位上升沿，并将上升沿搜索限制在时间零点
    附近（默认 -1~10 ps，正好覆盖 chirp 的几 ps 偏移），避免把几百 ps
    外的后续弱峰误判成信号起始。噪声用 MAD 稳健估计，最后中值滤波
    剔除短波/长波信噪比差的孤立错误点。
    """
    nwl, nt = data.shape
    order = np.argsort(times)
    ts = times[order]
    onset = np.full(nwl, np.nan, dtype=float)
    kernel = np.ones(3) / 3.0

    # 上升沿搜索窗：时间零点附近
    win_idx = np.where((ts >= window_lo) & (ts <= window_hi))[0]
    if win_idx.size < 5:
        # 回退到前 20% 时间范围
        win_idx = np.arange(0, max(5, nt // 5))

    for i in range(nwl):
        y = np.asarray(data[i, order], dtype=float)
        finite = np.isfinite(y)
        if finite.sum() < 8:
            continue

        from ..core.chirp_detection import baseline
        med, noise, _ = baseline(ts[finite], y[finite])

        sig = y - med
        sm = np.convolve(sig, kernel, mode="same")

        # 只在时间零点附近的窗口内取峰值与上升沿
        sub = win_idx[(win_idx < nt)]
        if sub.size < 3:
            continue
        sub_vals = sm[sub]
        if not np.any(np.isfinite(sub_vals)):
            continue
        abspeak = float(np.nanmax(np.abs(sub_vals)))
        if abspeak < threshold * noise:
            continue

        idx_peak = int(sub[np.nanargmax(np.abs(sm[sub]))])
        sgn = 1.0 if sm[idx_peak] >= 0 else -1.0
        curve = sgn * sm

        target = 0.5 * abspeak
        j = idx_peak
        while j > 0 and curve[j] >= target:
            j -= 1
        if j + 1 >= nt:
            continue
        t1, t2 = float(ts[j]), float(ts[j + 1])
        v1, v2 = float(curve[j]), float(curve[j + 1])
        if abs(v2 - v1) < 1e-30:
            t0 = t1
        else:
            t0 = t1 + (target - v1) / (v2 - v1) * (t2 - t1)
        onset[i] = t0

    # 按波长排序后做中值滤波，剔除孤立错误点（窗口 5，忽略 NaN）。
    wl_order = np.argsort(wavelengths)
    on_sorted = onset[wl_order]
    n = on_sorted.size
    cleaned = np.full(n, np.nan, dtype=float)
    for i in range(n):
        lo = max(0, i - 2)
        hi = min(n, i + 3)
        win = on_sorted[lo:hi]
        win = win[np.isfinite(win)]
        if win.size >= 3 and np.isfinite(on_sorted[i]):
            cleaned[i] = float(np.median(win))
    cleaned[~np.isfinite(cleaned)] = on_sorted[~np.isfinite(cleaned)]
    onset_out = np.full(nwl, np.nan, dtype=float)
    onset_out[wl_order] = cleaned
    return onset_out


def detect_baseline_jump_onsets(wavelengths, times, data, threshold=5.0,
                                min_above=3, start_threshold=1.5,
                                window_hi=CHIRP_WINDOW_HI):
    """Detect t0 from the first persistent departure from flat pre-zero noise.

    v1 main.py:9177-9288（TAApp.detect_baseline_jump_onsets）逐行移植；
    self.CHIRP_WINDOW_HI → window_hi 参数。

    Unlike detect_signal_onsets, this method never uses a peak height or peak
    shape.  For each wavelength it estimates the flat baseline and its robust
    MAD noise before time zero, then marks the first short window containing
    min_above samples above start_threshold and at least one sample above the
    high threshold. One additional below-threshold sample is permitted for
    the zero crossing of a bipolar signal. It then backtracks to the
    low-threshold crossing, locating the beginning of the signal instead of a
    later, fully developed part of the peak.
    """
    wavelengths = np.asarray(wavelengths, dtype=float)
    times = np.asarray(times, dtype=float)
    data = np.asarray(data, dtype=float)
    nwl, nt = data.shape
    order = np.argsort(times)
    ts = times[order]
    onset = np.full(nwl, np.nan, dtype=float)
    threshold = max(float(threshold), 0.1)
    start_threshold = max(0.1, min(float(start_threshold), threshold))
    min_above = max(int(min_above), 1)

    from ..core.chirp_detection import baseline
    search = np.flatnonzero(ts <= window_hi)

    for i in range(nwl):
        y = np.asarray(data[i, order], dtype=float)
        finite = np.isfinite(y)
        if finite.sum() < max(8, min_above + 2):
            continue

        center, noise, _ = baseline(ts[finite], y[finite])
        search_lo = ts[finite][3]

        high_limit = threshold * noise
        low_limit = start_threshold * noise
        candidates = search[(ts[search] > search_lo) & finite[search]]
        if candidates.size < min_above:
            continue

        signed = y - center
        deviation = np.abs(signed)
        confirm_idx = None
        candidate_set = set(int(v) for v in candidates)
        confirmation_span = min_above + (1 if min_above > 1 else 0)
        for idx in candidates:
            idx = int(idx)
            run_idx = np.arange(idx, idx + confirmation_span)
            if run_idx[-1] >= nt or any(int(v) not in candidate_set
                                        for v in run_idx):
                continue
            run_dev = deviation[run_idx]
            if np.nanmax(run_dev) < high_limit:
                continue
            # Permit one sample in the noise band at a bipolar zero
            # crossing, while retaining the requested number of genuine
            # signal samples and one high-confidence sample.
            if np.count_nonzero(run_dev >= low_limit) >= min_above:
                confirm_idx = idx + int(np.argmax(run_dev >= low_limit))
                break
        if confirm_idx is None:
            continue

        # Backtrack to the first departure from the low-noise band.
        start_idx = confirm_idx
        search_first = int(candidates[0])
        while start_idx > search_first and finite[start_idx - 1] and \
                deviation[start_idx - 1] >= low_limit:
            start_idx -= 1

        # Interpolate the low-threshold crossing to reduce time-grid error.
        prev_idx = start_idx - 1
        if prev_idx >= 0 and finite[prev_idx]:
            d0 = float(deviation[prev_idx])
            d1 = float(deviation[start_idx])
            if d0 < low_limit and d1 > d0:
                frac = float(np.clip(
                    (low_limit - d0) / (d1 - d0), 0.0, 1.0))
                onset[i] = max(search_lo, float(
                    ts[prev_idx] + frac * (ts[start_idx] - ts[prev_idx])))
                continue
        onset[i] = max(search_lo, float(ts[start_idx]))

    return onset


def filter_chirp_onset_outliers(wavelengths, times, onset, window=11,
                                sigma=6.0, passes=2,
                                window_lo=CHIRP_WINDOW_LO,
                                window_hi=CHIRP_WINDOW_HI):
    """Remove isolated early or late onset times relative to neighbours.

    v1 main.py:9291-9345（TAApp.filter_chirp_onset_outliers）逐行移植；
    self.CHIRP_WINDOW_LO/HI → window_lo/window_hi 参数。

    A two-sided local Hampel filter runs before isotonic regression.  This
    prevents either an isolated negative-time trigger or a late trigger
    from shifting a whole wavelength region.  The rejection threshold is
    never smaller than two samples in the near-zero time grid, preventing
    over-filtering when the acquisition uses coarse time steps.

    Returns (cleaned_onset, rejected_count).
    """
    wavelengths = np.asarray(wavelengths, dtype=float)
    onset = np.asarray(onset, dtype=float)
    cleaned = onset.copy()
    finite_idx = np.flatnonzero(np.isfinite(cleaned) &
                                np.isfinite(wavelengths))
    if finite_idx.size < 7:
        return cleaned, 0

    order = finite_idx[np.argsort(wavelengths[finite_idx])]
    active = np.ones(order.size, dtype=bool)
    radius = max(2, int(window) // 2)

    ts = np.sort(np.asarray(times, dtype=float))
    near = ts[(ts >= window_lo) & (ts <= window_hi) & np.isfinite(ts)]
    steps = np.diff(near)
    steps = steps[steps > 0]
    time_floor = 2.0 * float(np.median(steps)) if steps.size else 0.0

    for _ in range(max(1, int(passes))):
        positions = np.flatnonzero(active)
        if positions.size < 7:
            break
        values = cleaned[order[positions]]
        local_median = np.empty(values.size, dtype=float)
        for j in range(values.size):
            lo = max(0, j - radius)
            hi = min(values.size, j + radius + 1)
            local_median[j] = float(np.median(values[lo:hi]))
        residual = values - local_median
        centered = residual - np.median(residual)
        scale = 1.4826 * float(np.median(np.abs(centered)))
        if not np.isfinite(scale):
            scale = 0.0
        limit = max(float(sigma) * scale, time_floor, 1e-12)
        reject_local = np.abs(residual) > limit
        if not np.any(reject_local):
            break
        active[positions[reject_local]] = False

    rejected_order = order[~active]
    cleaned[rejected_order] = np.nan
    return cleaned, int(rejected_order.size)


def filter_late_chirp_outliers(wavelengths, times, onset, window=11,
                               sigma=6.0, passes=2,
                               window_lo=CHIRP_WINDOW_LO,
                               window_hi=CHIRP_WINDOW_HI):
    """v1 main.py:9347-9352 的向后兼容别名（转发到 filter_chirp_onset_outliers）。"""
    return filter_chirp_onset_outliers(
        wavelengths, times, onset, window=window,
        sigma=sigma, passes=passes,
        window_lo=window_lo, window_hi=window_hi)


def _isotonic_increasing(y):
    """PAVA 单调递增回归（非降），消除噪声导致的 U 型起伏。

    v1 main.py:9354-9378（TAApp._isotonic_increasing @staticmethod）逐行移植。
    """
    y = np.asarray(y, dtype=float)
    if y.size == 0:
        return y
    vals = [float(y[0])]
    sizes = [1.0]
    for i in range(1, y.size):
        vals.append(float(y[i]))
        sizes.append(1.0)
        while len(vals) >= 2 and vals[-2] > vals[-1]:
            tot = sizes[-2] * vals[-2] + sizes[-1] * vals[-1]
            s = sizes[-2] + sizes[-1]
            vals[-2] = tot / s
            sizes[-2] = s
            vals.pop()
            sizes.pop()
    out = np.empty(y.size, dtype=float)
    k = 0
    for v, s in zip(vals, sizes):
        n = int(round(s))
        out[k:k + n] = v
        k += n
    return out


def fit_chirp_from_onsets(wavelengths, onset):
    """由检测到的起始时间拟合 t0(x)=a+b*x^-2+c*x^-4。

    v1 main.py:9380-9431（TAApp.fit_chirp_from_onsets）逐行移植。唯一差异：
    v1 把拟合波长范围写到 self._chirp_wl_bounds，纯函数把它作为返回值里的
    wl（有效波长，已升序）交给调用方；chirp_t0/apply_chirp_correction 的
    wl_bounds 参数直接传 (wl.min(), wl.max()) 即可复现 v1 行为。

    直接拟合数据时间轴上的绝对起始时间，不再减去最早检测点。这样正
    t0 会在矫正时向前移动，负 t0 会向后移动，最终都对齐到 0 ps。
    对按波长排序后的起始时间做单调递增校正，再按归一化波长拟合。

    Returns (a, b, c, rms, wl, t0) —— 与 v1 的返回顺序一致。
    """
    mask = np.isfinite(onset)
    if mask.sum() < 3:
        raise ValueError("有效信号起始点不足（少于 3 个波长），无法拟合。")
    wl = np.asarray(wavelengths)[mask].astype(float)
    t0 = np.asarray(onset, dtype=float)[mask]

    # 按波长升序 + PAVA 单调递增校正，保证 chirp 曲线单调
    order = np.argsort(wl)
    wl = wl[order]
    t0_observed = t0[order]
    t0 = _isotonic_increasing(t0_observed)

    wl_center = float(np.median(wl))
    x = wl / wl_center
    X = np.column_stack([np.ones_like(x), x ** -2, x ** -4])

    # Tukey bisquare 鲁棒迭代：自动压低离群点权重，使曲线经过大部分点
    weights = np.ones_like(t0)
    coeff = None
    for _ in range(8):
        W = np.sqrt(weights)[:, None]
        coeff, *_ = np.linalg.lstsq(W * X, (W[:, 0] * t0), rcond=None)
        resid = X @ coeff - t0
        s = float(np.median(np.abs(resid))) / 0.6745
        if s <= 0:
            s = 1e-9
        r = resid / (4.685 * s)
        w_new = np.where(np.abs(r) < 1.0, (1.0 - r ** 2) ** 2, 0.0)
        if np.allclose(w_new, weights):
            break
        weights = w_new

    # Anchor the absolute-time model so the median corrected onset is
    # exactly 0 ps. Robust IRLS weights can otherwise leave a small global
    # intercept bias even when the wavelength-dependent trend is correct.
    initial_pred = np.maximum.accumulate(X @ coeff)
    coeff[0] += float(np.median(t0_observed - initial_pred))
    pred = X @ coeff
    rms = float(np.sqrt(np.mean((pred - t0) ** 2)))

    a = float(coeff[0])
    b = float(coeff[1] * wl_center ** 2)
    c = float(coeff[2] * wl_center ** 4)
    return a, b, c, rms, wl, t0


def chirp_t0(wavelengths, a, b, c, wl_bounds=None):
    """Absolute t0 per wavelength; see chirp_t0_curve in the core.

    v1 main.py:9433-9437（TAApp.chirp_t0）逐行移植；self._chirp_wl_bounds
    → wl_bounds 参数。
    """
    return chirp_t0_curve(wavelengths, a, b, c, wl_bounds)


def apply_chirp_correction(wavelengths, times, data, a, b, c,
                           wl_bounds=None):
    """按绝对 t0 平移每个波长，并将其信号起点对齐到 0 ps。

    v1 main.py:9439-9443（TAApp.apply_chirp_correction）逐行移植；
    self._chirp_wl_bounds → wl_bounds 参数。
    """
    return chirp_correct_common(wavelengths, times, data, a, b, c,
                                wl_bounds)


def _cubic_interpolate_1d(x, y, x_new):
    """Cubic Lagrange interpolation with a safe linear fallback.

    v1 main.py:9445-9448（TAApp._cubic_interpolate_1d @staticmethod）逐行移植。
    """
    return cubic_interpolate_1d(x, y, x_new)


def _chirp_dense_time_axis(times, start=-2.0, stop=10.0, extra_points=60):
    """Add a uniform -2 to +10 ps grid to the shared time axis.

    v1 main.py:9450-9454（TAApp._chirp_dense_time_axis @staticmethod）逐行移植。
    """
    return chirp_dense_time_axis(times, start=start, stop=stop,
                                 extra_points=extra_points)


def apply_chirp_correction_high_order(wavelengths, times, data, a, b, c,
                                      start=-2.0, stop=10.0, extra_points=60,
                                      wl_bounds=None):
    """Correct all wavelengths on a denser common axis using cubic interpolation.

    v1 main.py:9456-9463（TAApp.apply_chirp_correction_high_order）逐行移植；
    self._chirp_wl_bounds → wl_bounds 参数。
    """
    return chirp_correct_high_order(
        wavelengths, times, data, a, b, c, start=start, stop=stop,
        extra_points=extra_points, wl_bounds=wl_bounds)


def _chirp_step_params(fit_state, output_mode, heatmap_label, wl_bounds=None):
    """Collect everything needed to reproduce one chirp correction.

    v1 main.py:9465-9494（TAApp._chirp_step_params）逐行移植；
    self._chirp_wl_bounds → wl_bounds 参数。recorded params 与 v1 完全一致
    （method/detect/fit/wl_bounds/output_mode/heatmap_mode + high-order 默认值）。
    """
    if fit_state.get("manual_mode"):
        method = "manual"
    elif fit_state.get("model"):
        method = "auto"
    elif fit_state.get("method") == "Noise Jump Fit":
        method = "noise_jump"
    else:
        method = "half_peak"
    manual_points = [list(point) for point in (fit_state.get("manual_pts") or [])]
    params = {
        "method": method,
        "detect": json_safe(fit_state.get("detect")),
        "fit": {
            **{k: float(fit_state[k]) for k in ("a", "b", "c") if k in fit_state},
            "rms": float(fit_state.get("rms", 0.0)),
            "manual_points": json_safe(manual_points) or None,
        },
        # chirp_t0 clips the polynomial to the wavelength span that supplied
        # the fitted onsets, so the bounds are part of the algorithm input.
        "wl_bounds": [float(wl_bounds[0]), float(wl_bounds[1])] if wl_bounds else None,
        "output_mode": output_mode,
        "heatmap_mode": ("individual" if heatmap_label == "Per-wavelength"
                         else "common"),
    }
    if method == "auto":
        params["fit"]["model"] = json_safe(fit_state["model"])
    params.update(CHIRP_HIGH_ORDER_DEFAULTS)
    return params


def _uniformly_reduce_chirp_points(points, min_points=3):
    """Return an evenly spaced half-size wavelength subset of points.

    v1 main.py:9899-9908（TAApp._uniformly_reduce_chirp_points @staticmethod）
    逐行移植。
    """
    ordered = sorted((tuple(p) for p in points), key=lambda p: p[0])
    count = len(ordered)
    minimum = max(1, int(min_points))
    if count <= minimum:
        return ordered
    target = max(minimum, (count + 1) // 2)
    indices = np.floor(np.linspace(0, count - 1, target) + 0.5).astype(int)
    return [ordered[int(i)] for i in indices]
