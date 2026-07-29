#!/usr/bin/env python3
"""Validate the missing-year deadline P0 rows against a guarded test database."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "app"))
FULL_REFRESH_DATABASE = "jobradar_full_refresh_20260730_test"


def guarded_target(database_url: str) -> str:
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL", ""))
    parser.add_argument(
        "--input",
        type=Path,
        default=ROOT / "reports/phase1-fresh-p0/phase1_status_parse_p0_20260729.json",
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not args.database_url:
        raise SystemExit("--database-url is required")
    expected_database = guarded_target(args.database_url)

    evidence = json.loads(args.input.read_text(encoding="utf-8"))
    expected = {str(row["jobId"]): row for row in evidence.get("rows", [])}
    if len(expected) != int(evidence.get("count") or 0):
        raise RuntimeError("evidence count does not match unique job IDs")

    os.environ.update({"DATABASE_BACKEND": "postgresql", "DATABASE_URL": args.database_url})
    import store

    parsed = urlsplit(args.database_url)
    psql = [
        "psql", "-h", parsed.hostname or "", "-p", str(parsed.port or ""),
        "-U", unquote(parsed.username or ""), "-d", expected_database,
        "-X", "-A", "-t", "-v", "ON_ERROR_STOP=1", "-c",
    ]

    def query_json(sql: str):
        completed = subprocess.run(
            psql + [sql], check=True, capture_output=True, text=True,
        )
        return json.loads(completed.stdout.strip())

    identity = query_json(
        "SELECT json_build_object('database',current_database(),"
        "'port',inet_server_port())"
    )
    if identity != {"database": expected_database, "port": 55441}:
        raise RuntimeError(f"database identity mismatch: {identity}")

    expected_json = json.dumps(list(expected), ensure_ascii=True)
    evidence_cte = (
        "expected AS (SELECT jsonb_array_elements_text('" + expected_json +
        "'::jsonb) job_id)"
    )
    actual_rows = query_json(
        "WITH " + evidence_cte + " SELECT COALESCE(json_agg(row_to_json(result)),"
        "'[]'::json) FROM (SELECT expected.job_id,j.deadline_status,j.deadline_at,"
        "j.deadline_raw,j.apply_url FROM expected LEFT JOIN jobs j USING(job_id) "
        "ORDER BY expected.job_id) result"
    )
    visibility_rows = query_json(
        store._opportunity_cte(hybrid=True) + ", " + evidence_cte +
        " SELECT COALESCE(json_agg(row_to_json(result)),'[]'::json) FROM ("
        "SELECT expected.job_id,CASE "
        "WHEN EXISTS(SELECT 1 FROM opportunities visible "
        "WHERE visible.job_id=expected.job_id) THEN 'DIRECT_PUBLIC_TARGET' "
        "WHEN EXISTS(SELECT 1 FROM opportunities visible "
        "WHERE visible.root_job_id=expected.job_id) THEN 'PUBLIC_VIA_SPLIT_OPENING' "
        "WHEN EXISTS(SELECT 1 FROM confirmed_job_members member "
        "JOIN canonical_job_representatives representative USING(canonical_job_id) "
        "JOIN opportunities visible ON visible.root_job_id=representative.job_id "
        "WHERE member.job_id=expected.job_id) THEN 'PUBLIC_VIA_CANONICAL_REPRESENTATIVE' "
        "WHEN EXISTS(SELECT 1 FROM base_opportunities base "
        "WHERE base.root_job_id=expected.job_id) "
        "THEN 'NOT_PUBLIC_HYBRID_SUPPRESSED_WITHOUT_REPRESENTATIVE' "
        "WHEN EXISTS(SELECT 1 FROM company_migration_job_baselines baseline "
        "JOIN company_source_migrations migration ON migration.company_id=baseline.company_id "
        "WHERE baseline.job_id=expected.job_id AND baseline.was_legacy_present=0 "
        "AND migration.migration_state NOT IN "
        "('OFFICIAL_PRIMARY','FALLBACK_ACTIVE','ROLLBACK_REQUIRED')) "
        "THEN 'NOT_PUBLIC_MIGRATION_GUARD' "
        "ELSE 'NOT_PUBLIC_GOVERNANCE_ONLY_STRUCTURE' END public_visibility "
        "FROM expected ORDER BY expected.job_id"
        ") result"
    )
    actual = {str(row["job_id"]): row for row in actual_rows if row["deadline_status"]}
    visibility = {str(row["job_id"]): row["public_visibility"]
                  for row in visibility_rows}
    details = []
    missing = []
    violations = []
    visible_count = 0
    apply_available_count = 0
    for job_id, expected_row in expected.items():
        row = actual.get(job_id)
        if row is None:
            missing.append(job_id)
            continue
        public_visibility = visibility.get(job_id, "NOT_PUBLIC")
        visible = public_visibility.startswith("PUBLIC_") or public_visibility == "DIRECT_PUBLIC_TARGET"
        apply_available = bool(str(row.get("apply_url") or "").strip())
        visible_count += int(visible)
        apply_available_count += int(apply_available)
        if row.get("deadline_status") != "UNKNOWN":
            violations.append({"jobId": job_id, "reason": "not_unknown"})
        details.append({
            "jobId": job_id,
            "severityAfterValidation": "P1",
            "openingStatus": row.get("deadline_status") or "UNKNOWN",
            "publicVisibility": public_visibility,
            "statusVisibilityImpact": "NO_VISIBILITY_FILTER_EFFECT",
            "deadlineRaw": row.get("deadline_raw") or expected_row.get("deadlineRaw"),
            "deadlineAt": row.get("deadline_at"),
            "applicationLinkAvailable": apply_available,
            "conservativeAction": "retain_visible_or_canonical_representative_and_queue_confirmation",
        })

    unsafe_visibility = [
        job_id for job_id, value in visibility.items()
        if value == "NOT_PUBLIC_HYBRID_SUPPRESSED_WITHOUT_REPRESENTATIVE"
    ]
    payload = {
        "status": "PASS" if not missing and not violations and not unsafe_visibility else "FAIL",
        "classificationAfterValidation": "P1_SOURCE_CONFIRMATION",
        "database": identity,
        "inputRows": len(expected),
        "databaseRows": len(actual),
        "unknownStatusRows": sum(
            1 for row in actual.values() if row.get("deadline_status") == "UNKNOWN"
        ),
        "publiclyRepresentedRows": visible_count,
        "notPublicRows": len(actual) - visible_count,
        "visibilityClasses": {
            value: sum(1 for current in visibility.values() if current == value)
            for value in sorted(set(visibility.values()))
        },
        "applicationLinkAvailable": apply_available_count,
        "applicationLinkMissing": len(actual) - apply_available_count,
        "unsafeVisibilityJobIds": unsafe_visibility,
        "conclusion": (
            "missing-year UNKNOWN changes the exact OPEN bucket and label only; "
            "the public opportunity CTE has no UNKNOWN exclusion. Source-aware "
            "year confirmation remains P1 and must not infer expiry."
        ),
        "missingJobIds": missing,
        "violations": violations,
        "rows": details,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({key: value for key, value in payload.items() if key != "rows"},
                     ensure_ascii=False, indent=2, default=str))
    return 0 if payload["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
