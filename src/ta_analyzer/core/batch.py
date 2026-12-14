# -*- coding: utf-8 -*-
"""批处理绑定、选项、配方与运行记录（v3.4.0；v3.7.0 扩展）。

把「录制的 pipeline + 每个文件的绑定」变成一次可重复的批处理运行：

* 每个数据文件可以绑定一个背景矫正文件（background_subtract 的 dataset
  模式），或者扣除自身前 N 条光谱（first_n 模式），或者沿用录制设置；
* 可以为整批选择一条已记录的 chirp 曲线（某个 chirp_correct 步骤的
  fit + wl_bounds），也可以逐行覆盖；
* 输出侧可以是 CSV、主界面工作区、或两者；并可附带平均动力学 / 平均光谱
  曲线（同一组波长 / 时间范围，逐文件输出）。

GUI 的 Processing Pipeline 面板与 headless CLI 共用本模块，保证两边数值
路径与失败口径完全一致。解析 / 绑定 / 归一化是纯函数，可直接在 T0 探针里
断言。
"""
import csv
import json
import os
from datetime import datetime

from .. import APP_NAME
from . import averages
from .data import Dataset, write_dataset_csv
from .kernel import (PIPELINE_OP_LABELS, VIEW_OPS, ensure_not_source_file,
                     json_safe, pipeline_step_summary, pipeline_suffix_chain)
from .pipeline import apply_pipeline_steps

MANIFEST_COLUMNS = ("data", "bg", "chirp", "out")
BACKGROUND_NODE_ID = "__batch_background"
BACKGROUND_OP = "background_subtract"
CHIRP_OP = "chirp_correct"

BACKGROUND_MODES = ("recorded", "first_n", "file")
AVERAGE_KINDS = averages.AVERAGE_KINDS
DEFAULT_FIRST_N = 15
RECIPE_FORMAT = "TA Analyzer Batch Recipe"
RECIPE_VERSION = 1
BATCH_RECORD_FORMAT = "TA Analyzer Batch Record"
BATCH_RECORD_VERSION = 1


def _format_number(value):
    try:
        return "%g" % float(value)
    except (TypeError, ValueError):
        return str(value)


# --------------------------------------------------------------------------- #
# 行 / 选项归一化（v3.7.0）
# --------------------------------------------------------------------------- #
def normalize_row(row, default_chirp=None):
    """Normalize one batch row into the v3.7.0 schema.

    Legacy rows ({"data", "bg", "first_n", "out"}) are upgraded: a bg path
    means mode "file", a first_n value means mode "first_n", otherwise the
    recorded pipeline setting is used.
    """
    if not isinstance(row, dict):
        raise ValueError("A batch row must be a dict, got %r." % (row,))
    data = str(row.get("data") or "").strip()
    bg = str(row.get("bg") or "").strip()
    first_n = row.get("first_n")
    if first_n in (None, ""):
        first_n = None
    else:
        try:
            first_n = int(first_n)
        except (TypeError, ValueError):
            raise ValueError("The first-N background value must be an integer "
                             "number of spectra, got %r." % (first_n,))
        if first_n < 1:
            raise ValueError("The first-N background value must be >= 1.")
    mode = row.get("bg_mode")
    mode = str(mode).strip().lower() if mode not in (None, "") else ""
    if mode not in BACKGROUND_MODES:
        if bg:
            mode = "file"
        elif first_n is not None:
            mode = "first_n"
        else:
            mode = "recorded"
    if mode == "file" and not bg:
        raise ValueError("Row background mode 'file' needs a background file.")
    if mode == "file":
        first_n = None
    else:
        bg = ""
    chirp = row.get("chirp")
    if chirp in (None, ""):
        chirp = default_chirp
    if chirp in (None, ""):
        chirp = None
    else:
        try:
            chirp = int(chirp)
        except (TypeError, ValueError):
            raise ValueError("The chirp curve must be a recorded chirp step "
                             "number, got %r." % (chirp,))
        if chirp < 1:
            raise ValueError("The chirp step number must be >= 1.")
    return {
        "data": data,
        "bg": bg,
        "bg_mode": mode,
        "first_n": first_n,
        "chirp": chirp,
        "out": str(row.get("out") or ""),
    }


def normalize_rows(rows, default_chirp=None):
    """Normalize every row; raises ValueError on the first invalid row."""
    return [normalize_row(row, default_chirp=default_chirp)
            for row in (rows or [])]


def background_mode(row):
    """The background mode of one row (normalizing legacy rows)."""
    return normalize_row(row).get("bg_mode", "recorded")


def normalize_average_options(options):
    """Normalize the averages sub-dict of the batch options."""
    options = options if isinstance(options, dict) else {}
    result = {}
    for kind in AVERAGE_KINDS:
        entry = options.get(kind)
        entry = entry if isinstance(entry, dict) else {}
        lo = entry.get("lo")
        hi = entry.get("hi")
        try:
            lo = None if lo in (None, "") else float(lo)
            hi = None if hi in (None, "") else float(hi)
        except (TypeError, ValueError):
            raise ValueError("The average %s range must be numeric." % kind)
        result[kind] = {"enabled": bool(entry.get("enabled")),
                        "lo": lo, "hi": hi}
    return result


