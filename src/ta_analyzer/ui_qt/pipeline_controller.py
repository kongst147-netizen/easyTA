# -*- coding: utf-8 -*-
"""Dataset grouping, pipeline replay/recording, batch workflows, and multi-file combine controller."""
import json
import os

import numpy as np

from ..core import batch as batch_core
from ..core import journal as journal_core
from ..core.data import Dataset, write_dataset_csv
from ..core.kernel import (
    PIPELINE_OP_LABELS,
    TIME_AXIS_TOLERANCE_PS,
    VIEW_OPS,
    check_grid,
    ensure_not_source_file,
    json_safe,
)
from ..core.ops import run_pipeline_op
from ..core.pipeline import apply_pipeline_steps, dataset_from_op_result
from ..io import prefs as prefs_mod
from ..io.sources import source_file_record
from . import normalization as normalization_mod
from . import pipeline as pipeline_helpers
from .strings import ui_text


def dataset_groups(app):
    """Return collapsible dataset groups as [(head_idx, [member_indices...]), ...]."""
    index_of = {id(dataset): position
                for position, dataset in enumerate(app.data.files)}
    chain_files = [dataset for dataset in app.data.files
                   if not getattr(dataset, "batch_source", None)]
    chain_index_of = {id(dataset): position
                      for position, dataset in enumerate(chain_files)}
    ordered = []
    position_of = {}
    try:
        pairs = pipeline_helpers.group_datasets(chain_files, app.pipeline)
    except Exception:                   # noqa: BLE001
        pairs = []
    for head, members in pairs:
        chain_indices = {chain_index_of[id(item)] for item in members
                         if id(item) in chain_index_of}
        head_local = chain_index_of.get(id(head))
        if head_local is None or len(chain_indices) < 2:
            continue
        head_index = index_of[id(chain_files[head_local])]
        others = sorted((index_of[id(chain_files[local])]
                         for local in chain_indices if local != head_local),
                        reverse=True)
        entry = [head_index, [head_index] + others]
        ordered.append(entry)
        for member in entry[1]:
            position_of[member] = entry
    by_node = {}
    for index, dataset in enumerate(app.data.files):
        node = str(getattr(dataset, "node_id", "") or "")
        if node:
            by_node[node] = index
    children = {}
    for index, dataset in enumerate(app.data.files):
        batch_source = getattr(dataset, "batch_source", None)
        if not batch_source:
            continue
        parent = str(getattr(dataset, "parent_id", "") or "")
        parent_index = by_node.get(batch_source, by_node.get(parent))
        if parent_index is None or parent_index == index:
            continue
        children.setdefault(parent_index, []).append(index)
    for parent_index, kids in children.items():
        entry = position_of.get(parent_index)
        if entry is None:
            entry = [parent_index, [parent_index]]
            ordered.append(entry)
        members = entry[1] + kids
        source_id = app.data.files[parent_index].node_id
        for kid in reversed(kids):
            result = app.data.files[kid]
            if result.op == "chirp_correct" and result.batch_source == source_id:
                entry[0] = kid
                bg_index = by_node.get(result.parent_id)
                intermediates = [bg_index] if bg_index in kids else []
                members = [kid] + intermediates + [parent_index] + members
                break
        entry[1] = list(dict.fromkeys(members))
        for member in entry[1]:
            position_of[member] = entry
    return [(entry[0], entry[1]) for entry in ordered
            if len(entry[1]) >= 2]


def sync_file_list(app):
    """Synchronize the bottom-right dataset list widget and colormap selector."""
    current_index = None
    if app.data.dataset is not None:
        for index, dataset in enumerate(app.data.files):
            if dataset is app.data.dataset:
                current_index = index
                break
    app.controls_panel.set_files(app.data.files, current_index,
                                 groups=app._dataset_groups())
    app.controls_panel.set_cmap(app.view.cmap_name)


def on_file_selected(app, index):
    """Switch active heatmap/spectrum dataset while keeping TR independent."""
    if app._syncing_file_list:
        return
    if 0 <= int(index) < len(app.data.files):
        if app.data.files[int(index)] is not app.data.dataset:
            app.set_current(int(index), keep_tr=True)


def add_batch_results(app, results):
    """Add processed batch results to the main dataset list."""
    pairs = []
    for entry in results or ():
        if isinstance(entry, (tuple, list)) and len(entry) == 2:
            pairs.append((entry[0], str(entry[1] or "")))
        elif entry is not None:
            pairs.append((entry, ""))
    items = [dataset for dataset, _source in pairs if dataset is not None]
    if not items:
        return 0
    by_path = {}
    for item in app.data.files:
        path = getattr(item, "path", None)
        if path and not getattr(item, "is_derived", False):
            by_path[os.path.normcase(os.path.abspath(str(path)))] = item
    for dataset, source in pairs:
        try:
            dataset.is_derived = True
            dataset.node_id = app._new_node_id("n")
        except Exception:               # noqa: BLE001
            pass
        if not source:
            continue
        key = os.path.normcase(os.path.abspath(str(source)))
        parent = by_path.get(key)
        if parent is None:
            continue
        try:
            dataset.parent_id = app._ensure_node_id(parent)
            dataset.batch_source = str(source)
        except Exception:               # noqa: BLE001
            pass
    app._push_undo("Run Batch (Workspace)")
    first_index = len(app.data.files)
    app.data.files.extend(items)
    app._sync_file_list()
    app.set_current(first_index)
    return len(items)


def journal(app, kind, action, label, params=None, targets=None,
            status="ok", detail="", refresh=True):
    """Append one operation-journal entry without breaking the triggering action."""
    try:
        entry = journal_core.new_entry(
            kind, action, label, params=params, targets=targets,
            status=status, detail=detail)
        journal_core.append_entry(app.state.journal, entry)
    except Exception:                   # noqa: BLE001
        return None
    if refresh:
        app._refresh_pipeline_history()
    return entry


def refresh_pipeline_history(app):
    """Refresh the History tab of an open PipelinePanel."""
    panel = getattr(app, "_pipeline_dialog", None)
    if panel is None or not panel.isVisible():
        return
    try:
        panel.refresh_history()
    except Exception:                   # noqa: BLE001
        pass


def file_targets(paths, kind="file"):
    """Build normalized journal target entries for file paths."""
    targets = []
    for path in paths or ():
        if not path:
            continue
        targets.append({"kind": kind, "ref": os.path.abspath(str(path)),
                        "name": os.path.basename(str(path))})
    return targets


def dataset_target(dataset):
    """Build a journal target entry for a Dataset object."""
    return {"kind": "dataset", "ref": dataset.node_id, "name": dataset.name}


def journal_entries(app):
    """Return a validated copy of the operation journal."""
    return journal_core.entries_from_payload(app.state.journal)


def clear_journal(app, confirm=True):
    """Clear the recorded operation journal after optional confirmation."""
    count = len(app.state.journal)
    if not count:
        return 0
    if confirm:
        from PySide6 import QtWidgets

        if QtWidgets.QMessageBox.question(
                app, "Operation Journal",
                "Clear the recorded operation journal?") != \
                QtWidgets.QMessageBox.Yes:
            return 0
    app.state.journal = []
    app._journal("project", "clear_journal", "Operation journal cleared")
    return count


