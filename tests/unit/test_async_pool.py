"""Unit tests for ConnectionPoolAsyncClass.

These exercise the asynchronous pool's logic in isolation using fake
connections (tests/unit/fake_connections.py): no network, no test server.
Each test runs its pool inside a single asyncio.run() so the pool's
asyncio.Queue/Lock bind to that loop. Internal methods (_ping_check,
_ensure_alive_conn) are called directly with crafted inputs.
"""

import asyncio
import time
from unittest import mock

import pytest

from mab73_connection_pool.classes.conn_pool_error import ConnectionPoolError

from tests.unit.fake_connections import AsyncFakeConnection, RecordingAsyncPool


# ------------------------------------------------------- init / lifecycle


def test_init_defaults():
    pool = RecordingAsyncPool()
    assert pool._closed_pool is True
    assert pool._connection_pool.empty()
    assert pool._min_connections == 3
    assert pool._max_connections == 6


def test_init_kwargs_exposed_as_attributes():
    pool = RecordingAsyncPool(server_url="ws://example/ws", custom="x")
    assert pool._server_url == "ws://example/ws"
    assert pool._custom == "x"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_connections": 0},
        {"max_connections": -1},
        {"min_connections": -1},
        {"min_connections": 5, "max_connections": 3},
        {"ping_timeout": -1},
        {"close_timeout": -1},
        {"max_waiting_time": -1},
        {"standby_time": -1},
        {"max_lifetime": -1},
    ],
)
def test_init_invalid_parameters_raise_value_error(kwargs):
    with pytest.raises(ValueError):
        RecordingAsyncPool(**kwargs)


def test_init_none_standby_and_max_lifetime_allowed():
    # None disables standby / max-lifetime checks and must not raise.
    pool = RecordingAsyncPool(standby_time=None, max_lifetime=None)
    assert pool._standby_time is None
    assert pool._max_lifetime is None


def test_init_zero_standby_and_max_lifetime_allowed():
    # 0 disables standby / max-lifetime checks and must not raise.
    pool = RecordingAsyncPool(standby_time=0, max_lifetime=0)
    assert pool._standby_time == 0
    assert pool._max_lifetime == 0


def test_start_creates_min_connections():
    async def run():
        pool = RecordingAsyncPool(min_connections=2, max_connections=4, ping_interval=0)
        await pool.start()
        try:
            assert len(pool.created_connections) == 2
            assert pool._closed_pool is False
            assert pool._connection_pool.qsize() == 2
        finally:
            await pool.stop()

    asyncio.run(run())


def test_start_failure_raises_10702():
    async def run():
        pool = RecordingAsyncPool(min_connections=1, ping_interval=0)
        pool.fail_factory = True
        with pytest.raises(ConnectionPoolError) as exc_info:
            await pool.start()
        assert exc_info.value.error_code == 10702
        assert pool._closed_pool is True

    asyncio.run(run())


def test_context_manager_initialises_and_closes():
    async def run():
        pool = RecordingAsyncPool(min_connections=2, ping_interval=0)
        async with pool:
            assert pool._closed_pool is False
            assert len(pool.created_connections) == 2
        assert pool._closed_pool is True
        assert all(c.closed for c in pool.created_connections)

    asyncio.run(run())


def test_stop_closes_all_pooled_connections():
    async def run():
        pool = RecordingAsyncPool(min_connections=3, ping_interval=0)
        await pool.start()
        conns = list(pool.created_connections)
        await pool.stop()
        assert pool._closed_pool is True
        assert pool._connection_pool.empty()
        assert all(c.closed for c in conns)

    asyncio.run(run())


