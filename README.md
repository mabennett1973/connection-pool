# connection-pool

## Description

A Python connection pool library providing both synchronous and asynchronous connection pool implementations. The library uses a template method pattern where you subclass the pool classes and override customization points to create connections for your specific protocol (WebSocket, HTTP, database, etc.).

> **A note on names:** the project is `connection-pool` on GitHub. Because PyPI package names must be unique, it is published as `mab73-connection-pool` and imported as `mab73_connection_pool`. The `mab73` prefix appears only in installation commands and import statements.

## Features

- **Dual implementations**: Synchronous (`ConnectionPoolSyncClass`) and asynchronous (`ConnectionPoolAsyncClass`) connection pools
- **Subclass-based customization**: Override factory, close, processor, and ping methods to support any connection type
- **Automatic keepalive**: Background threads/tasks ping idle connections to prevent timeouts
- **Connection lifecycle management**: Automatic replacement of dead, aged, or failed connections
- **Loan tracking**: Tracks which connections are currently in use
- **Standalone connections**: Get one-off connections outside the pool
- **Context managers**: Both sync (`with`) and async (`async with`) context managers for automatic cleanup
- **Comprehensive error handling**: Custom `ConnectionPoolError` with error codes for debugging
- **Structured logging**: Integration with `mab73-applogger` for consistent logging

## Installation

### From PyPI

```bash
pip install mab73-connection-pool
```

### From Source

```bash
git clone https://github.com/mabennett1973/connection-pool.git
cd connection-pool
pip install .
```

### Development Installation

```bash
git clone https://github.com/mabennett1973/connection-pool.git
cd connection-pool
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

## Quick Start

### Import Options

The pool classes and error type are exposed at the package level, so you can import them directly:

```python
from mab73_connection_pool import (
    ConnectionPoolSyncClass,
    ConnectionPoolAsyncClass,
    ConnectionPoolError,
)
```

You can also import from the `classes` subpackage:

```python
from mab73_connection_pool.classes import (
    ConnectionPoolSyncClass,
    ConnectionPoolAsyncClass,
    ConnectionPoolError,
)
```

The individual module paths remain available as well:

```python
from mab73_connection_pool.classes.sync_conn_pool import ConnectionPoolSyncClass
from mab73_connection_pool.classes.async_conn_pool import ConnectionPoolAsyncClass
from mab73_connection_pool.classes.conn_pool_error import ConnectionPoolError
```

## Usage Examples

### Synchronous Pool

```python
from mab73_connection_pool import ConnectionPoolSyncClass

class MyPool(ConnectionPoolSyncClass):
    def _connection_factory(self, http_rspns_code=None):
        # Create and return a new connection
        return MyConnection("ws://example.com")
    
    def _connection_close(self, conn):
        # Close the connection
        conn.close()
    
    def _conn_processor(self, conn):
        # Perform setup on new connection (e.g., authentication)
        conn.authenticate("token")
    
    def _perform_ping(self, conn):
        # Ping the connection, return truthy if alive
        return conn.ping()

# Use the pool
with MyPool(min_connections=2, max_connections=5) as pool:
    with pool.acquire_conn() as conn:
        conn.send("hello")
```

### Asynchronous Pool

```python
from mab73_connection_pool import ConnectionPoolAsyncClass

class AsyncPool(ConnectionPoolAsyncClass):
    async def _connection_factory(self):
        return await MyAsyncConnection.connect("ws://example.com")
    
    async def _connection_close(self, conn):
        await conn.close()
    
    async def _conn_processor(self, conn):
        await conn.authenticate("token")
    
    async def _perform_ping(self, conn):
        return await conn.ping()

# Use the pool
async with AsyncPool(min_connections=2, max_connections=5) as pool:
    async with pool.acquire_conn() as conn:
        await conn.send("hello")
