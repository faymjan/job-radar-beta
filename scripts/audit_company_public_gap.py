#!/usr/bin/env python3
"""Read-only product audit for the company public gap and default ordering."""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
sys.path.insert(0, str(APP))


CATEGORY_LABELS = {
    "1": "名称真实可读但缺公司所在地",
    "2": "有真实岗位和招聘地区但缺公司所在地",
    "3": "缺简介",
    "4": "当前 0 岗位",
    "5": "有官网、官方招聘页或 ATS",
    "6": "只有原始表格或岗位来源证据",
    "7": "名称是 UUID、company_key、entity_id、source key 或内部标识",
    "8": "名称明显无效、乱码、占位或过短",
    "9": "confirmed duplicate、别名或可合并实体",
    "10": "可完全依靠现有证据确定性修复",
    "11": "真实但资料不全，可直接公开并自然提示",
    "12": "需要未来联网 enrichment 或人工复核",
    "13": "确认应该隔离的脏数据",
}

PRIMARY_LABELS = {
    "2": "有招聘记录和地区，但没有可公开独立岗位",
    "4": "当前没有岗位记录",
    "1": "真实名称但缺公司所在地及公开岗位",
    "7": CATEGORY_LABELS["7"],
    "8": CATEGORY_LABELS["8"],
    "9": CATEGORY_LABELS["9"],
}

_HOST_RE = re.compile(
    r"^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$",
    re.I,
)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f�]")
_ONLY_NOISE_RE = re.compile(r"^[\W_]+$", re.UNICODE)
_SUSPECT_PUBLIC_RE = re.compile(
    r"(?:招聘|校招|社招|内推|急招|公众号|岗位|简章|扫码|邮箱投递|电话咨询)", re.I
)


def _args():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--database-url",
        default=os.environ.get(
            "DATABASE_URL", "postgresql://faymeg@127.0.0.1:55441/jobradar_local"
        ),
    )
    parser.add_argument(
        "--output-prefix",
        default=str(ROOT / "reports" / "company_public_gap_audit_20260729"),
    )
    return parser.parse_args()


def _validate_target(database_url):
    parsed = urlsplit(database_url)
    database = unquote(parsed.path.rsplit("/", 1)[-1]).strip()
    if parsed.scheme not in ("postgresql", "postgres"):
        raise SystemExit("PostgreSQL is required")
    if (parsed.hostname, parsed.port, database) != (
        "127.0.0.1",
        55441,
        "jobradar_local",
    ):
        raise SystemExit(
            "refusing audit target: expected jobradar_local at 127.0.0.1:55441"
        )


def _json(value, fallback):
    if isinstance(value, type(fallback)):
        return value
    try:
        parsed = json.loads(value or ("[]" if isinstance(fallback, list) else "{}"))
    except (TypeError, ValueError):
        return fallback
    return parsed if isinstance(parsed, type(fallback)) else fallback


def _host_like(value):
    text = str(value or "").strip().lower()
    if text.startswith("http://") or text.startswith("https://"):
        text = urlsplit(text).hostname or ""
    return bool(_HOST_RE.fullmatch(text))


def _compact_company(row):
    return {
        "companyKey": row.get("company_key"),
        "company": row.get("company"),
        "hasVerifiedActiveOpenings": bool(row.get("has_verified_active_openings")),
        "brandPriority": int(row.get("brand_priority") or 0),
        "brandPrioritySource": row.get("brand_priority_source") or "unconfigured",
        "activeOpeningCount": int(row.get("active_opening_count") or 0),
        "companyQualityScore": float(row.get("company_quality_score") or 0),
        "officialSourceReliability": float(
            row.get("official_source_reliability") or 0),
        "lastVerifiedAt": str(row.get("last_verified_at") or ""),
        "finalSortReason": row.get("final_sort_reason") or "",
        "companyLocation": row.get("company_location") or "",
        "recruitmentRegions": row.get("recruitment_regions") or [],
        "summarySource": row.get("summary_source") or "",
        "lastUpdated": str(row.get("last_updated") or ""),
    }


