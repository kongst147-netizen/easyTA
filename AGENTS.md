# AGENTS.md

Instructions for coding agents (Antigravity, Claude Code, Cursor, Codex, etc.) working in the `easyTA` repository.

## Scope

Use the `easyTA` CLI or MCP entrypoints whenever the user asks to open, inspect, preprocess, fit, batch-process, or export transient absorption (TA) data (`.csv`, `.ufs`, or `.tas` project files).

For full architecture, bridge design, and verification details, see [`docs/agent-workflow-plan.md`](docs/agent-workflow-plan.md).

## Entrypoints

All commands below are relative to the repository root. Replace `.\.venv\Scripts\python.exe main.py` with `easyTA.exe` when using a packaged Windows build.

### 1. Interactive GUI control (`ctl` CLI)

```powershell
.\.venv\Scripts\python.exe main.py ctl <subcommand> [options]
```

Auto-launches or attaches to the live `easyTA` GUI via its local HTTP bridge. Available subcommands:

- Session & inspection: `session info`, `session ensure`, `session state`, `open`, `inspect`, `select`, `view`, `dialog`, `snapshot`
- Preprocessing: `bg`, `crop`, `chirp`, `smooth`, `t0`, `polarization`, `op`
- History & export: `undo`, `redo`, `export`
- Analysis & external export: `avg`, `fit-kinetics`, `fit-global`, `fit-spin`, `peak-track`, `power`, `multiexciton`, `export-ppt`, `export-origin`

Run `.\.venv\Scripts\python.exe main.py ctl <subcommand> --help` for exact flags.

### 2. Headless bulk batch (`batch` CLI, no GUI)

```powershell
.\.venv\Scripts\python.exe main.py batch run <inputs...> --chirp auto
.\.venv\Scripts\python.exe main.py batch review-list <batch_summary.json>
```

- Pure `core/` execution with no Qt dependency.
- Supports `--crop-auto` / `--crop-noise-ratio` / `--crop-wl LO HI`, `--chirp auto|ref` (with optional `--chirp-ref <workflow.tas>` and `--chirp-ref-offset`), optional paired polarization calibration, and dual-location workflow export.
- On a mid-pipeline stage failure (e.g. `chirp` or `polarization`), `batch run` automatically saves `<stem>_checkpoint.tas` containing all completed upstream steps; `batch review-list` exposes it as `resume_target` so only flagged files need to be resumed in the GUI.

### 3. MCP server (`mcp`)

- Source environment:
  ```powershell
  .\.venv\Scripts\python.exe -m ta_analyzer mcp
  ```
  (with `PYTHONPATH` set to `<repo_root>/src`).
- Packaged Windows build: `easyTA.exe mcp`.

Exposes 18 `ta_*` tools over stdio (JSON-RPC 2.0):

- Core workflow (13): `ta_open_data`, `ta_get_state`, `ta_inspect_dataset`, `ta_background`, `ta_crop`, `ta_chirp`, `ta_polarization`, `ta_set_view`, `ta_open_dialog`, `ta_workspace_action`, `ta_capture_view`, `ta_export_workflow`, `ta_batch_run`
- Analysis & external export (5): `ta_average_curve`, `ta_fit_kinetics` (`scope: single|global`), `ta_fit_spin`, `ta_analyze_advanced` (`kind: peak_tracking|power|multiexciton`), `ta_export_external` (`target: pptx|origin`)

## Mandatory Human-in-the-Loop Protocol

**Never chain multiple mutating steps back-to-back without stopping for user confirmation.**

- Default to preview-first (`apply=False`, `show_dialog=True`, omit `--apply` in `ctl`) at every preprocessing step (`bg`, `crop`, `chirp`, `smooth`, `t0`, `polarization`).
- If the user **explicitly** authorizes running straight through a named stage (e.g. "run through Stage 3"), execute only up to that stage, still stop before `export`, and report the full diagnostics for every stage.

### Stage 0 — Open & Inspect

1. Call `ctl open <paths...>` (or `ta_open_data`) and `ctl inspect` (or `ta_inspect_dataset`).
   - When a folder contains both averaged files and individual scans (`_scan1`–`_scanN.ufs`), open **only the averaged files** by default and tell the user which individual scans / unrelated project files (e.g. `.opju`) were skipped.
2. Summarize node IDs, dimensions, wavelength/time ranges, negative-delay count, pre-zero baseline mean/RMS (mOD), NaN fraction, and any `suggested_pairs` (Co/Cross or Parallel/Perpendicular).
3. Propose the exact processing sequence and **wait for user confirmation**.

