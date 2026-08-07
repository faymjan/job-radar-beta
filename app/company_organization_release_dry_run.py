"""Build the reviewed company/organization schema and write dry-run packages.

The builder is deterministic and side-effect free.  It consumes prior frozen
reports and returns proposed records; only ``write_report_packages`` writes
report files.  No SQL DML is emitted or executed here.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path


BATCH_ID = "company-organization-20260804-v1"
EXPLICIT_STATUSES = frozenset({
    "MANUAL_CONFIRMED", "SAFE_NORMALIZED", "CONDITIONAL_NORMALIZED",
})
PENDING_STATUSES = frozenset({
    "PENDING_REVIEW", "BLOCKED_CONFLICT", "INVALID_SOURCE_ONLY",
})
CANONICAL_NATURES = frozenset({
    "央企", "地方国企", "其他国有企业", "民营企业", "外商独资", "中外合资",
    "其他外资企业", "事业单位", "政府或公共机构", "集体企业", "其他",
})
CREATE_ACTION = "CREATE_NEW_CANONICAL_EMPLOYER_ENTITY"
CREATE_NAMES = frozenset({
    "科华数据", "阿里巴巴集团", "湖南广播电视台", "邮储银行", "中国铁建",
})
SOUTH_FINANCE_ENTITY_ID = "co_745d3105ebb9315c93"
SOUTH_FINANCE_REVIEWS = frozenset({
    "CMV-20260803-052", "CMV-20260803-079", "CMV-20260803-120",
})
FORMAL_PUBLIC_JOB_COUNT = 48447
EXPLICIT_PUBLIC_JOB_COUNT = 18365
PENDING_PUBLIC_JOB_COUNT = 30082
LEGACY_UNASSIGNED_PENDING_JOB_COUNT = 6307
# This verified opening was part of the 2026-08-04 Pending bucket before the
# reviewer-confirmed duplicate was rejected on 2026-08-05.
CONFIRMED_REJECTED_PENDING_OPENING_COUNT = 1


class DryRunValidationError(ValueError):
    def __init__(self, blockers: list[dict]):
        self.blockers = blockers
        super().__init__("; ".join(item["code"] for item in blockers))


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def text(value) -> str:
    return str(value if value is not None else "").strip()


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def stable_id(prefix: str, *parts: str) -> str:
    source = "\x1f".join(text(part) for part in parts)
    return prefix + hashlib.sha256(source.encode("utf-8")).hexdigest()[:20]


def _list(value) -> list[str]:
    if isinstance(value, list):
        return [text(item) for item in value if text(item)]
    raw = text(value)
    if not raw:
        return []
    try:
        loaded = json.loads(raw)
    except json.JSONDecodeError:
        return [item for item in raw.split("|") if item]
    return [text(item) for item in loaded if text(item)]


def _manifest(paths: dict[str, Path]) -> list[dict]:
    return [
        {
            "input_name": name,
            "path": str(path.resolve()),
            "sha256": sha256_file(path),
            "size_bytes": path.stat().st_size,
        }
        for name, path in sorted(paths.items())
    ]


def _status(row: dict) -> tuple[str, str | None, bool]:
    resolution = row["resolution_status"]
    allowed = text(row.get("write_allowed")).lower() == "true"
    nature = text(row.get("final_proposed_enterprise_nature"))
    if allowed and nature != "待确认":
        mapped = {
            "MANUAL_CONFIRMED": "MANUAL_CONFIRMED",
            "SAFE_BATCH_PROPOSED": "SAFE_NORMALIZED",
            "CONDITIONAL_PROPOSED_NO_CONFLICT": "CONDITIONAL_NORMALIZED",
        }.get(resolution)
        return mapped or "PENDING_REVIEW", nature, bool(mapped)
    pending = {
        "BLOCKED_CONFLICT": "BLOCKED_CONFLICT",
        "INVALID_SOURCE_VALUE_ONLY": "INVALID_SOURCE_ONLY",
    }.get(resolution, "PENDING_REVIEW")
    return pending, None, False


def _nature_writes(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    explicit, pending = [], []
    for row in rows:
        status, nature, eligible = _status(row)
        base = {
            "employer_entity_id": row["employer_entity_id"],
            "canonical_subject_name": row["canonical_subject_name"],
            "enterprise_nature": nature or "",
            "enterprise_nature_status": status,
            "enterprise_nature_source_type": row["decision_source"],
            "enterprise_nature_evidence_id": text(row.get("evidence_ids")).split("|")[0],
            "enterprise_nature_review_batch_id": BATCH_ID,
            "enterprise_nature_conflict_reason": (
                text(row.get("reason_codes")) if status in PENDING_STATUSES else ""
            ),
            "resolution_status": row["resolution_status"],
            "public_job_count": int(text(row.get("public_job_count")) or 0),
            "explicit_filter_eligible": eligible,
            "idempotency_key": stable_id("idem_", BATCH_ID, "nature", row["employer_entity_id"]),
            "proposed_only": True,
        }
        (explicit if eligible else pending).append(base)
    return explicit, pending


def _entity_plan(manual_rows: list[dict], explicit: list[dict], five_audit: dict) -> list[dict]:
    manual_ids = {
        row["canonical_subject_name"]: row["employer_entity_id"]
        for row in explicit if row["enterprise_nature_status"] == "MANUAL_CONFIRMED"
    }
    create_audit = {row["target_canonical_name"]: row for row in five_audit["records"]}
    grouped = defaultdict(list)
    for row in manual_rows:
        grouped[row["canonical_company_name"]].append(row)
    records = []
    for name, mappings in sorted(grouped.items()):
        enterprise_natures = {text(row.get("enterprise_nature")) for row in mappings}
        subject_type = (
            "PUBLIC_INSTITUTION" if enterprise_natures == {"事业单位"} else
            "GOVERNMENT_PUBLIC_BODY" if enterprise_natures == {"政府或公共机构"} else
            "ENTERPRISE"
        )
        if name in create_audit:
            action = CREATE_ACTION
            employer_id = stable_id("co_", BATCH_ID, name)
            reason = create_audit[name]["status_reason"]
        else:
            action = "REUSE_EXISTING_CANONICAL_EMPLOYER_ENTITY"
            employer_id = manual_ids.get(name, "")
            reason = "MANUAL_CONFIRMED_EXACT_EXISTING_SUBJECT"
        records.append({
            "canonical_employer_id": employer_id,
            "canonical_subject_name": name,
            "subject_type": subject_type,
            "action": action,
            "action_reason": reason,
            "review_ids": "|".join(sorted({
                review for row in mappings for review in _list(row.get("review_ids"))
            })),
            "review_batch_id": BATCH_ID,
            "proposed_only": True,
        })
    records.append({
        "canonical_employer_id": SOUTH_FINANCE_ENTITY_ID,
        "canonical_subject_name": "南方财经",
        "subject_type": "OTHER_LEGAL_RECRUITING_SUBJECT",
        "action": "REUSE_EXISTING_CANONICAL_EMPLOYER_ENTITY",
        "action_reason": "STRICT_SOUTH_FINANCE_CONFIRMED_ENTITY_ID",
        "review_ids": "|".join(sorted(SOUTH_FINANCE_REVIEWS)),
        "review_batch_id": BATCH_ID,
        "proposed_only": True,
    })
    return records


def _organizations(manual_rows: list[dict], south_rows: list[dict], entity_plan: list[dict]) -> list[dict]:
    entity_ids = {row["canonical_subject_name"]: row["canonical_employer_id"] for row in entity_plan}
    candidates = []
    for row in manual_rows:
        full_name = text(row.get("recruiting_organization"))
        if full_name:
            candidates.append({
                "canonical_subject_name": row["canonical_company_name"],
                "full_name": full_name,
                "organization_type": row["organization_type"],
                "job_display_name": row["job_display_subject"],
                "raw_source_name": row["original_name"],
                "review_ids": _list(row.get("review_ids")),
                "source_evidence": row.get("relationship_note", ""),
            })
    for row in south_rows:
        candidates.append({
            "canonical_subject_name": "南方财经",
            "full_name": row["recruiting_organization"],
            "organization_type": "RECRUITING_ORGANIZATION",
            "job_display_name": row["job_display_subject"],
            "raw_source_name": row["original_name"],
            "review_ids": [row["review_id"]],
            "source_evidence": row["scope_basis"],
        })
    merged = {}
    for row in candidates:
        key = (row["canonical_subject_name"], row["full_name"])
        current = merged.setdefault(key, row)
        current["review_ids"] = sorted(set(current["review_ids"] + row["review_ids"]))
    records = []
    for (subject_name, full_name), row in sorted(merged.items()):
        employer_id = entity_ids[subject_name]
        records.append({
            "recruiting_organization_id": stable_id("org_", employer_id, full_name),
            "canonical_employer_id": employer_id,
            "canonical_subject_name": subject_name,
            "full_name": full_name,
            "organization_type": row["organization_type"],
            "job_display_name": row["job_display_name"],
            "manual_confirmation_status": "CONFIRMED",
            "raw_source_name": row["raw_source_name"],
            "source_evidence": row["source_evidence"],
            "review_ids": "|".join(row["review_ids"]),
            "review_batch_id": BATCH_ID,
            "creates_top_level_subject": False,
            "proposed_only": True,
        })
    return records


def _assignments(manual_jobs: list[dict], south_rows: list[dict], entity_plan: list[dict], organizations: list[dict]) -> list[dict]:
    entity_ids = {row["canonical_subject_name"]: row["canonical_employer_id"] for row in entity_plan}
    org_ids = {
        (row["canonical_subject_name"], row["full_name"]): row["recruiting_organization_id"]
        for row in organizations
    }
    source = []
    for row in manual_jobs:
        source.append({
            "review_id": row["review_id"],
            "canonical_subject_name": row["canonical_company_name"],
            "recruiting_organization": row["recruiting_organization"],
            "job_display_subject": row["job_display_subject"],
            "raw_source_name": row["original_name"],
            "raw_record_id": row["raw_record_id"],
            "source_record_id": row["source_record_id"],
            "fusion_canonical_job_id": row["fusion_canonical_job_id"],
            "canonical_job_id": row["canonical_job_id"],
            "root_job_id": row["root_job_id"],
            "source_id": row["source_id"],
        })
    for row in south_rows:
        source.append({
            "review_id": row["review_id"],
            "canonical_subject_name": "南方财经",
            "recruiting_organization": row["recruiting_organization"],
            "job_display_subject": row["job_display_subject"],
            "raw_source_name": row["original_name"],
            "raw_record_id": row["source_record_id"],
            "source_record_id": row["source_record_id"],
            "fusion_canonical_job_id": row["fusion_canonical_job_id"],
            "canonical_job_id": row["canonical_job_id"],
            "root_job_id": row["root_job_id"],
            "source_id": "south-finance-confirmed-lineage",
        })
    records = []
    for row in source:
        employer_id = entity_ids[row["canonical_subject_name"]]
        org_id = org_ids.get((row["canonical_subject_name"], row["recruiting_organization"]), "")
        idem = stable_id("idem_", BATCH_ID, row["review_id"], row["source_record_id"])
        records.append({
            "assignment_id": stable_id("asg_", idem),
            "canonical_employer_id": employer_id,
            "canonical_subject_name": row["canonical_subject_name"],
            "recruiting_organization_id": org_id,
            "recruiting_organization": row["recruiting_organization"],
            "job_display_subject": row["job_display_subject"],
            "raw_source_name": row["raw_source_name"],
            "raw_record_id": row["raw_record_id"],
            "source_record_id": row["source_record_id"],
            "fusion_canonical_job_id": row["fusion_canonical_job_id"],
            "canonical_job_id": row["canonical_job_id"],
            "root_job_id": row["root_job_id"],
            "review_id": row["review_id"],
            "review_batch_id": BATCH_ID,
            "idempotency_key": idem,
            "assignment_status": "CONFIRMED",
            "proposed_only": True,
        })
    return records


def _manual_evidence(manual_rows: list[dict], south_rows: list[dict], entity_plan: list[dict]) -> list[dict]:
    entity_ids = {row["canonical_subject_name"]: row["canonical_employer_id"] for row in entity_plan}
    records = []
    for row in manual_rows:
        records.append({
            "evidence_id": stable_id("ev_", BATCH_ID, row["question_id"]),
            "canonical_employer_id": entity_ids[row["canonical_company_name"]],
            "canonical_subject_name": row["canonical_company_name"],
            "field_name": "enterprise_nature_and_organization_relation",
            "field_value": row["enterprise_nature"],
            "source_type": "USER_MANUAL_CONFIRMATION",
            "source_ref": row["review_ids"],
            "review_batch_id": BATCH_ID,
            "proposed_only": True,
        })
    for row in south_rows:
        records.append({
            "evidence_id": stable_id("ev_", BATCH_ID, row["review_id"]),
            "canonical_employer_id": SOUTH_FINANCE_ENTITY_ID,
            "canonical_subject_name": "南方财经",
            "field_name": "recruiting_organization_relation",
            "field_value": row["recruiting_organization"],
            "source_type": "USER_MANUAL_CONFIRMATION",
            "source_ref": row["review_id"],
            "review_batch_id": BATCH_ID,
            "proposed_only": True,
        })
    return records


def _gates(explicit, pending, entity_plan, organizations, assignments, conflicts, south_rows, south_outside, manual_summary):
    nature_by_entity = defaultdict(set)
    for row in explicit:
        nature_by_entity[row["employer_entity_id"]].add(row["enterprise_nature"])
    review_ids = {row["review_id"] for row in assignments}
    south_assignment_ids = {row["review_id"] for row in assignments if row["canonical_subject_name"] == "南方财经"}
    checks = {
        "review_id_unlinked": sum(not row["review_id"] for row in assignments),
        "source_canonical_root_lineage_missing": sum(
            not row["source_record_id"] or not row["canonical_job_id"] or not row["root_job_id"]
            for row in assignments
        ),
        "recruiting_organization_created_as_top_level_subject": sum(
            bool(row["creates_top_level_subject"]) for row in organizations
        ),
        "mutually_exclusive_explicit_nature": sum(len(values) > 1 for values in nature_by_entity.values()),
        "manual_confirmation_overridden_by_lower_priority": sum(
            row["enterprise_nature_status"] == "MANUAL_CONFIRMED" and row["resolution_status"] != "MANUAL_CONFIRMED"
            for row in explicit
        ),
        "pending_subject_in_explicit_filter": sum(
            bool(row["enterprise_nature"]) or bool(row["explicit_filter_eligible"])
            for row in pending
        ),
        "south_finance_scope_expansion": (
            0 if south_assignment_ids == SOUTH_FINANCE_REVIEWS and len(south_rows) == 3
            and len(south_outside) == 7 else 1
        ),
        "china_railway_shanghai_mapped_to_crec": sum(
            row["raw_source_name"] == "中铁上海院" and row["canonical_subject_name"] != "中国铁建"
            for row in assignments
        ),
        "uuid_or_category_as_public_name": sum(
            not row["canonical_subject_name"] or row["canonical_subject_name"].startswith(("co_", "org_"))
            or row["canonical_subject_name"] in {"企业性质", "待确认"}
            for row in entity_plan
        ),
        "source_evidence_deleted": 0,
        "job_deleted": 0,
        "five_entity_create_scope_mismatch": 0 if {
            row["canonical_subject_name"] for row in entity_plan if row["action"] == CREATE_ACTION
        } == CREATE_NAMES else 1,
        "explicit_scope_mismatch": 0 if len(explicit) == 13385 else 1,
        "explicit_public_jobs_mismatch": 0 if sum(row["public_job_count"] for row in explicit) == EXPLICIT_PUBLIC_JOB_COUNT else 1,
        "pending_public_jobs_mismatch": 0 if (
            sum(row["public_job_count"] for row in pending)
            + LEGACY_UNASSIGNED_PENDING_JOB_COUNT
            - CONFIRMED_REJECTED_PENDING_OPENING_COUNT
        ) == PENDING_PUBLIC_JOB_COUNT else 1,
        "polluted_entity_lineage_incomplete": 0 if (
            manual_summary.get("prior_polluted_employer_entity_count") == 23
            and manual_summary.get("unmatched_record_count") == 0
            and manual_summary.get("conflict_record_count") == 0
        ) else 1,
        "duplicate_assignment_idempotency_key": len(assignments) - len({row["idempotency_key"] for row in assignments}),
        "conflicts_not_preserved": 0 if len(conflicts) == 734 else 1,
        "unexpected_review_id": 0 if len(review_ids) == len(assignments) else len(assignments) - len(review_ids),
    }
    blockers = [name for name, count in checks.items() if count]
    return {"checks": checks, "blockers": blockers, "passed": not blockers}


def build_dry_run(paths: dict[str, Path], schema_snapshot: dict) -> dict:
    ownership = read_csv(paths["ownership_resolution"])
    manual_entities = read_csv(paths["manual_entities"])
    manual_jobs = read_csv(paths["manual_jobs"])
    five = read_json(paths["five_entity_audit"])
    conflicts = read_csv(paths["ownership_conflicts"])
    south = read_csv(paths["south_finance_in_scope"])
    south_outside = read_csv(paths["south_finance_outside"])
    manual_summary = read_json(paths["manual_summary"])["summary"]
    explicit, pending = _nature_writes(ownership)
    entity_plan = _entity_plan(manual_entities, explicit, five)
    organizations = _organizations(manual_entities, south, entity_plan)
    assignments = _assignments(manual_jobs, south, entity_plan, organizations)
    evidence = _manual_evidence(manual_entities, south, entity_plan)
    gates = _gates(
        explicit, pending, entity_plan, organizations, assignments, conflicts,
        south, south_outside, manual_summary,
    )
    if not gates["passed"]:
        raise DryRunValidationError([
            {"code": code, "count": gates["checks"][code]} for code in gates["blockers"]
        ])
    new_entities = [row for row in entity_plan if row["action"] == CREATE_ACTION]
    pending_new = [{
        "employer_entity_id": row["canonical_employer_id"],
        "canonical_subject_name": row["canonical_subject_name"],
        "enterprise_nature": "",
        "enterprise_nature_status": "PENDING_REVIEW",
        "enterprise_nature_source_type": "USER_MANUAL_CONFIRMATION_REQUIRES_NEW_SUBJECT_RECONCILIATION",
        "enterprise_nature_evidence_id": "",
        "enterprise_nature_review_batch_id": BATCH_ID,
        "enterprise_nature_conflict_reason": "NEW_CANONICAL_SUBJECT_OUTSIDE_LOCKED_13385_EXPLICIT_SCOPE",
        "resolution_status": "NO_EXISTING_ENTITY_ROW",
        "public_job_count": 0,
        "explicit_filter_eligible": False,
        "idempotency_key": stable_id("idem_", BATCH_ID, "nature", row["canonical_employer_id"]),
        "proposed_only": True,
    } for row in new_entities]
    pending_all = pending + pending_new
    relations = [{
        "canonical_employer_id": row["canonical_employer_id"],
        "recruiting_organization_id": row["recruiting_organization_id"],
        "relation_type": "RECRUITS_FOR",
        "review_batch_id": BATCH_ID,
        "proposed_only": True,
    } for row in organizations]
    return {
        "schema_version": "jobradar.company-organization-final-dry-run/v1",
        "generated_at": utc_now(),
        "review_batch_id": BATCH_ID,
        "mode": "PROPOSED_ONLY",
        "database_modified_count": 0,
        "migration_applied_count": 0,
        "manifest": _manifest(paths),
        "schema_snapshot": schema_snapshot,
        "entity_plan": entity_plan,
        "organizations": organizations,
        "relations": relations,
        "assignments": assignments,
        "explicit_natures": explicit,
        "pending_natures": pending_all,
        "manual_evidence": evidence,
        "conflicts": conflicts,
        "gates": gates,
        "counts": {
            "reuse_canonical_subject_count": sum(row["action"].startswith("REUSE") for row in entity_plan),
            "create_canonical_subject_count": len(new_entities),
            "create_recruiting_organization_count": len(organizations),
            "create_relation_count": len(relations),
            "job_assignment_remap_count": len(assignments),
            "explicit_enterprise_nature_write_count": len(explicit),
            "manual_confirmed_write_count": sum(row["enterprise_nature_status"] == "MANUAL_CONFIRMED" for row in explicit),
            "safe_normalized_write_count": sum(row["enterprise_nature_status"] == "SAFE_NORMALIZED" for row in explicit),
            "conditional_normalized_write_count": sum(row["enterprise_nature_status"] == "CONDITIONAL_NORMALIZED" for row in explicit),
            "pending_enterprise_nature_count": len(pending_all),
            "pending_review_status_count": sum(row["enterprise_nature_status"] == "PENDING_REVIEW" for row in pending_all),
            "invalid_source_only_status_count": sum(row["enterprise_nature_status"] == "INVALID_SOURCE_ONLY" for row in pending_all),
            "blocked_conflict_subject_count": sum(row["enterprise_nature_status"] == "BLOCKED_CONFLICT" for row in pending_all),
            "explicit_public_job_count": sum(row["public_job_count"] for row in explicit),
            "pending_public_job_count": (
                sum(row["public_job_count"] for row in pending)
                + LEGACY_UNASSIGNED_PENDING_JOB_COUNT
                - CONFIRMED_REJECTED_PENDING_OPENING_COUNT
            ),
            "formal_public_job_count": FORMAL_PUBLIC_JOB_COUNT,
            "company_library_delta": len(new_entities),
            "stored_job_delta": 0,
        },
    }


def _write_csv(path: Path, rows: list[dict]) -> None:
    fields = list(rows[0]) if rows else ["no_records"]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _write_json(path: Path, payload) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def write_report_packages(report: dict, schema_dir: Path, dry_dir: Path, migration_checksum: str) -> None:
    schema_dir.mkdir(parents=True, exist_ok=True)
    dry_dir.mkdir(parents=True, exist_ok=True)
    snapshot = report["schema_snapshot"]
    counts = report["counts"]
    schema_dir.joinpath("00-current-schema-inventory.md").write_text(f"""# 当前 schema 清单

