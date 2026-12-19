# Parity Comparison — ConnectionPoolSyncClass vs ConnectionPoolAsyncClass

- **Project:** mab73-connection-pool (`connection-pool`)
- **Date:** 2026-12-18
- **Prepared for:** Mark — to review and determine which items are latent issues
- **Scope:** Structural and behavioural parity between
  `src/mab73_connection_pool/classes/sync_conn_pool.py` (`ConnectionPoolSyncClass`) and
  `src/mab73_connection_pool/classes/async_conn_pool.py` (`ConnectionPoolAsyncClass`).
- **Method:** Full side-by-side review of both classes (constructor defaults, all methods,
  error codes, log messages, timeout usage, concurrency primitives), cross-referenced
  against `docs/technical_description.md` (§2.2, §5, §11, §14) and `README.md` to identify
  which differences are documented as intentional.
- **Status:** Identification only. **No code or documentation has been changed.**

## How to read this document

- **Section A** — differences documented in `technical_description.md` §2.2 as intentional.
  Listed for completeness; no action expected unless Mark wants to revisit them.
- **Section B** — functional / behavioural differences **not** documented. Primary review
  targets. Each item carries an initial "Potential issue?" assessment.
- **Section C** — logging and cosmetic differences (message wording, log codes, style).
- **Section D** — concerns present in **both** classes (not parity gaps), noted because they
  surfaced during the comparison and may warrant separate consideration.
- Items already logged in `project_management/DEBUG_LOG.md` are cross-referenced.

## Summary

| Section | Items | Initial assessment |
|---|---|---|
| A. Documented / intentional | PAR-001 … PAR-011 (11) | 0 (documented; PAR-010/011 flagged for awareness) |
| B. Undocumented functional | PAR-012 … PAR-027 (16) | 3 already logged (BUG-007/008/009); likely: PAR-014, PAR-015; inherent: PAR-016, PAR-017; minor: PAR-018, PAR-019, PAR-020, PAR-021, PAR-027; edge: PAR-026; design note: PAR-025 |
| C. Logging / cosmetic | PAR-028 … PAR-034 (7) | 0 (cosmetic) |
| D. Both-class concerns | PAR-035 … PAR-039 (5) | likely: PAR-035, PAR-036; design notes: PAR-037, PAR-039; cosmetic: PAR-038 |

---

## A. Documented / intentional differences

These are listed in `docs/technical_description.md` §2.2 ("Key structural differences")
and/or §14, and are treated as intentional design decisions.

### PAR-001 — Queue type
- **Sync:** `queue.Queue(maxsize=max_connections)` (`sync_conn_pool.py:46`)
- **Async:** `asyncio.Queue(maxsize=max_connections)` (`async_conn_pool.py:44`)
- Inherent to the concurrency model. Documented §2.2.
- **Mark Comment:** No further action.

### PAR-002 — Locking primitive
- **Sync:** `threading.Lock` (`sync_conn_pool.py:49`)
- **Async:** `asyncio.Lock` (`async_conn_pool.py:46`)
- Inherent. Documented §2.2.
- **Mark Comment:** No further action.

### PAR-003 — Keepalive mechanism
- **Sync:** daemon `threading.Thread` + `threading.Event` for stop
  (`sync_conn_pool.py:47-48, 137-138`)
- **Async:** `asyncio.Task` + cancellation (`async_conn_pool.py:43, 135`)
- Inherent. Documented §2.2. Related: async `_keepalive` has an
  `except asyncio.CancelledError: pass` in the post-ping block
  (`async_conn_pool.py:318`) with no sync equivalent (threads cannot be cancelled) —
  inherent consequence.
- **Mark Comment:** Needs further explanation. Agent to add more detail of issue and options so user can decide if this is a bug.

### PAR-004 — Context manager protocol
- **Sync:** `__enter__` / `__exit__` · **Async:** `__aenter__` / `__aexit__`
- Inherent. Documented §2.2.
- **Mark Comment:** No further action.

