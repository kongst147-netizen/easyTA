# -*- coding: utf-8 -*-
"""B3 流水线纯函数（b3-plan.md §1 行 1、§2.3）。

v1 把节点 id/记录结构揉在 TAApp 方法里（ui/app.py:2395-2413、2575-2593）。
B3 把与 Qt 无关的部分提到本模块，QtApp 只做状态粘合；这样冒烟与独立复核可以
直接对纯函数做断言，不必构造窗口。

数值/格式口径一律复用 core（P2 已与 v1 逐字节等价）：

* `matrix_fingerprint`：记录的 verify 指纹（sha256）；
* `pipeline_suffix_chain` / `pipeline_step_summary`：批处理文件名后缀与面板摘要；
* `json_safe`：params 的 JSON 安全化；
* `PIPELINE_OP_LABELS` / `VIEW_OPS`：算子显示名与视图步骤集合。
"""
import json
import os

import numpy as np

from ..core import averages
from ..core import batch as batch_core
from ..core import journal as journal_core
from ..core.kernel import (PIPELINE_OP_LABELS, VIEW_OPS, describe_chirp_detect,
                           describe_chirp_step, json_safe,
                           matrix_fingerprint, pipeline_step_summary,
                           pipeline_suffix_chain)

NODE_PREFIXES = ("s", "n", "v")
PIPELINE_COLUMNS = ("step", "op", "inputs", "params", "fingerprint")
PIPELINE_COLUMN_TITLES = {
    "step": "#",
    "op": "Operation",
    "inputs": "Inputs",
    "params": "Parameters",
    "fingerprint": "Fingerprint",
}
GROUP_MODES = ("group", "single", "all")
DEFAULT_GROUP_MODE = "group"


# --------------------------------------------------------------------------- #
# 节点 id（v1 _new_node_id / _ensure_node_id / _seed_node_ids）
# --------------------------------------------------------------------------- #
def new_node_id(prefix, node_seq, node_ids):
    """Allocate a stable id: sources s*, data steps n*, view steps v*."""
    if prefix not in node_seq:
        node_seq[prefix] = 0
    while True:
        node_seq[prefix] += 1
        node_id = "%s%d" % (prefix, node_seq[prefix])
        if node_id not in node_ids:
            break
    node_ids.add(node_id)
    return node_id


def ensure_node_id(dataset, node_seq, node_ids):
    """Give a dataset a source-node id (s*) once and return it."""
    node_id = getattr(dataset, "node_id", None)
    if node_id:
        node_ids.add(str(node_id))
        return str(node_id)
    dataset.node_id = new_node_id("s", node_seq, node_ids)
    return dataset.node_id


def seed_node_ids(ids, node_seq, node_ids):
    """Reserve ids (e.g. read from a project file) so new ones never collide."""
    for node_id in ids or ():
        if not node_id:
            continue
        node_id = str(node_id)
        node_ids.add(node_id)
        prefix = node_id[0]
        if (prefix in node_seq and len(node_id) > 1
                and node_id[1:].isdigit()):
            node_seq[prefix] = max(node_seq[prefix], int(node_id[1:]))


def reset_state():
    """Fresh (steps, node_ids, node_seq) triple（v1 _reset_pipeline_state 的口径）。"""
    return ([], set(), {"s": 0, "n": 0, "v": 0})


# --------------------------------------------------------------------------- #
# 记录（v1 _record_op / _record_view_op）
# --------------------------------------------------------------------------- #
def dataset_fingerprint(dataset):
    """verify 字段：与 v1 matrix_fingerprint 同口径的 sha256 记录。"""
    return matrix_fingerprint(dataset.times, dataset.wavelengths, dataset.data)


def curve_slice(dataset, which, index, mode):
    """The same sample and axes used by the live kinetics and spectrum views."""
    times = np.asarray(dataset.times, dtype=float)
    wavelengths = np.asarray(dataset.wavelengths, dtype=float)
    data = np.asarray(dataset.data, dtype=float)
    individual = getattr(dataset, "chirp_individual_data", None)
    if (mode == "individual" and np.ndim(individual) == 2
            and np.shape(individual) == data.shape):
        data = np.asarray(individual, dtype=float)
    if which == "bl":
        return wavelengths, data[:, index]
    individual_times = getattr(dataset, "chirp_individual_times", None)
    if (mode == "individual" and np.ndim(individual_times) == 2
            and np.shape(individual_times) == data.shape):
        times = np.asarray(individual_times[index], dtype=float)
    return times, data[index]


