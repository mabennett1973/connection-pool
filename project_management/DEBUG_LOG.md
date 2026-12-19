# Debug Log — connection-pool

Persistent record of bug/issue identification, investigation and resolution.
Source of truth for debugging progress across sessions.

- **Project:** mab73-connection-pool (`connection-pool`)
- **Current phase:** Class level (parity review complete; fixes pending authorisation)
- **Scope requested by user:** Class-level debugging. Bug fixes **NOT** authorised yet.
- **Last updated:** 2026-12-19

## Phase status

| Phase | Status |
|---|---|
| Function level | **COMPLETE** — BUG-001…006, DOC-001/002, TEST-001 all resolved and verified. |
| Class level | **IDENTIFICATION COMPLETE** — BUG-007…019 identified (all OPEN). Parity review done (`PARITY.md`); cosmetic fixes + doc/test alignment applied per Mark's review. Bug fixes pending authorisation. |
| Module level | Not started |
| Project level | Not started |

## Evidence baseline

- Unit test run (`.venv/bin/python -m pytest tests/unit -q`, Python 3.14):
  **3 failed, 50 passed, 4 warnings.**
  - FAILED `tests/unit/test_async_pool.py::test_async_ping_check_failure_replaces_connection`
  - FAILED `tests/unit/test_async_pool.py::test_async_ping_check_falsy_response_treated_as_failure`
  - FAILED `tests/unit/test_async_pool.py::test_async_ping_check_dict_error_code_treated_as_failure`
  - All 3 failures trace to BUG-001.
- Integration tests not run in this phase (require the Quart test server); deferred.

---

## Bugs & issues

### BUG-001 — Async `_ping_check`: `self.ping_timeout` AttributeError (replacement always fails)

- **Status:** RESOLVED (verified)
- **Fix applied:** `async_conn_pool.py:385` — `timeout=self.ping_timeout` → `timeout=self._ping_timeout`.
- **Verification:** `pytest tests/unit/test_async_pool.py` → 27 passed (previously 3 failed).
- **Level:** Function
- **File / line:** `src/mab73_connection_pool/classes/async_conn_pool.py:385`
- **Severity:** High
- **Symptom:** In the async pool, whenever a ping fails and the pool attempts to create and
  validate a *replacement* connection, the replacement validation always fails and the method
  raises `ConnectionError('Connection ping test failure, unable to replace connection')`,
  even when the new connection is healthy.
- **Code:**
  ```python
  finally:
      try:
          conn = await asyncio.wait_for(
              self._connection_factory(),
              timeout=self._ping_timeout
          )
          if not await asyncio.wait_for(conn.ping(), timeout=self.ping_timeout):  # <-- BUG
              raise ConnectionAbortedError('New connection failed ping test')
          self._logger.warning('11105: Connection replaced OK after ping failure.')
      except Exception:
          raise ConnectionError('Connection ping test failure, unable to replace connection')
  ```
- **Root cause:** `self.ping_timeout` does not exist; the attribute is `self._ping_timeout`
  (set in `__init__`). Evaluating `self.ping_timeout` raises `AttributeError`. That
  `AttributeError` is swallowed by the `except Exception:` clause, which then raises the
  generic `ConnectionError`, so a healthy replacement is never accepted.
  - Side effect: `conn.ping()` coroutine is created but never awaited → `RuntimeWarning:
    coroutine 'AsyncFakeConnection.ping' was never awaited` (seen in test output).
- **Evidence:** 3 unit tests fail (see baseline). Test stderr shows the raised
  `ConnectionError` at `async_conn_pool.py:389` and the never-awaited coroutine warning at
  line 385.
- **Parity note:** The sync `_ping_check` (`sync_conn_pool.py:377`) uses `if not conn.ping():`
  (no timeout, no bug). The async version diverged and introduced the typo.
- **Proposed fix (NOT applied — awaiting authorisation):** change `timeout=self.ping_timeout`
  to `timeout=self._ping_timeout`.
- **Related test-quality note:** `test_async_ping_check_replacement_ping_failure_raises`
  currently PASSES but for the wrong reason (it expects a `ConnectionError`, which the
  `AttributeError`-induced path also produces). It is a false positive that masks BUG-001 and
  will still pass after the fix (for the correct reason). See "Test observations".

