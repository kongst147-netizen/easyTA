# -*- coding: utf-8 -*-
"""Origin COM 导出的可进程隔离实现（v3.3.9）。

**为什么独立成模块**：`OriginExt._OriginExt.pyd` 在 Origin 忙/异常时可能
访问违例（0xC0000005），Python 无法捕获，进程会被 Windows 直接终止。v3.3.9
起 GUI 只把导出的数据快照交给 `origin_helper` 子进程，由本模块在子进程里执行
COM；子进程崩溃/挂起不再影响主窗口（见 docs/origin-isolation-plan.md）。

本模块**不 import Qt 与 originpro**（originpro 只在函数内惰性 import），因此
GUI 进程 import 它是安全的；数值/列结构/重试语义与 v3.1.1/v3.1.2 逐行一致。

对外入口：
* :func:export —— payload -> result dict（ok/error/type/hresult/... 与 v3.1.2 同）；
* :func:run_with_retry / wait_until_ready / ensure_application / write_columns ——
  供 `QtApp._origin_*` 薄封装与 `tools/check_ui_qt_origin.py` 使用；
* :func:append_log / default_log_path —— 导出诊断日志；
* :func:suppress_crash_dialogs —— helper 子进程里屏蔽 COM 崩溃的 WER 弹窗。
"""
import os
import tempfile
import threading
import time
import traceback
from datetime import datetime

import numpy as np

# COM 瞬时错误（Origin 忙/未就绪）：可重试
TRANSIENT_HRESULTS = (0x80010001,   # RPC_E_CALL_REJECTED
                      0x8001010A,   # RPC_E_SERVERCALL_RETRYLATER
                      0x8001010D)   # RPC_E_CANTCALLOUT_ININPUTSYNCCALL
RETRY_DELAYS = (0.5, 1.0, 2.0, 5.0, 10.0)
MAX_ATTEMPTS = 6
# Origin 冷启动（首次导出）实测可达 ~34 s；helper 进程隔离后 ensure 只跑一次，
# 因此就绪窗口放宽到 60 s，避免慢启动机器一次超时即失败（helper 总超时 180 s）。
READY_TIMEOUT = 60.0
READY_INTERVAL = 0.5
LOG_FILENAME = "TA_Data_Viewer_origin_export.log"

# Windows 进程错误模式：抑制 COM 崩溃时的 WER/系统错误对话框
_SEM_FAILCRITICALERRORS = 0x0001
_SEM_NOGPFAULTERRORBOX = 0x0002


class OriginNotReadyError(RuntimeError):
    """Origin 未就绪/无法创建工作表（可重试；不暴露 AttributeError）。"""


def suppress_crash_dialogs():
    """helper 子进程启动即调用：COM 崩溃时不要弹 Windows 错误对话框。"""
    if os.name != "nt":
        return False
    try:
        import ctypes
        ctypes.windll.kernel32.SetErrorMode(
            _SEM_FAILCRITICALERRORS | _SEM_NOGPFAULTERRORBOX)
        return True
    except Exception:       # noqa: BLE001 - 屏蔽失败不影响导出
        return False


def default_log_path():
    """Origin 导出诊断日志：prefs 目录（用户可访问），否则 %TEMP%。"""
    base = None
    try:
        from ..io.prefs import prefs_path
        candidate = os.path.dirname(prefs_path())
        if candidate:
            base = candidate
    except Exception:       # noqa: BLE001 - 日志路径绝不能影响导出
        base = None
    if not base:
        base = tempfile.gettempdir()
    return os.path.join(base, LOG_FILENAME)


def append_log(text, preferred=None):
    """Append one diagnostic line; fall back to %TEMP% when prefs is read-only.

    Returns the path actually written, or None when every candidate failed.
    """
    preferred = preferred or default_log_path()
    fallback = os.path.join(tempfile.gettempdir(), LOG_FILENAME)
    candidates = [preferred]
    if os.path.normcase(preferred) != os.path.normcase(fallback):
        candidates.append(fallback)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for path in candidates:
        try:
            directory = os.path.dirname(os.path.abspath(path))
            if directory:
                os.makedirs(directory, exist_ok=True)
            with open(path, "a", encoding="utf-8") as handle:
                handle.write("[%s] %s\n" % (stamp, str(text).rstrip()))
            return path
        except Exception:       # noqa: BLE001 - 继续尝试下一个位置
            continue
    return None


class _Logger:
    """把日志行写到 preferred 路径（失败回退 %TEMP%）并记录实际路径。"""

    def __init__(self, preferred=None):
        self.preferred = preferred or default_log_path()
        self.actual = None

    def __call__(self, text):
        path = append_log(text, self.preferred)
        if path:
            self.actual = path
        return path

    def path(self):
        return self.actual or self.preferred