def rebuild_curve(dataset, recipe):
    """Recalculate a curve from the saved sample/range and optional scaling."""
    which = recipe["profile"]
    if which not in ("tr", "bl"):
        raise ValueError("Unknown curve profile.")
    if "range" in recipe:
        average = (averages.average_dataset_kinetics if which == "tr"
                   else averages.average_dataset_spectrum)
        result = average(dataset, *recipe["range"])
        x, y = result["x"], result["y"]
    else:
        index = int(recipe["index"])
        axis = dataset.wavelengths if which == "tr" else dataset.times
        if not 0 <= index < len(axis):
            raise ValueError("The recorded sample is outside the source axis.")
        x, y = curve_slice(dataset, which, index, recipe.get("mode", "common"))
    scale = float(recipe.get("unit_scale", 1.0))
    factor = recipe.get("factor")
    if factor is not None:
        y = (y * scale) * float(factor)
    elif which == "tr" and scale != 1.0:
        y = (y * scale) / scale
    return x, y


def record_op(op, inputs, params, dataset, node_seq, node_ids):
    """Append one data-step record and stamp the output dataset (v1 _record_op)."""
    input_ids = [ensure_node_id(item, node_seq, node_ids) for item in inputs]
    node_id = new_node_id("n", node_seq, node_ids)
    dataset.node_id = node_id
    dataset.parent_id = input_ids[0] if input_ids else None
    dataset.op = op
    record = {
        "id": node_id,
        "op": op,
        "inputs": input_ids,
        "params": json_safe(params),
        "output": {"name": dataset.name},
        "verify": dataset_fingerprint(dataset),
    }
    if getattr(dataset, "batch_source", None):
        record["output"]["batch_source"] = dataset.batch_source
    return record


def record_view_op(op, params, node_seq, node_ids, replace_existing=False,
                   coalesce=True, last_step=None):
    """Log a view step (explicit selection / one-shot normalization).

    Returns (record, created)；created=False 表示复用了已有记录（调用方不需要
    append）。语义与 v1 _record_view_op 一致：
    coalesce=True 时同一 op 的相邻记录会被替换；replace_existing=True 时
    回填最近一条同 op 记录；完全相同的末尾记录不重复。
    """
    params = json_safe(params)
    if last_step is not None:
        if last_step.get("op") == op and last_step.get("params") == params:
            return last_step, False
        if coalesce and last_step.get("op") == op:
            last_step["params"] = params
            return last_step, False
    record = {"id": new_node_id("v", node_seq, node_ids), "op": op,
              "inputs": [], "params": params,
              "output": {"name": "view state"}}
    return record, True


def view_records_replace(steps, op, params):
    """Find and update the latest record of one op (v1 replace_existing 分支)."""
    for step in reversed(steps):
        if step.get("op") == op:
            step["params"] = json_safe(params)
            return step
    return None


def recorded_view_state(steps):
    """Last logged value of every view step, as {op: params} (v1 同)。"""
    found = {}
    for step in steps:
        op = step.get("op")
        if op in VIEW_OPS:
            found[op] = step.get("params") or {}
    return found


# --------------------------------------------------------------------------- #
# v3.4.8 / v3.4.9：按步骤折叠（原文件 + 背景扣除 + chirp 校正合成一条数据集）
# --------------------------------------------------------------------------- #
FOLD_CHAIN_OPS = ("background_subtract", "chirp_correct")


def folded_step_map(steps, ops=FOLD_CHAIN_OPS):
    """折叠后的步骤 -> 归并到的最终步骤 id（不在链尾的步骤都指向链尾）。

    折叠链：原文件 s1 -> n1 背景扣除 -> n2 chirp 校正 合成一行，列表只显示
    n2（chirp 结果），展开后依次看到 n1、s1。判定条件（保守、可逆）：

    * 下游步骤是背景扣除 / chirp 校正（ops）；
    * 它的**主输入**（inputs[0]，即信号文件）在全部记录里只被它用到一次
      —— 背景文件这类辅助输入（inputs[1]）不算主输入，不受影响、也不折叠；
    * 主输入要么是链上另一步的输出（继续往上串），要么是**源文件**（s* 节点）。

    分支不复用：某数据集的输出还有别的步骤在用，就不折叠（几行各自可删）。
    折叠只影响数据集列表的显示；重放 / 删除 / 批处理仍用原始记录。
    """
    chain_ops = tuple(ops or FOLD_CHAIN_OPS)
    items = [step for step in steps or [] if isinstance(step, dict)]
    by_id = {str(step.get("id")): step for step in items}
    used = {}
    for step in items:
        for value in (step.get("inputs") or []):
            used[str(value)] = used.get(str(value), 0) + 1
    links = {}
    for step in items:
        if step.get("op") not in chain_ops:
            continue
        inputs = [str(value) for value in (step.get("inputs") or [])]
        if not inputs:
            continue
        primary = inputs[0]        # 主输入 = 信号；辅助输入（背景文件）不参与
        if used.get(primary, 0) != 1:
            continue               # 该输入还被别的步骤用了 -> 不折叠
        upstream = by_id.get(primary)
        if upstream is not None:
            if upstream.get("op") not in chain_ops:
                continue           # 只折叠 bgsub / chirp 链，不吞 smooth 等
        elif not primary.startswith("s"):
            continue               # 既不是记录里的一步，也不是源文件节点
        links[primary] = str(step.get("id"))
    folded = {}
    for upstream in links:
        current = upstream
        seen = set()
        while current in links and current not in seen:
            seen.add(current)
            current = links[current]
        folded[upstream] = current
    return folded


