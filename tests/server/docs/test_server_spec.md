# Test Server Specification — WebSocket Connection Pool Test Server

## 1. Purpose

This document specifies a test server used to exercise the connection pool
implementations in `mab73_connection_pool` (`ConnectionPoolSyncClass` and
`ConnectionPoolAsyncClass`). The server provides a WebSocket endpoint that
test connection classes (subclasses of the pool base classes) can connect to,
authenticate against, and ping. It also provides a control plane so tests can
deterministically force success and failure conditions.

The server is **test infrastructure only** — it is not part of the shipped
package. It lives under `tests/` and is started/stopped by the test harness.

## 2. Technology

- **Framework:** Quart (already declared in `pyproject.toml` dev dependencies).
- **Transport:** WebSocket (Quart's native `@app.websocket` support, which
  uses the `websockets` library under the hood).
- **Client libraries under test:** the sync pool tests will use a sync
  WebSocket client (e.g. `websockets.sync.client` or `websocket-client`);
  the async pool tests will use `websockets` (async). Both must be added to
  dev dependencies when the test suite is implemented.
- **Python:** >= 3.11 (per `pyproject.toml`).

## 3. Architecture

The server is a single Quart application with two logical surfaces:

1. **WebSocket endpoint** — `/ws` — the "real" service the connection pool
   talks to.
2. **Control plane (HTTP)** — `/control/*` — a plain HTTP API used *only by
   tests* to configure server behaviour, inject failures, and inspect state.

### 3.1 Suggested file layout

```
tests/
    server/
        __init__.py
        app.py            # Quart app factory: create_app()
        auth.py           # Credential validation logic
        state.py          # Shared mutable server state (failure modes, counters)
        harness.py        # Test harness: start/stop server, wait for readiness
```

The app must be created via a factory function `create_app() -> Quart` so
each test module (or fixture) can get a fresh, isolated instance.

## 4. WebSocket Endpoint

### 4.1 Route

- **Path:** `/ws`
- **Scheme:** `ws://` (no TLS required for tests; TLS is out of scope).
- **Default bind:** `127.0.0.1:8765` (configurable; see §7).

### 4.2 Connection handshake and authentication

Authentication happens **during the WebSocket handshake**, before the
connection is accepted. The client supplies credentials in one of two ways
(the test client wrapper must support both so both auth styles can be tested):

1. **Query parameter:** `ws://host:port/ws?token=<token>`
2. **Header:** `Authorization: Bearer <token>`

Rules:

- A connection is **accepted** only if the supplied credential matches a
  known token (see §4.3).
- On **authentication failure**, the server must reject the handshake with
  HTTP status **401** and close the WebSocket (no upgrade). The client
  library will surface this as a connection error — this is the expected
  observable behaviour for failure tests.
- On **success**, the server accepts the connection and immediately sends a
  first message (see §4.4).

### 4.3 Credentials

- The server holds a registry of valid tokens. Default registry (configurable
  at app creation):
  - `{"valid-token-1": "user-a", "valid-token-2": "user-b"}`
- Tests may add/remove tokens at runtime via the control plane (§5.1) so
  they can test "credentials revoked mid-session" scenarios.
- An empty/missing credential is always a failure (401).

### 4.4 Post-connection welcome message

Immediately after a successful handshake the server sends one JSON text
message:

```json
{"type": "welcome", "user": "<username for the token used>"}
```

The test connection class may assert on this in `_conn_processor` to confirm
the connection is fully established.

### 4.5 Ping / pong protocol

The pool's `_perform_ping` implementation (in the test connection subclass)
sends a ping over the WebSocket and waits for a reply. The server's behaviour
is defined by the **ping mode** (see §5.2):

- **Client ping message** (JSON text frame):

  ```json
  {"type": "ping", "id": "<optional client-supplied correlation id>"}
  ```

- **Server pong reply** (JSON text frame), sent in `ping_mode == "normal"`:

  ```json
  {"type": "pong", "id": "<echoed id or null>", "status": "ok"}
  ```

- The server must reply to each ping with exactly one pong (in normal mode).
- The test client's `_perform_ping` should treat receipt of a `pong` with
  `status == "ok"` as success. To exercise the pool's dict-with-status-code
  path, the pong may optionally include `"http_rspns_code": 200`; the pool
  treats any value > 299 as failure, so failure-mode pongs use
  `"http_rspns_code": 503` (see §5.2).

### 4.6 Malformed input handling

- A non-JSON text frame, or JSON without a recognised `type`, must be
  answered with:

  ```json
  {"type": "error", "error": "bad_message"}
  ```

  and the connection stays open (the server must not crash on garbage input).
- A binary frame is treated the same as a malformed text frame.

### 4.7 Connection close behaviour

- When the client disconnects, the server removes the connection from its
  tracking state and logs the event (for test assertions).
- The server must handle abrupt disconnects (client process killed, TCP reset)
  without raising unhandled exceptions.## 5. Control Plane (HTTP)

All control endpoints are plain HTTP (JSON in/out), bound to the same host
and port as the WebSocket endpoint. They are for test use only.

### 5.1 `POST /control/tokens` — manage the credential registry

- Body: `{"add": {"<token>": "<username>"}, "remove": ["<token>", ...]}`
- Returns `200` with the resulting registry.
- Used to test: successful auth with a new token, auth failure with an
  unknown token, and revocation of a token while connections are live.

### 5.2 `POST /control/ping_mode` — set ping behaviour

