# -*- coding: utf-8 -*-
"""Localhost HTTP+Token control bridge for agent-driven easyTA workflows.

Uses Python standard library `http.server.ThreadingHTTPServer` instead of
`PySide6.QtNetwork` because `packaging/main_onedir.spec` excludes QtNetwork.
"""
import os
from pathlib import Path

BRIDGE_STATE_ENV = "TA_BRIDGE_STATE_PATH"
BRIDGE_ENABLE_ENV = "TA_BRIDGE"
SMOKE_ENV_VARS = (
    "TA_QT_AUTO_CLOSE_MS",
    "TA_QT_EXPORT_SMOKE",
    "TA_QT_ORIGIN_SMOKE",
    "TA_QT_DIFFERENCE_SMOKE",
)


def bridge_state_path():
    """Return path to the discovery JSON file for the active GUI bridge."""
    override = os.environ.get(BRIDGE_STATE_ENV)
    if override and override.strip():
        return os.path.abspath(override.strip())
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return os.path.join(base, "easyTA", "bridge.json")
    xdg = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return os.path.join(xdg, "easyTA", "bridge.json")


def is_bridge_disabled():
    """Return True when the local bridge should not auto-start."""
    flag = (os.environ.get(BRIDGE_ENABLE_ENV) or "").strip().lower()
    if flag in ("0", "false", "no", "off"):
        return True
    if flag in ("1", "true", "yes", "on"):
        return False
    if (os.environ.get("QT_QPA_PLATFORM") or "").strip().lower() == "offscreen":
        return True
    return any(os.environ.get(name) for name in SMOKE_ENV_VARS)
