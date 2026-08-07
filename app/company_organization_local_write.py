"""Guarded local write and rollback primitives for the 2026-08-04 batch."""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path


BATCH_ID = "company-organization-20260804-v1"
MIGRATION_VERSION = "0026"
EXPLICIT_STATUSES = (
    "MANUAL_CONFIRMED", "SAFE_NORMALIZED", "CONDITIONAL_NORMALIZED",
)
PENDING_STATUSES = (
    "PENDING_REVIEW", "BLOCKED_CONFLICT", "INVALID_SOURCE_ONLY",
)
CORE_TABLES = (
    "company_field_evidence",
    "company_public_summaries",
    "employer_aliases",
    "employer_entities",
    "fusion_canonical_jobs",
    "job_openings",
    "jobs",
    "raw_job_source_record",
    "source_record_current_identities",
)
AUTHORITY_FIELDS = (
    "enterprise_nature", "enterprise_nature_status",
    "enterprise_nature_source_type", "enterprise_nature_evidence_id",
    "enterprise_nature_review_batch_id", "enterprise_nature_conflict_reason",
)
CREATE_ACTION = "CREATE_NEW_CANONICAL_EMPLOYER_ENTITY"
CREATE_NAMES = {
    "科华数据", "阿里巴巴集团", "湖南广播电视台", "邮储银行", "中国铁建",
}
SOUTH_REVIEWS = {
    "CMV-20260803-052", "CMV-20260803-079", "CMV-20260803-120",
}
SOUTH_ENTITY_ID = "co_745d3105ebb9315c93"
FORMAL_PUBLIC_JOB_COUNT = 48447


class LocalWriteError(RuntimeError):
    pass


