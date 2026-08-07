#!/usr/bin/env python3
"""Generate read-only pre-write blocker audits for the 2026-08-04 release."""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import os
import re
import sys
import unicodedata
import urllib.parse
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "app"
SCRIPTS_DIR = ROOT / "scripts"
REPORT_DIR = ROOT / ".runtime/reports/release-readiness-and-deployment-20260804"
CONFIRMED_DIR = ROOT / ".runtime/reports/company-manual-verification-confirmed-mapping-20260804"

sys.path.insert(0, str(APP_DIR))
sys.path.insert(0, str(SCRIPTS_DIR))

import generate_release_readiness_gate as report_helpers  # noqa: E402


FIVE_TARGETS = (
    "科华数据",
    "阿里巴巴集团",
    "湖南广播电视台",
    "邮储银行",
    "中国铁建",
)

CONFIRMED_NATURES = frozenset({
    "央企", "地方国企", "其他国有企业", "国有企业", "民营企业", "外商独资",
    "中外合资企业", "其他外资企业", "合资企业", "股份制企业", "事业单位", "其他",
})

DIRECT_CONFIRMED_NATURE_VALUES = CONFIRMED_NATURES - {"股份制企业"}
UNUSABLE_OWNERSHIP_VALUES = frozenset({"", "None", "企业性质", "1人", "3人", "10人", "若干人"})

CATEGORY_NAME_TOKENS = frozenset({
    "央国企", "央企", "中央企业", "国企", "国有企业", "地方国企", "其他国有企业",
    "民企", "民营企业", "私企", "外企", "外资企业", "事业单位", "合资", "合资企业",
    "中外合资企业", "其他外资企业", "股份制企业", "企业性质", "其他",
})

INVALID_NAME_PLACEHOLDERS = frozenset({
    "", "企业未公开", "公司名称待确认", "主体待确认", "未知", "未知公司", "未命名公司",
    "未公开", "待确认", "待补充", "暂无", "无", "n/a", "na", "null", "none",
    "unknown", "unnamed", "company",
})

GAP_ORDER = (
    "SOURCE_COMPANY_NAME_MISSING",
    "SOURCE_NAME_PRESENT_ENTITY_UNRESOLVED",
    "INVALID_PUBLIC_NAME",
    "CATEGORY_LABEL_AS_NAME",
    "RECRUITING_ORG_WITHOUT_PARENT",
    "ENTITY_EXISTS_PROJECTION_MISSING",
    "LINEAGE_MISSING",
    "OTHER",
)

GAP_POLICY = {
    "SOURCE_COMPANY_NAME_MISSING": (False, "进入独立待确认/未标注桶；保留来源空值证据。"),
    "SOURCE_NAME_PRESENT_ENTITY_UNRESOLVED": (False, "保留来源展示名；不得命中明确公司筛选，进入实体待确认队列。"),
    "INVALID_PUBLIC_NAME": (True, "本期阻断公开；修复投影并验证 UUID、URL、内部 ID 不再展示。"),
    "CATEGORY_LABEL_AS_NAME": (True, "本期按人工 lineage 修复污染名称；不得作为公司主体公开。"),
    "RECRUITING_ORG_WITHOUT_PARENT": (True, "使用确认映射建立招聘组织与规范主体关系，不创建顶层公司。"),
    "ENTITY_EXISTS_PROJECTION_MISSING": (True, "修复 canonical employer 投影并增加精确实体 ID 回归测试。"),
    "LINEAGE_MISSING": (True, "补齐 source→fusion→canonical/root lineage；无法补齐者转待确认。"),
    "OTHER": (True, "逐条复核；未解释前不得进入正式写入。"),
}


def text(value) -> str:
    return str(value if value is not None else "").strip()


def normalize_name(value) -> str:
    normalized = unicodedata.normalize("NFKC", text(value)).casefold()
    return re.sub(r"[\s（）()·•\-—_]+", "", normalized)


def normalize_ownership_text(value) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(value or ""))).strip()


def domains_from_urls(value) -> set[str]:
    result = set()
    for raw in re.split(r"[\r\n]+", text(value)):
        try:
            host = (urllib.parse.urlsplit(raw.strip()).hostname or "").casefold()
        except ValueError:
            host = ""
        if host.startswith("www."):
            host = host[4:]
        if host:
            result.add(host)
    return result