def _compact_job(row):
    return {
        "jobId": row.get("job_id"),
        "company": row.get("company"),
        "position": row.get("position"),
        "location": row.get("location") or "",
        "deadlineStatus": row.get("deadline_status") or "UNKNOWN",
        "informationCompleteness": int(row.get("information_completeness") or 0),
        "sourceReliability": row.get("source_reliability") or "",
        "directApplyAvailable": bool(row.get("direct_apply_available")),
        "openingQuality": row.get("opening_quality") or "",
        "lastChangedAt": str(row.get("last_change_at") or ""),
    }


def _load_company_rows(connection, store):
    cte = store._employer_catalog_cte(hybrid=True)
    public_predicate = " AND ".join(
        store._public_company_predicates("e", jobs_alias="jobs")
    )
    sql = cte + r""",
    raw_company_facts AS (
      SELECT company_key(company) AS employer_id,
             COUNT(*) AS raw_job_count,
             COUNT(*) FILTER (WHERE COALESCE(deadline_status,'UNKNOWN')
                                    NOT IN ('EXPIRED','OFFICIAL_CLOSED')) AS raw_active_job_count,
             COUNT(*) FILTER (WHERE TRIM(COALESCE(requirements,''))<>'') AS requirements_count,
             COUNT(*) FILTER (WHERE TRIM(COALESCE(apply_url,''))<>''
                                OR TRIM(COALESCE(notice_url,''))<>'') AS apply_evidence_count,
             COUNT(DISTINCT NULLIF(TRIM(industry),'')) AS industry_value_count,
             MIN(NULLIF(TRIM(industry),'')) AS deterministic_industry,
             COUNT(DISTINCT NULLIF(TRIM(company_nature),'')) AS nature_value_count,
             MIN(NULLIF(TRIM(company_nature),'')) AS deterministic_nature,
             MAX(last_change_at) AS raw_last_changed_at
        FROM jobs
       WHERE TRIM(COALESCE(company,''))<>''
       GROUP BY company_key(company)
    ), source_evidence AS (
      SELECT company_id,
             COUNT(*) AS evidence_count,
             COUNT(*) FILTER (WHERE evidence_url ~* '^https?://') AS evidence_url_count,
             MAX(last_seen_at) AS evidence_last_seen_at
        FROM company_source_evidence GROUP BY company_id
    ), registry AS (
      SELECT company_id,COUNT(*) AS registry_count,
             COUNT(*) FILTER (WHERE review_status='verified') AS verified_source_count,
             COUNT(*) FILTER (WHERE review_status='verified'
                                AND TRIM(COALESCE(ats_type,''))<>'') AS verified_ats_count,
             MAX(verified_at) AS registry_verified_at
        FROM company_source_registry GROUP BY company_id
    ), aliases AS (
      SELECT employer_id,COUNT(*) AS alias_count,
             COUNT(*) FILTER (WHERE mapping_status='CONFIRMED') AS confirmed_alias_count
        FROM employer_aliases GROUP BY employer_id
    )
    SELECT e.employer_id,e.canonical_name,e.official_domain,e.industry,e.ownership_type,
           e.country,e.province,e.city,e.employer_status,e.mapping_status,
           e.public_quality_status,e.public_quality_reasons,e.public_quality_rule_version,
           e.public_quality_evidence,e.public_quality_updated_at,e.company_location,
           e.company_location_type,e.company_location_source,e.company_location_verified_at,
           e.recruitment_regions,e.updated_at,
           COALESCE(jobs.visible_job_count,0) AS visible_job_count,
           COALESCE(jobs.active_job_count,0) AS active_job_count,
           COALESCE(jobs.historical_job_count,0) AS historical_job_count,
           jobs.last_updated,
           COALESCE(raw.raw_job_count,0) AS raw_job_count,
           COALESCE(raw.raw_active_job_count,0) AS raw_active_job_count,
           COALESCE(raw.requirements_count,0) AS requirements_count,
           COALESCE(raw.apply_evidence_count,0) AS apply_evidence_count,
           COALESCE(raw.industry_value_count,0) AS industry_value_count,
           raw.deterministic_industry,
           COALESCE(raw.nature_value_count,0) AS nature_value_count,
           raw.deterministic_nature,raw.raw_last_changed_at,
           assets.identity_status,assets.official_source_status,assets.detected_ats_type,
           assets.best_evidence_url,assets.best_evidence_domain,
           COALESCE(assets.recruitment_record_count,0) AS recruitment_record_count,
           COALESCE(assets.active_recruitment_count,0) AS active_recruitment_count,
           COALESCE(assets.current_open_job_count,0) AS source_open_job_count,
           assets.last_seen_at AS source_last_seen_at,
           COALESCE(ev.evidence_count,0) AS evidence_count,
           COALESCE(ev.evidence_url_count,0) AS evidence_url_count,
           ev.evidence_last_seen_at,
           COALESCE(reg.registry_count,0) AS registry_count,
           COALESCE(reg.verified_source_count,0) AS verified_source_count,
           COALESCE(reg.verified_ats_count,0) AS verified_ats_count,
           reg.registry_verified_at,
           COALESCE(al.alias_count,0) AS alias_count,
           COALESCE(al.confirmed_alias_count,0) AS confirmed_alias_count,
           summaries.summary_text,summaries.summary_source,summaries.source_url,
           summaries.confidence AS summary_confidence,
           summaries.verification_status AS summary_verification_status,
           summaries.last_verified_at AS summary_last_verified_at,
           CASE WHEN """ + public_predicate + """ THEN 1 ELSE 0 END AS is_current_public
      FROM employer_entities e
      LEFT JOIN company_job_aggregates jobs ON jobs.employer_id=e.employer_id
      LEFT JOIN raw_company_facts raw ON raw.employer_id=e.employer_id
      LEFT JOIN company_source_assets assets ON assets.company_id=e.employer_id
      LEFT JOIN source_evidence ev ON ev.company_id=e.employer_id
      LEFT JOIN registry reg ON reg.company_id=e.employer_id
      LEFT JOIN aliases al ON al.employer_id=e.employer_id
      LEFT JOIN company_public_summaries summaries ON summaries.company_key=e.employer_id
     ORDER BY e.employer_id"""
    return [dict(row) for row in connection.execute(sql).fetchall()]


