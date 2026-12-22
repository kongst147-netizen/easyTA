# AGENTS.md

Instructions for coding agents working in the `easyTA` repository.

## Scope

Use the `easyTA` CLI or MCP entrypoints whenever the user asks to open, inspect, preprocess, fit, batch-process, or export transient absorption (TA) data (`.csv`, `.ufs`, or `.tas` project files).

- **Full TA Processing SOP (Stage 0–4, fitting rules, batch escalation)**: see [`.agents/skills/easyta-workflow/SKILL.md`](.agents/skills/easyta-workflow/SKILL.md) (single source of truth).
- **Architecture & bridge design**: see [`docs/agent-workflow-plan.md`](docs/agent-workflow-plan.md).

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

### 2. Headless single-pass preview & bulk batch (`batch` CLI, no GUI)

```powershell
.\.venv\Scripts\python.exe main.py batch preview <inputs...> --snapshot-dir <temp_dir> [--fit-exciton] [--fit-spin]
.\.venv\Scripts\python.exe main.py batch run <inputs...> --chirp auto
.\.venv\Scripts\python.exe main.py batch review-list <batch_summary.json>
```

Pure `core/` execution with no Qt dependency (`review_snapshot.py` uses pure `Figure + FigureCanvasAgg`, zero `PySide6` / zero `matplotlib.pyplot`, registered in `packaging/main_onedir.spec` for self-contained packaged EXE snapshots). `batch preview` runs BG → Chirp → Polarization/Normalization → Exciton/Spin fits in one pass with Red-Flag quality gates (exit `2` on `red`, saving resumable `preview_workflow.tas` and diagnostic PNG snapshots strictly inside `<temp_dir>` without touching raw data directories). `batch run` saves `<stem>_checkpoint.tas` on mid-pipeline failures so `batch review-list` exposes `resume_target` for GUI recovery.

### 3. MCP server (`mcp`)

- Source environment (`PYTHONPATH=<repo_root>/src`): `.\.venv\Scripts\python.exe -m ta_analyzer mcp`
- Packaged Windows build: `easyTA.exe mcp`
- Exposes 18 `ta_*` tools over stdio (13 core workflow/view + 5 analysis/external export).

## Hard Guardrails

Follow [`.agents/skills/easyta-workflow/SKILL.md`](.agents/skills/easyta-workflow/SKILL.md) for full stage-by-stage procedures and diagnostics. Always enforce:

- **Default Single-Pass Snapshot Review (document-first, concise chat summary, stop before export)**: Run `batch preview` into a temporary `<temp_dir>` with automatic quality gates (Green/Yellow proceed to full snapshot review; Red halts immediately and saves a resumable `preview_workflow.tas`). Keep all 2D heatmaps in GUI orientation (`X = Wavelength (nm)`, `Y = Delay (ps)`), plot **every participating dataset** (plus `Total TA` when paired) in `03_ta_overview.png`, and visually inspect PNGs via `read_file`. **Always output the full report document first** (embedding `01`–`07` figures — copied into the artifact dir for inline rendering — with the public default template: Gate Summary top → clean `01`–`07` figures → appendix tables bottom), and keep the **chat window strictly concise** with only a link to the document plus short status lines (`1.` BG status, `2.` Chirp status, `3.` Polarization status if paired, `4.` key lifetimes `τ1`/`τ2`/… and `⟨τ⟩`, `5.` anomalies/warnings + next-step prompt). Never dump the full report or appendix tables into chat. **Always stop before exporting to raw source directories**, and delete `<temp_dir>` after export or completion. Use step-by-step `ctl` dialog preview-first mode when the user explicitly requests interactive dialogs or manual Chirp picking.
- **Default Dual-Location Portable Export (never overwrite raw source data)**: Default to dual-location export (source dir + `processed/`) with portable relative `figures/` and `fits/` alongside the processing report. Before headless export, verify exact matrix replay with `apply_pipeline_steps(..., check=True)` and confirm untouched raw SHA-256; build `.tas`/`_workflow.md` against the **true final paths** so `processed/` resolves `..\<raw_file>`. In GUI mode, always run `ctl session state` before exporting to preserve manual edits or `Ctrl+Z` undos; use `ctl undo` for rollback instead of wiping the session.
- **Complete Fitting Diagnostics & Timescale-Adjustable Long-Tail Normalization**: Always state exact model order (`1-exp`/`2-exp`/`3-exp`, offset/IRF), `τ ± SE`, amplitudes, **signed amplitude percentage `A_i (%)`**, `⟨τ⟩_amp`/`⟨τ⟩_int` (when defined), overall + time-segmented residuals, and AIC/BIC (reporting `unresolved` models faithfully). Single-curve `fit-kinetics` defaults to starting at peak magnitude `argmax |y|` with `irf=False`. Auto polarization calibration defaults to a post-relaxation long-tail heuristic (`100 ps – t_max` when `t_max >= 200 ps`, `least_squares`; override via `--calibrate-region` for other timescales).
- **Self-Contained Snapshot Rendering**: Keep `core/review_snapshot.py` strictly free of `PySide6` and `matplotlib.pyplot` (and registered in `packaging/main_onedir.spec`) so packaged `easyTA.exe` works without external Python dependencies.

## Troubleshooting (Windows Runtime)

- **Direct module calls**: `BridgeClient.launch_gui()` injects `<repo_root>/src` into `PYTHONPATH` automatically, so `main.py ctl ...` works out of the box; direct `python -m ta_analyzer ...` (`mcp`/`batch`) still needs `PYTHONPATH=<repo_root>/src`.
- **Persistent GUI in job-cleaned shells**: Launch `main.py --bridge` as a persistent background process (with `TA_BRIDGE_STATE_PATH` when needed) and pass `--no-launch` (plus matching `--state-path`) to subsequent `ctl` commands.
- **Low Mandatory Level (`Permission denied`)**: Check `icacls` on **both** `.venv\Scripts\python.exe` and `.runtime\...\python.exe`; workaround with `--state-path <repo>\tmp\bridge.json` and staging exports in `<repo>\outputs\<stage_dir>` (with final destination paths baked into `.tas`/`_workflow.md`) before Medium-integrity `Copy-Item` + cleanup, or fix permanently with `icacls <python.exe> /setintegritylevel Medium` on both executables.
