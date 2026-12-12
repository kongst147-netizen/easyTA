# -*- coding: utf-8 -*-
"""Origin export payload builders, isolated helper subprocess runner, and COM wrappers."""
import importlib.util
import json
import os
import pickle
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback

import numpy as np

from . import origin_export
from .state import CURRENT_CURVE_KEY, compatible_curves, signal_scale
from .strings import ui_text

ORIGIN_HELPER_TIMEOUT = 180.0
ORIGIN_HELPER_ENV = "TA_ORIGIN_HELPER"
ORIGIN_REQUEST_ENV = "TA_ORIGIN_HELPER_REQUEST"
ORIGIN_RESULT_ENV = "TA_ORIGIN_HELPER_RESULT"
ORIGIN_LOG_ENV = "TA_ORIGIN_HELPER_LOG"


def origin_unique_labels(labels):
    """Deduplicate Origin column labels while preserving order."""
    return origin_export.unique_labels(labels)


def origin_write_columns(op, title, columns, labels, units, axes):
    """Write worksheet columns via origin_export."""
    return origin_export.write_columns(op, title, columns, labels, units, axes)


def origin_same_axis(curves):
    """Return True when all curves share an identical X-axis sample array."""
    if not curves:
        return False
    first = np.asarray(curves[0][0], dtype=float).ravel()
    return all(
        np.asarray(x, dtype=float).size == first.size
        and np.allclose(np.asarray(x, dtype=float).ravel(), first, equal_nan=True)
        for x, _y, _label, _unit in curves[1:]
    )


def origin_curve_columns(app, curves, axis_name):
    """Assemble Origin (columns, names, units, axes) for a sequence of curves."""
    curves = [
        (np.asarray(x, dtype=float).ravel(),
         np.asarray(y, dtype=float).ravel(), str(label), unit)
        for x, y, label, unit in curves
        if np.asarray(x).size and np.asarray(y).size
    ]
    if not curves:
        return [], [], [], []
    labels = app._origin_unique_labels(
        [label for _x, _y, label, _unit in curves])
    axis_unit = "ps" if axis_name == "Time" else "nm"
    if app._origin_same_axis(curves):
        columns = [curves[0][0]] + [y for _x, y, _label, _unit in curves]
        names = [axis_name] + labels
        units = [axis_unit] + [unit for _x, _y, _label, unit in curves]
        axes = ["x"] + ["y"] * len(labels)
        return columns, names, units, axes
    columns, names, units, axes = [], [], [], []
    for (x, y, _label, unit), label in zip(curves, labels):
        columns.extend([x, y])
        names.extend(["%s (%s)" % (axis_name, label), label])
        units.extend([axis_unit, unit])
        axes.extend(["x", "y"])
    return columns, names, units, axes


def prepare_origin_export(app, plot_key):
    """Snapshot plot data before handing the COM work to a worker thread."""
    if app.data.dataset is None:
        return None
    unit = app._signal_ylabel()
    stem = os.path.splitext(os.path.basename(app.data.dataset.name))[0]
    if plot_key == "heatmap":
        times = np.asarray(app.data.dataset.times, dtype=float).copy()
        wavelengths = np.asarray(app.data.dataset.wavelengths,
                                 dtype=float).copy()
        z = (np.asarray(app.data.dataset.data, dtype=float)
             * signal_scale(app))
        columns = [wavelengths] + [z[:, idx] for idx in range(times.size)]
        names = ["Wavelength"] + ["%.6g ps" % value for value in times]
        units = ["nm"] + [unit] * times.size
        axes = ["x"] + ["y"] * times.size
        title = "%s_Heatmap" % stem
    elif plot_key == "kinetics":
        raw_unit = app._signal_ylabel()
        curves = []
        for x, y, label in compatible_curves(app, "tr"):
            if label not in app.retained.tr_hidden:
                y_scaled = np.asarray(y).copy() * signal_scale(app)
                x_copy = np.asarray(x).copy()
                is_norm = (
                    app._curve_norm_factor("tr", label, y=y_scaled, x=x_copy)
                    is not None
                )
                curves.append((
                    x_copy,
                    app._apply_tr_norm(y_scaled, x_copy, label),
                    label,
                    "a.u." if is_norm else raw_unit,
                ))
        current_label = app._current_tr_label()
        if (app.view.show_current_tr
                and not app._current_curve_hidden("tr")):
            current_times = app._current_tr_times().copy()
            current_vals = app._current_tr_values().copy()
            is_norm = (
                app._curve_norm_factor(
                    "tr", CURRENT_CURVE_KEY, y=current_vals, x=current_times)
                is not None
            )
            curves.append((
                current_times,
                app._apply_tr_norm(
                    current_vals, current_times, CURRENT_CURVE_KEY),
                current_label,
                "a.u." if is_norm else raw_unit,
            ))
        columns, names, units, axes = app._origin_curve_columns(curves, "Time")
        title = "%s_Kinetics" % stem
    elif plot_key == "spectrum":
        curves = []
        for x, y, label in app._retained_bl_for_plot():
            if label not in app.retained.bl_hidden:
                x_copy = x.copy()
                is_norm = (
                    app._spectrum_norm_factor(label, y=y, x=x_copy) is not None
                )
                curves.append((
                    x_copy,
                    y,
                    label,
                    "a.u." if is_norm else unit,
                ))
        current_label = app._current_bl_label()
        if (app.view.show_current_bl
                and not app._current_curve_hidden("bl")):
            current_wl = np.asarray(
                app.data.dataset.wavelengths).copy()
            current_vals = app._current_bl_values() * signal_scale(app)
            is_norm = (
                app._spectrum_norm_factor(
                    CURRENT_CURVE_KEY, y=current_vals, x=current_wl)
                is not None
            )
            curves.append((
                current_wl,
                app._apply_bl_norm(
                    current_vals, CURRENT_CURVE_KEY, x=current_wl),
                current_label,
                "a.u." if is_norm else unit,
            ))
        columns, names, units, axes = app._origin_curve_columns(
            curves, "Wavelength")
        title = "%s_Spectrum" % stem
    else:
        return None
    if not columns:
        return None
    return title, columns, names, units, axes


def origin_log_path():
    """Return Origin export diagnostic log path (prefs dir or %TEMP%)."""
    return origin_export.default_log_path()


def origin_log(app, text):
    """Append one diagnostic line; fall back to %TEMP% when prefs is read-only."""
    path = origin_export.append_log(text, app._origin_log_path())
    if path:
        app._origin_log_actual = path
    return path


def origin_error_details(exc):
    """Convert an exception into structured {message, type, hresult} fields."""
    return origin_export.error_details(exc)


def origin_is_transient(exc):
    """Return True for COM busy/rejected + Origin-not-ready errors worth retrying."""
    return origin_export.is_transient(exc)


def origin_probe_ready(op):
    """Run one non-invasive Origin readiness probe: org_ver() + get_show()."""
    return origin_export.probe_ready(op)


def origin_wait_until_ready(app, op, timeout=None, interval=None):
    """Poll Origin readiness after launch; COM rejected counts as not ready."""
    return origin_export.wait_until_ready(
        op, app._origin_log, timeout=timeout, interval=interval,
        probe=app._origin_probe_ready)


def origin_run_with_retry(app, action, label="Origin export"):
    """Run one COM sequence; transient busy errors get exponential backoff retries."""
    return origin_export.run_with_retry(action, app._origin_log, label=label)


def origin_ensure_application(app, op):
    """Attach + force lazy launch + wait ready once per export."""
    warnings_made = origin_export.ensure_application(op, app._origin_log)
    app._origin_attach_warnings = list(warnings_made)
    return warnings_made


def origin_write_with_launch(app, op, payload):
    """Ensure Origin is ready and write one payload sheet."""
    warnings_made = app._origin_ensure_application(op)
    worksheet = app._origin_write_columns(op, *payload)
    return warnings_made, worksheet


def origin_export_sync(app, plot_key, payload=None):
    """In-process COM export (diagnostic tools only; GUI uses isolated helper)."""
    if payload is None:
        payload = app._prepare_origin_export(plot_key)
    result = origin_export.export(payload, plot_key,
                                  log_path=app._origin_log_path())
    app._origin_last_attempts = result.get("attempts") or 0
    app._origin_last_result = result
    if result.get("log"):
        app._origin_log_actual = result["log"]
    return result


def origin_release(app, label="Origin"):
    """Release the COM application reference before process/thread exit."""
    return origin_export.detach(app._origin_log)


def origin_helper_source_dir():
    """Return source-mode helper package root (.../src); unused when frozen."""
    return os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))))


def origin_helper_command():
    """Return subprocess argv to launch the isolated Origin helper."""
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, "-m", "ta_analyzer"]


def origin_helper_environment(app, request_path, result_path):
    """Build sanitized subprocess environment for the Origin export helper."""
    env = os.environ.copy()
    for key in list(env):
        if key.startswith("TA_QT_") or key.startswith("TA_ORIGIN_HELPER"):
            env.pop(key, None)
    env["MPLBACKEND"] = "Agg"
    env[app._ORIGIN_HELPER_ENV] = "1"
    env[app._ORIGIN_REQUEST_ENV] = request_path
    env[app._ORIGIN_RESULT_ENV] = result_path
    env[app._ORIGIN_LOG_ENV] = app._origin_log_path()
    if not getattr(sys, "frozen", False):
        src_dir = app._origin_helper_source_dir()
        existing = env.get("PYTHONPATH") or ""
        env["PYTHONPATH"] = (src_dir + os.pathsep + existing
                             if existing else src_dir)
    return env


def origin_helper_exit_text(code):
    """Format subprocess exit code as decimal or unsigned 32-bit hex."""
    if code is None:
        return "unknown"
    if code < 0:
        return "0x%08X" % (code & 0xFFFFFFFF)
    if code > 0x7FFFFFFF:
        return "0x%08X" % code
    return str(code)


def origin_default_result(log_path):
    """Return default failure result structure for the Origin helper runner."""
    return {"ok": False, "error": None, "type": None, "hresult": None,
            "traceback": None, "title": None, "columns": None,
            "elapsed_ms": None, "attempts": 0, "log": log_path,
            "warnings": [], "helper": True, "helper_exit": None,
            "helper_output": None}