### Stage 1 — Background Subtraction

1. Call `ctl bg` (without `--apply`) or `ta_background(..., apply=False, show_dialog=True)`. Default to `time_window` + `trimmed_3sigma` when negative delays exist; otherwise `first_n`.
2. Report diagnostics (selected frame count, time span, 3σ outlier count, before/after baseline mean & RMS in mOD, exact parameters) and stop for approval.
3. On approval, sync state (`ctl session state`) and call `ctl bg --apply` without overriding params unless requested so manual dialog tweaks are preserved.

### Stage 2 — Chirp Correction

1. Call `ctl chirp` (without `--apply`) or `ta_chirp(..., apply=False, show_dialog=True)`.
2. Report `quality` (`good`/`review`), `signal`, `model_kind`, `rms_fs`/`rms_ps`, `bounds_nm`, `count/total`, `coverage`, and `max_gap`.
   - **Do not blindly exclude bands near the pump wavelength** during resonant excitation (e.g. `exc@510` coinciding with a real exciton bleach peak) — verify whether the peak is a genuine TA bleach before excluding it.
   - If `quality == "review"`, explain the exact cause. For narrowband emitters (QDs/nanoplatelets), low full-array coverage can still yield a reliable low-RMS fit across the active band; report both metrics clearly.
3. Stop for approval. On approval, call `ctl chirp --apply` (omitting overrides if manually adjusted). Ask before using `--batch-nodes` / `--ref-offset`.

### Stage 3 — Polarization / Scaled Difference (Optional)

Run only when paired channels exist (`Co`/`Cross`, `Parallel`/`Perpendicular`, or waveplate-angle pairs) or when requested:

1. If filenames use waveplate angles instead of `Co`/`Cross` and `suggested_pairs` is empty, infer `Co` (stronger early-delay main bleach) vs `Cross` (weaker) from the spectra and state the evidence explicitly.
2. Call `ctl polarization --a <node_a> --b <node_b> --mode <circular|linear|normal>` (without `--apply`).
   - Explain the trade-off between `polarization` / `anisotropy` (denominator `threshold_od` masks low-signal pixels as `NaN`, increasing `nan_ratio`) and `difference` (no division, retains the full valid 2D matrix). Prefer `difference` when an unmasked 2D heatmap is needed.
3. Report `scale_a`, `scale_b`, `t0_b_ps`, `threshold_od`, `resampled`, `nan_ratio`, and any calibration `residual_stats`.
   - Prefer `--calibrate-method least_squares` over `mean` for bipolar spectra (bleach + PIA) so opposite signs do not cancel.
   - When normalizing to a post-relaxation window (e.g. `t >= 100 ps`), check both multi-band residual consistency (per-band optimal `scale_b` and residual RMS vs pre-zero noise floor) and monotonic late-delay drift (e.g. Auger/fluence mismatch when `scale_b` departs from `1.0`).
4. Stop for approval, then call `ctl polarization --a <node_a> --b <node_b> --apply`.

### Stage 3.5 — View Cleanup (Optional, Non-Destructive)

Before visual review or PPT export, offer to hide extreme white-light probe-edge noise without mutating data matrices:

- Use `ctl view --wl-range <LO> <HI> --color-preset visible_symmetric_robust` or `ctl crop --view-only --auto-edge-noise` (plus robust colorbar levels) so edges do not compress the colormap or spectrum Y-scale.

### Analysis — Kinetics & Spin Dynamics Fitting

Whenever running `ctl fit-kinetics`, `ctl fit-global`, or `ctl fit-spin`:

1. **Always state the exact model order** (`1-exp` / `2-exp` / `3-exp`, with or without offset / IRF) in tables, prose, and exported filenames — never report bare `τ` without the order.
2. **Always include residuals, model-selection metrics, and average lifetimes** alongside `τ ± SE` and amplitudes:
   - For multi-exponential `fit-kinetics`, report `⟨τ⟩_amp ± SE` and `⟨τ⟩_int ± SE` (from `average_lifetimes`; undefined for mixed-sign rise/decay amplitudes, and not auto-computed by `fit-spin` / `fit-global`).
   - Overall residual mean, RMSE, max `|res|`, R², AIC / BIC (compare `1-exp` vs `2-exp` explicitly when assessing fit order).
   - **Time-segmented residuals** (mean / RMS across early, mid, and late/noise windows) to expose systematic underfitting ripples or overfitting.
   - Note that `ctl fit-spin` omits the raw `residual` array from its JSON reply; compute these metrics from `core.spin.fit_joint` when evaluating models, or export the fit CSV (`--out`) which includes fitted and residual columns.
