"""Quart test server application (spec: tests/server/docs/test_server_spec.md).

Surfaces:
  * WebSocket endpoint ``/ws`` — the service the connection pool talks to.
  * Control plane ``/control/*`` — HTTP API for tests to inject failures
    and inspect server state.
"""

import asyncio
import json
import logging

from quart import Quart
from quart import jsonify
from quart import request
from quart import websocket

from .auth import extract_token
from .auth import validate_token
from .state import VALID_PING_MODES
from .state import ServerState

logger = logging.getLogger("mab73_connection_pool.test_server")


def create_app(tokens=None):
    """App factory: each call returns a fresh, isolated Quart app (spec 3.1)."""
    app = Quart(__name__)
    state = ServerState(tokens=tokens)
    app.server_state = state

    # ------------------------------------------------------------------ /ws

    @app.websocket("/ws")
    async def ws_endpoint():
        # NOTE: inside a websocket handler the ``request`` global is not
        # available; ``websocket`` is the global to use and shares request
        # attributes such as ``headers`` and ``args`` (Quart websockets
        # how-to guide).
        token = extract_token(websocket)
        username = validate_token(state, token) if state.accept else None
        if username is None:
            # Documented rejection pattern: return from the websocket
            # function as you would from a route function.
            state.record("auth_failure")
            logger.warning("Auth failure (token=%r)", token)
            return "Unauthorized", 401

        state.record("auth_success")
        await websocket.accept()
        # Capture the bound close method now, while the ``websocket`` proxy
        # resolves in this handler's context, so /control/kill can close the
        # connection from a different request context.
        close_callback = websocket.close
        state.register_connection(close_callback)
        logger.info("Connection accepted (user=%s)", username)
        await websocket.send_json({"type": "welcome", "user": username})

        try:
            while True:
                message = await websocket.receive()
                keep_open = await _handle_message(state, message)
                if not keep_open:
                    break
        except asyncio.CancelledError:
            # Documented: a CancelledError is raised when the client
            # disconnects; it must be re-raised.
            raise
        except Exception:
            # Protocol errors or server-initiated closure.
            pass
        finally:
            state.unregister_connection(close_callback)
            logger.info("Connection closed (user=%s)", username)
        return None

    async def _handle_message(state, message):
        """Handle one received message.

        Returns False when the server has closed the connection itself
        (ping_mode "close"), so the receive loop can stop.
        """
        payload = None
        if not isinstance(message, bytes):
            try:
                payload = json.loads(message)
            except (json.JSONDecodeError, TypeError, ValueError):
                payload = None
        if not isinstance(payload, dict) or payload.get("type") != "ping":
            await websocket.send_json({"type": "error", "error": "bad_message"})
            return True

        state.record("pings_received")
        ping_id = payload.get("id")
        mode = state.ping_mode
        if mode == "normal":
            await websocket.send_json(
                {"type": "pong", "id": ping_id, "status": "ok"}
            )
            state.record("pongs_sent")
        elif mode == "error_status":
            await websocket.send_json(
                {
                    "type": "pong",
                    "id": ping_id,
                    "status": "error",
                    "http_rspns_code": 503,
                }
            )
            state.record("pongs_sent")
        elif mode == "silent":
            logger.debug("Ping suppressed (silent mode)")
        elif mode == "close":
            logger.info("Closing connection on ping (close mode)")
            await websocket.close(1008, "ping_failure")
            return False
        elif mode == "malformed":
            await websocket.send("this-is-not-json{{{")
        return True

    # ---------------------------------------------------------- control plane

    @app.post("/control/tokens")
    async def control_tokens():
        body = await request.get_json(silent=True) or {}
        tokens = state.update_tokens(
            add=body.get("add"), remove=body.get("remove")
        )
        return jsonify({"tokens": tokens})

    @app.post("/control/ping_mode")
    async def control_ping_mode():
        body = await request.get_json(silent=True) or {}
        mode = body.get("mode")
        if mode not in VALID_PING_MODES:
            return (
                jsonify(
                    {"error": f"invalid mode; expected one of {list(VALID_PING_MODES)}"}
                ),
                400,
            )
        state.ping_mode = mode
        logger.info("Ping mode set to %s", mode)
        return jsonify({"mode": mode})

    @app.post("/control/accept")
    async def control_accept():
        body = await request.get_json(silent=True) or {}
        state.accept = bool(body.get("accept", True))
        logger.info("Handshake acceptance set to %s", state.accept)
        return jsonify({"accept": state.accept})

    @app.post("/control/kill")
    async def control_kill():
        body = await request.get_json(silent=True) or {}
        code = int(body.get("code", 1012))
        reason = str(body.get("reason", "service_restart"))
        killed = 0
        for close_callback in state.live_connections():
            try:
                await close_callback(code, reason)
                killed += 1
            except Exception:
                logger.exception("Failed to kill a live connection")
        state.record("connections_killed", killed)
        logger.info("Killed %d connection(s)", killed)
        return jsonify({"killed": killed})

    @app.get("/control/stats")
    async def control_stats():
        return jsonify(state.stats())

    @app.post("/control/reset")
    async def control_reset():
        state.reset()
        logger.info("Server state reset")
        return jsonify({"reset": True})

    return app