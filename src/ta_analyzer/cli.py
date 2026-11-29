# -*- coding: utf-8 -*-
"""无界面批处理入口（P3：从 v1 main.py 迁出）。

来源：v1 main.py:10884-11090（CLI_USAGE / load_recipe_payload /
recipe_source_paths / run_recipe_cli）与 11091-11123（_enable_cli_output）。
除模块头、导入与切片接缝处的空行外未改动；GUI 版本在 P4-P7 落地前，v2 只提供这条路径。
"""
import io
import json
import os
import sys

from . import APP_NAME
from .core import batch as batch_core
from .core.data import Dataset, write_dataset_csv
from .core.kernel import (ensure_not_source_file, pipeline_step_summary,
                          pipeline_suffix_chain)
from .core.pipeline import apply_pipeline_steps


CLI_USAGE = ("Usage: py main.py --recipe <project.tas> "
             "[--files a.csv a.ufs ... | --manifest batch.csv] "
             "[--out DIR] [--group single|recorded|all] [--tolerance PS] "
             "[--resample] [--show]")


def load_recipe_payload(path):
    """Read a project/recipe JSON and return (payload, base_dir)."""
    with open(path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict) or payload.get("format") != "TA Analyzer Project":
        raise ValueError(f"Not an {APP_NAME} project: {path}")
    return payload, os.path.dirname(os.path.abspath(path))


def recipe_source_paths(payload, base_dir):
    """Map every recorded source id to a usable data-file path (CSV/UFS)."""
    sources = [entry for entry in (payload.get("sources") or [])
               if isinstance(entry, dict)]
    if not sources:
        sources = [{"id": "s%d" % (index + 1), "rel_path": rel}
                   for index, rel in enumerate(payload.get("files") or [])]
    resolved = {}
    for entry in sources:
        node_id = str(entry.get("id"))
        absolute = entry.get("path")
        relative = entry.get("rel_path")
        if absolute and os.path.isabs(absolute):
            if os.path.isfile(absolute):
                resolved[node_id] = absolute
                continue
            if not relative:
                resolved[node_id] = absolute
                continue
        if relative:
            resolved[node_id] = os.path.abspath(os.path.join(base_dir, relative))
        elif absolute:
            resolved[node_id] = absolute
    return sources, resolved