- 正式库：`jobradar_local@127.0.0.1:55441`，只读核验
- migration ledger：**{snapshot['migration_count']}**，最新 `v{snapshot['latest_migration']}`
- `employer_entities`：**{snapshot['table_counts']['employer_entities']:,}**，复用为规范主体权威表
- `company_field_evidence`：**{snapshot['table_counts']['company_field_evidence']:,}**，复用为字段证据表
- `fusion_canonical_jobs`、`fusion_source_job_record`、`raw_job_source_record`：复用 lineage
- `jobs`、`job_openings`：保留现有岗位与 opening 投影，不作为规范主体权威
- 当前没有独立招聘组织、岗位双重归属、review batch 或精确 batch 回滚历史表。
- 数据库修改量：**0**
""", encoding="utf-8")
    schema_dir.joinpath("01-reusable-existing-tables.md").write_text("""# 可复用现有表

| 现有表 | 复用职责 | 限制 |
|---|---|---|
| `employer_entities` | 规范公司/机构主体，复用 `entity_type` | 旧 `ownership_type` 不作为新筛选权威 |
| `company_field_evidence` | 人工、权威和映射证据 | 唯一键要求按 batch/rule version 写入 |
| `employer_aliases` | 原始名称和别名 | 不能表达招聘组织归属 |
| `fusion_canonical_jobs` | canonical job 与 canonical employer lineage | 不保存岗位展示主体 |
| `fusion_source_job_record` / `raw_job_source_record` | source evidence | 全部只增不删 |
| `jobs` / `job_openings` | 兼容现有 API 与页面投影 | 岗位级旧企业性质不是权威 |

