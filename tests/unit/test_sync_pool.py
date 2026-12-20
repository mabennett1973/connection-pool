"""Unit tests for ConnectionPoolSyncClass.

These exercise the synchronous pool's logic in isolation using fake
connections (tests/unit/fake_connections.py): no network, no test server,
fully deterministic. Internal methods (_ping_check, _ensure_alive_conn) are
called directly with crafted inputs to test replacement logic without timing
races.
"""

import queue
import threading
import time
from unittest import mock

import pytest

from mab73_connection_pool.classes.conn_pool_error import ConnectionPoolError

from tests.unit.fake_connections import FakeConnection, RecordingSyncPool


# ------------------------------------------------------- init / lifecycle


def test_init_defaults():
    pool = RecordingSyncPool()
    assert pool._closed_pool is True
    assert pool._connection_pool.empty()
    assert pool._min_connections == 3
    assert pool._max_connections == 6


def test_init_kwargs_exposed_as_attributes():
    pool = RecordingSyncPool(server_url="ws://example/ws", custom="x")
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
        RecordingSyncPool(**kwargs)


def test_init_none_standby_and_max_lifetime_allowed():
    # None disables standby / max-lifetime checks and must not raise.
    pool = RecordingSyncPool(standby_time=None, max_lifetime=None)
    assert pool._standby_time is None
    assert pool._max_lifetime is None


def test_init_zero_standby_and_max_lifetime_allowed():
    # 0 disables standby / max-lifetime checks and must not raise.
    pool = RecordingSyncPool(standby_time=0, max_lifetime=0)
    assert pool._standby_time == 0
    assert pool._max_lifetime == 0


def test_start_creates_min_connections():
    pool = RecordingSyncPool(min_connections=2, max_connections=4, ping_interval=0)
    pool.start()
    try:
        assert len(pool.created_connections) == 2
        assert pool._closed_pool is False
        assert pool._connection_pool.qsize() == 2
    finally:
        pool.stop()


def test_start_failure_raises_20702():
    pool = RecordingSyncPool(min_connections=1, ping_interval=0)
    pool.fail_factory = True
    with pytest.raises(ConnectionPoolError) as exc_info:
        pool.start()
    assert exc_info.value.error_code == 20702
    assert pool._closed_pool is True


def test_context_manager_initialises_and_closes():
    pool = RecordingSyncPool(min_connections=2, ping_interval=0)
    with pool:
        assert pool._closed_pool is False
        assert len(pool.created_connections) == 2
    assert pool._closed_pool is True
    assert all(c.closed for c in pool.created_connections)


def test_stop_closes_all_pooled_connections():
    pool = RecordingSyncPool(min_connections=3, ping_interval=0)
    pool.start()
    conns = list(pool.created_connections)
    pool.stop()
    assert pool._closed_pool is True
    assert pool._connection_pool.empty()
    assert all(c.closed for c in conns)


def test_close_pool_pooled_close_timeout_is_bounded():
    # BUG-011: a pooled connection whose close hangs must be bounded by
    # close_timeout (thread-based timeout) so that _close_pool / stop() does
    # not hang indefinitely. Before the fix the pool-queue close was unbounded.
    pool = RecordingSyncPool(min_connections=1, ping_interval=0, close_timeout=0.2)
    pool.start()
    conn = pool.created_connections[0]

    def hanging_close():
        time.sleep(5)
        conn.closed = True

    conn.close = hanging_close

    start = time.monotonic()
    pool.stop()
    elapsed = time.monotonic() - start

    # stop() must return promptly (bounded by close_timeout), not hang.
    assert elapsed < 2.0
    # The hung connection was force-skipped, not closed.
    assert conn.closed is False
    assert pool._connection_pool.empty()


