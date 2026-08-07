#!/usr/bin/env python3
"""Unit coverage for bounded PostgreSQL migration application."""

import os
import sys
import unittest
from unittest import mock


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))

from db.migrations import runner


class _Module:
    IS_DESTRUCTIVE = False

    def __init__(self, version):
        self.VERSION = version
        self.NAME = "migration_" + version

    def checksum(self):
        return "checksum_" + self.VERSION

    def sql(self):
        return "SELECT '" + self.VERSION + "';"


class _Result:
    def __init__(self, rows=()):
        self._rows = list(rows)

    def fetchall(self):
        return self._rows


class _Connection:
    def __init__(self):
        self.statements = []
        self.commits = 0
        self.rollbacks = 0

    def execute(self, statement, parameters=None):
        self.statements.append((statement, parameters))
        if "SELECT version,name,checksum FROM schema_migrations" in statement:
            return _Result()
        return _Result()

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class MigrationTargetTests(unittest.TestCase):
    def test_target_version_applies_only_through_requested_module(self):
        connection = _Connection()
        modules = [_Module("0021"), _Module("0022"), _Module("0023")]
        with mock.patch.object(runner, "_modules", return_value=modules):
            applied = runner.apply_migrations(connection, target_version="0022")
        self.assertEqual(applied, ["0021", "0022"])
        rendered = "\n".join(statement for statement, _ in connection.statements)
        self.assertIn("SELECT '0022'", rendered)
        self.assertNotIn("SELECT '0023'", rendered)

    def test_unknown_target_fails_before_ledger_write(self):
        connection = _Connection()
        with mock.patch.object(runner, "_modules", return_value=[_Module("0022")]):
            with self.assertRaisesRegex(runner.MigrationError, "unknown target"):
                runner.apply_migrations(connection, target_version="9999")
        self.assertEqual(connection.statements, [])
        self.assertEqual(connection.commits, 0)

    def test_default_still_applies_all_modules(self):
        connection = _Connection()
        modules = [_Module("0021"), _Module("0022")]
        with mock.patch.object(runner, "_modules", return_value=modules):
            applied = runner.apply_migrations(connection)
        self.assertEqual(applied, ["0021", "0022"])


if __name__ == "__main__":
    unittest.main()
