# easyTA 文档索引

[返回项目首页](../README.md) · [中文使用教程](user-guide.md) · [English User Guide](user-guide.en.md)

[Auto Chirp 短期目标与验收](auto-chirp-plan.md)

## 处理实验数据

| 手上的数据 | 建议从这里开始 | 重点检查 |
| --- | --- | --- |
| 一份 TA 矩阵 | [背景和 chirp](user-guide.md#背景扣减和-chirp-校正) → [区间平均](user-guide.md#取区间平均) → [动力学拟合](user-guide.md#拟合动力学) | 时间零点、拟合起点、残差 |
| 同一份数据的多个波长 | [全局拟合](user-guide.md#全局拟合) | 共享寿命、关联光谱、二维残差 |
| 多个样品 | [叠加曲线与并排热图](user-guide.md#比较多个样品) | 实际采样坐标、覆盖范围、色标 |
| Co/Cross 或平行/垂直通道 | [差分与偏振](user-guide.md#差分与偏振分析) → [偏振衰减](user-guide.md#双通道对齐与偏振衰减) | 通道顺序、相对 T₀、分母阈值 |
| 同一样品的多档泵浦功率 | [功率依赖](user-guide.md#功率依赖分析) → [多激子与 Auger](user-guide.md#多激子动力学与-auger-寿命) | 斩波修正、光斑、吸收截面、寿命归属 |

需要把曲线或表格粘贴到工作表时，查看[复制数据与单位](user-guide.md#复制分析数据到-excel-或-origin)。需要复现分析时，请保留源文件、项目和导出的拟合条件。

## 模型与验证

| 说明 | 计算代码 | 验证示例 |
| --- | --- | --- |
| [功率与激发密度](power-dependence-plan.md) | [功率分组、光斑和饱和模型](../src/ta_analyzer/core/power.py) | [光束和截面](../tests/test_power.py) |
| [多激子动力学](power-dependence-plan.md#第五阶段--多激子动力学与-auger-寿命) | [长尾差减、级联与 Auger 换算](../src/ta_analyzer/core/multiexciton.py) | [矩阵指数对照](../tests/test_multiexciton.py) |
| [差分与偏振](difference-polarization-plan.md) | [双通道运算](../src/ta_analyzer/core/ops/polarization.py) · [联合拟合](../src/ta_analyzer/core/spin_models.py) | [通道校准](../tests/test_polarization.py) · [带噪声拟合](../tests/test_spin_models.py) |
| [多样品与复制](user-guide.md#比较多个样品) | [样品比较](../src/ta_analyzer/ui_qt/multi_dataset.py) · [数据表生成](../src/ta_analyzer/core/analysis_tables.py) | [多样品交互](../tests/test_multi_dataset.py) · [剪贴板](../tests/test_analysis_copy.py) |

功率和偏振分析已用合成数据验证。真实功率序列和变温双通道数据的验收仍待完成。

## 设计记录与后续计划

以下文档保留各阶段的设计背景和取舍。操作入口以使用教程为准。

- **拟合开发**　[动力学拟合设计](kinetics-fitting-plan.md) · [开发交接](kinetics-fitting-handoff.md)
- **界面与工程**　[交互与架构优化](project-optimization-plan.md) · [主界面交互](main-ui-ux-plan.md) · [菜单重构](menu-bar-redesign-plan.md) · [首次启动导览](onboarding-tour-plan.md)
- **Agent 集成**　[Agent 工作流说明](agent-workflow-plan.md) · [仓库级 Agent 指南](../AGENTS.md)
- **尚在规划**　[AI 助手接入方案](ai-assistant-plan.md)
