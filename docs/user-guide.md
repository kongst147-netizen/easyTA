# TA Data Viewer 使用教程

[English version](user-guide.en.md)

用一份合成瞬态吸收（TA）样例，走完导入、读热图、叠加动力学、导出图片和保存项目。下文按英文菜单写（顶部 7 栏依次为 **File** · **Edit** · **View** · **Process** · **Analysis** · **Curves** · **Settings**），右上角 `?` 按钮（或按 `F1` / **Settings → Shortcuts & Mouse Gestures (F1)**）可随时打开交互与快捷键速查卡，旁边的语言按钮或 **Settings → Language** 可切换中英文界面。

## 第一次使用

如果你收到的是 Windows 压缩包，解压整个文件夹，再双击里面的 `TA_Data_Viewer.exe`。如果你在有开发环境的仓库里，从项目根目录双击 `run_main.bat`。

首次启动会自动打开六步界面导览，依次高亮数据控制区、热图、动力学、光谱、顶部菜单和底部状态栏。点击导览卡片右上角的 **中 / EN** 可切换界面语言，并留在当前步骤。工作区为空时，可以在第一步点击 **加载示例数据**，边看图边继续导览。用 **上一步**、**下一步** 或进度圆点切换，也可以按方向键。按 `Esc`、点击 **跳过** 或 **开始使用** 可退出。导览之后可随时通过右上角 `?` 或 `F1` 打开速查卡，再点击顶部的 **界面导览** 重看。

练习用这份[合成 TA 样例 CSV](../examples/synthetic-ta.csv)。也可以打开自己的 CSV 或 UFS 文件，按实际波长和时间范围选点。

### 1. 导入样例并读懂三张图

1. 点右下角 **Open file** 或按 `Ctrl+O`，选择样例 CSV。也可以把 `.csv` / `.ufs` / `.tas` 文件拖进窗口。
2. 在右上动力学图工具栏的 **`λ:`**（**nm**）输入框填 `600`，按回车。在左下光谱图工具栏的 **`t:`**（**ps**）输入框填 `2`，再按回车（未按回车直接失焦也会自动应用有效数值，按 `Esc` 可撤销未提交输入并把焦点交还画布）。左上热图的十字线会移到最近的数据点。
3. 看右上图。它显示该波长处的**动力学**，即信号随延迟时间变化。
4. 看左下图。它显示该时间处的**光谱**，即信号随波长变化。

热图横轴是波长，纵轴是延迟时间，颜色表示信号大小和符号，具体数值看右侧色标。拖动十字线的竖线可改变波长，拖动横线可改变时间（空白区左键点击不会误触移动十字线）；画布聚焦时也可用方向键 `←/→/↑/↓` 逐点扫谱（按住 `Shift` 每次步进 5 点）。鼠标悬停在热图、曲线、坐标轴、色标、图例或右下数据集列表上时，底部状态栏右栏会即时显示当前区域可用的快捷手势，左栏始终稳定保留 `λ / t / mOD` 读数。

- **时间轴缩放与分段线性–对数轴（Lin-Log）**：在热图或动力学图右上角（或 **View → Time Axis Scale**）可切换 **Lin**、**Log** 与 **Lin-Log**（两图联动同步，兼顾负延迟基线、零点上升沿与长寿命对数衰减）。切换到 **Lin-Log** 后，拖动坐标轴上的分界游标可实时调整线性/对数分界点 $t_{\text{lin}}$，双击游标可精确输入 $t_{\text{lin}}$ 与时间范围。
- **高效缩放、平移与范围菜单**：曲线面板左上角 **自动 ▾**（**Auto ▾**）下拉菜单整合了 `Y Cur` / `Y All` / `X Cur` / `X All` 跟踪模式与 **重置默认缩放 (Esc)**；框选放大松手后自动回到选点态；鼠标滚轮按光标位置锚定缩放（`Shift+滚轮` 仅缩放横轴，`Ctrl+滚轮` 仅缩放纵轴，悬停坐标轴带滚轮单轴缩放）；热图放大后可随时**按住鼠标中键拖动平移**视野（或使用右上角抓手按钮）；双击空白绘图区、按 `Esc` 或点击 **View → Reset All Zoom (Esc)** 可快速复位缩放。
- **色标快捷控制**：双击热图色标弹出单窗编辑上下限（内嵌 `±Max`、`2%–98%` 与 `Auto` 按钮）；右键色标（或打开 **View → Heatmap Colorbar Range**）可直接一键设置 `±Max` 零点对称、`±98%` 对称抗噪、`2%–98%` 抗噪或就地切换色图。

