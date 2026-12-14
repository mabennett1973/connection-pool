"""Credential validation for the test server (spec section 4.2/4.3)."""

from .state import ServerState


def extract_token(websocket):
    """Extract a bearer token from the query parameter or Authorization header.

    Supported styles (both must work so tests can exercise them):
      1. ``ws://host:port/ws?token=<token>``
      2. ``Authorization: Bearer <token>``

    Note: inside a Quart websocket handler the ``request`` global is not
    available; the ``websocket`` global is used instead and shares request
    attributes such as ``headers`` and ``args`` (Quart websockets how-to
    guide; BaseRequestWebsocket bases Request per the quart.wrappers.base
    API reference).
    """
    token = websocket.args.get("token")
    if token:
        return token
    header = websocket.headers.get("Authorization", "")
    if header.startswith("Bearer "):
        candidate = header[len("Bearer "):].strip()
        if candidate:
            return candidate
    return None


def validate_token(state: ServerState, token):
    """Return the username for a valid token, or None if invalid/missing."""
    if not token:
        return None
    return state.tokens.get(token)