# Test Server — Technical Documentation

A Quart-based WebSocket test server used as test infrastructure for the
`mab73-connection-pool` package.

- **Specification:** `tests/server/docs/test_server_spec.md` (what the server must do)
- **Implementation:** `tests/server/`
- **Smoke tests:** `tests/server/tests/test_server_smoke.py`

## 1. Overview

The connection pool needs a realistic WebSocket service to test against:
something the pool's connection classes can connect to, authenticate against,
and ping. The test server provides that, plus an HTTP **control plane** that
lets tests deterministically inject success and failure conditions (bad
credentials, ping timeouts, dropped connections, ...) and observe server-side
state (connection counts, ping counters).

It is **test infrastructure only** — not part of the shipped package. It runs
in-process (background thread) under pytest and is torn down automatically.

## 2. Architecture

```
┌────────────────────────────── test process ─────────────────────────────────┐
│                                                                             │
│  pytest main thread                     background thread                   │
│                                         ("mab73-test-server")               │
│  ┌─────────────────┐                    ┌──────────────────────────────┐    │
│  │ test code       │  HTTP (urllib)     │ Hypercorn event loop         │    │
│  │ + fixtures      │ ─────────────────► │  └─ Quart app                │    │
│  │                 │    /control/*      │     ├─ /ws      (WebSocket)  │    │
│  │                 │                    │     └─ /control/* (HTTP)     │    │
│  │ WebSocket       │ ══ ws:// ════════► │                              │    │
│  │ client          │                    │                              │    │
│  └─────────────────┘                    └──────────────────────────────┘    │
└─────────────────────────────────────────────────────────────────────────────┘
```

- **Quart** provides the ASGI application: the `/ws` WebSocket endpoint and
  the `/control/*` HTTP API.
- **Hypercorn** is the ASGI server running the Quart app. Quart's WebSocket
  support requires an ASGI server with WebSocket capability; Hypercorn is
  Quart's companion server (installed alongside Quart). The harness uses
  Hypercorn's documented programmatic API: `Config().bind` and
  `hypercorn.asyncio.serve(app, config, shutdown_trigger=...)`.
- The server runs in a **daemon background thread** with its own asyncio
  event loop, so both sync and async test code can interact with it without
  blocking the pytest thread.
- Each `create_app()` call produces a **fully isolated** app instance with
  its own state (tokens, ping mode, counters, live connections). Servers
  started for different tests never share state.

### 2.1 Module layout

| Module | Responsibility |
|---|---|
| `tests/server/app.py` | `create_app()` factory; `/ws` WebSocket endpoint; `/control/*` routes |
| `tests/server/state.py` | `ServerState`: token registry, ping mode, accept flag, counters, live-connection registry |
| `tests/server/auth.py` | Token extraction (query param / Bearer header) and validation |
| `tests/server/harness.py` | `start_server()` and `ServerHandle`: lifecycle, URLs, control-plane client |
| `tests/server/__init__.py` | Public exports: `create_app`, `ServerHandle`, `start_server` |

## 3. Dependencies

| Package | Role | Status |
|---|---|---|
| `quart` | ASGI application framework (WebSocket + HTTP routes) | in `pyproject.toml` dev extras |
| `hypercorn` | ASGI server with WebSocket support | installed with Quart |
| `websockets` | Test clients (`websockets.sync.client`, `websockets.asyncio.client`) | in `pyproject.toml` dev extras |
| `pytest` | Test runner | in `pyproject.toml` dev extras |

Install into the venv:

```bash
.venv/bin/pip install quart websockets pytest
```

## 4. Quick start

### 4.1 In a test (recommended)

```python
import pytest

from tests.server import start_server


@pytest.fixture()
def server():
    handle = start_server()
    yield handle
    handle.stop()


def test_example(server):
    print(server.ws_url)    # ws://127.0.0.1:<port>/ws
    print(server.stats())   # {'connections_open': 0, ...}
```

The fixture starts a fresh, isolated server per test and stops it on
teardown.

