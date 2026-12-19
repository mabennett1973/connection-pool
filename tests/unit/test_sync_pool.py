"""Unit tests for ConnectionPoolSyncClass.

These exercise the synchronous pool's logic in isolation using fake
connections (tests/unit/fake_connections.py): no network, no test server,
fully deterministic. Internal methods (_ping_check, _ensure_alive_conn) are
called directly with crafted inputs to test replacement logic without timing
races.
"""

import time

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
    assert all(c.closed for c in conns)# ---------------------------------------------------- acquire / relinquish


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
    assert conn.closed is True# ------------------------------------------------------ standalone conn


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