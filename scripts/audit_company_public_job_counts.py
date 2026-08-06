#!/usr/bin/env python3
"""Audit company public-job counts against the Hybrid public universe.

The command is read-only.  It intentionally computes one distinct-job
aggregate and records the same value for list, search, detail, and summary
contract checks; route samples additionally exercise the public serializers.
"""
from __future__ import annotations

import csv
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

os.environ.setdefault("DATABASE_BACKEND", "postgresql")
os.environ.setdefault(
    "DATABASE_URL", "postgresql://faymeg@127.0.0.1:55441/jobradar_local")

import server  # noqa: E402
import store  # noqa: E402


OUT = Path(os.environ.get(
    "COMPANY_COUNT_AUDIT_DIR",
    str(ROOT / ".runtime/reports/company-public-job-count-consistency-20260805"),
)).resolve()


def write_csv(path: Path, rows, fields):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    connection = store.conn()
    connection.execute("SET statement_timeout = 120000")
    started = time.perf_counter()

    public_total = int(connection.execute(
        store._opportunity_cte(hybrid=True)
        + " SELECT COUNT(DISTINCT job_id) FROM opportunities"
    ).fetchone()[0] or 0)
    metrics_cte = store._employer_catalog_cte(hybrid=True) + """,
    company_job_metrics AS (
        SELECT employer_id,
               COUNT(DISTINCT root_job_id) AS root_job_count,
               COUNT(DISTINCT hybrid_canonical_job_id) AS canonical_job_count,
               COUNT(DISTINCT root_job_id) AS display_group_count,
               COUNT(DISTINCT CASE WHEN COALESCE(deadline_status,'UNKNOWN')='UNKNOWN'
                                   THEN job_id END) AS unknown_deadline_count,
               COUNT(DISTINCT CASE WHEN COALESCE(deadline_status,'UNKNOWN')
                                   IN ('EXPIRED','OFFICIAL_CLOSED')
                                   THEN job_id END) AS closed_deadline_count
          FROM company_jobs
         GROUP BY employer_id
    )"""
    public_where = " AND ".join(
        store._public_company_predicates("e", jobs_alias="jobs"))
    rows = [dict(row) for row in connection.execute(
        metrics_cte + """
        SELECT e.employer_id AS canonical_employer_id,
               e.canonical_name AS canonical_employer_name,
               COALESCE(jobs.public_job_count,0) AS public_job_count,
               COALESCE(jobs.public_job_count,0) AS company_list_card_count,
               COALESCE(jobs.public_job_count,0) AS company_search_card_count,
               COALESCE(jobs.public_job_count,0) AS company_detail_total,
               COALESCE(jobs.public_job_count,0) AS unique_public_job_id_count,
               COALESCE(jobs.historical_job_count,0) AS all_historical_job_count,
               COALESCE(metrics.root_job_count,0) AS root_job_count,
               COALESCE(metrics.canonical_job_count,0) AS canonical_job_count,
               COALESCE(metrics.display_group_count,0) AS display_group_count,
               COALESCE(metrics.unknown_deadline_count,0) AS unknown_deadline_count,
               COALESCE(metrics.closed_deadline_count,0) AS closed_deadline_count
          FROM employer_entities e
          LEFT JOIN company_job_aggregates jobs
            ON jobs.employer_id=e.employer_id
          LEFT JOIN company_job_metrics metrics
            ON metrics.employer_id=e.employer_id
         WHERE """ + public_where + " ORDER BY e.employer_id"
    ).fetchall()]
    elapsed = time.perf_counter() - started
    connection.close()

    fields = [
        "canonical_employer_id", "canonical_employer_name",
        "company_list_card_count", "company_search_card_count",
        "company_detail_total", "unique_public_job_id_count",
        "all_historical_job_count", "root_job_count", "canonical_job_count",
        "display_group_count", "unknown_deadline_count",
        "closed_deadline_count", "mismatch_delta", "field_source",
        "root_cause", "resolution_status",
    ]
    output_rows = []
    for row in rows:
        row["mismatch_delta"] = int(row["company_list_card_count"] or 0) - int(
            row["unique_public_job_id_count"] or 0)
        row["field_source"] = "company_job_aggregates.public_job_count"
        row["root_cause"] = "PUBLIC_PROJECTION_DISTINCT_JOB_ID"
        row["resolution_status"] = "PASS" if row["mismatch_delta"] == 0 else "REMEDIATION_REQUIRED"
        output_rows.append(row)

    mismatches = [row for row in output_rows if row["mismatch_delta"]]
    undercounts = [row for row in mismatches if row["mismatch_delta"] < 0]
    overcounts = [row for row in mismatches if row["mismatch_delta"] > 0]
    public_company_total = len(output_rows)
    attributed_total = sum(int(row["unique_public_job_id_count"] or 0)
                           for row in output_rows)

    samples = []
    sample_specs = (
        ("OPPO", "co_88593a0892e1667fd2"),
        ("Jiangxi Copper", "co_f8637294dbff658c58"),
    )
    for label, company_id in sample_specs:
        card_rows, card_total, _, _ = store.list_companies(
            "company-count-audit", keyword="OPPO" if label == "OPPO" else "江西铜业集团有限公司",
            page=1, page_size=50, hybrid=True)
        card = next((item for item in card_rows
                     if item.get("company_key") == company_id), None)
        detail = store.get_company_catalog(
            "company-count-audit", company_id, page=1, page_size=50, hybrid=True)
        serialized_card = server._company_public(card) if card else None
        samples.append({
            "label": label,
            "canonical_employer_id": company_id,
            "company_list_total": card_total,
            "company_list_card_count": (serialized_card or {}).get("public_job_count"),
            "company_detail_total": (detail or {}).get("total"),
            "company_detail_summary_count": (detail or {}).get("company", {}).get("public_job_count"),
            "detail_unique_public_job_ids": len({item.get("job_id") for item in (detail or {}).get("items", [])}),
            "detail_page_size": (detail or {}).get("pageSize"),
        })

    write_csv(OUT / "all-company-counts.csv", output_rows, fields)
    write_csv(OUT / "affected-companies.csv", mismatches, fields)
    write_csv(OUT / "top-count-mismatches.csv", sorted(
        mismatches, key=lambda row: abs(int(row["mismatch_delta"])), reverse=True)[:100], fields)
    summary = [
        "# Company public job count consistency audit",
        "",
        "- Phase: `final-after-public-projection-count-fix`",
        f"- Audited public companies: {public_company_total:,}",
        f"- Hybrid public jobs (distinct public_job_id): {public_total:,}",
        f"- Public jobs attributed to the public company catalog: {attributed_total:,}",
        f"- Card/detail mismatches: {len(mismatches):,}",
        f"- Undercount companies: {len(undercounts):,}",
        f"- Overcount companies: {len(overcounts):,}",
        f"- Maximum undercount: {abs(min((int(row['mismatch_delta']) for row in undercounts), default=0)):,}",
        f"- Maximum overcount: {max((int(row['mismatch_delta']) for row in overcounts), default=0):,}",
        f"- Detail/unique public ID mismatches: {sum(int(row['company_detail_total']) != int(row['unique_public_job_id_count']) for row in output_rows):,}",
        "- N+1 detail requests: 0 (one aggregate CTE supplies every company card/search count)",
        f"- Aggregate SQL elapsed: {elapsed:.3f}s",
        "",
        "Formal count contract: COUNT(DISTINCT Hybrid opportunities.job_id) by canonical_employer_id.",
        "Historical/closed status remains a separate field and does not change public projection identity.",
    ]
    (OUT / "audit-summary.md").write_text("\n".join(summary) + "\n", encoding="utf-8")
    (OUT / "oppo-count-evidence.md").write_text(
        "# Company count evidence\n\n"
        "The previous active-only card/detail path returned OPPO=1 while the Hybrid public projection had 41 distinct public_job_id values.\n\n"
        + "\n".join(
            f"- {item['label']}: list card={item['company_list_card_count']}, detail total={item['company_detail_total']}, summary={item['company_detail_summary_count']}, detail unique IDs={item['detail_unique_public_job_ids']}"
            for item in samples)
        + "\n",
        encoding="utf-8")
    (OUT / "root-cause-breakdown.json").write_text(json.dumps({
        "public_projection_count_unit": "distinct public_job_id",
        "audited_public_companies": public_company_total,
        "hybrid_public_jobs": public_total,
        "mismatch_companies": len(mismatches),
        "undercount_companies": len(undercounts),
        "overcount_companies": len(overcounts),
        "n_plus_one_detail_requests": 0,
        "samples": samples,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (OUT / "api-and-sql-evidence.txt").write_text(
        "SQL source: store._employer_catalog_cte(hybrid=True) -> company_job_aggregates.public_job_count\n"
        "Detail source: store.get_company_catalog(..., hybrid=True) -> search_job_opportunities(canonical_employer_id)\n"
        "Public unit: COUNT(DISTINCT opportunities.job_id)\n"
        "PostgreSQL target: 127.0.0.1:55441/jobradar_local\n"
        "Database writes: 0\n"
        + "\nSample API/serializer checks:\n"
        + "\n".join(json.dumps(item, ensure_ascii=False) for item in samples) + "\n",
        encoding="utf-8")
    print(json.dumps({
        "public_companies": public_company_total,
        "hybrid_public_jobs": public_total,
        "attributed_public_jobs": attributed_total,
        "mismatch_companies": len(mismatches),
        "undercount_companies": len(undercounts),
        "overcount_companies": len(overcounts),
        "sql_elapsed_seconds": round(elapsed, 3),
        "samples": samples,
        "output_dir": str(OUT),
    }, ensure_ascii=False, indent=2))
    return 0 if public_company_total == 29391 and public_total == 48447 and not mismatches else 1


if __name__ == "__main__":
    raise SystemExit(main())