def normalize_options(options):
    """Normalize the batch output options (CSV / workspace / averages)."""
    options = options if isinstance(options, dict) else {}
    write_csv = options.get("write_csv")
    write_csv = True if write_csv is None else bool(write_csv)
    add_to_workspace = bool(options.get("add_to_workspace"))
    return {
        "write_csv": write_csv,
        "outdir": str(options.get("outdir") or "").strip(),
        "add_to_workspace": add_to_workspace,
        "averages": normalize_average_options(options.get("averages")),
    }


def averages_enabled(options):
    options = normalize_options(options)
    return any(options["averages"][kind]["enabled"] for kind in AVERAGE_KINDS)


def recorded_first_n(steps):
    """The recorded first-N background count, if the pipeline has one."""
    for step in steps or []:
        if not isinstance(step, dict) or step.get("op") != BACKGROUND_OP:
            continue
        params = step.get("params") if isinstance(step.get("params"), dict) else {}
        mode = str(params.get("mode") or "first_n").strip().lower()
        if mode != "first_n":
            continue
        try:
            value = int(params.get("n_first"))
        except (TypeError, ValueError):
            continue
        if value >= 1:
            return value
    return None


def recorded_background_mode(steps):
    """Describe the recorded background step: ('first_n', n) / ('time_window', None) / ('dataset', None)."""
    for step in steps or []:
        if not isinstance(step, dict) or step.get("op") != BACKGROUND_OP:
            continue
        params = step.get("params") if isinstance(step.get("params"), dict) else {}
        mode = str(params.get("mode") or "first_n").strip().lower()
        if mode == "dataset":
            return "dataset", None
        if mode == "time_window":
            return "time_window", None
        try:
            return "first_n", int(params.get("n_first"))
        except (TypeError, ValueError):
            return "first_n", None
    return None, None


def last_average_ranges(steps):
    """The last recorded average selections, as {kind: [lo, hi] or None}."""
    ranges = {"kinetics": None, "spectrum": None}
    for step in steps or []:
        if not isinstance(step, dict):
            continue
        params = step.get("params") if isinstance(step.get("params"), dict) else {}
        try:
            if step.get("op") == "select_kinetics":
                lo, hi = params.get("wavelength_min"), params.get("wavelength_max")
                if lo is not None and hi is not None:
                    ranges["kinetics"] = [float(lo), float(hi)]
            elif step.get("op") == "select_spectrum":
                lo, hi = params.get("time_min"), params.get("time_max")
                if lo is not None and hi is not None:
                    ranges["spectrum"] = [float(lo), float(hi)]
        except (TypeError, ValueError):
            continue
    return ranges


def resolve_average_ranges(steps, options):
    """Fill missing average ranges from the recorded selections, validate.

    Raises ValueError with an actionable message when an average is enabled but
    no range is given anywhere (the pipeline records ranges when the user runs
    the main-window Average actions).
    """
    normalized = normalize_options(options)
    recorded = last_average_ranges(steps)
    resolved = {}
    for kind in AVERAGE_KINDS:
        entry = normalized["averages"][kind]
        if not entry["enabled"]:
            resolved[kind] = {"enabled": False, "lo": None, "hi": None}
            continue
        lo, hi = entry["lo"], entry["hi"]
        if lo is None or hi is None:
            fallback = recorded.get(kind)
            if fallback is None:
                axis = "wavelength" if kind == averages.KINETICS else "time"
                raise ValueError(
                    "Average %s is enabled but no %s range is set and the "
                    "pipeline has no recorded average; enter the range (the "
                    "main-window Average action records it)." % (kind, axis))
            lo, hi = fallback
        lo, hi = float(lo), float(hi)
        if lo > hi:
            lo, hi = hi, lo
        resolved[kind] = {"enabled": True, "lo": lo, "hi": hi}
    normalized["averages"] = resolved
    return normalized


def apply_background_mode(rows, mode, first_n=None, path=None):
    """Return rows with a batch-wide background mode applied."""
    mode = str(mode or "recorded").strip().lower()
    if mode not in BACKGROUND_MODES:
        raise ValueError("Unknown background mode: %s" % mode)
    normalized = normalize_rows(rows)
    if mode == "first_n":
        if first_n in (None, ""):
            first_n = DEFAULT_FIRST_N
        try:
            first_n = int(first_n)
        except (TypeError, ValueError):
            raise ValueError("The first-N background value must be an integer.")
        if first_n < 1:
            raise ValueError("The first-N background value must be >= 1.")
    result = []
    for row in normalized:
        row = dict(row)
        row["bg_mode"] = mode
        if mode == "first_n":
            row["first_n"] = first_n
            row["bg"] = ""
        elif mode == "file":
            value = str(path or row.get("bg") or "").strip()
            if not value:
                raise ValueError("Choose a background file before applying "
                                 "the file background mode.")
            row["first_n"] = None
            row["bg"] = os.path.abspath(value)
        else:
            row["first_n"] = None
            row["bg"] = ""
        result.append(row)
    return result


def apply_chirp_step(rows, step):
    """Return rows with a batch-wide chirp curve selection applied."""
    if step in (None, ""):
        value = None
    else:
        try:
            value = int(step)
        except (TypeError, ValueError):
            raise ValueError("The chirp curve must be a recorded step number.")
        if value < 1:
            raise ValueError("The chirp step number must be >= 1.")
    result = []
    for row in normalize_rows(rows):
        row = dict(row)
        row["chirp"] = value
        result.append(row)
    return result


def _recorded_background_step(steps):
    for step in steps or []:
        if isinstance(step, dict) and step.get("op") == BACKGROUND_OP:
            return step
    return None