### 4.2 Standalone (manual exploration)

```python
from tests.server import start_server

server = start_server(port=8765)   # fixed port; default port=0 picks a free one
print(server.ws_url)
# ... connect with any WebSocket client, e.g. the `websocat` CLI ...
server.stop()
```

### 4.3 First connection with the websockets client

```python
import json

from websockets.sync.client import connect

with connect("ws://127.0.0.1:8765/ws?token=valid-token-1") as ws:
    print(ws.recv())
    # {"type": "welcome", "user": "user-a"}
    ws.send(json.dumps({"type": "ping", "id": "1"}))
    print(ws.recv())
    # {"type": "pong", "id": "1", "status": "ok"}
```

### 4.4 Custom credentials

```python
server = start_server(tokens={"my-token": "my-user"})
# connect with: ws://.../ws?token=my-token  -> welcome user "my-user"
```

## 5. WebSocket protocol

### 5.1 Endpoint and authentication

- **URL:** `ws://<host>:<port>/ws`
- Authentication happens during the handshake. The client supplies a token
  either way (both are supported so tests can exercise both):
  1. **Query parameter:** `ws://host:port/ws?token=<token>`
  2. **Header:** `Authorization: Bearer <token>`

Outcomes:

| Condition | Result |
|---|---|
| Valid token | HTTP 101 upgrade; welcome message sent (see 5.2) |
| Unknown token | HTTP **401**, no upgrade |
| Missing/empty token | HTTP **401**, no upgrade |
| Handshake acceptance disabled (`/control/accept`) | HTTP **401** for every new connection, regardless of token |

WebSocket clients surface the 401 as
`websockets.exceptions.InvalidStatus` (the documented exception raised when a
handshake response rejects the upgrade).

**Default token registry:**

| Token | User |
|---|---|
| `valid-token-1` | `user-a` |
| `valid-token-2` | `user-b` |

Tokens can be added/removed at runtime via `POST /control/tokens` (see 6.2).

### 5.2 Welcome message

Immediately after a successful handshake the server sends one JSON text
message:

```json
{"type": "welcome", "user": "user-a"}
```

`user` is the username mapped from the token used. The first `recv()` on a
new connection always returns this — connection classes should consume it
before sending anything else.

### 5.3 Ping / pong

Client → server (JSON text frame):

```json
{"type": "ping", "id": "optional-correlation-id"}
```

Server → client in the default `normal` mode:

```json
{"type": "pong", "id": "optional-correlation-id", "status": "ok"}
```

The `id` is echoed back when supplied, otherwise `null`. Exactly one pong is
sent per ping in `normal` mode. Server behaviour changes under other ping
modes — see section 6.3.

### 5.4 Malformed input

A non-JSON text frame, a binary frame, or JSON without `"type": "ping"` is
answered with:

```json
{"type": "error", "error": "bad_message"}
```

The connection **stays open** — the server never crashes on garbage input.

### 5.5 Close codes

| Code | Reason | When |
|---|---|---|
| 1008 | `ping_failure` | ping mode `close` (server closes on ping) |
| 1012 | `service_restart` (default) | `POST /control/kill` |
| 1000 / 1001 | normal closure | client disconnect, server shutdown |

Clients detect closure via `websockets.exceptions.ConnectionClosed`
(`ConnectionClosedOK` for 1000/1001, `ConnectionClosedError` otherwise).

## 6. Control plane API

All control endpoints are plain HTTP + JSON on the same host/port as the
WebSocket endpoint. Base URL: `http://<host>:<port>`. Request bodies are
JSON; responses are JSON. These endpoints are for test use only.

### 6.1 `GET /control/stats`

Returns current counters and the number of open connections.

```json
{
  "connections_open": 1,
  "connections_total": 3,
  "auth_success": 2,
  "auth_failure": 1,
  "pings_received": 5,
  "pongs_sent": 4,
  "connections_killed": 0
}
```

