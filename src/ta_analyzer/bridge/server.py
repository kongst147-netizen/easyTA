# -*- coding: utf-8 -*-
"""HTTP+Bearer-Token local control server with thread-safe Qt main dispatch."""
from datetime import datetime
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import secrets
import threading

from PySide6 import QtCore

from .. import APP_NAME, __version__
from ..core.kernel import json_safe
from . import bridge_state_path, handlers


class _QtDispatcher(QtCore.QObject):
    """Marshal callables from HTTP worker threads onto the Qt main thread."""

    _invoke_requested = QtCore.Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._invoke_requested.connect(
            self._run_on_main, QtCore.Qt.ConnectionType.QueuedConnection
        )

    @QtCore.Slot(object)
    def _run_on_main(self, box):
        fn, args, kwargs, done, holder = box
        try:
            holder["result"] = fn(*args, **kwargs)
        except Exception as exc:        # noqa: BLE001
            holder["error"] = exc
        finally:
            done.set()

    def call(self, fn, *args, timeout=120.0, **kwargs):
        if QtCore.QThread.currentThread() == self.thread():
            return fn(*args, **kwargs)
        done = threading.Event()
        holder = {}
        self._invoke_requested.emit((fn, args, kwargs, done, holder))
        if not done.wait(timeout=timeout):
            raise TimeoutError(f"GUI operation timed out after {timeout:.0f}s.")
        if "error" in holder:
            raise holder["error"]
        return holder.get("result")


class BridgeServer:
    """In-process localhost RPC bridge attached to a live `QtApp` instance."""

    def __init__(self, app, *, state_path=None):
        self.app = app
        self.state_path = os.path.abspath(state_path or bridge_state_path())
        self.token = secrets.token_hex(32)
        self.session_id = secrets.token_hex(8)
        self.started_at = datetime.now().isoformat(timespec="seconds")
        self._dispatcher = _QtDispatcher(app)
        self._server = None
        self._thread = None
        self._port = None
        self._stopped = False

    @property
    def port(self):
        return self._port

    @property
    def url(self):
        return f"http://127.0.0.1:{self._port}" if self._port else None

    def _authorized(self, header_value):
        if not header_value or not header_value.startswith("Bearer "):
            return False
        provided = header_value[7:].strip()
        return hmac.compare_digest(provided, self.token)

    def _write_state_file(self):
        parent = os.path.dirname(self.state_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        payload = {
            "app": APP_NAME,
            "version": __version__,
            "pid": os.getpid(),
            "host": "127.0.0.1",
            "port": self._port,
            "token": self.token,
            "session_id": self.session_id,
            "started_at": self.started_at,
        }
        tmp_path = f"{self.state_path}.{os.getpid()}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(tmp_path, self.state_path)
        if os.name != "nt":
            try:
                os.chmod(self.state_path, 0o600)
            except OSError:
                pass

    def _remove_state_file(self):
        try:
            if not os.path.isfile(self.state_path):
                return
            with open(self.state_path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if isinstance(data, dict) and data.get("session_id") == self.session_id:
                os.remove(self.state_path)
        except Exception:               # noqa: BLE001
            pass

    def start(self):
        """Start listening on 127.0.0.1:0 and write the discovery JSON."""
        bridge = self

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):
                # Keep GUI stderr clean.
                return

            def _send_json(self, status, payload):
                body = json.dumps(json_safe(payload), ensure_ascii=False).encode("utf-8")
                self.send_response(int(status))
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)

            def _require_auth(self):
                auth = self.headers.get("Authorization") or ""
                if not bridge._authorized(auth):
                    self._send_json(401, {
                        "ok": False,
                        "error": "Unauthorized: missing or invalid Bearer token.",
                        "error_type": "Unauthorized",
                    })
                    return False
                return True

            def do_GET(self):
                if self.path == "/health":
                    if not self._require_auth():
                        return
                    self._send_json(200, {
                        "ok": True,
                        "app": APP_NAME,
                        "version": __version__,
                        "pid": os.getpid(),
                        "port": bridge._port,
                        "session_id": bridge.session_id,
                        "started_at": bridge.started_at,
                    })
                    return
                self._send_json(404, {"ok": False, "error": "Not found"})

            def do_POST(self):
                if self.path != "/rpc":
                    self._send_json(404, {"ok": False, "error": "Not found"})
                    return
                if not self._require_auth():
                    return
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    self._send_json(400, {"ok": False, "error": "Invalid Content-Length"})
                    return
                raw = self.rfile.read(length) if length > 0 else b"{}"
                try:
                    req = json.loads(raw.decode("utf-8"))
                except Exception as exc:
                    self._send_json(400, {"ok": False, "error": f"Invalid JSON: {exc}"})
                    return
                if not isinstance(req, dict):
                    self._send_json(400, {"ok": False, "error": "Request body must be a JSON object."})
                    return
                action = str(req.get("action") or "").strip()
                params = req.get("params")
                if params is None:
                    params = {}
                if not isinstance(params, dict):
                    self._send_json(400, {"ok": False, "error": "'params' must be a JSON object."})
                    return
                timeout = float(req.get("timeout") or 120.0)
                try:
                    result = bridge._dispatcher.call(
                        handlers.dispatch, bridge.app, action, params, timeout=timeout
                    )
                    self._send_json(200, {"ok": True, "result": result})
                except TimeoutError as exc:
                    self._send_json(504, {
                        "ok": False,
                        "error": str(exc),
                        "error_type": type(exc).__name__,
                    })
                except Exception as exc:        # noqa: BLE001
                    self._send_json(400, {
                        "ok": False,
                        "error": str(exc),
                        "error_type": type(exc).__name__,
                    })

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._server.daemon_threads = True
        self._port = int(self._server.server_address[1])
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="easyTA-bridge-http",
            daemon=True,
        )
        self._thread.start()
        self._write_state_file()
        return self

    def stop(self):
        """Shut down the HTTP server and clean up bridge.json."""
        if self._stopped:
            return
        self._stopped = True
        self._remove_state_file()
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:           # noqa: BLE001
                pass
            self._server = None
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
            self._thread = None