def _classify(row):
    name = str(row.get("canonical_name") or "").strip()
    reasons = set(_json(row.get("public_quality_reasons"), []))
    recruitment_regions = _json(row.get("recruitment_regions"), [])
    internal = bool(
        reasons.intersection({"NAME_UUID", "NAME_INTERNAL_ID", "NAME_URL", "NAME_EMAIL"})
    )
    duplicate = row.get("public_quality_status") == "IDENTITY_CONFLICT"
    invalid = bool(
        row.get("public_quality_status") == "INVALID_PLACEHOLDER"
        or _CONTROL_RE.search(name)
        or _ONLY_NOISE_RE.fullmatch(name)
        or len(name) < 2
    ) and not internal
    readable = not (internal or invalid or duplicate)
    identity_evidence = bool(
        row.get("identity_status") == "source_backed"
        or row.get("evidence_count")
        or row.get("raw_job_count")
        or row.get("alias_count")
    )
    has_location = bool(
        str(row.get("company_location") or "").strip()
        and row.get("company_location_type") in ("HEADQUARTERS", "REGISTERED_OFFICE")
        and str(row.get("company_location_source") or "").strip()
    )
    has_real_summary = bool(
        str(row.get("summary_text") or "").strip()
        and row.get("summary_source") != "verified_catalog_facts"
    )
    official_source = bool(
        row.get("verified_source_count")
        or row.get("verified_ats_count")
        or str(row.get("detected_ats_type") or "").strip().lower()
        not in ("", "unknown", "none", "unresolved")
        or (
            row.get("official_source_status") in ("verified", "ats_candidate", "link_candidate")
            and (
                _host_like(row.get("official_domain"))
                or _host_like(row.get("best_evidence_domain"))
                or str(row.get("best_evidence_url") or "").startswith(("http://", "https://"))
            )
        )
    )
    raw_only = bool(identity_evidence and not official_source)
    deterministic_repair = bool(
        (not str(row.get("industry") or "").strip()
         and row.get("industry_value_count") == 1
         and str(row.get("deterministic_industry") or "").strip())
        or (not str(row.get("ownership_type") or "").strip()
            and row.get("nature_value_count") == 1
            and str(row.get("deterministic_nature") or "").strip())
    )
    isolate = bool(internal or invalid or duplicate or not identity_evidence)
    direct_publish = bool(readable and identity_evidence and not isolate)
    needs_future = bool(direct_publish and (not has_location or not has_real_summary))
    raw_active = int(row.get("raw_active_job_count") or 0)
    raw_total = int(row.get("raw_job_count") or 0)
    flags = {
        "1": readable and not has_location,
        "2": readable and raw_active > 0 and bool(recruitment_regions) and not has_location,
        "3": not has_real_summary,
        "4": raw_active == 0,
        "5": official_source,
        "6": raw_only,
        "7": internal,
        "8": invalid,
        "9": duplicate,
        "10": deterministic_repair,
        "11": direct_publish,
        "12": needs_future,
        "13": isolate,
    }
    if internal:
        primary = "7"
    elif duplicate:
        primary = "9"
    elif invalid or not identity_evidence:
        primary = "8"
    elif raw_active > 0 and recruitment_regions:
        primary = "2"
    elif raw_total == 0:
        primary = "4"
    else:
        primary = "1"
    if isolate:
        proposed_tier = "Q"
    elif int(row.get("active_job_count") or 0) > 0 and has_location and has_real_summary:
        proposed_tier = "A"
    elif raw_active > 0 or int(row.get("active_job_count") or 0) > 0:
        proposed_tier = "B"
    else:
        proposed_tier = "C"
    return {
        "name": name,
        "reasons": sorted(reasons),
        "recruitmentRegions": recruitment_regions,
        "identityEvidence": identity_evidence,
        "hasCompanyLocation": has_location,
        "hasRealSummary": has_real_summary,
        "officialSource": official_source,
        "flags": flags,
        "primary": primary,
        "proposedTier": proposed_tier,
    }


