# -*- coding: utf-8 -*-
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
os.environ.setdefault("SESSION_SECRET", "x" * 24)
os.environ.setdefault("SIGN_SECRET", "y" * 24)
os.environ.setdefault("CSRF_SECRET", "z" * 24)

import job_enrichment


class JobEnrichmentTest(unittest.TestCase):
    def test_parses_schema_org_job_posting(self):
        payload = {
            "@context": "https://schema.org",
            "@type": "JobPosting",
            "title": "AI 产品经理",
            "description": "<p>岗位职责：负责 AI 产品规划与落地。</p><p>任职要求：本科及以上学历。</p>",
            "employmentType": "INTERN",
            "educationRequirements": "本科及以上",
            "experienceRequirements": "经验不限",
            "skills": "产品规划、数据分析、机器学习",
            "baseSalary": {"currency": "CNY", "value": {"minValue": 200, "maxValue": 300, "unitText": "DAY"}},
            "datePosted": "2026-07-20",
            "validThrough": "2026-08-31",
        }
        page = '<html><head><script type="application/ld+json">' + json.dumps(payload, ensure_ascii=False) + '</script></head></html>'
        result = job_enrichment.parse_job_page(page, "AI 产品经理", "示例公司")
        self.assertEqual(result["status"], "enriched")
        self.assertIn("岗位职责", result["description"])
        self.assertEqual(result["education_text"], "本科及以上")
        self.assertEqual(result["employment_type"], "实习")
        self.assertEqual(result["skills"], ["产品规划", "数据分析", "机器学习"])
        self.assertIn("200–300", result["salary_text"])

    def test_visible_section_requires_job_or_company_context(self):
        page = """<html><body><article><h1>示例科技 AI 产品经理招聘</h1>
        <h2>岗位职责</h2><p>负责 AI 产品规划、用户研究、需求分析和产品落地，推动跨部门协作。</p>
        <h2>任职要求</h2><p>本科及以上学历，具备数据分析能力和良好的沟通能力。</p></article></body></html>"""
        accepted = job_enrichment.parse_job_page(page, "AI 产品经理", "示例科技")
        rejected = job_enrichment.parse_job_page(page, "财务经理", "另一家公司")
        self.assertEqual(accepted["status"], "enriched")
        self.assertIn("任职要求", accepted["description"])
        self.assertEqual(rejected["status"], "no_structured_data")

    def test_does_not_treat_generic_meta_copy_as_job_description(self):
        page = '<html><head><meta name="description" content="欢迎访问企业招聘官网，寻找适合你的岗位"></head><body>职位列表</body></html>'
        result = job_enrichment.parse_job_page(page, "产品经理", "示例公司")
        self.assertEqual(result["status"], "no_structured_data")
        self.assertEqual(result["description"], "")


if __name__ == "__main__":
    unittest.main()