def background_summary(row, pipeline):
    """Human-readable background binding of one row."""
    try:
        row = normalize_row(row)
    except ValueError as exc:
        return "Invalid: %s" % exc
    mode = row.get("bg_mode")
    if mode == "first_n":
        value = row.get("first_n")
        text = ("First N=%d (this file)" % value if value is not None
                else "First N (recorded value)")
        return text
    if mode == "file":
        name = os.path.basename(row.get("bg") or "")
        return "File: %s" % (name or "(missing)")
    recorded_step = _recorded_background_step(pipeline)
    recorded_mode, recorded_n = recorded_background_mode(pipeline)
    if recorded_mode == "dataset":
        return "Recorded (background file - bind a file per row)"
    if recorded_mode == "time_window":
        summary = pipeline_step_summary(recorded_step)
        return "Recorded (%s)" % (summary or "time window")
    if recorded_mode == "first_n":
        params = (recorded_step.get("params") if isinstance(recorded_step, dict)
                  and isinstance(recorded_step.get("params"), dict) else {})
        estimator = str(params.get("estimator") or "mean").strip().lower()
        n_label = "N" if recorded_n is None else "N=%d" % recorded_n
        if estimator != "mean":
            est_short = ("3\u03c3 clipped" if estimator == "trimmed_3sigma"
                         else estimator)
            return "Recorded (first %s, %s)" % (n_label, est_short)
        return "Recorded (first %s)" % n_label
    return "Recorded (no background step)"


def pipeline_recipe_summary(steps):
    """One-line description of the data steps a batch will apply."""
    pieces = []
    for step in steps or []:
        if not isinstance(step, dict) or step.get("op") in VIEW_OPS:
            continue
        label = PIPELINE_OP_LABELS.get(step.get("op"), step.get("op"))
        summary = pipeline_step_summary(step)
        pieces.append("%s (%s)" % (label, summary) if summary else str(label))
    return " -> ".join(pieces)


# --------------------------------------------------------------------------- #
# 已记录的 chirp 曲线（v3.4.0）
# --------------------------------------------------------------------------- #
def pipeline_source_ids(steps):
    """Source node ids referenced by a pipeline, in first-use order."""
    ordered = []
    for step in steps or []:
        if not isinstance(step, dict) or step.get("op") in VIEW_OPS:
            continue
        for node_id in step.get("inputs") or []:
            node_id = str(node_id)
            if node_id.startswith("s") and node_id not in ordered:
                ordered.append(node_id)
    return ordered


def _chirp_fit(step):
    """Return fit/wl_bounds/a/b/c for one chirp step, or None."""
    if not isinstance(step, dict) or step.get("op") != CHIRP_OP:
        return None
    params = step.get("params") if isinstance(step.get("params"), dict) else {}
    fit = params.get("fit") if isinstance(params.get("fit"), dict) else {}
    if fit.get("model"):
        a, b, c = (fit.get(k) for k in ("a", "b", "c"))
    else:
        try:
            a, b, c = (float(fit[k]) for k in ("a", "b", "c"))
        except (KeyError, TypeError, ValueError):
            return None
    bounds = params.get("wl_bounds")
    if isinstance(bounds, (list, tuple)) and len(bounds) == 2:
        try:
            bounds = [float(bounds[0]), float(bounds[1])]
        except (TypeError, ValueError):
            bounds = None
    else:
        bounds = None
    return {"fit": dict(fit), "wl_bounds": bounds, "a": a, "b": b, "c": c}


def chirp_curve_choices(steps):
    """Every selectable recorded chirp curve, in pipeline order."""
    choices = []
    for index, step in enumerate(steps or []):
        curve = _chirp_fit(step)
        if curve is None:
            continue
        output_mode = None
        try:
            output_mode = (step.get("params") or {}).get("output_mode")
        except AttributeError:
            output_mode = None
        choices.append({
            "step": index + 1,
            "id": step.get("id"),
            "fit": curve["fit"],
            "wl_bounds": curve["wl_bounds"],
            "a": curve["a"],
            "b": curve["b"],
            "c": curve["c"],
            "output_mode": output_mode,
            "label": ("Step %d: %s" % (index+1, curve["fit"]["model"]["kind"])
                      if curve["fit"].get("model") else "Step %d: a=%s, b=%s, c=%s" % (
                index + 1, _format_number(curve["a"]),
                _format_number(curve["b"]), _format_number(curve["c"]))),
        })
    return choices


def chirp_curve(steps, step_number):
    """Resolve a 1-based pipeline step number to a chirp curve."""
    if step_number in (None, ""):
        return None
    try:
        number = int(step_number)
    except (TypeError, ValueError):
        raise ValueError("The chirp curve must be a recorded step number, got %r."
                         % (step_number,))
    steps = list(steps or [])
    if number < 1 or number > len(steps):
        raise ValueError("The pipeline has no step %d; chirp curves come from "
                         "recorded chirp steps (1-%d)." % (number, len(steps)))
    step = steps[number - 1]
    if not isinstance(step, dict) or step.get("op") != CHIRP_OP:
        raise ValueError("Step %d is not a recorded chirp step." % number)
    curve = _chirp_fit(step)
    if curve is None:
        raise ValueError("Step %d has no fitted chirp coefficients." % number)
    curve["step"] = number
    curve["id"] = step.get("id")
    return curve