def _sample(row, assessment):
    return {
        "companyKey": row["employer_id"],
        "company": assessment["name"],
        "primaryReason": assessment["primary"],
        "primaryReasonLabel": PRIMARY_LABELS[assessment["primary"]],
        "crossReasons": [key for key, enabled in assessment["flags"].items() if enabled],
        "currentPublicJobs": int(row.get("active_job_count") or 0),
        "rawActiveJobs": int(row.get("raw_active_job_count") or 0),
        "rawJobs": int(row.get("raw_job_count") or 0),
        "recruitmentRegions": assessment["recruitmentRegions"][:8],
        "officialDomain": row.get("official_domain") or "",
        "sourceStatus": row.get("official_source_status") or "",
        "evidenceCount": int(row.get("evidence_count") or 0),
        "proposedTier": assessment["proposedTier"],
    }


def _public_anomalies(rows):
    groups = collections.defaultdict(list)
    for row in rows:
        name = re.sub(r"[\s（）()·•\-—_]+", "", str(row["canonical_name"])).casefold()
        groups[name].append(row)
    anomalies = []
    for row in rows:
        name = str(row["canonical_name"] or "").strip()
        reasons = []
        if len(name) <= 2:
            reasons.append("name_too_short_review")
        if _CONTROL_RE.search(name) or _ONLY_NOISE_RE.fullmatch(name):
            reasons.append("invalid_characters")
        if _SUSPECT_PUBLIC_RE.search(name):
            reasons.append("recruitment_label_in_company_name")
        if len(groups[re.sub(r"[\s（）()·•\-—_]+", "", name).casefold()]) > 1:
            reasons.append("normalized_duplicate_cluster")
        domain = str(row.get("official_domain") or "").strip()
        if domain and not _host_like(domain):
            reasons.append("non_domain_official_domain")
        if reasons:
            anomalies.append({
                "companyKey": row["employer_id"],
                "company": name,
                "reasons": reasons,
                "activeJobCount": int(row.get("active_job_count") or 0),
                "officialDomain": domain,
            })
    return anomalies[:100]


def _matrix(hidden):
    matrix = {}
    for left in CATEGORY_LABELS:
        matrix[left] = {}
        for right in CATEGORY_LABELS:
            matrix[left][right] = sum(
                1
                for _, assessment in hidden
                if assessment["flags"][left] and assessment["flags"][right]
            )
    return matrix


