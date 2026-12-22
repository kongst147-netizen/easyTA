---
name: easyta-workflow
description: Human-in-the-loop transient absorption (TA) data processing workflow using easyTA via CLI (`easyTA ctl` / `easyTA batch`) or MCP (`ta_*` tools). Defaults to single-pass zero-Qt `batch preview` with Red-Flag quality gates, public default 7-snapshot report template (`X=Wavelength, Y=Delay`, every participating dataset plotted, `A_i (%)` amplitudes, long-tail post-relaxation normalization), stop-before-export, default dual-location portable report export, and temp cleanup; also supports interactive preview-first GUI dialogs.
---

# easyTA Interactive & Batch Workflow SOP

Use this skill whenever the user asks to process transient absorption (TA) data (`.csv`, `.ufs`, or `.tas` project files) with `easyTA`.

## Command Invocation

- **Interactive GUI control (CLI)**:
  - Repo source: set `PYTHONPATH=<repo_root>/src` first (required so `BridgeClient.launch_gui()` can import `ta_analyzer`), then run `.venv\Scripts\python.exe -m ta_analyzer ctl ...` (or `.venv\Scripts\python.exe main.py ctl ...`)
  - Packaged exe: `easyTA.exe ctl ...`
- **Headless bulk batch & single-pass snapshot preview (CLI, no GUI)**:
  - Single-pass snapshot preview (recommended default, zero raw-dir writes): `.venv\Scripts\python.exe main.py batch preview <inputs...> --snapshot-dir <temp_dir> [--fit-exciton] [--fit-spin]`
  - Bulk batch processing: `.venv\Scripts\python.exe -m ta_analyzer batch run ...`
  - Review flagged items: `.venv\Scripts\python.exe -m ta_analyzer batch review-list <batch_summary.json>`
- **MCP tools** (when connected to `easyTA mcp`):
  - Core workflow & view (13): `ta_open_data`, `ta_get_state`, `ta_inspect_dataset`, `ta_background`, `ta_crop`, `ta_chirp`, `ta_polarization`, `ta_set_view`, `ta_open_dialog`, `ta_workspace_action`, `ta_capture_view`, `ta_export_workflow`, `ta_batch_run`
  - Modeling & external export (5): `ta_average_curve`, `ta_fit_kinetics` (`scope: single|global`), `ta_fit_spin`, `ta_analyze_advanced` (`kind: peak_tracking|power|multiexciton`), `ta_export_external` (`target: pptx|origin`)
- **View, dialog & analysis CLI (`ctl`)**:
  - `ctl view`, `ctl crop`, `ctl smooth`, `ctl t0`, `ctl dialog`, `ctl avg`, `ctl fit-kinetics`, `ctl fit-global`, `ctl fit-spin`, `ctl peak-track`, `ctl power`, `ctl multiexciton`, `ctl export-ppt`, `ctl export-origin`

## Workflow Modes (Human-in-the-Loop)

Choose the workflow mode below. **Default to Mode A (Single-Pass Snapshot Review)** to avoid repeated CLI cold-start delays and multi-round dialog stops, while still enforcing quality gates and stopping before writing to raw source directories. Use **Mode B** when the user explicitly requests step-by-step GUI dialogs or manual Chirp picking.

### Mode A (Default) — Single-Pass Snapshot Review (`batch preview` + Red-Flag Gates + Cleanup)

1. **Intake & Plan (Stage 0)**
   - List the target folder; select **only averaged `.csv`/`.ufs` files** (skip individual `*_scanN.*` scans, `.opju`, and unrelated files, reporting every skipped file and reason).
   - When multiple averaged runs exist, select the most complete matched set by scan count/completeness (or confirm with the user), and report every skipped file and reason.
   - Propose the full processing & fitting plan concisely (selected & skipped files with reasons, BG → Chirp → optional Polarization/Difference & calibration window → Exciton/Spin fits & wavelength/time windows → temporary snapshot dir → stop before export). **Always STOP after stating the plan and wait for user confirmation before running step 2 (`batch preview`) or executing any processing/export step.** Only skip this confirmation pause if the user explicitly asks to execute immediately without confirmation (e.g., "skip confirmation / run directly").
