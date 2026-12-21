---
name: easyta-workflow
description: Interactive human-in-the-loop transient absorption (TA) data processing workflow using easyTA via CLI (`easyTA ctl` / `easyTA batch`) or MCP (`ta_*` tools). Enforces preview-first approval at every processing step, manual GUI edit synchronization, and dual-location workflow export with source links.
---

# easyTA Interactive & Batch Workflow SOP

Use this skill whenever the user asks to process transient absorption (TA) data (`.csv`, `.ufs`, or `.tas` project files) with `easyTA`.

## Command Invocation

- **Interactive GUI control (CLI)**:
  - Repo source: set `PYTHONPATH=<repo_root>/src` first (required so `BridgeClient.launch_gui()` can import `ta_analyzer`), then run `.venv\Scripts\python.exe -m ta_analyzer ctl ...` (or `.venv\Scripts\python.exe main.py ctl ...`)
  - Packaged exe: `easyTA.exe ctl ...`
- **Headless bulk batch (CLI, no GUI)**:
  - `.venv\Scripts\python.exe -m ta_analyzer batch run ...`
  - Review flagged items: `.venv\Scripts\python.exe -m ta_analyzer batch review-list <batch_summary.json>`
- **MCP tools** (when connected to `easyTA mcp`):
  - Core workflow & view (13): `ta_open_data`, `ta_get_state`, `ta_inspect_dataset`, `ta_background`, `ta_crop`, `ta_chirp`, `ta_polarization`, `ta_set_view`, `ta_open_dialog`, `ta_workspace_action`, `ta_capture_view`, `ta_export_workflow`, `ta_batch_run`
  - Modeling & external export (5): `ta_average_curve`, `ta_fit_kinetics` (`scope: single|global`), `ta_fit_spin`, `ta_analyze_advanced` (`kind: peak_tracking|power|multiexciton`), `ta_export_external` (`target: pptx|origin`)
- **View, dialog & analysis CLI (`ctl`)**:
  - `ctl view`, `ctl crop`, `ctl smooth`, `ctl t0`, `ctl dialog`, `ctl avg`, `ctl fit-kinetics`, `ctl fit-global`, `ctl fit-spin`, `ctl peak-track`, `ctl power`, `ctl multiexciton`, `ctl export-ppt`, `ctl export-origin`

## Mandatory Human-in-the-Loop Protocol

**NEVER run multiple mutating steps back-to-back without stopping for user confirmation.**
Default to **preview-first** (`apply=False`, `show_dialog=True`) at every stage so the user inspects the dialog preview on screen before committing.
- If the user **explicitly** authorizes running straight through a named stage (e.g., "run through Stage 3"), execute only up to that stage, still stop before `export`, and report the full diagnostics for every stage.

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
   - **Do NOT blindly exclude bands near the pump wavelength** during resonant excitation (e.g., `exc@510` coinciding with a real exciton bleach peak) — verify whether the peak is a genuine TA bleach before excluding it.
   - If `quality == "review"`, explain the exact cause (e.g., partial coverage, large gap, spline model, or high RMS). For narrowband emitters (QDs/nanoplatelets), low full-array coverage can still yield a reliable low-RMS fit across the active band; report both metrics clearly.
3. **STOP and ask the user to review the Chirp Correction dialog** (they may adjust excluded bands or pick manual points).
   - Once approved: call `ctl chirp --apply` (leaving out overrides if the user edited the dialog manually).
   - If multiple datasets share the same chirp, ask before passing `--batch-nodes` (and optional `--ref-offset`).

### Stage 3 — Polarization / Scaled Difference (Optional)
Run only when paired channels exist (`Co`/`Cross`, `Parallel`/`Perpendicular`, or waveplate-angle pairs) or the user asks for difference/polarization/anisotropy:
1. If filenames use waveplate angles instead of `Co`/`Cross` and `suggested_pairs` is empty, infer `Co` (stronger early-delay main bleach) vs `Cross` (weaker) from the spectra and state the evidence explicitly.
2. Call `ctl polarization --a <node_a> --b <node_b> --mode <circular|linear|normal>` (WITHOUT `--apply`).
   - Prefer `--calibrate-method least_squares` over `mean` for bipolar spectra (bleach + PIA) so opposite signs do not cancel in the sum.
   - Explain the trade-off between `polarization` / `anisotropy` (denominator `threshold_od` masks low-signal pixels as `NaN`, increasing `nan_ratio`) and `difference` (no division, retains the full valid 2D matrix). Prefer `difference` when the user wants an unmasked 2D heatmap.
3. Report `scale_a`, `scale_b`, `t0_b_ps`, `threshold_od`, `resampled`, `nan_ratio`, and any calibration `residual_stats`.
   - When normalizing to a post-relaxation window (e.g. `t >= 100 ps`), check both multi-band residual consistency (per-band optimal `scale_b` and residual RMS vs pre-zero noise floor) and whether the late-delay difference drifts monotonically over time (e.g., `100–6700 ps` Auger/fluence mismatch when `scale_b` departs noticeably from `1.0`).
4. **STOP and ask the user to review the dialog preview.**
   - Once approved: call `ctl polarization --a <node_a> --b <node_b> --apply`.

### Stage 3.5 — View Cleanup (Optional, Non-Destructive)
Before visual review or PPT export, offer to hide extreme white-light probe-edge noise without mutating data matrices:
- Use `ctl view --wl-range <LO> <HI> --color-preset visible_symmetric_robust` or `ctl crop --view-only --auto-edge-noise` (plus robust colorbar levels) so edges do not compress the colormap or spectrum Y-scale.