def group_datasets(datasets, steps, ops=FOLD_CHAIN_OPS):
    """把数据集按折叠关系分组：[(代表数据集, [整组数据集])...]（组序不变）。

    折叠后的步骤 id 集合来自 folded_step_map；同一组内最后一步的输出就是
    组头（列表里显示的那一行），中间结果只在步骤树里可见。
    """
    items = [dataset for dataset in (datasets or ()) if dataset is not None]
    folded = folded_step_map(steps, ops)

    result = []
    index_by_key = {}
    for dataset in items:
        node_id = str(getattr(dataset, "node_id", "") or "")
        key = folded.get(node_id, node_id) if node_id else "obj%d" % id(dataset)
        position = index_by_key.get(key)
        if position is None:
            index_by_key[key] = len(result)
            result.append([None, []])
            position = len(result) - 1
        entry = result[position]
        entry[1].append(dataset)
        if node_id and node_id == key:
            entry[0] = dataset        # 组头 = 链尾（列表里显示的那一行）
    final = []
    for head, members in result:
        final.append((head if head is not None else members[-1], members))
    return final


def removable_ids(record, steps):
    """删掉 record 这一行数据集会牵动的步骤 id（它本身 + 依赖它的步骤）。"""
    node_id = str(record.get("id"))
    removed = {node_id}
    changed = True
    while changed:
        changed = False
        for step in steps or []:
            if not isinstance(step, dict):
                continue
            step_id = str(step.get("id"))
            if step_id in removed:
                continue
            inputs = [str(value) for value in (step.get("inputs") or [])]
            if any(value in removed for value in inputs):
                removed.add(step_id)
                changed = True
    return removed


# --------------------------------------------------------------------------- #
# 摘要 / 后缀链 / 面板内容（v1 _pipeline_* 与面板文案）
# --------------------------------------------------------------------------- #
def source_ids(steps):
    """Source node ids referenced by the pipeline, in first-use order."""
    ordered = []
    for step in steps:
        for node_id in (step.get("inputs") or []):
            node_id = str(node_id)
            if node_id.startswith("s") and node_id not in ordered:
                ordered.append(node_id)
    return ordered


def suffix_chain(steps):
    """Suffix chain of the recorded operations, e.g. '_bgsub_chirpcorr'."""
    return pipeline_suffix_chain(steps)


def step_summary(step):
    """One-line description of a step, shown in the pipeline panel."""
    return pipeline_step_summary(step)


def step_row(index, step):
    """Values for one pipeline-panel tree row (v1 _refresh_pipeline_panel)."""
    verify = step.get("verify") or {}
    return (
        "%d" % (index + 1),
        PIPELINE_OP_LABELS.get(step.get("op"), step.get("op")),
        ",".join(str(value) for value in (step.get("inputs") or [])),
        step_summary(step),
        verify.get("sha256", ""),
    )


def step_details(step):
    """Every recorded setting of one step, as the panel's detail text (v1 同)."""
    if step is None:
        return (
            "Select a step above to see every recorded setting. For a chirp "
            "step this includes the detector parameters that were used (Peak "
            "sigma for the half-peak fit, Jump sigma / Start sigma / Points "
            "for the noise-jump fit) together with the fitted coefficients, "
            "the wavelength bounds and the output mode.")
    params = step.get("params") if isinstance(step.get("params"), dict) else {}
    lines = ["%s   [%s]   inputs: %s" % (
        PIPELINE_OP_LABELS.get(step.get("op"), step.get("op")),
        step.get("id"),
        ", ".join(str(value) for value in (step.get("inputs") or [])) or "-")]
    op = step.get("op")
    if op == "chirp_correct":
        lines.append("Detector / fit settings: %s"
                     % (describe_chirp_detect(params) or "not recorded"))
        lines.append("Chirp correction: %s" % describe_chirp_step(params))
    else:
        friendly = pipeline_step_summary(step)
        if friendly:
            lines.append("Summary: %s" % friendly)
        if op == "background_subtract":
            mode = str(params.get("mode") or "first_n").strip().lower()
            lines.append("Background mode: %s" % mode)
            if params.get("estimator") is not None:
                lines.append("Estimator: %s"
                             % str(params.get("estimator")).strip().lower())
    lines.append("Recorded parameters (JSON):")
    lines.append(json.dumps(params, indent=2, ensure_ascii=False,
                            sort_keys=True, default=str))
    return "\n".join(lines)