def test_close_pool_loan_close_timeout_is_bounded():
    # BUG-011: a loaned connection whose close hangs must be bounded by
    # close_timeout (thread-based timeout) so that _close_pool / stop() does
    # not hang indefinitely. Before the fix the loaned close was unbounded.
    pool = RecordingSyncPool(min_connections=1, ping_interval=0, close_timeout=0.2)
    pool.start()
    conn = pool.man_acquire_conn()  # now tracked in _loaned_connections

    def hanging_close():
        time.sleep(5)
        conn.closed = True

    conn.close = hanging_close

    start = time.monotonic()
    pool.stop()
    elapsed = time.monotonic() - start

    # stop() must return promptly (bounded by close_timeout), not hang.
    assert elapsed < 2.0
    # The hung connection was force-skipped, not closed.
    assert conn.closed is False
    assert pool._loaned_connections == {}


def _recording_logger(captured):
    class _RecordingLogger:
        def info(self, msg, *a, **k):
            captured.append(msg)

        def warning(self, msg, *a, **k):
            captured.append(msg)

        def error(self, msg, *a, **k):
            captured.append(msg)

        def debug(self, msg, *a, **k):
            captured.append(msg)

    return _RecordingLogger()


def test_close_pool_keepalive_join_timeout_logs_warning():
    # BUG-016: when the keepalive thread is still alive after the join times
    # out, _close_pool must log a timeout warning (20811) rather than the
    # misleading "keepalive thread stopped" success message (20802).
    pool = RecordingSyncPool(min_connections=1, ping_interval=0, close_timeout=0.1)

    class _HungThread:
        def is_alive(self):
            return True

        def join(self, timeout=None):
            # Simulate a join that times out with the thread still running.
            return None

    pool._keepalive_thread = _HungThread()

    captured = []
    pool._logger = _recording_logger(captured)

    pool._close_pool()

    assert any("20811" in m for m in captured)
    assert not any("20802" in m for m in captured)


def test_close_pool_keepalive_join_success_logs_stopped():
    # BUG-016: when the keepalive thread has stopped by the time the join
    # returns, _close_pool logs the success message (20802) and no timeout
    # warning (20811).
    pool = RecordingSyncPool(min_connections=1, ping_interval=0, close_timeout=0.1)

    class _StoppingThread:
        def __init__(self):
            self._alive = True

        def is_alive(self):
            return self._alive

        def join(self, timeout=None):
            # The thread stops during the join.
            self._alive = False
            return None

    pool._keepalive_thread = _StoppingThread()

    captured = []
    pool._logger = _recording_logger(captured)

    pool._close_pool()

    assert any("20802" in m for m in captured)
    assert not any("20811" in m for m in captured)


def test_check_pool_open():
    pool = RecordingSyncPool(min_connections=1, ping_interval=0)
    assert pool.check_pool_open() is False
    pool.start()
    try:
        assert pool.check_pool_open() is True
    finally:
        pool.stop()
    assert pool.check_pool_open() is False


# ---------------------------------------------------- acquire / relinquish


def test_acquire_returns_pooled_connection_and_tracks_loan():
    pool = RecordingSyncPool(min_connections=2, max_connections=4, ping_interval=0)
    pool.start()
    try:
        conn = pool.man_acquire_conn()
        assert conn in pool.created_connections
        assert id(conn) in pool._loaned_connections
        assert pool._connection_pool.qsize() == 1
    finally:
        pool.stop()


def test_relinquish_returns_connection_to_pool():
    pool = RecordingSyncPool(min_connections=2, max_connections=4, ping_interval=0)
    pool.start()
    try:
        conn = pool.man_acquire_conn()
        pool.man_relinquish_conn(conn)
        assert pool._connection_pool.qsize() == 2
        assert id(conn) not in pool._loaned_connections
    finally:
        pool.stop()


def test_relinquish_closes_connection_when_min_below_one():
    # min_connections < 1 forces every relinquished connection to be closed
    # rather than returned to the pool.
    pool = RecordingSyncPool(min_connections=0, max_connections=2, ping_interval=0)
    pool.start()
    try:
        conn = pool.man_acquire_conn()  # supplementary connection created
        assert len(pool.created_connections) == 1
        pool.man_relinquish_conn(conn)
        assert conn.closed is True
        assert pool._connection_pool.qsize() == 0
    finally:
        pool.stop()


