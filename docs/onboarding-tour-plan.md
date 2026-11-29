# 首次启动分步聚光灯导览（一屏新手教程）实施计划

更新于 2026-11-29。状态为**已实施**，Windows 桌面手工验收与 onedir 打包实跑待执行。仓库位于 `D:\data\Code\ta-data-viewer`。 [总体顺序](../README.md) · [中文使用教程](user-guide.md) · [主菜单栏重构计划](menu-bar-redesign-plan.md)

为 TA Data Viewer 增加一套轻盈、直观、按科研工作流编排的**半透明阴影聚光灯导览（Step-by-Step Spotlight Tour）**：首次启动自动展开，逐区挖空高亮核心控件并配引导卡、进度条与可点击示例加载入口；关闭后不再打扰，后续可随时从右上角 `?` 快捷键速查卡顶部的「界面导览」按钮重新打开。

---

## 一、已确认的产品与交互决策（A1–A3）

1. **A1 · 呈现方式：分步聚光灯漫游（Step-by-Step Spotlight Tour）**
   - 在 `TAQtMainWindow` 之上叠放一层全窗口半透明暗色阴影遮罩（覆盖菜单栏、四象限卡片与底部状态栏）。
   - 每次仅对 **1 个当前步骤的目标区域** 使用 `QPainterPath.subtracted(...)` 挖出圆角亮窗口，绘制柔和发光描边、指向目标的引线以及 **1 张引导卡**。
   - 引导卡包含：`步骤 1 / 6` 徽章、6 枚可点击进度圆点（支持直跳任意步）、标题、2~3 行说明、关键子控件胶囊 chips、`上一步` / `下一步`（第 6 步变为 **`开始使用`**）、`跳过` 与右上角 `×`。
2. **A2 · 首次触发时机与二次重看闭环**
   - **首次启动自动弹出**：当用户偏好中 `onboarding_seen == False` 且满足自动弹出守卫条件（见第三节）时，主窗口在 `showEvent` 完成窗口居中与初始布局后通过 `QTimer.singleShot(80, ...)` 自动展开第 1 步；展示/关闭后即持久化 `onboarding_seen = true`，后续重启不再自动弹出。
   - **右上角 `?` 与 `F1`**：点击 `?`（`help_button`）、按 `F1` 或触发 `Settings → Shortcuts & Mouse Gestures (F1)` 始终直达快捷键速查卡（[quick_help.py](../src/ta_analyzer/ui_qt/dialogs/quick_help.py) `QuickHelpPopup`），与现有 `Step4OffscreenTests` 零冲突。
   - **速查卡内二次重看入口**：在 `QuickHelpPopup` 标题栏（`title_label` 右侧、`close_hint_label` 左侧）新增轻量芯片按钮 **`界面导览` / `Interface Tour`**（`objectName = "quick_help_tour_btn"`），点击后关闭速查卡并从第 1 步重新打开聚光灯导览。
3. **A3 · 空工作区「加载示例数据」快捷按钮**
   - 当 `app.data.dataset is None` 且能定位到 [synthetic-ta.csv](../examples/synthetic-ta.csv)（兼容源码仓库与 PyInstaller 打包目录）时，引导卡内提供 **`加载示例数据` / `Load Sample Data`** 按钮。
   - 点击后直接在背后调用 `app.load_paths([sample_path], show_errors=False)` 并执行 `app._mark_workspace_clean()`（不关闭导览、同步隐藏该按钮），让用户在第 2–6 步直接对照真实渲染出的 TA 热图、动力学与光谱曲线完成浏览。

---

## 二、6 步聚光灯漫游内容与动态锚定规范

```mermaid
flowchart LR
    S1["1. 右下 Controls<br/>导入数据与管理数据集<br/>(+ 可选加载示例数据)"] --> S2["2. 左上 HeatPanel<br/>二维热图、十字线与色标"]
    S2 --> S3["3. 右上 KineticsPanel<br/>动力学曲线、叠加与拟合"]
    S3 --> S4["4. 左下 SpectrumPanel<br/>瞬态光谱、Avg 与 Sync → Color"]
    S4 --> S5["5. 顶部 7 栏菜单 & 角标<br/>工作流菜单、? 与 中/EN"]
    S5 --> S6["6. 底部 StatusBar<br/>实时读数、悬停提示与随时重看"]
```

