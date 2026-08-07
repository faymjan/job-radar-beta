"""Connection and cursor facade shared by both supported engines."""

import threading
import time

from .config import load_database_config
from .rows import DatabaseRow
from .sql import compile_qmark_to_postgres
from . import postgres_backend, sqlite_backend


_REQUEST_SQL_METRICS = threading.local()


def begin_request_sql_metrics():
    """Start opt-in, request-local SQL timing with no query text retention."""
    _REQUEST_SQL_METRICS.value = {
        "count": 0,
        "duration_ms": 0.0,
        "max_duration_ms": 0.0,
    }


def _record_sql_execution(started):
    metrics = getattr(_REQUEST_SQL_METRICS, "value", None)
    if metrics is None:
        return
    duration_ms = (time.perf_counter() - started) * 1000
    metrics["count"] += 1
    metrics["duration_ms"] += duration_ms
    metrics["max_duration_ms"] = max(metrics["max_duration_ms"], duration_ms)


def request_sql_metrics():
    """Expose only aggregate request timing for local performance diagnostics."""
    metrics = getattr(_REQUEST_SQL_METRICS, "value", None) or {}
    return {
        "count": int(metrics.get("count", 0)),
        "duration_ms": round(float(metrics.get("duration_ms", 0.0)), 3),
        "max_duration_ms": round(float(metrics.get("max_duration_ms", 0.0)), 3),
    }


class Cursor:
    def __init__(self, raw_cursor, backend):
        self._raw = raw_cursor
        self.backend = backend

    @property
    def rowcount(self):
        return self._raw.rowcount

    @property
    def description(self):
        return self._raw.description

    def _columns(self):
        return tuple(item[0] for item in (self._raw.description or ()))

    def fetchone(self):
        row = self._raw.fetchone()
        return DatabaseRow.from_row(row, self._columns()) if row is not None else None

    def fetchall(self):
        columns = self._columns()
        return [DatabaseRow.from_row(row, columns) for row in self._raw.fetchall()]

    def __iter__(self):
        columns = self._columns()
        for row in self._raw:
            yield DatabaseRow.from_row(row, columns)

    def close(self):
        self._raw.close()


class Connection:
    def __init__(self, raw_connection, config):
        self._raw = raw_connection
        self.config = config
        self.backend = config.backend
        self._closed = False
        self._last_rowcount = -1

    def _compile(self, sql):
        text = str(sql)
        if self.backend == "postgresql":
            return compile_qmark_to_postgres(text)
        return text

    def begin(self, immediate=False):
        cursor = self._raw.cursor()
        if self.backend == "sqlite":
            cursor.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
        else:
            # A PostgreSQL read already starts the transaction scope. Do not
            # issue a nested BEGIN when a compatibility call asks afterward.
            status = getattr(getattr(self._raw, "info", None),
                             "transaction_status", None)
            if status is None or int(status) == 0:
                cursor.execute("BEGIN")
        return Cursor(cursor, self.backend)

    def advisory_xact_lock(self, namespace, key):
        if self.backend == "sqlite":
            # SQLite's BEGIN IMMEDIATE has already acquired its writer lock.
            return None
        return self.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(?, 0))",
            (f"{namespace}:{key}",),
        )

    def execute(self, sql, params=()):
        command = str(sql).strip().upper()
        if command in ("BEGIN", "BEGIN IMMEDIATE"):
            return self.begin(immediate=command.endswith("IMMEDIATE"))
        cursor = self._raw.cursor()
        started = time.perf_counter()
        try:
            cursor.execute(self._compile(sql), tuple(params or ()))
        except Exception as exc:
            cursor.close()
            # A cancelled PostgreSQL statement leaves its transaction unusable.
            # Return that connection immediately instead of leaking one pool
            # slot until the request process is restarted.
            if self.backend == "postgresql" and getattr(exc, "sqlstate", "") == "57014":
                try:
                    self._raw.rollback()
                finally:
                    self.close()
            raise
        finally:
            _record_sql_execution(started)
        self._last_rowcount = cursor.rowcount
        return Cursor(cursor, self.backend)

    def executemany(self, sql, params):
        cursor = self._raw.cursor()
        started = time.perf_counter()
        try:
            cursor.executemany(self._compile(sql), params)
        finally:
            _record_sql_execution(started)
        self._last_rowcount = cursor.rowcount
        return Cursor(cursor, self.backend)

    def executescript(self, sql):
        if self.backend != "sqlite":
            raise RuntimeError(
                "executescript is SQLite-only; use numbered PostgreSQL migrations")
        self._raw.executescript(sql)
        return Cursor(self._raw.cursor(), self.backend)

    def create_function(self, *args, **kwargs):
        if self.backend != "sqlite":
            raise RuntimeError("process-local SQL functions are SQLite-only")
        return self._raw.create_function(*args, **kwargs)

    def commit(self):
        return self._raw.commit()

    def rollback(self):
        return self._raw.rollback()

    def close(self):
        if self._closed:
            return
        self._closed = True
        if self.backend == "postgresql":
            postgres_backend.checkin(self.config, self._raw)
        else:
            self._raw.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        if exc_type is None:
            self.commit()
        else:
            self.rollback()
        self.close()
        return False


def database_backend(default_sqlite_path=None):
    return load_database_config(default_sqlite_path).backend


def get_connection(sqlite_path=None, functions=()):
    config = load_database_config(sqlite_path)
    if config.backend == "sqlite":
        raw = sqlite_backend.connect(config.sqlite_path, functions=functions)
    else:
        raw = postgres_backend.checkout(config)
    return Connection(raw, config)


def health_check(default_sqlite_path=None):
    config = load_database_config(default_sqlite_path)
    if config.backend == "postgresql":
        return postgres_backend.health_check(config)
    connection = sqlite_backend.connect(config.sqlite_path)
    try:
        return sqlite_backend.health_check(connection)
    finally:
        connection.close()


def close_pool():
    postgres_backend.close_pool()