def test_relinquish_unknown_connection_is_closed():
    # A connection not tracked in _loaned_connections (e.g. a double
    # relinquish or a standalone connection passed by mistake) must be
    # closed, not leaked, when the pool is not full and min_connections >= 1.
    pool = RecordingSyncPool(min_connections=2, max_connections=4, ping_interval=0)
    pool.start()
    try:
        unknown = FakeConnection(99)
        pool.man_relinquish_conn(unknown)
        assert unknown.closed is True
        assert pool._connection_pool.qsize() == 2  # unchanged
    finally:
        pool.stop()


def test_relinquish_unknown_connection_close_error_does_not_propagate():
    # A failure while closing the unknown connection must be swallowed (logged
    # via ConnectionPoolError) and must not propagate to the caller.
    pool = RecordingSyncPool(min_connections=2, max_connections=4, ping_interval=0)
    pool.start()
    try:
        unknown = FakeConnection(99)
        with mock.patch.object(pool, "_connection_close", side_effect=RuntimeError("boom")):
            pool.man_relinquish_conn(unknown)  # must not raise
    finally:
        pool.stop()


def test_acquire_creates_supplementary_connection_when_pool_empty():
    pool = RecordingSyncPool(min_connections=1, max_connections=3, ping_interval=0)
    pool.start()
    try:
        conn1 = pool.man_acquire_conn()  # from the pool
        conn2 = pool.man_acquire_conn()  # supplementary (pool empty, 1 < 3)
        assert len(pool.created_connections) == 2
        assert conn1 is not conn2
    finally:
        pool.stop()


def test_acquire_times_out_when_pool_exhausted():
    pool = RecordingSyncPool(
        min_connections=1, max_connections=1, ping_interval=0, max_waiting_time=0.2
    )
    pool.start()
    try:
        pool.man_acquire_conn()  # takes the only connection
        start = time.time()
        with pytest.raises(ConnectionPoolError) as exc_info:
            pool.man_acquire_conn()  # pool empty, at max -> wait -> timeout
        assert exc_info.value.error_code == 21304
        assert time.time() - start >= 0.15  # waited ~max_waiting_time
    finally:
        pool.stop()# ------------------------------------------------------------- ping check


def test_ping_check_success_returns_same_connection():
    pool = RecordingSyncPool(ping_interval=0)
    conn = FakeConnection(0)
    result = pool._ping_check(conn)
    assert result is conn
    assert conn.ping_count == 1
    assert conn.closed is False


def test_ping_check_failure_replaces_connection():
    pool = RecordingSyncPool(ping_interval=0)
    old_conn = FakeConnection(0)
    old_conn.ping_raises = ConnectionError("dead")
    result = pool._ping_check(old_conn)
    assert old_conn.closed is True
    assert result is not old_conn
    assert result in pool.created_connections
    assert result.ping_count == 1  # replacement validated
    assert result.closed is False


def test_ping_check_falsy_response_treated_as_failure():
    pool = RecordingSyncPool(ping_interval=0)
    old_conn = FakeConnection(0)
    old_conn.ping_result = None  # falsy response
    result = pool._ping_check(old_conn)
    assert old_conn.closed is True
    assert result is not old_conn


def test_ping_check_dict_error_code_treated_as_failure():
    pool = RecordingSyncPool(ping_interval=0)
    old_conn = FakeConnection(0)
    old_conn.ping_result = {"type": "pong", "http_rspns_code": 503}
    result = pool._ping_check(old_conn)
    assert old_conn.closed is True
    assert result is not old_conn


def test_ping_check_replacement_ping_failure_raises():
    class FailingFactoryPool(RecordingSyncPool):
        def _connection_factory(self, http_rspns_code=None):
            conn = super()._connection_factory(http_rspns_code)
            conn.ping_raises = ConnectionError("replacement dead")
            return conn

    pool = FailingFactoryPool(ping_interval=0)
    old_conn = FakeConnection(0)
    old_conn.ping_raises = ConnectionError("dead")
    with pytest.raises(ConnectionError):
        pool._ping_check(old_conn)
    assert old_conn.closed is True
    # A replacement was created and its (raising) ping was attempted...
    assert len(pool.created_connections) == 1
    replacement = pool.created_connections[0]
    assert replacement.ping_count == 1
    # ...and the failed replacement is closed, not leaked (BUG-006).
    assert replacement.closed is True


