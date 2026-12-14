"""Integration tests for the connection pool kill/replacement path.

Exercises the pool's ``_ensure_alive_conn`` replacement branch against the
Quart WebSocket test server: acquire a connection, have the server kill it
via ``POST /control/kill``, then re-acquire. The pool must detect the dead
connection, replace it via ``_connection_factory``, validate the replacement
with a ping, and hand back a working connection.

Regression coverage for:
  * sync ``_ensure_alive_conn`` re-pinging the OLD (closed) connection after
    replacement — acquire after a server-side kill previously raised
    ConnectionPoolError 21305 even though a healthy replacement existed;
  * async ``_ensure_alive_conn`` never validating the replacement connection;
  * sync base ``_perform_ping`` being ``async def`` while the documented
    contract and all call sites are synchronous.
"""

import asyncio
import json
import time

import pytest
import websockets.asyncio.client as aio_client
from websockets.sync.client import connect as sync_connect

from mab73_connection_pool.classes.async_conn_pool import ConnectionPoolAsyncClass
from mab73_connection_pool.classes.conn_pool_error import ConnectionPoolError
from mab73_connection_pool.classes.sync_conn_pool import ConnectionPoolSyncClass

from tests.server.harness import start_server


@pytest.fixture()
def server():
    handle = start_server()
    yield handle
    handle.stop()


def _wait_for_stats(server, predicate, timeout=2.0):
    """Poll /control/stats until predicate holds; returns True/False."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate(server.stats()):
            return True
        time.sleep(0.05)
    return False


async def _wait_for_stats_async(server, predicate, timeout=2.0):
    """Async variant of _wait_for_stats.

    The blocking stats call runs in a worker thread so the event loop stays
    free to service the async WebSocket client — required for the server-side
    close handshake (close-frame ACK) to complete after /control/kill.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate(await asyncio.to_thread(server.stats)):
            return True
        await asyncio.sleep(0.05)
    return False


# ------------------------------------------------------------- sync pool


class WebSocketConnection:
    """Sync WebSocket connection for pool tests."""

    def __init__(self, url, token):
        # legacy=True is the documented warning-free way to connect directly
        # (outside a `with` block); the pool owns the connection lifecycle
        # and is responsible for closing it. Plain connect() used directly
        # raises a DeprecationWarning on first use.
        self._ws = sync_connect(f"{url}?token={token}", legacy=True)
        welcome = json.loads(self._ws.recv(timeout=5))
        if welcome.get("type") != "welcome":
            raise ConnectionError(f"Unexpected handshake message: {welcome}")

    def ping(self):
        self._ws.send(json.dumps({"type": "ping"}))
        return json.loads(self._ws.recv(timeout=5))

    def close(self):
        # The sync client's close() takes no timeout argument; it performs
        # the closing handshake bounded by the connection's close_timeout.
        try:
            self._ws.close()
        except Exception:
            pass


class SyncWebSocketPool(ConnectionPoolSyncClass):
    """Sync pool subclass with a synchronous ``_perform_ping`` override."""

    def _connection_factory(self, http_rspns_code=None):
        return WebSocketConnection(self._server_url, "valid-token-1")

    def _connection_close(self, conn):
        conn.close()

    def _perform_ping(self, conn):
        return conn.ping()


def test_sync_pool_replaces_killed_connection(server):
    pool = SyncWebSocketPool(
        server_url=server.ws_url,
        min_connections=2,
        max_connections=3,
        ping_interval=0,  # disable keepalive for determinism
    )
    with pool:
        assert server.stats()["connections_total"] >= 2

        with pool.acquire_conn() as conn:
            assert conn.ping()["status"] == "ok"

        status, body = server.control("POST", "/control/kill")
        assert status == 200
        assert body["killed"] >= 1
        assert _wait_for_stats(server, lambda s: s["connections_open"] == 0)

        total_before = server.stats()["connections_total"]

        # The pooled connections were killed server-side; acquire must
        # detect the dead connection, replace it and validate the
        # replacement (previously raised ConnectionPoolError 21305 because
        # the re-ping targeted the old, closed connection).
        with pool.acquire_conn() as conn:
            assert conn.ping()["status"] == "ok"

        assert server.stats()["connections_total"] > total_before


