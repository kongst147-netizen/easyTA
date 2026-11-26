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

The heatmap shows wavelength on the horizontal axis and delay time on the vertical axis. Use the color bar to read the magnitude and sign of the signal. Drag the vertical crosshair line to change the wavelength and the horizontal line to change the delay; when the canvas has focus, press `←/→/↑/↓` to step point-by-point (`Shift` steps by 5 points).

- **Time-axis scale & synchronized Lin-Log axis**: Switch between **Lin**, **Log**, and **Lin-Log** in the heatmap or kinetics toolbar (both plots stay synchronized so negative delays, the early rise near time zero, and multi-decade decays remain visible together). In **Lin-Log** mode, drag the axis breakpoint marker to adjust $t_{\text{lin}}$ live, or double-click it to enter exact $t_{\text{lin}}$ and range values.
- **Fast zoom & reset**: Box zoom returns to picking automatically upon release. Use the mouse wheel to zoom anchored at the cursor (`Shift+Wheel` zooms X only, `Ctrl+Wheel` zooms Y only). Double-click an empty plot area or press `Esc` to reset zoom.
- **Color bar controls**: Double-click the color bar to edit min/max in a single dialog (with `±Max`, `2%–98%`, and `Auto` chips), or right-click it for `±Max` zero-symmetric, `±98%` symmetric robust, `2%–98%` robust, or colormap switching.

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
| Resume your work later | Choose **File → Save Pipeline...** (`Ctrl+Shift+S`) to save a `.tas` project. Reopen via **File → Open Pipeline...** (`Ctrl+Shift+O`), drag-and-drop `.tas`, or **File → Open Recent**. Unsaved-changes prompts protect against accidental loss. Keep the original CSV or UFS files and preserve their paths relative to the `.tas` file when sharing. |

## Working with your own data

### Subtract the background and correct chirp

1. Select the dataset in the lower-right list. Open **Analysis → Background Correction...** to subtract a pre-pump baseline. Choose either **Time Window** (recommended, e.g., `t ≤ -0.5 ps`, safe across files with different time grids) or **First N** spectra, and pick an estimator: **Mean**, **Median**, or **3σ Clipped** (robust against cosmic rays or single-frame spikes). Inspect the dual background/residual preview, then click **Apply**.
2. To correct for wavelength-dependent time zero, select the dataset and open **Analysis → Chirp Correction (T0)...**. Start with **Half-Peak Fit** or **Noise-Jump Fit**. If the fitted chirp curve looks off, fine-tune the fit parameters or use **Manual Fit** to pick points yourself. Review the fitted curve and use **Preview** to inspect the corrected result, then click **Apply**. **Use the tool as an aid and judge for yourself whether the correction makes sense. If your supervisor tells you off for a bad correction, that's on you.**
3. Select the processed dataset in the lower-right list and inspect the signal around time zero in the heatmap. Use **Pipeline → Operation History...** to review the processing steps. Press `Ctrl+Z` to undo (`Ctrl+Y` / `Ctrl+Shift+Z` to redo).

### Apply a reference chirp to multiple files

Fit and apply a chirp correction to the reference file, then open **Pipeline → Batch Apply Chirp...**.

1. Select the fit under **Reference chirp**. Click **Add selected** to include source files selected in the main window, or click **Add files…** to choose files from disk.
2. If a file needs its own background subtracted first, check **Subtract** in that row and set **First N**. To use the same number of initial spectra for every file, set the number and click **Subtract first N for all**.
3. Check **Add to project** to add the results to the dataset list, or check **Export CSV** to write them to a folder. Click **Apply Chirp** and review the result counts.

### Average over a range or subtract two datasets

- **Interactive shaded-band averaging**: Click **Avg** on the spectrum or kinetics toolbar (or open **Analysis → Average Wavelength Kinetics... / Average Time Spectrum...**), drag the shaded band on the plot to preview the averaged trace live on the orthogonal plot, refine bounds in the inline bar, press `Enter` or click **Retain** to keep it, or press `Esc` to exit.
- To subtract two open datasets with scaling, click **Difference...** in the lower right and choose A and B. Set **Scale A** and **Scale B**, then click **Update Difference** to preview `Scale A × A − Scale B × B`. The calculation uses A's grid. Click **Add Difference to Project** to add the result to the dataset list.

### Fit a kinetics trace

