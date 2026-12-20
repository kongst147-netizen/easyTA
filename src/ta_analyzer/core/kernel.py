# -*- coding: utf-8 -*-
"""纯计算内核（P3：IO 助手已移入 io/sources.py）。

来源：v1 main.py:769-1156 + 1197-1590 + 1713-1750 + 1813-1821 原样迁出。
包含：算子常量、命名/描述工具、网格与重采样、平滑、chirp 校正、fingerprint、
输入文件保护。不含 GUI 框架 / matplotlib / 文件读写。
"""
import hashlib
import os
import warnings

import numpy as np

# --------------------------------------------------------------------------- #
# 纯计算内核：GUI、流水线重放与批处理共用（不依赖 GUI 框架）
# --------------------------------------------------------------------------- #
PIPELINE_OP_LABELS = {
    "average": "Average CSVs",
    "sum": "Sum CSVs",
    "subtract": "Subtract CSVs",
    "scaled_difference": "Scaled Difference",
    "background_subtract": "Background Subtraction",
    "t0_shift": "Time-Zero Shift",
    "chirp_correct": "Chirp Correction (T0)",
    "smooth": "Smoothing",
    "crop": "Crop Wavelength / Time",
    "select_kinetics": "Select Kinetics",
    "select_spectrum": "Select Spectrum",
    "normalize_kinetics": "Normalize Kinetics",
    "normalize_spectrum": "Normalize Spectrum",
}
# Steps that only describe what the user looked at / how the plots were scaled.
# They are logged for reproducibility but never change the stored matrices.
VIEW_OPS = ("select_kinetics", "select_spectrum",
            "normalize_kinetics", "normalize_spectrum")
PIPELINE_OP_SUFFIX = {
    "average": "_avg",
    "sum": "_sum",
    "subtract": "_diff",
    "scaled_difference": "_scaled_diff",
    "background_subtract": "_bgsub",
    "t0_shift": "_t0corrected",
    "chirp_correct": "_chirpcorr",
    "smooth": "_smooth",
    "crop": "_crop",
}
BACKGROUND_MODES = ("first_n", "time_window", "dataset")
BACKGROUND_ESTIMATORS = ("mean", "median", "trimmed_3sigma")
# Operations that combine several source files into one dataset.
COMBINE_OPS = ("average", "sum", "subtract")
COMBINE_MODES = {"average": "average", "sum": "sum", "subtract": "difference"}
# How several same-grid files are combined, and how a mismatched time axis may
# be repaired before combining.
COMBINE_METHOD_LABELS = {
    "average": "Average (nan-mean of the selected files)",
    "sum": "Sum (signals added point by point)",
    "subtract": "Difference (first file minus the sum of the others)",
}
RESAMPLE_MODES = ("off", "linear")
# Smoothing along either axis. The window is measured in samples.
SMOOTH_AXES = ("time", "wavelength")
SMOOTH_AXIS_LABELS = {
    "time": "Time (kinetics)",
    "wavelength": "Wavelength (spectra)",
}
SMOOTH_METHODS = ("adjacent", "fft", "savgol")
SMOOTH_METHOD_LABELS = {
    "adjacent": "Moving Average",
    "fft": "FFT Low-Pass",
    "savgol": "Savitzky–Golay",
}
SMOOTH_DEFAULT_WINDOW = 5
SMOOTH_MIN_WINDOW = 3
SMOOTH_DEFAULT_POLYORDER = 2
SMOOTH_AXIS_SHORT = {"time": "T", "wavelength": "WL"}
SMOOTH_METHOD_SHORT = {"adjacent": "avg", "fft": "fft", "savgol": "sg"}


def _odd_window(window):
    """Validate "points of window" as an odd integer >= SMOOTH_MIN_WINDOW.

    A centred moving average needs one middle sample, so an even request is
    rounded up to the next odd number instead of being rejected.
    """
    if window is None or isinstance(window, bool):
        raise ValueError("Points of window must be a number.")
    try:
        value = int(round(float(window)))
    except (TypeError, ValueError, OverflowError):
        raise ValueError("Points of window must be a number.")
    if value < SMOOTH_MIN_WINDOW:
        raise ValueError("Points of window must be at least %d."
                         % SMOOTH_MIN_WINDOW)
    return value + 1 if value % 2 == 0 else value


def normalized_smooth_window(window, default=SMOOTH_DEFAULT_WINDOW):
    """Lenient :func:`_odd_window` used for naming and previews (never raises)."""
    try:
        return _odd_window(window)
    except ValueError:
        return _odd_window(default)


def effective_smooth_window(window, samples, method):
    """Clip a validated window to the axis, keeping local windows odd."""
    if method != "fft" and samples > 0 and samples % 2 == 0:
        samples -= 1
    return min(window, samples)


def _savgol_polyorder(value, window):
    try:
        order = float(value)
    except (TypeError, ValueError, OverflowError):
        order = float("nan")
    # Leave at least one degree of freedom for smoothing.
    max_order = window - 2
    if (isinstance(value, (bool, np.bool_)) or not order.is_integer()
            or not 0 <= order <= max_order):
        raise ValueError("Polynomial order must be an integer from 0 to %d "
                         "for a %d-point window." % (max_order, window))
    return int(order)


def median_spacing(values):
    """Typical spacing between neighbouring samples of an axis (NaN-safe)."""
    values = np.asarray(values, dtype=float)
    if values.size < 2:
        return float("nan")
    steps = np.abs(np.diff(values))
    steps = steps[np.isfinite(steps) & (steps > 0)]
    if steps.size == 0:
        return float("nan")
    return float(np.median(steps))


def smooth_op_suffix(params):
    """Recorded suffix of one smoothing step, e.g. '_smoothT_avg5'."""
    params = params if isinstance(params, dict) else {}
    axis = params.get("axis") if params.get("axis") in SMOOTH_AXES else "time"
    method = (params.get("method") if params.get("method") in SMOOTH_METHODS
              else "adjacent")
    window = normalized_smooth_window(params.get("window"))
    suffix = "_smooth%s_%s%d" % (SMOOTH_AXIS_SHORT[axis],
                                 SMOOTH_METHOD_SHORT[method], window)
    if method == "savgol":
        order = format_param_number(params.get("polyorder", SMOOTH_DEFAULT_POLYORDER))
        suffix += "_p" + order
    return suffix


def pipeline_op_suffix(op, params=None):
    """Recorded suffix of one operation; smoothing encodes its own settings."""
    if op == "smooth":
        return smooth_op_suffix(params)
    return PIPELINE_OP_SUFFIX.get(op, "")


