# TA Data Viewer 使用教程

[English version](user-guide.en.md)

用一份合成瞬态吸收（TA）样例，走完导入、读热图、叠加动力学、导出图片和保存项目。下文按英文菜单写，右上角语言按钮可切换界面语言。

## 第一次使用

如果你收到的是 Windows 压缩包，解压整个文件夹，再双击里面的 `TA_Data_Viewer.exe`。如果你在有开发环境的仓库里，从项目根目录双击 `run_main.bat`。

练习用这份[合成 TA 样例 CSV](../examples/synthetic-ta.csv)。也可以打开自己的 CSV 或 UFS 文件，按实际波长和时间范围选点。

### 1. 导入样例并读懂三张图

1. 点右下角 **Open file** 或按 `Ctrl+O`，选择样例 CSV。也可以把文件拖进窗口。
2. 在右上动力学图工具栏的 **nm** 输入框填 `600`，按回车。在左下光谱图工具栏的 **ps** 输入框填 `2`，再按回车。左上热图的十字线会移到最近的数据点。
3. 看右上图。它显示该波长处的**动力学**，即信号随延迟时间变化。
4. 看左下图。它显示该时间处的**光谱**，即信号随波长变化。

热图横轴是波长，纵轴是延迟时间，颜色表示信号大小和符号，具体数值看右侧色标。拖动十字线的竖线可改变波长，拖动横线可改变时间。想看零时刻附近或负延迟时，在热图右上角把 **Log** 切到 **Lin**，再用框选工具放大所需区域。框选后再点一下工具按钮，即可继续拖动十字线。双击热图色标可手动输入颜色上下限。

### 2. 在同一张图上比较两条曲线

1. 选好 **600 nm** 后，在右上动力学图右键选 **Retain Current Kinetics**。
2. 在同一个 **nm** 输入框填 `700`，按回车。右上图会叠加约 700 nm 的当前曲线和约 600 nm 的保留曲线。可用图例的复选框切换曲线显隐。
3. 想比较两个延迟时间的光谱时，先在 **ps** 输入框设置第一个时间，再在左下光谱图右键选 **Retain Current Spectrum**，然后设置第二个时间。

比较动力学的衰减形状时，可先在右上图选择一个信号非零的参考时间，再右键选 **Normalize → At Selected Time**。有选中的图例曲线时，操作针对选中且可见的曲线，否则针对所有可见曲线。参与归一化的曲线在参考点取值为 1。若 1 超出当前视野，点击右上图工具栏中悬停提示为 **Y All** 的按钮。需要恢复幅度时，选 **Normalize → Clear Normalization**。光谱也可在左下图右键按所选波长归一化。

### 3. 导出结果并保存项目

| 我想要 | 在哪里操作 |
| --- | --- |
| 把眼前这张图放进报告 | 在热图、动力学或光谱上右键，选 **Save Plot as PNG...** 或 **Copy Plot Image to Clipboard**。图片采用该图当前的坐标范围。 |
| 取当前那条曲线的数值 | 在 **File** 下选 **Export Current Kinetics to CSV** 或 **Export Current Spectrum to CSV**。要单独复制某条保留曲线的数据，可右键它的图例条目，选 **Copy This Curve**。 |
| 取当前数据集的完整矩阵 | 在右下列表选中要导出的数据集，再用 **File → Export Full Dataset to CSV**。 |
| 下次接着处理 | 用 **File → Save Pipeline...** 保存 `.tas`，用 **File → Open Pipeline...** 继续。原始 CSV 或 UFS 要和项目一起保留。发给同学时保留它们与 `.tas` 的相对目录结构。 |

## 处理自己的数据

### 背景扣减和 chirp 校正

1. 在右下列表选中要处理的数据集。需要扣除自身背景时，打开 **Analysis → Background Correction...**，填写用于求平均背景的前 N 条光谱数，默认15条，**根据你自己的实验设置确定条数**。按实际时间轴和预览确认这些点属于泵浦前基线，再点 **Apply**。
2. 要校正各波长的时间零点，选中待校正的数据，打开 **Analysis → Chirp Correction (T0)...**。用 **Half-Peak Fit** 或 **Noise-Jump Fit** 拟合，如果chirp曲线不合理可以微调参数或者手动矫正；也可以用 **Manual Fit** 选点。核对拟合曲线和 **Preview** 里的校正结果，再点 **Apply**。**仅仅是辅助使用，矫正结果的合理性要自己判断，矫正错了被老师骂不关我的事情**
3. 在右下列表选择处理后的结果，在热图中检查零时刻附近的信号。用 **Pipeline → Operation History...** 查看该数据集的处理记录。做错一步时可按 `Ctrl+Z`。

### 复用一条 chirp 曲线

先对参考文件完成并应用一次 chirp 校正，再从 **Pipeline → Batch Apply Chirp...** 打开批处理。

1. 在 **Reference chirp** 中选参考拟合。用 **Add selected** 添加主界面选中的源文件，或用 **Add files…** 从磁盘选择。
2. 如果某个目标文件需要先扣除自身背景，在该行勾选 **Subtract** 并设置 **First N**。如果所有目标都用同一个 N，设置后点 **Subtract first N for all**。
3. 勾选 **Add to project** 把结果加入右下列表，或勾选 **Export CSV** 将结果写入指定文件夹。点击 **Apply Chirp**，核对下方的成功与失败数量。

### 取区间平均或比较两份数据

- **Average Wavelength Kinetics...** 将一段波长范围平均成一条动力学，**Average Time Spectrum...** 将一段延迟时间平均成一条光谱。两项都在 **Analysis** 菜单。
- 两个已打开的数据集需要按比例相减时，点右下角 **Difference...**，依次选择 A 和 B。检查 **Scale A**、**Scale B**，点 **Update Difference** 预览 `Scale A × A − Scale B × B`，再点 **Add Difference to Project** 保存为工作区数据集。计算使用 A 的网格。
