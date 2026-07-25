"""Backend-neutral transaction helpers."""

from contextlib import contextmanager

from .connection import get_connection


@contextmanager
def transaction(connection=None, *, sqlite_path=None, functions=(), immediate=False):
    owns_connection = connection is None
    connection = connection or get_connection(sqlite_path, functions=functions)
    try:
        connection.begin(immediate=immediate)
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        if owns_connection:
            connection.close()
