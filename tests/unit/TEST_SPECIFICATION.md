# Unit Test Specification — Connection Pool

Defines the expected behaviour verified by the unit test suite
(`tests/unit/`). Each requirement lists the pool behaviour and the test(s)
that verify it. Error codes are the `ConnectionPoolError.error_code` values
raised by the pool (sync `2xxxx`, async `1xxxx`).

## 1. Initialisation

| ID | Behaviour | Tests |
|---|---|---|
| U-INIT-1 | A new pool starts closed (`_closed_pool is True`) with an empty queue and documented defaults (min=3/max=6 for both sync and async). | `test_init_defaults` |
| U-INIT-2 | Constructor `**kwargs` are exposed as `self._<name>` attributes (e.g. `server_url` → `_server_url`). | `test_init_kwargs_exposed_as_attributes` |
| U-INIT-3 | Invalid constructor parameters raise `ValueError`: `max_connections < 1`, `min_connections < 0`, `min_connections > max_connections`, and a negative `ping_timeout` / `close_timeout` / `max_waiting_time` / `standby_time` / `max_lifetime` (9 cases each). | `test_init_invalid_parameters_raise_value_error` |
| U-INIT-4 | `standby_time=None` and `max_lifetime=None` are accepted (they disable the standby / max-lifetime checks). | `test_init_none_standby_and_max_lifetime_allowed` |
| U-INIT-5 | `standby_time=0` and `max_lifetime=0` are accepted (they disable the standby / max-lifetime checks). | `test_init_zero_standby_and_max_lifetime_allowed` |

## 2. Pool lifecycle

| ID | Behaviour | Tests |
|---|---|---|
| U-LIFE-1 | `start()` creates exactly `min_connections` connections via the factory and marks the pool open. | `test_start_creates_min_connections` |
| U-LIFE-2 | If the factory fails during start, a `ConnectionPoolError` is raised (sync 20702 / async 10702) and the pool remains closed. | `test_start_failure_raises_20702` / `test_start_failure_raises_10702` |
| U-LIFE-3 | The context manager initialises on entry and closes on exit; all created connections are closed after exit. | `test_context_manager_initialises_and_closes` |
| U-LIFE-4 | `stop()` closes every pooled connection and empties the queue. | `test_stop_closes_all_pooled_connections` |
| U-LIFE-5 | `check_pool_open()` reflects the open/closed state (sync and async). | `test_check_pool_open` |
| U-LIFE-6 | Closing a pooled connection during `_close_pool`/`stop()` is bounded by `close_timeout`; a hung close is force-skipped (left open) rather than blocking shutdown. | `test_close_pool_pooled_close_timeout_is_bounded` |
| U-LIFE-7 | Closing a loaned connection during `_close_pool`/`stop()` is bounded by `close_timeout`; a hung close is force-skipped (left open) rather than blocking shutdown. | `test_close_pool_loan_close_timeout_is_bounded` |
| U-LIFE-8 | If the keepalive thread is still alive after the join times out, `_close_pool` logs a timeout warning (20811) rather than the success message. | `test_close_pool_keepalive_join_timeout_logs_warning` |
| U-LIFE-9 | If the keepalive thread has stopped by the time the join returns, `_close_pool` logs the success message (20802) rather than a timeout warning. | `test_close_pool_keepalive_join_success_logs_stopped` |

## 3. Acquire / relinquish

| ID | Behaviour | Tests |
|---|---|---|
| U-ACQ-1 | `man_acquire_conn()` returns a pooled connection and tracks it as loaned (keyed by `id(conn)`). | `test_acquire_returns_pooled_connection_and_tracks_loan` |
| U-ACQ-2 | `man_relinquish_conn()` returns the connection to the pool and clears the loan. | `test_relinquish_returns_connection_to_pool` |
| U-ACQ-3 | When `min_connections < 1`, a relinquished connection is closed rather than pooled. | `test_relinquish_closes_connection_when_min_below_one` |
| U-ACQ-4 | When the pool is empty but below `max_connections`, acquire creates a supplementary connection. | `test_acquire_creates_supplementary_connection_when_pool_empty` |
| U-ACQ-5 | When the pool is exhausted and at `max_connections`, acquire waits up to `max_waiting_time` then raises `ConnectionPoolError` (sync 21304 / async 11304). | `test_acquire_times_out_when_pool_exhausted` |
| U-ACQ-6 | Relinquishing a connection not tracked in `_loaned_connections` (an "unknown" connection) closes it rather than leaking it. | `test_relinquish_unknown_connection_is_closed` |
| U-ACQ-7 | A failure while closing an unknown relinquished connection is swallowed (logged via `ConnectionPoolError`) and does not propagate to the caller. | `test_relinquish_unknown_connection_close_error_does_not_propagate` |
| U-ACQ-8 | A supplementary connection created on acquire is ping-validated (`_ensure_alive_conn`) before being loaned; a dead one is closed and replaced. | `test_acquire_supplementary_connection_is_ping_validated` / `test_async_acquire_supplementary_connection_is_ping_validated` |
| U-ACQ-9 | A connection obtained via the timed-wait path is ping-validated (`_ensure_alive_conn`) before being loaned; a dead one is closed and replaced. | `test_acquire_waited_connection_is_ping_validated` / `test_async_acquire_waited_connection_is_ping_validated` |

## 4. Ping check (`_ping_check`)

