# Debug Log — connection-pool

Persistent record of bug/issue identification, investigation and resolution.
Source of truth for debugging progress across sessions.

- **Project:** mab73-connection-pool (`connection-pool`)
- **Current phase:** Class level (parity review complete; fixes pending authorisation)
- **Scope requested by user:** Class-level debugging. Bug fixes **NOT** authorised yet.
- **Last updated:** 2026-12-20

## Phase status

| Phase | Status |
|---|---|
| Function level | **COMPLETE** — BUG-001…006, DOC-001/002, TEST-001 all resolved and verified. |
| Class level | **IDENTIFICATION COMPLETE** — BUG-007…021 identified. BUG-007…021 RESOLVED (verified). Parity review done (`PARITY.md`); cosmetic fixes + doc/test alignment applied per Mark's review. |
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

- **Status:** RESOLVED (verified)
- **Fix applied:** `sync_conn_pool.py:279` — added `self._connection_close(conn=conn_itm.get('conn', None))` before `conn = self._connection_factory()` in the sync `_keepalive` aged-connection branch, mirroring the async implementation (`async_conn_pool.py:281`).
- **Verification:**
  - New regression test `tests/unit/test_sync_pool.py::test_keepalive_replaces_aged_connection_closes_old` PASSES with the fix and FAILS without it (old conn `closed=False`, i.e. leaked) — confirmed by temporarily reverting the fix line.
  - Full unit suite (`.venv/bin/python -m pytest tests/unit -q`) → **54 passed**.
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
- **Mark's Comment:** Implement the proposed fix.

### BUG-008 — Sync class missing `check_pool_open` method (API parity gap)

