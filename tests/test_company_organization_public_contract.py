#!/usr/bin/env python3
"""Focused portable coverage for the v0026 public read contract."""

import os
import shutil
import sys
import tempfile


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")


def main():
    data_dir = tempfile.mkdtemp(prefix="jobradar-company-org-contract-")
    os.environ.update({
        "DATABASE_BACKEND": "sqlite",
        "DATABASE_URL": "",
        "JOBRADAR_DATA_DIR": data_dir,
        "SESSION_SECRET": "company-org-session-secret",
        "SIGN_SECRET": "company-org-sign-secret",
        "CSRF_SECRET": "company-org-csrf-secret",
        "SYNC_SECRET": "company-org-sync-secret",
        "SECURE_COOKIE": "0",
    })
    sys.path.insert(0, APP)
    import company_public_quality
    import server
    import store

    try:
        store.init_db()
        jobs = (
            ("nature-private", "Alpha集团", "产品经理", "上海"),
            ("nature-central", "Beta集团", "财务经理", "北京"),
            ("nature-other-state", "Gamma集团", "审计经理", "上海"),
            ("nature-pending", "Pending公司", "运营经理", "上海"),
            ("invalid-fallback", "Alpha集团研究院", "研究员", "上海"),
            ("assigned-org", "Alpha招聘中心来源", "招聘专员", "广州"),
        )
        for job_id, company, position, location in jobs:
            assert store.upsert_job({
                "job_id": job_id, "company": company, "position": position,
                "location": location, "requirements": "公开岗位要求",
                "apply_url": f"https://example.test/{job_id}",
                "deadline_status": "OPEN", "sources": ["official"],
            }) == "new"

        now = store.now_iso()
        connection = store.conn()
        nature_by_company = {
            "Alpha集团": ("民营企业", "MANUAL_CONFIRMED"),
            "Beta集团": ("央企", "SAFE_NORMALIZED"),
            "Gamma集团": ("其他国有企业", "CONDITIONAL_NORMALIZED"),
            "Pending公司": (None, "PENDING_REVIEW"),
            "Alpha集团研究院": (None, "PENDING_REVIEW"),
            "Alpha招聘中心来源": (None, "PENDING_REVIEW"),
        }
        for company, (nature, status) in nature_by_company.items():
            employer_id = store.company_key(company)
            connection.execute("""INSERT INTO employer_entities(
                employer_id,canonical_name,employer_status,mapping_status,
                public_quality_status,public_quality_rule_version,
                public_tier,public_tier_rule_version,enterprise_nature,
                enterprise_nature_status,created_at,updated_at)
                VALUES(?,?,'ACTIVE','MAPPED','PUBLIC_READY',?,'B',?,?,?,?,?)""", (
                    employer_id, company, company_public_quality.RULE_VERSION,
                    company_public_quality.TIER_RULE_VERSION, nature, status, now, now))
        connection.execute("""UPDATE employer_entities SET
            public_quality_status='IDENTITY_CONFLICT',public_quality_rule_version=?
            WHERE employer_id=?""", (
                company_public_quality.RULE_VERSION,
                store.company_key("Alpha集团研究院")))

        alpha_row = connection.execute(
            "SELECT employer_id FROM employer_entities WHERE canonical_name=?",
            ("Alpha集团",)).fetchone()
        assert alpha_row, "upsert_job must create the existing canonical fallback entity"
        alpha_id = alpha_row["employer_id"]
        connection.execute("""INSERT INTO recruiting_organizations(
            recruiting_organization_id,canonical_employer_id,full_name,
            organization_type,job_display_name,manual_confirmation_status,
            raw_source_name,review_batch_id,created_at,updated_at)
            VALUES(?,?,?,?,?,'CONFIRMED',?,?,?,?)""", (
                "org_alpha", alpha_id, "Alpha集团招聘中心", "CENTER",
                "Alpha集团招聘中心", "Alpha招聘中心来源", "test-batch", now, now))
        for index in (1, 2):
            connection.execute("""INSERT INTO job_subject_assignments(
                assignment_id,canonical_employer_id,recruiting_organization_id,
                job_display_subject,raw_source_name,canonical_job_id,root_job_id,
                review_id,review_batch_id,assignment_status,idempotency_key,
                created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,'CONFIRMED',?,?,?)""", (
                    f"assignment-{index}", alpha_id, "org_alpha",
                    "Alpha集团招聘中心", "Alpha招聘中心来源", "assigned-org",
                    "assigned-org", f"review-{index}", "test-batch",
                    f"assignment-key-{index}", now, now))
        for canonical_job_id, employer_id, production_job_id in (
                ("fusion-detail-alpha", store.company_key("Beta集团"), "nature-private"),
                ("fusion-ambiguous-a", alpha_id, "nature-pending"),
                ("fusion-ambiguous-b", store.company_key("Beta集团"), "nature-pending")):
            connection.execute("""INSERT INTO fusion_canonical_jobs(
                canonical_job_id,canonical_employer_id,canonical_title,
                production_job_id,created_at,updated_at)
                VALUES(?,?,?,?,?,?)""", (
                    canonical_job_id, employer_id, "测试岗位", production_job_id,
                    now, now))
        connection.commit()
        connection.close()
        user_id = store.create_user(
            "contract@example.test", "契约测试", "hash", "salt")
        connection = store.conn()
        connection.execute("""INSERT INTO applications(
            user_id,job_id,status,note,created_at,updated_at)
            VALUES(?,?,'intended','',?,?)""", (
                user_id, "assigned-org", now, now))
        connection.commit()
        connection.close()

        def search(filters, page=1, page_size=50):
            return store.search_job_opportunities(
                filters, page=page, page_size=page_size, hybrid=False)

        private, private_total, _, _ = search({"enterprise_nature": "民营企业"})
        assert private_total == 2
        assert {row["job_id"] for row in private} == {"nature-private", "assigned-org"}
        assert all(row["enterprise_nature"] == "民营企业" for row in private)

        pending, pending_total, _, _ = search({"enterprise_nature": "待确认"})
        assert pending_total == 2
        assert {row["job_id"] for row in pending} == {"nature-pending", "invalid-fallback"}
        assert all(row["enterprise_nature"] is None for row in pending)
        invalid = next(row for row in pending if row["job_id"] == "invalid-fallback")
        assert invalid["canonical_employer_id"] is None
        # A source name without a reliable canonical mapping must not be
        # promoted into the canonical-employer field.  Keep it as source
        # evidence and expose the field-specific pending state instead.
        assert invalid["canonical_employer_name"] == "规范主体待确认"
        assert invalid["source_display_subject"] == "Alpha集团研究院"

        central, central_total, _, _ = search({"enterprise_nature": "央企"})
        other_state, other_state_total, _, _ = search(
            {"enterprise_nature": "其他国有企业"})
        assert central_total == other_state_total == 1
        assert central[0]["job_id"] == "nature-central"
        assert other_state[0]["job_id"] == "nature-other-state"
        assert not ({row["job_id"] for row in central}
                    & {row["job_id"] for row in other_state})

        nature_or, nature_or_total, _, _ = search(
            {"enterprise_nature": "央企,其他国有企业"})
        assert nature_or_total == 2
        assert {row["job_id"] for row in nature_or} == {
            "nature-central", "nature-other-state"}
        cross_dimension, cross_total, _, _ = search({
            "enterprise_nature": "民营企业", "location": "上海"})
        assert cross_total == 1 and cross_dimension[0]["job_id"] == "nature-private"

        canonical, canonical_total, _, _ = search(
            {"canonical_employer_id": alpha_id})
        assert canonical_total == 2
        assert {row["job_id"] for row in canonical} == {
            "nature-private", "assigned-org"}
        organization, organization_total, _, _ = search(
            {"recruiting_organization_id": "org_alpha"})
        assert organization_total == 1
        assert organization[0]["job_id"] == "assigned-org"
        assert organization[0]["job_display_subject"] == "Alpha集团招聘中心"
        assert organization[0]["source_display_subject"] == "Alpha招聘中心来源"

        first, total, _, _ = search({}, page=1, page_size=3)
        second, total_again, _, _ = search({}, page=2, page_size=3)
        assert total == total_again == 6
        assert len({row["job_id"] for row in first + second}) == 6

        ranked, ranked_total, _, _ = search({"keyword": "Alpha集团招聘中心"})
        assert ranked_total == 1 and ranked[0]["job_id"] == "assigned-org"
        facets = store.get_job_filter_facets(hybrid=False)
        nature_counts = {row["value"]: row["count"]
                         for row in facets["enterpriseNatures"]}
        assert nature_counts == {
            "央企": 1, "其他国有企业": 1, "民营企业": 2, "待确认": 2}
        organizations = {row["value"]: row["count"]
                         for row in facets["recruitingOrganizations"]}
        assert len(organizations) == 1
        organization_reference = next(iter(organizations))
        assert organization_reference.startswith("organization-public-")
        assert "org_alpha" not in organization_reference
        assert organizations[organization_reference] == 1
        public_organization_rows, public_organization_total, _, _ = search({
            "recruiting_organization_id": organization_reference})
        assert public_organization_total == 1
        assert public_organization_rows[0]["job_id"] == "assigned-org"

        applications = store.get_applications(user_id, hybrid=False)
        assert len(applications) == 1
        assert applications[0]["canonical_employer_id"] == alpha_id
        assert applications[0]["recruiting_organization_id"] == "org_alpha"
        assert applications[0]["job_display_subject"] == "Alpha集团招聘中心"
        assert applications[0]["source_display_subject"] == "Alpha招聘中心来源"
        assert applications[0]["enterprise_nature"] == "民营企业"

        formal_detail = store.with_company_organization_contract({
            "job_id": "nature-private", "company": "Alpha集团",
        }, formal_hybrid=True)
        assert formal_detail["canonical_employer_id"] == store.company_key("Beta集团")
        assert formal_detail["canonical_employer_name"] == "Beta集团"
        ambiguous_detail = store.with_company_organization_contract({
            "job_id": "nature-pending", "company": "Pending公司",
        }, formal_hybrid=True)
        assert ambiguous_detail["canonical_employer_id"] is None
        already_projected = server._job_public({
            "job_id": "nature-pending", "company": "Alpha集团", "position": "运营经理",
            "canonical_employer_id": None, "canonical_employer_name": "Alpha集团",
            "enterprise_nature": None, "enterprise_nature_status": "PENDING_REVIEW",
            "job_display_subject": "Alpha集团", "source_display_subject": "Alpha集团",
        })
        assert already_projected["canonical_employer_id"] is None
        assert already_projected["enterprise_nature"] is None

        companies, _, _, _ = store.list_companies(
            user_id, page=1, page_size=50, hybrid=False)
        company_ids = {row["canonical_employer_id"] for row in companies}
        assert store.company_key("Alpha集团研究院") not in company_ids

        detail = store.get_company_catalog(
            "contract-user", alpha_id, page=1, page_size=20, hybrid=False)
        assert detail and detail["total"] == canonical_total
        assert len(detail["recruitingOrganizations"]) == 1
        detail_organization = detail["recruitingOrganizations"][0]
        assert detail_organization["recruiting_organization_id"].startswith(
            "organization-public-")
        assert "org_alpha" not in detail_organization["recruiting_organization_id"]
        assert detail_organization["recruiting_organization_name"] == "Alpha集团招聘中心"
        assert detail_organization["recruiting_organization_type"] == "CENTER"
        assert detail_organization["current_job_count"] == 1
        assert detail_organization["confirmed_assignment_count"] == 2
        assert detail_organization["unresolved_assignment_count"] == 0
        assert detail_organization["current_job_count_status"] == "PUBLIC"
        assert detail_organization["current_job_count_display"] == "1 个岗位"
        assert len({row["job_id"] for row in detail["items"]}) == detail["total"]

        print("company organization public contract: PASS")
        return 0
    finally:
        shutil.rmtree(data_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