def describe_smooth_step(params):
    """One-line description of a smoothing step (pipeline panel and CLI)."""
    params = params if isinstance(params, dict) else {}
    axis = params.get("axis") if params.get("axis") in SMOOTH_AXES else "time"
    method = (params.get("method") if params.get("method") in SMOOTH_METHODS
              else "adjacent")
    label = {"adjacent": "adjacent averaging", "fft": "FFT low-pass",
             "savgol": "Savitzky–Golay (order %s)" % format_param_number(
                 params.get("polyorder", SMOOTH_DEFAULT_POLYORDER))}[method]
    return "%s axis, %s, %d-point window" % (
        "time" if axis == "time" else "wavelength",
        label, normalized_smooth_window(params.get("window")))


# 记录用的规范值 <-> 界面下拉框文字
CHIRP_OUTPUT_MODES = ("common", "high_order", "per_wavelength")
CHIRP_MODE_LABELS = {
    "common": "Common time axis",
    "high_order": "High-order common (-2 to +10 ps, 60 points)",
    "per_wavelength": "Per-wavelength time columns",
}
CHIRP_MODE_BY_LABEL = {label: mode for mode, label in CHIRP_MODE_LABELS.items()}
CHIRP_METHOD_LABELS = {
    "auto": "Auto Chirp",
    "half_peak": "Half-Peak Fit",
    "noise_jump": "Noise-Jump Fit",
    "manual": "Manual Fit",
}
CHIRP_OUTPUT_MODE_SHORT = {
    "common": "common t",
    "high_order": "high-order t",
    "per_wavelength": "per-wavelength t",
}
CHIRP_HIGH_ORDER_DEFAULTS = {"start": -2.0, "stop": 10.0, "extra_points": 60}
# The instrument exports nominally identical scans with slightly different time
# axes (measured: up to ~0.003 ps apart), so datasets count as sharing one grid
# when their time axes agree within this many picoseconds.  The wavelength axis
# still has to match exactly.  Averaged output keeps the FIRST file's axes.
TIME_AXIS_TOLERANCE_PS = 1e-2


def format_param_number(value):
    """Format one recorded numeric parameter compactly."""
    if value is None:
        return "-"
    try:
        return "%g" % float(value)
    except (TypeError, ValueError):
        return str(value)


def sample_curve_at(x, y, coordinate):
    """Value of a curve at an exact coordinate, or None when it is undefined.

    Interpolates linearly between the two bracketing samples so that a
    coordinate between samples is honoured exactly.  Returns None when the
    coordinate lies outside the measured span or inside a gap, so callers can
    refuse instead of scaling by an unrelated point.
    """
    if coordinate is None:
        return None
    x = np.asarray(x, dtype=float).ravel()
    y = np.asarray(y, dtype=float).ravel()
    if x.size != y.size or not x.size:
        return None
    finite = np.isfinite(x)
    if not finite.any():
        return None
    xs = x[finite]
    ys = y[finite]
    order = np.argsort(xs)
    xs = xs[order]
    ys = ys[order]
    coordinate = float(coordinate)
    if not np.isfinite(coordinate) or coordinate < xs[0] or coordinate > xs[-1]:
        return None
    slot = int(np.searchsorted(xs, coordinate, side="left"))
    if slot < xs.size and xs[slot] == coordinate:
        # Exact sample: use it as recorded, never a neighbour or an average.
        value = float(ys[slot])
        return value if np.isfinite(value) else None
    if slot <= 0 or slot >= xs.size:
        return None
    x0, x1 = float(xs[slot - 1]), float(xs[slot])
    y0, y1 = float(ys[slot - 1]), float(ys[slot])
    if not (np.isfinite(y0) and np.isfinite(y1)) or x1 == x0:
        # A missing sample brackets the coordinate: do not invent a value.
        return None
    weight = (coordinate - x0) / (x1 - x0)
    return y0 + weight * (y1 - y0)


def describe_chirp_detect(params):
    """Describe the detector settings that produced a chirp fit.

    Examples: 'Peak sigma=9' for the half-peak detector, or
    'Jump sigma=10, Start sigma=5, Points=3' for the noise-jump detector, or
    '3 picked point(s)' when the fit came from manual points.
    """
    params = params if isinstance(params, dict) else {}
    detect = params.get("detect") if isinstance(params.get("detect"), dict) else {}
    fit = params.get("fit") if isinstance(params.get("fit"), dict) else {}
    parts = []
    if detect.get("peak_sigma") is not None:
        parts.append("Peak \u03c3=%s" % format_param_number(detect.get("peak_sigma")))
    if detect.get("jump_sigma") is not None:
        parts.append("Jump \u03c3=%s" % format_param_number(detect.get("jump_sigma")))
    if detect.get("start_sigma") is not None:
        parts.append("Start \u03c3=%s" % format_param_number(detect.get("start_sigma")))
    if detect.get("run") is not None:
        parts.append("Points=%s" % format_param_number(detect.get("run")))
    points = fit.get("manual_points")
    if points:
        parts.append("%d picked point(s)" % len(points))
    if not parts and params.get("method") == "manual":
        parts.append("picked points")
    return ", ".join(parts)


def describe_chirp_step(params):
    """One-line summary of everything recorded for a chirp correction."""
    params = params if isinstance(params, dict) else {}
    fit = params.get("fit") if isinstance(params.get("fit"), dict) else {}
    method = CHIRP_METHOD_LABELS.get(params.get("method"), params.get("method"))
    detect = describe_chirp_detect(params)
    pieces = []
    if method and detect:
        pieces.append("%s (%s)" % (method, detect))
    elif method:
        pieces.append(str(method))
    elif detect:
        pieces.append(detect)
    if fit.get("model"):
        pieces.append("model=%s" % fit["model"]["kind"])
    elif any(fit.get(key) is not None for key in ("a", "b", "c")):
        pieces.append("a=%s b=%s c=%s" % (format_param_number(fit.get("a")),
                                          format_param_number(fit.get("b")),
                                          format_param_number(fit.get("c"))))
    if "offset_ps" in fit:
        pieces.append("offset=%+.5g ps" % fit["offset_ps"])
    if fit.get("rms") is not None:
        pieces.append("RMS=%s ps" % format_param_number(fit.get("rms")))
    mode = CHIRP_OUTPUT_MODE_SHORT.get(params.get("output_mode"),
                                       params.get("output_mode"))
    if mode:
        pieces.append(mode)
    if params.get("heatmap_mode"):
        pieces.append("heatmap=%s" % params.get("heatmap_mode"))
    bounds = params.get("wl_bounds")
    if bounds:
        pieces.append("bounds=%s..%s nm" % (format_param_number(bounds[0]),
                                            format_param_number(bounds[1])))
    if params.get("output_mode") == "high_order":
        pieces.append("%s..%s ps + %s pts" % (
            format_param_number(params.get("start")),
            format_param_number(params.get("stop")),
            format_param_number(params.get("extra_points"))))
    return " | ".join(str(piece) for piece in pieces if piece)


