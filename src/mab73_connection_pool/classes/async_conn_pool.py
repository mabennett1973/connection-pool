import asyncio
import time

from contextlib import contextmanager, asynccontextmanager
from queue import Queue, Empty as QueueEmpty
from mab73_applogger import AppLogger

from .conn_pool_error import ConnectionPoolError

class ConnectionPoolAsyncClass:
    """
    The following methods are to be customised in a child class:
        async def _connection_factory(self, http_rspns_code=None) -> conn #Generate a conn
        async def _connection_close(self, conn) -> None #Close a conn
        async def _conn_processor(self, conn) -> None #Perform setup on new conn
        async def _perform_ping(self, conn) -> conn #Perform ping test on conn, return original or new
    """

    #101xx
    def __init__(
        self,
        min_connections=3,
        max_connections=6,
        ping_interval=120,
        ping_timeout=5,
        close_timeout=5,
        standby_time=600,
        max_lifetime=300,
        max_waiting_time=500,
        **kwargs
        
   ):
        self._min_connections=min_connections
        self._max_connections=max_connections
        self._ping_interval=ping_interval
        self._ping_timeout=ping_timeout
        self._close_timeout=close_timeout
        self._standby_time=standby_time
        self._max_lifetime = max_lifetime
        self._max_waiting_time = max_waiting_time
        self._class_name = self.__class__.__name__

        # Validate constructor parameters (raise early on invalid configuration)
        if max_connections < 1:
            raise ValueError('max_connections must be >= 1')
        if min_connections < 0:
            raise ValueError('min_connections must be >= 0')
        if min_connections > max_connections:
            raise ValueError('min_connections must be <= max_connections')
        if ping_timeout < 0:
            raise ValueError('ping_timeout must be >= 0')
        if close_timeout < 0:
            raise ValueError('close_timeout must be >= 0')
        if max_waiting_time < 0:
            raise ValueError('max_waiting_time must be >= 0')
        if standby_time is not None and standby_time < 0:
            raise ValueError('standby_time must be >= 0')
        if max_lifetime is not None and max_lifetime < 0:
            raise ValueError('max_lifetime must be >= 0')

        self._keepalive_task=None
        self._connection_pool=asyncio.Queue(maxsize=max_connections)
        self._loaned_connections={}
        self._loaned_conn_lock = asyncio.Lock()
        self._last_conn_used = time.time()
        self._closed_pool = True

        self._logger = AppLogger(self._class_name)

        for key, value in kwargs.items():
            if not hasattr(self, key):
                setattr(self, f"_{key}", value)
        
        self._logger.info('10101: Connection pool init OK.')


    async def start(self):
        await self._init_pool()


    async def stop(self):
        await self._close_pool()


    #102xx
    async def __aenter__(self):
        await self._init_pool()
        self._logger.info('10201: Connection pool context entered OK.')
        return self

    
    #103xx
    async def __aexit__(self, exc_type, exc, tb):
        try:
            await self._close_pool()
            self._logger.info('10301: Connection pool context exited OK.')
        except Exception as error:
            _ = ConnectionPoolError(
                message='Connection base context closure failure.',
                error_code=10302,
                error_param={
                    'cause_error': str(error),
                    'cause_error_type': type(error).__name__,
                    'cause_error_param': getattr(error, 'error_param', {})
                },
                error_sensitive_param={
                    'cause_error_sensitive_param': getattr(error, 'error_sensitive_param', {})
                }
            )
            
  
    #104xx
    async def _connection_factory(self, http_rspns_code=None):
        #Customise this method
        conn = None
        await self._conn_processor(conn=conn)
        return conn

    
    #105xx
    async def _connection_close(self, conn):
        #Customise this method if required
        if conn:
            try:
                await conn.close()
            except Exception:
                return

    
    #106xx
    async def _conn_processor(self, conn):
        #Customise this method
        pass

    
    #107xx
    async def _init_pool(self):
        await self._close_pool()
        try:
            for _ in range(self._min_connections):
                conn_itm = {
                    'conn': await self._connection_factory(),
                    'create_at': time.time(),
                    'used_at': time.time()
                }

                await self._connection_pool.put(conn_itm)
            
            self._closed_pool = False
            self._logger.info(f'10701: Connection pool started with {self._connection_pool.qsize()} connections')

            if isinstance(self._ping_interval, int) and self._ping_interval > 0:
                self._keepalive_task = asyncio.create_task(self._keepalive())
        except Exception as error:
            await self._close_pool()

            raise ConnectionPoolError(
                message=f'Failure in establishing connection pool.',
                error_code=10702,
                error_param={
                    'cause_error': str(error),
                    'cause_error_type': type(error).__name__,
                    'cause_error_param': getattr(error, 'error_param', {})
                },
                error_sensitive_param={
                    'cause_error_sensitive_param': getattr(error, 'error_sensitive_param', {})
                }
            ) from error
        
    
    #108xx
    async def _close_pool(self):
        self._logger.info("10801: Closing connection pool.")
        self._closed_pool = True
        if self._keepalive_task:
            try:
                self._keepalive_task.cancel()
                await asyncio.wait_for(self._keepalive_task, timeout=self._close_timeout)
            except asyncio.TimeoutError:
                self._logger.warning("10802: Timeout waiting for connection pool keepalive task to stop.")
            except asyncio.CancelledError:
                self._logger.warning(f'10803: Connection pool keepalive task cancelled.')
            except Exception as error:
                _ = ConnectionPoolError(
                    message='Failed to cancel keep alive task for connection pool.',
                    error_code=10804,
                    error_param={
                        'cause_error': str(error),
                        'cause_error_type': type(error).__name__,
                        'cause_error_param': getattr(error, 'error_param', {})
                    },
                    error_sensitive_param={
                        'cause_error_sensitive_param': getattr(error, 'error_sensitive_param', {})
                    }
                )

            finally:
                self._keepalive_task = None
        
        try:
            await self._preclose_actions()
        except Exception as error:
            _ = ConnectionPoolError(
                message='Error executing preclose actions.',
                error_code=10805,
                error_param={
                    'cause_error': str(error),
                    'cause_error_type': type(error).__name__,
                    'cause_error_param': getattr(error, 'error_param', {})
                },
                error_sensitive_param={
                    'cause_error_sensitive_param': getattr(error, 'error_sensitive_param', {})
                }
            )
        
        while not self._connection_pool.empty():
            conn_itm = await self._connection_pool.get()
            conn = conn_itm['conn']
            try:
                await asyncio.wait_for(self._connection_close(conn), timeout=self._close_timeout)
            except asyncio.TimeoutError:
                self._logger.warning("10806: Timeout closing pool connection — force skip")
            except Exception as error:
                _ = ConnectionPoolError(
                    message='Failed to close connection from pool.',
                    error_code=10807,
                    error_param={
                        'cause_error': str(error),
                        'cause_error_type': type(error).__name__,
                        'cause_error_param': getattr(error, 'error_param', {})
                    },
                    error_sensitive_param={
                        'cause_error_sensitive_param': getattr(error, 'error_sensitive_param', {})
                    }
                )

        for conn_id, conn_itm in list(self._loaned_connections.items()):
            try:
                self._logger.info(f'10808: Closing loaned connection {conn_id} from {self._connection_close.__qualname__.split(".")[0]}.')
                self._loaned_connections.pop(conn_id, None)
                await asyncio.wait_for(self._connection_close(conn_itm['conn']), timeout=self._close_timeout)
            except asyncio.TimeoutError:
                self._logger.warning("10809: Timeout closing pool connection — force skip")
            except Exception as error:
                _ = ConnectionPoolError(
                    message='Failed to close connection from loaned connections.',
                    error_code=10810,
                    error_param={
                        'cause_error': str(error),
                        'cause_error_type': type(error).__name__,
                        'cause_error_param': getattr(error, 'error_param', {})
                    },
                    error_sensitive_param={
                        'cause_error_sensitive_param': getattr(error, 'error_sensitive_param', {})
                    }
                )
            
        self._logger.info("10811: Connection pool closed.")


    #109xx
    async def _keepalive(self):
        #Sends periodic pings to prevent idle timeouts
        self._logger.info('10901: Connection pool keep alive loop active.')
        try:
            while True:
                await asyncio.sleep(self._ping_interval)
                no_queued_connections = self._connection_pool.qsize()
                self._logger.info(f'10902: Starting pool keep alive for {no_queued_connections} pooled connections')

                for _ in range(no_queued_connections):
                    if self._keepalive_task.cancelled():
                        self._logger.info("10903: Keepalive task cancellation requested mid-loop for pooled")
                        return
                    
                    try:
                        conn_itm = self._connection_pool.get_nowait()

                        if self._standby_time:
                            if self._last_conn_used < time.time() - self._standby_time:
                                self._logger.info("10904: Keepalive task closing conn for standby mode.")
                                await self._connection_close(conn=conn_itm.get('conn', None))
                                continue

                        if not conn_itm.get('conn', None):
                            self._logger.warning("10905: Keepalive task replacing null conn.")
                            conn_itm = {
                                'conn': await self._connection_factory(),
                                'create_at': time.time(),
                                'used_at': time.time()
                            }

                        if self._max_lifetime:
                            if conn_itm.get('create_at', time.time()) < time.time() - self._max_lifetime:
                                self._logger.info("10906: Keepalive task replacing aged conn.")
                                await self._connection_close(conn=conn_itm.get('conn', None))
                                conn = await self._connection_factory()
                                conn_itm = {
                                    'conn': conn,
                                    'create_at': time.time(),
                                    'used_at': time.time()
                                }

                    except asyncio.QueueEmpty:
                        break

                    except Exception as error:
                        _ = ConnectionPoolError(
                            message='Error in connection pool ping processing.',
                            error_code=10907,
                            error_param={
                                'cause_error': str(error),
                                'cause_error_type': type(error).__name__,
                                'cause_error_param': getattr(error, 'error_param', {})
                            },
                            error_sensitive_param={
                                'cause_error_sensitive_param': getattr(error, 'error_sensitive_param', {})
                            }
                        )

                        continue

                    try:
                        if conn_itm.get('used_at', 0) + self._ping_interval < time.time():
                            conn_itm['conn'] = await self._ping_check(conn_itm['conn'])
                            conn_itm['used_at'] = time.time()
                        if conn_itm['conn']:
                            if self._connection_pool.full() or self._min_connections < 1:
                                self._logger.warning('10908: Connection pool is full, conn dropped')
                                await self._connection_close(conn=conn_itm['conn'])
                            else:
                                await self._connection_pool.put(conn_itm)
                    except asyncio.CancelledError:
                        # Best-effort close so the connection (already removed from the
                        # pool) is not leaked, then re-raise so the outer handler logs the
                        # clean cancellation and the task exits promptly.
                        try:
                            await asyncio.shield(self._connection_close(conn=conn_itm['conn']))
                        except (asyncio.CancelledError, Exception):
                            pass  # best-effort; if close fails or re-cancelled, proceed
                        raise
                    except Exception as error:
                        _ = ConnectionPoolError(
                            message='Error in connection pool post ping clean up.',
                            error_code=10909,
                            error_param={
                                'cause_error': str(error),
                                'cause_error_type': type(error).__name__,
                                'cause_error_param': getattr(error, 'error_param', {})
                            },
                            error_sensitive_param={
                                'cause_error_sensitive_param': getattr(error, 'error_sensitive_param', {})
                            }
                        )
 
        except asyncio.CancelledError:
            self._logger.info("10910: Connection pool keepalive task cancelled cleanly")
        finally:
            self._logger.info("10911: Connection pool keepalive stopped.")


    #110xx
    async def _perform_ping(self, conn):
        #Customise this method for bespoke ping
        return await conn.ping()

    
    #111xx
    async def _ping_check(self, conn):
        http_rspns_code = None
        try:
            ping_response = await asyncio.wait_for(self._perform_ping(conn), timeout=self._ping_timeout)
            if ping_response:
                if isinstance(ping_response, dict):
                    http_rspns_code = ping_response.get('http_rspns_code')
                    http_rspns_code = http_rspns_code if isinstance(http_rspns_code, int) else None
                    if http_rspns_code and http_rspns_code > 299:
                        raise ConnectionError('Connection ping failure')
                self._logger.info('11101: Ping to connection OK')
            else:
                raise ConnectionError('Connection ping failure')
        except Exception as error:
            self._logger.warning(f'11102: Ping test to connection failed: {error}')
            try:
                await asyncio.wait_for(self._connection_close(conn=conn), timeout=self._close_timeout)
                self._logger.warning('11103: Failed connection pool connection has been closed.')
            except Exception as error:
                _ = ConnectionPoolError(
                    message='Failed connection closure after bad ping test.',
                    error_code=11104,
                    error_param={
                        'cause_error': str(error),
                        'cause_error_type': type(error).__name__,
                        'cause_error_param': getattr(error, 'error_param', {})
                    },
                    error_sensitive_param={
                        'cause_error_sensitive_param': getattr(error, 'error_sensitive_param', {})
                    }
                )

            finally:
                try:
                    conn = await asyncio.wait_for(
                        self._connection_factory(http_rspns_code=http_rspns_code),
                        timeout=self._ping_timeout
                    )
                    try:
                        ping_ok = await asyncio.wait_for(self._perform_ping(conn), timeout=self._ping_timeout)
                    except Exception:
                        ping_ok = False
                    if not ping_ok:
                        try:
                            await asyncio.wait_for(self._connection_close(conn=conn), timeout=self._close_timeout)
                        except Exception:
                            pass
                        raise ConnectionAbortedError('New connection failed ping test')
                    self._logger.warning('11105: Connection replaced OK after ping failure.')
                except Exception:
                    raise ConnectionError('Connection ping test failure, unable to replace connection')
        return conn

    
    #112xx
    @asynccontextmanager
    async def acquire_conn(self, closing_rqst=False):
        conn = await self.man_acquire_conn(closing_rqst=closing_rqst)
        try:
            yield conn
        finally:
            await self.man_relinquish_conn(conn)

    
    #113xx
    async def man_acquire_conn(self, closing_rqst=False):
        try:
            if self._closed_pool and not closing_rqst:
                raise ConnectionError('Connection pool is closed')
            self._last_conn_used = time.time()
            self._logger.info(f'11301: Connection pool, {self._connection_pool.qsize()} connections available')
            conn_itm = self._connection_pool.get_nowait()
            conn_itm['used_at'] = time.time()
            conn_itm = await self._ensure_alive_conn(conn_itm=conn_itm)
        except asyncio.QueueEmpty:
            if len(self._loaned_connections) + self._connection_pool.qsize() < self._max_connections:
                self._logger.info(f'11302: Connection acquire, creating supplementary connection.')
                conn_itm = {
                        'conn': await self._connection_factory(),
                        'create_at': time.time(),
                        'used_at': time.time()
                    }
                conn_itm = await self._ensure_alive_conn(conn_itm=conn_itm)
            else:
                try:
                    self._logger.info(f'11303: Connection acquire, awaiting connection.')
                    conn_itm = await asyncio.wait_for(self._connection_pool.get(), timeout=self._max_waiting_time)
                except asyncio.TimeoutError as error:
                    raise ConnectionPoolError(
                        message='Timeout awaiting a connection from the pool.',
                        error_code=11304,
                        error_param={
                            'cause_error': str(error),
                            'cause_error_type': type(error).__name__,
                        }
                    ) from error
                conn_itm = await self._ensure_alive_conn(conn_itm=conn_itm)

        except ConnectionPoolError:
            raise
        except Exception as error:
            raise ConnectionPoolError(
                message='Error obtaining connection from the pool.',
                error_code=11305,
                error_param={
                    'cause_error': str(error),
                    'cause_error_type': type(error).__name__,
                    'cause_error_param': getattr(error, 'error_param', {})
                },
                error_sensitive_param={
                    'cause_error_sensitive_param': getattr(error, 'error_sensitive_param', {})
                }
            ) from error
        
        self._logger.info(f'11306: >>>>Acquire a connection for {self._class_name}: {id(conn_itm["conn"])}')
        async with self._loaned_conn_lock:
            self._loaned_connections.update({id(conn_itm['conn']): conn_itm})
        return conn_itm['conn']


    #114xx
    async def man_relinquish_conn(self, conn):
        self._logger.info(f'11401: <<<<Relinquish a connection for {self._class_name}.')
        try:
            async with self._loaned_conn_lock:
                conn_itm = self._loaned_connections.pop(id(conn), None)

            if self._closed_pool:
                self._logger.info('11402: Connection item cannot be returned to closed pool.')
                await self._connection_close(conn=conn) 
                return

            if self._connection_pool.full() or self._min_connections < 1:
                self._logger.info('11403: Connection pool is full, closing this connection')
                await self._connection_close(conn=conn)  
            else:
                if conn_itm:
                    await self._connection_pool.put(conn_itm)
                else:
                    self._logger.warning('11404: Connection item not available in loaned pool.')
                    try:
                        await self._connection_close(conn=conn)
                    except Exception as error:
                        _ = ConnectionPoolError(
                            message='Failed to close unknown connection.',
                            error_code=11406,
                            error_param={
                                'cause_error': str(error),
                                'cause_error_type': type(error).__name__,
                                'cause_error_param': getattr(error, 'error_param', {})
                            },
                            error_sensitive_param={
                                'cause_error_sensitive_param': getattr(error, 'error_sensitive_param', {})
                            }
                        )
        finally:
            self._logger.info(f'11405: Connection pool, {self._connection_pool.qsize()} connections available.')


    #115xx
    @asynccontextmanager
    async def get_standalone_connection(self):
        try:
            conn = await self._connection_factory()
        except Exception as error:
            raise ConnectionPoolError(
                message='Failed to acquire standalone connection.',
                error_code=11501,
                error_param={
                    'cause_error': str(error),
                    'cause_error_type': type(error).__name__,
                    'cause_error_param': getattr(error, 'error_param', {})
                },
                error_sensitive_param={
                    'cause_error_sensitive_param': getattr(error, 'error_sensitive_param', {})
                }
            ) from error

        try:
            yield conn                
        finally:
            if conn:
                try:
                    await self._connection_close(conn=conn)
                except Exception as error:
                    _ = ConnectionPoolError(
                        message='Failed to close standalone connection.',
                        error_code=11502,
                        error_param={
                            'cause_error': str(error),
                            'cause_error_type': type(error).__name__,
                            'cause_error_param': getattr(error, 'error_param', {})
                        },
                        error_sensitive_param={
                            'cause_error_sensitive_param': getattr(error, 'error_sensitive_param', {})
                        }
                    )
                

    #116xx
    async def check_pool_open(self):
        return False if self._closed_pool else True


    #117xx
    async def _ensure_alive_conn(self, conn_itm):
        """Check age and ping, replace if needed."""
        expired = False

        if self._max_lifetime:
            if conn_itm.get('create_at', 0) < time.time() - self._max_lifetime * 0.9:
                expired = True
                self._logger.info("11701: Replacing aged conn.")

        try:
            if not await asyncio.wait_for(self._perform_ping(conn_itm.get('conn')), timeout=self._ping_timeout):
                raise ConnectionError('Connection ping failure')
        except Exception:
            expired = True
            self._logger.info("11702: Replacing conn for failed ping check.")

        if expired:
            await self._connection_close(conn_itm.get('conn'))
            conn = await self._connection_factory()

            try:
                if not await asyncio.wait_for(self._perform_ping(conn), timeout=self._ping_timeout):
                    raise ConnectionError('Connection ping failure')
            except Exception as error:
                self._logger.warning(f'11703: Replacement connection ping failed: {error}')
                await self._connection_close(conn)
                raise

            return {
                'conn': conn,
                'create_at': time.time(),
                'used_at': time.time()
            }
        
        conn_itm['used_at'] = time.time()
        return conn_itm


    #118xx
    async def _preclose_actions(self):
        #Customise this method
        return
