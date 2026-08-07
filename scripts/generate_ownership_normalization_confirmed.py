#!/usr/bin/env python3
"""Generate the proposed-only ownership normalization reports for 2026-08-04."""

from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import json
import os
import sys
import urllib.parse
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "app"
SCRIPTS_DIR = ROOT / "scripts"
DEFAULT_OUTPUT_DIR = (
    ROOT / ".runtime/reports/ownership-normalization-confirmed-20260804"
)
CONFIRMED_DIR = (
    ROOT / ".runtime/reports/company-manual-verification-confirmed-mapping-20260804"
)
RELEASE_DIR = ROOT / ".runtime/reports/release-readiness-and-deployment-20260804"

sys.path.insert(0, str(APP_DIR))
sys.path.insert(0, str(SCRIPTS_DIR))

import ownership_normalization as ownership  # noqa: E402
import generate_release_readiness_gate as report_helpers  # noqa: E402


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def text(value) -> str:
    return str(value if value is not None else "").strip()


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def json_dump(path: Path, payload) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def markdown_counts(values: dict) -> str:
    return "\n".join(f"- `{key}`: **{value:,}**" for key, value in values.items())


def guard_database_url(database_url: str) -> None:
    parsed = urllib.parse.urlsplit(database_url)
    database = parsed.path.lstrip("/")
    if (
        parsed.scheme not in {"postgres", "postgresql"}
        or parsed.hostname != "127.0.0.1"
        or parsed.port != 55441
        or database != "jobradar_local"
    ):
        raise SystemExit(
            "refusing database target outside 127.0.0.1:55441/jobradar_local"
        )


def write_input_reports(output_dir: Path, validation: dict) -> None:
    json_dump(output_dir / "00-input-validation.json", validation)
    blockers = validation.get("blockers", [])
    blocker_lines = (
        "\n".join(f"- `{item['code']}`: {item['message']}" for item in blockers)
        if blockers else "- 无"
    )
    content = f"""# GPT 企业性质输入核验

- 文件实际路径：`{validation.get('file_path', '')}`
- SHA-256：`{validation.get('sha256', '')}`
- 工作表：`{'、'.join(validation.get('sheet_names', []))}`
- 历史导出行：**{validation.get('mapping_data_row_count', 0)}**
- 非空历史值：**{validation.get('nonempty_raw_value_count', 0)}**
- 空值桶：**{validation.get('empty_raw_value_bucket_count', 0)}**
- 空规范映射：**{validation.get('empty_confirmed_nature_count', 0)}**
- 非法规范枚举：**{validation.get('invalid_canonical_enum_count', 0)}**
- proposed write 输入门禁：**{'PASS' if validation.get('proposed_write_allowed') else 'BLOCKED'}**
- 数据库修改量：**0**

## 字段

`{'`, `'.join(validation.get('field_names', []))}`

## GPT 动作统计

{markdown_counts(validation.get('mapping_action_counts', {}))}

## 规范企业性质统计

{markdown_counts(validation.get('canonical_nature_counts', {}))}

## 输入 blocker

{blocker_lines}

`说明` 页旧允许列表仅作为输入证据保留；正式校验以 `GPT处理口径`、
`gpt_confirmed_enterprise_nature` 和当前 12 类统一枚举为准。
"""
    (output_dir / "00-input-validation.md").write_text(content, encoding="utf-8")


def write_raw_mapping_reports(output_dir: Path, validation: dict, rows: list[dict]) -> None:
    payload = {
        "schema_version": "jobradar.ownership-raw-value-mapping/v1",
        "generated_at": utc_now(),
        "input_sha256": validation["sha256"],
        "database_modified_count": 0,
        "records": rows,
    }
    json_dump(output_dir / "01-raw-value-mapping.json", payload)
    fields = [field for field in validation["field_names"] if field in rows[0]]
    fields.append("workbook_row_number")
    report_helpers.write_csv(output_dir / "01-raw-value-mapping.csv", rows, fields)
    page = report_helpers.html_page(
        "GPT-confirmed historical ownership mapping",
        "41 行已严格校验；旧枚举不作为规范写入值。数据库修改量 0。",
        [("逐行映射", report_helpers.html_table(rows, fields))],
    )
    (output_dir / "01-raw-value-mapping.html").write_text(page, encoding="utf-8")


def query_rows(connection, sql: str, params=()) -> list[dict]:
    return [dict(row) for row in connection.execute(sql, params).fetchall()]


def migration_count(connection) -> int:
    row = connection.execute("SELECT COUNT(*) AS n FROM schema_migrations").fetchone()
    return int(row["n"])


