"""Full-catalog duplicate, split and public-uniqueness audit."""

from __future__ import annotations

import json
import re
import unicodedata
from collections import defaultdict

import store
import public_contracts
import opening_normalization


_WS = re.compile(r"\s+")


def _norm(value):
    return _WS.sub(" ", unicodedata.normalize("NFKC", str(value or "")).strip()).casefold()


def _cohort(value):
    years = []
    for token in re.findall(r"(?:19|20)?\d{2}", str(value or "")):
        year = int(token)
        if year < 100:
            year += 2000
        if 2020 <= year <= 2035:
            years.append(str(year))
    return ",".join(sorted(set(years)))


def _location(value):
    parts = []
    for part in re.split(r"[/、,，;；|｜\n]+", str(value or "")):
        part = public_contracts.normalize_location_alias(part)
        if part and part not in parts:
            parts.append(part)
    return ",".join(sorted(parts))


def _apply(value):
    return store.canonical_job_url(str(value or "").strip()).casefold()


def _groups(rows, fields):
    grouped = defaultdict(list)
    for row in rows:
        key = tuple(row.get(field, "") for field in fields)
        if all(str(value or "").strip() for value in key):
            grouped[key].append(row)
    return {key: values for key, values in grouped.items() if len(values) > 1}


def run(connection=None):
    """Return a machine-readable whole-database audit without mutating data."""
    own = connection is None
    c = connection or store.conn()
    try:
        raw_jobs = [dict(row) for row in c.execute(
            """SELECT job_id,company,position,location,record_kind,recruit_status,
                      jiebie_years,apply_url,requirements,position_is_multi_scope,
                      position_is_single,data_quality FROM jobs ORDER BY job_id"""
        ).fetchall()]
        jobs = []
        for row in raw_jobs:
            item = dict(row)
            item.update({
                "company_id": store.company_key(row.get("company") or ""),
                "normalized_job_title": _norm(row.get("position")),
                "normalized_location": _location(row.get("location")),
                "normalized_recruitment_type": _norm(row.get("record_kind") or row.get("recruit_status")),
                "normalized_graduation_cohort": _cohort(row.get("jiebie_years")),
                "apply_url_key": _apply(row.get("apply_url")),
            })
            jobs.append(item)
        field_combinations = {
            "company_title_location_type_cohort": (
                "company_id", "normalized_job_title", "normalized_location",
                "normalized_recruitment_type", "normalized_graduation_cohort"),
            "company_title_location_apply": (
                "company_id", "normalized_job_title", "normalized_location", "apply_url_key"),
        }
        duplicate_groups = {}
        samples = {}
        impacted_companies = set()
        for name, fields in field_combinations.items():
            groups = _groups(jobs, fields)
            duplicate_groups[name] = {
                "groups": len(groups),
                "rows": sum(len(values) for values in groups.values()),
                "extraRows": sum(len(values) - 1 for values in groups.values()),
            }
            for key, values in groups.items():
                impacted_companies.update(item["company_id"] for item in values)
            samples[name] = [
                {"key": list(key), "jobIds": [item["job_id"] for item in values[:8]],
                 "companies": sorted({item.get("company") or "" for item in values})}
                for key, values in list(groups.items())[:10]
            ]
        complete = _groups(jobs, (
            "company_id", "normalized_job_title", "normalized_location",
            "normalized_recruitment_type", "normalized_graduation_cohort", "apply_url_key"))
        duplicate_groups["complete_duplicate"] = {
            "groups": len(complete), "rows": sum(len(v) for v in complete.values()),
            "extraRows": sum(len(v) - 1 for v in complete.values()),
        }

        all_source_count = int(c.execute("SELECT COUNT(*) FROM job_source_records").fetchone()[0] or 0)
        source_rows = [dict(row) for row in c.execute(
            """SELECT source_id,job_id,source_record_key FROM job_source_records
               WHERE COALESCE(source_record_key,'')<>''"""
        ).fetchall()]
        source_groups = _groups(source_rows, ("source_id", "source_record_key"))
        duplicate_groups["source_record_key"] = {
            "groups": len(source_groups), "rows": sum(len(v) for v in source_groups.values()),
            "extraRows": sum(len(v) - 1 for v in source_groups.values()),
        }

        canonical_rows = [dict(row) for row in c.execute(
            """SELECT fsr.canonical_job_id,fsr.source_id,fsr.match_type,
                      raw.raw_record_id,jsr.job_id
                 FROM fusion_source_job_record fsr
                 LEFT JOIN raw_job_source_record raw ON raw.raw_record_id=fsr.raw_record_id
                 LEFT JOIN job_source_records jsr
                   ON jsr.source_id=raw.source_id
                  AND COALESCE(jsr.import_batch_id,'')=COALESCE(raw.batch_id,'')
                  AND jsr.source_row_number=raw.row_number
                WHERE fsr.canonical_job_id IS NOT NULL"""
        ).fetchall()]
        confirmed = {"EXACT_MATCH", "HIGH_CONFIDENCE"}
        by_canonical = defaultdict(list)
        for row in canonical_rows:
            by_canonical[row["canonical_job_id"]].append(row)
        confirmed_groups = {
            key: values for key, values in by_canonical.items()
            if len({item.get("source_id") for item in values}) > 1
            and any(item.get("match_type") in confirmed for item in values)
        }
        possible = sum(1 for row in canonical_rows if row.get("match_type") == "POSSIBLE_MATCH")
        production_dupes = [dict(row) for row in c.execute(
            """SELECT production_job_id,COUNT(*) n FROM fusion_canonical_jobs
               WHERE COALESCE(production_job_id,'')<>''
               GROUP BY production_job_id HAVING COUNT(*)>1"""
        ).fetchall()]
        openings = [dict(row) for row in c.execute(
            """SELECT opening_id,parent_job_id,review_status,position,duplicate_key
                 FROM job_openings"""
        ).fetchall()]
        child_counts = defaultdict(int)
        for opening in openings:
            if opening.get("review_status") in ("structured", "verified") and _norm(opening.get("position")):
                child_counts[opening.get("parent_job_id")] += 1
        multi_scope = [row for row in jobs if int(row.get("position_is_multi_scope") or 0) == 1
                       or (not row.get("position_is_multi_scope") and
                           opening_normalization.is_explicit_multi_position_scope(row.get("position") or ""))]
        split_after = sum(child_counts.values())
        catalog_before = store.get_job_catalog_stats(hybrid=False)
        catalog_after = store.get_job_catalog_stats(hybrid=True)
        catalog_consistency = store.get_catalog_consistency_audit()
        detail_rows = c.execute(
            store._opportunity_cte(hybrid=True) + """ SELECT company_key(company) AS company_id,
                COUNT(*) AS rows,COUNT(DISTINCT job_id) AS unique_rows
              FROM opportunities
             WHERE COALESCE(deadline_status,'UNKNOWN') IN
                   ('OPEN','CLOSING_SOON','DUE_TODAY','ROLLING','UNKNOWN')
               AND TRIM(COALESCE(company,''))<>''
             GROUP BY company_key(company)"""
        ).fetchall()
        detail_duplicate_companies = [dict(row) for row in detail_rows
                                      if int(row["rows"] or 0) != int(row["unique_rows"] or 0)]
        return {
            "generatedAt": store.now_iso(),
            "database": dict(c.execute("SELECT current_database() database,inet_server_port() port").fetchone()),
            "rows": {"jobs": len(jobs), "jobOpenings": len(openings),
                     "sourceRecords": all_source_count, "sourceRecordsWithStableKey": len(source_rows),
                     "fusionRecords": len(canonical_rows)},
            "duplicateGroups": duplicate_groups,
            "affectedCompanyCount": len(impacted_companies),
            "confirmedCrossSourceDuplicateCount": len(confirmed_groups),
            "possibleMatchCount": possible,
            "multiDirectionCollectionCount": len(multi_scope),
            "split": {"beforeMultiScopeParents": len(multi_scope),
                      "afterStructuredOpenings": split_after,
                      "parentsWithPublishedSplits": sum(1 for key in child_counts if child_counts[key])},
            "canonicalProductionDuplicateGroups": production_dupes,
            "publicUniqueJobs": {
                "before": int(catalog_before.get("visibleRows") or 0),
                "after": int(catalog_after.get("visibleRows") or 0),
                "confirmedReduction": int(catalog_after.get("confirmedDuplicateReduction") or 0),
            },
            "catalogConsistency": catalog_consistency,
            "companyDetailUniqueness": {
                "companiesChecked": len(detail_rows),
                "duplicateCompanies": len(detail_duplicate_companies),
                "duplicateRows": sum(int(row["rows"] or 0) - int(row["unique_rows"] or 0)
                                     for row in detail_duplicate_companies),
                "companyJobCountEqualsUniquePublicJobs": not detail_duplicate_companies,
            },
            "samples": samples,
            "classification": {
                "complete_duplicate": "same company/title/location/type/cohort/apply key; retain one public row",
                "confirmed_cross_source": "same canonical job with >=2 source IDs and confirmed match",
                "possible_match": "review queue only; never force merge",
                "multi_direction_collection": "direction list or collection without independent evidence; retain as collection",
                "split": "only structured/verified openings are public children",
            },
        }
    finally:
        if own:
            c.close()


def write_report(path, connection=None):
    report = run(connection)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2, default=str)
        handle.write("\n")
    return report