def save_journal(app, path=None):
    """Write the operation journal as a UTF-8 text file."""
    if path is None:
        path = app._ask_save_path(
            "Save Operation Journal", "operation-journal.txt",
            "Text files (*.txt);;All files (*.*)", ".txt")
    if not path:
        return None
    try:
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(journal_core.journal_text(app.state.journal))
    except OSError as exc:
        app.show_toast("Journal save failed: %s" % exc)
        return None
    app._journal("export", "save_journal", "Saved operation journal",
                 {"path": os.path.abspath(str(path))},
                 targets=app._file_targets([path]))
    return str(path)


def batch_records(app):
    """Return deep copies of recorded batch runs (oldest first)."""
    return json.loads(json.dumps(
        [record for record in app.state.pipeline.batches
         if isinstance(record, dict)]))


def last_batch_record(app):
    """Return a deep copy of the most recent batch record, or None."""
    records = app.state.pipeline.batches
    if not records:
        return None
    return json.loads(json.dumps(records[-1]))


def restore_batch_record(record):
    """Turn one batch record back into rows + options for re-use."""
    record = record if isinstance(record, dict) else {}
    rows = []
    for row in record.get("rows") or []:
        try:
            rows.append(batch_core.normalize_row(row))
        except ValueError:
            if not isinstance(row, dict):
                continue
            fallback = dict(row)
            fallback.setdefault("bg_mode", "recorded")
            fallback.setdefault("bg", "")
            fallback.setdefault("first_n", None)
            fallback.setdefault("chirp", None)
            fallback.setdefault("out", "")
            rows.append(fallback)
    options = batch_core.normalize_options(record.get("options"))
    options["outdir"] = ""
    return {"rows": rows, "options": options,
            "chirp_step": record.get("chirp_step")}


def clear_batch_history(app, confirm=True):
    """Clear recorded batch runs after optional confirmation."""
    count = len(app.state.pipeline.batches)
    if not count:
        return 0
    if confirm:
        from PySide6 import QtWidgets

        if QtWidgets.QMessageBox.question(
                app, "Batch History",
                "Clear the recorded batch runs?") != \
                QtWidgets.QMessageBox.Yes:
            return 0
    app.state.pipeline.batches = []
    app._journal("batch", "clear_history", "Batch history cleared")
    return count


def store_batch_record(app, record):
    """Append one batch run record to workspace pipeline state."""
    app.state.pipeline.batches.append(record)


def chirp_references(app):
    """Return recorded chirp fits with stable ids and source file metadata."""
    nodes = {item.node_id: item for item in app.data.files if item.node_id}
    references = []
    for choice in batch_core.chirp_curve_choices(app.pipeline):
        step = app.pipeline[choice["step"] - 1]
        params = step.get("params") or {}
        if params.get("batch_reference"):
            continue
        source = nodes.get(next(iter(step.get("inputs") or []), None))
        root = source
        while getattr(root, "parent_id", None) in nodes:
            root = nodes[root.parent_id]
        name = getattr(root, "name", None) or "Chirp"
        label = "%s · %s" % (name, choice["id"])
        bounds = choice["wl_bounds"]
        if bounds:
            label += " · %.6g–%.6g nm" % tuple(bounds)
        references.append({
            "id": choice["id"], "label": label,
            "source": getattr(root, "path", "") or "",
            "params": json_safe(params),
        })
    return references


def add_shared_chirp_results(app, results):
    """Append shared-chirp batch result chains and record steps."""
    chains = [item["chain"] for item in results if item.get("chain")]
    if not chains:
        return 0
    app._push_undo("Batch Apply Chirp")
    sources = {
        batch_core._path_key(item.path): item for item in app.data.files
        if not item.is_derived and item.path
    }
    last = None
    for source, steps, created in chains:
        key = batch_core._path_key(source.path)
        parent = sources.get(key)
        if parent is None:
            parent = sources[key] = source
            source.source_record = source_file_record(source.path)
            app.data.files.append(source)
            app._ensure_node_id(source)
            app._journal("input", "read_batch_source", "Read batch target",
                         targets=app._file_targets([source.path])
                         + [app._dataset_target(source)], refresh=False)
        source_id = app._ensure_node_id(parent)
        for step, dataset in zip(steps, created):
            dataset.batch_source = source_id
            app.data.files.append(dataset)
            app._record_op(step["op"], [parent], step["params"],
                           dataset, refresh=False)
            parent = dataset
        last = parent
    app._apply_pipeline_display_modes()
    app.set_current(app.data.files.index(last))
    return len(chains)


def run_batch_workflow(app, rows, options, name="", progress=None,
                       reference=None):
    """Run the recorded pipeline (or shared chirp reference) over batch rows."""
    shared_chirp = None
    sources = None
    if reference is None:
        pipeline = list(app.pipeline or [])
    else:
        shared_chirp = json_safe(reference["params"])
        shared_chirp["batch_reference"] = {
            key: reference.get(key) for key in ("id", "label", "source")
        }
        pipeline = batch_core.shared_chirp_steps(shared_chirp)
        sources = {
            batch_core._path_key(item.path): item for item in app.data.files
            if not item.is_derived and item.path
        }
    rows = [dict(row) for row in (rows or []) if isinstance(row, dict)]
    if not rows:
        raise ValueError("Add at least one data file first.")
    options = batch_core.normalize_options(options)
    if not (options["write_csv"] or options["add_to_workspace"]
            or batch_core.averages_enabled(options)):
        raise ValueError("Choose CSV files, workspace datasets, or average curves.")
    if options["write_csv"]:
        outdir = options.get("outdir") or ""
        if not outdir or not os.path.isdir(outdir):
            raise ValueError("Choose an existing output folder for the CSV "
                             "output.")
        options["outdir"] = os.path.abspath(outdir)
    resolved = batch_core.resolve_average_ranges(pipeline, options)
    normalized = batch_core.normalize_rows(rows)
    chirp_values = {row.get("chirp") for row in normalized
                    if reference is None and row.get("chirp") is not None}
    chirp_step = next(iter(chirp_values)) if len(chirp_values) == 1 else None
    chirp_curve = (batch_core.chirp_curve(pipeline, chirp_step)
                   if chirp_step else None)
    try:
        result = batch_core.run_rows(
            normalized, pipeline, outdir=resolved.get("outdir") or None,
            options=resolved, progress=progress, shared_chirp=shared_chirp,
            sources=sources)
    except Exception as exc:
        record = batch_core.batch_record(
            {"results": [{"ok": False, "error": str(exc)}]
             * len(normalized),
             "written": [], "failed": [str(exc)], "datasets": [],
             "products": []},
            normalized, pipeline, resolved, name=name,
            record_id=batch_core.next_batch_id(
                app.state.pipeline.batches),
            chirp_step=chirp_step, chirp_curve=chirp_curve)
        if reference is not None:
            record["shared_chirp"] = json_safe(reference)
        app._store_batch_record(record)
        app._journal("batch", "run_batch_failed",
                     "Batch failed: %s" % (name or "run"),
                     {"record": record["id"], "error": str(exc)},
                     status="failed")
        raise
    pairs = []
    for item in result.get("results") or []:
        dataset = item.get("dataset")
        if item.get("ok") and dataset is not None:
            pairs.append((dataset, item.get("data") or ""))
    if reference is None:
        added = app.add_batch_results(pairs) if pairs else 0
    else:
        added = app._add_shared_chirp_results(result["results"])
    products = result.get("products") or []
    if products and app.data.dataset is None:
        app.load_paths([products[0]["source"]], show_errors=False)
    curves = app.add_batch_curves(products)
    record = batch_core.batch_record(
        result, normalized, pipeline, resolved, name=name,
        record_id=batch_core.next_batch_id(app.state.pipeline.batches),
        chirp_step=chirp_step, chirp_curve=chirp_curve)
    if reference is not None:
        record["shared_chirp"] = json_safe(reference)
    app._store_batch_record(record)
    app.state.pipeline.batch_options = resolved
    output_targets = app._file_targets(
        result["written"], "output" if reference is not None else "file")
    output_targets += app._file_targets(result["curve_files"], "output")
    detail = "; ".join(str(item) for item in (record.get("failed") or [])[:3])
    app._journal(
        "batch", "run_batch", "Batch: %s" % (name or record["id"]),
        {"record": record["id"], "rows": record["counts"]["rows"],
         "written": record["counts"]["written"],
         "curves": record["counts"]["curves"],
         "chirp_step": chirp_step,
         **({"reference": shared_chirp["batch_reference"]}
            if reference is not None else {}),
         "options": {
             "write_csv": resolved["write_csv"],
             "add_to_workspace": resolved["add_to_workspace"],
             "averages": {
                 kind: resolved["averages"][kind]["enabled"]
                 for kind in batch_core.AVERAGE_KINDS}}},
        targets=(app._file_targets(row["data"] for row in normalized)
                 + output_targets if reference is not None else output_targets),
        status="ok" if not record["failed"] else "skipped",
        detail=detail)
    return {"result": result, "record": record, "added": added,
            "curves": curves}


