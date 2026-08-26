#!/usr/bin/env python3
"""PostgreSQL-only daily release validation on an explicitly guarded test DB."""

from concurrent.futures import ThreadPoolExecutor
import json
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
import baseline_quarantine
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
        "company": "Daily PG " + token, "position": "数据工程师",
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
    assert status[-1]["version"] == "0030" and status[-1]["state"] == "APPLIED"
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
        external_baseline_id = "bl_" + uuid.uuid4().hex
        external_baseline = {
            "manifest": {
                "release_id": external_baseline_id,
                "scan_finished_at": "2026-08-12T00:00:00Z",
                "quality_gate": {"metrics": {
                    "public_jobs": 48447, "public_companies": 29361,
                    "projected_public_jobs": 48447,
                    "projected_public_companies": 29361,
                }},
            },
            "snapshot": {
                "format_version": pipeline.FORMAT_VERSION,
                "snapshot_id": "production-baseline-" + token,
                "records": [],
            },
        }
        baseline_scan = pipeline.build_scan_snapshot([
            source(company, [])], "2026-08-13T00:00:00Z")
        pending_baseline = pipeline.create_release(
            baseline_scan, release_store,
            {"public_jobs": 48447, "public_companies": 29361},
            mode="MANUAL_APPROVAL", previous_release=external_baseline,
            gate_config=gate)
        baseline = pending_baseline
        release_ids.append(baseline["manifest"]["release_id"])
        baseline_approval = {
            "decision": "APPROVED",
            "release_id": baseline["manifest"]["release_id"],
            "manifest_sha256": baseline["manifest_checksum"],
            "scan_id": baseline["manifest"]["source_scan_id"],
            "parent_release_id": "",
            "approved_by": "postgres-test-operator",
            "approved_at": "2026-08-13T01:00:00Z",
        }
        baseline_result = pipeline.apply_release(
            baseline["release_dir"], manual_approval=baseline_approval,
            applied_by="postgres-test-operator")
        assert baseline_result["affected_jobs"] == 0
        assert baseline_result["release_id"] == baseline["manifest"]["release_id"]
        assert baseline_result["ledger_previous_release_id"] is None
        assert baseline_result["baseline_anchor_release_id"] == external_baseline_id
        ledger_root = connection.execute(
            "SELECT previous_release_id FROM data_release_ledger WHERE release_id=?",
            (baseline["manifest"]["release_id"],)).fetchone()
        assert ledger_root["previous_release_id"] is None
        anchor = json.loads(connection.execute(
            "SELECT value FROM system_meta WHERE key='data_release_baseline_anchor'"
        ).fetchone()[0])
        assert anchor["baseline_release_id"] == external_baseline_id
        assert pipeline.apply_release(
            baseline["release_dir"], manual_approval=baseline_approval,
            applied_by="postgres-test-operator")["status"] == "NOOP_ALREADY_APPLIED"
        assert connection.execute(
            "SELECT COUNT(*) FROM company_organization_review_batches WHERE review_batch_id=?",
            ("daily_" + baseline["manifest"]["release_id"],)).fetchone()[0] == 0

        bootstrap_job = job(token, "one")
        connection.execute(
            """INSERT INTO jobs(
                 job_id,job_key,company,position,location,requirements,apply_url,
                 canonical_url,recruit_status,first_seen_at,last_change_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (bootstrap_job["job_id"], bootstrap_job["job_id"], company,
             "旧岗位标题", "上海", "旧要求", bootstrap_job["apply_url"],
             store.canonical_job_url(bootstrap_job["apply_url"]), "OPEN",
             "2026-08-12T00:00:00Z", "2026-08-12T00:00:00Z"))
        connection.commit()

        large_generation = 761052609018914791
        connection.execute(
            """INSERT INTO system_meta(key,value)
                 VALUES('catalog_data_generation',?)
                 ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
            (str(large_generation),))
        connection.commit()

        previous_scan = pipeline.build_scan_snapshot([
            source(company, [job(token, "one")])], "2026-08-14T00:00:00Z")
        previous = pipeline.create_release(
            previous_scan, release_store,
            {"public_jobs": 48447, "public_companies": 29361}, mode="AUTO",
            previous_release=baseline, gate_config=gate)
        release_ids.append(previous["manifest"]["release_id"])
        bootstrap_result = pipeline.apply_release(previous["release_dir"])
        assert bootstrap_result["rows_inserted"] == 0
        assert int(connection.execute(
            "SELECT value FROM system_meta WHERE key='catalog_data_generation'"
        ).fetchone()[0]) == large_generation + 1
        assert connection.execute(
            "SELECT COUNT(*) FROM jobs WHERE job_id LIKE ?",
            (f"daily-pg-job-{token}-%",)).fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM jobs WHERE job_id LIKE 'j_daily_%'"
        ).fetchone()[0] == 0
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
        public_diagnostics = [dict(row) for row in connection.execute(
            """SELECT j.job_id,j.position_is_single,j.position_is_multi_scope,
                      j.data_quality,j.deadline_status,a.assignment_status,
                      e.public_tier,e.public_tier_rule_version,e.mapping_status,
                      e.employer_status
                 FROM jobs j
                 LEFT JOIN job_subject_assignments a
                   ON a.canonical_job_id=j.job_id
                 LEFT JOIN employer_entities e
                   ON e.employer_id=a.canonical_employer_id
                WHERE j.job_id LIKE ? ORDER BY j.job_id""",
            (f"daily-pg-job-{token}-%",)).fetchall()]
        assert public_count == aggregate_count == 2, (
            "public/aggregate counts", public_count, aggregate_count,
            public_diagnostics)
        assert connection.execute(
            """SELECT COUNT(*) FROM job_source_records
                 WHERE source_id=? AND source_record_key IN (?,?)""",
            ("daily:pg:" + company.lower(), "source_job_id:one",
             "source_job_id:two")).fetchone()[0] == 2

        connection.execute(
            """UPDATE jobs
                  SET company_nature='人工确认',company_nature_basis='manual'
                WHERE job_id=?""", (f"daily-pg-job-{token}-one",))
        connection.commit()
        governed_one = job(token, "one")
        governed_one.update({
            "requirements": "SQL Python Spark", "company_nature": "自动值"})
        governed_scan = pipeline.build_scan_snapshot([
            source(company, [governed_one, job(token, "two")])],
            "2026-08-16T00:00:00Z")
        governed_release = pipeline.create_release(
            governed_scan, release_store,
            {"public_jobs": 48447, "public_companies": 29361}, mode="AUTO",
            previous_release=release, gate_config=gate)
        release_ids.append(governed_release["manifest"]["release_id"])
        governed_result = pipeline.apply_release(governed_release["release_dir"])
        assert governed_result["rows_updated"] == 0
        assert governed_result["delta_counts"]["unchanged"] == 2
        governed_row = connection.execute(
            """SELECT requirements,company_nature,company_nature_basis
                 FROM jobs WHERE job_id=?""",
            (f"daily-pg-job-{token}-one",)).fetchone()
        assert governed_row["requirements"] == "SQL Python Spark"
        assert governed_row["company_nature"] == "人工确认"
        assert governed_row["company_nature_basis"] == "manual"
        source_evidence = json.loads(connection.execute(
            """SELECT raw_json FROM job_source_records
                 WHERE source_id=? AND source_record_key=?""",
            ("daily:pg:" + company.lower(),
             "source_job_id:one")).fetchone()[0])
        assert source_evidence["company_nature"] == "自动值", source_evidence
        unaffected_match_scored_at = connection.execute(
            """SELECT scored_at FROM user_job_matches
                 WHERE user_id=? AND job_id=?""",
            (user_id, f"daily-pg-job-{token}-two")).fetchone()[0]

        closed_one = job(token, "one")
        closed_one["requirements"] = "SQL Python Spark"
        closed_one["recruit_status"] = "CLOSED"
        closed_scan = pipeline.build_scan_snapshot([
            source(company, [closed_one, job(token, "two")])],
            "2026-08-17T00:00:00Z")
        closed_release = pipeline.create_release(
            closed_scan, release_store,
            {"public_jobs": 48447, "public_companies": 29361}, mode="AUTO",
            previous_release=governed_release, gate_config=gate)
        release_ids.append(closed_release["manifest"]["release_id"])
        assert pipeline.apply_release(closed_release["release_dir"])["rows_closed"] == 1
        closed_match = connection.execute(
            "SELECT eligible FROM user_job_matches WHERE user_id=? AND job_id=?",
            (user_id, f"daily-pg-job-{token}-one")).fetchone()[0]
        closed_status = connection.execute(
            "SELECT deadline_status FROM jobs WHERE job_id=?",
            (f"daily-pg-job-{token}-one",)).fetchone()[0]
        assert not bool(closed_match), (closed_match, closed_status)
        assert not bool(connection.execute(
            "SELECT active FROM job_source_occurrences WHERE source_id=? AND source_job_key=?",
            ("daily:pg:" + company.lower(), "source_job_id:one")).fetchone()[0])
        assert connection.execute(
            """SELECT scored_at FROM user_job_matches
                 WHERE user_id=? AND job_id=?""",
            (user_id, f"daily-pg-job-{token}-two")).fetchone()[0] == (
                unaffected_match_scored_at)

        reopened_one = job(token, "one")
        reopened_one["requirements"] = "SQL Python Spark"
        reopened_scan = pipeline.build_scan_snapshot([
            source(company, [reopened_one, job(token, "two")])],
            "2026-08-18T00:00:00Z")
        reopened_release = pipeline.create_release(
            reopened_scan, release_store,
            {"public_jobs": 48447, "public_companies": 29361}, mode="AUTO",
            previous_release=closed_release, gate_config=gate)
        release_ids.append(reopened_release["manifest"]["release_id"])
        assert pipeline.apply_release(
            reopened_release["release_dir"])["rows_reopened"] == 1
        assert bool(connection.execute(
            "SELECT eligible FROM user_job_matches WHERE user_id=? AND job_id=?",
            (user_id, f"daily-pg-job-{token}-one")).fetchone()[0])
        assert pipeline.applied_release_cursor() == (
            reopened_release["manifest"]["release_id"])
        assert connection.execute(
            "SELECT COUNT(*) FROM data_release_ledger").fetchone()[0] == 6
        assert pipeline.apply_release(release["release_dir"])["status"] == (
            "NOOP_ALREADY_APPLIED")

        fork_store = tempfile.mkdtemp(
            prefix="jobradar-daily-pg-fork-", dir=release_store)
        fork_two = job(token, "two")
        fork_two["location"] = "苏州"
        fork_scan = pipeline.build_scan_snapshot([
            source(company, [reopened_one, fork_two])],
            "2026-08-19T00:00:00Z")
        fork_release = pipeline.create_release(
            fork_scan, fork_store,
            {"public_jobs": 48447, "public_companies": 29361}, mode="AUTO",
            previous_release=reopened_release, gate_config=gate)
        release_ids.append(fork_release["manifest"]["release_id"])
        fork_delta_path = Path(fork_release["release_dir"]) / "delta.json"
        original_fork_delta = fork_delta_path.read_bytes()
        fork_delta_path.write_bytes(original_fork_delta + b" ")
        cursor_before_rejections = pipeline.applied_release_cursor()
        ledger_before_rejections = connection.execute(
            "SELECT COUNT(*) FROM data_release_ledger").fetchone()[0]
        try:
            pipeline.apply_release(fork_release["release_dir"])
            raise AssertionError("tampered delta must be rejected")
        except pipeline.PipelineError as exc:
            assert exc.code == "CHECKSUM_MISMATCH"
        assert pipeline.applied_release_cursor() == cursor_before_rejections
        assert connection.execute(
            "SELECT COUNT(*) FROM data_release_ledger").fetchone()[0] == (
                ledger_before_rejections)
        fork_delta_path.write_bytes(original_fork_delta)

        unsafe = job(token, "three")
        unsafe["company"] = "company_key:internal"
        review_scan = pipeline.build_scan_snapshot([
            source(company, [reopened_one, job(token, "two"), unsafe])],
            "2026-08-19T01:00:00Z")
        review_release = pipeline.create_release(
            review_scan, release_store,
            {"public_jobs": 48447, "public_companies": 29361}, mode="AUTO",
            previous_release=reopened_release, gate_config=gate)
        release_ids.append(review_release["manifest"]["release_id"])
        assert review_release["manifest"]["approval_status"] == "PENDING_REVIEW_ONLY"
        assert review_release["quarantine_control"][
            "release_scoped_needs_review_count"] == 1
        try:
            pipeline.apply_release(review_release["release_dir"])
            raise AssertionError("release-scoped review must block atomic apply")
        except pipeline.PipelineError as exc:
            assert exc.code == "QUARANTINE_RELEASE_APPLY_FORBIDDEN"
        assert connection.execute(
            """SELECT COUNT(*) FROM data_release_review_items
                 WHERE release_id=? AND review_status='PENDING'
                   AND reason_code='UNSAFE_PUBLIC_COMPANY_NAME'""",
            (review_release["manifest"]["release_id"],)).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM jobs WHERE job_id=?",
            (f"daily-pg-job-{token}-three",)).fetchone()[0] == 0
        assert connection.execute(
            "SELECT canonical_name FROM employer_entities WHERE employer_id=?",
            (company_id,)).fetchone()[0] == company

        source_id = "daily:pg:" + company.lower()
        safe = baseline_quarantine.make_quarantine_record(
            root_job_id="daily-pg-safe-quarantine-" + token,
            reason_codes=["EMPLOYER_UNRESOLVED_AFTER_V3"],
            source_id=source_id,
            source_identity="source_job_id:q-safe",
            source_lineage=[{
                "source_id": source_id,
                "source_identity": "source_job_id:q-safe",
            }],
            evidence_references=["sidecar_manifest_sha256:" + "a" * 64],
            current_state={
                "public_visible": False,
                "public_status": "QUARANTINED",
                "canonical_employer_id": "",
                "display_name": "unresolved employer",
            },
            observed_openings=[{
                "public_job_id": "daily-pg-opening-safe-" + token,
                "public_visible": False,
                "public_status": "QUARANTINED",
                "canonical_employer_id": "",
                "display_name": "unresolved employer",
            }],
        )
        previous_with_safe_quarantine = {
            **reopened_release,
            "manifest": {
                key: value for key, value in reopened_release["manifest"].items()
                if key != "quarantine_control"
            },
            "snapshot": {
                **reopened_release["snapshot"],
                "baseline_quarantine": [safe],
            },
        }
        safe_scan = pipeline.build_scan_snapshot([
            source(company, [reopened_one, job(token, "two"), job(token, "q-safe")])
        ], "2026-08-19T02:00:00Z")
        safe_pending = pipeline.create_release(
            safe_scan, release_store,
            {"public_jobs": 48447, "public_companies": 29361},
            mode="MANUAL_APPROVAL",
            previous_release=previous_with_safe_quarantine, gate_config=gate)
        release_ids.append(safe_pending["manifest"]["release_id"])
        assert safe_pending["manifest"]["approval_status"] == "PENDING_APPROVAL", (
            safe_pending["manifest"]["approval_status"],
            safe_pending["quarantine_control"],
            safe_pending["manifest"]["quality_gate_status"],
            [event for event in safe_pending["delta"]["events"]
             if event.get("source_identity") == "source_job_id:q-safe"])
        assert safe_pending["quarantine_control"]["apply_allowed"] is True
        assert safe_pending["quarantine_control"][
            "mutation_set_excludes_known_safe_quarantine"] is True
        safe_approved = pipeline.approve_release(
            safe_pending["release_dir"], release_store,
            approved_at="2026-08-19T02:30:00Z")
        release_ids.append(safe_approved["manifest"]["release_id"])
        safe_result = pipeline.apply_release(safe_approved["release_dir"])
        assert safe_result["review_items"] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM jobs WHERE job_id=?",
            (f"daily-pg-job-{token}-q-safe",)).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM data_release_review_items WHERE release_id=?",
            (safe_approved["manifest"]["release_id"],)).fetchone()[0] == 0

        post_review_cursor = pipeline.applied_release_cursor()
        post_review_ledger = connection.execute(
            "SELECT COUNT(*) FROM data_release_ledger").fetchone()[0]
        try:
            pipeline.apply_release(fork_release["release_dir"])
            raise AssertionError("stale fork release must be rejected")
        except pipeline.PipelineError as exc:
            assert exc.code == "RELEASE_CHAIN_MISMATCH"
        assert pipeline.applied_release_cursor() == post_review_cursor
        assert connection.execute(
            "SELECT COUNT(*) FROM data_release_ledger").fetchone()[0] == (
                post_review_ledger)
        print("daily data pipeline PostgreSQL: PASS migration=0030 "
              "dry_run=PASS advisory_lock=PASS rollback=PASS "
              "idempotency=PASS subject_assignment=PASS hybrid_count=2 "
              "close_reopen=PASS matches=2 human_governance=PASS "
              "external_manual_approval=PASS baseline_anchor=PASS "
              "bootstrap_existing_job_reuse=PASS bigint_generation=PASS "
              "release_scoped_review_block=PASS "
              "known_safe_quarantine_excluded=PASS checksum=PASS release_chain=PASS "
              "affected_only=PASS")
        return 0
    finally:
        cleanup(connection, token, release_ids, company_id, user_id)
        connection.close()
        shutil.rmtree(release_store, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
