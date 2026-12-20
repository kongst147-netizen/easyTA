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

1. **Open & inspect first**: Call `ctl open <paths...>` (or `ta_open_data`) and `ctl inspect` (or `ta_inspect_dataset`). Summarize node IDs, dimensions, wavelength/time ranges, negative-delay count, pre-zero baseline mean/RMS, and any suggested polarization pairs. Propose the sequence and wait for confirmation.
2. **Preview-first at every preprocessing step**: Default to `apply=False`, `show_dialog=True` (omit `--apply` in `ctl`) for `bg`, `crop`, `chirp`, `smooth`, `t0`, and `polarization` so the user inspects the dialog preview before anything modifies the active dataset.
   - Stop after each preview and report the diagnostics (e.g. baseline RMS and 3σ outliers for `bg`; `quality`, `model_kind`, RMS, coverage, and gaps for `chirp`; scales, `t0_b_ps`, threshold, and NaN ratio for `polarization`).
   - Only apply after explicit user approval.
3. **Sync manual GUI edits before applying or exporting**:
   - Before committing a paused step or calling `export`, run `ctl session state` (or `ta_get_state`) to detect manual dialog tweaks, direct Apply clicks, or `Ctrl+Z` undos.
   - When the user says "ok / apply" after manually adjusting a dialog, omit parameter overrides on `bg --apply` / `chirp --apply` / `polarization --apply` so the dialog's manual settings are preserved.
4. **Dual-location workflow export (never overwrite source data)**:
   - Call `ctl export` (or `ta_export_workflow`) with `keep_processed_copy=true` (the default).
   - Outputs go to both the source file's directory and its `processed/` subdirectory, where `processed/<stem>_workflow.tas` and `processed/<stem>_workflow.md` keep relative and `file:///` links back to the original raw files.
5. **Rollback safely**: Use `ctl undo` (or `ta_workspace_action`) instead of re-opening files and wiping the session.
6. **Batch escalation & checkpoint resume**:
   - After parameters are verified on sample data, run `batch run` followed by `batch review-list <batch_summary.json>`.
   - Open only flagged items via `ctl open <resume_target>` so the GUI resumes straight from `<stem>_checkpoint.tas`. After the user finishes the manual step, call `ctl session state` and continue downstream steps and export.