| ID | Behaviour | Tests |
|---|---|---|
| U-PING-1 | A successful ping returns the same connection; it is not closed. | `test_ping_check_success_returns_same_connection` / `test_async_ping_check_success_returns_same_connection` |
| U-PING-2 | A failed ping (exception) closes the old connection, creates a replacement, validates it, and returns the replacement. | `test_ping_check_failure_replaces_connection` / `test_async_ping_check_failure_replaces_connection` |
| U-PING-3 | A falsy ping response is treated as a failure (replacement occurs). | `test_ping_check_falsy_response_treated_as_failure` / `test_async_ping_check_falsy_response_treated_as_failure` |
| U-PING-4 | A dict response with `http_rspns_code > 299` is treated as a failure (replacement occurs). | `test_ping_check_dict_error_code_treated_as_failure` / `test_async_ping_check_dict_error_code_treated_as_failure` |
| U-PING-5 | If the replacement's ping also fails, a `ConnectionError` is raised (async: the specific "unable to replace" message); the old connection and the failed replacement are both closed, and the replacement's ping is confirmed to have been attempted. | `test_ping_check_replacement_ping_failure_raises` / `test_async_ping_check_replacement_ping_failure_raises` |
| U-PING-6 | A hung ping in `_ping_check` is bounded by `ping_timeout` (thread-based in sync); the hung ping is treated as a failure and a replacement is created. | `test_ping_check_hung_ping_is_bounded_by_timeout` |
| U-PING-7 | Closing a failed connection in `_ping_check` is bounded by `close_timeout` (thread-based in sync); a replacement is created and returned. | `test_ping_check_close_timeout_is_bounded` |

## 5. Ensure-alive (`_ensure_alive_conn`)

| ID | Behaviour | Tests |
|---|---|---|
| U-ALIVE-1 | A healthy, unaged connection is returned unchanged (pinged once, not closed). | `test_ensure_alive_healthy_connection_returned_unchanged` / `test_async_ensure_alive_healthy_connection_returned_unchanged` |
| U-ALIVE-2 | A connection whose ping fails is closed and replaced. | `test_ensure_alive_replaces_connection_with_failed_ping` / `test_async_ensure_alive_replaces_connection_with_failed_ping` |
| U-ALIVE-3 | An aged connection (`create_at` older than `max_lifetime * 0.9`) is replaced. | `test_ensure_alive_replaces_aged_connection` / `test_async_ensure_alive_replaces_aged_connection` |
| U-ALIVE-4 | If the replacement's ping fails, the exception is raised and the original connection is closed. | `test_ensure_alive_replacement_ping_failure_raises` / `test_async_ensure_alive_replacement_ping_failure_raises` |
| U-ALIVE-5 | A hung ping on the acquire path is bounded by `ping_timeout` (thread-based in sync); the hung ping is treated as a failure and a replacement is created. | `test_ensure_alive_hung_ping_is_bounded_by_timeout` / `test_async_ensure_alive_hung_ping_is_bounded_by_timeout` |

## 6. Standalone connections

| ID | Behaviour | Tests |
|---|---|---|
| U-STAND-1 | `get_standalone_connection()` yields a factory-created connection and closes it on exit. | `test_standalone_connection_yields_and_closes` / `test_async_standalone_connection_yields_and_closes` |
| U-STAND-2 | If the factory fails, `ConnectionPoolError` is raised (sync 21501 / async 11501). | `test_standalone_connection_factory_failure_raises_21501` / `test_async_standalone_connection_factory_failure_raises_11501` |

## 7. Keepalive

| ID | Behaviour | Tests |
|---|---|---|
| U-KEEP-1 | The keepalive thread/task starts only when `ping_interval` is an int > 0, and stops when the pool closes. | `test_keepalive_thread_started_when_ping_interval_positive` / `test_keepalive_thread_not_started_when_ping_interval_zero` / `test_async_keepalive_task_started_when_ping_interval_positive` / `test_async_keepalive_task_not_started_when_ping_interval_zero` |
| U-KEEP-2 | The keepalive loop pings idle pooled connections. | `test_keepalive_pings_idle_connections` / `test_async_keepalive_pings_idle_connections` |
| U-KEEP-3 | In standby mode, idle connections (unused for `standby_time`) are closed and not returned to the pool. | `test_keepalive_standby_closes_idle_connections` / `test_async_keepalive_standby_closes_idle_connections` |
| U-KEEP-4 | When the keepalive replaces an aged connection, the old connection is closed (not leaked) and a replacement is created. | `test_keepalive_replaces_aged_connection_closes_old` |
| U-KEEP-5 | When the pool is full as the keepalive returns a connection, the connection is closed (dropped) rather than the keepalive thread blocking on a blocking put. | `test_keepalive_pool_full_closes_connection_instead_of_blocking` |
| U-KEEP-6 | The sync keepalive logs via the class logger (`self._logger`), not a separate logger. | `test_keepalive_uses_class_logger_not_separate_logger` |
| U-KEEP-7 | When the async keepalive is cancelled mid-loop, the final "stopped" log (10911) is still emitted. | `test_async_keepalive_midloop_cancellation_logs_stopped` |
| U-KEEP-8 | When a `CancelledError` is raised during the async post-ping block, the connection is closed best-effort and the task exits (logs 10910/10911). | `test_async_keepalive_postping_cancellation_closes_conn_and_exits` |

## Notes

- Keepalive tests use integer `ping_interval` (≥ 1) because the pool guards
  thread/task creation with `isinstance(self._ping_interval, int)`.
- Timing-dependent keepalive assertions poll with a generous deadline (≤ 5s)
  and exit early once the condition holds.
- Timeout-bounding tests (U-LIFE-6/7, U-PING-6/7, U-ALIVE-5) assert the
  operation returns well before the underlying hang (a ~0.2s timeout vs a
  2–5s hang). In the sync pool the timeout is thread-based: a hung ping/close
  cannot be killed, so the helper thread lingers but the caller is unblocked.
  A hung close is force-skipped (the connection is left open, `closed is
  False`); a hung ping is treated as a failure and a replacement is created.