def test_close_pool_loan_close_timeout_is_bounded():
    # BUG-009: a loaned connection whose close hangs must be bounded by
    # close_timeout (the ``except asyncio.TimeoutError`` handler must be
    # reachable), so that ``_close_pool`` / ``stop()`` does not hang
    # indefinitely. Before the fix the loaned close was unbounded and the
    # timeout handler was dead code.
    async def run():
        pool = RecordingAsyncPool(min_connections=1, ping_interval=0, close_timeout=0.2)
        await pool.start()
        conn = await pool.man_acquire_conn()  # now tracked in _loaned_connections

        # Make this loaned connection's close hang well beyond close_timeout.
        async def hanging_close():
            await asyncio.sleep(5)
            conn.closed = True

        conn.close = hanging_close

        start = time.monotonic()
        await pool.stop()
        elapsed = time.monotonic() - start

        # stop() must return promptly (bounded by close_timeout), not hang.
        assert elapsed < 2.0
        # The hung connection was force-skipped, not closed.
        assert conn.closed is False
        assert pool._loaned_connections == {}

    asyncio.run(run())


def test_check_pool_open():
    async def run():
        pool = RecordingAsyncPool(min_connections=1, ping_interval=0)
        assert await pool.check_pool_open() is False
        await pool.start()
        try:
            assert await pool.check_pool_open() is True
        finally:
            await pool.stop()
        assert await pool.check_pool_open() is False

    asyncio.run(run())# ---------------------------------------------------- acquire / relinquish


def test_acquire_returns_pooled_connection_and_tracks_loan():
    async def run():
        pool = RecordingAsyncPool(min_connections=2, max_connections=4, ping_interval=0)
        await pool.start()
        try:
            conn = await pool.man_acquire_conn()
            assert conn in pool.created_connections
            assert id(conn) in pool._loaned_connections
            assert pool._connection_pool.qsize() == 1
        finally:
            await pool.stop()

    asyncio.run(run())


def test_relinquish_returns_connection_to_pool():
    async def run():
        pool = RecordingAsyncPool(min_connections=2, max_connections=4, ping_interval=0)
        await pool.start()
        try:
            conn = await pool.man_acquire_conn()
            await pool.man_relinquish_conn(conn)
            assert pool._connection_pool.qsize() == 2
            assert id(conn) not in pool._loaned_connections
        finally:
            await pool.stop()

    asyncio.run(run())


def test_relinquish_closes_connection_when_min_below_one():
    async def run():
        pool = RecordingAsyncPool(min_connections=0, max_connections=2, ping_interval=0)
        await pool.start()
        try:
            conn = await pool.man_acquire_conn()  # supplementary connection
            assert len(pool.created_connections) == 1
            await pool.man_relinquish_conn(conn)
            assert conn.closed is True
            assert pool._connection_pool.qsize() == 0
        finally:
            await pool.stop()

    asyncio.run(run())


def test_relinquish_unknown_connection_is_closed():
    # A connection not tracked in _loaned_connections (e.g. a double
    # relinquish or a standalone connection passed by mistake) must be
    # closed, not leaked, when the pool is not full and min_connections >= 1.
    async def run():
        pool = RecordingAsyncPool(min_connections=2, max_connections=4, ping_interval=0)
        await pool.start()
        try:
            unknown = AsyncFakeConnection(99)
            await pool.man_relinquish_conn(unknown)
            assert unknown.closed is True
            assert pool._connection_pool.qsize() == 2  # unchanged
        finally:
            await pool.stop()

    asyncio.run(run())


def test_relinquish_unknown_connection_close_error_does_not_propagate():
    # A failure while closing the unknown connection must be swallowed (logged
    # via ConnectionPoolError) and must not propagate to the caller.
    async def run():
        pool = RecordingAsyncPool(min_connections=2, max_connections=4, ping_interval=0)
        await pool.start()
        try:
            unknown = AsyncFakeConnection(99)
            with mock.patch.object(
                pool, "_connection_close",
                new=mock.AsyncMock(side_effect=RuntimeError("boom")),
            ):
                await pool.man_relinquish_conn(unknown)  # must not raise
        finally:
            await pool.stop()

    asyncio.run(run())