| Field | Meaning |
|---|---|
| `connections_open` | Currently open WebSocket connections (live gauge) |
| `connections_total` | Cumulative connections accepted since start/reset |
| `auth_success` | Cumulative successful handshakes |
| `auth_failure` | Cumulative rejected handshakes (401s) |
| `pings_received` | Cumulative valid ping messages received |
| `pongs_sent` | Cumulative pong replies sent (not sent in `silent` mode) |
| `connections_killed` | Cumulative connections closed via `/control/kill` |

Typical assertions: `connections_total >= min_connections` after pool start;
`connections_total` increments after a kill + replacement; `pings_received`
increments during keepalive tests.

### 6.2 `POST /control/tokens`

Manage the credential registry.

Request (both keys optional):

```json
{"add": {"new-token": "user-c"}, "remove": ["valid-token-2"]}
```

Response `200` — the resulting registry:

```json
{"tokens": {"valid-token-1": "user-a", "new-token": "user-c"}}
```

Use cases: connect successfully with a freshly added token; fail with a
removed token; simulate credential revocation mid-test.

### 6.3 `POST /control/ping_mode`

Set the global ping behaviour. Applies to **all** subsequent pings on **all**
connections until changed.

Request:

```json
{"mode": "normal"}
```

| Mode | Server behaviour on receiving a ping | Pool path exercised |
|---|---|---|
| `normal` (default) | Reply `{"type": "pong", ..., "status": "ok"}` | `_perform_ping` success |
| `error_status` | Reply pong with `"status": "error"` and `"http_rspns_code": 503` | pool treats dict responses with `http_rspns_code > 299` as failure (`_ping_check` raises `ConnectionError`) |
| `silent` | No reply at all | client-side ping timeout (`ping_timeout`) |
| `close` | Close the connection (code 1008, reason `ping_failure`) without replying | ping failure via connection drop |
| `malformed` | Reply with a non-JSON frame | client parse failure |

Response `200`: `{"mode": "normal"}`.
Invalid mode → `400`: `{"error": "invalid mode; expected one of [...]"}`.

### 6.4 `POST /control/accept`

Toggle handshake acceptance globally.

Request:

```json
{"accept": false}
```

Response `200`: `{"accept": false}`.

When `false`, **every** new WebSocket handshake is rejected with 401
regardless of credentials — simulates a total auth outage. Existing
connections are unaffected.

### 6.5 `POST /control/kill`

Close all currently open WebSocket connections.

Request (both keys optional):

```json
{"code": 1012, "reason": "service_restart"}
```

Response `200`:

```json
{"killed": 2}
```

Use case: test pool recovery — after a kill, the pool must detect the dead
connection on the next ping/acquire and replace it via `_connection_factory`
(assert via `connections_total` incrementing).

### 6.6 `POST /control/reset`

Restore default state: default token registry, ping mode `normal`,
`accept: true`, all counters zeroed.

Response `200`: `{"reset": true}`.

Note: reset does **not** close live connections — it only resets state.
Per-test isolation is normally achieved by starting a fresh server per test
(the fixture pattern), not by resetting.

## 7. Test harness API

### 7.1 `start_server(host="127.0.0.1", port=0, tokens=None) -> ServerHandle`

Starts the server in a daemon background thread and **blocks until ready**
(polls `GET /control/stats` until it responds, 10s timeout).

- `port=0` (default) picks a free ephemeral port — safe for parallel tests.
- `tokens` optionally overrides the default credential registry.
- Raises `RuntimeError` if the server does not become ready in time.

### 7.2 `ServerHandle`

| Member | Description |
|---|---|
| `.host`, `.port` | Bound address |
| `.ws_url` | `ws://<host>:<port>/ws` — for WebSocket clients |
| `.http_url` | `http://<host>:<port>` — base for control calls |
| `.control(method, path, body=None)` | Call a control endpoint; returns `(status, parsed_json)`. Non-2xx statuses are returned, not raised |
| `.stats()` | Shortcut for `GET /control/stats`; returns the stats dict; raises `RuntimeError` on failure |
| `.stop(timeout=5)` | Graceful shutdown (closes live connections, joins the server thread); raises `RuntimeError` if it does not stop in time |