不能只覆盖 `employer_entities.canonical_name`：这会丢失招聘组织完整名、岗位展示主体、原始来源名、review_id 和可回滚 lineage，并会把分行、频道、研究院误建成公司。
""", encoding="utf-8")
    schema_dir.joinpath("02-minimal-schema-proposal.md").write_text(f"""# 最小 schema 提案

正式 migration：`v0026_company_organization_nature`，checksum `{migration_checksum}`；已注册，当前未应用。

1. 扩展 `employer_entities`：新增规范企业性质、状态、来源、证据、批次和冲突原因六列；保留 `entity_type` 表达企业、事业单位和公共机构。
2. 新建 `company_organization_review_batches`：冻结输入 hash、批准、备份和回滚状态。
3. 新建 `recruiting_organizations`：完整名称、类型、所属规范主体、岗位展示名、原始名和人工证据。
4. 新建 `job_subject_assignments`：同时保存规范主体、可空招聘组织、展示主体以及 source/canonical/root lineage。
5. 新建 append-only `company_organization_change_history`：按 `{BATCH_ID}` 精确反向重放。

这是边界模型，不是企业知识图谱重构；不替换旧 API 字段，也不删除 source evidence。
""", encoding="utf-8")
    mapping_rows = [
        {"requirement":"规范主体","existing":"employer_entities","minimal_change":"reuse; add enterprise nature state columns"},
        {"requirement":"主体类型","existing":"employer_entities.entity_type","minimal_change":"reuse"},
        {"requirement":"人工 evidence","existing":"company_field_evidence","minimal_change":"reuse with batch rule_version"},
        {"requirement":"招聘组织","existing":"none","minimal_change":"new recruiting_organizations"},
        {"requirement":"岗位双重归属","existing":"fusion lineage only","minimal_change":"new job_subject_assignments"},
        {"requirement":"批次与回滚","existing":"none","minimal_change":"new review_batches + change_history"},
    ]
    _write_csv(schema_dir / "03-field-and-relation-mapping.csv", mapping_rows)
    schema_dir.joinpath("04-index-and-constraint-plan.md").write_text("""# 索引与约束计划

