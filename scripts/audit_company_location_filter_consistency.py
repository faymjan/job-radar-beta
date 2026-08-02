#!/usr/bin/env python3
"""Read-only public company location/display/filter consistency audit."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

import location_terms  # noqa: E402
import public_contracts  # noqa: E402
import store  # noqa: E402


_INTERNAL_TOKEN = re.compile(r"(?<![A-Za-z0-9])opt[A-Za-z0-9]{6,}(?![A-Za-z0-9])")


def _ref(value: object) -> str:
    return hashlib.sha256(str(value or "").encode("utf-8")).hexdigest()[:12]


def _catalog_rows():
    connection = store.conn()
    try:
        cte = store._employer_catalog_cte()
        public_where = " AND ".join(
            store._public_company_predicates("e", jobs_alias="jobs"))
        companies = connection.execute(cte + """ SELECT e.employer_id,
                   e.recruitment_regions,jobs.locations
            FROM employer_entities e
            LEFT JOIN company_job_aggregates jobs ON jobs.employer_id=e.employer_id
            WHERE """ + public_where + " ORDER BY e.employer_id").fetchall()
        raw_locations = connection.execute(cte + """ SELECT
                   company_key(cj.company) AS employer_id,cj.location,
                   COALESCE(jt.location_zh,'') AS location_zh
              FROM company_jobs cj
              JOIN employer_entities e
                ON e.employer_id=company_key(cj.company)
              LEFT JOIN company_job_aggregates jobs
                ON jobs.employer_id=e.employer_id
              LEFT JOIN job_translations jt ON jt.job_id=cj.job_id
             WHERE """ + public_where).fetchall()
        indexed_rows = []
        if store._location_terms_index_available(connection):
            indexed_rows = connection.execute(cte + """ SELECT DISTINCT
                       location_filter.location_term,
                       company_key(cj.company) AS employer_id
                  FROM company_jobs cj
                  JOIN job_location_terms location_filter
                    ON location_filter.job_id=cj.job_id
                  JOIN employer_entities e
                    ON e.employer_id=company_key(cj.company)
                  LEFT JOIN company_job_aggregates jobs
                    ON jobs.employer_id=e.employer_id
                 WHERE """ + public_where).fetchall()
    finally:
        connection.close()
    return companies, raw_locations, indexed_rows


def _sample(company_key: str, location: str, reason: str):
    return {"companyRef": _ref(company_key), "location": location, "reason": reason}


def audit():
    company_rows, raw_rows, indexed_rows = _catalog_rows()
    reported_total = len(company_rows)
    displayed_by_company = {}
    visible_pairs = []
    internal_tokens = []
    for item in company_rows:
        key = str(item["employer_id"] or "")
        locations = store._public_recruitment_regions(
            item["recruitment_regions"], item["locations"])
        displayed_by_company[key] = set(locations)
        for location in locations:
            visible_pairs.append((key, location))
            if _INTERNAL_TOKEN.search(location):
                internal_tokens.append(_sample(key, location, "internal_token"))

    location_values = sorted({location for _, location in visible_pairs})
    indexed_by_term = {}
    for row in indexed_rows:
        indexed_by_term.setdefault(str(row["location_term"]), set()).add(
            str(row["employer_id"]))
    raw_by_company = {}
    for row in raw_rows:
        raw_by_company.setdefault(str(row["employer_id"]), []).extend((
            str(row["location"] or ""), str(row["location_zh"] or "")))
    matched_by_location = {}
    filter_totals = {}
    filter_total_mismatches = []
    displayed_but_unfilterable = []
    filter_hit_not_displayed = []
    filter_hit_without_visible_equivalent = []
    for location in location_values:
        terms = location_terms.expand_location_filter(location)
        if location_terms.all_terms_are_indexed(terms) and indexed_rows:
            matched = set().union(*(indexed_by_term.get(term, set()) for term in terms))
        else:
            matched = {
                key for key, values in raw_by_company.items()
                if any(term in value for term in terms for value in values)
            }
        total = len(matched)
        matched_by_location[location] = matched
        filter_totals[location] = total
    for location in location_values[:20]:
        _, api_total, _, _ = store.list_companies(
            "location-audit", recruitment_region=location,
            page=1, page_size=1, sort="name")
        total = filter_totals[location]
        if total != int(api_total or 0):
            filter_total_mismatches.append({
                "location": location, "computedTotal": total,
                "apiTotal": int(api_total or 0)})
    for key, location in visible_pairs:
        if key not in matched_by_location.get(location, set()):
            displayed_but_unfilterable.append(
                _sample(key, location, "displayed_but_not_filterable"))
    for location, keys in matched_by_location.items():
        filter_terms = set(location_terms.expand_location_filter(location))
        for key in sorted(keys):
            if location not in displayed_by_company.get(key, set()):
                filter_hit_not_displayed.append(
                    _sample(key, location, "filter_hit_not_displayed"))
                visible_terms = set().union(*(
                    set(location_terms.expand_location_filter(value))
                    for value in displayed_by_company.get(key, set())
                )) if displayed_by_company.get(key) else set()
                if not filter_terms.intersection(visible_terms):
                    filter_hit_without_visible_equivalent.append(
                        _sample(key, location, "filter_hit_without_visible_equivalent"))

    multi_location_omissions = []
    for key, location in visible_pairs:
        if len(displayed_by_company.get(key, set())) > 1 and key not in matched_by_location.get(location, set()):
            multi_location_omissions.append(_sample(key, location, "multi_location_omission"))

    vocabulary = [province for province, _ in location_terms.LOCATION_GROUPS]
    vocabulary += [city for _, cities in location_terms.LOCATION_GROUPS for city in cities]
    mapping_failures = []
    for value in vocabulary:
        expanded = location_terms.expand_location_filter(value)
        if not location_terms.all_terms_are_indexed(expanded):
            mapping_failures.append({"value": value, "expanded": list(expanded)})

    connection = store.conn()
    try:
        index_available = store._location_terms_index_available(connection)
    finally:
        connection.close()
    return {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "databaseBackend": store.db.database_backend(store.DB_PATH),
        "databaseTarget": store.db.mask_database_url(
            os.environ.get("DATABASE_URL", "")),
        "indexAvailable": index_available,
        "publicCompanyTotal": reported_total,
        "companyRowsRead": len(company_rows),
        "visibleLocationTotal": len(visible_pairs),
        "visibleLocationValueTotal": len(location_values),
        "displayedButUnfilterableCompanyCount": len({
            item["companyRef"] for item in displayed_but_unfilterable}),
        "displayedButUnfilterablePairCount": len(displayed_but_unfilterable),
        "filterHitButPageDoesNotDisplayLocationCount": len(filter_hit_not_displayed),
        "filterHitWithoutVisibleEquivalentCount": len(
            filter_hit_without_visible_equivalent),
        "provinceCityMappingFailureCount": len(mapping_failures),
        "internalLocationTokenCount": len(internal_tokens),
        "multiLocationCompanyCount": sum(
            1 for locations in displayed_by_company.values() if len(locations) > 1),
        "multiLocationOmissionCount": len(multi_location_omissions),
        "filterTotalMismatchCount": len(filter_total_mismatches),
        "apiFilterTotalProbeCount": min(20, len(location_values)),
        "filterTotalSample": dict(list(sorted(filter_totals.items()))[:20]),
        "samples": {
            "displayedButUnfilterable": displayed_but_unfilterable[:20],
            "filterHitButNotDisplayed": filter_hit_not_displayed[:20],
            "filterHitWithoutVisibleEquivalent":
                filter_hit_without_visible_equivalent[:20],
            "multiLocationOmissions": multi_location_omissions[:20],
            "internalTokens": internal_tokens[:20],
            "mappingFailures": mapping_failures[:20],
            "filterTotalMismatches": filter_total_mismatches[:20],
        },
        "hardGates": {
            "displayedButUnfilterableIsZero": not displayed_but_unfilterable,
            "multiLocationOmissionIsZero": not multi_location_omissions,
            "provinceCityMappingFailureIsZero": not mapping_failures,
            "internalLocationTokenIsZero": not internal_tokens,
            "filterTotalMatchesComputedResults": not filter_total_mismatches,
            "filterHitsHaveVisibleEquivalent": not filter_hit_without_visible_equivalent,
        },
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output",
        default=str(ROOT / ".runtime" / "reports" / "company-location-filter-consistency.json"),
    )
    args = parser.parse_args()
    report = audit()
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "output": str(output),
        "publicCompanyTotal": report["publicCompanyTotal"],
        "visibleLocationTotal": report["visibleLocationTotal"],
        "displayedButUnfilterableCompanyCount": report["displayedButUnfilterableCompanyCount"],
        "multiLocationOmissionCount": report["multiLocationOmissionCount"],
        "provinceCityMappingFailureCount": report["provinceCityMappingFailureCount"],
        "filterTotalMismatchCount": report["filterTotalMismatchCount"],
        "filterHitWithoutVisibleEquivalentCount":
            report["filterHitWithoutVisibleEquivalentCount"],
        "hardGates": report["hardGates"],
    }, ensure_ascii=False))
    return 0 if all(report["hardGates"].values()) else 2


if __name__ == "__main__":
    raise SystemExit(main())
