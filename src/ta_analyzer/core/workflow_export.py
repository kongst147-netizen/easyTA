# -*- coding: utf-8 -*-
"""Shared Qt-free workflow bundle exporter (primary dir + processed/ mirror).

Both the interactive GUI bridge (Milestone 1) and the headless batch CLI
(Milestone 2) call this module so exported CSVs, reproducible `.tas` recipes,
and human-readable `_workflow.md` provenance reports stay identical.

Dual-location guarantee:
- Primary exports are written to `primary_dir` (never overwriting any raw
  source file, enforced via `ensure_not_source_file`).
- When `keep_processed_copy=True`, a mirror copy is also written to
  `<primary_dir>/processed/`. Inside `processed/`, the `.tas` project payload
  is rebuilt against the `processed/` directory so `sources[*].rel_path`
  points back to the original raw files (e.g. `..\\sample.csv`) while keeping
  their absolute `path`, and `_workflow.md` includes both relative Markdown
  links and clickable `file:///` URIs pointing back to the original raw data.
"""
from datetime import datetime
import json
import os
from pathlib import Path
from urllib.parse import quote

from .. import APP_NAME
from ..io.sources import _relative_or_absolute, source_file_record
from . import journal as journal_core
from .data import write_dataset_csv
from .kernel import (
    PIPELINE_OP_LABELS,
    VIEW_OPS,
    ensure_not_source_file,
    json_safe,
    pipeline_step_summary,
)


def _markdown_link_path(path_text):
    """Format a relative path as a portable POSIX-style Markdown link target."""
    posix = str(path_text).replace("\\", "/")
    return quote(posix, safe="/._-~:()")


def _file_uri(abs_path):
    """Convert a local filesystem path into a clickable file:/// URI."""
    try:
        return Path(os.path.abspath(abs_path)).as_uri()
    except ValueError:
        normalized = os.path.abspath(abs_path).replace("\\", "/")
        return "file:///" + quote(normalized.lstrip("/"), safe="/._-~:")


def _format_mtime(mtime):
    if mtime is None:
        return "-"
    try:
        return datetime.fromtimestamp(float(mtime)).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OSError):
        return "-"


def normalize_source_records(sources):
    """Normalize a sequence of paths or source dicts into integrity records."""
    records = []
    seen = set()
    for item in sources or ():
        if isinstance(item, dict):
            path = item.get("path")
            if not path:
                continue
            abs_path = os.path.abspath(str(path))
            key = os.path.normcase(abs_path)
            if key in seen:
                continue
            seen.add(key)
            rec = dict(item)
            rec["path"] = abs_path
            if rec.get("size") is None or rec.get("sha256") is None:
                fresh = source_file_record(abs_path)
                rec.setdefault("size", fresh.get("size"))
                rec.setdefault("mtime", fresh.get("mtime"))
                rec.setdefault("sha256", fresh.get("sha256"))
            rec.setdefault("name", os.path.basename(abs_path))
            records.append(rec)
        elif item:
            abs_path = os.path.abspath(str(item))
            key = os.path.normcase(abs_path)
            if key in seen:
                continue
            seen.add(key)
            fresh = source_file_record(abs_path)
            fresh["name"] = os.path.basename(abs_path)
            records.append(fresh)
    return records


def build_headless_project_payload(
    sources,
    pipeline,
    target_path,
    *,
    current_node=None,
    journal=None,
):
    """Build a valid TA Analyzer Project v2.1 dict without Qt."""
    base_dir = os.path.dirname(os.path.abspath(str(target_path)))
    source_entries = []
    for idx, item in enumerate(sources or (), 1):
        if isinstance(item, dict):
            node_id = str(item.get("id") or f"s{idx}")
            path = item.get("path")
            if not path:
                continue
            rec = dict(item)
            rec["path"] = os.path.abspath(str(path))
            if rec.get("size") is None or rec.get("sha256") is None:
                fresh = source_file_record(rec["path"])
                rec.setdefault("size", fresh.get("size"))
                rec.setdefault("mtime", fresh.get("mtime"))
                rec.setdefault("sha256", fresh.get("sha256"))
            name = str(rec.get("name") or os.path.basename(rec["path"]))
        else:
            node_id = f"s{idx}"
            rec = source_file_record(str(item))
            name = os.path.basename(rec["path"])
        source_entries.append({
            "id": node_id,
            "name": name,
            "path": rec["path"],
            "rel_path": _relative_or_absolute(rec["path"], base_dir),
            "size": rec.get("size"),
            "mtime": rec.get("mtime"),
            "sha256": rec.get("sha256"),
        })

    if current_node is None and pipeline:
        last_data = [
            step for step in pipeline
            if isinstance(step, dict) and step.get("op") not in VIEW_OPS
        ]
        if last_data:
            current_node = last_data[-1].get("id")
    if current_node is None and source_entries:
        current_node = source_entries[0]["id"]

    payload = {
        "format": "TA Analyzer Project",
        "version": "2.1",
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "files": [entry["rel_path"] for entry in source_entries],
        "sources": source_entries,
        "current_node": current_node,
        "current_index": 0 if source_entries else None,
        "pipeline": list(pipeline or []),
        "journal": journal_core.entries_from_payload(list(journal or [])),
        "batches": [],
        "kinetics_fits": [],
        "global_kinetics_fits": [],
        "power_series": [],
        "retained_kinetics": [],
        "retained_spectra": [],
        "settings": {},
    }
    return json_safe(payload)


