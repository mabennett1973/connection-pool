# Unit Tests — Connection Pool

Unit tests for `ConnectionPoolSyncClass` and `ConnectionPoolAsyncClass`.
They verify the pool logic **in isolation** using fake connections — no
network, no test server — so they are fast and fully deterministic.

## Structure

| File | Purpose |
|---|---|
| `fake_connections.py` | Test doubles: `FakeConnection` / `AsyncFakeConnection` (controllable ping/close) and `RecordingSyncPool` / `RecordingAsyncPool` (record factory/close calls, optional factory failure). |
| `test_sync_pool.py` | 44 test functions (52 cases) for the synchronous pool. `test_init_invalid_parameters_raise_value_error` is parametrised ×9. |
| `test_async_pool.py` | 38 test functions (46 cases) for the asynchronous pool. `test_init_invalid_parameters_raise_value_error` is parametrised ×9. |

## Running

```bash
.venv/bin/python -m pytest tests/unit -v
```

## Approach

- **Test doubles, not mocks of internals.** `RecordingSyncPool` /
  `RecordingAsyncPool` subclass the real pool and override only the
  customisation points (`_connection_factory`, `_connection_close`). All
  other pool logic runs for real.
- **Deterministic control of ping behaviour.** Each fake connection exposes
  `ping_result` (the value returned by `ping()`) and `ping_raises` (an
  exception to raise), so success/failure paths are exercised without timing
  races.
- **Internal methods called directly.** `_ping_check` and
  `_ensure_alive_conn` are invoked with crafted `conn_itm` dicts to test
  replacement logic (healthy / failed-ping / aged / failed-replacement)
  without waiting on keepalive cycles.
- **Async pools run inside `asyncio.run()`.** Each async test creates its
  pool inside the coroutine so the pool's `asyncio.Queue` / `asyncio.Lock`
  bind to that loop.
- **Keepalive note.** The keepalive thread/task only starts when
  `ping_interval` is an **int > 0** (the pool guards with
  `isinstance(self._ping_interval, int)`); keepalive tests therefore use
  integer intervals and poll with a generous deadline.

## Coverage

Initialisation/kwargs, constructor parameter validation (invalid values raise
`ValueError`; `None`/`0` standby & max-lifetime accepted), start (min
connections, factory failure → 20702 / 10702), stop, context manager,
acquire/relinquish (loan tracking, return to pool, close-when-min<1,
supplementary connection, wait-timeout → 21304 / 11304, unknown-connection
close and swallowed close-error, ping-validation of supplementary and waited
connections), `_ping_check` (success, failed ping, falsy response, dict
`http_rspns_code > 299`, failed replacement closed, hung-ping and close
timeouts bounded), `_ensure_alive_conn` (healthy, failed ping, aged, failed
replacement, hung-ping timeout bounded), standalone connections (success,
factory failure → 21501 / 11501), keepalive (thread/task start-stop, pings
idle connections, standby closes idle connections, aged-connection
replacement closes the old connection, pool-full drop instead of blocking,
class-logger, async cancellation logging), and `check_pool_open` (sync and
async).

See `TEST_SPECIFICATION.md` for the detailed behaviour-to-test mapping and
`TEST_REPORT.md` for the latest execution results.