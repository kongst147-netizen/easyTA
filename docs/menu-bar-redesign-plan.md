# 主菜单栏 7 栏重构短期计划

更新于 2026-11-29。状态为**已实施**（已完成 **7 栏顶层菜单架构**、中英文教程同步与契约 / 无 Qt 控制器定向测试；离屏 Qt 集成用例已合入 [tests/test_menu_bar_redesign.py](../tests/test_menu_bar_redesign.py)，待具备 PySide6 运行时的本机环境实跑验收）。仓库位于 `D:\data\Code\ta-data-viewer`。 [总体顺序](../README.md) · [中文使用教程](user-guide.md) · [AI 助手计划](ai-assistant-plan.md)

将当前随版本演进堆叠而成的 5 栏菜单（`文件 | 处理流水线 | 分析 | 保留曲线 | 设置`）重构为符合**通用桌面直觉 + 瞬态吸收（TA）科研工作流**的 **7 栏架构**：

> **`文件 (File)` · `编辑 (Edit)` · `视图 (View)` · `预处理 (Process)` · `分析 (Analysis)` · `曲线 (Curves)` · `设置 (Settings)`**（右上角保留 `?` 速查与 `中/EN` 语言切换按钮）

目标是让用户在 1 秒内按「**进出存取 → 编辑回退 → 坐标色标 → 矩阵校正与批处理 → 定量提取与拟合 → 多曲线叠加归一化 → 全局外观偏好**」直觉定位任意功能，同时补齐主程序已实现但此前仅藏在右键或面板按钮中的关键入口（如发送到 Origin、新建/清空项目、比例差谱 `A − B`、曲线归一化、热图色标预设、保存动力学/光谱矢量图）。

---

## 一、现状症结摘要

1. **`Analysis（分析）` 严重超载且顺序倒挂**：15 个条目混装了「外部多 CSV 运算、区间平均、动力学拟合、热图视图开关、Chirp 校正、基础预处理」4 类职责；每次实验最先做的 **背景扣除** 被压在第 13 行最底部，而极低频的多 CSV 求平均/求和霸占前 3 行。
2. **纯视图开关误入 `Analysis`**：`热图时间轴模式` 与 `热图时间轴刻度（Lin/Log/Lin-Log）` 插在 `Analysis` 中部，把 `Chirp 校正 (T0)…` 与 `手动 Chirp 拟合 (T0)…` 硬生生拆开。
3. **「项目 (`.tas`)」与「流水线 (`Pipeline`)」命名混淆，且缺少新建入口**：`File` 中英文写 `Open/Save Pipeline...`，中文写 `打开/保存项目 / 流水线…`，同时顶层又有一个 `处理流水线` 菜单；代码中已实现未保存防丢提醒的 `app.new_project()` 藏在 `visible=False` 的隐藏菜单 `menu_project` 中，界面无入口。
4. **`File（文件）` 导出碎片化且漏掉核心能力**：12 项含 6 条分割线，CSV 导出首尾割裂；**发送到 Origin** 与 **保存动力学/光谱图片 (PNG/PDF/SVG)** 仅在画布右键菜单中，主菜单完全找不到。
5. **通用 `编辑` / `视图` 缺位，局部菜单重复**：作用于全局工作区的 `撤销 / 重做` 藏在 `处理流水线` 里；`Settings` 底部重复出现了 `Retain` 里的 **清空保留的光谱 / 动力学**；右下角的 **比例差谱 `A − B`** 与工具栏的 **曲线归一化** 在主菜单无兜底入口。

---

## 二、7 栏菜单完整排布规范（已确认方案）

顶层可见顺序固定为：
`MENU_ORDER = ("file", "edit", "view", "process", "analysis", "curves", "settings")`（另保留 `visible=False` 的 `"project"` 隐藏菜单或动作别名，兼容程序化调用）。

### 1. `文件 (File)` — 数据加载、`.tas` 项目存取与统一导出
只负责「进」与「出」，将原 7 项散乱导出收敛为 **CSV / 图表与 PPT / Origin** 三个二级子菜单：

