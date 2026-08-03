#!/usr/bin/env python3
"""Foreign-enterprise content is gated by backend evidence and actor access."""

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
TMP = tempfile.mkdtemp(prefix="jobradar_foreign_vip_test_")
PORT = 38139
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
    "JOBRADAR_RECONCILE_MODE": "0",
    "ENABLE_HYBRID_JOB_READ": "0",
})
sys.path.insert(0, APP)

import auth
import enterprise_access
import store


def request(method, path, body=None, cookie=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if cookie:
        req.add_header("Cookie", cookie)
    try:
        response = urllib.request.urlopen(req, timeout=15)
        return response.status, json.loads(response.read().decode() or "{}"), response.headers
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode() or "{}"), error.headers


def login(email, password):
    status, payload, headers = request(
        "POST", "/api/login", {"email": email, "password": password})
    assert status == 200, payload
    return headers.get("Set-Cookie", "").split(";", 1)[0]


def job(job_id, company, nature="UNKNOWN", confidence=0.0, **extra):
    payload = {
        "job_id": job_id,
        "company": company,
        "position": "产品分析师",
        "location": "上海",
        "industry": "科技",
        "batch": "2027 campus",
        "jiebie_years": [2027],
        "requirements": "完整职责：负责产品研究。完整要求：熟悉 SQL 和英语。",
        "apply_url": f"https://careers.example.test/{job_id}",
        "apply_instruction": "使用官方招聘站投递",
        "notice_url": f"https://careers.example.test/{job_id}/notice",
        "deadline_raw": "招满即止",
        "sources": ["vip-contract-test"],
        "enterprise_nature": nature,
        "enterprise_nature_evidence_type": "SOURCE_EXPLICIT" if nature == "FOREIGN_ENTERPRISE" else "",
        "enterprise_nature_evidence_detail": "source column: foreign enterprise" if nature == "FOREIGN_ENTERPRISE" else "",
        "enterprise_nature_evidence_captured_at": "2026-07-29T10:00:00+08:00" if nature == "FOREIGN_ENTERPRISE" else "",
        "enterprise_nature_evidence_confidence": confidence,
        "enterprise_nature_rule_version": enterprise_access.RULE_VERSION,
    }
    payload.update(extra)
    return payload


def find(payload, job_id):
    return next(item for item in payload["items"] if item["job_id"] == job_id)