### PAR-005 — `start` / `stop` synchronicity
- **Sync:** plain methods · **Async:** `async` methods
- Inherent. Documented §2.2.
- **Mark Comment:** No further action.

### PAR-006 — `check_pool_open()` absent from sync class
- **Sync:** not present · **Async:** `async def check_pool_open()`
  (`async_conn_pool.py:530-531`)
- Documented §2.2. Also logged as **BUG-008** (API parity gap) for Mark's determination.
- **Mark Comment:** Track through BUG-008.

### PAR-007 — `_connection_factory` signature
- **Sync:** `def _connection_factory(self, http_rspns_code=None)` (`sync_conn_pool.py:95`)
- **Async:** `async def _connection_factory(self)` (`async_conn_pool.py:95`)
- Documented §2.2, §5.1, §14. The sync factory receives the failed ping's
  `http_rspns_code` when replacing a connection in `_ping_check`
  (`sync_conn_pool.py:376`); the async factory receives nothing.
- Note: the sync class docstring (`sync_conn_pool.py:13`) shows
  `def _connection_factory(self)` without the parameter — see PAR-038.
- **Mark Comment:** Added to Async Class also. Update and verify documentation.

### PAR-008 — Default `max_connections`: 5 (sync) vs 6 (async)
- `sync_conn_pool.py:22` vs `async_conn_pool.py:23`. Documented §2.2, §11, README.
- **Potential issue?** No (documented) — the 5-vs-6 split has no stated rationale.
- **Mark Comment:** Aligned in both to 6. Update and verify documentation.

### PAR-009 — Default `ping_interval`: 300 (sync) vs 120 (async)
- `sync_conn_pool.py:23` vs `async_conn_pool.py:24`. Documented §2.2, §11, README.
- **Potential issue?** No (documented).
- **Mark Comment:** Aligned in both to 120. Update and verify documentation.

### PAR-010 — Default `standby_time`: `None` (sync) vs 600 (async)
- `sync_conn_pool.py:26` vs `async_conn_pool.py:27`. Documented §2.2, §11.
- **Behavioural consequence:** standby (idle connection reaping) is **disabled by default**
  in the sync pool but **enabled by default** (10 minutes) in the async pool. A user
  migrating between pool types gets different default behaviour.
- **Potential issue?** No (documented) — flagged for awareness only.
- **Mark Comment:** Aligned in both to 600. Update and verify documentation.

### PAR-011 — Default `max_lifetime`: `None` (sync) vs 300 (async)
- `sync_conn_pool.py:27` vs `async_conn_pool.py:28`. Documented §2.2, §11.
- **Behavioural consequence:** age-based connection replacement is **disabled by default**
  in the sync pool but **enabled by default** (5 minutes) in the async pool. Note this
  interacts with BUG-007: the sync defect in the aged-replacement path is unreachable with
  default settings (requires an explicit `max_lifetime`).
- **Potential issue?** No (documented) — flagged for awareness only.
- **Mark Comment:** Aligned in both to 300. Update and verify documentation.

---

## B. Undocumented functional / behavioural differences

Not listed in `technical_description.md` §2.2. Primary review targets.

### PAR-012 — Sync `_keepalive` aged-replacement does not close the old connection
- **Sync:** `sync_conn_pool.py:276-284` — creates a replacement and discards the old
  `conn_itm` without calling `_connection_close`.
- **Async:** `async_conn_pool.py:278-287` — closes the old connection first
  (`await self._connection_close(conn=conn_itm.get('conn', None))`).
- **Potential issue?** **Yes** — resource leak. Already logged as **BUG-007**.
- **Mark Comment:** Track through BUG-007.

### PAR-013 — Async `_close_pool` loaned-connection close has no timeout (dead handler)
- **Async:** `async_conn_pool.py:223` — bare `await self._connection_close(...)`; the
  `except asyncio.TimeoutError` at line 224 can never fire. Pool-queue connections in the
  same method **do** get `wait_for(..., timeout=self._close_timeout)` (line 202).
