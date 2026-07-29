#!/usr/bin/env python3
"""Validate source monitoring against an explicitly guarded PostgreSQL test DB."""

import json
import os
import sys
import uuid
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "app"))

from postgres_test_guard import load_target, verify_connection


TARGET = load_target()
os.environ.update({
    "DATABASE_BACKEND": "postgresql",
    "DATABASE_URL": TARGET.url,
    "JOBRADAR_DATA_DIR": "/private/tmp/jobradar-source-monitor-postgres-test",
})

import db
from db.migrations.runner import apply_migrations, migration_status
import source_monitor
import store


class Publisher:
    def __init__(self):
        self.calls = 0
        self.serving = {}
        self.absence_flags = []

    def __call__(self, document, records, absence_eligible, run_id):
        self.calls += 1
        self.absence_flags.append(absence_eligible)
        keys = {row["source_record_key"] for row in records}
        for row in records:
            self.serving[row["source_record_key"]] = row
        if absence_eligible:
            self.serving = {key: row for key, row in self.serving.items()
                            if key in keys}
        return {"rows": len(records), "absenceEligible": absence_eligible}


def record(company, title, row_index):
    return {
        "job_id": "monitor-" + company.lower() + "-" + title.lower(),
        "company": company, "position": title, "location": "上海",
        "apply_url": "", "batch": "2027-campus", "row_index": row_index,
    }


def sheet(identifier, records, **changes):
    payload = {
        "sheetId": identifier, "name": identifier, "kind": "jobs",
        "fetchStatus": "ok", "complete": True,
        "physicalRows": len(records),
        "schema": ["company", "position", "location", "apply_url", "batch"],
        "records": records,
    }
    payload.update(changes)
    return payload


def manifest(token, key, sheets, discovery_complete=True):
    return {
        "idempotencyKey": token + ":" + key,
        "documents": [{
            "sourceId": "monitor_postgres_test_" + token,
            "provider": "test_provider",
            "providerDocumentId": "test-document-" + token,
            "url": "https://example.test/document/" + token,
            "title": "PostgreSQL monitoring test",
            "discoveryComplete": discovery_complete,
            "sheets": sheets,
        }],
    }


def scalar(connection, sql, params=()):
    return connection.execute(sql, params).fetchone()[0]


def cleanup(connection, run_ids, document_key_value):
    placeholders = ",".join("?" for _ in run_ids)
    connection.execute(
        f"DELETE FROM source_monitor_alerts WHERE run_id IN ({placeholders})", run_ids)
    connection.execute(
        f"DELETE FROM source_sheet_snapshot_records WHERE snapshot_id IN ("
        f"SELECT snapshot_id FROM source_sheet_snapshots WHERE run_id IN ({placeholders}))",
        run_ids)
    connection.execute(
        f"DELETE FROM source_sheet_runs WHERE run_id IN ({placeholders})", run_ids)
    connection.execute(
        f"DELETE FROM source_sheet_snapshots WHERE run_id IN ({placeholders})", run_ids)
    connection.execute(
        f"DELETE FROM source_monitor_runs WHERE run_id IN ({placeholders})", run_ids)
    connection.execute("DELETE FROM source_sheets WHERE document_key=?", (document_key_value,))
    connection.execute("DELETE FROM source_documents WHERE document_key=?", (document_key_value,))
    connection.commit()