def _write_json_file(path, payload):
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(json_safe(payload), handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def render_workflow_markdown(
    *,
    title,
    source_records,
    pipeline,
    output_files,
    report_dir,
    diagnostics=None,
    journal=None,
    tas_path=None,
):
    """Render a human-readable Markdown workflow provenance report."""
    report_dir = os.path.abspath(str(report_dir))
    now_text = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lines = [
        f"# {title}",
        "",
        f"- **Generated by**: `{APP_NAME}`",
        f"- **Timestamp**: `{now_text}`",
        f"- **Report directory**: `{report_dir}`",
        "",
        "## Original Source Files",
        "",
    ]

    if not source_records:
        lines.append("_(No source files recorded.)_")
    else:
        lines.append("| ID | Relative Link | Absolute Link | Size (bytes) | Modified | SHA-256 |")
        lines.append("| --- | --- | --- | ---: | --- | --- |")
        for idx, rec in enumerate(source_records, 1):
            node_id = str(rec.get("id") or f"s{idx}")
            abs_path = os.path.abspath(str(rec["path"]))
            rel = _relative_or_absolute(abs_path, report_dir)
            rel_link = f"[{rel}]({_markdown_link_path(rel)})"
            uri_link = f"[{rec.get('name') or os.path.basename(abs_path)}]({_file_uri(abs_path)})"
            size_text = str(rec.get("size")) if rec.get("size") is not None else "-"
            mtime_text = _format_mtime(rec.get("mtime"))
            sha_text = f"`{rec['sha256']}`" if rec.get("sha256") else "-"
            lines.append(f"| `{node_id}` | {rel_link} | {uri_link} | {size_text} | {mtime_text} | {sha_text} |")

    lines.extend(["", "## Processing Pipeline", ""])
    data_steps = [
        step for step in (pipeline or [])
        if isinstance(step, dict) and step.get("op") not in VIEW_OPS
    ]
    if not data_steps:
        lines.append("_(No matrix-modifying steps recorded.)_")
    else:
        for index, step in enumerate(data_steps, 1):
            op = step.get("op")
            label = PIPELINE_OP_LABELS.get(op, str(op))
            step_id = step.get("id") or f"n{index}"
            inputs = ", ".join(str(v) for v in (step.get("inputs") or []))
            summary = pipeline_step_summary(step)
            params = json.dumps(json_safe(step.get("params") or {}), ensure_ascii=False, sort_keys=True)
            verify = step.get("verify") or {}
            lines.append(f"### Step {index}: {label} (`{step_id}`)")
            lines.append("")
            if summary:
                lines.append(f"- **Summary**: {summary}")
            lines.append(f"- **Inputs**: `{inputs}`")
            lines.append(f"- **Params**: `{params}`")
            if verify.get("sha256"):
                lines.append(f"- **Output SHA-256**: `{verify['sha256']}`")
            lines.append("")

    if diagnostics:
        lines.extend(["## Diagnostics", ""])
        lines.append("```json")
        lines.append(json.dumps(json_safe(diagnostics), ensure_ascii=False, indent=2))
        lines.append("```")
        lines.append("")

    lines.extend(["## Exported Files", ""])
    if not output_files:
        lines.append("_(No files written.)_")
    else:
        for path in output_files:
            abs_out = os.path.abspath(str(path))
            rel_out = _relative_or_absolute(abs_out, report_dir)
            lines.append(f"- [{rel_out}]({_markdown_link_path(rel_out)}) (`{abs_out}`)")

    if tas_path:
        abs_tas = os.path.abspath(str(tas_path))
        lines.extend([
            "",
            "## Reproducible Replay",
            "",
            "Open the saved `.tas` project in easyTA or replay headlessly:",
            "",
            "```powershell",
            f'py main.py --recipe "{abs_tas}"',
            "```",
        ])

    if journal:
        lines.extend(["", "## Operation Journal", "", "```text"])
        lines.append(journal_core.journal_text(journal).rstrip())
        lines.extend(["```"])

    lines.append("")
    return "\n".join(lines)


def _target_csv_name(stem, suffix_or_filename):
    text = str(suffix_or_filename or "").strip()
    if not text:
        return f"{stem}_processed.csv"
    if text.lower().endswith(".csv"):
        return os.path.basename(text)
    return f"{stem}{text}.csv"


def export_workflow_bundle(
    *,
    primary_dir,
    stem,
    datasets_to_export,
    source_records,
    pipeline,
    project_payload_builder=None,
    keep_processed_copy=True,
    export_csv=True,
    export_tas=True,
    export_md=True,
    export_log=True,
    log_text_builder=None,
    diagnostics=None,
    journal=None,
    title=None,
):
    """Write CSV / `.tas` / `_workflow.md` / `_log.txt` to primary_dir and processed/."""
    primary_dir = os.path.abspath(str(primary_dir))
    os.makedirs(primary_dir, exist_ok=True)

    norm_sources = normalize_source_records(source_records)
    source_paths = [rec["path"] for rec in norm_sources if rec.get("path")]

    if project_payload_builder is None:
        def project_payload_builder(target_path):
            return build_headless_project_payload(
                norm_sources, pipeline, target_path, journal=journal
            )

    report_title = title or f"easyTA Workflow Report — {stem}"

    def _write_into(target_dir):
        os.makedirs(target_dir, exist_ok=True)
        written = []
        csv_paths = []
        tas_path = None
        md_path = None
        log_path = None

        if export_csv:
            for dataset, suffix_or_name in datasets_to_export or ():
                if dataset is None:
                    continue
                csv_name = _target_csv_name(stem, suffix_or_name)
                csv_path = os.path.join(target_dir, csv_name)
                ensure_not_source_file(csv_path, source_paths)
                write_dataset_csv(csv_path, dataset)
                csv_paths.append(csv_path)
                written.append(csv_path)

        if export_tas:
            tas_path = os.path.join(target_dir, f"{stem}_workflow.tas")
            ensure_not_source_file(tas_path, source_paths)
            payload = project_payload_builder(tas_path)
            _write_json_file(tas_path, payload)
            written.append(tas_path)

        if export_log:
            log_path = os.path.join(target_dir, f"{stem}_log.txt")
            ensure_not_source_file(log_path, source_paths)
            if callable(log_text_builder):
                text = log_text_builder(csv_paths[0] if csv_paths else tas_path)
            else:
                text = journal_core.journal_text(journal or [])
            with open(log_path, "w", encoding="utf-8") as handle:
                handle.write(text)
            written.append(log_path)

        if export_md:
            md_path = os.path.join(target_dir, f"{stem}_workflow.md")
            ensure_not_source_file(md_path, source_paths)
            expected_files = list(written) + [md_path]
            md_text = render_workflow_markdown(
                title=report_title,
                source_records=norm_sources,
                pipeline=pipeline,
                output_files=expected_files,
                report_dir=target_dir,
                diagnostics=diagnostics,
                journal=journal,
                tas_path=tas_path,
            )
            with open(md_path, "w", encoding="utf-8") as handle:
                handle.write(md_text)
            written.append(md_path)

        return {
            "dir": target_dir,
            "files": written,
            "csv_files": csv_paths,
            "tas_path": tas_path,
            "md_path": md_path,
            "log_path": log_path,
        }

    primary_result = _write_into(primary_dir)
    processed_result = None
    if keep_processed_copy:
        processed_dir = os.path.join(primary_dir, "processed")
        processed_result = _write_into(processed_dir)

    return {
        "primary_dir": primary_dir,
        "processed_dir": processed_result["dir"] if processed_result else None,
        "primary_files": primary_result["files"],
        "processed_files": processed_result["files"] if processed_result else [],
        "primary": primary_result,
        "processed": processed_result,
        "sources": norm_sources,
    }