def origin_run_helper(app, request, timeout=None):
    """Serialize request to the isolated Origin helper subprocess and return dict."""
    started = time.perf_counter()
    log_path = app._origin_log_path()
    result = app._origin_default_result(log_path)
    temp_dir = None
    try:
        temp_dir = tempfile.mkdtemp(prefix="ta_origin_export_")
        request_path = os.path.join(temp_dir, "request.pkl")
        result_path = os.path.join(temp_dir, "result.json")
        with open(request_path, "wb") as handle:
            pickle.dump(request, handle, protocol=4)
        env = app._origin_helper_environment(request_path, result_path)
        if timeout is None:
            timeout = float(app._ORIGIN_HELPER_TIMEOUT)
        creationflags = (subprocess.CREATE_NO_WINDOW
                         if os.name == "nt" else 0)
        try:
            with tempfile.TemporaryFile() as output:
                try:
                    completed = subprocess.run(
                        app._origin_helper_command(), env=env,
                        timeout=float(timeout), stdout=output,
                        stderr=subprocess.STDOUT,
                        creationflags=creationflags)
                finally:
                    try:
                        size = os.fstat(output.fileno()).st_size
                        output.seek(max(0, size - 4000))
                        result["helper_output"] = output.read(4000).decode(
                            "utf-8", "replace").strip() or None
                    except OSError:
                        pass
        except subprocess.TimeoutExpired:
            result.update({
                "type": "OriginHelperTimeout",
                "error": ("Origin export helper timed out after %.0f s. "
                          "Origin may be busy or waiting for a dialog."
                          % float(timeout))})
            app._origin_log(
                "Origin helper TIMEOUT after %.0fs (%s)"
                % (float(timeout), request.get("plot_key")))
            return result
        except Exception as exc:        # noqa: BLE001
            details = origin_export.error_details(exc)
            result.update({
                "type": "OriginHelperStartError",
                "error": "Unable to start Origin export helper: %s"
                         % (details["message"] or exc),
                "traceback": traceback.format_exc()})
            app._origin_log("Origin helper start FAILED: %s"
                            % (details["message"] or exc))
            return result
        result["helper_exit"] = completed.returncode
        payload = None
        if os.path.isfile(result_path):
            try:
                with open(result_path, "r", encoding="utf-8") as handle:
                    payload = json.load(handle)
            except Exception as exc:    # noqa: BLE001
                app._origin_log("Origin helper result unreadable: %s" % exc)
        if isinstance(payload, dict):
            merged = dict(payload)
            for key, default in (("warnings", []), ("attempts", 0),
                                 ("error", None), ("type", None),
                                 ("hresult", None), ("traceback", None),
                                 ("title", None), ("columns", None),
                                 ("elapsed_ms", None)):
                merged.setdefault(key, default)
            if not merged.get("log"):
                merged["log"] = log_path
            merged["helper"] = True
            merged["helper_exit"] = completed.returncode
            if result.get("helper_output"):
                merged["helper_output"] = result["helper_output"]
            result = merged
        else:
            exit_text = app._origin_helper_exit_text(completed.returncode)
            crashed = completed.returncode not in (0, 1, 2, 3)
            result.update({
                "type": ("OriginHelperCrash" if crashed
                         else "OriginHelperError"),
                "error": (
                    "Origin export helper crashed (exit code %s)." % exit_text
                    if crashed else
                    "Origin export helper exited without a result "
                    "(exit code %s)." % exit_text)})
        if not result.get("ok"):
            app._origin_log(
                "Origin isolated export FAILED: type=%s exit=%s error=%s"
                % (result.get("type"),
                   app._origin_helper_exit_text(completed.returncode),
                   result.get("error")))
        return result
    except Exception as exc:            # noqa: BLE001
        details = origin_export.error_details(exc)
        result.update({"type": "OriginHelperError",
                       "error": "Origin export helper failed: %s"
                                % (details["message"] or exc),
                       "traceback": traceback.format_exc()})
        app._origin_log("Origin helper unexpected error: %s"
                        % (details["message"] or exc))
        return result
    finally:
        elapsed = round((time.perf_counter() - started) * 1000.0, 1)
        if result.get("elapsed_ms") is None:
            result["elapsed_ms"] = elapsed
        result["helper_elapsed_ms"] = elapsed
        if temp_dir is not None:
            shutil.rmtree(temp_dir, ignore_errors=True)


def origin_export_isolated_sync(app, plot_key, payload=None, selftest=False):
    """Run Origin COM export inside the isolated helper subprocess."""
    if selftest:
        return app._origin_run_helper(
            {"plot_key": plot_key or "selftest",
             "payload": None, "selftest": True})
    if payload is None:
        payload = app._prepare_origin_export(plot_key)
    return app._origin_run_helper(
        {"plot_key": plot_key, "payload": payload, "selftest": False})


def origin_helper_selftest_sync(app):
    """Verify helper startup/round-trip without touching COM or Origin."""
    return app._origin_export_isolated_sync("selftest", selftest=True)


def origin_export_finished(app, result):
    """Restore export busy state and report completion/diagnostics on the UI thread."""
    app._origin_export_busy = False
    app._origin_last_result = result if isinstance(result, dict) else None
    if isinstance(result, dict) and result.get("ok"):
        suffix = ("  (new Origin window)" if result.get(
            "dedicated_instance") else "")
        app.show_toast("Origin Export: %s (%d columns, %.0f ms)%s"
                       % (result.get("title"), result.get("columns") or 0,
                          result.get("elapsed_ms") or 0.0, suffix))
        return
    if isinstance(result, dict):
        details = result
    else:
        details = {"error": str(result), "type": None, "hresult": None,
                   "traceback": None, "log": app._origin_log_path()}
    app.show_toast("Origin Export: failed.")
    error_text = str(details.get("error") or "Unknown error")
    lines = [error_text]
    if details.get("partial_worksheet") or details.get("type") in (
            "OriginHelperCrash", "OriginHelperTimeout", "OriginHelperError"):
        lines.append("Check Origin for an incomplete worksheet before retrying.")
    if details.get("type") in ("OriginNotReadyError", "OriginHelperTimeout"):
        lines.append("Wait for Origin to finish starting and close any "
                     "dialogs in Origin before retrying.")
    diagnostics = []
    if details.get("type") or details.get("hresult"):
        diagnostics.append("Error: %s%s" % (
            details.get("type") or "Error",
            (" (hresult %s)" % details["hresult"])
            if details.get("hresult") else ""))
    exit_text = details.get("helper_exit")
    if exit_text is not None:
        diagnostics.append("Helper exit code: %s"
                           % app._origin_helper_exit_text(exit_text))
    helper_output = str(details.get("helper_output") or "").strip()
    if helper_output:
        diagnostics.extend(["Helper output (tail):", helper_output])
    diagnostics.extend(["Export log:",
                        str(details.get("log") or app._origin_log_path())])
    if details.get("traceback"):
        diagnostics.append(details["traceback"])
    from PySide6 import QtCore, QtWidgets

    dialog = QtWidgets.QMessageBox(
        QtWidgets.QMessageBox.Warning, "Origin Export", "\n\n".join(lines),
        QtWidgets.QMessageBox.Ok, app)
    dialog.setTextFormat(QtCore.Qt.PlainText)
    dialog.setDetailedText("\n".join(diagnostics))
    dialog.setModal(False)
    dialog.setAttribute(QtCore.Qt.WA_DeleteOnClose)
    dialog.show()


