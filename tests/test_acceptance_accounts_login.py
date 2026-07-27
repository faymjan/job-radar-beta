# -*- coding: utf-8 -*-
"""Fixed acceptance accounts and login limiter closeout coverage."""
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
TMP = tempfile.mkdtemp(prefix="jrb_acceptance_login_")
PORT = 38112
BASE = f"http://127.0.0.1:{PORT}"
EMAILS = ("286512146@qq.com", "chowyeeh@qq.com", "faymeg@qq.com")
PASSWORDS = {
    "JOBRADAR_ACCEPTANCE_USER_PASSWORD": "user-" + secrets.token_urlsafe(18),
    "JOBRADAR_ACCEPTANCE_VIP_PASSWORD": "vip-" + secrets.token_urlsafe(18),
    "JOBRADAR_ACCEPTANCE_SUPERADMIN_PASSWORD": "admin-" + secrets.token_urlsafe(18),
}

os.environ.update({
    "DATABASE_BACKEND": "sqlite",
    "DATABASE_URL": "",
    "SESSION_SECRET": "acceptance-session-secret",
    "SIGN_SECRET": "acceptance-sign-secret",
    "CSRF_SECRET": "acceptance-csrf-secret",
    "SYNC_SECRET": "acceptance-sync-secret",
    "JOBRADAR_DATA_DIR": TMP,
    "SQLITE_DATABASE_PATH": os.path.join(TMP, "acceptance.sqlite3"),
    "JOBRADAR_BASELINE_PATH": os.path.join(TMP, "no-baseline.json"),
    "JOBRADAR_PORT": str(PORT),
    "JOBRADAR_BIND": "127.0.0.1",
    "JOBRADAR_ENVIRONMENT": "development",
    "ALLOW_LOCAL_LOGIN_TESTING": "1",
    "LOCAL_LOGIN_TEST_EMAILS": ",".join(EMAILS),
    "SECURE_COOKIE": "0",
    "JOBRADAR_RECONCILE_MODE": "0",
    **PASSWORDS,
})
sys.path.insert(0, APP)

import config
import auth
import provision_test_accounts
import store


def check(value, message):
    if not value:
        raise AssertionError(message)
    print("[OK]", message)