def _render_markdown(report):
    lines = [
        "# Company public gap audit - 2026-07-29",
        "",
        "> Read-only audit. No mutation, migration, enrichment, or production action was performed.",
        "",
        "## Baseline",
        "",
        f"- Database: `{report['database']['database']}@{report['database']['host']}:{report['database']['port']}` (read-only transaction)",
        f"- Git branch / HEAD: `{report['git']['branch']}` / `{report['git']['head']}`",
        f"- Canonical companies: **{report['totals']['canonicalCompanyTotal']:,}**",
        f"- Current public companies: **{report['totals']['publicCompanyTotal']:,}**",
        f"- Current hidden companies: **{report['totals']['hiddenCompanyTotal']:,}**",
        f"- Hybrid public jobs: **{report['totals']['hybridJobTotal']:,}**",
        "",
        "The public total is computed with the live production CTE and public gate, not inferred from the summary cache.",
        "",
        "## Decision totals",
        "",
        f"- Immediately deterministic repair candidates: **{report['decisionTotals']['deterministicRepair']:,}**",
        f"- Restorable without factual repair (tier/state backfill only): **{report['decisionTotals']['restorableWithoutRepair']:,}**",
        f"- Require later enrichment/review but may publish with natural missing-data copy: **{report['decisionTotals']['needsLaterCompletion']:,}**",
        f"- Confirmed quarantine candidates: **{report['decisionTotals']['quarantine']:,}**",
        f"- Evidence-derived projected public total: **{report['decisionTotals']['projectedPublicTotal']:,}**",
        "",
        "## Mutually exclusive primary blocker",
        "",
        "| Code | Primary blocker | Count |",
        "|---|---|---:|",
    ]
    for code, count in report["primaryReasons"].items():
        lines.append(f"| {code} | {PRIMARY_LABELS[code]} | {count:,} |")
    lines += [
        "",
        "Codes 1-6 describe observed gaps/evidence and overlap. Codes 7-13 also express governance outcomes. The primary blocker above uses precedence 7, 9, 8, 2, 4, 1 and sums exactly to the hidden total.",
        "",
        "## Category counts",
        "",
        "| Code | Category | Count |",
        "|---|---|---:|",
    ]
    for code, label in CATEGORY_LABELS.items():
        lines.append(f"| {code} | {label} | {report['categoryCounts'][code]:,} |")
    lines += ["", "## Cross matrix", "", "Each cell is the intersection count for the two category flags.", ""]
    headers = list(CATEGORY_LABELS)
    lines.append("| |" + "|".join(headers) + "|")
    lines.append("|---|" + "|".join("---:" for _ in headers) + "|")
    for left in headers:
        lines.append(
            f"| {left} |" + "|".join(str(report["crossMatrix"][left][right]) for right in headers) + "|"
        )
    lines += [
        "",
        "## Proposed tiers",
        "",
        "| Tier | Evidence rule | Count |",
        "|---|---|---:|",
        f"| A | Reliable identity, active public jobs, verified location and sourced company introduction | {report['proposedTiers'].get('A', 0):,} |",
        f"| B | Reliable identity with current recruitment/job evidence; profile may be incomplete | {report['proposedTiers'].get('B', 0):,} |",
        f"| C | Reliable identity, currently no public job or sparse profile | {report['proposedTiers'].get('C', 0):,} |",
        f"| Q | Technical identifier, invalid placeholder, confirmed identity conflict, or no identity evidence | {report['proposedTiers'].get('Q', 0):,} |",
        "",
        "No recruitment region is promoted to a company headquarters/registered-office field. Unknown location and introduction remain explicit missing facts.",
        "",
        "## Hidden company sample (top 100)",
        "",
        "Ranked by quarantine safety, raw active-job evidence, source evidence and recency. Internal IDs are included only in this governance report.",
        "",
        "| # | Company | Public jobs | Raw active | Tier | Primary blocker | Source evidence |",
        "|---:|---|---:|---:|---|---|---:|",
    ]
    for index, row in enumerate(report["hiddenTop100"], 1):
        lines.append(
            f"| {index} | {row['company']} | {row['currentPublicJobs']} | {row['rawActiveJobs']} | {row['proposedTier']} | {row['primaryReason']}: {row['primaryReasonLabel']} | {row['evidenceCount']} |"
        )
    lines += [
        "",
        "## Current public anomalies",
        "",
        "These are review candidates, not automatically confirmed duplicates.",
        "",
        "| Company | Reasons | Active jobs | Official-domain field |",
        "|---|---|---:|---|",
    ]
    for row in report["publicAnomalies"]:
        lines.append(
            f"| {row['company']} | {', '.join(row['reasons'])} | {row['activeJobCount']} | {row['officialDomain']} |"
        )
    lines += [
        "",
        "## Company top 50 comparison",
        "",
        "Before: canonical company name ascending, then company key. After: current verified Hybrid public recruitment always outranks brand recognition; brand priority comes only from the maintained audit table.",
        "",
        "### Before",
        "",
        "| # | Company | Brand | Verified active | Quality | Final reason |",
        "|---:|---|---:|---:|---:|---|",
    ]
    for index, row in enumerate(report["companyTop50Before"], 1):
        lines.append(
            f"| {index} | {row['company']} | {row['brandPriority']} | {row['activeOpeningCount']} | {row['companyQualityScore']:g} | name ASC (previous rule) |"
        )
    lines += [
        "",
        "### After",
        "",
        "| # | Company | Brand | Verified active | Quality | Source reliability | Final reason |",
        "|---:|---|---:|---:|---:|---:|---|",
    ]
    for index, row in enumerate(report["companyTop50After"], 1):
        lines.append(
            f"| {index} | {row['company']} | {row['brandPriority']} | {row['activeOpeningCount']} | {row['companyQualityScore']:g} | {row['officialSourceReliability']:g} | {row['finalSortReason']} |"
        )
    lines += [
        "",
        "## Current job top 50",
        "",
        "Current default basis: information completeness, verified opening, last change time, apply-link presence, job id. It does not diversify companies and does not include explicit company-profile quality.",
        "",
        "| # | Company | Position | Completeness | Source | Status |",
        "|---:|---|---|---:|---|---|",
    ]
    for index, row in enumerate(report["currentJobTop50"], 1):
        lines.append(
            f"| {index} | {row['company']} | {row['position']} | {row['informationCompleteness']} | {row['sourceReliability']} | {row['deadlineStatus']} |"
        )
    lines += [
        "",
        "## Implementation decision",
        "",
        "Publish A/B/C through one shared predicate for list, detail, search, watch, filters and totals; quarantine Q without deleting canonical rows. Backfill only deterministic, source-recorded fields. Missing company location, introduction, industry, ownership and size remain visibly unknown until stronger evidence exists.",
        "",
    ]
    return "\n".join(lines)


