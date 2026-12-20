# Unit Test Report — Connection Pool

## Summary

| Metric | Value |
|---|---|
| Total unit tests | 98 |
| Passed | 98 |
| Failed | 0 |
| Skipped | 0 |
| Sync pool tests | 52 (`test_sync_pool.py`, 44 functions) |
| Async pool tests | 46 (`test_async_pool.py`, 38 functions) |
| Runtime | ~8.3s |
| Environment | Python 3.14.4, pytest 9.2.0, `.venv` |

## Execution

```bash
.venv/bin/python -m pytest tests/unit -q
# 98 passed in 8.29s
```

The suite was executed multiple times (including as part of the full suite)
with consistent results — no flaky tests observed.

## Coverage assessment

The unit suite verifies the pool's core logic deterministically:

- **Lifecycle:** init/defaults, kwargs exposure, constructor parameter
  validation (invalid values raise `ValueError`; `None`/`0` standby &
  max-lifetime accepted), start (min connections, factory failure), stop,
  context manager, `check_pool_open` (sync and async).
- **Acquire/relinquish:** loan tracking, return-to-pool, close-when-min<1,
  supplementary connection creation, wait-timeout error paths, unknown-
  connection close (and swallowed close-error), and ping-validation of
  supplementary and waited connections before loan.
- **Replacement logic:** `_ping_check` and `_ensure_alive_conn` across
  healthy / failed-ping / falsy / dict-status-code / aged / failed-replacement
  scenarios — the paths most prone to regression — including close-on-failure
  of a failed replacement.
- **Timeout bounding:** hung pings are bounded by `ping_timeout` and hung
  closes by `close_timeout` (thread-based in sync, `asyncio.wait_for` in
  async), so a stuck connection cannot hang acquire, replacement or shutdown.
- **Standalone connections:** success and factory-failure error paths.
- **Keepalive:** thread/task start-stop gating, idle pinging, standby closure,
  aged-connection replacement (old connection closed), pool-full drop instead
  of blocking, class-logger usage, and async cancellation logging.

Error codes asserted: 20702, 21304, 21501 (sync); 10702, 11304, 11501
(async).

## Limitations

- Timing-dependent tests rely on real wall-clock intervals: keepalive tests
  use integer `ping_interval` (≥ 1s) with polling deadlines, and the
  timeout-bounding tests (U-LIFE-6/7, U-PING-6/7, U-ALIVE-5) assert the
  operation returns well before a simulated 2–5s hang. Both are stable but
  add a few seconds to the suite runtime.
- Unit tests use fake connections, so they do not validate real WebSocket
  transport behaviour — that is covered by the integration suite
  (`tests/integration/`).
- Code-coverage percentages are not collected (pytest-cov is not installed in
  the venv); coverage is assessed by behaviour, per the specification.

## Outstanding issues

None. All unit tests pass.