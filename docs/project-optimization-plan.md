# TA Data Viewer 交互打磨、分析进阶与工程架构优化方案

更新于 2026-11-24。本文档基于当前 `main` 分支代码库（已完成单曲线/全局多指数动力学拟合、子进程隔离 Origin 导出与 `.tas` 可重放流水线），系统梳理下一阶段的 **交互细节去摩擦、核心数据处理增强、分析内核进阶与底层性能/模块化重构** 规格说明。

> **文档约定与工程纪律**
> - 本文档为研发设计与验收基线，覆盖用户确认的 **11 项优化专题**（编号对齐需求清单 `1–5`、`6A`、`6B`、`7–10`）。
> - **向后兼容硬约束**：所有新增能力须兼容旧版 `.tas` 工程文件与既有冻结文案表（`ui_qt/i18n.py` 保持生成物不变，新增中英文词条统一放入 `ui_qt/strings.py`）。
> - **先内核后 AI 原则**：分析进阶能力先沉淀在无 Qt 依赖的 `core/` 纯数值层并补齐合成数据单测，输出 JSON-safe 结构化结果，为后续接入 [AI 助手短期计划](ai-assistant-plan.md) 提供可追溯附件。
> - **分级验证与小步提交**：按模块独立小步提交 Git，执行「数值单测 + 离屏 Qt 专项回归 + 合成样例（`examples/synthetic-ta.csv`）冒烟」，不盲目重复打包 EXE。

---

## 目录与总览矩阵

| 需求编号 | 专题名称 | 核心涉及模块 | 性质 | 推荐阶段 | 状态 |
| --- | --- | --- | --- | --- | --- |
| **1** | 框选自动回弹、一键重置缩放与光标锚定滚轮缩放 | `panels/heat.py`、`panels/profile.py`、`plotting.py`、`app.py` | 交互体验 | 阶段一 | ✅ 已完成（2026-11-25） |
| **2** | 方向键逐帧扫谱、未保存防丢、`.tas` 拖放、最近文件与热键梳理 | `menus_shortcuts.py`、`project_io.py`、`app.py`、`io/prefs.py`、`strings.py` | 交互与防呆 | 阶段一 | ✅ 已完成（2026-11-25） |
| **3** | 图上拖拽阴影带实时预览区间平均与一键保留 | `panels/profile.py`、`panels/heat.py`、`retained_ops.py`、`core/averages.py`、`app.py` | 图上直观操作 | 阶段二 | ✅ 已完成（2026-11-26） |
| **4** | 色标单弹窗合并与右键快捷控制（`±Max` 对称 / `2%–98%` 抗噪） | `dialogs/colorbar_range.py`、`panels/heat.py`、`plotting.py`、`app.py` | 图上直观操作 | 阶段一 | ✅ 已完成（2026-11-25） |
| **5** | 修复“屏幕叠加 vs 导出图片”不一致、完善偏好记忆与双语收口 | `export_figs.py`、`io/prefs.py`、`strings.py`、`dialogs/*` | 一致性与本地化 | 阶段一 | ✅ 已完成（2026-11-26） |
| **6A** | 稳健负延迟背景扣除（按时间窗 + 中位数 / $3\sigma$ 抗毛刺 + 残差预览） | `core/ops/background.py`、`core/kernel.py`、`core/batch.py`、`dialogs/background.py` | Pipeline 算子增强 | 阶段二 | ✅ 已完成（2026-11-26） |
| **6B** | 热图与动力学图同步的 **分段线性–对数轴（Lin-Log）** 及轴上交互标记 | `plotting.py`、`state.py`、`panels/heat.py`、`panels/kinetics.py`、`export_figs.py` | 核心视图升级 | 阶段二 | ✅ 已完成（2026-11-26） |
| **7** | 分析内核全面进阶（平均寿命、批量拟合表、SVD 判阶、串联 EADS、峰位移追踪） | `core/kinetics.py`、`core/global_kinetics.py`、`core/peak_tracking.py`（新）、`dialogs/*` | 分析内核进阶 | 阶段三 | ✅ 已完成（2026-11-26） |
| **8** | 大矩阵加载提速与源文件哈希缓存 | `core/data.py`、`io/sources.py` | 底层性能 | 阶段一 | ✅ 已完成（2026-11-25） |
| **9** | `.tas` 全局拟合存储瘦身（Schema v2 无损重建与共享输入去重） | `app.py` / `project_io.py`、`core/global_kinetics.py` | 存储性能 | 阶段三 | ✅ 已完成（2026-11-26） |
| **10** | `app.py` 模块化拆分（7,263 行解耦为单一职责子模块，收口至 1,722 行） | `ui_qt/app.py` 及 11 个 `ui_qt/*` 控制器模块 | 工程架构 | 穿插先导 + 收口 | ✅ 已完成（2026-11-26） |

---

## 专题一：缩放与导航手势升级（需求 1）

### 1.1 现状与痛点
- **框选不自动弹起**：在 [heat.py](../src/ta_analyzer/ui_qt/panels/heat.py)（`_navigate(..., finished=True)`）与 [profile.py](../src/ta_analyzer/ui_qt/panels/profile.py)（`_finish_box`）中，拖完矩形放大后 `Box` 工具按钮仍保持按下态，用户必须手动再点一次按钮才能恢复选点/拖十字线。
- **重置缩放路径深**：放大后缺少统一的键盘与鼠标双击快速复位手势。
- **不支持滚轮缩放**：三张图的 `ViewBox` 均设了 `setMouseEnabled(False, False)` 以避免左键拖拽与选点冲突，但也连带禁用了鼠标滚轮缩放。

### 1.2 交互与技术设计

1. **框选放大松手即回选点态**
   - **触发逻辑**：无论热图（`HeatPanel`）、动力学（`KineticsPanel`）还是光谱（`SpectrumPanel`），在 `Box` 模式下完成左键释放（`released`）时：
     - 若选区跨度大于最小防误触阈值（热图屏幕像素宽高 `> 4 px`，曲线面板数据跨度 `> 1e-4 × 当前跨度`），应用新缩放范围；
     - 若为极小点击（误触），不改变当前范围；
     - **无论是否产生有效缩放**，松手后立即清除选框图元、将 `box` 开关复位为 `False`，熄灭卡头 `Box` 按钮并恢复默认光标，下一拍即可直接拖十字线或选曲线。
   - **平移模式区分**：热图的 `Drag`（抓手平移）模式由于常需连续多次拖拽浏览细节，保留手动切换态，支持按 `Esc` 退出。

2. **`Esc` 与双击空白区一键重置缩放**
   - **`Esc` 键分级响应**（面板聚焦或主窗口无活动模态弹窗时）：
     1. 若当前处于未松手的框选拖拽、已按下的 `Box` / `Drag` 导航态或区间平均拖选态，优先退出当前工具态；
     2. 否则重置当前聚焦面板的缩放范围（若焦点不在具体三图内，则重置所有处于手动缩放态的面板）。
   - **双击绘图空白区重置缩放**：
     - 在 `PickPlotWidget.double_clicked(scene_pos)` 中增加命中判定优先级：
       $$\text{轴上分段标记（专题 6B）} > \text{色标区（`colorbar`）} > \text{坐标轴带（`axis_band_at`）} > \text{图例浮层} > \text{绘图空白区}$$
     - 命中 `view_box.sceneBoundingRect()` 内部且未命中上述控件时：
       - **热图**：调用 `HeatPanel.reset_zoom()` 回到 `_base_limits`；**严格保持热图单击空白不跳十字线的既有边界**（十字线仍仅在距现有虚线 `HEAT_LINE_GRAB_PX = 6` 内抓取拖动），避免双击复位时误改 `(wl_idx, t_idx)`。
       - **动力学 / 光谱**：恢复完整横轴范围并重开 `Y Cur` 自动跟随（等价一键恢复默认全览视图），同时消除双击第一拍触发的意外选点偏移（记录按下前索引或仅在非双击序列提交）。

3. **按光标位置锚定的鼠标滚轮快速缩放**
   - **实现位置**：继续保持 `view_box.setMouseEnabled(False, False)`（防止 `pyqtgraph` 原生左键平移抢占选点），在 `PickPlotWidget.wheelEvent(event)` 中接管滚轮事件并抛出 `wheel_zoomed(scene_pos, steps, modifiers)`。
   - **通用绘图坐标锚定公式**（天然兼容 `Linear`、`Log10` 与专题 6B 的 `Lin-Log` 变换）：
     设当前轴在**绘图坐标系**下的可见区间为 $[u_{\text{lo}}, u_{\text{hi}}]$，光标映射到的绘图坐标为 $u_c \in [u_{\text{lo}}, u_{\text{hi}}]$，滚轮步数 $d = \Delta y / 120.0$（兼容高精度触控板连续像素滚动），单步缩放底数 $\gamma = 1.18$，比例因子 $s = \gamma^{-d}$，锚点相对位置 $\alpha = (u_c - u_{\text{lo}}) / (u_{\text{hi}} - u_{\text{lo}})$：
     $$u'_{\text{lo}} = u_c - \alpha \cdot s\,(u_{\text{hi}} - u_{\text{lo}}), \qquad u'_{\text{hi}} = u_c + (1 - \alpha) \cdot s\,(u_{\text{hi}} - u_{\text{lo}})$$
   - **分轴控制手势**：
     - 光标位于 **绘图区内部**：默认同时缩放 X、Y 两轴；按住 `Shift + 滚轮` 仅缩放横轴，按住 `Ctrl + 滚轮` 仅缩放纵轴。
     - 光标位于 **底部横轴带（`axis_band == "x"`）**：仅围绕光标横坐标缩放 X 轴。
     - 光标位于 **左侧纵轴带（`axis_band == "y"`）**：仅围绕光标纵坐标缩放 Y 轴。
   - **边界与性能护栏**：
     - 热图缩放出界时按 `_data_limits` 夹紧，最小跨度不低于数据最小采样步长的 `1/20`（防止极端放大后刻度退化除零）；
     - 动力学/光谱发生手动滚轮缩放后，自动解除对应的 `Y Cur / Y All / X Cur / X All` 锁定按钮高亮；
     - 热图滚轮触发的 `_rebuild_pixels()` 采用 `16 ms` 单次定时器合并重绘，确保快速连滚帧率稳定在 60 FPS。

