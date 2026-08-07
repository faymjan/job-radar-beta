"""Backend-neutral database access for JobRadar.

Business modules should obtain connections through :func:`get_connection` (or
the compatibility ``store.conn()`` entrypoint) and must not import a database
driver directly.
"""

from .config import DatabaseConfig, load_database_config, mask_database_url
from .connection import (
    begin_request_sql_metrics,
    close_pool,
    database_backend,
    get_connection,
    health_check,
    request_sql_metrics,
)
from .errors import is_integrity_error, is_retryable_error
from .rows import DatabaseRow
from .transaction import transaction

__all__ = [
    "DatabaseConfig",
    "DatabaseRow",
    "begin_request_sql_metrics",
    "close_pool",
    "database_backend",
    "get_connection",
    "health_check",
    "is_integrity_error",
    "is_retryable_error",
    "load_database_config",
    "mask_database_url",
    "request_sql_metrics",
    "transaction",
]
