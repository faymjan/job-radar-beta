#!/usr/bin/env python3
"""Audit and backfill canonical-employer public quality on SQLite/PostgreSQL."""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
sys.path.insert(0, APP)


def _configure(args):
    os.environ["DATABASE_BACKEND"] = args.backend
    if args.backend == "sqlite":
        if not args.sqlite_path:
            raise SystemExit("--sqlite-path is required for SQLite")
        os.environ["SQLITE_DATABASE_PATH"] = os.path.abspath(args.sqlite_path)
        os.environ["JOBRADAR_DATA_DIR"] = os.path.dirname(
            os.path.abspath(args.sqlite_path))
    else:
        value = args.database_url or os.environ.get("DATABASE_URL", "")
        if not value:
            raise SystemExit("--database-url or DATABASE_URL is required for PostgreSQL")
        os.environ["DATABASE_URL"] = value
        os.environ.setdefault("JOBRADAR_DATA_DIR", os.path.join(
            os.environ.get("TMPDIR", "/tmp"), "jobradar-company-quality"))


def _rows(connection, sql, params=()):
    return [dict(row) for row in connection.execute(sql, params).fetchall()]


def _distributions(connection):
    entity_types = _rows(connection, """SELECT entity_type,COUNT(*) n,
        SUM(CASE WHEN public_quality_status='PUBLIC_READY' THEN 1 ELSE 0 END) public_ready
        FROM employer_entities GROUP BY entity_type ORDER BY n DESC,entity_type""")
    assets = _rows(connection, """SELECT official_source_status,COUNT(*) n,
        SUM(CASE WHEN public_quality_status='PUBLIC_READY' THEN 1 ELSE 0 END) public_ready
        FROM company_source_assets a JOIN employer_entities e ON e.employer_id=a.company_id
        GROUP BY official_source_status ORDER BY n DESC,official_source_status""")
    sources = _rows(connection, """WITH source_companies AS (
          SELECT source_id,company_key(company) employer_id FROM job_source_records
           WHERE TRIM(COALESCE(company,''))<>''
          UNION
          SELECT source_id,company_key(company) employer_id FROM source_company_leads
           WHERE TRIM(COALESCE(company,''))<>''
        ) SELECT source_id,COUNT(DISTINCT employer_id) n
          FROM source_companies GROUP BY source_id ORDER BY n DESC,source_id""")
    batches = _rows(connection, """SELECT COALESCE(NULLIF(TRIM(batch),''),'(blank)') batch,
        COUNT(DISTINCT company_key(company)) n
        FROM job_source_records WHERE TRIM(COALESCE(company,''))<>''
        GROUP BY COALESCE(NULLIF(TRIM(batch),''),'(blank)') ORDER BY n DESC,batch""")
    return {
        "byEntityType": entity_types,
        "byAssetSourceStatus": assets,
        "bySource": sources,
        "byBatch": batches,
    }


def _sample_evidence(connection, assessments, limit=100):
    by_id = {item["employer_id"]: item for item in assessments}
    ordered = sorted(
        assessments,
        key=lambda item: (item["status"] == "PUBLIC_READY", item["status"],
                          item["employer_id"]),
    )[:limit]
    samples = []
    for item in ordered:
        employer_id = item["employer_id"]
        aliases = _rows(connection, """SELECT alias_name,alias_type,mapping_status,confidence
            FROM employer_aliases WHERE employer_id=? ORDER BY alias_name LIMIT 5""", (employer_id,))
        asset = connection.execute("""SELECT official_source_status,identity_status,
            evidence_sources,evidence_url_count,candidate_count,recruitment_record_count
            FROM company_source_assets WHERE company_id=?""", (employer_id,)).fetchone()
        sources = _rows(connection, """SELECT source_id,review_status,country,discovery_source
            FROM company_source_registry WHERE company_id=? ORDER BY source_id LIMIT 5""",
            (employer_id,))
        samples.append({
            "employerId": employer_id,
            "canonicalName": item["before_name"],
            "assessedDisplayName": item["display_name"],
            "status": item["status"],
            "reasons": item["reasons"],
            "aliases": aliases,
            "asset": dict(asset) if asset else None,
            "registeredSources": sources,
        })
    return samples


