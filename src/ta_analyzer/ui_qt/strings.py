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
        "drop_title": "Drop a CSV or UFS file here",
        "drop_hint": "CSV · UFS   ·   or click Open file",
        "derived_tooltip": "Derived dataset — %s",
        "heat_box_tooltip": "Box — drag a rectangle to zoom both axes",
        "heat_drag_tooltip": "Drag — pan the heatmap at the current zoom",
        "heat_scale_tooltip": "Heatmap time axis scale",
        "heat_reset_zoom": "Reset Heatmap Zoom",
    },
    "ZH": {
        "save_plot_png": "保存图表为 PNG…",
        "copy_plot_image": "复制图片到剪贴板",
        "copy_plot_image_error": "无法复制图表图片：\n{error}",
        "toast_plot_image_copied": "图表图片已复制到剪贴板。",
        "drop_title": "把 CSV 或 UFS 文件拖到这里",
        "drop_hint": "CSV · UFS   ·   或点击 Open file",
        "derived_tooltip": "派生数据集 — %s",
        "heat_box_tooltip": "框选：拖出矩形以放大波长和时间范围",
        "heat_drag_tooltip": "拖动：保持当前缩放比例并平移热图",
        "heat_scale_tooltip": "热图时间轴刻度（线性 / 对数）",
        "heat_reset_zoom": "重置热图缩放",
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
