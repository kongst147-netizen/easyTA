# -*- coding: utf-8 -*-
"""UI-only strings (v3.3.0).

NOT part of the frozen v1 i18n dictionary: ``ui_qt/i18n.py`` is generated from
the frozen ``main.py`` by ``tools/extract_i18n.py`` and must not change.
Use this table only for labels introduced by the v3.3.0 UI pass; keep the
existing v1 strings in ``i18n.L`` untouched.
"""

STRINGS = {
    "EN": {
        "save_plot_png": "Save Plot as PNG...",
        "copy_plot_image": "Copy Plot Image to Clipboard",
        "copy_plot_image_error": "Unable to copy the plot image:\n{error}",
        "toast_plot_image_copied": "Plot image copied to the clipboard.",
        "drop_title": "Drop a CSV, UFS, or TAS file here",
        "drop_hint": "CSV · UFS · TAS   ·   or click Open file",
        "drop_extra_tas_ignored": "Opened {name} (ignored {n} extra .tas file(s)).",
        "derived_tooltip": "Derived dataset — %s",
        "heat_box_tooltip": "Box — drag a rectangle to zoom both axes",
        "heat_drag_tooltip": "Drag — pan the heatmap at the current zoom",
        "heat_scale_tooltip": "Heatmap time axis scale",
        "heat_reset_zoom": "Reset Heatmap Zoom",
        "kinetics_fit_button": "Fit",
        "kinetics_fit": "Kinetics Fit…",
        "global_kinetics_fit": "Global Fit…",
        "global_fit_save": "Add Global Fits",
        "global_fit_remove": "Delete Global Fit",
        "fit_this_curve": "Fit This Curve…",
        "fit_save": "Add Kinetics Fits",
        "fit_remove": "Delete Kinetics Fit",
        "fit_overlay": "Toggle Kinetics Fit Overlay",
        "fit_overlay_unavailable": "The original input curve is unavailable or has changed.",
        "open_recent": "Open Recent",
        "recent_projects_header": "Recent Projects",
        "recent_files_header": "Recent Files",
        "clear_recent": "Clear Recent List",
        "recent_empty": "(No recent files)",
        "recent_missing_title": "File Not Found",
        "recent_missing_body": "The file no longer exists and was removed from the recent list:\n{path}",
        "save_pipeline_as": "Save Pipeline / Project As... (Ctrl+Alt+S)",
        "unsaved_title": "Unsaved Changes",
        "unsaved_prompt": "The current workspace has unsaved changes. Save before continuing?",
        "unsaved_save": "Save",
        "unsaved_discard": "Discard",
        "unsaved_cancel": "Cancel",
        "toast_removed_retained_curves": "Removed {n} retained curve(s). Ctrl+Z to undo.",
        "cbar_dialog_title": "Colorbar Range",
        "cbar_min": "Min",
        "cbar_max": "Max",
        "cbar_chip_sym": "±Max Symmetric",
        "cbar_chip_robust": "2%–98% Robust",
        "cbar_chip_auto": "Auto Full Range",
        "cbar_invalid_number": "Enter valid finite numbers for Min and Max.",
        "cbar_invalid_order": "Min must be strictly smaller than Max.",
        "cbar_sym_max": "Symmetric Around 0 (±Max)",
        "cbar_sym_robust": "Symmetric 2%–98% Robust (±98%)",
        "cbar_robust": "2%–98% Robust Auto Range",
        "cbar_reset_auto": "Reset Full Auto Range",
        "cbar_edit_range": "Edit Colorbar Range…",
        "cbar_center_zero": "Pin Middle Color at 0",
        "cbar_center_zero_btn": "Center Color = 0",
        "cbar_center_zero_one_sided_hint": "Range does not cross 0; linear mapping applies unless Min < 0 < Max.",
        "cbar_colormap": "Colormap",
    },
    "ZH": {
        "save_plot_png": "保存图表为 PNG…",
        "copy_plot_image": "复制图片到剪贴板",
        "copy_plot_image_error": "无法复制图表图片：\n{error}",
        "toast_plot_image_copied": "图表图片已复制到剪贴板。",
        "drop_title": "把 CSV、UFS 或 TAS 文件拖到这里",
        "drop_hint": "CSV · UFS · TAS   ·   或点击 Open file",
        "drop_extra_tas_ignored": "已打开 {name}（其余 {n} 个 .tas 文件已忽略）。",
        "derived_tooltip": "派生数据集 — %s",
        "heat_box_tooltip": "框选：拖出矩形以放大波长和时间范围",
        "heat_drag_tooltip": "拖动：保持当前缩放比例并平移热图",
        "heat_scale_tooltip": "热图时间轴刻度（线性 / 对数）",
        "heat_reset_zoom": "重置热图缩放",
        "kinetics_fit_button": "拟合",
        "kinetics_fit": "动力学拟合…",
        "global_kinetics_fit": "全局拟合…",
        "global_fit_save": "添加全局拟合",
        "global_fit_remove": "删除全局拟合",
        "fit_this_curve": "拟合此曲线…",
        "fit_save": "添加动力学拟合",
        "fit_remove": "删除动力学拟合",
        "fit_overlay": "切换动力学拟合叠加",
        "fit_overlay_unavailable": "原始输入曲线不可用或已改变。",
        "open_recent": "最近打开",
        "recent_projects_header": "最近项目",
        "recent_files_header": "最近文件",
        "clear_recent": "清空最近记录",
        "recent_empty": "（暂无最近记录）",
        "recent_missing_title": "文件不存在",
        "recent_missing_body": "该文件已移动或被删除，已从最近列表中移除：\n{path}",
        "save_pipeline_as": "项目另存为… (Ctrl+Alt+S)",
        "unsaved_title": "未保存的更改",
        "unsaved_prompt": "当前工作区有未保存的更改，是否在继续前保存？",
        "unsaved_save": "保存",
        "unsaved_discard": "不保存",
        "unsaved_cancel": "取消",
        "toast_removed_retained_curves": "已移除 {n} 条保留曲线，可按 Ctrl+Z 撤销。",
        "cbar_dialog_title": "色标范围",
        "cbar_min": "下限 (Min)",
        "cbar_max": "上限 (Max)",
        "cbar_chip_sym": "±Max 对称",
        "cbar_chip_robust": "2%–98% 抗噪",
        "cbar_chip_auto": "Auto 全范围",
        "cbar_invalid_number": "请输入有效的有限数值作为下限和上限。",
        "cbar_invalid_order": "下限 (Min) 必须严格小于上限 (Max)。",
        "cbar_sym_max": "关于 0 对称 (±Max)",
        "cbar_sym_robust": "对称 2%–98% 抗噪 (±98%)",
        "cbar_robust": "2%–98% 抗噪自动范围",
        "cbar_reset_auto": "重置自动全范围",
        "cbar_edit_range": "编辑色标范围…",
        "cbar_center_zero": "中间色固定为 0",
        "cbar_center_zero_btn": "中间色固定为 0",
        "cbar_center_zero_one_sided_hint": "当前范围未跨越 0；仅在 Min < 0 < Max 时启用以 0 为中心的双斜率色标。",
        "cbar_colormap": "切换色图",
    },
}

FALLBACK_LANG = "EN"


def ui_text(lang, key, default=""):
    """Return a v3.3.0 UI-only string for ``lang`` (fallback EN)."""
    table = STRINGS.get(str(lang or FALLBACK_LANG))
    if table is None:
        table = STRINGS[FALLBACK_LANG]
    value = table.get(key)
    if value is None:
        value = STRINGS[FALLBACK_LANG].get(key, default)
    return value