SELECTION_SOURCE_LABELS = {
    "retained": "retained",
    "typed": "entered by hand",
    "exported": "exported",
    "averaged": "range average",
}


def _selection_source_suffix(params):
    """How the wavelength/time was picked, for the log view."""
    source = params.get("source")
    if not source:
        return ""
    return "  (%s)" % SELECTION_SOURCE_LABELS.get(source, source)


def pipeline_step_summary(step):
    """One-line description of a recorded step (used by the panel and the CLI)."""
    step = step if isinstance(step, dict) else {}
    op = step.get("op")
    params = step.get("params") if isinstance(step.get("params"), dict) else {}
    if op in COMBINE_OPS:
        tolerance = params.get("time_tolerance")
        return "%s %d file(s), axes from the first%s%s" % (
            COMBINE_MODES[op], len(step.get("inputs") or []),
            "" if tolerance is None else ", time tol %s ps" % format_param_number(tolerance),
            ", resample=linear" if params.get("resample") == "linear" else "")
    if op == "scaled_difference":
        shift = params.get("t0_b_ps", 0.)
        analysis = params.get("trace_analysis") or {}
        fit = analysis.get("fit") or {}
        if analysis.get("scope") == "shared" and analysis.get("rows"):
            fit = analysis["rows"][0].get("fit") or {}
        detail = " · ΔT0(B) %s ps" % format_param_number(shift) if shift else ""
        if fit.get("taus"):
            detail += " · τ %s ps" % ", ".join(map(format_param_number, fit["taus"]))
        elif "tau" in fit:
            detail += " · τ %s ps" % format_param_number(fit["tau"])
        if analysis.get("scope"):
            detail += " · %s (%d λ)" % (analysis["scope"], len(analysis.get("rows", [])))
        if (shift or params.get("output", "difference") != "difference"
                or params.get("mode", "normal") != "normal"):
            return "%s · %s · A × %s, B × %s%s" % (
                params.get("mode", "normal"), params.get("output", "difference"),
                format_param_number(params.get("scale_a", 1.0)),
                format_param_number(params.get("scale_b", 1.0)),
                detail)
        return "A × %s − B × %s on A's grid" % (
            format_param_number(params.get("scale_a", 1.0)),
            format_param_number(params.get("scale_b", 1.0)))
    if op == "background_subtract":
        mode = str(params.get("mode") or "first_n").strip().lower()
        if mode == "dataset":
            return "subtract a background file (interpolated to the data time axis)"
        estimator = str(params.get("estimator") or "mean").strip().lower()
        if mode == "time_window":
            est_short = {
                "mean": "mean",
                "median": "median",
                "trimmed_3sigma": "3\u03c3 clipped",
            }.get(estimator, estimator)
            t_min = params.get("t_min")
            t_max = params.get("t_max")
            if t_min is not None and t_min != "":
                return "bg: %s \u2264 t \u2264 %s ps (%s)" % (
                    format_param_number(t_min),
                    format_param_number(t_max),
                    est_short,
                )
            return "bg: t \u2264 %s ps (%s)" % (
                format_param_number(t_max),
                est_short,
            )
        if estimator == "mean":
            return "subtract mean of first %s spectra" % format_param_number(
                params.get("n_first"))
        est_phrase = {
            "median": "median",
            "trimmed_3sigma": "3\u03c3-clipped mean",
        }.get(estimator, estimator)
        return "subtract %s of first %s spectra" % (
            est_phrase, format_param_number(params.get("n_first")))
    if op == "smooth":
        return describe_smooth_step(params)
    if op == "crop":
        parts = []
        wl_lo, wl_hi = params.get("wl_min"), params.get("wl_max")
        if wl_lo is not None or wl_hi is not None:
            parts.append("λ %s–%s nm" % (
                format_param_number(wl_lo), format_param_number(wl_hi)))
        t_lo, t_hi = params.get("t_min"), params.get("t_max")
        if t_lo is not None or t_hi is not None:
            parts.append("t %s–%s ps" % (
                format_param_number(t_lo), format_param_number(t_hi)))
        if not parts and params.get("auto_edge_noise"):
            parts.append("auto edge noise (×%s)" % format_param_number(
                params.get("noise_ratio", 4.0)))
        return "crop " + (", ".join(parts) if parts else "full range")
    if op == "t0_shift":
        return "new t0 = %s ps" % format_param_number(params.get("t0"))
    if op == "chirp_correct":
        return describe_chirp_step(params)
    if op == "select_kinetics":
        if params.get("wavelength_min") is not None:
            text = "kinetics averaged over %s-%s nm" % (
                format_param_number(params.get("wavelength_min")),
                format_param_number(params.get("wavelength_max")))
        elif params.get("wavelength") is not None:
            text = "kinetics at %s nm" % format_param_number(params.get("wavelength"))
        else:
            text = "kinetics curve %s" % (params.get("curve") or "?")
        return text + _selection_source_suffix(params)
    if op == "select_spectrum":
        if params.get("time_min") is not None:
            text = "spectrum averaged over %s-%s ps" % (
                format_param_number(params.get("time_min")),
                format_param_number(params.get("time_max")))
            return text + _selection_source_suffix(params)
        ptime = params.get("time")
        if ptime is None:
            return ("spectrum curve %s" % (params.get("curve") or "?")
                    + _selection_source_suffix(params))
        kinetics = params.get("kinetics_time")
        text = "spectrum at %s ps" % format_param_number(ptime)
        if (kinetics is not None and abs(float(kinetics) - float(ptime)) > 1e-9):
            text += " (kinetics axis %s ps)" % format_param_number(kinetics)
        return text + _selection_source_suffix(params)
    if op in ("normalize_kinetics", "normalize_spectrum"):
        mode = params.get("mode")
        if mode in (None, "none"):
            return "normalization cleared"
        count = len(params.get("targets") or params.get("factors") or {})
        scope = params.get("scope")
        sign_mode = params.get("sign_mode")
        if mode == "max" or mode == "peak_full":
            text = "normalized to peak (full range)"
        elif mode == "peak_range":
            text = "normalized to peak in %s" % (
                params.get("reference_label") or "range")
        elif mode == "window":
            text = "normalized to mean in %s" % (
                params.get("reference_label") or "window")
        else:
            text = "divided by the value at %s" % (
                params.get("reference_label")
                or format_param_number(params.get("coordinate")))
        extras = []
        if sign_mode == "flip_positive":
            extras.append("flip to +1")
        if scope == "selected":
            extras.append("%d selected" % count if count else "selected")
        elif count > 1:
            extras.append("%d curves" % count)
        if extras:
            text += " (%s)" % ", ".join(extras)
        return text
    return ""