def error_details(exc):
    """Exception -> {message,type,hresult,hresult_int}（pywintypes.com_error 带 hresult）。"""
    hresult = getattr(exc, "hresult", None)
    args = getattr(exc, "args", ()) or ()
    if hresult is None:
        for arg in args:
            if isinstance(arg, int):
                hresult = arg
                break
    message = str(exc) or (str(args[0]) if args else type(exc).__name__)
    # pywintypes.com_error 的 str() 是整段 tuple；取第二项人可读文案
    if (len(args) >= 2 and isinstance(args[1], str) and args[1]
            and not isinstance(exc, OriginNotReadyError)):
        message = args[1]
    hresult_int = hresult if isinstance(hresult, int) else None
    return {"message": message,
            "type": type(exc).__name__,
            "hresult": ("0x%08X" % (hresult_int & 0xFFFFFFFF))
            if hresult_int is not None else None,
            "hresult_int": hresult_int}


def is_transient(exc):
    """True for COM busy/rejected + Origin-not-ready errors worth retrying."""
    if isinstance(exc, OriginNotReadyError):
        return True
    details = error_details(exc)
    hresult = details.get("hresult_int")
    if hresult is not None:
        code = hresult & 0xFFFFFFFF
        if code in TRANSIENT_HRESULTS:
            return True
        if code in (0x80010108, 0x800706BA):  # disconnected / server unavailable
            return False
    text = (details.get("message") or "").lower()
    markers = ("call was rejected by callee",
               "rpc_e_call_rejected",
               "rpc_e_servercall_retrylater",
               "server busy",
               "application is busy",
               "the message filter indicated",
               "call was rejected")
    return any(marker in text for marker in markers)


def probe_ready(op):
    """One non-invasive readiness probe: org_ver() + get_show().

    Never creates a worksheet (a probe book would pollute the user's
    Origin project).  COM rejected / version 0 / NaN -> not ready.
    """
    try:
        version_getter = getattr(op, "org_ver", None)
        version = (version_getter() if callable(version_getter)
                   else version_getter)
        if isinstance(version, (int, float)):
            if not (version == version and version > 0):
                return False
        elif version in (None, "", 0):
            return False
        show = getattr(op, "get_show", None)
        if callable(show):
            show()
        return True
    except Exception:       # noqa: BLE001 - 任何 COM 错误都视为“未就绪”
        return False


def wait_until_ready(op, write_log=None, timeout=None, interval=None,
                     probe=None):
    """Poll Origin readiness after launch; COM rejected counts as not ready."""
    log = write_log or (lambda _text: None)
    timeout = READY_TIMEOUT if timeout is None else float(timeout)
    interval = READY_INTERVAL if interval is None else float(interval)
    probe = probe or probe_ready
    started = time.monotonic()
    polls = 0
    last_log = 0.0
    while True:
        polls += 1
        if probe(op):
            elapsed = time.monotonic() - started
            log("Origin ready after %.1fs (%d probe(s))" % (elapsed, polls))
            return {"polls": polls, "waited_s": round(elapsed, 2)}
        elapsed = time.monotonic() - started
        if elapsed >= timeout:
            log("Origin did not become ready within %.1fs (%d probes)"
                % (timeout, polls))
            raise OriginNotReadyError(
                "Origin did not become ready within %.0f s (%d probes). "
                "请等待 Origin 启动完成、关闭其模态窗口后重试。"
                % (timeout, polls))
        if elapsed - last_log >= 5.0:
            log("still waiting for Origin ... %.1fs/%.0fs"
                % (elapsed, timeout))
            last_log = elapsed
        time.sleep(interval)


def run_with_retry(action, write_log=None, label="Origin export",
                   max_attempts=None):
    """Run one COM sequence; transient busy errors get retries.

    Backoff 0.5 / 1.0 / 2.0 / 5.0 / 10.0 s (total attempts = 6 by default).
    Non-transient errors and the final attempt raise to the caller for
    logging + dialog.  The failing exception gets `origin_attempts` so the
    caller can report the real attempt count.
    """
    log = write_log or (lambda _text: None)
    attempts = 0
    last_error = None
    max_attempts = MAX_ATTEMPTS if max_attempts is None else int(max_attempts)
    for attempt in range(1, max_attempts + 1):
        attempts = attempt
        try:
            return action(), attempts
        except Exception as exc:        # noqa: BLE001
            last_error = exc
            details = error_details(exc)
            log("%s attempt %d/%d failed: %s %s (%s)"
                % (label, attempt, max_attempts, details["type"],
                   details["hresult"], details["message"]))
            if is_transient(exc) and attempt < max_attempts:
                delay = RETRY_DELAYS[
                    min(attempt - 1, len(RETRY_DELAYS) - 1)]
                log("%s transient/not-ready -> retry in %.1fs"
                    % (label, delay))
                time.sleep(delay)
                continue
            try:
                exc.origin_attempts = attempts
            except Exception:       # noqa: BLE001 - 某些异常不可写属性
                pass
            raise
    try:
        last_error.origin_attempts = attempts
    except Exception:           # noqa: BLE001
        pass
    raise last_error


