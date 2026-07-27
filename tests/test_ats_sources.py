# -*- coding: utf-8 -*-
"""Documented public ATS adapters: parsing, provenance and no fabricated jobs."""
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
TMP = tempfile.mkdtemp(prefix="jrb_ats_")
os.environ.update({
    "DATABASE_BACKEND": "sqlite", "DATABASE_URL": "",
    "SESSION_SECRET": "x" * 24, "SIGN_SECRET": "y" * 24,
    "CSRF_SECRET": "z" * 24, "SYNC_SECRET": "s" * 24,
    "JOBRADAR_DATA_DIR": TMP,
})
sys.path.insert(0, APP)

import ats_sources
import store


def main():
    assert ats_sources._batch(
        "Strategic Customer Success Manager",
        "Partner internally with the international product team.",
        "FullTime",
    ) == "社会招聘"
    assert ats_sources._batch("Product Intern", "Work with product.", "Intern") == "实习"
    assert ats_sources._batch("Graduate Program", "Campus hire for new graduates.", "FullTime") == "校招"
    registry = os.path.join(TMP, "ats.json")
    feeds = [
        {"id": "gh", "provider": "greenhouse", "board": "demo", "company": "公开科技",
         "industry": "人工智能", "companyNature": "民营企业"},
        {"id": "ashby", "provider": "ashby", "board": "demo", "company": "证据智能",
         "industry": "人工智能", "companyNature": "外资企业"},
        {"id": "lever", "provider": "lever", "board": "demo", "company": "公开航空",
         "industry": "航空航天", "companyNature": "外资企业"},
    ]
    with open(registry, "w", encoding="utf-8") as handle:
        json.dump({"feeds": feeds}, handle, ensure_ascii=False)
    payloads = {
        "greenhouse": {"jobs": [{"id": 101, "title": "AI 产品经理", "location": {"name": "上海"},
                                    "content": "<p>实习，面向 2027 届，负责用户研究。</p>",
                                    "absolute_url": "https://boards.greenhouse.io/demo/jobs/101"}]},
        "ashby": {"jobs": [{"id": "a1", "title": "算法工程师", "location": "北京", "isListed": True,
                              "descriptionPlain": "熟悉 Python 与机器学习", "employmentType": "FullTime",
                              "jobUrl": "https://jobs.ashbyhq.com/demo/a1", "applyUrl": "https://jobs.ashbyhq.com/demo/a1/application"}]},
        "lever": [{"id": "l1", "text": "飞控软件工程师", "descriptionPlain": "开发自动驾驶飞控系统",
                    "categories": {"location": "深圳", "department": "Engineering", "commitment": "Full-time"},
                    "hostedUrl": "https://jobs.lever.co/demo/l1", "applyUrl": "https://jobs.lever.co/demo/l1/apply"}],
    }

    def fetcher(url):
        if "greenhouse" in url:
            return payloads["greenhouse"]
        if "lever" in url:
            return payloads["lever"]
        return payloads["ashby"]

    try:
        store.init_db()
        report = ats_sources.monitor_registry(registry, delay=0, fetcher=fetcher)
        assert report["checked"] == 3 and report["found"] == 3 and report["new"] == 3, report
        jobs, total, _, _ = store.search_job_opportunities(page=1, page_size=20)
        assert total == 3 and {item["position"] for item in jobs} == {"AI 产品经理", "算法工程师", "飞控软件工程师"}
        assert {item["position"]: item["industry"] for item in jobs}["飞控软件工程师"] == "航空航天"
        assert all(item["industry"] and item["company_nature"] for item in jobs)
        assert all(item["record_kind"] == "atomic" for item in jobs)
        sources = {item["source_id"]: item for item in store.get_source_statuses()}
        assert sources["ats:greenhouse:gh"]["state"] == "live_ok"
        print("[OK] 公开 ATS 接口按单岗位入库，来源和企业字段可追溯")
        return 0
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
