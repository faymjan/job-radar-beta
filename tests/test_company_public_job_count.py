#!/usr/bin/env python3
"""Company cards and detail share one current Hybrid public-job count."""

import os
import shutil
import sys
import tempfile


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")


def main():
    data_dir = tempfile.mkdtemp(prefix="jobradar-company-public-count-")
    os.environ.update({
        "DATABASE_BACKEND": "sqlite",
        "DATABASE_URL": "",
        "JOBRADAR_DATA_DIR": data_dir,
        "SESSION_SECRET": "company-public-count-session-secret",
        "SIGN_SECRET": "company-public-count-sign-secret",
        "CSRF_SECRET": "company-public-count-csrf-secret",
        "SYNC_SECRET": "company-public-count-sync-secret",
        "SECURE_COOKIE": "0",
        "ENABLE_HYBRID_JOB_READ": "1",
    })
    sys.path.insert(0, APP)
    import company_public_quality
    import server
    import store

    try:
        store.init_db()
        company = "四十一岗位测试公司"
        company_id = store.company_key(company)
        root_id = "public-count-root"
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
        root = {
            "job_id": root_id,
            "company": company,
            "position": "校园招聘多个岗位",
            "location": "深圳",
            "requirements": "按岗位投递",
            "apply_url": "https://example.test/jobs",
            "deadline_status": "UNKNOWN",
            "sources": ["public-count-a", "public-count-b"],
        }
        assert store.upsert_job(root, source_records={
            "public-count-a": root,
            "public-count-b": root,
        }) == "new"
        connection = store.conn()
        employer = connection.execute(
            "SELECT employer_id FROM employer_entities WHERE canonical_name=?",
            (company,),
        ).fetchone()
        assert employer
        company_id = employer["employer_id"]
        connection.execute(
            """UPDATE employer_entities
                  SET public_tier='C',public_tier_rule_version=?,updated_at=?
                WHERE employer_id=?""",
            (company_public_quality.TIER_RULE_VERSION, now, company_id),
        )
        connection.execute(
            """INSERT INTO job_subject_assignments(
                 assignment_id,canonical_employer_id,recruiting_organization_id,
                 job_display_subject,raw_source_name,canonical_job_id,root_job_id,
                 review_id,review_batch_id,assignment_status,idempotency_key,
                 created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,'CONFIRMED',?,?,?)""",
            ("public-count-assignment", company_id, None, company, company,
             root_id, root_id, "public-count-review", "public-count-batch",
             "public-count-assignment-key", now, now),
        )
        opening_rows = []
        for index in range(41):
            opening_rows.append((
                f"public-count-opening-{index:02d}", root_id, company,
                f"岗位 {index + 1}", f"岗位 {index + 1}", "深圳", "校园招聘",
                "[2027]", "按岗位投递", f"https://example.test/jobs/{index + 1}",
                "UNKNOWN", "", "test", "count-v1", 1.0, "{}", "structured",
                now, now,
            ))
        opening_rows.append((
            "public-count-expired", root_id, company, "已截止岗位", "已截止岗位",
            "深圳", "校园招聘", "[2026]", "已截止",
            "https://example.test/jobs/expired", "EXPIRED", "2026-01-01",
            "test", "count-v1", 1.0, "{}", "structured", now, now,
        ))
        connection.executemany(
            """INSERT INTO job_openings(
                 opening_id,parent_job_id,company,position,normalized_position,
                 location,batch,jiebie_years,requirements,apply_url,
                 deadline_status,deadline_at,extraction_method,extraction_version,
                 confidence,evidence,review_status,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            opening_rows,
        )
        zero_company = "零公开岗位测试公司"
        zero_company_id = store.company_key(zero_company)
        connection.execute(
            """INSERT INTO employer_entities(
                 employer_id,canonical_name,public_tier,public_tier_rule_version,
                 created_at,updated_at) VALUES(?,?,?,?,?,?)""",
            (zero_company_id, zero_company, "C",
             company_public_quality.TIER_RULE_VERSION, now, now),
        )
        connection.commit()
        connection.close()

        items, total, _, _ = store.list_companies(
            "count-user", keyword=company, page=1, page_size=10, hybrid=True)
        assert total == 1
        card = items[0]
        assert card["public_job_count"] == 42
        assert card["job_count"] == 42
        assert card["active_job_count"] == 0
        assert card["visible_job_count"] == 42
        assert "目前有 42 个公开招聘岗位" in card["summary_text"]

        searched, search_total, _, _ = store.list_companies(
            "count-user", keyword="四十一岗位", page=1, page_size=10,
            hybrid=True)
        assert search_total == 1
        assert searched[0]["public_job_count"] == 42

        detail = store.get_company_catalog(
            "count-user", company_id, page=1, page_size=50, hybrid=True)
        assert detail["total"] == 42
        assert detail["company"]["public_job_count"] == 42
        assert detail["company"]["job_count"] == 42
        assert detail["company"]["active_job_count"] == 0
        assert detail["company"]["visible_job_count"] == 42
        assert len(detail["items"]) == 42
        assert len({item["job_id"] for item in detail["items"]}) == 42
        assert "public-count-expired" in {
            item["job_id"] for item in detail["items"]}
        assert "目前有 42 条公开招聘信息" in detail["company"]["summary_text"]

        zero_items, zero_total, _, _ = store.list_companies(
            "count-user", keyword=zero_company, page=1, page_size=10,
            hybrid=True)
        assert zero_total == 1
        assert zero_items[0]["public_job_count"] == 0
        zero_detail = store.get_company_catalog(
            "count-user", zero_company_id, hybrid=True)
        assert zero_detail["total"] == 0
        assert zero_detail["company"]["public_job_count"] == 0

        public = server._company_public({
            **card, "job_count": 1, "public_job_count": 41})
        assert public["public_job_count"] == public["job_count"] == 41
        unknown = server._company_public({
            "company": company, "company_name": company,
            "job_count": 1, "summary_text": "目前有 1 个公开招聘岗位。",
        })
        assert unknown["public_job_count"] is None
        assert unknown["job_count"] is None
        assert unknown["visible_job_count"] is None
        print("company public job count: PASS")
        return 0
    finally:
        shutil.rmtree(data_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
