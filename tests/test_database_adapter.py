#!/usr/bin/env python3
"""Unit coverage for the backend-neutral database boundary."""

import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))

from db.config import DatabaseConfigurationError, load_database_config, mask_database_url
from db.connection import Connection, get_connection
from db import postgres_backend
from db.sql import SQLCompileError, compile_qmark_to_postgres


def test_sql_compiler():
    cases = (
        ("SELECT ?", "SELECT %s"),
        ("SELECT '?' AS literal, ?", "SELECT '?' AS literal, %s"),
        ('SELECT "?" AS identifier, ?', 'SELECT "?" AS identifier, %s'),
        ("SELECT ? -- ?\n, ?", "SELECT %s -- ?\n, %s"),
        ("SELECT ? /* ? */", "SELECT %s /* ? */"),
        ("DO $$ BEGIN RAISE NOTICE '?'; END $$; SELECT ?",
         "DO $$ BEGIN RAISE NOTICE '?'; END $$; SELECT %s"),
        ("DO $body$ SELECT '?' $body$; SELECT ?",
         "DO $body$ SELECT '?' $body$; SELECT %s"),
        ("SELECT 'it''s ?' AS literal, ?", "SELECT 'it''s ?' AS literal, %s"),
        ("SELECT ? WHERE value LIKE '%Campus%'", "SELECT %s WHERE value ILIKE '%%Campus%%'"),
    )
    for source, expected in cases:
        assert compile_qmark_to_postgres(source) == expected
    try:
        compile_qmark_to_postgres("SELECT 'unterminated")
    except SQLCompileError:
        pass
    else:
        raise AssertionError("unterminated SQL literal was accepted")


def test_configuration():
    saved = dict(os.environ)
    try:
        os.environ.pop("DATABASE_BACKEND", None)
        os.environ.pop("DATABASE_URL", None)
        try:
            load_database_config("ignored.sqlite3")
        except DatabaseConfigurationError as exc:
            assert "DATABASE_URL" in str(exc)
        else:
            raise AssertionError("missing formal PostgreSQL configuration fell back to SQLite")
        os.environ["DATABASE_BACKEND"] = "postgresql"
        os.environ.pop("DATABASE_URL", None)
        try:
            load_database_config("ignored.sqlite3")
        except DatabaseConfigurationError as exc:
            assert "DATABASE_URL" in str(exc)
        else:
            raise AssertionError("missing PostgreSQL URL did not fail")
        os.environ["DATABASE_URL"] = "postgresql://operator:very-secret@localhost:5432/jobradar"
        cfg = load_database_config("ignored.sqlite3")
        assert cfg.backend == "postgresql"
        masked = mask_database_url(cfg.database_url)
        assert "very-secret" not in masked and ":***@" in masked
    finally:
        os.environ.clear()
        os.environ.update(saved)


def test_sqlite_connection_and_rows():
    saved_backend = os.environ.get("DATABASE_BACKEND")
    try:
        os.environ["DATABASE_BACKEND"] = "sqlite"
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "adapter.sqlite3")
            connection = get_connection(path)
            connection.execute("CREATE TABLE sample(id INTEGER PRIMARY KEY, value TEXT)")
            connection.execute("INSERT INTO sample(id,value) VALUES(?,?)", (1, "alpha"))
            connection.commit()
            row = connection.execute(
                "SELECT id,value FROM sample WHERE id=?", (1,)).fetchone()
            assert row[0] == 1
            assert row["value"] == "alpha"
            assert dict(row) == {"id": 1, "value": "alpha"}
            connection.close()
    finally:
        if saved_backend is None:
            os.environ.pop("DATABASE_BACKEND", None)
        else:
            os.environ["DATABASE_BACKEND"] = saved_backend


def test_postgres_query_cancellation_returns_pool_connection():
    class QueryCanceled(Exception):
        sqlstate = "57014"

    class RawCursor:
        def execute(self, _sql, _params):
            raise QueryCanceled("statement timeout")

        def close(self):
            pass

    class RawConnection:
        def __init__(self):
            self.rolled_back = False

        def cursor(self):
            return RawCursor()

        def rollback(self):
            self.rolled_back = True

    class Config:
        backend = "postgresql"

    raw = RawConnection()
    returned = []
    original_checkin = postgres_backend.checkin
    postgres_backend.checkin = lambda config, connection: returned.append(
        (config, connection))
    try:
        connection = Connection(raw, Config())
        try:
            connection.execute("SELECT pg_sleep(?)", (30,))
        except QueryCanceled:
            pass
        else:
            raise AssertionError("query cancellation was swallowed")
        assert raw.rolled_back is True
        assert connection._closed is True
        assert returned == [(connection.config, raw)]
    finally:
        postgres_backend.checkin = original_checkin


def test_initial_migration_checksum():
    from db.migrations.postgres import v0001_initial
    assert v0001_initial.checksum() == (
        "70764596abca97a6065436e80901ba6c387f3781206a3491f4368d58b055b25a"
    )
    assert (
        "77200a63834c9dfa9316655c34ae4568c29ad4df48e0ee6d10835ddae00b4015"
        in v0001_initial.accepted_checksums()
    )
    assert "unknown-checksum" not in v0001_initial.accepted_checksums()


def test_postgresql_runtime_rejects_sqlite_backup():
    env = dict(os.environ)
    env.update({
        "DATABASE_BACKEND": "postgresql",
        "DATABASE_URL": "postgresql://operator:unused@localhost/jobradar_test",
        "SESSION_SECRET": "backup-guard-session-secret",
        "SIGN_SECRET": "backup-guard-sign-secret",
        "CSRF_SECRET": "backup-guard-csrf-secret",
        "SYNC_SECRET": "backup-guard-sync-secret",
    })
    result = subprocess.run(
        [sys.executable, os.path.join(ROOT, "app", "job_radar.py"), "backup"],
        cwd=os.path.join(ROOT, "app"), env=env, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )
    assert result.returncode != 0
    assert "SQLite-only" in result.stdout
    assert "unused" not in result.stdout


if __name__ == "__main__":
    test_sql_compiler()
    test_configuration()
    test_sqlite_connection_and_rows()
    test_postgres_query_cancellation_returns_pool_connection()
    test_initial_migration_checksum()
    test_postgresql_runtime_rejects_sqlite_backup()
    print("database adapter tests: ok")