def main():
    args = _args()
    _validate_target(args.database_url)
    read_only_url = args.database_url + (
        "&" if "?" in args.database_url else "?"
    ) + "options=-c%20default_transaction_read_only%3Don"
    os.environ["DATABASE_BACKEND"] = "postgresql"
    os.environ["DATABASE_URL"] = read_only_url
    os.environ.setdefault("DB_POOL_MIN_SIZE", "1")
    os.environ.setdefault("DB_POOL_MAX_SIZE", "2")
    # The connection URL owns the PostgreSQL options so every connection used
    # by production query helpers remains read-only for the entire audit.
    os.environ["DB_STATEMENT_TIMEOUT"] = "0"

    import db
    import store

    connection = store.conn()
    try:
        connection.execute("SET TRANSACTION READ ONLY")
        identity = dict(connection.execute(
            "SELECT current_database() AS database,inet_server_addr()::text AS host,"
            "inet_server_port() AS port,current_setting('transaction_read_only') AS read_only"
        ).fetchone())
        if not (
            identity.get("database") == "jobradar_local"
            and identity.get("host") in ("127.0.0.1", "127.0.0.1/32")
            and identity.get("port") == 55441
            and identity.get("read_only") == "on"
        ):
            raise RuntimeError(f"database identity/read-only check failed: {identity}")
        company_rows = _load_company_rows(connection, store)
        frozen_counts = {
            table: int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            for table in (
                "jobs",
                "employer_entities",
                "fusion_canonical_jobs",
                "job_source_records",
            )
        }
    finally:
        connection.close()

    assessed = [(row, _classify(row)) for row in company_rows]
    hidden = [(row, assessment) for row, assessment in assessed if not row["is_current_public"]]
    public = [row for row, _ in assessed if row["is_current_public"]]
    if len(company_rows) != 9771 or len(public) != 3084 or len(hidden) != 6687:
        raise RuntimeError(
            f"authoritative baseline mismatch: canonical={len(company_rows)} "
            f"public={len(public)} hidden={len(hidden)}"
        )

    category_counts = {
        key: sum(1 for _, assessment in hidden if assessment["flags"][key])
        for key in CATEGORY_LABELS
    }
    primary_counts = collections.Counter(assessment["primary"] for _, assessment in hidden)
    tier_counts = collections.Counter(assessment["proposedTier"] for _, assessment in assessed)
    hidden_ranked = sorted(
        hidden,
        key=lambda pair: (
            pair[1]["proposedTier"] == "Q",
            -int(pair[0].get("raw_active_job_count") or 0),
            -int(pair[0].get("active_recruitment_count") or 0),
            -int(pair[0].get("evidence_count") or 0),
            pair[1]["name"].casefold(),
        ),
    )

    company_top_before, company_total, _, _ = store.list_companies(
        "", page=1, page_size=50, sort="name", hybrid=True
    )
    company_top_after, company_total_after, _, _ = store.list_companies(
        "", page=1, page_size=50, sort="quality", hybrid=True
    )
    if company_total_after != company_total:
        raise RuntimeError(
            f"company sorting changed total: before={company_total} after={company_total_after}")
    job_top, job_total, _, _ = store.search_job_opportunities(
        {}, page=1, page_size=50, hybrid=True
    )
    branch = subprocess.check_output(
        ["git", "branch", "--show-current"], cwd=ROOT, text=True
    ).strip()
    head = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
    ).strip()
    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat()
    restorable = sum(
        1 for _, assessment in hidden
        if assessment["proposedTier"] in ("A", "B", "C")
    )
    report = {
        "generatedAt": now,
        "auditMode": "read_only",
        "database": identity,
        "git": {"branch": branch, "head": head},
        "frozenTableCounts": frozen_counts,
        "totals": {
            "canonicalCompanyTotal": len(company_rows),
            "publicCompanyTotal": len(public),
            "hiddenCompanyTotal": len(hidden),
            "highQualityCompanyTotal": sum(
                1 for _, assessment in assessed if assessment["proposedTier"] in ("A", "B")
            ),
            "hybridJobTotal": int(job_total),
        },
        "decisionTotals": {
            "deterministicRepair": category_counts["10"],
            "restorableWithoutRepair": restorable,
            "needsLaterCompletion": category_counts["12"],
            "quarantine": category_counts["13"],
            "projectedPublicTotal": len(company_rows) - category_counts["13"],
        },
        "primaryReasons": {
            key: int(primary_counts.get(key, 0))
            for key in ("2", "4", "1", "7", "8", "9")
            if primary_counts.get(key, 0)
        },
        "categoryLabels": CATEGORY_LABELS,
        "categoryCounts": category_counts,
        "crossMatrix": _matrix(hidden),
        "proposedTiers": dict(sorted(tier_counts.items())),
        "hiddenTop100": [_sample(row, assessment) for row, assessment in hidden_ranked[:100]],
        "publicAnomalies": _public_anomalies(public),
        "companyOrderingBefore": [
            "canonical_name ASC", "employer_id ASC"
        ],
        "companyOrderingAfter": [
            "has_verified_active_openings DESC",
            "brand_priority DESC",
            "company_quality_score DESC",
            "active_opening_count DESC",
            "official_source_reliability DESC",
            "last_verified_at DESC",
        ],
        "companyTop50Before": [
            _compact_company(row) for row in company_top_before],
        "companyTop50After": [
            _compact_company(row) for row in company_top_after],
        "currentJobOrdering": [
            "information_completeness DESC",
            "verified opening first",
            "last_change_at DESC",
            "direct apply link first",
            "job_id ASC",
        ],
        "currentJobTop50": [_compact_job(row) for row in job_top],
        "queryTotals": {"company": int(company_total), "job": int(job_total)},
    }

    prefix = Path(args.output_prefix)
    prefix.parent.mkdir(parents=True, exist_ok=True)
    prefix.with_suffix(".json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    prefix.with_suffix(".md").write_text(_render_markdown(report), encoding="utf-8")
    print(json.dumps({
        "status": "PASS",
        "database": identity,
        "totals": report["totals"],
        "decisionTotals": report["decisionTotals"],
        "outputs": [str(prefix.with_suffix(".md")), str(prefix.with_suffix(".json"))],
    }, ensure_ascii=False, indent=2))
    db.close_pool()


if __name__ == "__main__":
    main()