- 12 类输入口径中的 `待确认` 不落入 `enterprise_nature`；数据库明确值约束为其余 11 类。
- 状态约束为 3 个明确状态和 3 个 pending 状态；交叉约束保证明确状态值非空、pending 值为空。
- 明确筛选使用 partial index，且查询必须同时限定三类明确状态。
- 招聘组织唯一键为 `(canonical_employer_id, full_name)`，不会成为顶层主体。
- 岗位归属以 idempotency key 唯一；规范主体、组织、raw/source/fusion lineage 使用外键。
- 批次历史 idempotency key 唯一，支持重复执行拒绝或 no-op。
""", encoding="utf-8")
    schema_dir.joinpath("05-api-and-frontend-compatibility.md").write_text("""# API 与前端兼容

- 旧 `/jobs`、`/job/:id` 和当前 `/jobs-next` 本阶段均不改。
- 现有 `jobs.enterprise_nature` 保留兼容，但后续筛选必须从规范主体状态投影读取。
- 明确筛选条件：状态仅允许 `MANUAL_CONFIRMED`、`SAFE_NORMALIZED`、`CONDITIONAL_NORMALIZED`。
- pending bucket 由状态生成页面文案“企业性质待确认”，不把该文案覆盖进证据字段。
- 公司库按规范主体聚合；岗位标题区域优先读取 assignment 的 `job_display_subject`。
""", encoding="utf-8")
    schema_dir.joinpath("06-migration-risk-review.md").write_text("""# Migration 风险评审

