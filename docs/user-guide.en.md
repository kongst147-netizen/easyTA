# TA Data Viewer User Guide

[简体中文](user-guide.md)

Use a synthetic transient absorption (TA) sample to learn how to read a heatmap, compare kinetics traces, export results, and save a project. The steps use the English interface. Use the language button in the upper right to switch languages.

## Getting started

If you received the Windows ZIP, extract the entire folder and double-click `TA_Data_Viewer.exe`. If you have the repository and its development environment, double-click `run_main.bat` in the repository root.

Open the [synthetic TA sample CSV](../examples/synthetic-ta.csv). You can also use your own CSV or UFS file and choose points within its wavelength and delay ranges.

### 1. Open the sample and read the three plots

1. Click **Open file** in the lower right or press `Ctrl+O` and select the sample CSV. You can also drag the file into the window.
2. Enter `600` in the **nm** field above the upper-right kinetics plot and press Enter. Enter `2` in the **ps** field above the lower-left spectrum and press Enter again. The heatmap crosshair moves to the nearest data point.
3. The upper-right plot shows the **kinetics trace**, the signal over delay time at the selected wavelength.
4. The lower-left plot shows the **spectrum**, the signal across wavelengths at the selected delay.

The heatmap shows wavelength on the horizontal axis and delay time on the vertical axis. Use the color bar to read the magnitude and sign of the signal. Drag the vertical crosshair line to change the wavelength and the horizontal line to change the delay. To inspect time zero or negative delays, switch from **Log** to **Lin** in the heatmap toolbar and use the box zoom tool. Click the box zoom button again to resume dragging the crosshair. Double-click the color bar to enter its lower and upper limits.

### 2. Compare two traces on the same plot

1. With **600 nm** selected, right-click the kinetics plot and choose **Retain Current Kinetics**.
2. Enter `700` in the same **nm** field and press Enter. The kinetics plot overlays the current trace near 700 nm and the retained trace near 600 nm. Use the legend checkboxes to show or hide individual traces.
3. To compare spectra at two delays, set the first delay in the **ps** field. Right-click the spectrum plot and choose **Retain Current Spectrum**, then set the second delay.

To compare decay shapes, select a reference time where the traces have nonzero signal. Right-click the kinetics plot and choose **Normalize → At Selected Time**. If you selected any legend entries, the operation applies to those that are visible. Otherwise, it applies to all visible traces. Each normalized trace has a value of 1 at the reference time. If 1 is outside the current view, hover over the kinetics toolbar buttons to find **Y All**, then click it. Choose **Normalize → Clear Normalization** to restore the original amplitudes. The spectrum plot also supports normalization at a selected wavelength.

### 3. Export results and save your project

| To | Use |
| --- | --- |
| Put the displayed plot in a report | Right-click the heatmap, kinetics plot, or spectrum and choose **Save Plot as PNG...** or **Copy Plot Image to Clipboard**. The image uses the current axis ranges. |
| Export values from the current trace or spectrum | Choose **File → Export Current Kinetics to CSV** or **File → Export Current Spectrum to CSV**. To copy values from a specific retained trace, right-click its legend entry and choose **Copy This Curve**. |
| Export the full data matrix | Select the dataset in the lower-right list and choose **File → Export Full Dataset to CSV**. |
| Resume your work later | Choose **File → Save Pipeline...** to save a `.tas` project. To reopen it, choose **File → Open Pipeline...**. Keep the original CSV or UFS files and preserve their paths relative to the `.tas` file when sharing the project. |

## Working with your own data

### Subtract the background and correct chirp

1. Select the dataset in the lower-right list. To subtract a background from that dataset, open **Analysis → Background Correction...** and enter how many of the first spectra to average. The default is 15 spectra. **Choose the number based on your experimental setup.** Check the time axis and preview to confirm that those spectra fall within the pre-pump baseline, then click **Apply**.
2. To correct for wavelength-dependent time zero, select the dataset and open **Analysis → Chirp Correction (T0)...**. Start with **Half-Peak Fit** or **Noise-Jump Fit**. If the fitted chirp curve looks off, fine-tune the fit parameters or use **Manual Fit** to pick points yourself. Review the fitted curve and use **Preview** to inspect the corrected result, then click **Apply**. **Use the tool as an aid and judge for yourself whether the correction makes sense. If your supervisor tells you off for a bad correction, that's on you.**
3. Select the processed dataset in the lower-right list and inspect the signal around time zero in the heatmap. Use **Pipeline → Operation History...** to review the processing steps. Press `Ctrl+Z` to undo a step.