| 分组 | 中文文案 | 英文文案 | 快捷键 | 绑定方法 / 子菜单内容 | 启用条件 / 备注 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 数据导入 | 打开数据文件… (Ctrl+O) | `Open Data File... (Ctrl+O)` | `Ctrl+O` | `app.open_files` | 常亮（支持 `.csv` / `.ufs`） |
| *(分割线)* | — | — | — | — | — |
| 项目存取 | 新建 / 清空项目 | `New / Clear Project` | — | `app.new_project` | 常亮；复用已有未保存更改确认逻辑 |
| | 打开项目 (.tas)… (Ctrl+Shift+O) | `Open Project (.tas)... (Ctrl+Shift+O)` | `Ctrl+Shift+O` | `app.open_project` | 统一正名为项目 (.tas) |
| | 最近打开 ▸ | `Open Recent ▸` | — | `rebuild_recent_menu(app)` | 最近项目 + 最近数据文件 + 清空记录 |
| | 保存项目 (.tas) (Ctrl+Shift+S) | `Save Project (.tas) (Ctrl+Shift+S)` | `Ctrl+Shift+S` | `app.save_project` | 统一正名为保存项目 |
| | 项目另存为… (Ctrl+Alt+S) | `Save Project As... (Ctrl+Alt+S)` | `Ctrl+Alt+S` | `app.save_project_as` | — |
| *(分割线)* | — | — | — | — | — |
| 结果导出 | 导出数据为 CSV ▸ | `Export Data to CSV ▸` | — | ① 导出完整数据集矩阵… (`app.export_full_dataset`)<br/>② 导出当前光谱为 CSV… (`app.export_spectrum`)<br/>③ 导出当前动力学为 CSV… (`app.export_kinetics`) | `app.data.dataset is not None` 时可用 |
| | 导出图表与 PPT ▸ | `Export Figures & PPT ▸` | — | ① 保存热图图片… (`app.save_heatmap_image`)<br/>② 保存动力学图图片… (`_save_plot_image("kinetics", png_only=False)`)<br/>③ 保存光谱图图片… (`_save_plot_image("spectrum", png_only=False)`)<br/>`---`<br/>④ 导出三联图到新建 PPT… (`app.export_plots_to_new_ppt`)<br/>⑤ 追加三联图到已有 PPT… (`app.export_plots_to_existing_ppt`) | 支持 PNG / PDF / SVG 矢量图；有数据时可用 |
| | 发送到 Origin ▸ | `Send to Origin ▸` | — | ① 发送热图矩阵到 Origin (`_export_data_to_origin("heatmap")`)<br/>② 发送动力学曲线到 Origin (`_export_data_to_origin("kinetics")`)<br/>③ 发送光谱曲线到 Origin (`_export_data_to_origin("spectrum")`) | **重点提级**；有数据且非 `_origin_export_busy` 时可用 |
| *(分割线)* | — | — | — | — | — |
| 退出 | 退出 | `Exit` | — | `app.close` | 常亮 |

### 2. `编辑 (Edit)` — 撤销重做、剪贴板复制与工作区记录
承接所有桌面软件第 2 栏的标准肌肉记忆：

