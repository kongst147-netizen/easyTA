# -*- coding: utf-8 -*-
"""Zero-Qt single-pass TA preview runner with quality gates & diagnostic PNG snapshots.

Runs Stage 0 -> Stage 1 (BG) -> Stage 2 (Chirp) -> Stage 3 (Polarization/Difference)
-> Analysis (Exciton / Spin fitting) in a single Python process without writing
anything into raw source data directories.  All temporary PNG snapshots, fit CSVs,
`preview_workflow.tas`, and `preview_summary.json` are written strictly into
`snapshot_dir` so they can be reviewed together and deleted after export/completion.
"""
import csv
import json
import math
import os
import re
import tempfile
from datetime import datetime

import numpy as np

from . import analysis_runner
from . import auto_chirp
from .data import Dataset
from .kernel import (
    CHIRP_HIGH_ORDER_DEFAULTS,
    compute_background_preview,
    json_safe,
    matrix_fingerprint,
)
from .ops import difference as diff_op
from .ops import polarization as pol_op
from .pipeline import apply_pipeline_steps
from .workflow_export import (
    _write_json_file,
    build_headless_project_payload,
    normalize_source_records,
)

SUPPORTED_EXTS = (".csv", ".ufs")
_SCAN_RE = re.compile(r"_scan\d+$", re.IGNORECASE)
_GATE_RANK = {"green": 0, "yellow": 1, "red": 2}


def _worst_gate(*statuses):
    best = "green"
    for status in statuses:
        if _GATE_RANK.get(status, 0) > _GATE_RANK[best]:
            best = status
    return best


def _create_figure(figsize, nrows=1, ncols=1, gridspec_kw=None):
    """Create a headless matplotlib Figure via pure Agg (zero pyplot, zero Qt)."""
    if not os.environ.get("MPLCONFIGDIR"):
        home_dir = os.path.expanduser("~")
        if not home_dir or not os.access(home_dir, os.W_OK):
            os.environ["MPLCONFIGDIR"] = os.path.join(tempfile.gettempdir(), "easyta_mplconfig")
    import matplotlib

    matplotlib.use("Agg", force=True)
    from matplotlib import rcParams
    from matplotlib.figure import Figure

    rcParams["font.family"] = ["DejaVu Sans"]
    rcParams["font.sans-serif"] = ["DejaVu Sans"]
    rcParams["axes.unicode_minus"] = False

    fig = Figure(figsize=figsize, facecolor="white")
    axes = fig.subplots(nrows, ncols, squeeze=False, gridspec_kw=gridspec_kw)
    return fig, axes


def _save_figure(fig, out_path, dpi=130):
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    canvas = FigureCanvasAgg(fig)
    canvas.print_figure(out_path, dpi=dpi, facecolor="white")
    return out_path


def _nanmean_rows(arr_2d):
    """Row-wise mean ignoring NaN without emitting 'Mean of empty slice' warnings."""
    arr = np.asarray(arr_2d, dtype=float)
    out = np.full(arr.shape[0], np.nan, dtype=float)
    if arr.shape[1] == 0:
        return out
    finite = np.isfinite(arr)
    counts = np.sum(finite, axis=1)
    good = counts > 0
    if np.any(good):
        totals = np.sum(np.where(finite[good], arr[good], 0.0), axis=1)
        out[good] = totals / counts[good]
    return out


def _short_label(name, max_len=32):
    text = os.path.splitext(os.path.basename(str(name)))[0]
    if len(text) <= max_len:
        return text
    return text[: max_len - 13] + "…" + text[-12:]


def _distinct_labels(names):
    """Return short per-dataset labels that preserve differing tokens (e.g. waveplate angles)."""
    stems = [os.path.splitext(os.path.basename(str(n)))[0] for n in names]
    if len(stems) <= 1:
        return [f"s1: {_short_label(s, 36)}" for s in stems]
    token_lists = [s.split() for s in stems]
    common = set(token_lists[0])
    for toks in token_lists[1:]:
        common &= set(toks)
    labels = []
    for idx, toks in enumerate(token_lists, 1):
        diff = [tok for tok in toks if tok not in common]
        label = " ".join(diff) if diff else _short_label(stems[idx - 1], 24)
        labels.append(f"s{idx}: {label}")
    return labels


def _pick_slice_delays(times, targets=(0.5, 1.0, 5.0, 10.0, 50.0, 100.0, 500.0, 1000.0, 5000.0)):
    """Select unique nearest delay indices representing key temporal decades."""
    t = np.asarray(times, dtype=float).ravel()
    fin_idx = np.flatnonzero(np.isfinite(t) & (t > 0.0))
    if fin_idx.size == 0:
        return []
    t_max = float(t[fin_idx].max())
    chosen = []
    seen = set()
    for target in targets:
        if target > t_max * 1.05:
            continue
        pos = int(fin_idx[int(np.argmin(np.abs(t[fin_idx] - target)))])
        if pos not in seen:
            seen.add(pos)
            chosen.append(pos)
    if len(chosen) < 3:
        extra = np.linspace(0, fin_idx.size - 1, min(5, fin_idx.size)).astype(int)
        for idx in fin_idx[extra]:
            if int(idx) not in seen:
                seen.add(int(idx))
                chosen.append(int(idx))
    chosen.sort(key=lambda i: t[i])
    return chosen


def _pick_characteristic_wavelengths(pair, scale_a, scale_b, cal_region, *, n_picks=3, min_sep_nm=8.0):
    """Pick up to 3 distinct prominent wavelengths: main bleach, red-wing diff/PIA, blue secondary feature."""
    wl = np.asarray(pair["wavelengths"], dtype=float).ravel()
    t = np.asarray(pair["times"], dtype=float).ravel()
    a = np.asarray(pair["data_a"], dtype=float) * scale_a
    b = np.asarray(pair["data_b"], dtype=float) * scale_b
    em = np.isfinite(t) & (t >= 0.2) & (t <= 2.0)
    if not np.any(em):
        em = np.isfinite(t) & (t > 0.0)
    spec_a = _nanmean_rows(a[:, em])
    spec_diff = _nanmean_rows((a - b)[:, em])
    lo = max(float(wl.min()), float(cal_region[0]) - 20.0)
    hi = min(float(wl.max()), float(cal_region[1]) + 20.0)
    valid = (wl >= lo) & (wl <= hi) & np.isfinite(spec_a) & np.isfinite(spec_diff)
    if np.count_nonzero(valid) < 3:
        valid = np.isfinite(spec_a)
    if not np.any(valid):
        return []

    picks = []

    def _try_add(idx):
        w = float(wl[idx])
        if all(abs(w - float(wl[p])) >= min_sep_nm for p in picks):
            picks.append(int(idx))

    # 1. Strongest early negative bleach (or overall magnitude peak)
    neg = np.where(valid & (spec_a < 0.0), spec_a, np.inf)
    if np.isfinite(np.min(neg)):
        _try_add(int(np.argmin(neg)))
    else:
        _try_add(int(np.argmax(np.where(valid, np.abs(spec_a), -np.inf))))

    # 2. Strongest red-wing circular difference peak (good for checking Co/Counter splitting)
    if len(picks) < n_picks:
        main_wl = float(wl[picks[0]])
        red_mask = valid & (wl >= main_wl + min_sep_nm)
        if np.any(red_mask):
            _try_add(int(np.argmax(np.where(red_mask, np.abs(spec_diff), -np.inf))))
        else:
            _try_add(int(np.argmax(np.where(valid, np.abs(spec_diff), -np.inf))))

    # 3. Strongest blue-side secondary spectral feature
    if len(picks) < n_picks:
        main_wl = float(wl[picks[0]])
        blue_mask = valid & (wl <= main_wl - min_sep_nm)
        if np.any(blue_mask):
            _try_add(int(np.argmax(np.where(blue_mask, np.abs(spec_a), -np.inf))))

    # Fallback: fill remaining by overall |spec_a|
    if len(picks) < n_picks:
        for idx in np.argsort(-np.where(valid, np.abs(spec_a), -np.inf)):
            if len(picks) >= n_picks:
                break
            _try_add(int(idx))

    picks.sort(key=lambda i: wl[i])
    return picks


def _clean_wl_window(ds, fallback=None):
    """Focus 2D heatmaps on the valid white-light region (avoid edge noise compressing colorbars)."""
    wl = np.asarray(ds.wavelengths, dtype=float).ravel()
    lo_all, hi_all = float(np.nanmin(wl)), float(np.nanmax(wl))
    if fallback is not None and len(fallback) == 2:
        f0, f1 = sorted((float(fallback[0]), float(fallback[1])))
        return (max(lo_all, f0), min(hi_all, f1))
    try:
        from .ops import crop as crop_op

        det = crop_op.detect_edge_noise_bounds(ds.wavelengths, ds.times, ds.data, noise_ratio=4.0)
        w0, w1 = sorted((float(det["wl_min"]), float(det["wl_max"])))
        if w1 > w0:
            return (max(lo_all, w0), min(hi_all, w1))
    except Exception:  # noqa: BLE001 - safe fallback to full axis
        pass
    return (lo_all, hi_all)


def _build_auto_chirp_params(fit_state, output_mode="common", heatmap_mode="common"):
    bounds = fit_state.get("bounds")
    params = {
        "method": "auto",
        "detect": json_safe(fit_state.get("detect")),
        "fit": {
            **{k: float(fit_state[k]) for k in ("a", "b", "c") if k in fit_state},
            "rms": float(fit_state.get("rms", 0.0)),
            "manual_points": None,
            "model": json_safe(fit_state["model"]),
        },
        "wl_bounds": [float(bounds[0]), float(bounds[1])] if bounds else None,
        "output_mode": str(output_mode or "common"),
        "heatmap_mode": "individual" if heatmap_mode == "individual" else "common",
    }
    params.update(CHIRP_HIGH_ORDER_DEFAULTS)
    return params


