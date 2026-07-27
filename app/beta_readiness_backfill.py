"""Idempotent backfill for the beta public API contract.

The backfill only adds derived fields.  It never rewrites raw source records,
employer identity keys, canonical job membership, or user visibility rules.
"""
from __future__ import annotations

import json
from collections import defaultdict

import graduate_eligibility
import public_contracts
import store


def _company_regions(connection):
    regions = defaultdict(set)
    rows = connection.execute(
        "SELECT company,location FROM jobs WHERE TRIM(COALESCE(company,''))<>''"
    ).fetchall()
    for row in rows:
        employer_id = store.company_key(row["company"] or "")
        regions[employer_id].update(public_contracts.normalize_regions(row["location"]))
    return {key: sorted(values) for key, values in regions.items()}


def _location_fields(entity):
    try:
        evidence = json.loads(entity.get("public_quality_evidence") or "{}")
    except (TypeError, ValueError):
        evidence = {}
    value, kind, source = public_contracts.verified_company_location(evidence)
    location = evidence.get("location") if isinstance(evidence, dict) else {}
    verified_at = ""
    if isinstance(location, dict):
        verified_at = public_contracts.normalize_text(
            location.get("verifiedAt") or location.get("verified_at") or "")
    return {
        "company_location": value,
        "company_location_type": kind,
        "company_location_source": source,
        "company_location_verified_at": verified_at,
    }


def backfill(connection, *, execute=False, now=""):
    """Run a dry-run or idempotent contract backfill on an open connection."""
    now = now or store.now_iso()
    entities = [dict(row) for row in connection.execute(
        "SELECT employer_id,public_quality_evidence,company_location,"
        "company_location_type,company_location_source,company_location_verified_at,"
        "recruitment_regions FROM employer_entities ORDER BY employer_id").fetchall()]
    regions = _company_regions(connection)
    location_changes = []
    for entity in entities:
        after = _location_fields(entity)
        after["recruitment_regions"] = json.dumps(
            public_contracts.normalize_regions(regions.get(entity["employer_id"], [])),
            ensure_ascii=False, separators=(",", ":"))
        before = {key: entity.get(key) or "" for key in after}
        if any(str(before[key]) != str(after[key]) for key in after):
            location_changes.append({"employer_id": entity["employer_id"],
                                     "before": before, "after": after})

    jobs = [dict(row) for row in connection.execute(
        """SELECT j.*,COALESCE(g.audience_type,'UNCERTAIN') AS audience_type,
                  COALESCE(g.classifier_version,'') AS classifier_version,
                  COALESCE(g.eligibility_rule_version,'') AS eligibility_rule_version,
                  g.actual_graduation_date,g.expected_graduation_date,
                  COALESCE(g.recruitment_cohort_labels,'[]') AS recruitment_cohort_labels,
                  COALESCE(g.eligibility_evidence,'{}') AS eligibility_evidence
             FROM jobs j LEFT JOIN job_graduate_eligibility g ON g.job_id=j.job_id
            ORDER BY j.job_id""").fetchall()]
    status_changes = []
    eligibility_changes = []
    for job in jobs:
        status = public_contracts.compute_user_display_status(
            job, job.get("audience_type") or "UNCERTAIN")
        if str(job.get("user_display_status") or "") != status or str(
                job.get("user_display_status_version") or "") != public_contracts.USER_DISPLAY_STATUS_VERSION:
            status_changes.append({"job_id": job["job_id"],
                                   "before": job.get("user_display_status") or "",
                                   "after": status})
        v2_missing = (
            str(job.get("classifier_version") or "") != public_contracts.GRADUATE_ELIGIBILITY_VERSION
            or str(job.get("eligibility_rule_version") or "") != public_contracts.GRADUATE_ELIGIBILITY_VERSION
            or job.get("recruitment_cohort_labels") in (None, "", "[]")
            or job.get("eligibility_evidence") in (None, "", "{}")
        )
        if v2_missing:
            result = graduate_eligibility.classify(job)
            eligibility_changes.append({"job_id": job["job_id"],
                                        "audience_type": result["audience_type"],
                                        "eligibility_status": result["eligibility_status"]})

    if execute:
        connection.execute("BEGIN IMMEDIATE")
        try:
            for change in location_changes:
                values = change["after"]
                connection.execute(
                    """UPDATE employer_entities SET company_location=?,
                       company_location_type=?,company_location_source=?,
                       company_location_verified_at=?,recruitment_regions=?,updated_at=?
                       WHERE employer_id=?""",
                    (values["company_location"], values["company_location_type"],
                     values["company_location_source"], values["company_location_verified_at"],
                     values["recruitment_regions"], now, change["employer_id"]),
                )
            for job in jobs:
                store.refresh_job_user_display_status(connection, job["job_id"], now)
            for change in eligibility_changes:
                row = next(item for item in jobs if item["job_id"] == change["job_id"])
                graduate_eligibility.classify_job(row, connection=connection)
            connection.commit()
        except Exception:
            connection.rollback()
            raise

    return {
        "executed": bool(execute),
        "contractVersion": public_contracts.CONTRACT_VERSION,
        "locationRuleVersion": "company-location-v1",
        "displayStatusVersion": public_contracts.USER_DISPLAY_STATUS_VERSION,
        "eligibilityRuleVersion": public_contracts.GRADUATE_ELIGIBILITY_VERSION,
        "canonicalTotal": len(entities),
        "locationChanged": len(location_changes),
        "displayStatusChanged": len(status_changes),
        "eligibilityChanged": len(eligibility_changes),
        "locationChanges": location_changes,
        "displayStatusChanges": status_changes,
        "eligibilityChanges": eligibility_changes,
    }
