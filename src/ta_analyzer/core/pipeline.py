# -*- coding: utf-8 -*-
"""流水线重放引擎（P2：从 v1 main.py:1751-1812 迁出）。

负责把录制好的步骤作用到 {node_id: Dataset} 映射上，并比对 fingerprint。
算子本身在 core/ops/，数值实现仍在 core/kernel.py。
"""
from .data import Dataset
from .kernel import VIEW_OPS, fingerprint_status, matrix_fingerprint
from .ops import run_pipeline_op

def dataset_from_op_result(result, node_id=None, parent_id=None, name=None):
    """Wrap one pipeline step result into a derived Dataset."""
    dataset = Dataset.derived(
        result["times"], result["wavelengths"], result["data"],
        name if name else result.get("name", "pipeline output"),
        node_id=node_id, parent_id=parent_id, op=result.get("op"),
        chirp_common_data=result.get("chirp_common_data"),
        chirp_individual_data=result.get("chirp_individual_data"),
        chirp_individual_times=result.get("chirp_individual_times"),
        chirp_t0_curve=result.get("chirp_t0_curve"))
    # Names of inputs that were linearly interpolated onto the reference axis.
    dataset.resampled_inputs = list(result.get("resampled") or [])
    dataset.ratio_label = result.get("ratio_label", "")
    if "ratio_channels" in result:
        dataset.ratio_channels = result["ratio_channels"]
    return dataset


def apply_pipeline_steps(node_map, steps, check=True, param_overrides=None,
                         skip_missing=False):
    """Replay recorded steps over a {node id: Dataset} map.

    Returns (created, report).  Created datasets keep the recorded node ids so
    later steps and the saved current-node selection stay resolvable.
    param_overrides maps an operation name to values that replace the recorded
    ones for this run only (used by the batch runner for the grid tolerance).
    """
    created, report = [], []
    for index, step in enumerate(steps or []):
        if not isinstance(step, dict):
            raise ValueError("Pipeline step %d is not a valid record." % (index + 1))
        op = step.get("op")
        if op in VIEW_OPS:
            # Selections and one-shot normalizations describe what the user
            # looked at; they never change the matrices, so replay skips them
            # and the GUI restores them separately (see _recorded_view_state).
            continue
        node_id = str(step.get("id") or ("n%d" % (index + 1)))
        input_ids = [str(value) for value in (step.get("inputs") or [])]
        missing = [value for value in input_ids if value not in node_map]
        if missing:
            if skip_missing:
                report.append({"id": node_id, "op": op, "status": "missing-input"})
                continue
            raise ValueError("Step %d (%s) is missing its input dataset(s): %s"
                             % (index + 1, op, ", ".join(missing)))
        inputs = [node_map[value] for value in input_ids]
        params = step.get("params")
        params = dict(params) if isinstance(params, dict) else {}
        for key in ("*", op):
            overrides = (param_overrides or {}).get(key)
            if isinstance(overrides, dict):
                params.update(overrides)
        result = run_pipeline_op(op, inputs, params)
        output = step.get("output") or {}
        dataset = dataset_from_op_result(
            result, node_id=node_id,
            parent_id=input_ids[0] if input_ids else None)
        if isinstance(output, dict) and output.get("batch_source"):
            dataset.batch_source = output["batch_source"]
        node_map[node_id] = dataset
        created.append(dataset)
        if check:
            status = fingerprint_status(
                step.get("verify"),
                matrix_fingerprint(dataset.times, dataset.wavelengths, dataset.data))
        else:
            status = "unchecked"
        report.append({"id": node_id, "op": op, "status": status})
    return created, report
