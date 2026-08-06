#!/usr/bin/env python3
"""Validate, plan, and apply the full AI enterprise-nature workbook locally."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "scripts"))

from validate_enterprise_nature_review import (  # noqa: E402
    ALLOWED_NATURES,
    EXPLICIT_STATUSES,
    PENDING_STATUSES,
    read_only_url,
)


SHEET_NAME = "全量分类结果"
BATCH_ID = "enterprise-nature-ai-full-20260806-v1"
EXPECTED_ROWS = 16195
EXPECTED_CLASSIFIED = 16163
EXPECTED_MANUAL = 32
SOURCE_TYPE = "ENTERPRISE_NATURE_AI_FULL"
ALLOWED_CONFIDENCES = {"HIGH", "MEDIUM", "LOW"}
CONFIDENCE_VALUES = {"HIGH": 0.95, "MEDIUM": 0.70, "LOW": 0.40}
STRONG_HIGH_METHODS = {
    "上一轮确认结果",
    "中央金融企业名录匹配",
    "国务院国资委央企名录匹配",
    "外部检索确认",
    "原实体类型映射",
}
REQUIRED_COLUMNS = {
    "canonical_employer_id",
    "建议企业性质",
    "置信度",
    "判定依据",
    "证据链接",
    "规范主体建议",
    "母集团建议",
    "判定方式",
    "处理建议",
    "原队列",
}
AUTHORITY_FIELDS = (
    "enterprise_nature",
    "enterprise_nature_status",
    "enterprise_nature_source_type",
    "enterprise_nature_evidence_id",
    "enterprise_nature_review_batch_id",
    "enterprise_nature_conflict_reason",
)


class ImportRefused(RuntimeError):
    pass


def text(value) -> str:
    return str(value if value is not None else "").strip()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def stable_id(prefix: str, *parts: str) -> str:
    payload = "\x1f".join(text(part) for part in parts)
    return prefix + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


def json_text(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def guard_database_url(value: str) -> str:
    parsed = urlsplit(value)
    identity = (parsed.hostname, parsed.port, parsed.path.rsplit("/", 1)[-1])
    if identity != ("127.0.0.1", 55441, "jobradar_local"):
        raise ImportRefused(
            "database must be fixed local jobradar_local on 127.0.0.1:55441"
        )
    return value


def load_ai_rows(path: Path) -> tuple[list[dict], list[str]]:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:  # pragma: no cover - environment-specific
        raise ImportRefused("openpyxl is required to read the AI workbook") from exc
    workbook = load_workbook(path, read_only=True, data_only=True)
    if SHEET_NAME not in workbook.sheetnames:
        raise ImportRefused(f"missing worksheet: {SHEET_NAME}")
    sheet = workbook[SHEET_NAME]
    iterator = sheet.iter_rows(values_only=True)
    raw_headers = next(iterator, ())
    headers = [text(value) for value in raw_headers]
    if len(headers) != len(set(headers)):
        raise ImportRefused("worksheet contains duplicate headers")
    missing = sorted(REQUIRED_COLUMNS - set(headers))
    if missing:
        raise ImportRefused(f"worksheet missing required columns: {missing}")
    rows = []
    for row_number, values in enumerate(iterator, 2):
        if not any(value not in (None, "") for value in values):
            continue
        row = {
            header: values[index] if index < len(values) else None
            for index, header in enumerate(headers)
            if header
        }
        row["_row_number"] = row_number
        rows.append(row)
    workbook.close()
    return rows, headers


def mapped_status(row: dict) -> str:
    confidence = text(row.get("置信度")).upper()
    method = text(row.get("判定方式"))
    if confidence == "HIGH" and method in STRONG_HIGH_METHODS:
        return "SAFE_NORMALIZED"
    return "CONDITIONAL_NORMALIZED"


def validate_input(rows: list[dict]) -> dict:
    errors = []
    ids = []
    nature_counts = Counter()
    confidence_counts = Counter()
    handling_counts = Counter()
    status_counts = Counter()
    manual_rows = []
    classified_rows = []
    for row in rows:
        row_number = int(row.get("_row_number") or 0)
        employer_id = text(row.get("canonical_employer_id"))
        nature = text(row.get("建议企业性质"))
        confidence = text(row.get("置信度")).upper()
        method = text(row.get("判定方式"))
        basis = text(row.get("判定依据"))
        handling = text(row.get("处理建议"))
        ids.append(employer_id)
        handling_counts[handling or "<EMPTY>"] += 1
        if not employer_id:
            errors.append(f"row {row_number}: canonical_employer_id is empty")
        if handling == "人工识别":
            manual_rows.append(row)
            if nature:
                errors.append(
                    f"row {row_number}: 人工识别 row must not contain 建议企业性质"
                )
            if confidence:
                errors.append(f"row {row_number}: 人工识别 row must not contain 置信度")
            if method != "无法识别":
                errors.append(f"row {row_number}: 人工识别 row must use 判定方式=无法识别")
            continue
        classified_rows.append(row)
        if nature not in ALLOWED_NATURES:
            errors.append(f"row {row_number}: invalid/missing 建议企业性质 {nature!r}")
        else:
            nature_counts[nature] += 1
        if confidence not in ALLOWED_CONFIDENCES:
            errors.append(f"row {row_number}: invalid/missing 置信度 {confidence!r}")
        else:
            confidence_counts[confidence] += 1
        if not method:
            errors.append(f"row {row_number}: 判定方式 is required")
        if not basis:
            errors.append(f"row {row_number}: 判定依据 is required")
        status_counts[mapped_status(row)] += 1
    duplicates = sorted(
        employer_id for employer_id, count in Counter(ids).items()
        if employer_id and count > 1
    )
    if duplicates:
        errors.append(f"duplicate canonical_employer_id values: {duplicates[:20]}")
    if len(rows) != EXPECTED_ROWS:
        errors.append(f"expected {EXPECTED_ROWS} rows, got {len(rows)}")
    if len(classified_rows) != EXPECTED_CLASSIFIED:
        errors.append(
            f"expected {EXPECTED_CLASSIFIED} classified rows, got {len(classified_rows)}"
        )
    if len(manual_rows) != EXPECTED_MANUAL:
        errors.append(f"expected {EXPECTED_MANUAL} 人工识别 rows, got {len(manual_rows)}")
    return {
        "ok": not errors,
        "errors": errors,
        "input_rows": len(rows),
        "unique_id_count": len(set(ids)),
        "duplicate_id_count": len(ids) - len(set(ids)),
        "classified_rows": len(classified_rows),
        "manual_identification_rows": len(manual_rows),
        "nature_counts": dict(sorted(nature_counts.items())),
        "confidence_counts": dict(sorted(confidence_counts.items())),
        "handling_counts": dict(sorted(handling_counts.items())),
        "mapped_status_counts": dict(sorted(status_counts.items())),
        "strong_high_methods": sorted(STRONG_HIGH_METHODS),
    }


def load_database_rows(connection, employer_ids: list[str], *, lock: bool = False) -> dict[str, dict]:
    suffix = " FOR UPDATE" if lock else ""
    rows = connection.execute(
        """SELECT employer_id,canonical_name,enterprise_nature,
                  enterprise_nature_status,enterprise_nature_source_type,
                  enterprise_nature_evidence_id,enterprise_nature_review_batch_id,
                  enterprise_nature_conflict_reason
             FROM employer_entities WHERE employer_id = ANY(?)""" + suffix,
        (employer_ids,),
    ).fetchall()
    return {text(row["employer_id"]): dict(row) for row in rows}


def plan_import(rows: list[dict], database_rows: dict[str, dict]) -> dict:
    planned = []
    pending_manual = []
    missing_ids = []
    manual_same = []
    manual_conflicts = []
    explicit_same = []
    explicit_conflicts = []
    invalid_status = []
    for row in rows:
        employer_id = text(row.get("canonical_employer_id"))
        nature = text(row.get("建议企业性质"))
        current = database_rows.get(employer_id)
        if current is None:
            missing_ids.append(employer_id)
            continue
        current_nature = text(current.get("enterprise_nature"))
        current_status = text(current.get("enterprise_nature_status"))
        if text(row.get("处理建议")) == "人工识别":
            if current_status not in PENDING_STATUSES or current_nature:
                invalid_status.append(employer_id)
                continue
            pending_manual.append(row)
            continue
        if current_status == "MANUAL_CONFIRMED":
            target = manual_same if current_nature == nature else manual_conflicts
            target.append(employer_id)
            continue
        if current_status in EXPLICIT_STATUSES:
            target = explicit_same if current_nature == nature else explicit_conflicts
            target.append(employer_id)
            continue
        if current_status not in PENDING_STATUSES or current_nature:
            invalid_status.append(employer_id)
            continue
        planned.append({
            "canonical_employer_id": employer_id,
            "enterprise_nature": nature,
            "enterprise_nature_status": mapped_status(row),
            "confidence": text(row.get("置信度")).upper(),
            "confidence_value": CONFIDENCE_VALUES[text(row.get("置信度")).upper()],
            "evidence_basis": text(row.get("判定依据")),
            "evidence_url": text(row.get("证据链接")),
            "normalized_subject_name": text(row.get("规范主体建议")),
            "parent_group": text(row.get("母集团建议")),
            "decision_method": text(row.get("判定方式")),
            "handling_recommendation": text(row.get("处理建议")),
            "original_queue": text(row.get("原队列")),
            "current_nature": current_nature,
            "current_status": current_status,
        })
    planned.sort(key=lambda item: item["canonical_employer_id"])
    plan_payload = [{key: item[key] for key in sorted(item)} for item in planned]
    fingerprint = hashlib.sha256(json_text(plan_payload).encode("utf-8")).hexdigest()
    return {
        "planned": planned,
        "plan_sha256": fingerprint,
        "planned_updates": len(planned),
        "database_missing_ids": sorted(missing_ids),
        "database_missing_id_count": len(missing_ids),
        "manual_confirmed_protected": len(manual_same) + len(manual_conflicts),
        "manual_confirmed_same": sorted(manual_same),
        "manual_confirmed_conflicts": sorted(manual_conflicts),
        "existing_explicit_same": sorted(explicit_same),
        "existing_explicit_conflicts": sorted(explicit_conflicts),
        "invalid_current_state": sorted(invalid_status),
        "pending_manual": pending_manual,
    }


def plan_blockers(plan: dict) -> list[str]:
    blockers = []
    for key in (
        "database_missing_ids",
        "manual_confirmed_conflicts",
        "existing_explicit_conflicts",
        "invalid_current_state",
    ):
        if plan[key]:
            blockers.append(f"{key}: {len(plan[key])}")
    return blockers


def count_planned(planned: list[dict], field: str) -> dict:
    return dict(sorted(Counter(row[field] for row in planned).items()))


def snapshot(connection, store) -> dict:
    entity = dict(connection.execute("""SELECT
        COUNT(*) AS total,
        COUNT(*) FILTER (WHERE enterprise_nature_status IN (
          'MANUAL_CONFIRMED','SAFE_NORMALIZED','CONDITIONAL_NORMALIZED')) AS explicit,
        COUNT(*) FILTER (WHERE enterprise_nature_status IN (
          'PENDING_REVIEW','BLOCKED_CONFLICT','INVALID_SOURCE_ONLY')) AS pending,
        COUNT(*) FILTER (WHERE enterprise_nature_status='MANUAL_CONFIRMED') AS manual
      FROM employer_entities""").fetchone())
    nature_rows = connection.execute("""SELECT enterprise_nature,COUNT(*) AS count
        FROM employer_entities
       WHERE enterprise_nature_status IN (
         'MANUAL_CONFIRMED','SAFE_NORMALIZED','CONDITIONAL_NORMALIZED')
       GROUP BY enterprise_nature ORDER BY enterprise_nature""").fetchall()
    status_rows = connection.execute("""SELECT enterprise_nature_status,COUNT(*) AS count
        FROM employer_entities GROUP BY enterprise_nature_status
        ORDER BY enterprise_nature_status""").fetchall()
    table_counts = dict(connection.execute("""SELECT
        (SELECT COUNT(*) FROM jobs) AS jobs,
        (SELECT COUNT(*) FROM job_openings) AS job_openings,
        (SELECT COUNT(*) FROM company_field_evidence) AS evidence,
        (SELECT COUNT(*) FROM company_organization_change_history) AS history,
        (SELECT COUNT(*) FROM company_organization_review_batches) AS batches""").fetchone())
    public = dict(connection.execute(store._opportunity_cte(hybrid=True) + """ SELECT
        COUNT(*) AS total,
        COUNT(*) FILTER (WHERE enterprise_nature_status IN (
          'MANUAL_CONFIRMED','SAFE_NORMALIZED','CONDITIONAL_NORMALIZED')) AS explicit,
        COUNT(*) FILTER (WHERE enterprise_nature_status IN (
          'PENDING_REVIEW','BLOCKED_CONFLICT','INVALID_SOURCE_ONLY')) AS pending
      FROM opportunities
     WHERE opening_quality<>'unpublished'
       AND TRIM(COALESCE(position,''))<>''""").fetchone())
    authority_rows = connection.execute("""SELECT employer_id,enterprise_nature,
        enterprise_nature_status FROM employer_entities ORDER BY employer_id""").fetchall()
    id_hash = hashlib.sha256(
        "\n".join(text(row["employer_id"]) for row in authority_rows).encode("utf-8")
    ).hexdigest()
    manual_payload = [
        (text(row["employer_id"]), text(row["enterprise_nature"]))
        for row in authority_rows
        if text(row["enterprise_nature_status"]) == "MANUAL_CONFIRMED"
    ]
    manual_hash = hashlib.sha256(json_text(sorted(manual_payload)).encode("utf-8")).hexdigest()
    return {
        "employer_entities": {key: int(value) for key, value in entity.items()},
        "enterprise_nature_counts": {
            text(row["enterprise_nature"]): int(row["count"]) for row in nature_rows
        },
        "enterprise_nature_status_counts": {
            text(row["enterprise_nature_status"]): int(row["count"]) for row in status_rows
        },
        "public_jobs": {key: int(value) for key, value in public.items()},
        "table_counts": {key: int(value) for key, value in table_counts.items()},
        "canonical_employer_id_sha256": id_hash,
        "manual_confirmed_sha256": manual_hash,
    }


def configure(database_url: str, *, read_only: bool):
    os.environ.update({
        "DATABASE_BACKEND": "postgresql",
        "DATABASE_URL": read_only_url(database_url) if read_only else database_url,
        "DB_STATEMENT_TIMEOUT": "0",
        "DB_POOL_MIN_SIZE": "1",
        "DB_POOL_MAX_SIZE": "2",
    })
    import db  # noqa: PLC0415
    import store  # noqa: PLC0415
    return db, store


def verify_identity(connection, *, read_only: bool) -> dict:
    identity = dict(connection.execute("""SELECT current_database() AS database,
        inet_server_port() AS port,
        current_setting('transaction_read_only') AS read_only""").fetchone())
    expected = {"database": "jobradar_local", "port": 55441,
                "read_only": "on" if read_only else "off"}
    if identity != expected:
        raise ImportRefused(f"unexpected database identity: {identity}")
    return identity


def report_payload(input_path: Path, rows: list[dict], validation: dict,
                   plan: dict, baseline: dict, identity: dict) -> dict:
    blockers = validation["errors"] + plan_blockers(plan)
    return {
        "ok": not blockers,
        "mode": "DRY_RUN",
        "batch_id": BATCH_ID,
        "input": str(input_path.resolve()),
        "input_sha256": sha256_file(input_path),
        "database": identity,
        "validation": validation,
        "input_total_rows": validation["input_rows"],
        "non_empty_suggestion_rows": validation["classified_rows"],
        "manual_or_empty_skipped": validation["manual_identification_rows"],
        "database_missing_id_count": plan["database_missing_id_count"],
        "manual_confirmed_protection_count": plan["manual_confirmed_protected"],
        "existing_explicit_same_count": len(plan["existing_explicit_same"]),
        "existing_explicit_conflict_count": len(plan["existing_explicit_conflicts"]),
        "manual_confirmed_conflict_count": len(plan["manual_confirmed_conflicts"]),
        "actual_planned_updates": plan["planned_updates"],
        "planned_by_nature": count_planned(plan["planned"], "enterprise_nature"),
        "planned_by_confidence": count_planned(plan["planned"], "confidence"),
        "planned_by_status": count_planned(plan["planned"], "enterprise_nature_status"),
        "plan_sha256": plan["plan_sha256"],
        "blockers": blockers,
        "database_writes": 0,
        "baseline": baseline,
        "status_mapping": {
            "SAFE_NORMALIZED": (
                "HIGH and 判定方式 in strong_high_methods; AI evidence, never manual"
            ),
            "CONDITIONAL_NORMALIZED": (
                "all other non-empty HIGH/MEDIUM/LOW model or name/rule results"
            ),
            "PENDING_REVIEW": "处理建议=人工识别 with empty suggestion; no write",
            "strong_high_methods": sorted(STRONG_HIGH_METHODS),
        },
    }


def write_csv(path: Path, rows: list[dict], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
                    encoding="utf-8")


def write_dry_run_files(report_dir: Path, report: dict, plan: dict) -> None:
    write_json(report_dir / "02-dry-run.json", report)
    write_csv(report_dir / "03-planned-updates.csv", plan["planned"], [
        "canonical_employer_id", "enterprise_nature", "enterprise_nature_status",
        "confidence", "decision_method", "evidence_basis", "evidence_url",
        "normalized_subject_name", "parent_group", "handling_recommendation",
        "original_queue", "current_status",
    ])
    pending = [{
        "canonical_employer_id": text(row.get("canonical_employer_id")),
        "canonical_employer_name": text(row.get("canonical_employer_name")),
        "判定方式": text(row.get("判定方式")),
        "判定依据": text(row.get("判定依据")),
        "原队列": text(row.get("原队列")),
        "处理建议": text(row.get("处理建议")),
        "人工核实原因": text(row.get("人工核实原因")),
    } for row in plan["pending_manual"]]
    write_csv(report_dir / "04-pending-manual-identification.csv", pending,
              list(pending[0]) if pending else ["canonical_employer_id"])


def source_metadata(item: dict) -> dict:
    return {
        "batch_id": BATCH_ID,
        "original_confidence": item["confidence"],
        "decision_method": item["decision_method"],
        "evidence_basis": item["evidence_basis"],
        "evidence_url": item["evidence_url"],
        "normalized_subject_name": item["normalized_subject_name"],
        "parent_group": item["parent_group"],
        "original_queue": item["original_queue"],
        "handling_recommendation": item["handling_recommendation"],
    }


def authority_state(row: dict) -> dict:
    return {field: row.get(field) for field in AUTHORITY_FIELDS}


def insert_history(connection, *, table: str, key: str, operation: str,
                   before: dict, after: dict, suffix: str, timestamp: str) -> None:
    connection.execute("""INSERT INTO company_organization_change_history(
        change_id,review_batch_id,table_name,record_key,operation,before_json,
        after_json,idempotency_key,created_at) VALUES(?,?,?,?,?,?,?,?,?)""", (
        stable_id("echn_", BATCH_ID, table, key, suffix), BATCH_ID, table, key,
        operation, json_text(before), json_text(after),
        stable_id("eidem_", BATCH_ID, table, key, suffix), timestamp,
    ))


def load_backup_manifest(path: Path) -> dict:
    manifest = json.loads(path.read_text(encoding="utf-8"))
    dump_path = Path(manifest.get("path", ""))
    if not dump_path.is_file():
        raise ImportRefused("backup dump does not exist")
    actual_sha = sha256_file(dump_path)
    if actual_sha != manifest.get("sha256"):
        raise ImportRefused("backup dump SHA-256 mismatch")
    if not manifest.get("restore_verified"):
        raise ImportRefused("backup restore verification is not recorded")
    return manifest


def apply_import(args, input_path: Path, rows: list[dict], validation: dict) -> dict:
    if validation["errors"]:
        raise ImportRefused(f"input validation failed: {validation['errors'][:5]}")
    dry_report = json.loads(Path(args.dry_run_report).read_text(encoding="utf-8"))
    backup = load_backup_manifest(Path(args.backup_manifest))
    input_sha = sha256_file(input_path)
    if dry_report.get("batch_id") != BATCH_ID or dry_report.get("input_sha256") != input_sha:
        raise ImportRefused("dry-run report does not match batch/input")
    if not dry_report.get("ok") or int(dry_report.get("database_writes", -1)) != 0:
        raise ImportRefused("dry-run report is not an approved zero-write plan")
    db, store = configure(args.database_url, read_only=False)
    connection = store.conn()
    try:
        connection.execute("BEGIN ISOLATION LEVEL SERIALIZABLE")
        identity = verify_identity(connection, read_only=False)
        connection.advisory_xact_lock("enterprise-nature-ai-full", BATCH_ID)
        employer_ids = [text(row.get("canonical_employer_id")) for row in rows]
        database_rows = load_database_rows(connection, employer_ids, lock=True)
        before = snapshot(connection, store)
        plan = plan_import(rows, database_rows)
        blockers = plan_blockers(plan)
        existing_batch = connection.execute(
            "SELECT * FROM company_organization_review_batches WHERE review_batch_id=?",
            (BATCH_ID,),
        ).fetchone()
        if existing_batch:
            if (existing_batch["batch_status"] != "APPLIED"
                    or existing_batch["input_manifest_sha256"] != input_sha):
                raise ImportRefused("batch id exists with different or incomplete state")
            if blockers or plan["planned_updates"] != 0:
                raise ImportRefused(
                    "applied batch is not idempotent: "
                    f"planned={plan['planned_updates']} blockers={blockers}"
                )
            history_count = int(connection.execute(
                "SELECT COUNT(*) FROM company_organization_change_history WHERE review_batch_id=?",
                (BATCH_ID,),
            ).fetchone()[0])
            connection.commit()
            return {
                "ok": True, "mode": "NO_OP", "batch_id": BATCH_ID,
                "input_sha256": input_sha, "planned_updates": 0,
                "actual_updates": 0, "database_writes": 0,
                "history_rows_unchanged": history_count,
                "database": identity, "snapshot": before,
            }
        if blockers:
            raise ImportRefused(f"new conflicts since dry-run: {blockers}")
        if plan["plan_sha256"] != dry_report.get("plan_sha256"):
            raise ImportRefused("transaction plan differs from dry-run; rolling back")
        if plan["planned_updates"] != int(dry_report.get("actual_planned_updates", -1)):
            raise ImportRefused("transaction planned count differs from dry-run")
        manifest = {
            "input": str(input_path.resolve()),
            "input_sha256": input_sha,
            "plan_sha256": plan["plan_sha256"],
            "original_confidence_counts": validation["confidence_counts"],
            "status_mapping": dry_report["status_mapping"],
            "backup_manifest": str(Path(args.backup_manifest).resolve()),
        }
        timestamp = now_iso()
        connection.execute("""INSERT INTO company_organization_review_batches(
            review_batch_id,batch_type,batch_status,input_manifest,input_manifest_sha256,
            expected_entity_count,expected_job_count,approved_by,approved_at,backup_path,
            backup_sha256,rollback_status,created_at,updated_at)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
            BATCH_ID, "ENTERPRISE_NATURE_AI_FULL", "APPLYING", json_text(manifest),
            input_sha, plan["planned_updates"], 0, args.actor, timestamp,
            backup["path"], backup["sha256"], "READY", timestamp, timestamp,
        ))
        evidence_inserts = 0
        history_inserts = 0
        entity_updates = 0
        for item in plan["planned"]:
            employer_id = item["canonical_employer_id"]
            current = database_rows[employer_id]
            metadata = source_metadata(item)
            evidence_id = stable_id("enev_", BATCH_ID, employer_id, input_sha)
            evidence = {
                "evidence_id": evidence_id,
                "company_key": employer_id,
                "field_name": "enterprise_nature",
                "field_value": item["enterprise_nature"],
                "source_type": SOURCE_TYPE,
                "source_ref": json_text(metadata),
                "confidence": item["confidence_value"],
                "verification_status": item["enterprise_nature_status"],
                "verified_at": timestamp,
                "rule_version": BATCH_ID,
                "created_at": timestamp,
            }
            connection.execute("""INSERT INTO company_field_evidence(
                evidence_id,company_key,field_name,field_value,source_type,source_ref,
                confidence,verification_status,verified_at,rule_version,created_at)
              VALUES(?,?,?,?,?,?,?,?,?,?,?)""", tuple(evidence.values()))
            insert_history(connection, table="company_field_evidence", key=evidence_id,
                           operation="INSERT", before={}, after=evidence,
                           suffix="evidence", timestamp=timestamp)
            evidence_inserts += 1
            history_inserts += 1
            before_state = authority_state(current)
            after_state = {
                "enterprise_nature": item["enterprise_nature"],
                "enterprise_nature_status": item["enterprise_nature_status"],
                "enterprise_nature_source_type": SOURCE_TYPE,
                "enterprise_nature_evidence_id": evidence_id,
                "enterprise_nature_review_batch_id": BATCH_ID,
                "enterprise_nature_conflict_reason": None,
            }
            cursor = connection.execute("""UPDATE employer_entities SET
                enterprise_nature=?,enterprise_nature_status=?,
                enterprise_nature_source_type=?,enterprise_nature_evidence_id=?,
                enterprise_nature_review_batch_id=?,enterprise_nature_conflict_reason=?
              WHERE employer_id=? AND enterprise_nature_status=?
                AND enterprise_nature IS NULL""", (
                *after_state.values(), employer_id, item["current_status"],
            ))
            if cursor.rowcount != 1:
                raise ImportRefused(f"new write conflict for {employer_id}")
            insert_history(connection, table="employer_entities", key=employer_id,
                           operation="UPDATE", before=before_state,
                           after={**after_state, "source_metadata": metadata},
                           suffix="entity", timestamp=timestamp)
            entity_updates += 1
            history_inserts += 1
        connection.execute("""UPDATE company_organization_review_batches
            SET batch_status='APPLIED',updated_at=? WHERE review_batch_id=?""",
                           (now_iso(), BATCH_ID))
        after_rows = load_database_rows(connection, employer_ids)
        after = snapshot(connection, store)
        if before["employer_entities"]["total"] != after["employer_entities"]["total"]:
            raise ImportRefused("employer_entities total changed")
        if before["public_jobs"]["total"] != after["public_jobs"]["total"]:
            raise ImportRefused("public job total changed")
        if before["canonical_employer_id_sha256"] != after["canonical_employer_id_sha256"]:
            raise ImportRefused("canonical_employer_id set changed")
        if before["manual_confirmed_sha256"] != after["manual_confirmed_sha256"]:
            raise ImportRefused("MANUAL_CONFIRMED content changed")
        if after["employer_entities"]["pending"] != EXPECTED_MANUAL:
            raise ImportRefused(f"unexpected Pending count after write: {after}")
        remaining = plan_import(rows, after_rows)
        if remaining["planned_updates"] != 0 or plan_blockers(remaining):
            raise ImportRefused("post-write idempotency plan is not zero")
        connection.commit()
        return {
            "ok": True, "mode": "APPLIED", "batch_id": BATCH_ID,
            "input_sha256": input_sha, "plan_sha256": plan["plan_sha256"],
            "planned_updates": plan["planned_updates"],
            "actual_updates": entity_updates, "database_writes": entity_updates,
            "evidence_inserts": evidence_inserts, "history_inserts": history_inserts,
            "database": identity, "before": before, "after": after,
            "post_write_planned_updates": remaining["planned_updates"],
        }
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
        db.close_pool()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--mode", choices=("validate", "dry-run", "apply"), required=True)
    parser.add_argument("--batch-id", default=BATCH_ID)
    parser.add_argument("--database-url", default=os.environ.get(
        "DATABASE_URL", "postgresql://faymeg@127.0.0.1:55441/jobradar_local"))
    parser.add_argument("--report-dir", type=Path, required=True)
    parser.add_argument("--dry-run-report", type=Path)
    parser.add_argument("--backup-manifest", type=Path)
    parser.add_argument("--actor", default="user-approved-local-ai-import-20260806")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.batch_id != BATCH_ID:
        raise ImportRefused(f"batch id must be {BATCH_ID}")
    args.database_url = guard_database_url(args.database_url)
    input_path = args.input.resolve()
    rows, headers = load_ai_rows(input_path)
    validation = validate_input(rows)
    validation.update({
        "input": str(input_path),
        "input_sha256": sha256_file(input_path),
        "worksheet": SHEET_NAME,
        "headers": headers,
    })
    args.report_dir.mkdir(parents=True, exist_ok=True)
    if args.mode == "validate":
        db, store = configure(args.database_url, read_only=True)
        connection = store.conn()
        try:
            identity = verify_identity(connection, read_only=True)
            database_rows = load_database_rows(
                connection, [text(row.get("canonical_employer_id")) for row in rows]
            )
            plan = plan_import(rows, database_rows)
            validation["database"] = identity
            validation["database_missing_id_count"] = plan["database_missing_id_count"]
            validation["manual_confirmed_conflicts"] = plan["manual_confirmed_conflicts"]
            validation["ok"] = validation["ok"] and not (
                plan["database_missing_ids"] or plan["manual_confirmed_conflicts"]
            )
        finally:
            connection.close()
            db.close_pool()
        write_json(args.report_dir / "01-validator.json", validation)
        print(json.dumps(validation, ensure_ascii=False, indent=2, default=str))
        return 0 if validation["ok"] else 2
    if args.mode == "dry-run":
        db, store = configure(args.database_url, read_only=True)
        connection = store.conn()
        try:
            identity = verify_identity(connection, read_only=True)
            database_rows = load_database_rows(
                connection, [text(row.get("canonical_employer_id")) for row in rows]
            )
            plan = plan_import(rows, database_rows)
            baseline = snapshot(connection, store)
        finally:
            connection.close()
            db.close_pool()
        report = report_payload(input_path, rows, validation, plan, baseline, identity)
        write_dry_run_files(args.report_dir, report, plan)
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
        return 0 if report["ok"] else 2
    if not args.dry_run_report or not args.backup_manifest:
        raise ImportRefused("apply requires --dry-run-report and --backup-manifest")
    result = apply_import(args, input_path, rows, validation)
    output = ("07-idempotency-result.json" if result["mode"] == "NO_OP"
              else "06-apply-result.json")
    write_json(args.report_dir / output, result)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
