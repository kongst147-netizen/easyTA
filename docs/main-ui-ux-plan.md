# 主界面控件自解释性与交互改善短期计划

更新于 2026-11-27。本文档基于已完成的 `v3.8+` 主干架构（四宫格卡片布局、模块化控制器拆分、区间平均阴影带与分段 `Lin-Log` 时间轴），针对主界面 **“部分图标语义抽象难懂、高频操作缺少显式入口、局部交互路径绕弯及隐藏手势零提示”** 等问题，制定可跨对话独立分步落地的短期优化方案。

> **工程纪律与执行约定**
> 1. **跨对话分步执行**：全文拆分为 **4 个职责正交的独立步骤（Step 1 – Step 4）**。每次新开对话建议只执行其中 1 个步骤，验证通过后独立提交 Git Commit，最后一步完成后同步补充中英文使用教程（[user-guide.md](user-guide.md) / [user-guide.en.md](user-guide.en.md)）。
> 2. **编码委派约定**：在新对话执行各步骤时，**具体代码编写统一调用 `hidrogen` 子代理完成**，主对话负责提供上下文契约、代码审查与运行定向自动化回归测试。
> 3. **向后兼容硬约束**：
>    - [ui_qt/i18n.py](../src/ta_analyzer/ui_qt/i18n.py) 为 v1 冻结生成物，**严禁修改**；所有新增/调整文案统一写入 [ui_qt/strings.py](../src/ta_analyzer/ui_qt/strings.py)，且必须保证 `STRINGS["EN"]` 与 `STRINGS["ZH"]` 键集合 100% 一致。
>    - [ui_qt/app.py](../src/ta_analyzer/ui_qt/app.py) 保持薄壳委派（总行数严格 `≤ 2200` 行，见 `tests/test_app_decoupling.py`）。
>    - 保持既有自动化测试与冒烟脚本依赖的 `objectName`、面板顶栏高度契约（`badge` 高度 `≤ 34px`）与 `controls_panel.layout().count() == 4` 不变。
>    - 小步改动按模块跑定向单测与离屏 Qt 回归（`QT_QPA_PLATFORM=offscreen`），不盲目跑全量打包 EXE。

---

## 分步路线总览

| 步骤 | 主题 | 核心改动模块 | 解决的核心痛点 | 状态 |
| --- | --- | --- | --- | --- |
| **Step 1** | 曲线面板顶栏重构与基础标识修正 | `panels/profile.py`、`panels/kinetics.py`、`panels/spectrum.py`、`view_controller.py`、`retained_ops.py`、`theme.py`、`strings.py` | 4 个轴箭头图标难分辨且占宽；叠线对比缺显式 `＋保留` 按钮；`Avg` 无字难发现；动力学波长框误标 `t:` / 光谱漏标 `t:`；`Cur` 与图例勾选状态分裂 | ✅ 已完成 |
| **Step 2** | 热图抓手图标重绘与中键拖拽平移 | `icons.py`、`panels/profile.py`、`panels/heat.py`、`strings.py` | 热图平移按钮画成十字四向箭头，与“拖十字线”语义撞车；放大后平移必须先去右上角切换按钮；**保持左键仅抓 ±6px 虚线防误触逻辑不变** | ✅ 已完成 |
| **Step 3** | 右下数据集列表右键菜单与双选直入差谱 | `panels/controls.py`、`plot_actions.py`、`pipeline_controller.py`、`app.py`、`strings.py` | 顶行保持精简不加按钮的前提下，列表缺少就地处理右键菜单；已用 `Ctrl` 选中 2 个文件点 `Difference...` 仍被迫二次弹窗重选 | ✅ 已完成 |
| **Step 4** | 状态栏动态情境提示与右上角 `?` 速查卡 | `app.py`、`menus_shortcuts.py`、`panels/*`、`dialogs/quick_help.py`（或浮层模块）、`theme.py`、`strings.py` | 方向键扫谱、滚轮分轴缩放、双击/右键色标、Lin-Log 游标、图例筛选/复制等高级手势隐藏较深，界面缺乏即时提示与速查入口 | ✅ 已完成 |

---

## Step 1：曲线面板顶栏重构与基础控件自解释修正

