# -*- coding: utf-8 -*-
"""HTTP regression for the recommendation strategy confirmation loop."""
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
TMP = tempfile.mkdtemp(prefix="jrb-recommendation-mode-api-")
DB_PATH = os.path.join(TMP, "recommendation_mode_api_test.db")
PORT = 38122
BASE = f"http://127.0.0.1:{PORT}"
os.environ.update({
    "DATABASE_BACKEND": "sqlite", "DATABASE_URL": "",
    "SESSION_SECRET": "x" * 24, "SIGN_SECRET": "y" * 24,
    "CSRF_SECRET": "z" * 24, "SYNC_SECRET": "s" * 24,
    "JOBRADAR_DATA_DIR": TMP, "JOBRADAR_PORT": str(PORT),
    "SQLITE_DATABASE_PATH": DB_PATH,
    "JOBRADAR_BIND": "127.0.0.1", "SECURE_COOKIE": "0",
    "JOBRADAR_ENVIRONMENT": "development",
    "JOBRADAR_RECONCILE_MODE": "0",
})
sys.path.insert(0, APP)

import auth
import scoring
import store


def request(method, path, body=None, cookie="", csrf=""):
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
        password = "RecommendationMode2026!"
        password_hash, salt = auth.hash_password(password)
        uid = store.create_user("mode-api@example.test", "模式接口测试", password_hash, salt,
                                membership_tier="vip")
        store.upsert_profile(uid, {
            "school_ug": "测试大学", "major_ug": "人工智能", "degree": "本科",
            "intent_positions": [], "excluded_positions": [],
        })
        store.upsert_job({
            "job_id": "mode-api-job", "company": "测试公司", "position": "AI解决方案顾问",
            "location": "上海", "industry": "人工智能", "batch": "秋招",
            "jiebie_years": [2027], "requirements": "人工智能、客户方案和项目沟通",
            "apply_url": "https://example.com/mode-api-job", "deadline_raw": "招满即止",
            "sources": ["test"],
        })
        scoring.rescore_user(uid)

        env = dict(os.environ)
        env["PYTHONPATH"] = APP
        process = subprocess.Popen([sys.executable, "job_radar.py", "serve"], cwd=APP, env=env,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for _ in range(80):
            try:
                if urllib.request.urlopen(BASE + "/api/health", timeout=1).status == 200:
                    break
            except Exception:
                time.sleep(0.2)
        else:
            output = process.stdout.read().decode("utf-8", errors="replace") if process.stdout else ""
            raise RuntimeError("server did not start: " + output[-2000:])

        status, login, headers = request("POST", "/api/login", {
            "email": "mode-api@example.test", "password": password,
        })
        assert status == 200, login
        cookie = headers.get("Set-Cookie", "").split(";", 1)[0]
        csrf = login["csrf_token"]

        confirmed_preferences = {
            "communication_preference": "高频沟通",
            "work_style_preference": "跨部门协调",
            "value_priorities": ["成长", "收入", "自由", "稳定"],
            "risk_appetite": "平衡",
        }
        status, payload, _ = request("PUT", "/api/v2/profile",
                                     confirmed_preferences, cookie, csrf)
        assert status == 200 and all(
            payload["profile"].get(key) == value
            for key, value in confirmed_preferences.items()), payload

        status, payload, _ = request("PUT", "/api/v2/profile",
                                     {"risk_appetite": "随缘"}, cookie, csrf)
        assert status == 400 and payload["error"]["code"] == "invalid_profile_preference"
        status, payload, _ = request("PUT", "/api/v2/profile", {
            "value_priorities": ["成长", "成长", "自由", "稳定"],
        }, cookie, csrf)
        assert status == 400 and payload["error"]["code"] == "invalid_value_priorities"

        status, payload, _ = request("PUT", "/api/v2/profile", {
            "communication_preference": None,
            "work_style_preference": None,
            "value_priorities": None,
            "risk_appetite": None,
        }, cookie, csrf)
        assert status == 200 and all(
            payload["profile"].get(key) is None for key in confirmed_preferences)

        status, proposal, _ = request("POST", "/api/v2/recommendation-chat", {
            "message": "我喜欢高频沟通和跨部门协调，价值排序成长>收入>自由>稳定，风险平衡偏进取",
        }, cookie, csrf)
        assert status == 200 and proposal["confirmationRequired"] is True
        assert proposal["proposal"]["profilePatch"]["risk_appetite"] == "进取"
        assert all(item["source"] == "ai_inferred" and item["requiresConfirmation"]
                   for item in proposal["proposal"]["changes"])
        status, profile_before_confirmation, _ = request(
            "GET", "/api/v2/profile", cookie=cookie)
        assert status == 200 and all(
            profile_before_confirmation["profile"].get(key) is None
            for key in confirmed_preferences)

        status, payload, _ = request("GET", "/api/v2/notification-candidates", cookie=cookie)
        assert status == 200 and payload["items"] == [] and payload["strategyConfirmed"] is False
        assert "进取" not in json.dumps(payload, ensure_ascii=False)

        status, payload, _ = request("POST", "/api/v2/recommendation-chat",
                                     {"action": "confirm"}, cookie, csrf)
        assert status == 200 and payload["confirmed"] is True
        status, confirmed_profile, _ = request("GET", "/api/v2/profile", cookie=cookie)
        assert status == 200 and confirmed_profile["profile"]["risk_appetite"] == "进取"
        assert confirmed_profile["profile"]["communication_preference"] == "高频沟通"
        assert confirmed_profile["profile"]["work_style_preference"] == "跨部门协调"
        assert confirmed_profile["profile"]["value_priorities"] == ["成长", "收入", "自由", "稳定"]

        status, _, _ = request("POST", "/api/v2/recommendation-chat",
                               {"message": "风险偏好保守"}, cookie, csrf)
        assert status == 200
        status, payload, _ = request("POST", "/api/v2/recommendation-chat",
                                     {"action": "reject"}, cookie, csrf)
        assert status == 200 and payload["confirmed"] is False
        status, rejected_profile, _ = request("GET", "/api/v2/profile", cookie=cookie)
        assert status == 200 and rejected_profile["profile"]["risk_appetite"] == "进取"

        status, payload, _ = request("PUT", "/api/v2/recommendation-mode",
                                     {"mode": "AI_DISCOVERY"}, cookie, csrf)
        assert status == 200 and payload["recommendationStrategy"] == {
            "mode": "AI_DISCOVERY", "confirmed": True,
        }
        status, payload, _ = request("PUT", "/api/v2/recommendation-mode",
                                     {"mode": "HYBRID"}, cookie, csrf)
        assert status == 200 and payload["recommendationStrategy"]["mode"] == "HYBRID"
        status, payload, _ = request("PUT", "/api/v2/recommendation-mode",
                                     {"mode": "USER_INTENT"}, cookie, csrf)
        assert status == 200 and payload["recommendationStrategy"]["mode"] == "USER_INTENT"
        status, payload, _ = request("PUT", "/api/v2/recommendation-mode",
                                     {"mode": "NOT_A_MODE"}, cookie, csrf)
        assert status == 400 and payload["error"]["code"] == "invalid_recommendation_mode"
        status, _, _ = request("PUT", "/api/v2/recommendation-mode",
                               {"mode": "AI_DISCOVERY"}, cookie, "wrong-csrf")
        assert status == 403
        print("recommendation mode API tests: PASS")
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
    raise SystemExit(main())
