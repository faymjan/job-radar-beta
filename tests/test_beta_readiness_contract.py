#!/usr/bin/env python3
"""SQLite parity checks for migration 0011 and the public beta contract."""
import json
import os
import shutil
import sys
import tempfile


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")


def main():
    data_dir = tempfile.mkdtemp(prefix="jobradar-beta-contract-")
    os.environ.update({
        "DATABASE_BACKEND": "sqlite", "DATABASE_URL": "",
        "JOBRADAR_DATA_DIR": data_dir, "SECURE_COOKIE": "0",
        "SESSION_SECRET": "beta-contract-session-secret",
        "SIGN_SECRET": "beta-contract-sign-secret",
        "CSRF_SECRET": "beta-contract-csrf-secret",
        "SYNC_SECRET": "beta-contract-sync-secret",
        "ENABLE_HYBRID_JOB_READ": "0",
    })
    sys.path.insert(0, APP)
    import beta_readiness_backfill
    import graduate_eligibility
    import public_contracts
    import public_references
    import server
    import store

    try:
        store.init_db()
        c = store.conn()
        now = store.now_iso()
        name = "契约测试公司"
        employer_id = store.company_key(name)
        evidence = json.dumps({"location": {
            "verified": True, "kind": "HEADQUARTERS", "source": "manual:test",
            "value": "上海市", "verified_at": now,
        }}, ensure_ascii=False)
        c.execute(
            """INSERT INTO employer_entities(
                 employer_id,canonical_name,public_quality_evidence,created_at,updated_at)
               VALUES(?,?,?,?,?)""", (employer_id, name, evidence, now, now))
        c.commit()
        c.close()

        job = {
            "job_id": "beta-contract-job", "company": name, "position": "数据分析师",
            "location": "上海 / 全国", "requirements": "应届毕业生，熟悉 SQL",
            "apply_url": "https://example.test/apply", "deadline_status": "OPEN",
            "deadline_at": "2027-12-31T23:59:59+08:00",
            "industry": "科技", "sources": ["beta-contract-source"],
        }
        assert store.upsert_job(job, source_records={"beta-contract-source": job}) == "new"
        c = store.conn()
        dry = beta_readiness_backfill.backfill(c, execute=False, now=now)
        assert dry["canonicalTotal"] == 1
        assert dry["locationChanged"] == 1
        assert dry["displayStatusChanged"] == 0
        assert dry["eligibilityChanged"] == 1
        result = beta_readiness_backfill.backfill(c, execute=True, now=now)
        assert result["locationChanged"] == 1
        rerun = beta_readiness_backfill.backfill(c, execute=False, now=now)
        assert rerun["locationChanged"] == 0
        assert rerun["displayStatusChanged"] == 0
        assert rerun["eligibilityChanged"] == 0

        location = c.execute(
            """SELECT company_location,company_location_type,recruitment_regions
                 FROM employer_entities WHERE employer_id=?""", (employer_id,)).fetchone()
        assert location["company_location"] == "上海市"
        assert location["company_location_type"] == "HEADQUARTERS"
        assert json.loads(location["recruitment_regions"]) == ["上海"]

        classified = graduate_eligibility.classify_job(job, connection=c)
        assert classified["eligibility_status"] == "ELIGIBLE"
        assert classified["fresh_graduate_status"] == "ELIGIBLE"
        assert classified["previous_graduate_status"] == "NOT_ELIGIBLE"
        row = c.execute(
            """SELECT user_display_status,eligibility_status,
                      fresh_graduate_status,previous_graduate_status
                 FROM jobs LEFT JOIN job_graduate_eligibility USING(job_id)
                WHERE jobs.job_id=?""", (job["job_id"],)).fetchone()
        assert row["user_display_status"] == "OPEN"
        assert row["eligibility_status"] == "ELIGIBLE"

        items, total, _, _ = store.list_companies("beta-user", page=1, page_size=10)
        assert total == 1 and items[0]["company_location"] == "上海市"
        public = server._company_public(items[0])
        # Pending enterprise-nature subjects keep the pre-existing public
        # subject gate; this display-only regression fix does not widen it.
        assert public["company_name"] == "公司名称待确认"
        # A job's industry is not silently promoted to a company-level fact.
        assert public["industry"] == "所属行业待确认"
        assert public["industry_status"] == "PENDING_REVIEW"
        assert public["ownership_type"] == "企业性质待确认"
        assert public["company_location"] == "上海市"
        assert public["company_location_type"] == "HEADQUARTERS"
        assert public["company_location_verified"] is True
        assert public["recruitment_regions"] == ["上海"]
        assert public["job_count"] == 1
        assert public["is_watched"] is False
        assert "public_quality_evidence" not in public
        assert "company_location_source" not in public
        assert "company_location_verified_at" not in public
        opportunities, opportunity_total, _, _ = store.search_job_opportunities({}, 1, 10)
        assert opportunity_total == 1
        assert opportunities[0]["user_display_status"] == "OPEN"
        assert public_contracts.normalize_regions("上海 / 全国 / 远程") == ["上海"]
        token_job = server._job_public({
            "job_id": "opaque-option-job", "company": "optDJ2ojo5",
            "position": "产品经理", "location": "optbpPXqyG optzjDOEkv",
            "location_zh": "optbpPXqyG", "batch": "optYyuDoPx",
            "employment_type": "optlX6LYuF", "requirements": "",
            "apply_url": "https://example.test/apply",
            "deadline_status": "ROLLING", "industry": "科技",
        })
        assert token_job["location"] == "工作地点待确认"
        assert token_job["industry"] == "科技"
        assert token_job["company_nature"] == "企业性质待确认"
        assert token_job["location_zh"] == ""
        assert token_job["batch"] == ""
        assert token_job["employment_type"] == ""
        assert token_job["company"] == "公司名称待确认"
        assert token_job["user_display_status"] == "NEEDS_INFORMATION"
        compact_job = server._job_public({
            "job_id": "compact-list-job", "company": name,
            "position": "数据工程师", "location": "上海",
            "requirements": "不应进入列表响应的完整岗位正文",
            "eligibility_evidence": '{"internal":"source evidence"}',
            "apply_url": "https://example.test/private-list-field",
            "deadline_status": "OPEN", "opening_quality": "verified_record",
            "direct_apply_available": 1,
        }, list_view=True)
        assert public_references.is_public_reference(compact_job["job_id"], "job")
        assert compact_job["job_id"] != "compact-list-job"
        assert compact_job["direct_apply_available"] == 1
        assert "requirements" not in compact_job
        assert "eligibility_evidence" not in compact_job
        assert "apply_url" not in compact_job
        c.close()
        print("beta readiness contract: PASS")
        return 0
    finally:
        shutil.rmtree(data_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