def test_acquire_creates_supplementary_connection_when_pool_empty():
    async def run():
        pool = RecordingAsyncPool(min_connections=1, max_connections=3, ping_interval=0)
        await pool.start()
        try:
            conn1 = await pool.man_acquire_conn()  # from the pool
            conn2 = await pool.man_acquire_conn()  # supplementary (1 < 3)
            assert len(pool.created_connections) == 2
            assert conn1 is not conn2
        finally:
            await pool.stop()

    asyncio.run(run())


def test_acquire_times_out_when_pool_exhausted():
    async def run():
        pool = RecordingAsyncPool(
            min_connections=1, max_connections=1, ping_interval=0, max_waiting_time=0.2
        )
        await pool.start()
        try:
            await pool.man_acquire_conn()  # takes the only connection
            start = time.time()
            with pytest.raises(ConnectionPoolError) as exc_info:
                await pool.man_acquire_conn()  # pool empty, at max -> wait -> timeout
            assert exc_info.value.error_code == 11304
            assert time.time() - start >= 0.15
        finally:
            await pool.stop()

    asyncio.run(run())# ------------------------------------------------------------- ping check


def test_async_ping_check_success_returns_same_connection():
    async def run():
        pool = RecordingAsyncPool(ping_interval=0)
        conn = AsyncFakeConnection(0)
        result = await pool._ping_check(conn)
        assert result is conn
        assert conn.ping_count == 1
        assert conn.closed is False

    asyncio.run(run())


def test_async_ping_check_failure_replaces_connection():
    async def run():
        pool = RecordingAsyncPool(ping_interval=0)
        old_conn = AsyncFakeConnection(0)
        old_conn.ping_raises = ConnectionError("dead")
        result = await pool._ping_check(old_conn)
        assert old_conn.closed is True
        assert result is not old_conn
        assert result in pool.created_connections
        assert result.ping_count == 1  # replacement validated
        assert result.closed is False

    asyncio.run(run())


def test_async_ping_check_falsy_response_treated_as_failure():
    async def run():
        pool = RecordingAsyncPool(ping_interval=0)
        old_conn = AsyncFakeConnection(0)
        old_conn.ping_result = None  # falsy response
        result = await pool._ping_check(old_conn)
        assert old_conn.closed is True
        assert result is not old_conn

    asyncio.run(run())


def test_async_ping_check_dict_error_code_treated_as_failure():
    async def run():
        pool = RecordingAsyncPool(ping_interval=0)
        old_conn = AsyncFakeConnection(0)
        old_conn.ping_result = {"type": "pong", "http_rspns_code": 503}
        result = await pool._ping_check(old_conn)
        assert old_conn.closed is True
        assert result is not old_conn

    asyncio.run(run())


def test_async_ping_check_replacement_ping_failure_raises():
    class FailingFactoryPool(RecordingAsyncPool):
        async def _connection_factory(self, http_rspns_code=None):
            conn = await super()._connection_factory(http_rspns_code)
            conn.ping_raises = ConnectionError("replacement dead")
            return conn

    async def run():
        pool = FailingFactoryPool(ping_interval=0)
        old_conn = AsyncFakeConnection(0)
        old_conn.ping_raises = ConnectionError("dead")
        with pytest.raises(ConnectionError) as exc_info:
            await pool._ping_check(old_conn)
        # The old connection is closed and a replacement is attempted...
        assert old_conn.closed is True
        assert len(pool.created_connections) == 1
        replacement = pool.created_connections[0]
        # ...and its ping is actually performed (proves the replacement path ran,
        # not an unrelated AttributeError).
        assert replacement.ping_count == 1
        # The specific "unable to replace" error is raised, not a generic one.
        assert str(exc_info.value) == (
            "Connection ping test failure, unable to replace connection"
        )
        # The failed replacement is closed, not leaked (BUG-006).
        assert replacement.closed is True

    asyncio.run(run())


# ---------------------------------------------------------- ensure alive


