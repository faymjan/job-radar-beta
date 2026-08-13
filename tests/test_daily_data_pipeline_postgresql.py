#!/usr/bin/env python3
"""PostgreSQL-only daily release validation on an explicitly guarded test DB."""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import sys
import tempfile
import uuid


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "app"))

from postgres_test_guard import load_target, verify_connection


TARGET = load_target(require_writes=True)
os.environ.update({
    "DATABASE_BACKEND": "postgresql", "DATABASE_URL": TARGET.url,
    "JOBRADAR_DATA_DIR": "/private/tmp/jobradar-daily-pipeline-postgres-test",
    "SESSION_SECRET": "daily-pg-test-session-secret",
    "SIGN_SECRET": "daily-pg-test-sign-secret",
    "CSRF_SECRET": "daily-pg-test-csrf-secret",
    "SYNC_SECRET": "daily-pg-test-sync-secret",
    "TEST_MODE": "1",
})

import daily_data_pipeline as pipeline
from db.migrations.runner import apply_migrations, migration_status
import store


def source(company, records):
    return {
        "source_id": "daily:pg:" + company.lower(),
        "company_id": store.company_key(company), "company": company,
        "health": "HEALTHY", "status": "COMPLETE_SUCCESS", "records": records,
    }


def job(token, identifier):
    return {
        "source_job_id": identifier, "job_id": f"daily-pg-job-{token}-{identifier}",
        "company": "Daily PG " + token, "position": "数据工程师 " + identifier,
        "location": "上海", "requirements": "SQL Python",
        "apply_url": f"https://example.test/{token}/{identifier}",
        "recruit_status": "OPEN", "batch": "校招", "jiebie_years": [2027],
    }


def cleanup(connection, token, release_ids, company_id, user_id):
    job_pattern = f"daily-pg-job-{token}-%"
    source_id = "daily:pg:" + ("Daily PG " + token).lower()
    connection.execute(
        "DELETE FROM job_subject_assignments WHERE canonical_job_id LIKE ?",
        (job_pattern,))
    connection.execute(
        "DELETE FROM source_job_absence_streaks WHERE source_id=?", (source_id,))
    for table, column in (
        ("data_release_review_items", "release_id"),
        ("data_release_apply_runs", "release_id"),
    ):
        for release_id in release_ids:
            connection.execute(f"DELETE FROM {table} WHERE {column}=?", (release_id,))
    cursor = connection.execute(
        "SELECT value FROM system_meta WHERE key='data_release_cursor'"
    ).fetchone()
    if cursor and cursor["value"] in release_ids:
        connection.execute("DELETE FROM system_meta WHERE key='data_release_cursor'")
    for release_id in reversed(release_ids):
        connection.execute(
            "DELETE FROM data_release_ledger WHERE release_id=?", (release_id,))
        connection.execute(
            "DELETE FROM company_organization_review_batches WHERE review_batch_id=?",
            ("daily_" + release_id,))
    connection.execute(
        "DELETE FROM user_job_matches WHERE user_id=?", (user_id,))
    connection.execute("DELETE FROM job_diff_log WHERE job_id LIKE ?", (job_pattern,))
    connection.execute("DELETE FROM source_record_revisions WHERE job_id LIKE ?",
                       (job_pattern,))
    connection.execute("DELETE FROM source_record_conflicts WHERE job_id LIKE ?",
                       (job_pattern,))
    connection.execute(
        "DELETE FROM job_enrichments WHERE job_id LIKE ?", (job_pattern,))
    connection.execute(
        "DELETE FROM source_record_current_identities WHERE source_id=?",
        (source_id,))
    connection.execute(
        "DELETE FROM job_source_occurrences WHERE source_id=?",
        (source_id,))
    connection.execute(
        "DELETE FROM job_source_records WHERE source_id=?",
        (source_id,))
    connection.execute("DELETE FROM jobs WHERE job_id LIKE ?", (job_pattern,))
    connection.execute(
        "DELETE FROM company_public_summaries WHERE company_key=?", (company_id,))
    connection.execute("DELETE FROM user_profiles WHERE user_id=?", (user_id,))
    connection.execute("DELETE FROM users WHERE user_id=?", (user_id,))
    connection.execute("DELETE FROM company_source_registry WHERE source_id=?", (source_id,))
    connection.execute("DELETE FROM employer_entities WHERE employer_id=?", (company_id,))
    connection.commit()


