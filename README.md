# easyTA

easyTA 是用于瞬态吸收光谱的 Windows 桌面应用。它读取 CSV 和 UFS 数据，显示热图、动力学曲线和光谱，支持保存 `.tas` 项目及批量执行处理配方。

[中文使用教程](docs/user-guide.md) · [English User Guide](docs/user-guide.en.md) · [合成 TA 样例](examples/synthetic-ta.csv) · [文档索引](docs/README.md)

[下载 Windows x64 版](https://github.com/kongst147-netizen/easyTA/releases/latest)。解压完整 ZIP 后，双击 `easyTA.exe`。

## 按任务查找功能

以下入口对应当前源码。已发布的 Windows 包可能尚未包含最近增加的分析窗口。

| 任务 | 操作入口 |
| --- | --- |
| [校正背景与 chirp](docs/user-guide.md#背景扣减和-chirp-校正) | 选中数据集，打开 **预处理** |
| [比较多个样品](docs/user-guide.md#比较多个样品) | 多选数据集，右键叠加曲线或并排比较热图 |
| [计算差谱、偏振度 P 或各向异性 r](docs/user-guide.md#差分与偏振分析) | 选中两个通道，打开 **预处理 → 差分与偏振分析** |
| [对齐双通道并拟合偏振衰减](docs/user-guide.md#双通道对齐与偏振衰减) | 在差分窗口点 **T₀ / 噪声 / 拟合** |
| [估算吸收截面和平均激子数](docs/user-guide.md#功率依赖分析) | **分析 → 功率依赖分析**，选波段和延迟，设置光束参数 |
| [拟合多激子寿命](docs/user-guide.md#多激子动力学与-auger-寿命) | 在功率窗口点 **多激子 / Auger**，选择差减、共享寿命或级联模型 |
| [拟合单条动力学](docs/user-guide.md#拟合动力学)或[多波长共享寿命](docs/user-guide.md#全局拟合) | 打开 **分析**，选择动力学拟合或全局拟合 |
| [复制数值到 Excel 或 Origin](docs/user-guide.md#复制分析数据到-excel-或-origin) | 主窗口用 **编辑 → 复制数据到剪贴板**，分析窗口用 **复制数据** |

第一次使用可先跟随[合成样例教程](docs/user-guide.md#第一次使用)。保存 `.tas` 项目后请保留原始 CSV 或 UFS 文件，重新打开项目时需要读取源数据。

## 从源码运行

在 Windows 64 位上安装 Python 3.12，然后从仓库根目录运行以下命令。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.\run_main.bat
```

启动后按 `Ctrl+O` 打开 `examples\synthetic-ta.csv`，或导入自己的 CSV、UFS 数据。Origin 导出功能需要本机安装已授权的 Origin。

## 命令行批处理

用合成样例运行背景扣减。配方将最早的三条光谱平均为背景，输出 `outputs\demo\synthetic-ta_bgsub.csv`。

```powershell
.\run_main.bat --recipe examples\background-subtraction.tas --files examples\synthetic-ta.csv --out outputs\demo
```

用 `run_main.bat --help` 查看可用参数。

## AI Agent 接入（CLI 与 MCP）

仓库根目录已提供 [AGENTS.md](AGENTS.md)，支持项目级指令的 Agent（Antigravity、Claude Code、Cursor、Codex 等）打开仓库后会自动识别 `easyTA` 的命令行入口与“先预览、确认后再应用”的流程约定。完整说明见 [Agent 工作流说明](docs/agent-workflow-plan.md)。

### 方式一：终端类 Agent（开箱即用）

无需配置 MCP，直接通过命令行入口调用（打包版将 `.\.venv\Scripts\python.exe main.py` 替换为 `easyTA.exe`）：

- 交互控制正在运行的 GUI：`.\.venv\Scripts\python.exe main.py ctl --help`
- 无头大批量处理（不启界面，异常自动保存 `*_checkpoint.tas`）：`.\.venv\Scripts\python.exe main.py batch --help`

可以直接复制给 Agent 的示例指令：

- **交互分步处理**：`帮我用 easyTA 处理 D:\data\sample.csv：先打开界面并体检数据，再按扣背景 → Chirp 校正 →（按需）偏振分析处理，每一步先弹预览让我确认后再应用，最后导出工作流。`
- **批量无头处理与复查**：`用 easyTA 批量处理 D:\data\raw_dir 下的所有数据（扣背景 + 自动 Chirp），跑完列出需要复查或失败的文件及 checkpoint 路径。`
- **中途手调接管或拟合导出**：`我已经在 easyTA 窗口里手动调完并应用了 Chirp，请读取当前状态，对 500–520 nm 平均动力学做双指数拟合，并导出成 PPT。`

### 方式二：MCP 客户端接入

在支持 MCP 的客户端配置中加入以下条目（将占位路径替换为本机实际路径），即可暴露 15 个 `ta_*` 工具：

源码环境：

```json
{
  "mcpServers": {
    "easyta": {
      "command": "<你的仓库路径>/.venv/Scripts/python.exe",
      "args": ["-m", "ta_analyzer", "mcp"],
      "env": {
        "PYTHONPATH": "<你的仓库路径>/src"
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
      "command": "<你的 easyTA 目录>/easyTA.exe",
      "args": ["mcp"]
    }
  }
}
```

## 构建 Windows 包

安装上述依赖后，在仓库根目录运行以下命令。示例将 Windows 包写入仓库旁的独立输出目录。

```powershell
.\.venv\Scripts\python.exe -B -I packaging\build.py "..\easyTA-dist"
```

省略最后一个参数时，产物写入 `dist\easyTA`。保留完整的 `easyTA` 目录，运行其中的 `easyTA.exe`。

## 许可证

原创代码采用 [MIT 许可证](LICENSE)。内置色图表保留了上游许可和署名。 [色图许可说明](LICENSES/README.md)
