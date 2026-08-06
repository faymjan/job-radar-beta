#!/usr/bin/env python3
"""Generate read-only release gates for company mapping and exact filters."""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import html
import json
import subprocess
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CONFIRMED_DIR = ROOT / ".runtime/reports/company-manual-verification-confirmed-mapping-20260804"
STAGE_ONE_DIR = ROOT / ".runtime/reports/company-manual-verification-filled-20260804"
RELEASE_DIR = ROOT / ".runtime/reports/release-readiness-and-deployment-20260804"
FILTER_DIR = ROOT / ".runtime/reports/release-filter-readiness-20260804"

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

SOUTH_FINANCE_REVIEWS = {
    "CMV-20260803-052": {
        "original_name": "南方财经",
        "canonical_company_name": "南方财经",
        "recruiting_organization": "南方财经",
    },
    "CMV-20260803-079": {
        "original_name": "21世纪数字传媒",
        "canonical_company_name": "南方财经",
        "recruiting_organization": "21世纪数字传媒",
    },
    "CMV-20260803-120": {
        "original_name": "21世纪经济报道",
        "canonical_company_name": "南方财经",
        "recruiting_organization": "21世纪经济报道",
    },
}

OPPORTUNITY_CTE = """
WITH opportunities AS (
    SELECT j.job_id,j.job_id AS root_job_id,NULL::text AS parent_job_id,
           j.company,j.position,j.location,j.industry,j.batch,j.jiebie_years,
           j.requirements,j.company_nature,j.enterprise_nature,j.deadline_status,
           j.deadline_raw,j.last_change_at,j.first_seen_at
      FROM jobs j
     WHERE NOT EXISTS (
               SELECT 1 FROM job_openings child
                WHERE child.parent_job_id=j.job_id
                  AND child.review_status IN ('structured','verified')
                  AND TRIM(COALESCE(child.position,''))<>''
           )
       AND NOT EXISTS (
               SELECT 1
                 FROM company_migration_job_baselines b
                 JOIN company_source_migrations m ON m.company_id=b.company_id
                WHERE b.job_id=j.job_id
                  AND b.was_legacy_present=0
                  AND m.migration_state NOT IN (
                      'OFFICIAL_PRIMARY','FALLBACK_ACTIVE','ROLLBACK_REQUIRED'
                  )
           )
       AND (
           COALESCE(j.position_is_single,0)=1
           OR j.data_quality='verified_public_platform_single_job'
           OR COALESCE(j.position_is_multi_scope,0)=1
       )
    UNION ALL
    SELECT o.opening_id,p.job_id,o.parent_job_id,
           COALESCE(NULLIF(o.company,''),NULLIF(p.company,''),'企业未公开'),
           o.position,COALESCE(NULLIF(o.location,''),p.location),
           COALESCE(NULLIF(o.industry,''),p.industry),
           COALESCE(NULLIF(o.batch,''),p.batch),
           COALESCE(NULLIF(o.jiebie_years,''),p.jiebie_years),
           COALESCE(NULLIF(o.requirements,''),p.requirements),
           p.company_nature,p.enterprise_nature,
           COALESCE(NULLIF(o.deadline_status,''),p.deadline_status),
           p.deadline_raw,p.last_change_at,p.first_seen_at
      FROM job_openings o
      JOIN jobs p ON p.job_id=o.parent_job_id
     WHERE o.review_status IN ('structured','verified')
       AND TRIM(COALESCE(o.position,''))<>''
)
"""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_csv(path: Path, rows: list[dict], fields: list[str]):
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def git(*args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=ROOT, check=True, text=True, capture_output=True
    )
    return result.stdout.strip()


def html_table(rows: list[dict], fields: list[str], labels: dict[str, str] | None = None) -> str:
    labels = labels or {}
    headers = "".join(f"<th>{html.escape(labels.get(field, field))}</th>" for field in fields)
    body = []
    for row in rows:
        cells = []
        for field in fields:
            value = row.get(field, "")
            if isinstance(value, (list, dict)):
                value = json.dumps(value, ensure_ascii=False)
            cells.append(f"<td>{html.escape(str(value if value is not None else ''))}</td>")
        body.append("<tr>" + "".join(cells) + "</tr>")
    return f"<table><thead><tr>{headers}</tr></thead><tbody>{''.join(body)}</tbody></table>"


