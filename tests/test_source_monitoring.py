#!/usr/bin/env python3
"""Source monitoring protects LKG while discovering arbitrary Sheets."""

import copy
import os
import sys
import tempfile
import types


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
sys.path.insert(0, APP)
os.environ.update({"DATABASE_BACKEND": "sqlite", "DATABASE_URL": ""})

import source_monitor
import store
import config


def job(company, position, row, location="上海", apply_url=""):
    return {
        "job_id": "job-" + company.lower() + "-" + position.lower(),
        "company": company,
        "position": position,
        "location": location,
        "apply_url": apply_url,
        "batch": "2027-campus",
        "row_index": row,
    }


def manifest(run_key, sheets, complete=True):
    return {
        "idempotencyKey": run_key,
        "documents": [{
            "sourceId": "dynamic_test_source",
            "provider": "tencent_docs",
            "providerDocumentId": "dynamic-document",
            "url": "https://docs.qq.com/sheet/dynamic-document",
            "title": "dynamic test document",
            "discoveryComplete": complete,
            "sheets": sheets,
        }],
    }


def sheet(identifier, records, schema=None, **extra):
    value = {
        "sheetId": identifier,
        "name": extra.pop("name", identifier),
        "kind": extra.pop("kind", "jobs"),
        "fetchStatus": extra.pop("fetchStatus", "ok"),
        "complete": extra.pop("complete", True),
        "physicalRows": extra.pop("physicalRows", len(records)),
        "schema": schema or ["company", "position", "location", "apply_url", "batch"],
        "records": records,
    }
    value.update(extra)
    return value


class Publisher:
    def __init__(self):
        self.calls = []
        self.serving = {}

    def __call__(self, document, records, absence_eligible, run_id):
        keys = {record["source_record_key"] for record in records}
        assert all("row" not in key for key in keys)
        assert all(record.get("_source_document_key") for record in records)
        assert all(record.get("_source_sheet_key") for record in records)
        assert all(record.get("_source_snapshot_id") for record in records)
        assert all(record.get("_source_row_coordinate") for record in records)
        self.calls.append({
            "runId": run_id, "keys": keys,
            "absenceEligible": absence_eligible,
        })
        for record in records:
            self.serving[record["source_record_key"]] = copy.deepcopy(record)
        if absence_eligible:
            self.serving = {key: value for key, value in self.serving.items()
                            if key in keys}
        return {"rows": len(records), "absenceEligible": absence_eligible}


def scalar(connection, sql, params=()):
    return connection.execute(sql, params).fetchone()[0]


