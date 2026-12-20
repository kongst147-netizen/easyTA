# easyTA Agent 工作流集成计划（Bridge / CLI / MCP / Skill）

更新于 2026-12-19。状态：**已完成（里程碑 1 / 2 / 3 全部落地并通过验证）**。

本文档记录将 `easyTA` 融入 Agent 对话工作流与后续大批量 CLI 批处理的完整架构、用户已确认的交互约定、双位置导出规范与三阶段里程碑追踪。

---

## 一、已确认的用户约定

1. **分步预览审核（人在回路）**：每一步处理（扣除背景、Chirp 校正、偏振/差分分析）默认**先弹出对应的非模态预览对话框**（`apply=False, show_dialog=True`），预填参数并渲染诊断预览图，**不修改主数据集**；等用户确认后再应用落盘（`apply=True`），也允许用户在对话框里直接手调后点击 Apply，Agent 在下一步通过读取状态感知手调结果。
2. **双位置导出 + 源数据链接**：
   - 默认导出到**原始数据文件所在目录**（经 `ensure_not_source_file` 校验，严禁覆盖源文件）。
   - 同时在同目录下的 `processed/` 子目录**保留一份镜像副本**。
   - `processed/` 内的 `<stem>_workflow.tas` 按 `processed/` 目录重新计算 `sources[*].rel_path`（例如 `..\sample.csv`）并保留绝对路径 `path`，确保双击打开即可回溯到原始数据。
   - 两个目录的 `<stem>_workflow.md` 均包含指向原始数据的**相对路径 Markdown 链接**、**绝对路径 `file:///` 链接**、文件大小、修改时间与 SHA-256。
3. **无新第三方运行时依赖**：
   - 打包配置 `packaging/main_onedir.spec` 已显式排除 `PySide6.QtNetwork`，因此本地控制桥采用 Python 标准库 `http.server.ThreadingHTTPServer` + `threading` + Qt 主线程信号调度（`QueuedConnection`），不使用 `QtNetwork`。
   - MCP Server 采用纯 Python 标准库 JSON-RPC 2.0 over stdio，可直接打包进 `easyTA.exe`。
4. **兼容既有入口与冒烟测试**：
   - 完整保留 `py main.py --recipe <project.tas> ...` 与直接启动 GUI 的既有行为。
   - 当存在任意冒烟测试环境变量（`TA_QT_AUTO_CLOSE_MS`、`TA_QT_EXPORT_SMOKE`、`TA_QT_ORIGIN_SMOKE`、`TA_QT_DIFFERENCE_SMOKE`）或 `TA_BRIDGE=0` 时，不自动启动本地控制桥。

---

## 二、总体架构（三层设计）

```
外部 Agent（Antigravity / Claude Code / Cursor / Claude Desktop 等）
   ├── easyta-workflow Skill（SOP：分步停顿确认、手调状态同步、异常回退）
   ├── 交互模式 A：easyTA ctl CLI（适合有终端的 Agent、脚本回归与调试）
   ├── 交互模式 B：easyTA mcp Server（纯 stdlib stdio，支持回传预览 PNG ImageContent）
   └── 批量模式：easyTA batch CLI（无头不启 Qt，Auto Chirp / Ref Chirp + 质检汇总）
              │
              ├──► BridgeClient（发现 %LOCALAPPDATA%\easyTA\bridge.json / 自动拉起 GUI）
              ▼
   easyTA 正在运行的 GUI 进程内置 BridgeServer（127.0.0.1 随机端口 + Bearer Token）
              │（线程安全投递回 Qt 主线程）
              ▼
   现有 QtApp / dialogs / pipeline_controller / project_io / export_actions
              │
              └──► 共享无 Qt 核心：core/ops/ + core/auto_chirp.py + core/pipeline.py + core/workflow_export.py
```

---

## 三、分步人机审核流程