| 分组 | 中文文案 | 英文文案 | 快捷键 | 绑定方法 / 子菜单内容 | 启用条件 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 历史回退 | 撤销 (Ctrl+Z) | `Undo (Ctrl+Z)` | `Ctrl+Z` | `app.undo_workspace` | `bool(app._undo_stack)`（由 `_sync_undo_actions` 维护） |
| | 重做 (Ctrl+Y) | `Redo (Ctrl+Y)` | `Ctrl+Y`, `Ctrl+Shift+Z` | `app.redo_workspace` | `bool(app._redo_stack)` |
| *(分割线)* | — | — | — | — | — |
| 剪贴板 | 复制数据到剪贴板 (TSV) ▸ | `Copy Data to Clipboard (TSV) ▸` | — | ① 复制当前选点读数 (`app._copy_selection`)<br/>② 复制动力学可见曲线 (`app._copy_kinetics`)<br/>③ 复制光谱可见曲线 (`app._copy_spectrum`)<br/>④ 复制完整热图矩阵 (`app._copy_heatmap`) | `app.data.dataset is not None` |
| | 复制图表图片 ▸ | `Copy Plot Image ▸` | — | ① 复制热图图片 (`_copy_plot_image("heatmap")`)<br/>② 复制动力学图图片 (`_copy_plot_image("kinetics")`)<br/>③ 复制光谱图图片 (`_copy_plot_image("spectrum")`) | `app.data.dataset is not None` |
| *(分割线)* | — | — | — | — | — |
| 工作区 | 删除选中数据集 | `Delete Selected Dataset` | —（列表聚焦时支持 `Del`） | `app.delete_selected_dataset` | `len(app.data.files) > 0` |
| | 操作历史… | `Operation History...` | — | `app.show_pipeline_panel("history")` | 常亮 |

### 3. `视图 (View)` — 物理单位、坐标轴刻度、色标与缩放控制
汇总原散落在 `Settings`、`Analysis` 和色标右键中的所有纯显示控制：

| 分组 | 中文文案 | 英文文案 | 绑定方法 / 子菜单内容 | 状态同步 |
| :--- | :--- | :--- | :--- | :--- |
| 单位与坐标轴 | 信号单位 ▸ | `Signal Unit ▸` | 单选：`OD` / `mOD`（`_on_unit_action`） | `_sync_unit_actions` |
| | 波长单位 ▸ | `Wavelength Unit ▸` | 单选：`波长 (nm)` / `能量 (eV)`（`_on_wl_mode_action`） | `_sync_wl_actions` |
| | 时间轴刻度 ▸ | `Time Axis Scale ▸` | 单选：`对数（默认）` / `线性` / `分段线性–对数 (Lin-Log)`（`_on_heatmap_scale_action`） | `_sync_heatmap_actions`（热图与动力学联动） |
| | 热图时间轴模式 ▸ | `Heatmap Time Axis Mode ▸` | 单选：`共享时间轴（插值）` / `逐波长独立时间轴（不插值）`（`_on_heatmap_mode_action`） | `_sync_heatmap_actions`（逐波长项按 `_individual_times_available()` 启停） |
| *(分割线)* | — | — | — | — |
| 色标与图例 | 热图色标范围 ▸ | `Heatmap Colorbar Range ▸` | `aboutToShow` 实时填充：`±Max 对称`、`±98% 对称抗噪`、`2%–98% 自动抗噪`、`重置自动全范围`、`---`、`编辑色标范围…`、`中间色固定为 0`（勾选）、`---`、`切换色图 ▸` | 与 `view_controller.build_colorbar_menu` 同源 |
| | 显示图例浮窗 | `Show Legends` | 可勾选开关：`_on_legend_visibility_action` | `set_legends_visible` 同步勾选态 |
| *(分割线)* | — | — | — | — |
| 缩放复位 | 重置全部视图缩放 (Esc) | `Reset All Zoom (Esc)` | `app.reset_all_zoom`（依次复位 `tr`、`bl`、`heat` 缩放） | 任一面板 `can_reset_zoom` 为真时可用 |

### 4. `预处理 (Process)` — 按实验处理先后排列单文件校正、差谱与批处理
所有修改/生成派生数据集矩阵及批量套用配方的功能集中在第 4 栏，严格按 TA 标准预处理顺序自上而下排布：

