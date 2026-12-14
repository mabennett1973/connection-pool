"""Test harness: start/stop the Quart test server (spec section 7).

Runs the Hypercorn server (which provides Quart's WebSocket support) in a
background thread and exposes a ServerHandle for tests.
"""

import asyncio
import json
import os
import socket
import threading
import time
import urllib.error
import urllib.request

from hypercorn.asyncio import serve
from hypercorn.config import Config

from .app import create_app

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765


def _find_free_port(host):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return sock.getsockname()[1]


class ServerHandle:
    """Handle to a running test server (spec section 7)."""

    def __init__(self, host, port, thread, stop_holder):
        self.host = host
        self.port = port
        self._thread = thread
        self._stop_holder = stop_holder

    @property
    def ws_url(self):
        return f"ws://{self.host}:{self.port}/ws"

    @property
    def http_url(self):
        return f"http://{self.host}:{self.port}"

    def control(self, method, path, body=None):
        """Call a control-plane endpoint. Returns (status, parsed_json)."""
        url = f"{self.http_url}{path}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            url,
            data=data,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as rsp:
                raw = rsp.read().decode("utf-8")
                return rsp.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as error:
            raw = error.read().decode("utf-8")
            try:
                payload = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                payload = {"raw": raw}
            return error.code, payload

    def stats(self):
        status, body = self.control("GET", "/control/stats")
        if status != 200:
            raise RuntimeError(f"stats request failed: {status} {body}")
        return body

    def stop(self, timeout=5):
        # Close live connections first (spec section 6, requirement 5: the
        # server must stop within the timeout, closing all live WebSocket
        # connections first). Hypercorn's graceful shutdown otherwise waits
        # for open connections to close on their own.
        try:
            self.control("POST", "/control/kill")
        except Exception:
            pass  # server may already be down
        loop, stop_event = self._stop_holder["stop"]
        loop.call_soon_threadsafe(stop_event.set)
        self._thread.join(timeout=timeout)
        if self._thread.is_alive():
            raise RuntimeError("Test server did not stop within timeout")

    def _wait_ready(self, timeout=10):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                status, _ = self.control("GET", "/control/stats")
                if status == 200:
                    return
            except (urllib.error.URLError, ConnectionError, OSError):
                time.sleep(0.05)
        raise RuntimeError(
            f"Test server did not become ready within {timeout}s"
        )


def start_server(host=DEFAULT_HOST, port=0, tokens=None):
    """Start the test server in a background thread; blocks until ready.

    ``port=0`` picks a free ephemeral port. Returns a ServerHandle.
    """
    if not port:
        port = _find_free_port(host)

    app = create_app(tokens=tokens)
    config = Config()
    config.bind = [f"{host}:{port}"]
    config.accesslog = os.devnull
    config.errorlog = os.devnull

    loop = asyncio.new_event_loop()
    stop_holder = {}

    def run():
        asyncio.set_event_loop(loop)

        async def main():
            stop_event = asyncio.Event()
            stop_holder["stop"] = (loop, stop_event)
            await serve(app, config, shutdown_trigger=stop_event.wait)

        try:
            loop.run_until_complete(main())
        finally:
            loop.close()

    thread = threading.Thread(
        target=run, name="mab73-test-server", daemon=True
    )
    thread.start()

    handle = ServerHandle(host, port, thread, stop_holder)
    handle._wait_ready()
    return handle