def test_ping_check_hung_ping_is_bounded_by_timeout():
    # BUG-010: a hung ping in the sync pool must be bounded by ping_timeout
    # (thread-based timeout) rather than blocking the caller indefinitely.
    # The hung ping is treated as a failure and a replacement is created.
    pool = RecordingSyncPool(ping_interval=0, ping_timeout=0.2)
    old_conn = FakeConnection(0)

    def hanging_ping():
        time.sleep(2)
        return {"type": "pong", "status": "ok"}

    old_conn.ping = hanging_ping
    start = time.monotonic()
    result = pool._ping_check(old_conn)
    elapsed = time.monotonic() - start
    # Bounded by ping_timeout (~0.2s), not the full 2s hang.
    assert elapsed < 1.0
    assert old_conn.closed is True
    assert result is not old_conn
    assert result in pool.created_connections


def test_ping_check_close_timeout_is_bounded():
    # BUG-011: a failed connection whose close hangs in _ping_check must be
    # bounded by close_timeout (thread-based timeout) rather than blocking the
    # keepalive thread indefinitely. Before the fix the close was unbounded.
    pool = RecordingSyncPool(ping_interval=0, close_timeout=0.2)
    old_conn = FakeConnection(0)
    old_conn.ping_raises = ConnectionError("dead")

    def hanging_close():
        time.sleep(5)
        old_conn.closed = True

    old_conn.close = hanging_close

    start = time.monotonic()
    result = pool._ping_check(old_conn)
    elapsed = time.monotonic() - start

    # Bounded by close_timeout (~0.2s), not the full 5s hang.
    assert elapsed < 2.0
    # A replacement was created and returned.
    assert result is not old_conn
    assert result in pool.created_connections


# ---------------------------------------------------------- ensure alive


def test_ensure_alive_healthy_connection_returned_unchanged():
    pool = RecordingSyncPool(ping_interval=0)
    conn = FakeConnection(0)
    conn_itm = {"conn": conn, "create_at": time.time(), "used_at": time.time()}
    result = pool._ensure_alive_conn(conn_itm)
    assert result["conn"] is conn
    assert conn.ping_count == 1
    assert conn.closed is False


def test_ensure_alive_replaces_connection_with_failed_ping():
    pool = RecordingSyncPool(ping_interval=0)
    conn = FakeConnection(0)
    conn.ping_raises = ConnectionError("dead")
    conn_itm = {"conn": conn, "create_at": time.time(), "used_at": time.time()}
    result = pool._ensure_alive_conn(conn_itm)
    assert conn.closed is True
    assert result["conn"] is not conn
    assert result["conn"] in pool.created_connections


def test_ensure_alive_replaces_aged_connection():
    pool = RecordingSyncPool(max_lifetime=1, ping_interval=0)
    conn = FakeConnection(0)
    # create_at far in the past -> aged (create_at < now - max_lifetime * 0.9)
    conn_itm = {"conn": conn, "create_at": time.time() - 100, "used_at": time.time()}
    result = pool._ensure_alive_conn(conn_itm)
    assert conn.closed is True
    assert result["conn"] is not conn


def test_ensure_alive_replacement_ping_failure_raises():
    class FailingFactoryPool(RecordingSyncPool):
        def _connection_factory(self, http_rspns_code=None):
            conn = super()._connection_factory(http_rspns_code)
            conn.ping_raises = ConnectionError("replacement dead")
            return conn

    pool = FailingFactoryPool(ping_interval=0)
    conn = FakeConnection(0)
    conn.ping_raises = ConnectionError("dead")
    conn_itm = {"conn": conn, "create_at": time.time(), "used_at": time.time()}
    with pytest.raises(ConnectionError):
        pool._ensure_alive_conn(conn_itm)
    assert conn.closed is True


