# Technical Description — connection-pool

This document describes the architecture, internals, and implementation details of the
`connection-pool` package. It complements the user-facing [`README.md`](../README.md)
and is intended for developers who need to understand, extend, or maintain the library.

> **A note on names:** the project is `connection-pool` on GitHub. Because PyPI package
> names must be unique, it is published as `mab73-connection-pool` and imported as
> `mab73_connection_pool`. The `mab73` prefix appears only in installation commands and
> import statements.

---

## 1. Overview

`connection-pool` provides reusable connection-pool implementations for managing a
bounded set of long-lived connections (the reference use case is WebSocket connections, but
the design is transport-agnostic). It ships two parallel pool classes:

| Class | Module | Concurrency model |
|---|---|---|
| `ConnectionPoolSyncClass` | `classes/sync_conn_pool.py` | `threading` + `queue.Queue` |
| `ConnectionPoolAsyncClass` | `classes/async_conn_pool.py` | `asyncio` + `asyncio.Queue` / `asyncio.Lock` |

Both pools share the same conceptual design and public surface, but are implemented
independently (there is no shared base class) so that each can use the idiomatic primitives
of its concurrency model.

A third class, `ConnectionPoolError` (`classes/conn_pool_error.py`), is the library's error
type. It is a thin subclass of `mab73_apperror.AppError`.