def transaction_write_stats(connection) -> dict[str, int]:
    row = connection.execute(
        """SELECT COALESCE(SUM(n_tup_ins),0) AS inserted,
                  COALESCE(SUM(n_tup_upd),0) AS updated,
                  COALESCE(SUM(n_tup_del),0) AS deleted
             FROM pg_stat_xact_user_tables"""
    ).fetchone()
    return {key: int(row[key]) for key in ("inserted", "updated", "deleted")}


def build_manual_evidence(entities: list[dict], aliases: list[dict]):
    confirmed = load_json(CONFIRMED_DIR / "confirmed-mapping-import-summary.json")
    changes = load_json(CONFIRMED_DIR / "proposed-company-entity-changes.json")
    entity_ids_by_name = collections.defaultdict(set)
    for entity in entities:
        if text(entity.get("canonical_name")):
            entity_ids_by_name[text(entity["canonical_name"])].add(entity["employer_id"])
    for alias in aliases:
        if text(alias.get("alias_name")):
            entity_ids_by_name[text(alias["alias_name"])].add(alias["employer_id"])

    change_rows = changes["records"]
    changes_by_question = {row["question_id"]: row for row in change_rows}
    changes_by_signature = collections.defaultdict(list)
    for row in change_rows:
        changes_by_signature[(row["original_name"], row["canonical_company_name"])].append(row)

    direct = collections.defaultdict(list)
    inherited = collections.defaultdict(list)
    polluted = collections.defaultdict(list)
    for row in confirmed["confirmedMappings"]:
        item = {
            "canonical_company_name": row["canonical_company_name"],
            "group_or_legal_entity": row.get("group_or_legal_entity", ""),
            "recruiting_organization": row.get("recruiting_organization", ""),
            "original_name": row.get("original_name", ""),
            "enterprise_nature": row["enterprise_nature"],
            "review_ids": row.get("review_ids", []),
            "confirmation_source_url": row.get("confirmation_source_url", ""),
            "evidence_source": "42-subject manually confirmed mapping",
        }
        target_ids = set(entity_ids_by_name.get(row["canonical_company_name"], set()))
        for change in changes_by_signature.get(
            (row.get("original_name", ""), row["canonical_company_name"]), []
        ):
            target_ids.update(change.get("candidate_existing_entity_ids", []))
            for entity_id in change.get("polluted_employer_entity_ids", []):
                polluted[entity_id].append(item | {"question_id": change["question_id"]})
        for entity_id in target_ids:
            direct[entity_id].append(item)

        recruiting_names = {
            text(row.get("original_name")), text(row.get("recruiting_organization")),
        } - {"", text(row["canonical_company_name"])}
        for name in recruiting_names:
            for entity_id in entity_ids_by_name.get(name, set()) - target_ids:
                inherited[entity_id].append(item | {"matched_recruiting_name": name})

    return direct, inherited, polluted, confirmed, changes_by_question


def build_historical_evidence(connection, entities: list[dict]):
    evidence_by_entity = collections.defaultdict(list)
    evidence_ids_by_entity = collections.defaultdict(set)
    for entity in entities:
        evidence_by_entity[entity["employer_id"]].append({
            "raw_value": text(entity.get("ownership_type")),
            "source_field": "employer_entities.ownership_type",
            "source_ref": entity["employer_id"],
            "evidence_ids": [],
        })

    field_evidence = query_rows(
        connection,
        """SELECT evidence_id,company_key,field_value,source_type,source_ref,
                  confidence,verification_status,rule_version
             FROM company_field_evidence
            WHERE field_name='ownership_type'
            ORDER BY company_key,evidence_id""",
    )
    for row in field_evidence:
        entity_id = text(row.get("company_key"))
        evidence_ids_by_entity[entity_id].add(row["evidence_id"])
        evidence_by_entity[entity_id].append({
            "raw_value": text(row.get("field_value")),
            "source_field": "company_field_evidence.ownership_type",
            "source_ref": text(row.get("source_ref")),
            "evidence_ids": [row["evidence_id"]],
            "verification_status": text(row.get("verification_status")),
            "confidence": str(row.get("confidence") or ""),
        })

    job_evidence = query_rows(
        connection,
        """SELECT fc.canonical_employer_id AS employer_id,
                  fc.canonical_job_id,j.company_nature
             FROM fusion_canonical_jobs fc
             JOIN jobs j ON j.job_id=fc.production_job_id
            WHERE TRIM(COALESCE(fc.canonical_employer_id,''))<>''
              AND TRIM(COALESCE(j.company_nature,''))<>''
            ORDER BY fc.canonical_employer_id,fc.canonical_job_id""",
    )
    grouped_jobs = collections.defaultdict(lambda: collections.defaultdict(set))
    for row in job_evidence:
        grouped_jobs[row["employer_id"]][text(row["company_nature"])].add(
            row["canonical_job_id"]
        )
    for entity_id, values in grouped_jobs.items():
        for raw_value, canonical_ids in values.items():
            evidence_by_entity[entity_id].append({
                "raw_value": raw_value,
                "source_field": "jobs.company_nature",
                "source_ref": "fusion_canonical_jobs",
                "evidence_ids": sorted(canonical_ids)[:20],
                "evidence_count": len(canonical_ids),
            })
    return evidence_by_entity, evidence_ids_by_entity