def ensure_application(op, write_log=None):
    """First export: attach if possible, then force lazy launch + show.

    OriginExt.Application() is lazy; touching any COM attribute starts
    Origin (and waits for it) - do that explicitly before writing sheets so
    a slow first launch does not surface as a write failure.

    只调用一次：v3.3.9 起重试循环不再重复本函数，避免每次重试都新起一个
    Origin 实例（用户 2026-10-19 现场：6 次重试留下 5 个 Origin64.exe）。
    """
    log = write_log or (lambda _text: None)
    warnings_made = []
    if getattr(op, "oext", False) and callable(getattr(op, "attach", None)):
        try:
            op.attach()
        except Exception as exc:    # noqa: BLE001 - attach 失败仍可新启实例
            details = error_details(exc)
            message = ("attach() failed: %s %s (%s)" % (
                details["type"], details["hresult"], details["message"]))
            warnings_made.append(message)
            log("warning: " + message)
    if callable(getattr(op, "set_show", None)):
        try:
            op.set_show(True)       # 触发 OriginExt.Application() 启动
        except Exception as exc:    # noqa: BLE001 - 未就绪交给下面的轮询
            log("warning: set_show failed while starting Origin: %s" % exc)
    # 关键：Origin 启动/恢复响应需要时间；new_sheet 在未就绪时会返回
    # None（v3.1.1 的 AttributeError 根因）。先轮询到 org_ver 可用再写表；
    # COM rejected 一律视为未就绪继续等，超时才报可重试错误。
    wait_until_ready(op, log)
    return warnings_made


def is_page_creation_error(exc):
    """True if exc means 'cannot create an Origin window/worksheet' (v3.3.11)."""
    if isinstance(exc, OriginNotReadyError):
        return True
    text = str(exc) if exc is not None else ""
    return ("CreatePage" in text) or ("new_sheet returned None" in text)


def start_dedicated_application(op, write_log=None):
    """Detach from the attached Origin and start a dedicated automation instance.

    v3.3.11 fallback：用户现场（破解/repack 的 Origin）中出现 `attach` 到的既有
    Origin 实例 `org_ver()` 可应答、但 `CreatePage/new_sheet` 恒失败的异常状态；
    而 originpro 惰性 `OriginExt.Application()` 启动的**专用实例**可以正常建表。
    因此 detach（只释放 COM 引用，不关闭用户的 Origin）后触发 Application() 启动
    并等待就绪，再重写工作表；数据会出现在新的 Origin 窗口里，helper 退出后实例
    保持运行（与用户手动打开 Origin 等价）。
    """
    log = write_log or (lambda _text: None)
    log("fallback: detach from attached Origin and start a dedicated instance")
    detach(log)
    try:
        if callable(getattr(op, "set_show", None)):
            op.set_show(True)       # 触发惰性 OriginExt.Application()（专用实例）
    except Exception as exc:        # noqa: BLE001 - 未就绪交给下面的轮询
        log("warning: set_show failed while starting dedicated Origin: %s" % exc)
    info = wait_until_ready(op, log)
    log("fallback: dedicated Origin instance ready (%s)" % (info,))
    return info


def unique_labels(labels):
    """Make readable, non-empty, unique Origin column long names (v1 同)."""
    used = set()
    result = []
    for raw in labels:
        base = str(raw).strip() or "Signal"
        label = base
        suffix = 2
        while label in used:
            label = "%s (%d)" % (base, suffix)
            suffix += 1
        used.add(label)
        result.append(label)
    return result


def _new_worksheet(op, title):
    worksheet = op.new_sheet("w", title)
    if worksheet is None:
        # originpro 在 Origin 未完全就绪/有模态窗口时会返回 None 而不是抛
        # 异常（用户 v3.1.1 的 AttributeError 根因）。转成可重试错误。
        raise OriginNotReadyError(
            "Origin is not ready / could not create a worksheet "
            "(new_sheet returned None). 请等待 Origin 启动完成/关闭其模态"
            "窗口后重试。")
    return worksheet