def last_average_ranges(app):
    """Return latest recorded average ranges from the pipeline."""
    return batch_core.last_average_ranges(app.pipeline)


def recipe_payload(app, rows, options, name="", chirp_step=None):
    """Build a portable batch recipe from panel rows and options."""
    rows = [dict(row) for row in (rows or []) if isinstance(row, dict)]
    if chirp_step in (None, ""):
        try:
            normalized = batch_core.normalize_rows(rows)
        except ValueError:
            normalized = rows
        chirps = {row.get("chirp") for row in normalized
                  if isinstance(row, dict)
                  and row.get("chirp") is not None}
        chirp_step = next(iter(chirps)) if len(chirps) == 1 else None
    return batch_core.recipe_from_rows(rows, app.pipeline, options,
                                       name=name, chirp_step=chirp_step)


def save_batch_recipe(app, path, rows, options, name="", chirp_step=None):
    """Serialize a batch recipe JSON file and journal the export."""
    recipe = app.recipe_payload(rows, options, name=name, chirp_step=chirp_step)
    path = batch_core.save_recipe(path, recipe)
    app._journal("recipe", "save_recipe", "Saved batch recipe",
                 {"path": str(path),
                  "rows": len(recipe.get("rows") or []),
                  "steps": len(recipe.get("pipeline") or [])},
                 targets=app._file_targets([path]))
    return str(path)


def load_batch_recipe(path):
    """Read and validate a batch recipe without applying it."""
    return batch_core.load_recipe(path)


def apply_batch_recipe(app, recipe, confirm=True):
    """Apply a loaded batch recipe: pipeline (confirmed) + rows + options."""
    recipe = batch_core.validate_recipe(recipe or {})
    pipeline = list(recipe.get("pipeline") or [])
    if pipeline and pipeline != app.pipeline:
        if app.pipeline and confirm:
            from PySide6 import QtWidgets

            if QtWidgets.QMessageBox.question(
                    app, "Batch Recipe",
                    "Replace the current %d recorded step(s) with the recipe's "
                    "%d step(s)?" % (len(app.pipeline), len(pipeline))) != \
                    QtWidgets.QMessageBox.Yes:
                return None
        app._push_undo("Apply Batch Recipe")
        app.pipeline = pipeline
        app._seed_node_ids([step.get("id") for step in pipeline])
        try:
            app.replay_pipeline(silent=True)
        except Exception as exc:       # noqa: BLE001
            app.show_toast(
                "Recipe loaded, but replay failed: %s" % exc, duration=5000)
    options = batch_core.normalize_options(recipe.get("options"))
    rows = batch_core.normalize_rows(recipe.get("rows") or [])
    app.state.pipeline.batch_options = options
    app._update_window_title()
    app._journal("recipe", "apply_recipe", "Applied batch recipe",
                 {"name": recipe.get("name") or "",
                  "rows": len(rows), "steps": len(pipeline),
                  "chirp_step": recipe.get("chirp_step")},
                 targets=app._file_targets(
                     [row.get("data") for row in rows]))
    return {"rows": rows, "options": options,
            "chirp_step": recipe.get("chirp_step")}


def selected_dataset_indices(app):
    """Return expanded dataset indices for deletion from the controls list."""
    panel = app.controls_panel
    try:
        indices = panel.selected_indices()
    except AttributeError:
        indices = []
    if not indices:
        current = panel.current_index()
        if current is not None:
            indices = [int(current)]
    if not indices and app.data.dataset is not None:
        indices = [index for index, item in enumerate(app.data.files)
                   if item is app.data.dataset]
    explicit = {int(index) for index in indices}
    expanded = set(explicit)
    for index in explicit:
        if not (0 <= index < len(app.data.files)):
            continue
        for member in panel.group_members(index) or (index,):
            if member in explicit or getattr(app.data.files[member],
                                             "is_derived", False):
                expanded.add(int(member))
    return sorted({int(index) for index in expanded
                   if 0 <= int(index) < len(app.data.files)})


def delete_selected_datasets(app, indices, confirm=True):
    """Remove selected datasets and dependent pipeline steps from the session."""
    targets = sorted({int(index) for index in (indices or ())
                      if 0 <= int(index) < len(app.data.files)})
    if not targets:
        return []
    datasets = [app.data.files[index] for index in targets]
    doomed = set()
    for dataset in datasets:
        doomed |= pipeline_helpers.removable_ids(
            {"id": app._ensure_node_id(dataset)}, app.pipeline)
    removed_steps = [step for step in app.pipeline
                     if str(step.get("id")) in doomed]
    if confirm:
        from PySide6 import QtWidgets

        names = "\n".join("  - %s" % getattr(item, "name", "")
                          for item in datasets[:6])
        if len(datasets) > 6:
            names += "\n  ... and %d more" % (len(datasets) - 6)
        extra = ""
        if removed_steps:
            extra = ("\n\n%d recorded pipeline step(s) that use these "
                     "data sets (and their dependents) will also be "
                     "removed." % len(removed_steps))
        if len(datasets) == 1:
            question = ("Remove the selected dataset from the list?"
                        "\n\n%s%s\n\nThe source file on disk is not "
                        "deleted." % (names, extra))
        else:
            question = ("Remove %d selected data sets from the list?"
                        "\n\n%s%s\n\nThe source files on disk are not "
                        "deleted." % (len(datasets), names, extra))
        answer = QtWidgets.QMessageBox.question(
            app, "Delete Dataset", question)
        if answer != QtWidgets.QMessageBox.Yes:
            return []
    app._push_undo("Delete %d Dataset(s)" % len(datasets)
                   if len(datasets) > 1 else "Delete Dataset")
    for index in reversed(targets):
        app.data.files.pop(index)
    if removed_steps:
        app.pipeline = [step for step in app.pipeline
                        if str(step.get("id")) not in doomed]
        try:
            app.replay_pipeline(silent=True)
        except Exception as exc:       # noqa: BLE001
            from PySide6 import QtWidgets

            QtWidgets.QMessageBox.critical(
                app, "Delete Dataset",
                "The recorded pipeline could not be replayed after "
                "removing these data sets:\n%s" % exc)
    remaining = len(app.data.files)
    if remaining:
        app.set_current(min(targets[0], remaining - 1))
    else:
        app.cancel_avg_band()
        app.data.dataset = None
        app.data.wl_idx = None
        app.data.t_idx = None
        app.view.show_crosshair = False
        app.ranges.vmin = None
        app.ranges.vmax = None
        app.ranges.tr_xlim = None
        app.ranges.tr_ylim = None
        app.ranges.bl_xlim = None
        app.ranges.bl_ylim = None
        app._sync_file_list()
        app.redraw_all()
    app._refresh_pipeline_panel()
    app._journal("pipeline", "remove_datasets", "Removed %d dataset(s)" %
                 len(datasets), targets=[app._dataset_target(item)
                                         for item in datasets])
    app._update_window_title()
    return datasets


