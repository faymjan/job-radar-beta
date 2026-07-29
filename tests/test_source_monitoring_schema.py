#!/usr/bin/env python3
"""Focused checks for source-monitoring schema integrity."""

import os
import sqlite3
import sys


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
sys.path.insert(0, APP)

from db.migrations.postgres import MIGRATIONS
from db.migrations.postgres import v0021_source_monitoring_integrity
from db.migrations.runner import split_statements


def expect_integrity_error(action):
    try:
        action()
    except sqlite3.IntegrityError:
        return
    raise AssertionError("expected SQLite integrity error")


def main():
    assert MIGRATIONS[-1] == "v0021_source_monitoring_integrity"
    migration_sql = v0021_source_monitoring_integrity.sql()
    assert "NOT VALID" in migration_sql
    assert migration_sql.count("VALIDATE CONSTRAINT") == 3
    assert "source_monitor_stage_events is append-only" in migration_sql
    assert len(split_statements(migration_sql)) >= 10

    connection = sqlite3.connect(":memory:")
    connection.execute("PRAGMA foreign_keys=ON")
    with open(os.path.join(APP, "schema.sql"), encoding="utf-8") as schema_file:
        connection.executescript(schema_file.read())

    now = "2026-07-29T00:00:00Z"
    connection.execute(
        "INSERT INTO source_monitor_idempotency("
        "idempotency_key,authority_run_id,claimed_at) VALUES(?,?,?)",
        ("delivery-1", "run-1", now),
    )
    connection.execute(
        "INSERT INTO source_monitor_runs("
        "run_id,idempotency_key,trigger_kind,pipeline_version,status,"
        "current_stage,started_at) VALUES(?,?,?,?,?,?,?)",
        ("run-1", "delivery-1", "test", "v1", "RUNNING", "DISCOVER", now),
    )
    connection.commit()
    expect_integrity_error(lambda: connection.execute(
        "INSERT INTO source_monitor_idempotency("
        "idempotency_key,authority_run_id,claimed_at) VALUES(?,?,?)",
        ("delivery-1", "run-2", now),
    ))
    connection.rollback()

    connection.execute(
        "INSERT INTO source_documents("
        "document_key,source_id,provider,provider_document_id,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?)",
        ("document-1", "source-1", "test", "provider-doc-1", now, now),
    )
    connection.execute(
        "INSERT INTO source_sheets("
        "sheet_key,document_key,provider_sheet_id,created_at,updated_at) "
        "VALUES(?,?,?,?,?)",
        ("sheet-1", "document-1", "provider-sheet-1", now, now),
    )
    connection.execute(
        "INSERT INTO source_sheet_snapshots("
        "snapshot_id,run_id,sheet_key,state,captured_at) VALUES(?,?,?,?,?)",
        ("snapshot-1", "run-1", "sheet-1", "VALIDATED", now),
    )
    connection.execute(
        "INSERT INTO source_sheet_runs("
        "sheet_run_id,run_id,sheet_key,stage,status,fetch_status,snapshot_id,started_at) "
        "VALUES(?,?,?,?,?,?,?,?)",
        ("sheet-run-1", "run-1", "sheet-1", "VALIDATE", "VALIDATED", "ok",
         "snapshot-1", now),
    )
    connection.execute(
        "UPDATE source_sheets SET last_lkg_snapshot_id=? WHERE sheet_key=?",
        ("snapshot-1", "sheet-1"),
    )
    connection.execute(
        "INSERT INTO source_monitor_stage_events("
        "event_id,run_id,sheet_run_id,sheet_key,event_ordinal,stage,event_kind,"
        "stage_status,occurred_at) VALUES(?,?,?,?,?,?,?,?,?)",
        ("event-1", "run-1", "sheet-run-1", "sheet-1", 1, "VALIDATE",
         "STAGE_COMPLETED", "VALIDATED", now),
    )
    connection.commit()

    expect_integrity_error(lambda: connection.execute(
        "UPDATE source_sheets SET last_lkg_snapshot_id='missing' WHERE sheet_key='sheet-1'"))
    connection.rollback()
    expect_integrity_error(lambda: connection.execute(
        "UPDATE source_sheet_runs SET snapshot_id='missing' WHERE sheet_run_id='sheet-run-1'"))
    connection.rollback()
    expect_integrity_error(lambda: connection.execute(
        "UPDATE source_monitor_runs SET duplicate_of_run_id='missing' WHERE run_id='run-1'"))
    connection.rollback()
    expect_integrity_error(lambda: connection.execute(
        "UPDATE source_monitor_stage_events SET stage_status='CHANGED' WHERE event_id='event-1'"))
    connection.rollback()
    expect_integrity_error(lambda: connection.execute(
        "DELETE FROM source_monitor_stage_events WHERE event_id='event-1'"))
    connection.rollback()
    connection.close()
    print("source monitoring schema tests: ok")


if __name__ == "__main__":
    main()
