"""Integration tests for ConnectionPoolSyncClass against the Quart test server.

These exercise the full stack: real WebSocket connections, real ping/pong,
real server-side kills and failure injection via the control plane. Each test
gets a fresh, isolated server via the ``server`` fixture.
"""

import time

import pytest

from mab73_connection_pool.classes.conn_pool_error import ConnectionPoolError

from tests.integration.pool_test_support import SyncWebSocketPool, wait_for_stats


def test_sync_pool_starts_and_connects(server):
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


def test_sync_pool_replaces_killed_connection(server):
    pool = SyncWebSocketPool(
        server_url=server.ws_url,
        min_connections=2,
        max_connections=3,
        ping_interval=0,
    )
    with pool:
        assert server.stats()["connections_total"] >= 2
        with pool.acquire_conn() as conn:
            assert conn.ping()["status"] == "ok"

        status, body = server.control("POST", "/control/kill")
        assert status == 200
        assert body["killed"] >= 1
        assert wait_for_stats(server, lambda s: s["connections_open"] == 0)

        total_before = server.stats()["connections_total"]

        # The pooled connections were killed server-side; acquire must detect
        # the dead connection, replace it via the factory and validate the
        # replacement before handing it back.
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


def test_sync_pool_keepalive_sends_pings(server):
    # ping_interval > 0 activates the keepalive thread, which pings idle
    # pooled connections; the server counts each ping received.
    pool = SyncWebSocketPool(
        server_url=server.ws_url,
        min_connections=2,
        max_connections=3,
        ping_interval=1,
    )
    with pool:
        assert pool._keepalive_thread is not None
        assert pool._keepalive_thread.is_alive()

        deadline = time.time() + 5
        while time.time() < deadline:
            if server.stats()["pings_received"] >= 1:
                break
            time.sleep(0.1)

        assert server.stats()["pings_received"] >= 1
        assert pool._keepalive_thread.is_alive()


def test_sync_pool_auth_failure_start_fails(server):
    # An unknown token is rejected at the handshake (401); pool start must
    # surface ConnectionPoolError 20702.
    pool = SyncWebSocketPool(
        server_url=server.ws_url,
        token="wrong-token",
        min_connections=1,
        ping_interval=0,
    )
    with pytest.raises(ConnectionPoolError) as exc_info:
        pool.start()
    assert exc_info.value.error_code == 20702


def test_sync_pool_accept_outage_start_fails(server):
    # With handshake acceptance disabled, every new connection is rejected
    # (401) regardless of credentials.
    server.control("POST", "/control/accept", {"accept": False})
    pool = SyncWebSocketPool(
        server_url=server.ws_url,
        min_connections=1,
        ping_interval=0,
    )
    with pytest.raises(ConnectionPoolError) as exc_info:
        pool.start()
    assert exc_info.value.error_code == 20702


def test_sync_pool_close_returns_connections_to_zero(server):
    pool = SyncWebSocketPool(
        server_url=server.ws_url,
        min_connections=2,
        max_connections=3,
        ping_interval=0,
    )
    with pool:
        assert server.stats()["connections_open"] >= 2

    # After context exit the pool has closed every connection.
    assert wait_for_stats(server, lambda s: s["connections_open"] == 0)