```

## Configuration

### Constructor Parameters

Both pool classes accept the following parameters:

| Parameter | Type | Default (Sync) | Default (Async) | Description |
|-----------|------|----------------|-----------------|-------------|
| `min_connections` | int | 3 | 3 | Minimum connections to create at startup |
| `max_connections` | int | 5 | 6 | Maximum connections in the pool |
| `ping_interval` | int | 300 | 120 | Seconds between keepalive pings (0 to disable) |
| `ping_timeout` | int | 5 | 5 | Seconds to wait for ping response |
| `close_timeout` | int | 5 | 5 | Seconds to wait for connection close |
| `standby_time` | int/None | None | 600 | Close idle connections after this many seconds |
| `max_lifetime` | int/None | None | 300 | Replace connections after this many seconds |
| `max_waiting_time` | int | 500 | 500 | Seconds to wait for a connection when pool is exhausted |

### Custom Keyword Arguments

Any additional keyword arguments passed to the constructor are exposed as instance attributes with a leading underscore:

```python
pool = MyPool(server_url="ws://example.com", custom_param="value")
# Access via pool._server_url and pool._custom_param
```

## Project Structure

```
connection-pool/
├── src/
│   └── mab73_connection_pool/
│       ├── __init__.py
│       └── classes/
│           ├── __init__.py
│           ├── conn_pool_error.py
│           ├── sync_conn_pool.py
│           └── async_conn_pool.py
├── tests/
│   ├── unit/
│   │   ├── test_sync_pool.py
│   │   ├── test_async_pool.py
│   │   └── fake_connections.py
│   ├── integration/
│   │   ├── test_sync_pool_integration.py
│   │   └── test_async_pool_integration.py
│   └── server/
│       └── ...
├── pyproject.toml
├── README.md
└── LICENSE
```

## Development

### Prerequisites

- Python 3.11 or higher
- pip

### Setting Up Development Environment

```bash
git clone https://github.com/mabennett1973/connection-pool.git
cd connection-pool
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

### Running Tests

```bash
# Run all tests
pytest

# Run unit tests only
pytest tests/unit

# Run integration tests only
pytest tests/integration

# Run with verbose output
pytest -v
```

### Code Quality

```bash
# Type checking
mypy src/

# Build package
python -m build
```

### Test Structure

- **Unit tests** (`tests/unit/`): 53 tests covering pool logic with fake connections
  - 26 synchronous pool tests
  - 27 asynchronous pool tests
- **Integration tests** (`tests/integration/`): 14 tests against a real Quart WebSocket test server
  - 7 synchronous pool tests
  - 7 asynchronous pool tests

### Test Coverage

The test suite covers:
- Lifecycle (init, start, stop, context managers)
- Acquire/relinquish operations
- Connection replacement logic (ping failures, aged connections)
- Keepalive behavior
- Error handling and error codes
- Standalone connections

## Best Practices

1. **Always use context managers**: Use `with pool:` or `async with pool:` to ensure proper cleanup
2. **Set appropriate timeouts**: Adjust `ping_interval`, `standby_time`, and `max_lifetime` based on your connection characteristics
3. **Handle errors**: Catch `ConnectionPoolError` for pool-specific errors
4. **Monitor connection health**: Use the logging output to track connection replacement and keepalive activity
5. **Test with real connections**: Unit tests use fake connections; integration tests validate real WebSocket behavior

## Contributing

Contributions are welcome. Please:

1. Fork the repository
2. Create a feature branch
3. Add tests for new functionality
4. Ensure all tests pass
5. Submit a pull request

## License

This project is licensed under the GNU Lesser General Public License v3.0 or later (LGPL-3.0-or-later).

See the [LICENSE](LICENSE) file for details.

## Related Packages

- [mab73-applogger](https://github.com/mabennett1973/applogger): Structured logging for Python applications
- [mab73-apperror](https://github.com/mabennett1973/apperror): Application error handling with error codes

## Acknowledgments

Thanks to the Python community for the excellent libraries and tools that make this project possible.