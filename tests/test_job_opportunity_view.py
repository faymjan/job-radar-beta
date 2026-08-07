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
    "DATABASE_BACKEND": "sqlite",
    "DATABASE_URL": "",
    "SESSION_SECRET": "x" * 24,
    "SIGN_SECRET": "y" * 24,
    "CSRF_SECRET": "z" * 24,
    "SYNC_SECRET": "s" * 24,
    "JOBRADAR_DATA_DIR": TMP,
    "JOBRADAR_PORT": str(PORT),
    "JOBRADAR_BIND": "127.0.0.1",
    "SECURE_COOKIE": "0",
    "JOBRADAR_ENVIRONMENT": "development",
    "JOBRADAR_PERFORMANCE_METRICS": "1",
    "JOBRADAR_RECONCILE_MODE": "0",
    "ENABLE_HYBRID_JOB_READ": "1",
})
sys.path.insert(0, APP)

import auth
import public_references
import scoring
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
        user_id = store.create_user(
            "free@example.test", "普通求职者", password_hash, salt,
            role="user", membership_tier="free")
        store.upsert_profile(user_id, {
            "grad_year": 2027,
            "degree": "本科",
            "intent_positions": ["产品经理", "商业分析师"],
            "intent_cities": ["上海"],
        })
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
        store.upsert_job({**common, "job_id": "atomic-analyst-copy",
                          "company": "示例科技重复记录", "position": "商业分析师"})
        store.upsert_job({**common, "job_id": "false-atomic", "position": "部分岗位接受应届生"})
        now = store.now_iso()
        connection = store.conn()
        connection.execute(
            """INSERT INTO employer_entities(
                 employer_id,canonical_name,created_at,updated_at)
               VALUES(?,?,?,?) ON CONFLICT(employer_id) DO NOTHING""",
            (store.company_key("示例科技"), "示例科技", now, now),
        )
        connection.execute(
            """INSERT INTO raw_job_source_record(
                 raw_record_id,source_id,batch_id,row_number,raw_company_name,
                 raw_job_title,raw_location,raw_payload,import_time,content_hash)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            ("raw-atomic-analyst-copy", "duplicate-source", "duplicate-batch", 1,
             "示例科技重复记录", "商业分析师", "上海", "{}", now, "duplicate-hash"),
        )
        connection.execute(
            """INSERT INTO job_source_records(
                 source_id,job_id,source_record_key,company,position,location,
                 import_batch_id,source_row_number,imported_at,raw_json)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            ("duplicate-source", "atomic-analyst-copy", "duplicate-key",
             "示例科技重复记录", "商业分析师", "上海", "duplicate-batch", 1, now, "{}"),
        )
        connection.execute(
            """INSERT INTO fusion_canonical_jobs(
                 canonical_job_id,canonical_employer_id,canonical_title,location,
                 requirement,application_url,source_count,quality_score,quality_level,
                 job_status,production_job_id,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            ("canonical-analyst", store.company_key("示例科技"), "商业分析师",
             "上海", common["requirements"], common["apply_url"], 2, 0.98,
             "A", "ACTIVE", "atomic-analyst", now, now),
        )
        connection.execute(
            """INSERT INTO fusion_source_job_record(
                 source_record_id,raw_record_id,source_id,canonical_job_id,
                 raw_title,content_hash,match_type,match_confidence,
                 match_evidence,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            ("fusion-analyst-copy", "raw-atomic-analyst-copy", "duplicate-source",
             "canonical-analyst", "商业分析师", "duplicate-hash", "EXACT_MATCH",
             0.99, "{}", now, now),
        )
        connection.commit()
        connection.close()
        store.add_application(user_id, "atomic-analyst-copy", status="intended")
        check(not store.is_public_opportunity_target(
            "atomic-analyst-copy", hybrid=True), "confirmed duplicate 不属于公开 scope")
        store.ensure_opening_candidates()
        verified = store.verify_deterministic_openings()
        check(verified["verified"] == 2 and verified["structured"] == 2,
              "原文精确的单岗位全部入库，企业字段不完整的继续在线补全")
        scoring.rescore_user(user_id)
        public_match_ids = {
            item["job_id"] for item in store.search_matches(
                user_id, filters={"tab": "all"}, page=1, page_size=20,
                hybrid=True)[0]
        }
        legacy_recommendation_ids = {
            item["job_id"] for item in store.get_user_matches(
                user_id, tab="all", page_size=20, hybrid=True)
        }
        expected_opening_ids = {
            item["opening_id"] for item in
            store.get_verified_openings("parent-collection")
        }
        check("parent-collection" not in public_match_ids,
              "旧匹配搜索不返回已拆分父记录")
        check(expected_opening_ids.issubset(public_match_ids),
              f"旧匹配搜索返回公开 opening target ({sorted(public_match_ids)})")
        check(expected_opening_ids.issubset(legacy_recommendation_ids),
              f"旧推荐接口返回公开 opening target ({sorted(legacy_recommendation_ids)})")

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
        check(not any(item.get("job_id") == "atomic-analyst-copy" for item in items),
              "confirmed duplicate 不混入岗位列表")
        enriching_parent = public_references.public_reference(
            "job", "parent-enriching")
        enriching = [item for item in items
                     if item.get("parent_job_id") == enriching_parent]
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
        duplicate_v2_status, _, _ = request(
            "GET", "/api/v2/jobs/atomic-analyst-copy", cookie=cookie)
        duplicate_legacy_status, _, _ = request(
            "GET", "/api/job/atomic-analyst-copy", cookie=cookie)
        check(duplicate_v2_status == 404 and duplicate_legacy_status == 404,
              "v2 与保留的旧详情路由均隐藏 confirmed duplicate")
        v2_apps_status, v2_apps, _ = request(
            "GET", "/api/v2/applications", cookie=cookie)
        legacy_apps_status, legacy_apps, _ = request(
            "GET", "/api/applications", cookie=cookie)
        check(v2_apps_status == 200 and legacy_apps_status == 200
              and not any(item["job_id"] == "atomic-analyst-copy"
                          for item in v2_apps["items"])
              and not any(item["job_id"] == "atomic-analyst-copy"
                          for item in legacy_apps["applications"]),
              "历史投递记录不会重新暴露 confirmed duplicate")
        duplicate_v2_apply, _, _ = request(
            "POST", "/api/v2/applications",
            {"jobId": "atomic-analyst-copy", "status": "intended"},
            cookie=cookie, csrf=csrf)
        duplicate_legacy_apply, _, _ = request(
            "POST", "/api/applications",
            {"job_id": "atomic-analyst-copy", "status": "intended"},
            cookie=cookie, csrf=csrf)
        check(duplicate_v2_apply == 404 and duplicate_legacy_apply == 404,
              "v2 与保留的旧投递动作均拒绝 confirmed duplicate")
        collection_parent = public_references.public_reference(
            "job", "parent-collection")
        extracted = next(item for item in items
                         if item.get("parent_job_id") == collection_parent)
        check(extracted.get("position") in ("AI产品经理", "算法工程师"),
              "多岗位招聘信息被拆成可单独阅读的岗位")

        status, detail, _ = request("GET", "/api/v2/jobs/" + extracted["job_id"], cookie=cookie)
        check(status == 200 and detail.get("match") is None,
              "普通用户可查看拆分岗位详情，但不获取 VIP 匹配数据")
        legacy_detail_status, legacy_detail, _ = request(
            "GET", "/api/job/" + extracted["job_id"], cookie=cookie)
        check(legacy_detail_status == 200
              and legacy_detail.get("job", {}).get("opening_quality") in ("structured", "verified"),
              "保留的旧详情路由可解析同一公开拆分岗位引用")
        status, application, _ = request("POST", "/api/v2/applications", {
            "jobId": extracted["job_id"], "status": "intended",
        }, cookie=cookie, csrf=csrf)
        check(status == 201 and application["application"]["job_id"] == extracted["job_id"],
              "普通用户可对具体拆分岗位记录想投状态")
        legacy_status, _, _ = request("PUT", "/api/applications", {
            "job_id": extracted["job_id"], "status": "applied",
        }, cookie=cookie, csrf=csrf)
        legacy_list_status, legacy_list, _ = request(
            "GET", "/api/applications", cookie=cookie)
        legacy_application = next(
            (item for item in legacy_list.get("applications", [])
             if item["job_id"] == extracted["job_id"]), {})
        check(legacy_status == 200 and legacy_list_status == 200
              and legacy_application.get("status") == "applied",
              "保留的旧投递路由接受同一公开拆分岗位")

        # Runtime promotion must register exactly the reviewed opening.  It
        # cannot depend on a list request or a catalog-wide reverse lookup.
        connection = store.conn()
        connection.execute(
            "UPDATE users SET email=?,role='superadmin',membership_tier='vip' WHERE user_id=?",
            ("faymeg@qq.com", user_id),
        )
        connection.commit()
        connection.close()
        store.upsert_job({**common, "job_id": "runtime-parent",
                          "position": "运行时产品经理、运行时算法工程师"})
        status, generated, _ = request(
            "POST", "/api/v2/admin/openings/extract",
            {"limit": 20, "parentJobId": "runtime-parent"}, cookie=cookie, csrf=csrf)
        check(status == 200 and generated.get("result", {}).get("newCandidates", 0) >= 2,
              "运行中可生成待审核 opening")
        status, candidates, _ = request(
            "GET", "/api/v2/admin/openings?status=candidate&keyword=%E8%BF%90%E8%A1%8C%E6%97%B6&pageSize=20",
            cookie=cookie)
        runtime_opening = (candidates.get("items") or [{}])[0]
        runtime_opening_id = runtime_opening.get("opening_id")
        status, _, _ = request(
            "PUT", "/api/v2/admin/openings/" + str(runtime_opening_id or ""),
            {"reviewStatus": "verified", "fields": {
                "company": runtime_opening.get("company", ""),
                "position": runtime_opening.get("position", ""),
            }}, cookie=cookie, csrf=csrf)
        runtime_reference = public_references.public_reference(
            "job", runtime_opening_id)
        check(status == 200 and bool(runtime_reference),
              "新审核 opening 获得不可逆 public reference")
        status, runtime_detail, runtime_headers = request(
            "GET", "/api/v2/jobs/" + runtime_reference, cookie=cookie)
        server_timing = runtime_headers.get("Server-Timing", "")
        check(status == 200 and runtime_detail.get("job", {}).get("job_id") == runtime_reference
              and "hit=1" in server_timing and "miss=0" in server_timing,
              "运行中增量登记以 O(1) cache hit 解析，不扫描岗位目录"
              f"(status={status}, publicId={runtime_detail.get('job', {}).get('job_id')}, "
              f"timing={server_timing})")
        status, runtime_application, _ = request(
            "POST", "/api/v2/applications",
            {"jobId": runtime_reference, "status": "intended"},
            cookie=cookie, csrf=csrf)
        check(status == 201
              and runtime_application.get("application", {}).get("job_id") == runtime_reference,
              "同一新 opening public reference 可完成投递")

        process.terminate()
        process.wait(timeout=5)
        process = subprocess.Popen(
            [sys.executable, "job_radar.py", "serve"], cwd=APP, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for _ in range(40):
            try:
                if urllib.request.urlopen(BASE + "/api/health", timeout=1).status == 200:
                    break
            except Exception:
                time.sleep(.2)
        else:
            raise RuntimeError("restarted server did not become healthy")
        status, login, headers = request("POST", "/api/login", {
            "email": "faymeg@qq.com", "password": password,
        })
        cookie = headers.get("Set-Cookie", "").split(";", 1)[0]
        csrf = login["csrf_token"]
        status, restarted_detail, restarted_headers = request(
            "GET", "/api/v2/jobs/" + runtime_reference, cookie=cookie)
        check(status == 200
              and restarted_detail.get("job", {}).get("job_id") == runtime_reference
              and "hit=1" in restarted_headers.get("Server-Timing", ""),
              "服务重启后既有 public reference 由启动预热直接解析")
        hidden_parent_reference = public_references.public_reference(
            "job", "runtime-parent")
        hidden_status, hidden_payload, hidden_headers = request(
            "GET", "/api/v2/jobs/" + hidden_parent_reference, cookie=cookie)
        hidden_text = json.dumps(hidden_payload, ensure_ascii=False)
        hidden_forbidden = (
            str(runtime_opening_id or ""), "runtime-parent", "opening_id",
            "raw_record_id", "source_record_id", "canonical_employer_id",
            "source_evidence", "evidence",
        )
        check(hidden_status == 404
              and not any(value and value in hidden_text for value in hidden_forbidden),
              "public reference 不能绕过公开范围访问父级非公开 opening"
              f"(status={hidden_status}, timing={hidden_headers.get('Server-Timing', '')})")
        connection = store.conn()
        connection.execute(
            "UPDATE users SET email=?,role='user',membership_tier='free' WHERE user_id=?",
            ("free@example.test", user_id),
        )
        connection.commit()
        connection.close()

        status, current_aggregate, _ = request(
            "GET", "/api/v2/job-catalog-stats", cookie=cookie)
        visible_before_cache_write = current_aggregate.get(
            "catalogStats", {}).get("visibleRows")
        check(status == 200 and isinstance(visible_before_cache_write, int),
              "服务重启后重新建立当前 generation 的岗位统计缓存")
        store.upsert_job({**common, "job_id": "atomic-cache-invalidation",
                          "position": "缓存失效验证工程师"})
        status, stale_page, _ = request(
            "GET", "/api/v2/jobs?scope=opportunities&pageSize=20", cookie=cookie)
        stale_freshness = stale_page.get("aggregateFreshness") or {}
        check(status == 200
              and stale_page.get("total") == visible_before_cache_write + 1
              and stale_page.get("catalogStats", {}).get("visibleRows") == visible_before_cache_write
              and stale_freshness.get("catalogStats", {}).get("stale") is True
              and stale_freshness.get("visibilityLedger", {}).get("stale") is True,
              "岗位写入后 total 立即更新，旧统计明确标记 stale 且不阻塞列表")
        status, refreshed, _ = request(
            "GET", "/api/v2/job-catalog-stats", cookie=cookie)
        check(status == 200
              and refreshed.get("catalogStats", {}).get("visibleRows") == visible_before_cache_write + 1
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
