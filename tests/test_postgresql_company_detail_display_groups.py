#!/usr/bin/env python3
"""Guarded PostgreSQL parity for company-detail root display groups."""

import os
import sys
import uuid


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
sys.path.insert(0, os.path.dirname(__file__))

from postgres_test_guard import load_target, verify_connection


TARGET = load_target(require_writes=True)
os.environ.update({
    "DATABASE_BACKEND": "postgresql",
    "DATABASE_URL": TARGET.url,
    "ENABLE_HYBRID_JOB_READ": "0",
    "SESSION_SECRET": "company-groups-pg-session-secret",
    "SIGN_SECRET": "company-groups-pg-sign-secret",
    "CSRF_SECRET": "company-groups-pg-csrf-secret",
    "SYNC_SECRET": "company-groups-pg-sync-secret",
})

import company_public_quality
import db
import store


def main():
    identity_connection = store.conn()
    try:
        verify_connection(identity_connection, TARGET)
    finally:
        identity_connection.close()

    token = uuid.uuid4().hex[:12]
    company = f"PG展示组测试公司{token}"
    company_id = store.company_key(company)
    root_one = f"pg-display-root-one-{token}"
    root_two = f"pg-display-root-two-{token}"
    now = store.now_iso()
    connection = store.conn()
    connection.execute(
        """INSERT INTO employer_entities(
             employer_id,canonical_name,public_tier,public_tier_rule_version,
             created_at,updated_at) VALUES(?,?,?,?,?,?)""",
        (company_id, company, "C", company_public_quality.TIER_RULE_VERSION,
         now, now),
    )
    connection.commit()
    connection.close()

    for root_id, source_id in (
            (root_one, f"pg-display-source-one-{token}"),
            (root_two, f"pg-display-source-two-{token}")):
        payload = {
            "job_id": root_id,
            "company": company,
            "position": "UI设计、交互设计",
            "location": "深圳;南京",
            "batch": "校园招聘",
            "jiebie_years": [2027],
            "requirements": "面向应届毕业生",
            "apply_url": "https://example.test/campus/design",
            "deadline_status": "OPEN",
            "deadline_at": "2027-12-31",
            "sources": [source_id],
        }
        result = store.upsert_job(
            payload, source_records={source_id: payload}, resolve_identity=False)
        assert result == "new", (root_id, result)

    connection = store.conn()
    connection.executemany(
        """INSERT INTO job_openings(
             opening_id,parent_job_id,company,position,normalized_position,
             location,batch,jiebie_years,requirements,apply_url,
             deadline_status,deadline_at,extraction_method,extraction_version,
             confidence,evidence,review_status,created_at,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        [
            (f"pg-opening-primary-{token}", root_one, company, "UI设计", "ui",
             "深圳", "校园招聘", "[2027]", "面向应届毕业生",
             "https://example.test/campus/design", "OPEN", "2027-12-31",
             "test", "test-v1", 1.0, "{}", "structured", "2026-01-01", "2026-01-01"),
            (f"pg-opening-interaction-{token}", root_one, company, "交互设计", "interaction",
             "南京", "校园招聘", "[2027]", "面向应届毕业生",
             "https://example.test/campus/design", "OPEN", "2027-12-31",
             "test", "test-v1", 1.0, "{}", "structured", "2026-01-02", "2026-01-02"),
            (f"pg-opening-other-{token}", root_two, company, "UI设计", "ui",
             "深圳", "校园招聘", "[2027]", "面向应届毕业生",
             "https://example.test/campus/design", "OPEN", "2027-12-31",
             "test", "test-v1", 1.0, "{}", "structured", "2026-02-01", "2026-02-01"),
        ],
    )
    connection.commit()
    connection.close()

    first = store.get_company_catalog("pg-display-user", company_id, 1, 1)
    second = store.get_company_catalog("pg-display-user", company_id, 2, 1)
    assert first["total"] == second["total"] == 2
    assert first["company"]["active_job_count"] == 2
    groups = first["items"] + second["items"]
    assert {item["display_group_id"] for item in groups} == {root_one, root_two}
    grouped = next(item for item in groups if item["display_group_id"] == root_one)
    assert grouped["job_id"] == f"pg-opening-primary-{token}"
    assert grouped["opening_count"] == grouped["direction_count"] == 2
    assert set(grouped["directions"]) == {"UI设计", "交互设计"}
    assert next(item for item in groups if item["display_group_id"] == root_two)[
        "opening_count"] == 1

    print("postgresql company detail display groups: PASS")
    db.close_pool()


if __name__ == "__main__":
    raise SystemExit(main())