def test_async_ensure_alive_healthy_connection_returned_unchanged():
    async def run():
        pool = RecordingAsyncPool(ping_interval=0)
        conn = AsyncFakeConnection(0)
        conn_itm = {"conn": conn, "create_at": time.time(), "used_at": time.time()}
        result = await pool._ensure_alive_conn(conn_itm)
        assert result["conn"] is conn
        assert conn.ping_count == 1
        assert conn.closed is False

    asyncio.run(run())


def test_async_ensure_alive_replaces_connection_with_failed_ping():
    async def run():
        pool = RecordingAsyncPool(ping_interval=0)
        conn = AsyncFakeConnection(0)
        conn.ping_raises = ConnectionError("dead")
        conn_itm = {"conn": conn, "create_at": time.time(), "used_at": time.time()}
        result = await pool._ensure_alive_conn(conn_itm)
        assert conn.closed is True
        assert result["conn"] is not conn
        assert result["conn"] in pool.created_connections

    asyncio.run(run())


def test_async_ensure_alive_replaces_aged_connection():
    async def run():
        pool = RecordingAsyncPool(max_lifetime=1, ping_interval=0)
        conn = AsyncFakeConnection(0)
        conn_itm = {"conn": conn, "create_at": time.time() - 100, "used_at": time.time()}
        result = await pool._ensure_alive_conn(conn_itm)
        assert conn.closed is True
        assert result["conn"] is not conn

    asyncio.run(run())


def test_async_ensure_alive_replacement_ping_failure_raises():
    class FailingFactoryPool(RecordingAsyncPool):
        async def _connection_factory(self, http_rspns_code=None):
            conn = await super()._connection_factory(http_rspns_code)
            conn.ping_raises = ConnectionError("replacement dead")
            return conn

    async def run():
        pool = FailingFactoryPool(ping_interval=0)
        conn = AsyncFakeConnection(0)
        conn.ping_raises = ConnectionError("dead")
        conn_itm = {"conn": conn, "create_at": time.time(), "used_at": time.time()}
        with pytest.raises(ConnectionError):
            await pool._ensure_alive_conn(conn_itm)
        assert conn.closed is True

    asyncio.run(run())


def test_async_ensure_alive_hung_ping_is_bounded_by_timeout():
    # BUG-010: a hung ping on the async acquire path must be bounded by
    # ping_timeout (asyncio.wait_for) rather than blocking the awaiting task.
    async def run():
        pool = RecordingAsyncPool(ping_interval=0, ping_timeout=0.2)
        conn = AsyncFakeConnection(0)

        async def hanging_ping():
            await asyncio.sleep(2)
            return {"type": "pong", "status": "ok"}

        conn.ping = hanging_ping
        conn_itm = {"conn": conn, "create_at": time.time(), "used_at": time.time()}
        start = time.monotonic()
        result = await pool._ensure_alive_conn(conn_itm)
        elapsed = time.monotonic() - start
        # Bounded by ping_timeout (~0.2s), not the full 2s hang.
        assert elapsed < 1.0
        assert conn.closed is True
        assert result["conn"] is not conn
        assert result["conn"] in pool.created_connections

    asyncio.run(run())# ------------------------------------------------------ standalone conn


def test_async_standalone_connection_yields_and_closes():
    async def run():
        pool = RecordingAsyncPool(ping_interval=0)
        async with pool.get_standalone_connection() as conn:
            assert conn in pool.created_connections
            assert conn.closed is False
        assert conn.closed is True

    asyncio.run(run())


def test_async_standalone_connection_factory_failure_raises_11501():
    async def run():
        pool = RecordingAsyncPool(ping_interval=0)
        pool.fail_factory = True
        with pytest.raises(ConnectionPoolError) as exc_info:
            async with pool.get_standalone_connection():
                pass
        assert exc_info.value.error_code == 11501

    asyncio.run(run())


# -------------------------------------------------------------- keepalive