def display_modes(steps):
    """Display modes restored from the last recorded chirp step (v1 同)。"""
    modes = {"chirp_kinetics_mode": "common", "heatmap_mode": "common"}
    for step in steps:
        if step.get("op") != "chirp_correct":
            continue
        params = step.get("params") or {}
        output_mode = params.get("output_mode")
        heatmap = params.get("heatmap_mode")
        modes["chirp_kinetics_mode"] = (
            "individual" if output_mode == "per_wavelength" else "common")
        modes["heatmap_mode"] = (
            "individual" if output_mode != "high_order"
            and heatmap == "individual" else "common")
    return modes


# --------------------------------------------------------------------------- #
# 批处理（v1 _group_paths / _batch_summary_lines）
# --------------------------------------------------------------------------- #
def group_paths(paths, source_count, group_mode):
    """Split selected CSVs into pipeline input groups (v1 _group_paths)."""
    size = max(1, int(source_count))
    notes = []
    if group_mode == "single":
        return [[path] for path in paths], notes
    if group_mode == "all":
        return [list(paths)], notes
    groups = [list(paths[i:i + size]) for i in range(0, len(paths), size)]
    if groups and len(groups[-1]) < size:
        dropped = groups.pop()
        notes.append("Skipped %d file(s) without a complete group: %s"
                     % (len(dropped),
                        ", ".join(os.path.basename(p) for p in dropped)))
    return groups, notes


def batch_summary_lines(result, resample):
    """Human-readable summary of one batch run (v1 _batch_summary_lines)."""
    written = result.get("written") or []
    failed = result.get("failed") or []
    notes = result.get("notes") or []
    lines = ["Wrote %d file(s) to:" % len(written), result.get("outdir", "")]
    if written:
        lines.append("")
        lines.extend("  " + os.path.basename(path) for path in written[:5])
        if len(written) > 5:
            lines.append("  ... and %d more" % (len(written) - 5))
    if failed:
        lines.append("")
        lines.append("Failed: %d" % len(failed))
        lines.extend("  - " + item for item in failed[:5])
    if notes:
        lines.append("")
        lines.extend(notes)
    if resample:
        lines.append("")
        lines.append("Time axes outside the tolerance were linearly interpolated "
                     "onto the first file's time axis.")
    return lines

# --------------------------------------------------------------------------- #
# v3.7.0：批处理表 / History 日志（纯展示辅助，可在离屏断言）
# --------------------------------------------------------------------------- #
def batch_row_view(row, pipeline):
    """Display strings + normalized bindings for one batch table row."""
    row = row if isinstance(row, dict) else {}
    try:
        normalized = batch_core.normalize_row(row)
    except ValueError:
        normalized = {"data": str(row.get("data") or ""), "bg": "",
                      "bg_mode": "recorded", "first_n": None,
                      "chirp": None, "out": ""}
    data = str(normalized.get("data") or "")
    return {
        "source": str(row.get("source") or "Added"),
        "data": data,
        "data_name": os.path.basename(data) if data else "",
        "bg_mode": str(normalized.get("bg_mode") or "recorded"),
        "bg_path": str(normalized.get("bg") or ""),
        "first_n": normalized.get("first_n"),
        "chirp": normalized.get("chirp"),
        "out": str(normalized.get("out") or ""),
        "background": batch_core.background_summary(normalized, pipeline),
    }


def chirp_choice_label(choice):
    """Combo label for one recorded chirp curve (step + coefficients)."""
    choice = choice if isinstance(choice, dict) else {}
    label = str(choice.get("label") or "")
    bounds = choice.get("wl_bounds")
    if bounds:
        label += "  [%s..%s nm]" % (
            batch_core._format_number(bounds[0]),
            batch_core._format_number(bounds[1]))
    return label