### 2. 在同一张图上比较两条曲线

1. 选好 **600 nm** 后，点击右上动力学图工具栏的 **＋保留**（**+ Retain**，或按 `Ctrl+X` / 右键选 **Retain Current Kinetics** / **Curves → Retain Current Kinetics (Ctrl+X)**）。
2. 在同一个 **`λ:`** 输入框填 `700`，按回车。右上图会叠加约 700 nm 的当前曲线和约 600 nm 的保留曲线。工具栏 **当前**（**Cur**）复选框与图例中当前曲线的显隐勾选双向同步，任意一处切换都会实时更新另一处。
3. 想比较两个延迟时间的光谱时，先在 **`t:`** 输入框设置第一个时间，点左下光谱图工具栏 **＋保留**（或按 `Ctrl+S` / 右键选 **Retain Current Spectrum** / **Curves → Retain Current Spectrum (Ctrl+S)**），然后设置第二个时间。

比较动力学衰减形状或光谱轮廓时，可直接使用右上动力学或左下光谱工具栏右侧的分体 **归一化 | ▾**（**Norm | ▾**）按钮（也可从顶部 **Curves → Normalize Kinetics / Normalize Spectra** 进入）：点击左侧 **归一化** 按钮可直接按当前记住的方式应用或重新归一化（默认按 **所选时间 / 所选波长** 并 **保持物理正负号**，即 GSB 保持 `-1`、ESA 保持 `+1`），再次点击不会取消归一化；点击右侧 **▾** 下拉菜单（或图上右键 **Normalize**）可切换为 **按当前视野峰值归一化**、**按全范围峰值归一化**、**按所选时间 / 波长** 或 **自定义区间 / 窗口均值…**，也可勾选 **Flip negative to +1**，或点击 **Clear Normalization（清除归一化）** 取消归一化。下拉选定新模式后会立即生效并记住选择，后续可直接点击左侧 **归一化** 按钮快速复用或重新锚定到新的时间/波长位置。若图例中有选中的曲线，归一化首先仅作用于选中且可见的曲线；若未选中任何图例条目，则动态作用于所有可见曲线（切换波长/延迟或查看 Avg 区间预览时也会实时归一化）。启用或切换规则时会保持当前 X 范围不变并自动缩放 Y 轴，通过 **Clear Normalization** 清除后会自动恢复之前的 Y 轴视野。

### 3. 导出结果并保存项目

| 我想要 | 在哪里操作 |
| --- | --- |
| 把眼前这张图放进报告或发送到 Origin | 在 **File → Export Figures & PPT** 下保存热图/动力学/光谱图片（支持 PNG/PDF/SVG）或导出三联图到 PPT；在 **File → Send to Origin** 中将矩阵或曲线发送至 Origin；也可在热图、动力学或光谱上右键，选 **Save Plot as PNG...** / **Copy Plot Image to Clipboard**，或从 **Edit → Copy Plot Image** 复制当前视图。 |
| 取当前那条曲线的数值 | 在 **File → Export Data to CSV** 下选 **Export Current Kinetics to CSV...** 或 **Export Current Spectrum to CSV...**，或从 **Edit → Copy Data to Clipboard (TSV)** 复制 TSV 文本。要单独复制某条保留曲线的数据，可直接双击它的图例条目立即复制，或右键该图例条目选择 **Copy This Curve**；选中图例条目按 `Delete` 可直接移除，也可在 **Curves** 下使用 **Remove / Hide Curve** 或清空按钮。 |
| 取当前数据集的完整矩阵 | 在右下列表选中（或右键）要导出的数据集，使用 **Export Full Dataset to CSV…** 或 **File → Export Data to CSV → Export Full Dataset Matrix...**。 |
| 新建或下次接着处理 | 用 **File → New / Clear Project** 清空重建工作区，用 **File → Save Project (.tas)**（`Ctrl+Shift+S`）或 **File → Save Project As...**（`Ctrl+Alt+S`）保存 `.tas`，用 **File → Open Project (.tas)...**（`Ctrl+Shift+O`）、拖放 `.tas` 到窗口或 **File → Open Recent** 继续。有未保存更改时关闭或切换项目会弹出防丢提醒。原始 CSV 或 UFS 要和项目一起保留，发给同学时保留它们与 `.tas` 的相对目录结构。 |

## 处理自己的数据