def _discover_preview_inputs(inputs):
    """Discover 1 or 2 averaged TA files, skipping individual `_scanN` & non-TA files."""
    selected = []
    skipped = []
    seen = set()

    def _consider_dir(folder):
        candidates = []
        for name in sorted(os.listdir(folder)):
            full = os.path.join(folder, name)
            if not os.path.isfile(full):
                continue
            ext = os.path.splitext(name)[1].lower()
            if ext not in SUPPORTED_EXTS:
                skipped.append({"path": os.path.abspath(full), "reason": "non_ta_extension"})
                continue
            candidates.append(os.path.abspath(full))
        averaged = [p for p in candidates if not _SCAN_RE.search(os.path.splitext(os.path.basename(p))[0])]
        scans = [p for p in candidates if _SCAN_RE.search(os.path.splitext(os.path.basename(p))[0])]
        if averaged and scans:
            for p in scans:
                skipped.append({"path": p, "reason": "individual_scan_skipped"})
            chosen = averaged
        else:
            chosen = candidates
        for p in chosen:
            key = os.path.normcase(p)
            if key not in seen:
                seen.add(key)
                selected.append(p)

    for raw in inputs or ():
        abs_p = os.path.abspath(str(raw))
        if os.path.isdir(abs_p):
            _consider_dir(abs_p)
        elif os.path.isfile(abs_p):
            ext = os.path.splitext(abs_p)[1].lower()
            if ext not in SUPPORTED_EXTS:
                skipped.append({"path": abs_p, "reason": "non_ta_extension"})
                continue
            key = os.path.normcase(abs_p)
            if key not in seen:
                seen.add(key)
                selected.append(abs_p)
        else:
            raise ValueError(f"Input path does not exist: {raw}")

    if not selected:
        raise ValueError("No supported TA input files (.csv/.ufs) found.")
    if len(selected) > 2:
        raise ValueError(
            f"batch preview supports 1 or 2 datasets at a time (got {len(selected)}). "
            "Pass explicit file paths or use `batch run` for bulk directories."
        )
    return selected, skipped


def _inspect_dataset(ds, node_id):
    wl = np.asarray(ds.wavelengths, dtype=float).ravel()
    t = np.asarray(ds.times, dtype=float).ravel()
    data = np.asarray(ds.data, dtype=float)
    neg_mask = np.isfinite(t) & (t < 0.0)
    pre = data[:, neg_mask] if np.any(neg_mask) else np.empty((data.shape[0], 0))
    finite_pre = pre[np.isfinite(pre)]
    finite_all = np.isfinite(data)
    if np.any(finite_all):
        abs_idx = int(np.nanargmax(np.abs(np.where(finite_all, data, 0.0))))
        r_i, c_i = np.unravel_index(abs_idx, data.shape)
        peak_od = float(data[r_i, c_i])
        peak_wl = float(wl[r_i])
        peak_t = float(t[c_i])
    else:
        peak_od, peak_wl, peak_t = None, None, None
    return {
        "node_id": node_id,
        "name": ds.name,
        "path": getattr(ds, "path", None),
        "shape": [int(data.shape[0]), int(data.shape[1])],
        "wl_min": float(np.nanmin(wl)),
        "wl_max": float(np.nanmax(wl)),
        "t_min": float(np.nanmin(t)),
        "t_max": float(np.nanmax(t)),
        "neg_delay_count": int(np.count_nonzero(neg_mask)),
        "baseline_mean_mod": float(np.mean(finite_pre) * 1e3) if finite_pre.size else None,
        "baseline_rms_mod": float(np.sqrt(np.mean(finite_pre ** 2)) * 1e3) if finite_pre.size else None,
        "nan_fraction": float(1.0 - np.count_nonzero(finite_all) / data.size) if data.size else 1.0,
        "peak_abs_mod": peak_od * 1e3 if peak_od is not None else None,
        "peak_wl_nm": peak_wl,
        "peak_t_ps": peak_t,
    }