def html_page(title: str, summary: str, sections: list[tuple[str, str]]) -> str:
    content = "".join(f"<section><h2>{html.escape(name)}</h2>{body}</section>" for name, body in sections)
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title><style>
body{{margin:0;background:#f5f7fa;color:#1d2733;font:14px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}}
main{{max-width:1500px;margin:0 auto;padding:28px}}h1{{margin:0 0 8px;font-size:26px}}h2{{margin:0 0 14px;font-size:18px}}
.summary{{margin:0 0 22px;padding:14px 16px;border-left:4px solid #0f766e;background:#fff}}section{{margin:0 0 20px;padding:18px;background:#fff;border:1px solid #dbe2ea;border-radius:6px;overflow:auto}}
table{{width:100%;border-collapse:collapse;white-space:nowrap}}th,td{{padding:8px 10px;border-bottom:1px solid #e5eaf0;text-align:left;vertical-align:top}}th{{position:sticky;top:0;background:#eef3f6;color:#334155}}td{{max-width:520px;white-space:normal;word-break:break-word}}
.ok{{color:#047857;font-weight:700}}.blocked{{color:#b42318;font-weight:700}}code{{font-family:ui-monospace,SFMono-Regular,Menlo,monospace}}
</style></head><body><main><h1>{html.escape(title)}</h1><p class="summary">{summary}</p>{content}</main></body></html>"""


def exact_entity_matches(connection, names: list[str]) -> dict[str, list[dict]]:
    matches = {name: [] for name in names}
    for name in names:
        rows = connection.execute(
            """SELECT e.employer_id,e.canonical_name,
                      CASE WHEN TRIM(e.canonical_name)=%s
                           THEN 'EXACT_CANONICAL_NAME' ELSE 'EXACT_ALIAS' END AS match_basis
                 FROM employer_entities e
            LEFT JOIN employer_aliases a ON a.employer_id=e.employer_id
                WHERE TRIM(e.canonical_name)=%s OR TRIM(a.alias_name)=%s
             GROUP BY e.employer_id,e.canonical_name,match_basis
             ORDER BY e.employer_id,match_basis""",
            (name, name, name),
        ).fetchall()
        dedup = {}
        for row in rows:
            item = dict(row)
            current = dedup.get(item["employer_id"])
            if not current or item["match_basis"] == "EXACT_CANONICAL_NAME":
                dedup[item["employer_id"]] = item
        matches[name] = list(dedup.values())
    return matches


def core_counts(connection) -> dict[str, int]:
    counts = {}
    for table in CORE_TABLES:
        counts[table] = int(connection.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"])
    return counts


def classify_new_candidates(connection) -> tuple[list[dict], Counter]:
    payload = load_json(CONFIRMED_DIR / "proposed-company-entity-changes.json")
    candidates = [row for row in payload["records"] if row.get("proposed_new_entity")]
    if len(candidates) != 18:
        raise RuntimeError(f"expected 18 CREATE_NEW_ENTITY_CANDIDATE rows, found {len(candidates)}")
    names = list(dict.fromkeys(row["canonical_company_name"] for row in candidates))
    matches_by_name = exact_entity_matches(connection, names)
    output = []
    counts = Counter()
    for row in candidates:
        matches = matches_by_name[row["canonical_company_name"]]
        classification = "REUSE_EXISTING_ENTITY" if matches else "CREATE_NEW_COMPANY_ENTITY"
        counts[classification] += 1
        recruiting = str(row.get("recruiting_organization") or "").strip()
        output.append({
            "question_id": row["question_id"],
            "review_ids": "|".join(row["review_ids"]),
            "original_name": row["original_name"],
            "canonical_company_name": row["canonical_company_name"],
            "classification": classification,
            "existing_entity_ids": "|".join(item["employer_id"] for item in matches),
            "exact_match_basis": "|".join(item["match_basis"] for item in matches) or "NO_EXACT_MATCH",
            "recruiting_organization": recruiting,
            "recruiting_org_treatment": (
                "CREATE_RECRUITING_ORGANIZATION_ONLY" if recruiting
                else "PRESERVE_SOURCE_DISPLAY_NAME"
            ),
            "organization_type": row.get("organization_type", ""),
            "enterprise_nature": row.get("enterprise_nature", ""),
            "affected_job_count": row.get("affected_job_count", 0),
            "affected_source_record_count": row.get("affected_source_record_count", 0),
            "risk_status": (
                "SCHEMA_REQUIRED_PROPOSED_ONLY" if recruiting
                else "PROPOSED_ONLY"
            ),
            "database_write_executed": False,
        })
    if counts != Counter({"REUSE_EXISTING_ENTITY": 13, "CREATE_NEW_COMPANY_ENTITY": 5}):
        raise RuntimeError(f"unexpected 18-row classification totals: {dict(counts)}")
    return output, counts


def public_job_count(connection, root_job_id: str) -> int:
    row = connection.execute(
        OPPORTUNITY_CTE + "SELECT COUNT(*) AS n FROM opportunities WHERE root_job_id=%s",
        (root_job_id,),
    ).fetchone()
    return int(row["n"] or 0)


def south_finance_scope(connection) -> tuple[list[dict], list[dict], list[dict]]:
    stage_one = load_json(STAGE_ONE_DIR / "company-manual-verification-dry-run.json")
    by_review = {row["review_id"]: row for row in stage_one["results"]}
    target_rows = exact_entity_matches(connection, ["南方财经", "南方财经全媒体集团"])
    target_candidates = []
    for name, matches in target_rows.items():
        for match in matches:
            entity = connection.execute(
                """SELECT employer_id,canonical_name,entity_type,ownership_type,
                          profile_completeness_score,source_reliability_score,
                          public_quality_status,public_tier
                     FROM employer_entities WHERE employer_id=%s""",
                (match["employer_id"],),
            ).fetchone()
            target_candidates.append(dict(entity) | {"match_basis": match["match_basis"]})

    in_scope = []
    for review_id, policy in SOUTH_FINANCE_REVIEWS.items():
        frozen = by_review.get(review_id)
        if not frozen:
            raise RuntimeError(f"South Finance review_id missing from frozen dry-run: {review_id}")
        raw_ids = frozen.get("source_record_ids") or []
        if len(raw_ids) != 1:
            raise RuntimeError(f"South Finance review_id {review_id} must have exactly one source record")
        lineage = connection.execute(
            """SELECT raw.raw_record_id,raw.source_id,raw.row_number,
                      raw.raw_company_name,raw.raw_job_title,raw.raw_url,
                      fsr.canonical_job_id AS fusion_canonical_job_id,
                      fc.production_job_id AS canonical_job_id
                 FROM raw_job_source_record raw
            LEFT JOIN fusion_source_job_record fsr ON fsr.raw_record_id=raw.raw_record_id
            LEFT JOIN fusion_canonical_jobs fc ON fc.canonical_job_id=fsr.canonical_job_id
                WHERE raw.raw_record_id=%s
             ORDER BY fsr.canonical_job_id""",
            (raw_ids[0],),
        ).fetchall()
        if len(lineage) != 1 or not lineage[0]["canonical_job_id"]:
            raise RuntimeError(f"South Finance lineage is not one-to-one for {review_id}")
        item = dict(lineage[0])
        root_job_id = item["canonical_job_id"]
        in_scope.append({
            "review_id": review_id,
            "original_name": policy["original_name"],
            "old_employer_entity_ids": "|".join(frozen.get("current_employer_entity_ids") or []),
            "source_record_id": item["raw_record_id"],
            "fusion_canonical_job_id": item["fusion_canonical_job_id"],
            "canonical_job_id": item["canonical_job_id"],
            "root_job_id": root_job_id,
            "public_job_count": public_job_count(connection, root_job_id),
            "source_record_count": 1,
            "proposed_canonical_company_name": policy["canonical_company_name"],
            "proposed_entity_id": "co_745d3105ebb9315c93",
            "recruiting_organization": policy["recruiting_organization"],
            "job_display_subject": policy["recruiting_organization"],
            "scope_basis": "STRICT_REVIEW_ID_AND_SOURCE_RECORD_LINEAGE",
            "database_write_executed": False,
        })

    out_of_batch = connection.execute(
        OPPORTUNITY_CTE + """
        , names AS (
            SELECT canonical_name AS name FROM employer_entities WHERE canonical_name LIKE '%%21世纪%%'
            UNION SELECT alias_name FROM employer_aliases WHERE alias_name LIKE '%%21世纪%%'
            UNION SELECT company FROM jobs WHERE company LIKE '%%21世纪%%'
            UNION SELECT company FROM job_openings WHERE company LIKE '%%21世纪%%'
            UNION SELECT company FROM job_source_records WHERE company LIKE '%%21世纪%%'
            UNION SELECT raw_company_name FROM raw_job_source_record WHERE raw_company_name LIKE '%%21世纪%%'
            UNION SELECT raw_company_alias FROM raw_job_source_record WHERE raw_company_alias LIKE '%%21世纪%%'
        )
        SELECT names.name,
               COALESCE((SELECT STRING_AGG(DISTINCT e.employer_id,'|' ORDER BY e.employer_id)
                           FROM employer_entities e
                      LEFT JOIN employer_aliases a ON a.employer_id=e.employer_id
                          WHERE e.canonical_name=names.name OR a.alias_name=names.name),'') AS employer_entity_ids,
               (SELECT COUNT(*) FROM jobs j WHERE j.company=names.name) AS stored_job_count,
               (SELECT COUNT(*) FROM opportunities o WHERE o.company=names.name) AS public_job_count,
               (SELECT COUNT(*) FROM job_openings o WHERE o.company=names.name) AS opening_count,
               (SELECT COUNT(*) FROM raw_job_source_record r
                 WHERE r.raw_company_name=names.name OR r.raw_company_alias=names.name) AS source_record_count,
               COALESCE((SELECT STRING_AGG(DISTINCT r.raw_record_id,'|' ORDER BY r.raw_record_id)
                           FROM raw_job_source_record r
                          WHERE r.raw_company_name=names.name OR r.raw_company_alias=names.name),'') AS source_record_ids
          FROM names
         WHERE TRIM(COALESCE(names.name,''))<>''
         ORDER BY names.name
        """
    ).fetchall()
    outside = []
    for row in out_of_batch:
        item = dict(row)
        item.update({
            "scope_status": "OUT_OF_CONFIRMED_LINEAGE_NO_WRITE",
            "proposed_action": "BLOCKED_FROM_BATCH_UPDATE",
        })
        outside.append(item)
    return in_scope, outside, target_candidates


def public_company_stats(connection) -> dict:
    row = connection.execute(
        """WITH company_job_aggregates AS (
            SELECT company AS canonical_name,
                   COUNT(*) FILTER (WHERE deadline_status IN (
                       'OPEN','CLOSING_SOON','DUE_TODAY','ROLLING'
                   )) AS active_job_count
              FROM jobs
             GROUP BY company
        ), public_companies AS (
            SELECT e.*
              FROM employer_entities e
         LEFT JOIN company_job_aggregates jobs ON jobs.canonical_name=e.canonical_name
             WHERE e.employer_status='ACTIVE' AND e.mapping_status='MAPPED'
               AND TRIM(COALESCE(e.canonical_name,''))<>''
               AND e.canonical_name NOT LIKE '$%%'
               AND LOWER(e.canonical_name) NOT LIKE 'http%%'
               AND LOWER(e.canonical_name) NOT LIKE 'www.%%'
               AND e.canonical_name NOT LIKE '%%@%%'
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
        )
        SELECT COUNT(*) AS total,
               COUNT(*) FILTER (WHERE TRIM(COALESCE(ownership_type,''))<>'') AS ownership_known,
               COUNT(DISTINCT NULLIF(TRIM(ownership_type),'')) AS ownership_values,
               COUNT(*) FILTER (WHERE TRIM(COALESCE(industry,''))<>'') AS industry_known,
               COUNT(DISTINCT NULLIF(TRIM(industry),'')) AS industry_values
          FROM public_companies"""
    ).fetchone()
    return dict(row)


def filter_coverage(connection) -> tuple[list[dict], int]:
    company = public_company_stats(connection)
    row = connection.execute(
        OPPORTUNITY_CTE + """
        , fusion_by_job AS (
            SELECT production_job_id,
                   MIN(NULLIF(TRIM(canonical_employer_id),'')) AS canonical_employer_id,
                   MIN(NULLIF(TRIM(job_family),'')) AS job_family
              FROM fusion_canonical_jobs
             WHERE TRIM(COALESCE(production_job_id,''))<>''
             GROUP BY production_job_id
        ), locations AS (
            SELECT job_id,COUNT(*) AS term_count FROM job_location_terms GROUP BY job_id
        )
        SELECT COUNT(*) AS total,
          COUNT(*) FILTER (WHERE TRIM(COALESCE(o.company,'')) NOT IN ('','企业未公开')) AS company_raw,
          COUNT(*) FILTER (WHERE f.canonical_employer_id IS NOT NULL) AS company_norm,
          COUNT(DISTINCT f.canonical_employer_id) AS company_values,
          COUNT(*) FILTER (WHERE TRIM(COALESCE(o.company_nature,''))<>''
                                OR TRIM(COALESCE(o.enterprise_nature,'')) NOT IN ('','UNKNOWN')) AS nature_raw,
          COUNT(*) FILTER (WHERE TRIM(COALESCE(o.enterprise_nature,'')) NOT IN ('','UNKNOWN')) AS nature_norm,
          COUNT(DISTINCT CASE WHEN TRIM(COALESCE(o.enterprise_nature,'')) NOT IN ('','UNKNOWN')
                              THEN TRIM(o.enterprise_nature) END) AS nature_values,
          COUNT(*) FILTER (WHERE TRIM(COALESCE(g.raw_eligibility_text,''))<>''
                                OR TRIM(COALESCE(g.raw_requirement_text,''))<>''
                                OR TRIM(COALESCE(g.raw_announcement_text,''))<>'') AS audience_raw,
          COUNT(*) FILTER (WHERE g.job_id IS NOT NULL AND (
                                COALESCE(g.accepts_current_students,FALSE)
                                OR COALESCE(g.accepts_fresh_graduates,FALSE)
                                OR COALESCE(g.accepts_past_graduates,FALSE)
                                OR COALESCE(g.audience_type,'UNCERTAIN') NOT IN ('','UNCERTAIN','UNKNOWN')
                           )) AS audience_norm,
          COUNT(*) FILTER (WHERE TRIM(COALESCE(o.jiebie_years,'')) NOT IN ('','[]')) AS cohort_raw,
          COUNT(*) FILTER (WHERE g.graduation_cohort_year IS NOT NULL
                                OR TRIM(COALESCE(g.recruitment_cohort_labels,'')) NOT IN ('','[]')) AS cohort_norm,
          COUNT(*) FILTER (WHERE TRIM(COALESCE(o.location,''))<>'') AS location_raw,
          COUNT(*) FILTER (WHERE COALESCE(l.term_count,0)>0) AS location_norm,
          COUNT(*) FILTER (WHERE TRIM(COALESCE(e.education_text,''))<>'') AS education_raw,
          COUNT(*) FILTER (WHERE TRIM(COALESCE(o.position,''))<>'') AS function_raw,
          COUNT(*) FILTER (WHERE f.job_family IS NOT NULL) AS function_norm,
          COUNT(DISTINCT f.job_family) AS function_values,
          COUNT(*) FILTER (WHERE TRIM(COALESCE(o.industry,''))<>'') AS industry_raw,
          COUNT(DISTINCT NULLIF(TRIM(o.industry),'')) AS industry_raw_values,
          COUNT(*) FILTER (WHERE TRIM(COALESCE(o.batch,''))<>'') AS batch_raw,
          COUNT(DISTINCT NULLIF(TRIM(o.batch),'')) AS batch_raw_values,
          COUNT(*) FILTER (WHERE TRIM(COALESCE(e.salary_text,''))<>'') AS salary_raw,
          COUNT(*) FILTER (WHERE TRIM(COALESCE(e.experience_text,''))<>'') AS experience_raw,
          COUNT(*) FILTER (WHERE TRIM(COALESCE(e.employment_type,''))<>'') AS employment_raw,
          COUNT(*) FILTER (WHERE TRIM(COALESCE(o.deadline_status,''))<>'') AS deadline_norm,
          COUNT(DISTINCT NULLIF(TRIM(o.deadline_status),'')) AS deadline_values,
          COUNT(*) FILTER (WHERE TRIM(COALESCE(o.last_change_at,o.first_seen_at,''))<>'') AS updated_norm
          FROM opportunities o
     LEFT JOIN job_enrichments e ON e.job_id=COALESCE(o.parent_job_id,o.job_id)
     LEFT JOIN job_graduate_eligibility g ON g.job_id=o.root_job_id
     LEFT JOIN fusion_by_job f ON f.production_job_id=o.root_job_id
     LEFT JOIN locations l ON l.job_id=o.job_id
        """
    ).fetchone()
    stats = dict(row)
    total = int(stats["total"])
    audience_values = connection.execute(
        OPPORTUNITY_CTE + """
        SELECT
          (CASE WHEN SUM(CASE WHEN COALESCE(g.accepts_current_students,FALSE) THEN 1 ELSE 0 END)>0 THEN 1 ELSE 0 END)
        + (CASE WHEN SUM(CASE WHEN COALESCE(g.accepts_fresh_graduates,FALSE) THEN 1 ELSE 0 END)>0 THEN 1 ELSE 0 END)
        + (CASE WHEN SUM(CASE WHEN COALESCE(g.accepts_past_graduates,FALSE) THEN 1 ELSE 0 END)>0 THEN 1 ELSE 0 END)
        + (CASE WHEN SUM(CASE WHEN COALESCE(g.audience_type,'')='EARLY_CAREER' THEN 1 ELSE 0 END)>0 THEN 1 ELSE 0 END)
        + (CASE WHEN SUM(CASE WHEN COALESCE(g.audience_type,'')='NON_TARGET_SOCIAL_RECRUITMENT' THEN 1 ELSE 0 END)>0 THEN 1 ELSE 0 END)
        + 1 AS n
          FROM opportunities o LEFT JOIN job_graduate_eligibility g ON g.job_id=o.root_job_id
        """
    ).fetchone()["n"]
    location_values = connection.execute(
        OPPORTUNITY_CTE + """
        SELECT COUNT(DISTINCT l.location_term) AS n
          FROM opportunities o JOIN job_location_terms l ON l.job_id=o.job_id
        """
    ).fetchone()["n"]
    cohort_values = connection.execute(
        OPPORTUNITY_CTE + """
        SELECT COUNT(DISTINCT label) AS n
          FROM opportunities o
          JOIN job_graduate_eligibility g ON g.job_id=o.root_job_id
          CROSS JOIN LATERAL jsonb_array_elements_text(
              COALESCE(NULLIF(g.recruitment_cohort_labels,''),'[]')::jsonb
          ) AS label
        """
    ).fetchone()["n"]

    def metric(
        field: str, scope: str, db_field: str, normalized_field: str, evidence_field: str,
        raw_count: int | None, normalized_count: int | None, distinct_count: int | None,
        api: str, frontend: str, backend: str, display: str, url: str,
        total_consistency: str, release_status: str, reason: str,
        denominator: int | None = None,
    ) -> dict:
        base = total if denominator is None else denominator
        norm = int(normalized_count or 0) if normalized_count is not None else None
        raw = int(raw_count or 0) if raw_count is not None else None
        return {
            "field": field,
            "scope": scope,
            "database_field": db_field,
            "normalized_field": normalized_field,
            "raw_evidence_field": evidence_field,
            "public_record_count": base,
            "raw_nonempty_count": "N/A" if raw is None else raw,
            "normalized_nonempty_count": "N/A" if norm is None else norm,
            "normalized_coverage_rate": "N/A" if norm is None or not base else f"{norm / base:.2%}",
            "empty_or_unconfirmed_count": "N/A" if norm is None else base - norm,
            "distinct_normalized_value_count": "N/A" if distinct_count is None else int(distinct_count),
            "api_returns_options": api,
            "frontend_exposes_filter": frontend,
            "backend_filter_semantics": backend,
            "card_or_detail_display": display,
            "url_state": url,
            "total_pagination_consistency": total_consistency,
            "release_status": release_status,
            "release_reason": reason,
        }

    rows = [
        metric("企业性质（公司）", "company", "employer_entities.ownership_type", "NONE (confirmed 12-class field not installed)", "company_field_evidence + manual confirmation batch", company["ownership_known"], 0, 0, "dynamic legacy options today", "shown", "LIKE today; exact equality required", "company card/detail", "saved", "not yet exact-gated", "OPEN_AFTER_EXACT_FILTER_CHANGE", f"现有 ownership_type 有 {int(company['ownership_values'])} 种历史值，不能冒充已确认的 12 类规范枚举", company["total"]),
        metric("企业性质（岗位）", "job", "jobs.enterprise_nature + jobs.company_nature", "canonical company enterprise nature enum", "enterprise_nature evidence + source company_nature", stats["nature_raw"], stats["nature_norm"], stats["nature_values"], "currently sourced from company_nature, not canonical entity", "shown", "LIKE today; wrong source field", "job card/detail", "saved", "not yet exact-gated", "OPEN_AFTER_EXACT_FILTER_CHANGE", "必须从规范公司主体继承，不能沿用岗位文本模糊匹配"),
        metric("招聘对象", "job", "job_graduate_eligibility.audience_type/accepts_*", "stable audience enum + booleans", "raw_eligibility_text/raw_requirement_text/raw_announcement_text", stats["audience_raw"], stats["audience_norm"], audience_values, "dynamic options, zero-count hidden", "shown", "exact boolean/enum OR", "job card/detail; unknown explicit", "saved", "same query count path", "KEEP_OPEN", "规范字段和独立待确认桶已存在"),
        metric("毕业届别", "job", "jobs.jiebie_years", "job_graduate_eligibility.recruitment_cohort_labels/graduation_cohort_year", "jobs.jiebie_years + eligibility evidence", stats["cohort_raw"], stats["cohort_norm"], cohort_values, "currently generated from raw jiebie_years", "shown", "LIKE today", "job card/detail", "saved", "not yet exact-gated", "OPEN_AFTER_EXACT_FILTER_CHANGE", "已有规范 cohort 字段，但 API 与后端仍使用旧文本"),
        metric("工作地点", "job", "jobs.location/job_openings.location", "job_location_terms.location_term", "raw_job_source_record.raw_location", stats["location_raw"], stats["location_norm"], location_values, "known location vocabulary", "shown", "exact indexed OR for supported terms", "job card/detail; blank currently omitted", "saved", "same opportunity query", "OPEN_AFTER_NULL_BUCKET_UI_CHANGE", "已建立稳定多地点索引；补齐未标注桶后开放"),
        metric("学历要求", "job", "job_enrichments.education_text", "NONE", "requirements + enrichment evidence", stats["education_raw"], 0, 0, "hard-coded unsupported options today", "shown", "LIKE today", "job card/detail when present", "saved", "not exact", "TEMPORARILY_HIDE", "只有原始/富化文本，无稳定规范枚举；不得猜测"),
        metric("岗位类别/职能", "job", "fusion_canonical_jobs.job_family", "job_family (not wired to public API)", "position/requirements", stats["function_raw"], stats["function_norm"], stats["function_values"], "no public facet", "not exposed as category", "no exact public filter", "position shown; job family not explained", "not saved", "not applicable", "TEMPORARILY_HIDE", "规范字段未接入公开岗位契约且覆盖不足时不得开放"),
        metric("行业", "job", "jobs.industry", "NONE", "jobs.industry + source evidence", stats["industry_raw"], 0, 0, "dynamic cleaned raw labels", "shown", "LIKE today", "job/company card/detail", "saved", "not exact", "TEMPORARILY_HIDE", f"存在 {int(stats['industry_raw_values'])} 个原始值但无稳定规范枚举"),
        metric("招聘批次", "job", "jobs.batch/job_openings.batch", "NONE", "source batch text", stats["batch_raw"], 0, 0, "dynamic raw options", "shown", "LIKE today", "job card/detail", "saved", "not exact", "TEMPORARILY_HIDE", f"存在 {int(stats['batch_raw_values'])} 个原始值但无稳定枚举"),
        metric("规范公司主体", "job", "fusion_canonical_jobs.canonical_employer_id", "employer_entity_id", "source company + confirmed lineage", stats["company_raw"], stats["company_norm"], stats["company_values"], "no entity-ID picker today", "free-text input", "public text LIKE; private _company_exact exists", "company name shown", "saved as text", "not exact", "OPEN_AFTER_EXACT_FILTER_CHANGE", "本期公司映射写入后必须以实体 ID 筛选，搜索继续独立处理"),
        metric("招聘组织", "job", "NONE", "NONE (schema gap)", "source page display company", stats["company_raw"], 0, 0, "no options", "not exposed", "no exact filter", "source company shown but not separated", "not saved", "not applicable", "OPEN_AFTER_EXACT_FILTER_CHANGE", "先建立招聘组织与岗位展示主体字段，再按稳定 ID 精确筛选"),
        metric("截止状态", "job", "jobs.deadline_status", "stable deadline enum", "deadline_raw/deadline_evidence", stats["deadline_norm"], stats["deadline_norm"], stats["deadline_values"], "fixed supported enum", "shown", "exact IN", "job card/detail; unknown explicit", "saved", "same opportunity query", "KEEP_OPEN", "稳定枚举且空值/未知有独立状态"),
        metric("更新时间", "job", "jobs.last_change_at/first_seen_at", "timestamp", "source observation timestamps", stats["updated_norm"], stats["updated_norm"], None, "fixed ranges", "shown", "exact lower-bound range", "not a category display", "saved", "same opportunity query", "KEEP_OPEN", "时间范围筛选，不是语义分类"),
        metric("投递状态", "user-job", "applications.status", "stable per-user enum", "user action audit", None, None, 7, "fixed enum", "shown", "exact equality with user_id", "job action control", "saved", "same user-scoped query", "KEEP_OPEN", "稳定枚举且绑定用户隔离"),
        metric("薪资", "job", "job_enrichments.salary_text", "NONE", "enrichment source", stats["salary_raw"], 0, 0, "hard-coded text tokens", "shown", "LIKE today", "job card/detail when present", "saved", "not exact", "TEMPORARILY_HIDE", "文本标记不是稳定分类"),
        metric("经验要求", "job", "job_enrichments.experience_text", "NONE", "enrichment source", stats["experience_raw"], 0, 0, "hard-coded text tokens", "shown", "LIKE today", "job detail when present", "saved", "not exact", "TEMPORARILY_HIDE", "文本标记不是稳定分类"),
        metric("用工类型", "job", "job_enrichments.employment_type", "NONE", "enrichment source", stats["employment_raw"], 0, 0, "hard-coded values", "shown", "LIKE today", "job detail when present", "saved", "not exact", "TEMPORARILY_HIDE", "尚无统一枚举与证据门禁"),
        metric("远程", "job", "location/requirements text", "NONE", "source location and body", stats["location_raw"], 0, 0, "fixed toggle", "shown", "text keyword today", "location shown", "saved", "not exact", "TEMPORARILY_HIDE", "必须先形成稳定 remote 布尔字段，不能依赖正文关键词"),
    ]
    return rows, total


def write_reports(
    workbook: Path, connection, read_only: str, before_counts: dict[str, int],
    candidates: list[dict], candidate_counts: Counter,
    south_in_scope: list[dict], south_outside: list[dict], south_targets: list[dict],
    filters: list[dict], public_job_total: int,
):
    RELEASE_DIR.mkdir(parents=True, exist_ok=True)
    FILTER_DIR.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    head = git("rev-parse", "HEAD")
    branch = git("status", "--short", "--branch").splitlines()[0]
    divergence = git("rev-list", "--left-right", "--count", "@{u}...HEAD")
    input_sha = sha256_file(workbook)
    summary_payload = load_json(CONFIRMED_DIR / "confirmed-mapping-import-summary.json")

    baseline = [
        "# Release baseline",
        "",
        f"- Generated at: `{now}`",
        f"- Branch: `{branch}`",
        f"- HEAD: `{head}`",
        f"- Upstream divergence: `{divergence}`",
        f"- PostgreSQL transaction read-only: `{read_only}`",
        f"- Confirmed workbook: `{workbook}`",
        f"- Confirmed workbook SHA-256: `{input_sha}`",
        f"- Public opportunity count used by coverage audit: `{public_job_total}`",
        "- Database modified count: `0`",
        "- Migration executed: `false`",
        "",
        "## Core counts",
        "",
        "| table | count |",
        "|---|---:|",
    ] + [f"| `{table}` | {count} |" for table, count in before_counts.items()]
    (RELEASE_DIR / "00-baseline.md").write_text("\n".join(baseline) + "\n", encoding="utf-8")

    validation = summary_payload["summary"]
    lineage_md = f"""# Input and lineage validation

- Confirmed mapping rows: `{validation['input_row_count']}`
- CONFIRMED rows: `{validation['confirmed_count']}`
- Strict lineage matched rows: `{validation['lineage_matched_row_count']}`
- Strict review IDs: `{validation['matched_unique_review_id_count']}`
- Source records / canonical jobs: `{validation['source_record_count']}` / `{validation['canonical_job_count']}`
- Unmatched / duplicates / conflicts: `{validation['unmatched_record_count']}` / `{validation['duplicate_record_count']}` / `{validation['conflict_record_count']}`
- South Finance special scope: `3` strict review_id/source-record records
- Fuzzy lineage matching: `false`
- Database modified count: `0`
"""
    (RELEASE_DIR / "01-input-and-lineage-validation.md").write_text(lineage_md, encoding="utf-8")

    candidate_fields = [
        "question_id", "review_ids", "original_name", "canonical_company_name",
        "classification", "existing_entity_ids", "exact_match_basis",
        "recruiting_organization", "recruiting_org_treatment", "organization_type",
        "enterprise_nature", "affected_job_count", "affected_source_record_count",
        "risk_status", "database_write_executed",
    ]
    candidate_html = html_page(
        "Company and organization write dry-run gate",
        "18 个旧 CREATE_NEW_ENTITY_CANDIDATE 已重新分类；所有结果均为 proposed only，未写数据库。",
        [
            ("分类汇总", "<ul>" + "".join(
                f"<li><code>{html.escape(key)}</code>: {value}</li>"
                for key, value in sorted(candidate_counts.items())
            ) + "</ul><p class=\"blocked\">当前不得进入事务写入：招聘组织 schema、最终 write dry-run、备份和回滚验证尚未完成。</p>"),
            ("18 个候选逐条分类", html_table(candidates, candidate_fields)),
        ],
    )
    (RELEASE_DIR / "02-company-and-organization-write-dry-run.html").write_text(candidate_html, encoding="utf-8")
    write_csv(RELEASE_DIR / "02-company-and-organization-write-dry-run.csv", candidates, candidate_fields)

    south_fields = [
        "review_id", "original_name", "old_employer_entity_ids", "source_record_id",
        "fusion_canonical_job_id", "canonical_job_id", "root_job_id", "public_job_count",
        "source_record_count", "proposed_canonical_company_name", "proposed_entity_id",
        "recruiting_organization", "job_display_subject", "scope_basis",
        "database_write_executed",
    ]
    outside_fields = [
        "name", "employer_entity_ids", "stored_job_count", "public_job_count",
        "opening_count", "source_record_count", "source_record_ids", "scope_status",
        "proposed_action",
    ]
    target_fields = [
        "employer_id", "canonical_name", "entity_type", "ownership_type",
        "profile_completeness_score", "source_reliability_score", "public_quality_status",
        "public_tier", "match_basis",
    ]
    south_html = html_page(
        "South Finance / 21st Century strict scope review",
        "正式写入范围只包含 3 条 strict review_id/source-record lineage；所有批外含“21世纪”的名称均被排除，禁止全库字符串更新。",
        [
            ("建议规范主体", "<p><code>南方财经</code> / <code>co_745d3105ebb9315c93</code> 为 frozen dry-run 精确主体。<code>南方财经全媒体集团</code> 作为现有相邻实体列出，但本阶段不合并、不改名。</p>" + html_table(south_targets, target_fields)),
            ("本批严格影响范围", html_table(south_in_scope, south_fields)),
            ("批外含 21世纪 名称", "<p class=\"blocked\">以下记录不在本批确认 lineage 中，全部禁止随本批写入。</p>" + html_table(south_outside, outside_fields)),
        ],
    )
    (RELEASE_DIR / "03-south-finance-21st-century-review.html").write_text(south_html, encoding="utf-8")
    write_csv(RELEASE_DIR / "03-south-finance-in-scope.csv", south_in_scope, south_fields)
    write_csv(RELEASE_DIR / "03-south-finance-out-of-batch.csv", south_outside, outside_fields)

    filter_fields = list(filters[0])
    filter_html = html_page(
        "Release filter field coverage",
        f"公开岗位口径 {public_job_total} 条。只有稳定规范字段和精确后端语义允许开放；原始文本和低覆盖字段暂不开放。",
        [
            ("字段覆盖与门禁", html_table(filters, filter_fields)),
            ("开放结论", "<p><span class=\"ok\">KEEP_OPEN</span>：招聘对象、截止状态、更新时间、投递状态。<br><span class=\"blocked\">OPEN_AFTER_NULL_BUCKET_UI_CHANGE</span>：工作地点。<br><span class=\"blocked\">OPEN_AFTER_EXACT_FILTER_CHANGE</span>：企业性质、毕业届别、规范公司主体、招聘组织。<br><span class=\"blocked\">TEMPORARILY_HIDE</span>：学历、行业、岗位类别、招聘批次、薪资、经验、用工类型、远程。</p>"),
        ],
    )
    filter_csv = FILTER_DIR / "filter-field-coverage.csv"
    filter_html_path = FILTER_DIR / "filter-field-coverage.html"
    write_csv(filter_csv, filters, filter_fields)
    filter_html_path.write_text(filter_html, encoding="utf-8")
    (RELEASE_DIR / "04-filter-field-coverage.html").write_text(filter_html, encoding="utf-8")

    stage_gate = f"""# Current release gate

- 18 candidate rows classified: `18`
- Reuse existing entity rows: `{candidate_counts['REUSE_EXISTING_ENTITY']}`
- Create new confirmed company entity rows: `{candidate_counts['CREATE_NEW_COMPANY_ENTITY']}`
- South Finance strict in-scope records: `{len(south_in_scope)}`
- Out-of-batch names containing 21世纪: `{len(south_outside)}`
- Filter fields audited: `{len(filters)}`
- Database modified count: `0`
- Allowed to enter schema and transaction write: `NO`

Blocking gates: minimal schema review, final proposed write dry-run, database backup,
rollback verification, exact-filter implementation/tests, and core-count baseline recheck.
"""
    (RELEASE_DIR / "CURRENT-STAGE-GATE.md").write_text(stage_gate, encoding="utf-8")


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--confirmed-workbook", required=True)
    return parser.parse_args()


def main():
    options = parse_args()
    workbook = Path(options.confirmed_workbook).expanduser().resolve()
    if not workbook.is_file():
        raise SystemExit(f"confirmed workbook not found: {workbook}")
    import psycopg
    from psycopg.rows import dict_row

    connection = psycopg.connect(options.database_url, row_factory=dict_row)
    try:
        connection.execute("BEGIN TRANSACTION READ ONLY")
        read_only = connection.execute("SHOW transaction_read_only").fetchone()["transaction_read_only"]
        if read_only != "on":
            raise RuntimeError("PostgreSQL transaction is not read-only")
        before = core_counts(connection)
        candidates, candidate_counts = classify_new_candidates(connection)
        south_in_scope, south_outside, south_targets = south_finance_scope(connection)
        filters, public_job_total = filter_coverage(connection)
        after = core_counts(connection)
        if before != after:
            raise RuntimeError("core counts changed during read-only audit")
        write_reports(
            workbook, connection, read_only, before, candidates, candidate_counts,
            south_in_scope, south_outside, south_targets, filters, public_job_total,
        )
        print(json.dumps({
            "status": "READ_ONLY_RELEASE_GATE_COMPLETE",
            "database_modified_count": 0,
            "migration_executed": False,
            "candidate_classification": dict(candidate_counts),
            "south_finance_in_scope_count": len(south_in_scope),
            "south_finance_out_of_batch_name_count": len(south_outside),
            "filter_field_count": len(filters),
            "public_job_count": public_job_total,
            "allowed_to_enter_schema_and_transaction_write": False,
        }, ensure_ascii=False, indent=2))
    finally:
        connection.rollback()
        connection.close()


if __name__ == "__main__":
    main()