---

## 专题二：键盘逐帧扫谱、防丢保护、`.tas` 拖放、最近列表与热键梳理（需求 2）

### 2.1 画布聚焦方向键“逐帧扫谱”
- **适用条件**：主窗口激活，且当前焦点**不在**任何可编辑输入控件（`QLineEdit`、`QAbstractSpinBox`、展开的 `QComboBox`、表格编辑态）中。
- **按键映射与步进规则**：

| 按键 | 步进量 | 物理动作 | 联动刷新范围 |
| --- | --- | --- | --- |
| `←` / `→` | $\Delta i_\lambda = \mp 1$ | 沿波长轴向左（短波）/ 向右（长波）移动 1 点（与热图 X 轴一致，按波长递增序） | 若焦点在独立绑定了其它数据集的 `tr_panel` 上，仅步进 `tr_wl_idx`；否则同步步进主 `wl_idx` 与 `tr_wl_idx`，实时更新**右上动力学当前曲线**与热图竖虚线 |
| `Shift + ←` / `Shift + →` | $\Delta i_\lambda = \mp 5$ | 沿波长轴快退 / 快进 5 点 | 同上，边界夹紧至 `[0, n_wl - 1]` |
| `↓` / `↑` | $\Delta i_t = \mp 1$ | 沿延迟时间轴向下（更早）/ 向上（更晚）移动 1 帧（与热图 Y 轴一致） | 自动置 `show_crosshair = True`；更新热图横虚线、动力学竖标记线、**左下光谱当前曲线**及状态栏读数 |
| `Shift + ↓` / `Shift + ↑` | $\Delta i_t = \mp 5$ | 沿延迟时间轴快退 / 快进 5 帧 | 同上，边界夹紧至 `[0, n_t - 1]` |

- **长按连发流畅度**：键盘 `isAutoRepeat()` 期间走增量快速刷新路径（`update_crosshair` + `update_current` + `update_marker`，与鼠标拖拽同级开销），在收到非 auto-repeat 的 `keyReleaseEvent` 时统一触发一次 `interaction_finished` 做完整状态同步。

### 2.2 关闭窗口与项目切换未保存提醒（Dirty-State Guard）
- **脏状态判定口径（精准防骚扰）**：
  - 引入工作区脏标记 `is_workspace_dirty()`：
    - **纯看谱零打扰**：用户仅打开 `.csv` / `.ufs` 文件移动十字线、缩放或切换单位/色图，但**未产生任何流水线处理步骤、未保留曲线、未新增/删除拟合记录、且未关联已打开的 `.tas` 项目修改**时，视为干净浏览态，关闭窗口直接退出不弹窗。
    - **有效工作必保护**：一旦存在未保存的 `pipeline` 数据处理步骤、`retained` 保留曲线/光谱、`kinetics_fits` / `global_kinetics_fits` 变更，或自上次保存/载入 `.tas` 后状态指纹发生变化，标记为脏状态，并在窗口标题文件名后附加 `*`（如 `TA Data Viewer — sample_project.tas *`）。
- **拦截入口**：`closeEvent`、`new_project`、`open_project`（含拖放 `.tas` 与点击最近项目）。
- **三态确认框**：提供 `Save（保存）` / `Discard（不保存）` / `Cancel（取消）`（中英文随界面切换）：
  - 选 `Save`：调用 `save_project()`；若用户在 `Save As` 对话框点击取消或写入报错，必须中止关闭（`event.ignore()`）。
  - 自动化门禁兼容：`TA_QT_*_SMOKE` 环境变量开启或程序化传入 `confirm=False` 时跳过弹窗，保证无头测试不阻塞。

### 2.3 拖放 `.tas` 直接打开项目
- 扩展 [app.py](../src/ta_analyzer/ui_qt/app.py) 的 `dragEnterEvent` / `dropEvent` 文件识别器与空状态提示文案（`strings.py` 中 `drop_title` / `drop_hint` 更新为支持 `CSV · UFS · TAS`）：
  - 若拖入路径中包含 `.tas` 文件：先执行 `2.2` 未保存检查，通过后直接调用 `open_project(tas_path)`（若一次拖入多个 `.tas`，打开第一个并用 Toast 提示其余已忽略）。
  - 若仅包含 `.csv` / `.ufs` 文件：保持现有批量追加载入逻辑不变。

### 2.4 `File → Recent Files / Recent Projects`（最近打开列表）
- 在用户偏好 JSON（见专题五 `5.2`）中维护两个 MRU（最近最少使用淘汰）队列，上限各 **10 条**：
  - `recent_files`：成功载入的 `.csv` / `.ufs` 绝对路径（按大小写规范化去重，最新置顶）；
  - `recent_projects`：成功打开或保存的 `.tas` 绝对路径。
- 在 `File` 菜单 `Open Pipeline...` 下方增加级联子菜单 **`Open Recent`（最近打开）**：
  - 分组列出最近项目（带 `[Project]` 标识或项目区）与最近数据文件，支持 `Alt` 助记或数字序号 `1–9`；
  - 底部提供分隔线与 **`Clear Recent List`（清空最近记录）**；
  - 点击已移动/删除的失效路径时，弹出友好提示并自动从最近列表中剔除该失效项。

### 2.5 全局热键体系梳理
在不破坏 v1 冻结菜单文案契约（`Ctrl+X` 保留动力学、`Ctrl+S` 保留光谱）的前提下，补齐工程管理与画布高频热键：

| 快捷键 | 作用域 | 绑定动作 | 冲突防护说明 |
| --- | --- | --- | --- |
| `Ctrl+O` | 主窗口 | 打开数据文件（`.csv` / `.ufs`） | 保持既有行为 |
| `Ctrl+Shift+O` | 主窗口 | 打开项目 / 流水线（`.tas`） | 新增，与 `Ctrl+O` 成对 |
| `Ctrl+Shift+S` | 主窗口 | 保存当前项目（已关联路径直接存，未关联转另存为） | 新增，避开 `Ctrl+S`（保留当前光谱） |
| `Ctrl+Alt+S` | 主窗口 | 项目另存为（`Save Pipeline / Project As...`） | 新增 |
| `Ctrl+Z` / `Ctrl+Y` | 主窗口 | 撤销 / 重做工作区操作（兼容 `Ctrl+Shift+Z` 重做） | 输入框聚焦时让渡给文本自身撤销 |
| `Ctrl+X` / `Ctrl+S` | 主窗口 | 保留当前动力学 / 保留当前光谱 | 保持 v1 肌肉记忆与契约不变 |
| `Delete` | 焦点感知 | 删除选中保留曲线 **或** 移除右下列表选中数据集 | 输入框聚焦时不触发；按当前焦点面板分派，全部接入 `_push_undo` |
| `Esc` | 焦点感知 | 退出框选/平移/区间拖选态 → 重置当前图缩放 | 不影响模态对话框自带取消 |
| `← / → / ↑ / ↓`（`+Shift`） | 画布区 | 左右扫波长、上下扫延迟时间（`+Shift` 步进 5 点） | 仅在非文本输入焦点下生效 |

- **`Delete` 焦点分派细则**：
  1. 焦点在 `tr_panel` 或动力学独立图例窗，且 `retained.tr_selected` 非空 → 批量移除选中的保留动力学曲线（支持撤销）；
  2. 焦点在 `bl_panel` 或光谱图例，且 `retained.bl_selected` 非空 → 批量移除选中的保留光谱曲线（支持撤销）；
  3. 焦点在右下 `controls_panel` 数据集列表 → 移除当前选中的数据集（若是源节点且存在折叠派生子节点，提示连同派生节点一并移除，并入栈支持 `Ctrl+Z` 恢复）。

---

## 专题三：图上交互式区间平均（拖拽阴影带实时预览 + 一键保留，需求 3）

### 3.1 物理映射与跨图联动关系
瞬态吸收区间平均天然具有“在一张图上选横轴区间，在另一张正交图上产出均值曲线”的对应关系：

```mermaid
flowchart LR
    subgraph Spectrum["左下光谱图 (SpectrumPanel: 横轴 λ)"]
        BLBand["拖动波长阴影带 [λ_min, λ_max]"]
    end
    subgraph Kinetics["右上动力学图 (KineticsPanel: 横轴 t)"]
        TRPreview["实时预览波段平均动力学 ΔĀ(t)"]
        TRBand["拖动时间阴影带 [t_min, t_max]"]
    end
    subgraph SpectrumOut["左下光谱图 (SpectrumPanel)"]
        BLPreview["实时预览时间窗平均光谱 ΔĀ(λ)"]
    end
    BLBand -->|"average_dataset_kinetics"| TRPreview
    TRBand -->|"average_dataset_spectrum"| BLPreview
```

### 3.2 交互流程设计
1. **双入口统一体验**
   - **卡头快捷按钮**：在 `SpectrumPanel` 与 `KineticsPanel` 的工具栏各增加一个轻量可勾选按钮 **`Avg`**（图标：带阴影区间的均值曲线）：
     - 点击左下光谱图的 `Avg` → 开启 **“选波长段求平均动力学”**；
     - 点击右上动力学图的 `Avg` → 开启 **“选时间窗求平均光谱”**。
   - **菜单入口升级**：点击菜单 `Analysis → Average Wavelength Kinetics...` 或 `Average Time Spectrum...` 不再弹出盲填数字模态框，而是直接激活对应图上的交互阴影带模式，并将焦点落到浮动控制条的起始数值框（兼顾喜欢键盘精确输入与喜欢鼠标拖拽的两类习惯）。