### 1.1 现状问题定位
1. **4 个纯线性箭头图标语义高度近似且占宽**：[profile.py](../src/ta_analyzer/ui_qt/panels/profile.py) 左上角 `range_group` 并排放置 `Y Cur`、`Y All`、`X Cur`、`X All` 四个 `30×26` 双向箭头按钮（共占约 `124px`），仅靠 `1.5px` 圆点或短横区分，不悬停看 Tooltip 无法分辨是单曲线跟踪还是全曲线适配，也挤压了右侧工具栏空间。
2. **最高频操作缺失按钮、`Avg` 无文字**：叠加比较不同波长动力学或不同延迟光谱是瞬态吸收第一高频动作，但顶栏没有 **`＋保留` (`+ Retain`)** 按钮（仅藏在右键菜单和 `Ctrl+X` / `Ctrl+S` 中）；`Avg`（区间平均）仅以无字图标附在框选按钮后，首次使用极易忽略。
3. **坐标输入框符号错误与失焦不一致**：
   - [kinetics.py](../src/ta_analyzer/ui_qt/panels/kinetics.py) 第 107 行在波长输入框前硬编码了 `QLabel("t:")`，导致界面显示为 **`t: [ 600.00 ] nm`**（物理量符号错误，应为 `λ:`）；
   - [spectrum.py](../src/ta_analyzer/ui_qt/panels/spectrum.py) 第 51 行时间输入框前没有前缀标签（仅 `[ 2.000 ] ps`，应补齐对称的 `t:`）；
   - 用户在输入框内改了数字但未按回车直接点击别处失焦时，框内停留在未生效的新数字上，与实际绘制曲线坐标不符。
4. **`Sync Scale` 方向感不明 & `Cur` 与图例显隐分裂**：
   - 左下光谱图的 `Sync Scale`（`同步色标`）实际是将“当前光谱 Y 轴上下限 → 推送给左上热图色标”，原按钮文案看不出同步方向；
   - [profile.py](../src/ta_analyzer/ui_qt/panels/profile.py) 中 `show_current` 同时受 `state.view.show_current_tr/bl`（`Cur` 复选框）与 `CURRENT_CURVE_KEY not in hidden`（图例复选框）相与控制，在独立图例窗取消勾选当前曲线后，工具栏 `Cur` 依然保持勾选，状态自相矛盾。

### 1.2 设计与实现细则

```mermaid
flowchart LR
    subgraph RangeChip["左侧胶囊组 <which>_range_group"]
        AutoBtn["自动 ▾ / Auto ▾<br/>(整合 Y Cur / Y All / X Cur / X All + 重置)"]
        Div["|"]
        BoxBtn["[▭] 框选图标"]
        AvgBtn["[◫ 均值 / Avg]"]
    end
    subgraph RightTools["右侧控制区（以 KineticsPanel 为例）"]
        Scale["Lin/Log/Lin-Log ▾"]
        Style["折线/线+点/散点 ▾"]
        Sel["λ: [ 600.00 ] nm"]
        Cur["☑ 当前"]
        Retain["＋保留 / + Retain"]
        Norm["归一化 | ▾"]
        Fit["拟合 / Fit"]
    end
    RangeChip --- RightTools
```

1. **收敛 4 个轴锁定图标为「`自动 ▾` / `Auto ▾`」下拉菜单按钮**
   - 在 `ProfilePanel._build_axis_buttons()` 中，于 `self._range_group_inner` 首部创建紧凑下拉按钮 `<which>_auto_range_btn`（`QToolButton` 或 `QPushButton`，高度 `26px`）：
     - 按钮文本随当前锁定状态直观显示短标签（例如默认 `auto_lock=True` 显示 `自动 ▾` / `Auto ▾`；开启 `Y All` 或 `X All` 时显示 `全曲线 ▾` / `All ▾`；滚轮或框选进入手动范围后显示非高亮态 `手动 ▾` / `Manual ▾` 或取消选中高亮）。
     - 点击弹出菜单（`objectName="<which>_auto_range_menu"`）：
       - 勾选组 1（Y 轴）：`Y 自适应当前曲线（自动跟踪）`（触发 `auto_y_current`） / `Y 适配全部保留曲线`（触发 `auto_y_all`）；
       - 勾选组 2（X 轴）：`X 适配当前数据集`（触发 `auto_x_current`） / `X 适配全部保留曲线`（触发 `auto_x_all`）；
       - 分隔线 + `重置默认缩放 (Esc)`（触发 `reset_zoom_requested`，仅当 `can_reset_profile_zoom` 为真时启用）。
   - **测试契约兼容保留（必须遵守）**：
     - 保留 `<which>_lock_btn`、`<which>_auto_btn`、`<which>_x_cur_btn`、`<which>_x_all_btn` 四个按钮实例作为 `self._range_group_inner` 的隐藏子控件（`btn.hide()`，不调用 `group_layout.addWidget`，仍存入 `self._tool_buttons` 并连接原有 4 个信号），确保 `tests/test_stage2_topic3_retained.py` 中 `win.findChild(QAbstractButton, "tr_auto_btn").click()` 与 `set_tool_state` 100% 原样工作。

