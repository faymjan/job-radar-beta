# -*- coding: utf-8 -*-
"""国家大学生就业服务平台公开单岗位适配器回归。"""
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
TMP = tempfile.mkdtemp(prefix="jrb_ncss_")
os.environ.update({
    "DATABASE_BACKEND": "sqlite", "DATABASE_URL": "",
    "SESSION_SECRET": "x" * 24, "SIGN_SECRET": "y" * 24,
    "CSRF_SECRET": "z" * 24, "SYNC_SECRET": "s" * 24,
    "JOBRADAR_DATA_DIR": TMP,
})
sys.path.insert(0, APP)

import public_sources
import store


LIST = {"flag": True, "data": {"list": [{
    "jobId": "official-1", "jobName": "AI 产品经理", "recName": "证据科技",
    "areaCodeName": "上海", "recProperty": "民营企业", "recruitType": "0",
    "lowMonthPay": 15, "highMonthPay": 25, "degreeName": "本科及以上",
    "publishDate": 1784685316342,
}]}}
DETAIL = '''<li id="jobName">AI 产品经理</li>
<div class="site-tag">上海市</div>
<pre class="mainContent">岗位职责：负责 AI 产品规划。任职要求：熟悉用户研究和 SQL。</pre>
<span id="realCorpName">证据科技</span>
<span id="mainindustries" class="show fr">互联网/通信/电子</span>
<span class="ico fl">公司性质</span><span class="show fr">民营企业</span>'''


def fetcher(url, timeout=15):
    if "jobslist/ajax" in url:
        return json.dumps(LIST, ensure_ascii=False), 200
    if "official-1/detail" in url:
        return DETAIL, 200
    raise RuntimeError("unexpected_url")


def main():
    try:
        assert public_sources._position_title("设备工程师 全职 五险一金 提供住宿") == "设备工程师"
        assert public_sources._position_title("行政/助理") == "行政助理"
        store.init_db()
        dry = public_sources.monitor_ncss(1, 20, 0, True, fetcher=fetcher)
        assert dry["complete"] == 1 and store.count_jobs() == 0
        result = public_sources.monitor_ncss(1, 20, 0, False, fetcher=fetcher)
        assert result["new"] == 1 and result["incomplete"] == 0
        c = store.conn()
        row = c.execute("""SELECT j.*,e.salary_text,e.education_text FROM jobs j
            JOIN job_enrichments e ON e.job_id=j.job_id""").fetchone()
        c.close()
        assert row["position"] == "AI 产品经理" and row["record_kind"] == "atomic"
        assert row["data_quality"] == "verified_public_platform_single_job"
        assert row["industry"] == "互联网/通信/电子"
        assert row["industry_basis"] == "verified_public_platform"
        assert row["company_nature"] == "民营企业"
        assert row["company_nature_basis"] == "verified_public_platform"
        assert row["salary_text"] == "15K–25K/月" and row["education_text"] == "本科及以上"
        print("[OK] 教育部公开平台只发布行业、性质和岗位边界完整的单岗位")
        return 0
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