def build_job_counts(connection, store):
    fusion = query_rows(
        connection,
        """SELECT canonical_job_id,production_job_id,canonical_employer_id
             FROM fusion_canonical_jobs
            WHERE TRIM(COALESCE(canonical_employer_id,''))<>''""",
    )
    canonical_ids = collections.defaultdict(set)
    root_ids = collections.defaultdict(set)
    employer_ids_by_root = collections.defaultdict(set)
    for row in fusion:
        entity_id = row["canonical_employer_id"]
        canonical_ids[entity_id].add(row["canonical_job_id"])
        if text(row.get("production_job_id")):
            root_ids[entity_id].add(row["production_job_id"])
            employer_ids_by_root[row["production_job_id"]].add(entity_id)

    source_counts = {
        row["employer_id"]: int(row["n"])
        for row in query_rows(
            connection,
            """SELECT fc.canonical_employer_id AS employer_id,
                      COUNT(DISTINCT fsr.raw_record_id) AS n
                 FROM fusion_canonical_jobs fc
            LEFT JOIN fusion_source_job_record fsr
                   ON fsr.canonical_job_id=fc.canonical_job_id
                WHERE TRIM(COALESCE(fc.canonical_employer_id,''))<>''
             GROUP BY fc.canonical_employer_id""",
        )
    }

    fields = "job_id,root_job_id"
    legacy = query_rows(
        connection,
        store._opportunity_cte(hybrid=False) + f" SELECT {fields} FROM opportunities",
    )
    hybrid = query_rows(
        connection,
        store._opportunity_cte(hybrid=True) + f" SELECT {fields} FROM opportunities",
    )
    public_counts = collections.Counter()
    for opportunity in hybrid:
        entity_ids = employer_ids_by_root.get(opportunity["root_job_id"], set())
        if len(entity_ids) == 1:
            public_counts[next(iter(entity_ids))] += 1
    universe = {
        "legacy_pre_fusion_visible_targets": len(legacy),
        "hybrid_api_visible_targets": len(hybrid),
        "mapped_to_unique_existing_entity": sum(public_counts.values()),
        "unmapped_or_ambiguous_entity_targets": len(hybrid) - sum(public_counts.values()),
        "current_formal_jobs_api_universe": "hybrid_api_visible_targets",
        "filter_coverage_denominator": len(hybrid),
        "status": (
            "UNIFIED" if len(legacy) == 57096 and len(hybrid) == 48447 else "BLOCKED_DRIFT"
        ),
    }
    return canonical_ids, root_ids, source_counts, public_counts, universe


def manual_metadata(evidence: list[dict]) -> dict:
    return {
        "manual_confirmed_nature": "|".join(sorted({
            text(item.get("enterprise_nature")) for item in evidence
            if text(item.get("enterprise_nature"))
        })),
        "canonical_subject_name": "|".join(sorted({
            text(item.get("canonical_company_name")) for item in evidence
            if text(item.get("canonical_company_name"))
        })),
        "group_subject": "|".join(sorted({
            text(item.get("group_or_legal_entity")) for item in evidence
            if text(item.get("group_or_legal_entity"))
        })),
        "legal_entity": "|".join(sorted({
            text(item.get("group_or_legal_entity")) for item in evidence
            if text(item.get("group_or_legal_entity"))
        })),
        "recruiting_organization": "|".join(sorted({
            text(item.get("recruiting_organization")) for item in evidence
            if text(item.get("recruiting_organization"))
        })),
        "review_ids": "|".join(sorted({
            review_id for item in evidence for review_id in item.get("review_ids", [])
        })),
        "manual_evidence_sources": "|".join(sorted({
            text(item.get("confirmation_source_url")) or text(item.get("evidence_source"))
            for item in evidence
        })),
    }


