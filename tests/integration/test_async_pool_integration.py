"""Integration tests for ConnectionPoolAsyncClass against the Quart test server.

These exercise the full async stack: real WebSocket connections, real
ping/pong, real server-side kills and failure injection via the control
plane. Each test gets a fresh, isolated server via the ``server`` fixture and
runs its pool inside a single asyncio.run(). Stats polling uses the async
helper so the event loop stays free to service the WebSocket client.
"""

import asyncio
import time

import pytest

from mab73_connection_pool.classes.conn_pool_error import ConnectionPoolError

from tests.integration.pool_test_support import (
    AsyncWebSocketPool,
    wait_for_stats_async,
)


def test_async_pool_starts_and_connects(server):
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

    asyncio.run(run())


def test_async_pool_replaces_killed_connection(server):
    async def run():
        pool = AsyncWebSocketPool(
            server_url=server.ws_url,
            min_connections=2,
            max_connections=3,
            ping_interval=0,
        )
        async with pool:
            assert server.stats()["connections_total"] >= 2
            async with pool.acquire_conn() as conn:
                pong = await conn.ping()
                assert pong["status"] == "ok"

            status, body = server.control("POST", "/control/kill")
            assert status == 200
            assert body["killed"] >= 1
            assert await wait_for_stats_async(
                server, lambda s: s["connections_open"] == 0
            )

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
    # ConnectionPoolError 11305 rather than hand back a dead connection.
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


def test_async_pool_keepalive_sends_pings(server):
    async def run():
        # ping_interval must be an int > 0 for the keepalive task to start.
        pool = AsyncWebSocketPool(
            server_url=server.ws_url,
            min_connections=2,
            max_connections=3,
            ping_interval=1,
        )
        async with pool:
            assert pool._keepalive_task is not None
            assert await wait_for_stats_async(
                server, lambda s: s["pings_received"] >= 1, timeout=5
            )
            assert pool._keepalive_task is not None

    asyncio.run(run())


def test_async_pool_auth_failure_start_fails(server):
    async def run():
        pool = AsyncWebSocketPool(
            server_url=server.ws_url,
            token="wrong-token",
            min_connections=1,
            ping_interval=0,
        )
        with pytest.raises(ConnectionPoolError) as exc_info:
            await pool.start()
        assert exc_info.value.error_code == 10702

    asyncio.run(run())


def test_async_pool_accept_outage_start_fails(server):
    server.control("POST", "/control/accept", {"accept": False})

    async def run():
        pool = AsyncWebSocketPool(
            server_url=server.ws_url,
            min_connections=1,
            ping_interval=0,
        )
        with pytest.raises(ConnectionPoolError) as exc_info:
            await pool.start()
        assert exc_info.value.error_code == 10702

    asyncio.run(run())


def test_async_pool_close_returns_connections_to_zero(server):
    async def run():
        pool = AsyncWebSocketPool(
            server_url=server.ws_url,
            min_connections=2,
            max_connections=3,
            ping_interval=0,
        )
        async with pool:
            assert server.stats()["connections_open"] >= 2

        # After context exit the pool has closed every connection.
        assert await wait_for_stats_async(
            server, lambda s: s["connections_open"] == 0
        )

    asyncio.run(run())