2. **`均值 (Avg)` 图文显性化 + 新增 `＋保留 (+ Retain)` 按钮**
   - `<which>_avg_btn` 继续作为 `self._range_group_inner` 的子控件（保持 `avg_btn.parentWidget().parentWidget() is panel.range_group` 契约，见 `tests/test_stage2_topic3_retained.py:406`），保留 `_draw_avg` 图标并加上文字 `ui_text(lang, "profile_avg_btn")`（EN: `"Avg"`，ZH: `"均值"`），改为固定高度 `26px`、宽度按内容自适应（取消 `30px` 死宽截断）。
   - 在 `ProfilePanel` 新增信号 `retain_requested = QtCore.Signal()`，并在 `Cur` 复选框之后、`Norm | ▾` 之前构建紧凑按钮 `self.retain_button`（`objectName`: `"%s_retain_button" % self._which`，高度 `28px`，文案 EN: `"+ Retain"` / ZH: `"＋保留"`，Tooltip 附带 `Ctrl+X` / `Ctrl+S` 说明；无数据集时禁用，有数据集时启用），在 [app.py](../src/ta_analyzer/ui_qt/app.py) `_connect_panels` 中分别连接到 `self.retain_kinetics` 与 `self.retain_spectrum`。

3. **输入框前缀修正、失焦防呆与 `Sync Scale` / `Cur` 收口**
   - [kinetics.py](../src/ta_analyzer/ui_qt/panels/kinetics.py)：将 `"t:"` 标签改为 `self.sel_label = QtWidgets.QLabel("λ:", self.badge)`；[spectrum.py](../src/ta_analyzer/ui_qt/panels/spectrum.py)：在 `bl_sel_entry` 前新增 `self.sel_label = QtWidgets.QLabel("t:", self.badge)`。
   - 为 `tr_sel_entry` 与 `bl_sel_entry` 增加编辑态跟踪：
     - 按 `Enter` 或修改后失焦（`editingFinished`）：若文本可解析为有限浮点数且相对上次同步显示文本发生了变化，发射 `selection_entered`；若输入非法字符，失焦时自动回填当前真实坐标；
     - 在输入框聚焦时按 `Esc`：恢复当前真实坐标文本并将焦点交还绘图区（不误触发画布重置缩放）。
   - [spectrum.py](../src/ta_analyzer/ui_qt/panels/spectrum.py) 的 `bl_sync_scale_button`：文案更新为更具方向感的 `Sync → Color`（ZH: `同步至色标`），保留完整双语 Tooltip。
   - **双向打通 `Cur` 复选框与图例当前行勾选**：
     - 在 [view_controller.py](../src/ta_analyzer/ui_qt/view_controller.py) `on_show_tr_changed` / `on_show_bl_changed` 中同步维护 `CURRENT_CURVE_KEY` 在 `retained.tr_hidden` / `bl_hidden` 中的增删；
     - 在 [retained_ops.py](../src/ta_analyzer/ui_qt/retained_ops.py) `on_legend_hidden` 中，当 `str(label) == CURRENT_CURVE_KEY` 时同步更新 `app.view.show_current_tr` / `show_current_bl` 并刷新工具栏 `show_check` 勾选态。
   - **保持 `Norm | ▾` 既有行为不变**（点击左半边应用/重锚定，通过 `▾ → Clear Normalization` 清除，严格兼容 `tests/test_normalization.py:1065`）。

