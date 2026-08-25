#!/usr/bin/env python3
"""Guarded PostgreSQL regression for public core-field display projection."""

import os
import sys
import uuid


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
sys.path.insert(0, os.path.join(ROOT, "tests"))

from postgres_test_guard import load_target, verify_connection


TARGET = load_target(require_writes=True)
os.environ.update({
    "DATABASE_BACKEND": "postgresql",
    "DATABASE_URL": TARGET.url,
    "ENABLE_HYBRID_JOB_READ": "1",
    "JOBRADAR_DATA_DIR": "/private/tmp/jobradar-public-core-display-test",
    "SESSION_SECRET": "public-core-display-pg-session-secret",
    "SIGN_SECRET": "public-core-display-pg-sign-secret",
    "CSRF_SECRET": "public-core-display-pg-csrf-secret",
    "SYNC_SECRET": "public-core-display-pg-sync-secret",
})

import company_public_quality
import db
import governance_facts
import server
import store


def _assert_core_display(public, *, location=None, industry=None, nature=None):
    if location is not None:
        assert public["location"] == location, public
        assert str(public["location"]).strip()
    if industry is not None:
        assert public["industry"] == industry, public
        assert str(public["industry"]).strip()
    if nature is not None:
        assert public["enterprise_nature_display"] == nature, public
        assert str(public["enterprise_nature_display"]).strip()