def effective_steps(steps, bind_background=False, chirp_curve=None,
                    first_n=None, row=None):
    """Deep-copy a pipeline with the batch bindings applied.

    * bind_background: the single recorded background_subtract step is fed a
      second input (the background dataset, node id __batch_background) and
      switches to mode="dataset".
    * first_n: alternatively the single recorded Background step keeps its one
      input and switches to mode="first_n" with n_first=<value>.
    * chirp_curve: the fit/wl_bounds of every chirp_correct step are replaced
      by the selected curve.
    * row: when given, the row's bg_mode / first_n / bg / chirp drive the first
      three arguments (the v3.7.0 per-row binding).

    Raises ValueError when the pipeline has no (or an ambiguous number of) the
    matching step, so batch runs fail with an actionable message.
    """
    if row is not None:
        row = normalize_row(row)
        mode = row.get("bg_mode", "recorded")
        bind_background = mode == "file"
        first_n = row.get("first_n") if mode == "first_n" else None
        if mode == "first_n" and first_n is None:
            first_n = recorded_first_n(steps)
    if bind_background and first_n is not None:
        raise ValueError("A row cannot bind both a background file and a "
                         "first-n background setting.")
    copied = []
    for step in steps or []:
        if not isinstance(step, dict):
            continue
        clone = dict(step)
        clone["inputs"] = [str(value) for value in (step.get("inputs") or [])]
        clone["params"] = dict(step.get("params") or {})
        copied.append(clone)

    background_indexes = [index for index, step in enumerate(copied)
                          if step.get("op") == BACKGROUND_OP]
    if bind_background:
        if not background_indexes:
            raise ValueError(
                "The pipeline has no Background step; record a Background "
                "Correction step first, then bind a background file to it.")
        if len(background_indexes) > 1:
            raise ValueError(
                "The pipeline records %d Background steps; background-file "
                "binding needs exactly one." % len(background_indexes))
        step = copied[background_indexes[0]]
        if not step["inputs"]:
            raise ValueError("The recorded Background step has no input dataset.")
        step["inputs"] = [step["inputs"][0], BACKGROUND_NODE_ID]
        for stale_key in ("n_first", "t_min", "t_max", "estimator"):
            step["params"].pop(stale_key, None)
        step["params"]["mode"] = "dataset"
    elif first_n is not None:
        try:
            value = int(first_n)
        except (TypeError, ValueError):
            raise ValueError("The first-n background value must be an integer "
                             "number of spectra.")
        if value < 1:
            raise ValueError("The first-n background value must be >= 1.")
        if not background_indexes:
            raise ValueError(
                "The pipeline has no Background step; record a Background "
                "Correction step first, then use the first-n setting.")
        if len(background_indexes) > 1:
            raise ValueError(
                "The pipeline records %d Background steps; first-n binding "
                "needs exactly one." % len(background_indexes))
        step = copied[background_indexes[0]]
        for stale_key in ("t_min", "t_max", "estimator"):
            step["params"].pop(stale_key, None)
        step["params"]["mode"] = "first_n"
        step["params"]["n_first"] = value

    if chirp_curve:
        chirp_indexes = [index for index, step in enumerate(copied)
                         if step.get("op") == CHIRP_OP]
        if not chirp_indexes:
            raise ValueError(
                "The pipeline has no Chirp step; record a Chirp Correction "
                "step before selecting a chirp curve.")
        fit = dict(chirp_curve.get("fit") or {})
        bounds = chirp_curve.get("wl_bounds")
        bounds = list(bounds) if isinstance(bounds, (list, tuple)) else None
        for index in chirp_indexes:
            params = copied[index]["params"]
            params["fit"] = dict(fit)
            params["wl_bounds"] = list(bounds) if bounds else None
    return copied


# --------------------------------------------------------------------------- #
# manifest（v3.4.0）
# --------------------------------------------------------------------------- #
def _path_key(path):
    """Windows-safe comparison key for input/output collision checks."""
    return os.path.normcase(os.path.realpath(os.path.abspath(str(path))))


def _resolve(base_dir, value):
    value = os.path.expanduser(str(value).strip())
    if not value:
        return ""
    if not os.path.isabs(value):
        value = os.path.join(base_dir, value)
    return os.path.normpath(value)