def pipeline_suffix_chain(steps):
    """Suffix chain of recorded operations, e.g. '_avg_bgsub_chirpcorr'.

    A suffix that is already the tail of the chain is not repeated, so two
    chirp corrections in a row still give '_chirpcorr'.
    """
    chain = ""
    for step in steps or []:
        if not isinstance(step, dict):
            continue
        suffix = pipeline_op_suffix(step.get("op"), step.get("params"))
        if suffix and chain.endswith(suffix):
            continue
        chain += suffix
    return chain


def append_name_suffix(name, suffix):
    """Append an operation suffix to a dataset name without duplicating it."""
    base, ext = os.path.splitext(str(name))
    if base.endswith(suffix):
        return str(name)
    return "%s%s%s" % (base, suffix, ext)


def json_safe(value):
    """Convert numpy scalars / arrays into plain JSON-compatible values."""
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    if isinstance(value, np.ndarray):
        return json_safe(value.tolist())
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (np.integer, int)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        number = float(value)
        return number if np.isfinite(number) else None
    if value is None or isinstance(value, str):
        return value
    return str(value)



def check_grid(item, reference, ref_t, ref_wl,
               time_tolerance=TIME_AXIS_TOLERANCE_PS):
    """Describe how one dataset fails to share the reference dataset's grid.

    Returns None when the two are compatible: same wavelength axis and a time
    axis within time_tolerance picoseconds.  Otherwise returns a dict with the
    keys kind (wavelength / time / non-numeric), message and deviation (where
    that makes sense).  Only a time mismatch can be repaired by linear
    interpolation; the other kinds cannot.
    """
    name = os.path.basename(getattr(item, "name", "") or "?")
    ref_name = os.path.basename(getattr(reference, "name", "") or "?")
    times = np.asarray(item.times, dtype=float).ravel()
    wavelengths = np.asarray(item.wavelengths, dtype=float).ravel()
    data = np.asarray(item.data, dtype=float)

    ref_valid = np.isfinite(ref_wl)
    valid = np.isfinite(wavelengths)
    if wavelengths.size != ref_wl.size or data.shape[0] != ref_wl.size:
        return {"kind": "wavelength", "deviation": None,
                "message": "%s has %d wavelengths, but %s has %d."
                           % (name, wavelengths.size, ref_name, ref_wl.size)}
    if not np.array_equal(valid, ref_valid):
        return {"kind": "non-numeric", "deviation": None,
                "message": "%s has non-numeric wavelength entries that %s does not "
                           "have." % (name, ref_name)}
    if not np.array_equal(wavelengths[ref_valid], ref_wl[ref_valid]):
        differing = int(np.count_nonzero(wavelengths[ref_valid] != ref_wl[ref_valid]))
        worst = float(np.max(np.abs(wavelengths[ref_valid] - ref_wl[ref_valid])))
        return {"kind": "wavelength", "deviation": worst,
                "message": "%s has a different wavelength axis than %s (%d of %d "
                           "points differ, largest change %.6g nm)."
                           % (name, ref_name, differing, int(ref_valid.sum()), worst)}

    ref_time_valid = np.isfinite(ref_t)
    if data.shape[1] != ref_t.size or times.size != ref_t.size:
        shared = int(min(times.size, ref_t.size))
        deviation = 0.0
        if shared:
            pair_valid = ref_time_valid[:shared] & np.isfinite(times[:shared])
            if pair_valid.any():
                deviation = float(np.max(np.abs(times[:shared][pair_valid]
                                                - ref_t[:shared][pair_valid])))
        return {"kind": "time", "deviation": deviation,
                "message": "%s has %d time points, but %s has %d (largest change "
                           "over the shared part %.6g ps)."
                           % (name, times.size, ref_name, ref_t.size, deviation)}
    if not np.array_equal(np.isfinite(times), ref_time_valid):
        return {"kind": "non-numeric", "deviation": None,
                "message": "%s has non-numeric time entries that %s does not have."
                           % (name, ref_name)}
    deviation = 0.0
    if ref_time_valid.any():
        deviation = float(np.max(np.abs(times[ref_time_valid] - ref_t[ref_time_valid])))
    if deviation > time_tolerance:
        return {"kind": "time", "deviation": deviation,
                "message": "%s has a different time axis than %s (largest change "
                           "%.6g ps, tolerance %.6g ps)."
                           % (name, ref_name, deviation, time_tolerance)}
    return None


def resample_matrix_onto_times(times, data, ref_times):
    """Linearly interpolate every wavelength row onto the reference time axis.

    Only samples that exist are used: values outside the original time span stay
    NaN, and an interval whose bracketing samples are missing also stays NaN, so
    no signal is invented across a gap.  The reference axis is never
    extrapolated.
    """
    times = np.asarray(times, dtype=float).ravel()
    data = np.asarray(data, dtype=float)
    ref_times = np.asarray(ref_times, dtype=float).ravel()
    output = np.full((data.shape[0], ref_times.size), np.nan, dtype=float)

    known = np.isfinite(times)
    if int(np.count_nonzero(known)) < 2:
        return output
    order = np.argsort(times[known])
    x = times[known][order]
    # np.interp needs a strictly increasing axis; keep the first sample of any
    # duplicated time stamp.
    keep = np.concatenate(([True], np.diff(x) > 0))
    x = x[keep]
    if x.size < 2:
        return output
    rows = data[:, known][:, order][:, keep]
    for row in range(rows.shape[0]):
        output[row, :] = np.interp(ref_times, x, rows[row, :],
                                   left=np.nan, right=np.nan)
    return output


