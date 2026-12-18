"""
mab73-connection-pool: A reusable connection pool library.

This package provides synchronous and asynchronous connection pool implementations
with automatic keepalive, lifecycle management, and context manager support.
"""

from .classes import ConnectionPoolAsyncClass, ConnectionPoolError, ConnectionPoolSyncClass

__all__ = ["ConnectionPoolAsyncClass", "ConnectionPoolError", "ConnectionPoolSyncClass"]