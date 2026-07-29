#!/usr/bin/env python3
"""Write the complete post-refresh baseline for the phase1 test database."""

from __future__ import annotations

import argparse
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


def rows(connection, sql, params=()):
    return [dict(row) for row in connection.execute(sql, params).fetchall()]


def scalar(connection, sql, params=()):
    row = connection.execute(sql, params).fetchone()
    return list(row.values())[0] if row else None


def load_artifact(path):
    artifact_path = Path(path)
    raw = artifact_path.read_bytes()
    return json.loads(raw.decode("utf-8")), {
        "path": str(artifact_path.relative_to(ROOT)),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def delta(before, after):
    return {
        key: int(after.get(key, 0)) - int(before.get(key, 0))
        for key in sorted(set(before) | set(after))
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL", ""))
    parser.add_argument("--output", required=True)
    parser.add_argument("--pre-import-baseline", default=str(
        ROOT / "scripts/phase1/phase1_baseline.json"))
    parser.add_argument("--refresh-checkpoint", default=str(
        ROOT / "reports/phase1_fresh_p0_checkpoint.json"))
    parser.add_argument("--conversion-waterfall", default=str(
        ROOT / "reports/phase1-fresh-p0/phase1_conversion_waterfall_20260729.json"))
    parser.add_argument("--open-delta", default=str(
        ROOT / "reports/phase1_fresh_open_delta_20260729.json"))
    parser.add_argument("--tencent-classification", default=str(
        ROOT / "reports/phase1_tencent_empty_sheet_classification_20260729.json"))
    parser.add_argument("--monitoring-validation", default=str(
        ROOT / "reports/phase1_source_monitoring_validation_20260729.json"))
    args = parser.parse_args()
    if not args.database_url:
        raise SystemExit("--database-url is required")
    expected_database = guarded_target(args.database_url)

    os.environ.update({
        "DATABASE_BACKEND": "postgresql",
        "DATABASE_URL": args.database_url,
    })
    os.environ.setdefault("JOBRADAR_DATA_DIR", "/private/tmp/jobradar-phase1-baseline-test")

    artifacts = {}
    evidence = {}
    for key, path in (
        ("preImport", args.pre_import_baseline),
        ("refreshCheckpoint", args.refresh_checkpoint),
        ("conversionWaterfall", args.conversion_waterfall),
        ("openDelta", args.open_delta),
        ("tencentSheetClassification", args.tencent_classification),
        ("monitoringValidation", args.monitoring_validation),
    ):
        artifacts[key], evidence[key] = load_artifact(path)

    import db
    import hybrid_jobs
    import store
    from db.migrations.runner import migration_status

    connection = store.conn()
    try:
        identity = dict(connection.execute(
            "SELECT current_database() database,inet_server_port() port"
        ).fetchone())
        if identity != {"database": expected_database, "port": 55441}:
            raise RuntimeError(f"database identity mismatch: {identity}")
        checkpoint = artifacts["refreshCheckpoint"]
        open_delta = artifacts["openDelta"]
        sheet_classification = artifacts["tencentSheetClassification"]
        monitoring_validation = artifacts["monitoringValidation"]
        for artifact_name, artifact_database in (
            ("preImport", artifacts["preImport"].get("database")),
            ("refreshCheckpoint", (checkpoint.get("database") or {}).get("database")),
            ("conversionWaterfall", artifacts["conversionWaterfall"].get("database")),
            ("monitoringValidation", (monitoring_validation.get("database") or {}).get("database")),
        ):
            if artifact_database != expected_database:
                raise RuntimeError(
                    f"{artifact_name} database mismatch: {artifact_database}")
        if checkpoint.get("status") != "PHASE1_FRESH_DATA_P0_FIXED":
            raise RuntimeError("fresh refresh checkpoint is not fixed")
        if monitoring_validation.get("status") != "PASS" or not all(
                monitoring_validation.get("checks", {}).values()):
            raise RuntimeError("source monitoring validation is incomplete")
        table_counts = {}
        for table in (
            "jobs", "job_openings", "job_source_records", "job_source_occurrences",
            "raw_job_source_record", "fusion_source_job_record",
            "fusion_canonical_jobs", "employer_entities",
            "company_public_summaries", "company_public_tier_audit",
            "company_public_profile_evidence",
            "company_field_evidence", "source_company_leads",
            "source_discovery_candidates", "company_source_assets",
            "source_import_batches",
            "source_documents", "source_sheets", "source_monitor_runs",
            "source_sheet_runs", "source_sheet_snapshots",
            "source_sheet_snapshot_records", "source_monitor_alerts",
            "source_monitor_idempotency", "source_monitor_stage_events",
        ):
            table_counts[table] = int(scalar(
                connection, f"SELECT COUNT(*) FROM {table}") or 0)
        hybrid_comparison = hybrid_jobs.comparison(page_size=1)
        hybrid_comparison.pop("newVisibleRows", None)
        hybrid_comparison.pop("removedRows", None)
        migration_result = migration_status(connection)
        if not migration_result or any(
                item["state"] != "APPLIED" for item in migration_result):
            raise RuntimeError("migration runner reports a non-APPLIED migration")
        integrity = {
            "jobSourceOrphans": int(scalar(connection, """SELECT COUNT(*)
                FROM job_source_records source LEFT JOIN jobs job USING(job_id)
                WHERE job.job_id IS NULL""") or 0),
            "fusionSourceOrphans": int(scalar(connection, """SELECT COUNT(*)
                FROM fusion_source_job_record source
                LEFT JOIN fusion_canonical_jobs canonical USING(canonical_job_id)
                WHERE source.canonical_job_id IS NOT NULL
                  AND canonical.canonical_job_id IS NULL""") or 0),
            "monitorRunOrphans": int(scalar(connection, """SELECT COUNT(*)
                FROM source_sheet_runs sheet_run
                LEFT JOIN source_monitor_runs run USING(run_id)
                LEFT JOIN source_sheets sheet USING(sheet_key)
                WHERE run.run_id IS NULL OR sheet.sheet_key IS NULL""") or 0),
            "monitorSnapshotOrphans": int(scalar(connection, """SELECT COUNT(*)
                FROM source_sheet_snapshot_records record
                LEFT JOIN source_sheet_snapshots snapshot USING(snapshot_id)
                WHERE snapshot.snapshot_id IS NULL""") or 0),
            "monitorIdempotencyOrphans": int(scalar(connection, """SELECT COUNT(*)
                FROM source_monitor_idempotency claim
                LEFT JOIN source_monitor_runs run
                  ON run.run_id=claim.authority_run_id
                WHERE run.run_id IS NULL""") or 0),
            "monitorStageEventOrphans": int(scalar(connection, """SELECT COUNT(*)
                FROM source_monitor_stage_events event
                LEFT JOIN source_monitor_runs run USING(run_id)
                LEFT JOIN source_sheet_runs sheet_run
                  ON sheet_run.sheet_run_id=event.sheet_run_id
                LEFT JOIN source_sheets sheet
                  ON sheet.sheet_key=event.sheet_key
                WHERE run.run_id IS NULL
                   OR (event.sheet_run_id IS NOT NULL AND sheet_run.sheet_run_id IS NULL)
                   OR (event.sheet_key IS NOT NULL AND sheet.sheet_key IS NULL)""") or 0),
            "sourceRecordKeyDuplicateGroups": int(scalar(connection, """SELECT COUNT(*)
                FROM (SELECT source_id,source_record_key FROM job_source_records
                WHERE source_record_key IS NOT NULL AND source_record_key<>''
                GROUP BY source_id,source_record_key HAVING COUNT(*)>1) duplicate""") or 0),
            "activeOccurrenceDuplicateGroups": int(scalar(connection, """SELECT COUNT(*)
                FROM (SELECT source_id,source_job_key FROM job_source_occurrences
                WHERE active=1 GROUP BY source_id,source_job_key
                HAVING COUNT(*)>1) duplicate""") or 0),
            "companyLeadKeyDuplicateGroups": int(scalar(connection, """SELECT COUNT(*)
                FROM (SELECT source_id,lead_key FROM source_company_leads
                GROUP BY source_id,lead_key HAVING COUNT(*)>1) duplicate""") or 0),
            "snapshotBusinessKeyDuplicateGroups": int(scalar(connection, """SELECT COUNT(*)
                FROM (SELECT snapshot_id,stable_record_key
                FROM source_sheet_snapshot_records
                GROUP BY snapshot_id,stable_record_key HAVING COUNT(*)>1) duplicate""") or 0),
            "rowIndexBasedStableKeys": int(scalar(connection, """SELECT COUNT(*)
                FROM source_sheet_snapshot_records
                WHERE stable_record_key LIKE 'row:%'
                   OR stable_record_key LIKE '%row_index%'""") or 0),
        }
        if any(integrity.values()):
            raise RuntimeError(f"baseline integrity failure: {integrity}")

        pre_global = artifacts["preImport"]["global"]
        before_import = {
            "jobs": int(pre_global["jobs"]),
            "sourceRecords": int(pre_global["job_source_records"]),
            "canonicalJobs": int(pre_global["fusion_canonical_jobs"]),
            "companySummaries": int(pre_global["company_public_summaries"]),
            "exactOpen": int(open_delta["beforeExactOpen"]),
            "fs24Lkg": int(artifacts["preImport"]["source_rows"]["fs24"]),
        }
        after_import = {
            "jobs": table_counts["jobs"],
            "sourceRecords": table_counts["job_source_records"],
            "canonicalJobs": table_counts["fusion_canonical_jobs"],
            "companySummaries": table_counts["company_public_summaries"],
            "exactOpen": int(scalar(
                connection, "SELECT COUNT(*) FROM jobs WHERE deadline_status='OPEN'") or 0),
            "fs24Lkg": int(scalar(connection, """SELECT COUNT(*)
                FROM job_source_records WHERE source_id='fs24'""") or 0),
        }
        if after_import["exactOpen"] != int(open_delta["afterExactOpen"]):
            raise RuntimeError("OPEN delta artifact does not match the database")
        if after_import["fs24Lkg"] != 3304:
            raise RuntimeError("fs24 LKG baseline changed")
        if sum(sheet_classification.get("classificationCounts", {}).values()) \
                != int(sheet_classification.get("sheetCount") or 0):
            raise RuntimeError("Tencent Sheet classification does not reconcile")
        if any(item.get("publishEligible") or item.get("absenceEligible")
               for item in sheet_classification.get("sheets", [])):
            raise RuntimeError("zero-result Tencent Sheet was made publish/absence eligible")

        payload = {
            "baselineVersion": "phase1-fresh-source-monitoring-v2",
            "status": "CODE_VALIDATED_WITH_EXTERNAL_P0_BLOCKERS",
            "generatedAt": store.now_iso(),
            "database": identity,
            "inputEvidence": evidence,
            "freshDataWaterfall": {
                "beforeImport": before_import,
                "afterImportAndRefresh": after_import,
                "delta": delta(before_import, after_import),
                "conversionLayers": artifacts["conversionWaterfall"]["layers"],
            },
            "canonicalRefresh": {
                **checkpoint["canonical"],
                "currentCanonicalJobs": table_counts["fusion_canonical_jobs"],
                "currentSourceLinks": table_counts["fusion_source_job_record"],
                "fixedPoint": checkpoint["beforeFinalize"] == checkpoint["afterFinalize"],
            },
            "companySummaryRefresh": {
                "initial": checkpoint["initialCompanySummaries"],
                "final": checkpoint["companySummaries"],
                "currentRows": table_counts["company_public_summaries"],
                "tierSafeRerunChangedTotal": checkpoint[
                    "companyTierSafeRerunChangedTotal"],
                "tiers": checkpoint["companyTiers"],
            },
            "openDelta": open_delta,
            "tencentSheetClassification": sheet_classification,
            "monitoringValidation": {
                "status": monitoring_validation["status"],
                "database": monitoring_validation["database"],
                "migration": monitoring_validation["migration"],
                "checks": monitoring_validation["checks"],
                "restrictedSources": monitoring_validation["restrictedSources"],
            },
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
                "catalog": store.get_job_catalog_stats(hybrid=True),
                "comparison": hybrid_comparison,
                "confirmedProductionJobs": hybrid_jobs._count_confirmed_production_jobs(),
                "possibleMatches": hybrid_jobs._count_possible_matches(),
                "incomplete": hybrid_jobs._count_incomplete(),
                "unknownEligibility": hybrid_jobs._count_unknown_eligibility(),
                "closed": hybrid_jobs._count_closed(),
            },
            "integrity": integrity,
            "companyLeads": rows(connection, """SELECT source_id,
                COUNT(*) records,SUM(CASE WHEN active=1 THEN 1 ELSE 0 END) active_records
                FROM source_company_leads GROUP BY source_id ORDER BY source_id"""),
            "restrictedSourceProtection": rows(connection, """SELECT status.source_id,
                status.state,status.job_count,COUNT(records.job_id) stored_records
                FROM source_status status LEFT JOIN job_source_records records
                  ON records.source_id=status.source_id
                WHERE status.source_id IN ('fs24','wps_summary','wps_foreign_june',
                                           'wps_foreign_july')
                GROUP BY status.source_id,status.state,status.job_count
                ORDER BY status.source_id"""),
            "migrations": {
                "allApplied": True,
                "latest": migration_result[-1],
                "runnerStatus": migration_result,
            },
            "companyRankingSample": rows(connection, """SELECT canonical_name,
                public_tier,profile_completeness_score,source_reliability_score
                FROM employer_entities WHERE public_tier IN ('A','B','C')
                ORDER BY public_tier,source_reliability_score DESC,
                         profile_completeness_score DESC,canonical_name LIMIT 50"""),
            "releaseReadiness": {
                "ready": False,
                "remainingP0": [
                    "recapture eight Tencent job-bearing Sheets whose payload files contain only empty cells",
                    "rerun xiaolin through the fixed pre-write baseline path and clear the stale false quarantine with evidence",
                    "install the Mac LaunchAgent after a mode-600 keystore is available and attach two signed no-change receipts",
                    "verify live provider authorization and dynamic Sheet discovery with production credentials",
                ],
                "remainingP1": [
                    "confirm source-aware years for 315 month/day-only deadlines retained as UNKNOWN",
                    "complete verified company location evidence",
                ],
            },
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