def main():
    token = uuid.uuid4().hex[:12]
    publisher = Publisher()
    run_ids = []
    connection = store.conn()
    identity = verify_connection(connection, TARGET)
    applied = apply_migrations(connection)
    status = migration_status(connection)
    latest = status[-1]
    assert latest["version"] == "0019" and latest["state"] == "APPLIED"
    assert any(row["version"] == "0018" and row["state"] == "APPLIED" for row in status)
    fs24_before = scalar(connection,
        "SELECT COUNT(*) FROM job_source_records WHERE source_id='fs24'")
    wps_before = scalar(connection,
        """SELECT COUNT(*) FROM job_source_records
             WHERE source_id IN ('wps_summary','wps_foreign_june','wps_foreign_july')""")
    a = record("Alpha", "Analyst", 2)
    b = record("Beta", "Engineer", 3)
    initial_manifest = manifest(token, "initial", [sheet("main", [a, b])])
    initial = source_monitor.run_manifest(
        initial_manifest, publisher=publisher, connection=connection,
        trigger_kind="postgres_test")
    run_ids.append(initial["runId"])
    retry = source_monitor.run_manifest(
        initial_manifest, publisher=publisher, connection=connection,
        trigger_kind="postgres_test")
    run_ids.append(retry["runId"])
    assert retry["status"] == "IDEMPOTENT_NOOP" and publisher.calls == 1

    reordered = manifest(token, "reordered", [
        sheet("main", [{**b, "row_index": 80}, {**a, "row_index": 90}])])
    reorder_result = source_monitor.run_manifest(
        reordered, publisher=publisher, connection=connection,
        trigger_kind="postgres_test")
    run_ids.append(reorder_result["runId"])
    reorder_diff = connection.execute(
        """SELECT added_count,changed_count,removed_count FROM source_sheet_runs
             WHERE run_id=? AND validation_code='VALID'""",
        (reorder_result["runId"],)).fetchone()
    assert [reorder_diff[key] for key in (
        "added_count", "changed_count", "removed_count")] == [0, 0, 0]

    expanded = manifest(token, "new-sheet", [
        sheet("main", [a, b]), sheet("automatic-new", [record("Gamma", "Designer", 4)])])
    expanded_result = source_monitor.run_manifest(
        expanded, publisher=publisher, connection=connection,
        trigger_kind="postgres_test")
    run_ids.append(expanded_result["runId"])
    assert expanded_result["publishedSheets"] == 2
    doc_key = source_monitor.document_key(expanded["documents"][0])
    lkg_before = connection.execute(
        """SELECT provider_sheet_id,last_lkg_snapshot_id FROM source_sheets
             WHERE document_key=? ORDER BY provider_sheet_id""", (doc_key,)).fetchall()
    lkg_before = {row["provider_sheet_id"]: row["last_lkg_snapshot_id"] for row in lkg_before}

    partial = manifest(token, "partial", [
        sheet("main", [a], complete=False),
        sheet("automatic-new", [record("Gamma", "Designer", 40)])])
    partial_result = source_monitor.run_manifest(
        partial, publisher=publisher, connection=connection,
        trigger_kind="postgres_test")
    run_ids.append(partial_result["runId"])
    assert partial_result["status"] == "DEGRADED"
    assert publisher.absence_flags[-1] is False and len(publisher.serving) == 3

    auth = manifest(token, "auth", [
        sheet("main", [], fetchStatus="login_required", complete=False),
        sheet("automatic-new", [], fetchStatus="login_required", complete=False)])
    auth_result = source_monitor.run_manifest(
        auth, publisher=publisher, connection=connection,
        trigger_kind="postgres_test")
    run_ids.append(auth_result["runId"])
    assert auth_result["publishedSheets"] == 0

    drift_sheet = sheet("main", [a, b])
    drift_sheet["schema"].append("salary")
    drift = manifest(token, "schema", [
        drift_sheet, sheet("automatic-new", [record("Gamma", "Designer", 4)])])
    drift_result = source_monitor.run_manifest(
        drift, publisher=publisher, connection=connection,
        trigger_kind="postgres_test")
    run_ids.append(drift_result["runId"])
    assert drift_result["status"] == "DEGRADED"

    lkg_after = connection.execute(
        """SELECT provider_sheet_id,last_lkg_snapshot_id FROM source_sheets
             WHERE document_key=? ORDER BY provider_sheet_id""", (doc_key,)).fetchall()
    lkg_after = {row["provider_sheet_id"]: row["last_lkg_snapshot_id"] for row in lkg_after}
    checks = {
        "idempotentRetry": retry["status"] == "IDEMPOTENT_NOOP",
        "rowReorderStable": all(reorder_diff[key] == 0 for key in (
            "added_count", "changed_count", "removed_count")),
        "newSheetDiscovered": scalar(connection,
            "SELECT COUNT(*) FROM source_sheets WHERE document_key=?", (doc_key,)) == 2,
        "partialPreservesServing": len(publisher.serving) == 3,
        "failurePreservesLkg": lkg_after["main"] == lkg_before["main"],
        "authAlert": scalar(connection, """SELECT COUNT(*) FROM source_monitor_alerts
            WHERE run_id=? AND alert_code='AUTHORIZATION_LOST'""",
            (auth_result["runId"],)) == 2,
        "schemaQuarantined": scalar(connection, """SELECT COUNT(*) FROM source_sheet_runs
            WHERE run_id=? AND validation_code='SCHEMA_DRIFT'""",
            (drift_result["runId"],)) == 1,
        "monitorForeignKeyOrphans": scalar(connection, """SELECT COUNT(*) FROM source_sheet_runs r
            LEFT JOIN source_monitor_runs m USING(run_id)
            LEFT JOIN source_sheets s USING(sheet_key)
            WHERE m.run_id IS NULL OR s.sheet_key IS NULL""") == 0,
        "snapshotBusinessKeyDuplicates": scalar(connection, """SELECT COUNT(*) FROM (
            SELECT snapshot_id,stable_record_key FROM source_sheet_snapshot_records
            GROUP BY snapshot_id,stable_record_key HAVING COUNT(*)>1) duplicate""") == 0,
        "servingBusinessKeyDuplicates": scalar(connection, """SELECT COUNT(*) FROM (
            SELECT source_id,source_record_key FROM job_source_records
            WHERE source_record_key IS NOT NULL AND source_record_key<>''
            GROUP BY source_id,source_record_key HAVING COUNT(*)>1) duplicate""") == 0,
        "jobSourceOrphans": scalar(connection, """SELECT COUNT(*) FROM job_source_records r
            LEFT JOIN jobs j USING(job_id) WHERE j.job_id IS NULL""") == 0,
        "fs24LkgPreserved": scalar(connection,
            "SELECT COUNT(*) FROM job_source_records WHERE source_id='fs24'") == fs24_before,
        "wpsRestrictedPreserved": scalar(connection, """SELECT COUNT(*) FROM job_source_records
            WHERE source_id IN ('wps_summary','wps_foreign_june','wps_foreign_july')""") == wps_before,
    }
    assert all(checks.values()), checks
    report = {
        "status": "PASS", "database": identity,
        "migration": {"appliedNow": applied, "latest": latest},
        "checks": checks,
        "runs": {
            "initial": initial, "retry": retry, "reordered": reorder_result,
            "expanded": expanded_result, "partial": partial_result,
            "authorizationLost": auth_result, "schemaDrift": drift_result,
        },
        "restrictedSources": {
            "fs24Before": fs24_before,
            "fs24After": scalar(connection,
                "SELECT COUNT(*) FROM job_source_records WHERE source_id='fs24'"),
            "wpsBefore": wps_before,
            "wpsAfter": scalar(connection, """SELECT COUNT(*) FROM job_source_records
                WHERE source_id IN ('wps_summary','wps_foreign_june','wps_foreign_july')"""),
        },
    }
    output = ROOT / "reports" / "phase1_source_monitoring_validation_20260729.json"
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n",
                      encoding="utf-8")
    cleanup(connection, run_ids, doc_key)
    connection.close()
    db.close_pool()
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