def test_async_keepalive_task_started_when_ping_interval_positive():
    async def run():
        pool = RecordingAsyncPool(min_connections=1, ping_interval=1)
        await pool.start()
        try:
            assert pool._keepalive_task is not None
            assert not pool._keepalive_task.done()
        finally:
            await pool.stop()
        assert pool._keepalive_task is None  # cleared on close

    asyncio.run(run())


def test_async_keepalive_task_not_started_when_ping_interval_zero():
    async def run():
        pool = RecordingAsyncPool(min_connections=1, ping_interval=0)
        await pool.start()
        try:
            assert pool._keepalive_task is None
        finally:
            await pool.stop()

    asyncio.run(run())


def test_async_keepalive_pings_idle_connections():
    async def run():
        # ping_interval must be an int > 0 for the keepalive task to start.
        pool = RecordingAsyncPool(min_connections=1, max_connections=2, ping_interval=1)
        await pool.start()
        try:
            conn = pool.created_connections[0]
            deadline = time.time() + 5
            while time.time() < deadline and conn.ping_count < 1:
                await asyncio.sleep(0.05)
            assert conn.ping_count >= 1
            assert conn.closed is False
        finally:
            await pool.stop()

    asyncio.run(run())


def test_async_keepalive_standby_closes_idle_connections():
    async def run():
        pool = RecordingAsyncPool(
            min_connections=1, max_connections=2, ping_interval=1, standby_time=0.5
        )
        await pool.start()
        try:
            conn = pool.created_connections[0]
            deadline = time.time() + 5
            while time.time() < deadline and not conn.closed:
                await asyncio.sleep(0.05)
            assert conn.closed is True
            assert pool._connection_pool.qsize() == 0
        finally:
            await pool.stop()

    asyncio.run(run())


def test_async_keepalive_midloop_cancellation_logs_stopped():
    # BUG-013: when the async keepalive is cancelled mid-loop (the
    # ``self._keepalive_task.cancelled()`` check triggers the ``return``), the
    # final "10911: Connection pool keepalive stopped." log must still be
    # emitted. Before the fix that log lived after the try/except and was
    # skipped by the mid-loop ``return``; the sync version logs it in a
    # ``finally`` block on every exit path.
    async def run():
        pool = RecordingAsyncPool(min_connections=1, ping_interval=0)

        # Put a connection in the pool so the keepalive for-loop runs.
        conn = await pool._connection_factory()
        await pool._connection_pool.put(
            {'conn': conn, 'create_at': time.time(), 'used_at': time.time()}
        )

        # Simulate a cancelled keepalive task so the mid-loop check fires.
        class _CancelledTask:
            def cancelled(self):
                return True

        pool._keepalive_task = _CancelledTask()

        # Capture log messages emitted by the pool's logger.
        captured = []

        class _RecordingLogger:
            def info(self, msg, *a, **k):
                captured.append(msg)

            def warning(self, msg, *a, **k):
                captured.append(msg)

            def error(self, msg, *a, **k):
                captured.append(msg)

            def debug(self, msg, *a, **k):
                captured.append(msg)

        pool._logger = _RecordingLogger()

        await pool._keepalive()

        # The mid-loop cancellation log was emitted...
        assert any('10903' in m for m in captured)
        # ...and the final "stopped" log was NOT skipped by the return (BUG-013).
        assert any('10911' in m for m in captured)


