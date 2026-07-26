#!/usr/bin/env python3
"""Real HTTP API acceptance against a fully migrated PostgreSQL snapshot."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from urllib.parse import urlsplit


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
PORT = int(os.environ.get("TEST_PORT", "38213"))
BASE = f"http://127.0.0.1:{PORT}"
TOKEN = uuid.uuid4().hex[:12]
EMAIL = f"pg-snapshot-{TOKEN}@example.test"
PASSWORD = "Postgres-Snapshot-2026!"
sys.path.insert(0, APP)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPENER = urllib.request.build_opener(NoRedirect)


def request(method, path, body=None, cookie="", csrf=""):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    item = urllib.request.Request(BASE + path, data=data, method=method)
    if data is not None:
        item.add_header("Content-Type", "application/json")
    if cookie:
        item.add_header("Cookie", cookie)
    if csrf:
        item.add_header("X-CSRF-Token", csrf)
    try:
        response = OPENER.open(item, timeout=30)
        payload = response.read().decode("utf-8")
        return response.status, json.loads(payload) if payload else {}, response.headers
    except urllib.error.HTTPError as exc:
        try:
            payload = json.loads(exc.read().decode("utf-8"))
        except Exception:
            payload = {}
        return exc.code, payload, exc.headers


def start_server(environment):
    process = subprocess.Popen(
        [sys.executable, "job_radar.py", "serve"], cwd=APP, env=environment,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    for _ in range(240):
        if process.poll() is not None:
            break
        try:
            status, payload, _ = request("GET", "/api/health")
            if status == 200 and payload.get("ok") is True:
                return process
        except Exception:
            pass
        time.sleep(0.1)
    process.terminate()
    output = process.communicate(timeout=10)[0].decode("utf-8", errors="replace")
    raise RuntimeError("PostgreSQL snapshot server failed to start\n" + output[-5000:])


def stop_server(process):
    if not process:
        return
    process.terminate()
    try:
        process.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate(timeout=10)


def main():
    url = str(os.environ.get("TEST_POSTGRES_DATABASE_URL") or "").strip()
    if not url:
        print("postgresql snapshot API test: SKIP (TEST_POSTGRES_DATABASE_URL is not set)")
        return 0
    if "test" not in urlsplit(url).path.rsplit("/", 1)[-1].lower():
        raise SystemExit("refusing PostgreSQL API test: database name must contain 'test'")
    environment = dict(os.environ)
    environment.update({
        "DATABASE_BACKEND": "postgresql",
        "DATABASE_URL": url,
        "SESSION_SECRET": "pg-snapshot-session-secret-2026",
        "SIGN_SECRET": "pg-snapshot-sign-secret-2026",
        "CSRF_SECRET": "pg-snapshot-csrf-secret-2026",
        "SYNC_SECRET": "pg-snapshot-sync-secret-2026",
        "JOBRADAR_DATA_DIR": f"/private/tmp/jobradar-pg-snapshot-api-{TOKEN}",
        "JOBRADAR_PORT": str(PORT),
        "JOBRADAR_BIND": "127.0.0.1",
        "SECURE_COOKIE": "0",
        "JOBRADAR_TEST_MODE": "1",
        "JOBRADAR_RECONCILE_MODE": "0",
        "ENABLE_HYBRID_JOB_READ": "1",
        "HYBRID_READ_TEST_EMAILS": EMAIL,
        "PYTHONPATH": os.pathsep.join(
            value for value in (APP, environment.get("PYTHONPATH", "")) if value),
        "PYTHONPYCACHEPREFIX": f"/private/tmp/jobradar-pg-api-pycache-{TOKEN}",
    })
    os.environ.update(environment)
    import db
    import store

    store.init_db()
    invite = store.create_invite(EMAIL)
    process = None
    try:
        process = start_server(environment)
        status, registered, headers = request("POST", "/api/register", {
            "invite_code": invite,
            "email": EMAIL,
            "display_name": "PostgreSQL Snapshot API",
            "password": PASSWORD,
        })
        assert status == 200 and registered.get("ok") is True, (status, registered)
        cookie = "sid=" + headers["Set-Cookie"].split("sid=", 1)[1].split(";", 1)[0]
        csrf = registered["csrf_token"]

        status, session, _ = request("GET", "/api/v2/session", cookie=cookie)
        assert status == 200 and session["user"]["role"] == "user"
        status, jobs, _ = request(
            "GET", "/api/v2/jobs?page=1&pageSize=20", cookie=cookie)
        assert status == 200 and jobs["total"] == 16656 and len(jobs["items"]) == 20
        assert jobs["catalogStats"]["legacyVisibleRows"] == 16901
        assert jobs["catalogStats"]["confirmedDuplicateReduction"] == 245
        assert jobs["visibilityLedger"]["gap"] == 0
        assert jobs["hybridRead"].get("total") == 16656
        assert all(
            all(field in item for field in (
                "needs_information", "qualification_status",
                "qualification_unknown", "status_unknown"))
            for item in jobs["items"])
        status, jobs_after_1000, _ = request(
            "GET", "/api/v2/jobs?page=30&pageSize=40", cookie=cookie)
        assert status == 200 and jobs_after_1000["total"] == 16656
        assert len(jobs_after_1000["items"]) == 40
        first_job = jobs["items"][0]["job_id"]
        status, detail, _ = request(
            "GET", "/api/v2/jobs/" + urllib.parse.quote(first_job), cookie=cookie)
        assert status == 200 and detail["job"]["job_id"] == first_job

        status, filtered, _ = request(
            "GET", "/api/v2/jobs?page=1&pageSize=20&keyword="
            + urllib.parse.quote("工程师"), cookie=cookie)
        assert status == 200 and filtered["total"] > 0
        status, companies, _ = request(
            "GET", "/api/v2/companies?page=1&pageSize=20", cookie=cookie)
        assert status == 200 and companies["total"] == 9771 and companies["items"]
        assert companies["summary"] == {
            "total_employers": 9771,
            "with_visible_jobs": 3107,
            "with_active_jobs": 3104,
            "without_active_jobs": 6667,
            "without_any_jobs": 6664,
        }
        status, companies_after_3000, _ = request(
            "GET", "/api/v2/companies?page=76&pageSize=40", cookie=cookie)
        assert status == 200 and companies_after_3000["total"] == 9771
        assert len(companies_after_3000["items"]) == 40
        status, inactive_companies, _ = request(
            "GET", "/api/v2/companies?page=1&pageSize=20&status=inactive",
            cookie=cookie)
        assert status == 200 and inactive_companies["total"] == 6667
        inactive_key = inactive_companies["items"][0]["company_key"]
        status, inactive_company, _ = request(
            "GET", "/api/v2/companies/" + urllib.parse.quote(inactive_key),
            cookie=cookie)
        assert status == 200 and inactive_company["total"] == 0
        status, active_companies, _ = request(
            "GET", "/api/v2/companies?page=1&pageSize=20&status=active",
            cookie=cookie)
        assert status == 200 and active_companies["total"] == 3104
        active_key = active_companies["items"][0]["company_key"]
        status, active_company, _ = request(
            "GET", "/api/v2/companies/" + urllib.parse.quote(active_key),
            cookie=cookie)
        assert status == 200 and active_company["items"]

        status, _, _ = request("GET", "/api/v2/admin/sources", cookie=cookie)
        assert status == 403
        status, _, _ = request(
            "GET", "/api/v2/notification-preferences", cookie=cookie)
        assert status == 403
        connection = store.conn()
        connection.execute(
            "UPDATE users SET role='superadmin' WHERE user_id=?",
            (registered["user_id"],))
        connection.commit()
        connection.close()

        status, sources, _ = request(
            "GET", "/api/v2/admin/sources", cookie=cookie)
        assert status == 200 and "items" in sources
        status, preferences, _ = request(
            "GET", "/api/v2/notification-preferences", cookie=cookie)
        assert status == 200 and "preferences" in preferences
        status, recommendations, _ = request(
            "GET", "/api/v2/recommendations?page=1&pageSize=20", cookie=cookie)
        assert status == 200 and "items" in recommendations

        status, logged_out, _ = request(
            "POST", "/api/logout", {}, cookie=cookie, csrf=csrf)
        assert status == 200 and logged_out.get("ok") is True
        status, logged_in, _ = request("POST", "/api/login", {
            "email": EMAIL, "password": PASSWORD, "device_id": "snapshot-test"})
        assert status == 200 and logged_in.get("ok") is True
        print(json.dumps({
            "result": "PASS",
            "visibleJobs": jobs["total"],
            "filteredJobs": filtered["total"],
            "companies": companies["total"],
            "hybridRead": jobs["hybridRead"],
            "ordinaryPermissionDenied": True,
            "superadminSources": True,
            "notificationPreferences": True,
            "recommendations": True,
            "loginAndSession": True,
        }, ensure_ascii=False, indent=2))
        return 0
    finally:
        stop_server(process)
        db.close_pool()


if __name__ == "__main__":
    raise SystemExit(main())
