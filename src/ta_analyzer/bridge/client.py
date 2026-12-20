# -*- coding: utf-8 -*-
"""Client helper for discovering, launching, and calling the live GUI bridge."""
import json
import os
import subprocess
import sys
import time
from urllib import error as urllib_error
from urllib import request as urllib_request

from . import bridge_state_path


class BridgeError(RuntimeError):
    """Raised when the local GUI bridge cannot be reached or returns an error."""


def _pid_alive(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
            if not handle:
                return False
            exit_code = ctypes.c_ulong()
            ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
            ctypes.windll.kernel32.CloseHandle(handle)
            return exit_code.value == 259  # STILL_ACTIVE
        except Exception:
            return True
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


class BridgeClient:
    """Thin stdlib HTTP client talking to a running easyTA BridgeServer."""

    def __init__(self, state_path=None):
        self.state_path = os.path.abspath(state_path or bridge_state_path())

    def read_state(self):
        if not os.path.isfile(self.state_path):
            return None
        try:
            with open(self.state_path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except Exception:               # noqa: BLE001
            return None
        if not isinstance(data, dict) or not data.get("port") or not data.get("token"):
            return None
        return data

    def _request(self, method, path, payload=None, *, timeout=120.0, state=None):
        info = state or self.read_state()
        if not info:
            raise BridgeError(f"easyTA bridge is not running (no state file at {self.state_path}).")
        url = f"http://127.0.0.1:{int(info['port'])}{path}"
        headers = {
            "Authorization": f"Bearer {info['token']}",
            "Accept": "application/json",
        }
        data = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        req = urllib_request.Request(url, data=data, headers=headers, method=method)
        # Never route localhost loopback RPC calls through HTTP(S)_PROXY.
        opener = urllib_request.build_opener(urllib_request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw)
        except urllib_error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(body)
                msg = parsed.get("error") or body
            except Exception:
                msg = body
            raise BridgeError(f"HTTP {exc.code}: {msg}") from exc
        except (urllib_error.URLError, OSError, TimeoutError) as exc:
            raise BridgeError(f"Failed to connect to easyTA bridge: {exc}") from exc

    def health(self, timeout=2.0):
        info = self.read_state()
        if not info:
            return None
        if info.get("pid") and not _pid_alive(info["pid"]):
            return None
        try:
            res = self._request("GET", "/health", timeout=timeout, state=info)
            return res if res.get("ok") else None
        except BridgeError:
            return None

    def launch_gui(self):
        """Spawn a detached easyTA GUI process with the bridge enabled."""
        env = dict(os.environ)
        env["TA_BRIDGE"] = "1"
        env["TA_BRIDGE_STATE_PATH"] = self.state_path
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--bridge"]
        else:
            src_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
            existing_pp = env.get("PYTHONPATH", "")
            pp_entries = [p for p in existing_pp.split(os.pathsep) if p] if existing_pp else []
            norm_src = os.path.normcase(src_dir)
            if not any(os.path.normcase(os.path.abspath(p)) == norm_src for p in pp_entries):
                env["PYTHONPATH"] = os.pathsep.join([src_dir, *pp_entries])
            cmd = [sys.executable, "-m", "ta_analyzer", "--bridge"]
        creationflags = 0
        if os.name == "nt":
            creationflags = (
                getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            )
        return subprocess.Popen(
            cmd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
            close_fds=(os.name != "nt"),
        )

    def ensure_running(self, timeout=25.0, launch=True):
        """Return healthy bridge info, launching the GUI if needed."""
        live = self.health(timeout=1.5)
        if live is not None:
            return live
        if not launch:
            raise BridgeError("easyTA GUI bridge is not running.")
        self.launch_gui()
        deadline = time.monotonic() + float(timeout)
        while time.monotonic() < deadline:
            live = self.health(timeout=1.0)
            if live is not None:
                return live
            time.sleep(0.25)
        raise BridgeError(f"Timed out waiting {timeout:.0f}s for easyTA GUI bridge to start.")

    def call(self, action, params=None, *, timeout=120.0, auto_launch=True):
        """Invoke an RPC action on the active GUI bridge and return `result`."""
        if auto_launch:
            self.ensure_running()
        resp = self._request(
            "POST",
            "/rpc",
            payload={"action": str(action), "params": params or {}, "timeout": float(timeout)},
            timeout=float(timeout) + 5.0,
        )
        if not resp.get("ok"):
            raise BridgeError(resp.get("error") or f"Bridge action '{action}' failed.")
        return resp.get("result")