def main():
    process = None
    try:
        unknown_fields = enterprise_access.normalize_storage_fields({})
        assert unknown_fields["enterprise_nature"] == "UNKNOWN"
        assert unknown_fields["enterprise_nature_evidence_type"] is None
        invalid_fields = enterprise_access.normalize_storage_fields({
            "enterprise_nature_evidence_type": "untrusted_guess",
        })
        assert invalid_fields["enterprise_nature_evidence_type"] is None

        store.init_db()
        password = "ForeignAccess!2026"
        password_hash, salt = auth.hash_password(password)
        store.create_user("free@foreign-access.test", "Free", password_hash, salt,
                          membership_tier="free")
        store.create_user("vip@foreign-access.test", "VIP", password_hash, salt,
                          membership_tier="vip")
        store.create_user("admin@foreign-access.test", "Admin", password_hash, salt,
                          role="admin", membership_tier="free")

        confirmed_payload = job(
            "foreign-confirmed", "Evidence Foreign Co",
            nature="FOREIGN_ENTERPRISE", confidence=0.95)
        store.upsert_job(confirmed_payload)
        store.upsert_job(job(
            "foreign-unproven", "Unproven Foreign Co",
            nature="FOREIGN_ENTERPRISE", confidence=0.4))
        store.upsert_job(job(
            "keyword-unknown", "International Overseas Global GmbH",
            nature="UNKNOWN"))
        store.upsert_job(job(
            "private-confirmed", "Domestic Private Co",
            nature="PRIVATE_ENTERPRISE"))

        stored = store.get_job("foreign-confirmed")
        assert stored["enterprise_nature"] == "FOREIGN_ENTERPRISE"
        assert stored["enterprise_nature_evidence_type"] == "SOURCE_EXPLICIT"
        assert float(stored["enterprise_nature_evidence_confidence"]) == 0.95
        assert enterprise_access.is_restricted(stored)
        sparse_payload = dict(confirmed_payload)
        for field in tuple(sparse_payload):
            if field.startswith("enterprise_nature"):
                sparse_payload.pop(field)
        assert store.upsert_job(sparse_payload) == "unchanged"
        sparse_stored = store.get_job("foreign-confirmed")
        assert sparse_stored["enterprise_nature"] == "FOREIGN_ENTERPRISE"
        assert sparse_stored["enterprise_nature_evidence_detail"] == (
            "source column: foreign enterprise")
        assert not enterprise_access.is_restricted(store.get_job("foreign-unproven"))
        assert not enterprise_access.is_restricted(store.get_job("keyword-unknown"))

        env = dict(os.environ)
        env["PYTHONPATH"] = APP
        process = subprocess.Popen(
            [sys.executable, "job_radar.py", "serve"], cwd=APP, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for _ in range(50):
            try:
                if urllib.request.urlopen(BASE + "/api/health", timeout=1).status == 200:
                    break
            except Exception:
                time.sleep(0.2)
        else:
            output = process.stdout.read().decode("utf-8", "replace") if process.stdout else ""
            raise RuntimeError("server did not start: " + output[-2000:])

        cookies = {
            role: login(f"{role}@foreign-access.test", password)
            for role in ("free", "vip", "admin")
        }
        pages = {}
        for role, cookie in cookies.items():
            status, payload, _ = request(
                "GET", "/api/v2/jobs?pageSize=20&includeCatalogStats=0"
                "&includeVisibilityLedger=0", cookie=cookie)
            assert status == 200, payload
            pages[role] = payload

        assert {pages[role]["total"] for role in pages} == {4}, {
            role: (pages[role]["total"], [item["job_id"] for item in pages[role]["items"]])
            for role in pages
        }
        assert {item["job_id"] for item in pages["free"]["items"]} == {
            item["job_id"] for item in pages["vip"]["items"]
        }

        free_foreign = find(pages["free"], "foreign-confirmed")
        assert free_foreign["position"] == "产品分析师"
        assert free_foreign["company"] == "Evidence Foreign Co"
        assert free_foreign["location"] == "上海"
        assert free_foreign["last_change_at"]
        assert free_foreign["basic_summary"]
        assert free_foreign.get("requirements") is None
        assert free_foreign.get("apply_url") is None
        assert enterprise_access.redact_job({
            **free_foreign,
            "apply_urls": ["https://protected.example.test/one"],
            "enterprise_nature": "FOREIGN_ENTERPRISE",
            "enterprise_nature_evidence_type": "SOURCE_EXPLICIT",
            "enterprise_nature_evidence_detail": "source column: foreign enterprise",
            "enterprise_nature_evidence_captured_at": "2026-07-29T10:00:00+08:00",
            "enterprise_nature_evidence_confidence": 0.95,
            "enterprise_nature_rule_version": enterprise_access.RULE_VERSION,
        }, entitled=False)["apply_urls"] is None
        assert free_foreign.get("apply_instruction") is None
        assert free_foreign["content_access"] == {
            "policyVersion": enterprise_access.POLICY_VERSION,
            "fullContent": False,
            "reason": "foreign_enterprise_vip_required",
        }
        assert "enterprise_nature_evidence_detail" not in free_foreign

        for role in ("vip", "admin"):
            entitled = find(pages[role], "foreign-confirmed")
            assert entitled["content_access"]["fullContent"] is True
            assert "requirements" not in entitled
            assert "apply_url" not in entitled
        assert "enterprise_nature_evidence_detail" not in find(
            pages["admin"], "foreign-confirmed")

        unproven = find(pages["free"], "foreign-unproven")
        keyword_unknown = find(pages["free"], "keyword-unknown")
        assert unproven["enterprise_nature"] == "UNKNOWN"
        assert unproven["content_access"]["fullContent"] is True
        assert keyword_unknown["enterprise_nature"] == "UNKNOWN"
        assert "apply_url" not in keyword_unknown

        status, detail, _ = request(
            "GET", "/api/v2/jobs/foreign-confirmed", cookie=cookies["free"])
        assert status == 200
        assert detail["job"]["requirements"] is None
        assert detail["job"]["apply_url"] is None
        assert detail["match"] is None
        assert detail["verifiedOpenings"] == []

        status, detail, _ = request(
            "GET", "/api/v2/jobs/foreign-confirmed", cookie=cookies["vip"])
        assert status == 200
        assert detail["job"]["requirements"].startswith("完整职责")
        assert detail["job"]["apply_url"].startswith("https://")

        print("foreign enterprise VIP access tests: PASS")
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
