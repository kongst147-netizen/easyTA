# -*- coding: utf-8 -*-
"""Export actions (CSV / PNG / PDF / SVG / PPTX / clipboard / operation logs)."""
import io
import json
import os
from datetime import datetime

import numpy as np

from ..core import batch as batch_core
from ..core import journal as journal_core
from ..core.data import write_dataset_csv
from ..core.kernel import PIPELINE_OP_LABELS, VIEW_OPS, ensure_not_source_file
from ..export.pptx import _ppt_append_slide, _ppt_write_new
from ..io import prefs as prefs_mod
from ..io.sources import source_file_record
from . import normalization as normalization_mod
from . import pipeline as pipeline_helpers
from .i18n import L
from .strings import ui_text

CSV_FILTER = "CSV files (*.csv)"
IMAGE_FILTER = "PNG images (*.png);;PDF (*.pdf);;SVG (*.svg)"
PNG_FILTER = "PNG images (*.png)"
PPTX_FILTER = "PowerPoint presentation (*.pptx)"


def default_dataset_stem(app):
    """Return the active dataset filename stem or a default export stem."""
    if app.data.dataset is None:
        return "TA_export"
    return os.path.splitext(app.data.dataset.name)[0]


def _dir_pref_key(filters, default_suffix=None):
    if default_suffix == ".tas" or ".tas" in str(filters or ""):
        return "last_project_dir"
    return "last_export_dir"


def ask_save_path(app, title, default_name, filters, default_suffix):
    """Prompt the user for a save file path and append default_suffix if missing."""
    from PySide6 import QtWidgets

    dir_key = _dir_pref_key(filters, default_suffix)
    initial = str(default_name or "")
    if not os.path.dirname(initial):
        saved_dir = prefs_mod.get_pref_dir(dir_key)
        if saved_dir:
            initial = os.path.join(saved_dir, initial)
    path, _selected = QtWidgets.QFileDialog.getSaveFileName(
        app, title, initial, filters)
    if not path:
        return None
    if default_suffix and not os.path.splitext(path)[1]:
        path += default_suffix
    prefs_mod.remember_pref_dir(dir_key, path)
    return path


def ask_open_path(app, title, filters):
    """Prompt the user for an existing file path."""
    from PySide6 import QtWidgets

    dir_key = _dir_pref_key(filters)
    start_dir = prefs_mod.get_pref_dir(dir_key)
    path, _selected = QtWidgets.QFileDialog.getOpenFileName(
        app, title, start_dir, filters)
    if path:
        prefs_mod.remember_pref_dir(dir_key, path)
    return path or None


