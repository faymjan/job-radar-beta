#!/usr/bin/env python3
"""Public job filters keep OR semantics, quality order, and stable pagination."""

import datetime
import os
import shutil
import sys
import tempfile


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")


def main():
    data_dir = tempfile.mkdtemp(prefix="jobradar-public-filters-")
    os.environ.update({
        "DATABASE_BACKEND": "sqlite",
        "DATABASE_URL": "",
        "JOBRADAR_DATA_DIR": data_dir,
        "SESSION_SECRET": "public-filter-session-secret",
        "SIGN_SECRET": "public-filter-sign-secret",
        "CSRF_SECRET": "public-filter-csrf-secret",
        "SYNC_SECRET": "public-filter-sync-secret",
        "SECURE_COOKIE": "0",
    })
    sys.path.insert(0, APP)
    import graduate_eligibility
    import store

    try:
        store.init_db()
        common = {
            "company": "筛选测试公司",
            "industry": "互联网",
            "company_nature": "民营企业",
            "batch": "校招",
            "deadline_status": "OPEN",
            "deadline_at": "2027-12-31T23:59:59+08:00",
            "sources": ["official-careers"],
        }
        jobs = [
            {
                **common,
                "job_id": "filter-beijing-old",
                "position": "运营专员",
                "location": "北京",
                "batch": "社会招聘",
                "requirements": "面向往届生，有运营经验",
                "apply_url": "https://example.test/beijing",
            },
            {
                **common,
                "job_id": "filter-hangzhou-remote",
                "position": "远程产品实习生",
                "location": "杭州 / 远程",
                "batch": "实习",
                "requirements": "面向在校生，可远程办公",
                "apply_url": "https://example.test/hangzhou",
            },
            {
                **common,
                "job_id": "filter-shanghai-complete",
                "position": "数据分析师",
                "location": "上海",
                "requirements": "面向 2027 届应届生，负责业务数据分析",
                "apply_url": "https://example.test/shanghai",
            },
            {
                **common,
                "job_id": "filter-shenzhen-incomplete",
                "position": "用户研究员",
                "location": "深圳",
                "batch": "",
                "requirements": "负责用户研究",
                "apply_url": "",
            },
        ]
        for job in jobs:
            assert store.upsert_job(job) == "new"
        graduate_eligibility.classify_all()

        connection = store.conn()
        old = (datetime.datetime.now(datetime.timezone.utc)
               - datetime.timedelta(days=400)).isoformat()
        same = store.now_iso()
        connection.execute(
            "UPDATE jobs SET last_change_at=? WHERE job_id=?",
            (old, "filter-beijing-old"),
        )
        connection.execute(
            "UPDATE jobs SET last_change_at=? WHERE job_id IN (?,?)",
            (same, "filter-shanghai-complete", "filter-shenzhen-incomplete"),
        )
        connection.commit()
        connection.close()

        selected, total, _, _ = store.search_job_opportunities(
            {"location": "上海,杭州"}, page=1, page_size=20)
        assert total == 2
        assert {item["job_id"] for item in selected} == {
            "filter-shanghai-complete", "filter-hangzhou-remote"}

        province, province_total, _, _ = store.search_job_opportunities(
            {"location": "浙江省"}, page=1, page_size=20)
        assert province_total == 1 and province[0]["job_id"] == "filter-hangzhou-remote"
        city_multi, city_multi_total, _, _ = store.search_job_opportunities(
            {"location": "杭州,宁波"}, page=1, page_size=20)
        assert city_multi_total == 1 and city_multi[0]["job_id"] == "filter-hangzhou-remote"
        empty_location, empty_total, _, _ = store.search_job_opportunities(
            {"location": "不存在测试地区"}, page=1, page_size=20)
        assert empty_total == 0 and empty_location == []

        remote, total, _, _ = store.search_job_opportunities(
            {"remote": "true"}, page=1, page_size=20)
        assert total == 1 and remote[0]["job_id"] == "filter-hangzhou-remote"

        students, total, _, _ = store.search_job_opportunities(
            {"audience": "student"}, page=1, page_size=20)
        assert total == 1 and students[0]["job_id"] == "filter-hangzhou-remote", (
            total, [(item["job_id"], item["qualification_status"],
                     item["accepts_current_students"]) for item in students])
        previous, total, _, _ = store.search_job_opportunities(
            {"audience": "previous"}, page=1, page_size=20)
        assert total == 1 and previous[0]["job_id"] == "filter-beijing-old"

        audience_or, total, _, _ = store.search_job_opportunities(
            {"audience": "fresh,previous"}, page=1, page_size=20)
        assert total == 2, (total, [
            (item["job_id"], item["accepts_fresh_graduates"],
             item["accepts_past_graduates"], item["qualification_status"])
            for item in audience_or])
        assert {item["job_id"] for item in audience_or} == {
            "filter-shanghai-complete", "filter-beijing-old"}

        audience_and_location, total, _, _ = store.search_job_opportunities(
            {"audience": "fresh,student", "location": "上海,杭州"},
            page=1, page_size=20)
        assert total == 2
        assert {item["job_id"] for item in audience_and_location} == {
            "filter-shanghai-complete", "filter-hangzhou-remote"}

        audience_page_1, total, _, _ = store.search_job_opportunities(
            {"audience": "fresh,previous"}, page=1, page_size=1)
        audience_page_2, page_2_total, _, _ = store.search_job_opportunities(
            {"audience": "fresh,previous"}, page=2, page_size=1)
        assert total == page_2_total == 2
        assert audience_page_1[0]["job_id"] != audience_page_2[0]["job_id"]

        facets = store.get_job_filter_facets()
        audience_options = {item["value"]: item for item in facets["audienceOptions"]}
        assert audience_options["student"]["count"] == 1
        assert audience_options["fresh"]["count"] == 1
        assert audience_options["previous"]["count"] == 1
        assert audience_options["unknown"]["label"] == "招聘对象待确认"
        portable_clause = store._audience_filter_clause("fresh,previous,fresh")
        assert portable_clause.count("accepts_fresh_graduates") == 1
        assert " OR " in portable_clause and ",0)=1" not in portable_clause

        recent, total, _, _ = store.search_job_opportunities(
            {"updated": "30"}, page=1, page_size=20)
        assert total == 3
        assert "filter-beijing-old" not in {item["job_id"] for item in recent}

        complete, total, _, _ = store.search_job_opportunities(
            {"sort": "complete"}, page=1, page_size=20)
        assert total == 4
        assert complete[-1]["job_id"] == "filter-shenzhen-incomplete"
        assert int(complete[0]["information_completeness"]) > int(
            complete[-1]["information_completeness"])
        assert all(0 <= int(item["information_completeness"]) <= 100
                   for item in complete)
        assert all(item["source_reliability"] in (
            "verified_source", "source_traceable") for item in complete)
        assert next(item for item in complete
                    if item["job_id"] == "filter-shenzhen-incomplete")[
                        "direct_apply_available"] == 0

        quality, quality_total, _, _ = store.search_job_opportunities(
            {}, page=1, page_size=20)
        assert quality_total == store.get_public_opportunity_total() == 4
        assert quality[-1]["job_id"] == "filter-shenzhen-incomplete"
        assert int(quality[0]["information_completeness"]) > int(
            quality[-1]["information_completeness"])

        compact, compact_total, _, _ = store.search_job_opportunities(
            {}, page=1, page_size=20, list_view=True)
        assert compact_total == quality_total
        assert [item["job_id"] for item in compact] == [
            item["job_id"] for item in quality]
        assert all("job_id" in item and "position" in item for item in compact)

        connection = store.conn()
        connection.execute(
            "INSERT INTO applications(user_id,job_id,status,created_at,updated_at) "
            "VALUES(?,?,?,?,?)",
            ("page-user", "filter-shanghai-complete", "intended", same, same),
        )
        connection.execute(
            "INSERT INTO applications(user_id,job_id,status,created_at,updated_at) "
            "VALUES(?,?,?,?,?)",
            ("page-user", "filter-beijing-old", "ignored", same, same),
        )
        connection.commit()
        connection.close()
        assert store.get_application_statuses_for_jobs(
            "page-user", ["filter-shanghai-complete"]
        ) == {"filter-shanghai-complete": "intended"}

        store.upsert_match("page-user", "filter-shenzhen-incomplete", {
            "eligible": 1,
            "eligibility": "eligible",
            "eligibility_basis": "test",
            "overall_score": 100,
            "career_score": 100,
            "bg_score": 100,
            "pref_score": 100,
            "capability_fit": "strong",
            "capability_evidence": {},
            "preference_fit": "strong",
            "preference_evidence": {},
            "action_suggestion": "test",
            "info_confidence": "high",
            "rec_level": "A",
            "reasons": [],
            "gaps": [],
            "scored_at": same,
        }, 1, 1, 1)
        anonymous_order = [item["job_id"] for item in store.search_job_opportunities(
            {"sort": "quality"}, page=1, page_size=20)[0]]
        authenticated_order = [item["job_id"] for item in store.search_job_opportunities(
            {"sort": "quality", "_uid": "page-user"}, page=1, page_size=20)[0]]
        assert authenticated_order == anonymous_order
        assert authenticated_order[-1] == "filter-shenzhen-incomplete"
        assert store.get_user_matches_for_jobs(
            "page-user", authenticated_order
        )["filter-shenzhen-incomplete"]["overall_score"] == 100
        intended, intended_total, _, _ = store.search_job_opportunities(
            {"app_status": "intended", "_uid": "page-user"}, page=1, page_size=20)
        assert intended_total == 1 and intended[0]["job_id"] == "filter-shanghai-complete"

        first_run = [item["job_id"] for item in store.search_job_opportunities(
            {"sort": "complete"}, page=1, page_size=2)[0]]
        second_run = [item["job_id"] for item in store.search_job_opportunities(
            {"sort": "complete"}, page=1, page_size=2)[0]]
        next_page = [item["job_id"] for item in store.search_job_opportunities(
            {"sort": "complete"}, page=2, page_size=2)[0]]
        assert first_run == second_run
        assert len(set(first_run + next_page)) == 4

        print("public catalog filters: PASS")
        return 0
    finally:
        shutil.rmtree(data_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