### 1.3 Step 1 分级验证清单
- 在 `1040×743` 最小窗口尺寸及 EN / ZH、浅色 / 深色主题下，断言 `tr_panel.badge` 与 `bl_panel.badge` 内所有可见子控件互不重叠、无文字截断，顶栏高度 `≤ 34px`。
- 运行定向测试：
  ```powershell
  $env:PYTHONPATH = 'src'; $env:QT_QPA_PLATFORM = 'offscreen'
  .\.venv\Scripts\python.exe -m unittest tests/test_normalization.py tests/test_stage2_topic3_retained.py tests/test_stage1_interactions.py tests/test_stage1_topic5.py -v
  ```

---

## Step 2：左上热图平移抓手图标重绘与中键拖拽平移

### 2.1 现状问题定位
1. **平移图标与十字线选点撞车**：[icons.py](../src/ta_analyzer/ui_qt/icons.py) 第 157–177 行中，`axis_range_icon("drag", ...)` 复用了竖向双向箭头 + 横向双向箭头，画出来是一个**十字四向箭头**，在自带十字虚线的热图右上角极易被误认为“移动十字线工具”而非“抓手平移画布（Pan）”。
2. **临时微调视野需来回点按钮**：用户用滚轮放大热图局部后想稍微平移一点视野，必须先移到右上角点开 `heat_drag_btn`，拖完再点一次或按 `Esc` 退回，缺少直觉的鼠标中键拖拽平移。
3. **防误触红线（用户明确确认保留）**：**严格保持热图左键点击空白区不移动十字线**（仅在距现有虚线 `HEAT_LINE_GRAB_PX = 6` 内抓取单轴/交点移动），不改变任何左键选点与双击空白重置缩放逻辑。

### 2.2 设计与实现细则
1. **重绘抓手（Hand / Pan）线性图标**
   - 在 [icons.py](../src/ta_analyzer/ui_qt/icons.py) 新增 `_draw_hand_pan(painter, size, color)`（使用 `QPainterPath` / 圆角线段绘制清晰的掌心+手指抓手轮廓，适配 `20×20` 图标画布与 Normal/On 双色状态），并在 `axis_range_icon` 中将 `kind == "drag"` 路由至 `_draw_hand_pan`。
2. **非侵入式鼠标中键拖拽平移（Middle-Button Pan）**
   - 在 [profile.py](../src/ta_analyzer/ui_qt/panels/profile.py) `PickPlotWidget` 中新增独立信号：
     - `pan_pressed = QtCore.Signal(object)`
     - `pan_dragged = QtCore.Signal(object)`
     - `pan_released = QtCore.Signal(object)`
     - 仅在 `event.button() == QtCore.Qt.MiddleButton`（及按住中键移动/释放）时触发并 `event.accept()`，与左键 `_pressed` / `_press_seq` 状态机完全隔离。
   - 在 [heat.py](../src/ta_analyzer/ui_qt/panels/heat.py) `HeatPanel` 连接上述信号：
     - `_on_mid_pan_pressed(scene_pos)`：当 `self._z is not None` 且 `self._scene_inside(scene_pos)` 时，记录 `self._mid_pan_start = scene_pos` 并切换光标为 `QtCore.Qt.ClosedHandCursor`；
     - `_on_mid_pan_dragged(scene_pos)`：复用 `_pan_to` 的边界夹紧平移算法（不改变缩放跨度，夹紧在 `self._data_limits` 内），触发 16ms 节流栅格刷新；
     - `_on_mid_pan_released(scene_pos)`：清除 `_mid_pan_start`，调用 `_update_cursor(scene_pos)` 恢复原光标，**不改动 `self._navigation_mode` 与 `heat_drag_btn` 的勾选状态**。
   - 更新 `heat_drag_tooltip` 双语文案，补充说明 *“亦可随时按住鼠标中键拖动平移”*。

### 2.3 Step 2 分级验证清单
- 新增单测/离屏 Qt 用例：验证 `_draw_hand_pan` 生成非空透明底 `QIcon`；验证热图放大后中键拖拽可精确平移 `viewRange` 且受 `_data_limits` 夹紧、松手不改变 `heat_drag_btn.isChecked()`、不改变 `(wl_idx, t_idx)`；验证热图左键空白单击仍不移动十字线。
- 运行定向测试：
  ```powershell
  $env:PYTHONPATH = 'src'; $env:QT_QPA_PLATFORM = 'offscreen'
  .\.venv\Scripts\python.exe -m unittest tests/test_stage1_interactions.py tests/test_stage2_topic6b_linlog.py -v
  ```