def resolve_entities(connection, store, mapping_rows: list[dict]):
    entities = query_rows(connection, "SELECT * FROM employer_entities ORDER BY employer_id")
    aliases = query_rows(
        connection,
        "SELECT employer_id,alias_name FROM employer_aliases ORDER BY employer_id,alias_name",
    )
    entity_by_id = {row["employer_id"]: row for row in entities}
    direct, inherited, polluted, confirmed, _ = build_manual_evidence(entities, aliases)
    history, stored_evidence_ids = build_historical_evidence(connection, entities)
    canonical_ids, root_ids, source_counts, public_counts, universe = build_job_counts(
        connection, store
    )
    mapping_by_raw = {row["raw_ownership_type"]: row for row in mapping_rows}
    records = []
    conflict_rows = []
    invalid_rows = []
    for entity in entities:
        entity_id = entity["employer_id"]
        direct_evidence = direct.get(entity_id, [])
        inherited_evidence = inherited.get(entity_id, [])
        polluted_evidence = polluted.get(entity_id, [])
        resolution = ownership.resolve_entity_evidence(
            entity,
            mapping_by_raw,
            history.get(entity_id, []),
            direct_evidence,
            inherited_evidence,
            polluted_evidence,
        )
        manual = manual_metadata(direct_evidence or inherited_evidence)
        parent = entity_by_id.get(text(entity.get("parent_employer_id")), {})
        historical_values = sorted({
            text(item.get("raw_value")) for item in history.get(entity_id, [])
            if text(item.get("raw_value"))
        })
        mapping = mapping_by_raw.get(text(entity.get("ownership_type")), {})
        evidence_ids = set(stored_evidence_ids.get(entity_id, set()))
        for item in history.get(entity_id, []):
            evidence_ids.update(item.get("evidence_ids", []))
        evidence_ids.update(f"review:{value}" for value in manual["review_ids"].split("|") if value)
        record = {
            "employer_entity_id": entity_id,
            "current_public_name": text(entity.get("canonical_name")),
            "canonical_subject_name": manual["canonical_subject_name"] or text(entity.get("canonical_name")),
            "group_subject": manual["group_subject"] or text(parent.get("canonical_name")),
            "legal_entity": manual["legal_entity"],
            "recruiting_organization": manual["recruiting_organization"],
            "entity_type": text(entity.get("entity_type")),
            "parent_employer_entity_id": text(entity.get("parent_employer_id")),
            "historical_ownership_type": text(entity.get("ownership_type")),
            "historical_related_values": "|".join(historical_values),
            "gpt_mapping_action": text(mapping.get("gpt_mapping_action")),
            "gpt_mapped_nature": text(mapping.get("gpt_confirmed_enterprise_nature")),
            "manual_confirmed_nature": manual["manual_confirmed_nature"],
            "other_trusted_evidence": manual["manual_evidence_sources"],
            "final_proposed_enterprise_nature": resolution["final_proposed_enterprise_nature"],
            "decision_source": resolution["decision_source"],
            "decision_priority": resolution["decision_priority"],
            "resolution_status": resolution["resolution_status"],
            "conflict_status": resolution["conflict_status"],
            "write_allowed": resolution["write_allowed"],
            "public_job_count": int(public_counts.get(entity_id, 0)),
            "source_record_count": int(source_counts.get(entity_id, 0)),
            "canonical_job_count": len(canonical_ids.get(entity_id, set())),
            "root_job_count": len(root_ids.get(entity_id, set())),
            "review_ids": manual["review_ids"],
            "evidence_ids": "|".join(sorted(evidence_ids)),
            "reason_codes": "|".join(resolution["reason_codes"]),
            "review_raw_values": "|".join(resolution["review_raw_values"]),
            "invalid_raw_values": "|".join(resolution["invalid_raw_values"]),
            "unknown_raw_values": "|".join(resolution["unknown_raw_values"]),
            "database_write_executed": False,
        }
        records.append(record)
        for conflict in resolution["conflicts"]:
            conflict_rows.append({
                "employer_entity_id": entity_id,
                "current_public_name": record["current_public_name"],
                "conflict_type": conflict["type"],
                "high_priority_value": conflict["high_priority_value"],
                "low_priority_historical_value": conflict["low_priority_value"],
                "adopted_value": conflict["adopted_value"],
                "conflict_reason": conflict["reason"],
                "source_evidence": record["other_trusted_evidence"] or record["historical_related_values"],
                "review_ids": record["review_ids"],
                "evidence_ids": record["evidence_ids"],
                "write_allowed": record["write_allowed"],
            })
        if mapping.get("gpt_mapping_action") == "DO_NOT_USE":
            invalid_rows.append({
                "employer_entity_id": entity_id,
                "current_public_name": record["current_public_name"],
                "invalid_raw_value": record["historical_ownership_type"],
                "pollution_kind": text(mapping.get("canonical_rule_basis")),
                "final_proposed_enterprise_nature": record["final_proposed_enterprise_nature"],
                "resolution_status": record["resolution_status"],
                "public_job_count": record["public_job_count"],
                "source_record_count": record["source_record_count"],
                "evidence_ids": record["evidence_ids"],
                "write_allowed": False,
            })
    return records, conflict_rows, invalid_rows, universe, confirmed


