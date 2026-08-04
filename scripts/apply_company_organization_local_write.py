#!/usr/bin/env python3
"""Guard and execute the approved local company/organization batch."""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
sys.path.insert(0, str(APP))

import company_organization_local_write as local_write  # noqa: E402


DEFAULT_DRY_RUN = ROOT / ".runtime/reports/final-company-organization-write-dry-run-20260804"
DEFAULT_MANUAL_SUMMARY = ROOT / ".runtime/reports/company-manual-verification-confirmed-mapping-20260804/confirmed-mapping-import-summary.json"
DEFAULT_OUTPUT = ROOT / ".runtime/reports/company-organization-local-write-20260804"


def guard_url(value: str, allow_test: bool = False) -> str:
    parsed = urlsplit(value)
    database = parsed.path.lstrip("/")
    valid_database = database == "jobradar_local" or (allow_test and "test" in database.lower())
    if (
        parsed.scheme not in {"postgres", "postgresql"}
        or parsed.hostname != "127.0.0.1"
        or parsed.port != 55441
        or not valid_database
    ):
        raise SystemExit("refusing database target outside approved 127.0.0.1:55441 scope")
    return database


def json_dump(path: Path, value) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def csv_dump(path: Path, rows: list[dict]) -> None:
    fields = list(rows[0]) if rows else ["no_records"]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def configure(database_url: str):
    os.environ.update({
        "DATABASE_BACKEND": "postgresql",
        "DATABASE_URL": database_url,
        "DB_POOL_MIN_SIZE": "1",
        "DB_POOL_MAX_SIZE": "1",
        "DB_STATEMENT_TIMEOUT": "300000",
    })
    import db
    import store
    return db, store


def load_backup(path: Path) -> dict:
    payload = json.loads(path.read_text(encoding="utf-8"))
    backup_path = Path(payload["path"])
    marker_path = Path(payload["keep_critical_marker"])
    if (
        not backup_path.is_file()
        or backup_path.stat().st_size <= 0
        or local_write.sha256_file(backup_path) != payload["sha256"]
        or not marker_path.is_file()
        or marker_path.read_text(encoding="utf-8").strip() != "KEEP_CRITICAL"
        or not payload.get("toc_validation_passed")
    ):
        raise local_write.LocalWriteError("backup manifest verification failed")
    return payload


def baseline(connection, store, manual_summary: Path, database: str) -> dict:
    connection.execute("BEGIN TRANSACTION READ ONLY")
    identity = local_write.verify_database_identity(connection, database)
    polluted_ids = local_write.polluted_scope(manual_summary)
    result = {
        "database_identity": identity,
        **local_write.snapshot(connection, store, polluted_ids),
        "polluted_entity_ids": polluted_ids,
        "database_modified_count": 0,
    }
    connection.rollback()
    return result


def run_baseline(args, database: str) -> None:
    db, store = configure(args.database_url)
    output = Path(args.output_dir).resolve()
    output.mkdir(parents=True, exist_ok=True)
    connection = store.conn()
    try:
        result = baseline(connection, store, Path(args.manual_summary), database)
        json_dump(output / "00-pre-write-baseline.json", result)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    finally:
        connection.close()
        db.close_pool()


def run_apply(args, database: str, idempotency_only: bool = False) -> None:
    data = local_write.load_inputs(Path(args.dry_run_dir))
    backup = load_backup(Path(args.backup_manifest))
    polluted_ids = local_write.polluted_scope(Path(args.manual_summary))
    db, store = configure(args.database_url)
    output = Path(args.output_dir).resolve()
    output.mkdir(parents=True, exist_ok=True)
    connection = store.conn()
    try:
        connection.execute("BEGIN ISOLATION LEVEL SERIALIZABLE")
        local_write.verify_database_identity(connection, database)
        result = local_write.apply_batch(
            connection, store, data, backup, polluted_ids,
            expected_database=database,
        )
        if idempotency_only and result["mode"] != "IDEMPOTENT_NOOP":
            raise local_write.LocalWriteError("idempotency run unexpectedly performed writes")
        connection.commit()
        filename = "11-idempotency-result.json" if idempotency_only else "04-transaction-write-result.json"
        json_dump(output / filename, result)
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
        db.close_pool()