2. **阴影带与浮动微控制条（Inline Control Pill）**
   - **图上选区**：复用 `pyqtgraph.LinearRegionItem`（半透明主题强调色填充，左右边界线可独立拖动，整带可平移，夹紧在当前数据集有效轴跨度内）。初始范围默认取当前十字线位置两侧各占可见宽度 `10%` 的合理窗口（无十字线时取可见范围中部 `20%`）。
   - **实时预览曲线**：
     - 拖动边界时（`sigRegionChanged`，15 ms 节流），直接调用 [averages.py](../src/ta_analyzer/core/averages.py) 的 `average_dataset_kinetics` / `average_dataset_spectrum`；
     - 在目标面板上用高辨识度预览线（如点划线 + 半透明光晕，不计入正式保留图例）实时绘制均值曲线，并在热图上同步用浅色双虚线标出当前积分波段或时间带。
   - **浮动微控制条**（贴靠绘图区顶部内侧，不遮挡主峰）：
     - 显示并可双向编辑：`From [ 480.0 ] — To [ 520.0 ] nm  (18 pts)`（eV 模式下括号附注对应 eV 范围；对数/分段轴下输入框始终显示真实物理时间 `ps`，内部经 `_map_x` / `_map_x_inverse` 自动双向换算）；
     - 按钮：**`✓ Retain（保留，快捷键 Enter）`** 与 **`✕（取消，快捷键 Esc）`**。

3. **数据源与入库一致性**
   - 在光谱图拖选波长段时，数据源取当前主数据集 `state.data.dataset`（或同步更新至右上视图）；在动力学图拖选时间窗时，数据源遵循 `v3.7.3` 口径取 `_tr_view_dataset()`（并在控制条提示来源文件名，避免跨数据集误认）。
   - 点击 **`Retain`** 时，直接复用现有的 `average_kinetics_range(lo, hi)` / `average_spectrum_range(lo, hi)`，确保唯一标签去重、`retained.recipes` 提取配方、`_push_undo` 撤销栈、`select_kinetics` / `select_spectrum` 流水线视图记录及操作日志与旧版 100% 兼容；保留后可选择继续拖选下一区间或按 `Esc` 收起。

---

## 专题四：色标快捷控制（单弹窗合并 + 右键对称与抗噪范围，需求 4）

### 4.1 单弹窗色标范围编辑
- **改动目标**：替换 [app.py](../src/ta_analyzer/ui_qt/app.py) `_edit_color_range()` 中连续弹出两次 `QInputDialog.getDouble` 的繁琐流程。
- **窗口设计（`ColorbarRangeDialog`）**：
  - 双击热图右侧色标任意位置（渐变柱、刻度或单位标题）弹出**单一紧凑对话框**；
  - 同一表单并排或上下展示 **`Min`（下限）** 与 **`Max`（上限）** 输入框（带当前单位 `mOD` / `ΔA` 提示，支持直接输入负数与科学计数法，回车直接确认）；
  - 对话框内嵌三个一键填入快捷芯片按钮：
    - **`±Max 对称`**：自动把当前上下限设为 `(-max(|Min|, |Max|), +max(|Min|, |Max|))`；
    - **`2%–98% 抗噪`**：一键填入当前矩阵的分位数范围；
    - **`Auto 全范围`**：恢复自动极值；
  - 确认修改前写入 `_push_undo("Set Colorbar Range")`，支持 `Ctrl+Z` 撤回上一组色标范围。

### 4.2 色标专属右键快捷菜单
- 在 `HeatPanel._emit_context_menu(pos)` 中区分点击位置：当右键落在 `self.colorbar.sceneBoundingRect()` 内时，弹出**色标专属快捷菜单**（或在热图右键菜单顶部置顶色标分组）：
  1. **`关于 0 对称（±Max）` / `Symmetric Around 0 (±Max)`**
     - 取当前可见热图矩阵 $Z$ 的有限值最大绝对幅度 $M = \max_{i,j}|Z_{ij}|$（若当前已处于抗噪或手动裁剪态，同时提供基于当前上下限对称化的直观行为：若当前为默认态取全矩阵 $\max|Z|$，若已设范围或配合抗噪可一键取对称值；更进一步提供 **`±98% 对称抗噪`** 组合项 $M = \max(|P_{2}(Z)|, |P_{98}(Z)|)$）；
     - 设为 `[-M, +M]`，严格保证发散色图（如默认 `RdBu_r`、`bwr`、`seismic`）的 **`0.0 mOD` 基线精确落在纯白色中点**，消除正负峰不对称导致的基线偏红/偏蓝假象。
  2. **`2%–98% 抗噪自动范围` / `2%–98% Robust Auto Range`**
     - 直接调用 [plotting.py](../src/ta_analyzer/ui_qt/plotting.py) 已有的 `robust_range(Z, p_lo=2.0, p_hi=98.0)`，自动滤除白光边缘坏点与零时刻相干伪影（Coherent Artifact）尖峰对色标的挤压。
  3. **`重置自动全范围（Min–Max）` / `Reset Full Auto Range`**
     - 调用 `clear_color_range()`（`vmin = None, vmax = None`）。
  4. **`编辑色标范围…` / `Edit Colorbar Range…`**（打开 `4.1` 单弹窗）。
  5. **`切换色图（Colormap）` 级联子菜单**：无需移步右下角控制面板即可就地切换常用色图。

---

## 专题五：修复“屏幕叠加 vs 导出图片”不一致、完善偏好记忆与双语收口（需求 5）

### 5.1 屏幕显示与导出图片 / PPT / Origin 一致性修复
1. **主界面动力学图导出补画拟合叠加线**
   - **根因**：点击拟合窗口的 `Overlay` 后，屏幕端由 `KineticsPanel.render_fit_overlays` 画出虚线预测曲线，但离屏渲染器 [export_figs.py](../src/ta_analyzer/ui_qt/export_figs.py) 的 `ExportState` 与 `render_tr(state)` 未接收任何 `kinetics_fits` 叠加数据，导致右键保存 PNG、复制图片、导出 PPT 时拟合线全部丢失。
   - **修复方案**：
     - 在 `ExportState` 新增字段 `tr_fit_overlays: list = field(default_factory=list)`，元素结构为 `(times_ps, predicted_display_y, label)`（由 `_export_state()` 复用 `_kinetics_fit_overlay` 校验与当前单位/归一化换算后填入）；
     - 在 `export_figs.render_tr(state)` 中绘制完当前曲线后，遍历 `tr_fit_overlays` 按主题 `theme["marker"]` 颜色、`lw=1.8`、`linestyle="--"` 绘制拟合预测线（同屏幕一致，不混入带复选框的观测曲线图例；若处于 `log` 或 `linlog` 模式按同一横轴规则过滤/变换）；
     - 同步覆盖 `Save Plot as PNG/PDF/SVG`、`Copy Plot Image` 与 `Export / Append Plots to PPT`。
2. **拟合窗口补齐“一键复制/保存组合图”与“发送至 Origin”**
   - 在 [kinetics_fit.py](../src/ta_analyzer/ui_qt/dialogs/kinetics_fit.py)（单曲线拟合）与 [global_kinetics_fit.py](../src/ta_analyzer/ui_qt/dialogs/global_kinetics_fit.py)（全局拟合）结果工具栏增加：
     - **`Copy Plot` / `Save Figure…`**：使用离屏 Matplotlib Agg 按当前 Plot Style 高清渲染出版级组合图（单曲线：上图实测+拟合+各指数分量+公式摘要，下图共享时间轴残差；全局拟合：DADS/EADS 光谱 + 代表波长拟合与残差），支持 300 DPI PNG 与矢量 PDF/SVG。
     - **`Send to Origin`**：复用 [origin_export.py](../src/ta_analyzer/ui_qt/origin_export.py) 与 `origin_helper.py` 的**后台线程 + 独立子进程隔离链路**（严禁在 GUI 主进程直接加载 COM，遵循项目 Origin 稳定性铁律），将时间、实测值、总拟合线、各分量与残差一键写入 Origin 工作表并成图。

### 5.2 用户偏好记忆持久化（[prefs.py](../src/ta_analyzer/io/prefs.py)）
扩展 `TA_Data_Viewer_settings.json` 的持久化字段（带 Schema 版本号与严格白名单校验，损坏或缺省自动回退默认值；**严禁写入任何 API Key 或敏感凭据**）：

| 字段键名 | 类型与合法值 | 恢复与优先级规则 |
| --- | --- | --- |
| `prefs_version` | `int`（`1`） | 用于后续平滑升级 |
| `theme` | `"light"` \| `"dark"` | 启动时应用；显式命令行参数优先 |
| `lang` | `"EN"` \| `"ZH"` | 启动时恢复上次界面语言 |
| `unit_scale` | `1000.0`（mOD）\| `1.0`（OD） | 新会话默认信号单位；打开 `.tas` 项目时以项目 `settings.unit_scale` 为准 |
| `wl_mode` | `"nm"` \| `"eV"` | 新会话默认波长轴单位；打开 `.tas` 时以项目为准 |
| `default_cmap` | `str`（合法色图名） | 新会话默认色图；打开 `.tas` 时以项目为准 |
| `plot_style` | 四套预设 Plot Style 名 | 启动时同步 `Settings → Plot Style` |
| `show_legends` | `bool` | 启动时同步 `Settings → Show Legends` |
| `last_open_dir` / `last_project_dir` / `last_export_dir` | `str`（存在的本地目录） | 文件对话框默认起始目录，目录不存在时回退工作目录 |
| `window_geometry` | `{width, height, x, y, maximized}` | 启动时与当前显示器 `availableGeometry()` 求交校验，防止外接屏拔出后窗口落到屏幕外 |
| `recent_files` / `recent_projects` | `list[str]`（各最多 10 条） | 驱动 `File → Open Recent` 子菜单 |

