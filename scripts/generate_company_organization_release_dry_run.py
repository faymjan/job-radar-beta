#!/usr/bin/env python3
"""Generate the minimal-schema review and final company write dry-run packages."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
sys.path.insert(0, str(APP))

import company_organization_release_dry_run as release  # noqa: E402
from db.migrations.postgres import v0026_company_organization_nature as migration  # noqa: E402


OWNERSHIP = ROOT / ".runtime/reports/ownership-normalization-confirmed-20260804"
MANUAL = ROOT / ".runtime/reports/company-manual-verification-confirmed-mapping-20260804"
READINESS = ROOT / ".runtime/reports/release-readiness-and-deployment-20260804"
DEFAULT_SCHEMA_DIR = ROOT / ".runtime/reports/minimal-company-organization-schema-20260804"
DEFAULT_DRY_DIR = ROOT / ".runtime/reports/final-company-organization-write-dry-run-20260804"


def input_paths() -> dict[str, Path]:
    return {
        "ownership_resolution": OWNERSHIP / "02-company-level-evidence-resolution.csv",
        "ownership_conflicts": OWNERSHIP / "06-ownership-conflicts.csv",
        "ownership_coverage": OWNERSHIP / "07-coverage-preview.json",
        "ownership_no_write": OWNERSHIP / "08-no-write-verification.json",
        "manual_entities": MANUAL / "proposed-company-entity-changes.csv",
        "manual_jobs": MANUAL / "proposed-job-organization-remapping.csv",
        "manual_summary": MANUAL / "confirmed-mapping-import-summary.json",
        "five_entity_audit": READINESS / "05-five-entity-reuse-audit.json",
        "south_finance_in_scope": READINESS / "03-south-finance-in-scope.csv",
        "south_finance_outside": READINESS / "03-south-finance-out-of-batch.csv",
        "migration": ROOT / "app/db/migrations/postgres/v0026_company_organization_nature.py",
    }


def guard_url(value: str) -> None:
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"postgres", "postgresql"}
        or parsed.hostname != "127.0.0.1"
        or parsed.port != 55441
        or parsed.path.lstrip("/") != "jobradar_local"
    ):
        raise SystemExit("refusing target outside 127.0.0.1:55441/jobradar_local")


def snapshot(connection) -> dict:
    identity = dict(connection.execute(
        "SELECT current_database() AS database,inet_server_port() AS port"
    ).fetchone())
    read_only = connection.execute("SHOW transaction_read_only").fetchone()[
        "transaction_read_only"
    ]
    if identity != {"database": "jobradar_local", "port": 55441} or read_only != "on":
        raise RuntimeError("formal database read-only identity guard failed")
    table_names = (
        "employer_entities", "company_field_evidence", "employer_aliases",
        "raw_job_source_record", "fusion_source_job_record", "fusion_canonical_jobs",
        "jobs", "job_openings",
    )
    counts = {
        table: int(connection.execute(f"SELECT count(*) AS count FROM {table}").fetchone()["count"])
        for table in table_names
    }
    migrations = connection.execute(
        "SELECT version FROM schema_migrations ORDER BY version"
    ).fetchall()
    columns = [dict(row) for row in connection.execute(
        """SELECT table_name,column_name,data_type,is_nullable,column_default
             FROM information_schema.columns
            WHERE table_schema='public'
              AND table_name IN (
                'employer_entities','company_field_evidence','employer_aliases',
                'raw_job_source_record','fusion_source_job_record',
                'fusion_canonical_jobs','jobs','job_openings'
              )
            ORDER BY table_name,ordinal_position"""
    ).fetchall()]
    return {
        "database_identity": identity,
        "transaction_read_only": read_only,
        "migration_count": len(migrations),
        "latest_migration": migrations[-1]["version"] if migrations else "",
        "table_counts": counts,
        "columns": columns,
    }


def resolve_assignment_lineage(connection, report: dict) -> dict:
    assignments = report["assignments"]
    raw_ids = [row["raw_record_id"] for row in assignments]
    rows = connection.execute(
        """SELECT raw_record_id,source_record_id,canonical_job_id
             FROM fusion_source_job_record
            WHERE raw_record_id = ANY(?)
            ORDER BY raw_record_id,source_record_id""",
        (raw_ids,),
    ).fetchall()
    by_raw = {}
    duplicates = set()
    for row in rows:
        raw_id = row["raw_record_id"]
        if raw_id in by_raw:
            duplicates.add(raw_id)
        by_raw[raw_id] = dict(row)
    missing = sorted(set(raw_ids) - set(by_raw))
    if missing or duplicates:
        raise RuntimeError(
            f"assignment fusion lineage is not one-to-one: missing={missing} "
            f"duplicates={sorted(duplicates)}"
        )
    for assignment in assignments:
        lineage = by_raw[assignment["raw_record_id"]]
        assignment["source_record_id"] = lineage["source_record_id"]
        assignment["fusion_canonical_job_id"] = lineage["canonical_job_id"]
    report["gates"]["checks"]["source_canonical_root_lineage_missing"] = sum(
        not row["raw_record_id"] or not row["source_record_id"]
        or not row["fusion_canonical_job_id"] or not row["canonical_job_id"]
        or not row["root_job_id"]
        for row in assignments
    )
    report["gates"]["blockers"] = [
        key for key, value in report["gates"]["checks"].items() if value
    ]
    report["gates"]["passed"] = not report["gates"]["blockers"]
    if not report["gates"]["passed"]:
        raise RuntimeError(f"assignment lineage gate failed: {report['gates']}")
    return {
        "raw_record_count": len(set(raw_ids)),
        "source_record_count": len({row["source_record_id"] for row in assignments}),
        "fusion_canonical_job_count": len({row["fusion_canonical_job_id"] for row in assignments}),
    }


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--schema-output-dir", default=str(DEFAULT_SCHEMA_DIR))
    parser.add_argument("--dry-run-output-dir", default=str(DEFAULT_DRY_DIR))
    return parser.parse_args()


def main() -> None:
    options = parse_args()
    guard_url(options.database_url)
    paths = input_paths()
    missing = [str(path) for path in paths.values() if not path.is_file()]
    if missing:
        raise SystemExit("missing frozen input(s): " + ", ".join(missing))
    if "v0026_company_organization_nature" not in __import__(
        "db.migrations.postgres", fromlist=["MIGRATIONS"]
    ).MIGRATIONS:
        raise SystemExit("formal migration registration guard failed")

    os.environ.update({
        "DATABASE_BACKEND": "postgresql",
        "DATABASE_URL": options.database_url,
        "DB_POOL_MIN_SIZE": "1",
        "DB_POOL_MAX_SIZE": "1",
        "DB_STATEMENT_TIMEOUT": "180000",
    })
    import db
    import store

    connection = store.conn()
    try:
        connection.execute("BEGIN TRANSACTION READ ONLY")
        before = snapshot(connection)
        report = release.build_dry_run(paths, before)
        lineage = resolve_assignment_lineage(connection, report)
        after = snapshot(connection)
        if before != after:
            raise RuntimeError("formal database changed during read-only generation")
        release.write_report_packages(
            report,
            Path(options.schema_output_dir).expanduser().resolve(),
            Path(options.dry_run_output_dir).expanduser().resolve(),
            migration.checksum(),
        )
        print(json.dumps({
            "status": "SCHEMA_AND_FINAL_WRITE_DRY_RUN_COMPLETE",
            "review_batch_id": release.BATCH_ID,
            "counts": report["counts"],
            "gates": report["gates"],
            "assignment_lineage": lineage,
            "migration_registered": True,
            "migration_applied_count": 0,
            "database_modified_count": 0,
        }, ensure_ascii=False, indent=2))
    finally:
        connection.rollback()
        connection.close()
        db.close_pool()


if __name__ == "__main__":
    main()