def main():
    identity_connection = store.conn()
    try:
        verify_connection(identity_connection, TARGET)
    finally:
        identity_connection.close()
    store.init_db()

    token = uuid.uuid4().hex[:12]
    confirmed_company = f"公共字段确认公司{token}"
    pending_company = f"公共字段待确认公司{token}"
    confirmed_company_id = store.company_key(confirmed_company)
    pending_company_id = store.company_key(pending_company)
    confirmed_job_id = f"public-core-confirmed-{token}"
    pending_job_id = f"public-core-pending-{token}"

    for job_id, company, location, industry in (
        (confirmed_job_id, confirmed_company, "原始地点", "原始行业"),
        (pending_job_id, pending_company, "", ""),
    ):
        payload = {
            "job_id": job_id,
            "company": company,
            "position": "公共字段回归工程师",
            "location": location,
            "industry": industry,
            "requirements": "公开岗位要求",
            "apply_url": f"https://example.test/{job_id}",
            "deadline_status": "OPEN",
            "deadline_at": "2099-12-31",
            "sources": [f"public-core-source-{token}"],
        }
        assert store.upsert_job(
            payload,
            source_records={payload["sources"][0]: payload},
            resolve_identity=False,
        ) == "new"

    now = store.now_iso()
    connection = store.conn()
    review_batch_id = f"public-core-display-batch-{token}"
    connection.execute(
        """INSERT INTO company_organization_review_batches(
             review_batch_id,batch_type,batch_status,input_manifest,
             input_manifest_sha256,expected_entity_count,expected_job_count,
             rollback_status,created_at,updated_at)
           VALUES(?,'PUBLIC_CORE_DISPLAY_TEST','DRAFT','{}',?,2,2,
                  'NOT_REQUIRED',?,?)""",
        (review_batch_id, "0" * 64, now, now),
    )
    for company_id, company, raw_industry in (
        (confirmed_company_id, confirmed_company, "实体原始行业"),
        (pending_company_id, pending_company, "不应公开的原始行业"),
    ):
        connection.execute(
            """INSERT INTO employer_entities(
                 employer_id,canonical_name,industry,employer_status,mapping_status,
                 public_quality_status,public_quality_rule_version,public_tier,
                 public_tier_rule_version,created_at,updated_at)
               VALUES(?,?,?,'ACTIVE','MAPPED','PUBLIC_READY',?,'B',?,?,?)""",
            (company_id, company, raw_industry,
             company_public_quality.RULE_VERSION,
             company_public_quality.TIER_RULE_VERSION, now, now),
        )
    for job_id, company_id, company in (
        (confirmed_job_id, confirmed_company_id, confirmed_company),
        (pending_job_id, pending_company_id, pending_company),
    ):
        connection.execute(
            """INSERT INTO job_subject_assignments(
                 assignment_id,canonical_employer_id,recruiting_organization_id,
                 job_display_subject,raw_source_name,canonical_job_id,root_job_id,
                 review_id,review_batch_id,assignment_status,idempotency_key,
                 created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,'CONFIRMED',?,?,?)""",
            (f"assignment-{job_id}", company_id, None, company, company,
             job_id, job_id, f"review-{job_id}", review_batch_id,
             f"assignment-key-{job_id}", now, now),
        )
    connection.commit()
    connection.close()

    store.upsert_governance_fact(
        "company", confirmed_company_id, "industry", "人工智能",
        source_type="test", source_ref="postgres-regression",
        evidence={"value": "人工智能"},
    )
    store.upsert_governance_fact(
        "company", confirmed_company_id, "enterprise_nature", "民营企业",
        source_type="test", source_ref="postgres-regression",
        evidence={"value": "民营企业"},
    )
    store.upsert_governance_fact(
        "job", confirmed_job_id, "job_work_location", "上海",
        source_type="test", source_ref="postgres-regression",
        evidence={"value": "上海"},
    )
    store.upsert_governance_fact(
        "company", pending_company_id, "industry", "",
        source_type="test", source_ref="postgres-regression",
        evidence={"pending": True}, review_required=True,
    )
    store.upsert_governance_fact(
        "company", pending_company_id, "enterprise_nature", "",
        source_type="test", source_ref="postgres-regression",
        evidence={"pending": True}, review_required=True,
    )
    store.upsert_governance_fact(
        "job", pending_job_id, "job_work_location", "",
        source_type="test", source_ref="postgres-regression",
        evidence={"pending": True}, review_required=True,
    )

    companies, total, _, _ = store.list_companies(
        "public-core-display-user", keyword=token, page=1, page_size=20,
        hybrid=True,
    )
    assert total == 2, (total, companies)
    companies_by_id = {row["company_key"]: row for row in companies}
    confirmed_row = companies_by_id[confirmed_company_id]
    pending_row = companies_by_id[pending_company_id]
    assert confirmed_row["industry"] == "人工智能"
    assert confirmed_row["enterprise_nature"] == "民营企业"
    assert pending_row["industry"] == governance_facts.INDUSTRY_PENDING_LABEL
    assert pending_row["enterprise_nature"] is None

    confirmed_detail = store.get_company_catalog(
        "public-core-display-user", confirmed_company_id, hybrid=True)
    pending_detail = store.get_company_catalog(
        "public-core-display-user", pending_company_id, hybrid=True)
    assert confirmed_detail and pending_detail
    assert confirmed_detail["company"]["industry"] == confirmed_row["industry"]
    assert confirmed_detail["company"]["enterprise_nature"] == confirmed_row[
        "enterprise_nature"]
    assert pending_detail["company"]["industry"] == pending_row["industry"]
    assert pending_detail["company"]["enterprise_nature"] is None
    assert confirmed_detail["items"][0]["location"] == "上海"
    assert pending_detail["items"][0]["location"] == (
        governance_facts.JOB_LOCATION_PENDING_LABEL)

    confirmed_public = server._company_public(confirmed_detail["company"])
    pending_public = server._company_public(pending_detail["company"])
    _assert_core_display(
        confirmed_public, industry="人工智能", nature="民营企业")
    _assert_core_display(
        pending_public,
        industry=governance_facts.INDUSTRY_PENDING_LABEL,
        nature=governance_facts.ENTERPRISE_NATURE_PENDING_LABEL,
    )

    job_rows, job_total, _, _ = store.search_job_opportunities(
        {"company": token}, 1, 20, hybrid=True)
    assert job_total == 2, (job_total, job_rows)
    public_jobs = {
        row["job_id"]: server._job_public(row, list_view=True)
        for row in job_rows
    }
    _assert_core_display(
        public_jobs[confirmed_job_id],
        location="上海",
        industry="人工智能",
        nature="民营企业",
    )

    confirmed_target = store.project_public_core_fields(
        store.get_job_opportunity_target(confirmed_job_id), hybrid=True)
    pending_target = store.project_public_core_fields(
        store.get_job_opportunity_target(pending_job_id), hybrid=True)
    _assert_core_display(
        server._job_public(confirmed_target),
        location="上海",
        industry="人工智能",
        nature="民营企业",
    )
    _assert_core_display(
        server._job_public(pending_target),
        location=governance_facts.JOB_LOCATION_PENDING_LABEL,
        industry=governance_facts.INDUSTRY_PENDING_LABEL,
        nature=governance_facts.ENTERPRISE_NATURE_PENDING_LABEL,
    )
    _assert_core_display(
        public_jobs[pending_job_id],
        location=governance_facts.JOB_LOCATION_PENDING_LABEL,
        industry=governance_facts.INDUSTRY_PENDING_LABEL,
        nature=governance_facts.ENTERPRISE_NATURE_PENDING_LABEL,
    )

    unsafe = server._job_public({
        "job_id": f"public-core-unsafe-{token}",
        "company": "安全显示公司",
        "position": "工程师",
        "location": "optLocation123",
        "job_work_location_status": "CONFIRMED",
        "industry": "org_internal_industry",
        "industry_status": "CONFIRMED",
        "enterprise_nature": "co_internal_nature",
        "enterprise_nature_status": "MANUAL_CONFIRMED",
    })
    _assert_core_display(
        unsafe,
        location=governance_facts.JOB_LOCATION_PENDING_LABEL,
        industry=governance_facts.INDUSTRY_PENDING_LABEL,
        nature=governance_facts.ENTERPRISE_NATURE_PENDING_LABEL,
    )

    print({
        "postgresqlProjection": "PASS",
        "companyListDetailParity": "PASS",
        "pendingCoreFieldsNeverBlank": "PASS",
        "confirmedGovernanceSurvivesHybrid": "PASS",
        "internalIdentifierFallbacks": 0,
    })
    db.close_pool()


if __name__ == "__main__":
    raise SystemExit(main())