---

## Step 3：右下工作区面板右键菜单与双选直入差谱

### 3.1 现状问题定位
1. **数据集列表缺少右键就地操作**：为保持 `1040px` 下顶行清爽（固定保留 `＋ Open file`、`Chirp...`、计数、[`Difference...`]、删除图标，不新增顶行按钮），常用处理如 `背景扣除`、`平滑`、`查看操作历史`、`导出矩阵 CSV` 需要频繁去顶部菜单栏寻找；用户在 `file_list` 数据集行上右键没有任何响应。
2. **多选与 `Difference...` 脱节**：`file_list` 已支持 `Ctrl` / `Shift` 多选（计数显示 `2 / N`），但点击 `Difference...` 时 [plot_actions.py](../src/ta_analyzer/ui_qt/plot_actions.py) `open_scaled_difference` 完全忽略列表当前选中项，总是强制弹出 `DifferenceSelectDialog` 让用户从下拉框重选一遍 Data A 和 Data B。

### 3.2 设计与实现细则
1. **数据集列表（`file_list`）右键上下文菜单**
   - **布局契约保护**：保持 [controls.py](../src/ta_analyzer/ui_qt/panels/controls.py) 顶行按钮种类与 `controls_panel.layout().count() == 4` 严格不变。
   - 在 `ControlsPanel.__init__` 为 `self.file_list` 设置 `setContextMenuPolicy(QtCore.Qt.CustomContextMenu)`，新增信号 `context_menu_requested = QtCore.Signal(object, object, object)`（传递 `(global_pos, target_index, selected_indices)`）：
     - 若右键命中的行尚未选中，先将其设为当前选中行（切换为单选该行）；
     - 若右键命中的行已在当前多选集合内，保留整个多选集合不变；
     - 若列表为空或点击空白区，仅提供 `打开文件… (Ctrl+O)`。
   - 在控制器构建双语菜单 `dataset_list_menu`（中英文词条入 `strings.py`）：
     - **数据处理组**（将 `target_index` 设为当前数据集后执行）：
       - `背景扣除…`（`open_background_dialog`）
       - `Chirp 校正 (T0)…`（`open_chirp_dialog`）
       - `时间零点校正…`（`open_t0_dialog`）
       - `平滑数据…`（`open_smooth_dialog`）
     - **对比与派生组**：
       - `比例差谱 (A − B)…`（`len(app.data.files) >= 2` 时启用；若恰好选中 2 项则直接带入打开预览）
       - `展开中间结果` / `折叠中间结果`（仅当目标数据集属于折叠组 `controls_panel.group_head(target_index) is not None` 时显示）
     - **记录与管理组**：
       - `操作历史…`（`show_pipeline_panel("history")`）
       - `导出完整数据集为 CSV…`（`export_full_dataset`）
       - 分隔线 + `删除选中数据集`（复用 `delete_selected_dataset`，支持多选批量删除与 `Ctrl+Z` 撤销）

2. **双选直入差谱预览（`open_scaled_difference` 升级）**
   - 修改 [plot_actions.py](../src/ta_analyzer/ui_qt/plot_actions.py) 第 1447 行 `open_scaled_difference(app, datasets=None)`：
     - 当 `datasets is None` 且 `len(app.data.files) >= 2` 时，读取 `sel = app.controls_panel.selected_indices()`（或按可见行从上到下顺序排定的选中数据集下标，使上方那行自然作为 `Data A`、下方那行作为 `Data B`）：
       - 若 `len(sel) == 2` 且对应两个不同的数据集对象：直接调用 `difference_dialog.open_difference(app, ds_a, ds_b)`，免去 `DifferenceSelectDialog` 二次确认；
       - 若 `len(sel) != 2`：仍打开 `DifferenceSelectDialog(app, app, opened)`，且若 `len(sel) == 1`（或有当前激活数据集），将 `Data A` 下拉框默认预选为该数据集，`Data B` 默认预选为另一份数据集。
   - 更新 `ctrl_difference_tip` 双语提示，告知用户 *“可先在列表中按住 Ctrl 选中两个数据集直接对比”*。

