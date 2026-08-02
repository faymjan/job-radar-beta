#!/usr/bin/env python3
"""Focused regression checks for the temporary Beta company public scope."""

import json
import os
import shutil
import sys
import tempfile


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")


def _insert_employer(connection, employer_id, name, now, evidence="{}",
                     country="", province="", city=""):
    connection.execute(
        """INSERT INTO employer_entities(
             employer_id,canonical_name,country,province,city,
             public_quality_evidence,created_at,updated_at)
           VALUES(?,?,?,?,?,?,?,?)""",
        (employer_id, name, country, province, city, evidence, now, now),
    )
    connection.execute(
        """INSERT INTO employer_aliases(
             alias_id,employer_id,alias_name,normalized_alias,created_at)
           VALUES(?,?,?,?,?)""",
        ("alias_" + employer_id, employer_id, name, "norm_" + employer_id, now),
    )
    connection.execute(
        """INSERT INTO company_source_assets(
             company_id,company_name,refreshed_at)
           VALUES(?,?,?)""",
        (employer_id, name, now),
    )


def main():
    data_dir = tempfile.mkdtemp(prefix="jobradar-beta-public-scope-")
    os.environ.update({
        "DATABASE_BACKEND": "sqlite",
        "DATABASE_URL": "",
        "JOBRADAR_DATA_DIR": data_dir,
        "SESSION_SECRET": "beta-public-scope-session-secret",
        "SIGN_SECRET": "beta-public-scope-sign-secret",
        "CSRF_SECRET": "beta-public-scope-csrf-secret",
        "SYNC_SECRET": "beta-public-scope-sync-secret",
        "SECURE_COOKIE": "0",
    })
    sys.path.insert(0, APP)
    import beta_readiness_backfill
    import company_public_quality
    import store

    try:
        store.init_db()
        now = store.now_iso()
        verified = json.dumps({
            "location": {
                "verified": True,
                "kind": "HEADQUARTERS",
                "source": "manual:beta-test",
                "value": "上海市",
            },
        }, ensure_ascii=False)
        connection = store.conn()
        region_id = store.company_key("招聘地区公司")
        zero_pending_id = store.company_key("零岗位待补全")
        zero_ready_id = store.company_key("零岗位有地点")
        job_ready_id = store.company_key("有岗位有地点")
        _insert_employer(connection, region_id, "招聘地区公司", now)
        _insert_employer(connection, zero_pending_id, "零岗位待补全", now)
        _insert_employer(connection, zero_ready_id, "零岗位有地点", now, verified,
                         "中国", "上海市", "上海市")
        _insert_employer(connection, job_ready_id, "有岗位有地点", now, verified,
                         "中国", "上海市", "上海市")
        _insert_employer(connection, "co_invalid", "co_invalid", now)
        _insert_employer(connection, "co_conflict_a", "冲突公司", now)
        _insert_employer(connection, "co_conflict_b", "冲突公司", now)
        connection.commit()
        connection.close()

        assert store.upsert_job({
            "job_id": "beta-scope-job",
            "company": "招聘地区公司",
            "position": "软件工程师",
            "location": "北京",
            "requirements": "负责软件研发",
            "apply_url": "https://example.test/apply",
            "deadline_status": "OPEN",
            "deadline_at": "2027-12-31T23:59:59+08:00",
            "sources": ["beta-scope-source"],
        }) == "new"
        assert store.upsert_job({
            "job_id": "beta-scope-job-multi-location",
            "company": "招聘地区公司",
            "position": "数据产品经理",
            "location": "深圳 / 杭州",
            "requirements": "负责多地产品招聘",
            "apply_url": "https://example.test/apply-multi",
            "deadline_status": "OPEN",
            "deadline_at": "2027-12-31T23:59:59+08:00",
            "sources": ["beta-scope-source"],
        }) == "new"

        connection = store.conn()
        connection.execute(
            """INSERT INTO job_translations(
                 job_id,source_hash,company_zh,position_zh,location_zh,
                 requirements_zh,translation_mode,updated_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            ("beta-scope-job", "translation-source", "招聘地区公司",
             "软件工程师", "北京 / 东京", "负责软件研发", "glossary", now),
        )
        connection.commit()
        quality = company_public_quality.backfill(
            connection, execute=True, now=now,
            bump_generation=store.bump_catalog_data_generation)
        assert quality["statusCounts"]["LOCATION_PENDING"] == 2
        beta_readiness_backfill.backfill(connection, execute=True, now=now)
        connection.execute(
            """INSERT INTO company_public_summaries(
                 company_key,summary_text,summary_source,source_url,source_record,
                 generated_at,confidence,generated_by_ai,verification_status,last_verified_at)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (job_ready_id, "官方资料中的公司简介。", "official_website",
             "https://example.test/about", "official-about-page", now, 1.0,
             False, "VERIFIED", now),
        )
        connection.commit()
        connection.close()

        summary_refresh = store.refresh_company_public_summaries()
        assert summary_refresh == {
            "processed": 3,
            "changed": 2,
            "source": "verified_catalog_facts",
            "generatedByAi": False,
        }

        stats = store.get_company_catalog_stats()
        assert {
            key: stats[key]
            for key in (
                "canonical_total",
                "identity_ready_total",
                "company_location_ready_total",
                "recruitment_region_ready_total",
                "zero_job_location_ready_total",
                "beta_public_total",
                "location_pending_total",
            )
        } == {
            "canonical_total": 7,
            "identity_ready_total": 4,
            "company_location_ready_total": 2,
            "recruitment_region_ready_total": 1,
            "zero_job_location_ready_total": 2,
            "beta_public_total": 3,
            "location_pending_total": 2,
        }

        items, total, _, _ = store.list_companies("beta-user", page=1, page_size=20)
        assert total == 3
        assert {item["company_key"] for item in items} == {
            region_id, zero_ready_id, job_ready_id}
        assert all(item["summary_text"] for item in items)
        summaries = {item["company_key"]: item for item in items}
        assert summaries[region_id]["summary_source"] == "verified_catalog_facts"
        assert summaries[region_id]["summary_generated_by_ai"] is False
        assert summaries[zero_ready_id]["summary_text"] == (
            "公开资料显示公司所在地为上海市，当前暂无公开在招岗位。")
        assert summaries[job_ready_id]["summary_text"] == "官方资料中的公司简介。"
        assert summaries[job_ready_id]["summary_source"] == "official_website"

        location_items, location_total, _, _ = store.list_companies(
            "beta-user", company_location="上海", page=1, page_size=20)
        assert location_total == 2
        assert {item["company_key"] for item in location_items} == {
            zero_ready_id, job_ready_id}
        recruitment_items, recruitment_total, _, _ = store.list_companies(
            "beta-user", recruitment_region="北京", page=1, page_size=20)
        assert recruitment_total == 1
        assert [item["company_key"] for item in recruitment_items] == [region_id]
        translated_items, translated_total, _, _ = store.list_companies(
            "beta-user", recruitment_region="东京", page=1, page_size=20)
        assert translated_total == 1
        assert translated_items[0]["company_key"] == region_id
        assert "东京" in translated_items[0]["recruitment_regions"]
        city_alias_items, city_alias_total, _, _ = store.list_companies(
            "beta-user", recruitment_region="深圳市", page=1, page_size=20)
        assert city_alias_total == 1
        assert [item["company_key"] for item in city_alias_items] == [region_id]
        province_items, province_total, _, _ = store.list_companies(
            "beta-user", recruitment_region="广东省", page=1, page_size=20)
        assert province_total == 1
        assert [item["company_key"] for item in province_items] == [region_id]
        cross_region_items, cross_region_total, _, _ = store.list_companies(
            "beta-user", recruitment_region="北京,杭州", page=1, page_size=20)
        assert cross_region_total == 1
        assert [item["company_key"] for item in cross_region_items] == [region_id]
        region = store.get_company_catalog("beta-user", region_id)
        assert region and region["company"]["company_location"] == ""
        assert region["company"]["location_type"] == ""
        assert region["company"]["recruitment_regions"] == ["东京", "北京", "杭州", "深圳"]
        assert region["total"] == 2
        assert store.get_company_catalog("beta-user", zero_pending_id) is None
        assert store.get_company_catalog("beta-user", "co_invalid") is None
        assert store.get_company_catalog("beta-user", "co_conflict_a") is None

        print("beta public scope: PASS")
        return 0
    finally:
        shutil.rmtree(data_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
