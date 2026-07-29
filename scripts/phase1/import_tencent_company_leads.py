#!/usr/bin/env python3
"""Import the validated Tencent company-lead export through the app pipeline."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "app"))
FULL_REFRESH_DATABASE = "jobradar_full_refresh_20260730_test"


def guarded_target(database_url):
    parsed = urlsplit(database_url)
    database = unquote(parsed.path.rsplit("/", 1)[-1]).strip()
    if parsed.scheme not in ("postgres", "postgresql"):
        raise SystemExit("PostgreSQL is required")
    if parsed.hostname != "127.0.0.1" or parsed.port != 55441:
        raise SystemExit("refusing target outside 127.0.0.1:55441")
    if database != FULL_REFRESH_DATABASE:
        raise SystemExit(
            f"refusing database outside frozen full-refresh scope: {database}")
    return database


def scalar(connection, sql, params=()):
    row = connection.execute(sql, params).fetchone()
    return list(row.values())[0] if row else None


def database_counts(connection):
    return {
        "jobs": int(scalar(connection, "SELECT COUNT(*) FROM jobs") or 0),
        "canonicalJobs": int(scalar(
            connection, "SELECT COUNT(*) FROM fusion_canonical_jobs") or 0),
        "canonicalLinks": int(scalar(
            connection, "SELECT COUNT(*) FROM fusion_source_job_record") or 0),
        "activeCompanyLeads": int(scalar(
            connection,
            "SELECT COUNT(*) FROM source_company_leads "
            "WHERE source_id=? AND active=1",
            ("td27_delivery",),
        ) or 0),
    }


def read_validated_export(path):
    payload_rows = [[
        "企业名称", "行业", "企业性质", "批次", "届次", "网申地址", "招聘状态",
    ]]
    expected_keys = set()
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for line_number, row in enumerate(csv.reader(handle, delimiter="\t"), start=1):
            if len(row) != 10:
                raise SystemExit(
                    f"invalid validated export row {line_number}: expected 10 columns, got {len(row)}")
            source_id, lead_key, company, industry, nature, batch, cohort, url, instruction, status = row
            if source_id != "td27_delivery":
                raise SystemExit(f"unexpected source_id at row {line_number}: {source_id}")
            if not lead_key or lead_key in expected_keys:
                raise SystemExit(f"missing or duplicate lead_key at row {line_number}")
            expected_keys.add(lead_key)
            payload_rows.append([
                company, industry, nature, batch, cohort, url or instruction, status,
            ])
    return {"rows": payload_rows}, expected_keys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL", ""))
    parser.add_argument("--input", required=True)
    parser.add_argument("--expected-sha256", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    if not args.database_url:
        raise SystemExit("--database-url is required")
    expected_database = guarded_target(args.database_url)

    input_path = Path(args.input)
    digest = hashlib.sha256(input_path.read_bytes()).hexdigest()
    if digest != args.expected_sha256.lower():
        raise SystemExit(f"input SHA-256 mismatch: {digest}")
    payload, expected_keys = read_validated_export(input_path)

    os.environ.update({
        "DATABASE_BACKEND": "postgresql",
        "DATABASE_URL": args.database_url,
    })
    os.environ.setdefault("JOBRADAR_DATA_DIR", "/private/tmp/jobradar-company-leads-test")

    import db
    import store
    import tasks
    from collectors import parse_company_leads
    from db.migrations.runner import apply_migrations, migration_status

    parsed = parse_company_leads(payload, "td27_delivery")
    parsed_keys = {item["lead_key"] for item in parsed}
    if parsed_keys != expected_keys:
        raise RuntimeError(
            f"stable lead key mismatch: expected={len(expected_keys)} parsed={len(parsed_keys)}")

    connection = store.conn()
    identity = dict(connection.execute(
        "SELECT current_database() database,inet_server_port() port"
    ).fetchone())
    if identity != {"database": expected_database, "port": 55441}:
        raise RuntimeError(f"database identity mismatch: {identity}")
    applied_now = apply_migrations(connection)
    before = database_counts(connection)
    connection.close()

    runs = []
    for run_number in (1, 2):
        result = tasks.import_authorized_source_payload(
            "td27_delivery", payload, origin="phase1_test_validated_export",
            normalize_openings=False,
        )
        runs.append({"run": run_number, **result})

    connection = store.conn()
    after = database_counts(connection)
    ledger = migration_status(connection)
    active_keys = {
        row["lead_key"] for row in connection.execute(
            "SELECT lead_key FROM source_company_leads "
            "WHERE source_id=? AND active=1", ("td27_delivery",)
        ).fetchall()
    }
    connection.close()
    db.close_pool()

    if active_keys != expected_keys:
        raise RuntimeError(
            f"persisted lead key mismatch: expected={len(expected_keys)} active={len(active_keys)}")
    if before["jobs"] != after["jobs"]:
        raise RuntimeError("company-lead import changed jobs total")
    if before["canonicalJobs"] != after["canonicalJobs"]:
        raise RuntimeError("company-lead import changed canonical jobs total")
    if before["canonicalLinks"] != after["canonicalLinks"]:
        raise RuntimeError("company-lead import changed canonical links total")
    if runs[1]["new"] or runs[1]["changed"]:
        raise RuntimeError(f"second import was not idempotent: {runs[1]}")
    if any(item["state"] != "APPLIED" for item in ledger):
        raise RuntimeError("migration state is not fully APPLIED")

    report = {
        "status": "PERSISTED_THROUGH_APPLICATION_PIPELINE",
        "database": identity,
        "sourceId": "td27_delivery",
        "input": {
            "path": str(input_path),
            "sha256": digest,
            "stableLeadCount": len(expected_keys),
        },
        "migrationsAppliedNow": applied_now,
        "latestMigration": ledger[-1],
        "before": before,
        "runs": runs,
        "after": after,
        "idempotent": True,
        "atomicJobImpact": 0,
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    raise SystemExit(main())
