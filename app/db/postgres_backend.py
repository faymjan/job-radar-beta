"""Psycopg 3 connection-pool backend.

Imports are deferred so SQLite installations do not need PostgreSQL packages.
"""

import threading


class PostgreSQLDependencyError(RuntimeError):
    pass


_pool = None
_pool_signature = None
_pool_lock = threading.Lock()


def _imports():
    try:
        import psycopg
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool
    except ImportError as exc:
        raise PostgreSQLDependencyError(
            "PostgreSQL backend requires psycopg 3 and psycopg_pool; "
            "install app/requirements.txt") from exc
    return psycopg, dict_row, ConnectionPool


def get_pool(config):
    global _pool, _pool_signature
    signature = (
        config.database_url,
        config.pool_min_size,
        config.pool_max_size,
        config.connect_timeout,
        config.statement_timeout_ms,
    )
    with _pool_lock:
        if _pool is not None and _pool_signature != signature:
            _pool.close()
            _pool = None
        if _pool is None:
            _, dict_row, ConnectionPool = _imports()
            kwargs = {
                "connect_timeout": config.connect_timeout,
                "application_name": "jobradar",
                "row_factory": dict_row,
            }
            if config.statement_timeout_ms:
                kwargs["options"] = (
                    f"-c statement_timeout={config.statement_timeout_ms}")
            _pool = ConnectionPool(
                conninfo=config.database_url,
                min_size=config.pool_min_size,
                max_size=config.pool_max_size,
                timeout=config.connect_timeout,
                kwargs=kwargs,
                open=True,
            )
            _pool_signature = signature
        return _pool


def checkout(config):
    return get_pool(config).getconn(timeout=config.connect_timeout)


def checkin(config, connection):
    # A read starts a PostgreSQL transaction. Never return an open transaction
    # to the pool; callers that intend to persist must have committed first.
    try:
        connection.rollback()
    except Exception:
        pass
    get_pool(config).putconn(connection)


def close_pool():
    global _pool, _pool_signature
    with _pool_lock:
        if _pool is not None:
            _pool.close()
        _pool = None
        _pool_signature = None


def health_check(config):
    connection = checkout(config)
    try:
        return connection.execute("SELECT 1 AS ok").fetchone()["ok"] == 1
    finally:
        checkin(config, connection)