> **测试隔离**：支持环境变量 `TA_PREFS_FILE`（或无头冒烟模式下忽略本机偏好），确保自动化回归不受开发者本机配置干扰。

### 5.3 中英文双语全面收口
- **严守架构约束**：`src/ta_analyzer/ui_qt/i18n.py` 为 v1 冻结字典生成物，保持字节不变；所有补齐译文统一扩充至 [strings.py](../src/ta_analyzer/ui_qt/strings.py) 的 `STRINGS["EN"]` 与 `STRINGS["ZH"]`。
- **清零残留英文区域**：
  1. 主窗口菜单栏全部级联项（`File`、`Pipeline`、`Analysis`、`Retain`、`Settings` 下属动作及 Tooltip）在 `_retranslate()` 中完整联动切换；
  2. 处理对话框全面双语化：`BackgroundDialog`、`T0Dialog`、`SmoothDialog`、`ChirpDialog`、`ManualFitDialog`、`DifferenceDialog`、`BatchDialog` 及 `_RangeDialog`；
  3. 三图右键菜单、色标右键菜单、图例右键菜单及右下数据集列表提示语全面双语化。

---

## 专题六 A：更稳健的负延迟背景扣除（按时间窗 + 抗毛刺统计量，需求 6-1）

### 6A.1 现状与实验痛点
- 当前 [ops/background.py](../src/ta_analyzer/core/ops/background.py) 仅支持固定“前 $N$ 条光谱均值（`first_n`）”与外部背景数据集（`dataset`）。
- 实测痛点：
  1. **跨文件网格不一致**：批处理同一系列样品时，不同文件的负延迟采样点数常不相同（例如细扫文件有 25 个负延迟点，粗扫文件只有 8 个），固定 `first_n = 15` 会把粗扫文件的正延迟激发态信号当成背景误扣；
  2. **单帧激光毛刺与宇宙线**：CCD 偶发的宇宙线尖峰或斩波器跳相会污染某 1–2 帧负延迟光谱，普通算术平均会把毛刺按 $1/N$ 带入全时间轴，在对应波长形成贯穿整张热图的假横条纹。

### 6A.2 算子与数值设计（100% 向后兼容）
1. **扩展 `background_subtract` 参数契约**（位于 `core/ops/__init__.py`、`core/ops/background.py`、`core/kernel.py`）：
   - **`mode`（选帧方式）**：
     - `"first_n"`（默认兼容旧记录）：选取前 `n_first` 列；当 `estimator` 缺省或为 `"mean"` 时，**逐字节保持 v1 `background_subtract_matrix` 输出不变**（确保 `examples/background-subtraction.tas` 550 nm 基线 `0.130 → 0.000 mOD` 校验零漂移）。
     - `"time_window"`（**新增，推荐交互默认**）：按物理延迟时间区间选帧，参数 `t_max`（必填，如 `-0.5` ps）与可选下限 `t_min`（为 `null` 时表示 $t \le t_{\max}$，设置数值时取 $t_{\min} \le t \le t_{\max}$ 以跳过开快门首帧不稳定点）。若目标数据集在该区间内有效帧数为 `0`，抛出明确可读异常（绝不静默回退去扣正延迟数据）。
     - `"dataset"`（保留现有双输入外部背景扣除）。
   - **`estimator`（背景估计统计量，适用于 `"first_n"` 与 `"time_window"`）**：
     - `"mean"`：逐波长算术均值 $\operatorname{nanmean}_k \Delta A(\lambda, t_k)$；
     - `"median"`：**逐波长抗毛刺中位数** $\operatorname{nanmedian}_k \Delta A(\lambda, t_k)$，天然免疫单帧宇宙线与跳相尖峰；
     - `"trimmed_3sigma"`：**逐波长稳健 $3\sigma$ 剔除异常帧均值**：
       - 以中位数 $m(\lambda) = \operatorname{nanmedian}_k y_k$ 与绝对中位差 $\hat{\sigma}(\lambda) = 1.4826 \cdot \operatorname{nanmedian}_k |y_k - m(\lambda)|$ 估计稳健噪声尺度（避免毛刺自身撑大标准差）；
       - 剔除满足 $|y_k - m(\lambda)| > 3\hat{\sigma}(\lambda)$（当 $\hat{\sigma} > 0$ 且有效帧数 $K \ge 5$）的离群采样点后对内点求均值；当 $K < 5$ 时自动退回 `"median"` 并在状态栏说明。

2. **`BackgroundDialog` 交互与双联预览升级**（[dialogs/background.py](../src/ta_analyzer/ui_qt/dialogs/background.py)）
   - **顶部控制栏**：
     - 选帧模式切换：**`按负延迟时间窗 (Time Window)`**（有负延迟数据时默认选中，自动预填 `t ≤ -0.5 ps` 或最早负延迟区间的安全上界） vs **`按前 N 条光谱 (First N)`**；
     - 统计方式切换：**`均值 (Mean)`** | **`中位数 (Median)`** | **`3σ 抗毛刺均值 (3σ Clipped)`**。
   - **上下双子图实时预览（350 ms 防抖）**：
     - **上图（背景提取视图）**：半透明绘制入选的各条原始负延迟光谱 + 高亮标出被 $3\sigma$ 判为毛刺的异常点（若有）+ 粗实线绘制最终提取的背景谱 $B(\lambda)$；
     - **下图（扣除后零点前残差诊断）**：叠加绘制扣除 $B(\lambda)$ 后同一批负延迟帧的残差光谱 $\Delta A(\lambda, t_k) - B(\lambda)$ 围绕 `0` 线的分布带；
     - **底部量化摘要栏**：实时展示 `入选帧数 K 帧 (t ∈ [-5.00, -0.50] ps) · 零点前全局均值: 0.130 → 0.000 mOD · 基线 RMS: 0.038 mOD`（$3\sigma$ 模式附注剔除离群点个数）。
   - **批处理联动**：`core/batch.py` 与流水线历史面板自动识别并展示 `bg: t ≤ -0.5 ps (median)`，支持整批不同时间网格实验文件安全套用同一 `.tas` 配方。

---

## 专题六 B：热图与动力学图同步的“分段线性–对数时间轴（Lin-Log）”及轴上交互标记（需求 6-2）

### 6B.1 核心目标
瞬态吸收信号同时包含 **$t \le 0$ 的负延迟基线、$0 \sim \text{数 ps}$ 的 IRF 上升沿/相干振荡** 以及 **跨越数个数量级（ps → ns/μs）的多指数衰减**。纯 `Linear` 会将早期超快过程压缩成一条竖线，纯 `Log` 则会完全丢弃 $t \le 0$ 的基线与零点位置。新增超快光谱标准 **分段线性–对数时间轴（Piecewise Lin-Log Axis）**，并在热图与动力学图坐标轴上提供**双向同步、可拖拽、可双击精确输入**的分段点交互标记。

### 6B.2 数学变换模型（$C^1$ 连续无折角双向映射）
设分段阈值时间为 $t_{\text{lin}} > 0$（单位：`ps`，保存在 `ViewState.linlog_threshold_ps`，默认 `1.0 ps`）：

- **正向变换 $u = f(t;\, t_{\text{lin}})$（物理时间 $t \to$ 绘图坐标 $u$）**：
  $$u(t) = \begin{cases} \dfrac{t}{t_{\text{lin}}}, & t \le t_{\text{lin}} \\[10pt] 1 + \ln\!\left(\dfrac{t}{t_{\text{lin}}}\right) = 1 + \ln(10)\,\log_{10}\!\left(\dfrac{t}{t_{\text{lin}}}\right), & t > t_{\text{lin}} \end{cases}$$
  - **关键几何性质（一阶导数 $C^1$ 连续）**：
    在分界点 $t = t_{\text{lin}}$ 处，$u(t_{\text{lin}}^-) = u(t_{\text{lin}}^+) = 1$，且左右两侧斜率严格相等：
    $$\left.\frac{du}{dt}\right|_{t_{\text{lin}}^-} = \frac{1}{t_{\text{lin}}}, \qquad \left.\frac{du}{dt}\right|_{t_{\text{lin}}^+} = \left.\frac{1}{t}\right|_{t=t_{\text{lin}}} = \frac{1}{t_{\text{lin}}}$$
    这保证了跨过 $t_{\text{lin}}$ 的动力学曲线与 chirp 弯曲条带**平滑过渡、绝不产生人为折角（kink）**；同时线性区 $[-t_{\text{lin}}, +t_{\text{lin}}]$ 跨度为 $2.0$，对数区每跨越一个数量级（$\times 10$）跨度为 $\ln 10 \approx 2.303$，早期上升沿与长寿命尾部视觉占比天然均衡。
  - **全实数域严格单调**：对一切 $t \in (-\infty, +\infty)$ 均有有限实数值（不再像纯 `Log` 那样把 $t \le 0$ 置为 `NaN`），热图负延迟基线区与正延迟对数区完整无缝同屏呈现。

- **解析逆变换 $t = f^{-1}(u;\, t_{\text{lin}})$（绘图坐标 $u \to$ 物理时间 $t$）**：
  $$t(u) = \begin{cases} u \cdot t_{\text{lin}}, & u \le 1 \\[6pt] t_{\text{lin}} \cdot \exp(u - 1), & u > 1 \end{cases}$$

### 6B.3 轴上分段标记交互与双图同步机制