def combine_dataset_matrices(items, mode="average",
                             time_tolerance=TIME_AXIS_TOLERANCE_PS,
                             resample="off"):
    """Combine same-grid datasets point by point (axes from the first file).

    mode is average, sum or difference (first file minus the sum of the
    others).  A file whose time axis misses the tolerance is linearly
    interpolated onto the first file's time axis when resample is linear;
    otherwise the mismatch is raised as an error.  NaN entries are skipped
    while combining, and a position that is NaN in every file stays NaN.
    """
    if len(items) < 2:
        raise ValueError("Select at least two CSV files to combine.")
    if mode not in ("average", "sum", "difference"):
        raise ValueError("Unknown combination mode: %s" % mode)
    reference = items[0]
    ref_t = np.asarray(reference.times, dtype=float).ravel()
    ref_wl = np.asarray(reference.wavelengths, dtype=float).ravel()
    ref_name = os.path.basename(getattr(reference, "name", "") or "?")
    use_resample = str(resample or "off").lower() == "linear"

    matrices = []
    resampled = []
    for item in items:
        grid = check_grid(item, reference, ref_t, ref_wl, time_tolerance)
        if grid is None:
            matrices.append(np.asarray(item.data, dtype=float))
            continue
        if grid["kind"] == "time" and use_resample:
            matrices.append(resample_matrix_onto_times(item.times, item.data, ref_t))
            resampled.append(os.path.basename(getattr(item, "name", "") or "?"))
            continue
        hint = ("All files must share one grid (time axis within %.6g ps, identical "
                "wavelength axis). The result keeps the axes of %s."
                % (time_tolerance, ref_name))
        if grid["kind"] == "time" and not use_resample:
            hint += (" Enable linear interpolation of the time axis to combine files "
                     "whose time axes differ by more than that.")
        raise ValueError("Data format mismatch: %s\n%s" % (grid["message"], hint))

    stack = np.stack(matrices, axis=0)
    valid = np.isfinite(stack)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        if mode == "average":
            combined = np.nanmean(stack, axis=0)
        elif mode == "sum":
            combined = np.nansum(stack, axis=0)
        else:
            combined = stack[0] - np.nansum(stack[1:], axis=0)
    combined = np.array(combined, dtype=float, copy=True)
    # Positions that are missing in every file stay missing.
    combined[~valid.any(axis=0)] = np.nan
    # Coordinates intentionally come only from the first file.
    return ref_t.copy(), ref_wl.copy(), combined, resampled


def average_dataset_matrices(items, time_tolerance=TIME_AXIS_TOLERANCE_PS):
    """Average signal matrices while preserving the first file's axes."""
    times, wavelengths, data, _resampled = combine_dataset_matrices(
        items, "average", time_tolerance)
    return times, wavelengths, data


def background_subtract_matrix(data, n_first):
    """Subtract the mean of the first n_first spectra from every row."""
    data = np.asarray(data, dtype=float)
    n = int(n_first)
    if n <= 0 or n > data.shape[1]:
        raise ValueError("Background points must be between 1 and %d." % data.shape[1])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        background = np.nanmean(data[:, :n], axis=1)
    return data - background[:, None]


def _parse_finite_float(value, label):
    if value is None or isinstance(value, (bool, np.bool_)):
        raise ValueError("%s must be a finite number." % label)
    try:
        num = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("%s must be a finite number." % label)
    if not np.isfinite(num):
        raise ValueError("%s must be a finite number." % label)
    return num


def select_background_columns(times, mode="first_n", n_first=None, t_min=None, t_max=None):
    """Select column indices used to estimate the background spectrum."""
    times = np.asarray(times, dtype=float).ravel()
    if times.size == 0:
        raise ValueError("Dataset has no time points.")
    norm_mode = "first_n" if mode is None else str(mode).strip().lower()
    if norm_mode == "first_n":
        if n_first is None or isinstance(n_first, (bool, np.bool_)):
            raise ValueError("Background points must be between 1 and %d." % times.size)
        try:
            n_float = float(n_first)
        except (TypeError, ValueError, OverflowError):
            raise ValueError("Background points must be between 1 and %d." % times.size)
        if not np.isfinite(n_float) or not n_float.is_integer():
            raise ValueError("Background points must be an integer between 1 and %d." % times.size)
        n = int(n_float)
        if n <= 0 or n > times.size:
            raise ValueError("Background points must be between 1 and %d." % times.size)
        return np.arange(n, dtype=int)
    if norm_mode == "time_window":
        tmax = _parse_finite_float(t_max, "Time window upper bound t_max")
        finite_t = np.isfinite(times)
        if t_min is not None and t_min != "":
            tmin = _parse_finite_float(t_min, "Time window lower bound t_min")
            if tmin > tmax:
                raise ValueError("Time window lower bound t_min must be <= t_max.")
            mask = finite_t & (times >= tmin) & (times <= tmax)
            window_desc = "[%s, %s] ps" % (format_param_number(tmin), format_param_number(tmax))
        else:
            mask = finite_t & (times <= tmax)
            window_desc = "t <= %s ps" % format_param_number(tmax)
        cols = np.flatnonzero(mask).astype(int)
        if cols.size == 0:
            raise ValueError(
                "No frames found in background time window %s." % window_desc)
        return cols
    raise ValueError("Unsupported background column selection mode: %s" % mode)


def _slice_background_columns(data, cols):
    """Return a view slice for contiguous ascending columns (preserving legacy layout)."""
    if cols.size > 0:
        start = int(cols[0])
        stop = start + int(cols.size)
        if stop <= data.shape[1] and np.array_equal(cols, np.arange(start, stop, dtype=int)):
            return data[:, start:stop]
    return data[:, cols]


