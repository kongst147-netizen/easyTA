# -*- coding: utf-8 -*-
"""Test smoke hooks extracted from QtApp (export / origin / difference)."""
import json
import os
import sys
import tempfile

import numpy as np


def attach(app):
    """Schedule any active environment-driven smoke hooks on startup."""
    app._maybe_schedule_export_smoke()
    app._maybe_schedule_origin_smoke()
    app._maybe_schedule_difference_smoke()


def export_smoke_target():
    """Return the target PNG path from TA_QT_EXPORT_SMOKE, or None."""
    raw = os.environ.get("TA_QT_EXPORT_SMOKE")
    if not raw:
        return None
    target = str(raw)
    if not target.lower().endswith(".png"):
        target = os.path.join(target, "export_smoke_heatmap.png")
    return target


def export_smoke_once(app, target=None):
    """Export one heatmap PNG for packaged smoke testing; return path or None."""
    target = target or app._export_smoke_target()
    if not target:
        return None
    csv_path = os.environ.get("TA_QT_EXPORT_SMOKE_CSV")
    if (app.data.dataset is None and csv_path
            and os.path.isfile(csv_path)):
        app.load_paths([csv_path], show_errors=False)
    if app.data.dataset is None:
        app._export_smoke_result = False
        return None
    directory = os.path.dirname(os.path.abspath(target))
    if directory:
        os.makedirs(directory, exist_ok=True)
    path = app._save_plot_image("heatmap", png_only=False, path=target)
    app._export_smoke_result = path is not None
    return path


def run_export_smoke(app):
    """Execute the export smoke run and terminate immediately."""
    app._export_smoke_once()
    # PNG 已写完；测试钩子直接 os._exit，绕过解释器退出阶段 Qt/matplotlib
    # teardown 的偶发 access violation（0xC0000005，源码/打包均可复现；
    # 正常 GUI 关闭路径不变）。与 TA_QT_ORIGIN_SMOKE 的处理一致。
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:               # noqa: BLE001
        pass
    os._exit(0 if app._export_smoke_result else 1)


def maybe_schedule_export_smoke(app):
    """Schedule run_export_smoke when TA_QT_EXPORT_SMOKE is set."""
    if os.environ.get("TA_QT_EXPORT_SMOKE"):
        from PySide6 import QtCore

        QtCore.QTimer.singleShot(0, app._run_export_smoke)


def run_difference_smoke(app):
    """Open the scaled-difference dialog from two env paths, report JSON."""
    from PySide6 import QtWidgets

    raw = (os.environ.get("TA_QT_DIFFERENCE_SMOKE") or "").strip()
    out_path = os.environ.get("TA_QT_DIFFERENCE_SMOKE_OUT")
    payload = {"ok": False, "error": None}
    try:
        paths = [part for part in raw.split(os.pathsep) if part]
        if len(paths) != 2:
            raise ValueError(
                "TA_QT_DIFFERENCE_SMOKE needs two paths separated by %r"
                % os.pathsep)
        app.load_paths(paths, show_errors=False)
        opened = [item for item in app.data.files
                  if getattr(item, "path", None)]
        if len(opened) < 2:
            raise RuntimeError("loading the smoke files failed")
        dialog = app.open_scaled_difference(datasets=opened[-2:])
        if dialog is None:
            raise RuntimeError("the scaled-difference dialog did not open")
        dialog.set_scales(2.0, 0.0)
        difference = dialog.update_difference()
        QtWidgets.QApplication.processEvents()
        payload = {
            "ok": difference is not None,
            "error": None,
            "rows": int(difference.shape[0]) if difference is not None else 0,
            "cols": int(difference.shape[1]) if difference is not None else 0,
            "finite": int(np.isfinite(difference).sum())
            if difference is not None else 0,
            "title": dialog.difference_title.text(),
            "scale_a": dialog.scale_a_edit.text(),
            "scale_b": dialog.scale_b_edit.text(),
        }
        dialog.close()
    except Exception as exc:        # noqa: BLE001 - smoke must never hang
        payload = {"ok": False, "error": str(exc)}
    if out_path:
        try:
            with open(out_path, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False)
        except Exception:           # noqa: BLE001
            pass
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:               # noqa: BLE001
        pass
    os._exit(0 if payload.get("ok") else 1)


def maybe_schedule_difference_smoke(app):
    """Schedule run_difference_smoke when TA_QT_DIFFERENCE_SMOKE is set."""
    if os.environ.get("TA_QT_DIFFERENCE_SMOKE"):
        from PySide6 import QtCore

        QtCore.QTimer.singleShot(0, app._run_difference_smoke)


def origin_smoke_keys():
    """Return the list of plot keys requested by TA_QT_ORIGIN_SMOKE."""
    raw = (os.environ.get("TA_QT_ORIGIN_SMOKE") or "").strip()
    if not raw:
        return []
    if raw.lower() in ("auto", "all", "auto_three", "1", "yes"):
        return ["spectrum", "kinetics", "heatmap"]
    return [raw]


def finish_origin_smoke(code):
    """Flush stdio and exit immediately to avoid COM Detach teardown crashes."""
    # 仅测试钩子：导出/JSON 已完成，直接 os._exit 规避 OriginExt 在
    # 解释器退出阶段 Detach 的 COM 偶发 access violation（Windows）。
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:       # noqa: BLE001
        pass
    os._exit(int(code))


def write_origin_smoke_payload(app, out_path, payload):
    """Write Origin smoke diagnostics JSON without changing the exit code."""
    if not out_path:
        out_path = os.path.join(tempfile.gettempdir(),
                                "ta_origin_smoke.json")
    try:
        directory = os.path.dirname(os.path.abspath(out_path))
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
    except Exception as exc:        # noqa: BLE001
        app._origin_log("origin smoke JSON write failed: %s" % exc)
    return out_path


def run_origin_smoke(app):
    """Run Origin isolated export/selftest smoke, dump JSON, and exit."""
    raw = (os.environ.get("TA_QT_ORIGIN_SMOKE") or "").strip()
    out_path = os.environ.get("TA_QT_ORIGIN_SMOKE_OUT")
    if raw.lower() == "selftest":
        result = app._origin_helper_selftest_sync()
        ok = bool(result.get("ok"))
        payload = {"ok": ok, "mode": "selftest", "selftest": True,
                   "result": result}
        payload.update(result)
        app._write_origin_smoke_payload(out_path, payload)
        app._finish_origin_smoke(0 if ok else 1)
        return
    keys = app._origin_smoke_keys()
    if not keys:
        return
    csv_path = os.environ.get("TA_QT_ORIGIN_SMOKE_CSV")
    if (app.data.dataset is None and csv_path
            and os.path.isfile(csv_path)):
        app.load_paths([csv_path], show_errors=False)
    results = []
    for key in keys:
        results.append(app._origin_export_isolated_sync(key))
    ok = bool(results) and all(item.get("ok") for item in results)
    payload = {"ok": ok, "mode": os.environ.get("TA_QT_ORIGIN_SMOKE"),
               "results": results}
    if len(results) == 1:
        payload.update(results[0])
        payload["key"] = keys[0]
    app._write_origin_smoke_payload(out_path, payload)
    app._finish_origin_smoke(0 if ok else 1)


def maybe_schedule_origin_smoke(app):
    """Schedule run_origin_smoke when TA_QT_ORIGIN_SMOKE is set."""
    if os.environ.get("TA_QT_ORIGIN_SMOKE"):
        from PySide6 import QtCore

        QtCore.QTimer.singleShot(0, app._run_origin_smoke)