def _audit_payload(result, distributions, samples, backend):
    def reason_total(reason):
        return sum(1 for item in result["assessments"] if reason in item["reasons"])

    dollar_total = sum(1 for item in result["assessments"]
                       if item["before_name"].startswith("$"))
    dollar_uuid = sum(1 for item in result["assessments"]
                      if item["before_name"].startswith("$") and "NAME_UUID" in item["reasons"])
    return {
        "backend": backend,
        "ruleVersion": result["ruleVersion"],
        "canonicalTotal": result["canonicalTotal"],
        "nameReadyTotal": result["nameReadyTotal"],
        "locationReadyTotal": result["locationReadyTotal"],
        "publicReadyTotal": result["publicReadyTotal"],
        "statusCounts": result["statusCounts"],
        "reasonCounts": result["reasonCounts"],
        "inputNameFindings": {
            "emptyOrWhitespaceTotal": reason_total("NAME_EMPTY"),
            "dollarPrefixTotal": dollar_total,
            "dollarNaturalNameTotal": result["repairedDollarPrefixTotal"],
            "dollarUuidTotal": dollar_uuid,
            "bareUuidTotal": sum(
                1 for item in result["assessments"]
                if "NAME_UUID" in item["reasons"] and not item["before_name"].startswith("$")),
            "internalIdentifierTotal": reason_total("NAME_INTERNAL_ID"),
            "urlTotal": reason_total("NAME_URL"),
            "emailTotal": reason_total("NAME_EMAIL"),
            "placeholderTotal": reason_total("NAME_PLACEHOLDER"),
            "strayPrefixTotal": reason_total("NAME_STRAY_PREFIX"),
            "rowIndexPrefixTotal": reason_total("NAME_ROW_INDEX_PREFIX"),
            "cohortPlaceholderTotal": reason_total("NAME_COHORT_PLACEHOLDER"),
            "recruitmentLabelTotal": reason_total("NAME_RECRUITMENT_LABEL"),
            "unsupportedBySourceEvidenceTotal": reason_total("NAME_UNSUPPORTED"),
            "pureNumericTotal": sum(
                1 for item in result["assessments"] if item["before_name"].isdigit()),
            "normalizedIdentityConflictTotal": result["statusCounts"].get("IDENTITY_CONFLICT", 0),
        },
        "locationFindings": {
            "emptyTotal": reason_total("LOCATION_EMPTY"),
            "placeholderTotal": reason_total("LOCATION_PLACEHOLDER"),
            "unverifiedTotal": reason_total("LOCATION_UNVERIFIED"),
            "conflictTotal": reason_total("LOCATION_CONFLICT"),
            "readyTotal": result["locationReadyTotal"],
        },
        "distributions": distributions,
        "evidenceSamples": samples,
        "locationPolicy": (
            "Only verified headquarters or registered-office evidence qualifies; "
            "job work locations, remote and nationwide recruitment scope never qualify."
        ),
    }


def _backfill_payload(result, rerun_changed):
    changes = []
    reportable = [item for item in result["changes"]
                  if (item["before"]["canonical_name"] != item["after"]["canonical_name"]
                      or item["status"] in ("INVALID_PLACEHOLDER", "IDENTITY_CONFLICT"))]
    for item in reportable:
        changes.append({
            "employerId": item["employer_id"],
            "beforeName": item["before"]["canonical_name"],
            "afterName": item["after"]["canonical_name"],
            "status": item["status"],
            "reasons": item["reasons"],
        })
    return {
        "ruleVersion": result["ruleVersion"],
        "executed": result["executed"],
        "canonicalTotal": result["canonicalTotal"],
        "changedTotal": result["changedTotal"],
        "repairedDollarPrefixTotal": result["repairedDollarPrefixTotal"],
        "pendingTaskTotal": result["pendingTaskTotal"],
        "publicReadyTotal": result["publicReadyTotal"],
        "statusCounts": result["statusCounts"],
        "reasonCounts": result["reasonCounts"],
        "safeRerunChangedTotal": rerun_changed,
        "reportedExceptionalChangeTotal": len(reportable),
        "changes": changes,
    }