def load_manifest(path):
    """Parse a CSV manifest into a list of {data, bg, chirp, out} rows."""
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise ValueError("Manifest not found: %s" % path)
    base_dir = os.path.dirname(path)
    rows = []
    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError("Manifest is empty (expected a header: data,bg,chirp,out).")
        names = [str(name).strip().lower() for name in reader.fieldnames]
        reader.fieldnames = names
        if "data" not in names:
            raise ValueError(
                "Manifest needs a 'data' column; found: %s"
                % (", ".join(name for name in names if name) or "(none)"))
        for raw in reader:
            line_number = reader.line_num
            row = {}
            for name in names:
                value = raw.get(name)
                row[name] = "" if value is None else str(value).strip()
            if not any(row.values()):
                continue
            data_path = _resolve(base_dir, row.get("data", ""))
            if not data_path:
                raise ValueError("Manifest line %d has an empty data file." % line_number)
            if not os.path.isfile(data_path):
                raise ValueError("Manifest line %d: data file not found: %s"
                                 % (line_number, data_path))
            bg_value = row.get("bg", "")
            bg_path = _resolve(base_dir, bg_value) if bg_value else ""
            if bg_path and not os.path.isfile(bg_path):
                raise ValueError("Manifest line %d: background file not found: %s"
                                 % (line_number, bg_path))
            chirp_value = row.get("chirp", "")
            chirp = None
            if chirp_value:
                try:
                    chirp = int(chirp_value)
                except ValueError:
                    raise ValueError(
                        "Manifest line %d: chirp must be a recorded chirp step "
                        "number or empty, got %r." % (line_number, chirp_value))
                if chirp < 1:
                    raise ValueError("Manifest line %d: chirp step must be >= 1."
                                     % line_number)
            first_n = row.get("first_n", "")
            if first_n:
                try:
                    first_n = int(first_n)
                except ValueError:
                    raise ValueError(
                        "Manifest line %d: first_n must be an integer or empty, "
                        "got %r." % (line_number, first_n))
                if first_n < 1:
                    raise ValueError("Manifest line %d: first_n must be >= 1."
                                     % line_number)
            else:
                first_n = None
            mode = row.get("bg_mode", "")
            rows.append({"data": data_path, "bg": bg_path,
                         "first_n": first_n, "bg_mode": mode or None,
                         "chirp": chirp, "out": row.get("out", "")})
    if not rows:
        raise ValueError("Manifest has no data rows.")
    return [normalize_row(row) for row in rows]


def save_manifest(path, rows, chirp_step=None):
    """Write rows as a CSV manifest (inverse of load_manifest)."""
    path = os.path.abspath(path)
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(MANIFEST_COLUMNS))
        writer.writeheader()
        for row in rows or []:
            row = normalize_row(row)
            chirp = row.get("chirp")
            if chirp in (None, ""):
                chirp = chirp_step
            writer.writerow({
                "data": row.get("data", ""),
                "bg": row.get("bg", "") or "",
                "chirp": "" if chirp in (None, "") else int(chirp),
                "out": row.get("out", "") or "",
            })
    return path


def default_output_name(data_path, steps):
    """stem + recorded suffix chain + .csv (the CLI/GUI default output name)."""
    stem = os.path.splitext(os.path.basename(data_path))[0]
    return "%s%s.csv" % (stem, pipeline_suffix_chain(steps))


def shared_chirp_steps(params, first_n=None):
    """Build the independent processing chain for one target of a shared fit."""
    steps = []
    parent = "s1"
    if first_n is not None:
        steps.append({"id": "n1", "op": BACKGROUND_OP, "inputs": [parent],
                      "params": {"mode": "first_n", "n_first": first_n}})
        parent = "n1"
    steps.append({"id": "n%d" % (len(steps) + 1), "op": CHIRP_OP,
                  "inputs": [parent], "params": params})
    return steps


def _run_shared_chirp_row(row, params, sources):
    data_path = row["data"]
    if not data_path:
        raise ValueError("The row has no data file.")
    if row["bg_mode"] == "file":
        raise ValueError("Shared Chirp uses the target's own first N spectra.")
    source = sources.get(_path_key(data_path))
    if source is None:
        source = Dataset(data_path)
    first_n = None
    if row["bg_mode"] == "first_n":
        first_n = row["first_n"] or DEFAULT_FIRST_N
    if params.get("estimate_offset"):
        from .auto_chirp import reference_offset
        offset = reference_offset(source, params)
        params = {**params, "fit": {**params["fit"], "offset_ps": offset}}
    steps = shared_chirp_steps(params, first_n)
    created, _report = apply_pipeline_steps({"s1": source}, steps, check=False)
    return source, steps, created


# --------------------------------------------------------------------------- #
# 运行
# --------------------------------------------------------------------------- #
def _run_row_dataset(row, pipeline, chirp_step=None, use_raw=False):
    """Run one row's pipeline in memory.

    Returns (dataset, effective_steps, source_paths, data_path) so callers can
    either write a CSV (run_row) or add the dataset to the GUI workspace.
    """
    row = normalize_row(row)
    data_path = row.get("data") or ""
    if not data_path:
        raise ValueError("The row has no data file.")
    source_ids = pipeline_source_ids(pipeline)
    if not use_raw and len(source_ids) != 1:
        raise ValueError(
            "Batch rows need a pipeline with exactly one source data file per "
            "run; this pipeline references %d (%s)."
            % (len(source_ids), ", ".join(source_ids) or "none"))
    mode = row.get("bg_mode", "recorded")
    bg_path = row.get("bg") or ""
    first_n = None
    if mode == "first_n":
        first_n = row.get("first_n")
        if first_n is None:
            first_n = recorded_first_n(pipeline)
        if first_n is None:
            first_n = DEFAULT_FIRST_N
    row_chirp = row.get("chirp")
    if row_chirp in (None, ""):
        row_chirp = chirp_step
    curve = chirp_curve(pipeline, row_chirp)
    steps = effective_steps(pipeline, bind_background=(mode == "file"),
                            chirp_curve=curve, first_n=first_n)

    source = Dataset(data_path)
    source_paths = [data_path]
    if use_raw:
        return source, steps, source_paths, data_path
    node_map = {source_ids[0]: source}
    if mode == "file":
        if not bg_path:
            raise ValueError("The row uses a background file but none is set.")
        node_map[BACKGROUND_NODE_ID] = Dataset(bg_path)
        source_paths.append(bg_path)
    created, _report = apply_pipeline_steps(node_map, steps, check=False)
    if not created:
        raise ValueError("The pipeline produced no output dataset.")
    return created[-1], steps, source_paths, data_path