```mermaid
sequenceDiagram
    participant User as 用户
    participant TR as 动力学图 (X 轴分段标记 ▾)
    participant State as AppState.view (共享 linlog_threshold_ps)
    participant Heat as 热图 (Y 轴分段标记 ▸)

    User->>TR: 切换刻度为 "Lin-Log"
    TR->>State: 同步设置 tr_scale="linlog", heatmap_time_scale="linlog"
    State->>TR: 在底部 X 轴 t_lin 处弹出可拖拽标记 ▾
    State->>Heat: 在左侧 Y 轴 t_lin 处同步弹出可拖拽标记 ▸
    User->>TR: 左右拖动标记 (或双击标记输入具体 ps 值)
    TR->>State: 实时更新 linlog_threshold_ps
    State->>TR: 重算 u(t) 曲线坐标、刻度与标记位置
    State->>Heat: 同步重算热图 y_edges_plot、栅格与标记位置
```

1. **开启入口与状态同步**
   - `HeatPanel` 的 `heat_scale_combo` 与 `KineticsPanel` 的 `tr_scale_combo` 选项扩展为：`Lin` / `Log` / **`Lin-Log`**（菜单 `Analysis → Heatmap Time Axis Scale` 同步增加 `Linear-Log (Piecewise)`）。
   - **双图联动约定**：
     - 当用户在热图或动力学图任一处点击切入 **`Lin-Log`** 时，默认将热图时间轴与动力学时间轴**同步切为 `Lin-Log`**（共享唯一的 `state.view.linlog_threshold_ps`），立即在两张图的对应时间轴上同时弹出分段标记；
     - 初始默认阈值：若当前项目尚未设置，自动根据数据集正时间范围选取整洁初值（如包含 `[-2, 1000] ps` 时默认 `1.0 ps`；飞秒超快窄窗 `[-0.5, 5] ps` 时默认 `0.5 ps`，始终保证 $0 < t_{\text{lin}} < t_{\max}$）。

2. **轴上分段标记控件（`LinLogAxisMarker`）**
   - **视觉形态**：
     - 在 **动力学图底部 X 轴线** $u = 1$（对应物理时间 $t = t_{\text{lin}}$）处显示醒目的主题强调色游标徽章（如上指三角/菱形滑块 `▴`，悬浮提示：`Lin | Log 分界: 1.00 ps（拖动调整，双击精确输入）`），并在绘图区内辅以极淡的细点线标示线性区与对数区分界；
     - 在 **热图左侧 Y 轴线** $u = 1$ 处同步显示右指游标徽章 `▸`。
   - **丝滑拖拽防抖算法（关键防振荡设计）**：
     - 鼠标移入标记时变为双向调整光标（动力学图 `SizeHorCursor`，热图 `SizeVerCursor`）；
     - **按下瞬间（`mousePress`）冻结当次起始屏幕坐标映射 $f_{\text{start}}^{-1}$**：拖动过程中将鼠标当前屏幕像素通过起始映射换算为目标物理时间 $t_{\text{cand}}$（并夹紧在合法正区间 $[t_{\text{min\_pos}},\, 0.9\,t_{\max}]$ 内），同时保持当前可见物理总范围 $[t_{\text{view\_lo}}, t_{\text{view\_hi}}]$ 的端点物理意义稳定，避免因 `ViewBox` 随 $t_{\text{lin}}$ 实时重映射导致的反馈抖动；
     - 拖动中在游标旁实时显示读数胶囊 `Lin | Log: 2.40 ps`，动力学曲线与热图栅格以 30–60 FPS 同步刷新，松手后补一次全精度栅格重绘并记录视图状态。
   - **双击手动输入范围**：
     - 双击热图或动力学图上的分段标记（命中优先级高于普通坐标轴双击），弹出轻量设置框 **`Lin-Log 分段设置`**：
       - **线性–对数分界点 $t_{\text{lin}}$ (ps)**（必填正数，如 `2.0`）；
       - **可见时间范围起点 $t_{\min}$ / 终点 $t_{\max}$ (ps)**（可选一并微调，如 `-2.0` 至 `1000.0`）；
     - 点击确定后，热图与动力学图的分段点及时间视野立即同步更新。

3. **刻度生成、`.tas` 保存与导出兼容**
   - **分段刻度生成器（`linlog_tick_pairs`）**：
     - $u \le 1$（线性段）：按线性步长生成整洁刻度（必含 `0` 及对称负延迟主刻度，自动避让紧邻 $t_{\text{lin}}$ 的拥挤标签）；
     - $u > 1$（对数段）：按 $10^k > t_{\text{lin}}$ 生成主刻度标签，辅以 $2\dots 9 \times 10^k$ 次刻度短线，并在分界点 $t_{\text{lin}}$ 处标注清晰刻度值。
   - **项目与图像导出**：
     - `.tas` 的 `settings` 保存 `"heatmap_time_scale": "linlog"`、`"tr_scale": "linlog"` 与 `"linlog_threshold_ps": float`（旧版 `.tas` 缺省回退 `1.0`）；
     - [export_figs.py](../src/ta_analyzer/ui_qt/export_figs.py) 使用 `matplotlib.scale.FuncScale` 注入完全相同的 $(f, f^{-1})$ 函数对与主次刻度定位器，并在分界点绘制细微轴刻度标记，保证导出的 PNG / PDF / SVG / PPT 与屏幕所见完全一致。

---

## 专题七：分析内核全面进阶（需求 7）

遵循项目演进原则，将全部进阶分析能力先构建为 `src/ta_analyzer/core/` 下的纯数值可测试模块，再接入非模态 Qt 对话框与导出链路。

### 7.1 单曲线拟合进阶：平均寿命汇总、`Compare 1–3` 批次持久化与多曲线批量拟合
1. **振幅加权与强度加权平均寿命（[core/kinetics.py](../src/ta_analyzer/core/kinetics.py)）**
   - 对 $n \ge 2$ 且各指数分量振幅同号（全正 $\forall i, A_i > 0$ 或全负 $\forall i, A_i < 0$）的收敛拟合，自动计算：
     $$\langle \tau \rangle_{\text{amp}} = \frac{\sum_{i=1}^n A_i \tau_i}{\sum_{i=1}^n A_i}, \qquad \langle \tau \rangle_{\text{int}} = \frac{\sum_{i=1}^n A_i \tau_i^2}{\sum_{i=1}^n A_i \tau_i}$$
   - **误差传播**：利用拟合内核已求出的全自由参数局部协方差矩阵 $\Sigma$（涵盖 $\tau_1\dots\tau_n, A_1\dots A_n$ 及其交叉相关项），由一阶一维梯度 $\sigma_g = \sqrt{\nabla g^\top \Sigma \nabla g}$ 给出 $\langle \tau \rangle_{\text{amp}}$ 与 $\langle \tau \rangle_{\text{int}}$ 的标准误（当存在边界贴合导致协方差不可用时标为 `null`）。
   - **异号振幅防护**：当模型同时包含上升分量与衰减分量（如 $A_1 < 0, A_2 > 0$）时，$\sum A_i$ 可能趋近于零导致数值发散且无物理“平均衰减寿命”意义，此时返回 `None` 并在参数区注明 *“含上升/衰减异号分量，不定义加权平均寿命”*。

2. **持久化 `Compare 1–3` 比较批次标识（`comparison_id`）**
   - 在单曲线 `kinetics_fits` 记录顶层增加可选字符串字段 `comparison_id`（与 `global_kinetics_fits` 对齐，保持 `version: 1` 向后兼容）；
   - `KineticsFitDialog` 保存重开 `.tas` 项目后，自动按 `comparison_id` 恢复同一次 `Compare 1–3` 的候选模型分组关系，支持一键重看同批 `1 / 2 / 3` 指数的 $\Delta\text{AIC}$ / $\Delta\text{BIC}$ 对比表，并直接供后续 `发送给 AI…` 整批引用。

3. **多曲线批量拟合与参数对比汇总表（Batch Curve Fitting）**
   - **应用场景**：激发功率依赖、温度依赖、溶剂极性系列或同一数据不同探测波长的多条保留曲线对比。
   - **交互设计**（扩充 [dialogs/kinetics_fit.py](../src/ta_analyzer/ui_qt/dialogs/kinetics_fit.py)）：
     - 支持勾选候选列表中的多条可见/保留曲线，点击 **`Batch Fit Selected…`（批量拟合选中曲线）**；
     - 后台逐条执行确定性多初值拟合（共享当前模型阶数、背景开关、IRF 设置、相对/绝对拟合区间与排除区间，支持中途 `Stop` 取消），整批记录共享 `batch_fit_id` 并一次性推入撤销栈；
     - 新增 **`Summary Table`（汇总对比表）** 标签页：每行一条曲线，列包含 `曲线标签 | 来源数据集 | 拟合区间 | τ₁±SE | A₁(%) | τ₂±SE | A₂(%) | τ₃±SE | A₃(%) | C | ⟨τ⟩_amp±SE | ⟨τ⟩_int±SE | RMSE | AIC | BIC | 诊断状态`；
     - 支持 **`Copy Table`（一键复制 TSV 直贴 Excel / Origin / Markdown）** 与 **`Export Summary CSV`**。

