#!/usr/bin/env python3
"""HTTP authorization boundary for raw Pending enterprise evidence."""

import json
import os
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
os.environ.update({
    "DATABASE_BACKEND": "sqlite",
    "DATABASE_URL": "",
    "SESSION_SECRET": "pending-http-session-secret",
    "SIGN_SECRET": "pending-http-sign-secret",
    "CSRF_SECRET": "pending-http-csrf-secret",
    "SYNC_SECRET": "pending-http-sync-secret",
    "SECURE_COOKIE": "0",
    "JOBRADAR_ENVIRONMENT": "development",
})
sys.path.insert(0, str(APP))

import server  # noqa: E402


USERS = {
    "user-id": {
        "user_id": "user-id", "email": "ordinary@example.test",
        "display_name": "ordinary", "role": "user", "account_status": "active",
    },
    "other-admin-id": {
        "user_id": "other-admin-id", "email": "other@example.test",
        "display_name": "other", "role": "superadmin", "account_status": "active",
    },
    "faymeg-id": {
        "user_id": "faymeg-id", "email": "FAYMEG@qq.com",
        "display_name": "faymeg", "role": "superadmin", "account_status": "active",
    },
}
SESSIONS = {
    "ordinary-session": {"user_id": "user-id", "csrf_token": "ordinary-csrf"},
    "other-admin-session": {"user_id": "other-admin-id", "csrf_token": "other-csrf"},
    "faymeg-session": {"user_id": "faymeg-id", "csrf_token": "faymeg-csrf"},
}
RAW_ENTITY = {
    "employer_id": "co_0123456789abcdef01",
    "canonical_name": "raw-pending-subject",
    "enterprise_nature_status": "PENDING_REVIEW",
    "public_job_count": 1,
    "evidence_count": 1,
    "pending_reason": "MANUAL_IDENTIFICATION_REQUIRED",
}
POLLUTED_COMPANY_REFERENCE = "company-public-" + ("a" * 32)


def request(base, path, session):
    item = urllib.request.Request(base + path, headers={"Cookie": "sid=" + session})
    try:
        response = urllib.request.urlopen(item, timeout=5)
        return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode("utf-8"))


