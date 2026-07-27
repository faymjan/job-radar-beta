# -*- coding: utf-8 -*-
"""公开官网 JobPosting 解析与企业证据核验回归。"""
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
TMP = tempfile.mkdtemp(prefix="jrb_official_")
os.environ.update({
    "DATABASE_BACKEND": "sqlite", "DATABASE_URL": "",
    "SESSION_SECRET": "x" * 24, "SIGN_SECRET": "y" * 24,
    "CSRF_SECRET": "z" * 24, "SYNC_SECRET": "s" * 24,
    "JOBRADAR_DATA_DIR": TMP,
})
sys.path.insert(0, APP)

import official_sources
import store


def main():
    try:
        store.init_db()
        html = '''<html><script type="application/ld+json">{
          "@context":"https://schema.org","@type":"JobPosting","identifier":{"value":"official-100"},
          "title":"AI 产品经理","hiringOrganization":{"@type":"Organization","name":"证据科技"},
          "jobLocation":{"address":{"addressLocality":"上海"}},"industry":"人工智能",
          "description":"岗位职责：负责用户研究和产品设计。任职要求：熟悉 SQL 与 Figma。",
          "validThrough":"2026-12-31","url":"https://careers.example.com/jobs/100"
        }</script></html>'''
        jobs = official_sources.parse_official_jobpostings(html, {
            "id": "evidence_tech", "url": "https://careers.example.com/jobs", "company": "证据科技",
        })
        assert len(jobs) == 1 and jobs[0]["position"] == "AI 产品经理"
        assert jobs[0]["location"] == "上海" and jobs[0]["sources"] == ["official:evidence_tech"]
        listing = '<a href="/jobs/ai-product-manager">岗位</a><a href="https://outside.example/jobs/x">外部</a>'
        links = official_sources.discover_job_urls(listing, {
            "id": "evidence_tech", "url": "https://careers.example.com/jobs",
            "discoverJobLinks": True, "linkPattern": r"^/jobs/[a-z-]+$", "maxPages": 10,
        })
        assert links == ["https://careers.example.com/jobs/ai-product-manager"]
        store.upsert_job(jobs[0])
        status, affected = store.verify_company_facts(
            "证据科技", "人工智能", "民营企业", "https://registry.example.com/company/100",
            "企业登记信息", "test_admin")
        assert status == "ok" and affected == 1
        row = store.get_job(jobs[0]["job_id"])
        assert row["industry"] == "人工智能" and row["company_nature"] == "民营企业"
        assert row["company_nature_basis"] == "verified_registry"
        conflict, count = store.verify_company_facts(
            "证据科技", "人工智能", "国企", "https://registry.example.com/company/100", verified_by="test_admin")
        assert conflict == "nature_conflict" and count == 1
        print("[OK] 官网 JobPosting 可结构化导入，企业性质必须有证据且冲突不会被覆盖")
        return 0
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