### 7.2 全局拟合进阶：拟合前 SVD 奇异值判阶预览与串联模型 EADS
1. **选区矩阵 SVD 判阶预览（[core/global_kinetics.py](../src/ta_analyzer/core/global_kinetics.py) `compute_svd_preview`）**
   - 在 [global_kinetics_fit.py](../src/ta_analyzer/ui_qt/dialogs/global_kinetics_fit.py) 调整波长/时间选区及排除波段后，无需等待非线性优化，即可对有效子矩阵 $M \in \mathbb{R}^{n_\lambda \times n_t}$ 计算奇异值分解 $M = U \Sigma V^\top$（若内部存在散射掩码导致零星 `NaN`，先裁出有效行列并在含零星缺失处做仅用于判阶的线性插值/零填充提示）：
     - **奇异值陡降图（SVD Scree Plot）**：以对数纵轴展示前 $K = \min(10, \text{rank})$ 个奇异值 $\sigma_k$ 及累计方差解释率 $\eta_k = \sum_{i=1}^k \sigma_i^2 / \sum_j \sigma_j^2$，直观呈现有效组分个数（高于噪声平台拐点的奇异值数）；
     - **前 $k$ 阶奇异向量快览**：可选查看左奇异向量 $U_{:,1..3}$（光谱主成分）与右奇异向量 $V_{:,1..3}$（动力学主成分），辅助用户在运行全局拟合前科学选定 `1 / 2 / 3` 指数阶数。

2. **串联动力学模型 $S_1 \xrightarrow{k_1} S_2 \xrightarrow{k_2} \dots \xrightarrow{k_n} \text{GS}$ 与演化关联差谱（EADS）**
   - **零额外优化耗时的精确代数变换**：
     设全局拟合已求得按升序排列的共享寿命 $\tau_1 < \tau_2 < \dots < \tau_n$（速率 $k_i = 1/\tau_i$）及平行模型衰减关联差谱 $\mathbf{DADS} \in \mathbb{R}^{n \times n_\lambda}$。对于初始布居全在 $S_1$（$s_1(0)=1,\, s_{m>1}(0)=0$）的无分支串联模型 $\frac{d\mathbf{s}}{dt} = K\mathbf{s}$，各物种布居为指数基的线性组合 $s_m(t) = \sum_{j=1}^m B_{mj} e^{-k_j(t - t_0)}$；由于高斯 IRF 卷积算子 $G(\sigma) * [\cdot]$ 具有严格线性性，卷积后时间基函数仍服从**完全相同的下三角变换矩阵 $B \in \mathbb{R}^{n \times n}$**：
     $$B_{11} = 1, \qquad B_{mj} = \left(\prod_{l=1}^{m-1} k_l\right) \prod_{\substack{l=1 \\ l \neq j}}^{m} \frac{1}{k_l - k_j} \quad (1 \le j \le m \le n)$$
     由 $\sum_{m=1}^n \text{EADS}_m(\lambda)\,s_m(t) \equiv \sum_{j=1}^n \text{DADS}_j(\lambda)\,e^{-k_j(t-t_0)}$ 得线性三角方程组：
     $$B^\top\,\mathbf{EADS} = \mathbf{DADS} \quad \Longrightarrow \quad \mathbf{EADS} = B^{-\top}\,\mathbf{DADS}$$
     （若开启了各波长常数背景项 $C(\lambda)$，对应串联终点长寿命光产物态 $S_n \xrightarrow{k_n} S_\infty$，其差谱即 $\text{EADS}_\infty(\lambda) = C(\lambda)$；初始激发态差谱恒满足 $\text{EADS}_1(\lambda) = \sum_{j=1}^n \text{DADS}_j(\lambda)$）。
   - **近简并病态防护**：当相邻寿命过于接近（$\tau_{i+1} / \tau_i < 1.01$）导致 $B$ 条件数过大时，禁用 EADS 变换并给出明确诊断提示，防止数值放大伪影。
   - **界面与导出**：在全局拟合窗口右上谱图区提供切换按钮 **`DADS（平行模型）` | `EADS（串联模型）` | `物种浓度演化 c(t)`**；导出按钮升级为同时或按需导出 `DADS` 与 `EADS` CSV 及 Origin 工作表。

### 7.3 特征峰动态位移与展宽追踪（Dynamic Peak & FWHM Tracking）
- **物理场景**：追踪激发态吸收（ESA）或受激辐射/基态漂白（SE/GSB）随延迟时间的动态红移/蓝移 $\lambda_{\text{peak}}(t)$（如溶剂化弛豫动态 Stokes 位移、热载流子冷却）与半高全宽演化 $\mathrm{FWHM}(t)$。
- **核心纯函数模块**（新增 `src/ta_analyzer/core/peak_tracking.py`）：
  - 输入：`times, wavelengths, data, wl_range=(λ_min, λ_max), polarity="max"|"min", method="parabolic"|"centroid"|"discrete", min_amplitude=None`；
  - **亚像素峰位精修**：
    - `parabolic`（默认）：在区间离散极值点 $i^*$ 及其左右邻点 $(i^*-1, i^*, i^*+1)$ 上做三点抛物线插值求连续极值波长 $\lambda_{\text{peak}}(t)$ 与峰值强度 $\Delta A_{\text{peak}}(t)$，消除离散 CCD 像素阶梯跳变；
    - `centroid`：对高于半峰显著度的波段计算强度加权质心波长 $\lambda_{\text{cm}}(t)$，适合宽平顶谱带；
  - **半高全宽 $\mathrm{FWHM}(t)$**：从峰位向两侧搜索半高穿越点并做线性内插，同时给出 `nm` 宽度与能量宽度 `meV`（$\Delta E = |1239.84 / \lambda_L - 1239.84 / \lambda_R| \times 1000$）；
  - **信噪比门限掩码**：自动按负延迟基线噪声估计 $\sigma_{\text{base}}$（或用户指定阈值），将 $|\Delta A_{\text{peak}}(t)| < 3\sigma_{\text{base}}$ 的低信噪比时刻（如 $t < 0$ 基线区或完全衰减尾端）的 $\lambda_{\text{peak}}(t)$ 与 $\mathrm{FWHM}(t)$ 置为 `NaN`，杜绝无信号区随机乱跳。
- **非模态对话框与拟合闭环**（新增 `src/ta_analyzer/ui_qt/dialogs/peak_tracking.py`，菜单 `Analysis → Peak & Shift Tracking...`）：
  - 左侧设置追踪波段（支持在预览热图上直接拖动波长框）、极性（正峰 ESA / 负峰 GSB·SE）、亚像素算法与噪声阈值；
  - 右侧上方在局部热图上直接叠加画出 $\lambda_{\text{peak}}(t)$ 演化轨迹线，下方联立展示 $\lambda_{\text{peak}}(t)$（可切 `eV`）与 $\mathrm{FWHM}(t)$ 随时间（支持 `Lin` / `Log` / `Lin-Log`）的变化曲线；
  - **分析闭环联动**：提供 **`Fit Peak Shift Kinetics…`（拟合峰位移弛豫寿命）** 按钮，将提取出的 $\lambda_{\text{peak}}(t)$（或能量位移 $\Delta E(t)$）直接作为候选序列送入单曲线多指数拟合窗口（`KineticsFitDialog` 兼容自定义物理量单位 `nm` / `meV`），一步求得溶剂化或冷却时间常数 $\tau_{\text{shift}}$！同时支持导出 CSV 与发送至 Origin。

---

## 专题八：大矩阵加载提速与源文件校验缓存（需求 8）

### 8.1 瓶颈定位
1. **CSV 纯 Python 双层循环解析慢**：[core/data.py](../src/ta_analyzer/core/data.py) `_parse_matrix` 对每个分隔符候选逐行做字节切分、剥引号并执行 Python 层 `[float(p) for p in parts]`；面对高像素阵列（如 $1024 \times 500$ 约 51 万浮点数）或一次拖入十余个文件时，单文件耗时可达数百毫秒。
2. **重复全文件 SHA-256 读取**：[io/sources.py](../src/ta_analyzer/io/sources.py) `source_file_record` 在载入文件、保存 `.tas` 项目及每次保存导出图片/CSV 伴随生成 `_log.txt`（`app.py` `_operation_log_text`）时，均重新全量读取磁盘源文件计算 SHA-256。

### 8.2 优化方案（保持解析结果逐字节一致）
1. **`parse_csv` 向量化快路径 + 兜底慢路径**（[core/data.py](../src/ta_analyzer/core/data.py)）
   - **前导嗅探**：先仅取前 `4` 条非空行嗅探分隔符（`,` / `\t` / `;`）与是否存在外层引号包裹，避免对整份大文件盲目重跑多次失败分隔符；
   - **C 层批量数值解析快路径**：对于无引号的标准矩形数字块，在定位尾部元数据注释起始行后，将有效数字字节块直接交由 `numpy.fromstring`（按分隔符 C 级解析并 `reshape(nrows, ncols)`）或等效内存视图转换；
   - **100% 兼容回退**：一旦检测到引号转义单元格、“整份数据单引号格”、特殊非标准缺失标记或快路径返回 `None`，自动无缝回退至现有 `_parse_matrix` 逐行解析逻辑，确保 UTF-8 BOM、Excel 制表符导出、尾部仪器参数注释行等全部历史边界样例输出与现版**逐值完全一致**。
   - **预期收益**：$1024 \times 500$ 规模 CSV 解析耗时下降 **8–12 倍**（压入 `< 50 ms`）。

2. **基于 `(norm_path, size, mtime_ns)` 的内存哈希缓存**（[io/sources.py](../src/ta_analyzer/io/sources.py)）
   - 在 `io/sources.py` 维护进程内轻量字典缓存（容量上限如 `512` 条，超出淘汰最旧项）：
     $$\text{Key} = (\operatorname{normcase}(\operatorname{abspath}(\text{path})),\; \text{st\_size},\; \text{st\_mtime\_ns}) \longrightarrow \text{sha256\_hex}$$
   - `file_sha256(path)` 与 `source_file_record(path)` 先执行一次微秒级 `os.stat(path)`：若三元组命中缓存直接返回哈希；若源文件在外部被修改重新导出，`st_size` 或 `st_mtime_ns` 必然变化，自动穿透重算 SHA-256，兼顾零冗余磁盘 I/O 与 100% 完整性校验准确度。

---