def estimate_background_spectrum(data, col_indices, estimator="mean"):
    """Estimate a 1-D background spectrum and optional 3-sigma outlier mask."""
    data = np.asarray(data, dtype=float)
    if data.ndim != 2 or data.shape[0] == 0 or data.shape[1] == 0:
        raise ValueError("Background estimation needs a non-empty 2D data matrix.")
    cols = np.asarray(col_indices, dtype=int).ravel()
    if cols.size == 0:
        raise ValueError("At least one background frame must be selected.")
    if np.any(cols < 0) or np.any(cols >= data.shape[1]):
        raise ValueError("Background column index out of bounds.")
    norm_est = "mean" if estimator is None else str(estimator).strip().lower()
    if norm_est not in BACKGROUND_ESTIMATORS:
        raise ValueError("Unknown background estimator: %s" % estimator)

    sub = _slice_background_columns(data, cols)
    n_wl, k = sub.shape
    outlier_mask = np.zeros((n_wl, k), dtype=bool)
    fallback_to_median = False
    effective_estimator = norm_est

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        if norm_est == "mean":
            background = np.nanmean(sub, axis=1)
        elif norm_est == "median":
            finite_sub = np.where(np.isfinite(sub), sub, np.nan)
            background = np.nanmedian(finite_sub, axis=1)
        else:
            finite = np.isfinite(sub)
            finite_sub = np.where(finite, sub, np.nan)
            if k < 5:
                fallback_to_median = True
                effective_estimator = "median"
                background = np.nanmedian(finite_sub, axis=1)
            else:
                finite_count = np.sum(finite, axis=1)
                m = np.nanmedian(finite_sub, axis=1)
                abs_dev = np.abs(finite_sub - m[:, None])
                sigma = 1.4826 * np.nanmedian(abs_dev, axis=1)

                enough = finite_count >= 5
                pos_sigma = enough & np.isfinite(sigma) & (sigma > 0.0)
                zero_sigma = enough & (~pos_sigma) & np.isfinite(m)
                thresh = np.zeros(n_wl, dtype=float)
                thresh[pos_sigma] = 3.0 * sigma[pos_sigma]
                if np.any(zero_sigma):
                    thresh[zero_sigma] = 1e-12 * np.maximum(1.0, np.abs(m[zero_sigma]))

                candidate_outliers = finite & enough[:, None] & (abs_dev > thresh[:, None])
                inliers = finite & (~candidate_outliers)
                all_dropped = enough & (~np.any(inliers, axis=1))
                if np.any(all_dropped):
                    candidate_outliers[all_dropped, :] = False
                    inliers[all_dropped, :] = finite[all_dropped, :]

                outlier_mask = candidate_outliers
                inlier_mean = np.nanmean(np.where(inliers, finite_sub, np.nan), axis=1)
                background = np.where(enough, inlier_mean, m)

    return {
        "background": np.asarray(background, dtype=float),
        "outlier_mask": np.asarray(outlier_mask, dtype=bool),
        "outlier_count": int(np.count_nonzero(outlier_mask)),
        "effective_estimator": effective_estimator,
        "fallback_to_median": bool(fallback_to_median),
    }


def compute_background_preview(times, wavelengths, data, mode="first_n",
                               n_first=None, t_min=None, t_max=None,
                               estimator="mean"):
    """Compute selected spectra, extracted background, residuals, and summary stats."""
    times_arr = np.asarray(times, dtype=float).ravel()
    wl_arr = np.asarray(wavelengths, dtype=float).ravel()
    data_arr = np.asarray(data, dtype=float)
    if data_arr.ndim != 2 or data_arr.shape[1] != times_arr.size:
        raise ValueError("Data shape %s does not match time axis length %d."
                         % (data_arr.shape, times_arr.size))
    if wl_arr.size and data_arr.shape[0] != wl_arr.size:
        raise ValueError("Data shape %s does not match wavelength axis length %d."
                         % (data_arr.shape, wl_arr.size))
    norm_mode = "first_n" if mode is None else str(mode).strip().lower()
    norm_est = "mean" if estimator is None else str(estimator).strip().lower()
    col_indices = select_background_columns(
        times_arr, mode=norm_mode, n_first=n_first, t_min=t_min, t_max=t_max)
    est = estimate_background_spectrum(data_arr, col_indices, estimator=norm_est)

    selected_spectra = _slice_background_columns(data_arr, col_indices)
    selected_times = times_arr[col_indices]
    background = est["background"]
    residuals = selected_spectra - background[:, None]

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        finite_raw = selected_spectra[np.isfinite(selected_spectra)]
        finite_res = residuals[np.isfinite(residuals)]
        raw_mean = float(np.mean(finite_raw)) if finite_raw.size else float("nan")
        residual_mean = float(np.mean(finite_res)) if finite_res.size else float("nan")
        residual_rms = float(np.sqrt(np.mean(finite_res ** 2))) if finite_res.size else float("nan")

    finite_t = selected_times[np.isfinite(selected_times)]
    t_span = ((float(np.min(finite_t)), float(np.max(finite_t)))
              if finite_t.size else (float("nan"), float("nan")))

    return {
        "mode": norm_mode,
        "estimator": norm_est,
        "effective_estimator": est["effective_estimator"],
        "fallback_to_median": est["fallback_to_median"],
        "col_indices": col_indices,
        "selected_times": selected_times,
        "selected_spectra": selected_spectra,
        "wavelengths": wl_arr,
        "background": background,
        "residuals": residuals,
        "outlier_mask": est["outlier_mask"],
        "outlier_count": est["outlier_count"],
        "raw_mean": raw_mean,
        "residual_mean": residual_mean,
        "residual_rms": residual_rms,
        "t_span": t_span,
        "n_frames": int(col_indices.size),
    }


def background_subtract_robust(times, data, mode="first_n", n_first=None,
                               t_min=None, t_max=None, estimator="mean"):
    """Subtract a background spectrum using first_n/time_window and mean/median/trimmed_3sigma."""
    norm_mode = "first_n" if mode is None else str(mode).strip().lower()
    norm_est = "mean" if estimator is None else str(estimator).strip().lower()
    if norm_mode == "first_n" and norm_est == "mean":
        return background_subtract_matrix(data, n_first)
    times_arr = np.asarray(times, dtype=float).ravel()
    data_arr = np.asarray(data, dtype=float)
    if data_arr.ndim != 2 or data_arr.shape[1] != times_arr.size:
        raise ValueError("Data shape %s does not match time axis length %d."
                         % (data_arr.shape, times_arr.size))
    col_indices = select_background_columns(
        times_arr, mode=norm_mode, n_first=n_first, t_min=t_min, t_max=t_max)
    est = estimate_background_spectrum(data_arr, col_indices, estimator=norm_est)
    return data_arr - est["background"][:, None]


def moving_average_nan(series, window):
    """NaN-aware centred moving average along the last axis.

    The output keeps the input length: the window shrinks symmetrically at both
    ends so no sample is dropped, and a point that is NaN on input stays NaN on
    output - smoothing never invents a value where the measurement is missing.
    """
    values = np.asarray(series, dtype=float)
    window = _odd_window(window)
    n = values.shape[-1] if values.ndim else 0
    if n == 0:
        return values.copy()
    # A centred window needs an odd span that still fits inside the axis.
    window = effective_smooth_window(window, n, "adjacent")
    if values.ndim == 0 or window <= 1:
        return values.copy()
    half = window // 2
    valid = np.isfinite(values)
    filled = np.where(valid, values, 0.0)
    zero = np.zeros(values.shape[:-1] + (1,), dtype=float)
    total = np.concatenate([zero, np.cumsum(filled, axis=-1)], axis=-1)
    count = np.concatenate([zero, np.cumsum(valid.astype(float), axis=-1)], axis=-1)
    index = np.arange(n)
    lo = np.clip(index - half, 0, n)
    hi = np.clip(index + half + 1, 0, n)
    # Sum of the (clipped) window around every sample, divided by how many of
    # those samples actually carry data.
    sums = total[..., hi] - total[..., lo]
    counts = count[..., hi] - count[..., lo]
    with np.errstate(invalid="ignore", divide="ignore"):
        smoothed = sums / counts
    smoothed[counts <= 0] = np.nan
    smoothed[~valid] = np.nan
    return smoothed