| 步序 | Step ID | 动态锚定控件 | 卡片首选方位 | 卡片中 / 英文标题 | 核心控件 chips 与引导要点 |
| :---: | :--- | :--- | :--- | :--- | :--- |
| **1** | `controls` | `app.controls_panel`（右下） | `"left"` | `1. 导入数据与管理数据集` / `1. Open Data & Manage Datasets` | chips：`+ Open file` · `拖放 .csv/.ufs/.tas` · `Chirp...` · `Difference...`<br/>说明：从这里打开或拖入数据，右键列表项可直接扣背景/Chirp/导出，`Ctrl` 多选可直入比例差谱；空工作区附 **`加载示例数据`** 按钮 |
| **2** | `heat` | `app.heat_panel`（左上） | `"right"` | `2. 二维热图、十字线与色标` / `2. 2D Heatmap, Crosshair & Colorbar` | chips：`拖动十字线` · `中键平移` · `框选 / 抓手 / Lin·Log` · `双击/右键色标`<br/>说明：拖动红虚线切换波长与延迟时间，中键拖动平移放大热图；右上切换缩放/时间轴，双击或右键色标快速设置对称或抗噪范围 |
| **3** | `tr` | `app.tr_panel`（右上） | `"left"` | `3. 动力学曲线、叠加与拟合` / `3. Kinetics Trace, Overlay & Fitting` | chips：`Auto ▾` · `Avg` · `λ:` · `+ Retain (Ctrl+X)` · `Norm | ▾` · `Fit`<br/>说明：查看当前波长衰减曲线；`λ:` 精确跳点、`+ Retain` 保留多条对比、`Norm` 一键归一化、点 **`Fit`** 进行 1–3 指数拟合 |
| **4** | `bl` | `app.bl_panel`（左下） | `"right"` | `4. 瞬态光谱与区间平均` / `4. Transient Spectrum & Range Avg` | chips：`Auto ▾` · `Avg` · `Sync → Color` · `t:` · `+ Retain (Ctrl+S)` · `Norm | ▾`<br/>说明：查看当前延迟瞬态光谱；点 **`Avg`** 在图上拖出区间预览均值、**`Sync → Color`** 将当前光谱纵轴同步为热图色标上下限 |
| **5** | `menubar` | `app.menuBar()`（顶部整栏，含 `menubar_corner_bar`） | `"bottom"` | `5. 顶部 7 栏菜单与右上角快捷区` / `5. 7-Menu Workflow Bar & Corner Tools` | chips：`File · Edit · View · Process · Analysis · Curves · Settings` · `? / 中·EN`<br/>说明：顶部按实验顺序分 7 栏（文件 · 编辑 · 视图 · 预处理 · 分析 · 曲线 · 设置），含批量应用、全局拟合、峰值追踪、Exporter / Origin；右上 `?` 查手势、`中/EN` 实时切换语言 |
| **6** | `statusbar` | `app.statusBar()`（底部整栏） | `"top"` | `6. 底部状态栏与随时重看导览` / `6. Live Status Bar & Reopening Tour` | chips：`λ / t / ΔA 读数` · `悬停手势提示` · `? → 界面导览`<br/>说明：左栏常驻当前点读数，右栏随鼠标悬停位置提示当前区域快捷手势；第 6 步提供直达 **`快捷键速查 (F1)`** 与主按钮 **`开始使用`** |

---

## 三、关键交互与工程防坑设计

1. **首次自动弹出守卫（`view_controller.should_auto_show_onboarding(app)`）**
   - 以下**任一条件为真**时，绝不自动弹出导览（仅允许用户显式点击 `? → 界面导览` 打开）：
     - `app._onboarding_seen` 为真；
     - `app._onboarding_auto_checked` 为真（防止窗口最小化/还原再次触发 `showEvent` 重复调度）；
     - 环境变量 `TA_QT_SKIP_ONBOARDING` 为真值；
     - 任意冒烟/自动关闭变量已设置（`TA_QT_AUTO_CLOSE_MS`、`TA_QT_EXPORT_SMOKE`、`TA_QT_ORIGIN_SMOKE`、`TA_QT_DIFFERENCE_SMOKE`）；
     - `QT_QPA_PLATFORM == "offscreen"` 且未显式设置 `TA_QT_FORCE_ONBOARDING=1`（确保既有全部离屏 UI 测试免受首次浮层干扰，同时专测可通过 `TA_QT_FORCE_ONBOARDING=1` 完整覆盖自动弹出流程）。