def run_row_dataset(row, pipeline, chirp_step=None):
    """Run one row in memory and return the result Dataset (no CSV written)."""
    return _run_row_dataset(row, pipeline, chirp_step)[0]


def _row_output_path(row, steps, data_path, outdir):
    row = normalize_row(row)
    target = row.get("out") or default_output_name(data_path, steps)
    if not os.path.isabs(target):
        target = os.path.join(outdir, target)
    return os.path.normpath(target)


def _check_output_target(target, source_paths, input_keys, reserved_targets):
    target_key = _path_key(target)
    if input_keys is not None and target_key in input_keys:
        raise ValueError(
            "Refusing to overwrite an input file of this batch: %s; choose "
            "another output folder or out name." % target)
    if reserved_targets is not None and target_key in reserved_targets:
        raise ValueError(
            "Duplicate output name in this batch: %s; set a per-row 'out' "
            "name (or a different output folder)." % os.path.basename(target))
    ensure_not_source_file(target, source_paths)


def _write_output(target, writer, reserved_targets, exclusive=False):
    directory = os.path.dirname(target)
    if directory:
        os.makedirs(directory, exist_ok=True)
    if exclusive:
        try:
            handle = open(target, "x", encoding="utf-8")
        except FileExistsError:
            raise ValueError("CSV already exists: %s" % target)
        try:
            with handle:
                writer(handle)
        except Exception:
            try:
                os.unlink(target)
            except OSError:
                pass
            raise
    else:
        writer(target)
    if reserved_targets is not None:
        reserved_targets.add(_path_key(target))


def _write_row_output(row, dataset, steps, source_paths, data_path, outdir,
                      input_keys=None, reserved_targets=None):
    """Write one result dataset to its CSV target (shared collision checks)."""
    target = _row_output_path(row, steps, data_path, outdir)
    _check_output_target(target, source_paths, input_keys, reserved_targets)
    _write_output(target, lambda path: write_dataset_csv(path, dataset),
                  reserved_targets)
    return target


def run_row(row, pipeline, outdir, chirp_step=None, input_keys=None,
            reserved_targets=None):
    """Run one row and write its output CSV; returns the target path."""
    dataset, steps, source_paths, data_path = _run_row_dataset(
        row, pipeline, chirp_step)
    return _write_row_output(row, dataset, steps, source_paths, data_path,
                             outdir, input_keys, reserved_targets)


def run_row_products(dataset, options):
    """Average products requested by the options for one result dataset."""
    options = resolve_average_ranges([], options) if options is not None else None
    if options is None:
        return []
    products = []
    for kind in AVERAGE_KINDS:
        entry = options["averages"][kind]
        if not entry["enabled"]:
            continue
        lo, hi = entry["lo"], entry["hi"]
        if kind == averages.KINETICS:
            product = averages.average_dataset_kinetics(dataset, lo, hi)
        else:
            product = averages.average_dataset_spectrum(dataset, lo, hi)
        products.append(product)
    return products