### 背景扣减和 chirp 校正

1. 在右下列表选中要处理的数据集，可直接**右键该列表项**呼出上下文菜单（支持 **背景扣除…**、**Chirp 校正 (T0)…**、**时间零点校正…**、**平滑数据…**、**比例差谱…**、展开/折叠中间结果、**操作历史…**、**导出 CSV…** 与删除），也可从顶部 **Process** 菜单按顺序打开。需要扣除自身背景时，打开 **Process → Background Correction...**，支持 **按负延迟时间窗（Time Window，推荐）**（例如 `t ≤ -0.5 ps`，对不同时间网格的文件也能安全批处理）或 **按前 N 条光谱（First N）**；统计方式支持 **均值（Mean）**、**中位数（Median）** 与 **3σ 抗毛刺均值（3σ Clipped）**，可有效剔除宇宙线或单帧尖峰。通过上下双联预览核对提取的背景谱与零点前残差，再点 **Apply**。
2. 要校正各波长的时间零点，选中待校正的数据，点击右下角 **Open file** 旁的 **Chirp 校正…**（**Chirp...**）按钮（或右键列表项 / 打开 **Process → Chirp Correction (T0)...**）。用 **Half-Peak Fit** 或 **Noise-Jump Fit** 拟合，如果chirp曲线不合理可以微调参数或者手动矫正；也可以用 **Manual Fit**（或 **Process → Manual Chirp Fit (T0)...**）选点。核对拟合曲线和 **Preview** 里的校正结果，再点 **Apply**。**仅仅是辅助使用，矫正结果的合理性要自己判断，矫正错了被老师骂不关我的事情**
3. 在右下列表选择处理后的结果，在热图中检查零时刻附近的信号。用 **Edit → Operation History...**（或右键列表项）查看该数据集的处理记录。做错一步时可按 `Ctrl+Z` 或点 **Edit → Undo**（`Ctrl+Y` / `Ctrl+Shift+Z` 重做）。

### 复用一条 chirp 曲线

先对参考文件完成并应用一次 chirp 校正，再从 **Process → Batch Apply Chirp...** 打开批处理（批量应用完整流水线配方见 **Process → Pipeline Recipes**）。

1. 在 **Reference chirp** 中选参考拟合。用 **Add selected** 添加主界面选中的源文件，或用 **Add files…** 从磁盘选择。
2. 如果某个目标文件需要先扣除自身背景，在该行勾选 **Subtract** 并设置 **First N**。如果所有目标都用同一个 N，设置后点 **Subtract first N for all**。
3. 勾选 **Add to project** 把结果加入右下列表，或勾选 **Export CSV** 将结果写入指定文件夹。点击 **Apply Chirp**，核对下方的成功与失败数量。

### 取区间平均或比较两份数据

- **图上交互式区间平均**：点击左下光谱图或右上动力学图工具栏的 **均值**（**Avg**）按钮（或从 **Analysis → Average Wavelength Kinetics... / Average Time Spectrum...** 进入），在图上拖动阴影带即可在另一张正交图上实时预览均值曲线，并在顶部浮动条精确输入边界，按 `Enter` 或点击 **Retain** 一键保留，按 `Esc` 退出。
- 两个已打开的数据集需要按比例相减时，在右下列表按住 `Ctrl` 选中两份数据后点击 **Difference...**（或右键选中项 / 打开 **Process → Scaled Difference (A − B)...**）即可直接进入差谱预览，无需再次弹窗选择 A 与 B；未满或超过 2 项时仍弹出选择框并预填当前项。检查 **Scale A**、**Scale B**，点 **Update Difference** 预览 `Scale A × A − Scale B × B`，再点 **Add Difference to Project** 保存为工作区数据集。计算使用 A 的网格。

### 拟合动力学

