import threading
import time

from contextlib import contextmanager, asynccontextmanager
from queue import Queue, Empty as QueueEmpty, Full as QueueFull
from mab73_applogger import AppLogger

from .conn_pool_error import ConnectionPoolError

class ConnectionPoolSyncClass:
    """
    The following methods are to be customised in a child class:
        def _connection_factory(self, http_rspns_code=None) -> conn #Generate a conn
        def _connection_close(self, conn) -> None #Close a conn
        def _conn_processor(self, conn) -> None #Perform setup on new conn
        def _perform_ping(self, conn) -> conn #Perform ping test on conn, return original or new
    """
    #201xx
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

        self._loaned_connections={}
        self._last_conn_used = time.time()
        self._closed_pool = True

        self._connection_pool=Queue(maxsize=max_connections)
        self._keepalive_thread: threading.Thread | None = None
        self._keepalive_stop_event = threading.Event()
        self._thread_lock = threading.Lock()

        self._logger = AppLogger(self._class_name)

        for key, value in kwargs.items():
            if not hasattr(self, key):
                setattr(self, f"_{key}", value)
        
        self._logger.info('20101: Connection pool init OK.')


    def start(self):
        self._init_pool()


    def stop(self):
        self._close_pool()


    #202xx
    def __enter__(self):
        self._init_pool()
        self._logger.info('20201: Connection pool context entered OK.')
        return self

    
    #203xx
    def __exit__(self, exc_type, exc, tb):
        try:
            self._close_pool()
            self._logger.info('20301: Connection pool context exited OK.')
        except Exception as error:
            _ = ConnectionPoolError(
                message='Connection base context closure failure.',
                error_code=20302,
                error_param={
                    'cause_error': str(error),
                    'cause_error_type': type(error).__name__,
                    'cause_error_param': getattr(error, 'error_param', {})
                },
                error_sensitive_param={
                    'cause_error_sensitive_param': getattr(error, 'error_sensitive_param', {})
                }
            )

    #204xx
    def _connection_factory(self, http_rspns_code=None):
        #Customise this method
        conn = None
        self._conn_processor(conn=conn)
        return conn

    
    #205xx
    def _connection_close(self, conn):
        #Customise this method if required
        try:
            if conn:
                conn.close()
        except Exception:
            return

    
    #206xx
    def _conn_processor(self, conn):
        #Customise this method
        pass

    
    #207xx
    def _init_pool(self):
        self._close_pool()
        try:
            for _ in range(self._min_connections):
                conn_itm = {
                    'conn': self._connection_factory(),
                    'create_at': time.time(),
                    'used_at': time.time()
                }


                self._connection_pool.put(conn_itm)
            
            self._closed_pool = False
            self._logger.info(f'20701: Connection pool started with {self._connection_pool.qsize()} connections')

            if isinstance(self._ping_interval, int) and self._ping_interval > 0:
                self._keepalive_stop_event.clear()
                self._keepalive_thread = threading.Thread(target=self._keepalive, daemon=True)
                self._keepalive_thread.start()

        except Exception as error:
            self._close_pool()

            raise ConnectionPoolError(
                message=f'Failure in establishing connection pool.',
                error_code=20702,
                error_param={
                    'cause_error': str(error),
                    'cause_error_type': type(error).__name__,
                    'cause_error_param': getattr(error, 'error_param', {})
                },
                error_sensitive_param={
                    'cause_error_sensitive_param': getattr(error, 'error_sensitive_param', {})
                }
            ) from error


    #208xx
    def _close_pool(self):
        self._logger.info("20801: Closing connection pool.")
        self._closed_pool = True

        if self._keepalive_thread and self._keepalive_thread.is_alive():
            try:
                self._keepalive_stop_event.set()
                self._keepalive_thread.join(timeout=self._close_timeout)
                if self._keepalive_thread.is_alive():
                    self._logger.warning("20811: Timeout waiting for connection pool keepalive thread to stop.")
                else:
                    self._logger.info("20802: Connection pool keepalive thread stopped.")
            except Exception as error:
                _ = ConnectionPoolError(
                    message='Failed to cancel keep alive thread for connection pool.',
                    error_code=20803,
                    error_param={
                        'cause_error': str(error),
                        'cause_error_type': type(error).__name__,
                        'cause_error_param': getattr(error, 'error_param', {})
                    },
                    error_sensitive_param={
                        'cause_error_sensitive_param': getattr(error, 'error_sensitive_param', {})
                    }
                )

        try:
            self._preclose_actions()
        except Exception as error:
            _ = ConnectionPoolError(
                message='Error executing preclose actions.',
                error_code=20804,
                error_param={
                    'cause_error': str(error),
                    'cause_error_type': type(error).__name__,
                    'cause_error_param': getattr(error, 'error_param', {})
                },
                error_sensitive_param={
                    'cause_error_sensitive_param': getattr(error, 'error_sensitive_param', {})
                }
            )

        with self._thread_lock:
            while not self._connection_pool.empty():
                conn_itm = self._connection_pool.get()
                conn = conn_itm['conn']
                try:
                    self._perform_close_with_timeout(conn)
                except TimeoutError:
                    self._logger.warning("20809: Timeout closing pool connection — force skip")
                except Exception as error:
                    _ = ConnectionPoolError(
                        message='Failed to close connection from pool.',
                        error_code=20805,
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
                self._logger.warning(f'20806: Closing loaned connection {conn_id} from {self._connection_close.__qualname__.split(".")[0]}.')
                self._loaned_connections.pop(conn_id, None)
                self._perform_close_with_timeout(conn_itm['conn'])
            except TimeoutError:
                self._logger.warning("20810: Timeout closing pool connection — force skip")
            except Exception as error:
                _ = ConnectionPoolError(
                    message='Failed to close connection from loaned connections.',
                    error_code=20807,
                    error_param={
                        'cause_error': str(error),
                        'cause_error_type': type(error).__name__,
                        'cause_error_param': getattr(error, 'error_param', {})
                    },
                    error_sensitive_param={
                        'cause_error_sensitive_param': getattr(error, 'error_sensitive_param', {})
                    }
                )

        self._logger.info("20808: Connection pool closed.")


    #209xx
    def _keepalive(self):
        #Sends periodic pings to prevent idle timeouts
        self._logger.info('20901: Connection pool keep alive loop active.')
        
        try:
            while not self._keepalive_stop_event.wait(self._ping_interval): 
                with self._thread_lock:
                    no_queued_connections = self._connection_pool.qsize()
                self._logger.info(f'20902: Starting pool keep alive for {no_queued_connections} pooled connections')

                for _ in range(no_queued_connections):
                    if self._keepalive_stop_event.is_set():
                        self._logger.info("20903: Keepalive task cancellation requested mid-loop for pooled")
                        return
                    
                    try:
                        with self._thread_lock:
                            conn_itm = self._connection_pool.get_nowait()
                            standby_time = self._standby_time
                            last_conn_used = self._last_conn_used

                        if standby_time:
                            if last_conn_used < time.time() - standby_time:
                                self._logger.info("20904: Keepalive task closing conn for standby mode.")
                                self._connection_close(conn=conn_itm.get('conn', None))
                                continue

                        if not conn_itm.get('conn', None):
                            self._logger.warning("20905: Keepalive task replacing null conn.")
                            conn_itm = {
                                'conn': self._connection_factory(),
                                'create_at': time.time(),
                                'used_at': time.time()
                            }

                        if self._max_lifetime:
                            if conn_itm.get('create_at', time.time()) < time.time() - self._max_lifetime:
                                self._logger.info("20906: Keepalive task replacing aged conn.")
                                self._connection_close(conn=conn_itm.get('conn', None))
                                conn = self._connection_factory()
                                conn_itm = {
                                    'conn': conn,
                                    'create_at': time.time(),
                                    'used_at': time.time()
                                }

                    except QueueEmpty:
                        break

                    except Exception as error:
                        _ = ConnectionPoolError(
                            message='Error in connection pool ping processing.',
                            error_code=20907,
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
                            conn_itm['conn'] = self._ping_check(conn_itm['conn'])
                            conn_itm['used_at'] = time.time()
                        if conn_itm['conn']:
                            if self._connection_pool.full() or self._min_connections < 1:
                                self._logger.warning('20908: Connection pool is full, conn dropped')
                                self._connection_close(conn=conn_itm['conn'])
                            else:
                                pool_full = False
                                with self._thread_lock:
                                    try:
                                        self._connection_pool.put_nowait(conn_itm)
                                    except QueueFull:
                                        pool_full = True
                                if pool_full:
                                    self._logger.warning('20908: Connection pool is full, conn dropped')
                                    self._connection_close(conn=conn_itm['conn'])
                    except Exception as error:
                        _ = ConnectionPoolError(
                            message='Error in connection pool post ping clean up.',
                            error_code=20909,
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
            self._logger.info("20910: Connection pool keepalive stopped.")

    
    #210xx
    def _perform_ping(self, conn):
        #Customise this method for bespoke ping
        return conn.ping()
    

    #219xx
    def _perform_ping_with_timeout(self, conn):
        #Run a ping bounded by self._ping_timeout using a helper thread.
        #The blocking model has no asyncio.wait_for equivalent, so the ping is
        #executed in a daemon thread that is joined with a timeout. A hung ping
        #cannot be killed, so the helper thread lingers if it times out (accepted
        #limitation of the blocking model); the caller is unblocked and the
        #timeout is surfaced as a TimeoutError so the ping is treated as failed.
        result = {}

        def _run():
            try:
                result['value'] = self._perform_ping(conn)
            except Exception as error:
                result['error'] = error

        thread = threading.Thread(target=_run, daemon=True)
        thread.start()
        thread.join(timeout=self._ping_timeout)
        if thread.is_alive():
            raise TimeoutError(f'Ping to connection timed out after {self._ping_timeout} seconds')
        if 'error' in result:
            raise result['error']
        return result.get('value')

    
    #220xx
    def _perform_close_with_timeout(self, conn):
        #Run a connection close bounded by self._close_timeout using a helper thread.
        #The blocking model has no asyncio.wait_for equivalent, so the close is
        #executed in a daemon thread that is joined with a timeout. A hung close
        #cannot be killed, so the helper thread lingers if it times out (accepted
        #limitation of the blocking model); the caller is unblocked and the
        #timeout is surfaced as a TimeoutError so the close is treated as failed.
        result = {}

        def _run():
            try:
                self._connection_close(conn=conn)
            except Exception as error:
                result['error'] = error

        thread = threading.Thread(target=_run, daemon=True)
        thread.start()
        thread.join(timeout=self._close_timeout)
        if thread.is_alive():
            raise TimeoutError(f'Closing connection timed out after {self._close_timeout} seconds')
        if 'error' in result:
            raise result['error']

    #211xx
    def _ping_check(self, conn):
        http_rspns_code = None
        try:
            ping_response = self._perform_ping_with_timeout(conn)
            if ping_response:
                if isinstance(ping_response, dict):
                    http_rspns_code = ping_response.get('http_rspns_code')
                    http_rspns_code = http_rspns_code if isinstance(http_rspns_code, int) else None
                    if http_rspns_code and http_rspns_code > 299:
                        raise ConnectionError('Connection ping failure')
                self._logger.info('21101: Ping to connection OK')
            else:
                raise ConnectionError('Connection ping failure')
        except Exception as error:
            self._logger.warning(f'21102: Ping test to connection failed: {error}')
            try:
                self._perform_close_with_timeout(conn=conn)
                self._logger.warning('21103: Failed connection pool connection has been closed.')
            except Exception as error:
                _ = ConnectionPoolError(
                    message='Failed connection closure after bad ping test.',
                    error_code=21104,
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
                    conn = self._connection_factory(http_rspns_code=http_rspns_code)
                    try:
                        ping_ok = self._perform_ping_with_timeout(conn)
                    except Exception:
                        ping_ok = False
                    if not ping_ok:
                        try:
                            self._connection_close(conn=conn)
                        except Exception:
                            pass
                        raise ConnectionAbortedError('New connection failed ping test')
                    self._logger.warning('21105: Connection replaced OK after ping failure.')
                except Exception:
                    raise ConnectionError('Connection ping test failure, unable to replace connection')
        return conn


    #212xx
    @contextmanager
    def acquire_conn(self, closing_rqst=False):
        conn = self.man_acquire_conn(closing_rqst=closing_rqst)
        try:
            yield conn
        finally:
            self.man_relinquish_conn(conn)

    
    #213xx
    def man_acquire_conn(self, closing_rqst=False):
        try:
            if self._closed_pool and not closing_rqst:
                raise ConnectionError('Connection pool is closed')
            
            self._last_conn_used = time.time()
            connection_pool_qsize = self._connection_pool.qsize()
            self._logger.info(f'21301: Connection pool, {connection_pool_qsize} connections available')
            
            try:
                conn_itm = self._connection_pool.get_nowait()                
                conn_itm['used_at'] = time.time()
                conn_itm = self._ensure_alive_conn(conn_itm=conn_itm)
            except QueueEmpty:
                if len(self._loaned_connections) + connection_pool_qsize < self._max_connections:
                    self._logger.info(f'21302: Connection acquire, creating supplementary connection.')
                    conn_itm = {
                        'conn': self._connection_factory(),
                        'create_at': time.time(),
                        'used_at': time.time()
                    }
                    conn_itm = self._ensure_alive_conn(conn_itm=conn_itm)
                else:
                    self._logger.info(f'21303: Connection acquire, awaiting connection.')
                    try:
                        conn_itm = self._connection_pool.get(timeout=self._max_waiting_time)
                    except QueueEmpty as error:
                        raise ConnectionPoolError(
                            message=f'Timeout awaiting a connection from the pool.',
                            error_code=21304,
                            error_param={
                                'cause_error': str(error),
                                'cause_error_type': type(error).__name__,
                            }
                        ) from error
                    conn_itm = self._ensure_alive_conn(conn_itm=conn_itm)
                           
        except ConnectionPoolError:
            raise
        except Exception as error:
            raise ConnectionPoolError(
                message=f'Error obtaining connection from the pool.',
                error_code=21305,
                error_param={
                    'cause_error': str(error),
                    'cause_error_type': type(error).__name__,
                    'cause_error_param': getattr(error, 'error_param', {})
                },
                error_sensitive_param={
                    'cause_error_sensitive_param': getattr(error, 'error_sensitive_param', {})
                }
            ) from error


        self._logger.info(f'21306: >>>>Connection pool, acquire a connection for {self._class_name}: {id(conn_itm["conn"])}')
        with self._thread_lock:
            self._loaned_connections.update({id(conn_itm['conn']): conn_itm})
        return conn_itm['conn']


    #214xx
    def man_relinquish_conn(self, conn):
        self._logger.info(f'21401: <<<<Connection pool, relinquish a connection for {self._class_name}.')
        try:
            with self._thread_lock:
                conn_itm = self._loaned_connections.pop(id(conn), None)

            if self._closed_pool:
                self._logger.info('21402: Connection item cannot be returned to closed pool.')
                self._connection_close(conn)
                return

            connection_pool_full = self._connection_pool.full()

            if connection_pool_full or self._min_connections < 1:
                self._logger.info('21403: Connection pool is full, closing this connection')
                self._connection_close(conn)  
            else:
                if conn_itm:
                    self._connection_pool.put(conn_itm)
                else:
                    self._logger.warning('21404: Connection item not available in loaned pool.')
                    try:
                        self._connection_close(conn)
                    except Exception as error:
                        _ = ConnectionPoolError(
                            message='Failed to close unknown connection.',
                            error_code=21406,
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
            self._logger.info(f'21405: Connection pool, {self._connection_pool.qsize()} connections available.')


    #215xx
    @contextmanager
    def get_standalone_connection(self):
        try:
            conn = self._connection_factory()
        except Exception as error:
            raise ConnectionPoolError(
                message=f'Failed to acquire standalone connection.',
                error_code=21501,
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
                    self._connection_close(conn=conn)
                except Exception as error:
                    _ = ConnectionPoolError(
                        message='Failed to close standalone connection.',
                        error_code=21502,
                        error_param={
                            'cause_error': str(error),
                            'cause_error_type': type(error).__name__,
                            'cause_error_param': getattr(error, 'error_param', {})
                        },
                        error_sensitive_param={
                            'cause_error_sensitive_param': getattr(error, 'error_sensitive_param', {})
                        }
                    )


    #216xx
    def check_pool_open(self):
        return False if self._closed_pool else True


    #217xx
    def _ensure_alive_conn(self, conn_itm):
        """Check age and ping, replace if needed."""
        expired = False

        if self._max_lifetime:
            if conn_itm.get('create_at', 0) < time.time() - self._max_lifetime * 0.9:
                expired = True
                self._logger.info("21601: Replacing aged conn.")

        try:
            if not self._perform_ping_with_timeout(conn_itm.get('conn')):
                raise ConnectionError('Connection ping failure')
        except Exception:
            expired = True
            self._logger.info("21602: Replacing conn for failed ping check.")

        if expired:
            self._connection_close(conn_itm.get('conn'))
            conn = self._connection_factory()

            try:
                if not self._perform_ping_with_timeout(conn):
                    raise ConnectionError('Connection ping failure')
            except Exception as error:
                self._logger.warning(f'21603: Replacement connection ping failed: {error}')
                self._connection_close(conn)
                raise

            return {
                'conn': conn,
                'create_at': time.time(),
                'used_at': time.time()
            }
        
        conn_itm['used_at'] = time.time()
        return conn_itm


    #218xx
    def _preclose_actions(self):
        #Customise this method
        return