Example:

```python
server = start_server()
status, body = server.control("POST", "/control/ping_mode", {"mode": "silent"})
assert status == 200
stats = server.stats()
server.stop()
```

## 8. Using the server with the connection pool

The server is designed to sit behind the pool's customisation points
(`_connection_factory`, `_connection_close`, `_perform_ping`). Below are
example connection classes for pool tests.

### 8.1 Sync pool

```python
import json

from websockets.sync.client import connect as sync_connect

from mab73_connection_pool.classes.sync_conn_pool import ConnectionPoolSyncClass


class WebSocketConnection:
    """Sync WebSocket connection for pool tests."""

    def __init__(self, url, token):
        # legacy=True is the documented warning-free way to connect directly
        # (outside a `with` block); the pool owns the connection lifecycle
        # and is responsible for closing it. Plain connect() used directly
        # raises a DeprecationWarning on first use.
        self._ws = sync_connect(f"{url}?token={token}", legacy=True)
        welcome = json.loads(self._ws.recv(timeout=5))
        if welcome.get("type") != "welcome":
            raise ConnectionError(f"Unexpected handshake message: {welcome}")

    def ping(self):
        self._ws.send(json.dumps({"type": "ping"}))
        return json.loads(self._ws.recv(timeout=5))

    def close(self):
        try:
            self._ws.close()
        except Exception:
            pass


class TestConnectionPool(ConnectionPoolSyncClass):
    def _connection_factory(self, http_rspns_code=None):
        return WebSocketConnection(self._server_url, "valid-token-1")

    def _connection_close(self, conn):
        conn.close()

    def _perform_ping(self, conn):
        return conn.ping()
```

Usage in a test:

```python
def test_pool_starts_and_pings(server):
    pool = TestConnectionPool(
        server_url=server.ws_url,
        min_connections=2,
        max_connections=3,
        ping_interval=0,   # disable keepalive for determinism
    )
    with pool:
        assert server.stats()["connections_total"] >= 2
        with pool.acquire_conn() as conn:
            assert conn.ping()["status"] == "ok"
```

Notes:

- The pool's `__init__` accepts arbitrary `**kwargs` and exposes them as
  `self._<name>`, which is how `server_url` is passed through to the
  connection factory.
- `_perform_ping` returns the parsed pong dict. The pool's `_ping_check`
  treats a dict with `http_rspns_code > 299` as a failure, so setting
  `ping_mode` to `error_status` (503) exercises the replacement path.
- Set `ping_interval=0` in tests that don't exercise keepalive, to avoid
  background pings interfering with assertions.
- The sync client's `close()` performs the closing handshake and waits for
  it to complete (bounded by the connection's `close_timeout`, default 10s,
  configurable via `connect(..., close_timeout=...)`). It takes no `timeout`
  argument — use `wait_closed(timeout=...)` if you need a bounded wait.
- The sync client's `connect()` must be used as a context manager. To hold
  a connection outside a `with` block (as a pool does), pass `legacy=True`
  — otherwise a `DeprecationWarning` is raised on first use. The async
  client's `await connect(...)` is a documented direct form and does not
  warn.

### 8.2 Async pool

```python
import json

import websockets.asyncio.client as aio_client

from mab73_connection_pool.classes.async_conn_pool import ConnectionPoolAsyncClass


class AsyncWebSocketConnection:
    """Async WebSocket connection for pool tests."""

    def __init__(self, ws):
        self._ws = ws

    @classmethod
    async def create(cls, url, token):
        ws = await aio_client.connect(f"{url}?token={token}")
        welcome = json.loads(await ws.recv())
        if welcome.get("type") != "welcome":
            await ws.close()
            raise ConnectionError(f"Unexpected handshake message: {welcome}")
        return cls(ws)

    async def ping(self):
        await self._ws.send(json.dumps({"type": "ping"}))
        return json.loads(await self._ws.recv())

    async def close(self):
        await self._ws.close()


class TestAsyncConnectionPool(ConnectionPoolAsyncClass):
    async def _connection_factory(self):
        return await AsyncWebSocketConnection.create(
            self._server_url, "valid-token-1"
        )

    async def _connection_close(self, conn):
        await conn.close()

    async def _perform_ping(self, conn):
        return await conn.ping()
```