| 阶段 | 动作 | GUI 表现 | 返回诊断 | 停顿确认点 |
| --- | --- | --- | --- | --- |
| **0. 打开与体检** | `open` + `inspect` | 拉起/置顶主窗口，加载数据并展示三图 | 节点 ID、维度、波长/时间范围、负延迟点数、预零基线均值/噪声、疑似成对偏振文件 | 汇报数据概况与建议步骤，等用户确认开始 |
| **1. 扣除背景** | `bg`（先 `apply=False`） | 打开 `BackgroundDialog`，预填时间窗/统计方法并渲染背景+残差双图 | 选中帧数、3σ 异常点数、扣除前后基线均值与 RMS、参数字典 | **停下让用户确认**；同意后 `apply=True` 落盘 |
| **2. Chirp 校正** | `chirp`（先 `apply=False`） | 打开 `ChirpDialog`，运行 `auto_chirp.fit()` 并绘制拟合曲线与点位 | 质检状态（`good`/`review`）、模型、RMS (ps)、覆盖率、缺口、波段范围 | **停下让用户确认**；同意后 `apply=True`（可选批量套用） |
| **3. 偏振/差分（按需）** | `polarization`（先 `apply=False`） | 打开 `ScaledDifferenceDialog`，设置模式/输出/增益/标定区并刷新预览 | `scale_a`/`scale_b`、`t0_b_ps`、阈值、残差统计、NaN 比例、是否重采样 | **停下让用户确认**；同意后 `apply=True` |
| **4. 双位置导出** | `get_state` + `export` | 写入源目录与 `processed/` 子目录并轻提示 | 主目录与 `processed/` 文件清单、源数据链接校验与 SHA-256 | 完成交付 |

---

## 四、里程碑与进度追踪

### 里程碑 1：共享导出 + Local Control Bridge + `ctl` CLI + Skill
- [x] `src/ta_analyzer/core/workflow_export.py`（无 Qt 双位置导出、`workflow.md` 链接生成、无头 `.tas` 配方构造）
- [x] `src/ta_analyzer/ui_qt/project_io.py` 新增 `write_project_snapshot`（不覆盖 `app.project_path`）
- [x] 对话框轻量化编程接口：`BackgroundDialog.configure`、`ChirpDialog.configure_auto`、`ScaledDifferenceDialog.configure` / `apply_silent`
- [x] `src/ta_analyzer/bridge/`（`__init__.py`、`server.py`、`handlers.py`、`client.py`）与 `QtApp` 生命周期挂载（含 `HTTP_PROXY` 回环绕过与 `QT_QPA_PLATFORM=offscreen` 自动禁用）
- [x] `src/ta_analyzer/ctl.py` 与 `__main__.py` 路由（`ctl` / `--bridge`）
- [x] `.agents/skills/easyta-workflow/SKILL.md`
- [x] 单测与回归验证：`tests/test_workflow_export.py`、`tests/test_bridge_and_ctl.py` 及既有核心测试

### 里程碑 2：无头大批量 CLI（`batch` 子命令）
- [x] `src/ta_analyzer/batch_cli.py`（纯 `core/` 调用，零 `PySide6` 导入）
- [x] `batch run`：支持目录/通配/manifest 输入、背景扣除、`--chirp auto|ref`（支持 `--chirp-ref-offset`）、可选双通道偏振标定与计算、双位置导出、`batch_summary.json` / `batch_summary.csv`
- [x] `batch review-list`：筛选 `status in ("review", "failed")` 的文件供退回 GUI 人工复查
- [x] 单测验证：`tests/test_batch_cli.py`（含零 Qt 导入断言与 `.tas` 回放验证）

