# easyTA User Guide

[简体中文](user-guide.md)

Start with the synthetic transient absorption (TA) sample to read a heatmap, compare traces and save a project. Press `F1` for shortcuts or use the language button in the upper right to switch languages.

[Compare samples](#compare-samples) · [Difference and polarization](#difference-and-polarization) · [Polarization decay](#relative-time-zero-noise-and-polarization-decay) · [Power dependence](#power-dependence) · [Multiexcitons and Auger](#multiexciton-kinetics-and-auger-lifetime) · [Copy data](#copy-analysis-data-to-excel-or-origin)

## Getting started

If you received the Windows ZIP, extract the entire folder and double-click `easyTA.exe`. If you have the repository and its development environment, double-click `run_main.bat` in the repository root.

On first launch, a six-step tour highlights the data controls, heatmap, kinetics, spectrum, menu bar, and status bar in order. Click **中 / EN** in the upper right of the tour card to change the interface language and stay on the current step. If the workspace is empty, click **Load Sample Data** in step 1 to follow along with the plots. Move between steps with **Previous**, **Next**, the progress dots, or the arrow keys. Press `Esc` or click **Skip** or **Start Using** to exit. To revisit the tour anytime, open the quick reference with `?` or `F1` and click **Interface Tour** at the top.

Open the [synthetic TA sample CSV](../examples/synthetic-ta.csv). You can also use your own CSV or UFS file and choose points within its wavelength and delay ranges.

### 1. Open the sample and read the three plots

1. Click **Open file** in the lower right or press `Ctrl+O` and select the sample CSV. You can also drag `.csv`, `.ufs`, or `.tas` files directly into the window.
2. Enter `600` in the **`λ:`** (**nm**) field above the upper-right kinetics plot and press Enter. Enter `2` in the **`t:`** (**ps**) field above the lower-left spectrum and press Enter again (valid edits also commit on focus-out; press `Esc` to revert and return focus to the plot). The heatmap crosshair moves to the nearest data point.
3. The upper-right plot shows the **kinetics trace**, the signal over delay time at the selected wavelength.
4. The lower-left plot shows the **spectrum**, the signal across wavelengths at the selected delay.

The heatmap shows wavelength on the horizontal axis and delay time on the vertical axis. Use the color bar to read the magnitude and sign of the signal. Drag the vertical crosshair line to change the wavelength and the horizontal line to change the delay (left-clicking blank heatmap space does not accidentally move the crosshair); when the canvas has focus, press `←/→/↑/↓` to step point-by-point (`Shift` steps by 5 points). Hovering over the heatmap, curves, axis bands, color bar, legend rows, or lower-right dataset list displays contextual gesture hints in the right status column while keeping `λ / t / mOD` readings steady on the left.

- **Time-axis scale & synchronized Lin-Log axis**: Switch between **Lin**, **Log**, and **Lin-Log** in the heatmap or kinetics toolbar (or via **View → Time Axis Scale**; both plots stay synchronized so negative delays, the early rise near time zero, and multi-decade decays remain visible together). In **Lin-Log** mode, drag the axis breakpoint marker to adjust $t_{\text{lin}}$ live, or double-click it to enter exact $t_{\text{lin}}$ and range values.
- **Fast zoom, pan & range menu**: The **Auto ▾** dropdown on each curve toolbar consolidates `Y Cur` / `Y All` / `X Cur` / `X All` tracking and **Reset Default Zoom (Esc)**; box zoom returns to picking automatically upon release; mouse wheel zooms anchored at the cursor (`Shift+Wheel` zooms X only, `Ctrl+Wheel` zooms Y only, and scrolling over an axis band zooms that axis); when zoomed into the heatmap, **hold and drag the middle mouse button anytime to pan** (or use the upper-right hand-pan button); double-click an empty plot area, press `Esc`, or choose **View → Reset All Zoom (Esc)** to reset zoom.
- **Color bar controls**: Double-click the color bar to edit min/max in a single dialog (with `±Max`, `2%–98%`, and `Auto` chips), or right-click it (or open **View → Heatmap Colorbar Range**) for `±Max` zero-symmetric, `±98%` symmetric robust, `2%–98%` robust, or colormap switching.

### 2. Compare two traces on the same plot

1. With **600 nm** selected, click **+ Retain** in the upper-right kinetics toolbar (or press `Ctrl+X` / right-click **Retain Current Kinetics** / **Curves → Retain Current Kinetics (Ctrl+X)**).
2. Enter `700` in the same **`λ:`** field and press Enter. The kinetics plot overlays the current trace near 700 nm and the retained trace near 600 nm. The toolbar **Cur** checkbox and the legend's current-curve visibility checkbox stay bidirectionally synchronized.
3. To compare spectra at two delays, set the first delay in the **`t:`** field, click **+ Retain** in the lower-left spectrum toolbar (or press `Ctrl+S` / right-click **Retain Current Spectrum** / **Curves → Retain Current Spectrum (Ctrl+S)**), then set the second delay.

To compare decay shapes or spectral line shapes, use the split **Norm | ▾** button on the kinetics or spectrum toolbar (or **Curves → Normalize Kinetics / Normalize Spectra**): click **Norm** to apply or re-apply normalization directly using the remembered rule (defaults to **At Selected Time / Wavelength** while **preserving physical sign**, keeping GSB at `-1` and ESA at `+1`); clicking **Norm** again re-applies rather than clearing. Click **▾** (or right-click **Normalize**) to switch between **At Selected Time / Wavelength**, **Peak in Visible Range**, **Peak (Full Range)**, **Custom Window / Range...**, toggle **Flip negative to +1**, or click **Clear Normalization** to cancel normalization. Choosing a mode in **▾** applies immediately and remembers your choice for subsequent one-click re-application (for example after moving the selected time/wavelength). If legend entries are selected, normalization targets only those selected visible curves; otherwise it applies live to all visible curves (including crosshair sweeps and live Avg previews). Activating normalization keeps the X limits unchanged, auto-fits the Y axis, and restores the previous Y view on **Clear Normalization**.

### 3. Export results and save your project

| To | Use |
| --- | --- |
| Put the displayed plot in a report or send to Origin | Use **File → Export Figures & PPT** to save heatmap/kinetics/spectrum images (PNG/PDF/SVG) or export 3-plot slides to PowerPoint; use **File → Send to Origin** to send matrices or curves directly to Origin; or right-click a plot and choose **Save Plot as PNG...** / **Copy Plot Image to Clipboard** (also under **Edit → Copy Plot Image**). |
| Export values from the current trace or spectrum | Choose **File → Export Data to CSV → Export Current Kinetics to CSV...** or **Export Current Spectrum to CSV...**, or copy TSV data from **Edit → Copy Data to Clipboard (TSV)**. To copy a specific retained trace, double-click its legend entry to copy immediately, or right-click it and choose **Copy This Curve**; press `Delete` to remove selected legend curves, or use **Curves → Remove / Hide Curve** and the clear actions. |
| Export the full data matrix | Select (or right-click) the dataset in the lower-right list and choose **Export Full Dataset to CSV…** or **File → Export Data to CSV → Export Full Dataset Matrix...**. |
| Start fresh or resume your work later | Choose **File → New / Clear Project** to clear and start fresh, or **File → Save Project (.tas)** (`Ctrl+Shift+S`) / **File → Save Project As...** (`Ctrl+Alt+S`) to save a `.tas` project. Reopen via **File → Open Project (.tas)...** (`Ctrl+Shift+O`), drag-and-drop `.tas`, or **File → Open Recent**. Unsaved-changes prompts protect against accidental loss. Keep the original CSV or UFS files and preserve their paths relative to the `.tas` file when sharing. |

## Working with your own data

### Subtract the background and correct chirp

1. Select the dataset in the lower-right list—you can **right-click any dataset row** for direct in-place actions (**Background Correction…**, **Chirp Correction (T0)…**, **Time Zero Correction…**, **Smooth Data…**, **Difference & Polarization…**, expand/collapse group, **Operation History…**, **Export CSV…**, or delete)—or work top-to-bottom in the **Process** menu (**Process → Background Correction...** first) to subtract a pre-pump baseline. Choose either **Time Window** (recommended, e.g., `t ≤ -0.5 ps`, safe across files with different time grids) or **First N** spectra, and pick an estimator: **Mean**, **Median**, or **3σ Clipped** (robust against cosmic rays or single-frame spikes). Inspect the dual background/residual preview, then click **Apply**.
2. To correct for wavelength-dependent time zero, select the dataset and click **Chirp...** next to **Open file** in the lower-right panel (or right-click the dataset row / open **Process → Chirp Correction (T0)...**). Start with **Auto Chirp**. **Half-Peak Fit** and **Noise-Jump Fit** provide manual threshold controls. If the fitted chirp curve looks off, fine-tune the fit parameters or use **Manual Fit** (or **Process → Manual Chirp Fit (T0)...**) to pick points yourself. Review the fitted curve and use **Preview** to inspect the corrected result, then click **Apply**. **Use the tool as an aid and judge for yourself whether the correction makes sense. If your supervisor tells you off for a bad correction, that's on you.**
3. Select the processed dataset in the lower-right list and inspect the signal around time zero in the heatmap. Use **Edit → Operation History...** (or right-click the dataset row) to review the processing steps. Press `Ctrl+Z` or choose **Edit → Undo** (`Ctrl+Y` / `Ctrl+Shift+Z` to redo).

#### Auto Chirp

Keep **Auto signal → Inverse first** and click **Auto Chirp**. The detector starts with **Sample edge** unless a quick scan finds short peaks moving across wavelengths. If the first method lacks support, it tries the other. Check the method and wavelength range in the status line.

- **Inverse first** accepts an inverse-power curve when it passes blocked validation and stability checks. Otherwise it compares quadratic, cubic and smooth spline models. Select **Inverse** to fix the model. Changing only the model reuses local timing measurements.
- For dense spectra with adequate signal, the detector samples candidate wavelengths first and fills in the remaining candidates if the fit is unstable. **Diagnostics** reports the sampling count. Correction still covers all wavelengths.

- **Artifact peaks** tracks signed extrema within ±3 ps. Wavelength bins suppress noise while retaining one-frame peaks. The count refers to independent spectral bins. Explicit peak mode reports failure if the ridge is unreliable.
- Use peaks for **relative chirp**. Inspect the raw map for changes of lobe or polarity. For a symmetric positive/negative pair check the zero crossing with a matched bipolar reference. Wavelength-dependent changes in shape may bias peak times.
- **Sample edge** needs a quiet baseline and at least six usable wavelengths. Background estimation leaves the source unchanged. Green circles indicate strong observations, amber triangles weak ones and red crosses rejected candidates. **Diagnostics** reports residuals and the spread across omitted bands, which excludes systematic bias.

Enter ranges such as `500-515, 620-630` under **Exclude (nm)** and refit. Exclusion affects calibration only. All wavelengths are corrected, using endpoint shifts outside the fit range (dashed lines). Compare **Raw** and **Preview** before applying.

For a matched blank, select **Reference peak** for a Gaussian or **Bipolar reference** for a Gaussian derivative. Check the signal shape before applying. **Batch Apply Chirp** keeps the reference shape fixed. Enable **Estimate one offset per file** only for a shared prompt sample response. Otherwise the offset can remove real kinetic delays. Inconsistent files are reported separately.

### Apply a reference chirp to multiple files

Fit and apply a chirp correction to the reference file, then open **Process → Batch Apply Chirp...** (full recorded recipes are under **Process → Pipeline Recipes**).

1. Select the fit under **Reference chirp**. Click **Add selected** to include source files selected in the main window, or click **Add files…** to choose files from disk.
2. If a file needs its own background subtracted first, check **Subtract** in that row and set **First N**. To use the same number of initial spectra for every file, set the number and click **Subtract first N for all**.
3. Check **Add to project** to add the results to the dataset list, or check **Export CSV** to write them to a folder. Click **Apply Chirp** and review the result counts.

### Average over a range

- **Interactive shaded-band averaging**: Click **Avg** on the spectrum or kinetics toolbar (or open **Analysis → Average Wavelength Kinetics... / Average Time Spectrum...**), drag the shaded band on the plot to preview the averaged trace live on the orthogonal plot, refine bounds in the inline bar, press `Enter` or click **Retain** to keep it, or press `Esc` to exit.

### Copy analysis data to Excel or Origin

Open **Copy data** in an analysis dialog, choose a dataset and paste with Ctrl+V. In the power results, multiexciton by-power table and polarization lifetime table, **Ctrl+C** copies just the selected rows. Menu actions copy the full requested dataset. Both include headers.

| Dialog | Available data |
| --- | --- |
| Power Dependence | Acquisitions and excitation, grouped means and residuals, visible kinetics, normalized traces, spectra, fit curve and parameters |
| Multiexciton / Auger | Current or all fitted curves, results by power, lifetimes and parameters, plus populations and component spectra for cascades |
| Difference and polarization | Current kinetics, spectrum and full output matrix with the active scales and output mode |
| Relative time zero, noise and polarization decay | Current or all traces, errors, lifetimes, amplitudes and residual matrix |
| Compare Heatmaps | Cursor readings, kinetics and spectra at the cursor, or an individual sample matrix |

For one point per power, choose **By power, fit and residuals**. This combines repeats and includes hidden acquisitions marked for fitting. Choose **Acquisitions and excitation** to inspect individual measurements.

- **Axes**. Tab-separated data retain physical delays in ps even on a log display. Missing cells stay empty. Matrices use wavelength rows and delay columns.
- **Units**. Difference and heatmap comparison windows follow the displayed units. Power, multiexciton and polarization fitting windows copy ΔA traces in mOD and export CSV data in OD. Spectral integrals include a factor of nm. P and r are dimensionless. Check headers and unit columns for fitted parameters.
- **Saving**. Use CSV with metadata or save a `.tas` project to keep fit settings. Power analysis reruns from source data. Polarization replay rebuilds the matrix and keeps the applied fit summary.

### Difference and polarization

**Kinetics** opens with four linked plots. Drag across the spectrum to select a band, the difference trace to average a time window, or the channel traces to mark a common tail for calibration. In circular or linear mode, drag over P or r to select the fit window and click **Fit**. Check the residuals and reference time. Right-click a plot to copy data, save PNG or send data to Origin.

Use **Maps** for rectangular calibration regions and sensitivity checks. **Wavelength dependence** plots lifetimes, amplitudes and contrast at the model reference time. Click a point to inspect its trace. Choose independent fits to examine lifetime variation across wavelengths.

1. Select two files with `Ctrl`, then right-click **Difference & Polarization**. The default is `aA − bB`. Check the file names. Use Co then Cross for circular TA, parallel then perpendicular for linear TA. **Swap A/B** resets gains and windows and uses the new A grid. Grid alignment does not correct time zero or chirp.
2. If the two signals should coincide in a particular late-time bleach region, choose **Draw ROI** and drag on any map or **Enter limits** in nm and ps. Pick **Ratio of means** or **Least squares**, then **Calibrate B**. Skip calibration if the difference may persist. The footer shows the number of paired samples and residual statistics.
3. Type gains or fine-tune with the wheel, arrow keys or B slider. **Sensitivity** switches to difference kinetics and compares b with two variations (default ±1%, preview only). **Profiles** sets wavelength and delay windows.
4. With `X = aA` and `Y = bB`, select difference, sum or average. Circular TA adds `P = (X − Y)/(X + Y)`. Linear TA adds `r = (X − Y)/(X + 2Y)` and the isotropic signal `(X + 2Y)/3`. P and r are dimensionless. Absolute denominators at or below the cutoff are masked. Auto 3σ uses the selected band's pre-pump denominator noise as a common cutoff. With fewer than three valid pairs it falls back to 0 mOD with a warning. Uncheck Auto to enter a cutoff. Window profiles average both channels on paired samples before forming the ratio.
5. **Add Result to Project** adds the full output matrix. Save a `.tas` project to retain provenance and final gains. CSV preserves numeric values only. Reimporting it will not identify P or r.

### Relative time zero, noise and polarization decay

Open **Difference & Polarization**, select Circular or Linear TA and check the channel order, background and chirp. Open **T₀ / Noise / Fit**. Normal mode also provides alignment and noise estimates.

1. **Alignment & noise** uses the trace or band selected in the comparison. Choose a clear common onset, specify the time window on A and the maximum lag, then click **Estimate T₀**. Check the preview. Enter +0.2 ps if B arrives 0.2 ps later. The proposed shift applies to all wavelengths. Avoid automatic alignment when the channels have different physical onsets.
2. Choose **Apply to comparison** before recalibrating B. A shift clears the previous calibration record and retains the numeric gains. Swapping inputs resets the shift. Cancel discards unapplied changes.
3. Select at least three paired negative delays for noise estimation. Error bars show first-order ±1σ. **Use 3σ** sets one common cutoff from the denominator noise of the preview trace. First-order propagation is unreliable near zero denominators.
4. In **Fit settings**, select the window and one, two or three exponential components. Leave the seeds blank or enter one distinct positive lifetime in ps per component, separated by commas. Amplitudes may have either sign. The offset defaults to zero. Each row requires at least `2 × components + 3` valid distinct delays, plus one for a fitted offset. Without IRF, start after the response.
5. For the onset region, enable **Gaussian IRF**, enter a measured FWHM and the IRF center in ps. The editable 0.15 ps value is a placeholder. Each channel is convolved before forming P or r. Population τ = 0 models a common step. A positive value specifies a known exponential population lifetime.
6. Press **Fit** or **Stop**. Start with one exponential, inspect the residuals, local standard errors and warnings before adding components. The contrast lifetime alone cannot identify a spin mechanism.
7. **Check sensitivity to T₀.** Export the result, then move the fit start past the instrument response and refit with all other settings unchanged. If the lifetimes change by much more than their local standard errors, check T₀, the IRF and the channel onsets. Local standard errors exclude alignment uncertainty. A fast component may be hard to resolve if it has already decayed by the later start.

| Selection | Interpretation |
| --- | --- |
| Current trace / band average | Average both channels on paired samples before calculating contrast. |
| Independent lifetimes | Fit each wavelength separately to check wavelength dependence. |
| Shared lifetimes | Fit a wavelength range with shared lifetimes and separate amplitudes and offsets. |

Spectral fitting requires at least two usable wavelengths. Double-click a **Lifetimes** row for its traces. The **Residual map** shows measured minus fitted contrast against wavelength and Lin-Log time. Empty cells mark excluded or unresolved points. Inspect systematic residuals and compare with independent lifetimes. Export before switching modes to preserve each result.

**Export CSV** saves traces, errors, fits and residuals in OD and ps, indexed by wavelength for spectral fits. The first line contains JSON metadata prefixed by #. **Apply to comparison**, then **Add Result to Project** to include the summary in processing history. Repeat after changing band, gains, mode, shift or cutoff. Project replay rebuilds matrices without refitting.

### Compare samples

- Under **View → Keep When Switching Datasets**, choose the color limits, heatmap zoom, either profile’s Y range, or the active averaging interval. These choices last for the session. If a dataset does not cover the interval, the preview closes with a notice.
- Ctrl-click or Shift-click datasets, then right-click **Overlay Selected Datasets**. Extract kinetics at the current wavelength, spectra at the current delay, or averages over a wavelength or time interval. The legend identifies the sample and nearest measured coordinate. Intervals must be fully covered and contain at least one sample. Out-of-range datasets are skipped. Comparisons use the common time axis.
- **Overlay and normalize all visible curves by |peak|** divides each visible curve, including earlier traces, by its own full-range absolute peak. Signs and raw data are preserved. Press Ctrl+Z once to undo the batch. Hover over a legend entry to focus its curve temporarily.
- Select 2–6 datasets and choose **Compare Heatmaps** from the context menu or **View**. Click or drag to inspect the nearest sampled coordinates and ΔA on every map. Out-of-range readings are hidden. Double-click the plot background to reset zoom or double-click a colorbar to edit shared limits. Changes in this window leave the main plots unchanged.

### Power dependence

Use **Compare** to check the original and normalized kinetics above the spectra and power response. Drag on a trace or spectrum to select a time or wavelength range. Use **Cross section** to check the beam, fit Poisson saturation and inspect residuals and ⟨N⟩. Named beam setups and the last valid setup exclude sample σ. **Multiexciton / Auger** uses the selected powers and band. Right-click a plot to copy data, save PNG or send data to Origin.

1. Multi-select a power series and right-click **Power Dependence**, or open **Analysis → Power Dependence** and import CSV or UFS files. Without a multi-selection the dialog includes all project ΔA datasets. Removing a row leaves the source untouched.
2. Check the power column. Double-click to enter a meter reading such as `0.2 mW` or `200` (µW). Resolve blank or ambiguous powers. **Show** controls visibility of individual traces and points. **Use** controls inclusion in group statistics and fitting.
3. Under **More settings → Process**, optionally subtract a common raw-delay background and apply chirp coefficients. The per-file T₀ is subtracted last. Avoid applying corrections twice.
4. For a 1 ns bleach, set both delay bounds to 1000 ps, choose a band and check **Bleach as −ΔA** under **More settings → Signal**. Click a trace or spectrum to pick a delay or wavelength. Shift-click to extend the interval. Single points use the nearest sample within coverage. Windows use enclosed samples without extrapolation. Check actual ranges in the table. The time-averaged spectrum provides the band mean, signed peak of greatest magnitude or wavelength integral.
5. In **Fit**, select at least three distinct meter readings. Check the low-power linear range before fitting saturation. Each group mean has equal weight. Error bars show sample standard deviations across replicates. Log–log display hides nonpositive values without changing the linear-space fit. Normalization affects only the upper right plot.
6. **Saturation** returns P₀ directly. **Poisson saturation** requires pump wavelength, pulse rate, radius and transmission in **Beam**. Use the duty fraction only for an uncorrected reading that includes chopper off time. Enter 1/e² intensity radii for Gaussian beams. Probe weighting averages local excitation probabilities over concentric circular beams.
7. Inspect the **Results table**. A manual or fitted σ enables ⟨N⟩ and Poisson probabilities. P(≥2) includes P(2). Check that the signal tracks the fraction excited at least once and compare σ in adjacent delay windows. Local standard errors exclude calibration and model uncertainties.
8. **Export CSV** writes a JSON comment followed by per-file data and group statistics. Plots use mOD, fits and CSV use OD, and spectral integrals include a factor of nm. Click **Add to project**, close the dialog and save the `.tas` file. Select a saved series at the top to recompute it from the sources.

### Multiexciton kinetics and Auger lifetime

Set the band and power limits, include the positive powers to analyze and open **Multiexciton / Auger**. The dialog uses signed ΔA traces after background, chirp and per-file T₀ corrections. It averages repeats at each power and uses the band mean by default. The scalar delay, bleach sign and display normalization do not affect this fit.

| Mode | Procedure |
| --- | --- |
| Single subtraction | Choose a weak reference and a higher target. Set a tail after the fit window with at least two common points where only a clear single-exciton signal remains. Leave Scale × at 1 for least-squares matching. Fit the difference to obtain an apparent XX lifetime. |
| Shared XX lifetime | Include at least two powers above the reference. Each has its own scale and amplitude. Compare the dashed shared lifetime with individual fits and their standard errors. Double-click a **By power** row to inspect residuals. |
| Cascade | Supply beam parameters and σ in the power dialog. A Poisson fit takes precedence over manual σ. Enter 2–5 seeds in X, XX, XXX order, e.g. `1200, 100, 20` ps. Cover the slow decay. **Resolve spectra** fits a separate response per wavelength. **Refine σ** requires three or more powers. |

The preview marks the fit window in blue and the tail in orange. Exclude unmodeled cooling. Zero IRF FWHM disables convolution and requires a fit starting at or after time zero. The cascade folds higher initial populations into the top state. If the excess exceeds 2% at any power, add a state or lower the maximum power. With IRF enabled, plots and CSV show convolved populations. The table reports the initial Poisson probabilities before convolution.

Check sensitivity to the reference and time windows. Standard errors are local estimates conditional on calibration. Subtraction excludes uncertainty in the reference and scaling. For an Auger estimate, use an independent **biexciton** QY or radiative lifetime. The rate is (1 − QYXX)/τXX − kOther or 1/τXX − 1/τᵣ,XX − kOther. A zero other rate assigns all nonradiative losses to Auger. Leave **Total lifetime only** selected if no independent measurement is available.

Use **Export CSV** for settings, data, fits and residuals. Use **Add to project**, close the dialogs and save the `.tas` project. Select the saved entry in the power dialog to rerun it.

### Fit a kinetics trace

1. Click **Fit** in the upper-right kinetics toolbar (or open **Analysis → Kinetics Fit…**), or right-click the trace in the legend and choose **Fit This Curve…**. The window supports current, retained, wavelength-averaged, and peak-tracking traces. Check the source and physical unit before fitting.
2. Enter the start and end delays or drag the range boundaries on the plot. For a pure exponential fit, select the decay after excitation. With the sample CSV, try **2–100 ps** at **550 nm**. Use **Add exclusion** to omit intervals affected by artifacts.
3. In **Parameters**, select one to three exponentials and enable a constant background if needed. Click an initial value or bound to edit it. By default, t₀ is fixed at the start of the fit range. Clear a manually entered t₀ to follow the start again. To fit the rising edge, enable Gaussian IRF convolution and enter the calibrated FWHM in ps. To fit t₀ as a free parameter, enable IRF or fix at least one nonzero amplitude. Use **Preview parameters** before running **Fit** or **Compare 1–3** (`Compare 1–3` grouping persists in `.tas`).
4. Select a model in the lower-left curve fits list to see its curve, residuals, and formula with fitted values. When multi-exponential amplitudes share the same sign, the parameter table reports amplitude shares plus amplitude-weighted $\langle\tau\rangle_{\text{amp}}$ and intensity-weighted $\langle\tau\rangle_{\text{int}}$ lifetimes with propagated standard errors. Select multiple curves and click **Batch Fit Selected…** to populate the **Summary Table** tab (with **Copy Table** TSV and **Export Summary CSV**).
5. Use **Overlay** to show or hide the fitted curve on the main plot (also rendered in PNG/PDF/SVG/PPT exports), **Copy Plot** / **Save Figure…** for 300 DPI composite figures, **Export CSV** for point-by-point values, or **Send to Origin**. Fits are saved in `.tas` projects automatically via **File → Save Project (.tas)**.

### Fit shared lifetimes across wavelengths

1. Right-click the heatmap and choose **Global Fit…**, or open **Analysis → Global Fit…**. The fit uses the common time grid and signal unit of the heatmap's dataset. Check the source and time and wavelength ranges, and exclude artifact bands or delays as needed. Toggle **SVD Preview** before fitting to inspect the singular-value scree plot and cumulative explained variance for rank selection.
2. Choose one to three shared lifetimes. Enable a constant background if each wavelength needs its own offset. Set the fixed `t₀` to the calibrated time zero. For the rising edge, enable Gaussian IRF convolution and enter the calibrated FWHM in ps. For a decay-tail fit, select a range at or after `t₀`.
3. Click **Fit** for the selected model or **Compare 1–3** to compare models on the same selection. Switch between **DADS** (parallel model), **EADS** (sequential $S_1 \to S_2 \to \dots \to \text{GS}$ model), and **Species c(t)**, and click a wavelength on the residual heatmap to inspect its measured trace, fit, and residuals.
4. Export DADS/EADS CSV, **Copy Plot** / **Save Figure…**, or **Send to Origin**. Fits are stored compactly in `.tas` (Schema v2) and reconstructed losslessly on reopen.

### Track dynamic peak shift and FWHM

1. Open **Analysis → Peak & Shift Tracking…** (modeless dialog synced with the active dataset).
2. Set the wavelength window in the left panel or drag the shaded wavelength band directly on the preview heatmap. Choose polarity (**Positive Peak (ESA)** or **Negative Peak (GSB / SE)**) and sub-pixel method (**Parabolic**, **Centroid**, or **Discrete**).
3. Enable **Auto SNR baseline** ($N\sigma_{\text{base}}$ from negative delays) or set a manual amplitude threshold to mask low-SNR regions to `NaN`. The lower panels display peak position (`nm` / `eV`) and FWHM (`nm` / `meV`) over `Lin` / `Log` / `Lin-Log` delay time.
4. Pick an observable (`Peak λ (nm)`, `Peak ΔE (meV)`, `Peak E (eV)`, `FWHM (nm)`, or `FWHM (meV)`) and click **Fit Peak Shift Kinetics…** to send it straight into the single-curve kinetics fit dialog (with constant background enabled by default and proper physical units) to extract $\tau_{\text{shift}}$. Use **File → Save Project (.tas)** to save the fitted results into your `.tas` project. The dialog also supports **Export CSV…**, **Copy Plot** / **Save Figure…**, and **Send to Origin**.