1. Click **Fit** in the upper-right kinetics toolbar, or right-click the trace in the legend and choose **Fit This Curve…**. The window supports current, retained, wavelength-averaged, and peak-tracking traces. Check the source and physical unit before fitting.
2. Enter the start and end delays or drag the range boundaries on the plot. For a pure exponential fit, select the decay after excitation. With the sample CSV, try **2–100 ps** at **550 nm**. Use **Add exclusion** to omit intervals affected by artifacts.
3. In **Parameters**, select one to three exponentials and enable a constant background if needed. Click an initial value or bound to edit it. By default, t₀ is fixed at the start of the fit range. Clear a manually entered t₀ to follow the start again. To fit the rising edge, enable Gaussian IRF convolution and enter the calibrated FWHM in ps. To fit t₀ as a free parameter, enable IRF or fix at least one nonzero amplitude. Use **Preview parameters** before running **Fit** or **Compare 1–3** (`Compare 1–3` grouping persists in `.tas`).
4. Select a model in the lower-left curve fits list to see its curve, residuals, and formula with fitted values. When multi-exponential amplitudes share the same sign, the parameter table reports amplitude shares plus amplitude-weighted $\langle\tau\rangle_{\text{amp}}$ and intensity-weighted $\langle\tau\rangle_{\text{int}}$ lifetimes with propagated standard errors. Select multiple curves and click **Batch Fit Selected…** to populate the **Summary Table** tab (with **Copy Table** TSV and **Export Summary CSV**).
5. Use **Overlay** to show or hide the fitted curve on the main plot (also rendered in PNG/PDF/SVG/PPT exports), **Copy Plot** / **Save Figure…** for 300 DPI composite figures, **Export CSV** for point-by-point values, or **Send to Origin**. Fits are saved in `.tas` projects automatically.

### Fit shared lifetimes across wavelengths

1. Right-click the heatmap and choose **Global Fit…**, or open it from the **Analysis** menu. The fit uses the common time grid and signal unit of the heatmap's dataset. Check the source and time and wavelength ranges, and exclude artifact bands or delays as needed. Toggle **SVD Preview** before fitting to inspect the singular-value scree plot and cumulative explained variance for rank selection.
2. Choose one to three shared lifetimes. Enable a constant background if each wavelength needs its own offset. Set the fixed `t₀` to the calibrated time zero. For the rising edge, enable Gaussian IRF convolution and enter the calibrated FWHM in ps. For a decay-tail fit, select a range at or after `t₀`.
3. Click **Fit** for the selected model or **Compare 1–3** to compare models on the same selection. Switch between **DADS** (parallel model), **EADS** (sequential $S_1 \to S_2 \to \dots \to \text{GS}$ model), and **Species c(t)**, and click a wavelength on the residual heatmap to inspect its measured trace, fit, and residuals.
4. Export DADS/EADS CSV, **Copy Plot** / **Save Figure…**, or **Send to Origin**. Fits are stored compactly in `.tas` (Schema v2) and reconstructed losslessly on reopen.

### Track dynamic peak shift and FWHM

1. Open **Analysis → Peak & Shift Tracking...** (modeless dialog synced with the active dataset).
2. Set the wavelength window in the left panel or drag the shaded wavelength band directly on the preview heatmap. Choose polarity (**Positive Peak (ESA)** or **Negative Peak (GSB / SE)**) and sub-pixel method (**Parabolic**, **Centroid**, or **Discrete**).
3. Enable **Auto SNR baseline** ($N\sigma_{\text{base}}$ from negative delays) or set a manual amplitude threshold to mask low-SNR regions to `NaN`. The lower panels display peak position (`nm` / `eV`) and FWHM (`nm` / `meV`) over `Lin` / `Log` / `Lin-Log` delay time.
4. Pick an observable (`Peak λ (nm)`, `Peak ΔE (meV)`, `Peak E (eV)`, `FWHM (nm)`, or `FWHM (meV)`) and click **Fit Peak Shift Kinetics…** to send it straight into the single-curve kinetics fit dialog (with constant background enabled by default and proper physical units) to extract $\tau_{\text{shift}}$. Use **File → Save Pipeline...** to save the fitted results into your `.tas` project. The dialog also supports **Export CSV…**, **Copy Plot** / **Save Figure…**, and **Send to Origin**.