- **Sync:** `sync_conn_pool.py:217-234` — also no timeout (blocking model), but has no
  dead `TimeoutError` handler.
- **Potential issue?** **Yes** — shutdown can hang indefinitely. Already logged as
  **BUG-009**.
- **Mark Comment:** Track through BUG-009.

### PAR-014 — Sync `_ping_check` initial ping has no timeout (`ping_timeout` is dead in sync)
- **Sync:** `sync_conn_pool.py:345` — `ping_response = self._perform_ping(conn)`
  (unbounded).
- **Async:** `async_conn_pool.py:350` —
  `await asyncio.wait_for(self._perform_ping(conn), timeout=self._ping_timeout)`.
- **Verified by grep:** `self._ping_timeout` is assigned in sync `__init__`
  (`sync_conn_pool.py:35`) and **never used anywhere else in the sync class**. In the async
  class it is used at lines 350, 383 and 386.
- **Consequence:** a hung ping blocks the sync keepalive **thread** indefinitely; no
  further keepalive pings occur, and `_close_pool`'s
  `thread.join(timeout=self._close_timeout)` gives up waiting (the daemon thread lingers
  for the process lifetime). The `ping_timeout` constructor parameter is silently
  ineffective in the sync pool, although §11 documents it as "Passed to ping waits where
  applicable".
- **Potential issue?** Likely.
- **Mark Comment:** Needs to be resolved, create new BUG-010.

### PAR-015 — Sync `_ping_check` replacement ping has no timeout
- **Sync:** `sync_conn_pool.py:378` — `ping_ok = self._perform_ping(conn)` (unbounded).
- **Async:** `async_conn_pool.py:386` — wrapped in
  `asyncio.wait_for(..., timeout=self._ping_timeout)`.
- **Consequence:** same as PAR-014, on the replacement-validation path.
- **Potential issue?** Likely — see PAR-014.
- **Mark Comment:** Needs to be resolved, create new BUG-010, as per PAR-014.

### PAR-016 — Sync `_close_pool` connection closes have no timeout
- **Sync:** pool-queue close `sync_conn_pool.py:202`, loaned close
  `sync_conn_pool.py:221` — both unbounded blocking calls.
- **Async:** pool-queue close bounded by `close_timeout` (`async_conn_pool.py:202`);
  loaned close unbounded (see PAR-013).
- **Verified by grep:** sync `self._close_timeout` is used **only** at
  `sync_conn_pool.py:165` (keepalive thread join). Async uses it at lines 160, 202, 363, 391.
- **Consequence:** a hung close blocks sync shutdown indefinitely. Inherent to the blocking
  model (a blocking call cannot be interrupted without extra machinery), but the asymmetry
  with async is undocumented.
- **Potential issue?** Inherent limitation — flagged for awareness; closing the gap would
  require a documented limitation or thread-based timeout machinery.
- **Mark Comment:** Needs to be resolved, create new BUG-011.

### PAR-017 — Sync `_ping_check` failed-connection close has no timeout
- **Sync:** `sync_conn_pool.py:358` — unbounded.
- **Async:** `async_conn_pool.py:363` — `wait_for(..., timeout=self._close_timeout)`.
- **Potential issue?** Same class of inherent limitation as PAR-016.
- **Mark Comment:** Needs further investigation and consideration.
- **Mark Comment:** Needs to be resolved, create new BUG-011 as per PAR-016.

### PAR-018 — Async `_keepalive` sleep uses a redundant `wait_for`
- **Async:** `async_conn_pool.py:249-252` —
  `await asyncio.wait_for(asyncio.sleep(self._ping_interval), timeout=self._ping_interval + 2)`.
  The timeout is always 2 s longer than the sleep, so it can never fire; the construct is
  equivalent to a plain `await asyncio.sleep(self._ping_interval)`.
- **Sync:** `sync_conn_pool.py:246` —
  `self._keepalive_stop_event.wait(self._ping_interval)` (interruptible sleep — the actual
  functional difference).