def delete_selected_dataset(app, confirm=True):
    """Remove currently selected dataset(s) from the session list."""
    removed = app.delete_selected_datasets(
        app._selected_dataset_indices(), confirm=confirm)
    return removed[0] if removed else None


def record_op(app, op, inputs, params, dataset, refresh=True):
    """Append one pipeline record for a data-changing operation."""
    inputs = list(inputs)
    record = pipeline_helpers.record_op(
        op, inputs, params, dataset, app._node_seq, app._node_ids)
    app.pipeline.append(record)
    if refresh:
        app._refresh_pipeline_panel()
        app._sync_file_list()
    try:
        step_targets = [
            {"kind": "node", "ref": item.node_id, "name": item.name}
            for item in inputs + [dataset]]
        verify = record.get("verify") or {}
        app._journal(
            "pipeline", str(op),
            "%s (%s)" % (PIPELINE_OP_LABELS.get(op, op),
                         record.get("id")),
            params=record.get("params") or {},
            targets=step_targets,
            refresh=refresh,
            detail="output: %s   sha256: %s" % (
                getattr(dataset, "name", ""),
                str(verify.get("sha256") or "")[:12]))
    except Exception:                   # noqa: BLE001
        pass
    app._update_window_title()
    return record


def record_view_op(app, op, params, replace_existing=False, coalesce=True):
    """Log a view step with optional coalescing and deduplication."""
    safe_params = json_safe(params)
    if app.pipeline:
        last = app.pipeline[-1]
        if last.get("op") == op and last.get("params") == safe_params:
            return last
        if coalesce and last.get("op") == op:
            last["params"] = safe_params
            app._refresh_pipeline_panel()
            return last
        if replace_existing:
            updated = pipeline_helpers.view_records_replace(
                app.pipeline, op, params)
            if updated is not None:
                app._refresh_pipeline_panel()
                return updated
    record, _created = pipeline_helpers.record_view_op(
        op, params, app._node_seq, app._node_ids)
    app.pipeline.append(record)
    app._refresh_pipeline_panel()
    app._update_window_title()
    return record


def recorded_view_state(app):
    """Extract the latest view parameters recorded in the pipeline."""
    return pipeline_helpers.recorded_view_state(app.pipeline)


def kinetics_selection(app):
    """Snapshot current TR panel dataset and crosshair indices."""
    dataset = app._tr_view_dataset()
    if dataset is None:
        return None
    return {"node": dataset.node_id, "wl_idx": app._tr_wl_index(),
            "t_idx": app._tr_t_index()}


def restore_kinetics_selection(app, selection):
    """Restore independent TR panel dataset and crosshair indices."""
    if not isinstance(selection, dict) or not selection.get("node"):
        return
    for dataset in app.data.files:
        if dataset.node_id == selection["node"]:
            app.data.tr_dataset = dataset
            app.data.tr_wl_idx = selection.get("wl_idx")
            app.data.tr_t_idx = selection.get("t_idx")
            break


def _restore_norm_state(params, *, unit_suffix, default_coordinate_unit):
    """Reconstruct either a live normalization rule or legacy frozen state."""
    if not isinstance(params, dict):
        return normalization_mod.empty_state()
    mode = params.get("mode")
    if (mode not in normalization_mod.VALID_MODES
            or mode == normalization_mod.MODE_NONE):
        return normalization_mod.empty_state()

    factors = {}
    recorded = params.get("factors")
    if isinstance(recorded, dict):
        for curve, value in recorded.items():
            try:
                num = float(value)
            except (TypeError, ValueError):
                continue
            if np.isfinite(num) and num != 0.0:
                factors[str(curve)] = num
    if not factors:
        curve = params.get("curve")
        factor = params.get("factor")
        if curve is not None and factor is not None:
            try:
                num = float(factor)
            except (TypeError, ValueError):
                num = float("nan")
            if np.isfinite(num) and num != 0.0:
                factors[str(curve)] = num

    raw_unit = params.get("unit_scale")
    try:
        unit_scale = None if raw_unit is None else float(raw_unit)
    except (TypeError, ValueError):
        unit_scale = None
    if (unit_scale is not None
            and (not np.isfinite(unit_scale) or unit_scale <= 0.0)):
        unit_scale = None

    live = bool(params.get("live", False)) or mode in (
        normalization_mod.MODE_PEAK_RANGE,
        normalization_mod.MODE_PEAK_FULL,
        normalization_mod.MODE_WINDOW,
    )
    ref_label = params.get("reference_label") or params.get("label")

    if live:
        sign_mode = params.get("sign_mode")
        if sign_mode not in normalization_mod.VALID_SIGN_MODES:
            sign_mode = normalization_mod.SIGN_PRESERVE
        scope = params.get("scope")
        if scope not in normalization_mod.VALID_SCOPES:
            scope = (normalization_mod.SCOPE_SELECTED
                     if params.get("targets") else normalization_mod.SCOPE_ALL)
        targets = params.get("targets")
        if scope == normalization_mod.SCOPE_SELECTED and not targets and factors:
            targets = list(factors.keys())
        coordinate = None
        if mode == normalization_mod.MODE_TIME:
            raw_coord = params.get("coordinate")
            try:
                coordinate = None if raw_coord is None else float(raw_coord)
            except (TypeError, ValueError):
                coordinate = None
            if coordinate is None or not np.isfinite(coordinate):
                return normalization_mod.empty_state()
            fmt = "%.6g %s" if unit_suffix == "nm" else "%.4g %s"
            ref_label = ref_label or (fmt % (coordinate, unit_suffix))
        x_range = params.get("x_range")
        if mode in (normalization_mod.MODE_PEAK_RANGE,
                    normalization_mod.MODE_WINDOW):
            if not isinstance(x_range, (list, tuple)) or len(x_range) != 2:
                return normalization_mod.empty_state()
            try:
                lo = float(x_range[0])
                hi = float(x_range[1])
            except (TypeError, ValueError):
                return normalization_mod.empty_state()
            if not (np.isfinite(lo) and np.isfinite(hi)):
                return normalization_mod.empty_state()
            lo, hi = min(lo, hi), max(lo, hi)
            x_range = [lo, hi]
            ref_label = ref_label or normalization_mod.format_range_label(
                lo, hi, unit_suffix)
        return normalization_mod.make_rule_state(
            mode,
            sign_mode=sign_mode,
            scope=scope,
            targets=targets,
            coordinate=coordinate,
            x_range=x_range,
            label=ref_label,
            factors=factors,
            unit_scale=unit_scale,
            live=True,
        )

    if mode != normalization_mod.MODE_TIME:
        return normalization_mod.empty_state()
    raw_coord = params.get("coordinate")
    try:
        coordinate = None if raw_coord is None else float(raw_coord)
    except (TypeError, ValueError):
        coordinate = None
    if coordinate is None or not np.isfinite(coordinate) or not factors:
        return normalization_mod.empty_state()
    if unit_scale is None and default_coordinate_unit == "ps":
        unit_scale = 1.0
    fmt = "%.6g %s" if unit_suffix == "nm" else "%.4g %s"
    ref_label = ref_label or (fmt % (coordinate, unit_suffix))
    sign_mode = params.get("sign_mode")
    if sign_mode not in normalization_mod.VALID_SIGN_MODES:
        sign_mode = normalization_mod.SIGN_FLIP_POSITIVE
    scope = params.get("scope")
    if scope not in normalization_mod.VALID_SCOPES:
        scope = normalization_mod.SCOPE_SELECTED
    return normalization_mod.make_time_state(
        coordinate,
        ref_label,
        factors,
        unit_scale,
        sign_mode=sign_mode,
        scope=scope,
        targets=params.get("targets"),
        live=False,
    )