3. **Defaults & physical guardrails**:
   - Single-curve `fit-kinetics` (GUI and headless) defaults to **starting at peak magnitude `argmax |y|`** with **IRF disabled (`irf=False`)**; shift the start later (e.g. `t >= 0.2 ps`) or enable `--irf` explicitly when resonant `0–0.15 ps` coherent/OSE spikes appear.
   - When late-delay fluence/Auger drift is present, keep spin-fit windows before the drift (e.g. `0.2–100 ps`) and compare `2-exp` with vs without `offset` (or check a narrower `100–300 ps` normalization window).
   - Avoid fitting ratio `P(t)` / `r(t)` across a bleach/PIA zero-crossing where the denominator approaches zero (causes `|P| > 1` or `unresolved`); shift the wavelength band off the crossing or fit `difference` with `fit-kinetics`.

### Stage 4 — Sync Manual Edits & Export (Never Overwrite Source Data)

1. Always run `ctl session state` (or `ta_get_state`) before exporting to capture manual GUI edits or `Ctrl+Z` undos.
2. Choose the export footprint with the user (or use default dual-location export when unspecified):
   - **Default (full dual-location)**: `ctl export` (or `ta_export_workflow`) with `keep_processed_copy=true`:
     - Outputs go to both the source file's directory and its `processed/` subdirectory, where `processed/<stem>_workflow.tas` and `processed/<stem>_workflow.md` keep relative and `file:///` links back to the original raw files.
   - **Storage-conscious / tiered export** (when minimal disk usage is requested):
     - **Compact core (< 100 KB)**: `<stem>_workflow.tas` (losslessly replays all intermediate nodes — no duplicate intermediate 2D CSVs needed), `<stem>_workflow.md`, `<stem>_log.txt`, plus 1D fit CSVs (with fitted & residual columns).
     - **Single-copy final 2D CSV**: export only the final derived node (e.g. `difference`) with `--no-processed-copy`, skipping intermediate 2D matrices.
3. Report the exact output file list with **per-file size, total footprint**, and the headless replay command (`py main.py --recipe "<tas_path>"`).

### Rollback & Batch Escalation

- **Rollback safely**: Use `ctl undo` (or `ta_workspace_action`) instead of re-opening files and wiping the session.
- **Batch escalation & checkpoint resume**: After parameters are verified on sample data, run `batch run` followed by `batch review-list <batch_summary.json>`. Open only flagged items via `ctl open <resume_target>` so the GUI resumes straight from `<stem>_checkpoint.tas`. After the user finishes the manual step, call `ctl session state` and continue downstream steps and export.

## Troubleshooting (Windows Runtime)

- **Running from repo source without `PYTHONPATH`**: `BridgeClient.launch_gui()` automatically injects `<repo_root>/src` into `PYTHONPATH` when spawning `python -m ta_analyzer --bridge`, so `main.py ctl ...` works out of the box. When calling `python -m ta_analyzer ...` directly (e.g. MCP or `batch`), still set `PYTHONPATH=<repo_root>/src`.
- **Detached GUI exits when the shell command finishes**: In agent shells whose job cleanup kills detached child processes, launch `main.py --bridge` as a persistent daemon (`IsDaemon: true`, setting `TA_BRIDGE_STATE_PATH` when needed) and pass `--no-launch` (plus matching `--state-path`) to subsequent `ctl` commands.
- **`Permission denied` writing `%LOCALAPPDATA%\easyTA\bridge.json` or external data directories**: Check whether `.venv\Scripts\python.exe` / `.runtime\...\python.exe` inherited `Mandatory Label\Low Mandatory Level` via `icacls <python.exe>`.
  - Quick workaround: pass `--state-path <repo>\tmp\bridge.json` (and `TA_BRIDGE_STATE_PATH` when starting `main.py --bridge`), stage exports inside `<repo>\outputs\`, and copy to the target `processed\` folder from a Medium-integrity shell.
  - Permanent local fix: `.venv\Scripts\python.exe` is only a launcher stub — run `icacls <python.exe> /setintegritylevel Medium` on **both** `.venv\Scripts\python.exe` and `.runtime\...\python.exe` (and `pythonw.exe` if used). Does not affect zipped/distributed release builds.