2. **零硬编码坐标与纯 Python 几何解耦（`onboarding_layout.py`）**
   - 参照 [legend_geometry.py](../src/ta_analyzer/ui_qt/panels/legend_geometry.py)，将布局算法独立到无顶层 `PySide6` 导入的纯 Python 模块：
     - 每次展示、切换步骤、主窗口 `resizeEvent`、工具条折叠单/双行或中英文切换后，通过 `widget.mapTo(app, QPoint(0, 0))` 实时读取真实锚点矩形；
     - `compute_step_layout(window_rect, anchor_rect, card_size, preferred_side=..., margin=12, gap=14)` 优先把引导卡放在 `preferred_side` 空闲一侧（若空间不足依次尝试其余三侧，最后严格夹紧到 `window_rect` 内并与聚光灯框保持最小安全距），并计算折线/直线引线端点，确保在 `1040×743` 最小窗口与 `1700×960+` 大屏下零截断、零覆盖目标区。
3. **独立图例浮窗防穿帮**
   - 动力学（`tr_panel.legend_window`）与光谱（`bl_panel.legend_window`）在保留曲线后可能创建独立 `Qt.Tool` 浮窗，层级会浮在主窗子控件之上。
   - 打开导览时在 `app._onboarding_hidden_legends` 记录当前可见的浮窗并调用 `.hide()`；导览关闭时还原可见性；若导览期间点击「加载示例数据」或触发重绘，需保持抑制并调用 `overlay.raise_()` 置顶。
4. **键盘与点击事件隔离**
   - 导览显示期间屏蔽向底层图布/列表穿透：
     - `→` / `↓` / `Enter` / `Space`：前进一步（第 6 步则结束并关闭）；
     - `←` / `↑`：退回上一步；
     - `Esc`：关闭导览（在 `OnboardingOverlay.keyPressEvent` 与 [menus_shortcuts.py](../src/ta_analyzer/ui_qt/menus_shortcuts.py) `handle_key_press` 顶部拦截并消费，绝不触发底层 `handle_escape` 重置缩放）；
     - `F1`：关闭导览并立即打开 `QuickHelpPopup`；
     - `Delete`：在导览开启期间拦截屏蔽，防止误删选中数据集或曲线。
   - 鼠标点击遮罩阴影空白区默认不误退出（需明确点击 `跳过` / `×` / `开始使用` 或按 `Esc`），同时遮罩阻断底层画布悬停/点选触发。
5. **与既有 `Step4ControllerQtFreeTests` 兼容**
   - 在 [view_controller.py](../src/ta_analyzer/ui_qt/view_controller.py) `toggle_quick_help` 中连接 `QuickHelpPopup.tour_requested` 时，必须先 `sig = getattr(popup, "tour_requested", None)` 再判 `sig is not None and callable(getattr(sig, "connect", None))`，确保 [test_main_ui_step4.py](../tests/test_main_ui_step4.py) 中的 `_FakePopup` 继续 100% 兼容。
6. **示例数据路径解析（`find_sample_csv_path()`）**
   - 依次探测以下候选位置（按 [copy_user_guides.py](../packaging/copy_user_guides.py) 复制目标一致）：
     1. 源码仓库根目录：`Path(__file__).resolve().parents[4] / "examples" / "synthetic-ta.csv"`
     2. PyInstaller onedir 目录：`Path(sys.executable).resolve().parent / "examples" / "synthetic-ta.csv"`
     3. `sys._MEIPASS / "examples" / "synthetic-ta.csv"`（若存在）
     4. 当前工作目录：`Path.cwd() / "examples" / "synthetic-ta.csv"`

---

## 四、模块改动清单与硬约束

