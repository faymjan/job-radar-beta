#!/usr/bin/env python3
"""Finalize the already-imported phase1 fresh batch in a guarded test database."""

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


def scalar(connection, sql, params=()):
    row = connection.execute(sql, params).fetchone()
    return list(row.values())[0] if row else None


def counts(connection):
    return {
        "jobs": int(scalar(connection, "SELECT COUNT(*) FROM jobs") or 0),
        "sourceRecords": int(scalar(
            connection, "SELECT COUNT(*) FROM job_source_records") or 0),
        "canonicalJobs": int(scalar(
            connection, "SELECT COUNT(*) FROM fusion_canonical_jobs") or 0),
        "canonicalLinks": int(scalar(
            connection, "SELECT COUNT(*) FROM fusion_source_job_record") or 0),
        "companySummaries": int(scalar(
            connection, "SELECT COUNT(*) FROM company_public_summaries") or 0),
        "employers": int(scalar(
            connection, "SELECT COUNT(*) FROM employer_entities") or 0),
        "exactOpen": int(scalar(
            connection, "SELECT COUNT(*) FROM jobs WHERE deadline_status='OPEN'") or 0),
    }


def compact_backfill(result):
    return {key: value for key, value in result.items()
            if key not in ("changes", "assessments")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL", ""))
    parser.add_argument("--output", required=True)
    parser.add_argument("--fusion-report-dir", required=True)
    args = parser.parse_args()
    if not args.database_url:
        raise SystemExit("--database-url is required")
    expected_database = guarded_target(args.database_url)

    os.environ.update({
        "DATABASE_BACKEND": "postgresql",
        "DATABASE_URL": args.database_url,
    })
    os.environ.setdefault("DB_STATEMENT_TIMEOUT", "600000")
    os.environ.setdefault("JOBRADAR_DATA_DIR", "/private/tmp/jobradar-phase1-fresh-test")

    import company_public_quality
    import data_fusion
    import db
    import hybrid_jobs
    import store
    from db.migrations.runner import apply_migrations, migration_status

    identity_connection = db.get_connection()
    try:
        identity = dict(identity_connection.execute(
            "SELECT current_database() database,inet_server_port() port"
        ).fetchone())
        if identity != {"database": expected_database, "port": 55441}:
            raise RuntimeError(f"database identity mismatch: {identity}")
        applied_now = apply_migrations(identity_connection)
        migration_result = migration_status(identity_connection)
    finally:
        identity_connection.close()

    connection = store.conn()
    before = counts(connection)
    connection.close()

    fusion = data_fusion.run_fusion(
        company_limit=0, job_limit=0, report_dir=args.fusion_report_dir)
    deadlines = store.recompute_deadlines()
    initial_summaries = store.refresh_company_public_summaries(limit=0)

    connection = store.conn()
    quality = company_public_quality.backfill(
        connection, execute=True, now=store.now_iso(),
        bump_generation=store.bump_catalog_data_generation)
    connection.close()
    connection = store.conn()
    initial_tiers = company_public_quality.backfill_public_tiers(
        connection, execute=True, now=store.now_iso(),
        bump_generation=store.bump_catalog_data_generation)
    connection.close()

    # Public-summary eligibility reads company tiers, while tier evidence reads
    # summaries. Resolve that bounded dependency in one run and prove the
    # resulting fixed point instead of requiring a second operator run.
    summaries = store.refresh_company_public_summaries(limit=0)
    connection = store.conn()
    tiers = company_public_quality.backfill_public_tiers(
        connection, execute=True, now=store.now_iso(),
        bump_generation=store.bump_catalog_data_generation)
    tier_rerun = company_public_quality.backfill_public_tiers(
        connection, execute=False, now=store.now_iso())
    connection.close()
    if tier_rerun["changedTotal"]:
        raise RuntimeError(
            f"company tier fixed point not reached: {tier_rerun['changedTotal']}")

    ranking, ranking_total, _, _ = store.list_companies(
        "phase1-fresh-finalize-audit", page=1, page_size=50,
        sort="quality", hybrid=True)
    connection = store.conn()
    after = counts(connection)
    protected = {
        row["source_id"]: int(row["count"])
        for row in connection.execute("""SELECT source_id,COUNT(*) count
            FROM job_source_records
            WHERE source_id IN ('fs24','wps_summary','wps_foreign_june','wps_foreign_july')
            GROUP BY source_id ORDER BY source_id""").fetchall()
    }
    integrity = {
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
    }
    connection.close()
    hybrid = {
        "confirmedProductionJobs": hybrid_jobs._count_confirmed_production_jobs(),
        "possibleMatches": hybrid_jobs._count_possible_matches(),
        "incomplete": hybrid_jobs._count_incomplete(),
        "unknownEligibility": hybrid_jobs._count_unknown_eligibility(),
        "closed": hybrid_jobs._count_closed(),
    }
    db.close_pool()

    if protected.get("fs24") != 3304:
        raise RuntimeError(f"fs24 LKG changed: {protected.get('fs24')}")
    if any(integrity.values()):
        raise RuntimeError(f"integrity failure: {integrity}")
    if any(item["state"] != "APPLIED" for item in migration_result):
        raise RuntimeError("migration state is not fully APPLIED")

    payload = {
        "status": "PHASE1_FRESH_DATA_P0_FIXED",
        "database": identity,
        "migrations": {
            "appliedNow": applied_now,
            "latest": migration_result[-1],
            "allApplied": True,
        },
        "beforeFinalize": before,
        "afterFinalize": after,
        "canonical": {
            "raw": fusion.get("raw"),
            "pilot": fusion.get("pilot"),
            "protectedJobsBefore": fusion.get("protectedJobsBefore"),
            "protectedJobsAfter": fusion.get("protectedJobsAfter"),
        },
        "deadlinesRecomputed": deadlines,
        "hybrid": hybrid,
        "initialCompanySummaries": initial_summaries,
        "companySummaries": summaries,
        "companyQuality": compact_backfill(quality),
        "initialCompanyTiers": compact_backfill(initial_tiers),
        "companyTiers": compact_backfill(tiers),
        "companyTierSafeRerunChangedTotal": tier_rerun["changedTotal"],
        "ranking": {
            "publicCompanyTotal": ranking_total,
            "top50Count": len(ranking),
            "top50CompanyKeys": [item["company_key"] for item in ranking],
        },
        "restrictedSourceRecords": protected,
        "integrity": integrity,
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    raise SystemExit(main())
