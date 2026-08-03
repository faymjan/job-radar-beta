#!/usr/bin/env python3
"""Read-only post-write invariants for an explicitly approved verification batch."""

from __future__ import annotations

import argparse
import json
import os


REQUIRED_TABLES = (
    "manual_company_verification_reviews",
    "manual_verification_current_employers",
    "manual_verification_company_candidates",
    "manual_verification_evidence",
    "manual_verification_job_assignments",
    "manual_verification_conflicts",
    "manual_verification_mapping_history",
    "manual_verification_write_batches",
)


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch-id", required=True)
    parser.add_argument(
        "--database-url",
        default=os.environ.get("JOBRADAR_DATABASE_URL", ""),
        help="PostgreSQL URL; validation always uses a read-only transaction",
    )
    return parser.parse_args()


def main():
    options = parse_args()
    if not options.database_url:
        raise SystemExit("--database-url or JOBRADAR_DATABASE_URL is required")
    import psycopg
    from psycopg.rows import dict_row

    connection = psycopg.connect(options.database_url, row_factory=dict_row)
    try:
        connection.execute("BEGIN TRANSACTION READ ONLY")
        table_rows = connection.execute(
            """SELECT table_name FROM information_schema.tables
                WHERE table_schema='public' AND table_name=ANY(%s)""",
            (list(REQUIRED_TABLES),),
        ).fetchall()
        existing = {row["table_name"] for row in table_rows}
        missing = sorted(set(REQUIRED_TABLES) - existing)
        if missing:
            print(json.dumps({
                "status": "BLOCKED_SCHEMA_NOT_APPLIED",
                "missing_tables": missing,
                "database_modified_count": 0,
            }, ensure_ascii=False, indent=2))
            return 2

        batch = connection.execute(
            """SELECT batch_id,status,review_count,candidate_count,assignment_count,
                      jobs_before,raw_source_records_before,openings_before
                 FROM manual_verification_write_batches WHERE batch_id=%s""",
            (options.batch_id,),
        ).fetchone()
        checks = {}
        checks["batch_exists"] = bool(batch)
        checks["batch_not_failed"] = bool(batch and batch["status"] != "FAILED")
        current_counts = connection.execute(
            """SELECT (SELECT COUNT(*) FROM jobs) jobs,
                      (SELECT COUNT(*) FROM raw_job_source_record) raw_source_records,
                      (SELECT COUNT(*) FROM job_openings) openings"""
        ).fetchone()
        checks["no_jobs_or_source_records_deleted"] = bool(
            batch
            and current_counts["jobs"] >= batch["jobs_before"]
            and current_counts["raw_source_records"] >= batch["raw_source_records_before"]
            and current_counts["openings"] >= batch["openings_before"]
        )
        checks["raw_notes_present"] = not bool(connection.execute(
            """SELECT 1 FROM manual_company_verification_reviews
                WHERE write_batch_id=%s AND user_note_raw IS NULL LIMIT 1""",
            (options.batch_id,),
        ).fetchone())
        checks["current_employers_preserved"] = not bool(connection.execute(
            """SELECT 1 FROM manual_company_verification_reviews r
           LEFT JOIN manual_verification_current_employers current
                  ON current.review_id=r.review_id
               WHERE r.write_batch_id=%s AND current.review_id IS NULL LIMIT 1""",
            (options.batch_id,),
        ).fetchone())
        checks["candidate_names_not_concatenated"] = not bool(connection.execute(
            """SELECT 1 FROM manual_verification_company_candidates c
                JOIN manual_company_verification_reviews r USING(review_id)
               WHERE r.write_batch_id=%s
                 AND (c.confirmed_company_name LIKE '%%,%%'
                      OR c.confirmed_company_name LIKE '%%，%%') LIMIT 1""",
            (options.batch_id,),
        ).fetchone())
        checks["no_unapproved_assignments"] = not bool(connection.execute(
            """SELECT 1 FROM manual_verification_job_assignments a
                JOIN manual_company_verification_reviews r USING(review_id)
               WHERE r.write_batch_id=%s
                 AND (a.assignment_status<>'APPROVED' OR a.confidence<0.85) LIMIT 1""",
            (options.batch_id,),
        ).fetchone())
        checks["no_orphan_assignments"] = not bool(connection.execute(
            """SELECT 1 FROM manual_verification_job_assignments a
                JOIN manual_company_verification_reviews r USING(review_id)
           LEFT JOIN employer_entities e ON e.employer_id=a.approved_employer_entity_id
               WHERE r.write_batch_id=%s AND e.employer_id IS NULL LIMIT 1""",
            (options.batch_id,),
        ).fetchone())
        passed = all(checks.values())
        print(json.dumps({
            "status": "PASS" if passed else "FAIL",
            "batch_id": options.batch_id,
            "checks": checks,
            "database_modified_count": 0,
        }, ensure_ascii=False, indent=2))
        return 0 if passed else 1
    finally:
        connection.rollback()
        connection.close()


if __name__ == "__main__":
    raise SystemExit(main())