COMPANY_FIELDS = [
    "employer_entity_id", "current_public_name", "canonical_subject_name",
    "group_subject", "legal_entity", "recruiting_organization", "entity_type",
    "parent_employer_entity_id", "historical_ownership_type", "historical_related_values",
    "gpt_mapping_action", "gpt_mapped_nature", "manual_confirmed_nature",
    "other_trusted_evidence", "final_proposed_enterprise_nature", "decision_source",
    "decision_priority", "resolution_status", "conflict_status", "write_allowed",
    "public_job_count", "source_record_count", "canonical_job_count", "root_job_count",
    "review_ids", "evidence_ids", "reason_codes", "review_raw_values",
    "invalid_raw_values", "unknown_raw_values", "database_write_executed",
]


def write_three_format_report(
    output_dir: Path,
    stem: str,
    title: str,
    summary: str,
    records: list[dict],
    fields: list[str],
    schema_version: str,
) -> None:
    json_dump(output_dir / f"{stem}.json", {
        "schema_version": schema_version,
        "generated_at": utc_now(),
        "database_modified_count": 0,
        "record_count": len(records),
        "records": records,
    })
    report_helpers.write_csv(output_dir / f"{stem}.csv", records, fields)
    table = report_helpers.html_table(records, fields) if records else "<p>无记录。</p>"
    page = report_helpers.html_page(title, summary, [("逐主体记录", table)])
    (output_dir / f"{stem}.html").write_text(page, encoding="utf-8")


def write_company_reports(
    output_dir: Path,
    records: list[dict],
    conflicts: list[dict],
    invalid: list[dict],
) -> None:
    status_counts = dict(sorted(collections.Counter(
        row["resolution_status"] for row in records
    ).items()))
    write_three_format_report(
        output_dir,
        "02-company-level-evidence-resolution",
        "Company-level ownership evidence resolution",
        f"所有 {len(records):,} 个现有 employer_entity 均已输出；状态分布 {status_counts}。数据库修改量 0。",
        records,
        COMPANY_FIELDS,
        "jobradar.company-level-ownership-resolution/v1",
    )
    safe = [
        row for row in records
        if row["write_allowed"] and row["resolution_status"] in {
            "SAFE_BATCH_PROPOSED", "CONDITIONAL_PROPOSED_NO_CONFLICT",
        }
    ]
    write_three_format_report(
        output_dir,
        "03-safe-batch-proposed",
        "Conflict-free SAFE and CONDITIONAL proposals",
        "仅包含主体级无冲突且允许进入未来事务写入 dry-run 的历史映射；当前数据库修改量 0。",
        safe,
        COMPANY_FIELDS,
        "jobradar.ownership-safe-proposed/v1",
    )
    review = [row for row in records if not row["write_allowed"]]
    write_three_format_report(
        output_dir,
        "04-company-level-review-required",
        "Company-level review required",
        "包含银行、内资、股份制、复合外资/所有制、无证据、污染实体、招聘组织边界和冲突主体。",
        review,
        COMPANY_FIELDS,
        "jobradar.ownership-company-review-required/v1",
    )
    invalid_fields = list(invalid[0]) if invalid else [
        "employer_entity_id", "current_public_name", "invalid_raw_value",
        "pollution_kind", "final_proposed_enterprise_nature", "resolution_status",
        "public_job_count", "source_record_count", "evidence_ids", "write_allowed",
    ]
    json_dump(output_dir / "05-invalid-source-values.json", {
        "schema_version": "jobradar.ownership-invalid-source-values/v1",
        "generated_at": utc_now(),
        "database_modified_count": 0,
        "record_count": len(invalid),
        "records": invalid,
    })
    report_helpers.write_csv(
        output_dir / "05-invalid-source-values.csv", invalid, invalid_fields
    )
    conflict_fields = list(conflicts[0]) if conflicts else [
        "employer_entity_id", "current_public_name", "conflict_type",
        "high_priority_value", "low_priority_historical_value", "adopted_value",
        "conflict_reason", "source_evidence", "review_ids", "evidence_ids",
        "write_allowed",
    ]
    write_three_format_report(
        output_dir,
        "06-ownership-conflicts",
        "Ownership evidence conflicts",
        "人工高优先级覆盖与阻断性冲突均显式保留；没有静默覆盖。数据库修改量 0。",
        conflicts,
        conflict_fields,
        "jobradar.ownership-conflicts/v1",
    )