def run_rollback_test(args, database: str) -> None:
    if "test" not in database.lower():
        raise SystemExit("rollback-test requires an explicitly named test database")
    db, store = configure(args.database_url)
    connection = store.conn()
    try:
        connection.execute("BEGIN ISOLATION LEVEL SERIALIZABLE")
        local_write.verify_database_identity(connection, database)
        result = local_write.rollback_batch(connection, local_write.BATCH_ID)
        connection.commit()
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
        db.close_pool()


def export_results(args, database: str) -> None:
    db, store = configure(args.database_url)
    output = Path(args.output_dir).resolve()
    output.mkdir(parents=True, exist_ok=True)
    connection = store.conn()
    try:
        connection.execute("BEGIN TRANSACTION READ ONLY")
        local_write.verify_database_identity(connection, database)
        entity_rows = [dict(row) for row in connection.execute(
            """SELECT employer_id,canonical_name,entity_type,enterprise_nature,
                      enterprise_nature_status,enterprise_nature_source_type,
                      enterprise_nature_evidence_id,enterprise_nature_review_batch_id,
                      enterprise_nature_conflict_reason
                 FROM employer_entities
                WHERE enterprise_nature_review_batch_id=? ORDER BY employer_id""",
            (local_write.BATCH_ID,),
        ).fetchall()]
        org_rows = [dict(row) for row in connection.execute(
            "SELECT * FROM recruiting_organizations WHERE review_batch_id=? ORDER BY recruiting_organization_id",
            (local_write.BATCH_ID,),
        ).fetchall()]
        assignment_rows = [dict(row) for row in connection.execute(
            "SELECT * FROM job_subject_assignments WHERE review_batch_id=? ORDER BY assignment_id",
            (local_write.BATCH_ID,),
        ).fetchall()]
        explicit = [row for row in entity_rows if row["enterprise_nature_status"] in local_write.EXPLICIT_STATUSES]
        pending = [row for row in entity_rows if row["enterprise_nature_status"] in local_write.PENDING_STATUSES]
        csv_dump(output / "05-entity-change-result.csv", entity_rows)
        csv_dump(output / "06-recruiting-organization-result.csv", org_rows)
        csv_dump(output / "07-job-assignment-result.csv", assignment_rows)
        csv_dump(output / "08-enterprise-nature-result.csv", explicit)
        csv_dump(output / "09-pending-and-conflict-result.csv", pending)
        polluted_ids = local_write.polluted_scope(Path(args.manual_summary))
        result = {
            **local_write.snapshot(connection, store, polluted_ids),
            "authority_counts": local_write._counts_after(connection),
            "database_modified_count": (
                len(entity_rows) + len(org_rows) + len(assignment_rows)
            ),
        }
        json_dump(output / "13-post-write-counts.json", result)
        connection.rollback()
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    finally:
        connection.close()
        db.close_pool()


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("baseline", "apply", "idempotency", "rollback-test", "export"))
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--dry-run-dir", default=str(DEFAULT_DRY_RUN))
    parser.add_argument("--manual-summary", default=str(DEFAULT_MANUAL_SUMMARY))
    parser.add_argument("--backup-manifest")
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--allow-test-target", action="store_true")
    return parser.parse_args()


def main():
    args = parse_args()
    database = guard_url(
        args.database_url,
        allow_test=args.mode == "rollback-test" or args.allow_test_target,
    )
    if database != "jobradar_local" and not args.allow_test_target and args.mode != "rollback-test":
        raise SystemExit("test target requires --allow-test-target")
    if args.mode == "baseline":
        run_baseline(args, database)
    elif args.mode in {"apply", "idempotency"}:
        if not args.backup_manifest:
            raise SystemExit("--backup-manifest is required")
        run_apply(args, database, idempotency_only=args.mode == "idempotency")
    elif args.mode == "rollback-test":
        run_rollback_test(args, database)
    else:
        export_results(args, database)


if __name__ == "__main__":
    main()