| 分组 | 顺序与中文文案 | 英文文案 | 绑定方法 / 子菜单内容 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| 单数据集校正 | 1. 背景扣除… | `Background Correction...` | `app.open_background_dialog` | 置顶第 1 步（支持负延迟时间窗 / 前 N 条 / 3σ 抗毛刺） |
| | 2. Chirp 校正 (T0)… | `Chirp Correction (T0)...` | `app.open_chirp_dialog` | 自动半高 / 基线跳变检测拟合 |
| | 3. 手动 Chirp 拟合 (T0)… | `Manual Chirp Fit (T0)...` | `app.open_manual_fit_dialog` | 紧贴自动 Chirp 下方，不再被视图项隔开 |
| | 4. 时间零点校正… | `Time Zero Correction...` | `app.open_t0_dialog` | 固定常数 $t_0$ 平移 |
| | 5. 平滑数据（波长 / 时间）… | `Smooth Data (Wavelength / Time)...` | `app.open_smooth_dialog` | 相邻平均 / Savitzky-Golay / FFT |
| *(分割线)* | — | — | — | — |
| 数据集运算 | 比例差谱 (A − B)… | `Scaled Difference (A − B)...` | `app.open_scaled_difference` | **补齐菜单入口**；`len(app.data.files) >= 2` 时启用 |
| | 多文件合并运算 ▸ | `Combine Multiple CSVs ▸` | ① 多文件数据求平均… (`average_multiple_datasets`)<br/>② 多文件数据求和… (`sum_multiple_datasets`)<br/>③ 多文件数据相减（首文件 − 其余）… (`subtract_multiple_datasets`) | 收纳低频磁盘多 CSV 运算 |
| *(分割线)* | — | — | — | — |
| 批处理与流水线 | 批量应用 Chirp… | `Batch Apply Chirp...` | `app.show_pipeline_panel("chirp")` | 与单文件 Chirp 同栏闭环 |
| | 处理流水线 ▸ | `Pipeline Recipes ▸` | ① 将流水线应用到新文件… (`batch_apply_pipeline`)<br/>② 重建结果 (`replay_pipeline(keep_view=True)`)<br/>`---`<br/>③ 清空流水线 (`clear_pipeline`) | 保持简洁闭环 |

### 5. `分析 (Analysis)` — 纯粹的切片提取、动力学拟合与特征峰演化
剥离全部预处理与视图杂项后，精简为 **5 个高信噪比定量分析入口**（后续 [AI 助手侧栏](ai-assistant-plan.md) 接入时直接追加在本菜单底部分割线之后）：

| 分组 | 中文文案 | 英文文案 | 绑定方法 | 启用条件 |
| :--- | :--- | :--- | :--- | :--- |
| 区间平均切片 | 波长区间平均动力学… | `Average Wavelength Kinetics...` | `app.average_kinetics` | 有当前数据集时可用 |
| | 时间区间平均光谱… | `Average Time Spectrum...` | `app.average_spectrum` | 有当前数据集时可用 |
| *(分割线)* | — | — | — | — |
| 定量拟合与演化 | 动力学拟合… | `Kinetics Fit…` | `app.open_kinetics_fit_dialog` | 由 `_sync_kinetics_fit_actions` 动态控制 |
| | 全局拟合… | `Global Fit…` | `app.open_global_kinetics_fit_dialog` | 由 `_sync_global_kinetics_fit` 动态控制 |
| | 特征峰位移与展宽追踪… | `Peak & Shift Tracking…` | `app.open_peak_tracking_dialog` | 由 `_sync_peak_tracking_dialog` 动态控制 |

### 6. `曲线 (Curves)` — 保留曲线对比、归一化与叠加清理
升级原 `Retain` 菜单，补入高频配对使用的 **曲线归一化**，折叠冗余的单步隐藏/移除项，并彻底删除原 `Settings` 底部的重复清空项：