1. 在右上动力学图点 **Fit**（或打开 **Analysis → Kinetics Fit…**），或右键目标曲线的图例，选择 **Fit This Curve…**。窗口可带入当前曲线、保留曲线、波长区间平均曲线以及峰位移追踪曲线。先核对曲线来源和物理单位。
2. 输入起止延迟，或在预览图上拖动边界。纯指数模式选激发后的衰减段。用合成样例练习时，可在 **550 nm** 选择 **2–100 ps**。用 **Add exclusion** 排除有伪影的区间。
3. 在 **Parameters** 中选择 1–3 个指数分量，按需启用常数背景。单击初值或上下限可直接修改。t₀ 默认固定在拟合范围的起点，清空手动输入的 t₀ 可恢复跟随起点。拟合激发上升沿时，开启高斯 IRF 卷积并输入标定的 FWHM（ps）。取消固定 t₀ 后，需开启 IRF 或固定至少一个非零振幅。可以在拟合前点 **Preview parameters**，然后点 **Fit** 或点 **Compare 1–3**（`Compare 1–3` 的对比批次会随 `.tas` 项目持久化）。
4. 点击左下方曲线拟合列表中的模型，查看曲线、残差和代入数值的公式。多指数拟合且各振幅同号时，参数表会显示振幅占比、振幅加权平均寿命 $\langle\tau\rangle_{\text{amp}}$ 与强度加权平均寿命 $\langle\tau\rangle_{\text{int}}$ 及其传递标准误。选中多条候选曲线后可点 **Batch Fit Selected…** 批量拟合，并在 **Summary Table** 标签页一键复制 TSV 或导出汇总 CSV。
5. 用 **Overlay** 在主图显示或隐藏拟合曲线（导出 PNG/PDF/SVG/PPT 时也会自动绘制叠加拟合线），用 **Copy Plot** / **Save Figure…** 导出 300 DPI 组合图，用 **Export CSV** 导出逐点数据，或点 **Send to Origin** 发送至 Origin。拟合结果自动加入当前项目，使用 **File → Save Project (.tas)** 一并写入 `.tas`。

### 全局拟合

1. 右键热图并选择 **Global Fit…**，也可从 **Analysis → Global Fit…** 菜单打开。全局拟合使用热图所绑定数据集的公共时间轴和原信号单位。先核对来源、波长范围和时间范围，再按需排除含伪影的波段或延迟。拟合前可勾选 **SVD Preview** 查看选区矩阵的奇异值陡降图与累计方差解释率，辅助判断有效组分阶数。
2. 选择 1–3 个共享寿命，按需为各波长加入独立的常数背景。将固定的 `t₀` 设为已校准的时间零点。拟合上升沿时，启用高斯 IRF 并输入已标定的 FWHM（ps）。从衰减尾部开始拟合时，选择 `t₀` 之后的范围。
3. 点 **Fit** 拟合当前阶数，或点 **Compare 1–3** 在相同选区比较模型。核对寿命、标准误以及右上谱图区的 **DADS（平行模型）**、**EADS（串联模型 $S_1 \to S_2 \to \dots \to \text{GS}$）** 与 **物种浓度演化 $c(t)$**，并在残差热图中点击波长检查实测、拟合与残差曲线。
4. 支持导出 DADS/EADS CSV、**Copy Plot** / **Save Figure…** 组合图与 **Send to Origin**。结果采用精简 Schema v2 自动存入 `.tas` 项目，重开时无损重建。

### 特征峰动态位移与展宽（FWHM）追踪

1. 打开 **Analysis → Peak & Shift Tracking…**（非模态窗口，可与主界面同步交互）。
2. 在左侧输入追踪波长范围，或直接在右侧预览热图上拖动波长阴影框；选择极性（**Positive Peak (ESA)** / **Negative Peak (GSB / SE)**）与亚像素算法（**Parabolic** 抛物线插值、**Centroid** 区间积分质心或 **Discrete** 离散极值）。
3. 勾选 **Auto SNR baseline**（自动基线信噪比屏蔽，按负延迟基线噪声 $N\sigma_{\text{base}}$ 屏蔽无信号区，或手动设定最小幅度阈值），防止低信噪比区域峰位随机跳变。下方联立曲线实时展示峰位 $\lambda_{\text{peak}}(t)$（可切 `nm` / `eV`）与半高全宽 $\mathrm{FWHM}(t)$（可切 `nm` / `meV`），支持 `Lin` / `Log` / `Lin-Log` 时间轴。
4. 选择要拟合的观测量（`Peak λ (nm)`、`Peak ΔE (meV)`、`Peak E (eV)`、`FWHM (nm)` 或 `FWHM (meV)`），点击 **Fit Peak Shift Kinetics…** 即可直接送入单曲线多指数拟合窗口（自动启用常数背景项与对应物理单位），一步求得溶剂化弛豫或热载流子冷却时间常数 $\tau_{\text{shift}}$；拟合完成后用 **File → Save Project (.tas)** 即可一并写入 `.tas` 项目。窗口同时支持 **Export CSV…**、**Copy Plot** / **Save Figure…** 与 **Send to Origin**。
