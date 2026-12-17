# Unit Test Report — Connection Pool

## Summary

| Metric | Value |
|---|---|
| Total unit tests | 53 |
| Passed | 53 |
| Failed | 0 |
| Skipped | 0 |
| Sync pool tests | 26 (`test_sync_pool.py`) |
| Async pool tests | 27 (`test_async_pool.py`) |
| Runtime | ~4.5s |
| Environment | Python 3.14.4, pytest 9.2.0, `.venv` |

## Execution

```bash
.venv/bin/python -m pytest tests/unit -q
# 53 passed in ~4.5s
```

The suite was executed multiple times (including as part of the full suite)
with consistent results — no flaky tests observed.

## Coverage assessment

The unit suite verifies the pool's core logic deterministically:

- **Lifecycle:** init/defaults, kwargs exposure, start (min connections,
  factory failure), stop, context manager, `check_pool_open` (async).
- **Acquire/relinquish:** loan tracking, return-to-pool, close-when-min<1,
  supplementary connection creation, wait-timeout error paths.
- **Replacement logic:** `_ping_check` and `_ensure_alive_conn` across
  healthy / failed-ping / falsy / dict-status-code / aged / failed-replacement
  scenarios — the paths most prone to regression.
- **Standalone connections:** success and factory-failure error paths.
- **Keepalive:** thread/task start-stop gating, idle pinging, standby closure.

Error codes asserted: 20702, 21304, 21501 (sync); 10702, 11304, 11501
(async).

## Limitations

- Keepalive timing tests rely on real wall-clock intervals (integer
  `ping_interval` ≥ 1s) with polling deadlines; they are stable but add ~2s
  to the suite runtime.
- Unit tests use fake connections, so they do not validate real WebSocket
  transport behaviour — that is covered by the integration suite
  (`tests/integration/`).
- Code-coverage percentages are not collected (pytest-cov is not installed in
  the venv); coverage is assessed by behaviour, per the specification.

## Outstanding issues

None. All unit tests pass.