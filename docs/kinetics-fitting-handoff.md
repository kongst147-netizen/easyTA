# TA Data Viewer 动力学拟合与 AI 助手交接

更新于 2026-11-18。仓库位于 `D:\data\Code\ta-data-viewer`，当前分支为 `main`。动力学拟合已实现并打包，DeepSeek 助手处于计划阶段。现有实现和计划文档都在当前工作区，包含未提交修改和新增文件。新对话在同一目录接续，先用 `git status --short` 核对状态。 [总体顺序](../README.md) · [AI 助手计划](ai-assistant-plan.md)

## 当前拟合版本

- 从动力学图的 **Fit** 或图例的 **Fit This Curve…** 进入。支持当前、保留和波长区间平均曲线。拟合输入按右上动力学图实际绑定的数据集冻结，保留各自的时间轴、common 或 individual chirp 模式、单位、归一化比例和处理来源。
- **Parameters** 包含模型、可选常数背景、高斯 IRF 和公式。单击初值及上下限可编辑，**Fixed** 控制参数是否参与优化。t₀ 默认固定并跟随拟合范围左端，手动值清空后恢复跟随。自由 t₀ 需要开启 IRF，或在纯指数尾部固定至少一个非零振幅。
- **Fit** 和 **Compare 1–3** 在后台运行，支持停止，开始后隐藏参数预览。拟合后公式代入实际数值。多指数的振幅全正或全负时显示振幅占比。结果区显示拟合曲线、残差及诊断。左下列表可切换结果，用主界面样式的垃圾桶删除选中拟合，支持工作区撤销和重做。
- 拟合完成后自动加入当前项目，由 **File → Save Pipeline...** 一并写入 `.tas`。窗口提供主图叠加和逐点 CSV 导出。导出数据包括时间、观测、预测、各分量、残差及参与拟合标志。 [当前界面操作](user-guide.md)

数值内核用变量投影和确定性多初值拟合。内层求振幅与背景，外层用有界最小二乘搜索自由的寿命、t₀ 和 FWHM。高斯 IRF 使用解析卷积，普通曲线默认按采样点等权，**Log time** 控制显示。诊断包括局部标准误、参数相关性、边界、残差结构及不同初值的稳定性。 [数值内核](../src/ta_analyzer/core/kinetics.py)

## 可复用的代码和数据

| 位置 | 接续时的用途 |
| --- | --- |
| [拟合窗口](../src/ta_analyzer/ui_qt/dialogs/kinetics_fit.py) 的 `_completed` 和 `set_records` | 生成、列出和切换拟合记录，适合在曲线拟合列表接入 **发送给 AI…** |
| [主窗口](../src/ta_analyzer/ui_qt/app.py) 的 `_kinetics_fit_candidates` 和 [曲线切片](../src/ta_analyzer/ui_qt/pipeline.py) 的 `curve_slice` | 复用当前动力学图的取数口径。右上图绑定的数据集可以与左侧当前文件不同 |
| [项目状态](../src/ta_analyzer/ui_qt/state.py) 和 [主窗口](../src/ta_analyzer/ui_qt/app.py) 的 `_add_kinetics_fits`、`_read_kinetics_fit_records`、`_project_payload` | 查看分析记录如何进入项目，以及如何保存、删除和恢复 |

`.tas` 顶层 `kinetics_fits` 的每条记录含 `version`、`id`、`source`、`input`、`settings` 和 `result`。输入时间、观测、预测、残差和有效点掩码按原采样顺序对齐。结果含参数、标准误、AIC、BIC、RMSE、收敛状态和诊断。助手附件可以从这份记录生成，即使切换当前文件，也能追溯实际拟合输入。旧项目缺少该字段时按空列表载入。 [记录与项目读取](../src/ta_analyzer/ui_qt/app.py)

## AI 助手首版建议

原计划将多种结果入口列在首批。建议下一轮先交付拟合结果解读，沿用原生 Qt 侧栏、后台流式请求和发送前预览。拟合由用户在本地触发，助手引用已保存的数值、解释诊断并给出复查建议。 [AI 助手原计划](ai-assistant-plan.md)

1. 在曲线拟合列表加 **发送给 AI…**。支持单条拟合和同一次 **Compare 1–3**。附件从选中记录取源文件与曲线、单位、范围、排除项、t₀、IRF、拟合参数、标准误、AIC/BIC 和残差诊断。使用完整有效点在本地计算残差统计，曲线预览可抽样并注明原始点数和发送点数。
2. 给新结果增加可选的比较批次标识。目前每个模型结果会写入项目，同批关系保存在拟合窗口的 `_comparisons` 内存映射里。持久化后，重开项目也能选择同一批结果。跨批比较时先核对实际输入与掩码、权重和噪声假设，以及 IRF 和背景设置，再解读 AIC/BIC。旧记录继续按单条结果读取。 [现有比较分组](../src/ta_analyzer/ui_qt/dialogs/kinetics_fit.py)
3. 用已知寿命的合成双指数数据和模拟回复打通侧栏。用同一批 **Compare 1–3** 验收「双指数够不够」，逐项核对回答引用的候选模型、分数、残差和寿命稳定性。再检查保存重开后能否选回同批结果，以及换窗口后是否提示样本不同。
4. 打通后用合成样例做真实 API 联调，再接当前曲线、处理前后、Chirp、区间平均和差分。用户已确认由自己在本机设置 `DEEPSEEK_API_KEY`。测试和配置方法见原计划。 [本机 Key 配置](ai-assistant-plan.md#key-配置和测试时机)

## 验证与交付

- 6 项数值测试已通过，覆盖 1–3 指数、边界与固定参数、高斯 IRF、权重和自由 t₀。源码版的离屏 Qt 验证覆盖模型公式、预览隐藏、浅色与深色、比较、主图叠加、删除及撤销重做、CSV 导出和 `.tas` 保存重开。 [数值测试](../tests/test_kinetics.py)
- 最新发行位于 `outputs\kinetics-layout-release`。ZIP 共 1083 个文件，85,345,289 字节，已校验 CRC、核对包内模块与源码，并验证 Windows EXE 离屏启动及退出。 [Windows ZIP](../outputs/kinetics-layout-release/TA_Data_Viewer.zip)
- 用仓库的合成样例验收后续附件时，可沿用 550 nm 的背景扣减基线。扣减前三条光谱的平均背景后，四个负延迟点（−5、−3、−1、−0.5 ps）的均值由 0.130 mOD 变为 0.000 mOD。 [合成 TA](../examples/synthetic-ta.csv) · [背景扣减项目](../examples/background-subtraction.tas)

在仓库根目录使用以下命令启动源码版、运行测试或生成 Windows 包。

```powershell
.\run_main.bat
$env:PYTHONPATH = 'src'
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\build_main.bat
```
