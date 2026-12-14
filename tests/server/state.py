"""Shared mutable state for the test server (spec section 3.1, state.py).

One ServerState instance is created per app by create_app(); each instance
is fully independent so tests can run servers without state leakage.
"""

import threading

DEFAULT_TOKENS = {"valid-token-1": "user-a", "valid-token-2": "user-b"}
DEFAULT_PING_MODE = "normal"
VALID_PING_MODES = ("normal", "error_status", "silent", "close", "malformed")


class ServerState:
    """Holds the credential registry, failure-injection modes and counters."""

    def __init__(self, tokens=None):
        self._lock = threading.Lock()
        self.tokens = dict(tokens) if tokens is not None else dict(DEFAULT_TOKENS)
        self.ping_mode = DEFAULT_PING_MODE
        self.accept = True
        # Close callbacks for live connections (the bound Websocket.close
        # method, captured inside each handler's context). Used by
        # /control/kill. The Quart ``websocket`` global is a context-local
        # proxy, so the proxy itself cannot be stored and used from another
        # request context; its bound close method can.
        self.close_callbacks = set()
        self.counters = {
            "connections_total": 0,
            "auth_success": 0,
            "auth_failure": 0,
            "pings_received": 0,
            "pongs_sent": 0,
            "connections_killed": 0,
        }

    # -- counters ---------------------------------------------------------

    def record(self, name, amount=1):
        with self._lock:
            self.counters[name] += amount

    def stats(self):
        with self._lock:
            stats = dict(self.counters)
        stats["connections_open"] = len(self.close_callbacks)
        return stats

    # -- connection tracking -------------------------------------------------

    def register_connection(self, close_callback):
        with self._lock:
            self.close_callbacks.add(close_callback)
            self.counters["connections_total"] += 1

    def unregister_connection(self, close_callback):
        with self._lock:
            self.close_callbacks.discard(close_callback)

    def live_connections(self):
        with self._lock:
            return list(self.close_callbacks)

    # -- credential registry --------------------------------------------------

    def update_tokens(self, add=None, remove=None):
        with self._lock:
            for token, username in (add or {}).items():
                self.tokens[token] = username
            for token in remove or []:
                self.tokens.pop(token, None)
            return dict(self.tokens)

    # -- reset ------------------------------------------------------------------

    def reset(self, tokens=None):
        with self._lock:
            self.tokens = dict(tokens) if tokens is not None else dict(DEFAULT_TOKENS)
            self.ping_mode = DEFAULT_PING_MODE
            self.accept = True
            for name in self.counters:
                self.counters[name] = 0