The package is deliberately small: the entire implementation is three modules under
`src/mab73_connection_pool/classes/`. Both `__init__.py` files re-export the three public
classes (via `__all__`), so consumers can import them directly from the package root
(`from mab73_connection_pool import ...`) or from the `classes` subpackage
(`from mab73_connection_pool.classes import ...`). The re-exports are the same class objects
as those defined in the modules (no duplication), and the individual module paths also remain
importable (see [README → Import Options](../README.md#import-options)).

---

## 2. Architecture & Design

### 2.1 Design pattern: template method

The pools use the **template method** pattern. The base classes implement the full pool
machinery (lifecycle, keepalive, acquire/relinquish, health checking, replacement) and
delegate the protocol-specific steps to *customisation points* — protected methods that a
subclass overrides:

- `_connection_factory` — create a new connection.
- `_connection_close` — close a connection.
- `_conn_processor` — post-creation setup (e.g. authentication/handshake).
- `_perform_ping` — liveness check.
- `_preclose_actions` — hook run during pool shutdown.

The default implementations are placeholders (the factory returns `None`, the processor is a
no-op, the ping calls `conn.ping()`), so a subclass **must** override at least
`_connection_factory` (and usually `_connection_close` and `_perform_ping`) to be useful.

### 2.2 Parallel sync/async implementations

The sync and async pools are **not** built on a shared abstraction. They are separate classes
with mirrored logic. This avoids the complexity of abstracting over `threading` vs `asyncio`
primitives, at the cost of some duplication. When changing behaviour, both classes must be
updated in tandem to keep them consistent.

Key structural differences between the two:

| Aspect | Sync | Async |
|---|---|---|
| Queue | `queue.Queue(maxsize=max_connections)` | `asyncio.Queue(maxsize=max_connections)` |
| Loan/queue locking | `threading.Lock` | `asyncio.Lock` |
| Keepalive | daemon `threading.Thread`, stopped via `threading.Event` | `asyncio.Task`, stopped via cancellation |
| Context manager | `__enter__` / `__exit__` | `__aenter__` / `__aexit__` |
| `start` / `stop` | synchronous | `async` |
| `check_pool_open()` | sync method | `async` method |

Constructor defaults and the `_connection_factory` signature are identical in both
classes (see §5.1 and §11).

### 2.3 Module layout

```
src/mab73_connection_pool/
├── __init__.py                      # re-exports the three public classes
└── classes/
    ├── __init__.py                  # re-exports the three public classes
    ├── conn_pool_error.py           # ConnectionPoolError(AppError)
    ├── sync_conn_pool.py            # ConnectionPoolSyncClass
    └── async_conn_pool.py           # ConnectionPoolAsyncClass
```

---

## 3. Components

### 3.1 `ConnectionPoolError`

```python
from mab73_apperror import AppError

class ConnectionPoolError(AppError):
    pass
```

It adds no behaviour of its own; it exists so pool failures can be distinguished from other
`AppError`s. It inherits `AppError`'s constructor signature:

```python
AppError(
    message, error_code=0, client_message=None, error_param=None,
    error_sensitive_param=None, log_error=True, critical=False,
    next_action=None, next_action_data=None,
)
```

Notably, `AppError.__init__` **logs the error at construction time** (via `error` or
`critical` level) *only if* a logger has been configured on the class with
`AppError.configure(logger)`. If no logger is configured, constructing an `AppError` has no
side effects. This matters for the pool's error-handling strategy (see §8).

### 3.2 `ConnectionPoolSyncClass`

A thread-safe, blocking connection pool. See §4 for the public API and §6 for the lifecycle.

### 3.3 `ConnectionPoolAsyncClass`

An `asyncio`-native connection pool. Mirrors the sync class; see §6.3 for async-specific
differences.---

## 4. Public API

The following methods are the intended public surface. Everything else (methods and
attributes prefixed with `_`) is internal and may change without notice.

### 4.1 Lifecycle

| Method | Sync | Async | Description |
|---|---|---|---|
| `start()` | sync | `async` | Initialise the pool: create the queue, populate it with `min_connections`, start the keepalive worker. |
| `stop()` | sync | `async` | Shut the pool down: stop keepalive, close all pooled and loaned connections, clear state. |
| `__enter__` / `__exit__` | — | — | Sync context manager; calls `start()` / `stop()`. |
| `__aenter__` / `__aexit__` | — | — | Async context manager; calls `start()` / `stop()`. |
| `check_pool_open()` | sync | `async` | Returns `True` if the pool is open (not closed); `False` once `stop()`/`_close_pool` has begun. Does not check the connection count. |

### 4.2 Connection acquisition

| Method | Sync | Async | Description |
|---|---|---|---|
| `acquire_conn(closing_rqst=False)` | context manager | async context manager | Acquire a pooled connection for the duration of the `with` / `async with` block; it is automatically returned on exit. |
| `man_acquire_conn(closing_rqst=False)` | sync | `async` | Low-level acquire; returns a connection that **must** be returned with `man_relinquish_conn`. |
| `man_relinquish_conn(conn)` | sync | `async` | Return a connection obtained via `man_acquire_conn` to the pool. |
| `get_standalone_connection()` | context manager | async context manager | Create a one-off connection **outside** the pool (not tracked, not pooled); closed on exit. |

> **`closing_rqst` — shutdown-only escape hatch.** In normal use leave `closing_rqst` at its
> default of `False`. While the pool is open the flag has no effect. Once the pool is closed
> (`_closed_pool` is `True`), a request with `closing_rqst=False` raises
> `ConnectionError('Connection pool is closed')`, whereas `closing_rqst=True` bypasses that
> guard so a connection can still be obtained. It is intended **only** for code running inside
> a custom `_preclose_actions` override (see §5.5) — for example to release locks, commit work,
> or otherwise use a live connection while the pool is shutting down but before its connections
> are drained. Do not use it in normal application code.

### 4.3 Attributes

| Attribute | Description |
|---|---|
| `_min_connections`, `_max_connections` | Pool size bounds. |
| `_ping_interval`, `_ping_timeout`, `_close_timeout` | Timing configuration (seconds). |
| `_standby_time`, `_max_lifetime`, `_max_waiting_time` | Optional idle/lifetime/waiting limits. |
| `_connection_pool` | The underlying `Queue`. |
| `_loaned_connections` | Dict of `id(conn) → conn_itm` (a dict holding the connection and its `create_at`/`used_at` timestamps) for connections currently checked out. |
| `_closed_pool` | `True` once `stop()`/`_close_pool` begins (set before the keepalive worker is stopped and before `_preclose_actions` runs); `False` while the pool is open. |
| `_keepalive_stop_event` / `_keepalive_task` | Keepalive worker handle (thread event / asyncio task). |

---

## 5. Customisation Points

Subclasses override these protected methods. The sync and async variants have identical
parameters and differ only in synchronicity.

### 5.1 `_connection_factory`

Creates and returns a new connection object.

- **Sync:** `def _connection_factory(self, http_rspns_code=None)`
- **Async:** `async def _connection_factory(self, http_rspns_code=None)`

Both variants receive an optional `http_rspns_code` (the code returned by a failed ping,
used when replacing a dead connection during a ping check). The default implementation
returns `None` and **must** be overridden.

### 5.2 `_connection_close`

Closes a connection.

- **Sync:** `def _connection_close(self, conn)`
- **Async:** `async def _connection_close(self, conn)`

The default implementation calls `conn.close()` (async: `await conn.close()`) when `conn` is
not `None`, ignoring any exception the close raises. Called during pool shutdown, when
returning a dead connection, and when closing standalone connections.

### 5.3 `_conn_processor`

Runs immediately after a connection is created by the factory, before the connection is
placed in the pool or handed out. Use it for authentication, handshakes, or subscription
setup.

- **Sync:** `def _conn_processor(self, conn)`
- **Async:** `async def _conn_processor(self, conn)`

Default is a no-op.

### 5.4 `_perform_ping`

Liveness check. Must return a truthy value when the connection is alive.

- **Sync:** `def _perform_ping(self, conn)` — default returns `conn.ping()`.
- **Async:** `async def _perform_ping(self, conn)` — default returns `await conn.ping()`.

The return value is interpreted by `_ping_check` (see §7.1): a falsy value means failure; a
`dict` containing `http_rspns_code` is treated as failure when the code is `> 299`.

### 5.5 `_preclose_actions`

Hook invoked once during `stop()`/`_close_pool`, **after** the pool has been marked closed
(`_closed_pool = True`) and the keepalive worker stopped, but **before** the pooled and loaned
connections are drained and closed. Use it to release resources the pool itself owns.

- **Sync:** `def _preclose_actions(self)`
- **Async:** `async def _preclose_actions(self)`

Default is a no-op.

Because the pool is already closed when this hook runs, a normal `man_acquire_conn()` /
`acquire_conn()` call from inside it raises `ConnectionError('Connection pool is closed')`.
If your preclose work needs a live connection (for example to release a lock, commit a
transaction, or send a final message), acquire it with `closing_rqst=True`:

```python
def _preclose_actions(self):
    with self.acquire_conn(closing_rqst=True) as conn:
        conn.release_lock()   # use a real pooled connection during shutdown
```

This is the only intended use of `closing_rqst`. When the connection is returned (the
context manager's `finally`), the pool is still closed, so `man_relinquish_conn` closes it
rather than putting it back in the queue — the correct behaviour during shutdown.

---

## 6. Lifecycle & Execution Flow

### 6.1 Construction

`__init__` stores the configuration, sets `_closed_pool = True`, initialises
`_loaned_connections = {}`, and exposes any extra keyword arguments as `self._<name>`. The
guard is `if not hasattr(self, key)`, which checks the **un-underscored** name; because the
internal state uses underscore-prefixed names, this does not actually protect internal
attributes — a keyword argument such as `logger=...` would still set `_logger`.

### 6.2 Pool start (`start` / `_init_pool`)

1. Close any existing pool state (the bounded queue itself was created in `__init__`).
2. Create `min_connections` connections via `_connection_factory` and put them in the queue.
   (The default `_connection_factory` implementation runs `_conn_processor` on each new
   connection before returning it.)
3. If any creation fails, raise `ConnectionPoolError` (sync `20702` / async `10702`).
4. Start the keepalive worker (only if `ping_interval` is an `int` and `> 0`).

### 6.3 Keepalive worker

The keepalive worker runs periodically (every `ping_interval` seconds) and, for each pooled
connection, decides whether to keep, replace, or close it:

1. **Standby check** — if `standby_time` is set and the pool has not handed out a connection
   for `standby_time` seconds (tracked by the pool-level `_last_conn_used` timestamp), close
   the connection. The pool is **not** topped back up to `min_connections` after a standby
   close (this keeps the pool small under light load); connections are recreated on demand
   as subsequent acquire requests arrive.
2. **Null check** — replace any `None` entries with a fresh connection.
3. **Lifetime check** — if `max_lifetime` is set and the connection is older than
   `max_lifetime`, replace it.
4. **Ping check** — if the connection has been idle for more than `ping_interval`, run
   `_ping_check`; replace it if the ping fails.
5. **Return or discard** — if the pool is at `max_connections` **or** `min_connections < 1`,
   the connection is closed instead of returned; otherwise it is put back in the queue. (The
   `min_connections < 1` setting lets the pool drain to zero when idle.)

**Sync vs async implementation:**

- *Sync* loops with `while not self._keepalive_stop_event.wait(self._ping_interval)`, so the
  wait is interruptible by setting the event in `stop()`.
- *Async* loops with `while True: await asyncio.sleep(self._ping_interval)` and relies on the
  task being cancelled in `stop()`.

### 6.4 Acquire (`man_acquire_conn`)

1. If the pool is closed (`_closed_pool` is `True`) and this is not a closing request
   (`closing_rqst` is `False`), raise `ConnectionError('Connection pool is closed')`. A
   request with `closing_rqst=True` bypasses this guard (see §5.5 for the intended use).
2. Try a non-blocking `get_nowait()` from the queue; if a connection is obtained, run
   `_ensure_alive_conn` on it (see §7.2) and return it.
3. If the queue is empty and the pool is below `max_connections`, create a **supplementary**
   connection via `_connection_factory`, run `_ensure_alive_conn` on it (see §7.2), and return
   it.
4. If the queue is empty and the pool is at `max_connections`, wait up to
   `max_waiting_time` seconds for a connection to be returned, then run `_ensure_alive_conn`
   on it:
   - On timeout, raise `ConnectionPoolError` (sync `21304` / async `11304`).
   - On any other exception, raise `ConnectionPoolError` (sync `21305` / async `11305`).
5. Record the connection in `_loaned_connections` and update `_last_conn_used`.

### 6.5 Relinquish (`man_relinquish_conn`)

Removes the connection from `_loaned_connections` and puts it back in the queue. The connection
is closed instead of returned when the pool is already closed, when the queue is full, or when
`min_connections < 1`. If the connection is not present in `_loaned_connections` (for example a
double relinquish), it is closed rather than leaked; a close failure is logged (sync `21406` /
async `11406`) but not raised.

### 6.6 Standalone connection (`get_standalone_connection`)

Creates a connection via `_connection_factory` that is **not** added to the pool or tracked as
loaned. On exit, `_connection_close` is called. If the factory fails, raises
`ConnectionPoolError` (sync `21501` / async `11501`).

### 6.7 Pool stop (`stop` / `_close_pool`)

1. Set `_closed_pool = True`.
2. Stop the keepalive worker (sync: set the stop event and join the thread up to
   `close_timeout`, logging a warning if it is still alive; async: cancel the task, waiting up
   to `close_timeout`).
3. Run `_preclose_actions`.
4. Close every pooled connection. Each close is bounded by `close_timeout` (async:
   `asyncio.wait_for`; sync: a helper thread joined with a timeout); a timeout is logged and
   the connection is skipped.
5. Close every loaned connection (each also bounded by `close_timeout`).
6. Clear the queue and `_loaned_connections`.

Errors during close are **constructed but not raised** (see §8.2), so shutdown always
completes even if individual connections fail to close.---

## 7. Connection Health Management

### 7.1 Ping check (`_ping_check`)

`_ping_check(conn)` validates a connection and replaces it if it is dead:

1. Call `_perform_ping(conn)` (bounded by `ping_timeout`).
2. Interpret the result:
   - Falsy → failure.
   - A `dict` with `http_rspns_code` where the code is `> 299` → failure.
   - Anything else → success.
3. On success, return the connection unchanged.
4. On failure:
   - Close the old connection via `_connection_close`.
   - Create a replacement via `_connection_factory` (passing the failing `http_rspns_code`).
   - Validate the replacement with a ping (bounded by `ping_timeout`).
   - If the replacement pings OK, return it; otherwise close the replacement and raise
     `ConnectionError` (`'Connection ping test failure, unable to replace connection'`).

### 7.2 Ensure-alive (`_ensure_alive_conn`)

`_ensure_alive_conn(conn_itm)` is the entry point used when a connection is handed out. It:

1. Marks the connection for replacement if `max_lifetime` is set and the connection is older
   than `max_lifetime * 0.9` (the 90% "aging threshold").
2. Pings the connection (bounded by `ping_timeout`); if the ping fails, the connection is
   marked for replacement.
3. If the connection is marked for replacement: close the old connection, create a replacement
   via `_connection_factory`, and ping it (bounded by `ping_timeout`). If the replacement's
   ping fails, the replacement is closed and the original exception is re-raised; otherwise the
   new connection is returned.
4. Otherwise, the connection is returned unchanged (with its `used_at` timestamp refreshed).

The net effect is that a connection is only ever handed out after a successful liveness
check, and connections approaching their maximum lifetime are refreshed early.

### 7.3 Loan tracking

`_loaned_connections` is a dict keyed by `id(conn)` mapping to the `conn_itm` dict (which
holds the connection and its `create_at`/`used_at` timestamps). It is populated in
`man_acquire_conn` and cleared in `man_relinquish_conn` and during `stop()`.
During shutdown, any connections still present in `_loaned_connections` are treated as
"loaned" and closed explicitly (logged with the loaned-connection warning codes).

---

## 8. Error Handling

### 8.1 Error code scheme

`ConnectionPoolError` carries an integer `error_code`. The two pools use distinct ranges so
the originating implementation is identifiable from the code alone:

- **Sync pool:** `2xxxx`
- **Async pool:** `1xxxx`

The hundreds digit groups the operation:

| Range | Operation |
|---|---|
| `x01xx` | Initialisation |
| `x02xx` | Context entry |
| `x03xx` | Context exit |
| `x07xx` | Pool start / establishment |
| `x08xx` | Pool close / keepalive shutdown |
| `x09xx` | Keepalive loop (logging only) |
| `x11xx` | Ping check / connection replacement |
| `x13xx` | Connection acquisition |
| `x14xx` | Connection relinquish (logging only) |
| `x15xx` | Standalone connections |
| `x16xx` / `x17xx` | Ensure-alive (logging only) |

### 8.2 Raised vs. logged-only errors

This is the most important subtlety in the error model. `ConnectionPoolError` instances are
used in two different ways:

**Raised (propagated to the caller):**

| Sync code | Async code | Condition |
|---|---|---|
| `20702` | `10702` | Pool establishment failed during `start()`. |
| `21304` | `11304` | Timed out waiting for a connection (`max_waiting_time`). |
| `21305` | `11305` | Error obtaining a connection from the pool. |
| `21501` | `11501` | Standalone connection factory failed. |

**Constructed but not raised (logged only):**

In cleanup and shutdown paths, the code constructs a `ConnectionPoolError` and assigns it to
`_` without raising it. Because `AppError.__init__` logs at construction time (when a logger
is configured via `AppError.configure()`), these are recorded but do **not** interrupt the
operation. This ensures, for example, that one connection failing to close does not abort the
rest of the shutdown.

| Sync code | Async code | Condition |
|---|---|---|
| `20302` | `10302` | Base context close failure (`__exit__` / `__aexit__`). |
| `20803` | `10804` | Failed to cancel the keepalive worker. |
| `20804` | `10807` | Failed to close a pooled connection. |
| `20805` | `10805` | Error running `_preclose_actions`. |
| `20807` | `10810` | Failed to close a loaned connection. |
| `20907` | `10907` | Error in connection pool ping processing (keepalive loop). |
| `20909` | `10909` | Error in connection pool post-ping clean up (keepalive loop). |
| `21104` | `11104` | Failed to close a connection after a bad ping. |
| `21502` | `11502` | Failed to close a standalone connection. |

> **Note:** Whether the logged-only errors actually appear in logs depends on whether
> `AppError.configure(logger)` has been called. Without a configured logger, they are
> silently discarded.

### 8.3 Plain `ConnectionError`

Some paths raise the built-in `ConnectionError` rather than `ConnectionPoolError`:

- Acquiring from a closed pool (under the guard conditions in §6.4).
- `_ping_check` when a dead connection cannot be replaced.
- `_ensure_alive_conn` re-raising the original failure when replacement fails.

Callers that need to distinguish pool errors should catch `ConnectionPoolError`; callers that
want to catch *all* connection failures should catch `ConnectionError` (which
`ConnectionPoolError` does **not** inherit from — it inherits from `AppError`/`Exception`).

---

## 9. Logging

Both pools use `mab73_applogger.AppLogger` for logging. Each log message carries the
operation's error code as a numeric prefix in the message string (for example
`'20101: Connection pool init OK.'`); some messages also embed contextual values inline, such
as the pool size or a connection id.

Log levels used:

- `info` — normal lifecycle events (init, start, close, successful ping, acquire/relinquish).
- `warning` — recoverable problems (ping failure, connection replaced, standby close,
  keepalive timeouts, loaned-connection closure during shutdown).
- `error` / `critical` — emitted by `ConnectionPoolError` construction when a logger is
  configured (see §8.2).

The logger is obtained via `AppLogger(self._class_name)`, so log records are namespaced under
the pool's class name (the concrete class in use). Both pools use a single logger for all
operations, including the keepalive worker.---

## 10. Concurrency Model

### 10.1 Sync pool

- The queue (`queue.Queue`) is itself thread-safe.
- A `threading.Lock` guards the critical sections that mutate `_loaned_connections` and
  check/adjust pool size, so concurrent acquire/relinquish from multiple threads is safe.
- The keepalive worker is a **daemon thread**, so it will not prevent interpreter shutdown. It
  returns connections to the pool with a non-blocking `put_nowait` (rather than a blocking
  `put`) so it never stalls while holding the lock; if the queue is full it closes the
  connection instead.
- `man_acquire_conn` blocks (up to `max_waiting_time`) when the pool is exhausted, using the
  queue's blocking `get` with a timeout.

### 10.2 Async pool

- The queue is `asyncio.Queue`; acquisition uses `await queue.get()` with a timeout.
- An `asyncio.Lock` guards the critical sections.
- The keepalive worker is an `asyncio.Task` created on `start()` and cancelled on `stop()`.
- All public lifecycle and acquisition methods are coroutines and must be awaited.

### 10.3 Thread/loop affinity

The async pool is **not** safe to share across different event loops. Create and use it
within a single event loop (the typical case for a Quart/FastAPI application). The sync pool
is safe to share across threads.

---

## 11. Configuration Reference

Constructor parameters (identical names and defaults in both classes):

| Parameter | Type | Default (Sync) | Default (Async) | Notes |
|---|---|---|---|---|
| `min_connections` | `int` | 3 | 3 | Created at start; not topped up after standby closes (recreated on demand). |
| `max_connections` | `int` | 6 | 6 | Queue `maxsize`; also the cap on supplementary creation. |
| `ping_interval` | `int` | 120 | 120 | Keepalive period in seconds. `0` (or non-`int`) disables keepalive. |
| `ping_timeout` | `int` | 5 | 5 | Bounds every ping operation (async via `wait_for`; sync via a helper thread joined with a timeout). |
| `close_timeout` | `int` | 5 | 5 | Bounds close operations and the keepalive shutdown wait (async via `wait_for`; sync via a helper thread joined with a timeout). |
| `standby_time` | `int \| None` | 600 | 600 | If set, close pooled connections when the pool is idle this long. |
| `max_lifetime` | `int \| None` | 300 | 300 | If set, replace connections older than this (refresh at 90%). |
| `max_waiting_time` | `int` | 500 | 500 | Max seconds to wait for a connection when exhausted. |
| `**kwargs` | — | — | — | Exposed as `self._<name>` if not already an attribute. |

> **Validation.** The constructor validates its parameters and raises `ValueError` for invalid
> configurations: `max_connections < 1`, `min_connections < 0`, `min_connections >
> max_connections`, and a negative `ping_timeout`, `close_timeout`, `max_waiting_time`,
> `standby_time`, or `max_lifetime`. `standby_time` and `max_lifetime` may be `None` (or `0`)
> to disable the corresponding keepalive check.

### 11.1 Tuning guidance

- Set `ping_interval` below the server's idle-disconnect timeout so keepalive fires first.
- Set `max_lifetime` to force periodic reconnection (useful for load-balanced or
  token-expiring backends).
- Set `standby_time` only if you want the pool to shrink to nothing when idle; note that the
  pool is **not** topped back up to `min_connections` after a standby close — connections are
  recreated on demand as acquire requests arrive.
- Increase `max_waiting_time` if callers should queue longer before failing under load.

---

## 12. Dependencies

Runtime dependencies (from `pyproject.toml`):

| Package | Purpose |
|---|---|
| `mab73-applogger` | Structured logging (`AppLogger`). |
| `mab73-apperror` | Error base class (`AppError`). |

Development extras (`[project.optional-dependencies] dev`): `build`, `pytest`,
`pytest-cov`, `mypy`, `quart`, `websockets`.

`quart` and `websockets` are used only by the integration test server; `quart` pulls in
`hypercorn` as its ASGI server.

Requires Python `>=3.11`.

---

## 13. Testing

The test suite lives under `tests/` and is split into unit and integration tiers.

### 13.1 Unit tests (`tests/unit/`)

- `test_sync_pool.py` — 52 tests for `ConnectionPoolSyncClass`.
- `test_async_pool.py` — 46 tests for `ConnectionPoolAsyncClass`.
- `fake_connections.py` — in-memory fake connection objects used to exercise pool logic
  without real I/O.

Unit tests cover lifecycle, acquire/relinquish, loan tracking, return-to-pool,
close-when-min<1, supplementary creation, ping/replacement, keepalive, and error codes.
They run in ~8s.

### 13.2 Integration tests (`tests/integration/`)

- `test_sync_pool_integration.py` — 7 tests.
- `test_async_pool_integration.py` — 7 tests.
- These run against a real Quart WebSocket test server (under `tests/server/`) to validate
  end-to-end behaviour over actual sockets. They run in ~2.8s.

### 13.3 Running the tests

```bash
pytest                     # everything
pytest tests/unit          # unit only
pytest tests/integration   # integration only (requires the test server deps)
```

`conftest.py` at the repository root configures the test environment.

---

## 14. Implementation Notes & Limitations

- **No shared base class.** Sync and async are independent implementations; changes must be
  mirrored in both.
- **Construct-but-don't-raise errors.** Many shutdown-path errors are logged (if a logger is
  configured) but never raised — see §8.2. This is intentional for resilient shutdown but
  means callers will not see these failures as exceptions.
- **Closed-pool acquire guard.** The guard in `man_acquire_conn` raises
  `ConnectionError('Connection pool is closed')` whenever the pool is closed (`_closed_pool`
  is `True`) and the request is not a closing request (`closing_rqst` is `False`), regardless
  of the queue's contents. In normal use `closing_rqst` is always `False`, so any acquire
  after `stop()` has begun raises. `closing_rqst=True` bypasses the guard and is intended
  **only** for code running inside a custom `_preclose_actions` override (see §5.5), where the
  pool is already closed but its connections have not yet been drained.
- **Keepalive requires `ping_interval > 0`.** The keepalive worker is only started when
  `ping_interval` is an `int` greater than zero; otherwise the pool runs without background
  health checks.
- **Standby is pool-level, not per-connection.** The standby check uses the pool-wide
  `_last_conn_used` timestamp (updated on each acquire), not each connection's own idle time.
- **`_connection_factory` signature.** Both factories accept an optional
  `http_rspns_code` (the code returned by a failed ping, passed when replacing a dead
  connection during a ping check).
- **Sync ping/close timeouts use helper threads.** The blocking model has no
  `asyncio.wait_for` equivalent, so the sync pool bounds ping and close operations by running
  them in a daemon helper thread joined with a timeout (`_perform_ping_with_timeout` /
  `_perform_close_with_timeout`). A hung ping or close cannot be killed, so if it times out the
  helper thread lingers for the process lifetime; the caller is unblocked and the operation is
  treated as failed.
- **Package metadata.** `pyproject.toml` declares the package description, an
  `LGPL-3.0-or-later` license, keywords, and classifiers. The package is not yet published on
  PyPI.
- **License files.** The `LICENSE` text states LGPL-3.0-or-later; the `LICENSES/` directory
  additionally contains the full GPL-3.0-or-later text. Confirm the intended licensing with
  the maintainer before relying on it.

---

## 15. References

- [`README.md`](../README.md) — user-facing documentation, installation, and usage examples.
- `mab73-apperror` — `AppError` base class and error-logging behaviour.
- `mab73-applogger` — `AppLogger` structured logging.
- Python `threading` and `asyncio` standard library documentation.