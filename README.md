# easyTA

easyTA 是用于瞬态吸收光谱的 Windows 桌面应用。它读取 CSV 和 UFS 数据，显示热图、动力学曲线和光谱，支持保存 `.tas` 项目及批量执行处理配方。

[中文使用教程](docs/user-guide.md) · [English User Guide](docs/user-guide.en.md) · [合成 TA 样例](examples/synthetic-ta.csv)

[下载 Windows x64 版](https://github.com/kongst147-netizen/easyTA/releases/latest)。解压完整 ZIP 后，双击 `easyTA.exe`。

## 短期计划

1. [动力学拟合](docs/kinetics-fitting-plan.md)（首版已实现）。支持单曲线 1–3 指数、自动多初值、可选 IRF 卷积、残差与参数诊断，以及结果叠加、导出和项目保存。操作步骤见[中文使用教程](docs/user-guide.md)。
2. [全局动力学拟合](docs/user-guide.md#全局拟合)。对同一份 TA 数据的多个波长联合拟合共享寿命，检查衰减关联差谱（DADS）和二维残差。结果可随项目保存。
3. [主菜单栏 7 栏重构](docs/menu-bar-redesign-plan.md)（已实现）。按「文件 · 编辑 · 视图 · 预处理 · 分析 · 曲线 · 设置」重排顶层菜单，理顺预处理先后顺序，收敛导出子菜单并提级 Origin、差谱、归一化与色标入口。
4. [AI助手接入](docs/ai-assistant-plan.md)（后续计划）。通过 DeepSeek 侧栏分析拟合结果、曲线、区间平均、chirp、差分、质量摘要、批处理汇总及热图选区，包含提示词与上下文、验收标准和本机 API Key 配置方式。

新对话可从[主菜单栏重构计划](docs/menu-bar-redesign-plan.md)或[动力学拟合开发交接](docs/kinetics-fitting-handoff.md)接续。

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

## 构建 Windows 包

安装上述依赖后，在仓库根目录运行以下命令。示例将 Windows 包写入仓库旁的独立输出目录。

```powershell
.\.venv\Scripts\python.exe -B -I packaging\build.py "..\easyTA-dist"
```

省略最后一个参数时，产物写入 `dist\easyTA`。保留完整的 `easyTA` 目录，运行其中的 `easyTA.exe`。

## 许可证

原创代码采用 [MIT 许可证](LICENSE)。内置色图表保留了上游许可和署名。 [色图许可说明](LICENSES/README.md)