| 操作 | 文件 | 核心改动内容 |
| :--- | :--- | :--- |
| `[MODIFY]` | [prefs.py](../src/ta_analyzer/io/prefs.py) | `ALLOWED_PREFS_KEYS`、`_DEFAULT_USER_PREFS`、`_sanitize_pref_value`、`sanitize_prefs` 新增 `"onboarding_seen": False` 布尔偏好校验；保持 `is_prefs_isolated()` 不变 |
| `[NEW]` | `src/ta_analyzer/ui_qt/dialogs/onboarding_layout.py` | 纯 Python 布局与元数据模块（**无顶层 `PySide6` 导入、无 `app` 导入**）：定义 `TOUR_STEPS`（6 步顺序、锚点名、标题/正文/chips `strings` 键、首选侧）、`find_sample_csv_path()`、`compute_step_layout(...)` |
| `[NEW]` | `src/ta_analyzer/ui_qt/dialogs/onboarding_overlay.py` | `OnboardingOverlay(QtWidgets.QWidget)`：全窗半透明阴影（从 `PALETTES` 派生主题色）、`QPainterPath` 单步圆角聚光灯挖空与发光描边、引线绘制、引导卡 UI（`onboarding_badge` / 进度点 / 标题 / 正文 / chips / `onboarding_sample_btn` / `onboarding_prev_btn` / `onboarding_next_btn` / `onboarding_skip_btn` / `onboarding_shortcuts_btn`）、`set_step`、`set_language`、`set_theme`、键盘处理 |
| `[MODIFY]` | [quick_help.py](../src/ta_analyzer/ui_qt/dialogs/quick_help.py) | 新增信号 `tour_requested = QtCore.Signal()`；在标题栏新增 `self.tour_button`（`objectName = "quick_help_tour_btn"`，点击 `hide_programmatic()` 后发射 `tour_requested`）；更新 `set_language`、`set_theme` 与 `_reposition` 的 `header_h` 计算 |
| `[MODIFY]` | [view_controller.py](../src/ta_analyzer/ui_qt/view_controller.py) | 新增 `should_auto_show_onboarding`、`maybe_schedule_onboarding`、`show_onboarding_overlay`、`hide_onboarding_overlay`、`is_onboarding_visible`、`sync_onboarding_overlay_geometry`、`load_onboarding_sample`；更新 `toggle_quick_help`（导览开着时关闭或 `F1` 切换、接入 `tour_requested`）、`set_theme`、`retranslate` 与图例浮窗临时抑制/恢复 |
| `[MODIFY]` | [app.py](../src/ta_analyzer/ui_qt/app.py) | `__init__` 初始化 `_onboarding_overlay = None`、`_onboarding_seen`、`_onboarding_auto_checked = False`、`_onboarding_hidden_legends = []`；`showEvent` 调 `_maybe_schedule_onboarding()`、`resizeEvent` 调 `_sync_onboarding_overlay_geometry()`、`closeEvent` 关闭并清理 `_onboarding_overlay`；添加薄委托（净增 ≤ 20 行，严守 `≤ 2200` 行预算） |
| `[MODIFY]` | [menus_shortcuts.py](../src/ta_analyzer/ui_qt/menus_shortcuts.py) | 在 `handle_key_press` 顶部优先处理 `is_onboarding_visible(app)`：`Esc` 调 `hide_onboarding_overlay`、`F1` 切到速查卡、方向键与 `Enter`/`Space` 转发步进或拦截、`Delete` 拦截防误删 |
| `[MODIFY]` | [strings.py](../src/ta_analyzer/ui_qt/strings.py) | `STRINGS["EN"]` 与 `STRINGS["ZH"]` 对称新增 `quick_help_tour_btn`、`quick_help_tour_tip`、导览控制按钮文案与 6 步标题/正文/chips 词条 |
| `[MODIFY]` | [main_onedir.spec](../packaging/main_onedir.spec) | 在 `hiddenimports` 补全 `ta_analyzer.ui_qt.dialogs.onboarding_layout`、`ta_analyzer.ui_qt.dialogs.onboarding_overlay`、`ta_analyzer.ui_qt.dialogs.quick_help`，避免打包后延迟 `import` 缺模块 |
| `[MODIFY]` | [user-guide.md](user-guide.md) & [user-guide.en.md](user-guide.en.md) | 同步补充首次启动自动分步导览及从 `?` 速查卡顶部 **界面导览 / Interface Tour** 随时重看的说明 |
| `[NEW]` | `tests/test_onboarding_overlay.py` | AST/契约、偏好持久化、多分辨率几何避让、无 Qt 控制器状态机与完整离屏 Qt 集成测试 |

> ⚠️ **必须严格遵守的兼容性与纪律**：
> 1. **严禁修改 [i18n.py](../src/ta_analyzer/ui_qt/i18n.py)**（v1 冻结字典）。
> 2. 保持 [app.py](../src/ta_analyzer/ui_qt/app.py) `≤ 2200` 行，Controller 模块（`view_controller.py`、`menus_shortcuts.py`、`onboarding_layout.py`）禁止顶层导入 `PySide6` 与导入 `app`。
> 3. 保持 `controls_panel.layout().count() == 4`、各面板既定 `objectName` 与现有 `Step4OffscreenTests` 全部行为兼容。
> 4. 按 `.agents/rules/codex-lessons.md` 保持工作区边界：不提交无关改动、不回滚既有未提交成果。

