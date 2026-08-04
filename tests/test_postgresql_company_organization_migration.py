#!/usr/bin/env python3
"""Apply and roll back v0026 inside a disposable PostgreSQL transaction."""

from __future__ import annotations

import os
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "tests"))

from postgres_test_guard import load_target, verify_connection


TARGET = load_target(require_writes=True)
os.environ.update({
    "DATABASE_BACKEND": "postgresql",
    "DATABASE_URL": TARGET.url,
    "DB_POOL_MIN_SIZE": "1",
    "DB_POOL_MAX_SIZE": "1",
})

import db
from db.migrations.runner import split_statements
from db.migrations.postgres import MIGRATIONS
from db.migrations.postgres import v0026_company_organization_nature as migration


NEW_TABLES = {
    "company_organization_review_batches",
    "recruiting_organizations",
    "job_subject_assignments",
    "company_organization_change_history",
}


NATURE_COLUMNS = {
    "enterprise_nature", "enterprise_nature_status",
    "enterprise_nature_source_type", "enterprise_nature_evidence_id",
    "enterprise_nature_review_batch_id", "enterprise_nature_conflict_reason",
}


def nature_columns(connection):
    return {
        row["column_name"] for row in connection.execute(
            """SELECT column_name FROM information_schema.columns
                 WHERE table_schema='public' AND table_name='employer_entities'
                   AND column_name LIKE 'enterprise_nature%'"""
        ).fetchall()
    }


def table_set(connection):
    return {
        row["table_name"] for row in connection.execute(
            """SELECT table_name FROM information_schema.tables
                 WHERE table_schema='public' AND table_name IN (
                   'company_organization_review_batches','recruiting_organizations',
                   'job_subject_assignments','company_organization_change_history'
                 )"""
        ).fetchall()
    }


def main():
    connection = db.get_connection()
    try:
        verify_connection(connection, TARGET)
        before_tables = table_set(connection)
        before_ledger = connection.execute(
            "SELECT count(*) AS count FROM schema_migrations"
        ).fetchone()["count"]
        connection.rollback()
        connection.execute("BEGIN")
        for statement in split_statements(migration.sql()):
            connection.execute(statement)
        for statement in split_statements(migration.sql()):
            connection.execute(statement)
        assert table_set(connection) == before_tables | NEW_TABLES
        assert nature_columns(connection) == NATURE_COLUMNS
        assert "v0026_company_organization_nature" in MIGRATIONS

        for statement in split_statements(migration.rollback_sql()):
            connection.execute(statement)
        assert table_set(connection) == before_tables
        assert nature_columns(connection) == set()
        for statement in split_statements(migration.sql()):
            connection.execute(statement)
        assert table_set(connection) == before_tables | NEW_TABLES
        assert nature_columns(connection) == NATURE_COLUMNS

        connection.execute(
            """INSERT INTO company_organization_review_batches(
                 review_batch_id,batch_type,batch_status,input_manifest,
                 input_manifest_sha256,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?)""",
            ("migration-draft-test", "TEST", "DRAFT", "{}", "test-hash", "now", "now"),
        )
        connection.execute(
            """INSERT INTO company_organization_change_history(
                 change_id,review_batch_id,table_name,record_key,operation,
                 before_json,after_json,idempotency_key,created_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            ("change-test", "migration-draft-test", "employer_entities", "co-test",
             "UPDATE", "{}", "{}", "idempotency-test", "now"),
        )
        assert connection.execute(
            "SELECT count(*) AS count FROM company_organization_change_history"
        ).fetchone()["count"] >= 1
        connection.execute("SAVEPOINT idempotency_guard")
        duplicate_rejected = False
        try:
            connection.execute(
                """INSERT INTO company_organization_change_history(
                     change_id,review_batch_id,table_name,record_key,operation,
                     before_json,after_json,idempotency_key,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                ("change-test-duplicate", "migration-draft-test", "employer_entities",
                 "co-test-duplicate", "UPDATE", "{}", "{}", "idempotency-test", "now"),
            )
        except Exception:
            duplicate_rejected = True
            connection.execute("ROLLBACK TO SAVEPOINT idempotency_guard")
        assert duplicate_rejected

        employer_id = connection.execute(
            "SELECT employer_id FROM employer_entities ORDER BY employer_id LIMIT 1"
        ).fetchone()["employer_id"]
        connection.execute("SAVEPOINT pending_filter_guard")
        pending_with_value_rejected = False
        try:
            connection.execute(
                """UPDATE employer_entities
                      SET enterprise_nature='央企',enterprise_nature_status='PENDING_REVIEW'
                    WHERE employer_id=?""",
                (employer_id,),
            )
        except Exception:
            pending_with_value_rejected = True
            connection.execute("ROLLBACK TO SAVEPOINT pending_filter_guard")
        assert pending_with_value_rejected
        connection.rollback()
    finally:
        connection.close()
        db.close_pool()

    verification = db.get_connection()
    try:
        verify_connection(verification, TARGET)
        assert table_set(verification) == before_tables
        assert verification.execute(
            "SELECT count(*) AS count FROM schema_migrations"
        ).fetchone()["count"] == before_ledger
        print("postgresql company organization migration upgrade/rollback: PASS")
    finally:
        verification.close()
        db.close_pool()


if __name__ == "__main__":
    raise SystemExit(main())