### 3.3 Step 3 分级验证清单
- 验证空列表、单选、折叠组头右键、`Ctrl` 双选右键及 `Ctrl` 双选点 `Difference...` 按钮全部路径；确认 `TA_QT_DIFFERENCE_SMOKE` 冒烟路径与 `controls_panel.layout().count() == 4` 不受影响。
- 运行定向测试：
  ```powershell
  $env:PYTHONPATH = 'src'; $env:QT_QPA_PLATFORM = 'offscreen'
  .\.venv\Scripts\python.exe -m unittest tests/test_app_decoupling.py tests/test_stage1_interactions.py tests/test_stage1_topic5.py -v
  ```

---

## Step 4：状态栏动态情境悬停提示与右上角「`?`」快捷速查卡

### 4.1 现状问题定位
- 主界面已具备丰富的专业交互手势（方向键扫谱、`Shift/Ctrl + 滚轮` 单轴缩放、双击空白或 `Esc` 重置、双击坐标轴改范围、双击/右键色标设 `±Max` 对称与 `2%–98%` 抗噪、`Lin-Log` 轴上分界三角拖拽、图例单击筛选归一化作用域与双击复制曲线 TSV 等），但对未通读教程的用户属于“隐藏彩蛋”。
- 底部状态栏右栏 `status_right` 在打开文件后长期静态展示 `文件名 • 波点数 × 延迟数`，未利用悬停时机提供无打扰的情境引导；右上角菜单栏也缺少一页式交互速查卡。

### 4.2 设计与实现细则

#### 1. 状态栏双栏协同情境提示（不抢占左栏物理读数）
- **显示策略**：
  - 左栏 `status_label` 保持现有行为不变（实时展示 `λ / t / mOD` 十字线读数或操作后的临时 Toast），确保看谱时数值视线稳定不跳动；
  - 右栏 `status_right` 增加轻量状态 `app._hover_hint_text`（通过 `app.set_hover_hint(hint_key_or_text)` 更新）：当存在活动悬停提示且窗口有数据时，右栏显示简洁的单行操作提示；鼠标离开热区（收到空串 `""`）或切换语言/数据集时，立即恢复显示默认的 `{name} • {n_wl} × {n_t}` 摘要。
- **热区信号挂载与提示矩阵**（中英文配对写入 `strings.py`）：

| 所在面板 / 控件 | 触发条件 | 中文提示示例（英文对应同义精简文案） |
| --- | --- | --- |
| `HeatPanel` 十字虚线（`±6px`） | `_hover_zone` 非空 | `拖动虚线选波长/时间 · 方向键逐点扫谱 (+Shift ×5)` |
| `HeatPanel` 绘图空白区 | 视窗内且非虚线/非导航态 | `滚轮缩放 (Shift横 / Ctrl纵) · 中键平移 · 双击复位 · 右键全局拟合` |
| `HeatPanel` 色标区 | `_colorbar_hit` 为真 | `双击编辑上下限 · 右键一键 ±Max 对称 / 2%–98% 抗噪 / 切换色图` |
| 三图坐标轴带 | `axis_band_at` 返回 `"x"` / `"y"` | `双击精确设置此轴范围 · 滚轮单独缩放此轴` |
| `LinLogAxisMarker` 三角游标 | `marker.hit_test` 为真 | `拖动调整线性/对数分界 t_lin · 双击精确设置分界与时间窗` |
| `KineticsPanel` / `SpectrumPanel` 绘图区 | 普通态 / 区间平均态 | 普通态：`单击或拖动选点 · 滚轮缩放 · 双击复位 · 右键保留/归一化`<br/>平均态：`拖动阴影边界调整区间 · Enter 保留均值曲线 · Esc 退出` |
| `LegendWidget` 图例行 | 悬停图例条目 | `勾选显隐 · 单击高亮并限定归一化目标 · 双击复制曲线 · 右键更多` |
| `ControlsPanel` 数据集列表 | 悬停列表项 | `单击切换视图 · Ctrl选2项点差谱直连 · 右键扣背景/Chirp/导出` |