### 8.3 Failure-scenario patterns

```python
def test_ping_timeout_replacement(server):
    # Server stops replying to pings -> client-side ping timeout.
    server.control("POST", "/control/ping_mode", {"mode": "silent"})
    # ... acquire a connection with a short ping_timeout and assert the
    #     pool replaces it; connections_total should increment.


def test_server_side_drop(server):
    # Server kills live connections -> pool must recover on next use.
    server.control("POST", "/control/kill")
    # ... acquire and assert recovery.


def test_auth_outage(server):
    # All new handshakes rejected -> pool start fails / replacement fails.
    server.control("POST", "/control/accept", {"accept": False})
    # ... assert ConnectionPoolError from pool start.
```

The full behaviour-to-feature mapping is in the specification, section 8
(`tests/server/docs/test_server_spec.md`).

## 9. Running the tests

```bash
# Server smoke tests (17 tests)
.venv/bin/python -m pytest tests/server/tests/test_server_smoke.py -v

# Everything
.venv/bin/python -m pytest
```

The smoke suite covers:

- Server lifecycle (start, stats, stop via fixture)
- Auth success via query parameter and Bearer header
- Auth failure: unknown token, missing credentials, accept-outage (all 401)
- Token registry add/remove (including revocation)
- All five ping modes: `normal`, `error_status`, `silent`, `close`,
  `malformed`, plus rejection of an invalid mode (400)
- Malformed client input (error reply, connection stays open)
- `/control/kill` (close code delivery, counter updates)
- `/control/reset` (defaults restored)
- Async client ping and auth failure

## 10. Implementation notes

- **Why Hypercorn:** Quart's `@app.websocket` routes require an ASGI server
  with WebSocket support. The harness uses Hypercorn's documented
  programmatic API (`Config().bind`, `hypercorn.asyncio.serve` with
  `shutdown_trigger`) — the same pattern as the official Hypercorn
  "API Usage" guide.
- **Context-local `websocket` global:** inside a Quart websocket handler the
  `request` global is not available; the `websocket` global provides
  `args`/`headers` (Quart websockets how-to guide). The global is a
  context-local proxy, so the server captures the **bound `websocket.close`
  method** at accept time and stores that callable for `/control/kill` — the
  proxy itself cannot be used from another request context.
- **Handshake rejection:** returning a `(body, 401)` tuple from the
  websocket handler is Quart's documented rejection pattern ("return from
  the websocket function as you would with a route function"). Clients see
  `websockets.exceptions.InvalidStatus`.
- **Client disconnects:** Quart raises `asyncio.CancelledError`, which the
  handler re-raises as the documentation requires; the `finally` block
  unregisters the connection so `connections_open` stays accurate.
- **Threading:** the server thread is a daemon. `stop()` sets the shutdown
  event via `loop.call_soon_threadsafe` and joins the thread (Hypercorn
  performs a graceful shutdown when the `shutdown_trigger` returns).
- **Isolation:** all mutable state lives on the app instance
  (`app.server_state`); each `create_app()`/`start_server()` is independent.
  Use the per-test fixture rather than sharing one server across tests.
- **Logging:** the server logs via the `mab73_connection_pool.test_server`
  logger (auth attempts, pings, closes). Hypercorn access/error logs are
  redirected to devnull by the harness to keep test output clean.

## 11. Limitations

- No TLS — `ws://` only (no `wss://`).
- Failure modes are global, not per-connection (all connections share the
  current ping mode).
- Authentication is static tokens only (no expiry, no OAuth).
- `/control/reset` does not close live connections.
- Single process, no persistence; state is lost when the server stops.