| 分组 | 中文文案 | 英文文案 | 快捷键 | 绑定方法 / 子菜单内容 |
| :--- | :--- | :--- | :--- | :--- |
| 保留叠加 | 保留当前动力学 (Ctrl+X) | `Retain Current Kinetics (Ctrl+X)` | `Ctrl+X` | `app.retain_kinetics`（维持现有左手盲按快捷键习惯） |
| | 保留当前光谱 (Ctrl+S) | `Retain Current Spectrum (Ctrl+S)` | `Ctrl+S` | `app.retain_spectrum` |
| *(分割线)* | — | — | — | — |
| 曲线归一化 | 动力学曲线归一化 ▸ | `Normalize Kinetics ▸` | — | `aboutToShow` 调用 `populate_normalization_menu(app, submenu, "tr")` |
| | 光谱曲线归一化 ▸ | `Normalize Spectra ▸` | — | `aboutToShow` 调用 `populate_normalization_menu(app, submenu, "bl")` |
| *(分割线)* | — | — | — | — |
| 显隐与清理 | 重新显示全部曲线 | `Show All Curves Again` | — | `app.show_all_curves` |
| | 移除或隐藏单条曲线 ▸ | `Remove / Hide Curve ▸` | — | ① 移除最后保留的动力学 (`remove_last_retained_kinetics`)<br/>② 移除最后保留的光谱 (`remove_last_retained_spectrum`)<br/>`---`<br/>③ 从图表中隐藏当前动力学 (`remove_current_kinetics`)<br/>④ 从图表中隐藏当前光谱 (`remove_current_spectrum`) |
| | 清空保留的动力学 | `Clear Retained Kinetics` | — | `app.clear_retained_kinetics` |
| | 清空保留的光谱 | `Clear Retained Spectra` | — | `app.clear_retained_spectra` |

### 7. `设置 (Settings)` — 全局持久化外观偏好与快捷键速查

| 分组 | 中文文案 | 英文文案 | 绑定方法 / 子菜单内容 |
| :--- | :--- | :--- | :--- |
| 外观与语言 | 绘图风格 ▸ | `Plot Style ▸` | 单选：`Original Modern` / `Nature Classic` / `Nature Bright` / `Nature Muted` |
| | 界面主题 ▸ | `Theme ▸` | 单选：`浅色 (Light)` / `深色 (Dark)` |
| | 语言 ▸ | `Language ▸` | 单选：`English` / `中文`（与右上角 `中/EN` 按钮双向同步） |
| *(分割线)* | — | — | — |
| 帮助速查 | 快捷键与手势速查 (F1) | `Shortcuts & Mouse Gestures (F1)` | 复用已有 `action_help_quick_ref`（`F1`），挂入菜单同时不再重复注册冲突 `QAction` 快捷键 |

---

## 三、模块改动清单与兼容防坑指南