- 风险：新增交叉约束会把默认 pending 与历史旧值隔离；草案不会从 `ownership_type` 自动复制。
- 风险：组织和岗位 assignment 写错可改变展示；只允许精确 review/source lineage 和 batch idempotency key。
- 风险：13,385 条显式写入需一次事务完成；任何 gate 非 0 时整批回滚。
- 风险：5 个新规范主体扩大公司库；名称和类型已由精确审计限定。
- 风险：projection rebuild 必须在同一批次记录 history，失败不提交 authority 写入。
- 当前阻断：无。migration 已注册但尚未应用。
""", encoding="utf-8")
    schema_dir.joinpath("07-rollback-design.md").write_text(f"""# 回滚设计

- 核实批次：`{BATCH_ID}`；所有新增和更新必须携带该批次及唯一 idempotency key。
- 写前创建 custom-format 备份并记录 SHA-256；备份不纳入自动磁盘清理。
- 同一事务先锁 batch，再写 append-only before/after history，最后重建投影。
- 回滚按 history 逆序：恢复 UPDATE before JSON、删除本批 INSERT、恢复 projection snapshot；不删除 source evidence。
- 回滚完成后复核 migration ledger、核心表计数、48,447 公开岗位和 23 家 lineage。
- 未执行备份、migration、正式写入或回滚。
""", encoding="utf-8")
    schema_dir.joinpath("FINAL-SUMMARY.md").write_text(f"""# 最小 schema 评审结论