def origin_payload_column_count(payload):
    """Count total columns in a legacy tuple payload or multi-sheet dict payload."""
    if isinstance(payload, dict):
        sheets = payload.get("sheets") or ()
        if sheets:
            return sum(len(s.get("columns") or ()) for s in sheets if isinstance(s, dict))
        return len(payload.get("columns") or ())
    if isinstance(payload, (tuple, list)) and len(payload) >= 2:
        return len(payload[1] or ())
    return 0


def export_origin_payload(app, plot_key, payload, *, log_label=None):
    """Send an explicit Origin payload via the isolated helper subprocess."""
    if app._origin_export_busy:
        app.show_toast(ui_text(app.lang, "origin_busy"))
        return False
    try:
        origin_available = (
            importlib.util.find_spec("originpro") is not None)
    except (ImportError, ValueError):
        origin_available = False
    if not origin_available:
        app.show_toast(ui_text(app.lang, "origin_not_installed"))
        return False
    if payload is None:
        app.show_toast(ui_text(app.lang, "origin_no_curves"))
        return False
    app._origin_export_busy = True
    target_label = str(log_label or plot_key)
    app.show_toast(
        ui_text(app.lang, "origin_sending").format(target=target_label),
        duration=0)

    def worker():
        try:
            result = app._origin_export_isolated_sync(plot_key, payload)
        except Exception as exc:        # noqa: BLE001
            details = origin_export.error_details(exc)
            result = {
                "ok": False,
                "type": "OriginHelperError",
                "error": "Origin export failed unexpectedly: %s"
                         % (details["message"] or exc),
                "traceback": traceback.format_exc()}
        try:
            app.origin_export_finished.emit(result)
        except Exception:               # noqa: BLE001
            pass

    try:
        threading.Thread(target=worker, name="OriginExport",
                         daemon=True).start()
    except Exception as exc:            # noqa: BLE001
        app._origin_export_finished({
            "ok": False, "type": "OriginHelperStartError",
            "error": "Unable to start the Origin export: %s" % exc,
            "traceback": traceback.format_exc()})
        return False
    app._journal("export", "export_origin",
                 "Export to Origin: %s" % target_label,
                 {"plot": plot_key,
                  "curves": app._origin_payload_column_count(payload)},
                 detail="background export started")
    return True


def export_data_to_origin(app, plot_key):
    """Send plot data to Origin without blocking the Qt event loop."""
    if app.data.dataset is None:
        app.show_toast(ui_text(app.lang, "origin_no_data"))
        return False
    if app._origin_export_busy:
        app.show_toast(ui_text(app.lang, "origin_busy"))
        return False
    try:
        origin_available = (
            importlib.util.find_spec("originpro") is not None)
    except (ImportError, ValueError):
        origin_available = False
    if not origin_available:
        app.show_toast(ui_text(app.lang, "origin_not_installed"))
        return False
    payload = app._prepare_origin_export(plot_key)
    return app.export_origin_payload(plot_key, payload)