#### 2. 菜单栏右上角「`?`」快捷手势与热键速查浮层卡
- **入口布局**（[menus_shortcuts.py](../src/ta_analyzer/ui_qt/menus_shortcuts.py) 第 446–455 行）：
  - 新建透明容器 `corner_bar = QtWidgets.QWidget(menubar)`（水平布局，边距 `0`，间距 `4px`），依次放入：
    1. **`app.help_button`**（`QToolButton`，`objectName="help_button"`，文本 `"?"`，圆角胶囊芯片样式与 `lang_button` 同族，绑定快捷键 `F1`，Tooltip: `"Shortcuts & Mouse Gestures (F1) / 快捷键与交互速查 (F1)"`）；
    2. **`app.lang_button`**（保留原有 `objectName="lang_button"` 及全部属性不变）；
  - 调用 `menubar.setCornerWidget(corner_bar, QtCore.Qt.TopRightCorner)`。
- **速查浮层卡设计**（新增轻量模块 `src/ta_analyzer/ui_qt/dialogs/quick_help.py`）：
  - 采用无模态阻塞的弹出卡片 `QuickHelpPopup(QtWidgets.QFrame)`（窗口标志 `QtCore.Qt.Popup | QtCore.Qt.FramelessWindowHint`，锚定在 `help_button` 左下方弹出并自动防出屏，点击卡片外部或按 `Esc` / `F1` 即收起）。
  - 配色完全读取 `theme.PALETTES[app.theme_mode]`，随浅色/深色主题与 EN/ZH 实时重绘，分 4 个紧凑分组展示 `按键/手势 Badge` + `功能说明`：
    1. **选点与扫谱**：热图拖虚线、曲线点选、`←/→/↑/↓`（`+Shift ×5`）、`λ:`/`t:` 输入回车跳转；
    2. **缩放与色标**：滚轮锚定缩放（`Shift` 横 / `Ctrl` 纵 / 轴上单轴）、中键平移热图、双击空白/`Esc` 复位、双击轴改范围、双击/右键色标（`±Max`、`±98%`、`中间色=0`）；
    3. **曲线对比与拟合**：`＋保留`（`Ctrl+X` / `Ctrl+S`）、`均值 (Avg)` 拖阴影带、`归一化 | ▾`、图例单击筛选/双击复制/`Delete` 删除、`拟合` / 热图右键 `全局拟合`；
    4. **项目与批处理**：拖放 `.csv/.ufs/.tas`、`Ctrl+O` 打开、`Ctrl+Shift+S` 保存项目、`Ctrl+Z/Y` 撤销重做、右下列表 `Ctrl` 双选差谱与右键处理菜单。

### 4.3 Step 4 分级验证与文档收口清单
- 离屏 Qt 测试：
  - 验证悬停各热区时 `status_right.text()` 按预期切换为对应语言提示，触发 `pointer_left` 后精确还原为 `status_data`，且 `status_label.text()` 读数全程不受干扰；
  - 验证 `help_button` 存在、不破坏 `lang_button` 切换、`F1` 快捷键无冲突（通过 `test_shortcuts_uniqueness_and_override_behavior` 唯一性检查），`QuickHelpPopup` 在 EN/ZH 与 light/dark 下均可正常打开与关闭；
  - 验证 `STRINGS["EN"]` 与 `STRINGS["ZH"]` 键集合完全相等且无空串。
- 同步更新使用文档：[docs/user-guide.md](user-guide.md) 与 [docs/user-guide.en.md](user-guide.en.md) 中关于顶栏 `自动 ▾`、`＋保留`、热图中键平移、右下列表右键菜单及右上角 `?` 速查卡的说明。
- 运行回归测试：
  ```powershell
  $env:PYTHONPATH = 'src'; $env:QT_QPA_PLATFORM = 'offscreen'
  .\.venv\Scripts\python.exe -m unittest tests/test_stage1_interactions.py tests/test_stage1_topic5.py tests/test_app_decoupling.py -v
  ```

---

## 新对话接续提示词模板

每次开启新对话执行某一步时，可直接复制对应指令：

```text
请阅读 docs/main-ui-ux-plan.md，执行其中的【Step X】（只做这一步，完成后更新文档中该步的状态标记）。
注意：请调用 hidrogen 子代理编写代码，不要自己直接写业务代码；完成后在本地运行该步骤对应的定向单测与离屏 Qt 回归测试，确认通过后按小步纪律汇报改动与测试结果。
```