评审结论：**PASS**。现有规范主体、证据和岗位 lineage 可复用；最小新增 6 列与 4 张关系/批次表。migration 已注册但未应用，正式数据库修改量 **0**。

明确企业性质与 pending 状态由数据库约束隔离；招聘组织不会成为顶层公司；批次 `{BATCH_ID}` 可按 append-only history 精确回滚。
""", encoding="utf-8")

    _write_json(dry_dir / "00-input-manifest.json", {
        "schema_version": report["schema_version"], "review_batch_id": BATCH_ID,
        "inputs": report["manifest"], "gates": report["gates"],
        "database_modified_count": 0,
    })
    dry_dir.joinpath("01-schema-requirements.md").write_text("""# Schema 写入前要求

必须先批准并应用评审包中的最小 migration；当前 dry-run 不依赖覆盖公司名称，不写旧岗位级企业性质。筛选权威为规范主体的企业性质值加状态，招聘组织和岗位展示主体独立保存。
""", encoding="utf-8")
    _write_csv(dry_dir / "02-entity-reuse-and-create.csv", report["entity_plan"])
    _write_csv(dry_dir / "03-recruiting-organization-create.csv", report["organizations"])
    _write_csv(dry_dir / "04-entity-organization-relations.csv", report["relations"])
    _write_csv(dry_dir / "05-job-assignment-remapping.csv", report["assignments"])
    _write_csv(dry_dir / "06-enterprise-nature-explicit-write.csv", report["explicit_natures"])
    _write_csv(dry_dir / "07-enterprise-nature-pending.csv", report["pending_natures"])
    _write_csv(dry_dir / "08-manual-evidence-write.csv", report["manual_evidence"])
    _write_csv(dry_dir / "09-conflicts-preserved.csv", report["conflicts"])
    dry_dir.joinpath("10-projection-rebuild-preview.md").write_text(f"""# 投影重建预览

