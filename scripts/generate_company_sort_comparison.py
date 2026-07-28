#!/usr/bin/env python3
"""Read-only before/after company top-50 quality ordering report."""

import argparse
import json
import os
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
sys.path.insert(0, str(APP))


def args():
    parser = argparse.ArgumentParser()
    parser.add_argument("--database-url", required=True)
    parser.add_argument(
        "--output-prefix",
        default=str(ROOT / "reports" / "company_sort_top50_comparison_20260729"),
    )
    return parser.parse_args()


def compact(row):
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
    }


def main():
    config = args()
    raw_url = str(config.database_url).strip()
    if "jobradar_local" in raw_url or "test" not in raw_url.lower():
        raise SystemExit("refusing non-test database target")
    read_only_url = raw_url + (
        "&" if "?" in raw_url else "?"
    ) + "options=-c%20default_transaction_read_only%3Don"
    os.environ["DATABASE_BACKEND"] = "postgresql"
    os.environ["DATABASE_URL"] = read_only_url
    os.environ.setdefault("DB_POOL_MIN_SIZE", "1")
    os.environ.setdefault("DB_POOL_MAX_SIZE", "2")
    os.environ["DB_STATEMENT_TIMEOUT"] = "0"

    import db
    import store

    connection = store.conn()
    try:
        identity = dict(connection.execute(
            "SELECT current_database() AS database,inet_server_addr()::text AS host,"
            "inet_server_port() AS port,current_setting('transaction_read_only') AS read_only"
        ).fetchone())
        if identity["read_only"] != "on":
            raise RuntimeError(f"read-only guard failed: {identity}")
    finally:
        connection.close()

    before, before_total, _, _ = store.list_companies(
        "", page=1, page_size=50, sort="name", hybrid=True)
    after, after_total, _, _ = store.list_companies(
        "", page=1, page_size=50, sort="quality", hybrid=True)
    if before_total != after_total:
        raise RuntimeError(f"total changed during sort comparison: {before_total} != {after_total}")

    report = {
        "generatedAt": store.now_iso(),
        "auditMode": "read_only",
        "database": identity,
        "totals": {"publicCompanyTotal": int(after_total)},
        "beforeOrdering": ["company_name ASC", "company_key ASC"],
        "afterOrdering": [
            "has_verified_active_openings DESC",
            "brand_priority DESC",
            "company_quality_score DESC",
            "active_opening_count DESC",
            "official_source_reliability DESC",
            "last_verified_at DESC",
        ],
        "companyTop50Before": [compact(row) for row in before],
        "companyTop50After": [compact(row) for row in after],
    }
    prefix = Path(config.output_prefix)
    prefix.parent.mkdir(parents=True, exist_ok=True)
    prefix.with_suffix(".json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = [
        "# Company top 50 sort comparison - 2026-07-29", "",
        "> Read-only comparison on the isolated PostgreSQL test database.", "",
        f"- Database: `{identity['database']}@{identity['host']}:{identity['port']}`",
        f"- Public company total: **{after_total:,}** (unchanged before/after)", "",
        "## Ordering", "",
        "After: `has_verified_active_openings DESC` → `brand_priority DESC` → `company_quality_score DESC` → `active_opening_count DESC` → `official_source_reliability DESC` → `last_verified_at DESC`.",
        "Brand priority is read only from the maintained, auditable company brand configuration; absent configuration is 0.", "",
    ]
    for heading, key, note in (
        ("Before", "companyTop50Before", "canonical company name and key"),
        ("After", "companyTop50After", "recruitment-first quality ordering"),
    ):
        lines += [f"## {heading}", "", f"Basis: {note}.", "",
                  "| # | Company | Brand | Verified active | Active openings | Quality | Source reliability | Last verified | Final reason |",
                  "|---:|---|---:|---:|---:|---:|---:|---|---|"]
        for index, row in enumerate(report[key], 1):
            reason = row["finalSortReason"] if heading == "After" else "company_name ASC (previous default)"
            lines.append(
                f"| {index} | {row['company']} | {row['brandPriority']} | "
                f"{'yes' if row['hasVerifiedActiveOpenings'] else 'no'} | "
                f"{row['activeOpeningCount']} | {row['companyQualityScore']:g} | "
                f"{row['officialSourceReliability']:g} | {row['lastVerifiedAt'] or 'unknown'} | {reason} |"
            )
        lines.append("")
    prefix.with_suffix(".md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({
        "status": "PASS",
        "database": identity,
        "publicCompanyTotal": int(after_total),
        "outputs": [str(prefix.with_suffix(".md")), str(prefix.with_suffix(".json"))],
    }, ensure_ascii=False, indent=2))
    db.close_pool()


if __name__ == "__main__":
    main()
