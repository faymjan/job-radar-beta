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

        ambiguity_cases = (
            ("华为", "华为科技", "新华为民"),
            ("联想", "联想集团", "畅联想象"),
            ("百度", "百度科技", "千百度"),
            ("腾讯", "腾讯科技", "腾腾讯息"),
            ("美团", "美团零售", "美团结点"),
            ("顺丰", "顺丰物流", "顺丰顺路"),
            ("网易", "网易科技", "网易罗盘"),
            ("携程", "携程国际", "携程式化"),
            ("小米", "小米科技", "小米粒厂"),
            ("格力", "格力电器", "格力芬社"),
            ("海尔", "海尔集团", "海尔滨站"),
            ("中兴", "中兴通信", "振中兴业"),
            ("国航", "国航航空", "跨国航线"),
            ("招银", "招银金融", "招银幕工"),
            ("中国电信", "中国电信上海公司", "新中国电信号"),
            ("工商银行", "工商银行北京分行", "非工商银行卡"),
            ("国泰君安", "国泰君安华东区域", "新国泰君安保"),
            ("招商证券", "招商证券深圳分公司", "云招商证券化"),
            ("中建", "中建事业部", "新中建筑"),
            ("中粮", "中粮（中国）有限公司", "华中粮仓"),
        )
        for index, (query, related, unrelated) in enumerate(ambiguity_cases):
            employer(f"co_exact_{index}", query)
            employer(f"co_related_{index}", related)
            employer(f"co_unrelated_{index}", unrelated)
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

        for index, (query, _related, _unrelated) in enumerate(ambiguity_cases):
            result, total = keys(query)
            assert total == 2, (query, result)
            assert result == [f"co_exact_{index}", f"co_related_{index}"], (
                query, result)
            assert f"co_unrelated_{index}" not in result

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