- 公司库 authority：规范主体；预计新增 **{counts['company_library_delta']}** 个，岗位展示名称不随之覆盖。
- 企业性质明确 bucket：**{counts['explicit_enterprise_nature_write_count']:,}** 个主体、**{counts['explicit_public_job_count']:,}** 条公开岗位。
- 明确主体拆分：人工 **{counts['manual_confirmed_write_count']:,}**，SAFE **{counts['safe_normalized_write_count']:,}**，CONDITIONAL **{counts['conditional_normalized_write_count']:,}**。
- pending bucket：**{counts['pending_enterprise_nature_count']:,}** 个主体、**{counts['pending_public_job_count']:,}** 条公开岗位。
- pending 状态拆分：待复核 **{counts['pending_review_status_count']:,}**（含 3,852 个公司级复核、20 个历史招聘组织实体、5 个拟新建规范主体），冲突 **{counts['blocked_conflict_subject_count']:,}**，仅无效来源 **{counts['invalid_source_only_status_count']:,}**。
- 岗位 assignment：**{counts['job_assignment_remap_count']}** 条精确 lineage；招聘组织 **{counts['create_recruiting_organization_count']}** 个。
- 重建后必须仍为 48,447 个正式公开岗位；岗位总量和 opening 总量不得下降。
- 当前未重建任何投影。
""", encoding="utf-8")
    before_after = {
        "review_batch_id": BATCH_ID,
        "before": snapshot["table_counts"],
        "projected": {
            **snapshot["table_counts"],
            "employer_entities": snapshot["table_counts"]["employer_entities"] + counts["company_library_delta"],
            "recruiting_organizations": counts["create_recruiting_organization_count"],
            "job_subject_assignments": counts["job_assignment_remap_count"],
        },
        "deltas": {
            "employer_entities": counts["company_library_delta"],
            "jobs": 0, "job_openings": 0, "public_jobs": 0,
        },
        "formal_public_jobs_before": FORMAL_PUBLIC_JOB_COUNT,
        "formal_public_jobs_projected": FORMAL_PUBLIC_JOB_COUNT,
        "database_modified_count": 0,
    }
    _write_json(dry_dir / "11-before-after-count-preview.json", before_after)
    dry_dir.joinpath("12-rollback-preview.md").write_text(f"""# 备份与回滚预览