def run_rows(rows, pipeline, outdir=None, chirp_step=None, progress=None,
             write=True, options=None, shared_chirp=None, sources=None):
    """Run every row, continue past per-row failures, return a summary dict.

    Legacy behaviour (options=None): write=True writes one CSV per row and
    needs outdir; write=False runs in memory and returns the datasets.

    v3.7.0: options enables CSV and/or workspace output plus averaged products.
    With averages enabled and no data steps, use the input matrices directly.
    Summary keys: written, failed, results, outdir, datasets, suffix, and (when
    options is given) options, products, curve_files, rows. Only matrix CSVs
    are listed in written.
    """
    pipeline = (list(pipeline or []) if shared_chirp is None
                else shared_chirp_steps(shared_chirp))
    sources = sources or {}
    use_raw = options is not None and averages_enabled(options) and all(
        isinstance(step, dict) and step.get("op") in VIEW_OPS for step in pipeline)
    if not pipeline and not use_raw:
        raise ValueError("The pipeline has no recorded steps.")

    resolved_options = None
    if options is not None:
        resolved_options = resolve_average_ranges(pipeline, options)
        write = bool(resolved_options["write_csv"])
        if resolved_options.get("outdir"):
            outdir = resolved_options["outdir"]

    if write:
        if not outdir:
            raise ValueError("An output folder is required for CSV batch runs.")
        outdir = os.path.abspath(outdir)
        os.makedirs(outdir, exist_ok=True)
    else:
        outdir = os.path.abspath(outdir) if outdir else None
    source_ids = pipeline_source_ids(pipeline)
    if not use_raw and len(source_ids) != 1:
        raise ValueError(
            "Batch rows need a pipeline with exactly one source data file per "
            "run; this pipeline references %d (%s)."
            % (len(source_ids), ", ".join(source_ids) or "none"))
    rows = list(rows or [])
    input_keys = set()
    if write:
        input_keys.update(sources)
        for row in rows:
            try:
                normalized = normalize_row(row)
            except ValueError:
                continue
            if normalized.get("data"):
                input_keys.add(_path_key(normalized["data"]))
            if normalized.get("bg"):
                input_keys.add(_path_key(normalized["bg"]))
    reserved_targets = set()
    written, failed, results, datasets, products = [], [], [], [], []
    curve_files = []
    total = len(rows)
    for index, row in enumerate(rows, start=1):
        label = os.path.basename(str((row or {}).get("data") or "?"))
        if progress is not None:
            try:
                progress(index, total, label)
            except Exception:        # noqa: BLE001 - progress must not break a run
                pass
        try:
            if shared_chirp is None:
                dataset, steps, source_paths, data_path = _run_row_dataset(
                    row, pipeline, chirp_step, use_raw=use_raw)
            else:
                normalized = normalize_row(row)
                source, steps, created = _run_shared_chirp_row(
                    normalized, shared_chirp, sources)
                dataset, data_path = created[-1], normalized["data"]
                source_paths = [data_path]
            row_products = []
            if resolved_options is not None:
                row_products = run_row_products(dataset, resolved_options)
                for product in row_products:
                    product["source"] = data_path
            target = None
            if write:
                output = _row_output_path(row, steps, data_path, outdir)
                stem = os.path.splitext(output)[0]
                curve_targets = [stem + "_" + product["kind"] + ".csv"
                                 for product in row_products]
                targets = curve_targets if use_raw else [output] + curve_targets
                for path in targets:
                    _check_output_target(path, source_paths, input_keys,
                                         reserved_targets)
                exclusive = shared_chirp is not None
                if not use_raw:
                    _write_output(
                        output, lambda path: write_dataset_csv(path, dataset),
                        reserved_targets, exclusive=exclusive)
                    target = output
                    written.append(target)
                for path, product in zip(curve_targets, row_products):
                    _write_output(
                        path, lambda dest: averages.write_average_csv(dest, product),
                        reserved_targets, exclusive=exclusive)
                    product["target"] = path
                    curve_files.append(path)
            products.extend(row_products)
            keep_dataset = (not write if resolved_options is None
                            else resolved_options["add_to_workspace"])
            if keep_dataset:
                datasets.append(dataset)
            entry = {
                "data": str((row or {}).get("data") or ""), "ok": True,
                "target": target,
                "dataset": dataset if keep_dataset else None,
                "products": row_products, "error": None,
            }
            if shared_chirp is not None and shared_chirp.get("estimate_offset"):
                entry["offset_ps"] = steps[-1]["params"]["fit"]["offset_ps"]
            if shared_chirp is not None and keep_dataset:
                entry["chain"] = (source, steps, created)
            results.append(entry)
        except Exception as exc:     # noqa: BLE001 - one bad file must not stop the batch
            message = "%s: %s" % (label, exc)
            failed.append(message)
            results.append({"data": str((row or {}).get("data") or ""),
                            "ok": False, "target": None, "dataset": None,
                            "products": [], "error": str(exc)})
            continue
    summary = {"written": written, "failed": failed, "results": results,
               "outdir": outdir, "datasets": datasets,
               "suffix": pipeline_suffix_chain(effective_steps(pipeline))}
    if resolved_options is not None:
        summary["options"] = resolved_options
        summary["products"] = products
        summary["curve_files"] = curve_files
        try:
            summary["rows"] = normalize_rows(rows, default_chirp=chirp_step)
        except ValueError:
            summary["rows"] = [dict(row) for row in rows if isinstance(row, dict)]
    return summary


def run_manifest(path, pipeline, outdir=None, chirp_step=None, progress=None):
    """Convenience wrapper: load a manifest and run it."""
    rows = load_manifest(path)
    if not outdir:
        outdir = os.path.dirname(rows[0]["data"])
    return run_rows(rows, pipeline, outdir, chirp_step=chirp_step,
                    progress=progress)


# --------------------------------------------------------------------------- #
# 批处理运行记录（v3.7.0）
# --------------------------------------------------------------------------- #
def next_batch_id(records):
    """Allocate the next stable batch record id (batch-1, batch-2, ...)."""
    highest = 0
    for record in records or []:
        if not isinstance(record, dict):
            continue
        value = str(record.get("id") or "")
        if value.startswith("batch-") and value[6:].isdigit():
            highest = max(highest, int(value[6:]))
    return "batch-%d" % (highest + 1)


def batch_record(result, rows, pipeline, options, name="", at=None,
                 record_id=None, chirp_step=None, chirp_curve=None):
    """Build the durable record of one applied batch run."""
    normalized = []
    for row in rows or []:
        try:
            normalized.append(normalize_row(row))
        except ValueError:
            if isinstance(row, dict):
                normalized.append(dict(row))
            else:
                normalized.append({"data": "", "bg": "", "bg_mode": "recorded",
                                   "first_n": None, "chirp": None, "out": ""})
    options = normalize_options(options)
    results = list(result.get("results") or [])
    record_rows = []
    ok_count = 0
    for index, row in enumerate(normalized):
        item = results[index] if index < len(results) else {}
        entry = dict(row)
        entry["ok"] = bool(item.get("ok"))
        entry["target"] = item.get("target")
        entry["error"] = item.get("error")
        if "offset_ps" in item:
            entry["offset_ps"] = item["offset_ps"]
        if entry["ok"]:
            ok_count += 1
        record_rows.append(entry)
    products = []
    for product in result.get("products") or []:
        products.append({
            "kind": str(product.get("kind") or ""),
            "label": str(product.get("label") or ""),
            "source": str(product.get("source") or ""),
            **({"target": product["target"]} if product.get("target") else {}),
        })
    written = list(result.get("written") or [])
    failed = list(result.get("failed") or [])
    return {
        "format": BATCH_RECORD_FORMAT,
        "version": BATCH_RECORD_VERSION,
        "id": str(record_id or next_batch_id([])),
        "created_at": at or datetime.now().isoformat(timespec="seconds"),
        "name": str(name or ""),
        "chirp_step": None if chirp_step in (None, "") else int(chirp_step),
        "chirp": (None if not isinstance(chirp_curve, dict)
                  else {"step": chirp_curve.get("step"),
                        "a": chirp_curve.get("a"),
                        "b": chirp_curve.get("b"),
                        "c": chirp_curve.get("c"),
                        "wl_bounds": chirp_curve.get("wl_bounds")}),
        "pipeline": json.loads(json.dumps(json_safe(pipeline))),
        "pipeline_summary": pipeline_recipe_summary(pipeline),
        "options": options,
        "rows": record_rows,
        "written": written,
        "failed": failed,
        "products": products,
        "counts": {
            "rows": len(normalized),
            "ok": ok_count,
            "failed": len(failed),
            "written": len(written),
            "datasets": len(result.get("datasets") or []),
            "curves": len(products),
        },
    }