- **Potential issue?** No functional impact — dead weight / confusing code;
  maintainability only.
- **Mark Comment:** Needs to be resolved, create new BUG-012.

### PAR-019 — Mid-loop keepalive cancellation: different final logging
- **Sync:** `return` inside the loop (`sync_conn_pool.py:254`) still runs the `finally`
  block → logs `20910: Connection pool keepalive stopped.` (line 332).
- **Async:** `return` inside the loop (`async_conn_pool.py:259`) exits the function and
  **skips** `10911: Connection pool keepalive stopped.` (line 337); only `10903` is logged.
- **Potential issue?** No — logging completeness only.
- **Mark Comment:** Needs to be resolved, create new BUG-013.

### PAR-020 — Keepalive logger identity
- **Sync:** `_keepalive` creates a separate logger
  `AppLogger(f"{__name__}_keepalive")` (`sync_conn_pool.py:242`); all other methods use
  `self._logger`.
- **Async:** `_keepalive` uses `self._logger` throughout.
- **Consequence:** sync keepalive log lines carry a different logger name
  (`...sync_conn_pool_keepalive`) than every other sync pool line; log filtering /
  correlation differs between the classes.
- **Potential issue?** Minor — observability inconsistency.
- **Mark Comment:** Needs further explanation. Is this a new logger as it is inside the separate thread (prevents logger concurrency issues).

### PAR-021 — `_keepalive_thread` type annotation is inaccurate
- **Sync:** `self._keepalive_thread: threading.Thread = None` (`sync_conn_pool.py:47`) —
  annotated as `Thread` but initialised to `None`.
- **Async:** `self._keepalive_task = None` (`async_conn_pool.py:43`) — no annotation.
- **Potential issue?** No — annotation hygiene only; runtime behaviour is correct.
- **Mark Comment:** Needs to be resolved, create new BUG-014.

### PAR-022 — Keepalive stop guard condition
- **Sync:** `if self._keepalive_thread and self._keepalive_thread.is_alive()`
  (`sync_conn_pool.py:162`) — only signals/joins a live thread.
- **Async:** `if self._keepalive_task:` (`async_conn_pool.py:157`) — cancels any existing
  task, including an already-completed one (cancel on a done task is a no-op).
- **Potential issue?** No — functionally equivalent.
- **Mark Comment:** No further action.

### PAR-023 — Pool `qsize()` read timing in `man_acquire_conn`
- **Sync:** `connection_pool_qsize` read **before** `get_nowait()`
  (`sync_conn_pool.py:410`) and reused in the `QueueEmpty` branch (line 418).
- **Async:** `qsize()` read **inside** the `except asyncio.QueueEmpty` handler
  (`async_conn_pool.py:422`).
- **Potential issue?** No — in both cases the value is read when the queue is known to be
  empty (or immediately after), so the supplementary-connection decision
  (`loaned + qsize < max`) is equivalent.
- **Mark Comment:** No further action.

### PAR-024 — Locking scope in `_keepalive`
- **Sync:** reads `standby_time` / `last_conn_used` under `self._thread_lock`
  (`sync_conn_pool.py:257-260`); `qsize()` also under the lock (line 248).
- **Async:** reads `self._standby_time` / `self._last_conn_used` directly
  (`async_conn_pool.py:264-265`); no lock (single-threaded event loop).
- **Potential issue?** No — the sync locking is defensive (the values are plain attributes
  written by other threads); the async omission is correct for the event-loop model.
- **Mark Comment:** No further action.

### PAR-025 — `check_pool_open` is `async` despite being a trivial attribute read
- **Async:** `async def check_pool_open(self)` (`async_conn_pool.py:530-531`) returns
  `not self._closed_pool`. Being a coroutine, it cannot be called from synchronous code
  without a running event loop.
