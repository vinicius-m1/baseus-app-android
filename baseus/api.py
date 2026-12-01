"""The localhost HTTP/JSON API the WebView UI talks to.

Replaces Tauri's ``invoke`` / ``listen`` pair.  Commands are plain ``POST`` requests;
state is read by polling ``GET /api/snapshot``, which lets the UI apply the same
catch-up logic the desktop frontend already uses for a listener that subscribed late.

Every route here is one the UI actually calls.  Anything else -- the opcode sweep, the
write-back echo, the gesture-layout probe -- lived in ``baseus.probe`` and has been
removed; its findings are recorded in ``docs/probe-findings.md``.
"""

from __future__ import annotations

import json
import logging
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

log = logging.getLogger("baseus.api")

#: Served at ``/``.  Kept beside this module so it ships inside the APK assets.
WEB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")


class ApiServer(ThreadingHTTPServer):
    """A threading HTTP server that carries a reference to the controller."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, controller):
        self.controller = controller
        super().__init__(address, ApiHandler)


class ApiHandler(BaseHTTPRequestHandler):
    """Routes requests between the WebView and the controller."""

    server_version = "Baseus/1.0"
    protocol_version = "HTTP/1.1"

    # -- plumbing ------------------------------------------------------------

    def _query(self):
        """This request's query parameters, as a flat dict of first values."""
        return {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}

    def log_message(self, fmt, *args):
        log.debug("%s - %s", self.address_string(), fmt % args)

    def _send(self, payload, status=200, content_type="application/json"):
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            # The WebView reloads constantly; a dropped connection is routine.
            pass

    def _read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        return body if isinstance(body, dict) else None

    # -- routes --------------------------------------------------------------

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        path = urlsplit(self.path).path
        if path in ("/", "/index.html"):
            self._serve_index()
        elif path == "/api/snapshot":
            self._send(self.server.controller.snapshot())
        elif path == "/api/health":
            self._send({"ok": True})
        else:
            self._send({"error": "not found"}, status=404)

    def do_POST(self):
        path = urlsplit(self.path).path
        body = self._read_json()
        if body is None:
            self._send({"ok": False, "error": "request body must be a JSON object"}, 400)
            return
        handler = _POST_ROUTES.get(path)
        if handler is None:
            self._send({"error": "not found"}, status=404)
            return
        try:
            ok, error = handler(self.server.controller, body)
        except Exception as exc:  # noqa: BLE001 - reported to the UI, never fatal
            log.exception("command handler failed")
            self._send({"ok": False, "error": str(exc)}, status=500)
            return
        if ok:
            self._send({"ok": True})
        else:
            self._send({"ok": False, "error": error}, status=409)

    def _serve_index(self):
        index = os.path.join(WEB_DIR, "index.html")
        try:
            with open(index, "rb") as handle:
                self._send(handle.read(), content_type="text/html; charset=utf-8")
        except OSError as exc:
            log.error("could not read %s: %s", index, exc)
            self._send(
                {"error": f"the UI is missing from this build ({exc})"}, status=500
            )


# -- command handlers ---------------------------------------------------------


#: Every route the UI posts to.  The four read-only Sound rows (low latency, spatial
#: audio, wind reduction, EQ) deliberately have no route: nothing was found that changes
#: them, and an unreachable endpoint is a hazard rather than a feature.
def _post_anc(controller, body):
    mode = body.get("mode")
    level = body.get("level")
    return controller.set_anc_mode(mode, None if level is None else int(level))


_POST_ROUTES = {
    "/api/anc": _post_anc,
}


def _post_bass(controller, body):
    enabled = bool(body.get("enabled"))
    level = body.get("level", 1)
    return controller.set_bass_boost(enabled, int(level))


_POST_ROUTES["/api/bass"] = _post_bass


def _post_volume(controller, body):
    enabled = bool(body.get("enabled"))
    db = body.get("db", 80)
    return controller.set_volume_limiter(enabled, int(db))


_POST_ROUTES["/api/volume"] = _post_volume


def _post_sleep(controller, body):
    enabled = bool(body.get("enabled"))
    sound = body.get("sound", True)
    return controller.set_sleep_mode(enabled, bool(sound))


_POST_ROUTES["/api/sleep"] = _post_sleep


def _post_gesture(controller, body):
    return controller.set_gesture(
        int(body.get("side", 0)), int(body.get("gesture", 0)), int(body.get("function", 0))
    )


_POST_ROUTES["/api/gesture"] = _post_gesture


def _post_ambient(controller, body):
    modes = body.get("modes", [])
    return controller.set_ambient_cycle(
        int(body.get("side", 0)), int(body.get("gesture", 0)), modes
    )


_POST_ROUTES["/api/ambient"] = _post_ambient


def serve_forever(controller, host="127.0.0.1", port=5000):
    """Start the API and block.  ``port`` 5000 is where the webview bootstrap points
    its WebView (see python-for-android's ``WebViewLoader``)."""
    server = ApiServer((host, port), controller)
    log.info("API listening on http://%s:%s", host, port)
    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        server.server_close()