def fft_lowpass_nan(series, window, delta):
    """Low-pass filter along the last axis in the frequency domain.

    ``window`` is the "points of window" that sets the cutoff: half gain (-6 dB)
    sits at one full cycle per ``window`` samples, i.e. f_cut = 1/(window*delta)
    for a sample spacing ``delta``.  The gain is 1 below f_cut/2 and rolls off
    with a raised cosine to 0 at 3*f_cut/2, which avoids the ringing of a
    brick-wall cutoff.  Gaps (NaN) are linearly interpolated for the transform
    and restored afterwards, so the NaN layout of the input is preserved.
    """
    values = np.asarray(series, dtype=float)
    window = _odd_window(window)
    n = values.shape[-1] if values.ndim else 0
    delta = float(delta)
    if values.ndim < 1 or n < 3 or not np.isfinite(delta) or delta <= 0:
        return values.copy()
    window = effective_smooth_window(window, n, "fft")
    cut = 1.0 / (float(window) * delta)
    freqs = np.fft.rfftfreq(n, d=delta)
    gain = np.ones_like(freqs)
    ramp = (freqs > cut / 2.0) & (freqs < 1.5 * cut)
    if np.any(ramp):
        gain[ramp] = 0.5 * (1.0 + np.cos(np.pi * (freqs[ramp] - cut / 2.0) / cut))
    gain[freqs >= 1.5 * cut] = 0.0

    flat = values.reshape(-1, n)
    out = np.empty_like(flat)
    index = np.arange(n)
    for row in range(flat.shape[0]):
        y = flat[row]
        valid = np.isfinite(y)
        if valid.sum() < 3:
            out[row] = np.nan
            continue
        filled = y if valid.all() else np.interp(index, index[valid], y[valid])
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", category=RuntimeWarning)
            mean = float(np.mean(filled))
        spectrum = np.fft.rfft(filled - mean)
        smoothed = np.fft.irfft(spectrum * gain, n=n) + mean
        smoothed[~valid] = np.nan
        out[row] = smoothed
    return out.reshape(values.shape)