def main():
    publisher = Publisher()
    with tempfile.TemporaryDirectory(prefix="jobradar-source-monitor-test-") as tmp:
        old_path = store.DB_PATH
        old_dirs = (config.BACKUP_DIR, config.UPLOAD_DIR,
                    config.REPORTS_DIR, config.LOGS_DIR)
        store.DB_PATH = os.path.join(tmp, "source-monitor-test.sqlite3")
        config.BACKUP_DIR = os.path.join(tmp, "backups")
        config.UPLOAD_DIR = os.path.join(tmp, "uploads")
        config.REPORTS_DIR = os.path.join(tmp, "reports")
        config.LOGS_DIR = os.path.join(tmp, "logs")
        try:
            store.init_db()
            imported = {}
            previous_tasks = sys.modules.get("tasks")
            sys.modules["tasks"] = types.SimpleNamespace(
                import_authorized_source_jobs=lambda *args, **kwargs: imported.update(
                    {"args": args, "kwargs": kwargs}) or {"rows": len(args[1])})
            try:
                source_monitor.publish_document(
                    {"sourceId": "dynamic_test_source", "title": "dynamic"},
                    [job("Contract", "Analyst", 2)], True, "monitor-run")
            finally:
                if previous_tasks is None:
                    sys.modules.pop("tasks", None)
                else:
                    sys.modules["tasks"] = previous_tasks
            assert imported["kwargs"]["normalize_openings"] is True

            a = job("Alpha", "Analyst", 2)
            b = job("Beta", "Engineer", 3)
            first = manifest("run-initial", [
                sheet("jobs-main", [a, b]),
                sheet("guide", [], name="必看!!使用说明", kind="guidance",
                      physicalRows=20),
            ])
            result = source_monitor.run_manifest(first, publisher=publisher)
            assert result["publishedSheets"] == 1
            assert result["quarantinedSheets"] == 0
            assert len(publisher.serving) == 2

            # Retrying the same delivery is auditable but cannot republish.
            calls_before = len(publisher.calls)
            retry = source_monitor.run_manifest(first, publisher=publisher)
            assert retry["status"] == "IDEMPOTENT_NOOP"
            assert len(publisher.calls) == calls_before

            # A failed publish can reclaim the same delivery after the defect is fixed.
            retryable = copy.deepcopy(first)
            retryable["idempotencyKey"] = "run-publish-retry"

            def failed_publisher(*_args, **_kwargs):
                raise RuntimeError("temporary publish defect")

            failed = source_monitor.run_manifest(
                retryable, publisher=failed_publisher)
            assert failed["status"] == "DEGRADED"
            recovered = source_monitor.run_manifest(
                retryable, publisher=publisher)
            assert recovered["status"] == "COMPLETED"
            assert recovered["publishedSheets"] == 1
            recovered_noop = source_monitor.run_manifest(
                retryable, publisher=publisher)
            assert recovered_noop["status"] == "IDEMPOTENT_NOOP"

            # Row coordinates can move without changing identity or content.
            reordered = copy.deepcopy(first)
            reordered["idempotencyKey"] = "run-reordered"
            reordered["documents"][0]["sheets"][0]["records"] = [
                {**b, "row_index": 200}, {**a, "row_index": 100},
            ]
            reordered_result = source_monitor.run_manifest(
                reordered, publisher=publisher)
            db = store.conn()
            last_diff = db.execute(
                """SELECT added_count,changed_count,removed_count
                     FROM source_sheet_runs
                     WHERE validation_code='VALID' AND run_id=?""",
                (reordered_result["runId"],)
            ).fetchone()
            diff_values = tuple(last_diff[key] for key in (
                "added_count", "changed_count", "removed_count"))
            assert diff_values == (0, 0, 0), diff_values
            db.close()

            # A new provider Sheet is discovered without a code/config change.
            c = job("Gamma", "Designer", 4)
            expanded = copy.deepcopy(reordered)
            expanded["idempotencyKey"] = "run-new-sheet"
            expanded["documents"][0]["sheets"].append(sheet("jobs-new", [c]))
            expanded_result = source_monitor.run_manifest(expanded, publisher=publisher)
            assert expanded_result["publishedSheets"] == 2
            db = store.conn()
            assert scalar(db, "SELECT COUNT(*) FROM source_sheets") == 3
            lkg_before = {
                row["provider_sheet_id"]: row["last_lkg_snapshot_id"]
                for row in db.execute("SELECT * FROM source_sheets").fetchall()
            }
            db.close()

            # Partial fetch publishes safe additions only and cannot reconcile absence.
            partial = copy.deepcopy(expanded)
            partial["idempotencyKey"] = "run-partial"
            partial["documents"][0]["sheets"][0]["records"] = [a]
            partial["documents"][0]["sheets"][0]["complete"] = False
            partial_result = source_monitor.run_manifest(partial, publisher=publisher)
            assert partial_result["status"] == "DEGRADED"
            assert publisher.calls[-1]["absenceEligible"] is False
            assert len(publisher.serving) == 3

            # Authorization loss, empty data, and schema drift all retain LKG.
            auth = copy.deepcopy(expanded)
            auth["idempotencyKey"] = "run-auth-lost"
            for item in auth["documents"][0]["sheets"]:
                item.update({"fetchStatus": "login_required", "complete": False,
                             "physicalRows": 0, "records": []})
            auth_result = source_monitor.run_manifest(auth, publisher=publisher)
            assert auth_result["publishedSheets"] == 0

            empty = copy.deepcopy(expanded)
            empty["idempotencyKey"] = "run-empty"
            empty["documents"][0]["sheets"][0].update({
                "physicalRows": 0, "records": []})
            empty_result = source_monitor.run_manifest(empty, publisher=publisher)
            assert empty_result["status"] == "DEGRADED"

            drift = copy.deepcopy(expanded)
            drift["idempotencyKey"] = "run-schema-drift"
            drift["documents"][0]["sheets"][0]["schema"].append("salary")
            drift_result = source_monitor.run_manifest(drift, publisher=publisher)
            assert drift_result["status"] == "DEGRADED"

            db = store.conn()
            lkg_after = {
                row["provider_sheet_id"]: row["last_lkg_snapshot_id"]
                for row in db.execute("SELECT * FROM source_sheets").fetchall()
            }
            assert lkg_after["jobs-main"] == lkg_before["jobs-main"]
            assert scalar(db, """SELECT COUNT(*) FROM source_monitor_alerts
                WHERE alert_code='AUTHORIZATION_LOST'""") >= 1
            assert scalar(db, """SELECT COUNT(*) FROM source_monitor_alerts
                WHERE alert_code='SCHEMA_DRIFT'""") >= 1
            assert scalar(db, """SELECT COUNT(*) FROM source_monitor_alerts
                WHERE alert_code='EMPTY_WITH_LKG'""") >= 1
            assert scalar(db, """SELECT COUNT(*) FROM (
                SELECT snapshot_id,stable_record_key
                FROM source_sheet_snapshot_records
                GROUP BY snapshot_id,stable_record_key HAVING COUNT(*)>1) duplicate""") == 0
            assert scalar(db, """SELECT COUNT(*) FROM source_sheet_snapshot_records r
                LEFT JOIN source_sheet_snapshots s USING(snapshot_id)
                WHERE s.snapshot_id IS NULL""") == 0
            assert scalar(db, """SELECT COUNT(*) FROM source_sheet_runs r
                LEFT JOIN source_monitor_runs m USING(run_id)
                LEFT JOIN source_sheets s USING(sheet_key)
                WHERE m.run_id IS NULL OR s.sheet_key IS NULL""") == 0
            assert scalar(db, """SELECT COUNT(*) FROM source_sheet_snapshot_records
                WHERE stable_record_key LIKE '%row_index%'""") == 0
            db.close()
            print("source monitoring tests: ok")
        finally:
            store.DB_PATH = old_path
            (config.BACKUP_DIR, config.UPLOAD_DIR,
             config.REPORTS_DIR, config.LOGS_DIR) = old_dirs


if __name__ == "__main__":
    main()
