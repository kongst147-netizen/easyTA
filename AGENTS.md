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

### 2. Headless bulk batch (`batch` CLI, no GUI)

```powershell
.\.venv\Scripts\python.exe main.py batch run <inputs...> --chirp auto
.\.venv\Scripts\python.exe main.py batch review-list <batch_summary.json>
```

Pure `core/` execution with no Qt dependency; saves `<stem>_checkpoint.tas` on mid-pipeline failures so `batch review-list` exposes `resume_target` for GUI recovery.

### 3. MCP server (`mcp`)

- Source environment (`PYTHONPATH=<repo_root>/src`): `.\.venv\Scripts\python.exe -m ta_analyzer mcp`
- Packaged Windows build: `easyTA.exe mcp`
- Exposes 18 `ta_*` tools over stdio (13 core workflow/view + 5 analysis/external export).

## Hard Guardrails

Follow [`.agents/skills/easyta-workflow/SKILL.md`](.agents/skills/easyta-workflow/SKILL.md) for full stage-by-stage procedures and diagnostics. Always enforce:

- **Human-in-the-Loop preview-first**: Never chain multiple mutating steps without user confirmation (default to preview-first without `--apply`); even when authorized to run through a named stage (e.g. "run through Stage 3"), still stop before `export`.
- **Never overwrite raw source data**: Always run `ctl session state` before exporting to preserve manual GUI edits or `Ctrl+Z` undos; use `ctl undo` for rollback instead of wiping the session.
- **Complete fitting diagnostics**: Always state exact model order (`1-exp`/`2-exp`/`3-exp`, offset/IRF), `τ ± SE`, amplitudes, `⟨τ⟩_amp`/`⟨τ⟩_int` (when defined), overall + time-segmented residuals, and AIC/BIC. Single-curve `fit-kinetics` defaults to starting at peak magnitude `argmax |y|` with `irf=False`.

## Troubleshooting (Windows Runtime)

- **Direct module calls**: `BridgeClient.launch_gui()` injects `<repo_root>/src` into `PYTHONPATH` automatically, so `main.py ctl ...` works out of the box; direct `python -m ta_analyzer ...` (`mcp`/`batch`) still needs `PYTHONPATH=<repo_root>/src`.
- **Persistent GUI in job-cleaned shells**: Launch `main.py --bridge` as a persistent background process (with `TA_BRIDGE_STATE_PATH` when needed) and pass `--no-launch` (plus matching `--state-path`) to subsequent `ctl` commands.
- **Low Mandatory Level (`Permission denied`)**: Check `icacls` on **both** `.venv\Scripts\python.exe` and `.runtime\...\python.exe`; workaround with `--state-path <repo>\tmp\bridge.json`, or fix permanently with `icacls <python.exe> /setintegritylevel Medium` on both executables.