---

## 五、实施顺序与分级验收

| 步骤 | 执行内容 | 验收标准 |
| :---: | :--- | :--- |
| **1** | 更新 [prefs.py](../src/ta_analyzer/io/prefs.py) 与 [strings.py](../src/ta_analyzer/ui_qt/strings.py) | `onboarding_seen` 读写、非法值回退与隔离通过单测；`STRINGS["EN"]` 与 `STRINGS["ZH"]` 键 100% 对称且非空，`i18n.py` 无改动 |
| **2** | 新增 `onboarding_layout.py` 与 `onboarding_overlay.py`，改造 [quick_help.py](../src/ta_analyzer/ui_qt/dialogs/quick_help.py) | `onboarding_layout.py` 通过 AST 无 `PySide6`/`app` 导入与无未定义全局变量检查；`1040×743`、`1280×820`、`1700×960` 下 6 步几何无重叠且不出界 |
| **3** | 接线 [view_controller.py](../src/ta_analyzer/ui_qt/view_controller.py)、[app.py](../src/ta_analyzer/ui_qt/app.py)、[menus_shortcuts.py](../src/ta_analyzer/ui_qt/menus_shortcuts.py) 与 [main_onedir.spec](../packaging/main_onedir.spec) | `app.py <= 2200`、`test_app_decoupling` 通过；首次自动弹出守卫、持久化、速查卡重看入口、示例数据加载、图例浮窗抑制与 `Esc`/`F1`/方向键隔离全覆盖 |
| **4** | 编写 `tests/test_onboarding_overlay.py`，同步 [user-guide.md](user-guide.md) / [user-guide.en.md](user-guide.en.md) 与本计划状态 | 跑通定向回归套件；明确记录无 Qt 单测、离屏 Qt 用例（受限沙箱环境可能因宿主机 Qt DLL 限制而跳过，需给出本地 Windows 实跑命令）与手工桌面验收项 |

定向自动化验证命令：

```powershell
$env:PYTHONPATH='src'; $env:QT_QPA_PLATFORM='offscreen'; $env:TA_QT_NO_SPLASH='1'; .\.venv\Scripts\python.exe -m unittest -v tests.test_onboarding_overlay tests.test_main_ui_step4 tests.test_app_decoupling tests.test_menu_bar_redesign tests.test_stage1_interactions.PrefsMruTests
```

定向套件加跑 `tests.test_floating_legend` 后共 53 项全部通过。导览专测包含 8 项无 Qt 检查和 5 项离屏 Qt 检查。离屏用例使用合成样例及临时偏好文件，覆盖首次启动持久化、三种窗口尺寸的六步锚定、中英文切换、遮罩绘制、速查卡重看、键盘隔离及浮动图例抑制。图例在面板的浮窗布局入口抑制。菜单回归用例在断言期间保留 `QAction` 引用，以兼容项目锁定的 PySide6 6.10.3。

本机 Windows 桌面手工验收清单：
1. 备份并清除本机偏好 JSON 中的 `onboarding_seen`，双击 `.\run_main.bat` 启动：确认窗口出现后自动展开第 1 步聚光灯（右下控制面板高亮）；
2. 在第 1 步点击「加载示例数据」，确认背后成功加载 `synthetic-ta.csv` 且工作区不标 `*`，继续点「下一步」看第 2–6 步；
3. 在最小窗口（`1040×743`）与最大化窗口下分别切换 `Light / Dark` 主题与 `EN / ZH` 语言，确认阴影挖空、卡片位置与引线无裁切或错位；
4. 按 `Esc` 或点击 `开始使用` 关闭并重启，确认不再自动弹出；点击右上角 `?` 打开快捷键速查卡，再点击标题栏 **`界面导览`**，确认可随时重新进入第 1 步。

---

新对话接手时可直接发送以下指令：

> 请先阅读 `docs/onboarding-tour-plan.md` 与 `.agents/rules/codex-lessons.md`，严格按已确认计划实施首次启动 6 步聚光灯导览、速查卡「界面导览」入口、中英文教程同步与 `tests/test_onboarding_overlay.py` 定向验证。