def summarize_batch_record(record):
    """One-line summary of a batch record for the UI / operation log."""
    record = record if isinstance(record, dict) else {}
    counts = record.get("counts") or {}
    options = normalize_options(record.get("options"))
    targets = []
    if options["write_csv"]:
        targets.append("CSV")
    if options["add_to_workspace"]:
        targets.append("workspace")
    if averages_enabled(options):
        targets.append("averages")
    text = "%d file(s) -> %s" % (counts.get("rows", 0),
                                 " + ".join(targets) if targets else "no output")
    if counts.get("failed"):
        text += "; %d failed" % counts["failed"]
    if record.get("chirp_step"):
        text += "; chirp step %s" % record.get("chirp_step")
    return text


# --------------------------------------------------------------------------- #
# 批处理配方（v3.7.0）
# --------------------------------------------------------------------------- #
def _relpath(path_value, base_dir):
    path_value = os.path.abspath(str(path_value))
    try:
        return os.path.relpath(path_value, base_dir)
    except ValueError:
        return path_value


def recipe_from_rows(rows, pipeline, options, name="", chirp_step=None):
    """Build a portable batch recipe from the current session settings."""
    normalized = normalize_rows(rows)
    return {
        "format": RECIPE_FORMAT,
        "version": RECIPE_VERSION,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "name": str(name or ""),
        "chirp_step": None if chirp_step in (None, "") else int(chirp_step),
        "pipeline": json.loads(json.dumps(json_safe(pipeline))),
        "options": normalize_options(options),
        "rows": normalized,
    }


def validate_recipe(payload):
    """Normalize and validate a batch recipe payload (raises ValueError)."""
    if not isinstance(payload, dict):
        raise ValueError("A batch recipe must be a JSON object.")
    if payload.get("format") != RECIPE_FORMAT:
        raise ValueError(f"Not an {APP_NAME} batch recipe: {payload.get('format')!r}")
    try:
        version = int(payload.get("version") or 0)
    except (TypeError, ValueError):
        version = 0
    if version < 1 or version > RECIPE_VERSION:
        raise ValueError("Unsupported batch recipe version: %r"
                         % (payload.get("version"),))
    pipeline = [step for step in (payload.get("pipeline") or [])
                if isinstance(step, dict)]
    rows_raw = payload.get("rows") or []
    if not isinstance(rows_raw, list):
        raise ValueError("The batch recipe rows must be a list.")
    rows = []
    for row in rows_raw:
        if not isinstance(row, dict):
            raise ValueError("Every batch recipe row must be an object.")
        try:
            rows.append(normalize_row(row))
        except ValueError as exc:
            raise ValueError("Invalid batch recipe row: %s" % exc)
    chirp_step = payload.get("chirp_step")
    if chirp_step in (None, ""):
        chirp_step = None
    else:
        try:
            chirp_step = int(chirp_step)
        except (TypeError, ValueError):
            raise ValueError("The batch recipe chirp step must be an integer.")
        if chirp_step < 1:
            raise ValueError("The batch recipe chirp step must be >= 1.")
    return {
        "format": RECIPE_FORMAT,
        "version": version,
        "created_at": str(payload.get("created_at") or ""),
        "name": str(payload.get("name") or ""),
        "chirp_step": chirp_step,
        "pipeline": pipeline,
        "options": normalize_options(payload.get("options")),
        "rows": rows,
    }


def save_recipe(path, recipe):
    """Write a batch recipe JSON (row paths relative to the recipe file)."""
    path = os.path.abspath(path)
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    data = validate_recipe(recipe)
    data["created_at"] = datetime.now().isoformat(timespec="seconds")
    for row in data["rows"]:
        for key in ("data", "bg"):
            value = row.get(key) or ""
            if value:
                row[key] = _relpath(value, directory)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2,
                  allow_nan=False)
    return path


def load_recipe(path):
    """Read + validate a batch recipe; row paths resolve next to the file."""
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise ValueError("Batch recipe not found: %s" % path)
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            payload = json.load(handle)
    except (OSError, ValueError) as exc:
        raise ValueError("Unable to read batch recipe %s: %s" % (path, exc))
    data = validate_recipe(payload)
    base_dir = os.path.dirname(path)
    for row in data["rows"]:
        for key in ("data", "bg"):
            value = row.get(key) or ""
            if value and not os.path.isabs(value):
                row[key] = os.path.normpath(os.path.join(base_dir, value))
    data["path"] = path
    return data