def restore_recorded_view_state(app, spectrum_selection=None,
                                kinetics_selection=None):
    """Restore the view records and the project's last spectrum selection."""
    app.spectrum_norm = normalization_mod.empty_state()
    if app.data.dataset is None:
        return
    spectrum_selection = (spectrum_selection
                          if isinstance(spectrum_selection, dict) else {})
    state = app._recorded_view_state()
    current_id = getattr(app.data.dataset, "node_id", None)
    for op, key, attribute in (("select_kinetics", "wavelength", "wl_idx"),
                               ("select_spectrum", "time", "t_idx")):
        params = state.get(op) or {}
        axis = np.asarray(
            getattr(app.data.dataset,
                    "wavelengths" if op == "select_kinetics" else "times"),
            dtype=float)
        index = spectrum_selection.get(attribute)
        if isinstance(index, int) and 0 <= index < axis.size:
            setattr(app.data, attribute, index)
            app.view.show_crosshair = True
            continue
        index = None
        target = params.get("target")
        if target and current_id and target == current_id:
            recorded = params.get("index")
            if isinstance(recorded, int) and 0 <= recorded < axis.size:
                index = recorded
        if index is None and params.get(key) is not None:
            index = int(np.argmin(np.abs(axis - float(params[key]))))
        if index is not None:
            setattr(app.data, attribute, index)
            app.view.show_crosshair = True
    app._pin_tr_view()
    app._restore_kinetics_selection(kinetics_selection)
    app.kinetics_norm = normalization_mod.empty_state()
    params = state.get("normalize_kinetics")
    if params and params.get("mode") not in (None, normalization_mod.MODE_NONE):
        target = params.get("target")
        if (kinetics_selection or not target or not current_id
                or target == current_id):
            app.kinetics_norm = _restore_norm_state(
                params, unit_suffix="ps", default_coordinate_unit="ps")
    app.spectrum_norm = normalization_mod.empty_state()
    params = state.get("normalize_spectrum")
    if (isinstance(params, dict) and params.get("coordinate_unit") == "nm"
            and params.get("mode") not in (None, normalization_mod.MODE_NONE)):
        app.spectrum_norm = _restore_norm_state(
            params, unit_suffix="nm", default_coordinate_unit="nm")
    flip_pref = getattr(app, "_norm_flip_pref", None)
    mode_pref = getattr(app, "_norm_mode_pref", None)
    range_pref = getattr(app, "_norm_range_pref", None)
    for which, norm_state in (("tr", app.kinetics_norm),
                              ("bl", app.spectrum_norm)):
        if not normalization_mod.is_active(norm_state):
            continue
        if isinstance(flip_pref, dict):
            flip_pref[which] = (
                norm_state.get("sign_mode")
                == normalization_mod.SIGN_FLIP_POSITIVE
            )
        if isinstance(mode_pref, dict):
            mode_pref[which] = norm_state.get(
                "mode", normalization_mod.MODE_TIME)
        if isinstance(range_pref, dict):
            xr = norm_state.get("x_range")
            if (norm_state.get("mode") == normalization_mod.MODE_WINDOW
                    and isinstance(xr, list) and len(xr) == 2):
                range_pref[which] = list(xr)
            else:
                range_pref[which] = None
    pre_view = getattr(app, "_pre_norm_view", None)
    if isinstance(pre_view, dict):
        pre_view["tr"] = None
        pre_view["bl"] = None
    app._update_selection_views()


def apply_op_result(app, result):
    """Append a pipeline result dataset to the file list and select it."""
    dataset = dataset_from_op_result(result)
    app.data.files.append(dataset)
    if result.get("chirp_kinetics_mode"):
        app.chirp_kinetics_mode = result["chirp_kinetics_mode"]
    if result.get("heatmap_mode"):
        app.view.heatmap_mode = (
            "individual" if result["heatmap_mode"] == "individual"
            else "common")
        app._sync_heatmap_actions()
    app.set_current(len(app.data.files) - 1)
    app._sync_file_list()
    app._update_window_title()
    return dataset


def pipeline_source_ids(app):
    """Return ordered source node IDs referenced by the current pipeline."""
    return pipeline_helpers.source_ids(app.pipeline)


def pipeline_suffix_chain(app):
    """Return filename suffix chain describing current pipeline steps."""
    return pipeline_helpers.suffix_chain(app.pipeline)


def pipeline_step_summary(app, step):
    """Format a human-readable summary string for one pipeline step."""
    return pipeline_helpers.step_summary(step)


def show_pipeline_panel(app, tab=None):
    """Open or focus the modeless Processing Pipeline panel."""
    from .panels.pipeline_panel import PipelinePanel

    if app._pipeline_dialog is None:
        app._pipeline_dialog = PipelinePanel(app)
    app._pipeline_dialog.refresh()
    if tab:
        try:
            app._pipeline_dialog.show_tab(tab)
        except Exception:               # noqa: BLE001
            pass
    if tab == "chirp":
        app._pipeline_dialog.chirp_batch.seed_selected()
    app._pipeline_dialog.show()
    app._pipeline_dialog.raise_()
    app._pipeline_dialog.activateWindow()
    return app._pipeline_dialog


def refresh_pipeline_panel(app):
    """Refresh an open PipelinePanel if still alive."""
    panel = getattr(app, "_pipeline_dialog", None)
    if panel is not None:
        try:
            panel.refresh()
        except RuntimeError:
            app._pipeline_dialog = None


def apply_pipeline_display_modes(app):
    """Restore chirp display modes from the last recorded chirp step."""
    modes = pipeline_helpers.display_modes(app.pipeline)
    app.chirp_kinetics_mode = modes["chirp_kinetics_mode"]
    app.view.heatmap_mode = modes["heatmap_mode"]
    app._sync_heatmap_actions()