| 文件 | 具体职责与改动要求 |
| :--- | :--- |
| [app.py](../src/ta_analyzer/ui_qt/app.py) | 1. 更新 `MENU_ORDER = ("file", "project", "edit", "view", "process", "analysis", "curves", "settings")`（或将隐藏的 `"project"` 保持 `visible=False`，确保 `menubar.actions()` 可见顺序严格为 7 栏：`file, edit, view, process, analysis, curves, settings`）。<br/>2. 更新 `MENU_TITLES`。<br/>3. 新增 `reset_all_zoom(self)` 委托方法（复用 [menus_shortcuts.py](../src/ta_analyzer/ui_qt/menus_shortcuts.py) `handle_escape` 末尾复位 `tr`、`bl`、`heat` 的逻辑）。 |
| [menus_shortcuts.py](../src/ta_analyzer/ui_qt/menus_shortcuts.py) | 1. 重构 `build_menu(app)` 构建上述 7 栏与二级子菜单。<br/>2. **关键契约兼容**：所有从旧菜单迁移过来的动作，**继续保留原 `objectName`**（如 `action_analysis_background_correction`、`action_pipeline_undo`、`action_settings_show_legend`、`action_retain_retain_kinetics` 等），并在 `app._actions` 中同时注册新语义键名（若需要）；在 `app._menus` 中为旧键 `"pipeline"` -> `menu_process`、`"retain"` -> `menu_curves` 保留兼容引用或按测试契约同步更新，确保 `view_controller.py`、`fit_controller.py`、`undo.py` 中的属性与字典查找零回归。<br/>3. 注意 `F1` 速查动作 `action_help_quick_ref` 放入 `menu_settings` 后，避免在 `app.addAction(...)` 与可见菜单中触发 `Ambiguous shortcut overload`（直接将该 `QAction` 加入 `menu_settings` 即可在主窗口全局响应 `WindowShortcut`）。<br/>4. 为 `File`、`Edit`、`View`、`Process`、`Curves` 安装轻量 `aboutToShow` 同步函数，动态刷新依赖数据集数量/状态的条目 `setEnabled(...)` 以及色标、归一化子菜单内容。<br/>5. 完整更新 `_RETRANSLATABLE_MENUS` 与 `_RETRANSLATABLE_ACTIONS`（注意对 `add_cascade` 创建的二级 `QMenu` 同步刷新 `submenu.setTitle(...)`）。 |
| [strings.py](../src/ta_analyzer/ui_qt/strings.py) | 在 `STRINGS["EN"]` 与 `STRINGS["ZH"]` 中对称新增 7 栏菜单标题、项目正名文案及新增子菜单词条。<br/>⚠️ **严禁修改 [i18n.py](../src/ta_analyzer/ui_qt/i18n.py)**（该文件由冻结的 v1 提取生成，受 `extract_i18n.py --check` 逐字节漂移校验保护）。 |
| [user-guide.md](user-guide.md) · [user-guide.en.md](user-guide.en.md) | 同步更新文档中的顶部菜单路径说明（如 `File → Save Project (.tas)`、`Process → Background Correction...`、`Process → Batch Apply Chirp...`、`View`、`Curves` 等）。 |
| `tests/` 下菜单与 UI 契约测试 | 先检索 `MENU_ORDER`、`menu_pipeline`、`menu_retain`、`menubar` 相关测试文件，将顶层菜单顺序断言更新为新 7 栏契约，并补充新子菜单、动态启停与中英文实时切换测试。 |

---

## 四、实施顺序与分级验收

遵循 `.agents/rules/codex-lessons.md` 的测试分级与小步提交纪律：

| 步骤 | 内容 | 验证标准 |
| :--- | :--- | :--- |
| 1 | 检索 `tests/` 中所有涉及 `MENU_ORDER`、`_menus`、`_actions` 的现有测试，明确受影响的断言清单 | 理清“保持旧 `action_*` 名自动兼容”与“需同步更新顶层菜单顺序断言”的测试边界 |
| 2 | 更新 [strings.py](../src/ta_analyzer/ui_qt/strings.py)、[app.py](../src/ta_analyzer/ui_qt/app.py) 与 [menus_shortcuts.py](../src/ta_analyzer/ui_qt/menus_shortcuts.py)，完成 7 栏菜单、动态子菜单与中英文切换 | 离屏 Qt 下校验：① 可见顶层菜单严格为 7 栏；② `STRINGS["EN"]` 与 `STRINGS["ZH"]` 键完全对称，`i18n.py` 无改动；③ `F1`、`Ctrl+O`、`Ctrl+Z/Y`、`Ctrl+X/S`、`Ctrl+Shift+O/S` 无快捷键歧义冲突 |
| 3 | 更新对应 UI 菜单单元测试并运行定向测试套件 | 运行相关测试模块全部通过；加载 `examples/synthetic-ta.csv` 验证空态 → 单文件 → 双文件下各菜单项（Origin、CSV、存图、差谱 `A−B`、归一化、色标预设、重置缩放、新建项目）启停与触发正常 |
| 4 | 同步更新 [user-guide.md](user-guide.md)、[user-guide.en.md](user-guide.en.md) 与本计划状态 | 核对中英文教程菜单名称与界面逐字一致，保持独立小步 Git 提交 |

新对话接手时可直接指令：
> “按 `docs/menu-bar-redesign-plan.md` 实施主菜单栏 7 栏重构并完成定向测试与文档同步。”
