# -*- coding: utf-8 -*-
"""B2 状态容器：v1 TAApp 平铺属性按语义分组（b2-plan.md §2.1）。

分组原则（B3 只增量加字段，不改已有字段语义）：

* :class:`DataState`     —— 载入的数据集与当前十字线索引；
* :class:`ViewState`     —— 与数据无关的显示参数（单位 / 色图 / 标度 / 模式）；
* :class:`RangeState`    —— 坐标范围与自动缩放/锁定开关；
* :class:`RetainedState` —— 保留曲线、图例选中/隐藏集合；
* :class:`AppState`      —— 壳层（语言 / 主题）+ 上述四组 + B3 预留位。

v1 的 `self.` 属性读写路径见 docs/b1-ui-surface.md §9；B2 只在 UI 层使用这些
分组，core/io 不知道它们的存在。
"""
from dataclasses import dataclass, field

def ratio_label(state):
    dataset = getattr(getattr(state, "data", None), "dataset", None)
    return getattr(dataset, "ratio_label", "")


def signal_scale(state):
    """Absorbance preferences must never multiply P or r."""
    if ratio_label(state):
        return 1.0
    return getattr(getattr(state, "view", None), "unit_scale", 1000.0)


def compatible_curves(state, which):
    """Keep the other units' traces in the project, off the active signal axis."""
    retained = getattr(state, "retained", None)
    curves = getattr(retained, "curves" if which == "tr" else "spectra", ()) or ()
    recipes = getattr(retained, "recipes", {}).get(which, {})
    kind = ratio_label(state)
    return [row for row in curves if recipes.get(str(row[2]), {}).get("ratio_label", "") == kind]


LANGS = ("EN", "ZH")
DEFAULT_LANG = "EN"
DEFAULT_THEME = "light"


@dataclass
class DataState:
    """载入的数据集列表与当前选择（v1 files / dataset / wl_idx / t_idx）。"""

    files: list = field(default_factory=list)        # Dataset 列表
    dataset: object = None                           # 当前 Dataset
    wl_idx: object = None                            # 当前波长索引（int | None）
    t_idx: object = None                             # 当前时间索引（int | None）
    # v3.7.3：右上动力学图是**独立视图**。它有自己的数据集与坐标：
    # 右下角点选数据集只换热图/光谱，不动右上角；只有点热图/选波长/程序化
    # 载入（set_current 默认 keep_tr=False）才把新数据集载入右上角。
    tr_dataset: object = None                        # 右上动力学当前 Dataset
    tr_wl_idx: object = None                         # 右上动力学波长索引
    tr_t_idx: object = None                          # 右上动力学时间索引

    @property
    def has_dataset(self):
        """True once a dataset has been selected."""
        return self.dataset is not None


@dataclass
class ViewState:
    """显示参数（v1 cmap_name / unit_scale / wl_mode / tr_scale ...）。"""

    cmap_name: str = "RdBu_r"                        # 色图名（CMAP_CHOICES 之一）
    unit_scale: float = 1000.0                       # 信号单位换算：mOD=1000，OD=1
    wl_mode: str = "nm"                              # "nm" / "eV"
    tr_scale: str = "linear"                         # "linear" / "log" / "linlog"
    tr_plot_style: str = "line"                      # "line" / "line_marker" / "marker"
    heatmap_mode: str = "common"                     # "common" / "individual"
    heatmap_time_scale: str = "log"                  # "log" / "linear" / "linlog"
    linlog_threshold_ps: float = 1.0                 # Lin-Log piecewise boundary (ps)
    show_crosshair: bool = False                     # 十字线是否已由用户点选显示
    show_current_tr: bool = True                     # 当前动力学曲线是否显示
    show_current_bl: bool = True                     # 当前光谱曲线是否显示