def request(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        response = urllib.request.urlopen(req, timeout=15)
        raw = response.read().decode()
        return response.status, json.loads(raw or "{}"), response.headers
    except urllib.error.HTTPError as error:
        raw = error.read().decode()
        try:
            payload = json.loads(raw or "{}")
        except ValueError:
            payload = {}
        return error.code, payload, error.headers


def wait_for_server(process):
    for _ in range(180):
        if process.poll() is not None:
            output = process.stdout.read().decode("utf-8", errors="replace")
            raise RuntimeError("server exited early\n" + output[-2000:])
        try:
            if urllib.request.urlopen(BASE + "/api/health", timeout=1).status == 200:
                return
        except Exception:
            time.sleep(0.5)
    process.terminate()
    try:
        output = process.communicate(timeout=5)[0].decode("utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        process.kill()
        output = process.communicate(timeout=5)[0].decode("utf-8", errors="replace")
    raise RuntimeError("server did not start\n" + output[-2000:])


def login(email, password):
    return request("POST", "/api/login", {"email": email, "password": password})


def audit_text():
    connection = store.conn()
    try:
        rows = connection.execute(
            "SELECT action,detail,ip FROM audit_logs ORDER BY created_at"
        ).fetchall()
        return "\n".join(
            f"{row['action']} {row['detail']} {row['ip']}" for row in rows
        )
    finally:
        connection.close()


def main():
    process = None
    try:
        first = provision_test_accounts.provision_accounts()
        fixed_user = store.get_user_by_email("286512146@qq.com")
        store.upsert_profile(fixed_user["user_id"], {
            "self_intro": "profile-preservation-marker",
            "intent_cities": ["上海"],
        })
        unrelated_password_hash, unrelated_password_salt = auth.hash_password(
            secrets.token_urlsafe(20))
        unrelated_id = store.create_user(
            "unrelated@example.test", "Unrelated User",
            unrelated_password_hash, unrelated_password_salt)
        second = provision_test_accounts.provision_accounts()
        check(first["created"] == 3, "provisioning 首次创建三组固定账号")
        check(second["created"] == 0 and second["updated"] == 0
              and second["unchanged"] == 3, "provisioning 第二次运行变更为 0")
        preserved_profile = store.get_profile(fixed_user["user_id"])
        check(preserved_profile["self_intro"] == "profile-preservation-marker",
              "provisioning 不覆盖固定账号画像")
        unrelated = store.get_user_by_email("unrelated@example.test")
        check(unrelated and unrelated["user_id"] == unrelated_id
              and unrelated["display_name"] == "Unrelated User",
              "provisioning 不修改其他用户")

        free = store.get_user_by_email("286512146@qq.com")
        vip = store.get_user_by_email("chowyeeh@qq.com")
        admin = store.get_user_by_email("faymeg@qq.com")
        check(free["role"] == "user" and free["membership_tier"] == "free",
              "普通用户角色准确")
        check(vip["role"] == "user" and vip["membership_tier"] == "vip",
              "VIP 用户角色准确")
        check(admin["role"] == "superadmin", "超级管理员角色准确")
        connection = store.conn()
        try:
            total = connection.execute(
                "SELECT COUNT(*) FROM users WHERE email IN (?,?,?)", EMAILS
            ).fetchone()[0]
        finally:
            connection.close()
        check(total == 3, "固定账号不会重复创建用户")

        env = dict(os.environ)
        env["PYTHONPATH"] = APP
        process = subprocess.Popen(
            [sys.executable, "job_radar.py", "serve"],
            cwd=APP,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        wait_for_server(process)

        status, _, _ = login("286512146@qq.com", PASSWORDS["JOBRADAR_ACCEPTANCE_USER_PASSWORD"])
        check(status == 200, "普通用户正确密码登录")
        status, _, _ = login("chowyeeh@qq.com", PASSWORDS["JOBRADAR_ACCEPTANCE_VIP_PASSWORD"])
        check(status == 200, "VIP 正确密码登录")
        status, _, _ = login("faymeg@qq.com", PASSWORDS["JOBRADAR_ACCEPTANCE_SUPERADMIN_PASSWORD"])
        check(status == 200, "超管正确密码登录")

        status, payload, _ = login("286512146@qq.com", "wrong-password")
        check(status == 401 and payload.get("error") == "invalid_credentials",
              "错误密码被拒绝")

        free_key = config.login_rate_key("127.0.0.1", "286512146@qq.com")
        for _ in range(5):
            status, _, _ = login("286512146@qq.com", "wrong-password")
            check(status == 401, "多次错误密码仍是认证失败")
        status, _, _ = login("286512146@qq.com", PASSWORDS["JOBRADAR_ACCEPTANCE_USER_PASSWORD"])
        check(status == 200, "多次错误后正确密码立即成功")
        check(store.rate_count("login", free_key, config.RATE_LIMITS["login"]["window"]) == 0,
              "登录成功清除该账号失败记录")

        for email in EMAILS:
            for _ in range(2):
                status, _, _ = login(email, "wrong-password")
                check(status == 401, "共享 IP 下账号失败记录互不污染")
        for env_name, email in (
            ("JOBRADAR_ACCEPTANCE_USER_PASSWORD", "286512146@qq.com"),
            ("JOBRADAR_ACCEPTANCE_VIP_PASSWORD", "chowyeeh@qq.com"),
            ("JOBRADAR_ACCEPTANCE_SUPERADMIN_PASSWORD", "faymeg@qq.com"),
        ):
            status, _, _ = login(email, PASSWORDS[env_name])
            check(status == 200, "三账号共享同一 IP 不互相锁定")

        for env_name, email in (
            ("JOBRADAR_ACCEPTANCE_USER_PASSWORD", "286512146@qq.com"),
            ("JOBRADAR_ACCEPTANCE_VIP_PASSWORD", "chowyeeh@qq.com"),
            ("JOBRADAR_ACCEPTANCE_SUPERADMIN_PASSWORD", "faymeg@qq.com"),
            ("JOBRADAR_ACCEPTANCE_USER_PASSWORD", "286512146@qq.com"),
            ("JOBRADAR_ACCEPTANCE_VIP_PASSWORD", "chowyeeh@qq.com"),
            ("JOBRADAR_ACCEPTANCE_SUPERADMIN_PASSWORD", "faymeg@qq.com"),
        ):
            status, _, _ = login(email, PASSWORDS[env_name])
            check(status == 200, "本地自动化连续切换角色不触发封禁")

        saw_request_429 = False
        for _ in range(config.RATE_LIMITS["login_request"]["max"] + 5):
            status, payload, _ = request(
                "POST", "/api/login", {"email": "", "password": ""}
            )
            if status == 429:
                saw_request_429 = payload.get("retry_after", 0) <= 60
                break
        check(saw_request_429, "异常高频请求仍被请求级保护拦截")

        output = ""
        if process.stdout:
            process.terminate()
            output = process.communicate(timeout=5)[0].decode("utf-8", errors="replace")
            process = None
        combined_logs = output + "\n" + audit_text()
        for secret_value in tuple(PASSWORDS.values()) + (
            os.environ["SESSION_SECRET"], os.environ["SIGN_SECRET"],
            os.environ["CSRF_SECRET"], os.environ["SYNC_SECRET"],
        ):
            check(secret_value not in combined_logs, "密码和密钥不出现在日志")
        check("30" not in str(payload.get("retry_after", "")),
              "登录限流响应不再返回 30 分钟等待")
        print("acceptance account login tests: ok")
        return 0
    finally:
        if process is not None:
            process.terminate()
            try:
                process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate(timeout=5)
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