def _audit_markdown(payload):
    lines = [
        "# Company Public Quality Audit", "",
        f"- Backend: `{payload['backend']}`",
        f"- Rule version: `{payload['ruleVersion']}`",
        f"- Canonical total: **{payload['canonicalTotal']:,}**",
        f"- Name ready: **{payload['nameReadyTotal']:,}**",
        f"- Location ready: **{payload['locationReadyTotal']:,}**",
        f"- Public ready: **{payload['publicReadyTotal']:,}**", "",
        "Company location is accepted only from verified headquarters or registered-office evidence. "
        "Job work locations, remote work and nationwide recruiting scope are excluded.", "",
        "## Statuses", "", "| Status | Count |", "| --- | ---: |",
    ]
    lines.extend(f"| `{key}` | {value:,} |"
                 for key, value in payload["statusCounts"].items())
    lines.extend(["", "## Reasons", "", "| Reason | Count |", "| --- | ---: |"])
    lines.extend(f"| `{key}` | {value:,} |"
                 for key, value in payload["reasonCounts"].items())
    lines.extend(["", "## Evidence", "",
                  f"The JSON companion contains {len(payload['evidenceSamples'])} sampled evidence chains, "
                  "plus source, batch, asset-status and entity-type distributions.", ""])
    lines.extend([
        "## Name Pattern Ledger", "", "| Finding | Count |", "| --- | ---: |",
    ])
    lines.extend(f"| `{key}` | {value:,} |"
                 for key, value in payload["inputNameFindings"].items())
    lines.extend(["", "## Corporate Location Ledger", "", "| Finding | Count |",
                  "| --- | ---: |"])
    lines.extend(f"| `{key}` | {value:,} |"
                 for key, value in payload["locationFindings"].items())
    lines.append("")
    return "\n".join(lines)


def _backfill_markdown(payload):
    rerun = (f"{payload['safeRerunChangedTotal']:,}"
             if payload["safeRerunChangedTotal"] is not None else "not executed in dry-run")
    return "\n".join([
        "# Company Public Quality Backfill", "",
        f"- Mode: `{'execute' if payload['executed'] else 'dry-run'}`",
        f"- Rule version: `{payload['ruleVersion']}`",
        f"- Canonical total preserved: **{payload['canonicalTotal']:,}**",
        f"- Rows changed: **{payload['changedTotal']:,}**",
        f"- `$real-name` repairs: **{payload['repairedDollarPrefixTotal']:,}**",
        f"- Pending enrichment tasks: **{payload['pendingTaskTotal']:,}**",
        f"- Public ready: **{payload['publicReadyTotal']:,}**",
        f"- Immediate safe rerun changes: **{rerun}**", "",
        "Canonical employer IDs, company keys, raw source rows and job relationships are unchanged. "
        "Every mutation is recorded in `employer_public_quality_audit`.", "",
    ])


def _write_json(path, value):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, default=str)
        handle.write("\n")


def _write_pending(path, assessments):
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        fields = ["employer_id", "canonical_name", "assessed_display_name", "status", "reasons"]
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for item in assessments:
            if item["status"] == "PUBLIC_READY":
                continue
            writer.writerow({
                "employer_id": item["employer_id"],
                "canonical_name": item["before_name"],
                "assessed_display_name": item["display_name"],
                "status": item["status"],
                "reasons": ",".join(item["reasons"]),
            })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=("sqlite", "postgresql"), required=True)
    parser.add_argument("--sqlite-path")
    parser.add_argument("--database-url")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--execute", action="store_true")
    parser.add_argument("--output-dir", default=os.path.join(ROOT, "reports"))
    args = parser.parse_args()
    _configure(args)

    import company_public_quality
    import store

    os.makedirs(args.output_dir, exist_ok=True)
    store.init_db()
    connection = store.conn()
    try:
        result = company_public_quality.backfill(
            connection, execute=args.execute, now=store.now_iso(),
            bump_generation=store.bump_catalog_data_generation)
        rerun = (company_public_quality.backfill(connection, execute=False, now=store.now_iso())
                 if args.execute else None)
        distributions = _distributions(connection)
        samples = _sample_evidence(connection, result["assessments"], 100)
    finally:
        connection.close()
        store.db.close_pool()

    audit = _audit_payload(result, distributions, samples, args.backend)
    backfill = _backfill_payload(result, rerun["changedTotal"] if rerun else None)
    _write_json(os.path.join(args.output_dir, "company-public-quality-audit.json"), audit)
    _write_json(os.path.join(args.output_dir, "company-public-quality-backfill.json"), backfill)
    with open(os.path.join(args.output_dir, "company-public-quality-audit.md"),
              "w", encoding="utf-8") as handle:
        handle.write(_audit_markdown(audit))
    with open(os.path.join(args.output_dir, "company-public-quality-backfill.md"),
              "w", encoding="utf-8") as handle:
        handle.write(_backfill_markdown(backfill))
    _write_pending(os.path.join(args.output_dir, "company-public-quality-pending.csv"),
                   result["assessments"])
    print(json.dumps(backfill, ensure_ascii=False, indent=2))
    return 0 if not rerun or rerun["changedTotal"] == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