def main():
    original = {
        "get_session": server.store.get_session,
        "get_user_by_id": server.store.get_user_by_id,
        "is_vip_user": server.store.is_vip_user,
        "list_pending": server.store.list_enterprise_nature_pending_governance,
        "get_pending": server.store.get_enterprise_nature_pending_governance,
        "audit": server.store.audit,
        "resolve_public_reference": server._resolve_public_reference,
        "get_company_catalog": server.store.get_company_catalog,
        "get_application_statuses_for_jobs": server.store.get_application_statuses_for_jobs,
        "enable_hybrid_job_read": server.config.ENABLE_HYBRID_JOB_READ,
    }
    httpd = None
    thread = None
    try:
        server.store.get_session = lambda token: SESSIONS.get(token)
        server.store.get_user_by_id = lambda user_id: USERS.get(user_id)
        server.store.is_vip_user = lambda actor: False
        server.store.list_enterprise_nature_pending_governance = lambda: {
            "items": [RAW_ENTITY], "total": 1,
        }
        server.store.get_enterprise_nature_pending_governance = (
            lambda employer_id, page=1, page_size=50: {
                "entity": RAW_ENTITY,
                "jobs": [{"job_id": "internal-job", "position": "raw-job"}],
                "evidence": [{"field_value": "raw-evidence"}],
                "assignments": [], "aliases": [],
                "page": page, "pageSize": page_size, "totalJobs": 1, "totalPages": 1,
            } if employer_id == RAW_ENTITY["employer_id"] else None
        )
        server.store.audit = lambda *args, **kwargs: None
        detail_calls = []
        server._resolve_public_reference = (
            lambda kind, value, hybrid=True: (
                RAW_ENTITY["employer_id"]
                if kind == "company" and value == POLLUTED_COMPANY_REFERENCE
                else None
            )
        )

        def fake_company_catalog(uid, key, page=1, page_size=40, hybrid=False,
                                 include_non_public=False):
            detail_calls.append({
                "uid": uid, "key": key,
                "include_non_public": bool(include_non_public),
            })
            if key != RAW_ENTITY["employer_id"] or not include_non_public:
                return None
            company = {
                "company_key": RAW_ENTITY["employer_id"],
                "canonical_employer_id": RAW_ENTITY["employer_id"],
                "company": RAW_ENTITY["canonical_name"],
                "canonical_employer_name": RAW_ENTITY["canonical_name"],
                "company_name_status": "NAME_PENDING",
                "enterprise_nature_status": "PENDING_REVIEW",
                "public_job_count": 1,
            }
            return {
                "company": company,
                "items": [{
                    "job_id": "internal-job",
                    "canonical_employer_id": RAW_ENTITY["employer_id"],
                    "canonical_employer_name": RAW_ENTITY["canonical_name"],
                    "enterprise_nature_status": "PENDING_REVIEW",
                    "position": "raw-job",
                }],
                "recruitingOrganizations": [],
            }

        server.store.get_company_catalog = fake_company_catalog
        server.store.get_application_statuses_for_jobs = lambda uid, job_ids: {}
        # The route under test is the legacy catalog boundary.  Keep the
        # optional hybrid overlay out of this isolated HTTP harness so it does
        # not open an unrelated SQLite database.
        server.config.ENABLE_HYBRID_JOB_READ = False

        httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        base = "http://127.0.0.1:" + str(httpd.server_address[1])

        for token in ("ordinary-session", "other-admin-session"):
            status, payload = request(
                base, "/api/v2/admin/enterprise-nature-pending", token)
            assert status == 403, (token, status, payload)
            serialized = json.dumps(payload, ensure_ascii=False)
            assert "raw-pending-subject" not in serialized
            assert RAW_ENTITY["employer_id"] not in serialized

            status, payload = request(
                base,
                "/api/v2/admin/enterprise-nature-pending/" + RAW_ENTITY["employer_id"],
                token,
            )
            assert status == 403, (token, status, payload)
            serialized = json.dumps(payload, ensure_ascii=False)
            assert "raw-evidence" not in serialized
            assert "internal-job" not in serialized

            for path in (
                "/api/source-monitor",
                "/api/sources",
                "/api/v2/admin/source-monitor",
                "/api/v2/admin/sources",
                "/api/v2/admin/company-source-assets",
                "/api/v2/admin/catalog-consistency",
                "/api/v2/admin/data-fusion",
                "/api/v2/admin/data-tasks",
                "/api/v2/admin/source-discovery",
                "/api/v2/admin/openings",
                "/api/v2/admin/hybrid-read",
                "/api/v2/admin/company-public-quality",
            ):
                status, payload = request(base, path, token)
                assert status == 403, (token, path, status, payload)
                serialized = json.dumps(payload, ensure_ascii=False)
                assert "raw-pending-subject" not in serialized
                assert RAW_ENTITY["employer_id"] not in serialized

        status, payload = request(
            base, "/api/v2/admin/enterprise-nature-pending", "faymeg-session")
        assert status == 200, (status, payload)
        assert payload["items"][0]["canonical_name"] == "raw-pending-subject"
        assert payload["items"][0]["employer_id"] == RAW_ENTITY["employer_id"]

        status, payload = request(
            base,
            "/api/v2/admin/enterprise-nature-pending/" + RAW_ENTITY["employer_id"],
            "faymeg-session",
        )
        assert status == 200, (status, payload)
        assert payload["jobs"][0]["job_id"] == "internal-job"
        assert payload["evidence"][0]["field_value"] == "raw-evidence"

        # A public job may mint a deterministic reference for a polluted
        # employer while it remains in the job pool.  That reference must not
        # be upgraded into an ordinary company detail by a query parameter.
        detail_path = (
            "/api/v2/companies/" + POLLUTED_COMPANY_REFERENCE
            + "?companyNameStatus=NAME_PENDING"
        )
        for token in ("ordinary-session", "other-admin-session"):
            status, payload = request(base, detail_path, token)
            assert status == 404, (token, status, payload)
            serialized = json.dumps(payload, ensure_ascii=False)
            assert RAW_ENTITY["canonical_name"] not in serialized
            assert RAW_ENTITY["employer_id"] not in serialized
        status, payload = request(base, detail_path, "faymeg-session")
        assert status == 200, (status, payload)
        # Even the controlled company route uses the public serializer; raw
        # governance values are available only from the explicit admin API.
        serialized = json.dumps(payload, ensure_ascii=False)
        assert RAW_ENTITY["canonical_name"] not in serialized
        assert RAW_ENTITY["employer_id"] not in serialized
        assert [call["include_non_public"] for call in detail_calls] == [
            False, False, True
        ], detail_calls

        expected_features = {
            "ordinary-session": False,
            "other-admin-session": False,
            "faymeg-session": True,
        }
        for token, expected in expected_features.items():
            status, payload = request(base, "/api/v2/session", token)
            assert status == 200, (token, status, payload)
            assert payload["features"]["companyGovernance"] is expected
            assert payload["features"]["sourceManagement"] is expected

        print("pending governance HTTP authorization: PASS")
        return 0
    finally:
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        if thread is not None:
            thread.join(timeout=5)
        for name, value in original.items():
            if name == "list_pending":
                server.store.list_enterprise_nature_pending_governance = value
            elif name == "get_pending":
                server.store.get_enterprise_nature_pending_governance = value
            elif name == "enable_hybrid_job_read":
                server.config.ENABLE_HYBRID_JOB_READ = value
            elif name == "resolve_public_reference":
                server._resolve_public_reference = value
            else:
                setattr(server.store, name, value)


if __name__ == "__main__":
    raise SystemExit(main())