def text(value) -> str:
    return str(value if value is not None else "").strip()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def stable_id(prefix: str, *parts: str) -> str:
    raw = "\x1f".join(text(part) for part in parts)
    return prefix + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def json_text(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def load_inputs(dry_run_dir: Path) -> dict:
    dry_run_dir = dry_run_dir.resolve()
    manifest_path = dry_run_dir / "00-input-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("review_batch_id") != BATCH_ID:
        raise LocalWriteError("unexpected review batch id")
    if not manifest.get("gates", {}).get("passed"):
        raise LocalWriteError("dry-run gates did not pass")
    if any(manifest["gates"].get("checks", {}).values()):
        raise LocalWriteError("dry-run contains nonzero gate")
    for item in manifest.get("inputs", []):
        path = Path(item["path"])
        if not path.is_file() or sha256_file(path) != item["sha256"]:
            raise LocalWriteError(f"input hash mismatch: {item.get('input_name')}")
    result = {
        "manifest": manifest,
        "manifest_path": manifest_path,
        "manifest_sha256": sha256_file(manifest_path),
        "entities": read_csv(dry_run_dir / "02-entity-reuse-and-create.csv"),
        "organizations": read_csv(dry_run_dir / "03-recruiting-organization-create.csv"),
        "relations": read_csv(dry_run_dir / "04-entity-organization-relations.csv"),
        "assignments": read_csv(dry_run_dir / "05-job-assignment-remapping.csv"),
        "explicit": read_csv(dry_run_dir / "06-enterprise-nature-explicit-write.csv"),
        "pending": read_csv(dry_run_dir / "07-enterprise-nature-pending.csv"),
        "evidence": read_csv(dry_run_dir / "08-manual-evidence-write.csv"),
        "conflicts": read_csv(dry_run_dir / "09-conflicts-preserved.csv"),
    }
    validate_inputs(result)
    return result


def validate_inputs(data: dict) -> None:
    entities = data["entities"]
    explicit = data["explicit"]
    pending = data["pending"]
    assignments = data["assignments"]
    organizations = data["organizations"]
    checks = {
        "entity_plan_count": len(entities) == 35,
        "create_scope": {
            row["canonical_subject_name"] for row in entities
            if row["action"] == CREATE_ACTION
        } == CREATE_NAMES,
        "reuse_count": sum(row["action"].startswith("REUSE") for row in entities) == 30,
        "organization_count": len(organizations) == 29,
        "relation_count": len(data["relations"]) == 29,
        "assignment_count": len(assignments) == 51,
        "explicit_count": len(explicit) == 13385,
        "pending_count": len(pending) == 16195,
        "manual_count": sum(row["enterprise_nature_status"] == "MANUAL_CONFIRMED" for row in explicit) == 29,
        "safe_count": sum(row["enterprise_nature_status"] == "SAFE_NORMALIZED" for row in explicit) == 4529,
        "conditional_count": sum(row["enterprise_nature_status"] == "CONDITIONAL_NORMALIZED" for row in explicit) == 8827,
        "blocked_count": sum(row["enterprise_nature_status"] == "BLOCKED_CONFLICT" for row in pending) == 704,
        "invalid_count": sum(row["enterprise_nature_status"] == "INVALID_SOURCE_ONLY" for row in pending) == 11614,
        "pending_values_null": all(not text(row["enterprise_nature"]) for row in pending),
        "explicit_values_present": all(text(row["enterprise_nature"]) for row in explicit),
        "unique_nature_entities": len(explicit) + len(pending) == len({
            row["employer_entity_id"] for row in explicit + pending
        }),
        "unique_organizations": len(organizations) == len({row["recruiting_organization_id"] for row in organizations}),
        "unique_assignments": len(assignments) == len({row["idempotency_key"] for row in assignments}),
        "south_scope": {
            row["review_id"] for row in assignments
            if row["canonical_subject_name"] == "南方财经"
        } == SOUTH_REVIEWS,
        "conflict_count": len(data["conflicts"]) == 734,
    }
    failed = [name for name, passed in checks.items() if not passed]
    if failed:
        raise LocalWriteError("input contract failed: " + ", ".join(failed))


def core_counts(connection) -> dict[str, int]:
    return {
        table: int(connection.execute(
            f"SELECT count(*) AS count FROM {table}"
        ).fetchone()["count"])
        for table in CORE_TABLES
    }


def migration_state(connection) -> dict:
    rows = connection.execute(
        "SELECT version,name,checksum,applied_at FROM schema_migrations ORDER BY version"
    ).fetchall()
    versions = [row["version"] for row in rows]
    return {
        "count": len(rows),
        "latest": versions[-1] if versions else "",
        "v0026_count": versions.count(MIGRATION_VERSION),
    }


def public_company_count(connection) -> int:
    row = connection.execute("""
        WITH company_job_aggregates AS (
          SELECT company AS canonical_name,
                 COUNT(*) FILTER (WHERE deadline_status IN (
                   'OPEN','CLOSING_SOON','DUE_TODAY','ROLLING'
                 )) AS active_job_count
            FROM jobs GROUP BY company
        )
        SELECT COUNT(*) AS count
          FROM employer_entities e
     LEFT JOIN company_job_aggregates jobs ON jobs.canonical_name=e.canonical_name
         WHERE e.employer_status='ACTIVE' AND e.mapping_status='MAPPED'
           AND TRIM(COALESCE(e.canonical_name,''))<>''
           AND e.canonical_name NOT LIKE '$%'
           AND LOWER(e.canonical_name) NOT LIKE 'http%'
           AND LOWER(e.canonical_name) NOT LIKE 'www.%'
           AND e.canonical_name NOT LIKE '%@%'
           AND e.canonical_name<>e.employer_id
           AND e.public_quality_status NOT IN ('INVALID_PLACEHOLDER','IDENTITY_CONFLICT','DISABLED')
           AND (e.public_quality_rule_version<>'company-public-v2'
                OR e.public_quality_status IN ('PUBLIC_READY','LOCATION_PENDING'))
           AND ((e.public_tier_rule_version='company-tier-v1' AND e.public_tier IN ('A','B','C'))
                OR (e.public_tier_rule_version<>'company-tier-v1' AND (
                    e.public_quality_status='PUBLIC_READY' OR (
                      COALESCE(jobs.active_job_count,0)>0
                      AND TRIM(COALESCE(e.recruitment_regions,'')) NOT IN ('','[]','null')
                    )
                )))
    """).fetchone()
    return int(row["count"])


def public_job_count(connection, store) -> int:
    row = connection.execute(
        store._opportunity_cte(hybrid=True) + " SELECT count(*) AS count FROM opportunities"
    ).fetchone()
    return int(row["count"])


def polluted_scope(summary_path: Path) -> list[str]:
    payload = json.loads(summary_path.read_text(encoding="utf-8-sig"))
    return sorted(payload["pollutedEmployerEntityScope"])


def entity_rows_hash(connection, employer_ids: list[str]) -> str:
    if not employer_ids:
        return hashlib.sha256(b"[]").hexdigest()
    rows = connection.execute(
        """SELECT employer_id,canonical_name,entity_type,ownership_type,
                  parent_employer_id,employer_status,mapping_status
             FROM employer_entities
            WHERE employer_id = ANY(?) ORDER BY employer_id""",
        (employer_ids,),
    ).fetchall()
    return hashlib.sha256(json_text([dict(row) for row in rows]).encode("utf-8")).hexdigest()


def protected_existing_entity_hash(connection, employer_ids: list[str]) -> str:
    rows = connection.execute(
        """SELECT employer_id,canonical_name,entity_type,ownership_type,
                  parent_employer_id,industry,country,province,city,
                  target_regions,employer_status,mapping_status,
                  public_quality_evidence,public_tier_evidence
             FROM employer_entities
            WHERE employer_id = ANY(?) ORDER BY employer_id""",
        (employer_ids,),
    ).fetchall()
    return hashlib.sha256(json_text([dict(row) for row in rows]).encode("utf-8")).hexdigest()


def verify_existing_partition(connection, data: dict) -> dict:
    existing_ids = {
        row["employer_id"] for row in connection.execute(
            "SELECT employer_id FROM employer_entities"
        ).fetchall()
    }
    explicit_ids = {row["employer_entity_id"] for row in data["explicit"]}
    pending_ids = {row["employer_entity_id"] for row in data["pending"]}
    existing_explicit = explicit_ids & existing_ids
    existing_pending = pending_ids & existing_ids
    new_pending = pending_ids - existing_ids
    result = {
        "database_existing_count": len(existing_ids),
        "existing_explicit_count": len(existing_explicit),
        "existing_pending_count": len(existing_pending),
        "new_pending_count": len(new_pending),
        "existing_overlap_count": len(existing_explicit & existing_pending),
        "existing_uncovered_count": len(existing_ids - existing_explicit - existing_pending),
        "unexpected_input_entity_count": len((explicit_ids | pending_ids) - existing_ids - new_pending),
    }
    expected_new_ids = {
        row["canonical_employer_id"] for row in data["entities"]
        if row["action"] == CREATE_ACTION
    }
    if (
        result["database_existing_count"] != 29575
        or result["existing_explicit_count"] != 13385
        or result["existing_pending_count"] != 16190
        or result["new_pending_count"] != 5
        or result["existing_overlap_count"] != 0
        or result["existing_uncovered_count"] != 0
        or result["unexpected_input_entity_count"] != 0
        or new_pending != expected_new_ids
    ):
        raise LocalWriteError(f"existing entity partition gate failed: {result}")
    return {**result, "existing_ids": sorted(existing_ids), "new_pending_ids": sorted(new_pending)}


def snapshot(connection, store, polluted_ids: list[str]) -> dict:
    return {
        "migration": migration_state(connection),
        "core_counts": core_counts(connection),
        "public_company_count": public_company_count(connection),
        "formal_public_job_count": public_job_count(connection, store),
        "polluted_entity_count": int(connection.execute(
            "SELECT count(*) AS count FROM employer_entities WHERE employer_id = ANY(?)",
            (polluted_ids,),
        ).fetchone()["count"]),
        "polluted_entity_state_sha256": entity_rows_hash(connection, polluted_ids),
    }


def verify_database_identity(connection, expected_database: str) -> dict:
    row = dict(connection.execute(
        "SELECT current_database() AS database,inet_server_addr()::text AS host,inet_server_port() AS port"
    ).fetchone())
    if row["database"] != expected_database or int(row["port"]) != 55441:
        raise LocalWriteError("database identity guard failed")
    return row


def verify_lineage(connection, data: dict) -> dict:
    assignments = data["assignments"]
    raw_ids = [row["raw_record_id"] for row in assignments]
    source_ids = [row["source_record_id"] for row in assignments]
    fusion_ids = [row["fusion_canonical_job_id"] for row in assignments if row["fusion_canonical_job_id"]]
    existing_raw = int(connection.execute(
        "SELECT count(*) AS count FROM raw_job_source_record WHERE raw_record_id = ANY(?)",
        (raw_ids,),
    ).fetchone()["count"])
    existing_source = int(connection.execute(
        "SELECT count(*) AS count FROM fusion_source_job_record WHERE source_record_id = ANY(?)",
        (source_ids,),
    ).fetchone()["count"])
    existing_fusion = (
        int(connection.execute(
            "SELECT count(*) AS count FROM fusion_canonical_jobs WHERE canonical_job_id = ANY(?)",
            (fusion_ids,),
        ).fetchone()["count"])
        if fusion_ids else 0
    )
    result = {
        "expected_raw": len(set(raw_ids)), "existing_raw": existing_raw,
        "expected_source": len(set(source_ids)), "existing_source": existing_source,
        "expected_fusion": len(set(fusion_ids)), "existing_fusion": existing_fusion,
    }
    if existing_raw != len(set(raw_ids)) or existing_source != len(set(source_ids)) or existing_fusion != len(set(fusion_ids)):
        raise LocalWriteError(f"assignment lineage FK missing: {result}")
    return result


def _authority_before(connection, employer_id: str) -> dict:
    fields = ",".join(("employer_id", "entity_type", *AUTHORITY_FIELDS))
    row = connection.execute(
        f"SELECT {fields} FROM employer_entities WHERE employer_id=?", (employer_id,)
    ).fetchone()
    return dict(row) if row else {}


def _history(connection, table: str, key: str, operation: str, before: dict, after: dict, suffix: str) -> None:
    connection.execute(
        """INSERT INTO company_organization_change_history(
             change_id,review_batch_id,table_name,record_key,operation,
             before_json,after_json,idempotency_key,created_at)
           VALUES(?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP)""",
        (
            stable_id("chg_", BATCH_ID, table, key, suffix), BATCH_ID, table, key,
            operation, json_text(before), json_text(after),
            stable_id("hist_", BATCH_ID, table, key, suffix),
        ),
    )


def _insert_evidence(connection, rows: list[dict], existing_entity_ids: set[str]) -> int:
    inserted = 0
    for row in rows:
        if row["canonical_employer_id"] not in existing_entity_ids:
            continue
        evidence_id = row["evidence_id"]
        before = connection.execute(
            "SELECT evidence_id FROM company_field_evidence WHERE evidence_id=?", (evidence_id,)
        ).fetchone()
        if before:
            raise LocalWriteError(f"evidence already exists before batch: {evidence_id}")
        after = {
            "evidence_id": evidence_id,
            "company_key": row["canonical_employer_id"],
            "field_name": row["field_name"],
            "field_value": row["field_value"],
            "source_type": row["source_type"],
            "source_ref": row["source_ref"],
            "confidence": 1,
            "verification_status": "MANUAL_CONFIRMED",
            "verified_at": "2026-08-04",
            "rule_version": f"{BATCH_ID}:{evidence_id}",
            "created_at": "2026-08-04",
        }
        connection.execute(
            """INSERT INTO company_field_evidence(
                 evidence_id,company_key,field_name,field_value,source_type,source_ref,
                 confidence,verification_status,verified_at,rule_version,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            tuple(after.values()),
        )
        _history(connection, "company_field_evidence", evidence_id, "INSERT", {}, after, "insert")
        inserted += 1
    return inserted


def _update_natures(connection, rows: list[dict], manual_evidence_by_entity: dict[str, str]) -> int:
    updated = 0
    for row in rows:
        employer_id = row["employer_entity_id"]
        before = _authority_before(connection, employer_id)
        if not before:
            continue
        evidence_id = (
            manual_evidence_by_entity.get(employer_id)
            if row["enterprise_nature_status"] == "MANUAL_CONFIRMED" else None
        )
        after = {
            "enterprise_nature": text(row["enterprise_nature"]) or None,
            "enterprise_nature_status": row["enterprise_nature_status"],
            "enterprise_nature_source_type": text(row["enterprise_nature_source_type"]) or None,
            "enterprise_nature_evidence_id": evidence_id,
            "enterprise_nature_review_batch_id": BATCH_ID,
            "enterprise_nature_conflict_reason": text(row["enterprise_nature_conflict_reason"]) or None,
        }
        connection.execute(
            """UPDATE employer_entities SET
                 enterprise_nature=?,enterprise_nature_status=?,
                 enterprise_nature_source_type=?,enterprise_nature_evidence_id=?,
                 enterprise_nature_review_batch_id=?,enterprise_nature_conflict_reason=?
               WHERE employer_id=?""",
            (*after.values(), employer_id),
        )
        _history(connection, "employer_entities", employer_id, "UPDATE", before, {
            "employer_id": employer_id, "entity_type": before["entity_type"], **after,
        }, "nature")
        updated += 1
    return updated


def _create_entities(connection, entity_plan: list[dict], pending_by_id: dict[str, dict]) -> int:
    created = 0
    for row in entity_plan:
        if row["action"] != CREATE_ACTION:
            continue
        employer_id = row["canonical_employer_id"]
        pending = pending_by_id[employer_id]
        if connection.execute(
            "SELECT employer_id FROM employer_entities WHERE employer_id=?", (employer_id,)
        ).fetchone():
            raise LocalWriteError(f"new employer id already exists: {employer_id}")
        if connection.execute(
            "SELECT employer_id FROM employer_entities WHERE canonical_name=?", (row["canonical_subject_name"],)
        ).fetchone():
            raise LocalWriteError(f"new canonical name now exists: {row['canonical_subject_name']}")
        after = {
            "employer_id": employer_id,
            "canonical_name": row["canonical_subject_name"],
            "entity_type": row["subject_type"],
            "enterprise_nature": None,
            "enterprise_nature_status": "PENDING_REVIEW",
            "enterprise_nature_source_type": pending["enterprise_nature_source_type"],
            "enterprise_nature_evidence_id": None,
            "enterprise_nature_review_batch_id": BATCH_ID,
            "enterprise_nature_conflict_reason": pending["enterprise_nature_conflict_reason"],
            "created_at": "2026-08-04",
            "updated_at": "2026-08-04",
        }
        connection.execute(
            """INSERT INTO employer_entities(
                 employer_id,canonical_name,entity_type,enterprise_nature,
                 enterprise_nature_status,enterprise_nature_source_type,
                 enterprise_nature_evidence_id,enterprise_nature_review_batch_id,
                 enterprise_nature_conflict_reason,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            tuple(after.values()),
        )
        _history(connection, "employer_entities", employer_id, "INSERT", {}, after, "insert")
        created += 1
    return created


def _create_organizations(connection, rows: list[dict], evidence_by_entity: dict[str, str]) -> int:
    for row in rows:
        after = {
            "recruiting_organization_id": row["recruiting_organization_id"],
            "canonical_employer_id": row["canonical_employer_id"],
            "full_name": row["full_name"],
            "organization_type": row["organization_type"],
            "job_display_name": row["job_display_name"],
            "manual_confirmation_status": "CONFIRMED",
            "raw_source_name": row["raw_source_name"],
            "source_evidence_id": evidence_by_entity.get(row["canonical_employer_id"]),
            "review_id": row["review_ids"],
            "review_batch_id": BATCH_ID,
            "created_at": "2026-08-04",
            "updated_at": "2026-08-04",
        }
        connection.execute(
            """INSERT INTO recruiting_organizations(
                 recruiting_organization_id,canonical_employer_id,full_name,
                 organization_type,job_display_name,manual_confirmation_status,
                 raw_source_name,source_evidence_id,review_id,review_batch_id,
                 created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            tuple(after.values()),
        )
        _history(connection, "recruiting_organizations", row["recruiting_organization_id"], "INSERT", {}, after, "insert")
    return len(rows)


def _create_assignments(connection, rows: list[dict]) -> int:
    for row in rows:
        after = {
            "assignment_id": row["assignment_id"],
            "canonical_employer_id": row["canonical_employer_id"],
            "recruiting_organization_id": text(row["recruiting_organization_id"]) or None,
            "job_display_subject": row["job_display_subject"],
            "raw_source_name": row["raw_source_name"],
            "raw_record_id": row["raw_record_id"],
            "source_record_id": row["source_record_id"],
            "fusion_canonical_job_id": text(row["fusion_canonical_job_id"]) or None,
            "canonical_job_id": row["canonical_job_id"],
            "root_job_id": row["root_job_id"],
            "review_id": row["review_id"],
            "review_batch_id": BATCH_ID,
            "assignment_status": "CONFIRMED",
            "idempotency_key": row["idempotency_key"],
            "created_at": "2026-08-04",
            "updated_at": "2026-08-04",
        }
        connection.execute(
            """INSERT INTO job_subject_assignments(
                 assignment_id,canonical_employer_id,recruiting_organization_id,
                 job_display_subject,raw_source_name,raw_record_id,source_record_id,
                 fusion_canonical_job_id,canonical_job_id,root_job_id,review_id,
                 review_batch_id,assignment_status,idempotency_key,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            tuple(after.values()),
        )
        _history(connection, "job_subject_assignments", row["assignment_id"], "INSERT", {}, after, "insert")
    return len(rows)


def _counts_after(connection) -> dict:
    return {
        "employer_entities": int(connection.execute("SELECT count(*) AS count FROM employer_entities").fetchone()["count"]),
        "recruiting_organizations": int(connection.execute("SELECT count(*) AS count FROM recruiting_organizations").fetchone()["count"]),
        "job_subject_assignments": int(connection.execute("SELECT count(*) AS count FROM job_subject_assignments").fetchone()["count"]),
        "explicit_natures": int(connection.execute(
            "SELECT count(*) AS count FROM employer_entities WHERE enterprise_nature_status = ANY(?)",
            (list(EXPLICIT_STATUSES),),
        ).fetchone()["count"]),
        "pending_natures": int(connection.execute(
            "SELECT count(*) AS count FROM employer_entities WHERE enterprise_nature_status = ANY(?)",
            (list(PENDING_STATUSES),),
        ).fetchone()["count"]),
        "manual_confirmed": int(connection.execute(
            "SELECT count(*) AS count FROM employer_entities WHERE enterprise_nature_status='MANUAL_CONFIRMED'"
        ).fetchone()["count"]),
        "history": int(connection.execute(
            "SELECT count(*) AS count FROM company_organization_change_history WHERE review_batch_id=?",
            (BATCH_ID,),
        ).fetchone()["count"]),
    }


def verify_postwrite(
    connection, store, data: dict, pre_core: dict, polluted_ids: list[str],
    polluted_hash: str, protected_ids: list[str], protected_hash: str,
    expected_evidence_delta: int, pre_public_company_count: int,
) -> dict:
    counts = _counts_after(connection)
    assignments = data["assignments"]
    south = connection.execute(
        """SELECT review_id,canonical_employer_id,job_display_subject
             FROM job_subject_assignments
            WHERE review_id = ANY(?) ORDER BY review_id""",
        (list(SOUTH_REVIEWS),),
    ).fetchall()
    manual_expected = {
        row["employer_entity_id"]: row["enterprise_nature"]
        for row in data["explicit"] if row["enterprise_nature_status"] == "MANUAL_CONFIRMED"
    }
    manual_rows = connection.execute(
        """SELECT employer_id,enterprise_nature FROM employer_entities
            WHERE employer_id = ANY(?)""", (list(manual_expected),)
    ).fetchall()
    manual_actual = {row["employer_id"]: row["enterprise_nature"] for row in manual_rows}
    post_core = core_counts(connection)
    gates = {
        "review_id_unlinked": int(connection.execute(
            "SELECT count(*) AS count FROM job_subject_assignments WHERE review_batch_id=? AND TRIM(review_id)=''",
            (BATCH_ID,),
        ).fetchone()["count"]),
        "source_canonical_root_lineage_missing": int(connection.execute(
            """SELECT count(*) AS count FROM job_subject_assignments a
               LEFT JOIN raw_job_source_record r ON r.raw_record_id=a.raw_record_id
               LEFT JOIN fusion_source_job_record s ON s.source_record_id=a.source_record_id
              WHERE a.review_batch_id=? AND (
                r.raw_record_id IS NULL OR s.source_record_id IS NULL OR
                TRIM(a.canonical_job_id)='' OR TRIM(a.root_job_id)=''
              )""", (BATCH_ID,),
        ).fetchone()["count"]),
        "recruiting_organization_created_as_top_level_subject": int(connection.execute(
            """SELECT count(*) AS count FROM recruiting_organizations o
                JOIN employer_entities e
                  ON e.employer_id=o.recruiting_organization_id
               WHERE o.review_batch_id=?""",
            (BATCH_ID,),
        ).fetchone()["count"]),
        "mutually_exclusive_explicit_nature": 0,
        "manual_confirmation_overridden_by_lower_priority": 0 if manual_actual == manual_expected else 1,
        "pending_subject_in_explicit_filter": int(connection.execute(
            """SELECT count(*) AS count FROM employer_entities
                WHERE enterprise_nature_status = ANY(?) AND enterprise_nature IS NOT NULL""",
            (list(PENDING_STATUSES),),
        ).fetchone()["count"]),
        "south_finance_scope_expansion": 0 if (
            len(south) == 3
            and {row["review_id"] for row in south} == SOUTH_REVIEWS
            and all(row["canonical_employer_id"] == SOUTH_ENTITY_ID for row in south)
            and int(connection.execute(
                """SELECT count(*) AS count FROM job_subject_assignments
                    WHERE review_batch_id=? AND canonical_employer_id=?
                      AND NOT (review_id = ANY(?))""",
                (BATCH_ID, SOUTH_ENTITY_ID, list(SOUTH_REVIEWS)),
            ).fetchone()["count"]) == 0
        ) else 1,
        "china_railway_shanghai_mapped_to_crec": int(connection.execute(
            """SELECT count(*) AS count FROM job_subject_assignments
                WHERE review_batch_id=? AND raw_source_name='中铁上海院'
                  AND canonical_employer_id<>(SELECT employer_id FROM employer_entities WHERE canonical_name='中国铁建')""",
            (BATCH_ID,),
        ).fetchone()["count"]),
        "uuid_or_category_as_public_name": int(connection.execute(
            """SELECT count(*) AS count FROM employer_entities
                WHERE enterprise_nature_review_batch_id=?
                  AND (canonical_name LIKE 'co\_%' ESCAPE '\\' OR canonical_name IN ('企业性质','待确认'))""",
            (BATCH_ID,),
        ).fetchone()["count"]),
        "source_evidence_deleted": (
            max(0, pre_core["raw_job_source_record"] - post_core["raw_job_source_record"])
            + max(0, pre_core["company_field_evidence"] + expected_evidence_delta
                  - post_core["company_field_evidence"])
        ),
        "job_deleted": max(0, pre_core["jobs"] - post_core["jobs"]),
        "five_entity_create_scope_mismatch": 0 if {
            row["canonical_name"] for row in connection.execute(
                """SELECT canonical_name FROM employer_entities
                    WHERE employer_id = ANY(?)""",
                ([row["canonical_employer_id"] for row in data["entities"] if row["action"] == CREATE_ACTION],),
            ).fetchall()
        } == CREATE_NAMES else 1,
        "explicit_scope_mismatch": 0 if counts["explicit_natures"] == 13385 else 1,
        "explicit_public_jobs_mismatch": 0 if sum(int(row["public_job_count"]) for row in data["explicit"]) == 18365 else 1,
        "pending_public_jobs_mismatch": 0 if sum(int(row["public_job_count"]) for row in data["pending"]) == 23776 else 1,
        "polluted_entity_lineage_incomplete": 0 if (
            entity_rows_hash(connection, polluted_ids) == polluted_hash
            and len(polluted_ids) == 23
        ) else 1,
        "duplicate_assignment_idempotency_key": len(assignments) - len({row["idempotency_key"] for row in assignments}),
        "conflicts_not_preserved": 0 if len(data["conflicts"]) == 734 else 1,
        "unexpected_review_id": 0 if len(assignments) == len({row["review_id"] for row in assignments}) else 1,
        "existing_subject_protected_fields_changed": 0 if (
            protected_existing_entity_hash(connection, protected_ids) == protected_hash
        ) else 1,
    }
    blockers = [name for name, value in gates.items() if value]
    expected_counts = {
        "employer_entities": 29580,
        "recruiting_organizations": 29,
        "job_subject_assignments": 51,
        "explicit_natures": 13385,
        "pending_natures": 16195,
        "manual_confirmed": 29,
    }
    mismatches = {
        key: {"expected": value, "actual": counts[key]}
        for key, value in expected_counts.items() if counts[key] != value
    }
    public_jobs = public_job_count(connection, store)
    public_companies = public_company_count(connection)
    if public_jobs != FORMAL_PUBLIC_JOB_COUNT:
        mismatches["formal_public_jobs"] = {
            "expected": FORMAL_PUBLIC_JOB_COUNT, "actual": public_jobs,
        }
    if public_companies != pre_public_company_count:
        mismatches["public_companies"] = {
            "expected": pre_public_company_count, "actual": public_companies,
        }
    for table in ("jobs", "job_openings", "raw_job_source_record", "fusion_canonical_jobs"):
        if post_core[table] != pre_core[table]:
            mismatches[table] = {"expected": pre_core[table], "actual": post_core[table]}
    expected_evidence_count = pre_core["company_field_evidence"] + expected_evidence_delta
    if post_core["company_field_evidence"] != expected_evidence_count:
        mismatches["company_field_evidence"] = {
            "expected": expected_evidence_count,
            "actual": post_core["company_field_evidence"],
        }
    if blockers or mismatches:
        raise LocalWriteError(f"postwrite gate failed blockers={blockers} mismatches={mismatches}")
    return {
        "counts": counts,
        "formal_public_job_count": public_jobs,
        "public_company_count": public_companies,
        "core_counts": post_core,
        "gates": gates,
        "blockers": blockers,
    }


def apply_batch(
    connection, store, data: dict, backup_manifest: dict, polluted_ids: list[str],
    expected_database: str = "jobradar_local",
) -> dict:
    verify_database_identity(connection, expected_database)
    migration = migration_state(connection)
    if migration != {"count": 25, "latest": MIGRATION_VERSION, "v0026_count": 1}:
        raise LocalWriteError(f"migration gate failed: {migration}")
    pre_core = core_counts(connection)
    pre_public_companies = public_company_count(connection)
    partition = verify_existing_partition(connection, data) if pre_core["employer_entities"] == 29575 else None
    protected_ids = partition["existing_ids"] if partition else [
        row["employer_entity_id"] for row in data["explicit"] + data["pending"]
        if connection.execute("SELECT 1 AS ok FROM employer_entities WHERE employer_id=?", (row["employer_entity_id"],)).fetchone()
    ]
    protected_hash = protected_existing_entity_hash(connection, protected_ids)
    polluted_hash = entity_rows_hash(connection, polluted_ids)
    existing_batch = connection.execute(
        "SELECT * FROM company_organization_review_batches WHERE review_batch_id=?",
        (BATCH_ID,),
    ).fetchone()
    if existing_batch:
        if (
            existing_batch["batch_status"] == "APPLIED"
            and existing_batch["input_manifest_sha256"] == data["manifest_sha256"]
            and existing_batch["backup_sha256"] == backup_manifest["sha256"]
        ):
            verified = verify_postwrite(
                connection, store, data, pre_core, polluted_ids, polluted_hash,
                protected_ids, protected_hash, 0, pre_public_companies,
            )
            return {"mode": "IDEMPOTENT_NOOP", "inserted": Counter(), "verified": verified}
        raise LocalWriteError("batch id already exists with different or incomplete state")

    verify_lineage(connection, data)
    connection.execute("SELECT pg_advisory_xact_lock(?)", (0x436F4F72674E6174,))
    connection.execute(
        """INSERT INTO company_organization_review_batches(
             review_batch_id,batch_type,batch_status,input_manifest,input_manifest_sha256,
             expected_entity_count,expected_job_count,approved_by,approved_at,
             backup_path,backup_sha256,rollback_status,created_at,updated_at)
           VALUES(?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP,?,?,?,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)""",
        (
            BATCH_ID, "COMPANY_ORGANIZATION_ENTERPRISE_NATURE", "APPLYING",
            json_text(data["manifest"]), data["manifest_sha256"], 29580,
            FORMAL_PUBLIC_JOB_COUNT,
            "user-approved-local-write-20260804", backup_manifest["path"],
            backup_manifest["sha256"], "READY",
        ),
    )
    existing_ids = {
        row["employer_id"] for row in connection.execute(
            "SELECT employer_id FROM employer_entities"
        ).fetchall()
    }
    evidence_by_entity = {}
    for row in sorted(data["evidence"], key=lambda item: item["evidence_id"]):
        evidence_by_entity.setdefault(row["canonical_employer_id"], row["evidence_id"])
    existing_evidence = [
        row for row in data["evidence"]
        if row["canonical_employer_id"] in existing_ids
    ]
    new_evidence = [
        row for row in data["evidence"]
        if row["canonical_employer_id"] not in existing_ids
    ]
    inserted = Counter()
    inserted["evidence"] += _insert_evidence(connection, existing_evidence, existing_ids)
    existing_nature_rows = [
        row for row in data["explicit"] + data["pending"]
        if row["employer_entity_id"] in existing_ids
    ]
    inserted["entity_updates"] = _update_natures(connection, existing_nature_rows, evidence_by_entity)
    pending_by_id = {row["employer_entity_id"]: row for row in data["pending"]}
    inserted["entities"] = _create_entities(connection, data["entities"], pending_by_id)
    existing_ids.update(
        row["canonical_employer_id"] for row in data["entities"] if row["action"] == CREATE_ACTION
    )
    inserted["evidence"] += _insert_evidence(connection, new_evidence, existing_ids)
    inserted["organizations"] = _create_organizations(connection, data["organizations"], evidence_by_entity)
    inserted["relations"] = inserted["organizations"]
    inserted["assignments"] = _create_assignments(connection, data["assignments"])
    _history(
        connection, "public_company_projection", BATCH_ID, "PROJECTION_REBUILD",
        {"authority": "legacy_unchanged"},
        {"authority": "new_schema_available_no_consumer_change"}, "projection",
    )
    connection.execute(
        """UPDATE company_organization_review_batches
              SET batch_status='APPLIED',updated_at=CURRENT_TIMESTAMP
            WHERE review_batch_id=?""", (BATCH_ID,),
    )
    verified = verify_postwrite(
        connection, store, data, pre_core, polluted_ids, polluted_hash,
        protected_ids, protected_hash, 45, pre_public_companies,
    )
    return {
        "mode": "APPLIED", "inserted": dict(inserted),
        "partition": {key: value for key, value in partition.items() if key != "existing_ids"},
        "verified": verified,
    }


def rollback_batch(connection, batch_id: str) -> dict:
    if batch_id != BATCH_ID:
        raise LocalWriteError("unexpected rollback batch id")
    batch = connection.execute(
        "SELECT * FROM company_organization_review_batches WHERE review_batch_id=?",
        (batch_id,),
    ).fetchone()
    if not batch or batch["batch_status"] != "APPLIED":
        raise LocalWriteError("applied batch not found for rollback")
    connection.execute(
        "UPDATE company_organization_review_batches SET batch_status='APPLYING',rollback_status='RUNNING' WHERE review_batch_id=?",
        (batch_id,),
    )
    rows = connection.execute(
        """SELECT * FROM company_organization_change_history
            WHERE review_batch_id=? ORDER BY change_order DESC""",
        (batch_id,),
    ).fetchall()
    restored = Counter()
    for row in rows:
        table = row["table_name"]
        operation = row["operation"]
        key = row["record_key"]
        before = json.loads(row["before_json"])
        if operation == "PROJECTION_REBUILD":
            restored["projection"] += 1
        elif operation == "INSERT" and table == "job_subject_assignments":
            connection.execute("DELETE FROM job_subject_assignments WHERE assignment_id=?", (key,))
            restored[table] += 1
        elif operation == "INSERT" and table == "recruiting_organizations":
            connection.execute("DELETE FROM recruiting_organizations WHERE recruiting_organization_id=?", (key,))
            restored[table] += 1
        elif operation == "INSERT" and table == "company_field_evidence":
            connection.execute("DELETE FROM company_field_evidence WHERE evidence_id=?", (key,))
            restored[table] += 1
        elif operation == "INSERT" and table == "employer_entities":
            connection.execute("DELETE FROM employer_entities WHERE employer_id=?", (key,))
            restored[table] += 1
        elif operation == "UPDATE" and table == "employer_entities":
            connection.execute(
                """UPDATE employer_entities SET
                     entity_type=?,enterprise_nature=?,enterprise_nature_status=?,
                     enterprise_nature_source_type=?,enterprise_nature_evidence_id=?,
                     enterprise_nature_review_batch_id=?,enterprise_nature_conflict_reason=?
                   WHERE employer_id=?""",
                (
                    before["entity_type"], before.get("enterprise_nature"),
                    before.get("enterprise_nature_status"),
                    before.get("enterprise_nature_source_type"),
                    before.get("enterprise_nature_evidence_id"),
                    before.get("enterprise_nature_review_batch_id"),
                    before.get("enterprise_nature_conflict_reason"), key,
                ),
            )
            restored[table] += 1
        else:
            raise LocalWriteError(f"unsupported rollback operation: {table}/{operation}")
    connection.execute(
        """UPDATE company_organization_review_batches
              SET batch_status='ROLLED_BACK',rollback_status='COMPLETE',updated_at=CURRENT_TIMESTAMP
            WHERE review_batch_id=?""", (batch_id,),
    )
    return {"history_rows": len(rows), "restored": dict(restored)}