def main():
    token = uuid.uuid4().hex[:10]
    company = "Daily PG " + token
    company_id = store.company_key(company)
    user_id = "daily-pg-user-" + token
    release_ids = []
    release_store = tempfile.mkdtemp(prefix="jobradar-daily-pg-release-")
    connection = store.conn()
    verify_connection(connection, TARGET)
    applied = apply_migrations(connection)
    status = migration_status(connection)
    assert status[-1]["version"] == "0027" and status[-1]["state"] == "APPLIED"
    assert "0027" in applied or connection.execute(
        "SELECT COUNT(*) FROM schema_migrations WHERE version='0027'"
    ).fetchone()[0] == 1
    assert connection.execute(
        "SELECT COUNT(*) FROM data_release_ledger").fetchone()[0] == 0, (
        "guarded PostgreSQL target must start with an empty data release ledger")
    assert connection.execute(
        "SELECT COUNT(*) FROM system_meta WHERE key='data_release_cursor'"
    ).fetchone()[0] == 0, (
        "guarded PostgreSQL target must not have a data release cursor")
    try:
        connection.execute(
            """INSERT INTO employer_entities(
                 employer_id,canonical_name,public_tier,public_tier_rule_version,
                 created_at,updated_at)
               VALUES(?,?,'C',?,?,?)""",
            (company_id, company, store.company_public_quality.TIER_RULE_VERSION,
             store.now_iso(), store.now_iso()))
        connection.execute(
            """INSERT INTO company_source_registry(
                 source_id,company_id,company_name,company_domain,careers_url,
                 ats_type,tenant_key,discovery_source,created_at,updated_at)
               VALUES(?,?,?,?,?,'test',?,'daily-pg-test',?,?)""",
            ("daily:pg:" + company.lower(), company_id, company, "example.test",
             f"https://example.test/{token}", token, store.now_iso(),
             store.now_iso()))
        connection.execute(
            """INSERT INTO users(
                 user_id,email,display_name,role,membership_tier,account_status,
                 pwd_hash,pwd_salt,created_at)
               VALUES(?,?,?,'user','free','active','hash','salt',?)""",
            (user_id, f"{token}@daily-pg.test", "Daily PG", store.now_iso()))
        connection.execute(
            """INSERT INTO user_profiles(
                 user_id,profile_version,preference_version,grad_year,degree,
                 school_ug,major_ug,experiences,languages,intent_positions,
                 intent_industries,intent_cities,salary_floor,tech_tolerance,
                 accept_sales,accept_travel,accept_onsite,accept_shift,
                 excluded_positions,career_direction,self_intro,pref_weights,updated_at)
               VALUES(?,1,1,2027,'本科','测试大学','计算机','[]','{}','["数据"]',
                      '["科技"]','["上海"]',0,'mid',1,1,1,1,'[]','数据','','{}',?)""",
            (user_id, store.now_iso()))
        connection.commit()

        gate = pipeline.GateConfig(
            closure_absolute=5000, public_drop_absolute=5000,
            new_absolute=5000, updated_absolute=5000,
            failed_source_absolute=100)
        baseline_scan = pipeline.build_scan_snapshot([
            source(company, [])], "2026-08-13T00:00:00Z")
        pending_baseline = pipeline.create_release(
            baseline_scan, release_store,
            {"public_jobs": 48447, "public_companies": 29361},
            mode="MANUAL_APPROVAL", bootstrap=True, gate_config=gate)
        baseline = pipeline.approve_release(
            pending_baseline["release_dir"], release_store,
            approved_at="2026-08-13T01:00:00Z")
        release_ids.append(baseline["manifest"]["release_id"])
        baseline_result = pipeline.apply_release(baseline["release_dir"])
        assert baseline_result["affected_jobs"] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM company_organization_review_batches WHERE review_batch_id=?",
            ("daily_" + baseline["manifest"]["release_id"],)).fetchone()[0] == 0

        previous_scan = pipeline.build_scan_snapshot([
            source(company, [job(token, "one")])], "2026-08-14T00:00:00Z")
        previous = pipeline.create_release(
            previous_scan, release_store,
            {"public_jobs": 48447, "public_companies": 29361}, mode="AUTO",
            previous_release=baseline, gate_config=gate)
        release_ids.append(previous["manifest"]["release_id"])
        assert pipeline.apply_release(previous["release_dir"])["rows_inserted"] == 1
        assert connection.execute(
            """SELECT COUNT(*) FROM job_subject_assignments
                 WHERE canonical_job_id=? AND canonical_employer_id=?
                   AND assignment_status='CONFIRMED'""",
            (f"daily-pg-job-{token}-one", company_id)).fetchone()[0] == 1

        updated = job(token, "one")
        updated["requirements"] = "SQL Python Spark"
        scan = pipeline.build_scan_snapshot([
            source(company, [updated, job(token, "two")])],
            "2026-08-15T00:00:00Z")
        release = pipeline.create_release(
            scan, release_store,
            {"public_jobs": 48447, "public_companies": 29361}, mode="AUTO",
            previous_release=previous,
            gate_config=pipeline.GateConfig(
                closure_absolute=5000, public_drop_absolute=5000,
                new_absolute=5000, updated_absolute=5000,
                failed_source_absolute=100))
        release_ids.append(release["manifest"]["release_id"])
        dry_run = pipeline.apply_release(release["release_dir"], dry_run=True)
        assert dry_run["status"] == "DRY_RUN_OK"
        assert connection.execute(
            "SELECT COUNT(*) FROM jobs WHERE job_id LIKE ?",
            (f"daily-pg-job-{token}-%",)).fetchone()[0] == 1
        assert connection.execute(
            "SELECT requirements FROM jobs WHERE job_id=?",
            (f"daily-pg-job-{token}-one",)).fetchone()[0] == "SQL Python"
        assert connection.execute(
            "SELECT COUNT(*) FROM data_release_ledger WHERE release_id=?",
            (release["manifest"]["release_id"],)).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM data_release_apply_runs WHERE release_id=?",
            (release["manifest"]["release_id"],)).fetchone()[0] == 0
        try:
            pipeline.apply_release(release["release_dir"], fail_after_events=1)
            raise AssertionError("injected failure must roll back")
        except pipeline.PipelineError as exc:
            assert exc.code == "INJECTED_APPLY_FAILURE"
        assert connection.execute(
            "SELECT COUNT(*) FROM jobs WHERE job_id LIKE ?",
            (f"daily-pg-job-{token}-%",)).fetchone()[0] == 1
        assert connection.execute(
            "SELECT requirements FROM jobs WHERE job_id=?",
            (f"daily-pg-job-{token}-one",)).fetchone()[0] == "SQL Python"

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(
                lambda _: pipeline.apply_release(release["release_dir"]), range(2)))
        assert sorted(item["status"] for item in results) == [
            "APPLIED", "NOOP_ALREADY_APPLIED"]
        assert connection.execute(
            "SELECT COUNT(*) FROM data_release_ledger WHERE release_id=?",
            (release["manifest"]["release_id"],)).fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM user_job_matches WHERE user_id=?",
            (user_id,)).fetchone()[0] == 2
        public_count = int(connection.execute(
            store._opportunity_cte(hybrid=True) + """ SELECT COUNT(*)
              FROM opportunities WHERE canonical_employer_id=?""",
            (company_id,)).fetchone()[0] or 0)
        aggregate_count = int(connection.execute(
            store._employer_catalog_cte(hybrid=True) + """ SELECT
              COALESCE(jobs.public_job_count,0) FROM employer_entities e
              LEFT JOIN company_job_aggregates jobs ON jobs.employer_id=e.employer_id
              WHERE e.employer_id=?""", (company_id,)).fetchone()[0] or 0)
        assert public_count == aggregate_count == 2
        assert connection.execute(
            """SELECT COUNT(*) FROM job_source_records
                 WHERE source_id=? AND source_record_key IN (?,?)""",
            ("daily:pg:" + company.lower(), "source_job_id:one",
             "source_job_id:two")).fetchone()[0] == 2

        closed_one = job(token, "one")
        closed_one["requirements"] = "SQL Python Spark"
        closed_one["recruit_status"] = "CLOSED"
        closed_scan = pipeline.build_scan_snapshot([
            source(company, [closed_one, job(token, "two")])],
            "2026-08-16T00:00:00Z")
        closed_release = pipeline.create_release(
            closed_scan, release_store,
            {"public_jobs": 48447, "public_companies": 29361}, mode="AUTO",
            previous_release=release, gate_config=gate)
        release_ids.append(closed_release["manifest"]["release_id"])
        assert pipeline.apply_release(closed_release["release_dir"])["rows_closed"] == 1
        assert connection.execute(
            "SELECT eligible FROM user_job_matches WHERE user_id=? AND job_id=?",
            (user_id, f"daily-pg-job-{token}-one")).fetchone()[0] is False
        assert connection.execute(
            "SELECT active FROM job_source_occurrences WHERE source_id=? AND source_job_key=?",
            ("daily:pg:" + company.lower(), "source_job_id:one")).fetchone()[0] is False

        reopened_one = job(token, "one")
        reopened_one["requirements"] = "SQL Python Spark"
        reopened_scan = pipeline.build_scan_snapshot([
            source(company, [reopened_one, job(token, "two")])],
            "2026-08-17T00:00:00Z")
        reopened_release = pipeline.create_release(
            reopened_scan, release_store,
            {"public_jobs": 48447, "public_companies": 29361}, mode="AUTO",
            previous_release=closed_release, gate_config=gate)
        release_ids.append(reopened_release["manifest"]["release_id"])
        assert pipeline.apply_release(
            reopened_release["release_dir"])["rows_reopened"] == 1
        assert connection.execute(
            "SELECT eligible FROM user_job_matches WHERE user_id=? AND job_id=?",
            (user_id, f"daily-pg-job-{token}-one")).fetchone()[0] is True
        assert pipeline.applied_release_cursor() == (
            reopened_release["manifest"]["release_id"])
        assert connection.execute(
            "SELECT COUNT(*) FROM data_release_ledger").fetchone()[0] == 5
        assert pipeline.apply_release(release["release_dir"])["status"] == (
            "NOOP_ALREADY_APPLIED")
        print("daily data pipeline PostgreSQL: PASS migration=0027 "
              "dry_run=PASS advisory_lock=PASS rollback=PASS "
              "idempotency=PASS subject_assignment=PASS hybrid_count=2 "
              "close_reopen=PASS matches=2")
        return 0
    finally:
        cleanup(connection, token, release_ids, company_id, user_id)
        connection.close()
        shutil.rmtree(release_store, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