def replay_pipeline(app, silent=False, keep_view=False):
    """Rebuild every derived dataset from source files and recorded steps."""
    sources = [item for item in app.data.files
               if not getattr(item, "is_derived", False)]
    if not app.pipeline:
        app._rebuild_retained_curves()
        if not keep_view:
            app.kinetics_norm = normalization_mod.empty_state()
            app.spectrum_norm = normalization_mod.empty_state()
            pre_view = getattr(app, "_pre_norm_view", None)
            if isinstance(pre_view, dict):
                pre_view["tr"] = None
                pre_view["bl"] = None
        app.data.files = sources
        if app.data.files:
            if not keep_view or app.data.dataset not in sources:
                app.set_current(len(app.data.files) - 1)
            else:
                app._sync_file_list()
                app.redraw_all()
        else:
            app.cancel_avg_band()
            app.data.dataset = None
            app._sync_file_list()
            app.redraw_all()
        app._refresh_pipeline_panel()
        if not silent:
            from PySide6 import QtWidgets

            QtWidgets.QMessageBox.information(
                app, "Pipeline",
                "There is no recorded pipeline to replay.")
        return None
    current_id = getattr(app.data.dataset, "node_id", None)
    selection = (app.data.wl_idx, app.data.t_idx)
    kinetics_selection = app._kinetics_selection() if keep_view else None
    display_modes = (app.chirp_kinetics_mode, app.view.heatmap_mode)
    node_map = {}
    for item in sources:
        node_map[app._ensure_node_id(item)] = item
    from PySide6 import QtCore, QtWidgets

    QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
    try:
        created, report = apply_pipeline_steps(
            node_map, app.pipeline, skip_missing=keep_view)
    except Exception as exc:          # noqa: BLE001
        if silent:
            raise
        QtWidgets.QMessageBox.critical(
            app, "Pipeline", "Replay failed:\n%s" % exc)
        return None
    finally:
        QtWidgets.QApplication.restoreOverrideCursor()
    app.data.files = sources + created
    unavailable = app._rebuild_retained_curves()
    app._apply_pipeline_display_modes()
    index = len(app.data.files) - 1
    if keep_view:
        index = next((i for i, item in enumerate(app.data.files)
                      if item.node_id == current_id), index)
    app.set_current(index)
    if (keep_view and app.data.dataset is not None
            and app.data.dataset.node_id == current_id):
        app.data.wl_idx, app.data.t_idx = selection
        app._restore_kinetics_selection(kinetics_selection)
        app.chirp_kinetics_mode, app.view.heatmap_mode = display_modes
        app._sync_heatmap_actions()
        app._update_selection_views()
    else:
        app._restore_recorded_view_state()
    app._sync_file_list()
    app.redraw_all()
    app._refresh_pipeline_panel()
    if not silent:
        app._show_pipeline_report(report)
        if unavailable:
            app.show_toast(
                "%d retained curve(s) kept from saved values; their "
                "recorded input is unavailable." % len(unavailable))
    return report


def show_pipeline_report(app, report, title="Pipeline Replay"):
    """Show the replay fingerprint verification report dialog."""
    exact = sum(1 for item in report if item["status"] == "exact")
    close = sum(1 for item in report if item["status"] == "close")
    changed = [item for item in report
               if item["status"] in ("differs", "shape-differs")]
    unknown = sum(1 for item in report
                  if item["status"] in ("no-record", "unchecked"))
    missing = sum(1 for item in report if item["status"] == "missing-input")
    lines = ["Replayed %d step(s)." % (len(report) - missing),
             "Bit-identical: %d    numerically close: %d    changed: %d"
             % (exact, close, len(changed))]
    if unknown:
        lines.append("Without a stored fingerprint: %d" % unknown)
    if missing:
        lines.append("Skipped because an input is missing: %d" % missing)
    if changed:
        lines.append("")
        lines.append("Steps whose result differs from the recording:")
        for item in changed:
            lines.append("  - %s (%s): %s" % (
                item["id"],
                PIPELINE_OP_LABELS.get(item["op"], item["op"]),
                item["status"]))
    lines.append("")
    lines.append("'close' means identical within 1e-9 relative tolerance; "
                 "'changed' means the input data or an algorithm differs "
                 "from the recording.")
    from PySide6 import QtWidgets

    dialog = QtWidgets.QDialog(app)
    dialog.setObjectName("pipeline_report_dialog")
    dialog.setWindowTitle(title)
    layout = QtWidgets.QVBoxLayout(dialog)
    text = QtWidgets.QPlainTextEdit("\n".join(lines), dialog)
    text.setObjectName("pipeline_report_text")
    text.setReadOnly(True)
    layout.addWidget(text, 1)
    buttons = QtWidgets.QDialogButtonBox(
        QtWidgets.QDialogButtonBox.Close, dialog)
    buttons.rejected.connect(dialog.close)
    layout.addWidget(buttons)
    dialog.resize(760, 480)
    dialog.show()
    return dialog


def remove_selected_pipeline_step(app, confirm=True):
    """Remove the selected pipeline step and its dependents, then replay."""
    panel = getattr(app, "_pipeline_dialog", None)
    index = panel.selected_index() if panel is not None else None
    if index is None or not (0 <= index < len(app.pipeline)):
        if confirm:
            from PySide6 import QtWidgets

            QtWidgets.QMessageBox.information(
                app, "Pipeline", "Select a step to remove.")
        return
    target = app.pipeline[index]
    doomed = {target.get("id")}
    changed = True
    while changed:
        changed = False
        for step in app.pipeline:
            if step.get("id") in doomed:
                continue
            if any(node in doomed for node in (step.get("inputs") or [])):
                doomed.add(step.get("id"))
                changed = True
    dependents = [step for step in app.pipeline
                  if step.get("id") in doomed and step is not target]
    if dependents and confirm:
        from PySide6 import QtWidgets

        if QtWidgets.QMessageBox.question(
                app, "Pipeline",
                "Removing this step also removes %d dependent step(s). "
                "Continue?" % len(dependents)) != \
                QtWidgets.QMessageBox.Yes:
            return
    app._push_undo("Remove Pipeline Step")
    removed_ids = sorted(str(value) for value in doomed)
    app.pipeline = [step for step in app.pipeline
                    if step.get("id") not in doomed]
    app.replay_pipeline(silent=True)
    app._update_window_title()
    app._journal("pipeline", "remove_step",
                 "Removed pipeline step %s" % target.get("id"),
                 {"removed": removed_ids,
                  "remaining": len(app.pipeline)},
                 targets=[{"kind": "node", "ref": str(target.get("id")),
                           "name": str(target.get("id"))}])


def clear_pipeline(app, confirm=True):
    """Clear recorded steps and rebuild source datasets only."""
    if not app.pipeline:
        return
    if confirm:
        from PySide6 import QtWidgets

        if QtWidgets.QMessageBox.question(
                app, "Clear Pipeline",
                "Clear all processing steps and remove derived datasets from "
                "the workspace? Source files and operation history are kept. "
                "You can undo this change.") != \
                QtWidgets.QMessageBox.Yes:
            return
    removed_count = len(app.pipeline)
    app._push_undo("Clear Pipeline")
    app.pipeline = []
    app.replay_pipeline(silent=True)
    app._refresh_pipeline_panel()
    app._update_window_title()
    app._journal("pipeline", "clear_pipeline",
                 "Cleared %d recorded step(s)" % removed_count,
                 {"removed": removed_count})


def batch_apply_pipeline(app, paths=None):
    """Apply the recorded pipeline to a freshly selected set of files."""
    if not app.pipeline:
        from PySide6 import QtWidgets

        QtWidgets.QMessageBox.information(
            app, "Batch Pipeline", "There is no recorded pipeline yet.")
        return None
    source_ids = app._pipeline_source_ids()
    if not source_ids:
        from PySide6 import QtWidgets

        QtWidgets.QMessageBox.information(
            app, "Batch Pipeline",
            "The pipeline does not reference any source CSV file.")
        return None
    if paths is None:
        from PySide6 import QtWidgets

        start_dir = prefs_mod.get_pref_dir("last_open_dir")
        paths, _selected = QtWidgets.QFileDialog.getOpenFileNames(
            app, ui_text(app.lang, "act_pipeline_apply_to_new_files"), start_dir,
            "Data files (*.csv *.ufs);;CSV files (*.csv);;"
            "UFS files (*.ufs);;All files (*.*)")
        if paths:
            prefs_mod.remember_pref_dir("last_open_dir", paths[0])
    if not paths:
        return None
    return app._open_batch_dialog(list(paths), source_ids)


