#!/usr/bin/env python3
"""PostgreSQL coverage for recruitment-first company quality ordering."""

import json
import os
import sys
import uuid


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from postgres_test_guard import load_target, verify_connection


TARGET = load_target(require_writes=True)
os.environ["DATABASE_BACKEND"] = "postgresql"
os.environ["DATABASE_URL"] = TARGET.url
os.environ.setdefault("DB_POOL_MIN_SIZE", "1")
os.environ.setdefault("DB_POOL_MAX_SIZE", "4")
os.environ.setdefault("DB_STATEMENT_TIMEOUT", "60000")
os.environ.setdefault("ENABLE_HYBRID_JOB_READ", "1")
os.environ.setdefault("SESSION_SECRET", "company-sort-test-session-secret")
os.environ.setdefault("SIGN_SECRET", "company-sort-test-sign-secret")
os.environ.setdefault("CSRF_SECRET", "company-sort-test-csrf-secret")
os.environ.setdefault("SYNC_SECRET", "company-sort-test-sync-secret")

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
    pending_job = {
        "job_id": f"pg-company-name-pending-{token}",
        "company": "",
        "position": "数据工程师",
        "company_nature": "央企（中央企业）",
        "company_name_status": "NAME_PENDING",
        "public_name_status": "INVALID_PUBLIC_NAME",
        "public_name_reasons": ["INVALID_PUBLIC_NAME", "CATEGORY_LABEL_AS_NAME"],
        "sources": [f"pg-company-name-source-{token}"],
        "source_job_key": f"pg-company-name-source-{token}:record-1",
    }
    source_id = pending_job["sources"][0]
    assert store.upsert_job(
        pending_job, source_records={source_id: pending_job}) == "new"
    pending_connection = store.conn()
    pending_row = pending_connection.execute(
        "SELECT company,position FROM jobs WHERE job_id=?",
        (pending_job["job_id"],),
    ).fetchone()
    pending_source = pending_connection.execute(
        "SELECT company,position,raw_json FROM job_source_records WHERE source_id=? AND job_id=?",
        (source_id, pending_job["job_id"]),
    ).fetchone()
    pending_connection.close()
    assert pending_row["company"] == "" and pending_row["position"] == "数据工程师"
    assert pending_source["company"] == "" and pending_source["position"] == "数据工程师"
    pending_raw = json.loads(pending_source["raw_json"])
    assert pending_raw["company_name_status"] == "NAME_PENDING"
    assert pending_raw["public_name_status"] == "INVALID_PUBLIC_NAME"
    assert pending_raw["public_name_reasons"] == [
        "INVALID_PUBLIC_NAME", "CATEGORY_LABEL_AS_NAME"]
    prefix = f"PG排序{token}"
    active_name = prefix + "普通在招公司"
    inactive_brand_name = prefix + "知名暂无在招公司"
    unknown_brand_name = prefix + "状态待核实公司"
    active_id = store.company_key(active_name)
    inactive_brand_id = store.company_key(inactive_brand_name)
    unknown_brand_id = store.company_key(unknown_brand_name)
    now = store.now_iso()

    connection = store.conn()
    for company_id, company_name, tier, quality, reliability in (
            (active_id, active_name, "B", 70, 70),
            (inactive_brand_id, inactive_brand_name, "C", 99, 99),
            (unknown_brand_id, unknown_brand_name, "B", 90, 90)):
        connection.execute("""INSERT INTO employer_entities(
            employer_id,canonical_name,public_tier,public_tier_rule_version,
            profile_completeness_score,source_reliability_score,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?)""", (
            company_id, company_name, tier,
            company_public_quality.TIER_RULE_VERSION,
            quality, reliability, now, now))
    for company_id, priority, rationale in (
            (inactive_brand_id, 100, "audited inactive brand fixture"),
            (unknown_brand_id, 90, "audited unknown-status brand fixture")):
        connection.execute("""INSERT INTO company_brand_priorities(
            company_key,priority,rationale,source,verified_by,verified_at,
            created_at,updated_at) VALUES(?,?,?,'maintained test fixture','test',?,?,?)""", (
            company_id, priority, rationale, now, now, now))
    connection.commit()
    connection.close()

    for suffix, company_name, deadline_status in (
            ("active", active_name, "OPEN"),
            ("unknown", unknown_brand_name, "UNKNOWN")):
        job_id = f"pg-sort-{suffix}-{token}"
        source_id = f"pg-sort-source-{suffix}-{token}"
        payload = {
            "job_id": job_id,
            "company": company_name,
            "position": "产品经理",
            "location": "上海",
            "industry": "科技",
            "company_nature": "民营企业",
            "requirements": "负责产品规划；本科及以上学历",
            "apply_url": f"https://example.test/{job_id}",
            "deadline_status": deadline_status,
            "deadline_at": "2027-12-31" if deadline_status == "OPEN" else "",
            "sources": [source_id],
        }
        assert store.upsert_job(
            payload, source_records={source_id: payload}) == "new"

    # The current public opportunity contract resolves a job to its employer
    # through a confirmed subject assignment.  The old fixture relied on the
    # pre-0028 name-only fallback, so both jobs were intentionally invisible
    # after the migration bootstrap and the sort assertion was stale.
    assignment_connection = store.conn()
    review_batch_id = f"pg-sort-batch-{token}"
    assignment_connection.execute(
        """INSERT INTO company_organization_review_batches(
             review_batch_id,batch_type,batch_status,input_manifest,
             input_manifest_sha256,created_at,updated_at)
           VALUES(?,'test_fixture','APPROVED','{}','fixture',?,?)""",
        (review_batch_id, now, now),
    )
    for suffix, company_id in (("active", active_id), ("unknown", unknown_brand_id)):
        job_id = f"pg-sort-{suffix}-{token}"
        assignment_connection.execute(
            """INSERT INTO job_subject_assignments(
                 assignment_id,canonical_employer_id,recruiting_organization_id,
                 job_display_subject,raw_source_name,canonical_job_id,root_job_id,
                 review_id,review_batch_id,assignment_status,idempotency_key,
                 created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,'CONFIRMED',?,?,?)""",
            (f"pg-sort-assignment-{suffix}-{token}", company_id, None,
             "测试公开主体", "测试公开来源", job_id, job_id,
             f"pg-sort-review-{suffix}-{token}", review_batch_id,
             f"pg-sort-assignment-key-{suffix}-{token}", now, now),
        )
    assignment_connection.commit()
    assignment_connection.close()

    items, total, _, _ = store.list_companies(
        "company-sort-user", keyword=prefix, page=1, page_size=20,
        sort="quality", hybrid=True)
    assert total == 3
    actual_order = [item["company_key"] for item in items]
    assert actual_order == [active_id, inactive_brand_id, unknown_brand_id], [
        (item["company"], item["has_verified_active_openings"],
         item["brand_priority"], item["active_opening_count"])
        for item in items]
    assert items[0]["has_verified_active_openings"] is True
    assert items[0]["active_opening_count"] == 1
    assert items[0]["brand_priority"] == 0
    assert items[1]["brand_priority"] == 100
    assert items[1]["has_verified_active_openings"] is False
    assert items[2]["brand_priority"] == 90
    assert items[2]["active_opening_count"] == 0
    assert "verified active Hybrid public openings first" in items[0]["final_sort_reason"]

    active, active_total, _, _ = store.list_companies(
        "company-sort-user", keyword=prefix, status="active", page=1,
        page_size=20, sort="quality", hybrid=True)
    assert active_total == 1
    assert [item["company_key"] for item in active] == [active_id]
    inactive, inactive_total, _, _ = store.list_companies(
        "company-sort-user", keyword=prefix, status="inactive", page=1,
        page_size=20, sort="quality", hybrid=True)
    assert inactive_total == 2
    assert [item["company_key"] for item in inactive] == [
        inactive_brand_id, unknown_brand_id]

    print("postgresql company sorting: PASS")
    print({
        "database": TARGET.database,
        "ordering": [item["company"] for item in items],
        "activeTotal": active_total,
        "inactiveTotal": inactive_total,
        "unknownStatusPromoted": False,
    })
    db.close_pool()


if __name__ == "__main__":
    main()