def coverage_summary(records: list[dict], universe: dict) -> dict:
    status_order = [
        "MANUAL_CONFIRMED",
        "SAFE_BATCH_PROPOSED",
        "CONDITIONAL_PROPOSED_NO_CONFLICT",
        "NEEDS_COMPANY_LEVEL_REVIEW",
        "INVALID_SOURCE_VALUE_ONLY",
        "NO_EVIDENCE",
        "BLOCKED_CONFLICT",
    ]
    breakdown = {}
    for status in status_order:
        selected = [row for row in records if row["resolution_status"] == status]
        breakdown[status] = {
            "company_count": len(selected),
            "public_job_count": sum(row["public_job_count"] for row in selected),
            "write_allowed_company_count": sum(bool(row["write_allowed"]) for row in selected),
        }
    covered = [
        row for row in records
        if row["write_allowed"]
        and row["final_proposed_enterprise_nature"] != "待确认"
    ]
    covered_public = sum(row["public_job_count"] for row in covered)
    denominator = universe["filter_coverage_denominator"]
    pending = [
        row for row in records
        if row["final_proposed_enterprise_nature"] == "待确认" or not row["write_allowed"]
    ]
    return {
        "schema_version": "jobradar.ownership-coverage-preview/v1",
        "generated_at": utc_now(),
        "public_job_universe": universe,
        "status_breakdown": breakdown,
        "normalized_ownership_covered_company_count": len(covered),
        "normalized_ownership_covered_public_job_count": covered_public,
        "normalized_ownership_public_job_coverage_rate": (
            covered_public / denominator if denominator else 0
        ),
        "pending_confirmation_company_count": len(pending),
        "pending_confirmation_public_job_count": sum(
            row["public_job_count"] for row in pending
        ) + universe["unmapped_or_ambiguous_entity_targets"],
        "unmapped_or_ambiguous_entity_public_job_count": universe[
            "unmapped_or_ambiguous_entity_targets"
        ],
        "database_modified_count": 0,
        "is_final_coverage": universe["status"] == "UNIFIED",
    }


def write_coverage_reports(output_dir: Path, coverage: dict) -> None:
    json_dump(output_dir / "07-coverage-preview.json", coverage)
    status_lines = "\n".join(
        f"- `{status}`：公司 **{values['company_count']:,}**，公开岗位 **{values['public_job_count']:,}**"
        for status, values in coverage["status_breakdown"].items()
    )
    universe = coverage["public_job_universe"]
    content = f"""# 企业性质覆盖率预览

## 主体状态

{status_lines}

## 规范覆盖

- 当前正式岗位 API 口径：`{universe['current_formal_jobs_api_universe']}`
- 覆盖率分母：**{universe['filter_coverage_denominator']:,}**
- 可写入明确规范企业性质公司：**{coverage['normalized_ownership_covered_company_count']:,}**
- 对应公开岗位：**{coverage['normalized_ownership_covered_public_job_count']:,}**
- 预览覆盖率：**{coverage['normalized_ownership_public_job_coverage_rate']:.2%}**
- 待确认/暂不可写公司：**{coverage['pending_confirmation_company_count']:,}**
- 待确认/未映射公开岗位：**{coverage['pending_confirmation_public_job_count']:,}**
- 公开岗位口径状态：**{universe['status']}**
- 数据库修改量：**0**

`57,096` 是去重前 legacy 诊断集合；`48,447` 是当前 Hybrid 正式 API 投影。
"""
    (output_dir / "07-coverage-preview.md").write_text(content, encoding="utf-8")


def write_no_write_reports(output_dir: Path, verification: dict) -> None:
    json_dump(output_dir / "08-no-write-verification.json", verification)
    core_lines = "\n".join(
        f"- `{table}`：{count:,} -> {verification['core_table_counts_after'][table]:,}"
        for table, count in verification["core_table_counts_before"].items()
    )
    content = f"""# 数据库零写入证明

- 数据库：`jobradar_local@127.0.0.1:55441`
- 事务模式：`READ ONLY`（服务端：`{verification['transaction_read_only']}`）
- migration 应用量：**{verification['migration_applied_count']}**
- 企业性质写入量：**{verification['ownership_write_count']}**
- 公司改名量：**{verification['company_rename_count']}**
- 实体新增量：**{verification['entity_insert_count']}**
- 岗位归属修改量：**{verification['job_assignment_update_count']}**
- 事务插入/更新/删除：**{verification['transaction_write_stats_after']}**
- 核心表计数一致：**{verification['core_counts_unchanged']}**

## 核心表计数

{core_lines}
"""
    (output_dir / "08-no-write-verification.md").write_text(content, encoding="utf-8")