def open_batch_dialog(app, paths, source_ids):
    """Open the BatchDialog for applying the pipeline to external files."""
    from .dialogs import batch as batch_dialog

    app._batch_dialog = batch_dialog.open_batch(
        app, paths=paths, source_ids=source_ids)
    return app._batch_dialog


def group_paths(paths, source_count, group_mode):
    """Group input paths for legacy batch pipeline application."""
    return pipeline_helpers.group_paths(paths, source_count, group_mode)


def run_pipeline_group(app, group, source_ids, outdir,
                       time_tolerance=TIME_AXIS_TOLERANCE_PS,
                       resample=False):
    """Replay the recorded pipeline on one file group and write CSV output."""
    node_map = {}
    for node_id, path in zip(source_ids, group):
        node_map[node_id] = Dataset(path)
    created, _report = apply_pipeline_steps(
        node_map, app.pipeline, check=False,
        param_overrides={"*": {"time_tolerance": time_tolerance,
                               "resample": "linear" if resample else "off"}})
    if not created:
        raise ValueError("the pipeline produced no output")
    stem = os.path.splitext(os.path.basename(group[0]))[0]
    target = os.path.join(
        outdir, "%s%s.csv" % (stem, app._pipeline_suffix_chain()))
    ensure_not_source_file(target, group)
    write_dataset_csv(target, created[-1])
    return target


def run_batch(app, paths, source_ids, group_mode, outdir,
              time_tolerance=TIME_AXIS_TOLERANCE_PS, resample=False,
              progress=None):
    """Run the recorded pipeline over all selected file groups."""
    groups, notes = pipeline_helpers.group_paths(
        paths, len(source_ids), group_mode)
    if not groups:
        return {"written": [], "failed": [],
                "notes": ["Nothing to run."], "outdir": outdir}
    written, failed = [], []
    total = len(groups)
    for index, group in enumerate(groups, 1):
        if progress is not None:
            try:
                progress(index, total, os.path.basename(group[0]))
            except Exception:           # noqa: BLE001
                pass
        try:
            written.append(app._run_pipeline_group(
                group, source_ids, outdir, time_tolerance, resample))
        except Exception as exc:       # noqa: BLE001
            failed.append("%s: %s" % (os.path.basename(group[0]), exc))
    result = {"written": written, "failed": failed, "notes": notes,
              "outdir": outdir}
    app._journal(
        "batch", "run_batch_grouped",
        "Batch (%s grouping): %d written" % (group_mode, len(written)),
        {"group_mode": group_mode, "groups": len(groups),
         "written": len(written), "failed": len(failed),
         "outdir": outdir, "resample": bool(resample),
         "time_tolerance": time_tolerance},
        targets=app._file_targets(written),
        status="ok" if not failed else "skipped",
        detail="; ".join(failed[:3]))
    return result


def batch_summary_lines(result, resample):
    """Format summary lines for the batch pipeline dialog."""
    return pipeline_helpers.batch_summary_lines(result, resample)


def pick_csv_files(app, title):
    """Prompt the user to pick multiple CSV/UFS data files."""
    from PySide6 import QtWidgets

    paths, _selected = QtWidgets.QFileDialog.getOpenFileNames(
        app, title, "",
        "Data files (*.csv *.ufs);;CSV files (*.csv);;"
        "UFS files (*.ufs);;All files (*.*)")
    return list(paths or ())


def average_multiple_datasets(app):
    """Average multiple user-selected datasets."""
    return app._combine_from_dialog(
        "average", "Average Multiple Data", "Select CSV Files to Average",
        "Averaged", "")


def sum_multiple_datasets(app):
    """Sum multiple user-selected datasets."""
    return app._combine_from_dialog(
        "sum", "Sum Multiple Data", "Select CSV Files to Sum",
        "Summed", "Every value is the sum of the selected files.")


def subtract_multiple_datasets(app):
    """Subtract subsequent user-selected datasets from the first file."""
    return app._combine_from_dialog(
        "subtract", "Subtract Multiple Data",
        "Select CSV Files to Subtract", "Subtracted",
        "Every value is the first file minus the sum of the others.")


def combine_from_dialog(app, op, title, dialog_title, verb, note):
    """Prompt for >=2 files and combine them with ``op``."""
    paths = app._pick_csv_files(dialog_title)
    if not paths:
        return None
    if len(paths) < 2:
        from PySide6 import QtWidgets

        QtWidgets.QMessageBox.information(
            app, title, "Select at least two data files (CSV/UFS).")
        return None
    return app._combine_datasets(op, paths, title=title, verb=verb, note=note)


def time_mismatch_summary(items, ref_t, ref_wl):
    """Return worst time-axis deviation summary when only time axes differ."""
    reference = items[0]
    worst = 0.0
    names = []
    for item in items[1:]:
        grid = check_grid(item, reference, ref_t, ref_wl, 0.0)
        if grid is None:
            continue
        if grid["kind"] != "time":
            return None
        worst = max(worst, float(grid.get("deviation") or 0.0))
        names.append(item.name)
    if not names:
        return None
    return worst, names


def combine_datasets(app, op, paths, title="", verb="Combined",
                     note="", allow_interpolation=True,
                     force_resample=False):
    """Combine several datasets into one derived dataset and record the op."""
    title = title or op.title()
    try:
        items = [Dataset(path) for path in paths]
    except Exception as exc:          # noqa: BLE001
        if allow_interpolation:
            from PySide6 import QtWidgets

            QtWidgets.QMessageBox.critical(app, title, str(exc))
            return None
        raise
    reference = items[0]
    ref_t = np.asarray(reference.times, dtype=float).ravel()
    ref_wl = np.asarray(reference.wavelengths, dtype=float).ravel()
    params = {"time_tolerance": TIME_AXIS_TOLERANCE_PS}
    if force_resample:
        params["resample"] = "linear"
    try:
        result = run_pipeline_op(op, items, params)
    except ValueError as exc:
        mismatch = None
        if allow_interpolation:
            mismatch = app._time_mismatch_summary(items, ref_t, ref_wl)
        if mismatch is None:
            if allow_interpolation:
                from PySide6 import QtWidgets

                QtWidgets.QMessageBox.critical(app, title, str(exc))
                return None
            raise
        worst, names = mismatch
        from PySide6 import QtWidgets

        if QtWidgets.QMessageBox.question(
                app, title,
                "The time axes do not match:\n\n"
                "Largest difference from '%s': %.6g ps (tolerance %g ps) "
                "in %d file(s).\n\n"
                "Interpolate the time axis of every file onto the time "
                "axis of '%s' with linear interpolation and continue?"
                % (reference.name, worst, TIME_AXIS_TOLERANCE_PS,
                   len(names), reference.name)) != \
                QtWidgets.QMessageBox.Yes:
            return None
        params["resample"] = "linear"
        try:
            result = run_pipeline_op(op, items, params)
        except Exception as retry_error:   # noqa: BLE001
            if allow_interpolation:
                QtWidgets.QMessageBox.critical(
                    app, title, str(retry_error))
                return None
            raise
    app._push_undo(title)
    known = {}
    for item in app.data.files:
        path = getattr(item, "path", None)
        if path and not getattr(item, "is_derived", False):
            known[os.path.abspath(path)] = item
    inputs = []
    for item in items:
        key = os.path.abspath(item.path)
        existing = known.get(key)
        if existing is None:
            app._ensure_node_id(item)
            app.data.files.append(item)
            known[key] = item
            existing = item
        inputs.append(existing)
    combined = app._apply_op_result(result)
    app._record_op(op, inputs, params, combined)
    app._sync_file_list()
    resampled = result.get("resampled") or []
    summary = ("%s %d files.  Axes were taken from the first file "
               "(time-axis tolerance %g ps)."
               % (verb, len(items), TIME_AXIS_TOLERANCE_PS))
    if resampled:
        summary += "  Interpolated %d file(s)." % len(resampled)
    if note:
        summary += "  " + note
    app.show_toast(summary, duration=4200)
    return combined


