#!/usr/bin/env python3
"""Plan and rebuild only bounded R7 derived tables on isolated PostgreSQL 16."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import catalog_pg_sync as sync


TARGET_PRESERVE = {
    "audience_snapshot_counts",
    "company_source_diff_reports",
    "company_source_sync_runs",
    "daily_runs",
    "data_enrichment_queue",
    "employer_audience_diff_reports",
    "source_job_absence_streaks",
    "source_status",
    "sync_job_match_audit",
}
AUDIT_SNAPSHOT_TABLES = {
    "company_public_tier_audit",
    "employer_public_quality_audit",
}
GENERIC_DERIVED_TABLES = {
    "job_graduate_eligibility",
    "job_match_confidence",
    "job_quality_scores",
}
EXTERNAL_USER_TABLE = "user_job_matches"
EMPTY_DERIVED_TABLE = "employer_opportunity_scores"
LOCATION_TABLE = "job_location_terms"
INTERNAL_TABLES = (
    TARGET_PRESERVE | AUDIT_SNAPSHOT_TABLES | GENERIC_DERIVED_TABLES
    | {EMPTY_DERIVED_TABLE, LOCATION_TABLE}
)

ELIGIBILITY_COLUMNS = (
    "job_id", "current_student_eligible", "fresh_graduate_eligible",
    "previous_graduate_eligible", "audience_type", "eligible_graduation_years",
    "graduation_year_start", "graduation_year_end", "maximum_years_since_graduation",
    "work_experience_min", "work_experience_max", "employment_status_requirements",
    "eligibility_confidence", "eligibility_positive_evidence",
    "eligibility_negative_evidence", "eligibility_review_required",
    "raw_requirement_text", "raw_eligibility_text", "raw_announcement_text",
    "classifier_version", "input_hash", "classified_at", "updated_at",
    "eligibility_status", "fresh_graduate_status", "previous_graduate_status",
    "current_student_status", "eligibility_rule_version", "actual_graduation_date",
    "expected_graduation_date", "graduation_status", "graduation_date_source",
    "graduation_date_confidence", "graduation_cohort_year", "months_since_graduation",
    "accepted_graduation_date_from", "accepted_graduation_date_to",
    "recruitment_cohort_labels", "min_experience_months", "max_experience_months",
    "accepts_current_students", "accepts_fresh_graduates",
    "accepts_past_graduates", "eligibility_evidence", "eligibility_result",
    "eligibility_reason",
)
MATCH_COLUMNS = (
    "match_id", "raw_record_id_a", "raw_record_id_b", "canonical_job_id",
    "match_type", "confidence", "evidence", "review_required", "created_at",
)
QUALITY_COLUMNS = (
    "job_id", "source_trust_score", "field_completeness_score", "freshness_score",
    "consistency_score", "official_verification_score", "quality_score",
    "quality_level", "evidence", "calculated_at",
)
AUDIT_COLUMNS = (
    "audit_id", "employer_id", "action", "before_json", "after_json",
    "reason_codes", "rule_version", "actor", "created_at",
)


def _rows(connection, sql: str, params=()) -> list[dict]:
    cursor = connection.execute(sql, params)
    columns = [item.name for item in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _plan_sha(payload: dict) -> str:
    value = dict(payload)
    value.pop("plan_sha256", None)
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _stable_id(prefix: str, *parts) -> str:
    raw = "\x1f".join(str(part or "") for part in parts)
    return prefix + "_" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:28]


def _json(value) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        default=str,
    )


def _date(value):
    if value is None or isinstance(value, dt.date):
        return value
    return dt.date.fromisoformat(str(value))


def _desired_state(rows: list[tuple], primary_key: list[str], columns,
                   postgres_types=None) -> dict:
    if postgres_types is None:
        postgres_types = [None] * len(columns)
    positions = [columns.index(column) for column in primary_key]
    keyed = {
        tuple(sync._canonical(row[position], postgres_types[position])
              for position in positions): sync._row_digest(row, postgres_types)
        for row in rows
    }
    encoded = json.dumps(
        [[list(key), keyed[key]] for key in sorted(keyed)],
        ensure_ascii=False, separators=(",", ":"),
    ).encode("utf-8")
    return {
        "count": len(rows), "sha256": hashlib.sha256(encoded).hexdigest(),
        "rows": keyed,
    }


def _compare_desired(connection, table: str, columns, primary_key, rows) -> dict:
    postgres_types = sync.table_type_names(connection, table, list(columns))
    current = sync.table_state(
        connection, table, list(columns), list(primary_key), postgres_types)
    desired = _desired_state(
        rows, list(primary_key), list(columns), postgres_types)
    result = sync.compare_states(desired, current)
    return {**result, "desired_count": desired["count"],
            "desired_sha256": desired["sha256"]}


def _load_graduate_classifier(target_url: str):
    os.environ.update({
        "DATABASE_BACKEND": "postgresql",
        "DATABASE_URL": sync.read_only_url(target_url),
        "SESSION_SECRET": "r7-rebuild-session-secret",
        "SIGN_SECRET": "r7-rebuild-sign-secret",
        "CSRF_SECRET": "r7-rebuild-csrf-secret",
        "SYNC_SECRET": "r7-rebuild-sync-secret",
    })
    app_dir = str(sync.ROOT / "app")
    if app_dir not in sys.path:
        sys.path.insert(0, app_dir)
    import graduate_eligibility
    return graduate_eligibility


def _eligibility_rows(connection, classifier) -> list[tuple]:
    existing = {
        row["job_id"]: row for row in _rows(connection, """
        SELECT job_id,actual_graduation_date,expected_graduation_date,
               graduation_status,graduation_date_source,graduation_date_confidence,
               classified_at,updated_at
          FROM job_graduate_eligibility""")
    }
    jobs = _rows(connection, """
        SELECT j.job_id,j.position,j.requirements,j.batch,j.jiebie_years,
               COALESCE(g.raw_requirement_text,j.requirements,'') raw_requirement_text,
               COALESCE(g.raw_eligibility_text,'') raw_eligibility_text,
               COALESCE(g.raw_announcement_text,'') raw_announcement_text,
               j.first_seen_at,j.last_change_at
          FROM jobs j
          LEFT JOIN job_graduate_eligibility g ON g.job_id=j.job_id
         ORDER BY j.job_id""")
    output = []
    for job in jobs:
        previous = existing.get(job["job_id"], {})
        payload = {**job, **{
            key: previous.get(key) for key in (
                "actual_graduation_date", "expected_graduation_date",
                "graduation_status", "graduation_date_source",
                "graduation_date_confidence",
            )
        }}
        result = classifier.classify(payload)
        # Text-derived graduation dates are outputs of the first pass. Feed
        # them through once before hashing so a fresh rebuild reaches the same
        # fixed point as the immediate idempotency rerun.
        stable_payload = {**payload, **{
            key: result.get(key) for key in (
                "actual_graduation_date", "expected_graduation_date",
                "graduation_status", "graduation_date_source",
                "graduation_date_confidence",
            )
        }}
        result = classifier.classify(stable_payload)
        source = {key: stable_payload.get(key) for key in (
            "job_id", "position", "requirements", "batch", "jiebie_years",
            "raw_requirement_text", "raw_eligibility_text", "raw_announcement_text",
            # Stable date facts belong in the fingerprint. Derived status,
            # source, and confidence remain outputs.
            "actual_graduation_date", "expected_graduation_date",
        )}
        input_hash = hashlib.sha256(
            json.dumps(source, ensure_ascii=False, sort_keys=True, default=str).encode()
        ).hexdigest()
        timestamp = str(
            previous.get("classified_at") or job.get("last_change_at")
            or job.get("first_seen_at") or "1970-01-01T00:00:00+00:00"
        )
        values = {
            "job_id": job["job_id"],
            "current_student_eligible": int(result["current_student_eligible"]),
            "fresh_graduate_eligible": int(result["fresh_graduate_eligible"]),
            "previous_graduate_eligible": int(result["previous_graduate_eligible"]),
            "audience_type": result["audience_type"],
            "eligible_graduation_years": _json(result["eligible_graduation_years"]),
            "graduation_year_start": result["graduation_year_start"],
            "graduation_year_end": result["graduation_year_end"],
            "maximum_years_since_graduation": result["maximum_years_since_graduation"],
            "work_experience_min": result["work_experience_min"],
            "work_experience_max": result["work_experience_max"],
            "employment_status_requirements": _json(result["employment_status_requirements"]),
            "eligibility_confidence": float(result["eligibility_confidence"]),
            "eligibility_positive_evidence": _json(result["positive_evidence"]),
            "eligibility_negative_evidence": _json(result["negative_evidence"]),
            "eligibility_review_required": int(result["review_required"]),
            "raw_requirement_text": str(job.get("raw_requirement_text") or job.get("requirements") or ""),
            "raw_eligibility_text": str(job.get("raw_eligibility_text") or ""),
            "raw_announcement_text": str(job.get("raw_announcement_text") or ""),
            "classifier_version": classifier.CLASSIFIER_VERSION,
            "input_hash": input_hash,
            "classified_at": timestamp,
            "updated_at": timestamp,
            "eligibility_status": result["eligibility_status"],
            "fresh_graduate_status": result["fresh_graduate_status"],
            "previous_graduate_status": result["previous_graduate_status"],
            "current_student_status": result["current_student_status"],
            "eligibility_rule_version": result["eligibility_rule_version"],
            "actual_graduation_date": _date(result["actual_graduation_date"]),
            "expected_graduation_date": _date(result["expected_graduation_date"]),
            "graduation_status": result["graduation_status"],
            "graduation_date_source": result["graduation_date_source"],
            "graduation_date_confidence": Decimal(
                str(result["graduation_date_confidence"])
            ).quantize(Decimal("0.0001")),
            "graduation_cohort_year": result["graduation_cohort_year"],
            "months_since_graduation": result["months_since_graduation"],
            "accepted_graduation_date_from": _date(result["accepted_graduation_date_from"]),
            "accepted_graduation_date_to": _date(result["accepted_graduation_date_to"]),
            "recruitment_cohort_labels": _json(result["recruitment_cohort_labels"]),
            "min_experience_months": result["min_experience_months"],
            "max_experience_months": result["max_experience_months"],
            "accepts_current_students": result["accepts_current_students"],
            "accepts_fresh_graduates": result["accepts_fresh_graduates"],
            "accepts_past_graduates": result["accepts_past_graduates"],
            "eligibility_evidence": _json(result["eligibility_evidence"]),
            "eligibility_result": result["eligibility_result"],
            "eligibility_reason": result["eligibility_reason"],
        }
        output.append(tuple(values[column] for column in ELIGIBILITY_COLUMNS))
    return output


def _match_rows(connection) -> list[tuple]:
    links = _rows(connection, """
        SELECT raw_record_id,canonical_job_id,match_type,match_confidence,
               match_evidence,created_at
          FROM fusion_source_job_record
         WHERE canonical_job_id IS NOT NULL AND TRIM(canonical_job_id)<>''
         ORDER BY canonical_job_id,raw_record_id""")
    groups = defaultdict(list)
    for row in links:
        groups[row["canonical_job_id"]].append(row)
    output = []
    for canonical_id, members in sorted(groups.items()):
        if len(members) > 100:
            raise sync.CatalogSyncRefused(
                f"unbounded fusion pair group for {canonical_id}")
        for left_index, left in enumerate(members):
            for right in members[left_index + 1:]:
                a, b = left["raw_record_id"], right["raw_record_id"]
                types = {left["match_type"], right["match_type"]}
                match_type = (
                    "POSSIBLE_MATCH" if "POSSIBLE_MATCH" in types
                    else "HIGH_CONFIDENCE" if "HIGH_CONFIDENCE" in types
                    else "EXACT_MATCH"
                )
                confidence = float(min(
                    float(left["match_confidence"] or 0),
                    float(right["match_confidence"] or 0),
                ))
                evidence = _json({
                    "builder": "fusion_pair_diff_v1",
                    "link_match_types": sorted(str(value or "") for value in types),
                })
                created_at = str(max(
                    left["created_at"] or "", right["created_at"] or ""))
                output.append((
                    _stable_id("match", a, b), a, b, canonical_id, match_type,
                    confidence, evidence, int(match_type == "POSSIBLE_MATCH"), created_at,
                ))
    if len(output) > 250000:
        raise sync.CatalogSyncRefused("fusion pair rebuild exceeds bounded limit")
    return output


def _quality_rows(connection) -> list[tuple]:
    rows = _rows(connection, """
        SELECT canonical_job_id,source_count,quality_score,quality_level,
               official_url,canonical_title,location,job_description,requirement,
               salary,application_url,updated_at,last_seen_at,created_at
          FROM fusion_canonical_jobs ORDER BY canonical_job_id""")
    output = []
    for row in rows:
        quality = float(row["quality_score"] or 0)
        source_count = int(row["source_count"] or 0)
        completeness = float(round(100 * sum(bool(str(row.get(field) or "").strip()) for field in (
            "canonical_title", "location", "job_description", "requirement",
            "salary", "application_url", "official_url",
        )) / 7, 4))
        source_trust = float(min(100.0, 50.0 + 10.0 * source_count))
        official = 100.0 if str(row["official_url"] or "").strip() else 0.0
        evidence = _json({
            "builder": "fusion_canonical_quality_diff_v1",
            "source_count": source_count,
            "official": bool(official),
        })
        calculated_at = str(
            row["updated_at"] or row["last_seen_at"] or row["created_at"] or "")
        output.append((
            row["canonical_job_id"], source_trust, completeness, quality,
            quality, official, quality, row["quality_level"], evidence, calculated_at,
        ))
    return output


def _audit_snapshot_rows(connection, table: str) -> list[tuple]:
    prefix = "cpta_r7" if table == "company_public_tier_audit" else "epqa_r7"
    action = (
        "R7_CURRENT_TIER_SNAPSHOT"
        if table == "company_public_tier_audit"
        else "R7_CURRENT_QUALITY_SNAPSHOT"
    )
    rows = _rows(connection, """
        SELECT employer_id,canonical_name,public_quality_status,
               public_quality_rule_version,public_tier,public_tier_rule_version,
               enterprise_nature,enterprise_nature_status,updated_at
          FROM employer_entities ORDER BY employer_id""")
    output = []
    for row in rows:
        identity = {key: row[key] for key in row if key != "updated_at"}
        after = {
            "canonical_name": row["canonical_name"],
            "public_quality_status": row["public_quality_status"],
            "public_tier": row["public_tier"],
            "enterprise_nature": row["enterprise_nature"],
            "enterprise_nature_status": row["enterprise_nature_status"],
        }
        rule = (
            row["public_tier_rule_version"]
            if table == "company_public_tier_audit"
            else row["public_quality_rule_version"]
        )
        output.append((
            _stable_id(prefix, row["employer_id"], _json(identity)),
            row["employer_id"], action, "{}", _json(after), "[]", rule or "",
            "catalog_pg_rebuild_v1", str(row["updated_at"] or ""),
        ))
    return output


LOCATION_DESIRED_CTE = """
WITH desired(job_id,location_term) AS (
  SELECT j.job_id,d.location_term FROM jobs j
  JOIN job_location_dictionary d
    ON COALESCE(j.location,'') LIKE '%%' || d.match_text || '%%'
   AND (d.match_text<>'鞍山' OR COALESCE(j.location,'') ~ '(^|[^马])鞍山')
  UNION
  SELECT t.job_id,d.location_term FROM job_translations t
  JOIN job_location_dictionary d
    ON COALESCE(t.location_zh,'') LIKE '%%' || d.match_text || '%%'
   AND (d.match_text<>'鞍山' OR COALESCE(t.location_zh,'') ~ '(^|[^马])鞍山')
  UNION
  SELECT o.opening_id,d.location_term FROM job_openings o
  JOIN jobs p ON p.job_id=o.parent_job_id
  JOIN job_location_dictionary d
    ON COALESCE(NULLIF(o.location,''),p.location,'') LIKE '%%' || d.match_text || '%%'
   AND (d.match_text<>'鞍山'
        OR COALESCE(NULLIF(o.location,''),p.location,'') ~ '(^|[^马])鞍山')
)
"""


def _location_plan(connection) -> dict:
    row = connection.execute(LOCATION_DESIRED_CTE + """
        SELECT
          (SELECT COUNT(*) FROM desired),
          (SELECT COUNT(*) FROM desired d WHERE NOT EXISTS (
             SELECT 1 FROM job_location_terms t
              WHERE t.job_id=d.job_id AND t.location_term=d.location_term)),
          (SELECT COUNT(*) FROM job_location_terms t WHERE NOT EXISTS (
             SELECT 1 FROM desired d
              WHERE d.job_id=t.job_id AND d.location_term=t.location_term))
    """).fetchone()
    return {
        "desired_count": int(row[0]), "insert_count": int(row[1]),
        "delete_count": int(row[2]), "update_count": 0,
        "action": "NO_OP" if not int(row[1]) and not int(row[2]) else "SYNC_REQUIRED",
    }


def build_rebuild_plan(connection, manifest: dict, target_url: str) -> tuple[dict, dict]:
    expected = set(manifest["categories"]["REBUILD_AFTER_IMPORT"])
    if INTERNAL_TABLES | {EXTERNAL_USER_TABLE} != expected:
        raise sync.CatalogSyncRefused("R7 rebuild implementation is incomplete")
    classifier = _load_graduate_classifier(target_url)
    desired = {
        "job_graduate_eligibility": (
            ELIGIBILITY_COLUMNS, ["job_id"], _eligibility_rows(connection, classifier)),
        "job_match_confidence": (
            MATCH_COLUMNS, ["match_id"], _match_rows(connection)),
        "job_quality_scores": (
            QUALITY_COLUMNS, ["job_id"], _quality_rows(connection)),
    }
    for table in AUDIT_SNAPSHOT_TABLES:
        desired[table] = (AUDIT_COLUMNS, ["audit_id"],
                          _audit_snapshot_rows(connection, table))
    tables = []
    planned = 0
    for table in sorted(TARGET_PRESERVE):
        snapshot = sync.table_snapshot(connection, table)
        tables.append({"table": table, "strategy": manifest["rebuild_strategies"][table],
                       "before": snapshot, "planned_writes": 0, "action": "NO_OP"})
    for table in sorted(AUDIT_SNAPSHOT_TABLES):
        ids = {row[0] for row in desired[table][2]}
        existing = {
            row[0] for row in connection.execute(
                "SELECT audit_id FROM " + sync._quote(table)).fetchall()
        }
        inserts = sum(audit_id not in existing for audit_id in ids)
        planned += inserts
        tables.append({"table": table, "strategy": manifest["rebuild_strategies"][table],
                       "before": sync.table_snapshot(connection, table),
                       "insert_count": inserts, "planned_writes": inserts,
                       "action": "NO_OP" if not inserts else "SYNC_REQUIRED"})
    empty_count = int(connection.execute(
        "SELECT COUNT(*) FROM employer_opportunity_scores").fetchone()[0])
    planned += empty_count
    tables.append({"table": EMPTY_DERIVED_TABLE,
                   "strategy": manifest["rebuild_strategies"][EMPTY_DERIVED_TABLE],
                   "before": sync.table_snapshot(connection, EMPTY_DERIVED_TABLE),
                   "delete_count": empty_count, "planned_writes": empty_count,
                   "action": "NO_OP" if not empty_count else "SYNC_REQUIRED"})
    location = _location_plan(connection)
    location_writes = location["insert_count"] + location["delete_count"]
    planned += location_writes
    tables.append({"table": LOCATION_TABLE,
                   "strategy": manifest["rebuild_strategies"][LOCATION_TABLE],
                   "before": sync.table_snapshot(connection, LOCATION_TABLE),
                   **location, "planned_writes": location_writes})
    for table in sorted(GENERIC_DERIVED_TABLES):
        columns, primary_key, rows = desired[table]
        comparison = _compare_desired(connection, table, columns, primary_key, rows)
        writes = sum(comparison[key] for key in (
            "insert_count", "update_count", "delete_count"))
        planned += writes
        tables.append({"table": table, "strategy": manifest["rebuild_strategies"][table],
                       "before": sync.table_snapshot(connection, table),
                       **{key: comparison[key] for key in (
                           "desired_count", "desired_sha256", "insert_count",
                           "update_count", "delete_count", "action")},
                       "planned_writes": writes})
    tables.append({"table": EXTERNAL_USER_TABLE,
                   "strategy": manifest["rebuild_strategies"][EXTERNAL_USER_TABLE],
                   "before": sync.table_snapshot(connection, EXTERNAL_USER_TABLE),
                   "planned_writes": 0, "action": "EXTERNAL_BOUNDED_BUILDER"})
    plan = {
        "mode": "R7_REBUILD_DRY_RUN",
        "manifest_id": manifest["manifest_id"],
        "manifest_sha256": sync.manifest_sha256(manifest),
        "target": sync.database_identity(connection),
        "contracts": manifest["rebuild_contracts"],
        "tables": sorted(tables, key=lambda row: row["table"]),
        "planned_writes": planned,
        "database_write_count": 0,
        "status": "NO_OP" if not planned else "READY",
    }
    plan["plan_sha256"] = _plan_sha(plan)
    return plan, desired


def _copy_rows_to_stage(target, table: str, columns, rows) -> str:
    stage = "r7_stage_" + table
    target.execute(
        "CREATE TEMP TABLE " + sync._quote(stage) + " (LIKE "
        + sync._quote(table) + " INCLUDING DEFAULTS) ON COMMIT DROP")
    copy_sql = (
        "COPY " + sync._quote(stage) + " ("
        + ",".join(sync._quote(column) for column in columns) + ") FROM STDIN"
    )
    with target.cursor().copy(copy_sql) as copy:
        for row in rows:
            copy.write_row(row)
    return stage


def _apply_generic(target, table: str, columns, primary_key, rows) -> int:
    stage = _copy_rows_to_stage(target, table, columns, rows)
    deleted = max(int(target.execute(
        sync._delete_sql(table, stage, list(primary_key))).rowcount or 0), 0)
    changed = max(int(target.execute(
        sync._upsert_sql(table, stage, list(columns), list(primary_key), set())
    ).rowcount or 0), 0)
    return deleted + changed


def _append_audit_snapshot(target, table: str, columns, rows) -> int:
    stage = _copy_rows_to_stage(target, table, columns, rows)
    quoted = ",".join(sync._quote(column) for column in columns)
    cursor = target.execute(
        "INSERT INTO " + sync._quote(table) + " (" + quoted + ") SELECT "
        + quoted + " FROM " + sync._quote(stage) + " ON CONFLICT(audit_id) DO NOTHING"
    )
    return max(int(cursor.rowcount or 0), 0)


def _apply_location_diff(target) -> int:
    deleted = max(int(target.execute(LOCATION_DESIRED_CTE + """
        DELETE FROM job_location_terms t WHERE NOT EXISTS (
          SELECT 1 FROM desired d
           WHERE d.job_id=t.job_id AND d.location_term=t.location_term)
    """).rowcount or 0), 0)
    inserted = max(int(target.execute(LOCATION_DESIRED_CTE + """
        INSERT INTO job_location_terms(job_id,location_term)
        SELECT job_id,location_term FROM desired ON CONFLICT DO NOTHING
    """).rowcount or 0), 0)
    return deleted + inserted


def apply_rebuild_plan(target, manifest: dict, plan: dict, desired: dict,
                       expected_plan_sha256: str,
                       inject_failure_after_table: Optional[str] = None,
                       expected_target: Optional[tuple[str, int, str]] = None) -> dict:
    if plan["plan_sha256"] != expected_plan_sha256:
        raise sync.CatalogSyncRefused("validated rebuild plan SHA is required")
    if inject_failure_after_table and inject_failure_after_table not in INTERNAL_TABLES:
        raise sync.CatalogSyncRefused("failure injection table is outside internal rebuild")
    if plan["planned_writes"] == 0:
        return {"mode": "R7_REBUILD_APPLY", "status": "NO_OP",
                "planned_writes": 0, "actual_writes": 0,
                "database_write_count": 0, "plan_sha256": plan["plan_sha256"]}
    target.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE")
    target.execute("SELECT pg_advisory_xact_lock(%s)", (0x4A6F625252376264,))
    identity = sync.database_identity(target)
    expected_port = expected_target[1] if expected_target else 55442
    expected_database = expected_target[2] if expected_target else plan["target"]["database"]
    if (identity["port"] != expected_port
            or identity["database"] != expected_database
            or identity["port"] != plan["target"]["port"]
            or identity["database"] != plan["target"]["database"]):
        raise sync.CatalogSyncRefused("R7 rebuild target identity changed")
    preserve = manifest["categories"]["PRODUCTION_PRESERVE"]
    catalog = manifest["categories"]["LOCAL_CATALOG_SYNC"]
    merge = manifest["categories"]["MERGE_REQUIRED"]
    preserve_before = sync.category_snapshot(target, preserve)
    catalog_before = sync.category_snapshot(target, catalog)
    merge_before = sync.category_snapshot(target, merge)
    planned_by_table = {row["table"]: row for row in plan["tables"]}
    for table, row in planned_by_table.items():
        if table == EXTERNAL_USER_TABLE:
            continue
        if sync.table_snapshot(target, table) != row["before"]:
            raise sync.CatalogSyncRefused(f"R7 target drift for {table}")
    actual = 0
    results = []
    for table in sorted(INTERNAL_TABLES):
        written = 0
        if table in TARGET_PRESERVE:
            status = "PRESERVED"
        elif table in AUDIT_SNAPSHOT_TABLES:
            columns, _, rows = desired[table]
            written = _append_audit_snapshot(target, table, columns, rows)
            status = "APPENDED"
        elif table == EMPTY_DERIVED_TABLE:
            written = max(int(target.execute(
                "DELETE FROM employer_opportunity_scores").rowcount or 0), 0)
            status = "REBUILT"
        elif table == LOCATION_TABLE:
            written = _apply_location_diff(target)
            status = "REBUILT"
        else:
            columns, primary_key, rows = desired[table]
            written = _apply_generic(target, table, columns, primary_key, rows)
            status = "REBUILT"
        actual += written
        if written != planned_by_table[table]["planned_writes"]:
            raise sync.CatalogSyncRefused(f"R7 write count drift for {table}")
        results.append({"table": table, "status": status, "actual_writes": written})
        if inject_failure_after_table == table:
            raise RuntimeError("injected R7 rebuild failure after " + table)
    preserve_after = sync.category_snapshot(target, preserve)
    catalog_after = sync.category_snapshot(target, catalog)
    merge_after = sync.category_snapshot(target, merge)
    if preserve_after != preserve_before or catalog_after != catalog_before:
        raise sync.CatalogSyncRefused("R7 rebuild changed Preserve or Catalog hashes")
    if merge_after != merge_before:
        raise sync.CatalogSyncRefused("R7 rebuild changed Merge hashes")
    if actual != plan["planned_writes"]:
        raise sync.CatalogSyncRefused("R7 total write count drift")
    return {
        "mode": "R7_REBUILD_APPLY", "status": "APPLIED",
        "planned_writes": plan["planned_writes"], "actual_writes": actual,
        "database_write_count": actual, "plan_sha256": plan["plan_sha256"],
        "production_preserve_unchanged": True, "catalog_unchanged": True,
        "merge_unchanged": True, "tables": results,
    }


def emit(value: dict, output: Optional[Path]) -> None:
    rendered = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, default=sync.DEFAULT_MANIFEST)
    parser.add_argument("--target-url", required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--expected-plan-sha256")
    parser.add_argument("--inject-failure-after-table")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    sync.guard_target_url(args.target_url)
    manifest = sync.load_manifest(args.manifest)
    import psycopg
    with psycopg.connect(sync.read_only_url(args.target_url)) as target:
        target.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        plan, desired = build_rebuild_plan(target, manifest, args.target_url)
    if not args.apply:
        emit(plan, args.output)
        return 0
    with psycopg.connect(args.target_url) as target:
        result = apply_rebuild_plan(
            target, manifest, plan, desired, args.expected_plan_sha256,
            args.inject_failure_after_table)
        target.commit()
    emit(result, args.output)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except sync.CatalogSyncRefused as exc:
        print(json.dumps({"status": "REFUSED", "error": str(exc),
                          "database_write_count": 0}, ensure_ascii=False))
        raise SystemExit(2)