def _fill_worksheet(worksheet, arrays, labels, units, axes, write_log=None):
    for index, array in enumerate(arrays):
        values = array.tolist()
        run_with_retry(lambda: worksheet.from_list(index, values), write_log,
                       label="Origin write column %d" % (index + 1))

    def set_metadata():
        worksheet.set_labels(unique_labels(labels), "L")
        worksheet.set_labels(list(units), "U")
        worksheet.cols_axis("".join(axes))
        worksheet.header_rows("lu")

    run_with_retry(set_metadata, write_log, label="Origin worksheet metadata")


def write_columns(op, title, columns, labels, units, axes):
    """Write variable-length columns to one Origin worksheet (v1 同)."""
    arrays = [np.asarray(col, dtype=float).ravel() for col in columns or ()]
    if not any(arr.size for arr in arrays):
        return None
    worksheet = _new_worksheet(op, title)
    _fill_worksheet(worksheet, arrays, labels, units, axes)
    return worksheet


def detach(write_log=None):
    """Release the COM application reference (只释放引用，不关闭 Origin)。"""
    log = write_log or (lambda _text: None)
    try:
        import originpro as op
    except Exception:       # noqa: BLE001 - 不可用环境无需 detach
        return False
    detach_fn = getattr(op, "detach", None)
    if not callable(detach_fn):
        return False
    try:
        detach_fn()
        return True
    except Exception as exc:        # noqa: BLE001
        log("warning: Origin detach failed: %s" % exc)
        return False


def _safe_float_list(arr):
    values = np.asarray(arr, dtype=float).ravel()
    return [float(v) for v in values]


def _format_tau(val):
    try:
        num = float(val)
    except (TypeError, ValueError):
        return "--"
    return f"{num:.4g}" if np.isfinite(num) else "--"


def build_kinetics_fit_payload(record):
    """Build zero-COM multi-column Origin payload dict for single-curve fit."""
    if not isinstance(record, dict):
        return None
    source = record.get("source") or {}
    inp = record.get("input") or {}
    res = record.get("result") or {}
    unit = str(source.get("signal_unit") or "mOD")
    curve_label = str(source.get("label") or "Kinetics")

    times = np.asarray(inp.get("times", []), dtype=float).ravel()
    obs = np.asarray(inp.get("values", []), dtype=float).ravel()
    fit = np.asarray(res.get("predicted", []), dtype=float).ravel()
    resid = np.asarray(res.get("residuals", []), dtype=float).ravel()
    if times.size == 0 or obs.size != times.size:
        return None

    order = np.argsort(times, kind="stable")
    columns = [_safe_float_list(times[order]), _safe_float_list(obs[order])]
    labels = ["Time", "Observed"]
    units = ["ps", unit]
    axes = ["X", "Y"]

    if fit.size == times.size:
        columns.append(_safe_float_list(fit[order]))
        labels.append("Fit")
        units.append(unit)
        axes.append("Y")

    taus = [p.get("value") for p in (res.get("parameters") or ())
            if str(p.get("name", "")).startswith("tau")]
    raw_comps = res.get("components")
    for idx, comp in enumerate(() if raw_comps is None else raw_comps, 1):
        arr = np.asarray(comp, dtype=float).ravel()
        if arr.size != times.size:
            continue
        tau_str = _format_tau(taus[idx - 1]) if idx - 1 < len(taus) else "--"
        columns.append(_safe_float_list(arr[order]))
        labels.append(f"Component {idx} (tau={tau_str} ps)")
        units.append(unit)
        axes.append("Y")

    if resid.size == times.size:
        columns.append(_safe_float_list(resid[order]))
        labels.append("Residual")
        units.append(unit)
        axes.append("Y")

    return {
        "title": f"Kinetics Fit ({curve_label})",
        "sheets": [
            {
                "name": f"Kinetics Fit ({curve_label})",
                "columns": columns,
                "labels": labels,
                "units": units,
                "axes": axes,
                "plot": {
                    "kind": "line",
                    "y_cols": list(range(1, len(columns))),
                },
            }
        ],
    }