## 专题九：`.tas` 全局拟合存储瘦身（Schema v2 无损重建，需求 9）

### 9.1 膨胀根因量化
当前 `state.global_kinetics_fits`（`version: 1`）写入 `.tas` 时，每条记录直接将 4 个二维大数组（`input.values`、`result.predicted`、`result.residuals`、`result.mask`，尺寸均为 $N_\lambda \times N_t$）展开为多行缩进 JSON 数组文本。以 $500 \times 300$ 矩阵执行一次 `Compare 1–3` 为例，仅这一步就会向 `.tas` 写入 $3 \times 4 \times 150{,}000 = 1.8 \times 10^6$ 个 JSON 元素，导致单个 `.tas` 体积暴涨 **30–50 MB**，读写耗时数秒。

### 9.2 Schema v2 瘦身设计（体积缩减 92%–98%，功能零损失）
1. **移除可毫秒级确定性重建的派生二维矩阵**
   - 在保存 `.tas` 时，`global_kinetics_fits` 记录升级为 `"version": 2`，**不再落盘 `result.predicted`、`result.residuals` 与 `result.mask`**，仅保存紧凑的一维/标量解：
     - `parameters`（共享寿命 $\tau_1\dots\tau_n$、固定 $t_0$、固定 `FWHM` 及标准误）；
     - `dads`（形状 $n \times N_\lambda$）与可选 `background_spectrum`（形状 $N_\lambda$）；
     - 标量统计与诊断（`rmse`、`weighted_rss`、`aic`、`bic`、`n_points`、`n_wavelengths`、`n_free`、`converged`、`warnings`、`correlation`、`starts`）。
   - **打开时毫秒级精确重建**（新增纯函数 `core.global_kinetics.reconstruct_global_fit(times, wavelengths, values, settings, result)`）：
     - 由 `settings` 的 `range_ps / range_nm / exclude_ps / exclude_nm` 与 `np.isfinite(values)` 重建布尔 `mask` 与 `time_domain`；
     - 由一次矩阵乘法 $\hat{Y} = \mathbf{DADS}^\top \Phi(t_{\text{domain}}; \boldsymbol{\tau}, t_0, \mathrm{FWHM})^\top + C(\lambda)$ 重建 `predicted`（$500 \times 300$ 耗时 `< 2 ms`，双精度相对误差 $< 10^{-15}$）；
     - 由 `values - predicted`（掩码内）重建 `residuals`。

2. **冻结输入矩阵去重与源节点引用**
   - **同项目节点切片优先**：若 `source.node` 对应当前项目 `sources + pipeline` 重放出的有效数据集且子矩阵 SHA-256 校验一致，直接从内存节点切片恢复 `(times, wavelengths, values)`，无需在 JSON 内重复抄写原始二维表；
   - **独立共享输入池兜底（`global_fit_inputs`）**：为支持“源文件缺失时重开 `.tas` 仍能完整查看历史全局拟合热图、DADS/EADS 与残差”的既有契约，按输入子矩阵哈希在 `.tas` 顶层 `global_fit_inputs` 中**最多存储一份**紧凑输入快照（`Compare 1–3` 或同一数据的多次模型尝试通过 `input_id` 共享同一份输入，消除 $3\times\sim 10\times$ 重复拷贝；数组序列化采用紧凑单行行向量格式代替逐元素换行缩进）。

3. **双向兼容保证**
   - 读取器 `_read_global_kinetics_fit_records` 同时支持 `version == 1`（直接读取内联矩阵）与 `version == 2`（自动解析 `input_id` / 节点并调用 `reconstruct_global_fit` 补齐内存字段），上层 `GlobalKineticsFitDialog` 消费的内存字典结构保持 100% 不变。

---

## 专题十：`app.py` 模块化拆分方案（需求 10）

### 10.1 现状问题与重构边界
[ui_qt/app.py](../src/ta_analyzer/ui_qt/app.py) 目前达 **7,263 行（341 KB）**，集中承载了窗口组装、菜单热键、三图联动、保留曲线、撤销重做栈、`.tas` 读写、CSV/PNG/PPT 导出、Origin 子进程调度、拟合数据桥接以及多套测试冒烟钩子。

**重构铁律**：
1. **对外导入契约零破坏**：`from ta_analyzer.ui_qt.app import QtApp, create_app, OriginNotReadyError`、所有控件 `objectName`（`action_<menu>_<slug>`、`panel_heat` 等）及 `QtApp` 既有公有方法签名全部保持兼容，确保 `cli.py`、`packaging/main_onedir.spec` 与既有测试零破坏。
2. **单向依赖无环图（DAG）**：

```mermaid
flowchart TD
    Core["core/* · io/* · export/* (纯 Python/NumPy/SciPy, 零 Qt 依赖)"]
    Base["ui_qt/state.py · plotting.py · strings.py · i18n.py · theme.py"]
    Controllers["ui_qt 领域控制器层 (project_io · undo · export_actions · origin_controller · retained_ops · fit_controller · menus_shortcuts · smoke_hooks)"]
    Widgets["ui_qt/panels/* · ui_qt/dialogs/*"]
    Shell["ui_qt/app.py (QtApp 轻量主窗口壳层 ~1,500 行)"]

    Shell --> Controllers
    Shell --> Widgets
    Controllers --> Base
    Controllers --> Core
    Widgets --> Base
    Widgets --> Core
```

### 10.2 目标子模块职责划分

| 新增 / 抽离模块（位于 `src/ta_analyzer/ui_qt/`） | 迁出原 `app.py` 范围 | 核心职责 | 预估规模 |
| --- | --- | --- | --- |
| `smoke_hooks.py` | 散落的 `TA_QT_*_SMOKE` 逻辑 | 收拢导出、Origin、差分等自动化冒烟钩子，生产主类仅保留一行 `smoke_hooks.attach(self)` | ~260 行 |
| `undo.py` | 撤销/重做快照栈方法 | 管理工作区状态深浅拷贝快照（共享不可变 `Dataset` 数组引用）、撤销/重做栈容量与菜单使能同步 | ~280 行 |
| `project_io.py` | L6665–7198 等项目读写段 | `.tas` 序列化与 Schema v1/v2 反序列化、源路径重定位、流水线重放编排、脏状态指纹计算、最近打开记录更新 | ~620 行 |
| `export_actions.py` | L4642–5180 等导出段 | 曲线/全矩阵 CSV 导出、`_operation_log_text` 日志生成、`ExportState` 组装、PNG/PDF/SVG 保存、剪贴板复制图片、PPTX 新建/追加 | ~600 行 |
| `origin_controller.py` | L6100–6587 Origin 调度段 | `originpro` 可用性预检、导出载荷准备、后台线程驱动 `origin_helper` 隔离子进程、超时解除忙状态与详情报错窗 | ~360 行 |
| `retained_ops.py` | L2506–2585, L3030–3218, L4161–4255 | 保留动力学/光谱增删改查、唯一标签去重、提取配方重放、图上阴影带区间平均实时预览控制器 | ~480 行 |
| `fit_controller.py` | L2586–3029 等拟合桥接段 | 单曲线与全局拟合候选冻结、主图拟合线匹配换算、`v1/v2` 记录校验与无损重建、峰位移追踪转动力学拟合桥接 | ~450 行 |
| `menus_shortcuts.py` | L242–561 及 `_retranslate` 菜单段 | 菜单栏构建、双语动态重译、全局快捷键注册表、画布键盘事件（方向键扫谱 / `Delete` / `Esc`）统一分派器 | ~480 行 |
| **`app.py`（瘦身收口后）** | 主窗口骨架与信号路由 | 四象限网格布局、十字线与坐标范围联动、状态栏与生命周期协调 | **~1,500 行** |

---

## 分阶段推进路线与验收清单

为兼顾“尽快让日常看谱顺手”与“不在 7,200 行单文件上继续堆砌技术债”，推荐将模块拆分作为**先导微切分**穿插进四个可独立交付、独立回滚的迭代阶段：

### 阶段零：先导解耦（为新功能腾出干净模块边界） — ✅ 已完成（2026-11-25）
- **交付内容**：从 `app.py` 先行无行为变更抽离 `smoke_hooks.py`（203 行）、`undo.py`（232 行）、`export_actions.py`（592 行）与 `project_io.py`（580 行），`ui_qt/app.py` 由 7,263 行缩减至 5,832 行（保留完整对外契约与薄委托方法；专题 10 前半部分）。
- **验证标准**：现有全套 `unittest`（31/31 通过，0 跳过）、`.tas` 打开保存重放、PNG/PPT 导出与 `TA_QT_EXPORT_SMOKE` / `TA_QT_ORIGIN_SMOKE=selftest` 离屏冒烟 100% 绿灯，行为零变化。