### 里程碑 3：零依赖薄 MCP Server + 打包清单 + 文档收尾
- [x] `src/ta_analyzer/mcp_server.py`（纯 stdlib JSON-RPC 2.0 over stdio，同时兼容换行分隔 JSON 与 `Content-Length` 帧格式）
- [x] 暴露 18 个高内聚工具：基础工作流与视图控制 13 个（`ta_open_data`、`ta_get_state`、`ta_inspect_dataset`、`ta_background`、`ta_crop`、`ta_chirp`、`ta_polarization`、`ta_set_view`、`ta_open_dialog`、`ta_workspace_action`、`ta_capture_view`、`ta_export_workflow`、`ta_batch_run`）+ 高级分析与外部导出 5 个（`ta_average_curve`、`ta_fit_kinetics`、`ta_fit_spin`、`ta_analyze_advanced`、`ta_export_external`）
- [x] 共享无 Qt 分析引擎封装：`src/ta_analyzer/core/analysis_runner.py`（区间平均、单曲线/全局动力学拟合、偏振衰减拟合、特征峰追踪、功率依赖、多激子 Auger）
- [x] 共享无 Qt 边缘噪声检测与裁剪算子：`src/ta_analyzer/core/ops/crop.py` + `CropDialog` + `batch run --crop-auto/--crop-wl`
- [x] `ctl` CLI 扩展：`view`、`crop`、`smooth`、`t0`、`dialog`、`avg`、`fit-kinetics`、`fit-global`、`fit-spin`、`peak-track`、`power`、`multiexciton`、`export-ppt`、`export-origin`
- [x] 更新 `packaging/main_onedir.spec` `hiddenimports`
- [x] 单测验证：`tests/test_mcp_server.py`（握手、工具列表、无头批处理与在线 Bridge 联调）

---

## 五、MCP 客户端配置示例（里程碑 3 完成后可用）

源码环境（Windows）：

```json
{
  "mcpServers": {
    "easyta": {
      "command": "D:/data/Code/ta-data-viewer/.venv/Scripts/python.exe",
      "args": ["-m", "ta_analyzer", "mcp"],
      "env": {
        "PYTHONPATH": "D:/data/Code/ta-data-viewer/src"
      }
    }
  }
}
```

打包版（`easyTA.exe`）：

```json
{
  "mcpServers": {
    "easyta": {
      "command": "C:/path/to/easyTA/easyTA.exe",
      "args": ["mcp"]
    }
  }
}
```

---

## 六、验证记录

### 已验证项（合成数据 + 离屏 Qt / 无头 CLI）

1. **里程碑 1 及既有核心回归**：
   ```powershell
   $env:PYTHONPATH="src;tests"; .\.venv\Scripts\python.exe -m unittest tests/test_workflow_export.py tests/test_bridge_and_ctl.py tests/test_app_decoupling.py tests/test_background_robust.py tests/test_auto_chirp.py tests/test_polarization.py -v
   ```
   结果：**53 tests in 57.074s — OK**。
   - 覆盖 Bearer Token 401 鉴权、`HTTP_PROXY` 回环绕过、`open` → `inspect` → `bg` 预览/应用 → `chirp` 预览/应用/批套用 → `polarization` 预览/应用 → `snapshot` PNG → 双位置导出（源目录 + `processed/`），`processed/*.tas` 经既有 `--recipe` CLI 全部 5 步 `exact` 回放通过。

2. **里程碑 2 与里程碑 3**：
   ```powershell
   $env:PYTHONPATH="src;tests"; .\.venv\Scripts\python.exe -m unittest tests/test_batch_cli.py tests/test_mcp_server.py -v
   ```
   结果：**6 tests in 14.865s — OK**。
   - 覆盖 `batch_cli` 零 `PySide6` 导入、`auto_chirp` 批处理 + `processed/s1_workflow.tas`（`[n1:exact, n2:exact]`）回放、`ref + --chirp-ref-offset`、双通道偏振 manifest、`review-list` 筛选。
   - 覆盖 MCP 握手、`tools/list`（10 个工具）、换行与 `Content-Length` 双向帧格式、无头 `ta_batch_run` 及在线 Bridge `ta_open_data` / `ta_background` / `ta_capture_view`（返回 PNG `image` 内容块）/ `ta_export_workflow`。

### 未验证项

- 尚未重打 PyInstaller `easyTA.exe` 打包验证（已补齐 `packaging/main_onedir.spec` 的 `hiddenimports`）。
- 尚未在真实实验数据与有界面桌面环境中完成端到端交互联调（本次自动化测试均基于合成数据与 `QT_QPA_PLATFORM=offscreen`）。
- 未触及本机 Origin COM 实写路径。