2. **Single-Process Preview Run (Zero Raw-Dir Writes, Self-Contained)**
   - Run **one** zero-Qt process using `batch preview` and write all temporary outputs strictly into a scratch/temp directory (`<temp_dir>`, never inside the raw data folder):
     ```powershell
     .\.venv\Scripts\python.exe main.py batch preview <inputs...> --snapshot-dir <temp_dir> [--mode circular|linear|normal|none] [--fit-exciton] [--fit-spin]
     ```
   - **Self-contained packaging invariant**: `batch preview` / `core/review_snapshot.py` uses pure `matplotlib.figure.Figure` + `FigureCanvasAgg` (zero `PySide6`, zero `matplotlib.pyplot`, bundled `DejaVu Sans`, writable `MPLCONFIGDIR` fallback, registered in `packaging/main_onedir.spec`) so packaged `easyTA.exe` works without any external Python environment.
   - **Public default snapshot template (`01`–`07`, customizable by users)** — all 2D heatmaps strictly follow `easyTA` GUI orientation (**`X = Wavelength (nm)`, `Y = Delay (ps)`**, never transposed); always visually inspect generated PNGs via `read_file` before presenting to catch clipped titles, overlapping legends, or axis errors:
     - `01_background.png`: **ONLY** overlaid selected pre-zero background spectra + subtracted curve per channel.
     - `02_chirp.png`: dispersion fit + Before Chirp 2D (with fitted $t_0(\lambda)$ curve) + After Chirp 2D (`t = 0` dashed line).
     - `03_ta_overview.png`: **every participating dataset** (distinct filename tokens + role such as `Co`/`Counter`) plus combined `Total TA (avg)` when paired — each as its own `2D TA map + overlaid time-sliced spectra` row.
     - `04_exciton_fit.png`: dedicated exciton decay + fit + residuals, with `τ_i (A_i%)`, `⟨τ⟩_amp`, `⟨τ⟩_int`, BIC, and RMSE cleanly placed in multi-line headers (never floating text boxes overlapping data).
     - `05_circular_spectra.png`: **ONLY** 2 panels — early-delay spectra (`Co`, scaled `Counter`, `Difference`, `Cal band`) + `Difference` 2D heatmap.
     - `06_circular_norm_kinetics.png`: multi-wavelength `Co` vs scaled `Counter` kinetics across characteristic features with the post-relaxation `Cal window` shaded (default heuristic: `100 ps – t_max` when `t_max >= 200 ps`, override via `--calibrate-region` for other timescales).
     - `07_spin_fit.png`: `Spin P(t)` & `Circular Diff Δ(t)` fits + residuals, with `τ_i ± SE (A_i%)` (including `+`/`-` sign when mixed-sign) in multi-line headers.
   - Also writes `preview_summary.json`, `preview_workflow.tas` (resumable checkpoint), and temporary 1D fit CSVs in `<temp_dir>\fits\`.
3. **Automatic Quality Gates (Red-Flag Circuit Breaker)**
   - **Green / Yellow (continue through all stages, stop before export)**:
     - Examples of **Yellow** (do not interrupt mid-run; flag prominently in review): BG `t_max > -0.05 ps`, narrowband Chirp `quality == "review"` with low active-band RMS (`<= 50 fs`), `scale_b` deviating `> 10%` from `1.0`, late-delay `scale_b` drift `> 2%`, or fit correlation warnings.
     - **Document first, concise chat summary (do NOT dump full report into chat)**: After inspecting `01`–`07` PNGs via `read_file`, **first** write the full review report as a Markdown artifact/document with **embedded** `01`–`07` figures (copy PNGs from `<temp_dir>` into the conversation artifact directory so they render inline; use relative `figures/*.png` in final exported copies) following the **public default report template** (customizable by downstream users): **concise Gate Summary at the top** → **clean snapshots (`01`–`07`) with core fit numbers in physical order** → **detailed diagnostic & full model-comparison tables in the bottom appendix** (exact model orders, `τ ± SE`, amplitudes, **amplitude percentage `A_i (%)`**, `⟨τ⟩_amp`/`⟨τ⟩_int`, overall + time-segmented residuals, `R²`, AIC/BIC).
     - In the **chat window**, output **only** a brief numbered summary linking to that report document:
       1. Background subtraction status (normal / flagged + brief note)
       2. Chirp correction status (normal / review, RMS, any local kink/anomaly)
       3. Polarization / normalization status when paired (`scale_b`, drift warning if any)
       4. Key fitted lifetimes (model order, `τ1`, `τ2`, …, `⟨τ⟩_amp`/`⟨τ⟩_int` for exciton and spin)
       5. Any other anomalies/warnings encountered during correction or fitting (e.g., power mismatch, `unresolved` or degenerate models)
     - **STOP and ask the user to approve export or request targeted adjustments.**
   - **Red (halt immediately at failing stage)**:
     - Triggered on BG failure / empty window / huge residual baseline, Chirp failure or RMS `> 50 fs` (or spline RMS `> 35 fs`), non-finite or out-of-bounds `scale_b` (default outside `[0.5, 2.0]`), or zero converged fits.
     - Exit code is `2` (`gate_status == "red"`, `stopped_at == "<stage>"`). Display snapshots generated up to that stage + exact cause, and offer GUI recovery via `ctl open "<temp_dir>\preview_workflow.tas"`.
4. **Targeted Re-run or Final Export + Temporary Snapshot Cleanup**
   - If the user adjusts any parameter (e.g., `--bg-t-max -0.2`, `--chirp-exclude 500-515`, `--calibrate-region ...`, `--spin-window 0.2 50`), re-run `batch preview` and refresh the snapshots.
   - Once approved, follow **Stage 4** (Mode A headless export from `preview_workflow.tas` with exact SHA-256 replay verification, portable `figures/` + `fits/` processing report, dual-location `processed/` mirror, and post-export verification) — never overwrite raw source files.
   - **Delete `<temp_dir>`** (and any local staging directory) once final export is verified or the user finishes review without saving, confirming `Test-Path` is `False`.

### Mode B — Step-by-Step Interactive GUI Dialogs (`ctl` Preview-First)

When the user explicitly asks for step-by-step GUI dialogs or manual tweaking (e.g., manual Chirp picking), **NEVER run multiple mutating `ctl` steps back-to-back without stopping for user confirmation.** Default to **preview-first** (`apply=False`, `show_dialog=True`) at every stage so the user inspects each dialog preview on screen before committing.
- If the user explicitly authorizes running straight through a named stage (e.g., "run through Stage 3"), execute only up to that stage, still stop before `export`, and report the full diagnostics for every stage.

### Stage 0 — Open & Inspect
1. Call `ctl open <paths...>` (or `ta_open_data`). This launches or focuses `easyTA`.
   - When a folder contains both averaged files and individual scans (`_scan1`–`_scanN.ufs`), open **only the averaged files** by default and tell the user which individual scans / unrelated project files (e.g. `.opju`) were skipped.
2. Report dataset summary: node IDs, shape (`wavelengths × delays`), wavelength/time range, negative-delay count, pre-zero baseline mean/RMS (mOD), NaN fraction, and any `suggested_pairs` (Co/Cross or Parallel/Perpendicular).
3. Propose the exact processing sequence and **STOP — wait for user approval to proceed**.

### Stage 1 — Background Subtraction
1. Call `ctl bg` (WITHOUT `--apply`) or `ta_background(..., apply=False, show_dialog=True)`.
   - Default to `time_window` + `trimmed_3sigma` when negative delays exist; otherwise `first_n`.
2. Report the diagnostics: selected frame count, time span, 3σ outlier count, before/after baseline mean & RMS (mOD), and exact parameters.
3. **STOP and ask the user to review the Background Correction dialog.**
   - If the user says "looks good / ok / 同意": call `ctl session state` (to detect if they tweaked anything manually) then call `ctl bg --apply` (WITHOUT overriding params unless requested so manual dialog tweaks are preserved!).
   - If the user asks for different settings: re-run preview (`apply=False`) with the updated parameters and stop again.

### Stage 2 — Chirp Correction
1. Call `ctl chirp` (WITHOUT `--apply`) or `ta_chirp(..., apply=False, show_dialog=True)`.
2. Report diagnostics: `quality` (`good` or `review`), `signal`, `model_kind`, `rms_fs` / `rms_ps`, `bounds_nm`, `count/total`, `coverage`, and `max_gap`.
   - **Do NOT blindly exclude bands near the pump wavelength** during resonant excitation — verify whether the peak is a genuine TA bleach before excluding it.
   - If `quality == "review"`, explain the exact cause (e.g., partial coverage, large gap, spline model, or high RMS). For narrowband emitters, low full-array coverage can still yield a reliable low-RMS fit across the active band; report both metrics clearly.
3. **STOP and ask the user to review the Chirp Correction dialog** (they may adjust excluded bands or pick manual points).
   - Once approved: call `ctl chirp --apply` (leaving out overrides if the user edited the dialog manually).
   - If multiple datasets share the same chirp, ask before passing `--batch-nodes` (and optional `--ref-offset`).

### Stage 3 — Polarization / Scaled Difference (Optional)
Run only when paired channels exist (`Co`/`Cross`, `Parallel`/`Perpendicular`, or waveplate-angle pairs) or the user asks for difference/polarization/anisotropy:
1. If filenames use waveplate angles instead of `Co`/`Cross` and `suggested_pairs` is empty, infer `Co` (stronger early-delay main bleach) vs `Cross` (weaker) from the spectra and state the evidence explicitly.
2. Call `ctl polarization --a <node_a> --b <node_b> --mode <circular|linear|normal>` (WITHOUT `--apply`).
   - Prefer `--calibrate-method least_squares` over `mean` for bipolar spectra (bleach + PIA) so opposite signs do not cancel in the sum.
   - `batch preview` defaults to the post-relaxation long-tail window (**`100 ps – t_max`** when `t_max >= 200 ps`, or `max(0.4 * t_max, 0.2) – t_max` for shorter scans) with `least_squares` so long-tail data is fully utilized, paired with multi-window drift diagnostics. Users should override `--calibrate-region` when their material's polarization relaxation or exciton decay occurs on a different timescale.
   - Explain the trade-off between `polarization` / `anisotropy` (denominator `threshold_od` masks low-signal pixels as `NaN`, increasing `nan_ratio`) and `difference` (no division, retains the full valid 2D matrix). Prefer `difference` when the user wants an unmasked 2D heatmap.
3. Report `scale_a`, `scale_b`, `t0_b_ps`, `threshold_od`, `resampled`, `nan_ratio`, and any calibration `residual_stats`.
   - When normalizing to a post-relaxation window, check both multi-band residual consistency (per-band optimal `scale_b` and residual RMS vs pre-zero noise floor) and whether the late-delay difference drifts monotonically over time (e.g., fluence/Auger mismatch when `scale_b` departs noticeably from `1.0`).
4. **STOP and ask the user to review the dialog preview.**
   - Once approved: call `ctl polarization --a <node_a> --b <node_b> --apply`.

### Stage 3.5 — View Cleanup (Optional, Non-Destructive)
Before visual review or PPT export, offer to hide extreme white-light probe-edge noise without mutating data matrices:
- Use `ctl view --wl-range <LO> <HI> --color-preset visible_symmetric_robust` or `ctl crop --view-only --auto-edge-noise` (plus robust colorbar levels) so edges do not compress the colormap or spectrum Y-scale.

### Analysis — Kinetics & Spin Dynamics Fitting
Whenever running `ctl fit-kinetics`, `ctl fit-global`, or `ctl fit-spin`:
1. **Always state the exact model order** (`1-exp` / `2-exp` / `3-exp`, with or without offset / IRF) in tables, prose, and exported filenames — never report bare `τ` without the order.
2. **Always include amplitude percentages `A_i (%)`, residuals, model-selection metrics, and average lifetimes** alongside `τ ± SE` and amplitudes:
   - Whenever reporting multi-exponential lifetimes (exciton, spin `P(t)`, circular difference `Δ(t)`), always show **amplitude percentage `A_i (%) = |A_i| / Σ|A_j| × 100%`** (with explicit sign tag `+`/`-` when amplitudes have mixed signs).
   - For multi-exponential `fit-kinetics`, report `⟨τ⟩_amp ± SE` and `⟨τ⟩_int ± SE` (from `average_lifetimes`). Note that mixed-sign amplitudes (rise + decay) leave weighted average lifetime undefined, and `fit-spin` / `fit-global` do not compute it automatically.
   - Overall residual mean, RMSE, max `|res|`, $R^2$, AIC / BIC (compare `1-exp` vs `2-exp` explicitly when assessing fit order). Keep AIC/BIC source consistent in tables (`summary["aic"]`/`summary["bic"]` for `fit-kinetics`, `diagnostics["aic"]`/`diagnostics["bic"]` for `fit-spin`).
   - **Time-segmented residuals** (mean / RMS across early, mid, and late/noise windows) to expose systematic underfitting ripples or overfitting.
   - Note that `ctl fit-spin` omits the raw `residual` array from its JSON reply; compute these metrics from `core.spin.fit_joint` when evaluating models, or export the fit CSV (`--out`) which includes fitted and residual columns.
3. **Defaults & physical guardrails**:
   - Single-curve `fit-kinetics` (GUI and headless) defaults to **starting at peak magnitude `argmax |y|`** with **IRF disabled (`irf=False`)**; shift the start later (e.g., `t >= 0.2 ps`) or enable `--irf` explicitly when resonant `0–0.15 ps` pulse-overlap / coherent / optical Stark effect (OSE) spikes are present.
   - When late-delay drift is present, keep spin-fit windows inside the pre-drift region (material-dependent; override via `--spin-window`) and compare `2-exp` with vs without `offset` explicitly (since absorbing residual baseline shifts the slow `τ₂`), or re-check calibration on a narrower post-relaxation window.
   - When early-delay circular difference is bipolar/derivative-like, report `unresolved` models faithfully (e.g. `P(t)` `1-exp`), display signed `A_i (%)` for opposite-sign amplitudes, and suggest checking an alternative monotonic spectral band visible in `06_circular_norm_kinetics.png` if pure spin decay is desired.
   - Avoid fitting ratio `P(t)` / `r(t)` across a bleach/PIA zero-crossing where the denominator approaches zero (causes `|P| > 1` or `unresolved`); shift the wavelength band off the crossing or fit `difference` with `fit-kinetics`.

### Stage 4 — Final State Sync, Default Portable Export & Cleanup
1. **Before exporting**:
   - **Mode A (headless from `preview_workflow.tas`)**: replay `pipeline` with `apply_pipeline_steps(..., check=True)` and verify every node's `verify.sha256` fingerprint matches before writing CSVs.
   - **Mode B (interactive GUI)**: always call `ctl session state` (or `ta_get_state`) before exporting to capture any final manual GUI edits or `Ctrl+Z` undo.
2. **Export footprint (dual-location portable report export is the default)**:
   - **Default (full dual-location + portable report)**: `ctl export` (or `ta_export_workflow` / `export_workflow_bundle`) with `keep_processed_copy=true`:
     - **Source directory**: `<stem><suffix>.csv` (processed 2D matrices), `<stem>_workflow.tas`, `<stem>_workflow.md`, `<stem>_log.txt`, plus `figures/` (`01`–`07` PNGs), `fits/` (1D fit CSVs), and `<sample>_processing_report.md`.
     - **`processed/` subdirectory**: mirror copies where `processed/<stem>_workflow.tas` resolves `rel_path` back to `..\<raw_file>` and `processed/<stem>_workflow.md` links back to the original raw files via both relative path and `file:///` URI.
     - **Important**: even when staging exports locally, always pass the **true final destination paths** (`<raw_dir>` and `<raw_dir>/processed/`) into `build_headless_project_payload` and `render_workflow_markdown` so relative links work out of the box without brittle string replacement.
     - **Portable processing report**: rewrite image links in `<sample>_processing_report.md` to relative `figures/*.png`, and update the header from preview-only wording to final export provenance (timestamp, output dir, raw SHA-256, replay command).
   - **Storage-conscious / tiered export (opt-in alternative)** when the user explicitly requests minimal disk usage:
     - **Compact core (< 100 KB)**: `<stem>_workflow.tas` (losslessly replays all intermediate nodes — no duplicate intermediate 2D CSVs needed), `<stem>_workflow.md`, `<stem>_log.txt`, plus 1D fit CSVs (with fitted & residual columns).
     - **Single-copy final 2D CSV**: export only the final derived node (e.g. `difference`) with `--no-processed-copy`, skipping intermediate 2D matrices.
3. **Post-export verification & cleanup**:
   - Confirm raw source `.ufs`/`.csv` SHA-256 digests are completely unchanged.
   - Verify `load_recipe_payload` + `recipe_source_paths` resolve cleanly for both primary and `processed/` `.tas` files, and confirm all `figures/*.png` referenced by any saved report exist on disk.
   - Delete workspace `<temp_dir>` and any local staging directory after verification (confirm `Test-Path` is `False`; leave chat artifact copies intact if referenced in conversation history).
   - Report concisely in chat with clickable links to the exported report and `.tas` (full per-file list & footprint inside the report or summary table), raw SHA-256 check, cleanup status, and the headless replay command (`py main.py --recipe "<tas_path>"`). Never overwrite raw source files.

## Handling Undo / Manual Edits
- If the user dislikes a committed step, call `ctl undo` (never re-open and wipe the session unless asked).
- If a step fails or needs special manual handling (e.g. manual Chirp / Manual Fit / Scaled Difference), let the user adjust and/or click **Apply** in the GUI.
- Before resuming any step after a pause, call `ctl session state` (or `ta_get_state`) so you reference the real active `node_id` and preserve manual edits in the final `_workflow.tas` and `_workflow.md`.

## Escalation to Bulk Headless CLI
Once the user validates the processing parameters and `auto_chirp` reliability on sample data:
1. Run `.venv\Scripts\python.exe -m ta_analyzer batch run <inputs...> --chirp auto` (or `--chirp ref --chirp-ref <workflow.tas> --chirp-ref-offset`).
2. Run `batch review-list <batch_summary.json>` to list items with status `review` or `failed`.
   - When a mid-pipeline step fails (e.g. `failed_stage: "chirp"` or `"polarization"`), `batch run` automatically saves `<stem>_checkpoint.tas` with all completed upstream steps (and `review-list` exposes it as `resume_target`).
3. Open **only** those flagged items via `ctl open <resume_target>` so the GUI opens straight at the saved checkpoint (e.g. already background-subtracted, waiting for manual Chirp). Once the user finishes that step, run `ctl session state` and continue downstream steps + `ctl export`.

## Execution Efficiency (Headless / Windows)

- **Batch commands into single scripts**: Windows shell cold-starts can take 14–37 s per call. Run Stage 0–3 preview as **one** `batch preview` call (writing straight to `<repo>\tmp\<run_dir>` when `python.exe` is at Low Mandatory Level), and bundle Stage 4 (`replay verify` → `stage` → `copy` → `post-export check` → `cleanup`) into one script run instead of many small shell invocations.
- **Write `.py` files instead of complex PowerShell `-c "..."` one-liners**: avoids PowerShell quote stripping and regex backslash traps (use `lambda _m: replacement` in `re.sub` when inserting Windows paths like `D:\data\...`).
- **Use verified core APIs (do not guess module names)**:
  - Load data: `from ta_analyzer.core.data import Dataset, write_dataset_csv` (`ds.times`, `ds.wavelengths`, `ds.data`).
  - Replay pipeline: `from ta_analyzer.core.pipeline import apply_pipeline_steps` — mutates `node_map` in place and returns `(created, report)` (not a dict).
  - Export bundle: `from ta_analyzer.core.workflow_export import build_headless_project_payload, render_workflow_markdown, normalize_source_records, export_workflow_bundle`.

## Troubleshooting (Windows Runtime)

- **Running from repo source without `PYTHONPATH`**: `BridgeClient.launch_gui()` already injects `<repo_root>/src` into `PYTHONPATH` when spawning `python -m ta_analyzer --bridge`, so `main.py ctl ...` works out of the box. When calling `python -m ta_analyzer ...` directly (e.g., `mcp` or `batch`), still set `PYTHONPATH=<repo_root>/src`.
- **Detached GUI exits when the shell command finishes (next `ctl` opens a blank window)**: In shells or agent runners whose job cleanup terminates detached child processes on command exit, launch `main.py --bridge` as a persistent background process (setting `TA_BRIDGE_STATE_PATH` when needed) and pass `--no-launch` (plus matching `--state-path`) to all subsequent `ctl` commands.
- **`Permission denied` writing `%LOCALAPPDATA%\easyTA\bridge.json` or external data directories**: Check whether `.venv\Scripts\python.exe` / `.runtime\...\python.exe` inherited `Mandatory Label\Low Mandatory Level` via `icacls <python.exe>`.
  - Quick workaround: pass `--state-path <repo>\tmp\bridge.json` (and `TA_BRIDGE_STATE_PATH` when starting `main.py --bridge`), stage exports inside `<repo>\outputs\<stage_dir>` **with final destination paths baked into `.tas`/`_workflow.md`**, copy to the external target and `processed\` folders from a Medium-integrity PowerShell (`Copy-Item`), verify raw SHA-256 and `.tas` resolution, then delete the staging dir.
  - Permanent local fix: `.venv\Scripts\python.exe` is only a launcher stub — set `icacls <python.exe> /setintegritylevel Medium` on **both** `.venv\Scripts\python.exe` and `.runtime\...\python.exe` (and `pythonw.exe` if used). Does not affect zipped/distributed release builds.