### BUG-002 — Sync `man_relinquish_conn`: wrong log error code `921404`

- **Status:** RESOLVED (verified)
- **Fix applied:** `sync_conn_pool.py:475` — `921404` → `21404`.
- **Verification:** no `921404` in source (only stale `.pyc`); `pytest tests/unit/test_sync_pool.py` → 26 passed.
- **Level:** Function
- **File / line:** `src/mab73_connection_pool/classes/sync_conn_pool.py:475`
- **Severity:** Low (logging only; no functional impact)
- **Symptom:** Log message uses error code `921404`.
- **Code:**
  ```python
  else:
      self._logger.warning('921404: Connection item not available in loaned pool.')
  ```
- **Root cause:** Typo. The sync pool error-code range is `2xxxx`; the async equivalent is
  `11404` (`async_conn_pool.py:476`). The sync code should be `21404`.
- **Proposed fix (NOT applied):** change `921404` to `21404`.

### BUG-003 — Async `_close_pool`: hardcoded keepalive shutdown `timeout=5`

- **Status:** RESOLVED (verified)
- **Fix applied:** `async_conn_pool.py:160` — `timeout=5` → `timeout=self._close_timeout`.
- **Verification:** `pytest tests/unit/test_async_pool.py` → 27 passed.
- **Level:** Function
- **File / line:** `src/mab73_connection_pool/classes/async_conn_pool.py:160`
- **Severity:** Low–Medium
- **Symptom:** When stopping the async pool, the wait for the keepalive task to finish uses a
  hardcoded `5` second timeout instead of the configured `close_timeout`.
- **Code:**
  ```python
  self._keepalive_task.cancel()
  await asyncio.wait_for(self._keepalive_task, timeout=5)   # <-- hardcoded
  ```
- **Root cause:** `timeout=5` is hardcoded. Documentation §6.7 step 2 states the async pool
  cancels the task "waiting up to `close_timeout`", and the sync pool uses
  `self._close_timeout` (`sync_conn_pool.py:165`). A user-supplied `close_timeout` is ignored
  for the keepalive shutdown wait in the async pool.
- **Proposed fix (NOT applied):** change `timeout=5` to `timeout=self._close_timeout`.

### BUG-004 — Python 3.11 `SyntaxError`: nested same-quote f-strings

- **Status:** RESOLVED (verified on 3.14; 3.11 not executable in this env)
- **Fix applied:** inner string literals switched to double quotes in all three f-strings:
  - `async_conn_pool.py:221` — `split(".")`
  - `async_conn_pool.py:451` — `conn_itm["conn"]`
  - `sync_conn_pool.py:219` — `split(".")`
- **Verification:** grep confirms no nested same-quote f-strings remain; full unit suite → 53 passed.
  Inner double quotes are valid on all Python versions (incl. 3.11). No 3.11 interpreter was
  available to execute; PEP 701 semantics confirm the fix.
- **Level:** Function
- **Files / lines:**
  - `src/mab73_connection_pool/classes/async_conn_pool.py:221`
  - `src/mab73_connection_pool/classes/async_conn_pool.py:451`
  - `src/mab73_connection_pool/classes/sync_conn_pool.py:219`
- **Severity:** High (module fails to import on the minimum supported Python)
- **Symptom:** On Python 3.11 these f-strings are `SyntaxError`s, so the module cannot be
  imported at all. On Python 3.12+ (PEP 701) they are valid, which is why the current
  3.14 venv runs fine.
- **Code:**
  - `async_conn_pool.py:221`
    `f'10808: Closing loaned connection {conn_id} from {self._connection_close.__qualname__.split('.')[0]}.'`
    (single-quoted f-string containing `split('.')` — single quotes inside the expression)
  - `async_conn_pool.py:451`
    `f'11306: >>>>Acquire a connection for {self._class_name}: {id(conn_itm['conn'])}'`
    (single-quoted f-string containing `conn_itm['conn']`)
  - `sync_conn_pool.py:219`
    `f'20806 Closing loaned connection from {self._connection_close.__qualname__.split('.')[0]}.'`
- **Root cause:** Reusing the same quote character inside an f-string expression is only
  permitted from Python 3.12 (PEP 701). `pyproject.toml` sets `requires-python = ">=3.11"` and
  lists 3.11 in the classifiers, so 3.11 is a supported target.
