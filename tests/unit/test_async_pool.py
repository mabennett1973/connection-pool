"""Unit tests for ConnectionPoolAsyncClass.

These exercise the asynchronous pool's logic in isolation using fake
connections (tests/unit/fake_connections.py): no network, no test server.
Each test runs its pool inside a single asyncio.run() so the pool's
asyncio.Queue/Lock bind to that loop. Internal methods (_ping_check,
_ensure_alive_conn) are called directly with crafted inputs.
"""

import asyncio
import time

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