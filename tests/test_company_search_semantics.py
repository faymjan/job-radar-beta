#!/usr/bin/env python3
"""Focused regression coverage for tiered public company-name search."""

import os
import shutil
import sys
import tempfile


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")


def main():
    root = tempfile.mkdtemp(prefix="jobradar-company-search-")
    os.environ.update({
        "DATABASE_BACKEND": "sqlite",
        "DATABASE_URL": "",
        "JOBRADAR_DATA_DIR": root,
        "SESSION_SECRET": "company-search-session-secret",
        "SIGN_SECRET": "company-search-sign-secret",
        "CSRF_SECRET": "company-search-csrf-secret",
        "SYNC_SECRET": "company-search-sync-secret",
        "SECURE_COOKIE": "0",
    })
    sys.path.insert(0, APP)
    import company_public_quality
    import store

    try:
        store.init_db()
        now = store.now_iso()
        connection = store.conn()

        def employer(company_id, canonical_name, *, alias="", source_name="", industry=""):
            connection.execute("""INSERT INTO employer_entities(
                employer_id,canonical_name,industry,employer_status,mapping_status,
                public_tier,public_tier_rule_version,created_at,updated_at)
                VALUES(?,?,?,'ACTIVE','MAPPED','B',?,?,?)""", (
                company_id, canonical_name, industry,
                company_public_quality.TIER_RULE_VERSION, now, now))
            connection.execute("""INSERT INTO employer_aliases(
                alias_id,employer_id,alias_name,normalized_alias,mapping_status,
                confidence,created_at) VALUES(?,?,?,?, 'VERIFIED',1,?)""", (
                "alias_" + company_id, company_id, alias or canonical_name,
                (alias or canonical_name).casefold(), now))
            connection.execute("""INSERT INTO company_source_assets(
                company_id,company_name,identity_status,official_source_status,refreshed_at)
                VALUES(?,?,'source_backed','document_only',?)""", (
                company_id, source_name or canonical_name, now))

        employer("co_jd", "京东")
        employer("co_jd_logistics", "京东国际物流")
        employer("co_jd_tech", "京东科技集团")
        employer("co_jd_campaign", "京东-TGT顶尖青年计划")
        employer("co_boe", "京东方")
        employer("co_nanjing", "南京东南国资投资集团")
        employer("co_alias", "星环数据有限公司", alias="星环简称")
        employer("co_source", "源证集团", source_name="源证科技")
        employer("co_test_a", "测试公司甲", industry="测试行业")
        employer("co_test_b", "测试公司乙", industry="测试行业")
        employer("co_test_c", "测试公司丙", industry="测试行业")
        connection.commit()
        connection.close()

        def keys(keyword, page=1, page_size=50):
            items, total, _, _ = store.list_companies(
                "search-user", keyword=keyword, page=page, page_size=page_size)
            actual = [item["company_key"] for item in items]
            assert len(actual) == len(set(actual)), (keyword, actual)
            return actual, total

        jd_keys, jd_total = keys("京东")
        assert jd_total == 3, jd_keys
        assert jd_keys == ["co_jd", "co_jd_logistics", "co_jd_tech"], jd_keys
        assert "co_boe" not in jd_keys and "co_nanjing" not in jd_keys
        assert "co_jd_campaign" not in jd_keys
        assert keys("京东方") == (["co_boe"], 1)
        assert keys("南京东南") == (["co_nanjing"], 1)
        assert keys("京东物流") == (["co_jd_logistics"], 1)
        assert keys("京东科技") == (["co_jd_tech"], 1)
        assert keys("星环简称") == (["co_alias"], 1)
        assert keys("源证科技") == (["co_source"], 1)
        assert keys("公司名称待确认") == ([], 0)

        first_page, total = keys("测试", page=1, page_size=2)
        second_page, total_again = keys("测试", page=2, page_size=2)
        assert total == total_again == 3
        assert len(first_page) == 2, first_page
        assert len(second_page) == 1, second_page
        assert set(first_page + second_page) == {
            "co_test_a", "co_test_b", "co_test_c"}
        assert not set(first_page) & set(second_page)
        assert keys("测试", page=1, page_size=2)[0] == first_page

        pending, pending_total, _, _ = store.list_companies(
            "search-user", company_name_status="NAME_PENDING", page=1, page_size=50)
        assert pending_total == 0 and pending == []
        print("company search semantics: PASS")
        return 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