def operation_log_text(app, output_path=None):
    """Human-readable record of everything that was done to the data."""
    table = L.get(app.lang) or L["EN"]
    lines = [ui_text(app.lang, "processing_log_title"), "=" * 40, ""]
    lines.append("%s: %s" % (table["log_time"],
                             datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    if output_path:
        lines.append("%s: %s" % (table["log_output"],
                                 os.path.abspath(output_path)))
    lines.append("")
    lines.append(table["log_sources"])
    sources = [item for item in app.data.files
               if not getattr(item, "is_derived", False)]
    if not sources:
        lines.append("  " + table["log_none"])
    for index, item in enumerate(sources, 1):
        lines.append("  [%d] %s" % (index, item.name))
        path = getattr(item, "path", None)
        if not path:
            continue
        try:
            record = source_file_record(path)
        except Exception:       # noqa: BLE001 - 源文件不可读时仍写日志
            record = {"path": os.path.abspath(path)}
        lines.append("      path  : %s" % record.get("path", path))
        if record.get("size") is not None:
            lines.append("      size  : %s bytes" % record["size"])
        if record.get("mtime") is not None:
            try:
                stamp = datetime.fromtimestamp(
                    float(record["mtime"])).strftime("%Y-%m-%d %H:%M:%S")
                lines.append("      mtime : %s" % stamp)
            except (TypeError, ValueError, OSError):
                pass
        if record.get("sha256"):
            lines.append("      sha256: %s" % record["sha256"])
    lines.append("")
    if app.data.dataset is not None:
        lines.append("%s: %s   (%d wavelengths x %d delays)" % (
            table["log_dataset"], app.data.dataset.name,
            np.asarray(app.data.dataset.wavelengths).size,
            np.asarray(app.data.dataset.times).size))
        lines.append("")
    view_ops = tuple(VIEW_OPS)
    data_steps = [step for step in app.pipeline
                  if step.get("op") not in view_ops]
    view_steps = [step for step in app.pipeline
                  if step.get("op") in view_ops]
    lines.append("%s (%d)" % (table["log_steps"], len(data_steps)))
    if not data_steps:
        lines.append("  " + table["log_none"])
    for index, step in enumerate(data_steps, 1):
        params = (step.get("params")
                  if isinstance(step.get("params"), dict) else {})
        lines.append("  [%d] %s (%s)" % (
            index, PIPELINE_OP_LABELS.get(step.get("op"), step.get("op")),
            step.get("id")))
        lines.append("      summary: %s"
                     % pipeline_helpers.step_summary(step))
        lines.append("      inputs : %s" % ", ".join(
            str(value) for value in (step.get("inputs") or [])))
        lines.append("      params : %s" % json.dumps(
            params, ensure_ascii=False, sort_keys=True))
        verify = step.get("verify") or {}
        if verify.get("sha256"):
            lines.append("      sha256 : %s" % verify["sha256"])
    lines.append("")
    lines.append("%s (%d)" % (table["log_views"], len(view_steps)))
    if not view_steps:
        lines.append("  " + table["log_none"])
    for index, step in enumerate(view_steps, 1):
        params = (step.get("params")
                  if isinstance(step.get("params"), dict) else {})
        lines.append("  [%d] %s (%s)  %s" % (
            index, PIPELINE_OP_LABELS.get(step.get("op"), step.get("op")),
            step.get("id"),
            json.dumps(params, ensure_ascii=False, sort_keys=True)))
    lines.append("")
    lines.append(table["log_replay"])
    lines.append("  " + table["log_replay_hint"])
    lines.append("  " + table["log_source_note"])
    # v3.7.0：新增的批处理 / 操作日志区块附加在 v1 日志末尾，
    # 旧日志的 v1 oracle 前缀保持不变。
    batches = [record for record in app.state.pipeline.batches
               if isinstance(record, dict)]
    lines.append("")
    lines.append("BATCH RUNS (%d)" % len(batches))
    if not batches:
        lines.append("  " + table["log_none"])
    for record in batches[-10:]:
        lines.append("  [%s] %s  %s" % (
            str(record.get("created_at") or ""),
            record.get("id") or "?",
            batch_core.summarize_batch_record(record)))
        for row in (record.get("rows") or [])[:40]:
            options = record.get("options") or {}
            target = row.get("target")
            if not target and not options.get("write_csv"):
                target = "workspace"
            lines.append("      %s  bg=%s  chirp=%s  -> %s  %s" % (
                os.path.basename(str(row.get("data") or "?")),
                batch_core.background_summary(row, app.pipeline),
                row.get("chirp") if row.get("chirp") is not None
                else "recorded",
                target or "-",
                "ok" if row.get("ok")
                else ("FAILED: %s" % (row.get("error") or ""))))
    lines.append("")
    recent = app.state.journal[-200:]
    heading = "OPERATION JOURNAL"
    if len(app.state.journal) > len(recent):
        heading += " (last %d of %d entries)" % (
            len(recent), len(app.state.journal))
    lines.append(journal_core.journal_text(recent, heading=heading))
    return "\n".join(lines) + "\n"


def write_operation_log(app, output_path):
    """Write the processing log next to a saved file; never raise."""
    try:
        stem, _ext = os.path.splitext(output_path)
        log_path = stem + "_log.txt"
        with open(log_path, "w", encoding="utf-8") as handle:
            handle.write(app._operation_log_text(output_path))
        return log_path
    except Exception:       # noqa: BLE001 - 日志失败不能破坏成功保存
        return None


def toast_saved(app, message, path=None, duration=2500):
    """Write a companion processing log when path is given and show a toast."""
    log_path = app._write_operation_log(path) if path else None
    if log_path:
        table = L.get(app.lang) or L["EN"]
        message += "\n" + table["toast_log_saved"].format(path=log_path)
        duration = max(duration, 4000)
    app.show_toast(message, duration=duration)
    return log_path


def write_recorded_curve(path, dataset, recipe):
    """Rebuild one curve from its extraction recipe and write a 2-column CSV."""
    x, y = pipeline_helpers.rebuild_curve(dataset, recipe)
    axis = "time_ps" if recipe["profile"] == "tr" else "wavelength_nm"
    value = "normalized" if recipe.get("factor") is not None else "deltaA"
    np.savetxt(str(path), np.column_stack([x, y]), delimiter=",",
               header="%s,%s" % (axis, value), comments="", fmt="%.8g")


def export_recorded_curve(app, entry):
    """Export a previously recorded curve extraction to CSV."""
    params = entry.get("params") or {}
    recipe = params.get("extraction") or {}
    dataset = next((item for item in app.data.files
                    if item.node_id == recipe.get("target")), None)
    if dataset is None:
        app.show_toast("The recorded input is unavailable in this project.")
        return None
    default_name = os.path.splitext(
        os.path.basename(params.get("path") or "recorded_curve.csv"))[0]
    path = app._ask_save_path("Export Recorded Curve",
                              default_name + "_rebuilt.csv",
                              getattr(app, "CSV_FILTER", CSV_FILTER), ".csv")
    if not path:
        return None
    try:
        ensure_not_source_file(path, [item.path for item in app.data.files
                                      if not item.is_derived and item.path])
        app._write_recorded_curve(path, dataset, recipe)
    except (IndexError, KeyError, OSError, TypeError, ValueError) as exc:
        from PySide6 import QtWidgets

        QtWidgets.QMessageBox.warning(app, "Export Recorded Curve", str(exc))
        return None
    app._journal("export", "export_recorded_curve", "Exported recorded curve",
                 {"path": os.path.abspath(str(path)), "extraction": recipe},
                 targets=app._file_targets([path]))
    return str(path)


def export_spectrum(app, path=None):
    """Export the active spectrum to CSV, preserving normalization if active."""
    if app.data.dataset is None:
        app.show_toast("Export Current Spectrum: open a CSV file first.")
        return None
    dataset = app.data.dataset
    wavelengths = np.asarray(dataset.wavelengths, dtype=float)
    time_value = float(np.asarray(dataset.times, dtype=float)[app.data.t_idx])
    default_name = ("%s_spectrum_t%.2fps.csv"
                    % (os.path.splitext(dataset.name)[0], time_value))
    if path is None:
        path = app._ask_save_path(
            "Export Current Spectrum", default_name,
            getattr(app, "CSV_FILTER", CSV_FILTER), ".csv")
    if not path:
        return None
    recipe = app._curve_recipe_with_factor(app._current_curve_recipe("bl"))
    app._write_recorded_curve(path, dataset, recipe)
    app._push_undo("Export Spectrum")
    app._record_data_selection("bl", "exported")
    app._journal("export", "export_spectrum", "Exported current spectrum",
                 {"path": os.path.abspath(str(path)),
                  "time_ps": time_value,
                  "extraction": recipe,
                  "points": int(wavelengths.size)},
                 targets=app._file_targets([path]))
    return str(path)


def export_kinetics(app, path=None):
    """Export the active kinetics trace to CSV."""
    if app.data.dataset is None:
        app.show_toast("Export Current Kinetics: open a CSV file first.")
        return None
    dataset = app._tr_view_dataset() or app.data.dataset
    default_name = "%s_kinetics.csv" % os.path.splitext(dataset.name)[0]
    if path is None:
        path = app._ask_save_path(
            "Export Current Kinetics", default_name,
            getattr(app, "CSV_FILTER", CSV_FILTER), ".csv")
    if not path:
        return None
    times = app._current_tr_times()
    recipe = app._curve_recipe_with_factor(app._current_curve_recipe("tr"))
    app._write_recorded_curve(path, dataset, recipe)
    app._push_undo("Export Kinetics")
    app._record_data_selection("tr", "exported")
    wavelength = float(np.asarray(dataset.wavelengths, dtype=float)[
        int(app._tr_wl_index() or 0)])
    app._journal("export", "export_kinetics", "Exported current kinetics",
                 {"path": os.path.abspath(str(path)),
                  "wavelength_nm": wavelength,
                  "extraction": recipe,
                  "points": int(np.asarray(times).size)},
                 targets=app._file_targets([path]))
    return str(path)


def export_full_dataset(app, path=None):
    """Export the full active dataset matrix CSV and companion log."""
    if app.data.dataset is None:
        app.show_toast("Export Full Dataset: open a CSV file first.")
        return None
    dataset = app.data.dataset
    default_name = "%s_full.csv" % os.path.splitext(dataset.name)[0]
    if path is None:
        path = app._ask_save_path(
            "Export Full Dataset", default_name,
            getattr(app, "CSV_FILTER", CSV_FILTER), ".csv")
    if not path:
        return None
    write_dataset_csv(str(path), dataset)
    app._toast_saved("Exported full dataset: " + str(path), path=str(path))
    app._journal("export", "export_full_dataset",
                 "Exported full dataset",
                 {"path": os.path.abspath(str(path)),
                  "target": dataset.node_id,
                  "shape": [int(np.asarray(dataset.wavelengths).size),
                            int(np.asarray(dataset.times).size)]},
                 targets=app._file_targets([path]))
    return str(path)


def export_state(app):
    """Build the pure-data ExportState consumed by ui_qt.export_figs."""
    from . import export_figs

    state_cls = getattr(export_figs, "ExportState", None)
    if state_cls is None:
        raise RuntimeError("ui_qt.export_figs.ExportState is not available")
    # export_figs 提供 from_app_state：字段名与 AppState 分组对齐，这里只补
    # Qt 侧独有/派生字段（Plot Style 占位、chirp 动力学模式）。
    from_app_state = getattr(state_cls, "from_app_state", None)
    overlays_fn = getattr(app, "_active_kinetics_fit_overlays", None)
    overlays = tuple(overlays_fn()) if callable(overlays_fn) else ()
    if callable(from_app_state):
        return from_app_state(
            app.state,
            plot_theme=app.plot_style,
            chirp_kinetics_mode=app.chirp_kinetics_mode,
            kinetics_norm=normalization_mod.copy_state(app.kinetics_norm),
            spectrum_norm=normalization_mod.copy_state(app.spectrum_norm),
            tr_fit_overlays=overlays)
    values = {
        "dataset": app.data.dataset,
        "wl_idx": app.data.wl_idx or 0,
        "t_idx": app.data.t_idx or 0,
        "unit_scale": app.view.unit_scale,
        "wl_mode": app.view.wl_mode,
        "cmap_name": app.view.cmap_name,
        "vmin": app.ranges.vmin,
        "vmax": app.ranges.vmax,
        "plot_theme": app.plot_style,
        "lang": app.lang,
        "retained": list(app.retained.curves),
        "retained_bl": list(app.retained.spectra),
        "tr_scale": app.view.tr_scale,
        "heatmap_time_scale": app.view.heatmap_time_scale,
        "linlog_threshold_ps": float(getattr(app.view, "linlog_threshold_ps", 1.0)),
        "tr_plot_style": app.view.tr_plot_style,
        "tr_hidden": set(app.retained.tr_hidden),
        "bl_hidden": set(app.retained.bl_hidden),
        "tr_selected": set(app.retained.tr_selected),
        "bl_selected": set(app.retained.bl_selected),
        "show_current_tr": bool(app.view.show_current_tr),
        "show_current_bl": bool(app.view.show_current_bl),
        "spectrum_norm": normalization_mod.copy_state(app.spectrum_norm),
    }
    fields = getattr(state_cls, "__dataclass_fields__", None)
    if fields:
        values = {key: value for key, value in values.items()
                  if key in fields}
    return state_cls(**values)


def export_figures(app):
    """Return {'heat': Figure, 'tr': Figure, 'bl': Figure} from export_figs."""
    from . import export_figs

    state = app._export_state()
    render_all = getattr(export_figs, "render_all", None)
    if render_all is None:
        raise RuntimeError("ui_qt.export_figs.render_all is not available")
    return render_all(state)


def figure_from_map(figures, plot_key):
    """Resolve a rendered Matplotlib figure from a plot-key map."""
    candidates = {
        "heatmap": ("heat", "heatmap"),
        "kinetics": ("tr", "kinetics"),
        "spectrum": ("bl", "spectrum"),
    }.get(plot_key, (plot_key,))
    for key in candidates:
        if key in figures:
            return figures[key]
    return None


def figure_png_bytes(figure, dpi=180):
    """Render one Matplotlib figure to PNG bytes."""
    from . import export_figs

    renderer = getattr(export_figs, "figure_png_bytes", None)
    if callable(renderer):
        return renderer(figure, dpi=dpi)
    buffer = io.BytesIO()
    figure.savefig(buffer, format="png", dpi=dpi,
                   bbox_inches="tight",
                   facecolor=figure.get_facecolor())
    return buffer.getvalue()


def plot_png_bytes(app, plot_key):
    """Render one plot to PNG bytes without interactive locator overlays."""
    if app.data.dataset is None:
        return None
    figures = app._export_figures()
    figure = app._figure_from_map(figures, plot_key)
    if figure is None:
        return None
    return app._figure_png_bytes(figure, dpi=180)


def collect_plot_pngs(app):
    """Return the three current quadrant plots in PPT column order."""
    images = [app._plot_png_bytes(key)
              for key in ("heatmap", "kinetics", "spectrum")]
    return [image for image in images if image]


def render_plot_view(app, plot_key):
    """Render the visible axes of one panel using the image export style."""
    from . import export_figs
    from .plotting import plot_to_data_y

    panel, render = {
        "heatmap": (app.heat_panel, export_figs.render_heat),
        "kinetics": (app.tr_panel, export_figs.render_tr),
        "spectrum": (app.bl_panel, export_figs.render_bl),
    }[plot_key]
    xlim, ylim = panel.view_box.viewRange()
    t_lin = float(getattr(app.view, "linlog_threshold_ps", 1.0))
    # Qt uses log10 / u coordinates on logarithmic / lin-log axes; Matplotlib takes ps.
    if plot_key == "heatmap":
        ylim = plot_to_data_y(ylim, app.view.heatmap_time_scale,
                              linlog_threshold_ps=t_lin)
    elif plot_key == "kinetics":
        xlim = plot_to_data_y(xlim, app.view.tr_scale,
                              linlog_threshold_ps=t_lin)
    figure = render(app._export_state())
    axes = figure.axes[0]
    axes.set_xlim(*xlim)
    axes.set_ylim(*ylim)
    return figure


def save_plot_image(app, plot_key, png_only=True, path=None, *,
                    current_view=False):
    """Save one plot image (PNG/PDF/SVG)."""
    if app.data.dataset is None:
        app.show_toast("Save Image: open a CSV file first.")
        return None
    suffixes = {"heatmap": "heatmap", "kinetics": "kinetics",
                "spectrum": "spectrum"}
    if plot_key not in suffixes:
        return None
    suffix = suffixes[plot_key]
    default_name = "%s_%s.png" % (app._default_dataset_stem(), suffix)
    if path is None:
        filters = (getattr(app, "PNG_FILTER", PNG_FILTER) if png_only
                   else getattr(app, "IMAGE_FILTER", IMAGE_FILTER))
        path = app._ask_save_path("Save %s Image" % suffix.title(),
                                  default_name, filters, ".png")
    if not path:
        return None
    try:
        if current_view:
            figure = app._render_plot_view(plot_key)
        else:
            figure = app._figure_from_map(app._export_figures(), plot_key)
        if figure is None:
            raise RuntimeError("plot renderer is not available")
        extension = os.path.splitext(str(path))[1].lower()
        if extension in ("", ".png"):
            import importlib

            export_figs = importlib.import_module(f"{__package__}.export_figs")

            dpi = getattr(export_figs, "HEATMAP_PNG_DPI", 300)
            png = app._figure_png_bytes(figure, dpi=dpi)
            with open(str(path), "wb") as handle:
                handle.write(png)
        else:
            figure.savefig(str(path), dpi=300, bbox_inches="tight",
                           facecolor=figure.get_facecolor())
        table = L.get(app.lang) or L["EN"]
        app._toast_saved(
            table["toast_image_saved"].format(path=str(path)),
            path=str(path))
        app._journal("export", "save_image", "Saved %s image" % suffix,
                     {"path": os.path.abspath(str(path)),
                      "plot": plot_key},
                     targets=app._file_targets([path]))
        return str(path)
    except Exception as exc:        # noqa: BLE001 - 用户可见的错误
        from PySide6 import QtWidgets

        QtWidgets.QMessageBox.critical(
            app, "Save Image", "Unable to save image:\n%s" % exc)
        return None


def copy_plot_image(app, plot_key):
    """Render the active panel view and copy it to the system clipboard."""
    if app.data.dataset is None:
        return
    from PySide6 import QtGui, QtWidgets

    try:
        from .export_figs import HEATMAP_PNG_DPI

        figure = app._render_plot_view(plot_key)
        png = app._figure_png_bytes(figure, dpi=HEATMAP_PNG_DPI)
        image = QtGui.QImage.fromData(png)
        if image.isNull():
            raise ValueError("PNG decoding failed")
        QtWidgets.QApplication.clipboard().setImage(image)
    except Exception as exc:        # noqa: BLE001 - 用户可见的错误
        QtWidgets.QMessageBox.critical(
            app, ui_text(app.lang, "copy_plot_image"),
            ui_text(app.lang, "copy_plot_image_error").format(error=exc))
    else:
        app.show_toast(ui_text(app.lang, "toast_plot_image_copied"))


def save_heatmap_image(app, path=None):
    """Save the heatmap plot in PNG/PDF/SVG format."""
    return app._save_plot_image("heatmap", png_only=False, path=path)


def export_plots_to_new_ppt(app, path=None):
    """Create a new presentation containing the three current plots."""
    if app.data.dataset is None:
        app.show_toast("Export PPT: open a CSV file before exporting plots.")
        return None
    default_name = "%s_plots.pptx" % app._default_dataset_stem()
    if path is None:
        path = app._ask_save_path(
            "Export Plots to New PowerPoint", default_name,
            getattr(app, "PPTX_FILTER", PPTX_FILTER), ".pptx")
    if not path:
        return None
    if not str(path).lower().endswith(".pptx"):
        path = str(path) + ".pptx"
    try:
        images = app._collect_plot_pngs()
        if len(images) != 3:
            raise RuntimeError(
                "The three plot panels are not available yet.")
        _ppt_write_new(str(path), images)
        table = L.get(app.lang) or L["EN"]
        app._toast_saved(
            table["toast_ppt_new"].format(path=str(path)),
            path=str(path))
        app._journal("export", "export_ppt_new",
                     "Created PowerPoint with 3 plots",
                     {"path": os.path.abspath(str(path))},
                     targets=app._file_targets([path]))
        return str(path)
    except Exception as exc:        # noqa: BLE001
        from PySide6 import QtWidgets

        QtWidgets.QMessageBox.critical(
            app, "Export PPT",
            "Unable to create presentation:\n%s" % exc)
        return None


def export_plots_to_existing_ppt(app, path=None):
    """Append a slide containing the three current plots to a PPTX."""
    if app.data.dataset is None:
        app.show_toast("Export PPT: open a CSV file before exporting plots.")
        return None
    if path is None:
        path = app._ask_open_path("Append Plots to Existing PowerPoint",
                                  getattr(app, "PPTX_FILTER", PPTX_FILTER))
    if not path:
        return None
    try:
        images = app._collect_plot_pngs()
        if len(images) != 3:
            raise RuntimeError(
                "The three plot panels are not available yet.")
        _ppt_append_slide(str(path), images)
        table = L.get(app.lang) or L["EN"]
        app._toast_saved(
            table["toast_ppt_added"].format(path=str(path)),
            path=str(path))
        app._journal("export", "export_ppt_append",
                     "Appended a plot slide to PowerPoint",
                     {"path": os.path.abspath(str(path))},
                     targets=app._file_targets([path]))
        return str(path)
    except Exception as exc:        # noqa: BLE001
        from PySide6 import QtWidgets

        QtWidgets.QMessageBox.critical(
            app, "Export PPT",
            "Unable to append presentation:\n%s" % exc)
        return None
