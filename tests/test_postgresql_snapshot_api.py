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


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
PORT = int(os.environ.get("TEST_PORT", "38213"))


def _int_env(name, default):
    return int(str(os.environ.get(name, "") or default).strip())


# Golden-dataset baseline.  Defaults match the production golden snapshot
# (canonical companies=9,771 / Hybrid jobs=16,656).  A different test clone
# may override these via environment variables WITHOUT weakening any of the
# semantic checks below (public scope, leak, pagination, permissions).
BASELINE = {
    "canonical_companies": _int_env("EXPECTED_CANONICAL_COMPANIES", 9771),
    "identity_ready": _int_env("EXPECTED_IDENTITY_READY", 9621),
    "invalid_placeholder": _int_env("EXPECTED_INVALID_PLACEHOLDER", 138),
    "identity_conflict": _int_env("EXPECTED_IDENTITY_CONFLICT", 12),
    "hybrid_jobs": _int_env("EXPECTED_HYBRID_JOBS", 16656),
    "legacy_visible_rows": _int_env("EXPECTED_LEGACY_VISIBLE_ROWS", 16901),
    "duplicate_reduction": _int_env("EXPECTED_DUPLICATE_REDUCTION", 245),
    "beta_public_companies": _int_env("EXPECTED_BETA_PUBLIC_COMPANIES", 3084),
}
BASE = f"http://127.0.0.1:{PORT}"
TOKEN = uuid.uuid4().hex[:12]
EMAIL = f"pg-snapshot-{TOKEN}@example.test"
PASSWORD = "Postgres-Snapshot-2026!"
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from postgres_test_guard import (
    PostgreSQLTestGuardError, load_target, verify_connection)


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
    try:
        target = load_target(require_writes=True)
    except PostgreSQLTestGuardError as exc:
        raise SystemExit(f"postgresql snapshot API test: FAIL ({exc})") from exc
    environment = dict(os.environ)
    environment.update({
        "DATABASE_BACKEND": "postgresql",
        "DATABASE_URL": target.url,
        "SESSION_SECRET": "pg-snapshot-session-secret-2026",
        "SIGN_SECRET": "pg-snapshot-sign-secret-2026",
        "CSRF_SECRET": "pg-snapshot-csrf-secret-2026",
        "SYNC_SECRET": "pg-snapshot-sync-secret-2026",
        "JOBRADAR_DATA_DIR": f"/private/tmp/jobradar-pg-snapshot-api-{TOKEN}",
        "JOBRADAR_PORT": str(PORT),
        "JOBRADAR_BIND": "127.0.0.1",
        "SECURE_COOKIE": "0",
        "REGISTRATION_MODE": "invite",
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
    import beta_readiness_backfill
    import company_public_quality
    import store

    identity_connection = store.conn()
    try:
        verify_connection(identity_connection, target)
    finally:
        identity_connection.close()
    store.init_db()
    quality_connection = store.conn()
    quality_result = company_public_quality.backfill(
        quality_connection, execute=True, now=store.now_iso(),
        bump_generation=store.bump_catalog_data_generation)
    quality_rerun = company_public_quality.backfill(
        quality_connection, execute=False, now=store.now_iso())
    assert quality_result["canonicalTotal"] == BASELINE["canonical_companies"]
    assert quality_result["statusCounts"] == {
        "IDENTITY_CONFLICT": BASELINE["identity_conflict"],
        "INVALID_PLACEHOLDER": BASELINE["invalid_placeholder"],
        "LOCATION_PENDING": BASELINE["identity_ready"],
    }
    assert quality_rerun["changedTotal"] == 0
    beta_result = beta_readiness_backfill.backfill(
        quality_connection, execute=True, now=store.now_iso())
    beta_rerun = beta_readiness_backfill.backfill(
        quality_connection, execute=False, now=store.now_iso())
    assert beta_result["canonicalTotal"] == 9771
    assert beta_rerun["locationChanged"] == 0
    legacy_targets = store.public_opportunity_target_ids(hybrid=False)
    hybrid_targets = store.public_opportunity_target_ids(hybrid=True)
    assert len(legacy_targets) - len(hybrid_targets) == 245
    hidden_duplicate_job = sorted(legacy_targets - hybrid_targets)[0]
    invalid_company_key = quality_connection.execute(
        """SELECT employer_id FROM employer_entities
            WHERE public_quality_status='INVALID_PLACEHOLDER'
            ORDER BY employer_id LIMIT 1"""
    ).fetchone()[0]
    quality_connection.close()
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
            "GET", "/api/v2/jobs?page=1&pageSize=20"
            "&includeCatalogStats=0&includeVisibilityLedger=0", cookie=cookie)
        assert status == 200 and jobs["total"] == BASELINE["hybrid_jobs"]
        assert len(jobs["items"]) == 20
        assert "catalogStats" not in jobs and "visibilityLedger" not in jobs
        assert jobs["hybridRead"].get("total") == BASELINE["hybrid_jobs"]
        assert all(
            all(field in item for field in (
                "needs_information", "qualification_status",
                "qualification_unknown", "status_unknown",
                "user_display_status", "graduation_status",
                "eligibility_result", "recruitment_cohort_labels"))
            for item in jobs["items"])
        assert jobs["publicContractVersion"] == "beta-public-v1"
        status, aggregates, _ = request(
            "GET", "/api/v2/job-catalog-stats", cookie=cookie)
        assert status == 200
        assert aggregates["catalogStats"]["visibleRows"] == BASELINE["hybrid_jobs"]
        assert aggregates["catalogStats"]["legacyVisibleRows"] == BASELINE["legacy_visible_rows"]
        assert aggregates["catalogStats"]["confirmedDuplicateReduction"] == BASELINE["duplicate_reduction"]
        assert aggregates["visibilityLedger"]["gap"] == 0
        status, jobs_page_2, _ = request(
            "GET", "/api/v2/jobs?page=2&pageSize=20&includeCatalogStats=0&includeVisibilityLedger=0",
            cookie=cookie)
        assert status == 200 and jobs_page_2["total"] == jobs["total"]
        assert {item["job_id"] for item in jobs["items"]}.isdisjoint(
            {item["job_id"] for item in jobs_page_2["items"]})
        assert "catalogStats" not in jobs_page_2 and "visibilityLedger" not in jobs_page_2
        status, jobs_after_1000, _ = request(
            "GET", "/api/v2/jobs?page=30&pageSize=40", cookie=cookie)
        assert status == 200 and jobs_after_1000["total"] == BASELINE["hybrid_jobs"]
        assert len(jobs_after_1000["items"]) == 40
        first_job = jobs["items"][0]["job_id"]
        status, detail, _ = request(
            "GET", "/api/v2/jobs/" + urllib.parse.quote(first_job), cookie=cookie)
        assert status == 200 and detail["job"]["job_id"] == first_job
        status, hidden_duplicate_detail, _ = request(
            "GET", "/api/v2/jobs/" + urllib.parse.quote(hidden_duplicate_job), cookie=cookie)
        assert status == 404 and hidden_duplicate_detail["error"]["code"] == "job_not_found"
        status, hidden_duplicate_application, _ = request(
            "POST", "/api/v2/applications",
            {"jobId": hidden_duplicate_job, "status": "intended"},
            cookie=cookie, csrf=csrf)
        assert status == 404 and hidden_duplicate_application["error"]["code"] == "job_not_found"

        status, filtered, _ = request(
            "GET", "/api/v2/jobs?page=1&pageSize=20&keyword="
            + urllib.parse.quote("工程师"), cookie=cookie)
        assert status == 200 and filtered["total"] > 0
        status, companies, _ = request(
            "GET", "/api/v2/companies?page=1&pageSize=20&includeSummary=0", cookie=cookie)
        # Beta public scope (95c1ac5): a company is public when it has a
        # verified company location OR (active jobs AND recruitment regions).
        assert status == 200 and companies["total"] == BASELINE["beta_public_companies"]
        assert companies["items"]
        assert "summary" not in companies
        assert companies["companyPublicQuality"]["ruleVersion"] == "company-public-v2"
        assert companies["companyPublicQuality"]["scope"] == "public"
        assert all(all(field in item for field in (
            "company_location", "location_type", "recruitment_regions", "job_locations"))
            for item in companies["items"])
        assert all(item["job_locations"] == item["recruitment_regions"]
                   for item in companies["items"])
        assert all(item["company_location"] == "" and item["location_type"] == ""
                   for item in companies["items"])
        assert all("public_quality_status" not in item
                   and "public_quality_reasons" not in item
                   for item in companies["items"])
        status, cold_companies, _ = request(
            "GET", "/api/v2/companies?page=1&pageSize=20", cookie=cookie)
        assert status == 200 and cold_companies.get("summary") is None
        assert cold_companies["aggregateFreshness"]["summary"]["available"] is False
        status, hidden_company, _ = request(
            "GET", "/api/v2/companies/" + urllib.parse.quote(invalid_company_key),
            cookie=cookie)
        assert status == 404 and hidden_company["error"]["code"] == "company_not_found"
        status, company_summary_response, _ = request(
            "GET", "/api/v2/company-catalog-stats", cookie=cookie)
        assert status == 200
        summary = company_summary_response["summary"]
        assert summary["canonical_total"] == BASELINE["canonical_companies"]
        assert summary["identity_ready_total"] == BASELINE["identity_ready"]
        assert summary["beta_public_total"] == BASELINE["beta_public_companies"]
        assert summary["total_employers"] == BASELINE["beta_public_companies"]
        # The one Beta scope must reconcile exactly: every public company is
        # either location-ready or recruitment-region-ready, never both routes
        # double counted, and pending companies stay in the ledger (no delete).
        assert summary["beta_public_total"] == (
            summary["company_location_ready_total"]
            + summary["recruitment_region_ready_total"])
        assert summary["location_pending_total"] == (
            summary["identity_ready_total"]
            - summary["company_location_ready_total"])
        assert summary["zero_job_location_ready_total"] <= summary[
            "company_location_ready_total"]
        assert summary["public_quality_enforced"] is False
        status, warm_companies, _ = request(
            "GET", "/api/v2/companies?page=1&pageSize=20", cookie=cookie)
        assert status == 200 and warm_companies["summary"]["total_employers"] == (
            BASELINE["beta_public_companies"])
        assert warm_companies["aggregateFreshness"]["summary"]["cached"] is True
        assert warm_companies["aggregateFreshness"]["summary"]["stale"] is False
        status, companies_page_2, _ = request(
            "GET", "/api/v2/companies?page=2&pageSize=20&includeSummary=0",
            cookie=cookie)
        assert status == 200 and companies_page_2["total"] == companies["total"]
        assert {item["company_key"] for item in companies["items"]}.isdisjoint(
            {item["company_key"] for item in companies_page_2["items"]})
        assert "summary" not in companies_page_2
        status, companies_legacy_size, _ = request(
            "GET", "/api/v2/companies?page=2&page_size=7&includeSummary=0",
            cookie=cookie)
        assert status == 200 and companies_legacy_size["pageSize"] == 7
        assert len(companies_legacy_size["items"]) == 7
        deep_page = (BASELINE["beta_public_companies"] - 40) // 40 + 1
        status, companies_after_3000, _ = request(
            "GET", f"/api/v2/companies?page={deep_page}&pageSize=40", cookie=cookie)
        assert status == 200 and companies_after_3000["total"] == (
            BASELINE["beta_public_companies"])
        assert companies_after_3000["items"]
        # Zero-job companies without a verified company location must NOT be
        # public: within the Beta scope the inactive slice equals exactly the
        # zero-job-but-location-ready cohort.
        status, inactive_companies, _ = request(
            "GET", "/api/v2/companies?page=1&pageSize=20&status=inactive",
            cookie=cookie)
        assert status == 200
        assert inactive_companies["total"] == summary["zero_job_location_ready_total"]
        if inactive_companies["items"]:
            inactive_key = inactive_companies["items"][0]["company_key"]
            status, inactive_company, _ = request(
                "GET", "/api/v2/companies/" + urllib.parse.quote(inactive_key),
                cookie=cookie)
            assert status == 200 and inactive_company["total"] == 0
        status, active_companies, _ = request(
            "GET", "/api/v2/companies?page=1&pageSize=20&status=active",
            cookie=cookie)
        assert status == 200 and active_companies["total"] == summary["with_active_jobs"]
        active_key = active_companies["items"][0]["company_key"]
        status, active_company, _ = request(
            "GET", "/api/v2/companies/" + urllib.parse.quote(active_key),
            cookie=cookie)
        assert status == 200 and active_company["items"]
        assert active_company["company"]["company_location"] == ""
        assert active_company["company"]["location_type"] == ""
        assert active_company["company"]["job_locations"] == active_company["company"]["recruitment_regions"]
        ordinary_active_company = active_company["company"]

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
        status, superadmin_companies, _ = request(
            "GET", "/api/v2/companies?page=1&pageSize=20&includeSummary=0",
            cookie=cookie)
        assert status == 200 and superadmin_companies["total"] == (
            BASELINE["beta_public_companies"])
        assert superadmin_companies["companyPublicQuality"]["scope"] == "public"
        assert all("public_quality_status" not in item
                   and "public_quality_reasons" not in item
                   for item in superadmin_companies["items"])
        status, hidden_for_superadmin, _ = request(
            "GET", "/api/v2/companies/" + urllib.parse.quote(invalid_company_key),
            cookie=cookie)
        assert status == 404 and hidden_for_superadmin["error"]["code"] == "company_not_found"
        status, hidden_duplicate_superadmin, _ = request(
            "GET", "/api/v2/jobs/" + urllib.parse.quote(hidden_duplicate_job), cookie=cookie)
        assert status == 404 and hidden_duplicate_superadmin["error"]["code"] == "job_not_found"
        status, hidden_duplicate_superadmin_application, _ = request(
            "POST", "/api/v2/applications",
            {"jobId": hidden_duplicate_job, "status": "intended"},
            cookie=cookie, csrf=csrf)
        assert status == 404 and hidden_duplicate_superadmin_application["error"]["code"] == "job_not_found"
        status, superadmin_active_company, _ = request(
            "GET", "/api/v2/companies/" + urllib.parse.quote(active_key),
            cookie=cookie)
        assert status == 200
        assert superadmin_active_company["company"] == ordinary_active_company
        status, quality_ledger, _ = request(
            "GET", "/api/v2/admin/company-public-quality?status=INVALID_PLACEHOLDER",
            cookie=cookie)
        assert status == 200 and quality_ledger["total"] == BASELINE["invalid_placeholder"]
        assert quality_ledger["summary"]["canonical_total"] == BASELINE["canonical_companies"]
        assert quality_ledger["summary"]["public_total"] == BASELINE["beta_public_companies"]
        assert quality_ledger["summary"]["beta_public_total"] == BASELINE["beta_public_companies"]
        assert quality_ledger["summary"]["location_pending_total"] == (
            BASELINE["canonical_companies"] - BASELINE["invalid_placeholder"]
            - BASELINE["identity_conflict"])
        assert quality_ledger["summary"]["public_display_ready_total"] == (
            BASELINE["beta_public_companies"])
        assert quality_ledger["summary"]["strict_governance_ready_total"] == 0
        assert quality_ledger["summary"]["public_ready_total"] == 0
        assert any(item["public_quality_reasons"] for item in quality_ledger["items"])
        assert all("source_names" in item and "original_name" in item
                   for item in quality_ledger["items"])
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
            "canonicalCompanies": BASELINE["canonical_companies"],
            "betaPublicCompanies": companies["total"],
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