def json_dump(path: Path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def query_rows(connection, sql: str, params=()) -> list[dict]:
    return [dict(row) for row in connection.execute(sql, params).fetchall()]


def load_confirmed_rows() -> tuple[list[dict], list[dict]]:
    summary = report_helpers.load_json(CONFIRMED_DIR / "confirmed-mapping-import-summary.json")
    changes = report_helpers.load_json(CONFIRMED_DIR / "proposed-company-entity-changes.json")
    return summary["confirmedMappings"], changes["records"]


def fetch_universes(connection, store):
    fields = """job_id,root_job_id,parent_job_id,company,position,location,batch,
        deadline_status,opening_quality,recommendation_target,hybrid_canonical_job_id"""
    legacy = query_rows(
        connection,
        store._opportunity_cte(hybrid=False) + f" SELECT {fields} FROM opportunities",
    )
    hybrid = query_rows(
        connection,
        store._opportunity_cte(hybrid=True) + f" SELECT {fields} FROM opportunities",
    )
    members = query_rows(
        connection,
        store._opportunity_cte(hybrid=True) + """
        SELECT member.job_id AS member_root_job_id,member.canonical_job_id,
               representative.job_id AS representative_root_job_id
          FROM confirmed_job_members member
          JOIN canonical_job_representatives representative
            ON representative.canonical_job_id=member.canonical_job_id
        """,
    )
    legacy_by_id = {row["job_id"]: row for row in legacy}
    hybrid_by_id = {row["job_id"]: row for row in hybrid}
    if len(legacy_by_id) != len(legacy) or len(hybrid_by_id) != len(hybrid):
        raise RuntimeError("public opportunity query returned duplicate job_id values")
    if len(legacy) != 57096 or len(hybrid) != 48447:
        raise RuntimeError(
            f"public universe drift: legacy={len(legacy)}, hybrid={len(hybrid)}"
        )
    return legacy, hybrid, legacy_by_id, hybrid_by_id, members


def universe_reconciliation(legacy, hybrid, legacy_by_id, hybrid_by_id, members):
    legacy_ids = set(legacy_by_id)
    hybrid_ids = set(hybrid_by_id)
    only_legacy_ids = sorted(legacy_ids - hybrid_ids)
    only_hybrid_ids = sorted(hybrid_ids - legacy_ids)
    member_map = collections.defaultdict(list)
    for row in members:
        member_map[row["member_root_job_id"]].append(row)

    fields = [
        "job_id", "root_job_id", "parent_job_id", "target_kind", "company", "position",
        "location", "batch", "deadline_status", "opening_quality", "recommendation_target",
        "fusion_canonical_job_ids", "representative_root_job_ids", "difference_reason",
    ]

    def output_row(row, reason):
        mappings = member_map.get(row["root_job_id"], [])
        return {
            "job_id": row["job_id"],
            "root_job_id": row["root_job_id"],
            "parent_job_id": row.get("parent_job_id") or "",
            "target_kind": "opening" if row.get("parent_job_id") else "root_job",
            "company": row.get("company") or "",
            "position": row.get("position") or "",
            "location": row.get("location") or "",
            "batch": row.get("batch") or "",
            "deadline_status": row.get("deadline_status") or "UNKNOWN",
            "opening_quality": row.get("opening_quality") or "",
            "recommendation_target": row.get("recommendation_target") or "",
            "fusion_canonical_job_ids": "|".join(sorted({
                text(item.get("canonical_job_id")) for item in mappings
                if text(item.get("canonical_job_id"))
            })),
            "representative_root_job_ids": "|".join(sorted({
                text(item.get("representative_root_job_id")) for item in mappings
                if text(item.get("representative_root_job_id"))
            })),
            "difference_reason": reason,
        }

    only_legacy = [
        output_row(legacy_by_id[job_id], "CONFIRMED_FUSION_DUPLICATE_NOT_REPRESENTATIVE")
        for job_id in only_legacy_ids
    ]
    only_hybrid = [
        output_row(hybrid_by_id[job_id], "HYBRID_ONLY_UNEXPECTED")
        for job_id in only_hybrid_ids
    ]

    def counter(rows, field, fallback=""):
        return dict(sorted(collections.Counter(
            text(row.get(field)) or fallback for row in rows
        ).items()))

    summary = {
        "schemaVersion": "jobradar.public-job-universe-reconciliation/v1",
        "generatedAt": dt.datetime.now(dt.timezone.utc).isoformat(),
        "databaseModifiedCount": 0,
        "migrationExecuted": False,
        "counts": {
            "legacyPreFusionVisibleTargets": len(legacy),
            "hybridApiVisibleTargets": len(hybrid),
            "intersection": len(legacy_ids & hybrid_ids),
            "onlyLegacy57096": len(only_legacy),
            "onlyHybrid48447": len(only_hybrid),
            "difference": len(legacy) - len(hybrid),
        },
        "legacyOnlyBreakdown": {
            "targetKind": counter(only_legacy, "target_kind"),
            "deadlineStatus": counter(only_legacy, "deadline_status", "UNKNOWN"),
            "openingQuality": counter(only_legacy, "opening_quality", "UNKNOWN"),
            "recommendationTarget": counter(only_legacy, "recommendation_target", "UNKNOWN"),
            "distinctRootJobs": len({row["root_job_id"] for row in only_legacy}),
            "distinctFusionCanonicals": len({
                value for row in only_legacy
                for value in row["fusion_canonical_job_ids"].split("|") if value
            }),
            "activeTargets": sum(
                row["deadline_status"] not in {"EXPIRED", "OFFICIAL_CLOSED"}
                for row in only_legacy
            ),
            "historicalTargets": sum(
                row["deadline_status"] in {"EXPIRED", "OFFICIAL_CLOSED"}
                for row in only_legacy
            ),
        },
        "conclusion": {
            "currentFormalJobsApiUniverse": "hybridApiVisibleTargets",
            "filterCoverageDenominator": len(hybrid),
            "recentPublicScopeRegression": False,
            "reason": "57,096 is the legacy base opportunity set before confirmed fusion duplicate reduction; 48,447 is the current Hybrid API projection after the confirmed Jiangxi Copper duplicate rejection.",
        },
    }
    if len(only_legacy) != 8649 or only_hybrid:
        raise RuntimeError("unexpected universe set difference")
    return only_hybrid, only_legacy, fields, summary


def write_universe_reports(only_hybrid, only_legacy, fields, summary):
    report_helpers.write_csv(
        REPORT_DIR / "04-public-job-universe-only-48447.csv", only_hybrid, fields
    )
    report_helpers.write_csv(
        REPORT_DIR / "04-public-job-universe-only-57096.csv", only_legacy, fields
    )
    json_dump(REPORT_DIR / "04-public-job-universe-difference-summary.json", summary)
    breakdown = summary["legacyOnlyBreakdown"]
    content = f"""# Public job universe reconciliation

## Result

- Legacy pre-fusion opportunity targets: **{summary['counts']['legacyPreFusionVisibleTargets']:,}**
- Current Hybrid `/api/v2/jobs` targets: **{summary['counts']['hybridApiVisibleTargets']:,}**
- Legacy-only targets: **{summary['counts']['onlyLegacy57096']:,}**
- Hybrid-only targets: **{summary['counts']['onlyHybrid48447']:,}**
- Difference: **{summary['counts']['difference']:,}**
- Database modified count: **0**

The 8,648 rows are not a recent visibility expansion or loss. They are confirmed
fusion members removed because another root job is the representative of the same
`fusion_canonical_jobs.canonical_job_id`. The 57,096 set was already visible as the
pre-dedup `base_opportunities` intermediate in the 2026-08-02 query plans.

## 57,096 definition

- Tables: `jobs`, `job_openings`, `company_migration_job_baselines`, `company_source_migrations`.
- CTE: `store._opportunity_cte(hybrid=False)`.
- Count key: public target `job_id`; direct records use root job IDs and accepted child
  openings use opening IDs. It is not a source-record count and not a canonical-job count.
- Includes direct atomic jobs, accepted structured/verified openings, and explicit
  multi-position pending-split rows.
- Excludes replaced parents, migration-hidden rows, unpublished/non-position records.
- Includes active, UNKNOWN, EXPIRED and OFFICIAL_CLOSED targets; status affects display
  labeling and sorting, not default membership.
- Includes qualification-unknown and information-incomplete rows.

## 48,447 definition

- Starts from the same 57,096 `base_opportunities`.
- Adds `fusion_canonical_jobs`, `fusion_source_job_record`, `raw_job_source_record` and
  `job_source_records`.
- Only `EXACT_MATCH` and `HIGH_CONFIDENCE` fusion memberships participate.
- Ambiguous production jobs belonging to multiple canonical jobs stay out of automatic
  dedup selection.
- One representative root is retained per confirmed fusion canonical job; non-representative
  roots and their opening targets are excluded.
- This is the current formal `/api/v2/jobs` universe because `ENABLE_HYBRID_JOB_READ=1`
  and `hybrid_jobs.enabled_for()` applies the Hybrid path to authenticated roles.

## Difference breakdown

- Distinct removed roots: **{breakdown['distinctRootJobs']:,}**
- Distinct fusion canonicals: **{breakdown['distinctFusionCanonicals']:,}**
- Active/unknown removed targets: **{breakdown['activeTargets']:,}**
- Expired/officially closed removed targets: **{breakdown['historicalTargets']:,}**
- Target kinds: `{json.dumps(breakdown['targetKind'], ensure_ascii=False)}`
- Deadline statuses: `{json.dumps(breakdown['deadlineStatus'], ensure_ascii=False)}`
- Opening quality: `{json.dumps(breakdown['openingQuality'], ensure_ascii=False)}`

## Release decision

The filter-coverage denominator must be **48,447**, matching the current formal Hybrid
API. The earlier 57,096 coverage report is diagnostic only and cannot support release
readiness conclusions. No recent public-scope regression was found: historical API,
The 48,448 predecessor remains historical evidence; the 2026-08-05 confirmed Jiangxi
Copper duplicate rejection removed one Pending-bucket opening. Historical query plans
also record the 57,096 pre-Hybrid intermediate.

Historical evidence:

- `reports/p0-public-quality-audit-checkpoint.json` records `jobs=48,448` and
  `publicJobs=48,448`.
- `.runtime/reports/jobs-page2-explain-hash-antijoin-20260802.json` records both
  `base_opportunities=57,096` and the Hybrid post-dedup result `48,448` in the same
  read path.
"""
    (REPORT_DIR / "04-public-job-universe-reconciliation.md").write_text(
        content, encoding="utf-8"
    )


def build_catalog_maps(connection, hybrid_rows):
    entities = query_rows(connection, "SELECT * FROM employer_entities ORDER BY employer_id")
    aliases = query_rows(connection, "SELECT * FROM employer_aliases ORDER BY employer_id,alias_name")
    jobs = query_rows(
        connection,
        "SELECT job_id,company,company_nature,enterprise_nature FROM jobs ORDER BY job_id",
    )
    fusion = query_rows(
        connection,
        """SELECT canonical_job_id,production_job_id,canonical_employer_id,job_family
             FROM fusion_canonical_jobs ORDER BY canonical_job_id""",
    )
    source_lineage = query_rows(
        connection,
        """SELECT fc.production_job_id AS root_job_id,fc.canonical_job_id,
                  fc.canonical_employer_id,fsr.raw_record_id,raw.source_id,
                  raw.raw_company_name,raw.raw_company_alias
             FROM fusion_canonical_jobs fc
        LEFT JOIN fusion_source_job_record fsr ON fsr.canonical_job_id=fc.canonical_job_id
        LEFT JOIN raw_job_source_record raw ON raw.raw_record_id=fsr.raw_record_id
            WHERE TRIM(COALESCE(fc.production_job_id,''))<>''""",
    )
    direct_lineage = query_rows(
        connection,
        """SELECT jsr.job_id AS root_job_id,NULL::text AS canonical_job_id,
                  NULL::text AS canonical_employer_id,raw.raw_record_id,
                  jsr.source_id,COALESCE(raw.raw_company_name,jsr.company) AS raw_company_name,
                  raw.raw_company_alias
             FROM job_source_records jsr
        LEFT JOIN raw_job_source_record raw
               ON raw.source_id=jsr.source_id
              AND COALESCE(raw.batch_id,'')=COALESCE(jsr.import_batch_id,'')
              AND raw.row_number=jsr.source_row_number""",
    )
    source_assets = query_rows(connection, "SELECT * FROM company_source_assets")
    source_registry = query_rows(connection, "SELECT * FROM company_source_registry")
    source_evidence = query_rows(connection, "SELECT * FROM company_source_evidence")
    field_evidence = query_rows(connection, "SELECT * FROM company_field_evidence")

    aliases_by_entity = collections.defaultdict(list)
    entity_ids_by_exact_name = collections.defaultdict(set)
    entity_ids_by_normalized_name = collections.defaultdict(set)
    entity_by_id = {row["employer_id"]: row for row in entities}
    for entity in entities:
        name = text(entity.get("canonical_name"))
        if name:
            entity_ids_by_exact_name[name].add(entity["employer_id"])
            entity_ids_by_normalized_name[normalize_name(name)].add(entity["employer_id"])
    for alias in aliases:
        name = text(alias.get("alias_name"))
        aliases_by_entity[alias["employer_id"]].append(alias)
        if name:
            entity_ids_by_exact_name[name].add(alias["employer_id"])
            entity_ids_by_normalized_name[normalize_name(name)].add(alias["employer_id"])

    fusion_by_root = collections.defaultdict(list)
    employer_ids_by_root = collections.defaultdict(set)
    for row in fusion:
        root = text(row.get("production_job_id"))
        if not root:
            continue
        fusion_by_root[root].append(row)
        employer_id = text(row.get("canonical_employer_id"))
        if employer_id:
            employer_ids_by_root[root].add(employer_id)

    lineage_by_root = collections.defaultdict(list)
    for row in source_lineage + direct_lineage:
        root = text(row.get("root_job_id"))
        if root:
            lineage_by_root[root].append(row)

    jobs_by_company = collections.Counter(text(row.get("company")) for row in jobs)
    public_jobs_by_company = collections.Counter(text(row.get("company")) for row in hybrid_rows)
    public_jobs_by_entity = collections.Counter()
    for row in hybrid_rows:
        entity_ids = employer_ids_by_root.get(row["root_job_id"], set())
        if len(entity_ids) == 1:
            public_jobs_by_entity[next(iter(entity_ids))] += 1

    source_records_by_entity = collections.defaultdict(set)
    source_ids_by_entity = collections.defaultdict(set)
    for row in source_lineage:
        employer_id = text(row.get("canonical_employer_id"))
        raw_id = text(row.get("raw_record_id"))
        if employer_id and raw_id:
            source_records_by_entity[employer_id].add(raw_id)
        if employer_id and text(row.get("source_id")):
            source_ids_by_entity[employer_id].add(text(row.get("source_id")))

    domains_by_entity = collections.defaultdict(set)
    source_names_by_entity = collections.defaultdict(set)
    source_urls_by_entity = collections.defaultdict(set)
    for row in source_assets:
        employer_id = text(row.get("company_id"))
        if employer_id:
            source_names_by_entity[employer_id].add(text(row.get("company_name")))
            domains_by_entity[employer_id].add(text(row.get("best_evidence_domain")).casefold())
            source_urls_by_entity[employer_id].add(text(row.get("best_evidence_url")))
    for row in source_registry:
        employer_id = text(row.get("company_id"))
        if employer_id:
            source_names_by_entity[employer_id].add(text(row.get("company_name")))
            domains_by_entity[employer_id].add(text(row.get("company_domain")).casefold())
            source_urls_by_entity[employer_id].add(text(row.get("careers_url")))
    for row in source_evidence:
        employer_id = text(row.get("company_id"))
        if employer_id:
            source_names_by_entity[employer_id].add(text(row.get("company_name")))
            domains_by_entity[employer_id].add(text(row.get("evidence_domain")).casefold())
            source_urls_by_entity[employer_id].add(text(row.get("evidence_url")))
    for entity in entities:
        if text(entity.get("official_domain")):
            domains_by_entity[entity["employer_id"]].add(text(entity["official_domain"]).casefold())
    for values in (domains_by_entity, source_names_by_entity, source_urls_by_entity):
        for key in list(values):
            values[key].discard("")

    evidence_fields_by_entity = collections.defaultdict(set)
    for row in field_evidence:
        evidence_fields_by_entity[text(row.get("company_key"))].add(text(row.get("field_name")))

    return {
        "entities": entities,
        "entity_by_id": entity_by_id,
        "aliases_by_entity": aliases_by_entity,
        "entity_ids_by_exact_name": entity_ids_by_exact_name,
        "entity_ids_by_normalized_name": entity_ids_by_normalized_name,
        "jobs": jobs,
        "jobs_by_company": jobs_by_company,
        "public_jobs_by_company": public_jobs_by_company,
        "public_jobs_by_entity": public_jobs_by_entity,
        "fusion_by_root": fusion_by_root,
        "employer_ids_by_root": employer_ids_by_root,
        "lineage_by_root": lineage_by_root,
        "source_records_by_entity": source_records_by_entity,
        "source_ids_by_entity": source_ids_by_entity,
        "domains_by_entity": domains_by_entity,
        "source_names_by_entity": source_names_by_entity,
        "source_urls_by_entity": source_urls_by_entity,
        "evidence_fields_by_entity": evidence_fields_by_entity,
    }


def five_entity_audit(confirmed_rows, change_rows, maps):
    confirmed_by_target = {
        row["canonical_company_name"]: row for row in confirmed_rows
        if row.get("canonical_company_name") in FIVE_TARGETS
    }
    changes_by_target = {
        row["canonical_company_name"]: row for row in change_rows
        if row.get("canonical_company_name") in FIVE_TARGETS
    }
    legal_overrides = {
        "中国铁建": ["中国铁道建筑集团有限公司"],
    }
    results = []
    flat_rows = []
    for target in FIVE_TARGETS:
        confirmed = confirmed_by_target[target]
        change = changes_by_target[target]
        legal_names = {text(change.get("group_or_legal_entity"))}
        legal_names.update(legal_overrides.get(target, []))
        legal_names.discard("")
        brand_names = {
            text(change.get("original_name")),
            text(change.get("recruiting_organization")),
        }
        brand_names.discard("")
        exact_subject_names = {target, *legal_names}
        all_names = exact_subject_names | brand_names
        target_domains = domains_from_urls(confirmed.get("confirmation_source_url"))
        candidate_ids = set()
        for name in all_names:
            candidate_ids.update(maps["entity_ids_by_exact_name"].get(name, set()))
        for name in exact_subject_names:
            candidate_ids.update(
                maps["entity_ids_by_normalized_name"].get(normalize_name(name), set())
            )
        for entity in maps["entities"]:
            entity_id = entity["employer_id"]
            if target_domains & maps["domains_by_entity"].get(entity_id, set()):
                candidate_ids.add(entity_id)
            if exact_subject_names & maps["source_names_by_entity"].get(entity_id, set()):
                candidate_ids.add(entity_id)

        candidates = []
        plausible_reuse_ids = []
        for entity_id in sorted(candidate_ids):
            entity = maps["entity_by_id"][entity_id]
            aliases = sorted({
                text(row.get("alias_name")) for row in maps["aliases_by_entity"].get(entity_id, [])
                if text(row.get("alias_name"))
            })
            names = {text(entity.get("canonical_name")), *aliases}
            flags = {
                "canonical_name_exact": text(entity.get("canonical_name")) == target,
                "legal_entity_name_exact": bool(names & legal_names),
                "employer_alias_exact": bool(set(aliases) & exact_subject_names),
                "brand_name_exact": bool(names & brand_names),
                "official_domain_exact": bool(
                    target_domains & maps["domains_by_entity"].get(entity_id, set())
                ),
                "source_evidence_explicit_same_subject": bool(
                    exact_subject_names & maps["source_names_by_entity"].get(entity_id, set())
                ),
                "existing_group_or_parent_relation": bool(text(entity.get("parent_employer_id"))),
                "normalized_name_exact": bool({
                    normalize_name(value) for value in names if value
                } & {normalize_name(value) for value in exact_subject_names}),
            }
            strong = any(flags[key] for key in (
                "canonical_name_exact", "legal_entity_name_exact", "employer_alias_exact",
                "official_domain_exact", "source_evidence_explicit_same_subject",
                "normalized_name_exact",
            ))
            if strong:
                plausible_reuse_ids.append(entity_id)
            parent_id = text(entity.get("parent_employer_id"))
            parent = maps["entity_by_id"].get(parent_id, {})
            conflict = []
            if flags["brand_name_exact"] and not strong:
                conflict.append("BRAND_OR_RECRUITING_ORG_ONLY_NOT_CANONICAL_SUBJECT")
            if text(entity.get("canonical_name")) != target and not flags["legal_entity_name_exact"]:
                conflict.append("CANONICAL_NAME_DIFFERS_FROM_CONFIRMED_TARGET")
            candidate = {
                "entity_id": entity_id,
                "canonical_name": text(entity.get("canonical_name")),
                "alias_names": aliases,
                "official_domain": text(entity.get("official_domain")),
                "source_domains": sorted(maps["domains_by_entity"].get(entity_id, set())),
                "stored_job_count": int(maps["jobs_by_company"].get(text(entity.get("canonical_name")), 0)),
                "public_job_count": int(
                    maps["public_jobs_by_entity"].get(entity_id, 0)
                    or maps["public_jobs_by_company"].get(text(entity.get("canonical_name")), 0)
                ),
                "source_record_count": len(maps["source_records_by_entity"].get(entity_id, set())),
                "parent_employer_id": parent_id,
                "parent_canonical_name": text(parent.get("canonical_name")),
                "match_evidence": [key for key, value in flags.items() if value],
                "conflict_evidence": conflict,
            }
            candidates.append(candidate)

        if len(plausible_reuse_ids) > 1:
            status = "BLOCKED"
            reason = "MULTIPLE_EXACT_OR_SOURCE_BACKED_REUSE_CANDIDATES"
        elif len(plausible_reuse_ids) == 1:
            candidate = next(item for item in candidates if item["entity_id"] == plausible_reuse_ids[0])
            if "canonical_name_exact" in candidate["match_evidence"]:
                status = "REUSE_EXISTING_ENTITY_CONFIRMED"
                reason = "UNIQUE_EXACT_CANONICAL_NAME"
            else:
                status = "REUSE_EXISTING_ENTITY_CANDIDATE"
                reason = "UNIQUE_EXACT_NON_CANONICAL_EVIDENCE_REQUIRES_CONFIRMATION"
        else:
            status = "CREATE_NEW_CANONICAL_EMPLOYER_ENTITY"
            reason = "NO_EXISTING_ENTITY_MATCHES_CONFIRMED_SUBJECT_BY_EXACT_EVIDENCE"
        result = {
            "target_canonical_name": target,
            "original_name": change.get("original_name", ""),
            "confirmed_legal_entity_names": sorted(legal_names),
            "confirmed_brand_or_recruiting_names": sorted(brand_names),
            "confirmation_source_urls": confirmed.get("confirmation_source_url", ""),
            "confirmation_source_domains": sorted(target_domains),
            "recommended_status": status,
            "status_reason": reason,
            "candidate_count": len(candidates),
            "plausible_reuse_candidate_count": len(plausible_reuse_ids),
            "candidates": candidates,
            "database_write_executed": False,
        }
        results.append(result)
        if not candidates:
            flat_rows.append({
                **{key: value for key, value in result.items() if key != "candidates"},
                "entity_id": "", "candidate_canonical_name": "", "alias_names": "",
                "official_domain": "", "source_domains": "", "stored_job_count": 0,
                "public_job_count": 0, "source_record_count": 0, "parent_employer_id": "",
                "parent_canonical_name": "", "match_evidence": "", "conflict_evidence": "",
            })
        for candidate in candidates:
            flat_rows.append({
                **{key: value for key, value in result.items() if key != "candidates"},
                "entity_id": candidate["entity_id"],
                "candidate_canonical_name": candidate["canonical_name"],
                "alias_names": "|".join(candidate["alias_names"]),
                "official_domain": candidate["official_domain"],
                "source_domains": "|".join(candidate["source_domains"]),
                "stored_job_count": candidate["stored_job_count"],
                "public_job_count": candidate["public_job_count"],
                "source_record_count": candidate["source_record_count"],
                "parent_employer_id": candidate["parent_employer_id"],
                "parent_canonical_name": candidate["parent_canonical_name"],
                "match_evidence": "|".join(candidate["match_evidence"]),
                "conflict_evidence": "|".join(candidate["conflict_evidence"]),
            })
    return results, flat_rows


def write_five_entity_reports(results, flat_rows):
    payload = {
        "schemaVersion": "jobradar.five-entity-reuse-audit/v1",
        "generatedAt": dt.datetime.now(dt.timezone.utc).isoformat(),
        "mode": "READ_ONLY",
        "databaseModifiedCount": 0,
        "summary": dict(collections.Counter(row["recommended_status"] for row in results)),
        "records": results,
    }
    json_dump(REPORT_DIR / "05-five-entity-reuse-audit.json", payload)
    fields = list(flat_rows[0])
    report_helpers.write_csv(REPORT_DIR / "05-five-entity-reuse-audit.csv", flat_rows, fields)
    summary_rows = [{
        "target": row["target_canonical_name"],
        "status": row["recommended_status"],
        "candidate_count": row["candidate_count"],
        "plausible_reuse_count": row["plausible_reuse_candidate_count"],
        "reason": row["status_reason"],
    } for row in results]
    page = report_helpers.html_page(
        "Five canonical employer entity exact-reuse audit",
        "只使用规范名、法律全称、alias、品牌、域名、source evidence、现有关系和规范化名称完全一致；未使用模糊相似度。数据库写入量 0。",
        [
            ("结论", report_helpers.html_table(summary_rows, list(summary_rows[0]))),
            ("候选证据", report_helpers.html_table(flat_rows, fields)),
        ],
    )
    (REPORT_DIR / "05-five-entity-reuse-audit.html").write_text(page, encoding="utf-8")


def ownership_semantic_rows(confirmed_rows, maps, hybrid_rows):
    entities_by_value = collections.defaultdict(list)
    for entity in maps["entities"]:
        entities_by_value[str(entity.get("ownership_type") or "")].append(entity)

    related_values_by_entity = collections.defaultdict(set)
    jobs_by_id = {row["job_id"]: row for row in maps["jobs"]}
    for root, employer_ids in maps["employer_ids_by_root"].items():
        job = jobs_by_id.get(root, {})
        related = {
            text(job.get("company_nature")), text(job.get("enterprise_nature")),
        } - {"", "UNKNOWN"}
        for employer_id in employer_ids:
            related_values_by_entity[employer_id].update(related)

    confirmed_values_by_entity = collections.defaultdict(set)
    for row in confirmed_rows:
        target = text(row.get("canonical_company_name"))
        entity_ids = maps["entity_ids_by_exact_name"].get(target, set())
        if len(entity_ids) == 1:
            confirmed_values_by_entity[next(iter(entity_ids))].add(text(row.get("enterprise_nature")))

    public_count_by_value = collections.Counter()
    for opportunity in hybrid_rows:
        entity_ids = maps["employer_ids_by_root"].get(opportunity["root_job_id"], set())
        if len(entity_ids) == 1:
            entity = maps["entity_by_id"].get(next(iter(entity_ids)))
            if entity:
                public_count_by_value[str(entity.get("ownership_type") or "")] += 1

    rows = []
    for raw_value in sorted(entities_by_value, key=lambda value: (-len(entities_by_value[value]), value)):
        entities = entities_by_value[raw_value]
        entity_ids = {entity["employer_id"] for entity in entities}
        source_records = set().union(*(
            maps["source_records_by_entity"].get(entity_id, set()) for entity_id in entity_ids
        )) if entity_ids else set()
        source_ids = set().union(*(
            maps["source_ids_by_entity"].get(entity_id, set()) for entity_id in entity_ids
        )) if entity_ids else set()
        source_fields = {"employer_entities.ownership_type"}
        related_values = set()
        confirmed_values = set()
        for entity_id in entity_ids:
            source_fields.update(maps["evidence_fields_by_entity"].get(entity_id, set()))
            related_values.update(related_values_by_entity.get(entity_id, set()))
            confirmed_values.update(confirmed_values_by_entity.get(entity_id, set()))
        normalized = normalize_ownership_text(raw_value)
        notes = []
        if raw_value in UNUSABLE_OWNERSHIP_VALUES or not normalized:
            notes.append("EMPTY_PLACEHOLDER_OR_NON_OWNERSHIP_VALUE")
        if re.search(r"(?:\d+|若干)人$", normalized):
            notes.append("HEADCOUNT_VALUE_IN_OWNERSHIP_FIELD")
        if "上市" in normalized:
            notes.append("LISTING_STATUS_NOT_OWNERSHIP")
        if "股份制" in normalized or normalized.startswith("股份/"):
            notes.append("SHAREHOLDING_FORM_NOT_SUFFICIENT_FOR_OWNERSHIP")
        if "/" in normalized or "、" in normalized:
            notes.append("COMPOSITE_VALUE_NEEDS_SEMANTIC_REVIEW")
        if len(related_values) > 1:
            notes.append("MULTIPLE_RELATED_JOB_NATURE_VALUES")
        if len(confirmed_values) > 1:
            notes.append("CONFLICTING_MANUAL_CONFIRMED_VALUES")
        if raw_value in UNUSABLE_OWNERSHIP_VALUES or not normalized:
            recommended = "UNUSABLE_SOURCE_VALUE"
        elif raw_value in DIRECT_CONFIRMED_NATURE_VALUES:
            recommended = "DIRECT_VALUE_ALREADY_CONFIRMED"
        else:
            recommended = "NEEDS_GPT_SEMANTIC_REVIEW"
        related_labels = sorted(related_values)
        if confirmed_values:
            related_labels.extend(f"manual_confirmed:{value}" for value in sorted(confirmed_values))
        rows.append({
            "raw_ownership_type": raw_value,
            "normalized_text": normalized,
            "company_count": len(entities),
            "public_job_count": int(public_count_by_value.get(raw_value, 0)),
            "source_record_count": len(source_records),
            "sample_company_names": "|".join(text(entity.get("canonical_name")) for entity in entities[:8]),
            "sample_employer_entity_ids": "|".join(entity["employer_id"] for entity in entities[:8]),
            "source_ids": "|".join(sorted(source_ids)[:20]),
            "source_field_names": "|".join(sorted(value for value in source_fields if value)),
            "existing_related_values": "|".join(related_labels[:30]),
            "conflict_notes": "|".join(notes),
            "recommended_status": recommended,
            "gpt_confirmed_enterprise_nature": "",
            "gpt_review_note": "",
        })
    nonempty_value_count = sum(bool(row["raw_ownership_type"]) for row in rows)
    empty_bucket_count = sum(not row["raw_ownership_type"] for row in rows)
    if nonempty_value_count != 40 or empty_bucket_count != 1:
        raise RuntimeError(
            "expected 40 non-empty ownership_type values and one empty bucket, "
            f"found non-empty={nonempty_value_count}, empty={empty_bucket_count}"
        )
    return rows


def write_ownership_reports(rows):
    fields = list(rows[0])
    report_helpers.write_csv(REPORT_DIR / "06-ownership-type-semantic-review.csv", rows, fields)
    page = report_helpers.html_page(
        "Ownership type semantic review package",
        "40 个非空历史值和 1 个空值桶仅做原始统计和状态分流；未自动映射到 12 类企业性质。请交给 GPT 聊天页面填写 gpt_confirmed_enterprise_nature。数据库写入量 0。",
        [("40 个非空历史值及空值桶", report_helpers.html_table(rows, fields))],
    )
    (REPORT_DIR / "06-ownership-type-semantic-review.html").write_text(page, encoding="utf-8")
    listing = [row["raw_ownership_type"] for row in rows if "LISTING_STATUS" in row["conflict_notes"]]
    shareholding = [row["raw_ownership_type"] for row in rows if "SHAREHOLDING_FORM" in row["conflict_notes"]]
    unusable = [row["raw_ownership_type"] for row in rows if row["recommended_status"] == "UNUSABLE_SOURCE_VALUE"]
    direct = [row["raw_ownership_type"] for row in rows if row["recommended_status"] == "DIRECT_VALUE_ALREADY_CONFIRMED"]
    category_words = [
        row["raw_ownership_type"] for row in rows
        if row["raw_ownership_type"] in CATEGORY_NAME_TOKENS
    ]
    conflicts = [row for row in rows if "MULTIPLE_RELATED" in row["conflict_notes"] or "CONFLICTING_MANUAL" in row["conflict_notes"]]
    summary = f"""# Ownership type semantic review summary

- Historical non-empty distinct values: **{sum(bool(row['raw_ownership_type']) for row in rows)}**
- Empty-value bucket: **{sum(not row['raw_ownership_type'] for row in rows)}**
- Exported review rows: **{len(rows)}**
- Companies: **{sum(int(row['company_count']) for row in rows):,}**
- `NEEDS_GPT_SEMANTIC_REVIEW`: **{sum(row['recommended_status']=='NEEDS_GPT_SEMANTIC_REVIEW' for row in rows)}**
- `DIRECT_VALUE_ALREADY_CONFIRMED`: **{sum(row['recommended_status']=='DIRECT_VALUE_ALREADY_CONFIRMED' for row in rows)}**
- `UNUSABLE_SOURCE_VALUE`: **{sum(row['recommended_status']=='UNUSABLE_SOURCE_VALUE' for row in rows)}**
- Database modified count: **0**

## Obvious listing-status values

{json.dumps(listing, ensure_ascii=False)}

## Shareholding-form values that do not determine ownership

{json.dumps(shareholding, ensure_ascii=False)}

## Direct values already identical to the confirmed vocabulary

{json.dumps(direct, ensure_ascii=False)}

`股份制企业` is intentionally excluded from direct confirmation because a shareholding
form does not establish controller/ownership semantics by itself.

## Empty, placeholder and wrong-field values

{json.dumps(unusable, ensure_ascii=False)}

## Enterprise-nature category words present as historical raw values

{json.dumps(category_words, ensure_ascii=False)}

## Values with conflicting related samples

{json.dumps([{'value': row['raw_ownership_type'], 'related': row['existing_related_values'], 'notes': row['conflict_notes']} for row in conflicts], ensure_ascii=False, indent=2)}

## Required next action

Send `06-ownership-type-semantic-review.xlsx` to the GPT chat page. GPT should fill
the confirmed 12-class mapping and review note without deleting any raw value, samples,
source IDs or conflict evidence. Until that confirmed workbook returns, no full-catalog
enterprise-nature write is allowed.
"""
    (REPORT_DIR / "06-ownership-type-summary.md").write_text(summary, encoding="utf-8")


def invalid_public_name(value) -> bool:
    name = text(value)
    lowered = name.casefold()
    if lowered in INVALID_NAME_PLACEHOLDERS:
        return True
    if lowered.startswith(("http://", "https://", "www.")) or "@" in name or name.startswith("$"):
        return True
    if re.fullmatch(r"[0-9a-f]{8}-[0-9a-f-]{27}", lowered):
        return True
    if re.match(r"^(?:co_|emp_|company_|entity_|sha1:|sha256:|md5:)", lowered):
        return True
    return False


def category_label_name(value) -> bool:
    name = text(value)
    if name in CATEGORY_NAME_TOKENS:
        return True
    return bool(re.match(
        r"^(?:央国企|央企|国企|国有企业|民企|民营企业|外企|外资企业|事业单位|企业性质)[（(]",
        name,
    ))


def canonical_gap_report(legacy_rows, hybrid_rows, confirmed_rows, maps):
    confirmed_recruiting_orgs = {
        text(row.get("recruiting_organization")) for row in confirmed_rows
        if text(row.get("recruiting_organization"))
    } | {"21世纪数字传媒", "21世纪经济报道"}
    hybrid_job_ids = {row["job_id"] for row in hybrid_rows}
    legacy_gap_records = []
    for row in legacy_rows:
        root = row["root_job_id"]
        if maps["employer_ids_by_root"].get(root):
            continue
        company = text(row.get("company"))
        lineage = maps["lineage_by_root"].get(root, [])
        source_names = sorted({
            text(item.get("raw_company_name")) for item in lineage
            if text(item.get("raw_company_name"))
        })
        source_record_ids = sorted({
            text(item.get("raw_record_id")) for item in lineage
            if text(item.get("raw_record_id"))
        })
        fusion_ids = sorted({
            text(item.get("canonical_job_id")) for item in maps["fusion_by_root"].get(root, [])
            if text(item.get("canonical_job_id"))
        })
        exact_entities = sorted(maps["entity_ids_by_exact_name"].get(company, set()))
        normalized_entities = sorted(maps["entity_ids_by_normalized_name"].get(normalize_name(company), set())) if company else []
        if not lineage:
            category = "LINEAGE_MISSING"
        elif not source_names:
            category = "SOURCE_COMPANY_NAME_MISSING"
        elif invalid_public_name(company):
            category = "INVALID_PUBLIC_NAME"
        elif category_label_name(company):
            category = "CATEGORY_LABEL_AS_NAME"
        elif company in confirmed_recruiting_orgs:
            category = "RECRUITING_ORG_WITHOUT_PARENT"
        elif not source_record_ids:
            category = "LINEAGE_MISSING"
        elif exact_entities or normalized_entities:
            category = "ENTITY_EXISTS_PROJECTION_MISSING"
        elif company:
            category = "SOURCE_NAME_PRESENT_ENTITY_UNRESOLVED"
        else:
            category = "OTHER"
        legacy_gap_records.append({
            "job_id": row["job_id"],
            "root_job_id": root,
            "parent_job_id": row.get("parent_job_id") or "",
            "company": company,
            "position": text(row.get("position")),
            "category": category,
            "source_company_names": source_names,
            "source_record_ids": source_record_ids,
            "fusion_canonical_job_ids": fusion_ids,
            "exact_or_normalized_entity_ids": sorted(set(exact_entities + normalized_entities)),
            "in_current_hybrid_api": row["job_id"] in hybrid_job_ids,
        })
    if len(legacy_gap_records) != 14939:
        raise RuntimeError(
            f"expected 14,939 legacy canonical-employer gaps, found {len(legacy_gap_records)}"
        )

    category_records = collections.defaultdict(list)
    for row in legacy_gap_records:
        category_records[row["category"]].append(row)
    summary_rows = []
    for category in GAP_ORDER:
        records = category_records.get(category, [])
        source_ids = {
            value for row in records for value in row["source_record_ids"] if value
        }
        canonical_ids = {
            value for row in records for value in row["fusion_canonical_job_ids"] if value
        }
        roots = {row["root_job_id"] for row in records}
        blocks, action = GAP_POLICY[category]
        samples = [{
            "job_id": row["job_id"],
            "root_job_id": row["root_job_id"],
            "company": row["company"],
            "position": row["position"],
            "source_company_names": row["source_company_names"][:5],
            "entity_ids": row["exact_or_normalized_entity_ids"][:5],
        } for row in records[:10]]
        summary_rows.append({
            "category": category,
            "job_count": len(records),
            "hybrid_api_job_count": sum(row["in_current_hybrid_api"] for row in records),
            "source_record_count": len(source_ids),
            "canonical_job_count": len(canonical_ids),
            "root_job_count": len(roots),
            "samples": samples,
            "blocks_current_release": blocks,
            "recommended_action": action,
        })
    payload = {
        "schemaVersion": "jobradar.canonical-employer-coverage-gaps/v1",
        "generatedAt": dt.datetime.now(dt.timezone.utc).isoformat(),
        "mode": "READ_ONLY",
        "databaseModifiedCount": 0,
        "denominatorWarning": "14,939 gaps are from the legacy 57,096 diagnostic denominator; hybrid_api_job_count identifies the current 48,447 API overlap.",
        "summary": {
            "legacyOpportunityCount": len(legacy_rows),
            "legacyCoveredCount": len(legacy_rows) - len(legacy_gap_records),
            "legacyGapCount": len(legacy_gap_records),
            "legacyCoverageRate": (len(legacy_rows) - len(legacy_gap_records)) / len(legacy_rows),
            "hybridOpportunityCount": len(hybrid_rows),
            "hybridGapCount": sum(row["in_current_hybrid_api"] for row in legacy_gap_records),
            "hybridCoveredCount": len(hybrid_rows) - sum(
                row["in_current_hybrid_api"] for row in legacy_gap_records
            ),
            "hybridCoverageRate": (
                len(hybrid_rows) - sum(
                    row["in_current_hybrid_api"] for row in legacy_gap_records
                )
            ) / len(hybrid_rows),
        },
        "categories": summary_rows,
        "records": legacy_gap_records,
    }
    return payload, summary_rows


def write_gap_reports(payload, summary_rows):
    json_dump(REPORT_DIR / "07-canonical-employer-coverage-gaps.json", payload)
    flat = []
    for row in summary_rows:
        flat.append({
            **row,
            "samples": json.dumps(row["samples"], ensure_ascii=False),
        })
    fields = list(flat[0])
    report_helpers.write_csv(REPORT_DIR / "07-canonical-employer-coverage-gaps.csv", flat, fields)
    page = report_helpers.html_page(
        "Canonical employer coverage gap classification",
        f"14,939 条缺口来自已废止为上线分母的 57,096 legacy 诊断集合；当前 48,447 Hybrid API 缺口 {payload['summary']['hybridGapCount']:,}，规范主体覆盖率 {payload['summary']['hybridCoverageRate']:.2%}。数据库写入量 0。",
        [("缺口分类", report_helpers.html_table(flat, fields))],
    )
    (REPORT_DIR / "07-canonical-employer-coverage-gaps.html").write_text(page, encoding="utf-8")


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", required=True)
    return parser.parse_args()


def main():
    options = parse_args()
    os.environ["DATABASE_BACKEND"] = "postgresql"
    os.environ["DATABASE_URL"] = options.database_url
    os.environ["DB_POOL_MIN_SIZE"] = "1"
    os.environ["DB_POOL_MAX_SIZE"] = "1"
    os.environ["DB_STATEMENT_TIMEOUT"] = "120000"
    import db
    import store

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    connection = store.conn()
    try:
        connection.execute("BEGIN TRANSACTION READ ONLY")
        read_only = connection.execute("SHOW transaction_read_only").fetchone()[
            "transaction_read_only"
        ]
        if read_only != "on":
            raise RuntimeError("PostgreSQL transaction is not read-only")
        before = report_helpers.core_counts(connection)
        confirmed_rows, change_rows = load_confirmed_rows()
        legacy, hybrid, legacy_by_id, hybrid_by_id, members = fetch_universes(connection, store)
        only_hybrid, only_legacy, diff_fields, diff_summary = universe_reconciliation(
            legacy, hybrid, legacy_by_id, hybrid_by_id, members
        )
        write_universe_reports(only_hybrid, only_legacy, diff_fields, diff_summary)
        maps = build_catalog_maps(connection, hybrid)
        five_results, five_flat = five_entity_audit(confirmed_rows, change_rows, maps)
        write_five_entity_reports(five_results, five_flat)
        ownership_rows = ownership_semantic_rows(confirmed_rows, maps, hybrid)
        write_ownership_reports(ownership_rows)
        gap_payload, gap_summary = canonical_gap_report(legacy, hybrid, confirmed_rows, maps)
        write_gap_reports(gap_payload, gap_summary)
        after = report_helpers.core_counts(connection)
        if before != after:
            raise RuntimeError("core table counts changed during read-only audit")
        print(json.dumps({
            "status": "READ_ONLY_PREWRITE_BLOCKERS_COMPLETE",
            "database_modified_count": 0,
            "migration_executed": False,
            "public_universe": diff_summary["counts"],
            "five_entity_statuses": {
                row["target_canonical_name"]: row["recommended_status"]
                for row in five_results
            },
            "ownership_value_count": len(ownership_rows),
            "canonical_gap_count": gap_payload["summary"]["legacyGapCount"],
            "hybrid_canonical_gap_count": gap_payload["summary"]["hybridGapCount"],
            "allowed_to_enter_schema_and_transaction_write": False,
        }, ensure_ascii=False, indent=2))
    finally:
        connection.rollback()
        connection.close()
        db.close_pool()


if __name__ == "__main__":
    main()