def read_csv_rows(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def release_gate(records: list[dict], universe: dict, confirmed: dict) -> dict:
    five = load_json(RELEASE_DIR / "05-five-entity-reuse-audit.json")
    south_in_scope = read_csv_rows(RELEASE_DIR / "03-south-finance-in-scope.csv")
    south_outside = read_csv_rows(RELEASE_DIR / "03-south-finance-out-of-batch.csv")
    manual_summary = confirmed["summary"]
    unresolved = sum(not row["write_allowed"] for row in records)
    checks = {
        "gpt_workbook_validation_passed": True,
        "public_job_universe_unified": universe["status"] == "UNIFIED",
        "five_entity_reuse_audit_completed": len(five.get("records", [])) == 5,
        "polluted_23_entity_lineage_complete": (
            manual_summary.get("prior_polluted_employer_entity_count") == 23
            and manual_summary.get("unmatched_record_count") == 0
            and manual_summary.get("conflict_record_count") == 0
        ),
        "south_finance_scope_exact": ownership.south_finance_scope_is_exact(
            south_in_scope, south_outside
        ),
        "safe_conditional_output_has_no_unexplained_conflict": all(
            row["conflict_status"] == "NONE"
            for row in records
            if row["resolution_status"] in {
                "SAFE_BATCH_PROPOSED", "CONDITIONAL_PROPOSED_NO_CONFLICT",
            }
        ),
        "pending_values_excluded_from_explicit_filter": all(
            not row["write_allowed"]
            for row in records
            if row["final_proposed_enterprise_nature"] == "待确认"
        ),
        "minimal_schema_can_express_required_boundaries": False,
        "rollback_plan_complete": (
            CONFIRMED_DIR / "rollback-scope-preview.md"
        ).is_file(),
        "database_backup_plan_complete": (
            CONFIRMED_DIR / "rollback-scope-preview.md"
        ).is_file(),
        "company_semantic_review_queue_empty": unresolved == 0,
    }
    blockers = [name for name, passed in checks.items() if not passed]
    return {
        "checks": checks,
        "blockers": blockers,
        "unresolved_or_not_directly_writable_company_count": unresolved,
        "allowed_to_enter_schema_and_transaction_write": not blockers,
    }


def write_final_summary(
    output_dir: Path,
    validation: dict,
    records: list[dict],
    invalid: list[dict],
    conflicts: list[dict],
    coverage: dict,
    gate: dict,
) -> None:
    counts = collections.Counter(row["resolution_status"] for row in records)
    action_counts = validation["mapping_action_counts"]
    content = f"""# 企业性质 proposed-only 最终摘要

## GPT 输入核验

PASS；41 行（40 个非空历史值 + 1 个空值桶），SHA-256 `{validation['sha256']}`。

## 历史值映射统计

SAFE `{action_counts['SAFE_BATCH_MAP']}`；CONDITIONAL `{action_counts['CONDITIONAL_BATCH_MAP']}`；COMPANY_LEVEL_REVIEW `{action_counts['COMPANY_LEVEL_REVIEW']}`；DO_NOT_USE `{action_counts['DO_NOT_USE']}`。

## 公司主体级证据聚合

现有 employer_entity **{len(records):,}** 个全部完成只读聚合。

## 可安全 proposed 数量

**{counts.get('SAFE_BATCH_PROPOSED', 0):,}** 个主体。

## 条件性 proposed 数量

**{counts.get('CONDITIONAL_PROPOSED_NO_CONFLICT', 0):,}** 个主体。

## 需公司级确认数量

**{counts.get('NEEDS_COMPANY_LEVEL_REVIEW', 0):,}** 个主体；另有 **{counts.get('NO_EVIDENCE', 0):,}** 个无证据、**{counts.get('BLOCKED_CONFLICT', 0):,}** 个阻断冲突。

## 无效来源值

**{len(invalid):,}** 个主体记录为空值、人数、表头或占位污染。

## 企业性质冲突

显式冲突记录 **{len(conflicts):,}** 条；人工高优先级覆盖与阻断冲突均保留证据。

## 规范覆盖率预览

正式 Hybrid API 分母 **{coverage['public_job_universe']['filter_coverage_denominator']:,}**；可写入明确规范企业性质覆盖 **{coverage['normalized_ownership_covered_public_job_count']:,}** 条公开岗位（**{coverage['normalized_ownership_public_job_coverage_rate']:.2%}**）。

## 公开岗位口径状态

**{coverage['public_job_universe']['status']}**：57,096 为 legacy 去重前诊断集合，48,447 为当前正式 API。

## 当前数据库修改量

**0**。

## 是否允许进入 schema 和事务写入

**{'YES' if gate['allowed_to_enter_schema_and_transaction_write'] else 'NO'}**。Blocker：`{'`、`'.join(gate['blockers'])}`。

本轮按要求停止在 proposed-only；未应用 migration、未写入企业性质、未部署。
"""
    (output_dir / "FINAL-SUMMARY.md").write_text(content, encoding="utf-8")


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="GPT-confirmed .xlsx workbook")
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    return parser.parse_args()