def show_dataset_list_context_menu(app, global_pos, target_index, selected_indices):
    """Show the right-click context menu for the controls dataset list."""
    menu = app._build_dataset_list_menu(
        target_index=target_index,
        selected_indices=selected_indices,
    )
    try:
        menu.exec_(global_pos)
    finally:
        set_parent = getattr(menu, "setParent", None)
        if callable(set_parent):
            set_parent(None)
        delete_later = getattr(menu, "deleteLater", None)
        if callable(delete_later):
            delete_later()
    return None


def build_dataset_list_menu(app, target_index=None, selected_indices=None):
    """Build the right-click context menu for the controls dataset list."""
    from PySide6 import QtWidgets

    menu = QtWidgets.QMenu(app)
    menu.setObjectName("dataset_list_menu")
    files = list(getattr(app.data, "files", ()) or ())
    lang = getattr(app, "lang", "EN")
    if (not files or target_index is None
            or not (0 <= int(target_index) < len(files))):
        act_open = menu.addAction(ui_text(lang, "act_file_open"), app.open_files)
        act_open.setObjectName("action_ds_open")
        return menu

    target_idx = int(target_index)

    def _activate_target():
        if 0 <= target_idx < len(app.data.files):
            if app.data.files[target_idx] is not app.data.dataset:
                app.set_current(target_idx, keep_tr=True)

    # ---- Processing group ----
    act_bg = menu.addAction(
        ui_text(lang, "ctx_ds_background"),
        lambda _checked=False: (_activate_target(), app.open_background_dialog()),
    )
    act_bg.setObjectName("action_ds_background")
    act_chirp = menu.addAction(
        ui_text(lang, "ctx_ds_chirp"),
        lambda _checked=False: (_activate_target(), app.open_chirp_dialog()),
    )
    act_chirp.setObjectName("action_ds_chirp")
    act_t0 = menu.addAction(
        ui_text(lang, "ctx_ds_t0"),
        lambda _checked=False: (_activate_target(), app.open_t0_dialog()),
    )
    act_t0.setObjectName("action_ds_t0")
    act_smooth = menu.addAction(
        ui_text(lang, "ctx_ds_smooth"),
        lambda _checked=False: (_activate_target(), app.open_smooth_dialog()),
    )
    act_smooth.setObjectName("action_ds_smooth")

    menu.addSeparator()

    # ---- Compare & derived group ----
    valid_selected = []
    seen_indices = set()
    for idx in (selected_indices or ()):
        try:
            pos = int(idx)
        except (TypeError, ValueError):
            continue
        if 0 <= pos < len(files) and pos not in seen_indices:
            seen_indices.add(pos)
            valid_selected.append(pos)

    pair_indices = None
    if len(valid_selected) == 2:
        i_a, i_b = valid_selected[0], valid_selected[1]
        if files[i_a] is not files[i_b]:
            pair_indices = (i_a, i_b)

    def _open_diff(_checked=False):
        cur_files = list(getattr(app.data, "files", ()) or ())
        if (pair_indices is not None
                and 0 <= pair_indices[0] < len(cur_files)
                and 0 <= pair_indices[1] < len(cur_files)
                and cur_files[pair_indices[0]] is not cur_files[pair_indices[1]]):
            app.open_scaled_difference(
                datasets=[cur_files[pair_indices[0]], cur_files[pair_indices[1]]])
        else:
            _activate_target()
            app.open_scaled_difference()

    act_diff = menu.addAction(ui_text(lang, "ctx_ds_difference"), _open_diff)
    act_diff.setObjectName("action_ds_difference")
    act_diff.setEnabled(len(files) >= 2)

    if len(valid_selected) >= 2 and target_idx in seen_indices:
        from .multi_dataset import add_comparison_actions

        add_comparison_actions(app, menu, valid_selected)

    panel = getattr(app, "controls_panel", None)
    if panel is not None and panel.group_head(target_idx) is not None:
        expanded = panel.is_group_expanded(target_idx)
        fold_key = ("ctx_ds_collapse_group" if expanded
                    else "ctx_ds_expand_group")
        act_fold = menu.addAction(
            ui_text(lang, fold_key),
            lambda _checked=False: panel.toggle_group(target_idx),
        )
        act_fold.setObjectName("action_ds_toggle_group")

    menu.addSeparator()

    # ---- History, export & delete group ----
    act_hist = menu.addAction(
        ui_text(lang, "ctx_ds_history"),
        lambda _checked=False: app.show_pipeline_panel("history"),
    )
    act_hist.setObjectName("action_ds_history")
    act_export = menu.addAction(
        ui_text(lang, "ctx_ds_export_csv"),
        lambda _checked=False: (_activate_target(), app.export_full_dataset()),
    )
    act_export.setObjectName("action_ds_export_csv")

    menu.addSeparator()

    if len(valid_selected) > 1:
        del_text = ui_text(lang, "ctx_ds_delete_many").format(
            n=len(valid_selected))
    else:
        del_text = ui_text(lang, "ctx_ds_delete_one")
    act_del = menu.addAction(
        del_text,
        lambda _checked=False: app.delete_selected_dataset(),
    )
    act_del.setObjectName("action_ds_delete")
    return menu


def record_data_selection(app, which, source, curve_label=None):
    """Log the wavelength/time of data the user explicitly picked/exported."""
    if app.data.dataset is None:
        return None
    app.view.show_crosshair = True
    if which == "tr":
        dataset = app._tr_view_dataset()
        wl_idx = app._tr_wl_index()
        if dataset is None or wl_idx is None:
            return None
        target = getattr(dataset, "node_id", None)
        wavelengths = np.asarray(dataset.wavelengths, dtype=float)
        if not (0 <= int(wl_idx) < wavelengths.size):
            return None
        params = {
            "wavelength": float(wavelengths[int(wl_idx)]),
            "index": int(wl_idx),
        }
        op = "select_kinetics"
    else:
        target = getattr(app.data.dataset, "node_id", None)
        times = np.asarray(app.data.dataset.times, dtype=float)
        if not (0 <= int(app.data.t_idx) < times.size):
            return None
        params = {
            "time": float(app._current_crosshair_time()),
            "index": int(app.data.t_idx),
        }
        kinetics_times = app._current_tr_times()
        if 0 <= int(app.data.t_idx) < kinetics_times.size:
            individual_time = float(kinetics_times[int(app.data.t_idx)])
            if abs(individual_time - params["time"]) > 1e-9:
                params["kinetics_time"] = individual_time
        op = "select_spectrum"
    params["source"] = str(source)
    params["target"] = target
    if curve_label:
        params["curve"] = str(curve_label)
    record = app._record_view_op(op, params, coalesce=False)
    if str(source) != "retained":
        name = ("Selected kinetics" if which == "tr"
                else "Selected spectrum")
        app._journal("view", op, name, params=params,
                     targets=[{"kind": "dataset",
                               "ref": str(target or ""),
                               "name": getattr(app.data.dataset,
                                               "name", "")}])
    return record