def operation_rows(entries, datasets, steps, current=None):
    """Join journal events and legacy steps, optionally scoped to one lineage."""
    nodes = {item.node_id: item for item in datasets if item.node_id}
    steps_by_id = {step.get("id"): step for step in steps
                   if step.get("op") not in VIEW_OPS}
    names = {node: item.name for node, item in nodes.items()}
    names.update({node: (step.get("output") or {}).get("name") or node
                  for node, step in steps_by_id.items()})

    lineage = set()
    pending = [current] if current is not None else []
    while pending:
        node = pending.pop()
        if node in lineage:
            continue
        lineage.add(node)
        pending.extend((steps_by_id.get(node) or {}).get("inputs") or [])
        parent = getattr(nodes.get(node), "parent_id", None)
        if parent:
            pending.append(parent)
    paths = {batch_core._path_key(item.path) for node, item in nodes.items()
             if node in lineage and item.path}

    def target_name(target):
        return names.get(target["ref"], target["name"] or target["ref"])

    recorded_steps = {
        entry["targets"][-1]["ref"] for entry in entries
        if entry["kind"] == "pipeline" and entry["targets"]
        and entry["targets"][-1]["kind"] == "node"
    }
    opened_paths = {
        batch_core._path_key(target["ref"]) for entry in entries
        if entry["kind"] == "input" for target in entry["targets"]
        if target["kind"] == "file" and target["ref"]
    }
    legacy = []
    for node, item in nodes.items():
        if (not item.is_derived and item.path
                and batch_core._path_key(item.path) not in opened_paths):
            legacy.append({"time": "", "kind": "input", "label": "Read data",
                           "targets": [{"kind": "dataset", "ref": node,
                                        "name": item.name}]})
    for node, step in steps_by_id.items():
        if node not in recorded_steps:
            legacy.append({
                "time": "", "kind": "pipeline", "action": step["op"],
                "label": PIPELINE_OP_LABELS.get(step["op"], step["op"]),
                "targets": [{"kind": "node", "ref": value, "name": ""}
                            for value in [*(step.get("inputs") or []), node]],
                "params": step.get("params") or {},
            })

    for entry in legacy + entries:
        targets = entry.get("targets") or []
        params = entry.get("params") or {}
        recipe = params.get("extraction") or {}
        source = recipe.get("target") or params.get("target")
        has_output_node = (entry["kind"] == "pipeline" and targets
                           and targets[-1]["kind"] == "node"
                           and entry.get("action") in PIPELINE_OP_LABELS)
        if lineage and has_output_node and targets[-1]["ref"] not in lineage:
            continue
        if lineage and source not in lineage and not any(
                target["ref"] in lineage
                or (target["kind"] == "file"
                    and batch_core._path_key(target["ref"]) in paths)
                for target in targets):
            continue
        inputs = [target_name(target) for target in targets]
        label = entry["label"]
        output = ""
        if has_output_node:
            label = PIPELINE_OP_LABELS[entry["action"]]
            output = inputs.pop()
        elif entry["kind"] in ("retain", "average"):
            output = params.get("label") or params.get("curve") or ""
        elif entry["kind"] == "export" and params.get("path"):
            output = os.path.basename(params["path"])
            inputs = [names[source]] if source in names else []
        elif entry["kind"] == "batch":
            output = ", ".join(target_name(target) for target in targets
                               if target["kind"] == "output")
            inputs = [target_name(target) for target in targets
                      if target["kind"] != "output"]
        yield entry, (journal_core.entry_time_text(entry), label,
                      ", ".join(dict.fromkeys(inputs)), output,
                      entry.get("status", "ok"))


def journal_detail_text(entry):
    """Pretty JSON for the selected journal entry."""
    return json.dumps(journal_core.sanitize_entry(entry), indent=2,
                      ensure_ascii=False, sort_keys=True, default=str)


def average_range_defaults(steps):
    """Recorded average ranges (kinetics / spectrum) for the Batch tab."""
    return batch_core.last_average_ranges(steps)


def pipeline_recipe_summary(steps):
    """One-line description of the data steps a batch will apply."""
    return batch_core.pipeline_recipe_summary(steps)


def batch_record_rows(records):
    """Display tuples for the recorded batch runs (oldest first)."""
    rows = []
    for record in records or ():
        record = record if isinstance(record, dict) else {}
        counts = record.get("counts") or {}
        rows.append((
            str(record.get("created_at") or ""),
            str(record.get("id") or ""),
            "%d file(s)" % int(counts.get("rows") or 0),
            batch_core.summarize_batch_record(record),
            str(record.get("name") or ""),
        ))
    return rows