### 阶段一：高频交互快赢、导出修复、偏好记忆与加载提速（专题 1、2、4、5、8） — ✅ 已完成（2026-11-26）
- **交付内容**：
  1. ✅ **[已完成，2026-11-25]** 框选放大松手回弹（`> 4 px` 阈值与轴点击防残留）、`Esc` 分级复位 / 双击空白重置缩放（保持热图单击空白不跳十字线、双击导引线附近不移位，且复位单张曲线图不破坏手动热图缩放）、光标锚定滚轮缩放与 16 ms 热图节流重绘（专题 1）；
  2. ✅ **[已完成，2026-11-25]** 方向键 `←/→/↑/↓`（`+Shift`）逐点/5点扫谱（支持独立绑定动力学图与连发释放刷新）、精准脏状态指纹与关闭/切换三态防丢保护、`.tas` 拖放打开、`io/prefs.py` `TA_PREFS_FILE` 隔离与 `File → Open Recent` MRU 菜单、热键梳理（`Ctrl+Shift+O` / `Ctrl+Shift+S` / `Ctrl+Alt+S` / `Ctrl+Shift+Z` / 焦点感知 `Delete`，保留 `Ctrl+X` / `Ctrl+S` 与冻结 `i18n.py`）并抽离 `ui_qt/menus_shortcuts.py`（775 行）（专题 2 + 专题 10 增量解耦）；
  3. ✅ **[已完成，2026-11-25]** 色标单弹窗编辑 `dialogs/colorbar_range.py`（支持负数与科学计数法、无损往返精度、内嵌 `±Max` / `2%–98%` / `Auto` 快捷芯片与撤销）+ 色标专属右键菜单（`±Max` 零点对称、`±98%` 对称抗噪、`2%–98%` 抗噪、重置全范围、色图级联切换）（专题 4）；
  4. ✅ **[已完成，2026-11-26]** 主界面动力学导出（PNG/PDF/SVG/Copy/PPT）补画拟合叠加虚线、单曲线与全局拟合窗口补齐 300 DPI 高清组合图复制/保存（支持 4 套 Plot Style、DADS/背景谱 NaN 断线保留）及后台子进程隔离 Origin 导出（严禁 GUI 主进程加载 COM）、`io/prefs.py` 扩展严格白名单/防敏感键/原子写/多屏几何与目录记忆持久化、`strings.py` 中英文双语全面收口与 `preview.py` CJK 字体回退（保持冻结 `i18n.py` 零改动）（专题 5）；
  5. ✅ **[已完成，2026-11-25]** `parse_csv` 向量化提速 + `sources.py` SHA-256 缓存（专题 8；采用含 inode/birthtime 的 `os.stat` 键，`.tas` 重开校验强制 `use_cache=False`，`tests.test_data_io` 13 项单测与 `examples/background-subtraction.tas` CLI 冒烟通过）。
- **验证标准**：
  - 数值回归：逗号/制表符/引号单元格/UTF-8 BOM/尾部注释 CSV 的 `parse_csv` 输出与旧实现逐值严格相等；大矩阵基准耗时显著下降；文件修改后 SHA-256 缓存自动失效重算。
  - 离屏 Qt 回归：已补齐 `tests/test_stage1_interactions.py` 与 `tests/test_stage1_topic5.py`，全套 `unittest discover` **74/74 通过（0 失败，0 错误，0 跳过）**，`TA_QT_ORIGIN_SMOKE=selftest`（GUI 主进程 COM 模块为空）与 `TA_QT_EXPORT_SMOKE`（1625×1260 PNG）均退出码 0，冻结 `i18n.py` 保持 0 diff（本机真实 Origin COM 写入未实测）。

### 阶段二：图上区间平均、稳健背景扣除与同步分段 Lin-Log 时间轴（专题 3、6A、6B） — ✅ 已完成（2026-11-26）
- **交付内容**：
  1. ✅ **[已完成，2026-11-26]** 光谱/动力学图 `Avg` 阴影带拖拽实时跨图预览、热图双虚线导引、自适应浮动微控制条（单端保精度编辑、`Enter` 一键保留与 `Esc` 优先退出、`linear`/`log` 与 `nm`/`eV` 同步）并同步从 `app.py` 抽离 `ui_qt/retained_ops.py`（专题 3 + 专题 10 增量解耦，`app.py` 缩减 430+ 行）；
  2. ✅ **[已完成，2026-11-26]** 负延迟背景扣除支持 `time_window`（如 `t ≤ -0.5 ps` 与有界 `[t_min, t_max]`，零帧抛错绝不静默回退）与 `median` / `trimmed_3sigma`（MAD 抗毛刺 + $K < 5$ 自动回退中位数 + 非有限值过滤）、上下双联背景/残差诊断预览及跨网格批处理适配，同时保持旧配方 `examples/background-subtraction.tas` 与 `first_n`+`mean` 重放逐字节不变（专题 6A）；
  3. ✅ **[已完成，2026-11-26]** 热图与动力学图同步 **分段线性–对数轴（Lin-Log）**、轴上可拖拽/可双击分段标记（`LinLogAxisMarker` + `LinLogRangeDialog`）、`.tas` 保存恢复与 `export_figs.py` `FuncScale` 导出对齐（专题 6B）。
- **验证标准**：
  - 数值与兼容性：已补齐 `tests/test_background_robust.py`（13 项，验证旧配方 `examples/background-subtraction.tas` 重放逐字节一致、注入单帧毛刺与非有限值样本下 `median` 与 `trimmed_3sigma` 精度、跨网格批处理及 `ChirpDialog` 关闭后背景回调安全）与 `tests/test_stage2_topic6b_linlog.py`（覆盖 `Lin-Log` 正逆变换 C1 连续性、极端量级数值安全、刻度防拥挤与零点/微尺度格式化、`.tas` 持久化与默认阈值保留）。
  - 离屏 Qt 回归：已补齐 `tests/test_stage2_topic3_retained.py`（9 项，覆盖 `bl`/`tr` 阴影带拖拽防抖即时保留、0 点区间防护、1040 px 窗口不裁切、数据集切换与 `undo`/`redo` 状态同步）与 `tests/test_stage2_topic6b_linlog.py`（覆盖双图 `Lin-Log` 同步、抗抖动断点拖拽与越界捕获释放、`LinLogRangeDialog` 缩放保持、逐波长热图范围/点选与 Matplotlib `FuncScale` 当前视图导出）；冻结 `i18n.py` 保持 0 diff。

### 阶段三：分析内核全面进阶、`.tas` 存储瘦身与模块化收口（专题 7、9、10 收尾） — ✅ 已完成（2026-11-26）
- **交付内容**：
  1. ✅ **[已完成，2026-11-26]** 单曲线拟合新增 $\langle\tau\rangle_{\text{amp}}$ / $\langle\tau\rangle_{\text{int}}$ 及传递标准误、持久化 `comparison_id`、多曲线批量拟合（支持按各曲线自身区间或共享当前绝对区间）与一键复制/导出汇总对比表（专题 7.1）；
  2. ✅ **[已完成，2026-11-26]** 全局拟合新增拟合前 SVD 奇异值陡降图判阶预览（含数值秩与缺失点线性插值）、平行 DADS 到串联 EADS 精确代数变换与物种演化预览、双窗口图片导出与子进程 Origin 导出（专题 7.2）；
  3. ✅ **[已完成，2026-11-26]** 新增特征峰位/半高宽动态追踪 `core/peak_tracking.py`（支持非均匀网格三点抛物线插值、区间积分质心、离散极值、精修半高宽 `nm`/`meV`、负延迟 MAD $N\sigma$ 基线屏蔽与 JSON 序列化）及非模态窗口 `dialogs/peak_tracking.py`（热图波长框双向联动、峰位轨迹叠加、`Lin`/`Log`/`Lin-Log` 联立曲线、CSV/高清组合图/零 COM Origin 导出），并打通“峰位移曲线 → 单曲线多指数动力学拟合（默认启用常数背景、自定义物理量公式与 Y 轴标签、`.tas` 持久化）”闭环（专题 7.3）；
  4. ✅ **[已完成，2026-11-26]** `global_kinetics_fits` Schema v2 存储瘦身（节点切片引用 + 去重共享输入池兜底 + 紧凑单行向量序列化）与打开无损重建（专题 9）；
  5. ✅ **[已完成，2026-11-26]** 抽离 `fit_controller.py`（680 行）、`origin_controller.py`（534 行）、`pipeline_controller.py`（1,399 行）、`view_controller.py`（1,310 行）与 `plot_actions.py`（822 行），叠加先导抽离的 6 个控制器（共 11 个单向无环、无顶层 `PySide6` 导入控制器），将 `ui_qt/app.py` 由初始 **7,263 行** 收口至 **1,722 行** 轻量壳层（保留完整对外契约、薄委托与冻结 `i18n.py` 零改动）（专题 10 收口）。
- **验证标准**：
  - 数值与离屏 Qt 单测：✅ 已补齐 `tests/test_stage3_topic7_9.py`、`tests/test_peak_tracking.py` 与扩展 `tests/test_app_decoupling.py`（含全部 11 个控制器 DAG / 懒加载 Qt / 签名契约与 `<= 2,200` 行预算校验），验证多指数平均寿命与传递标准误、$S_1 \to S_2 \to S_3 \to \text{GS}$ 串联 `EADS` 恢复误差 `< 1%`、SVD 判阶、动态 Stokes 位移 `τ_shift` 拟合恢复（误差 `< 5%`）、非均匀质心无偏与精修 FWHM、Log 轴双路径一致与 `.tas` 往返；全量 `unittest discover -s tests -v` **151/151 通过（0 失败，0 错误，0 跳过）**；
  - 存储回归：✅ 在 $500 \times 300$ 合成矩阵上执行 `Compare 1–3` 全局拟合，实测 Schema v2 `.tas` 文件体积由 `53,271,931 B` 缩减至 `2,042,738 B`（`96.17%` 缩减率），且兼容打开旧版 v1、新版 v2 及缺失/修改源 CSV 场景；
  - 打包与本机边界核对：✅ 已执行 `packaging/build.py` 完成 Windows onedir 打包（`dist/TA_Data_Viewer/TA_Data_Viewer.exe`，整包 **209.00 MB**，PyInstaller 零缺失 `ta_analyzer.*` 模块，内含同步更新的中英文使用教程），实测离屏 EXE 启动、SciPy/Matplotlib/PySide6 加载、`TA_QT_ORIGIN_SMOKE=selftest`（退出码 `0`，`ok: true`，`helper: true`，`helper_exit: 0`，GUI 主进程 0 个 Origin/pywin32 COM DLL）与 `TA_QT_EXPORT_SMOKE`（退出码 `0`，`1625×1260` 有效 PNG）全绿；**本机真实 Origin COM 实写未在本轮实测**。
