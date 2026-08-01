"""Regression tests for the read-only HTTP startup boundary."""

from __future__ import annotations

import os
import sys
import unittest
from unittest import mock


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
if APP not in sys.path:
    sys.path.insert(0, APP)

import server  # noqa: E402


class _Connection:
    backend = "postgresql"

    def __init__(self, table_rows, migration_rows=(), backend="postgresql"):
        self.backend = backend
        self.table_rows = table_rows
        self.migration_rows = migration_rows
        self.closed = False

    def execute(self, statement, params=()):
        if ("information_schema.tables" in str(statement)
                or "sqlite_master" in str(statement)):
            rows = [{"table_name": value} for value in self.table_rows]
        elif "schema_migrations" in str(statement):
            rows = list(self.migration_rows)
        else:
            rows = []

        class Result:
            def fetchall(self_inner):
                return rows

        return Result()

    def close(self):
        self.closed = True


class StartupArchitectureTests(unittest.TestCase):
    def test_unprepared_schema_is_rejected_without_init_side_effect(self):
        connection = _Connection(
            ("schema_migrations", "system_meta", "users", "jobs"), ())
        with mock.patch.object(server.store, "conn", return_value=connection), \
                mock.patch.object(server, "migration_status_read_only", return_value=[
                    {"version": "v0001", "state": "PENDING"},
                ]):
            with self.assertRaisesRegex(RuntimeError, "database_schema_not_ready"):
                server.check_schema_compatibility()
        self.assertTrue(connection.closed)

    def test_prepared_schema_passes_read_only_compatibility_check(self):
        connection = _Connection(
            ("schema_migrations", "system_meta", "users", "jobs"), ())
        with mock.patch.object(server.store, "conn", return_value=connection), \
                mock.patch.object(server, "migration_status_read_only", return_value=[
                    {"version": "v0001", "state": "APPLIED"},
                ]):
            self.assertEqual(
                server.check_schema_compatibility(),
                {"status": "ready", "migrations": 1},
            )
        self.assertTrue(connection.closed)

    def test_prepared_sqlite_schema_does_not_require_postgres_migration_ledger(self):
        connection = _Connection(
            ("system_meta", "users", "jobs"), backend="sqlite")
        with mock.patch.object(server.store, "conn", return_value=connection), \
                mock.patch.object(
                    server, "migration_status_read_only",
                    side_effect=AssertionError("SQLite must not read PostgreSQL migrations")):
            self.assertEqual(
                server.check_schema_compatibility(),
                {"status": "ready", "migrations": 0},
            )
        self.assertTrue(connection.closed)

    def test_serve_does_not_call_database_mutators(self):
        class FakeHTTPServer:
            def __init__(self, address, handler):
                self.address = address
                self.handler = handler

            def serve_forever(self):
                raise RuntimeError("test_server_stop")

        forbidden = ["init_db", "flag_web_clue_jobs", "ensure_opening_candidates"]
        with mock.patch.object(server.config, "require_secrets"), \
                mock.patch.object(server, "check_schema_compatibility",
                                  return_value={"status": "ready", "migrations": 19}), \
                mock.patch.object(server, "ThreadingHTTPServer", FakeHTTPServer):
            replacements = {
                name: mock.Mock(side_effect=AssertionError(f"serve called {name}"))
                for name in forbidden
            }
            with mock.patch.multiple(server.store, **replacements):
                with self.assertRaisesRegex(RuntimeError, "test_server_stop"):
                    server.serve()
            for replacement in replacements.values():
                replacement.assert_not_called()


if __name__ == "__main__":
    unittest.main()