def test_async_keepalive_postping_cancellation_closes_conn_and_exits():
    # BUG-020: when a CancelledError is raised during the post-ping block, the
    # connection (already removed from the pool via get_nowait) must be closed
    # best-effort and the CancelledError re-raised so the outer handler logs the
    # clean cancellation and the task exits. Before the fix the inner
    # ``except asyncio.CancelledError: pass`` swallowed the cancellation, leaked
    # the connection and kept the keepalive task looping.
    async def run():
        pool = RecordingAsyncPool(min_connections=1, ping_interval=0)

        conn = await pool._connection_factory()
        # used_at in the past so the post-ping block pings the connection.
        await pool._connection_pool.put(
            {'conn': conn, 'create_at': time.time(), 'used_at': time.time() - 10}
        )

        # A task-like object whose cancelled() is always False so the mid-loop
        # check does not short-circuit before the post-ping block runs.
        class _RunningTask:
            def cancelled(self):
                return False

        pool._keepalive_task = _RunningTask()

        # Force the post-ping block's first await (_ping_check) to raise
        # CancelledError, simulating task.cancel() landing there.
        async def _raise_cancelled(*args, **kwargs):
            raise asyncio.CancelledError()

        pool._ping_check = _raise_cancelled

        captured = []

        class _RecordingLogger:
            def info(self, msg, *a, **k):
                captured.append(msg)

            def warning(self, msg, *a, **k):
                captured.append(msg)

            def error(self, msg, *a, **k):
                captured.append(msg)

            def debug(self, msg, *a, **k):
                captured.append(msg)

        pool._logger = _RecordingLogger()

        # With the fix the task exits promptly; bound the call so a regression
        # (task keeps looping) fails with a timeout instead of hanging.
        await asyncio.wait_for(pool._keepalive(), timeout=2.0)

        # The connection was closed (not leaked)...
        assert conn.closed is True
        # ...and the outer handler logged the clean cancellation + stopped.
        assert any('10910' in m for m in captured)
        assert any('10911' in m for m in captured)

    asyncio.run(run())


# ------------------------------------------------------------- BUG-019: acquire-path ping validation


def test_async_acquire_supplementary_connection_is_ping_validated():
    """BUG-019: Supplementary connections must be ping-validated before loan.

    When the pool is empty and under max, a supplementary connection is
    created. _ensure_alive_conn must ping-validate it before handing it to
    the caller. A dead supplementary connection is closed and replaced.
    """
    async def run():
        pool = RecordingAsyncPool(
            min_connections=1, max_connections=3, ping_interval=0, max_lifetime=0
        )
        await pool.start()
        try:
            # Fast path: take the pooled connection (ping OK).
            conn1 = await pool.man_acquire_conn()

            # Pool is now empty. Next acquire creates a supplementary connection.
            # side_effect: [supplementary ping FAIL, replacement ping OK]
            with mock.patch.object(
                pool, '_perform_ping',
                new=mock.AsyncMock(side_effect=[False, True])
            ):
                conn2 = await pool.man_acquire_conn()

            # The dead supplementary connection was closed and replaced.
            assert len(pool.created_connections) == 3  # initial + supplementary + replacement
            assert conn2 is pool.created_connections[2]  # caller gets the replacement
            assert pool.created_connections[1].closed is True  # supplementary was closed
        finally:
            await pool.stop()

    asyncio.run(run())


def test_async_acquire_waited_connection_is_ping_validated():
    """BUG-019: Waited connections must be ping-validated before loan.

    When the pool is empty and at max, the acquire blocks on get(timeout=...).
    A connection that was dead while sitting in the queue must be detected by
    _ensure_alive_conn and replaced before being loaned.
    """
    async def run():
        pool = RecordingAsyncPool(
            min_connections=1, max_connections=1, ping_interval=0,
            max_lifetime=0, max_waiting_time=2.0
        )
        await pool.start()
        try:
            # Take the only connection (fast path).
            conn1 = await pool.man_acquire_conn()

            # Pool is now empty and at max. Next acquire uses the waited path.
            # Schedule a task to make conn1's ping fail and relinquish it.
            async def _relinquish_dead():
                await asyncio.sleep(0.1)
                conn1.ping_result = None  # falsy → ping failure
                await pool.man_relinquish_conn(conn1)

            task = asyncio.ensure_future(_relinquish_dead())
            conn2 = await pool.man_acquire_conn()  # waited path
            await task

            # The dead connection was closed and replaced.
            assert conn2 is not conn1
            assert conn1.closed is True  # closed by _ensure_alive_conn
        finally:
            await pool.stop()

    asyncio.run(run())

    asyncio.run(run())