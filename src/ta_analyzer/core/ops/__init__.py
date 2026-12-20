# -*- coding: utf-8 -*-
"""算子注册表（P2）。

每个改变矩阵的操作一个模块，返回的字典与 v1 完全一致。
run_pipeline_op 保留 v1 的分派顺序与错误文案（包括 combine 先于输入检查）。

v3.4.0：background_subtract 增加 dataset 模式（第二个输入是背景数据集）；
无 mode 或 mode="first_n" 时仍走 v1 的 n_first 路径，旧记录零变化。
"""
from .. import kernel
from . import background, chirp, combine, crop, difference, smooth, t0

OP_HANDLERS = {
    "background_subtract": background.apply,
    "smooth": smooth.apply,
    "t0_shift": t0.apply,
    "chirp_correct": chirp.apply,
    "crop": crop.apply,
}

BACKGROUND_MODES = kernel.BACKGROUND_MODES


def run_pipeline_op(op, inputs, params):
    """Execute one recorded pipeline step and describe its output dataset."""
    inputs = list(inputs)
    kinds = {getattr(dataset, "ratio_label", "") for dataset in inputs}
    if len(kinds) > 1:
        raise ValueError("Cannot mix absorbance, polarization and anisotropy.")
    result = _dispatch(op, inputs, params if isinstance(params, dict) else {})
    if kinds and "" not in kinds:
        result["ratio_label"] = next(iter(kinds))
    return result


def _dispatch(op, inputs, params):
    if op in kernel.COMBINE_OPS:
        return combine.apply(op, inputs, params)
    if op == "scaled_difference":
        return difference.apply(inputs, params)
    if not inputs:
        raise ValueError("%s needs one input dataset." % op)
    if not isinstance(op, str):
        # v1 compared op against string literals and ended at this same ValueError;
        # dict.get() would instead raise TypeError for unhashable values such as
        # a JSON list, so keep the observable behaviour identical.
        raise ValueError("Unknown pipeline step: %s" % op)
    if op == "background_subtract":
        mode = params.get("mode")
        mode = "first_n" if mode is None else str(mode).strip().lower()
        if mode not in BACKGROUND_MODES:
            raise ValueError("Unknown background subtraction mode: %s"
                             % params.get("mode"))
        if mode == "dataset":
            return background.apply_dataset(op, inputs, params)
    handler = OP_HANDLERS.get(op)
    if handler is None:
        raise ValueError("Unknown pipeline step: %s" % op)
    return handler(op, inputs[0], params)