- **Sync:** no equivalent (see PAR-006 / BUG-008).
- **Potential issue?** Design note — a plain `def` would be callable from both contexts and
  would simplify the API; making it `async` buys nothing. For Mark's determination.
- **Mark Comment:** No further action.

### PAR-026 — Sync `_keepalive` can block while holding the thread lock
- **Sync:** the pool-full check is done **outside** the lock (`sync_conn_pool.py:310`),
  then `put` is done **under** `self._thread_lock` (lines 314-315). If the queue fills
  between the check and the `put` (e.g. a concurrent `man_relinquish_conn` puts without
  taking the lock, line 481), the blocking `Queue.put` stalls while holding the lock, which
  in turn blocks `_close_pool`'s drain loop (line 197) and loaned-dict updates.
- **Async:** `await self._connection_pool.put(conn_itm)` (`async_conn_pool.py:317`) holds
  no lock; a full queue simply suspends the keepalive task.
- **Potential issue?** Low-likelihood edge case (requires the queue to fill in the small
  window between check and put). Flagged for awareness.
- **Mark Comment:** Needs to be resolved, create new BUG-015.

### PAR-027 — Sync `_close_pool` reports keepalive "stopped" even when the join times out
- **Sync:** `sync_conn_pool.py:164-166` — `join(timeout=self._close_timeout)` returns
  without distinguishing success from timeout;
  `20802: Connection pool keepalive thread stopped.` is logged unconditionally. If the
  thread is still alive (e.g. stuck in a hung ping, see PAR-014), the log is misleading.
- **Async:** `async_conn_pool.py:160-162` — `asyncio.wait_for` raises `TimeoutError`,
  which is caught and logged as warning 10802 "Timeout waiting for ... to stop."
- **Potential issue?** Minor — misleading shutdown log; the underlying hang scenarios are
  PAR-014 / PAR-016.
- **Mark Comment:** Needs to be resolved, create new BUG-016. Resolve after new BUG-010

---

## C. Logging and cosmetic differences

No functional impact. Listed so the review is complete.

### PAR-028 — Loaned-close log in `_close_pool`
- **Sync:** `f'20806 Closing loaned connection from {…}'` (`sync_conn_pool.py:219`) —
  missing colon after the code, no connection id.
- **Async:** `f'10808: Closing loaned connection {conn_id} from {…}'`
  (`async_conn_pool.py:221`) — colon present, id included.
- **Mark Comment:** Add colon and connection id to sync.

### PAR-029 — Acquire log includes connection id only in async
- **Sync:** `21306` has no id (`sync_conn_pool.py:456`).
- **Async:** `11306` includes `id(conn_itm["conn"])` (`async_conn_pool.py:459`).
- **Mark Comment:** Add Id to sync.

### PAR-030 — Relinquish log trailing period
- **Sync:** `21401` message has no trailing period (`sync_conn_pool.py:464`).
- **Async:** `11401` has one (`async_conn_pool.py:467`).
- **Mark Comment:** Add trailing period to sync.

### PAR-031 — Context-exit error message wording
- **Sync:** `'Pool connection base context closure failure.'` (code 20302,
  `sync_conn_pool.py:82`).
- **Async:** `'Connection base context closure failure.'` (code 10302,
  `async_conn_pool.py:81`).
- **Mark Comment:** Align to async.

### PAR-032 — Class-name source in log messages (sync only)
- **Sync:** mixes `self.__class__.__name__` (lines 51, 456, 464) with `self._class_name`
  (elsewhere).
- **Async:** consistently uses `self._class_name`.
- Functionally identical (both resolve to the runtime class name).
- **Mark Comment:** Use `self._class_name` after initially declared.

### PAR-033 — Sync keepalive-stop error message says "task"
- **Sync:** code 20803 message `'Failed to cancel keep alive task for connection pool.'`
  (`sync_conn_pool.py:169`) refers to a **thread**.
- **Async:** code 10804 has the same wording, which is correct there
  (`async_conn_pool.py:167`).
- **Mark Comment:** Use thread for async.