@dataclass
class RangeState:
    """坐标范围与自动缩放/锁定开关（v1 的 8 个 auto_/lock_ 标志 + 6 组范围）。"""

    vmin: object = None                              # 热图色标下限（None = 自动）
    vmax: object = None                              # 热图色标上限（None = 自动）
    color_center_zero: bool = True                   # 中间色固定在 0（TwoSlopeNorm）
    tr_xlim: object = None                           # 动力学 X 范围（ps）
    tr_ylim: object = None                           # 动力学 Y 范围（当前单位）
    bl_xlim: object = None                           # 光谱 X 范围（nm，v1 口径）
    bl_ylim: object = None                           # 光谱 Y 范围（当前单位）
    auto_lock_tr: bool = True                        # Y Cur：Y 跟随当前曲线
    auto_lock_bl: bool = True                        # Y Cur：Y 跟随当前光谱
    lock_all_tr: bool = False                        # Y All：Y 覆盖所有保留曲线
    lock_all_bl: bool = False                        # Y All：Y 覆盖所有保留光谱
    auto_x_tr: bool = False                          # X Cur：X 跟随当前数据集
    auto_x_bl: bool = False                          # X Cur：X 跟随当前光谱
    lock_all_x_tr: bool = False                      # X All：X 覆盖所有保留动力学
    lock_all_x_bl: bool = False                      # X All：X 覆盖所有保留光谱


# v3.5.0：当前曲线的图例/隐藏/选中身份键（与坐标标签解耦）。
# 旧实现用坐标文本当身份（"800.0 nm"），两个数据集在同一波长/时间的曲线
# 会共用同一个 key，勾选一处两边一起隐藏。保留曲线在入库时改用唯一标签
# （见 QtApp._unique_retained_label），当前曲线固定用这个键。
CURRENT_CURVE_KEY = "__current__"


@dataclass
class RetainedState:
    """保留曲线与图例状态（v1 retained / retained_bl / *_selected / *_hidden）。"""

    # (times, raw_values, label)：raw_values 不乘 unit_scale，绘制时再换算（同 v1）
    curves: list = field(default_factory=list)
    # (wavelengths_nm, raw_values, label)
    spectra: list = field(default_factory=list)
    tr_selected: set = field(default_factory=set)
    tr_hidden: set = field(default_factory=set)
    bl_selected: set = field(default_factory=set)
    bl_hidden: set = field(default_factory=set)
    # v3.7.3：曲线来源（label -> 完整文件名/路径），图例悬浮提示用。
    tr_origins: dict = field(default_factory=dict)
    bl_origins: dict = field(default_factory=dict)
    recipes: dict = field(default_factory=lambda: {"tr": {}, "bl": {}})


@dataclass
class PipelineState:
    """处理流水线（v1 pipeline / _node_ids / _node_seq / project_path，b3-plan §2.1）。

    记录结构与 v1 一致：每步 {id, op, inputs, params, output, verify}；
    node id 前缀 s=源 CSV、n=数据步骤、v=视图步骤（选中/一次性归一化）。
    """

    steps: list = field(default_factory=list)          # 流水线记录（有序）
    node_ids: set = field(default_factory=set)         # 已分配的节点 id
    node_seq: dict = field(
        default_factory=lambda: {"s": 0, "n": 0, "v": 0})
    project_path: object = None                        # B4 项目文件路径
    # 已应用的批处理运行记录（最新的在末尾）与最近一次输出选项。
    batches: list = field(default_factory=list)
    batch_options: dict = field(default_factory=dict)


@dataclass
class AppState:
    """壳层 + 数据/视图/范围/保留/流水线；B4 只增字段。"""

    lang: str = DEFAULT_LANG
    theme: str = DEFAULT_THEME
    data: DataState = field(default_factory=DataState)
    view: ViewState = field(default_factory=ViewState)
    ranges: RangeState = field(default_factory=RangeState)
    retained: RetainedState = field(default_factory=RetainedState)
    pipeline: PipelineState = field(default_factory=PipelineState)
    # v3.7.0：操作日志（append-only；项目 .tas 保存/恢复；不参与撤销）。
    journal: list = field(default_factory=list)
    kinetics_fits: list = field(default_factory=list)
    global_kinetics_fits: list = field(default_factory=list)
    power_series: list = field(default_factory=list)

    @property
    def file_count(self):
        """Number of loaded datasets."""
        return len(self.data.files)

    @property
    def has_files(self):
        """True once at least one dataset has been loaded."""
        return bool(self.data.files)
