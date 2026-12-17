"""Shared fixtures for connection pool integration tests.

Starts a fresh, isolated Quart test server per test and stops it on
teardown (see tests/server/docs/TEST_README.md).
"""

import pytest

from tests.server.harness import start_server


@pytest.fixture()
def server():
    """A running test server; torn down automatically after each test."""
    handle = start_server()
    yield handle
    handle.stop()