- Body: `{"mode": "<mode>"}` where mode is one of:

  | Mode | Server behaviour on receiving a ping |
  |---|---|
  | `normal` | Reply with `pong` / `status: ok` (default). |
  | `error_status` | Reply with `pong` but `"http_rspns_code": 503` — exercises the pool's dict-status-code failure path (`_ping_check` raises `ConnectionError` when code > 299). |
  | `silent` | Do not reply at all — exercises client-side ping timeout (`ping_timeout` in the pool). |
  | `close` | Close the WebSocket connection (code 1008, reason `ping_failure`) without replying — exercises ping failure via connection drop. |
  | `malformed` | Reply with a non-JSON frame — exercises client parse failure. |

- Returns `200` with the current mode.
- Modes apply to **all** subsequent pings on **all** connections until
  changed. A mode of `once` may be added later if per-connection control is
  needed (out of scope for v1).

### 5.3 `POST /control/accept` — control handshake acceptance

- Body: `{"accept": true|false}`
- When `false`, **all** new WebSocket handshakes are rejected with 401
  regardless of credentials — simulates a total auth outage. Existing
  connections are unaffected.
- Returns `200`.

### 5.4 `POST /control/kill` — disconnect live connections

- Body: `{"code": 1012, "reason": "service_restart"}` (both optional, with
  defaults).
- Closes all currently open WebSocket connections with the given close code.
- Used to test pool recovery: the pool must detect the dead connection on
  next ping/acquire and replace it via `_connection_factory`.
- Returns `200` with the number of connections killed.

### 5.5 `GET /control/stats` — observability

Returns JSON with:

```json
{
  "connections_open": 0,
  "connections_total": 0,
  "auth_success": 0,
  "auth_failure": 0,
  "pings_received": 0,
  "pongs_sent": 0,
  "connections_killed": 0
}
```

Tests use these counters to assert that the pool actually opened/replaced the
expected number of connections (e.g. `min_connections` connections at pool
start, one replacement after a kill, etc.).

### 5.6 `POST /control/reset` — reset state

- Clears all counters and restores default ping mode (`normal`),
  `accept: true`, and the default token registry.
- Used by test fixtures between tests for isolation.

## 6. Behavioural Requirements

1. **Determinism:** every failure mode must be triggerable on demand via the
   control plane; no test may depend on timing races other than explicit
   timeouts.
2. **Isolation:** each `create_app()` instance has independent state; the
   harness must be able to run servers for multiple tests without leakage.
3. **Concurrency:** the server must handle at least 10 simultaneous
   WebSocket connections (pool `max_connections` defaults are ≤ 6, but head
   room is required for stress tests).
4. **No unhandled exceptions:** any client misbehaviour (garbage frames,
   abrupt closes, half-open sockets) must be caught and logged, never crash
   the server.
5. **Fast shutdown:** the server must stop within 2 seconds of a shutdown
   request, closing all live WebSocket connections first.
6. **Logging:** the server logs (via the standard `logging` module) every
   auth attempt, ping received, pong sent, and connection close, so tests can
   assert on server-side behaviour if needed.

## 7. Test Harness Requirements (`tests/server/harness.py`)

The harness wraps the Quart app so tests don't manage server lifecycle
directly:

- `start_server(host="127.0.0.1", port=0) -> ServerHandle`
  - Runs the Quart app in a background thread (sync tests) or as an asyncio
    task (async tests). Port `0` means "pick a free port"; the handle exposes
    the actual bound port.
  - Waits until the server is accepting connections (poll the control plane
    `/control/stats` until it responds) before returning.
- `ServerHandle` provides:
  - `ws_url` — e.g. `ws://127.0.0.1:<port>/ws`
  - `http_url` — e.g. `http://127.0.0.1:<port>`
  - `control(method, path, **json)` — convenience caller for the control
    plane (uses `urllib.request` or `httpx` to avoid extra deps).
  - `stats()` — shortcut for `GET /control/stats`.
  - `stop()` — shuts the server down and joins the thread/task.
- A pytest fixture (suggested name `test_server`) yields a started handle and
  stops it on teardown. A session-scoped fixture variant may be added later
  if per-test startup cost becomes a problem.

## 8. Mapping: Pool Behaviours → Server Features

| Pool behaviour to test | Server feature used |
|---|---|
| Pool start creates `min_connections` | `GET /control/stats` → `connections_total` after `start()` |
| Successful connection with valid credentials | Default token registry; connect to `/ws?token=valid-token-1` |
| Connection failure with invalid credentials | Unknown token, or `POST /control/accept {"accept": false}` |
| Credential revocation | `POST /control/tokens {"remove": [...]}` then reconnect |
| `_perform_ping` success path | `ping_mode: normal` (default) |
| `_perform_ping` dict with `http_rspns_code > 299` | `ping_mode: error_status` |
| `_perform_ping` timeout (`ping_timeout`) | `ping_mode: silent` |
| Ping failure via dropped connection | `ping_mode: close` |
| `_ping_check` connection replacement | `POST /control/kill`, then acquire a connection and assert a new one was created (`connections_total` increments) |
| `_ensure_alive_conn` replacement on failed ping | `ping_mode: error_status` or `close`, then `acquire_conn` |
| Keepalive loop pinging idle connections | Short `ping_interval` on the pool + `stats().pings_received` |
| `max_lifetime` / aged connection replacement | `ping_mode: close` + short `max_lifetime`, assert replacement |
| Pool close shuts down cleanly | `stats().connections_open` returns to 0 after `stop()` |
| Standby mode closes idle connections | `POST /control/kill` + `standby_time`, assert `connections_open` drops |

## 9. Out of Scope (v1)

- TLS / `wss://`.
- Per-connection or per-request failure injection (global modes only).
- Authentication beyond static tokens (no OAuth, no expiry).
- Load/stress testing beyond the 10-connection concurrency requirement.
- Persistence of any kind.