def main() -> None:
    options = parse_args()
    output_dir = Path(options.output_dir).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    workbook = Path(options.input).expanduser().resolve()
    try:
        validation, mapping_rows, _ = ownership.validate_confirmed_workbook(workbook)
    except ownership.OwnershipInputValidationError as exc:
        write_input_reports(output_dir, exc.validation)
        print(json.dumps({
            "status": "INPUT_VALIDATION_BLOCKED",
            "database_modified_count": 0,
            "blockers": exc.validation.get("blockers", []),
        }, ensure_ascii=False, indent=2))
        raise SystemExit(2)
    write_input_reports(output_dir, validation)
    write_raw_mapping_reports(output_dir, validation, mapping_rows)

    guard_database_url(options.database_url)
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
        read_only = connection.execute("SHOW transaction_read_only").fetchone()[
            "transaction_read_only"
        ]
        identity = dict(connection.execute(
            "SELECT current_database() AS database,inet_server_port() AS port"
        ).fetchone())
        if read_only != "on" or identity != {"database": "jobradar_local", "port": 55441}:
            raise RuntimeError("read-only database identity guard failed")
        core_before = report_helpers.core_counts(connection)
        migrations_before = migration_count(connection)
        write_stats_before = transaction_write_stats(connection)
        records, conflicts, invalid, universe, confirmed = resolve_entities(
            connection, store, mapping_rows
        )
        if universe["status"] != "UNIFIED":
            raise RuntimeError(f"public job universe drift: {universe}")
        write_company_reports(output_dir, records, conflicts, invalid)
        coverage = coverage_summary(records, universe)
        write_coverage_reports(output_dir, coverage)
        gate = release_gate(records, universe, confirmed)
        core_after = report_helpers.core_counts(connection)
        migrations_after = migration_count(connection)
        write_stats_after = transaction_write_stats(connection)
        verification = {
            "schema_version": "jobradar.ownership-no-write-verification/v1",
            "generated_at": utc_now(),
            "database_identity": identity,
            "transaction_read_only": read_only,
            "migration_count_before": migrations_before,
            "migration_count_after": migrations_after,
            "migration_applied_count": migrations_after - migrations_before,
            "ownership_write_count": 0,
            "company_rename_count": 0,
            "entity_insert_count": 0,
            "job_assignment_update_count": 0,
            "transaction_write_stats_before": write_stats_before,
            "transaction_write_stats_after": write_stats_after,
            "core_table_counts_before": core_before,
            "core_table_counts_after": core_after,
            "core_counts_unchanged": core_before == core_after,
            "proposed_only": True,
            "migration_executed": False,
            "ddl_generated": False,
            "dml_sql_file_generated": False,
        }
        if (
            core_before != core_after
            or migrations_before != migrations_after
            or any(write_stats_after.values())
        ):
            raise RuntimeError("no-write verification failed")
        write_no_write_reports(output_dir, verification)
        write_final_summary(
            output_dir, validation, records, invalid, conflicts, coverage, gate
        )
        print(json.dumps({
            "status": "PROPOSED_ONLY_COMPLETE",
            "input_validation": "PASS",
            "company_count": len(records),
            "resolution_status_counts": dict(sorted(collections.Counter(
                row["resolution_status"] for row in records
            ).items())),
            "invalid_source_company_count": len(invalid),
            "conflict_record_count": len(conflicts),
            "public_job_universe": universe,
            "coverage": coverage,
            "gate": gate,
            "database_modified_count": 0,
        }, ensure_ascii=False, indent=2))
    finally:
        connection.rollback()
        connection.close()
        db.close_pool()


if __name__ == "__main__":
    main()
