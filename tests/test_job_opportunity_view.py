# -*- coding: utf-8 -*-
"""岗位库必须展示拆分后的独立岗位，普通用户也能查看和记录投递。"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
TMP = tempfile.mkdtemp(prefix="jrb_opportunities_")
PORT = 38107
BASE = f"http://127.0.0.1:{PORT}"
os.environ.update({
    "SESSION_SECRET": "x" * 24,
    "SIGN_SECRET": "y" * 24,
    "CSRF_SECRET": "z" * 24,
    "SYNC_SECRET": "s" * 24,
    "JOBRADAR_DATA_DIR": TMP,
    "JOBRADAR_PORT": str(PORT),
    "JOBRADAR_BIND": "127.0.0.1",
    "SECURE_COOKIE": "0",
    "JOBRADAR_RECONCILE_MODE": "0",
})
sys.path.insert(0, APP)

import auth
import store


def check(value, message):
    if not value:
        raise AssertionError(message)
    print("[OK]", message)


def request(method, path, body=None, cookie=None, csrf=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if cookie:
        req.add_header("Cookie", cookie)
    if csrf:
        req.add_header("X-CSRF-Token", csrf)
    try:
        response = urllib.request.urlopen(req, timeout=15)
        return response.status, json.loads(response.read().decode() or "{}"), response.headers
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode() or "{}"), error.headers


def main():
    process = None
    try:
        store.init_db()
        password = "FreeUser2026!"
        password_hash, salt = auth.hash_password(password)
        store.create_user("free@example.test", "普通求职者", password_hash, salt,
                          role="user", membership_tier="free")
        common = {
            "company": "示例科技", "location": "上海", "industry": "人工智能",
            "company_nature": "民营企业",
            "batch": "秋招", "jiebie_years": [2027], "requirements": "面向 2027 届",
            "apply_url": "https://example.com/apply", "deadline_raw": "招满即止", "sources": ["td1"],
        }
        store.upsert_job({**common, "job_id": "parent-collection", "position": "AI产品经理、算法工程师"})
        store.upsert_job({**common, "job_id": "parent-enriching", "company": "字段补充公司",
                          "industry": "", "company_nature": "", "position": "运营经理、渠道经理"})
        store.upsert_job({**common, "job_id": "atomic-analyst", "position": "商业分析师"})
        store.upsert_job({**common, "job_id": "false-atomic", "position": "部分岗位接受应届生"})
        store.ensure_opening_candidates()
        verified = store.verify_deterministic_openings()
        check(verified["verified"] == 2 and verified["structured"] == 2,
              "原文精确的单岗位全部入库，企业字段不完整的继续在线补全")

        env = dict(os.environ)
        env["PYTHONPATH"] = APP
        process = subprocess.Popen([sys.executable, "job_radar.py", "serve"], cwd=APP, env=env,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for _ in range(40):
            try:
                if urllib.request.urlopen(BASE + "/api/health", timeout=1).status == 200:
                    break
            except Exception:
                time.sleep(.2)
        else:
            output = process.stdout.read().decode("utf-8", errors="replace") if process.stdout else ""
            raise RuntimeError("server did not start: " + output[-2000:])

        status, login, headers = request("POST", "/api/login", {
            "email": "free@example.test", "password": password,
        })
        check(status == 200, "普通账号可登录")
        cookie = headers.get("Set-Cookie", "").split(";", 1)[0]
        csrf = login["csrf_token"]

        status, payload, _ = request(
            "GET", "/api/v2/jobs?scope=opportunities&pageSize=20"
            "&includeCatalogStats=0&includeVisibilityLedger=0", cookie=cookie)
        check(status == 200 and payload.get("countUnit") == "job",
              "岗位库 API 使用独立岗位口径")
        check("catalogStats" not in payload and "visibilityLedger" not in payload,
              "翻页接口不等待全量统计和可见性账本")
        status, cold_page, _ = request(
            "GET", "/api/v2/jobs?scope=opportunities&pageSize=20", cookie=cookie)
        cold_freshness = cold_page.get("aggregateFreshness") or {}
        check(status == 200 and cold_page.get("catalogStats") is None
              and cold_page.get("visibilityLedger") is None
              and cold_freshness.get("catalogStats", {}).get("available") is False
              and cold_freshness.get("visibilityLedger", {}).get("available") is False,
              "冷缓存岗位列表只报告统计不可用，不在分页请求内重算")
        status, aggregate, _ = request(
            "GET", "/api/v2/job-catalog-stats", cookie=cookie)
        check(status == 200 and aggregate.get("visibilityLedger"),
              "岗位统计和可见性账本通过独立接口刷新")
        stats = aggregate.get("catalogStats") or {}
        check(stats.get("visibleRows") == payload.get("total") == 5
              and stats.get("recruitmentRecords") == 4
              and stats.get("directJobs") == 1 and stats.get("splitJobs") == 4
              and stats.get("unpublishedRows") == 1,
              "页面总数等于直接单岗位加已拆分岗位，上游未公开只保留在治理层")
        status, warm_page, _ = request(
            "GET", "/api/v2/jobs?scope=opportunities&pageSize=20", cookie=cookie)
        warm_freshness = warm_page.get("aggregateFreshness") or {}
        check(status == 200 and warm_page.get("catalogStats", {}).get("visibleRows") == 5
              and warm_page.get("visibilityLedger", {}).get("totalDisplayable") == 5
              and warm_freshness.get("catalogStats", {}).get("cached") is True
              and warm_freshness.get("catalogStats", {}).get("stale") is False
              and warm_freshness.get("visibilityLedger", {}).get("cached") is True
              and warm_freshness.get("visibilityLedger", {}).get("stale") is False,
              "统计刷新后岗位列表只读取同 generation 的热缓存")
        items = payload.get("items") or []
        check(payload.get("total", 0) >= 4,
              "岗位库展示条目不少于源记录，拆分后数量只增不减")
        check(all(item.get("record_kind") == "atomic" for item in items)
              and not any(item.get("job_id") == "parent-collection" for item in items),
              "父招聘合集不再混入用户岗位列表")
        check(not any(item.get("job_id") == "false-atomic" for item in items),
              "无法形成具体岗位的上游记录不混入岗位库")
        enriching = [item for item in items if item.get("parent_job_id") == "parent-enriching"]
        check(len(enriching) == 2 and all(item.get("facts_verified") is False for item in enriching),
              "字段补全中的单岗位保持可见，不删除也不伪造企业字段")
        enriching_status, enriching_detail, _ = request(
            "GET", "/api/v2/jobs/" + enriching[0]["job_id"], cookie=cookie)
        check(enriching_status == 200 and enriching_detail["job"].get("opening_quality") == "structured",
              "字段补全中的单岗位可以直接打开并持续接收后续更新")
        blocked_status, _, _ = request("GET", "/api/v2/jobs/parent-collection", cookie=cookie)
        check(blocked_status == 404, "已拆成子岗位的父合集不再单独重复展示")
        unpublished_status, _, _ = request("GET", "/api/v2/jobs/false-atomic", cookie=cookie)
        check(unpublished_status == 404,
              "上游未公开记录仅供内部治理，普通用户无法直接读取")
        extracted = next(item for item in items if item.get("parent_job_id") == "parent-collection")
        check(extracted.get("position") in ("AI产品经理", "算法工程师"),
              "多岗位招聘信息被拆成可单独阅读的岗位")

        status, detail, _ = request("GET", "/api/v2/jobs/" + extracted["job_id"], cookie=cookie)
        check(status == 200 and detail.get("match") is None,
              "普通用户可查看拆分岗位详情，但不获取 VIP 匹配数据")
        status, application, _ = request("POST", "/api/v2/applications", {
            "jobId": extracted["job_id"], "status": "intended",
        }, cookie=cookie, csrf=csrf)
        check(status == 201 and application["application"]["job_id"] == extracted["job_id"],
              "普通用户可对具体拆分岗位记录想投状态")

        store.upsert_job({**common, "job_id": "atomic-cache-invalidation",
                          "position": "缓存失效验证工程师"})
        status, stale_page, _ = request(
            "GET", "/api/v2/jobs?scope=opportunities&pageSize=20", cookie=cookie)
        stale_freshness = stale_page.get("aggregateFreshness") or {}
        check(status == 200 and stale_page.get("total") == 6
              and stale_page.get("catalogStats", {}).get("visibleRows") == 5
              and stale_freshness.get("catalogStats", {}).get("stale") is True
              and stale_freshness.get("visibilityLedger", {}).get("stale") is True,
              "岗位写入后 total 立即更新，旧统计明确标记 stale 且不阻塞列表")
        status, refreshed, _ = request(
            "GET", "/api/v2/job-catalog-stats", cookie=cookie)
        check(status == 200 and refreshed.get("catalogStats", {}).get("visibleRows") == 6
              and refreshed.get("aggregateFreshness", {}).get("catalogStats", {}).get("stale") is False,
              "独立统计接口按新 data generation 刷新缓存")

        status, profile, _ = request("GET", "/api/v2/profile", cookie=cookie)
        check(status == 403 and profile.get("error", {}).get("code") == "vip_required",
              "求职画像 API 完整收紧为 VIP 专属功能")
        status, _, _ = request("GET", "/api/v2/recommendations", cookie=cookie)
        check(status == 403, "VIP 岗位决策清单对普通账号保持权限边界")
        print("== 岗位机会视图与会员边界回归全部通过 ==")
        return 0
    finally:
        if process:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
