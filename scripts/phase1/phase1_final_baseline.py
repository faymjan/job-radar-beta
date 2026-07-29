#!/usr/bin/env python3
"""Write the complete post-refresh baseline for the phase1 test database."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "app"))


def guarded_target(database_url):
    parsed = urlsplit(database_url)
    database = unquote(parsed.path.rsplit("/", 1)[-1]).strip()
    if parsed.scheme not in ("postgres", "postgresql"):
        raise SystemExit("PostgreSQL is required")
    if parsed.hostname != "127.0.0.1" or parsed.port != 55441:
        raise SystemExit("refusing target outside 127.0.0.1:55441")
    if "test" not in database.lower() or database == "jobradar_local":
        raise SystemExit("refusing non-test database")
    return database


def rows(connection, sql, params=()):
    return [dict(row) for row in connection.execute(sql, params).fetchall()]


def scalar(connection, sql, params=()):
    row = connection.execute(sql, params).fetchone()
    return list(row.values())[0] if row else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL", ""))
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    if not args.database_url:
        raise SystemExit("--database-url is required")
    expected_database = guarded_target(args.database_url)

    os.environ.update({
        "DATABASE_BACKEND": "postgresql",
        "DATABASE_URL": args.database_url,
    })
    os.environ.setdefault("JOBRADAR_DATA_DIR", "/private/tmp/jobradar-phase1-baseline-test")

    import db
    import hybrid_jobs
    import store

    connection = store.conn()
    try:
        identity = dict(connection.execute(
            "SELECT current_database() database,inet_server_port() port"
        ).fetchone())
        if identity != {"database": expected_database, "port": 55441}:
            raise RuntimeError(f"database identity mismatch: {identity}")
        table_counts = {}
        for table in (
            "jobs", "job_source_records", "job_source_occurrences",
            "raw_job_source_record", "fusion_source_job_record",
            "fusion_canonical_jobs", "employer_entities",
            "company_public_summaries", "company_public_tier_audit",
            "company_public_profile_evidence",
            "company_field_evidence", "source_import_batches",
            "source_documents", "source_sheets", "source_monitor_runs",
            "source_sheet_runs", "source_sheet_snapshots",
            "source_sheet_snapshot_records", "source_monitor_alerts",
        ):
            table_counts[table] = int(scalar(
                connection, f"SELECT COUNT(*) FROM {table}") or 0)
        payload = {
            "generatedAt": store.now_iso(),
            "database": identity,
            "tableCounts": table_counts,
            "deadlineStatus": rows(connection, """SELECT deadline_status,COUNT(*) count
                FROM jobs GROUP BY deadline_status ORDER BY deadline_status"""),
            "sourceRecords": rows(connection, """SELECT source_id,COUNT(*) records,
                COUNT(DISTINCT job_id) unique_jobs FROM job_source_records
                GROUP BY source_id ORDER BY source_id"""),
            "sourceStatus": rows(connection, """SELECT source_id,state,capability,
                consecutive_failures,job_count,last_success_at,last_attempt_at,
                last_successful_snapshot_at,snapshot_tag,updated_at
                FROM source_status ORDER BY source_id"""),
            "summarySources": rows(connection, """SELECT summary_source,
                verification_status,COUNT(*) count FROM company_public_summaries
                GROUP BY summary_source,verification_status
                ORDER BY summary_source,verification_status"""),
            "publicTiers": rows(connection, """SELECT public_tier,
                public_tier_rule_version,COUNT(*) count FROM employer_entities
                GROUP BY public_tier,public_tier_rule_version
                ORDER BY public_tier,public_tier_rule_version"""),
            "hybrid": {
                "confirmedProductionJobs": hybrid_jobs._count_confirmed_production_jobs(),
                "possibleMatches": hybrid_jobs._count_possible_matches(),
                "incomplete": hybrid_jobs._count_incomplete(),
                "unknownEligibility": hybrid_jobs._count_unknown_eligibility(),
                "closed": hybrid_jobs._count_closed(),
            },
            "integrity": {
                "jobSourceOrphans": int(scalar(connection, """SELECT COUNT(*)
                    FROM job_source_records source LEFT JOIN jobs job USING(job_id)
                    WHERE job.job_id IS NULL""") or 0),
                "fusionSourceOrphans": int(scalar(connection, """SELECT COUNT(*)
                    FROM fusion_source_job_record source
                    LEFT JOIN fusion_canonical_jobs canonical USING(canonical_job_id)
                    WHERE source.canonical_job_id IS NOT NULL
                      AND canonical.canonical_job_id IS NULL""") or 0),
                "sourceRecordKeyDuplicateGroups": int(scalar(connection, """SELECT COUNT(*)
                    FROM (SELECT source_id,source_record_key FROM job_source_records
                    WHERE source_record_key IS NOT NULL AND source_record_key<>''
                    GROUP BY source_id,source_record_key HAVING COUNT(*)>1) duplicate""") or 0),
            },
            "restrictedSourceProtection": rows(connection, """SELECT status.source_id,
                status.state,status.job_count,COUNT(records.job_id) stored_records
                FROM source_status status LEFT JOIN job_source_records records
                  ON records.source_id=status.source_id
                WHERE status.source_id IN ('fs24','wps_summary','wps_foreign_june',
                                           'wps_foreign_july')
                GROUP BY status.source_id,status.state,status.job_count
                ORDER BY status.source_id"""),
            "migrations": rows(connection, """SELECT version,name,checksum,applied_at
                FROM schema_migrations ORDER BY version"""),
            "companyRankingSample": rows(connection, """SELECT canonical_name,
                public_tier,profile_completeness_score,source_reliability_score
                FROM employer_entities WHERE public_tier IN ('A','B','C')
                ORDER BY public_tier,source_reliability_score DESC,
                         profile_completeness_score DESC,canonical_name LIMIT 50"""),
        }
    finally:
        connection.close()
        db.close_pool()

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    raise SystemExit(main())