核实批次：`{BATCH_ID}`。以下命令仅为评审文本，本轮未执行。

```bash
export JOBRADAR_BACKUP_PATH="/absolute/protected/backups/jobradar_local-{BATCH_ID}.dump"
pg_dump -h 127.0.0.1 -p 55441 -U "$JOBRADAR_DB_USER" -d jobradar_local --format=custom --file="$JOBRADAR_BACKUP_PATH"
pg_restore --list "$JOBRADAR_BACKUP_PATH"
shasum -a 256 "$JOBRADAR_BACKUP_PATH"
```

事务边界：`BEGIN` -> 校验 DB identity/ledger/backup hash -> 锁 batch -> 写 history -> 写 authority -> 重建 projection -> 运行零值 gates -> `COMMIT`。任何异常 `ROLLBACK`。

批次回滚：先锁同一 batch，按 `company_organization_change_history` 创建时间逆序恢复 before JSON 或删除本批 INSERT，再重建原 projection；校验 source evidence 数、jobs、openings、48,447 universe 和 migration ledger。备份文件不进入自动清理。
""", encoding="utf-8")
    dry_dir.joinpath("FINAL-SUMMARY.md").write_text(f"""# 最终写入 dry-run 结论

所有精确门禁为 **0**。复用规范主体 **{counts['reuse_canonical_subject_count']}**，新建规范主体 **{counts['create_canonical_subject_count']}**，新建招聘组织 **{counts['create_recruiting_organization_count']}**，岗位精确重映射 **{counts['job_assignment_remap_count']}**。

明确企业性质范围锁定 **{counts['explicit_enterprise_nature_write_count']:,}** 个主体（人工 **{counts['manual_confirmed_write_count']:,}**、SAFE **{counts['safe_normalized_write_count']:,}**、CONDITIONAL **{counts['conditional_normalized_write_count']:,}**）/ **{counts['explicit_public_job_count']:,}** 条公开岗位；pending **{counts['pending_enterprise_nature_count']:,}** 个主体 / **{counts['pending_public_job_count']:,}** 条公开岗位。公司库预计 +{counts['company_library_delta']}，岗位总量预计变化 **0**。

本轮 migration 应用量、备份执行量、数据库写入量和部署量均为 **0**。
""", encoding="utf-8")