### PAR-034 — Final "pool closed" log code
- **Sync:** `20808` (`sync_conn_pool.py:236`).
- **Async:** `10811` (`async_conn_pool.py:240`) — the numbering diverges because the async
  method has two extra timeout-warning codes (10806, 10809). No impact.
- **Mark Comment:** No further action.
---

## D. Consistent potential concerns (present in BOTH classes — not parity gaps)

These behaviours are mirrored correctly in both classes but surfaced during the comparison
and may warrant separate consideration.

### PAR-035 — `man_relinquish_conn`: unknown connection is neither returned nor closed
- **Sync:** `sync_conn_pool.py:480-483` · **Async:** `async_conn_pool.py:481-484`
- If a connection not present in `_loaned_connections` is relinquished (e.g. a double
  relinquish, or a standalone connection passed by mistake) **and** the pool is not full
  and `min_connections >= 1`, the method logs warning 21404/11404 and returns — the
  connection is neither put back nor closed. It is leaked.
- **Potential issue?** Likely (misuse-dependent). For Mark's determination.
- **Mark Comment:** Needs to be resolved, create new BUG-017.

### PAR-036 — `_ensure_alive_conn` ping has no timeout in either class
- **Sync:** `sync_conn_pool.py:539` · **Async:** `async_conn_pool.py:545`
- Unlike `_ping_check` (async), the acquire-path ping is unbounded in **both** classes.
  A hung ping stalls `man_acquire_conn` indefinitely (sync: the calling thread; async: the
  awaiting task — the event loop itself remains responsive).
- **Potential issue?** Likely — `ping_timeout` is not applied on the acquire path in
  either class. For Mark's determination.
- **Mark Comment:** Needs to be resolved, create new BUG-010, as per PAR-014.

### PAR-037 — No constructor parameter validation
- Neither `__init__` validates relationships or ranges (e.g.
  `min_connections <= max_connections`, non-negative values). A `Queue(maxsize=0)` or a
  negative value would misbehave or raise obscurely.
- **Potential issue?** Design note — documented behaviour covers `ping_interval`
  ("0 (or non-int) disables keepalive", §11), but other invalid combinations are unhandled.
- **Mark Comment:** Needs to be resolved, create new BUG-018.

### PAR-038 — Sync class docstring omits the factory's `http_rspns_code` parameter
- **Sync:** docstring line 13 shows `def _connection_factory(self) -> conn`, but the actual
  signature is `def _connection_factory(self, http_rspns_code=None)` (line 95).
- **Async:** docstring matches its signature.
- **Potential issue?** No — documentation hygiene (in-class, not parity).
- **Mark Comment:** Signature added, update documentation.

### PAR-039 — Supplementary / waited connections are not ping-validated on acquire
- **Sync:** `sync_conn_pool.py:417-437` · **Async:** `async_conn_pool.py:421-441`
- `_ensure_alive_conn` (age + ping check) runs only on the `get_nowait()` success path.
  Connections created as supplementary (queue empty, under max) or obtained via the timed
  `get()` wait are handed to the caller without any liveness check.
- **Potential issue?** Design note — a dead connection can be loaned if the pool was
  drained while connections were dying. For Mark's determination.
- **Mark Comment:** Needs to be resolved, create new BUG-019.
---

## Cross-reference with DEBUG_LOG.md

| Parity item | Debug log entry |
|---|---|
| PAR-006 | BUG-008 (OPEN) |
| PAR-012 | BUG-007 (OPEN) |
| PAR-013 | BUG-009 (OPEN) |

Items **PAR-014, PAR-015, PAR-027, PAR-035, PAR-036, PAR-039** are **not yet** in the
debug log; they are candidates for logging if Mark confirms them as latent issues.

## Areas not covered by this comparison

- Integration-test behaviour and the Quart test server (not exercised).
- `ConnectionPoolError` / `AppError` interaction (single shared class — nothing to compare).
- Package-level exports (`__init__.py` files) — identical re-exports, no differences.
