#!/usr/bin/env python3
"""Unit coverage for SQLite snapshot migration safety helpers."""

import importlib.util
import os
import sqlite3
import tempfile


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODULE_PATH = os.path.join(ROOT, "scripts", "migrate_sqlite_to_postgres.py")
SPEC = importlib.util.spec_from_file_location("sqlite_pg_migration", MODULE_PATH)
migration = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(migration)


def target(data_type):
    return {"data_type": data_type}


def main():
    assert migration.quote_identifier("job_source_records") == '"job_source_records"'
    try:
        migration.quote_identifier("jobs; DROP TABLE users")
        raise AssertionError("unsafe identifier was accepted")
    except migration.MigrationRefused:
        pass

    assert migration.convert_value("42", target("bigint"), "t", "c") == 42
    assert migration.convert_value(1, target("boolean"), "t", "c") is True
    assert migration.convert_value("", target("text"), "t", "c") == ""
    assert migration.convert_value(None, target("integer"), "t", "c") is None
    try:
        migration.convert_value("not-a-number", target("integer"), "t", "c")
        raise AssertionError("invalid integer was accepted")
    except migration.MigrationRefused:
        pass

    class Result:
        def __init__(self, rows=(), rowcount=-1):
            self.rows = rows
            self.rowcount = rowcount

        def fetchall(self):
            return self.rows

        def fetchone(self):
            return self.rows[0]

    class ClassificationTarget:
        def __init__(self):
            self.commits = 0

        def execute(self, sql, params=()):
            normalized = " ".join(sql.split())
            if normalized.startswith("SELECT column_name,data_type"):
                return Result([{
                    "column_name": name, "data_type": "text", "udt_name": "text",
                    "is_nullable": "YES", "column_default": None,
                    "is_identity": "NO",
                } for name in (
                    "position_is_single", "position_is_multi_scope",
                    "position_classification_version", "position_classified_at",
                )])
            if normalized == 'SELECT COUNT(*) FROM "jobs"':
                return Result([[15397]])
            if normalized.startswith("UPDATE jobs"):
                return Result(rowcount=42)
            if normalized.startswith("SELECT COUNT(*) FROM jobs WHERE"):
                return Result([[0]])
            raise AssertionError(normalized)

        def commit(self):
            self.commits += 1

        def rollback(self):
            raise AssertionError("backfill should not roll back")

    classification_target = ClassificationTarget()
    classification = migration.backfill_position_classification(
        classification_target, {"jobs"})
    assert classification == {
        "version": "position-class-v1", "examined": 15397, "updated": 42,
        "remainingMismatches": 0, "status": "COMPLETED",
    }
    assert classification_target.commits == 1

    with tempfile.TemporaryDirectory(prefix="jobradar-migration-unit-") as root:
        source_path = os.path.join(root, "jobradar-snapshot.sqlite3")
        connection = sqlite3.connect(source_path)
        connection.executescript("""
            PRAGMA foreign_keys=ON;
            CREATE TABLE parent(id TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE child(
              id TEXT PRIMARY KEY,
              parent_id TEXT NOT NULL,
              FOREIGN KEY(parent_id) REFERENCES parent(id));
            INSERT INTO parent VALUES('p1','');
            INSERT INTO child VALUES('c1','p1');
        """)
        connection.commit()
        connection.close()

        resolved, source = migration.open_source(source_path)
        try:
            assert resolved == os.path.realpath(source_path)
            assert migration.source_tables(source) == ["child", "parent"]
            assert migration.dependency_order(
                source, ["child", "parent"]) == ["parent", "child"]
            assert migration.parse_selected_tables(
                ["child,parent"], ["child", "parent"]) == ["child", "parent"]
        finally:
            source.close()

        live_named = os.path.join(root, "jobradar.sqlite3")
        os.replace(source_path, live_named)
        try:
            migration.open_source(live_named)
            raise AssertionError("unconfirmed live-looking source was accepted")
        except migration.MigrationRefused:
            pass

    print("SQLite to PostgreSQL migration tool tests: ok")


if __name__ == "__main__":
    main()
