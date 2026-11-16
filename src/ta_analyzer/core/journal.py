# -*- coding: utf-8 -*-
"""操作日志（v3.7.0）。

流水线记录（pipeline steps）只描述改变矩阵的数据步骤与少量视图步骤；批处理
运行、导出、项目保存、保留曲线等用户操作过去只有零散记录。本模块提供一个
append-only 的操作日志模型：每条记录都带时间、种类、动作、目标、参数与状态，
可写入 .tas 项目、导出为文本，并驱动 Pipeline 面板的 History 标签页。

只依赖标准库，core 层保持 Qt-free。
"""
import json
from datetime import datetime

JOURNAL_KINDS = ("input", "pipeline", "view", "retain", "average",
                 "batch", "export", "project", "recipe", "undo")
KIND_LABELS = {
    "input": "Input",
    "pipeline": "Pipeline",
    "view": "View",
    "retain": "Retain",
    "average": "Average",
    "batch": "Batch",
    "export": "Export",
    "project": "Project",
    "recipe": "Recipe",
    "undo": "Undo",
}
TARGET_KINDS = ("file", "node", "dataset", "output", "batch", "recipe",
                "project", "other")
STATUSES = ("ok", "failed", "skipped")


def _json_safe(value):
    """Local json-safety helper (core.kernel import would be circular)."""
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    try:
        import numpy as np
        if isinstance(value, np.ndarray):
            return _json_safe(value.tolist())
        if isinstance(value, (bool, np.bool_)):
            return bool(value)
        if isinstance(value, (np.integer, int)):
            return int(value)
        if isinstance(value, (np.floating, float)):
            number = float(value)
            return number if np.isfinite(number) else None
    except Exception:       # noqa: BLE001 - numpy is only an optimisation here
        pass
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if value == value and value not in (
            float("inf"), float("-inf")) else None
    return str(value)


def next_entry_id(entries):
    """Allocate the next stable journal id (j1, j2, ...)."""
    highest = 0
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        value = str(entry.get("id") or "")
        if value.startswith("j") and value[1:].isdigit():
            highest = max(highest, int(value[1:]))
    return "j%d" % (highest + 1)


def _targets(targets):
    result = []
    for item in targets or ():
        if isinstance(item, dict):
            kind = str(item.get("kind") or "other")
            if kind not in TARGET_KINDS:
                kind = "other"
            result.append({
                "kind": kind,
                "ref": "" if item.get("ref") is None else str(item.get("ref")),
                "name": str(item.get("name") or ""),
            })
        elif item is not None:
            result.append({"kind": "other", "ref": str(item), "name": ""})
    return result


def new_entry(kind, action, label, params=None, targets=None, status="ok",
              detail="", at=None, entry_id=None):
    """Build one journal entry (call append_entry to store it)."""
    kind = str(kind or "other")
    if kind not in JOURNAL_KINDS:
        kind = "other"
    status = str(status or "ok")
    if status not in STATUSES:
        status = "ok"
    stamp = at or datetime.now().isoformat(timespec="seconds")
    return {
        "id": str(entry_id or ""),
        "time": str(stamp),
        "kind": kind,
        "action": str(action or ""),
        "label": str(label or action or ""),
        "targets": _targets(targets),
        "params": _json_safe(params) if isinstance(params, dict) else {},
        "status": status,
        "detail": str(detail or ""),
    }


def sanitize_entry(entry):
    """Return a stable, JSON-safe copy of one entry (tolerant to old data)."""
    entry = entry if isinstance(entry, dict) else {}
    return new_entry(
        entry.get("kind", "other"),
        entry.get("action", ""),
        entry.get("label", ""),
        params=entry.get("params") or {},
        targets=entry.get("targets") or [],
        status=entry.get("status", "ok"),
        detail=entry.get("detail", ""),
        at=entry.get("time"),
        entry_id=entry.get("id"),
    )


def append_entry(entries, entry, limit=None):
    """Append one entry in place, dropping the oldest beyond the limit."""
    if entries is None:
        raise ValueError("A journal list is required.")
    entry = sanitize_entry(entry)
    # Allocate a unique id on append (callers may reuse a template entry).
    if not entry.get("id") or any(
            isinstance(item, dict) and item.get("id") == entry["id"]
            for item in entries):
        entry["id"] = next_entry_id(entries)
    entries.append(entry)
    if limit and len(entries) > int(limit):
        del entries[:len(entries) - int(limit)]
    return entries


def entries_from_payload(payload):
    """Load a journal from a project payload; drop anything malformed."""
    if not isinstance(payload, list):
        return []
    result = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        try:
            result.append(sanitize_entry(item))
        except Exception:       # noqa: BLE001 - one bad entry must not stop open
            continue
    return result


def _time_text(stamp):
    try:
        parsed = datetime.fromisoformat(str(stamp))
        return parsed.strftime("%H:%M:%S")
    except (TypeError, ValueError):
        return str(stamp or "")[-8:]


def entry_time_text(entry):
    return _time_text((entry or {}).get("time"))


def entry_kind_text(entry):
    entry = entry or {}
    return KIND_LABELS.get(entry.get("kind"), str(entry.get("kind") or ""))


def entry_target_text(entry):
    """Compact list of the entry's targets (max 3 then a count)."""
    names = []
    for target in (entry or {}).get("targets") or []:
        name = target.get("name") or target.get("ref") or ""
        if name:
            names.append(str(name))
    if not names:
        return ""
    shown = names[:3]
    text = ", ".join(shown)
    if len(names) > 3:
        text += " +%d" % (len(names) - 3)
    return text


def _format_value(value):
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return "%g" % value
    if isinstance(value, dict):
        try:
            text = json.dumps(value, ensure_ascii=False, sort_keys=True)
        except (TypeError, ValueError):
            text = str(value)
        return text if len(text) <= 60 else text[:57] + "..."
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_format_value(item) for item in value) + "]"
    return str(value)


def entry_params_text(entry, limit=160):
    """Compact key=value rendering of the recorded parameters."""
    params = (entry or {}).get("params")
    if not isinstance(params, dict) or not params:
        return ""
    pieces = ["%s=%s" % (key, _format_value(params[key]))
              for key in params]
    text = ", ".join(pieces)
    return text if len(text) <= limit else text[:limit - 3] + "..."


def entry_detail_text(entry):
    """The most useful single line: status/detail or recorded params."""
    entry = entry or {}
    detail = str(entry.get("detail") or "")
    params = entry_params_text(entry)
    if detail and params:
        return detail + " | " + params
    return detail or params


def journal_text(entries, heading="Operation Journal"):
    """Human-readable dump of the journal (used by the operation log export)."""
    lines = [str(heading), "=" * 40, ""]
    if not entries:
        lines.append("  (no recorded operations)")
        return "\n".join(lines) + "\n"
    for entry in entries:
        entry = sanitize_entry(entry)
        targets = entry_target_text(entry)
        line = "  [%s] %-8s %s" % (entry_time_text(entry),
                                   entry_kind_text(entry),
                                   entry.get("label") or entry.get("action"))
        lines.append(line)
        if targets:
            lines.append("           targets: " + targets)
        params = entry_params_text(entry)
        if params:
            lines.append("           params : " + params)
        if entry.get("status") != "ok":
            lines.append("           status : " + str(entry.get("status")))
        if entry.get("detail"):
            lines.append("           detail : " + str(entry.get("detail")))
    return "\n".join(lines) + "\n"
