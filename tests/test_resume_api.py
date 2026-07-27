# -*- coding: utf-8 -*-
"""VIP 简历 API：Cookie 会话、CSRF、会员边界和跨用户隔离。"""
import base64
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
TMP = tempfile.mkdtemp(prefix="jrb_resume_api_")
PORT = 38108
BASE = f"http://127.0.0.1:{PORT}"
os.environ.update({
    "DATABASE_BACKEND": "sqlite", "DATABASE_URL": "",
    "SESSION_SECRET": "x" * 24, "SIGN_SECRET": "y" * 24,
    "CSRF_SECRET": "z" * 24, "SYNC_SECRET": "s" * 24,
    "JOBRADAR_DATA_DIR": TMP, "JOBRADAR_PORT": str(PORT),
    "SECURE_COOKIE": "0", "JOBRADAR_RECONCILE_MODE": "0",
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
    if data is not None: req.add_header("Content-Type", "application/json")
    if cookie: req.add_header("Cookie", cookie)
    if csrf: req.add_header("X-CSRF-Token", csrf)
    try:
        response = urllib.request.urlopen(req, timeout=15)
        return response.status, json.loads(response.read().decode() or "{}"), response.headers
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode() or "{}"), error.headers


def login(email, password):
    status, payload, headers = request("POST", "/api/login", {"email": email, "password": password})
    check(status == 200, email + " 可登录")
    return headers.get("Set-Cookie", "").split(";", 1)[0], payload["csrf_token"]


def main():
    process = None
    try:
        store.init_db()
        password = "ResumeAPI2026!"
        password_hash, salt = auth.hash_password(password)
        store.create_user("vip-a@example.test", "VIP A", password_hash, salt, membership_tier="vip")
        store.create_user("vip-b@example.test", "VIP B", password_hash, salt, membership_tier="vip")
        store.create_user("free@example.test", "Free", password_hash, salt, membership_tier="free")
        store.upsert_job({"job_id": "job-1", "company": "示例科技", "position": "AI产品经理",
                          "location": "上海", "industry": "人工智能", "batch": "秋招",
                          "jiebie_years": [2027], "requirements": "需求分析 产品设计 Figma SQL",
                          "apply_url": "https://example.com/apply", "deadline_raw": "招满即止", "sources": ["td1"]})
        env = dict(os.environ); env["PYTHONPATH"] = APP
        process = subprocess.Popen([sys.executable, "job_radar.py", "serve"], cwd=APP, env=env,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for _ in range(60):
            try:
                if urllib.request.urlopen(BASE + "/api/health", timeout=1).status == 200: break
            except Exception: time.sleep(.2)
        else:
            output = process.stdout.read().decode("utf-8", errors="replace") if process.stdout else ""
            raise RuntimeError("server did not start: " + output[-2000:])

        vip_cookie, vip_csrf = login("vip-a@example.test", password)
        other_cookie, _ = login("vip-b@example.test", password)
        free_cookie, free_csrf = login("free@example.test", password)
        status, payload, _ = request("GET", "/api/v2/resumes", cookie=free_cookie)
        check(status == 403 and payload["error"]["code"] == "vip_required", "普通账号无法读取 VIP 简历 API")
        status, payload, _ = request("GET", "/api/v2/profile", cookie=free_cookie)
        check(status == 403 and payload["error"]["code"] == "vip_required", "求职画像为 VIP 专属功能")
        status, payload, _ = request("PUT", "/api/v2/profile", {"degree": "本科"}, cookie=free_cookie, csrf=free_csrf)
        check(status == 403 and payload["error"]["code"] == "vip_required", "普通账号不能写入 VIP 画像")
        status, _, _ = request("POST", "/api/v2/resumes", {"name": "x"}, cookie=vip_cookie, csrf="wrong")
        check(status == 403, "简历上传必须通过 CSRF 验证")

        text = "产品经理简历\n主导需求分析和产品设计，使用 SQL 完成数据分析，推动 2 个项目上线。\n具备用户研究、竞品分析和项目管理经验。\n负责跨团队沟通与方案交付，通过实验和用户反馈迭代功能，并跟踪上线后的业务指标。"
        status, uploaded, _ = request("POST", "/api/v2/resumes", {
            "name": "AI产品版", "fileName": "resume.txt",
            "fileBase64": base64.b64encode(text.encode()).decode(), "selectedTemplateId": "product",
        }, cookie=vip_cookie, csrf=vip_csrf)
        resume_id = uploaded.get("resume", {}).get("resume_id")
        check(status == 201 and resume_id and uploaded["resume"]["parse_status"] == "ready", "VIP 可上传并解析简历")
        status, listed, _ = request("GET", "/api/v2/resumes", cookie=vip_cookie)
        check(status == 200 and len(listed["items"]) == 1 and "content_text" not in listed["items"][0],
              "简历列表不下发大段隐私正文")
        status, _, _ = request("GET", "/api/v2/resumes/" + resume_id, cookie=other_cookie)
        check(status == 404, "其他 VIP 账号也无法读取本人简历")
        status, analysis, _ = request("POST", f"/api/v2/resumes/{resume_id}/analyze", {"jobId": "job-1"},
                                      cookie=vip_cookie, csrf=vip_csrf)
        result = analysis.get("analysis") or {}
        check(status == 200 and result.get("job", {}).get("jobId") == "job-1"
              and result.get("recommendedTemplate", {}).get("id") == "product",
              "VIP 可对一个具体岗位生成有边界的简历建议")
        status, variant_payload, _ = request("POST", f"/api/v2/resumes/{resume_id}/variants",
            {"jobId": "job-1", "selectedTemplateId": "product"}, cookie=vip_cookie, csrf=vip_csrf)
        variant = variant_payload.get("resume") or {}
        check(status == 201 and variant.get("variant_kind") == "targeted"
              and variant.get("target_company") == "示例科技",
              "VIP 可创建不覆盖主简历的公司·岗位定制版")
        status, _, _ = request("GET", "/api/v2/resumes/" + variant["resume_id"], cookie=other_cookie)
        check(status == 404, "定制简历 API 不可跨用户读取")
        print("== VIP 简历 API 回归全部通过 ==")
        return 0
    finally:
        if process:
            process.terminate()
            try: process.wait(timeout=5)
            except subprocess.TimeoutExpired: process.kill()
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
