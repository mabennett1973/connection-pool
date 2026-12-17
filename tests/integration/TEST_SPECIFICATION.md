# Integration Test Specification — Connection Pool

Defines the end-to-end behaviour verified by the integration test suite
(`tests/integration/`) against the Quart WebSocket test server. Each
requirement lists the pool behaviour, the server feature used to exercise it,
and the test(s) that verify it.

## 1. Pool start and connection

| ID | Behaviour | Server feature | Tests |
|---|---|---|---|
| I-START-1 | Starting the pool opens `min_connections` real WebSocket connections. | `GET /control/stats` → `connections_total` | `test_sync_pool_starts_and_connects` / `test_async_pool_starts_and_connects` |
| I-START-2 | An acquired connection can ping the server successfully. | default token registry, `ping_mode: normal` | same as I-START-1 |
| I-START-3 | An unknown token is rejected at the handshake (401); pool start raises `ConnectionPoolError` (sync 20702 / async 10702). | unknown token | `test_sync_pool_auth_failure_start_fails` / `test_async_pool_auth_failure_start_fails` |
| I-START-4 | With handshake acceptance disabled, every connection is rejected (401); pool start raises `ConnectionPoolError` (sync 20702 / async 10702). | `POST /control/accept {"accept": false}` | `test_sync_pool_accept_outage_start_fails` / `test_async_pool_accept_outage_start_fails` |

## 2. Connection replacement

| ID | Behaviour | Server feature | Tests |
|---|---|---|---|
| I-REPL-1 | After the server kills all live connections, the next acquire detects the dead connection, replaces it via the factory, validates the replacement, and `connections_total` increments. | `POST /control/kill`, then `GET /control/stats` | `test_sync_pool_replaces_killed_connection` / `test_async_pool_replaces_killed_connection` |
| I-REPL-2 | When the replacement connection's validation ping also fails, the pool closes the failed replacement and raises `ConnectionPoolError` (sync 21305 / async 11305) rather than handing back a dead connection. | `POST /control/ping_mode {"mode": "close"}` | `test_sync_pool_replacement_ping_failure_raises` / `test_async_pool_replacement_ping_failure_raises` |

## 3. Keepalive

| ID | Behaviour | Server feature | Tests |
|---|---|---|---|
| I-KEEP-1 | With `ping_interval` > 0, the keepalive thread/task pings idle pooled connections; the server counts each ping. | `GET /control/stats` → `pings_received` | `test_sync_pool_keepalive_sends_pings` / `test_async_pool_keepalive_sends_pings` |

## 4. Pool close

| ID | Behaviour | Server feature | Tests |
|---|---|---|---|
| I-CLOSE-1 | After the pool context exits, every connection is closed and `connections_open` returns to 0. | `GET /control/stats` → `connections_open` | `test_sync_pool_close_returns_connections_to_zero` / `test_async_pool_close_returns_connections_to_zero` |

## Notes

- Each test runs against a fresh, isolated server (the `server` fixture), so
  counters start at zero and tests do not interfere.
- Tests that disable keepalive use `ping_interval=0` for determinism.
- Keepalive tests use an integer `ping_interval` (≥ 1) and poll server
  counters with a generous deadline.
- The `ping_mode: error_status` dict-status-code path is exercised in the
  unit suite (`_ping_check`); the integration suite focuses on connection
  drop (`close` mode) and server-side kill for the replacement paths.