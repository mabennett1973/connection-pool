"""Reusable WebSocket connection and pool classes for integration tests.

Wires the pool customisation points (``_connection_factory``,
``_connection_close``, ``_perform_ping``) to the Quart test server so
integration tests can exercise the pools against a realistic WebSocket
service.
"""

import asyncio
import json
import time

import websockets.asyncio.client as aio_client
from websockets.sync.client import connect as sync_connect

from mab73_connection_pool.classes.async_conn_pool import ConnectionPoolAsyncClass
from mab73_connection_pool.classes.sync_conn_pool import ConnectionPoolSyncClass

DEFAULT_TOKEN = "valid-token-1"


def wait_for_stats(server, predicate, timeout=2.0):
    """Poll /control/stats until predicate holds; returns True/False."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate(server.stats()):
            return True
        time.sleep(0.05)
    return False


async def wait_for_stats_async(server, predicate, timeout=2.0):
    """Async variant of wait_for_stats.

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


class WebSocketConnection:
    """Sync WebSocket connection for pool tests."""

    def __init__(self, url, token=DEFAULT_TOKEN, ping_timeout=5):
        # legacy=True is the documented warning-free way to connect directly
        # (outside a `with` block); the pool owns the connection lifecycle
        # and is responsible for closing it.
        self._ws = sync_connect(f"{url}?token={token}", legacy=True)
        self._ping_timeout = ping_timeout
        welcome = json.loads(self._ws.recv(timeout=5))
        if welcome.get("type") != "welcome":
            raise ConnectionError(f"Unexpected handshake message: {welcome}")

    def ping(self):
        self._ws.send(json.dumps({"type": "ping"}))
        return json.loads(self._ws.recv(timeout=self._ping_timeout))

    def close(self):
        # The sync client's close() takes no timeout argument; it performs
        # the closing handshake bounded by the connection's close_timeout.
        try:
            self._ws.close()
        except Exception:
            pass


class SyncWebSocketPool(ConnectionPoolSyncClass):
    """Sync pool subclass wired to the test server.

    ``recv_timeout`` bounds the connection's ping/pong wait (kept separate
    from the pool's own ``ping_timeout`` attribute).
    """

    def __init__(self, server_url, token=DEFAULT_TOKEN, recv_timeout=5, **kwargs):
        self._token = token
        self._recv_timeout = recv_timeout
        super().__init__(server_url=server_url, **kwargs)

    def _connection_factory(self, http_rspns_code=None):
        return WebSocketConnection(
            self._server_url, self._token, self._recv_timeout
        )

    def _connection_close(self, conn):
        conn.close()

    def _perform_ping(self, conn):
        return conn.ping()


class AsyncWebSocketConnection:
    """Async WebSocket connection for pool tests."""

    def __init__(self, ws, recv_timeout=5):
        self._ws = ws
        self._recv_timeout = recv_timeout

    @classmethod
    async def create(cls, url, token=DEFAULT_TOKEN, recv_timeout=5):
        # `await connect(...)` is the documented direct form for the async
        # client; no legacy flag is needed.
        ws = await aio_client.connect(f"{url}?token={token}")
        welcome = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
        if welcome.get("type") != "welcome":
            await ws.close()
            raise ConnectionError(f"Unexpected handshake message: {welcome}")
        return cls(ws, recv_timeout)

    async def ping(self):
        await self._ws.send(json.dumps({"type": "ping"}))
        return json.loads(await asyncio.wait_for(self._ws.recv(), timeout=self._recv_timeout))

    async def close(self):
        await self._ws.close()


class AsyncWebSocketPool(ConnectionPoolAsyncClass):
    """Async pool subclass wired to the test server."""

    def __init__(self, server_url, token=DEFAULT_TOKEN, recv_timeout=5, **kwargs):
        self._token = token
        self._recv_timeout = recv_timeout
        super().__init__(server_url=server_url, **kwargs)

    async def _connection_factory(self, http_rspns_code=None):
        return await AsyncWebSocketConnection.create(
            self._server_url, self._token, self._recv_timeout
        )

    async def _connection_close(self, conn):
        await conn.close()

    async def _perform_ping(self, conn):
        return await conn.ping()