def test_ensure_alive_hung_ping_is_bounded_by_timeout():
    # BUG-010: a hung ping on the acquire path must be bounded by ping_timeout
    # (thread-based timeout) rather than blocking the calling thread.
    pool = RecordingSyncPool(ping_interval=0, ping_timeout=0.2)
    conn = FakeConnection(0)

    def hanging_ping():
        time.sleep(2)
        return {"type": "pong", "status": "ok"}

    conn.ping = hanging_ping
    conn_itm = {"conn": conn, "create_at": time.time(), "used_at": time.time()}
    start = time.monotonic()
    result = pool._ensure_alive_conn(conn_itm)
    elapsed = time.monotonic() - start
    # Bounded by ping_timeout (~0.2s), not the full 2s hang.
    assert elapsed < 1.0
    assert conn.closed is True
    assert result["conn"] is not conn
    assert result["conn"] in pool.created_connections


# ------------------------------------------------------ standalone conn


def test_standalone_connection_yields_and_closes():
    pool = RecordingSyncPool(ping_interval=0)
    with pool.get_standalone_connection() as conn:
        assert conn in pool.created_connections
        assert conn.closed is False
    assert conn.closed is True


def test_standalone_connection_factory_failure_raises_21501():
    pool = RecordingSyncPool(ping_interval=0)
    pool.fail_factory = True
    with pytest.raises(ConnectionPoolError) as exc_info:
        with pool.get_standalone_connection():
            pass
    assert exc_info.value.error_code == 21501


# -------------------------------------------------------------- keepalive


def test_keepalive_thread_started_when_ping_interval_positive():
    pool = RecordingSyncPool(min_connections=1, ping_interval=1)
    pool.start()
    try:
        assert pool._keepalive_thread is not None
        assert pool._keepalive_thread.is_alive()
    finally:
        pool.stop()
    assert pool._keepalive_thread.is_alive() is False


def test_keepalive_thread_not_started_when_ping_interval_zero():
    pool = RecordingSyncPool(min_connections=1, ping_interval=0)
    pool.start()
    try:
        assert pool._keepalive_thread is None
    finally:
        pool.stop()


def test_keepalive_pings_idle_connections():
    # ping_interval must be an int > 0 for the keepalive thread to start.
    pool = RecordingSyncPool(min_connections=1, max_connections=2, ping_interval=1)
    pool.start()
    try:
        conn = pool.created_connections[0]
        deadline = time.time() + 5
        while time.time() < deadline and conn.ping_count < 1:
            time.sleep(0.05)
        assert conn.ping_count >= 1
        assert conn.closed is False
    finally:
        pool.stop()


def test_keepalive_standby_closes_idle_connections():
    pool = RecordingSyncPool(
        min_connections=1, max_connections=2, ping_interval=1, standby_time=0.5
    )
    pool.start()
    try:
        conn = pool.created_connections[0]
        deadline = time.time() + 5
        while time.time() < deadline and not conn.closed:
            time.sleep(0.05)
        assert conn.closed is True
        # closed for standby, not returned to the pool
        assert pool._connection_pool.qsize() == 0
    finally:
        pool.stop()


def test_keepalive_replaces_aged_connection_closes_old():
    # BUG-007: when the keepalive replaces an aged connection it must close
    # the old connection rather than abandoning it open.
    pool = RecordingSyncPool(
        min_connections=1, max_connections=2, ping_interval=1,
        max_lifetime=1, standby_time=0
    )
    pool.start()
    try:
        conn = pool.created_connections[0]
        # Age the pooled connection so the keepalive replaces it.
        conn_itm = pool._connection_pool.get_nowait()
        conn_itm['create_at'] = time.time() - 100
        pool._connection_pool.put(conn_itm)
        deadline = time.time() + 5
        while time.time() < deadline and not conn.closed:
            time.sleep(0.05)
        # The old aged connection is closed, not leaked (BUG-007).
        assert conn.closed is True
        # A replacement connection was created.
        assert len(pool.created_connections) == 2
    finally:
        pool.stop()