### Apply a reference chirp to multiple files

Fit and apply a chirp correction to the reference file, then open **Pipeline → Batch Apply Chirp...**.

1. Select the fit under **Reference chirp**. Click **Add selected** to include source files selected in the main window, or click **Add files…** to choose files from disk.
2. If a file needs its own background subtracted first, check **Subtract** in that row and set **First N**. To use the same number of initial spectra for every file, set the number and click **Subtract first N for all**.
3. Check **Add to project** to add the results to the dataset list, or check **Export CSV** to write them to a folder. Click **Apply Chirp** and review the result counts.

### Average over a range or subtract two datasets

- Choose **Analysis → Average Wavelength Kinetics...** to average a wavelength range into one kinetics trace. Choose **Analysis → Average Time Spectrum...** to average a delay range into one spectrum.
- To subtract two open datasets with scaling, click **Difference...** in the lower right and choose A and B. Set **Scale A** and **Scale B**, then click **Update Difference** to preview `Scale A × A − Scale B × B`. The calculation uses A's grid. Click **Add Difference to Project** to add the result to the dataset list.

### Fit a kinetics trace

1. Click **Fit** in the upper-right kinetics toolbar, or right-click the trace in the legend and choose **Fit This Curve…**. The window supports current, retained, and wavelength-averaged traces. Check the source and signal unit before fitting.
2. Enter the start and end delays or drag the range boundaries on the plot. For a pure exponential fit, select the decay after excitation. With the sample CSV, try **2–100 ps** at **550 nm**. Use **Add exclusion** to omit intervals affected by artifacts.
3. In **Parameters**, select one to three exponentials and enable a constant background if needed. Click an initial value or bound to edit it. By default, t₀ is fixed at the start of the fit range. Clear a manually entered t₀ to follow the start again. To fit the rising edge, enable Gaussian IRF convolution and enter the calibrated FWHM in ps. To fit t₀ as a free parameter, enable IRF or fix at least one nonzero amplitude. Use **Preview parameters** before running **Fit** or **Compare 1–3**.
4. Select a model in the lower-left curve fits list to see its curve, residuals, and formula with fitted values. When the amplitudes in a multi-exponential fit all have the same sign, the parameter table shows each amplitude's share of the total. Consider AIC, BIC, residual structure, and parameter stability when comparing models. Select a fit and click the trash icon to delete it. You can undo the deletion from the main window.
5. Use **Overlay** to show or hide the fitted curve on the main plot and **Export CSV** to export point-by-point values. Fits are added to the current project automatically. Use **File → Save Pipeline...** to write them to the `.tas` file. After reopening the project, select a saved fit in the curve fits list.

### Fit shared lifetimes across wavelengths

1. Right-click the heatmap and choose **Global Fit…**, or open it from the **Analysis** menu. The fit uses the common time grid and signal unit of the heatmap's dataset. Check the source and time and wavelength ranges. Exclude delay intervals or wavelength bands affected by artifacts as needed.
2. Choose one to three shared lifetimes. Enable a constant background if each wavelength needs its own offset. Set the fixed `t₀` to the calibrated time zero. For the rising edge, enable Gaussian IRF convolution and enter the calibrated FWHM in ps. For a decay-tail fit, select a range at or after `t₀`.
3. Click **Fit** for the selected model or **Compare 1–3** to compare models on the same selection. Inspect the lifetimes, standard errors, and decay-associated difference spectra (DADS). Click a wavelength on the residual heatmap to inspect its measured trace, fit, and residuals. Interpolation onto the common grid can correlate neighboring points. Consider the scores alongside residual structure and parameter diagnostics.
4. Export the DADS as CSV if needed. The fits are added to the current project. Use **File → Save Pipeline...** to save them in the `.tas` file and **Global Fit…** to review them after reopening the project.