### Analysis — Kinetics & Spin Dynamics Fitting
Whenever running `ctl fit-kinetics`, `ctl fit-global`, or `ctl fit-spin`:
1. **Always state the exact model order** (`1-exp` / `2-exp` / `3-exp`, with or without offset / IRF) in tables, prose, and exported filenames — never report bare `τ` without the order.
2. **Always include residuals, model-selection metrics, and average lifetimes** alongside `τ ± SE` and amplitudes:
   - For multi-exponential `fit-kinetics`, report `⟨τ⟩_amp ± SE` and `⟨τ⟩_int ± SE` (from `average_lifetimes`). Note that mixed-sign amplitudes (rise + decay) leave weighted average lifetime undefined, and `fit-spin` / `fit-global` do not compute it automatically.
   - Overall residual mean, RMSE, max `|res|`, $R^2$, AIC / BIC (compare `1-exp` vs `2-exp` explicitly when assessing fit order).
   - **Time-segmented residuals** (mean / RMS across early, mid, and late/noise windows) to expose systematic underfitting ripples or overfitting.
   - Note that `ctl fit-spin` omits the raw `residual` array from its JSON reply; compute these metrics from `core.spin.fit_joint` when evaluating models, or export the fit CSV (`--out`) which includes fitted and residual columns.
3. **Defaults & physical guardrails**:
   - Single-curve `fit-kinetics` (GUI and headless) defaults to **starting at peak magnitude `argmax |y|`** with **IRF disabled (`irf=False`)**; shift the start later (e.g., `t >= 0.2 ps`) or enable `--irf` explicitly when resonant `0–0.15 ps` pulse-overlap / coherent / optical Stark effect (OSE) spikes are present.
   - When late-delay fluence/Auger drift is present, keep spin-fit windows inside the pre-drift region (e.g., `0.2–100 ps`) and compare `2-exp` with vs without `offset` explicitly (since absorbing residual baseline shifts the slow `τ₂`), or re-check calibration on a narrower post-relaxation window (e.g., `100–300 ps`).
   - Avoid fitting ratio `P(t)` / `r(t)` across a bleach/PIA zero-crossing where the denominator approaches zero (causes `|P| > 1` or `unresolved`); shift the wavelength band off the crossing or fit `difference` with `fit-kinetics`.

### Stage 4 — Final State Sync & Export
1. Always call `ctl session state` (or `ta_get_state`) before exporting to capture any final manual GUI edits or `Ctrl+Z` undo.
2. Choose the export footprint with the user (or use default dual-location export when unspecified):
   - **Default (full dual-location)**: `ctl export` (or `ta_export_workflow`) with `keep_processed_copy=true`:
     - **Source directory**: `<stem><suffix>.csv`, `<stem>_workflow.tas`, `<stem>_workflow.md`, `<stem>_log.txt`
     - **`processed/` subdirectory**: mirror copies where `processed/<stem>_workflow.tas` resolves `rel_path` back to `..\<raw_file>` and `processed/<stem>_workflow.md` links back to the original raw files via both relative path and `file:///` URI.
   - **Storage-conscious / tiered export** (when the user wants useful info with minimal disk usage):
     - **Compact core (< 100 KB)**: `<stem>_workflow.tas` (losslessly replays all intermediate nodes — no duplicate intermediate 2D CSVs needed), `<stem>_workflow.md`, `<stem>_log.txt`, plus 1D fit CSVs (with fitted & residual columns).
     - **Single-copy final 2D CSV**: export only the final derived node (e.g. `difference`) with `--no-processed-copy`, skipping intermediate 2D matrices.
3. Report the exact output file list with **per-file size, total footprint**, and the headless replay command (`py main.py --recipe "<tas_path>"`). Never overwrite raw source files.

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

## Troubleshooting (Windows Runtime)

- **Running from repo source without `PYTHONPATH`**: `BridgeClient.launch_gui()` already injects `<repo_root>/src` into `PYTHONPATH` when spawning `python -m ta_analyzer --bridge`, so `main.py ctl ...` works out of the box. When calling `python -m ta_analyzer ...` directly (e.g., `mcp` or `batch`), still set `PYTHONPATH=<repo_root>/src`.
- **Detached GUI exits when the shell command finishes (next `ctl` opens a blank window)**: In shells or agent runners whose job cleanup terminates detached child processes on command exit, launch `main.py --bridge` as a persistent background process (setting `TA_BRIDGE_STATE_PATH` when needed) and pass `--no-launch` (plus matching `--state-path`) to all subsequent `ctl` commands.
- **`Permission denied` writing `%LOCALAPPDATA%\easyTA\bridge.json` or external data directories**: Check whether `.venv\Scripts\python.exe` / `.runtime\...\python.exe` inherited `Mandatory Label\Low Mandatory Level` via `icacls <python.exe>`.
  - Quick workaround: pass `--state-path <repo>\tmp\bridge.json` (and `TA_BRIDGE_STATE_PATH` when starting `main.py --bridge`), stage exports inside `<repo>\outputs\`, and copy to the target `processed\` folder from a Medium-integrity shell.
  - Permanent local fix: `.venv\Scripts\python.exe` is only a launcher stub — set `icacls <python.exe> /setintegritylevel Medium` on **both** `.venv\Scripts\python.exe` and `.runtime\...\python.exe` (and `pythonw.exe` if used). Does not affect zipped/distributed release builds.