def _default_bg_params(ds, bg_mode="time_window", bg_estimator="trimmed_3sigma",
                       bg_t_min=None, bg_t_max=None, bg_n_first=None):
    times = np.asarray(ds.times, dtype=float).ravel()
    neg = times[np.isfinite(times) & (times < 0.0)]
    mode = str(bg_mode or "time_window").strip().lower()
    if mode == "none":
        return None
    est = str(bg_estimator or "trimmed_3sigma").strip().lower()
    if mode == "time_window" and bg_t_max is None:
        if neg.size > 0:
            bg_t_max = float(neg.max())
        else:
            mode = "first_n"
            bg_n_first = bg_n_first or min(10, max(1, times.size // 5))
    if mode == "first_n":
        n_first = int(bg_n_first or min(10, max(1, times.size // 5)))
        if est == "mean":
            return {"n_first": n_first}
        return {"mode": "first_n", "n_first": n_first, "estimator": est}
    params = {"mode": "time_window", "t_max": float(bg_t_max), "estimator": est}
    if bg_t_min is not None:
        params["t_min"] = float(bg_t_min)
    return params


def _early_spectrum(ds, t_lo=0.2, t_hi=2.0):
    t = np.asarray(ds.times, dtype=float).ravel()
    y = np.asarray(ds.data, dtype=float)
    mask = np.isfinite(t) & (t >= t_lo) & (t <= t_hi)
    if not np.any(mask):
        pos = np.isfinite(t) & (t > 0.0)
        if np.any(pos):
            idx = np.flatnonzero(pos)[: min(5, int(pos.sum()))]
            mask = np.zeros_like(t, dtype=bool)
            mask[idx] = True
        else:
            mask = np.isfinite(t)
    return _nanmean_rows(y[:, mask])


def _auto_bleach_core_band(ds, frac=0.5):
    """Find a contiguous wavelength band around the strongest early negative bleach peak."""
    wl = np.asarray(ds.wavelengths, dtype=float).ravel()
    spec = _early_spectrum(ds, 0.2, 2.0)
    finite = np.isfinite(spec)
    if not np.any(finite):
        return (float(wl[0]), float(wl[-1]))
    # Prefer negative bleach peak if significant; otherwise fall back to largest |signal|.
    neg_spec = np.where(finite & (spec < 0.0), spec, np.inf)
    if np.isfinite(np.min(neg_spec)):
        peak_idx = int(np.argmin(neg_spec))
        peak_val = float(spec[peak_idx])
        same_sign = finite & (spec <= frac * peak_val)
    else:
        abs_spec = np.where(finite, np.abs(spec), -np.inf)
        peak_idx = int(np.argmax(abs_spec))
        peak_val = float(spec[peak_idx])
        same_sign = finite & (np.sign(spec) == np.sign(peak_val)) & (np.abs(spec) >= frac * abs(peak_val))
    lo_i = peak_idx
    hi_i = peak_idx
    while lo_i > 0 and same_sign[lo_i - 1]:
        lo_i -= 1
    while hi_i + 1 < wl.size and same_sign[hi_i + 1]:
        hi_i += 1
    # Ensure at least 2 pixels when adjacent same-sign points exist.
    if lo_i == hi_i and wl.size >= 2:
        if peak_idx > 0 and finite[peak_idx - 1] and np.sign(spec[peak_idx - 1]) == np.sign(peak_val):
            lo_i = peak_idx - 1
        elif peak_idx + 1 < wl.size and finite[peak_idx + 1] and np.sign(spec[peak_idx + 1]) == np.sign(peak_val):
            hi_i = peak_idx + 1
    w0, w1 = sorted((float(wl[lo_i]), float(wl[hi_i])))
    return (w0, w1)


def _auto_active_band(ds, chirp_bounds=None):
    wl = np.asarray(ds.wavelengths, dtype=float).ravel()
    spec = _early_spectrum(ds, 0.2, 2.0)
    finite = np.isfinite(spec)
    if np.any(finite):
        peak_abs = float(np.nanmax(np.abs(spec[finite])))
        if peak_abs > 0.0:
            active = finite & (np.abs(spec) >= 0.15 * peak_abs)
            if np.count_nonzero(active) >= 3:
                w0, w1 = float(wl[active].min()), float(wl[active].max())
                if chirp_bounds is not None:
                    c0, c1 = sorted((float(chirp_bounds[0]), float(chirp_bounds[1])))
                    ov0, ov1 = max(w0, c0), min(w1, c1)
                    if ov1 > ov0:
                        return (ov0, ov1)
                return (w0, w1)
    if chirp_bounds is not None:
        return tuple(sorted((float(chirp_bounds[0]), float(chirp_bounds[1]))))
    return (float(wl.min()), float(wl.max()))


def _compute_residual_diagnostics(t, y, yfit, res, k, segments, *, scale=1.0):
    t = np.asarray(t, dtype=float)
    y = np.asarray(y, dtype=float)
    res = np.asarray(res, dtype=float)
    ok = np.isfinite(t) & np.isfinite(y) & np.isfinite(res)
    t, y, res = t[ok], y[ok], res[ok]
    n = int(res.size)
    if n == 0:
        return None
    rss = float(np.sum(res ** 2))
    mean_r = float(np.mean(res))
    rmse = float(np.sqrt(rss / n))
    max_abs = float(np.max(np.abs(res)))
    ss_tot = float(np.sum((y - np.mean(y)) ** 2))
    r2 = float(1.0 - rss / ss_tot) if ss_tot > 0 else None
    s2 = max(rss / n, 1e-30)
    aic = float(n * math.log(s2) + 2 * (k + 1))
    bic = float(n * math.log(s2) + (k + 1) * math.log(n))
    seg_out = []
    for label, lo, hi in segments:
        m = (t >= lo) & (t < hi)
        if np.any(m):
            seg_out.append({
                "window": label,
                "n": int(np.count_nonzero(m)),
                "mean": float(np.mean(res[m]) * scale),
                "rms": float(np.sqrt(np.mean(res[m] ** 2)) * scale),
            })
        else:
            seg_out.append({"window": label, "n": 0, "mean": None, "rms": None})
    return {
        "n": n,
        "k": int(k),
        "mean": mean_r * scale,
        "rmse": rmse * scale,
        "max_abs": max_abs * scale,
        "r2": r2,
        "aic": aic,
        "bic": bic,
        "segments": seg_out,
    }


def _default_segments(lo, hi, *, spin=False):
    if spin:
        mid1 = min(max(lo + 0.1 * (hi - lo), 2.0), hi * 0.4)
        mid2 = min(max(mid1 * 4.0, 20.0), hi * 0.8)
        if not (lo < mid1 < mid2 < hi):
            c1 = lo + (hi - lo) / 3.0
            c2 = lo + 2.0 * (hi - lo) / 3.0
            return [(f"{lo:.2g}-{c1:.2g}", lo, c1), (f"{c1:.2g}-{c2:.2g}", c1, c2), (f"{c2:.2g}-{hi:.2g}", c2, hi + 1e-9)]
        return [(f"{lo:.2g}-{mid1:.2g}", lo, mid1), (f"{mid1:.2g}-{mid2:.2g}", mid1, mid2), (f"{mid2:.2g}-{hi:.2g}", mid2, hi + 1e-9)]
    if hi >= 500.0:
        c1, c2 = 10.0, 300.0
    else:
        c1 = lo + (hi - lo) / 3.0
        c2 = lo + 2.0 * (hi - lo) / 3.0
    return [(f"{lo:.2g}-{c1:.2g}", lo, c1), (f"{c1:.2g}-{c2:.2g}", c1, c2), (f"{c2:.2g}-{hi:.2g}", c2, hi + 1e-9)]


def _amplitude_percentages(amps):
    """Return (percent_list, same_sign) using |A_i| / sum(|A_j|) * 100."""
    vals = []
    for a in amps:
        if a is None:
            return [], False
        af = float(a)
        if not np.isfinite(af):
            return [], False
        vals.append(af)
    if not vals:
        return [], False
    total = sum(abs(v) for v in vals)
    if total <= 0.0:
        return [], False
    pcts = [abs(v) / total * 100.0 for v in vals]
    nz = [v for v in vals if v != 0.0]
    same_sign = bool(nz) and (all(v > 0.0 for v in nz) or all(v < 0.0 for v in nz))
    return pcts, same_sign


def _kinetics_tau_amp_items(summary):
    """Extract matched ordered (tau_i, stderr_i, A_i) dicts from kinetics fit summary."""
    params = (summary or {}).get("parameters") or []
    taus = {}
    amps = {}
    for p in params:
        nm = str(p.get("name", ""))
        if nm.startswith("tau") and nm[3:].isdigit():
            taus[int(nm[3:])] = p
        elif nm.startswith("A") and nm[1:].isdigit():
            amps[int(nm[1:])] = p
    items = []
    for i in sorted(set(taus) & set(amps)):
        items.append({
            "index": i,
            "name": f"tau{i}",
            "value": taus[i].get("value"),
            "stderr": taus[i].get("stderr"),
            "amp": amps[i].get("value"),
        })
    return items


def _format_tau_pct_items(items, pcts, same_sign, *, include_se=False, sep=", "):
    """Format lifetime + amplitude percentage entries cleanly for plot headers."""
    parts = []
    for item, pct in zip(items, pcts):
        tv = item.get("value")
        if tv is None or not np.isfinite(float(tv)):
            continue
        se = item.get("stderr")
        se_txt = f"±{float(se):.2g}" if (include_se and se is not None and np.isfinite(float(se)) and float(se) > 0) else ""
        amp = item.get("amp")
        sign_txt = ""
        if not same_sign and amp is not None and np.isfinite(float(amp)) and float(amp) != 0.0:
            sign_txt = "+" if float(amp) > 0 else "-"
        parts.append(f"τ{item['index']}={float(tv):.3g}{se_txt} ps ({sign_txt}{pct:.1f}%)")
    return sep.join(parts)


def _robust_vlim(arrays):
    vals = []
    for arr in arrays:
        a = np.asarray(arr, dtype=float)
        fin = np.abs(a[np.isfinite(a)])
        if fin.size:
            vals.append(float(np.percentile(fin, 98.5)))
    v = max(vals) if vals else 1.0
    return max(v, 1e-6)


# --------------------------------------------------------------------------- #
# Rendering helpers (pure matplotlib Figure + FigureCanvasAgg, zero pyplot/Qt)
# All 2D heatmaps follow easyTA GUI convention: X = Wavelength (nm), Y = Delay (ps).
# --------------------------------------------------------------------------- #
def _render_bg_snapshot(out_path, channels_raw, bg_diags, labels, gate_status):
    """01_background.png: ONLY overlaid selected pre-zero background spectra per channel."""
    n = len(channels_raw)
    fig, axes_2d = _create_figure((6.4 * n, 4.1), nrows=1, ncols=n)
    axes = axes_2d[0]
    for col, (ds_raw, diag, label) in enumerate(zip(channels_raw, bg_diags, labels)):
        ax = axes[col]
        wl = np.asarray(ds_raw.wavelengths, dtype=float)
        t = np.asarray(ds_raw.times, dtype=float)
        t_max = (diag.get("params") or {}).get("t_max", 0.0)
        t_min = (diag.get("params") or {}).get("t_min", float(np.nanmin(t)))
        if diag.get("mode") == "first_n":
            n_first = int((diag.get("params") or {}).get("n_first") or diag.get("n_frames") or 1)
            mask = np.zeros_like(t, dtype=bool)
            mask[:n_first] = True
        else:
            mask = np.isfinite(t) & (t >= float(t_min)) & (t <= float(t_max))
        w0, w1 = _clean_wl_window(ds_raw)
        wm = (wl >= w0) & (wl <= w1)
        if np.count_nonzero(wm) < 2:
            wm = np.ones_like(wl, dtype=bool)
        sel = np.asarray(ds_raw.data, dtype=float)[np.ix_(wm, mask)] * 1e3
        for j in range(sel.shape[1]):
            ax.plot(wl[wm], sel[:, j], color="#457b9d", alpha=0.28, linewidth=0.85,
                    label=f"Selected frames (n={sel.shape[1]})" if j == 0 else None)
        mean_bg = _nanmean_rows(sel)
        ax.plot(wl[wm], mean_bg, color="#d62728", linewidth=1.7,
                label=f"Subtracted bg ({diag.get('estimator')})")
        ax.axhline(0.0, color="#333333", linestyle="--", linewidth=0.75, alpha=0.75)
        ax.set_title(f"{label}\n(μ_before={diag.get('before_mean_mod', 0):+.3f} → μ_after={diag.get('after_mean_mod', 0):+.3f} mOD)", fontsize=9.5)
        ax.set_xlabel("Wavelength (nm)")
        ax.set_ylabel("ΔA (mOD)")
        ax.legend(fontsize=8)
        ax.grid(alpha=0.25)

    fig.suptitle(f"Stage 1: Selected Background Spectra  [Gate: {gate_status.upper()}]", fontsize=12, fontweight="bold")
    fig.tight_layout(rect=(0, 0, 1, 0.92))
    return _save_figure(fig, out_path, dpi=130)


def _render_chirp_snapshot(out_path, ds_before, ds_after, fit_state, c_diag, gate_status):
    """02_chirp.png: dispersion fit + Before/After early-delay 2D heatmaps."""
    fig, axes_2d = _create_figure((14.4, 4.5), nrows=1, ncols=3)
    axes = axes_2d[0]

    wl = np.asarray(ds_before.wavelengths, dtype=float)
    w_a = np.asarray(ds_after.wavelengths, dtype=float)
    grid = None
    curve = None
    bounds = None

    ax0 = axes[0]
    if fit_state and "onset" in fit_state and "status" in fit_state:
        onset = np.asarray(fit_state["onset"], dtype=float)
        status = np.asarray(fit_state["status"])
        colors = {"strong": "#1f77b4", "weak": "#ff7f0e", "rejected": "#d62728"}
        for key, col in colors.items():
            m = (status == key) & np.isfinite(onset)
            if np.any(m):
                ax0.scatter(wl[m], onset[m], s=15, alpha=0.85, color=col, label=f"{key} ({int(m.sum())})")
        bounds = fit_state.get("bounds") or [float(wl.min()), float(wl.max())]
        grid = np.linspace(bounds[0], bounds[1], 240)
        curve = auto_chirp.evaluate(grid, fit_state["model"], bounds)
        ax0.plot(grid, curve, color="#111111", linewidth=1.6, label=f"fit ({fit_state['model']['kind']})")
        ax0.legend(fontsize=7.5)
    else:
        ax0.text(0.5, 0.5, "Chirp fit unavailable", ha="center", va="center", transform=ax0.transAxes)
    rms_fs = (c_diag.get("rms_ps") or 0.0) * 1e3
    ax0.set_title(f"Dispersion fit (RMS={rms_fs:.1f} fs, cov={100*(c_diag.get('coverage') or 0):.1f}%)", fontsize=9.5)
    ax0.set_xlabel("Wavelength (nm)")
    ax0.set_ylabel("t₀ (ps)")
    ax0.grid(alpha=0.25)

    if bounds is not None and len(bounds) == 2:
        wl_win = (max(float(wl.min()), bounds[0] - 40.0), min(float(wl.max()), bounds[1] + 40.0))
    else:
        wl_win = _clean_wl_window(ds_before)
    wmb = (wl >= wl_win[0]) & (wl <= wl_win[1])
    wma = (w_a >= wl_win[0]) & (w_a <= wl_win[1])
    if np.count_nonzero(wmb) < 2:
        wmb = np.ones_like(wl, dtype=bool)
    if np.count_nonzero(wma) < 2:
        wma = np.ones_like(w_a, dtype=bool)

    t_b = np.asarray(ds_before.times, dtype=float)
    t_a = np.asarray(ds_after.times, dtype=float)
    mb = np.isfinite(t_b) & (t_b >= -0.6) & (t_b <= 2.0)
    ma = np.isfinite(t_a) & (t_a >= -0.6) & (t_a <= 2.0)
    if np.count_nonzero(mb) < 2:
        mb = np.isfinite(t_b)
    if np.count_nonzero(ma) < 2:
        ma = np.isfinite(t_a)
    zb = np.asarray(ds_before.data, dtype=float)[np.ix_(wmb, mb)] * 1e3
    za = np.asarray(ds_after.data, dtype=float)[np.ix_(wma, ma)] * 1e3
    vlim = _robust_vlim([zb, za])

    ax1 = axes[1]
    im1 = ax1.pcolormesh(wl[wmb], t_b[mb], zb.T, shading="nearest", cmap="RdBu_r", vmin=-vlim, vmax=vlim)
    if grid is not None and curve is not None:
        ax1.plot(grid, curve, color="#111111", linewidth=1.6, label="fitted t₀(λ)")
        ax1.legend(fontsize=7.5, loc="upper left")
    ax1.axhline(0.0, color="#444444", linestyle="--", linewidth=0.7, alpha=0.65)
    ax1.set_title("Before Chirp (-0.6 to 2 ps)", fontsize=9.5)
    ax1.set_xlabel("Wavelength (nm)")
    ax1.set_ylabel("Delay (ps)")
    fig.colorbar(im1, ax=ax1, shrink=0.85, label="mOD")

    ax2 = axes[2]
    im2 = ax2.pcolormesh(w_a[wma], t_a[ma], za.T, shading="nearest", cmap="RdBu_r", vmin=-vlim, vmax=vlim)
    ax2.axhline(0.0, color="#111111", linestyle="--", linewidth=0.85, alpha=0.8)
    ax2.set_title("After Chirp (-0.6 to 2 ps)", fontsize=9.5)
    ax2.set_xlabel("Wavelength (nm)")
    ax2.set_ylabel("Delay (ps)")
    fig.colorbar(im2, ax=ax2, shrink=0.85, label="mOD")

    fig.suptitle(f"Stage 2: Chirp Correction  [Gate: {gate_status.upper()}]", fontsize=12, fontweight="bold")
    fig.tight_layout(rect=(0, 0, 1, 0.93))
    return _save_figure(fig, out_path, dpi=130)


def _render_ta_overview_snapshot(out_path, items, wl_window=None):
    """03_ta_overview.png: full-delay 2D TA colormap + overlaid time-sliced spectra for every dataset."""
    import matplotlib

    nrows = len(items)
    fig_h = 4.9 if nrows == 1 else 4.2 * nrows + 0.5
    top_rect = max(0.92, 1.0 - 0.38 / fig_h)
    fig, axes_2d = _create_figure((12.4, fig_h), nrows=nrows, ncols=2)

    for r, item in enumerate(items):
        ds = item["ds"]
        title_label = item["label"]
        wl = np.asarray(ds.wavelengths, dtype=float).ravel()
        t = np.asarray(ds.times, dtype=float).ravel()
        data = np.asarray(ds.data, dtype=float) * 1e3
        w0, w1 = _clean_wl_window(ds, fallback=wl_window)
        wm = (wl >= w0) & (wl <= w1)
        if np.count_nonzero(wm) < 2:
            wm = np.ones_like(wl, dtype=bool)
        tm = np.isfinite(t)
        z = data[np.ix_(wm, tm)]
        vlim = _robust_vlim([z])

        # Left: 2D TA heatmap (X = Wavelength, Y = Delay [index spacing])
        ax0 = axes_2d[r, 0]
        y_idx = np.arange(int(np.count_nonzero(tm)))
        im = ax0.pcolormesh(wl[wm], y_idx, z.T, shading="nearest", cmap="RdBu_r", vmin=-vlim, vmax=vlim)
        t_sub = t[tm]
        ticks = np.linspace(0, max(0, len(t_sub) - 1), min(7, len(t_sub))).astype(int)
        ax0.set_yticks(ticks)
        ax0.set_yticklabels([f"{t_sub[i]:.3g}" for i in ticks], fontsize=8)
        ax0.set_title(f"{title_label} — 2D TA map", fontsize=10)
        ax0.set_xlabel("Wavelength (nm)")
        ax0.set_ylabel("Delay (ps, index spacing)")
        fig.colorbar(im, ax=ax0, shrink=0.86, label="mOD")

        # Right: overlaid time-sliced spectra
        ax1 = axes_2d[r, 1]
        slice_idxs = _pick_slice_delays(t)
        cmap = matplotlib.colormaps["viridis"].resampled(max(len(slice_idxs), 1))
        for k, idx in enumerate(slice_idxs):
            lbl = f"{t[idx]:.3g} ps" if abs(t[idx]) < 100 else f"{t[idx]:.0f} ps"
            ax1.plot(wl[wm], data[wm, idx], color=cmap(k), linewidth=1.35, alpha=0.92, label=lbl)
        ax1.axhline(0.0, color="#444444", linestyle="--", linewidth=0.75, alpha=0.75)
        ax1.set_title(f"{title_label} — Time-sliced spectra", fontsize=10)
        ax1.set_xlabel("Wavelength (nm)")
        ax1.set_ylabel("ΔA (mOD)")
        ax1.legend(fontsize=7.8, ncol=2 if len(slice_idxs) > 5 else 1)
        ax1.grid(alpha=0.25)

    suptitle = f"TA Overview: {items[0]['label']}" if nrows == 1 else "TA Overview: 2D Colormaps & Time-Sliced Spectra"
    fig.suptitle(suptitle, fontsize=12, fontweight="bold")
    fig.tight_layout(rect=(0, 0, 1, top_rect))
    return _save_figure(fig, out_path, dpi=130)


def _render_exciton_fit_snapshot(out_path, title, arrays, model_label, header_note):
    """04_exciton_fit.png: dedicated exciton decay curve, fit, and residuals."""
    fig, axes = _create_figure((7.8, 5.4), nrows=2, ncols=1, gridspec_kw={"height_ratios": [3.0, 1.2]})
    ax, ax_r = axes[0, 0], axes[1, 0]
    t, y, yfit, res = arrays
    order = np.argsort(t)
    ax.scatter(t[order], y[order], s=16, alpha=0.78, label="Data")
    ax.plot(t[order], yfit[order], color="#d62728", linewidth=1.8, label=model_label)
    ax.set_xscale("log")
    ax.set_title(f"{title}\n{header_note}", fontsize=9.0)
    ax.set_ylabel("ΔA (mOD)")
    ax.legend(fontsize=8.5)
    ax.grid(alpha=0.25)

    ax_r.axhline(0.0, color="#333333", linestyle="--", linewidth=0.8)
    ax_r.scatter(t[order], res[order], s=14, alpha=0.78, color="#457b9d")
    ax_r.set_xscale("log")
    ax_r.set_xlabel("Delay (ps)")
    ax_r.set_ylabel("Residual (mOD)")
    ax_r.grid(alpha=0.25)

    fig.suptitle("Exciton Kinetics Fit", fontsize=12, fontweight="bold")
    fig.tight_layout(rect=(0, 0, 1, 0.92))
    return _save_figure(fig, out_path, dpi=130)


def _render_circular_spectra_snapshot(out_path, pair, scale_a, scale_b, cal_region, diff_ds, gate_status):
    """05_circular_spectra.png: ONLY early-delay spectra (Co/Counter/Diff) + Difference 2D heatmap."""
    fig, axes_2d = _create_figure((12.2, 4.9), nrows=1, ncols=2)
    wl = np.asarray(pair["wavelengths"], dtype=float)
    t = np.asarray(pair["times"], dtype=float)
    a = np.asarray(pair["data_a"], dtype=float) * scale_a * 1e3
    b = np.asarray(pair["data_b"], dtype=float) * scale_b * 1e3

    em = np.isfinite(t) & (t >= 0.2) & (t <= 2.0)
    if not np.any(em):
        em = np.isfinite(t) & (t >= 0.0)
    sa_spec = _nanmean_rows(a[:, em])
    sb_spec = _nanmean_rows(b[:, em])
    w_lo = max(float(wl.min()), cal_region[0] - 40.0)
    w_hi = min(float(wl.max()), cal_region[1] + 40.0)

    ax0 = axes_2d[0, 0]
    ax0.plot(wl, sa_spec, label="Co", linewidth=1.35)
    ax0.plot(wl, sb_spec, label=f"Counter × {scale_b:.4f}", linewidth=1.35, alpha=0.92)
    ax0.plot(wl, sa_spec - sb_spec, label="Difference", linewidth=1.15, alpha=0.9)
    ax0.axhline(0.0, color="#555555", linestyle="--", linewidth=0.75)
    ax0.axvspan(cal_region[0], cal_region[1], color="#ffd166", alpha=0.18, label="Cal band")
    ax0.set_xlim(w_lo, w_hi)
    ax0.set_title("Early-delay spectra (0.2–2.0 ps)", fontsize=10)
    ax0.set_xlabel("Wavelength (nm)")
    ax0.set_ylabel("ΔA (mOD)")
    ax0.legend(fontsize=8)
    ax0.grid(alpha=0.25)

    ax1 = axes_2d[0, 1]
    diff_arr = np.asarray(diff_ds.data, dtype=float) * 1e3
    vlim = _robust_vlim([diff_arr])
    wm = (wl >= w_lo) & (wl <= w_hi)
    if np.count_nonzero(wm) < 2:
        wm = np.ones_like(wl, dtype=bool)
    tm = np.isfinite(t) & (t >= -0.5)
    y_idx = np.arange(int(np.count_nonzero(tm)))
    im = ax1.pcolormesh(wl[wm], y_idx, diff_arr[np.ix_(wm, tm)].T, shading="nearest", cmap="RdBu_r", vmin=-vlim, vmax=vlim)
    t_sub = t[tm]
    ticks = np.linspace(0, max(0, len(t_sub) - 1), min(7, len(t_sub))).astype(int)
    ax1.set_yticks(ticks)
    ax1.set_yticklabels([f"{t_sub[i]:.3g}" for i in ticks], fontsize=8)
    ax1.set_title("Circular Difference heatmap (mOD)", fontsize=10)
    ax1.set_xlabel("Wavelength (nm)")
    ax1.set_ylabel("Delay (ps, index spacing)")
    fig.colorbar(im, ax=ax1, shrink=0.86, label="mOD")

    fig.suptitle(f"Circular Polarization Spectra & 2D Map  [Gate: {gate_status.upper()}]", fontsize=12, fontweight="bold")
    fig.tight_layout(rect=(0, 0, 1, 0.93))
    return _save_figure(fig, out_path, dpi=130)


def _render_circular_norm_kinetics_snapshot(out_path, pair, scale_a, scale_b, cal_region):
    """06_circular_norm_kinetics.png: Co vs Counter (scaled) kinetics at 3 characteristic wavelengths."""
    wl = np.asarray(pair["wavelengths"], dtype=float).ravel()
    t = np.asarray(pair["times"], dtype=float).ravel()
    a = np.asarray(pair["data_a"], dtype=float) * scale_a * 1e3
    b = np.asarray(pair["data_b"], dtype=float) * scale_b * 1e3
    picks = _pick_characteristic_wavelengths(pair, scale_a, scale_b, cal_region, n_picks=3, min_sep_nm=8.0)
    if not picks:
        return None
    n = len(picks)
    fig, axes_2d = _create_figure((4.8 * n, 4.1), nrows=1, ncols=n)
    axes = axes_2d[0]
    tm = np.isfinite(t) & (t >= 0.2)
    if np.count_nonzero(tm) < 3:
        tm = np.isfinite(t) & (t > 0.0)
    for col, idx in enumerate(picks):
        ax = axes[col]
        ax.plot(t[tm], a[idx, tm], marker="o", markersize=3, linewidth=1.2, label="Co")
        ax.plot(t[tm], b[idx, tm], marker="s", markersize=2.6, linewidth=1.1, alpha=0.88,
                label=f"Counter × {scale_b:.4f}")
        ax.axhline(0.0, color="#666666", linestyle="--", linewidth=0.7)
        ax.axvspan(cal_region[2], cal_region[3], color="#ffd166", alpha=0.18, label="Cal window")
        ax.set_xscale("log")
        ax.set_title(f"{wl[idx]:.1f} nm", fontsize=10)
        ax.set_xlabel("Delay (ps)")
        ax.set_ylabel("ΔA (mOD)")
        ax.legend(fontsize=7.6)
        ax.grid(alpha=0.25)

    fig.suptitle(f"Co vs Counter Normalization Check (scale_b = {scale_b:.4f})", fontsize=12, fontweight="bold")
    fig.tight_layout(rect=(0, 0, 1, 0.92))
    return _save_figure(fig, out_path, dpi=130)


def _render_spin_fit_snapshot(out_path, panels, gate_status):
    """07_spin_fit.png: dedicated spin P(t) and/or difference Δ(t) fit + residuals."""
    n = max(1, len(panels))
    fig, axes = _create_figure((5.8 * n, 5.6), nrows=2, ncols=n, gridspec_kw={"height_ratios": [3.0, 1.2]})
    for col, panel in enumerate(panels):
        ax = axes[0, col]
        ax_r = axes[1, col]
        t, y, yfit, res = panel["arrays"]
        order = np.argsort(t)
        ax.scatter(t[order], y[order], s=14, alpha=0.78, label="Data")
        ax.plot(t[order], yfit[order], color="#d62728", linewidth=1.6, label=panel["model_label"])
        ax.set_xscale("log")
        note_line = (panel.get("note") or "").strip()
        full_title = f"{panel['title']}\n{note_line}" if note_line else panel["title"]
        ax.set_title(full_title, fontsize=8.8)
        ax.set_ylabel(panel["ylabel"])
        ax.legend(fontsize=8)
        ax.grid(alpha=0.25)

        ax_r.axhline(0.0, color="#333333", linestyle="--", linewidth=0.8)
        ax_r.scatter(t[order], res[order], s=12, alpha=0.78, color="#457b9d")
        ax_r.set_xscale("log")
        ax_r.set_xlabel("Delay (ps)")
        ax_r.set_ylabel("Residual")
        ax_r.grid(alpha=0.25)

    fig.suptitle(f"Spin Dynamics Fit  [Gate: {gate_status.upper()}]", fontsize=12, fontweight="bold")
    fig.tight_layout(rect=(0, 0, 1, 0.92))
    return _save_figure(fig, out_path, dpi=130)


def _load_kinetics_csv(path):
    ts, ys, fs, rs = [], [], [], []
    with open(path, "r", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            if row["predicted"] != "" and row["residual"] != "":
                ts.append(float(row["time_ps"]))
                ys.append(float(row["signal"]))
                fs.append(float(row["predicted"]))
                rs.append(float(row["residual"]))
    return tuple(map(np.array, (ts, ys, fs, rs)))


def _load_spin_csv(path):
    ts, ys, fs, rs = [], [], [], []
    with open(path, "r", encoding="utf-8-sig") as handle:
        handle.readline()  # JSON comment header
        for row in csv.DictReader(handle):
            if row["fit_P"] != "" and row["residual_P"] != "":
                ts.append(float(row["delay_ps"]))
                ys.append(float(row["P"]))
                fs.append(float(row["fit_P"]))
                rs.append(float(row["residual_P"]))
    return tuple(map(np.array, (ts, ys, fs, rs)))


# --------------------------------------------------------------------------- #
# Main entry point
# --------------------------------------------------------------------------- #
def run_snapshot_preview(
    inputs,
    *,
    snapshot_dir=None,
    mode="auto",
    bg_mode="time_window",
    bg_estimator="trimmed_3sigma",
    bg_t_min=None,
    bg_t_max=None,
    bg_n_first=None,
    chirp_mode="auto",
    chirp_signal="auto",
    chirp_model="auto",
    chirp_monotone="increasing",
    chirp_excluded=(),
    ref_chirp_params=None,
    chirp_ref_offset=False,
    chirp_independent=False,
    calibrate_region=None,
    calibrate_method="least_squares",
    auto_pair_order=True,
    threshold_od=0.0,
    fit_exciton=False,
    fit_spin=False,
    fit_wl=None,
    fit_range=None,
    spin_wl=None,
    spin_window=None,
    max_chirp_rms_fs=50.0,
    scale_b_bounds=(0.5, 2.0),
    stem=None,
):
    """Run full TA pipeline preview + snapshots in one zero-Qt pass."""
    snap_dir = os.path.abspath(snapshot_dir) if snapshot_dir else tempfile.mkdtemp(prefix="easyta_preview_")
    os.makedirs(snap_dir, exist_ok=True)
    fits_dir = os.path.join(snap_dir, "fits")

    selected_paths, skipped_files = _discover_preview_inputs(inputs)
    is_pair = len(selected_paths) == 2
    eff_mode = str(mode or "auto").strip().lower()
    if eff_mode == "auto":
        eff_mode = "circular" if is_pair else "none"
    if not is_pair and eff_mode != "none":
        eff_mode = "none"

    datasets = []
    source_records = []
    stage0_inputs = []
    node_map = {}
    for idx, path in enumerate(selected_paths, 1):
        nid = f"s{idx}"
        ds = Dataset(path)
        ds.node_id = nid
        datasets.append(ds)
        node_map[nid] = ds
        source_records.append({"id": nid, "path": path, "name": os.path.basename(path)})
        stage0_inputs.append(_inspect_dataset(ds, nid))
    norm_sources = normalize_source_records(source_records)
    eff_stem = stem or os.path.splitext(os.path.basename(selected_paths[0]))[0]

    steps = []
    snapshots = {}
    gates = {}
    reasons = {}
    seq = 1
    current_node = f"s{len(datasets)}"
    result = {
        "ok": True,
        "snapshot_dir": snap_dir,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "mode": eff_mode,
        "stage0": {"selected": stage0_inputs, "skipped": skipped_files},
        "stages": {},
        "gates": gates,
        "gate_reasons": reasons,
        "snapshots": snapshots,
        "stopped_at": None,
        "gate_status": "green",
    }

    def _finalize(stopped_at=None):
        tas_path = os.path.join(snap_dir, "preview_workflow.tas")
        payload = build_headless_project_payload(
            norm_sources, steps, tas_path, current_node=current_node,
        )
        _write_json_file(tas_path, payload)
        result["preview_tas"] = tas_path
        result["stopped_at"] = stopped_at
        result["gate_status"] = _worst_gate(*gates.values()) if gates else "green"
        summary_path = os.path.join(snap_dir, "preview_summary.json")
        _write_json_file(summary_path, json_safe(result))
        result["summary_json"] = summary_path
        return result

    # --- Stage 1: Background subtraction ---
    bg_nodes = []
    bg_diags = []
    bg_gate = "green"
    bg_reasons = []
    try:
        if str(bg_mode or "time_window").strip().lower() != "none":
            for ds in datasets:
                params = _default_bg_params(ds, bg_mode, bg_estimator, bg_t_min, bg_t_max, bg_n_first)
                preview = compute_background_preview(
                    ds.times, ds.wavelengths, ds.data,
                    mode=params.get("mode", "first_n"),
                    n_first=params.get("n_first"),
                    t_min=params.get("t_min"),
                    t_max=params.get("t_max"),
                    estimator=params.get("estimator", "mean"),
                )
                nid = f"n{seq}"
                seq += 1
                step = {"id": nid, "op": "background_subtract", "inputs": [ds.node_id], "params": params}
                created, _ = apply_pipeline_steps(node_map, [step], check=False)
                out = created[-1]
                step["verify"] = matrix_fingerprint(out.times, out.wavelengths, out.data)
                steps.append(step)
                current_node = nid
                bg_nodes.append(out)
                before_mean = float(preview["raw_mean"] * 1e3) if np.isfinite(preview["raw_mean"]) else None
                after_mean = float(preview["residual_mean"] * 1e3) if np.isfinite(preview["residual_mean"]) else None
                after_rms = float(preview["residual_rms"] * 1e3) if np.isfinite(preview["residual_rms"]) else None
                raw_rms = _inspect_dataset(ds, ds.node_id).get("baseline_rms_mod") or 0.0
                n_frames = int(preview["n_frames"])
                n_out = int(preview["outlier_count"])
                n_cells = max(1, n_frames * ds.data.shape[0])
                diag = {
                    "node_id": nid,
                    "source_node": ds.node_id,
                    "mode": params.get("mode", "first_n"),
                    "estimator": preview["effective_estimator"],
                    "params": params,
                    "n_frames": n_frames,
                    "outlier_count": n_out,
                    "before_mean_mod": before_mean,
                    "before_rms_mod": raw_rms,
                    "after_mean_mod": after_mean,
                    "after_rms_mod": after_rms,
                }
                bg_diags.append(diag)
                if n_frames == 0 or after_mean is None or not np.isfinite(after_mean):
                    bg_gate = _worst_gate(bg_gate, "red")
                    bg_reasons.append(f"{ds.name}: invalid/empty pre-zero background window.")
                elif abs(after_mean) > max(0.5, 0.25 * max(raw_rms, 0.1)):
                    bg_gate = _worst_gate(bg_gate, "red")
                    bg_reasons.append(f"{ds.name}: residual baseline mean {after_mean:.3f} mOD too large.")
                if params.get("mode") == "time_window" and float(params.get("t_max", -1.0)) > -0.05:
                    bg_gate = _worst_gate(bg_gate, "yellow")
                    bg_reasons.append(f"{ds.name}: bg t_max={params['t_max']:.4g} ps is close to t0.")
                if n_out > 0.1 * n_cells:
                    bg_gate = _worst_gate(bg_gate, "yellow")
                    bg_reasons.append(f"{ds.name}: high outlier count ({n_out}/{n_cells}).")
            snap_bg = os.path.join(snap_dir, "01_background.png")
            ch_labels = _distinct_labels([ds.name for ds in datasets])
            _render_bg_snapshot(snap_bg, datasets, bg_diags, ch_labels, bg_gate)
            snapshots["background"] = snap_bg
        else:
            bg_nodes = list(datasets)
    except Exception as exc:  # noqa: BLE001
        bg_gate = "red"
        bg_reasons.append(str(exc))

    gates["background"] = bg_gate
    reasons["background"] = bg_reasons
    result["stages"]["background"] = bg_diags
    if bg_gate == "red":
        return _finalize(stopped_at="background")

    # --- Stage 2: Chirp correction ---
    chirp_nodes = []
    chirp_diags = []
    chirp_gate = "green"
    chirp_reasons = []
    c_mode = str(chirp_mode or "auto").strip().lower()
    if c_mode != "none":
        try:
            fit_states = []
            if c_mode == "auto" and is_pair and not chirp_independent:
                # Fit stronger early bleach channel first, then batch-apply to keep dispersion identical.
                strengths = [abs(float(np.nanmin(_early_spectrum(ds, 0.2, 2.0)))) for ds in bg_nodes]
                ref_idx = int(np.argmax(strengths))
                ref_ds = bg_nodes[ref_idx]
                fit_state = auto_chirp.fit(
                    ref_ds.wavelengths, ref_ds.times, ref_ds.data,
                    mode=chirp_signal, excluded=chirp_excluded or (), choice=chirp_model,
                    monotone=chirp_monotone,
                )
                ref_params = _build_auto_chirp_params(fit_state)
                fit_order = [ref_idx] + [i for i in range(len(bg_nodes)) if i != ref_idx]
                out_by_idx = {}
                diag_by_idx = {}
                ref_out_id = None
                for i in fit_order:
                    ds = bg_nodes[i]
                    nid = f"n{seq}"
                    seq += 1
                    params = json_safe(ref_params)
                    offset_ps = 0.0
                    if i != ref_idx:
                        if chirp_ref_offset:
                            offset_ps = float(auto_chirp.reference_offset(ds, params))
                            params.setdefault("fit", {})["offset_ps"] = offset_ps
                        params["batch_reference"] = {"id": ref_out_id, "source": ""}
                    step = {"id": nid, "op": "chirp_correct", "inputs": [ds.node_id], "params": params}
                    created, _ = apply_pipeline_steps(node_map, [step], check=False)
                    out = created[-1]
                    step["verify"] = matrix_fingerprint(out.times, out.wavelengths, out.data)
                    steps.append(step)
                    current_node = nid
                    if i == ref_idx:
                        ref_out_id = nid
                    out_by_idx[i] = out
                    det = fit_state.get("detect") or {}
                    rms_fs = float(fit_state["rms"]) * 1e3
                    diag_by_idx[i] = {
                        "node_id": nid,
                        "source_node": ds.node_id,
                        "mode": "auto" if i == ref_idx else "batch_ref",
                        "quality": det.get("quality"),
                        "signal": det.get("signal"),
                        "model_kind": (fit_state.get("model") or {}).get("kind"),
                        "monotone": det.get("monotone"),
                        "monotone_direction": det.get("monotone_direction"),
                        "rms_ps": float(fit_state["rms"]),
                        "rms_fs": rms_fs,
                        "bounds_nm": list(fit_state.get("bounds") or []),
                        "count": det.get("count"),
                        "total": det.get("total"),
                        "coverage": det.get("coverage"),
                        "max_gap": det.get("max_gap"),
                        "offset_ps": offset_ps,
                    }
                chirp_nodes = [out_by_idx[i] for i in range(len(bg_nodes))]
                chirp_diags = [diag_by_idx[i] for i in range(len(bg_nodes))]
                fit_states = [(bg_nodes[ref_idx], chirp_nodes[ref_idx], fit_state, diag_by_idx[ref_idx])]
            else:
                for ds in bg_nodes:
                    nid = f"n{seq}"
                    seq += 1
                    if c_mode == "auto":
                        fs = auto_chirp.fit(
                            ds.wavelengths, ds.times, ds.data,
                            mode=chirp_signal, excluded=chirp_excluded or (), choice=chirp_model,
                            monotone=chirp_monotone,
                        )
                        params = _build_auto_chirp_params(fs)
                        det = fs.get("detect") or {}
                        diag = {
                            "node_id": nid,
                            "source_node": ds.node_id,
                            "mode": "auto",
                            "quality": det.get("quality"),
                            "signal": det.get("signal"),
                            "model_kind": (fs.get("model") or {}).get("kind"),
                            "monotone": det.get("monotone"),
                            "monotone_direction": det.get("monotone_direction"),
                            "rms_ps": float(fs["rms"]),
                            "rms_fs": float(fs["rms"]) * 1e3,
                            "bounds_nm": list(fs.get("bounds") or []),
                            "count": det.get("count"),
                            "total": det.get("total"),
                            "coverage": det.get("coverage"),
                            "max_gap": det.get("max_gap"),
                        }
                    elif c_mode == "ref":
                        if not isinstance(ref_chirp_params, dict):
                            raise ValueError("--chirp ref requires --chirp-ref <workflow.tas>.")
                        params = json_safe(ref_chirp_params)
                        fs = None
                        offset_ps = 0.0
                        if chirp_ref_offset:
                            offset_ps = float(auto_chirp.reference_offset(ds, params))
                            params.setdefault("fit", {})["offset_ps"] = offset_ps
                        diag = {
                            "node_id": nid,
                            "source_node": ds.node_id,
                            "mode": "ref",
                            "quality": "good",
                            "model_kind": ((params.get("fit") or {}).get("model") or {}).get("kind"),
                            "rms_ps": (params.get("fit") or {}).get("rms"),
                            "rms_fs": ((params.get("fit") or {}).get("rms") or 0.0) * 1e3,
                            "bounds_nm": params.get("wl_bounds"),
                            "offset_ps": offset_ps,
                        }
                    else:
                        raise ValueError(f"Unknown chirp mode: {chirp_mode}")
                    step = {"id": nid, "op": "chirp_correct", "inputs": [ds.node_id], "params": params}
                    created, _ = apply_pipeline_steps(node_map, [step], check=False)
                    out = created[-1]
                    step["verify"] = matrix_fingerprint(out.times, out.wavelengths, out.data)
                    steps.append(step)
                    current_node = nid
                    chirp_nodes.append(out)
                    chirp_diags.append(diag)
                    fit_states.append((ds, out, fs, diag))

            for diag in chirp_diags:
                rms_fs = diag.get("rms_fs") or 0.0
                if rms_fs > float(max_chirp_rms_fs):
                    chirp_gate = _worst_gate(chirp_gate, "red")
                    chirp_reasons.append(f"{diag['node_id']}: chirp RMS {rms_fs:.1f} fs > limit {max_chirp_rms_fs:.1f} fs.")
                elif diag.get("model_kind") == "spline" and rms_fs > 35.0:
                    chirp_gate = _worst_gate(chirp_gate, "red")
                    chirp_reasons.append(f"{diag['node_id']}: spline chirp RMS {rms_fs:.1f} fs > 35 fs.")
                elif diag.get("quality") == "review":
                    chirp_gate = _worst_gate(chirp_gate, "yellow")
                    cov_pct = 100.0 * (diag.get("coverage") or 0.0)
                    chirp_reasons.append(
                        f"{diag['node_id']}: quality=review (coverage={cov_pct:.1f}%, RMS={rms_fs:.1f} fs, model={diag.get('model_kind')})."
                    )

            ref_before, ref_after, ref_fs, ref_diag = fit_states[0]
            snap_chirp = os.path.join(snap_dir, "02_chirp.png")
            _render_chirp_snapshot(snap_chirp, ref_before, ref_after, ref_fs, ref_diag, chirp_gate)
            snapshots["chirp"] = snap_chirp
        except Exception as exc:  # noqa: BLE001
            chirp_gate = "red"
            chirp_reasons.append(str(exc))
    else:
        chirp_nodes = list(bg_nodes)

    gates["chirp"] = chirp_gate
    reasons["chirp"] = chirp_reasons
    result["stages"]["chirp"] = chirp_diags
    if chirp_gate == "red":
        return _finalize(stopped_at="chirp")

    # --- Stage 3: Paired polarization / difference ---
    pol_info = None
    diff_ds = None
    pol_ds = None
    avg_ds = None
    pair_a = chirp_nodes[0]
    pair_b = chirp_nodes[1] if is_pair else None
    pol_gate = "green"
    pol_reasons = []
    if is_pair and eff_mode in ("circular", "linear", "normal"):
        try:
            spec0 = _early_spectrum(chirp_nodes[0], 0.2, 2.0)
            spec1 = _early_spectrum(chirp_nodes[1], 0.2, 2.0)
            peak0 = float(np.nanmin(spec0)) if np.any(np.isfinite(spec0)) else 0.0
            peak1 = float(np.nanmin(spec1)) if np.any(np.isfinite(spec1)) else 0.0
            swapped = False
            if auto_pair_order and abs(peak1) > abs(peak0):
                pair_a, pair_b = chirp_nodes[1], chirp_nodes[0]
                swapped = True
            pair_evidence = {
                "node_a": pair_a.node_id,
                "node_b": pair_b.node_id,
                "swapped": swapped,
                "early_min_mod": {
                    chirp_nodes[0].node_id: peak0 * 1e3,
                    chirp_nodes[1].node_id: peak1 * 1e3,
                },
            }

            pair = diff_op.prepare_pair(pair_a, pair_b, t0_b_ps=0.0)
            t_max = float(np.nanmax(pair["times"]))
            if calibrate_region is not None:
                cal_region = tuple(map(float, calibrate_region))
            else:
                cb = chirp_diags[0].get("bounds_nm") if chirp_diags else None
                w0, w1 = _auto_active_band(pair_a, cb)
                if t_max >= 200.0:
                    t0_c, t1_c = 100.0, t_max
                else:
                    t0_c, t1_c = max(0.4 * t_max, 0.2), t_max
                cal_region = (w0, w1, t0_c, t1_c)

            scale_a = 1.0
            scale_b = float(pol_op.calibrate(pair, cal_region, calibrate_method, scale_a))
            if not np.isfinite(scale_b):
                raise ValueError("Calibrated scale_b is non-finite.")

            # Residual stats inside calibration region
            wl_p = np.asarray(pair["wavelengths"], dtype=float)
            t_p = np.asarray(pair["times"], dtype=float)
            wm_c = (wl_p >= cal_region[0]) & (wl_p <= cal_region[1])
            tm_c = (t_p >= cal_region[2]) & (t_p <= cal_region[3])
            raw_res = (pair["data_a"][np.ix_(wm_c, tm_c)] * scale_a - pair["data_b"][np.ix_(wm_c, tm_c)] * scale_b)
            res_fin = raw_res[np.isfinite(raw_res)]
            neg_m = t_p < -0.1
            diff_pre = (pair["data_a"][np.ix_(wm_c, neg_m)] - pair["data_b"][np.ix_(wm_c, neg_m)]) if np.any(neg_m) else np.empty(0)
            diff_pre_fin = diff_pre[np.isfinite(diff_pre)]
            res_stats = {
                "count": int(res_fin.size),
                "mean_mod": float(np.mean(res_fin) * 1e3) if res_fin.size else None,
                "rms_mod": float(np.sqrt(np.mean(res_fin ** 2)) * 1e3) if res_fin.size else None,
                "pre_zero_diff_rms_mod": float(np.sqrt(np.mean(diff_pre_fin ** 2)) * 1e3) if diff_pre_fin.size else None,
            }

            # Multi-window drift check
            drift_rows = []
            if t_max >= 350.0:
                raw_windows = [(50.0, 300.0), (100.0, 300.0), (100.0, 1000.0), (100.0, t_max), (300.0, t_max)]
            else:
                raw_windows = [(t_max * 0.3, t_max * 0.6), (t_max * 0.6, t_max * 0.95), (max(0.4 * t_max, 0.2), t_max)]
            seen_wins = set()
            cand_windows = []
            for t0_w, t1_w in raw_windows:
                hi_w = min(float(t1_w), t_max)
                lo_w = float(t0_w)
                if hi_w <= lo_w or lo_w >= t_max:
                    continue
                key = (round(lo_w, 4), round(hi_w, 4))
                if key not in seen_wins:
                    seen_wins.add(key)
                    cand_windows.append((lo_w, hi_w))
            for t0_w, t1_w in cand_windows:
                tm_w = (t_p >= t0_w) & (t_p <= min(t1_w, t_max))
                if np.count_nonzero(tm_w) < 2:
                    continue
                a_w = pair["data_a"][np.ix_(wm_c, tm_w)]
                b_w = pair["data_b"][np.ix_(wm_c, tm_w)]
                ok_w = np.isfinite(a_w) & np.isfinite(b_w)
                denom = float(np.sum(b_w[ok_w] ** 2))
                if denom > 0:
                    sb_w = float(np.sum(a_w[ok_w] * b_w[ok_w]) / denom)
                    r_w = a_w[ok_w] - sb_w * b_w[ok_w]
                    drift_rows.append({
                        "window": f"{t0_w:.3g}-{min(t1_w, t_max):.3g} ps",
                        "scale_b": sb_w,
                        "res_rms_mod": float(np.sqrt(np.mean(r_w ** 2)) * 1e3),
                    })

            if not (scale_b_bounds[0] <= scale_b <= scale_b_bounds[1]):
                pol_gate = _worst_gate(pol_gate, "red")
                pol_reasons.append(f"scale_b={scale_b:.4f} outside safe bounds {list(scale_b_bounds)}.")
            elif abs(scale_b - 1.0) > 0.10:
                pol_gate = _worst_gate(pol_gate, "yellow")
                pol_reasons.append(f"scale_b={scale_b:.4f} deviates >10% from 1.0 (possible fluence mismatch).")
            if len(drift_rows) >= 2:
                sbs = [r["scale_b"] for r in drift_rows]
                rel_drift = (max(sbs) - min(sbs)) / max(abs(scale_b), 1e-9)
                if rel_drift > 0.02:
                    pol_gate = _worst_gate(pol_gate, "yellow")
                    pol_reasons.append(f"Late-delay scale_b drift = {100*rel_drift:.2f}% ({min(sbs):.4f}..{max(sbs):.4f}).")

            ratio_out = "anisotropy" if eff_mode == "linear" else "polarization"
            outputs = ["difference"] + ([ratio_out] if eff_mode in ("circular", "linear") else []) + ["average"]
            created_pol = {}
            for out_kind in outputs:
                nid = f"n{seq}"
                seq += 1
                p_params = {
                    "mode": eff_mode,
                    "output": out_kind,
                    "channels": list(pol_op.ROLES[eff_mode]),
                    "scale_a": scale_a,
                    "scale_b": scale_b,
                    "threshold_od": float(threshold_od) if out_kind in pol_op.RATIOS else 0.0,
                    "region": list(cal_region),
                    "calibration": {"method": calibrate_method, "scale_a": scale_a, "scale_b": scale_b},
                }
                step = {"id": nid, "op": "scaled_difference", "inputs": [pair_a.node_id, pair_b.node_id], "params": p_params}
                created, _ = apply_pipeline_steps(node_map, [step], check=False)
                out = created[-1]
                step["verify"] = matrix_fingerprint(out.times, out.wavelengths, out.data)
                steps.append(step)
                current_node = nid
                created_pol[out_kind] = out

            diff_ds = created_pol.get("difference")
            pol_ds = created_pol.get(ratio_out)
            avg_ds = created_pol.get("average")
            pol_info = {
                "mode": eff_mode,
                "pair_evidence": pair_evidence,
                "scale_a": scale_a,
                "scale_b": scale_b,
                "calibrate_method": calibrate_method,
                "calibrate_region": list(cal_region),
                "resampled": bool(pair.get("resampled", False)),
                "residual_stats": res_stats,
                "drift_check": drift_rows,
                "nodes": {k: v.node_id for k, v in created_pol.items()},
            }
            snap_circ = os.path.join(snap_dir, "05_circular_spectra.png")
            _render_circular_spectra_snapshot(snap_circ, pair, scale_a, scale_b, cal_region, diff_ds, pol_gate)
            snapshots["circular_spectra"] = snap_circ
            snap_norm = os.path.join(snap_dir, "06_circular_norm_kinetics.png")
            if _render_circular_norm_kinetics_snapshot(snap_norm, pair, scale_a, scale_b, cal_region):
                snapshots["circular_norm_kinetics"] = snap_norm
        except Exception as exc:  # noqa: BLE001
            pol_gate = "red"
            pol_reasons.append(str(exc))

        gates["polarization"] = pol_gate
        reasons["polarization"] = pol_reasons
        result["stages"]["polarization"] = pol_info
        if pol_gate == "red":
            return _finalize(stopped_at="polarization")

    # --- Overview snapshot: 2D TA colormap + time-sliced spectra for every participating dataset ---
    ch_labels = _distinct_labels([ds.name for ds in datasets])
    node_role = {}
    if pol_info and pol_info.get("pair_evidence"):
        role_names = {
            "circular": ("Co", "Counter"),
            "linear": ("Parallel", "Perpendicular"),
            "normal": ("A", "B"),
        }.get(eff_mode, ("A", "B"))
        pe = pol_info["pair_evidence"]
        node_role[pe["node_a"]] = role_names[0]
        node_role[pe["node_b"]] = role_names[1]
    overview_items = []
    for idx, ds in enumerate(chirp_nodes):
        base_lbl = ch_labels[idx]
        role = node_role.get(ds.node_id)
        label = f"{base_lbl} ({role}, {ds.node_id})" if role else f"{base_lbl} ({ds.node_id})"
        overview_items.append({
            "ds": ds,
            "node_id": ds.node_id,
            "label": label,
            "role": role or "channel",
        })
    if avg_ds is not None:
        overview_items.append({
            "ds": avg_ds,
            "node_id": avg_ds.node_id,
            "label": f"Total TA (avg, {avg_ds.node_id})",
            "role": "average",
        })
    if overview_items:
        ov_wl = None
        if pol_info and pol_info.get("calibrate_region"):
            cr = pol_info["calibrate_region"]
            ov_wl = (cr[0] - 40.0, cr[1] + 40.0)
        elif chirp_diags and chirp_diags[0].get("bounds_nm"):
            cb = chirp_diags[0]["bounds_nm"]
            ov_wl = (cb[0] - 40.0, cb[1] + 40.0)
        snap_ov = os.path.join(snap_dir, "03_ta_overview.png")
        _render_ta_overview_snapshot(snap_ov, overview_items, wl_window=ov_wl)
        snapshots["ta_overview"] = snap_ov
        result["stages"]["ta_overview"] = [
            {"node_id": it["node_id"], "label": it["label"], "role": it["role"]}
            for it in overview_items
        ]

    # --- Analysis: Exciton & Spin Fitting ---
    if fit_exciton or (fit_spin and is_pair and pol_info is not None):
        os.makedirs(fits_dir, exist_ok=True)
        fit_gate = "green"
        fit_reasons = []
        fit_summary = {}

        if fit_exciton:
            exc_ds = avg_ds if avg_ds is not None else chirp_nodes[0]
            exc_band = tuple(map(float, fit_wl)) if fit_wl is not None else _auto_bleach_core_band(exc_ds)
            t_arr = np.asarray(exc_ds.times, dtype=float)
            t_end = float(np.nanmax(t_arr))
            exc_range = tuple(map(float, fit_range)) if fit_range is not None else (min(0.2, t_end * 0.1), t_end)
            exc_segs = _default_segments(exc_range[0], exc_range[1], spin=False)
            exc_models = []
            for comp, bg in [(1, False), (2, False), (3, False), (3, True)]:
                tag = f"{comp}exp{'_offset' if bg else ''}"
                out_csv = os.path.join(fits_dir, f"exc_{tag}.csv")
                try:
                    summ, _ = analysis_runner.run_kinetics_fit(
                        exc_ds, wl_range=exc_band, components=comp,
                        range_ps=list(exc_range), irf=False, background=bg, out_csv=out_csv,
                    )
                    ts, ys, fs, rs = _load_kinetics_csv(out_csv)
                    diag = _compute_residual_diagnostics(ts, ys, fs, rs, summ["n_free"], exc_segs, scale=1e3)
                    entry = {
                        "model": f"{comp}-exp + offset" if bg else f"{comp}-exp",
                        "csv": out_csv,
                        "summary": summ,
                        "diagnostics": diag,
                        "_arrays": (ts, ys * 1e3, fs * 1e3, rs * 1e3),
                    }
                    if summ.get("converged"):
                        items = _kinetics_tau_amp_items(summ)
                        pcts, same_sign = _amplitude_percentages([it["amp"] for it in items])
                        entry["amplitude_pct"] = pcts
                        entry["amplitude_same_sign"] = same_sign
                    exc_models.append(entry)
                except Exception as exc:  # noqa: BLE001
                    exc_models.append({"model": f"{comp}-exp + offset" if bg else f"{comp}-exp", "error": str(exc)})
            converged = [m for m in exc_models if m.get("summary", {}).get("converged")]
            if not converged:
                fit_gate = _worst_gate(fit_gate, "red")
                fit_reasons.append("Exciton fit: no models converged.")
            else:
                best = min(converged, key=lambda m: m["summary"]["bic"])
                if best["summary"].get("warnings"):
                    fit_gate = _worst_gate(fit_gate, "yellow")
                    fit_reasons.append(f"Exciton best ({best['model']}): {'; '.join(best['summary']['warnings'])}")
                if any(p.get("at_bound") for p in best["summary"].get("parameters", [])):
                    fit_gate = _worst_gate(fit_gate, "yellow")
                    fit_reasons.append(f"Exciton best ({best['model']}): parameter at bound.")
                best_items = _kinetics_tau_amp_items(best["summary"])
                best_pcts = best.get("amplitude_pct") or []
                tau_line = _format_tau_pct_items(
                    best_items, best_pcts, bool(best.get("amplitude_same_sign")), include_se=False, sep=" | ",
                )
                av = best["summary"].get("average_lifetimes") or {}
                parts = []
                if av.get("amplitude_weighted_ps") is not None:
                    parts.append(f"⟨τ⟩_amp={av['amplitude_weighted_ps']:.1f} ps")
                    parts.append(f"⟨τ⟩_int={av['intensity_weighted_ps']:.1f} ps")
                parts.append(f"BIC={best['summary']['bic']:.1f}")
                parts.append(f"RMSE={best['diagnostics']['rmse']:.3f} mOD")
                header_note = f"{tau_line}\n{' | '.join(parts)}" if tau_line else " | ".join(parts)
                snap_exc = os.path.join(snap_dir, "04_exciton_fit.png")
                _render_exciton_fit_snapshot(
                    snap_exc,
                    f"Exciton ({exc_ds.node_id}, {exc_band[0]:.1f}–{exc_band[1]:.1f} nm)",
                    best["_arrays"],
                    best["model"],
                    header_note,
                )
                snapshots["exciton_fit"] = snap_exc
            for m in exc_models:
                m.pop("_arrays", None)
            fit_summary["exciton"] = {
                "node_id": exc_ds.node_id,
                "wl_range": list(exc_band),
                "range_ps": list(exc_range),
                "models": exc_models,
            }

        if fit_spin and is_pair and pol_info is not None:
            s_band = tuple(map(float, spin_wl)) if spin_wl is not None else _auto_bleach_core_band(pair_a)
            t_arr = np.asarray(pair_a.times, dtype=float)
            t_end = float(np.nanmax(t_arr))
            s_win = tuple(map(float, spin_window)) if spin_window is not None else (0.2, min(100.0, t_end))
            neg_t = t_arr[np.isfinite(t_arr) & (t_arr < -0.05)]
            if neg_t.size >= 3:
                baseline = (float(max(neg_t.min(), -1.0)), float(neg_t.max()))
            else:
                baseline = (float(np.nanmin(t_arr)), float(min(-1e-4, np.nanmax(t_arr[t_arr < 0.0]))))
            s_segs = _default_segments(s_win[0], s_win[1], spin=True)
            spin_panels = []
            spin_models = []
            for comp, off in [(1, False), (2, False), (2, True)]:
                tag = f"{comp}exp{'_offset' if off else ''}"
                out_csv = os.path.join(fits_dir, f"spin_{tag}.csv")
                try:
                    res = analysis_runner.run_spin_fit(
                        pair_a, pair_b,
                        mode=eff_mode, scale_a=pol_info["scale_a"], scale_b=pol_info["scale_b"],
                        wavelength_range=list(s_band), baseline=list(baseline), fit_window=list(s_win),
                        components=comp, offset=off, out_csv=out_csv,
                    )
                    ts, ys, fs, rs = _load_spin_csv(out_csv)
                    k = len(res["fit"]["taus"]) + len(res["fit"]["amplitudes"]) + (1 if off else 0)
                    diag = _compute_residual_diagnostics(ts, ys, fs, rs, k, s_segs, scale=1.0)
                    pcts, same_sign = _amplitude_percentages(res["fit"].get("amplitudes") or [])
                    spin_models.append({
                        "model": f"{comp}-exp + offset" if off else f"{comp}-exp",
                        "csv": out_csv,
                        "summary": res,
                        "diagnostics": diag,
                        "amplitude_pct": pcts,
                        "amplitude_same_sign": same_sign,
                        "_arrays": (ts, ys, fs, rs),
                    })
                except Exception as exc:  # noqa: BLE001
                    spin_models.append({"model": f"{comp}-exp + offset" if off else f"{comp}-exp", "error": str(exc)})
            converged_s = [m for m in spin_models if m.get("diagnostics")]
            if not converged_s:
                fit_gate = _worst_gate(fit_gate, "red")
                fit_reasons.append("Spin fit (P): no models converged.")
            else:
                best_s = min(converged_s, key=lambda m: m["diagnostics"]["bic"])
                taus = best_s["summary"]["fit"]["taus"]
                errs = best_s["summary"]["fit"]["errors"]
                amps = best_s["summary"]["fit"]["amplitudes"]
                s_items = [
                    {"index": i + 1, "name": f"tau{i + 1}", "value": tv, "stderr": ev, "amp": av}
                    for i, (tv, ev, av) in enumerate(zip(taus, errs, amps))
                ]
                tau_txt = _format_tau_pct_items(
                    s_items,
                    best_s.get("amplitude_pct") or [],
                    bool(best_s.get("amplitude_same_sign")),
                    include_se=True,
                    sep=", ",
                )
                spin_panels.append({
                    "title": f"Spin P(t) ({s_band[0]:.1f}–{s_band[1]:.1f} nm)",
                    "ylabel": pol_info.get("ratio_label") or "P(t)",
                    "model_label": best_s["model"],
                    "note": f"{tau_txt}\nBIC={best_s['diagnostics']['bic']:.1f} | RMSE={best_s['diagnostics']['rmse']:.4f}",
                    "arrays": best_s["_arrays"],
                })
            for m in spin_models:
                m.pop("_arrays", None)

            diff_models = []
            if diff_ds is not None:
                for comp, bg in [(1, False), (2, False), (2, True)]:
                    tag = f"{comp}exp{'_offset' if bg else ''}"
                    out_csv = os.path.join(fits_dir, f"diff_{tag}.csv")
                    try:
                        summ, _ = analysis_runner.run_kinetics_fit(
                            diff_ds, wl_range=s_band, components=comp,
                            range_ps=list(s_win), irf=False, background=bg, out_csv=out_csv,
                        )
                        ts, ys, fs, rs = _load_kinetics_csv(out_csv)
                        diag = _compute_residual_diagnostics(ts, ys, fs, rs, summ["n_free"], s_segs, scale=1e3)
                        entry = {
                            "model": f"{comp}-exp + offset" if bg else f"{comp}-exp",
                            "csv": out_csv,
                            "summary": summ,
                            "diagnostics": diag,
                            "_arrays": (ts, ys * 1e3, fs * 1e3, rs * 1e3),
                        }
                        if summ.get("converged"):
                            items = _kinetics_tau_amp_items(summ)
                            pcts, same_sign = _amplitude_percentages([it["amp"] for it in items])
                            entry["amplitude_pct"] = pcts
                            entry["amplitude_same_sign"] = same_sign
                        diff_models.append(entry)
                    except Exception as exc:  # noqa: BLE001
                        diff_models.append({"model": f"{comp}-exp + offset" if bg else f"{comp}-exp", "error": str(exc)})
                conv_d = [m for m in diff_models if m.get("summary", {}).get("converged")]
                if conv_d:
                    best_d = min(conv_d, key=lambda m: m["summary"]["bic"])
                    d_items = _kinetics_tau_amp_items(best_d["summary"])
                    d_txt = _format_tau_pct_items(
                        d_items,
                        best_d.get("amplitude_pct") or [],
                        bool(best_d.get("amplitude_same_sign")),
                        include_se=True,
                        sep=", ",
                    )
                    spin_panels.append({
                        "title": f"Circular Diff Δ(t) ({s_band[0]:.1f}–{s_band[1]:.1f} nm)",
                        "ylabel": "ΔA (mOD)",
                        "model_label": best_d["model"],
                        "note": f"{d_txt}\nBIC={best_d['summary']['bic']:.1f} | RMSE={best_d['diagnostics']['rmse']:.3f} mOD",
                        "arrays": best_d["_arrays"],
                    })
                for m in diff_models:
                    m.pop("_arrays", None)

            if spin_panels:
                snap_spin = os.path.join(snap_dir, "07_spin_fit.png")
                _render_spin_fit_snapshot(snap_spin, spin_panels, fit_gate)
                snapshots["spin_fit"] = snap_spin

            fit_summary["spin"] = {
                "wl_range": list(s_band),
                "baseline": list(baseline),
                "window_ps": list(s_win),
                "ratio_models": spin_models,
                "difference_models": diff_models,
            }

        gates["fits"] = fit_gate
        reasons["fits"] = fit_reasons
        result["stages"]["fits"] = fit_summary
        if fit_gate == "red":
            return _finalize(stopped_at="fits")

    result["stem"] = eff_stem
    return _finalize(stopped_at=None)