- **Impact:** `import mab73_connection_pool` fails on Python 3.11.
- **Proposed fix (NOT applied):** use a different inner quote (e.g. double quotes for the
  inner string literal) or extract the expression to a variable, for all three lines.
- **Verification note:** Could not execute on 3.11 in this environment (venv is 3.14);
  conclusion is based on PEP 701 semantics. Recommend confirming with a 3.11 interpreter or
  `py_compile` on 3.11 before/after the fix.

### BUG-005 — Missing `min_connections` top-up after standby close (both pools)

- **Status:** RESOLVED (documentation fix — behaviour is intentional)
- **Clarification from maintainer:** The pool should **not** top up to `min_connections` after
  a standby close (inefficient under light load); connections are recreated on demand as
  acquire requests arrive. The code is correct; the docs were wrong.
- **Fix applied:** `docs/technical_description.md` — corrected three statements that claimed
  top-up after standby close:
  - §6.3 step 1 (standby check)
  - §11 configuration table, `min_connections` notes
  - §11.1 tuning guidance (`standby_time` bullet)
- **Verification:** grep confirms no remaining "top up after standby" claims in docs; README
  checked — no such claim present. No code change; no test impact.
- **Level:** Function
- **Files / lines:**
  - `src/mab73_connection_pool/classes/sync_conn_pool.py:262-266` (standby branch of `_keepalive`)
  - `src/mab73_connection_pool/classes/async_conn_pool.py:264-268` (standby branch of `_keepalive`)
- **Severity:** Medium
- **Symptom:** When the keepalive standby check closes pooled connections (pool idle for
  `standby_time`), the pool is not topped back up to `min_connections`.
- **Code (sync, representative):**
  ```python
  if standby_time:
      if last_conn_used < time.time() - standby_time:
          loop_logger.info("20904: Keepalive task closing conn for standby mode.")
          self._connection_close(conn=conn_itm.get('conn', None))
          continue          # <-- connection closed, nothing re-added to the pool
  ```
