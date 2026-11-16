# TA Data Viewer

TA Data Viewer 是用于瞬态吸收光谱的 Windows 桌面应用。它读取 CSV 和 UFS 数据，显示热图、动力学曲线和光谱，支持保存 `.tas` 项目及批量执行处理配方。

[中文使用教程](docs/user-guide.md) · [English User Guide](docs/user-guide.en.md) · [合成 TA 样例](examples/synthetic-ta.csv)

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
.\.venv\Scripts\python.exe -B -I packaging\build.py "..\ta-data-viewer-dist"
```

省略最后一个参数时，产物写入 `dist\TA_Data_Viewer`。保留完整的 `TA_Data_Viewer` 目录，运行其中的 `TA_Data_Viewer.exe`。

## 许可证

原创代码采用 [MIT 许可证](LICENSE)。内置色图表保留了上游许可和署名。 [色图许可说明](LICENSES/README.md)
