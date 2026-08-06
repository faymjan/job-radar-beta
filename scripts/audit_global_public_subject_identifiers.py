#!/usr/bin/env python3
"""Build a read-only audit of opaque identifiers in public subject fields.

The report deliberately reads the Hybrid public projection and raw provenance
side by side.  It never updates the database and stores raw values only in the
runtime report directory for governance review.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import public_contracts  # noqa: E402
import server  # noqa: E402
import store  # noqa: E402


SUBJECT_FIELDS = (
    ("canonical_employer_name", "canonical"),
    ("company", "company"),
    ("job_display_subject", "job_display"),
    ("source_display_subject", "source"),
    ("recruiting_organization_name", "recruiting_organization"),
)
DISPLAY_FIELDS = {
    "canonical_employer_name": "canonical employer name",
    "company": "company display name",
    "job_display_subject": "job display subject",
    "source_display_subject": "source display subject",
    "recruiting_organization_name": "recruiting organization name",
}
PUBLIC_EXIT_FIELDS = {
    **dict(SUBJECT_FIELDS),
    "company_name": "company",
    "label": "recruiting_organization",
}
LEGAL_COUNTEREXAMPLES = (
    "OPPO", "3M", "IBM", "AMD", "SAP", "SHEIN", "58同城", "B站",
    "A.O.史密斯", "Recruitment", "AppLovin",
)


def _write_csv(path: Path, rows, fieldnames):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _json(value):
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value or "{}")
    except (TypeError, ValueError):
        return {}


def _classify_token(token: str) -> str:
    folded = token.casefold()
    if folded.startswith("opt"):
        return "opt_option_id"
    if re.fullmatch(r"[0-9a-f]{24,128}", token, re.I) or re.match(r"^(sha1|sha256|md5):", folded):
        return "uuid_or_hash"
    if re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", token, re.I):
        return "uuid_or_hash"
    if re.match(r"^(?:co|org|j|job|root|op|cj|srcjob|source_record|company_key|employer_entity_id|table|record|row|option|rec|tbl|fld|view|app|doc)[_:-]", folded):
        return "internal_key"
    if re.match(r"^(?:rec|tbl|fld|view|app|doc)[A-Za-z0-9]{8,}$", token, re.I):
        return "internal_key"
    return "other_internal_identifier"


def _public_exit_leaks(exit_name, item, record_id=""):
    """Return leaked subject values after an actual public serializer."""
    leaks = []
    item = dict(item or {})
    for field, kind in PUBLIC_EXIT_FIELDS.items():
        if field not in item:
            continue
        value = item.get(field)
        if not public_contracts.normalize_text(value):
            continue
        result = public_contracts.validate_public_subject_name(value, item, kind)
        if not result["is_public_safe"]:
            leaks.append({
                "exit": exit_name,
                "record_id": record_id or item.get("job_id")
                or item.get("canonical_employer_id") or item.get("value") or "",
                "field": field,
                "leaked_value": value,
                "rejection_reason": result["rejection_reason"],
            })
    summary = public_contracts.normalize_text(item.get("summary_text"))
    tokens = public_contracts.extract_internal_subject_tokens(summary)
    if tokens:
        leaks.append({
            "exit": exit_name,
            "record_id": record_id or item.get("canonical_employer_id") or "",
            "field": "summary_text",
            "leaked_value": " | ".join(tokens),
            "rejection_reason": "SUBJECT_INTERNAL_IDENTIFIER_IN_SUMMARY",
        })
    return leaks


def _source_mapping_candidates(raw_rows):
    """Find explicit sibling label/value pairs in preserved JSON evidence."""
    candidates = defaultdict(set)

    def walk(value):
        if isinstance(value, dict):
            token_values = []
            labels = []
            for key, child in value.items():
                text = public_contracts.normalize_text(child)
                if text in tokens:
                    token_values.append(text)
                if key.casefold() in {"label", "name", "display_name", "option_label", "text"}:
                    if text and not public_contracts.public_subject_rejection_reasons(text):
                        labels.append(text)
            for token in token_values:
                for label in labels:
                    candidates[token].add(label)
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    tokens = set()
    for row in raw_rows:
        for key in ("company", "raw_company_name", "raw_company_alias", "raw_json", "raw_payload", "evidence"):
            tokens.update(public_contracts.extract_internal_subject_tokens(row.get(key)))
    for row in raw_rows:
        for key in ("raw_json", "raw_payload", "evidence"):
            walk(_json(row.get(key)))
    return candidates


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--database-url", default=os.environ.get(
        "DATABASE_URL", "postgresql://faymeg@127.0.0.1:55441/jobradar_local"))
    parser.add_argument("--output-dir", default=str(
        ROOT / ".runtime/reports/global-public-subject-identifier-audit-20260805"))
    args = parser.parse_args()
    os.environ.setdefault("DATABASE_BACKEND", "postgresql")
    os.environ["DATABASE_URL"] = args.database_url
    out_dir = Path(args.output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    previous_summary = out_dir / "audit-summary.md"
    superseded_summary = out_dir / "audit-summary-initial-superseded.md"
    if previous_summary.exists() and not superseded_summary.exists():
        superseded_summary.write_text(
            "# Superseded initial audit\n\n"
            "This report is retained as intermediate evidence. Its broader "
            "provider-token rule misclassified the legal value `Recruitment`; "
            "use `audit-summary.md` for the tightened final baseline.\n\n"
            + previous_summary.read_text(encoding="utf-8"),
            encoding="utf-8",
        )

    connection = store.conn()
    # This is a read-only audit.  Increase only this session's statement limit;
    # no transaction is committed and no application setting is changed.
    connection.execute("SET statement_timeout = 120000")
    public_rows = [dict(row) for row in connection.execute(
        store._opportunity_cte(hybrid=True) + """
        SELECT * FROM opportunities
         WHERE opening_quality<>'unpublished'
           AND TRIM(COALESCE(position,''))<>''
        ORDER BY job_id
        """).fetchall()]

    source_rows = []
    source_rows.extend(dict(row) for row in connection.execute(
        "SELECT job_id,company,position,sources,discovery_sources,source_job_id FROM jobs").fetchall())
    source_rows.extend(dict(row) for row in connection.execute(
        "SELECT opening_id AS job_id,parent_job_id,company,position,evidence,apply_url FROM job_openings").fetchall())
    source_rows.extend(dict(row) for row in connection.execute(
        "SELECT source_id,job_id,source_record_key,company,position,raw_json FROM job_source_records").fetchall())
    source_rows.extend(dict(row) for row in connection.execute(
        "SELECT raw_record_id,source_id,batch_id,source_file_name,raw_company_name,raw_company_alias,raw_job_title,raw_payload FROM raw_job_source_record").fetchall())
    source_rows.extend(dict(row) for row in connection.execute(
        "SELECT assignment_id,canonical_employer_id,job_display_subject,raw_source_name,raw_record_id,source_record_id FROM job_subject_assignments").fetchall())
    source_rows.extend(dict(row) for row in connection.execute(
        "SELECT employer_id,canonical_name,official_domain,public_quality_status,public_quality_evidence FROM employer_entities").fetchall())
    source_rows.extend(dict(row) for row in connection.execute(
        "SELECT alias_id,employer_id,alias_name,mapping_status,evidence FROM employer_aliases").fetchall())
    employer_rows = [dict(row) for row in connection.execute(
        "SELECT * FROM employer_entities").fetchall()]
    alias_rows = [dict(row) for row in connection.execute(
        "SELECT alias_id,employer_id,alias_name,mapping_status FROM employer_aliases").fetchall()]
    application_user_ids = [str(row["user_id"]) for row in connection.execute(
        "SELECT DISTINCT user_id FROM applications ORDER BY user_id").fetchall()]
    preview_user_ids = [str(row["user_id"]) for row in connection.execute(
        "SELECT DISTINCT user_id FROM user_job_matches ORDER BY user_id").fetchall()]
    verified_parent_ids = [str(row["parent_job_id"]) for row in connection.execute(
        "SELECT DISTINCT parent_job_id FROM job_openings "
        "WHERE review_status='verified' ORDER BY parent_job_id").fetchall()]
    company_scope_where = " AND ".join(
        store._public_company_predicates("e", jobs_alias="jobs"))
    public_company_ids = {
        str(row["employer_id"]) for row in connection.execute(
            store._employer_catalog_cte(hybrid=True) + """
            SELECT e.employer_id FROM employer_entities e
            LEFT JOIN company_job_aggregates jobs ON jobs.employer_id=e.employer_id
            WHERE """ + company_scope_where + " ORDER BY e.employer_id").fetchall()
    }
    connection.close()

    token_stats = {}
    upstream_affected_company_ids = set()
    public_job_evidence = defaultdict(lambda: {"fields": set(), "tokens": set(), "row": None})
    public_company_evidence = defaultdict(lambda: {
        "fields": set(), "jobs": set(), "tokens": set(), "name": "",
    })
    affected_jobs = []
    three_fields = 0
    only_source = 0
    for row in public_rows:
        job_id = str(row.get("job_id") or "")
        row_tokens = set()
        row_fields = set()
        field_values = {}
        for field, kind in SUBJECT_FIELDS:
            value = row.get(field)
            field_values[field] = value
            # Empty optional subjects mean "not annotated", not an internal-ID
            # leak.  The public serializer still supplies an explicit pending
            # label, but the audit counts only non-empty contaminated values.
            if not public_contracts.normalize_text(value):
                continue
            result = public_contracts.validate_public_subject_name(value, row, kind)
            if not result["is_public_safe"]:
                row_fields.add(field)
                row_tokens.update(public_contracts.extract_internal_subject_tokens(value))
                for token in public_contracts.extract_internal_subject_tokens(value):
                    item = token_stats.setdefault(token, {
                        "fields": set(), "jobs": set(), "companies": set(),
                        "first_seen_field": DISPLAY_FIELDS[field], "source_ids": set(),
                        "mapping": set(), "canonical_status": "",
                    })
                    item["fields"].add(field)
                    item["jobs"].add(job_id)
                    if row.get("canonical_employer_id"):
                        item["companies"].add(str(row["canonical_employer_id"]))
                    item["first_seen_field"] = item["first_seen_field"] or DISPLAY_FIELDS[field]
                company_id = str(row.get("canonical_employer_id") or "")
                if company_id:
                    company_evidence = public_company_evidence[company_id]
                    company_evidence["fields"].add(field)
                    company_evidence["jobs"].add(job_id)
                    company_evidence["tokens"].update(
                        public_contracts.extract_internal_subject_tokens(value))
                    company_evidence["name"] = str(
                        row.get("canonical_employer_name") or "")
        if row_fields:
            evidence = public_job_evidence[job_id]
            evidence["fields"].update(row_fields)
            evidence["tokens"].update(row_tokens)
            evidence["row"] = row
            if {"canonical_employer_name", "job_display_subject", "source_display_subject"}.issubset(row_fields):
                three_fields += 1
            if row_fields == {"source_display_subject"}:
                only_source += 1

    # Company-card/search names originate from the employer catalog and aliases,
    # so audit those tables separately from the job projection.
    for row in employer_rows:
        for field, value, kind in (("company list display name", row.get("canonical_name"), "company"),):
            if not public_contracts.validate_public_subject_name(value, {"employer_id": row.get("employer_id")}, kind)["is_public_safe"]:
                upstream_affected_company_ids.add(str(row.get("employer_id") or ""))
                for token in public_contracts.extract_internal_subject_tokens(value):
                    item = token_stats.setdefault(token, {"fields": set(), "jobs": set(), "companies": set(), "first_seen_field": field, "source_ids": set(), "mapping": set(), "canonical_status": ""})
                    item["fields"].add(field)
                    if str(row.get("employer_id") or "") in public_company_ids:
                        item["companies"].add(row.get("employer_id") or "")
                    item["canonical_status"] = row.get("public_quality_status") or ""
                    if str(row.get("employer_id") or "") in public_company_ids:
                        company_evidence = public_company_evidence[
                            str(row.get("employer_id") or "")]
                        company_evidence["fields"].add(field)
                        company_evidence["tokens"].add(token)
                        company_evidence["name"] = str(row.get("canonical_name") or "")
    for row in alias_rows:
        if not public_contracts.validate_public_subject_name(row.get("alias_name"), {"employer_id": row.get("employer_id")}, "alias")["is_public_safe"]:
            upstream_affected_company_ids.add(str(row.get("employer_id") or ""))
            for token in public_contracts.extract_internal_subject_tokens(row.get("alias_name")):
                item = token_stats.setdefault(token, {"fields": set(), "jobs": set(), "companies": set(), "first_seen_field": "alias", "source_ids": set(), "mapping": set(), "canonical_status": ""})
                item["fields"].add("alias")
                if str(row.get("employer_id") or "") in public_company_ids:
                    item["companies"].add(row.get("employer_id") or "")
                    company_evidence = public_company_evidence[
                        str(row.get("employer_id") or "")]
                    company_evidence["fields"].add("alias")
                    company_evidence["tokens"].add(token)

    mapping_candidates = _source_mapping_candidates(source_rows)
    for token, labels in mapping_candidates.items():
        if token in token_stats:
            token_stats[token]["mapping"].update(labels)

    # Build source provenance evidence for every affected token.
    affected_source_rows = []
    for row in source_rows:
        row_text = " ".join(public_contracts.normalize_text(row.get(key)) for key in (
            "company", "raw_company_name", "raw_company_alias", "raw_json", "raw_payload",
            "job_display_subject", "raw_source_name", "canonical_name", "alias_name", "evidence"))
        tokens = public_contracts.extract_internal_subject_tokens(row_text)
        if not tokens:
            continue
        for token in tokens:
            if token in token_stats:
                token_stats[token]["source_ids"].add(str(row.get("source_id") or ""))
        affected_source_rows.append({
            "source_table": "provenance_row",
            "source_id": row.get("source_id") or "",
            "record_id": row.get("raw_record_id") or row.get("source_record_key") or row.get("assignment_id") or row.get("employer_id") or "",
            "job_id": row.get("job_id") or row.get("parent_job_id") or "",
            "field_values": row_text[:4000],
            "suspicious_values": " | ".join(tokens),
        })

    # Stable public-job evidence rows.
    affected_job_rows = []
    for job_id, evidence in public_job_evidence.items():
        row = evidence["row"] or {}
        affected_job_rows.append({
            "public_job_id": job_id,
            "root_job_id": row.get("root_job_id") or "",
            "opening_id": job_id if str(job_id).startswith("op_") else "",
            "canonical_job_id": row.get("hybrid_canonical_job_id") or "",
            "canonical_employer_id": row.get("canonical_employer_id") or "",
            "canonical_employer_name": row.get("canonical_employer_name") or "",
            "job_display_subject": row.get("job_display_subject") or "",
            "source_display_subject": row.get("source_display_subject") or "",
            "recruiting_organization_name": row.get("recruiting_organization_name") or "",
            "position": row.get("position") or "",
            "suspicious_values": " | ".join(sorted(evidence["tokens"])),
            "affected_fields": " | ".join(sorted(evidence["fields"])),
            "first_error_layer": "source_import_payload -> jobs.company -> public_subject_projection",
        })

    affected_companies = []
    for key, evidence in sorted(public_company_evidence.items()):
        if not evidence["fields"]:
            continue
        affected_companies.append({
            "canonical_employer_id": key,
            "canonical_employer_name": evidence["name"],
            "affected_fields": " | ".join(sorted(evidence["fields"])),
            "public_job_count": len(evidence["jobs"]),
            "suspicious_values": " | ".join(sorted(evidence["tokens"])),
        })

    suspicious_rows = []
    remediation_rows = []
    for token, item in sorted(token_stats.items()):
        labels = sorted(item["mapping"])
        mapping_status = "UNIQUE_LABEL" if len(labels) == 1 else ("BLOCKED_CONFLICT" if len(labels) > 1 else "UNMAPPED")
        token_kind = _classify_token(token)
        suspicious_rows.append({
            "suspicious_value": token,
            "value_pattern": token_kind,
            "first_seen_field": item["first_seen_field"],
            "affected_field_names": " | ".join(sorted(item["fields"])),
            "affected_public_job_count": len(item["jobs"]),
            "affected_company_count": len(item["companies"]),
            "source_id": " | ".join(sorted(item["source_ids"])),
            "source_type": "飞书/多维表格导入" if "fs24" in item["source_ids"] else "unknown",
            "source_table": "raw_job_source_record/jobs/employer_entities",
            "source_column": "raw_company_name/company/canonical_name",
            "option_id_label_mapping": mapping_status,
            "mapping_label": labels[0] if len(labels) == 1 else "",
            "label_evidence": "source JSON sibling label" if labels else "none found in preserved metadata",
            "canonical_employer_status": item["canonical_status"],
            "safe_auto_repair": "yes" if len(labels) == 1 else "no",
            "remediation_type": "SAFE_MAPPING_RECOVERY" if len(labels) == 1 else (
                "CANONICAL_MAPPING_REVIEW_REQUIRED" if "canonical_employer_name" in item["fields"] else "PUBLIC_PROJECTION_GUARD_ONLY"),
        })
        remediation_rows.append({
            "suspicious_value": token,
            "remediation_type": suspicious_rows[-1]["remediation_type"],
            "mapping_status": mapping_status,
            "affected_public_job_count": len(item["jobs"]),
            "affected_company_count": len(item["companies"]),
            "resolution_status": "PENDING_REVIEW" if mapping_status != "UNIQUE_LABEL" else "SAFE_MAPPING_RECOVERY_PENDING_CODE_REVIEW",
            "public_display": "待确认状态" if mapping_status != "UNIQUE_LABEL" else labels[0],
        })

    # Scan the data after the actual public serializers.  Raw suspicious values
    # remain valid evidence above; only this post-serialization result is the
    # release gate.
    public_leaks = []
    exit_stats = {}

    def scan_exit(name, items, id_key=""):
        count_before = len(public_leaks)
        item_count = 0
        for item in items:
            item_count += 1
            public_leaks.extend(_public_exit_leaks(
                name, item, str(item.get(id_key) or "") if id_key else ""))
        exit_stats[name] = {
            "records": item_count,
            "public_leaked_records": len(public_leaks) - count_before,
        }

    serialized_jobs = []
    serializer_errors = []
    for row in public_rows:
        try:
            serialized_jobs.append(server._job_public(
                row, include_internal=False, full_content_access=False))
        except Exception as exc:  # pragma: no cover - captured in audit output
            serializer_errors.append({
                "exit": "job_public_serializer",
                "record_id": row.get("job_id") or "",
                "error": type(exc).__name__ + ": " + str(exc),
            })
    scan_exit("job_public_serializer", serialized_jobs, "job_id")

    serialized_companies = []
    for row in employer_rows:
        employer_id = str(row.get("employer_id") or "")
        if employer_id not in public_company_ids:
            continue
        payload = dict(row)
        payload.update({
            "company_key": employer_id,
            "canonical_employer_id": employer_id,
            "company": row.get("canonical_name"),
            "company_name": row.get("canonical_name"),
            "canonical_employer_name": row.get("canonical_name"),
        })
        try:
            serialized_companies.append(server._company_public(payload))
        except Exception as exc:  # pragma: no cover - captured in audit output
            serializer_errors.append({
                "exit": "company_public_serializer",
                "record_id": employer_id,
                "error": type(exc).__name__ + ": " + str(exc),
            })
    scan_exit("company_public_serializer", serialized_companies,
              "canonical_employer_id")

    organization_options = {}
    for row in public_rows:
        organization_id = str(row.get("recruiting_organization_id") or "")
        if not organization_id:
            continue
        organization_options.setdefault(organization_id, {
            "value": organization_id,
            "label": row.get("recruiting_organization_name"),
            "recruiting_organization_id": organization_id,
            "recruiting_organization_name": row.get("recruiting_organization_name"),
            "canonical_employer_id": row.get("canonical_employer_id"),
            "canonical_employer_name": row.get("canonical_employer_name"),
        })
    scan_exit("organization_options", [
        public_contracts.sanitize_public_subject_option(item)
        for item in organization_options.values()
    ], "value")

    verified_openings = []
    for parent_job_id in verified_parent_ids:
        verified_openings.extend(store.get_verified_openings(parent_job_id))
    scan_exit("verified_openings", verified_openings, "opening_id")

    applications = []
    for user_id in application_user_ids:
        applications.extend(store.get_applications(user_id, hybrid=True))
    scan_exit("applications", applications, "job_id")
    scan_exit("today_summary", store.get_today_diffs(hybrid=True), "job_id")

    recommendation_previews = []
    for user_id in preview_user_ids:
        recommendation_previews.extend(
            item.get("job") or {}
            for item in store.get_profile_recommendation_preview(user_id))
    scan_exit("profile_recommendation_preview", recommendation_previews, "job_id")

    # These public routes all reuse one of the serializers scanned above.
    exit_contract_coverage = {
        "job_list": "job_public_serializer",
        "job_detail": "job_public_serializer",
        "company_detail_jobs": "job_public_serializer",
        "favorites_and_bookmarks": "job_public_serializer",
        "recommendations": "job_public_serializer",
        "company_list": "company_public_serializer",
        "company_search": "company_public_serializer",
        "company_detail": "company_public_serializer",
        "watched_companies": "company_public_serializer",
        "company_public_summary": "company_public_serializer",
        "company_detail_organizations": "organization_options",
        "job_filter_organizations": "organization_options",
        "applications": "applications",
        "profile_recommendation_preview": "profile_recommendation_preview",
        "today_summary": "today_summary",
        "verified_openings": "verified_openings",
    }

    legal_counterexample_rows = []
    for value in LEGAL_COUNTEREXAMPLES:
        result = public_contracts.validate_public_subject_name(value, {}, "company")
        legal_counterexample_rows.append({
            "value": value,
            "is_public_safe": bool(result["is_public_safe"]),
            "display_value": result["display_value"],
            "rejection_reason": result["rejection_reason"],
        })

    try:
        _cards, public_company_count, _page, _size = store.list_companies(
            "global-subject-audit", page=1, page_size=1, hybrid=True)
    except Exception:
        connection = store.conn()
        public_company_count = connection.execute(
            store._opportunity_cte(hybrid=True) + "SELECT COUNT(DISTINCT canonical_employer_id) FROM opportunities WHERE canonical_employer_id IS NOT NULL").fetchone()[0]
        connection.close()
    fields = ["public_job_id", "root_job_id", "opening_id", "canonical_job_id", "canonical_employer_id", "canonical_employer_name", "job_display_subject", "source_display_subject", "recruiting_organization_name", "position", "suspicious_values", "affected_fields", "first_error_layer"]
    _write_csv(out_dir / "affected-public-jobs.csv", affected_job_rows, fields)
    _write_csv(out_dir / "affected-companies.csv", affected_companies, ["canonical_employer_id", "canonical_employer_name", "affected_fields", "public_job_count", "suspicious_values"])
    _write_csv(out_dir / "affected-source-records.csv", affected_source_rows, ["source_table", "source_id", "record_id", "job_id", "field_values", "suspicious_values"])
    _write_csv(out_dir / "suspicious-values.csv", suspicious_rows, list(suspicious_rows[0]) if suspicious_rows else ["suspicious_value"])
    _write_csv(out_dir / "option-id-label-mappings.csv", [{"suspicious_value": row["suspicious_value"], "mapping_status": row["option_id_label_mapping"], "mapping_label": row["mapping_label"], "evidence": row["label_evidence"]} for row in suspicious_rows], ["suspicious_value", "mapping_status", "mapping_label", "evidence"])
    _write_csv(out_dir / "unmapped-internal-identifiers.csv", [row for row in suspicious_rows if row["option_id_label_mapping"] != "UNIQUE_LABEL"], list(suspicious_rows[0]) if suspicious_rows else ["suspicious_value"])
    _write_csv(out_dir / "remediation-manifest.csv", remediation_rows, ["suspicious_value", "remediation_type", "mapping_status", "affected_public_job_count", "affected_company_count", "resolution_status", "public_display"])
    _write_csv(out_dir / "public-leaked-records.csv", public_leaks,
               ["exit", "record_id", "field", "leaked_value", "rejection_reason"])
    _write_csv(out_dir / "serializer-errors.csv", serializer_errors,
               ["exit", "record_id", "error"])
    _write_csv(out_dir / "legal-counterexamples.csv", legal_counterexample_rows,
               ["value", "is_public_safe", "display_value", "rejection_reason"])

    counts = Counter(_classify_token(token) for token in token_stats)
    root_causes = {
        "source_import_option_value": len(token_stats),
        "public_projection_fallback": len([token for token, item in token_stats.items() if "canonical_employer_name" in item["fields"] or "job_display_subject" in item["fields"] or "source_display_subject" in item["fields"]]),
        "company_catalog_or_alias": len([token for token, item in token_stats.items() if "company list display name" in item["fields"] or "alias" in item["fields"]]),
        "mapping_recovery_available": len([token for token, item in token_stats.items() if len(item["mapping"]) == 1]),
        "mapping_unresolved": len([token for token, item in token_stats.items() if not item["mapping"]]),
    }
    (out_dir / "field-root-cause-breakdown.json").write_text(json.dumps({
        "value_pattern_counts": dict(counts), "root_causes": root_causes,
        "three_subject_fields": three_fields, "source_subject_only": only_source,
        "raw_suspicious_records": len(affected_job_rows),
        "upstream_affected_employer_entities": len(
            {value for value in upstream_affected_company_ids if value}),
        "affected_public_companies": len(affected_companies),
        "public_leaked_records": len(public_leaks),
        "serializer_errors": len(serializer_errors),
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out_dir / "serialization-exit-summary.json").write_text(json.dumps({
        "exit_stats": exit_stats,
        "route_contract_coverage": exit_contract_coverage,
        "public_leaked_records": len(public_leaks),
        "serializer_errors": serializer_errors,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    summary = [
        "# Global public subject identifier audit",
        "",
        "- 审计公开岗位数: %d" % len({row.get("job_id") for row in public_rows}),
        "- 审计公开公司数: %d" % int(public_company_count or 0),
        "- 原始 Hybrid 投影受影响岗位数: %d" % len(affected_job_rows),
        "- 原始投影受影响公开公司数: %d" % len(affected_companies),
        "- 上游 employer/alias 污染实体数（含非公开）: %d" % len(
            {value for value in upstream_affected_company_ids if value}),
        "- 唯一内部标识数量: %d" % len(token_stats),
        "- opt 类数量: %d" % counts.get("opt_option_id", 0),
        "- UUID/哈希类数量: %d" % counts.get("uuid_or_hash", 0),
        "- 其他内部 key 数量: %d" % (counts.get("internal_key", 0) + counts.get("other_internal_identifier", 0)),
        "- 能可靠恢复 label 数量: %d" % root_causes["mapping_recovery_available"],
        "- 无法恢复、需 Pending 数量: %d" % root_causes["mapping_unresolved"],
        "- 同时污染三个主体字段岗位数: %d" % three_fields,
        "- 仅污染来源主体岗位数: %d" % only_source,
        "- 污染公司列表/搜索名称公司数: %d" % len(affected_companies),
        "- 最终公共序列化泄漏记录数: %d" % len(public_leaks),
        "- 公共序列化错误数: %d" % len(serializer_errors),
        "- 合法反例通过数: %d/%d" % (
            len([row for row in legal_counterexample_rows if row["is_public_safe"]]),
            len(legal_counterexample_rows)),
        "",
        "`affected-*` 记录原始数据库/Hybrid 投影污染；发布门禁以序列化后的 `public-leaked-records.csv` 为准。",
        "首次错误层级均按 raw source payload -> normalized jobs/company -> public projection 记录；原始值未被改写。",
    ]
    (out_dir / "audit-summary.md").write_text("\n".join(summary) + "\n", encoding="utf-8")
    (out_dir / "api-and-database-evidence.txt").write_text(
        "public projection: store._opportunity_cte(hybrid=True)\n"
        "source tables: jobs, job_openings, job_source_records, raw_job_source_record, job_subject_assignments, employer_entities, employer_aliases\n"
        "database mode: PostgreSQL read-only session; no INSERT/UPDATE/DELETE issued\n"
        "option mapping: no authoritative source_sheets/source metadata label mapping found for the affected values\n",
        encoding="utf-8")
    print(json.dumps({
        "public_jobs": len({row.get("job_id") for row in public_rows}),
        "public_companies": int(public_company_count or 0),
        "affected_jobs": len(affected_job_rows),
        "affected_companies": len({row["canonical_employer_id"] for row in affected_companies if row["canonical_employer_id"]}),
        "upstream_affected_employer_entities": len(
            {value for value in upstream_affected_company_ids if value}),
        "unique_internal_identifiers": len(token_stats),
        "pattern_counts": dict(counts),
        "mapping_recovery_available": root_causes["mapping_recovery_available"],
        "mapping_unresolved": root_causes["mapping_unresolved"],
        "three_subject_fields": three_fields,
        "source_subject_only": only_source,
        "public_leaked_records": len(public_leaks),
        "serializer_errors": len(serializer_errors),
        "legal_counterexamples_passed": len([
            row for row in legal_counterexample_rows if row["is_public_safe"]]),
        "output_dir": str(out_dir),
    }, ensure_ascii=False, indent=2))
    if (public_leaks or serializer_errors
            or not all(row["is_public_safe"] for row in legal_counterexample_rows)):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
