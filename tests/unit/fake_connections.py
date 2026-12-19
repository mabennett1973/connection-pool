"""Fake connection and pool doubles for connection pool unit tests.

These test doubles let unit tests exercise the pool logic deterministically
without a network or the real test server: connection creation/closing is
recorded on the pool, and ping behaviour is fully controllable per
connection (``ping_result`` / ``ping_raises``).
"""

from mab73_connection_pool.classes.async_conn_pool import ConnectionPoolAsyncClass
from mab73_connection_pool.classes.sync_conn_pool import ConnectionPoolSyncClass


class FakeConnection:
    """A controllable synchronous fake connection."""

    def __init__(self, conn_id):
        self.conn_id = conn_id
        self.closed = False
        self.ping_count = 0
        self.ping_result = {"type": "pong", "status": "ok"}
        self.ping_raises = None

    def ping(self):
        self.ping_count += 1
        if self.ping_raises is not None:
            raise self.ping_raises
        return self.ping_result

    def close(self):
        self.closed = True

    def __repr__(self):
        return f"FakeConnection(id={self.conn_id}, closed={self.closed})"


class AsyncFakeConnection:
    """A controllable asynchronous fake connection."""

    def __init__(self, conn_id):
        self.conn_id = conn_id
        self.closed = False
        self.ping_count = 0
        self.ping_result = {"type": "pong", "status": "ok"}
        self.ping_raises = None

    async def ping(self):
        self.ping_count += 1
        if self.ping_raises is not None:
            raise self.ping_raises
        return self.ping_result

    async def close(self):
        self.closed = True

    def __repr__(self):
        return f"AsyncFakeConnection(id={self.conn_id}, closed={self.closed})"


class RecordingSyncPool(ConnectionPoolSyncClass):
    """Sync pool double that records factory/close calls.

    Set ``fail_factory`` to make ``_connection_factory`` raise, simulating a
    connection-creation outage.
    """

    def __init__(self, **kwargs):
        self.created_connections = []
        self.closed_connections = []
        self.fail_factory = False
        super().__init__(**kwargs)

    def _connection_factory(self, http_rspns_code=None):
        if self.fail_factory:
            raise ConnectionError("simulated factory failure")
        conn = FakeConnection(len(self.created_connections))
        self.created_connections.append(conn)
        return conn

    def _connection_close(self, conn):
        if conn is not None:
            self.closed_connections.append(conn)
            conn.close()


class RecordingAsyncPool(ConnectionPoolAsyncClass):
    """Async pool double that records factory/close calls."""

    def __init__(self, **kwargs):
        self.created_connections = []
        self.closed_connections = []
        self.fail_factory = False
        super().__init__(**kwargs)

    async def _connection_factory(self, http_rspns_code=None):
        if self.fail_factory:
            raise ConnectionError("simulated factory failure")
        conn = AsyncFakeConnection(len(self.created_connections))
        self.created_connections.append(conn)
        return conn

    async def _connection_close(self, conn):
        if conn is not None:
            self.closed_connections.append(conn)
            await conn.close()