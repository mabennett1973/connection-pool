"""Smoke tests for the Quart WebSocket test server.

Verifies the behaviour specified in tests/server/docs/test_server_spec.md:
handshake auth (success/failure), welcome message, ping/pong protocol,
ping failure modes, control plane endpoints, and server lifecycle.
"""

import asyncio
import json
import time

import pytest
import websockets.asyncio.client as aio_client
from websockets.exceptions import ConnectionClosed
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect as sync_connect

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


# ------------------------------------------------------------- lifecycle


def test_server_starts_and_responds(server):
    status, body = server.control("GET", "/control/stats")
    assert status == 200
    assert body["connections_open"] == 0
    assert body["connections_total"] == 0


# ------------------------------------------------------- auth: success


def test_welcome_and_ping_query_param_auth(server):
    with sync_connect(f"{server.ws_url}?token=valid-token-1") as ws:
        welcome = json.loads(ws.recv(timeout=5))
        assert welcome == {"type": "welcome", "user": "user-a"}

        ws.send(json.dumps({"type": "ping", "id": "42"}))
        pong = json.loads(ws.recv(timeout=5))
        assert pong == {"type": "pong", "id": "42", "status": "ok"}

    assert _wait_for_stats(server, lambda s: s["connections_open"] == 0)
    stats = server.stats()
    assert stats["connections_total"] == 1
    assert stats["auth_success"] == 1
    assert stats["pings_received"] == 1
    assert stats["pongs_sent"] == 1


def test_auth_via_bearer_header(server):
    with sync_connect(
        server.ws_url,
        additional_headers={"Authorization": "Bearer valid-token-2"},
    ) as ws:
        welcome = json.loads(ws.recv(timeout=5))
        assert welcome["user"] == "user-b"


# -------------------------------------------------------- auth: failure


def test_auth_failure_unknown_token(server):
    # Documented: InvalidStatus is raised when a handshake response rejects
    # the WebSocket upgrade; its constructor takes the response
    # (InvalidStatus(response)), which carries the status code.
    with pytest.raises(InvalidStatus) as exc_info:
        sync_connect(f"{server.ws_url}?token=wrong-token")
    assert exc_info.value.response.status_code == 401
    assert server.stats()["auth_failure"] == 1


def test_auth_failure_missing_credentials(server):
    with pytest.raises(InvalidStatus) as exc_info:
        sync_connect(server.ws_url)
    assert exc_info.value.response.status_code == 401


def test_control_accept_outage(server):
    status, body = server.control("POST", "/control/accept", {"accept": False})
    assert status == 200
    assert body == {"accept": False}

    with pytest.raises(InvalidStatus) as exc_info:
        sync_connect(f"{server.ws_url}?token=valid-token-1")
    assert exc_info.value.response.status_code == 401

    server.control("POST", "/control/accept", {"accept": True})
    with sync_connect(f"{server.ws_url}?token=valid-token-1") as ws:
        assert json.loads(ws.recv(timeout=5))["type"] == "welcome"


def test_token_registry_management(server):
    status, body = server.control(
        "POST", "/control/tokens", {"add": {"new-token": "user-c"}}
    )
    assert status == 200
    assert body["tokens"]["new-token"] == "user-c"

    with sync_connect(f"{server.ws_url}?token=new-token") as ws:
        assert json.loads(ws.recv(timeout=5))["user"] == "user-c"

    server.control("POST", "/control/tokens", {"remove": ["new-token"]})
    with pytest.raises(InvalidStatus):
        sync_connect(f"{server.ws_url}?token=new-token")


# ---------------------------------------------------------- ping modes


def test_ping_mode_error_status(server):
    server.control("POST", "/control/ping_mode", {"mode": "error_status"})
    with sync_connect(f"{server.ws_url}?token=valid-token-1") as ws:
        ws.recv(timeout=5)  # welcome
        ws.send(json.dumps({"type": "ping"}))
        pong = json.loads(ws.recv(timeout=5))
        assert pong["status"] == "error"
        assert pong["http_rspns_code"] == 503


def test_ping_mode_silent(server):
    server.control("POST", "/control/ping_mode", {"mode": "silent"})
    with sync_connect(f"{server.ws_url}?token=valid-token-1") as ws:
        ws.recv(timeout=5)
        ws.send(json.dumps({"type": "ping"}))
        with pytest.raises(TimeoutError):
            ws.recv(timeout=0.5)


def test_ping_mode_close(server):
    server.control("POST", "/control/ping_mode", {"mode": "close"})
    with sync_connect(f"{server.ws_url}?token=valid-token-1") as ws:
        ws.recv(timeout=5)
        ws.send(json.dumps({"type": "ping"}))
        with pytest.raises(ConnectionClosed):
            ws.recv(timeout=5)


def test_ping_mode_malformed(server):
    server.control("POST", "/control/ping_mode", {"mode": "malformed"})
    with sync_connect(f"{server.ws_url}?token=valid-token-1") as ws:
        ws.recv(timeout=5)
        ws.send(json.dumps({"type": "ping"}))
        raw = ws.recv(timeout=5)
        with pytest.raises(json.JSONDecodeError):
            json.loads(raw)


def test_ping_mode_invalid_rejected(server):
    status, _ = server.control("POST", "/control/ping_mode", {"mode": "bogus"})
    assert status == 400


# ------------------------------------------------------ malformed input


def test_malformed_client_message(server):
    with sync_connect(f"{server.ws_url}?token=valid-token-1") as ws:
        ws.recv(timeout=5)
        ws.send("this is not json")
        error = json.loads(ws.recv(timeout=5))
        assert error == {"type": "error", "error": "bad_message"}

        # Connection stays open: a subsequent ping still works.
        ws.send(json.dumps({"type": "ping", "id": "x"}))
        pong = json.loads(ws.recv(timeout=5))
        assert pong["status"] == "ok"


# ------------------------------------------------------------- kill/reset


def test_kill_connections(server):
    with sync_connect(f"{server.ws_url}?token=valid-token-1") as ws:
        ws.recv(timeout=5)
        status, body = server.control(
            "POST", "/control/kill", {"code": 1012, "reason": "service_restart"}
        )
        assert status == 200
        assert body["killed"] == 1

        with pytest.raises(ConnectionClosed):
            ws.recv(timeout=5)

    assert _wait_for_stats(server, lambda s: s["connections_open"] == 0)
    assert server.stats()["connections_killed"] == 1


def test_reset_restores_defaults(server):
    server.control("POST", "/control/ping_mode", {"mode": "silent"})
    server.control("POST", "/control/accept", {"accept": False})
    status, body = server.control("POST", "/control/reset")
    assert status == 200
    assert body == {"reset": True}

    with sync_connect(f"{server.ws_url}?token=valid-token-1") as ws:
        ws.recv(timeout=5)
        ws.send(json.dumps({"type": "ping"}))
        assert json.loads(ws.recv(timeout=5))["status"] == "ok"


# ---------------------------------------------------------- async client


def test_async_client_ping(server):
    async def run():
        async with aio_client.connect(
            f"{server.ws_url}?token=valid-token-2"
        ) as ws:
            welcome = json.loads(await ws.recv())
            assert welcome["user"] == "user-b"
            await ws.send(json.dumps({"type": "ping", "id": "a1"}))
            pong = json.loads(await ws.recv())
            assert pong == {"type": "pong", "id": "a1", "status": "ok"}

    asyncio.run(run())


def test_async_client_auth_failure(server):
    async def run():
        with pytest.raises(InvalidStatus):
            async with aio_client.connect(
                f"{server.ws_url}?token=nope"
            ):
                pass

    asyncio.run(run())