- **Status:** RESOLVED (verified)
- **Fix applied:** `sync_conn_pool.py:529-531` — added synchronous `check_pool_open()` to
  `ConnectionPoolSyncClass`, mirroring the async implementation (`async_conn_pool.py:530-531`):
  ```python
  #216xx
  def check_pool_open(self):
      return False if self._closed_pool else True
  ```
  Placed between `get_standalone_connection` (#215xx) and `_ensure_alive_conn`, matching the
  async class layout. The two subsequent section comments were renumbered to keep the
  numbering invariant unique (`_ensure_alive_conn` → #217xx, `_preclose_actions` → #218xx).
- **Verification:**
  - New regression test `tests/unit/test_sync_pool.py::test_check_pool_open` PASSES
    (asserts `False` before start, `True` after start, `False` after stop — mirrors the async
    `test_check_pool_open`).
  - Full unit suite (`.venv/bin/python -m pytest tests/unit -q`) → **55 passed** (was 54).
  - `hasattr(ConnectionPoolSyncClass, 'check_pool_open')` → `True`.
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
- **Mark's Comment:** Implement the proposed fix.

### BUG-009 — Async `_close_pool`: loaned connection close missing timeout (dead `TimeoutError` handler)

- **Status:** RESOLVED (verified)
- **Fix applied:** `async_conn_pool.py:223` — wrapped the loaned-connection close in
  `asyncio.wait_for(..., timeout=self._close_timeout)`:
  `await self._connection_close(conn_itm['conn'])` →
  `await asyncio.wait_for(self._connection_close(conn_itm['conn']), timeout=self._close_timeout)`.
  The previously-dead `except asyncio.TimeoutError` handler (line 224, warning 10809) is now
  reachable, matching the pool-queue close at line 202.
- **Verification:**
  - New regression test `tests/unit/test_async_pool.py::test_close_pool_loan_close_timeout_is_bounded`
    PASSES with the fix and FAILS without it (with the fix reverted, `stop()` blocks for the full
    5 s hang → `elapsed ≈ 5.0 s > 2.0`; with the fix, `stop()` returns in ~0.2 s and the hung
    connection is force-skipped, `closed=False`).
  - Full unit suite (`.venv/bin/python -m pytest tests/unit -q`) → **56 passed** (was 55).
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
- **Proposed fix (APPLIED):** Wrap the loaned-connection close
  in `asyncio.wait_for`:
  ```python
  await asyncio.wait_for(self._connection_close(conn_itm['conn']), timeout=self._close_timeout)
  ```
- **Mark's Comment:** Implement the proposed fix.

### BUG-010 — Ping calls missing `ping_timeout` in sync `_ping_check` and in `_ensure_alive_conn` (both classes)

- **Status:** RESOLVED (verified)
- **Fix applied:**
  - **Async `_ensure_alive_conn` (PAR-036):** wrapped both ping calls in
    `asyncio.wait_for(..., timeout=self._ping_timeout)`:
    - `async_conn_pool.py:545` — initial ping
    - `async_conn_pool.py:556` — replacement ping
  - **Sync class (PAR-014, PAR-015, PAR-036):** added a thread-based timeout helper
    `_perform_ping_with_timeout` (`sync_conn_pool.py:342-365`, section `#211xx`) that runs
    `self._perform_ping(conn)` in a daemon thread joined with `timeout=self._ping_timeout`,
    raising `TimeoutError` if the ping does not complete in time (treated as a ping failure).
    A hung ping cannot be killed, so the helper thread lingers (accepted limitation of the
    blocking model); the caller is unblocked. All four sync ping sites now use it:
    - `sync_conn_pool.py:372` — `_ping_check` initial ping
    - `sync_conn_pool.py:405` — `_ping_check` replacement ping
    - `sync_conn_pool.py:571` — `_ensure_alive_conn` initial ping
    - `sync_conn_pool.py:582` — `_ensure_alive_conn` replacement ping
    - Subsequent section markers renumbered `#211xx`→`#219xx` to keep the invariant unique.
- **Verification:**
  - New regression tests (all PASS with the fix; all FAIL without it — confirmed by
    temporarily reverting the fix, where each hung ping blocked for the full ~2 s hang):
    - `tests/unit/test_sync_pool.py::test_ping_check_hung_ping_is_bounded_by_timeout`
    - `tests/unit/test_sync_pool.py::test_ensure_alive_hung_ping_is_bounded_by_timeout`
    - `tests/unit/test_async_pool.py::test_async_ensure_alive_hung_ping_is_bounded_by_timeout`
  - Full unit suite (`.venv/bin/python -m pytest tests/unit -q`) → **59 passed** (was 56).
- **Level:** Class
- **Parity ref:** PAR-014, PAR-015, PAR-036
- **File / line:**
  - `src/mab73_connection_pool/classes/sync_conn_pool.py:345` (sync `_ping_check` initial ping)
  - `src/mab73_connection_pool/classes/sync_conn_pool.py:378` (sync `_ping_check` replacement ping)
  - `src/mab73_connection_pool/classes/sync_conn_pool.py:539` (sync `_ensure_alive_conn` initial ping)
  - `src/mab73_connection_pool/classes/sync_conn_pool.py:550` (sync `_ensure_alive_conn` replacement ping)
  - `src/mab73_connection_pool/classes/async_conn_pool.py:545` (async `_ensure_alive_conn` initial ping)
  - `src/mab73_connection_pool/classes/async_conn_pool.py:556` (async `_ensure_alive_conn` replacement ping)
- **Severity:** Medium-High (a hung ping blocks the sync keepalive thread or the acquire path indefinitely)
- **Symptom:** The `ping_timeout` constructor parameter is stored as `self._ping_timeout` in both
  classes but is **never used** in the sync class (verified by grep: assigned at
  `sync_conn_pool.py:35`, no other reference in the file). In the async class it is applied
  only in `_ping_check` (lines 350, 383, 386) but **not** in `_ensure_alive_conn`
  (lines 545, 556). A hung or slow ping therefore blocks:
  - the sync keepalive **thread** indefinitely (sync `_ping_check`),
  - the calling thread (sync `_ensure_alive_conn` → `man_acquire_conn`),
  - the awaiting task (async `_ensure_alive_conn` → `man_acquire_conn`).

  Documentation §11 states `ping_timeout` is "Passed to ping waits where applicable," which
  implies it should bound all ping operations.
- **Code (defective — sync `_ping_check`, lines 345 and 378):**
  ```python
  # sync_conn_pool.py:345 — initial ping (unbounded)
  ping_response = self._perform_ping(conn)

  # sync_conn_pool.py:378 — replacement validation ping (unbounded)
  ping_ok = self._perform_ping(conn)
  ```
- **Code (defective — `_ensure_alive_conn`, both classes):**
  ```python
  # sync_conn_pool.py:539 / async_conn_pool.py:545 — initial ping (unbounded)
  if not self._perform_ping(conn_itm.get('conn')):  # sync
  if not await self._perform_ping(conn_itm.get('conn')):  # async
      raise ConnectionError('Connection ping failure')

  # sync_conn_pool.py:550 / async_conn_pool.py:556 — replacement ping (unbounded)
  if not self._perform_ping(conn):  # sync
  if not await self._perform_ping(conn):  # async
      raise ConnectionError('Connection ping failure')
  ```
- **Parity evidence (async `_ping_check`, correct — lines 350 and 386):**
  ```python
  ping_response = await asyncio.wait_for(self._perform_ping(conn), timeout=self._ping_timeout)
  ping_ok = await asyncio.wait_for(self._perform_ping(conn), timeout=self._ping_timeout)
  ```
- **Root cause:**
  1. **Sync `_ping_check` (PAR-014, PAR-015):** The sync class was implemented without
     `asyncio.wait_for` (unavailable in a blocking model). No alternative timeout mechanism
     was introduced, so `self._ping_timeout` is stored but never referenced.
  2. **`_ensure_alive_conn` both classes (PAR-036):** The acquire-path ping was written
     without a timeout in both classes. In the async class, `asyncio.wait_for` is available
     but was not applied here (unlike `_ping_check`).
- **Impact:**
  - **Sync keepalive thread:** A hung ping in `_ping_check` blocks the daemon keepalive
    thread permanently. `_close_pool`'s `thread.join(timeout=self._close_timeout)` times
    out and the daemon thread lingers for the process lifetime.
  - **Acquire path (both classes):** A hung ping in `_ensure_alive_conn` blocks
    `man_acquire_conn` indefinitely.
  - **Configuration contract:** `ping_timeout` is silently ineffective in the sync pool and
    on the acquire path in both classes, contradicting §11.
- **Class-level concern:** Violates the class invariant that all I/O operations on
  connections are bounded by a configurable timeout.
- **Proposed fix (APPLIED — see "Fix applied" above):**
- **Mark's Comment:** Implement the proposed fix for async and Option 1 (thread based timeout) for Sync.

### BUG-011 — Sync `_close_pool` and `_ping_check` connection close operations have no timeout

- **Status:** RESOLVED (verified)
- **Fix applied (per Mark's Comment — Option 1, thread-based timeout):** Added a
  thread-based timeout helper `_perform_close_with_timeout`
  (`sync_conn_pool.py:373-394`, section `#212xx`) that runs `self._connection_close(conn)`
  in a daemon thread joined with `timeout=self._close_timeout`, raising `TimeoutError` if the
  close does not complete in time. A hung close cannot be killed, so the helper thread lingers
  if it times out (accepted limitation of the blocking model, mirroring BUG-010's
  `_perform_ping_with_timeout`); the caller is unblocked. All three sync `_connection_close`
  sites now use it:
  - `sync_conn_pool.py:202` — `_close_pool` pool-queue drain
  - `sync_conn_pool.py:223` — `_close_pool` loaned connections
  - `sync_conn_pool.py:413` — `_ping_check` failed-connection close
  The two `_close_pool` sites also gained a dedicated `except TimeoutError` handler that logs a
  "force skip" warning (`20809` / `20810`), mirroring the async `except asyncio.TimeoutError`
  handlers (`10806` / `10809`). The `_ping_check` failed-connection close has no dedicated
  timeout handler, matching the async version (caught by the general `except Exception`).
  Subsequent section markers renumbered `#212xx`→`#220xx` to keep the numbering invariant unique.
- **Verification:**
  - New regression tests (all PASS with the fix; all FAIL without it — confirmed by
    temporarily making the close unbounded, where each hung close blocked for the full ~5 s
    hang → `elapsed ≈ 5.0 s > 2.0`):
    - `tests/unit/test_sync_pool.py::test_close_pool_pooled_close_timeout_is_bounded`
    - `tests/unit/test_sync_pool.py::test_close_pool_loan_close_timeout_is_bounded`
    - `tests/unit/test_sync_pool.py::test_ping_check_close_timeout_is_bounded`
  - Full unit suite (`.venv/bin/python -m pytest tests/unit -q`) → **62 passed** (was 59).
- **Level:** Class
- **Parity ref:** PAR-016, PAR-017
- **File / line:**
  - `src/mab73_connection_pool/classes/sync_conn_pool.py:202` (`_close_pool` pool-queue drain)
  - `src/mab73_connection_pool/classes/sync_conn_pool.py:221` (`_close_pool` loaned connections)
  - `src/mab73_connection_pool/classes/sync_conn_pool.py:358` (`_ping_check` failed-connection close)
- **Severity:** Medium (shutdown can hang indefinitely if a connection close blocks)
- **Symptom:** In the sync pool, all `_connection_close` calls are unbounded blocking
  operations. The `close_timeout` parameter is used **only** for the keepalive thread join
  (`sync_conn_pool.py:165`), not for any actual connection close. In the async pool,
  pool-queue closes and the `_ping_check` close are bounded by
  `asyncio.wait_for(..., timeout=self._close_timeout)`.
- **Code (defective — sync, all three sites unbounded):**
  ```python
  # sync_conn_pool.py:202 — _close_pool, pool-queue drain
  self._connection_close(conn)          # no timeout

  # sync_conn_pool.py:221 — _close_pool, loaned connections
  self._connection_close(conn_itm['conn'])  # no timeout

  # sync_conn_pool.py:358 — _ping_check, failed-connection close
  self._connection_close(conn=conn)     # no timeout
  ```
- **Parity evidence (async, bounded):**
  ```python
  # async_conn_pool.py:202 — pool-queue drain (BOUNDED ✓)
  await asyncio.wait_for(self._connection_close(conn), timeout=self._close_timeout)

  # async_conn_pool.py:363 — _ping_check close (BOUNDED ✓)
  await asyncio.wait_for(self._connection_close(conn=conn), timeout=self._close_timeout)
  ```
- **Root cause:** Inherent limitation of the blocking model. A synchronous blocking call
  cannot be interrupted without additional machinery. The async class can use
  `asyncio.wait_for` because the event loop is cooperative. The sync class has no
  equivalent mechanism.
- **Impact:**
  - **`_close_pool` (PAR-016):** A hung close blocks `stop()` / `__exit__` indefinitely.
  - **`_ping_check` (PAR-017):** A hung close blocks the keepalive thread permanently.
  - **Configuration contract:** `close_timeout` is documented as bounding close operations
    but is silently ineffective for sync `_connection_close` calls.
- **Proposed fix (Option 1 APPLIED — see "Fix applied" above):**
  1. **Thread-based timeout:** Run `_connection_close` in a helper thread,
     `join(timeout=self._close_timeout)`. Complex; hung thread cannot be killed.
  2. **Document as a known limitation (recommended):** Add a note to §11 and §2.2 stating
     that in the sync pool, `close_timeout` bounds only the keepalive thread join, not
     individual `_connection_close` calls. Most pragmatic approach.
  3. **`signal.alarm` (Unix-only):** Not portable, not thread-safe. Not recommended.
  - **Note:** BUG-009 (async loaned close) is the async equivalent that CAN be fixed with
    `asyncio.wait_for`. Fix independently.
- **Mark's Comment:** Proceed with Option1 with a Thread-based timeout.

### BUG-012 — Async `_keepalive` sleep uses a redundant `wait_for` (dead timeout)

- **Status:** RESOLVED (verified)
- **Fix applied:** `async_conn_pool.py:249` — replaced the redundant
  `await asyncio.wait_for(asyncio.sleep(self._ping_interval), timeout=self._ping_interval + 2)`
  (lines 249-252) with a plain `await asyncio.sleep(self._ping_interval)`, per Mark's Comment.
  The task-cancellation mechanism in `_close_pool` already provides the interruptible-sleep
  equivalent, so the dead `wait_for` wrapper was removed.
- **Verification:** Full unit suite (`.venv/bin/python -m pytest tests/unit -q`) → **62 passed**.
  The change is maintainability-only (no functional change); the existing keepalive tests
  (`test_keepalive_pings_idle_connections`, `test_keepalive_standby_closes_idle_connections`,
  and the ping_interval start/stop tests) confirm the keepalive loop still sleeps and pings
  correctly. No source-inspection regression test added (would test implementation detail, not
  behaviour).
- **Level:** Class
- **Parity ref:** PAR-018
- **File / line:** `src/mab73_connection_pool/classes/async_conn_pool.py:249-252`
- **Severity:** Low (no functional impact; dead weight / confusing code; maintainability only)
- **Symptom:** The async keepalive sleep is wrapped in `asyncio.wait_for` with a timeout
  that is always 2 s longer than the sleep duration, so it can never fire:
  ```python
  await asyncio.wait_for(
      asyncio.sleep(self._ping_interval),
      timeout=self._ping_interval + 2
  )
  ```
  This is functionally equivalent to `await asyncio.sleep(self._ping_interval)`.
- **Parity evidence (sync, correct):**
  ```python
  # sync_conn_pool.py:246 — interruptible sleep (the actual functional difference)
  while not self._keepalive_stop_event.wait(self._ping_interval):
  ```
  The sync version uses `Event.wait(timeout)` which returns `True` if the stop event is
  set (allowing early exit). The async version relies on task cancellation for early exit.
- **Root cause:** The `wait_for` wrapper was likely added as a safety net but the timeout
  is set to `ping_interval + 2`, which is always longer than the sleep itself. It can never
  trigger. The construct is dead weight that misleads readers into thinking there is a
  timeout safeguard.
- **Impact:** None functionally. Maintenance/observability only — a reader may assume the
  sleep is bounded by a separate mechanism.
- **Proposed fix (APPLIED — see "Fix applied" above):** Replace the `wait_for` wrapper
  with a plain `await asyncio.sleep(self._ping_interval)`. The task cancellation mechanism
  (used in `_close_pool`) already provides the interruptible-sleep equivalent.
- **Mark's Comment:** Proceed with the proposed fix.

### BUG-013 — Mid-loop keepalive cancellation: async skips final "stopped" log

- **Status:** RESOLVED (verified)
- **Fix applied:** `async_conn_pool.py:333-334` — moved the
  `self._logger.info("10911: Connection pool keepalive stopped.")` line into a
  `finally` block on the `_keepalive` `try/except`, mirroring the sync version
  (`sync_conn_pool.py:336-337`). The log now runs on every exit path, including
  the mid-loop `return` at line 256.
- **Verification:**
  - New regression test `tests/unit/test_async_pool.py::test_async_keepalive_midloop_cancellation_logs_stopped`
    PASSES with the fix and FAILS without it (confirmed by temporarily reverting
    the fix, where the mid-loop `return` skipped the `10911` log → assertion
    `any('10911' in m ...)` failed).
  - Full unit suite (`.venv/bin/python -m pytest tests/unit -q`) → **63 passed** (was 62).
- **Level:** Class
- **Parity ref:** PAR-019
- **File / line:** `src/mab73_connection_pool/classes/async_conn_pool.py:259` (the `return`)
- **Severity:** Low (logging completeness only; no functional impact)
- **Symptom:** When the async keepalive is cancelled mid-loop (the
  `self._keepalive_task.cancelled()` check at line 257 triggers), the method executes
  `return` at line 259, which exits the function and **skips** the final log line
  `10911: Connection pool keepalive stopped.` (line 337). Only `10903` is logged.
  In the sync version, the equivalent `return` (line 254) still runs the `finally` block
  which logs `20910: Connection pool keepalive stopped.` (line 332).
- **Code (defective — async):**
  ```python
  # async_conn_pool.py:256-259
  for _ in range(no_queued_connections):
      if self._keepalive_task.cancelled():
          self._logger.info("10903: Keepalive task cancellation requested mid-loop for pooled")
          return  # <-- exits function, skips line 337
  # ...
  # async_conn_pool.py:337 (skipped on mid-loop return)
  self._logger.info("10911: Connection pool keepalive stopped.")
  ```
- **Parity evidence (sync, correct):**
  ```python
  # sync_conn_pool.py:252-254
  if self._keepalive_stop_event.is_set():
      loop_logger.info("20903: Keepalive task cancellation requested mid-loop for pooled")
      return  # <-- still runs finally block
  # ...
  # sync_conn_pool.py:331-332 (finally block — always runs)
  finally:
      loop_logger.info("20910: Connection pool keepalive stopped.")
  ```
- **Root cause:** The async `_keepalive` uses a `try/except` structure without a `finally`
  block for the "stopped" log. The `return` statement exits the function directly, bypassing
  line 337. The sync version uses `try/finally`, guaranteeing the log on all exit paths.
- **Impact:** Incomplete shutdown logging. An operator reviewing logs cannot confirm the
  keepalive stopped when mid-loop cancellation occurs.
- **Proposed fix (APPLIED — see "Fix applied" above):** Move the
  `self._logger.info("10911: Connection pool keepalive stopped.")` into a `finally` block
  (or restructure to use `try/finally` like the sync version), ensuring it logs on all exit
  paths including mid-loop `return`.
- **Mark's Comment:** Proceed with the proposed fix.

### BUG-014 — `_keepalive_thread` type annotation is inaccurate

- **Status:** RESOLVED (verified)
- **Fix applied:** `sync_conn_pool.py:47` — `self._keepalive_thread: threading.Thread = None`
  → `self._keepalive_thread: threading.Thread | None = None`. Uses the PEP 604 union syntax
  (valid on the project's minimum Python 3.11), accurately reflecting that the value is `None`
  until `start()` assigns a `threading.Thread`.
- **Verification:**
  - Import + instantiation check: `ConnectionPoolSyncClass()` constructs cleanly and
    `_keepalive_thread is None` (the `| None` annotation evaluates fine at runtime).
  - Full unit suite (`.venv/bin/python -m pytest tests/unit -q`) → **63 passed**.
  - No regression test added: this is annotation-hygiene only (no runtime behaviour change),
    and instance-attribute annotations set in `__init__` are not stored in the class
    `__annotations__`, so a test would require source inspection (implementation detail, not
    behaviour). Consistent with the BUG-012 precedent.
- **Level:** Class
- **Parity ref:** PAR-021
- **File / line:** `src/mab73_connection_pool/classes/sync_conn_pool.py:47`
- **Severity:** Low (annotation hygiene only; runtime behaviour is correct)
- **Symptom:** `self._keepalive_thread` is annotated as `threading.Thread` but initialised
  to `None`:
  ```python
  self._keepalive_thread: threading.Thread = None
  ```
  The annotation is incorrect — the value is `None` until `start()` is called. A type
  checker (mypy, pyright) would flag this as an error.
- **Parity evidence (async):**
  ```python
  # async_conn_pool.py:43 — no annotation (avoids the issue)
  self._keepalive_task=None
  ```
- **Root cause:** The annotation was written to describe the intended type after
  initialisation, not the actual initial value.
- **Impact:** None at runtime. Type-checking tools will report a false error. IDE
  autocomplete may be confused.
- **Proposed fix (APPLIED — see "Fix applied" above):** Change the annotation to
  `threading.Thread | None = None` (or `Optional[threading.Thread] = None` for older
  syntax). Alternatively, remove the annotation to match the async class.
- **Mark's Comment:** Proceed with the proposed fix.

### BUG-015 — Sync `_keepalive` can block while holding the thread lock (pool-full race)

- **Status:** RESOLVED (verified)
- **Fix applied (per Mark's Comment — Option 3, put_nowait):**
  - `sync_conn_pool.py:5` — import extended to `from queue import Queue, Empty as QueueEmpty, Full as QueueFull`.
  - `sync_conn_pool.py:318-327` — the post-ping return-to-pool path now uses the non-blocking
    `self._connection_pool.put_nowait(conn_itm)` inside `self._thread_lock`, wrapped in
    `try/except QueueFull`. On `queue.Full` (the race outcome: the queue filled between the
    `full()` check and the put) the connection is closed **outside** the lock via
    `self._connection_close(conn=conn_itm['conn'])` with the existing `20908` warning, mirroring
    the async suspend-then-drop behaviour. Because `put_nowait` never blocks, the keepalive
    thread can no longer stall while holding the thread lock.
- **Verification:**
  - New regression test `tests/unit/test_sync_pool.py::test_keepalive_pool_full_closes_connection_instead_of_blocking`
    PASSES with the fix and FAILS without it (confirmed by temporarily reverting the fix, where
    the blocking `put` succeeds on the emptied queue so the connection is never closed →
    `conn.closed is False`). The test patches the pool queue's `put_nowait` to raise
    `queue.Full` (simulating the race outcome) and asserts the keepalive closes the connection
    rather than blocking.
  - Full unit suite (`.venv/bin/python -m pytest tests/unit -q`) → **64 passed** (was 63).
- **Level:** Class
- **Parity ref:** PAR-026
- **File / line:** `src/mab73_connection_pool/classes/sync_conn_pool.py:318-327` (was 310-315)
- **Severity:** Medium (low-likelihood edge case; can stall `_close_pool` and loaned-dict updates)
- **Symptom:** The pool-full check is done **outside** the lock (line 310), then `put` is
  done **under** `self._thread_lock` (lines 314-315). If the queue fills between the check
  and the `put` (e.g. a concurrent `man_relinquish_conn` puts without taking the lock,
  line 481), the blocking `Queue.put` stalls while holding the lock. This in turn blocks
  `_close_pool`'s drain loop (line 197) and loaned-dict updates.
- **Code (defective):**
  ```python
  # sync_conn_pool.py:309-315
  if conn_itm['conn']:
      if self._connection_pool.full() or self._min_connections < 1:  # check OUTSIDE lock
          loop_logger.warning('20908: Connection pool is full, conn dropped')
          self._connection_close(conn=conn_itm['conn'])
      else:
          with self._thread_lock:                                    # lock acquired
              self._connection_pool.put(conn_itm)                    # blocking put INSIDE lock
  ```
  Meanwhile, `man_relinquish_conn` (line 481) does `self._connection_pool.put(conn_itm)`
  **without** taking `self._thread_lock`, so it can fill the queue between the check and
  the locked put.
- **Parity evidence (async, correct):**
  ```python
  # async_conn_pool.py:312-317
  if conn_itm['conn']:
      if self._connection_pool.full() or self._min_connections < 1:
          self._logger.warning('10908: Connection pool is full, conn dropped')
          await self._connection_close(conn=conn_itm['conn'])
      else:
          await self._connection_pool.put(conn_itm)  # no lock; full queue suspends the task
  ```
  The async version holds no lock during `put`; a full queue simply suspends the keepalive
  task until space is available.
- **Root cause:** The sync `Queue.put` is blocking (not suspending like `asyncio.Queue.put`).
  Holding `self._thread_lock` during a potentially-blocking `put` creates a deadlock-like
  stall if the queue is full.
- **Impact:** Low-likelihood edge case (requires the queue to fill in the small window
  between check and put). If triggered, `_close_pool`'s drain loop and all loaned-connection
  operations are blocked until the keepalive thread's `put` completes.
- **Proposed fix (APPLIED — Option 3, see "Fix applied" above):** Options:
  1. Use `self._connection_pool.put(conn_itm, timeout=...)` with a reasonable timeout
     inside the lock, and handle `queue.Full` by closing the connection.
  2. Move the `full()` check inside the lock (narrower race window but not eliminated).
  3. Use `put_nowait()` inside the lock and catch `queue.Full`, closing the connection
     on failure (mirrors the async suspend-then-timeout behaviour more closely).
- **Mark's Comment:** Proceed with the proposed fix Option 3, put_nowait.

### BUG-016 — Sync `_close_pool` reports keepalive "stopped" even when the join times out

- **Status:** RESOLVED (verified)
- **Fix applied:** `sync_conn_pool.py:166-169` — after `self._keepalive_thread.join(timeout=self._close_timeout)`, added an `is_alive()` check: if the thread is still alive, log a warning `20811: Timeout waiting for connection pool keepalive thread to stop.`; otherwise log the success message `20802: Connection pool keepalive thread stopped.`. Mirrors the async pattern (`async_conn_pool.py:161-162`, warning `10802`). A distinct code `20811` was used for the timeout warning (20802 is retained for the success message; 20804/20810 were already in use) to keep the error-code invariant unique.
- **Verification:**
  - New regression tests (both PASS with the fix; the timeout test FAILS without it — confirmed by temporarily reverting the fix, where `20811` was not logged):
    - `tests/unit/test_sync_pool.py::test_close_pool_keepalive_join_timeout_logs_warning`
    - `tests/unit/test_sync_pool.py::test_close_pool_keepalive_join_success_logs_stopped`
  - Full unit suite (`.venv/bin/python -m pytest tests/unit -q`) → **66 passed** (was 64).
- **Level:** Class
- **Parity ref:** PAR-027
- **File / line:** `src/mab73_connection_pool/classes/sync_conn_pool.py:164-166`
- **Severity:** Low (misleading shutdown log; the underlying hang scenarios are BUG-010/BUG-011)
- **Symptom:** `thread.join(timeout=self._close_timeout)` returns without distinguishing
  success from timeout. `20802: Connection pool keepalive thread stopped.` is logged
  unconditionally. If the thread is still alive (e.g. stuck in a hung ping, see BUG-010),
  the log is misleading.
- **Code (defective):**
  ```python
  # sync_conn_pool.py:162-166
  if self._keepalive_thread and self._keepalive_thread.is_alive():
      try:
          self._keepalive_stop_event.set()
          self._keepalive_thread.join(timeout=self._close_timeout)
          self._logger.info("20802: Connection pool keepalive thread stopped.")  # always logged
  ```
- **Parity evidence (async, correct):**
  ```python
  # async_conn_pool.py:159-162
  self._keepalive_task.cancel()
  await asyncio.wait_for(self._keepalive_task, timeout=self._close_timeout)
  # If timeout: raises TimeoutError, caught at line 161:
  except asyncio.TimeoutError:
      self._logger.warning("10802: Timeout waiting for connection pool keepalive task to stop.")
  ```
  The async version distinguishes success from timeout and logs a warning on timeout.
- **Root cause:** `thread.join(timeout=...)` returns `None` regardless of whether the
  thread actually stopped. The code does not check `self._keepalive_thread.is_alive()`
  after the join to determine if the timeout was hit.
- **Impact:** Misleading log during shutdown. An operator sees "keepalive thread stopped"
  when the thread is actually still running (hung). Complicates diagnosis of BUG-010/BUG-011
  scenarios.
- **Dependency:** Resolve after BUG-010 (the underlying hang that makes this misleading).
- **Proposed fix (APPLIED — see "Fix applied" above):** After the `join`, check
  `self._keepalive_thread.is_alive()`. If still alive, log a warning instead of the
  success message. Mirror the async pattern.
- **Mark's Comment:** Proceed with proposed fix.

### BUG-017 — `man_relinquish_conn`: unknown connection is neither returned nor closed (leak)

- **Status:** RESOLVED (verified)
- **Fix applied (per Mark's Comment — close in a try/except so errors do not propagate):**
  In the `else` branch (unknown connection) of `man_relinquish_conn`, the connection is now
  closed before returning, wrapped in a `try/except Exception` that records a
  `ConnectionPoolError` (no re-raise), matching the codebase's close-error convention:
  - `sync_conn_pool.py:549-563` — `self._connection_close(conn)` wrapped in try/except;
    close failure logged via `ConnectionPoolError` (error_code `21406`).
  - `async_conn_pool.py:482-496` — `await self._connection_close(conn=conn)` wrapped in
    try/except; close failure logged via `ConnectionPoolError` (error_code `11406`).
- **Verification:**
  - New regression tests (leak tests FAIL without the fix — confirmed by temporarily
    reverting each fix, where the unknown connection was left `closed=False`; both PASS
    with the fix):
    - `tests/unit/test_sync_pool.py::test_relinquish_unknown_connection_is_closed`
    - `tests/unit/test_sync_pool.py::test_relinquish_unknown_connection_close_error_does_not_propagate`
    - `tests/unit/test_async_pool.py::test_relinquish_unknown_connection_is_closed`
    - `tests/unit/test_async_pool.py::test_relinquish_unknown_connection_close_error_does_not_propagate`
  - Full unit suite (`.venv/bin/python -m pytest tests/unit -q`) → **70 passed**.
- **Level:** Class
- **Parity ref:** PAR-035
- **File / line:**
  - `src/mab73_connection_pool/classes/sync_conn_pool.py:547-563`
  - `src/mab73_connection_pool/classes/async_conn_pool.py:480-496`
- **Severity:** Medium (misuse-dependent; leaks an open connection)
- **Symptom:** If a connection not present in `_loaned_connections` is relinquished (e.g. a
  double relinquish, or a standalone connection passed by mistake) **and** the pool is not
  full and `min_connections >= 1`, the method logs warning 21404/11404 and returns — the
  connection is neither put back nor closed. It is leaked.
- **Code (defective — both classes, same pattern):**
  ```python
  # sync_conn_pool.py:479-483 / async_conn_pool.py:480-484
  else:
      if conn_itm:
          self._connection_pool.put(conn_itm)       # sync
          # await self._connection_pool.put(conn_itm)  # async
      else:
          self._logger.warning('21404: Connection item not available in loaned pool.')
          # <-- conn is NOT closed here; it is leaked
  ```
- **Root cause:** The `else` branch (unknown connection) only logs a warning. It does not
  close the connection. The method's contract implies that any connection passed to
  `man_relinquish_conn` will be either returned to the pool or closed, but this path
  satisfies neither.
- **Impact:** An open connection is leaked each time an unknown connection is relinquished
  while the pool is not full. Under normal operation this should not occur (the pool only
  hands out connections it tracks), but a programming error (double relinquish, passing a
  standalone connection) will cause a silent leak.
- **Class-level concern:** Violates the class resource-management invariant that every
  connection is either in the pool, loaned, or closed.
- **Proposed fix (APPLIED — see "Fix applied" above):** In the `else` branch (unknown
  connection), close the connection before returning:
  ```python
  else:
      self._logger.warning('21404: Connection item not available in loaned pool.')
      self._connection_close(conn)  # sync
      # await self._connection_close(conn)  # async
  ```
  Apply to both classes.
- **Mark's Comment:** Proceed with the proposed fix, but the attempt at closing the connection also needs to be in a try except block to ensure errors do not propagate.

### BUG-018 — No constructor parameter validation

- **Status:** RESOLVED (verified)
- **Fix applied (per Mark's Comment — proposed fix + non-negative validation for standby_time and max_lifetime):**
  Added a validation block at the top of `__init__` (after parameter storage, before the
  `Queue`/`asyncio.Queue` is created) in **both** classes:
  - `src/mab73_connection_pool/classes/sync_conn_pool.py:42-58`
  - `src/mab73_connection_pool/classes/async_conn_pool.py:43-59`
  Raises `ValueError` for: `max_connections < 1`, `min_connections < 0`,
  `min_connections > max_connections`, `ping_timeout < 0`, `close_timeout < 0`,
  `max_waiting_time < 0`, and (per Mark's Comment) `standby_time < 0` / `max_lifetime < 0`.
  `standby_time` and `max_lifetime` are guarded with `is not None` so `None` (and `0`) still
  disable the standby / max-lifetime checks as before (both are used via truthiness checks in
  `_keepalive` / `_ensure_alive_conn`).
- **Verification:**
  - New regression tests (all PASS with the fix; the invalid-parameter cases raise
    `ValueError` at construction, the `None`/`0` cases construct cleanly):
    - `tests/unit/test_sync_pool.py::test_init_invalid_parameters_raise_value_error` (9 cases)
    - `tests/unit/test_sync_pool.py::test_init_none_standby_and_max_lifetime_allowed`
    - `tests/unit/test_sync_pool.py::test_init_zero_standby_and_max_lifetime_allowed`
    - `tests/unit/test_async_pool.py::test_init_invalid_parameters_raise_value_error` (9 cases)
    - `tests/unit/test_async_pool.py::test_init_none_standby_and_max_lifetime_allowed`
    - `tests/unit/test_async_pool.py::test_init_zero_standby_and_max_lifetime_allowed`
  - Manual check: each invalid combination raises the expected `ValueError` in both classes;
    `standby_time=None, max_lifetime=0` constructs cleanly in both.
  - Full unit suite (`.venv/bin/python -m pytest tests/unit -q`) → **92 passed**.
- **Level:** Class
- **Parity ref:** PAR-037
- **File / line:**
  - `src/mab73_connection_pool/classes/sync_conn_pool.py:19-31` (`__init__`)
  - `src/mab73_connection_pool/classes/async_conn_pool.py:20-32` (`__init__`)
- **Severity:** Medium (invalid configurations cause obscure failures at runtime)
- **Symptom:** Neither `__init__` validates relationships or ranges between constructor
  parameters. Examples of invalid configurations that are not caught:
  - `min_connections > max_connections` — pool starts with more connections than the queue
    can hold; `Queue.put` will block or raise.
  - `max_connections <= 0` — `Queue(maxsize=0)` means unbounded (Python `queue.Queue`
    semantics), defeating the pool's purpose.
  - Negative values for `ping_interval`, `ping_timeout`, `close_timeout`, etc.
  - `min_connections < 0` — `range(negative)` produces no connections silently.
- **Root cause:** The constructor stores parameters directly without validation. The
  documented behaviour covers `ping_interval` ("0 (or non-int) disables keepalive", §11),
  but other invalid combinations are unhandled.
- **Impact:** Invalid configurations produce obscure runtime errors (blocked threads,
  unbounded queues, silent no-ops) rather than clear `ValueError` at construction time.
  Difficult to diagnose in production.
- **Class-level concern:** Configuration invariants are not enforced. The class contract
  implies valid relationships between parameters but does not guarantee them.
- **Proposed fix (NOT applied — awaiting authorisation):** Add validation at the top of
  `__init__` (after parameter storage):
  ```python
  if max_connections < 1:
      raise ValueError('max_connections must be >= 1')
  if min_connections < 0:
      raise ValueError('min_connections must be >= 0')
  if min_connections > max_connections:
      raise ValueError('min_connections must be <= max_connections')
  if ping_timeout < 0:
      raise ValueError('ping_timeout must be >= 0')
  if close_timeout < 0:
      raise ValueError('close_timeout must be >= 0')
  if max_waiting_time < 0:
      raise ValueError('max_waiting_time must be >= 0')
  ```
  Apply identically to both classes. Consider whether `standby_time` and `max_lifetime`
  need non-negative validation (currently `None` disables; negative would be nonsensical).
- **Mark's Comment:** Implement proposed fix. Also add non negative validation for standby_time and max_lifetime.

### BUG-019 — Supplementary / waited connections are not ping-validated on acquire

- **Status:** RESOLVED (verified)
- **Fix applied:** Added `conn_itm = self._ensure_alive_conn(conn_itm=conn_itm)` to both the
  supplementary and waited paths in `man_acquire_conn` in both classes:
  - `sync_conn_pool.py:508` — supplementary path (after dict creation)
  - `sync_conn_pool.py:522` — waited path (after `get(timeout=...)`)
  - `async_conn_pool.py:444` — supplementary path (after dict creation)
  - `async_conn_pool.py:458` — waited path (after `get(timeout=...)`)
- **Verification:**
  - New regression tests (all PASS with the fix; the supplementary test FAILS without it —
    confirmed by temporarily removing the fix line, where the dead connection was handed to
    the caller with no replacement created → `len(created_connections) == 2` instead of 3):
    - `tests/unit/test_sync_pool.py::test_acquire_supplementary_connection_is_ping_validated`
    - `tests/unit/test_sync_pool.py::test_acquire_waited_connection_is_ping_validated`
    - `tests/unit/test_async_pool.py::test_async_acquire_supplementary_connection_is_ping_validated`
    - `tests/unit/test_async_pool.py::test_async_acquire_waited_connection_is_ping_validated`
  - Full unit suite (`.venv/bin/python -m pytest tests/unit -q`) → **96 passed** (was 92).
- **Level:** Class
- **Parity ref:** PAR-039
- **File / line:**
  - `src/mab73_connection_pool/classes/sync_conn_pool.py:508,522`
  - `src/mab73_connection_pool/classes/async_conn_pool.py:444,458`
- **Severity:** Medium (a dead connection can be loaned to the caller)
- **Symptom:** `_ensure_alive_conn` (age + ping check) runs only on the `get_nowait()`
  success path (the fast path where a connection is immediately available from the pool).
  Connections created as **supplementary** (queue empty, under max) or obtained via the
  **timed `get()` wait** are handed to the caller without any liveness check.
- **Code (defective — sync, representative):**
  ```python
  # sync_conn_pool.py:413-437
  try:
      conn_itm = self._connection_pool.get_nowait()     # fast path
      conn_itm['used_at'] = time.time()
      conn_itm = self._ensure_alive_conn(conn_itm=conn_itm)  # ✓ validated
  except QueueEmpty:
      if len(self._loaned_connections) + connection_pool_qsize < self._max_connections:
          # Supplementary path — NO validation
          conn_itm = {
              'conn': self._connection_factory(),
              'create_at': time.time(),
              'used_at': time.time()
          }
      else:
          # Waited path — NO validation
          conn_itm = self._connection_pool.get(timeout=self._max_waiting_time)
  ```
- **Root cause:** `_ensure_alive_conn` was only applied to the `get_nowait()` success path.
  The supplementary path creates a fresh connection (arguably safe — it was just created),
  but the waited path retrieves a connection that has been sitting in the queue and may
  have died while waiting.
- **Impact:**
  - **Supplementary path:** Lower risk — the connection was just created by
    `_connection_factory()`. However, if the factory returns a cached/reused connection
    (custom implementation), it could be dead.
  - **Waited path:** Higher risk — the connection has been in the queue for up to
    `max_waiting_time` seconds. If the server dropped the connection during that time,
    a dead connection is loaned to the caller.
- **Class-level concern:** The acquire path does not guarantee that the returned connection
  is alive. The class contract (implied by `_ensure_alive_conn`'s existence) suggests all
  acquired connections should be validated.
- **Proposed fix (APPLIED — see "Fix applied" above):** Apply `_ensure_alive_conn` to
  the waited path (and optionally the supplementary path):
  ```python
  else:
      conn_itm = self._connection_pool.get(timeout=self._max_waiting_time)
      conn_itm = self._ensure_alive_conn(conn_itm=conn_itm)  # add validation
  ```
  For the supplementary path, validation is optional (fresh connection) but provides
  defence-in-depth against custom factory implementations that return non-fresh
  connections. Apply to both classes.

- **Mark's Comment:** Implement proposed fix.

### BUG-020 — Async `_keepalive` post-ping `CancelledError` swallowed: connection leak + task does not exit

- **Status:** RESOLVED (verified)
- **Fix applied (per Mark's Comment — Option 3, best-effort close + re-raise):**
  `async_conn_pool.py:333-341` — replaced the inner `except asyncio.CancelledError: pass`
  (post-ping block) with a best-effort close followed by a re-raise:
  ```python
  except asyncio.CancelledError:
      # Best-effort close so the connection (already removed from the
      # pool) is not leaked, then re-raise so the outer handler logs the
      # clean cancellation and the task exits promptly.
      try:
          await asyncio.shield(self._connection_close(conn=conn_itm['conn']))
      except (asyncio.CancelledError, Exception):
          pass  # best-effort; if close fails or re-cancelled, proceed
      raise
  ```
  The `asyncio.shield` lets the close run to completion even if the task is re-cancelled;
  the inner `try/except` swallows a close failure or re-cancellation so it never masks the
  re-raise. The `raise` propagates the `CancelledError` to the outer handler
  (`async_conn_pool.py:349`, log `10910`) so the task exits cleanly and the `finally`
  block (`10911`) runs.
- **Verification:**
  - New regression test `tests/unit/test_async_pool.py::test_async_keepalive_postping_cancellation_closes_conn_and_exits`
    PASSES with the fix and FAILS without it (confirmed by temporarily reverting the fix:
    `conn.closed is False` — the connection was leaked — and the keepalive task kept
    looping so the bounded `asyncio.wait_for(..., timeout=2.0)` timed out at ~2.0 s).
    With the fix the task exits promptly, `conn.closed is True`, and the `10910`/`10911`
    logs are emitted.
  - Full unit suite (`.venv/bin/python -m pytest tests/unit -q`) → **97 passed** (was 96).
- **Level:** Class
- **Parity ref:** PAR-003
- **File / line:** `src/mab73_connection_pool/classes/async_conn_pool.py:333-341`
- **Severity:** Low (narrow race window; requires cancellation to land during one of three specific `await` calls in the post-ping block)
- **Symptom:** In the async pool, the post-ping block (lines 308–317) is responsible for either pinging a connection, closing it (if the pool is full), or returning it to the pool via `await self._connection_pool.put(conn_itm)`. By the time this block executes, the connection has already been removed from the pool at line 262 (`get_nowait()`). If `task.cancel()` is called during any of the `await` points in this block (the ping, the close, or the put), the `CancelledError` is raised and silently swallowed by `except asyncio.CancelledError: pass` (line 318–319). The connection in `conn_itm` is now in limbo — removed from the pool, not closed, not returned — a resource leak. Critically, because the cancellation is consumed (not re-raised), the task does **not** exit; the for-loop continues, `self._keepalive_task.cancelled()` at line 257 returns `False` (the task is still running, not completed), and the keepalive task keeps operating on a pool that `_close_pool` is simultaneously draining. This can cause `_close_pool`'s `await asyncio.wait_for(self._keepalive_task, timeout=self._close_timeout)` (line 160) to time out, logging warning 10802 and proceeding with the task still alive in the background.
- **Code (defective):**
  ```python
  # async_conn_pool.py:308-319
  try:
      if conn_itm.get('used_at', 0) + self._ping_interval < time.time():
          conn_itm['conn'] = await self._ping_check(conn_itm['conn'])
          conn_itm['used_at'] = time.time()
      if conn_itm['conn']:
          if self._connection_pool.full() or self._min_connections < 1:
              self._logger.warning('10908: Connection pool is full, conn dropped')
              await self._connection_close(conn=conn_itm['conn'])
          else:
              await self._connection_pool.put(conn_itm)
  except asyncio.CancelledError:
      pass  # <-- BUG: swallows cancellation, connection leaked, task does not exit
  ```
- **Parity evidence (sync, correct):**
  ```python
  # sync_conn_pool.py:305-315
  try:
      if conn_itm.get('used_at', 0) + self._ping_interval < time.time():
          conn_itm['conn'] = self._ping_check(conn_itm['conn'])
          conn_itm['used_at'] = time.time()
      if conn_itm['conn']:
          if self._connection_pool.full() or self._min_connections < 1:
              loop_logger.warning('20908: Connection pool is full, conn dropped')
              self._connection_close(conn=conn_itm['conn'])
          else:
              with self._thread_lock:
                  self._connection_pool.put(conn_itm)
  except Exception as error:
      ...
  ```
  The sync version has no equivalent problem because `threading.Event` is a cooperative stop signal: the thread cannot be interrupted mid-statement, so the post-ping block always completes (connection is put back or closed), and the thread exits at the next `self._keepalive_stop_event.is_set()` check (line 252). The sync `finally` block (line 331) guarantees the "stopped" log regardless of exit path.
- **Root cause:** The `except asyncio.CancelledError: pass` at line 318 was likely added to prevent the `CancelledError` from being caught by the `except Exception` handler at line 320. However, `CancelledError` inherits from `BaseException` in Python 3.9+, so it would not match `Exception` anyway — the handler is redundant for that purpose. The real intent was probably to allow a clean task exit, but the `pass` achieves the opposite: it keeps the task alive and leaks the connection.
- **Impact:**
  - **Resource leak:** The connection is removed from the pool, not closed, not returned. Its socket will eventually be GC'd, but until then it occupies a connection slot on the target service.
  - **Task does not exit:** The keepalive task continues operating on a pool that `_close_pool` is draining, creating a race condition.
  - **`_close_pool` timeout:** The `await asyncio.wait_for(self._keepalive_task, timeout=self._close_timeout)` at line 160 can time out (warning 10802), and `_close_pool` proceeds with the task still alive in the background.
  - **Without the inner handler:** The `CancelledError` would propagate to the outer `except asyncio.CancelledError` at line 334, log "10910: cancelled cleanly," and exit the task immediately. The connection would still be leaked, but the shutdown would be clean and the task would not race with pool close.
- **Class-level concern:** Violates the class resource-management invariant that every connection is either in the pool, loaned, or closed. Also violates the shutdown invariant that the keepalive task exits promptly on cancellation.
- **Proposed fix (APPLIED — see "Fix applied" above):** Implement Option 3 (Best-effort close + re-raise). Replace the `pass` with a best-effort `await asyncio.shield(self._connection_close(conn=conn_itm['conn']))` (wrapped in its own try/except to handle re-cancellation), then `raise` to let the outer handler at line 334 catch it and exit cleanly:
  ```python
  except asyncio.CancelledError:
      try:
          await asyncio.shield(self._connection_close(conn=conn_itm['conn']))
      except (asyncio.CancelledError, Exception):
          pass  # best-effort; if close fails or re-cancelled, log and proceed
      raise  # re-raise to let outer handler (line 334) catch and exit cleanly
  ```
  This ensures the connection is not leaked, allows the outer handler to log the clean cancellation, and prevents the `_close_pool` timeout race.
- **Mark's Comment:** Implement Proposed fix - Best-effort close + re-raise.


### BUG-021 — Sync `_keepalive` uses a separate logger identity (observability inconsistency)

- **Status:** RESOLVED (verified)
- **Fix applied (per Mark's Comment — implement proposed fix):** Removed the separate
  logger `loop_logger = AppLogger(f"{__name__}_keepalive")` (`sync_conn_pool.py:267`) and
  replaced all `loop_logger` references within `_keepalive` with `self._logger`, matching
  the async class. Affected lines: 267 (removed), 268, 274, 278, 289, 294, 303, 337, 347,
  365. The `AppLogger` import is retained (still used at `sync_conn_pool.py:69` for
  `self._logger`).
- **Verification:**
  - New regression test `tests/unit/test_sync_pool.py::test_keepalive_uses_class_logger_not_separate_logger`
    PASSES with the fix and FAILS without it (confirmed by temporarily reverting the first
    log line to a separate `loop_logger`, where `self._logger` captured no keepalive
    messages → `assert any("20901" in m ...)` failed).
  - `grep loop_logger src/mab73_connection_pool/classes/sync_conn_pool.py` → no matches.
  - Full unit suite (`.venv/bin/python -m pytest tests/unit -q`) → **98 passed**.
- **Level:** Class
- **Parity ref:** PAR-020
- **File / line:** `src/mab73_connection_pool/classes/sync_conn_pool.py:242` (and all `loop_logger` references within `_keepalive`: lines 243, 249, 253, 264, 269, 278, 311, 332)
- **Severity:** Low (observability inconsistency; no functional impact)
- **Symptom:** The sync `_keepalive` method creates a separate logger `AppLogger(f"{__name__}_keepalive")` (line 242) and uses it for all log messages within the method. All other methods in the sync class use `self._logger`. This means sync keepalive log lines carry a different logger name (`mab73_connection_pool.classes.sync_conn_pool_keepalive`) than every other sync pool line (`mab73_connection_pool.classes.sync_conn_pool`). The async class uses `self._logger` throughout `_keepalive`, confirming the separate logger is not a requirement of the keepalive pattern.
- **Code (defective):**
  ```python
  # sync_conn_pool.py:240-243
  def _keepalive(self):
      #Sends periodic pings to prevent idle timeouts
      loop_logger = AppLogger(f"{__name__}_keepalive")  # <-- separate logger
      loop_logger.info('20901: Connection pool keep alive loop active.')
  ```
  All subsequent log calls within `_keepalive` use `loop_logger` (lines 249, 253, 264, 269, 278, 311, 332).
- **Parity evidence (async, correct):**
  ```python
  # async_conn_pool.py:244-246
  async def _keepalive(self):
      #Sends periodic pings to prevent idle timeouts
      self._logger.info('10901: Connection pool keep alive loop active.')
  ```
  The async version uses `self._logger` throughout `_keepalive`.
- **Root cause:** The separate logger was likely added to separate keepalive log messages under a distinct logger name for filtering. It is not a thread-safety requirement — Python's `logging.Logger` is already thread-safe (uses an internal `threading.RLock` in `_log()`). The async version confirms the separate logger is not a requirement of the keepalive pattern itself.
- **Impact:**
  - **Log filtering:** Keepalive messages appear under a different logger name. An operator configuring a filter by logger name must target the `*_keepalive` name rather than the class name.
  - **Correlation:** All other pool operations log under the class-name logger; keepalive logs are in a separate channel. Minor inconsistency.
  - **No functional bug:** No data loss, no missed logs, no race condition. The only cost is a second `StreamHandler` and a slightly different log-line prefix.
- **Proposed fix (APPLIED — see "Fix applied" above):** Remove the separate logger and use `self._logger` throughout `_keepalive`, matching the async class:
  ```python
  def _keepalive(self):
      #Sends periodic pings to prevent idle timeouts
      self._logger.info('20901: Connection pool keep alive loop active.')
  ```
  Replace all `loop_logger` references within `_keepalive` with `self._logger`.
- **Mark's Comment:** Implement Proposed fix.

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

Findings: BUG-007 … BUG-021 (all OPEN, no code changes made).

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
  performed in either class. Logged as BUG-018 (OPEN).

## Outstanding / not assessed

- Integration tests (`tests/integration/`) and the test server (`tests/server/`) were not
  exercised in this phase.
- BUG-004 fix verified on Python 3.14 only; no 3.11 interpreter was available to execute
  (fix uses inner double quotes, valid on all versions).
- All function-level findings resolved.
- Class-level findings BUG-007 … BUG-021 are OPEN (no code changes made per user
  instruction). Module-level and project-level phases not yet started.
- PAR-003 (async keepalive `CancelledError` handler) logged as BUG-020 (OPEN).
- PAR-020 (sync keepalive separate logger) logged as BUG-021 (OPEN).