- **Root cause / discrepancy:** Documentation §6.3 step 1 and §11 both state that after a
  standby close the pool is topped up to `min_connections` ("If the pool drops below
  min_connections, a supplementary connection is created to top it up" / "topped up after
  standby closes"). Neither `_keepalive` implements this. The pool only regrows to
  `min_connections` incidentally via supplementary creation on a later acquire.
- **Uncertainty:** This may be an over-stated doc claim rather than a missing feature. Needs
  the maintainer's intent confirmed before treating as a defect.
- **Proposed fix (NOT applied — pending intent confirmation):** add top-up logic in the
  standby branch (create connections until `qsize() >= min_connections`), or correct the docs.

### BUG-006 — `_ping_check`: failed replacement connection is not closed (resource leak)

- **Status:** RESOLVED (verified)
- **Fix applied (maintainer + refinement):**
  1. Replacement validation now uses `self._perform_ping(conn)` instead of calling
     `conn.ping()` directly (maintainer's change) — respects the customisation point, so a
     connection without a `.ping()` method no longer breaks replacement.
  2. The failed replacement is now closed in **both** failure modes (maintainer's change
     covered the falsy-return path only; refinement added the raising path):
     - `async_conn_pool.py:385-394` — `_perform_ping` wrapped in try/except (`ping_ok`),
       replacement closed before `raise ConnectionAbortedError`.
     - `sync_conn_pool.py:377-386` — same pattern.
- **Verification:** all four paths confirmed to close the replacement (closed=True):
  async/sync × (raising ping, falsy ping). Full unit suite → 53 passed.
- **Regression tests:** `test_ping_check_replacement_ping_failure_raises` (sync) and
  `test_async_ping_check_replacement_ping_failure_raises` (async) now assert
  `replacement.closed is True` (the previously-leaking behaviour).
- **Level:** Function
- **Files / lines:**
  - `src/mab73_connection_pool/classes/async_conn_pool.py:379-389` (`_ping_check`, `finally` block)
  - `src/mab73_connection_pool/classes/sync_conn_pool.py:374-381` (`_ping_check`, `finally` block)
- **Severity:** Medium (leaks an open connection each time a replacement fails its validation ping)
- **Symptom:** When a ping fails and the pool creates a *replacement* connection, but that
  replacement's own validation ping fails (raises or returns falsy), `_ping_check` raises
  `ConnectionError('Connection ping test failure, unable to replace connection')` **without
  closing the replacement**. The freshly-created connection is abandoned open.
- **Code (async, representative):**
  ```python
  finally:
      try:
          conn = await asyncio.wait_for(self._connection_factory(), timeout=self._ping_timeout)
          if not await asyncio.wait_for(conn.ping(), timeout=self._ping_timeout):
              raise ConnectionAbortedError('New connection failed ping test')
          self._logger.warning('11105: Connection replaced OK after ping failure.')
      except Exception:
          raise ConnectionError('Connection ping test failure, unable to replace connection')
  ```
  On the failure path the new `conn` is never passed to `_connection_close`.
- **Root cause:** The `except Exception:` branch raises without closing the replacement.
  Inconsistent with `_ensure_alive_conn`, which **does** close its failed replacement before
  re-raising (`async_conn_pool.py:552` / `sync_conn_pool.py:546`).
- **Impact:** `_ping_check` is invoked from the keepalive loop, so a replacement that fails
  its ping leaks an open connection on each occurrence.
- **Proposed fix (NOT applied):** in the `except Exception:` branch, close the replacement
  `conn` (guarded, so a close failure doesn't mask the raised error) before raising the
  `ConnectionError`. Mirror in both sync and async.
- **Note:** Identified during TEST-001 work but not logged at the time (process lapse); logged
  here now. No existing test covers the "replacement ping fails" close behaviour.

### BUG-007 — Sync `_keepalive`: aged connection replacement does not close old connection (resource leak)

- **Status:** OPEN
- **Level:** Class
- **Parity ref:** PAR-012
- **File / line:** `src/mab73_connection_pool/classes/sync_conn_pool.py:276-284`
- **Severity:** Medium (leaks one open connection each time the keepalive replaces an aged connection)
- **Symptom:** In the sync pool, when the keepalive loop detects a connection that has exceeded
  `max_lifetime`, it creates a replacement connection and discards the old `conn_itm` dict
  **without closing the old connection**. The old connection object is abandoned with no
  remaining reference — it stays open indefinitely.
- **Code (sync, defective):**
  ```python
  if self._max_lifetime:
      if conn_itm.get('create_at', time.time()) < time.time() - self._max_lifetime:
          loop_logger.info("20906: Keepalive task replacing aged conn.")
          conn = self._connection_factory()          # new conn created
          conn_itm = {                               # old conn_itm (and its conn) discarded
              'conn': conn,
              'create_at': time.time(),
              'used_at': time.time()
          }
  ```
- **Parity evidence (async, correct):**
  ```python
  if self._max_lifetime:
      if conn_itm.get('create_at', time.time()) < time.time() - self._max_lifetime:
          self._logger.info("10906: Keepalive task replacing aged conn.")
          await self._connection_close(conn=conn_itm.get('conn', None))  # old conn closed ✓
          conn = await self._connection_factory()
          conn_itm = {
              'conn': conn,
              'create_at': time.time(),
              'used_at': time.time()
          }
  ```
- **Root cause:** The sync `_keepalive` aged-connection branch omits the
  `self._connection_close(conn=conn_itm.get('conn', None))` call that the async version
  performs before creating the replacement. The old connection is simply overwritten in
  `conn_itm` and lost.
- **Impact:** Every time the keepalive replaces an aged connection, one open connection is
  leaked. Under sustained load with `max_lifetime` set, this accumulates and can exhaust
  connection limits on the target service.
- **Class-level concern:** Violates the class resource-management invariant that every
  connection created by the pool is either (a) in the pool queue, (b) in
  `_loaned_connections`, or (c) explicitly closed. The leaked connection is in none of
  these states.
- **Proposed fix (NOT applied — awaiting authorisation):** Add
  `self._connection_close(conn=conn_itm.get('conn', None))` before
  `conn = self._connection_factory()` in the sync `_keepalive` aged-connection branch,
  mirroring the async implementation.
- **Note:** The "null conn" replacement path (line 268-274) is not affected — the old conn
  is `None` by definition. The `_ensure_alive_conn` method (line 545-546) correctly closes
  the old connection before replacement. Only the `_keepalive` aged-connection branch is
  defective.

### BUG-008 — Sync class missing `check_pool_open` method (API parity gap)

- **Status:** OPEN
- **Level:** Class
- **Parity ref:** PAR-006
- **File / line:** `src/mab73_connection_pool/classes/sync_conn_pool.py` (method absent)
- **Severity:** Low (API completeness; no functional impact on existing users)
- **Symptom:** The async class exposes a public `check_pool_open()` method
  (`async_conn_pool.py:530-531`) that returns `True`/`False` based on `_closed_pool`.
  The sync class has no equivalent. A sync pool user cannot query the pool's open/closed
  state without attempting `man_acquire_conn()` and catching the resulting
  `ConnectionError('Connection pool is closed')`.
- **Async reference:**
  ```python
  # async_conn_pool.py:530-531
  async def check_pool_open(self):
      return False if self._closed_pool else True
  ```
- **Root cause:** The method was added to the async class but not mirrored in the sync
  class.
- **Class-level concern:** API parity between the two pool classes. Users switching between
  sync and async pools expect equivalent public APIs.
- **Proposed fix (NOT applied — awaiting authorisation):** Add a synchronous
  `check_pool_open()` method to `ConnectionPoolSyncClass`:
  ```python
  def check_pool_open(self):
      return False if self._closed_pool else True
  ```

### BUG-009 — Async `_close_pool`: loaned connection close missing timeout (dead `TimeoutError` handler)

- **Status:** OPEN
- **Level:** Class
- **Parity ref:** PAR-013
- **File / line:** `src/mab73_connection_pool/classes/async_conn_pool.py:223`
- **Severity:** Medium (shutdown can hang indefinitely if a loaned connection close blocks)
- **Symptom:** In the async pool's `_close_pool`, pool-queue connections are closed with
  `asyncio.wait_for(..., timeout=self._close_timeout)` (line 202), but loaned connections
  are closed with a bare `await self._connection_close(conn_itm['conn'])` (line 223) —
  **no timeout**. The `except asyncio.TimeoutError` handler at line 224 is therefore dead
  code and can never trigger. If a loaned connection's close operation hangs, `_close_pool`
  (and therefore `stop()` / `__aexit__`) hangs indefinitely.
- **Code (defective — loaned connections, line 219-238):**
  ```python
  for conn_id, conn_itm in list(self._loaned_connections.items()):
      try:
          self._logger.info(f'10808: Closing loaned connection {conn_id} from ...')
          self._loaned_connections.pop(conn_id, None)
          await self._connection_close(conn_itm['conn'])   # <-- no timeout
      except asyncio.TimeoutError:                          # <-- dead code
          self._logger.warning("10809: Timeout closing pool connection — force skip")
      except Exception as error:
          _ = ConnectionPoolError(...)
  ```
- **Parity evidence (pool connections, line 198-217 — correct):**
  ```python
  while not self._connection_pool.empty():
      conn_itm = await self._connection_pool.get()
      conn = conn_itm['conn']
      try:
          await asyncio.wait_for(self._connection_close(conn), timeout=self._close_timeout)  # ✓
      except asyncio.TimeoutError:
          self._logger.warning("10806: Timeout closing pool connection — force skip")
      except Exception as error:
          _ = ConnectionPoolError(...)
  ```
- **Root cause:** The loaned-connection close was not wrapped in `asyncio.wait_for(...,
  timeout=self._close_timeout)` like the pool-connection close. The `TimeoutError` handler
  was copied from the pool-connection block but the `wait_for` wrapper was omitted.
- **Class-level concern:** Inconsistent resource-management strategy within the same
  method. The class invariant that "shutdown completes within a bounded time" is violated
  for loaned connections.
- **Proposed fix (NOT applied — awaiting authorisation):** Wrap the loaned-connection close
  in `asyncio.wait_for`:
  ```python
  await asyncio.wait_for(self._connection_close(conn_itm['conn']), timeout=self._close_timeout)
  ```

---

## Documentation discrepancies (not code defects — noted for completeness)

- **DOC-001** — RESOLVED. `docs/technical_description.md` §6.1 stated `__init__` "sets
  `_closed_pool = False`". The code sets `self._closed_pool = True` in both `__init__`s
  (`async_conn_pool.py:48`, `sync_conn_pool.py:44`), asserted by `test_init_defaults`.
  **Fix:** doc corrected to `_closed_pool = True`.
- **DOC-002** — RESOLVED. `docs/technical_description.md` §4.1 stated `check_pool_open()`
  "Returns `True` if the pool is open **and has at least one connection**." The code
  (`async_conn_pool.py:522-523`) returns `True` whenever the pool is not closed, regardless of
  connection count. **Fix:** doc corrected to state it reflects open/closed state only.

## Test observations

- **TEST-001** — RESOLVED. `test_async_ping_check_replacement_ping_failure_raises` was a false
  positive that masked BUG-001 (it only expected a `ConnectionError`, which the
  `AttributeError`-induced path also produced). **Fix:** strengthened to assert (a) a
  replacement was created, (b) the replacement's ping was actually performed
  (`ping_count == 1`), and (c) the specific "unable to replace" message. With the original
  BUG-001 the `AttributeError` prevented `conn.ping()` from being awaited, so `ping_count`
  would be 0 and the test would fail — it is now a genuine regression test. Verified: full
  unit suite → 53 passed.

---

## Function-level review checklist (coverage)

Functions reviewed in `sync_conn_pool.py` and `async_conn_pool.py`:
`__init__`, `start`, `stop`, `__enter__`/`__exit__` (and async variants),
`_connection_factory`, `_connection_close`, `_conn_processor`, `_init_pool`, `_close_pool`,
`_keepalive`, `_perform_ping`, `_ping_check`, `acquire_conn`, `man_acquire_conn`,
`man_relinquish_conn`, `get_standalone_connection`, `check_pool_open` (async),
`_ensure_alive_conn`, `_preclose_actions`.

No additional function-level defects identified beyond BUG-001 … BUG-006.

## Class-level review checklist (coverage)

Classes reviewed: `ConnectionPoolSyncClass` (`sync_conn_pool.py`),
`ConnectionPoolAsyncClass` (`async_conn_pool.py`).

Class-level concerns examined for each class:
- Resource-management invariants (every connection is in the pool, loaned, or closed)
- Lifecycle management (init → start → use → stop → restart)
- API parity between sync and async classes
- Thread / concurrency safety (sync: `threading.Lock`; async: `asyncio.Lock`)
- Error-handling patterns at the class level
- Configuration invariants (constructor parameter relationships)
- Inter-method state consistency

Findings: BUG-007, BUG-008, BUG-009 (all OPEN, no code changes made).

Items examined and found consistent (no defect):
- `_ensure_alive_conn` (both classes): correctly closes old connection before replacement.
- `_keepalive` null-conn replacement (both classes): old conn is `None`, no leak.
- `man_acquire_conn` / `man_relinquish_conn` (both classes): loaned-connection tracking
  is consistent; pool-full and min<1 paths are correct.
- `get_standalone_connection` (both classes): connection is closed in `finally`.
- `_connection_factory` signature difference (sync has `http_rspns_code`, async does not):
  **documented and intentional** (`docs/technical_description.md` §4.2, §5.1, §12).
- `check_pool_open` absence in sync: documented as a known API difference
  (`docs/technical_description.md` §4.1 table) — logged as BUG-008 for completeness.
- `__enter__`/`__exit__` and `__aenter__`/`__aexit__`: close errors are captured in
  `ConnectionPoolError` but not re-raised (assigned to `_`). This is a consistent design
  choice in both classes; the original exception from the `with`-body is not suppressed.
- `_keepalive` cancellation: sync uses `threading.Event`, async uses
  `task.cancelled()` + `CancelledError` handler. Both are correct for their model.
- Constructor parameter validation (e.g. `min_connections <= max_connections`): not
  performed in either class. This is a function-level concern within `__init__` (already
  reviewed in the function-level phase) and is a design limitation rather than a defect.

## Outstanding / not assessed

- Integration tests (`tests/integration/`) and the test server (`tests/server/`) were not
  exercised in this phase.
- BUG-004 fix verified on Python 3.14 only; no 3.11 interpreter was available to execute
  (fix uses inner double quotes, valid on all versions).
- All function-level findings resolved.
- Class-level findings BUG-007, BUG-008, BUG-009 are OPEN (no code changes made per user
  instruction). Module-level and project-level phases not yet started.