def test_sync_pool_replacement_ping_failure_raises(server):
    # ping_mode "close": the server closes the connection as soon as it
    # receives a ping, so the replacement connection's validation ping also
    # fails. The pool must close the failed replacement and surface
    # ConnectionPoolError 21305 rather than hand back a dead connection.
    server.control("POST", "/control/ping_mode", {"mode": "close"})

    pool = SyncWebSocketPool(
        server_url=server.ws_url,
        min_connections=2,
        max_connections=3,
        ping_interval=0,
    )
    with pool:
        with pytest.raises(ConnectionPoolError) as exc_info:
            pool.man_acquire_conn()
        assert exc_info.value.error_code == 21305


def test_sync_pool_keepalive_thread_survives(server):
    # ping_interval > 0 activates the keepalive thread. Previously the
    # mid-loop cancellation check referenced self._keepalive_task, which is
    # always None in the sync class (it uses a thread, not an asyncio task),
    # so the thread died with AttributeError on its first cycle and no
    # keepalive pings were ever sent.
    pool = SyncWebSocketPool(
        server_url=server.ws_url,
        min_connections=2,
        max_connections=3,
        ping_interval=1,
    )
    with pool:
        assert pool._keepalive_thread is not None
        assert pool._keepalive_thread.is_alive()

        # Wait for at least one keepalive cycle to send a ping.
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if server.stats()["pings_received"] >= 1:
                break
            time.sleep(0.1)

        assert server.stats()["pings_received"] >= 1
        assert pool._keepalive_thread.is_alive()


# ------------------------------------------------------------ async pool


class AsyncWebSocketConnection:
    """Async WebSocket connection for pool tests."""

    def __init__(self, ws):
        self._ws = ws

    @classmethod
    async def create(cls, url, token):
        # `await connect(...)` is the documented direct form for the async
        # client; no legacy flag is needed.
        ws = await aio_client.connect(f"{url}?token={token}")
        welcome = json.loads(await ws.recv())
        if welcome.get("type") != "welcome":
            await ws.close()
            raise ConnectionError(f"Unexpected handshake message: {welcome}")
        return cls(ws)

    async def ping(self):
        await self._ws.send(json.dumps({"type": "ping"}))
        return json.loads(await self._ws.recv())

    async def close(self):
        await self._ws.close()


class AsyncWebSocketPool(ConnectionPoolAsyncClass):
    async def _connection_factory(self):
        return await AsyncWebSocketConnection.create(
            self._server_url, "valid-token-1"
        )

    async def _connection_close(self, conn):
        await conn.close()

    async def _perform_ping(self, conn):
        return await conn.ping()


def test_async_pool_replaces_killed_connection(server):
    async def run():
        pool = AsyncWebSocketPool(
            server_url=server.ws_url,
            min_connections=2,
            max_connections=3,
            ping_interval=0,  # disable keepalive for determinism
        )
        async with pool:
            assert server.stats()["connections_total"] >= 2

            async with pool.acquire_conn() as conn:
                pong = await conn.ping()
                assert pong["status"] == "ok"

            status, body = server.control("POST", "/control/kill")
            assert status == 200
            assert body["killed"] >= 1
            assert await _wait_for_stats_async(server, lambda s: s["connections_open"] == 0)

            total_before = server.stats()["connections_total"]

            # The pooled connections were killed server-side; acquire must
            # detect the dead connection, replace it and validate the
            # replacement before handing it to the caller.
            async with pool.acquire_conn() as conn:
                pong = await conn.ping()
                assert pong["status"] == "ok"

            assert server.stats()["connections_total"] > total_before

    asyncio.run(run())


def test_async_pool_replacement_ping_failure_raises(server):
    # ping_mode "close": the replacement connection's validation ping also
    # fails. The pool must close the failed replacement and surface
    # ConnectionPoolError 11305 rather than hand back a dead connection
    # (previously the async replacement branch returned unvalidated).
    server.control("POST", "/control/ping_mode", {"mode": "close"})

    async def run():
        pool = AsyncWebSocketPool(
            server_url=server.ws_url,
            min_connections=2,
            max_connections=3,
            ping_interval=0,
        )
        async with pool:
            with pytest.raises(ConnectionPoolError) as exc_info:
                await pool.man_acquire_conn()
            assert exc_info.value.error_code == 11305

    asyncio.run(run())