def build_global_kinetics_fit_payload(record, wavelength_index=None, spectrum_mode="dads"):
    """Build zero-COM multi-sheet Origin payload dict for global kinetics fit."""
    if not isinstance(record, dict):
        return None
    mode = str(spectrum_mode or "dads").strip().lower()
    if mode not in ("dads", "eads", "concentrations"):
        mode = "dads"
    source = record.get("source") or {}
    inp = record.get("input") or {}
    res = record.get("result") or {}
    settings = record.get("settings") or {}
    unit = str(source.get("signal_unit") or "mOD")
    src_label = str(source.get("label") or "Global Fit")

    times = np.asarray(inp.get("times", []), dtype=float).ravel()
    wavelengths = np.asarray(inp.get("wavelengths", []), dtype=float).ravel()
    values = np.asarray(inp.get("values", []), dtype=float)
    predicted = np.asarray(res.get("predicted", []), dtype=float)
    residuals = np.asarray(res.get("residuals", []), dtype=float)
    raw_mask = res.get("mask")
    mask = (np.asarray(raw_mask, dtype=bool)
            if raw_mask is not None else np.isfinite(values))

    n_wl = wavelengths.size
    if n_wl == 0 or times.size == 0 or values.shape != (n_wl, times.size):
        return None

    wl_order = np.argsort(wavelengths, kind="stable")
    t_order = np.argsort(times, kind="stable")
    taus = [p.get("value") for p in (res.get("parameters") or ())
            if str(p.get("name", "")).startswith("tau")]

    if mode in ("eads", "concentrations"):
        from ..core.global_kinetics import compute_sequential_view

        seq = compute_sequential_view(times, res, settings)
        if not seq["available"]:
            return None
        if mode == "concentrations":
            conc = np.asarray(seq["concentrations"], dtype=float)
            sheet0_cols = [_safe_float_list(times[t_order])]
            sheet0_labels = ["Time"]
            sheet0_units = ["ps"]
            sheet0_axes = ["X"]
            n_species = len(taus)
            for idx in range(min(n_species, conc.shape[0])):
                tau_str = _format_tau(taus[idx])
                sheet0_cols.append(_safe_float_list(conc[idx, t_order]))
                sheet0_labels.append(f"S{idx + 1} (tau{idx + 1}={tau_str} ps)")
                sheet0_units.append("")
                sheet0_axes.append("Y")
            sheet0_name = f"Concentrations ({src_label})"
        else:
            sheet0_cols = [_safe_float_list(wavelengths[wl_order])]
            sheet0_labels = ["Wavelength"]
            sheet0_units = ["nm"]
            sheet0_axes = ["X"]
            for idx, ead in enumerate(seq["eads"], 1):
                ead_arr = np.asarray(ead, dtype=float).ravel()
                if ead_arr.size != n_wl:
                    continue
                tau_str = _format_tau(taus[idx - 1]) if idx - 1 < len(taus) else "--"
                sheet0_cols.append(_safe_float_list(ead_arr[wl_order]))
                sheet0_labels.append(f"EADS tau{idx} ({tau_str} ps)")
                sheet0_units.append(unit)
                sheet0_axes.append("Y")
            if seq["constant_offset"] is not None:
                bg_arr = np.asarray(seq["constant_offset"], dtype=float).ravel()
                if bg_arr.size == n_wl:
                    sheet0_cols.append(_safe_float_list(bg_arr[wl_order]))
                    sheet0_labels.append("Background")
                    sheet0_units.append(unit)
                    sheet0_axes.append("Y")
            sheet0_name = f"EADS ({src_label})"
    else:
        sheet0_cols = [_safe_float_list(wavelengths[wl_order])]
        sheet0_labels = ["Wavelength"]
        sheet0_units = ["nm"]
        sheet0_axes = ["X"]
        raw_dads = res.get("dads")
        for idx, dad in enumerate(() if raw_dads is None else raw_dads, 1):
            dad_arr = np.asarray(dad, dtype=float).ravel()
            if dad_arr.size != n_wl:
                continue
            tau_str = _format_tau(taus[idx - 1]) if idx - 1 < len(taus) else "--"
            sheet0_cols.append(_safe_float_list(dad_arr[wl_order]))
            sheet0_labels.append(f"DADS tau{idx} ({tau_str} ps)")
            sheet0_units.append(unit)
            sheet0_axes.append("Y")
        bg_spec = res.get("background_spectrum")
        if bg_spec is not None:
            bg_arr = np.asarray(bg_spec, dtype=float).ravel()
            if bg_arr.size == n_wl:
                sheet0_cols.append(_safe_float_list(bg_arr[wl_order]))
                sheet0_labels.append("Background")
                sheet0_units.append(unit)
                sheet0_axes.append("Y")
        sheet0_name = f"DADS ({src_label})"

    if wavelength_index is not None and 0 <= int(wavelength_index) < n_wl:
        wl_row = int(wavelength_index)
    else:
        fitted_rows = np.flatnonzero(mask.any(axis=1)) if mask.ndim == 2 else np.array([], dtype=int)
        wl_row = int(fitted_rows[fitted_rows.size // 2]) if fitted_rows.size else n_wl // 2

    trace_cols = [
        _safe_float_list(times[t_order]),
        _safe_float_list(values[wl_row][t_order]),
    ]
    trace_labels = ["Time", f"Observed ({wavelengths[wl_row]:.1f} nm)"]
    trace_units = ["ps", unit]
    trace_axes = ["X", "Y"]
    if predicted.shape == (n_wl, times.size):
        trace_cols.append(_safe_float_list(predicted[wl_row][t_order]))
        trace_labels.append("Fit")
        trace_units.append(unit)
        trace_axes.append("Y")
    if residuals.shape == (n_wl, times.size):
        trace_cols.append(_safe_float_list(residuals[wl_row][t_order]))
        trace_labels.append("Residual")
        trace_units.append(unit)
        trace_axes.append("Y")

    sheets = [
        {
            "name": sheet0_name,
            "columns": sheet0_cols,
            "labels": sheet0_labels,
            "units": sheet0_units,
            "axes": sheet0_axes,
            "plot": {"kind": "line", "y_cols": list(range(1, len(sheet0_cols)))},
        },
        {
            "name": f"Trace {wavelengths[wl_row]:.1f} nm ({src_label})",
            "columns": trace_cols,
            "labels": trace_labels,
            "units": trace_units,
            "axes": trace_axes,
            "plot": {"kind": "line", "y_cols": list(range(1, len(trace_cols)))},
        },
    ]
    return {"title": f"Global Kinetics Fit ({src_label})", "sheets": sheets}


def build_peak_tracking_payload(result, *, label="", unit_scale=1000.0, signal_unit="mOD"):
    """Build zero-COM multi-sheet Origin payload dict for dynamic peak/FWHM tracking."""
    if not isinstance(result, dict):
        return None
    times = np.asarray(result.get("times", []), dtype=float).ravel()
    if times.size == 0:
        return None

    order = np.argsort(times, kind="stable")
    nan_arr = np.full(times.shape, np.nan, dtype=float)
    peak_wl = np.asarray(result.get("peak_wl", nan_arr), dtype=float).ravel()
    peak_ev = np.asarray(result.get("peak_ev", nan_arr), dtype=float).ravel()
    peak_shift = np.asarray(result.get("peak_shift_mev", nan_arr), dtype=float).ravel()
    peak_amp = np.asarray(result.get("peak_amp", nan_arr), dtype=float).ravel() * float(unit_scale)
    fwhm_nm = np.asarray(result.get("fwhm_nm", nan_arr), dtype=float).ravel()
    fwhm_mev = np.asarray(result.get("fwhm_mev", nan_arr), dtype=float).ravel()
    valid = np.asarray(
        result.get("valid_mask", np.isfinite(peak_wl)), dtype=float
    ).ravel()

    if any(
        arr.shape != times.shape
        for arr in (peak_wl, peak_ev, peak_shift, peak_amp, fwhm_nm, fwhm_mev, valid)
    ):
        return None

    title = f"Peak Tracking ({label})" if label else "Peak Tracking"
    amp_unit = str(signal_unit or "mOD")
    columns = [
        _safe_float_list(times[order]),
        _safe_float_list(peak_wl[order]),
        _safe_float_list(peak_ev[order]),
        _safe_float_list(peak_shift[order]),
        _safe_float_list(peak_amp[order]),
        _safe_float_list(fwhm_nm[order]),
        _safe_float_list(fwhm_mev[order]),
        _safe_float_list(valid[order]),
    ]
    labels = [
        "Time",
        "Peak Wavelength",
        "Peak Energy",
        "Peak Shift",
        "Peak Amplitude",
        "FWHM (nm)",
        "FWHM (meV)",
        "Valid",
    ]
    units = ["ps", "nm", "eV", "meV", amp_unit, "nm", "meV", ""]
    axes = ["X", "Y", "Y", "Y", "Y", "Y", "Y", "Y"]
    return {
        "title": title,
        "sheets": [
            {
                "name": title,
                "columns": columns,
                "labels": labels,
                "units": units,
                "axes": axes,
                "plot": {"kind": "line", "y_cols": [1]},
            }
        ],
    }


def _normalize_export_sheets(payload):
    """Normalize either legacy 5-tuple or dict multi-sheet payload into (title, sheets)."""
    if payload is None:
        raise RuntimeError("No visible data curves to export.")
    if isinstance(payload, dict):
        title = str(payload.get("title") or "Origin Export")
        raw_sheets = payload.get("sheets")
        if raw_sheets is None and "columns" in payload:
            raw_sheets = [payload]
        sheets = []
        for idx, sheet in enumerate(raw_sheets or (), 1):
            cols = sheet.get("columns") or ()
            arrays = [np.asarray(col, dtype=float).ravel() for col in cols]
            if not any(arr.size for arr in arrays):
                continue
            sheets.append({
                "name": str(sheet.get("name") or (title if idx == 1 else f"{title} ({idx})")),
                "arrays": arrays,
                "labels": list(sheet.get("labels") or ()),
                "units": list(sheet.get("units") or ()),
                "axes": list(sheet.get("axes") or ()),
                "plot": sheet.get("plot"),
            })
        if not sheets:
            raise RuntimeError("No visible data curves to export.")
        return title, sheets

    title, columns, labels, units, axes = payload
    arrays = [np.asarray(col, dtype=float).ravel() for col in columns]
    if not any(arr.size for arr in arrays):
        raise RuntimeError("No visible data curves to export.")
    return str(title), [{
        "name": str(title),
        "arrays": arrays,
        "labels": list(labels),
        "units": list(units),
        "axes": list(axes),
        "plot": None,
    }]


def _plot_worksheet(op, worksheet, plot_spec, write_log=None, warnings_made=None):
    """Best-effort graph creation for a populated Origin worksheet; never fails export."""
    if not isinstance(plot_spec, dict):
        return False
    new_graph = getattr(op, "new_graph", None)
    if not callable(new_graph):
        return False
    log = write_log or (lambda _text: None)
    try:
        template = plot_spec.get("template")
        graph = new_graph(template=template) if template else new_graph()
        if graph is None:
            raise RuntimeError("new_graph returned None")
        layer = graph[0]
        y_cols = plot_spec.get("y_cols") or []
        x_col = int(plot_spec.get("x_col", 0))
        for y_col in y_cols:
            layer.add_plot(worksheet, coly=int(y_col), colx=x_col)
        rescale = getattr(layer, "rescale", None)
        if callable(rescale):
            rescale()
        return True
    except Exception as exc:  # noqa: BLE001 - 绘图失败只进 warning，不影响建表成功
        msg = "Origin graph creation skipped (%s)" % exc
        log("warning: " + msg)
        if isinstance(warnings_made, list):
            warnings_made.append(msg)
        return False


def export(payload, plot_key, log_path=None):
    """In-process COM export (called by the helper child).

    payload = (title, columns, labels, units, axes), dict multi-sheet payload, or None.
    attempts counts worksheet creation attempts. Column retries are logged separately.
    Returns v3.1.2-compatible result dict; never raises (except native crash,
    which is contained by the helper process boundary).
    """
    logger = _Logger(log_path)
    started = time.perf_counter()
    result = {"ok": False, "error": None, "type": None, "hresult": None,
              "traceback": None, "title": None, "columns": None,
              "sheets": 0, "elapsed_ms": None, "attempts": 0,
              "log": logger.path(), "warnings": []}
    pythoncom = None
    com_initialized = False
    attempts = 0
    worksheet = None
    try:
        try:
            import pythoncom
            pythoncom.CoInitialize()
            com_initialized = True
        except ImportError:
            pythoncom = None
        except Exception as exc:    # noqa: BLE001 - COM 初始化失败进日志
            logger("warning: CoInitialize failed: %s" % exc)
            pythoncom = None
        title, sheets = _normalize_export_sheets(payload)
        first_sheet = sheets[0]
        total_columns = sum(len(s["arrays"]) for s in sheets)
        result["title"] = title
        result["columns"] = total_columns
        result["sheets"] = len(sheets)
        import originpro as op
        # 仅建表阶段可切换到专用实例。拿到工作表后，写列重试在同一张表完成。
        def create_worksheet():
            return _new_worksheet(op, first_sheet["name"])

        create_label = "Origin %s" % plot_key
        force_dedicated = (
            os.environ.get("TA_ORIGIN_FORCE_DEDICATED") == "1")
        dedicated_used = False
        warnings_made = []
        attempts = 0
        if force_dedicated:
            logger("TA_ORIGIN_FORCE_DEDICATED=1: skip attach path")
            start_dedicated_application(op, logger)
            dedicated_used = True
            warnings_made = ["forced dedicated Origin instance"]
        else:
            try:
                warnings_made = ensure_application(op, logger)
            except Exception as ensure_exc:     # noqa: BLE001 - 切专用实例
                logger("attached Origin unusable at ensure stage (%s); "
                       "trying a dedicated Origin instance"
                       % type(ensure_exc).__name__)
                try:
                    start_dedicated_application(op, logger)
                except Exception:
                    raise ensure_exc
                dedicated_used = True
                warnings_made = [
                    "attached Origin unusable at ensure stage (%s); "
                    "exported via a dedicated Origin instance"
                    % type(ensure_exc).__name__]
        try:
            worksheet, first_attempts = run_with_retry(
                create_worksheet, logger, label=create_label,
                max_attempts=1)
            attempts = first_attempts
        except Exception as first_exc:      # noqa: BLE001 - 按错误类型分流
            first_attempts = getattr(first_exc, "origin_attempts", 0) or 1
            attempts = first_attempts
            if is_page_creation_error(first_exc) and not dedicated_used:
                logger("attached Origin cannot create worksheets (%s); "
                       "retrying with a dedicated Origin instance"
                       % type(first_exc).__name__)
                start_dedicated_application(op, logger)
                try:
                    worksheet, retry_attempts = run_with_retry(
                        create_worksheet, logger, label=create_label)
                except Exception as retry_exc:      # noqa: BLE001 - 计数后外抛
                    attempts += getattr(retry_exc, "origin_attempts", 0) or 0
                    raise
                dedicated_used = True
                attempts += retry_attempts
                warnings_made = list(warnings_made) + [
                    "attached Origin could not create worksheets; exported "
                    "via a dedicated Origin instance"]
            elif (not is_page_creation_error(first_exc)
                  and is_transient(first_exc)):
                # 普通忙碌只重试建表，ensure 不重跑。
                try:
                    worksheet, retry_attempts = run_with_retry(
                        create_worksheet, logger, label=create_label,
                        max_attempts=max(1, MAX_ATTEMPTS - first_attempts))
                except Exception as retry_exc:      # noqa: BLE001 - 计数后外抛
                    attempts += getattr(retry_exc, "origin_attempts", 0) or 0
                    raise
                attempts += retry_attempts
            else:
                raise
        _fill_worksheet(
            worksheet, first_sheet["arrays"], first_sheet["labels"],
            first_sheet["units"], first_sheet["axes"], logger)
        _plot_worksheet(op, worksheet, first_sheet.get("plot"), logger, warnings_made)
        for extra_sheet in sheets[1:]:
            extra_ws, extra_attempts = run_with_retry(
                lambda name=extra_sheet["name"]: _new_worksheet(op, name),
                logger, label=create_label, max_attempts=2)
            attempts += extra_attempts
            _fill_worksheet(
                extra_ws, extra_sheet["arrays"], extra_sheet["labels"],
                extra_sheet["units"], extra_sheet["axes"], logger)
            _plot_worksheet(op, extra_ws, extra_sheet.get("plot"), logger, warnings_made)
        result.update({"ok": True, "attempts": attempts,
                       "warnings": warnings_made,
                       "dedicated_instance": dedicated_used})
    except Exception as exc:        # noqa: BLE001 - 所有错误都进结果/日志
        details = error_details(exc)
        tb = traceback.format_exc()
        if not attempts:
            attempts = getattr(exc, "origin_attempts", 0)
        result.update({"error": details["message"] or repr(exc),
                       "type": details["type"],
                       "hresult": details["hresult"],
                       "traceback": tb,
                       "partial_worksheet": worksheet is not None})
        logger("Origin %s export FAILED: %s %s (%s)\n%s"
               % (plot_key, details["type"], details["hresult"],
                  details["message"], tb))
    finally:
        # 主线程保留 COM 初始化到进程退出：originpro 在 atexit 里 Detach()，
        # 若提前 CoUninitialize，解释器退出时释放 COM 对象可能触发 access
        # violation。工作线程仍按配对原则反初始化。
        if (com_initialized and pythoncom is not None
                and threading.current_thread() is not threading.main_thread()):
            try:
                pythoncom.CoUninitialize()
            except Exception:       # noqa: BLE001
                pass
        result["elapsed_ms"] = round(
            (time.perf_counter() - started) * 1000.0, 1)
        if attempts:
            result["attempts"] = attempts
        result["log"] = logger.path()
        logger("Origin %s export %s: columns=%s attempts=%s elapsed=%.0fms "
               "hresult=%s error=%s"
               % (plot_key, "OK" if result["ok"] else "FAILED",
                  result.get("columns"), result.get("attempts"),
                  result.get("elapsed_ms") or 0.0,
                  result.get("hresult"), result.get("error")))
    return result