def test_keepalive_pool_full_closes_connection_instead_of_blocking():
    # BUG-015: when the pool is full at the moment the keepalive returns a
    # connection, the non-blocking put_nowait raises queue.Full and the
    # connection must be closed (dropped) rather than the keepalive thread
    # blocking on a blocking put while holding the thread lock.
    pool = RecordingSyncPool(min_connections=1, max_connections=1, ping_interval=1)
    # Simulate the race outcome: the queue is full when the keepalive attempts
    # to return the connection, so put_nowait raises queue.Full. Patched before
    # start so it is in place for the keepalive thread's first iteration.
    with mock.patch.object(
        pool._connection_pool, "put_nowait", side_effect=queue.Full
    ):
        pool.start()
        try:
            conn = pool.created_connections[0]
            deadline = time.time() + 5
            while time.time() < deadline and not conn.closed:
                time.sleep(0.05)
            # The connection is closed (dropped), not leaked or blocking.
            assert conn.closed is True
        finally:
            pool.stop()


def test_keepalive_uses_class_logger_not_separate_logger():
    # BUG-021: the sync _keepalive must log via self._logger (the class
    # logger) rather than a separate AppLogger(f"{__name__}_keepalive"),
    # matching the async class. Before the fix the keepalive created its own
    # logger, so self._logger captured none of the keepalive messages.
    pool = RecordingSyncPool(min_connections=1, ping_interval=0)
    captured = []
    pool._logger = _recording_logger(captured)
    # Ensure the keepalive exits immediately after the first wait.
    pool._keepalive_stop_event.set()
    pool._keepalive()
    # The keepalive start and stop messages are logged via self._logger.
    assert any("20901" in m for m in captured)
    assert any("20910" in m for m in captured)


# ------------------------------------------------------------- BUG-019: acquire-path ping validation


def test_acquire_supplementary_connection_is_ping_validated():
    """BUG-019: Supplementary connections must be ping-validated before loan.

    When the pool is empty and under max, a supplementary connection is
    created. _ensure_alive_conn must ping-validate it before handing it to
    the caller. A dead supplementary connection is closed and replaced.
    """
    pool = RecordingSyncPool(
        min_connections=1, max_connections=3, ping_interval=0, max_lifetime=0
    )
    pool.start()
    try:
        # Fast path: take the pooled connection (ping OK).
        conn1 = pool.man_acquire_conn()

        # Pool is now empty. Next acquire creates a supplementary connection.
        # side_effect: [supplementary ping FAIL, replacement ping OK]
        with mock.patch.object(
            pool, '_perform_ping_with_timeout', side_effect=[False, True]
        ):
            conn2 = pool.man_acquire_conn()

        # The dead supplementary connection was closed and replaced.
        assert len(pool.created_connections) == 3  # initial + supplementary + replacement
        assert conn2 is pool.created_connections[2]  # caller gets the replacement
        assert pool.created_connections[1].closed is True  # supplementary was closed
    finally:
        pool.stop()


def test_acquire_waited_connection_is_ping_validated():
    """BUG-019: Waited connections must be ping-validated before loan.

    When the pool is empty and at max, the acquire blocks on get(timeout=...).
    A connection that was dead while sitting in the queue must be detected by
    _ensure_alive_conn and replaced before being loaned.
    """
    pool = RecordingSyncPool(
        min_connections=1, max_connections=1, ping_interval=0,
        max_lifetime=0, max_waiting_time=2.0
    )
    pool.start()
    try:
        # Take the only connection (fast path).
        conn1 = pool.man_acquire_conn()

        # Pool is now empty and at max. Next acquire uses the waited path.
        # In a thread, make conn1's ping fail and relinquish it so the
        # waited get() succeeds, then _ensure_alive_conn must replace it.
        def _relinquish_dead():
            time.sleep(0.1)
            conn1.ping_result = None  # falsy → ping failure
            pool.man_relinquish_conn(conn1)

        t = threading.Thread(target=_relinquish_dead, daemon=True)
        t.start()
        conn2 = pool.man_acquire_conn()  # waited path
        t.join(timeout=2.0)

        # The dead connection was closed and replaced.
        assert conn2 is not conn1
        assert conn1.closed is True  # closed by _ensure_alive_conn
    finally:
        pool.stop()