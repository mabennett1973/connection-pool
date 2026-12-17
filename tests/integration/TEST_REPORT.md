# Integration Test Report — Connection Pool

## Summary

| Metric | Value |
|---|---|
| Total integration tests | 14 |
| Passed | 14 |
| Failed | 0 |
| Skipped | 0 |
| Sync pool tests | 7 (`test_sync_pool_integration.py`) |
| Async pool tests | 7 (`test_async_pool_integration.py`) |
| Runtime | ~2.8s |
| Environment | Python 3.14.4, pytest 9.2.0, Quart 0.23.1, hypercorn 0.18.0, websockets 17.4, `.venv` |

## Execution

```bash
.venv/bin/python -m pytest tests/integration -q
# 14 passed in ~2.8s
```

The suite was executed multiple times (including as part of the full suite)
with consistent results — no flaky tests observed. Each test starts and stops
its own isolated server via the `server` fixture.

## Coverage assessment

The integration suite validates the pools against a realistic WebSocket
service:

- **Start/connect:** pool start opens `min_connections` real connections;
  acquired connections ping successfully.
- **Replacement:** server-side kill → pool detects the dead connection,
  replaces it via the factory, validates the replacement, and
  `connections_total` increments. Replacement ping failure surfaces the
  correct error (sync 21305 / async 11305).
- **Keepalive:** the keepalive thread/task sends real pings
  (`pings_received` increments).
- **Auth failure:** unknown token and handshake-acceptance outage fail pool
  start (sync 20702 / async 10702).
- **Close:** pool close returns `connections_open` to 0.

Error codes asserted end-to-end: 20702, 21305 (sync); 10702, 11305 (async).

## Limitations

- Failure modes are global (the server applies one ping mode to all
  connections); per-connection failure injection is out of scope for the test
  server (see `tests/server/docs/TEST_README.md` §11).
- The `ping_mode: silent` (client-side ping timeout) and `error_status`
  (dict status code) paths are not exercised end-to-end here; they are covered
  by the unit suite's `_ping_check` tests. The `silent` path would add several
  seconds of wall-clock time per test due to ping timeouts.
- Tests depend on real wall-clock timing for keepalive (integer
  `ping_interval` ≥ 1s) with polling deadlines; stable but adds ~1–2s.

## Outstanding issues

None. All integration tests pass.