def _savgol_nan(series, grid, window, polyorder):
    """Fit local polynomials at measured coordinates, with one-sided windows at the ends."""
    if grid.shape != (series.shape[1],):
        raise ValueError("Smoothing coordinates must match the data axis.")
    finite = np.isfinite(series)
    result = np.where(finite, series, np.nan)
    target = np.zeros(polyorder + 1)
    target[0] = 1.0
    for index, coordinate in enumerate(grid):
        if not np.isfinite(coordinate):
            continue
        start = min(max(index - window // 2, 0), grid.size - window)
        section = slice(start, start + window)
        offsets = grid[section] - coordinate
        valid = finite[:, section] & np.isfinite(offsets)
        # With at most order + 1 samples a fit cannot smooth a measured point.
        rows = np.flatnonzero(finite[:, index] & (valid.sum(axis=1) > target.size))
        if not rows.size:
            continue
        masks = valid[rows]
        if masks.all():
            masks, groups = masks[:1], np.zeros(rows.size, dtype=int)
        else:
            masks, groups = np.unique(masks, axis=0, return_inverse=True)
        # Curves with the same valid samples share the weights for this fit.
        for group, mask in enumerate(masks):
            local_x = offsets[mask]
            local_x = local_x / (np.max(np.abs(local_x)) or 1.0)
            design = np.vander(local_x, N=target.size, increasing=True)
            weights, _, rank, _ = np.linalg.lstsq(design.T, target, rcond=None)
            if rank == target.size:
                group_rows = rows[groups == group]
                samples = series[:, section][np.ix_(group_rows, mask)]
                result[group_rows, index] = np.sum(samples * weights, axis=1)
    return result


def smooth_matrix(times, wavelengths, data, axis="time", method="adjacent",
                  window=SMOOTH_DEFAULT_WINDOW, polyorder=SMOOTH_DEFAULT_POLYORDER):
    """Smooth a TA matrix along the time axis or along the wavelength axis.

    ``axis="time"`` smooths every wavelength row (kinetics), while
    ``axis="wavelength"`` smooths every time column (spectra).  The grid never
    changes: the result has the same shape and the same NaN layout as the input.
    """
    matrix = np.asarray(data, dtype=float)
    if matrix.ndim != 2 or matrix.size == 0:
        raise ValueError("Smoothing needs a 2D data matrix.")
    if axis not in SMOOTH_AXES:
        raise ValueError("Unknown smoothing axis: %r" % (axis,))
    if method not in SMOOTH_METHODS:
        raise ValueError("Unknown smoothing method: %r" % (method,))
    window = _odd_window(window)
    if axis == "wavelength":
        series = matrix.T
        values = np.asarray(wavelengths, dtype=float)
    else:
        series = matrix
        values = np.asarray(times, dtype=float)
    if series.shape[-1] < 3:
        raise ValueError("The %s axis needs at least 3 points to smooth."
                         % ("wavelength" if axis == "wavelength" else "time"))
    if method == "fft":
        smoothed = fft_lowpass_nan(series, window, median_spacing(values))
    elif method == "savgol":
        effective = effective_smooth_window(window, series.shape[-1], method)
        order = _savgol_polyorder(polyorder, effective)
        smoothed = _savgol_nan(series, values, effective, order)
    else:
        smoothed = moving_average_nan(series, window)
    return smoothed.T if axis == "wavelength" else smoothed


def smooth_curve(x, y, axis="time", method="adjacent",
                 window=SMOOTH_DEFAULT_WINDOW, polyorder=SMOOTH_DEFAULT_POLYORDER):
    """Smooth one 1-D curve with the same kernel the pipeline step uses.

    ``x`` is the coordinate the curve is sampled on (time or wavelength), so a
    preview computed here matches the matrix result of the recorded step.
    """
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    if axis == "wavelength":
        return smooth_matrix([0.0], x, y[:, None], axis="wavelength",
                             method=method, window=window, polyorder=polyorder)[:, 0]
    return smooth_matrix(x, [0.0], y[None, :], axis="time",
                         method=method, window=window, polyorder=polyorder)[0, :]


def shifted_time_axis(times, t0):
    """Return the time axis with t0 as the new zero."""
    return np.asarray(times, dtype=float) - float(t0)


def chirp_t0_curve(wavelengths, a, b, c, wl_bounds=None, *, model=None):
    """Evaluate a recorded model, retaining monotone clipping only for legacy fits."""
    if model is not None:
        from .auto_chirp import evaluate
        return evaluate(wavelengths, model, wl_bounds)
    wl = np.asarray(wavelengths, dtype=float)
    eval_wl = wl
    if wl_bounds is not None:
        lo, hi = sorted((float(wl_bounds[0]), float(wl_bounds[1])))
        # Do not extrapolate the inverse-power polynomial beyond the
        # wavelengths that supplied valid onset points.
        eval_wl = np.clip(wl, lo, hi)
    t0 = a + b * eval_wl ** -2 + c * eval_wl ** -4
    # 保留绝对时间的正负号：负 t0 需要把信号向后移动才能对齐至 0。
    # 仅保证随波长单调递增，消除拟合外推带来的 U 型。
    order = np.argsort(wl)
    t0_mono = np.maximum.accumulate(t0[order])
    out = np.empty_like(t0)
    out[order] = t0_mono
    return out


def cubic_interpolate_1d(x, y, x_new):
    """Cubic Lagrange interpolation with a safe linear fallback."""
    x = np.asarray(x, dtype=float).ravel()
    y = np.asarray(y, dtype=float).ravel()
    q = np.asarray(x_new, dtype=float).ravel()
    out = np.full(q.shape, np.nan, dtype=float)
    valid = np.isfinite(x) & np.isfinite(y)
    if valid.sum() < 2:
        return out.reshape(np.asarray(x_new).shape)
    xv, first = np.unique(x[valid], return_index=True)
    yv = y[valid][first]
    if xv.size < 4:
        out = np.interp(q, xv, yv, left=np.nan, right=np.nan)
        return out.reshape(np.asarray(x_new).shape)
    inside = np.isfinite(q) & (q >= xv[0]) & (q <= xv[-1])
    if not np.any(inside):
        return out.reshape(np.asarray(x_new).shape)
    qi = q[inside]
    pos = np.searchsorted(xv, qi, side="left")
    center = np.clip(pos, 1, xv.size - 3)
    indices = center[:, None] + np.array([-1, 0, 1, 2], dtype=int)[None, :]
    xp = xv[indices]
    yp = yv[indices]
    weights = np.ones_like(xp, dtype=float)
    for j in range(4):
        for k in range(4):
            if j != k:
                weights[:, j] *= (qi - xp[:, k]) / (xp[:, j] - xp[:, k])
    out[inside] = np.sum(weights * yp, axis=1)
    return out.reshape(np.asarray(x_new).shape)


def chirp_dense_time_axis(times, start=-2.0, stop=10.0, extra_points=60):
    """Add a uniform -2 to +10 ps grid to the shared time axis."""
    base = np.asarray(times, dtype=float).ravel()
    base = np.unique(base[np.isfinite(base)])
    if base.size == 0:
        return np.linspace(float(start), float(stop), int(extra_points))
    extra = np.linspace(float(start), float(stop), int(extra_points))
    return np.unique(np.concatenate((base, extra)))


def chirp_correct_common(wavelengths, times, data, a, b, c, wl_bounds=None, *, t0=None):
    """按绝对 t0 平移每个波长，并将其信号起点对齐到 0 ps。"""
    times = np.asarray(times, dtype=float).ravel()
    data = np.asarray(data, dtype=float)
    if t0 is None:
        t0 = chirp_t0_curve(wavelengths, a, b, c, wl_bounds)
    if np.any(np.diff(times) < 0):
        order = np.argsort(times)
        times, data = times[order], data[:, order]
        restore = np.argsort(order)
    else:
        restore = slice(None)
    nwl, nt = data.shape
    corrected = np.full((nwl, nt), np.nan, dtype=float)
    for i in range(nwl):
        tau = t0[i]
        # corrected(t) = original(t + tau)，即把长波信号提前
        corrected[i, :] = np.interp(times + tau, times, data[i, :],
                                    left=np.nan, right=np.nan)
    return corrected[:, restore]


def chirp_correct_high_order(wavelengths, times, data, a, b, c, start=-2.0,
                             stop=10.0, extra_points=60, wl_bounds=None, *, t0=None):
    """Correct all wavelengths on a denser common axis using cubic interpolation."""
    wavelengths = np.asarray(wavelengths, dtype=float).ravel()
    times = np.asarray(times, dtype=float).ravel()
    data = np.asarray(data, dtype=float)
    output_times = chirp_dense_time_axis(times, start=start, stop=stop,
                                         extra_points=extra_points)
    if t0 is None:
        t0 = chirp_t0_curve(wavelengths, a, b, c, wl_bounds)
    corrected = np.full((data.shape[0], output_times.size), np.nan, dtype=float)
    for i, tau in enumerate(t0):
        corrected[i, :] = cubic_interpolate_1d(times, data[i, :], output_times + tau)
    return output_times, corrected



def matrix_fingerprint(times, wavelengths, data):
    """Cheap comparable fingerprint of one pipeline step's output matrix."""
    arr = np.asarray(data, dtype=float)
    finite = arr[np.isfinite(arr)]

    def stat(value):
        value = float(value)
        return value if np.isfinite(value) else None

    return {
        "n_wl": int(np.asarray(wavelengths).size),
        "n_t": int(np.asarray(times).size),
        "min": stat(finite.min()) if finite.size else None,
        "max": stat(finite.max()) if finite.size else None,
        "mean": stat(finite.mean()) if finite.size else None,
        "std": stat(finite.std()) if finite.size else None,
        "sha256": hashlib.sha256(np.ascontiguousarray(arr).tobytes()).hexdigest()[:16],
    }


def fingerprint_status(recorded, current):
    """Compare a recorded fingerprint with a freshly replayed one."""
    if not isinstance(recorded, dict):
        return "no-record"
    if (recorded.get("n_wl") != current.get("n_wl")
            or recorded.get("n_t") != current.get("n_t")):
        return "shape-differs"
    for key in ("min", "max", "mean", "std"):
        left, right = recorded.get(key), current.get(key)
        if left is None or right is None:
            if left is not right:
                return "differs"
            continue
        if not np.isclose(float(left), float(right), rtol=1e-9, atol=1e-12):
            return "differs"
    return "exact" if recorded.get("sha256") == current.get("sha256") else "close"



def ensure_not_source_file(target, source_paths):
    """Refuse to write over a file that the current run reads as input."""
    target = os.path.abspath(target)
    for path in source_paths:
        if path and os.path.abspath(path) == target:
            raise ValueError("refusing to overwrite the input file %s; "
                             "choose another output folder" % os.path.basename(target))
