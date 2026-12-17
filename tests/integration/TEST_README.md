# Integration Tests — Connection Pool

Integration tests for `ConnectionPoolSyncClass` and
`ConnectionPoolAsyncClass` against the **real Quart WebSocket test server**
(`tests/server/`). These verify the full stack: real WebSocket connections,
real ping/pong, real server-side kills and failure injection via the control
plane.

## Structure

| File | Purpose |
|---|---|
| `conftest.py` | `server` fixture — starts a fresh, isolated test server per test and stops it on teardown. |
| `pool_test_support.py` | Reusable test doubles: `WebSocketConnection` / `AsyncWebSocketConnection` (real WebSocket connections wired to the pool's customisation points), `SyncWebSocketPool` / `AsyncWebSocketPool` (pool subclasses), and `wait_for_stats` / `wait_for_stats_async` polling helpers. |
| `test_sync_pool_integration.py` | 7 tests for the synchronous pool. |
| `test_async_pool_integration.py` | 7 tests for the asynchronous pool. |

## Prerequisites

The test server requires `quart`, `hypercorn` and `websockets` (all in the
`dev` extras of `pyproject.toml`). Install into the venv if missing:

```bash
.venv/bin/pip install quart websockets pytest
```

## Running

```bash
.venv/bin/python -m pytest tests/integration -v
```

## Approach

- **Real server, isolated per test.** The `server` fixture starts a fresh
  Quart app (own state, own ephemeral port) for each test, so tests never
  share state. See `tests/server/docs/TEST_README.md`.
- **Pool customisation points wired to the server.** `SyncWebSocketPool` /
  `AsyncWebSocketPool` override `_connection_factory`, `_connection_close`
  and `_perform_ping` to connect to the server's `/ws` endpoint and ping it.
- **Deterministic failure injection.** The control plane
  (`/control/ping_mode`, `/control/accept`, `/control/kill`,
  `/control/stats`) forces success/failure conditions and exposes server-side
  counters for assertions.
- **Async stats polling.** Async tests use `wait_for_stats_async`, which runs
  the blocking stats call in a worker thread so the event loop stays free to
  service the WebSocket client (needed for close-handshake completion after
  `/control/kill`).
- **Keepalive note.** As in the unit suite, the keepalive thread/task only
  starts when `ping_interval` is an int > 0.

## Coverage

Pool start creates `min_connections` real connections; acquire + ping
success; server-side kill → pool detects the dead connection, replaces it via
the factory and validates the replacement (`connections_total` increments);
replacement ping failure surfaces the correct `ConnectionPoolError` (sync
21305 / async 11305); keepalive sends real pings (`pings_received`
increments); authentication failure and handshake-acceptance outage fail pool
start (sync 20702 / async 10702); pool close returns `connections_open` to 0.

See `TEST_SPECIFICATION.md` for the behaviour-to-test mapping and
`TEST_REPORT.md` for the latest execution results.