def run_recipe_cli(argv):
    """Headless batch runner: apply a recorded pipeline to data files (CSV/UFS)."""
    options = {"recipe": None, "files": [], "out": None, "group": "recorded",
               "show": False, "help": False, "tolerance": None, "resample": False,
               "manifest": None}
    index = 0
    while index < len(argv):
        token = argv[index]
        if token in ("--recipe", "--run-recipe", "-r"):
            index += 1
            if index >= len(argv):
                print("--recipe needs a path")
                return 2
            options["recipe"] = argv[index]
        elif token == "--files":
            index += 1
            while index < len(argv) and not argv[index].startswith("--"):
                options["files"].append(argv[index])
                index += 1
            continue
        elif token == "--manifest":
            index += 1
            if index >= len(argv):
                print("--manifest needs a path")
                return 2
            options["manifest"] = argv[index]
        elif token == "--out":
            index += 1
            if index >= len(argv):
                print("--out needs a path")
                return 2
            options["out"] = argv[index]
        elif token == "--group":
            index += 1
            if index >= len(argv):
                print("--group needs a value")
                return 2
            options["group"] = argv[index]
        elif token == "--tolerance":
            index += 1
            if index >= len(argv):
                print("--tolerance needs a value in ps")
                return 2
            try:
                options["tolerance"] = float(argv[index])
            except ValueError:
                print("--tolerance must be a number of ps")
                return 2
            if options["tolerance"] < 0:
                print("--tolerance must not be negative")
                return 2
        elif token == "--resample":
            options["resample"] = True
        elif token == "--show":
            options["show"] = True
        elif token in ("--help", "-h"):
            options["help"] = True
        else:
            print("Unknown argument: %s" % token)
            print(CLI_USAGE)
            return 2
        index += 1

    if options["help"] and not options["recipe"]:
        print(CLI_USAGE)
        return 0
    if not options["recipe"]:
        print("--recipe needs a path")
        print(CLI_USAGE)
        return 2
    try:
        payload, base_dir = load_recipe_payload(options["recipe"])
    except Exception as exc:
        print("Unable to read %s: %s" % (options["recipe"], exc))
        return 1

    pipeline = [step for step in (payload.get("pipeline") or [])
                if isinstance(step, dict)]
    if not pipeline:
        print("This project has no recorded pipeline.")
        return 1
    _sources, recorded_paths = recipe_source_paths(payload, base_dir)

    source_ids = []
    for step in pipeline:
        for node_id in (step.get("inputs") or []):
            node_id = str(node_id)
            if node_id.startswith("s") and node_id not in source_ids:
                source_ids.append(node_id)
    if not source_ids:
        print("The pipeline does not reference any source data file.")
        return 1

    if options["show"]:
        print("Recorded pipeline (%d step(s)):" % len(pipeline))
        if options["tolerance"] is not None or options["resample"]:
            print("  run overrides: tolerance=%s resample=%s"
                  % (options["tolerance"], "linear" if options["resample"] else "recorded"))
        for position, step in enumerate(pipeline):
            summary = pipeline_step_summary(step)
            print("  %d. %-20s inputs=%s" % (
                position + 1, step.get("op"),
                ",".join(str(v) for v in (step.get("inputs") or []))))
            if summary:
                print("      settings: %s" % summary)
            print("      params:   %s" % json.dumps(step.get("params") or {},
                                                    ensure_ascii=False,
                                                    sort_keys=True))

    if options["manifest"]:
        if options["files"]:
            print("--manifest and --files cannot be used together.")
            return 2
        try:
            rows = batch_core.load_manifest(options["manifest"])
        except Exception as exc:
            print("Unable to read manifest %s: %s"
                  % (options["manifest"], exc))
            return 1
        outdir = options["out"] or os.path.dirname(rows[0]["data"])
        try:
            result = batch_core.run_rows(rows, pipeline, outdir)
        except Exception as exc:
            print("Batch failed: %s" % exc)
            return 1
        for item in result["results"]:
            label = os.path.basename(item["data"])
            if item["ok"]:
                print("OK   %s -> %s"
                      % (label, os.path.basename(item["target"])))
            else:
                print("FAIL %s: %s" % (label, item["error"]))
        print("")
        print("%d file(s) written, %d failed."
              % (len(result["written"]), len(result["failed"])))
        return 0 if not result["failed"] else 1

    files = options["files"]
    checked = not files
    if not files:
        files = [recorded_paths.get(node_id) for node_id in source_ids]
        missing = [node_id for node_id, path in zip(source_ids, files) if not path]
        if missing:
            print("The recording has no usable path for source(s): %s"
                  % ", ".join(missing))
            print("Pass --files to supply them (in recorded order).")
            return 1

    size = max(1, len(source_ids))
    group_mode = options["group"]
    if group_mode == "single":
        groups = [[path] for path in files]
    elif group_mode == "all":
        groups = [list(files)]
    else:
        groups = [list(files[i:i + size]) for i in range(0, len(files), size)]
        if groups and len(groups[-1]) < size:
            dropped = groups.pop()
            print("Skipped %d file(s) without a complete group: %s"
                  % (len(dropped), ", ".join(os.path.basename(p) for p in dropped)))

    suffix = pipeline_suffix_chain(pipeline)

    run_overrides = {}
    if options["tolerance"] is not None:
        run_overrides["time_tolerance"] = options["tolerance"]
    if options["resample"]:
        run_overrides["resample"] = "linear"
    overrides = {"*": run_overrides} if run_overrides else {}

    written, failed = [], []
    for group in groups:
        label = os.path.basename(group[0]) if group else "?"
        try:
            node_map = {}
            for node_id, path in zip(source_ids, group):
                node_map[node_id] = Dataset(path)
            created, report = apply_pipeline_steps(node_map, pipeline, check=checked,
                                                   param_overrides=overrides)
            if not created:
                raise ValueError("the pipeline produced no output")
            outdir = options["out"] or os.path.dirname(os.path.abspath(group[0]))
            if not os.path.isdir(outdir):
                os.makedirs(outdir)
            target = os.path.join(
                outdir,
                "%s%s.csv" % (os.path.splitext(os.path.basename(group[0]))[0], suffix))
            ensure_not_source_file(target, group)
            write_dataset_csv(target, created[-1])
            written.append(target)
            statuses = ", ".join("%s:%s" % (item["id"], item["status"])
                                 for item in report)
            print("OK   %s -> %s  [%s]" % (label, os.path.basename(target), statuses))
        except Exception as exc:
            failed.append("%s: %s" % (label, exc))
            print("FAIL %s: %s" % (label, exc))

    print("")
    print("%d file(s) written, %d failed." % (len(written), len(failed)))
    return 1 if failed else 0

def _enable_cli_output():
    """Make printing safe (and useful) in the packaged windowed build.

    A PyInstaller windowed exe has no console attached, so sys.stdout is None
    and a plain print() raises - the bootloader then shows a blocking traceback
    dialog.  When the exe was started from a console we re-attach to it so the
    batch runner still reports what it did; otherwise output is discarded.
    """
    if sys.stdout is not None and sys.stderr is not None:
        return
    stream = None
    if os.name == "nt":
        try:
            import ctypes
            if ctypes.windll.kernel32.AttachConsole(-1):
                stream = open("CONOUT$", "w", encoding="utf-8", buffering=1)
        except Exception:
            stream = None
    if stream is None:
        class _NullStream(io.TextIOBase):
            def write(self, text):
                return len(text)

            def flush(self):
                pass

        stream = _NullStream()
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream
