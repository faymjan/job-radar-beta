#!/usr/bin/env python3
"""Focused unit and SQLite integration coverage for daily data releases."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
sys.path.insert(0, str(APP))
os.environ.update({
    "DATABASE_BACKEND": "sqlite", "DATABASE_URL": "",
    "SESSION_SECRET": "daily-pipeline-test-session-secret",
    "SIGN_SECRET": "daily-pipeline-test-sign-secret",
    "CSRF_SECRET": "daily-pipeline-test-csrf-secret",
    "SYNC_SECRET": "daily-pipeline-test-sync-secret",
    "TEST_MODE": "1",
})

import config
import baseline_quarantine
import daily_data_pipeline as pipeline
import store


def source(records, health="HEALTHY", status="COMPLETE_SUCCESS",
           source_id="ats:test:acme", company="Acme科技"):
    return {
        "source_id": source_id, "company_id": store.company_key(company),
        "company": company, "health": health, "status": status,
        "records": records,
    }


def job(identifier="one", **changes):
    value = {
        "source_job_id": identifier, "job_id": "job-" + identifier,
        "company": "Acme科技", "position": "数据工程师", "location": "上海",
        "requirements": "熟悉 SQL 与 Python",
        "apply_url": f"https://jobs.example.test/opening/{identifier}?utm_source=x&a=1&b=2",
        "recruit_status": "OPEN", "jiebie_years": [2027], "batch": "校招",
    }
    value.update(changes)
    return value


class PurePipelineTests(unittest.TestCase):
    def test_identity_and_semantic_normalization(self):
        first = job(apply_url="https://jobs.example.test/x?b=2&utm_source=a&a=1")
        second = job(apply_url="http://www.jobs.example.test/x?a=1&b=2&utm_campaign=z")
        a = pipeline.semantic_record(source([]), first)
        b = pipeline.semantic_record(source([]), second)
        self.assertEqual(a["source_identity"], b["source_identity"])
        self.assertEqual(a["semantic_fingerprint"], b["semantic_fingerprint"])
        self.assertEqual(a["apply_url"], "https://jobs.example.test/x?a=1&b=2")

    def test_same_title_different_source_ids_do_not_merge(self):
        a = pipeline.semantic_record(source([]), job("native-a"))
        b = pipeline.semantic_record(source([]), job("native-b"))
        self.assertNotEqual(a["source_identity"], b["source_identity"])
        self.assertNotEqual(a["job_id"], b["job_id"])

    def test_derived_job_id_does_not_override_canonical_url_identity(self):
        a = pipeline.semantic_record(source([]), {
            **job(), "source_job_id": "", "job_id": "derived-title-a",
            "apply_url": "https://jobs.example.test/native/42?utm_source=a"})
        b = pipeline.semantic_record(source([]), {
            **job(), "source_job_id": "", "job_id": "derived-title-b",
            "apply_url": "https://jobs.example.test/native/42?utm_source=b"})
        self.assertEqual(a["source_identity"], b["source_identity"])

    def test_title_company_fingerprint_is_not_a_stable_source_identity(self):
        record = job(source_job_id="", requisition_id="", apply_url="", job_id="derived")
        normalized = pipeline.semantic_record(source([]), record)
        self.assertEqual(normalized["source_identity"], "")
        self.assertIn("SOURCE_IDENTITY_MISSING", normalized["review_reasons"])

    def test_unique_url_slug_change_reuses_prior_identity_but_ambiguity_reviews(self):
        first = pipeline.build_scan_snapshot([source([job(
            source_job_id="", requisition_id="", job_id="derived",
            apply_url="https://jobs.example.test/opening/old-slug")])],
            "2026-08-14T00:00:00Z")
        _, previous = pipeline.build_delta(None, first)
        moved = pipeline.build_scan_snapshot([source([job(
            source_job_id="", requisition_id="", job_id="other-derived",
            apply_url="https://jobs.example.test/opening/new-slug")])],
            "2026-08-15T00:00:00Z")
        delta, effective = pipeline.build_delta(previous, moved)
        self.assertEqual(delta["counts"]["updated"], 1)
        self.assertEqual(delta["events"][0]["changed_fields"], ["apply_url"])
        self.assertEqual(effective["records"][0]["job_id"],
                         previous["records"][0]["job_id"])
        self.assertEqual(delta["events"][0]["evidence"]["identity"],
                         "unique_semantic_url_migration")

        duplicates = pipeline.build_scan_snapshot([source([
            job(source_job_id="", requisition_id="", job_id="d1",
                apply_url="https://jobs.example.test/opening/new-a"),
            job(source_job_id="", requisition_id="", job_id="d2",
                apply_url="https://jobs.example.test/opening/new-b"),
        ])], "2026-08-15T00:00:00Z")
        ambiguous, _ = pipeline.build_delta(previous, duplicates)
        self.assertEqual(ambiguous["counts"]["needs_review"], 2)
        self.assertEqual(ambiguous["counts"]["closed"], 0)

    def test_legacy_bare_source_identity_rekeys_to_typed_scanner_identity(self):
        prior = {
            "format_version": pipeline.FORMAT_VERSION,
            "snapshot_id": "baseline-production",
            "records": [{
                **pipeline.semantic_record(source([]), job("legacy-42")),
                "source_identity": "legacy-42",
                "job_id": "production-job-42",
                "lifecycle": "OPEN",
                "first_seen_at": "2026-08-10T00:00:00Z",
                "last_seen_at": "2026-08-10T00:00:00Z",
                "last_scanned_at": "2026-08-10T00:00:00Z",
                "last_changed_at": "2026-08-10T00:00:00Z",
                "missing_successes": 0,
            }],
        }
        current = pipeline.build_scan_snapshot(
            [source([job("legacy-42")])], "2026-08-14T00:00:00Z")
        self.assertEqual(
            current["sources"][0]["records"][0]["source_identity"],
            "source_job_id:legacy-42")
        delta, effective = pipeline.build_delta(prior, current)
        self.assertEqual(delta["counts"]["new"], 0)
        self.assertEqual(delta["counts"]["unchanged"], 1)
        self.assertEqual(delta["events"][0]["job_id"], "production-job-42")
        self.assertEqual(
            delta["events"][0]["evidence"]["identity"],
            "legacy_source_identity_rekey")
        self.assertEqual(effective["records"][0]["source_identity"], "legacy-42")

    def test_duplicate_parser_job_ids_do_not_collapse_native_siblings(self):
        scan = pipeline.build_scan_snapshot([source([
            job("native-a", job_id="derived-same"),
            job("native-b", job_id="derived-same"),
        ])], "2026-08-14T00:00:00Z")
        records = scan["sources"][0]["records"]
        self.assertEqual(len({record["source_identity"] for record in records}), 2)
        self.assertEqual(len({record["job_id"] for record in records}), 2)

    def test_identical_daily_scans_have_distinct_time_bound_ids(self):
        first = pipeline.build_scan_snapshot(
            [source([job()])], "2026-08-14T00:00:00Z")
        retry = pipeline.build_scan_snapshot(
            [source([job()])], "2026-08-14T00:00:00Z")
        next_day = pipeline.build_scan_snapshot(
            [source([job()])], "2026-08-15T00:00:00Z")
        self.assertEqual(first["snapshot_id"], retry["snapshot_id"])
        self.assertNotEqual(first["snapshot_id"], next_day["snapshot_id"])

    def test_new_updated_unchanged_and_reopened(self):
        scan1 = pipeline.build_scan_snapshot([source([job()])], "2026-08-14T00:00:00Z")
        delta1, snapshot1 = pipeline.build_delta(None, scan1)
        self.assertEqual(delta1["counts"]["new"], 1)
        scan2 = pipeline.build_scan_snapshot([source([job(
            requirements="熟悉  SQL  与\nPython")])], "2026-08-15T00:00:00Z")
        delta2, snapshot2 = pipeline.build_delta(snapshot1, scan2)
        self.assertEqual(delta2["counts"]["unchanged"], 1)
        scan3 = pipeline.build_scan_snapshot([source([job(
            requirements="熟悉 SQL、Python 与 Spark")])], "2026-08-16T00:00:00Z")
        delta3, snapshot3 = pipeline.build_delta(snapshot2, scan3)
        self.assertEqual(delta3["counts"]["updated"], 1)
        self.assertEqual(delta3["events"][0]["changed_fields"], ["requirements"])
        scan4 = pipeline.build_scan_snapshot([source([job(
            requirements="熟悉 SQL、Python 与 Spark", recruit_status="CLOSED")])],
            "2026-08-17T00:00:00Z")
        delta4, snapshot4 = pipeline.build_delta(snapshot3, scan4)
        self.assertEqual(delta4["counts"]["closed"], 1)
        scan5 = pipeline.build_scan_snapshot([source([job(
            requirements="熟悉 SQL、Python 与 Spark", recruit_status="OPEN")])],
            "2026-08-18T00:00:00Z")
        delta5, _ = pipeline.build_delta(snapshot4, scan5)
        self.assertEqual(delta5["counts"]["reopened"], 1)

    def test_record_scoped_http_closure_and_explicit_invalid(self):
        initial = pipeline.build_scan_snapshot(
            [source([job()])], "2026-08-14T00:00:00Z")
        _, previous = pipeline.build_delta(None, initial)
        closed = pipeline.build_scan_snapshot([source([job(
            fetch_scope="JOB_DETAIL", record_http_status=410)])],
            "2026-08-15T00:00:00Z")
        closed_delta, _ = pipeline.build_delta(previous, closed)
        self.assertEqual(closed_delta["counts"]["closed"], 1)
        self.assertEqual(closed_delta["events"][0]["evidence"]["closure"],
                         "record_http_410")
        self.assertEqual(
            closed_delta["aggregates"]["closures"]["explicitly_closed"], 1)
        invalid = pipeline.build_scan_snapshot([source([job(
            is_valid_job=False)])], "2026-08-15T00:00:00Z")
        invalid_delta, _ = pipeline.build_delta(previous, invalid)
        self.assertEqual(invalid_delta["counts"]["invalid"], 1)
        self.assertEqual(invalid_delta["counts"]["closed"], 0)

    def test_expired_deadline_requires_one_strict_date_and_no_reopen(self):
        initial = pipeline.build_scan_snapshot([source([job(
            deadline_at="2026-08-15")])], "2026-08-14T00:00:00Z")
        _, previous = pipeline.build_delta(None, initial)

        expired = pipeline.build_scan_snapshot([source([job(
            deadline_at="2026-08-15")])], "2026-08-16T00:00:00Z")
        expired_delta, expired_snapshot = pipeline.build_delta(previous, expired)
        self.assertEqual(expired_delta["counts"]["closed"], 1)
        self.assertEqual(expired_delta["events"][0]["evidence"], {
            "closure": "expired_application_deadline",
            "deadline_field": "deadline_at",
            "deadline_at": "2026-08-15",
            "deadline_date": "2026-08-15",
            "reference_date": "2026-08-16",
        })
        self.assertEqual(
            expired_delta["aggregates"]["closures"]["expired_by_deadline"], 1)
        self.assertEqual(
            expired_delta["aggregates"]["visibility"]["closed_public_jobs"], 1)
        self.assertEqual(expired_snapshot["records"][0]["lifecycle"], "CLOSED")

        malformed = pipeline.build_scan_snapshot([source([job(
            deadline_at="2026-08-15 (tentative)")])], "2026-08-16T00:00:00Z")
        malformed_delta, _ = pipeline.build_delta(previous, malformed)
        self.assertEqual(malformed_delta["counts"]["closed"], 0)

        ambiguous = pipeline.build_scan_snapshot([source([job(
            deadline_at="2026-08-15", valid_through="2026-08-20")])],
            "2026-08-16T00:00:00Z")
        ambiguous_delta, _ = pipeline.build_delta(previous, ambiguous)
        self.assertEqual(ambiguous_delta["counts"]["closed"], 0)

        reopened = pipeline.build_scan_snapshot([source([job(
            deadline_at="2026-08-15", recruit_status="REOPENED")])],
            "2026-08-16T00:00:00Z")
        reopened_delta, reopened_effective = pipeline.build_delta(
            expired_snapshot, reopened)
        self.assertEqual(reopened_delta["counts"]["closed"], 0)
        self.assertEqual(reopened_delta["counts"]["reopened"], 1)
        self.assertEqual(reopened_delta["events"][0]["evidence"], {
            "deadline": "stale_date_suppressed_by_explicit_reopen",
            "source_deadline_at": "2026-08-15",
        })
        self.assertEqual(reopened_effective["records"][0]["deadline_at"], "")

    def test_fetch_failure_never_closes_or_advances_miss(self):
        scan = pipeline.build_scan_snapshot([source([job()])], "2026-08-14T00:00:00Z")
        _, previous = pipeline.build_delta(None, scan, missing_threshold=2)
        failed = pipeline.build_scan_snapshot([
            source([], health="FAILED", status="FETCH_FAILED")],
            "2026-08-15T00:00:00Z")
        delta, effective = pipeline.build_delta(previous, failed, missing_threshold=2)
        self.assertEqual(delta["counts"]["fetch_failed"], 1)
        self.assertEqual(delta["counts"]["closed"], 0)
        self.assertEqual(effective["records"][0]["missing_successes"], 0)

    def test_healthy_consecutive_missing_closes_at_configured_threshold(self):
        initial = pipeline.build_scan_snapshot([source([job()])], "2026-08-14T00:00:00Z")
        _, snapshot = pipeline.build_delta(None, initial, missing_threshold=2)
        missing1 = pipeline.build_scan_snapshot([source([])], "2026-08-15T00:00:00Z")
        delta1, snapshot1 = pipeline.build_delta(snapshot, missing1, missing_threshold=2)
        self.assertEqual(delta1["counts"]["closed"], 0)
        self.assertEqual(delta1["counts"]["needs_review"], 1)
        missing2 = pipeline.build_scan_snapshot([source([])], "2026-08-16T00:00:00Z")
        delta2, _ = pipeline.build_delta(snapshot1, missing2, missing_threshold=2)
        self.assertEqual(delta2["counts"]["closed"], 1)
        self.assertEqual(
            delta2["aggregates"]["closures"]["closed_by_consecutive_miss"], 1)

    def test_visibility_projection_ignores_new_closed_and_source_duplicates(self):
        config = pipeline.GateConfig(
            closure_absolute=1000, public_drop_absolute=1000,
            new_absolute=1000, updated_absolute=1000,
            failed_source_absolute=1000, duplicate_absolute=1000)
        baseline = {"public_jobs": 100, "public_companies": 10,
                    "scanner_open_records": 2, "scanner_open_companies": 1}

        new_closed_scan = pipeline.build_scan_snapshot([source([job(
            "already-closed", recruit_status="CLOSED")])], "2026-08-14T00:00:00Z")
        new_closed_delta, new_closed_effective = pipeline.build_delta(
            None, new_closed_scan)
        self.assertEqual(new_closed_delta["counts"]["closed"], 1)
        self.assertEqual(
            new_closed_delta["aggregates"]["visibility"]["closed_public_jobs"], 0)
        new_closed_gate = pipeline.quality_gate(
            new_closed_delta, new_closed_effective, 1, baseline, config)
        self.assertEqual(
            new_closed_gate["metrics"]["projected_public_jobs"], 100)

        first = pipeline.build_scan_snapshot([
            source([job("shared", job_id="canonical-shared")], source_id="ats:test:a"),
            source([job("shared", job_id="canonical-shared")], source_id="ats:test:b"),
        ], "2026-08-14T00:00:00Z")
        _, prior = pipeline.build_delta(None, first)
        prior["public_projection"] = [{
            "public_job_id": "opening-shared-1",
            "canonical_job_id": "canonical-shared",
            "canonical_employer_id": store.company_key("Acme科技"),
        }, {
            "public_job_id": "opening-shared-2",
            "canonical_job_id": "canonical-shared",
            "canonical_employer_id": store.company_key("Acme科技"),
        }]
        one_closed = pipeline.build_scan_snapshot([
            source([job("shared", job_id="canonical-shared", recruit_status="CLOSED")],
                   source_id="ats:test:a"),
            source([job("shared", job_id="canonical-shared")], source_id="ats:test:b"),
        ], "2026-08-15T00:00:00Z")
        one_closed_delta, one_closed_effective = pipeline.build_delta(prior, one_closed)
        self.assertEqual(one_closed_delta["counts"]["closed"], 1)
        self.assertEqual(
            one_closed_delta["aggregates"]["visibility"]["closed_public_jobs"], 0)
        self.assertEqual(
            one_closed_delta["aggregates"]["visibility"]["basis"],
            "production_public_projection")
        one_closed_gate = pipeline.quality_gate(
            one_closed_delta, one_closed_effective, 2, baseline, config)
        self.assertEqual(
            one_closed_gate["metrics"]["projected_public_jobs"], 100)

        both_closed = pipeline.build_scan_snapshot([
            source([job("shared", job_id="canonical-shared", recruit_status="CLOSED")],
                   source_id="ats:test:a"),
            source([job("shared", job_id="canonical-shared", recruit_status="CLOSED")],
                   source_id="ats:test:b"),
        ], "2026-08-16T00:00:00Z")
        both_closed_delta, both_closed_effective = pipeline.build_delta(
            one_closed_effective, both_closed)
        self.assertEqual(
            both_closed_delta["aggregates"]["visibility"]["closed_public_jobs"], 2)
        self.assertEqual(
            both_closed_delta["aggregates"]["visibility"]["closed_public_companies"], 1)
        both_closed_gate = pipeline.quality_gate(
            both_closed_delta, both_closed_effective, 2, baseline, config)
        self.assertEqual(
            both_closed_gate["metrics"]["projected_public_jobs"], 98)

    def test_human_company_conflict_and_internal_names_need_review(self):
        conflict = pipeline.semantic_record(
            source([], company="Acme科技"), job(company="opt_internal"))
        self.assertIn("UNSAFE_PUBLIC_COMPANY_NAME", conflict["review_reasons"])
        self.assertIn("HUMAN_GOVERNED_COMPANY_CONFLICT", conflict["review_reasons"])
        for polluted in ("opt123", "company_key:abc",
                         "123e4567-e89b-42d3-a456-426614174000"):
            normalized = pipeline.semantic_record(
                source([], company="Acme科技"), job(company=polluted))
            self.assertIn("UNSAFE_PUBLIC_COMPANY_NAME",
                          normalized["review_reasons"])

    def test_quality_gates_mass_closure_fetch_spike_and_duplicate(self):
        records = [pipeline.semantic_record(source([]), job(str(index)))
                   for index in range(100)]
        for record in records:
            record["lifecycle"] = "OPEN"
        effective = {"records": records}
        counts = {name: 0 for name in (
            "new", "updated", "unchanged", "closed", "reopened", "fetch_failed",
            "invalid", "needs_review")}
        counts.update({"closed": 60, "fetch_failed": 3})
        gate = pipeline.quality_gate(
            {"counts": counts}, effective, 4,
            {"public_jobs": 1000, "public_companies": 100,
             "scanner_open_records": 100},
            gate_config=pipeline.GateConfig(
                closure_absolute=50, closure_percentage=0.2,
                public_drop_absolute=50, public_drop_percentage=0.05,
                failed_source_absolute=2, failed_source_percentage=0.25,
                new_absolute=1000, updated_absolute=1000,
                duplicate_absolute=1, duplicate_percentage=0.01))
        failed = {check["name"] for check in gate["checks"]
                  if check["status"] == "FAIL"}
        self.assertIn("mass_closure", failed)
        self.assertIn("fetch_failure_spike", failed)
        duplicated = dict(records[0])
        gate2 = pipeline.quality_gate(
            {"counts": {**counts, "closed": 0, "fetch_failed": 0},
             "diagnostics": {"duplicate_identity_count": 1}},
            {"records": records}, 4,
            {"public_jobs": 1000, "public_companies": 100,
             "scanner_open_records": 100},
            gate_config=pipeline.GateConfig(
                duplicate_absolute=1, duplicate_percentage=0.001,
                closure_absolute=1000, public_drop_absolute=1000,
                new_absolute=1000, updated_absolute=1000,
                failed_source_absolute=1000))
        self.assertEqual(next(check for check in gate2["checks"]
                              if check["name"] == "duplicate_explosion")["status"], "FAIL")
        company_gate = pipeline.quality_gate(
            {"counts": {**counts, "closed": 60, "fetch_failed": 0}},
            {"records": records[:40]}, 4,
            {"public_jobs": 1000, "public_companies": 100,
             "scanner_open_records": 100},
            gate_config=pipeline.GateConfig(
                closure_absolute=50, closure_percentage=0.2,
                public_drop_absolute=1000, new_absolute=1000,
                updated_absolute=1000, failed_source_absolute=1000,
                duplicate_absolute=1000),
            previous_company_counts={records[0]["company_id"]: 100})
        self.assertEqual(next(
            check for check in company_gate["checks"]
            if check["name"] == "company_active_count_consistency"
        )["status"], "FAIL")

    def test_all_sources_failed_gate_and_first_release_new_spike(self):
        counts = {name: 0 for name in (
            "new", "updated", "unchanged", "closed", "reopened", "fetch_failed",
            "invalid", "needs_review")}
        counts.update({"new": 600, "fetch_failed": 2})
        gate = pipeline.quality_gate(
            {"counts": counts}, {"records": []}, 2,
            {"public_jobs": 1000, "public_companies": 100},
            pipeline.GateConfig(
                new_absolute=500, new_percentage=0.5,
                failed_source_absolute=2, failed_source_percentage=1.0,
                closure_absolute=1000, public_drop_absolute=1000,
                updated_absolute=1000, duplicate_absolute=1000))
        failed = {item["name"] for item in gate["checks"]
                  if item["status"] == "FAIL"}
        self.assertIn("all_sources_failed", failed)
        self.assertIn("new_spike", failed)


class SQLiteApplyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.mkdtemp(prefix="jobradar-daily-pipeline-")
        config.DATA_DIR = self.temp
        config.BACKUP_DIR = os.path.join(self.temp, "backups")
        config.UPLOAD_DIR = os.path.join(self.temp, "uploads")
        config.REPORTS_DIR = os.path.join(self.temp, "reports")
        config.LOGS_DIR = os.path.join(self.temp, "logs")
        store.DB_PATH = os.path.join(self.temp, "test.sqlite3")
        config.DB_PATH = store.DB_PATH
        self.release_store = os.path.join(self.temp, "releases")
        store.init_db()
        connection = store.conn()
        pipeline.install_sqlite_release_schema(connection)
        connection.commit()
        connection.close()
        self.company = "Acme科技"
        self.company_id = store.company_key(self.company)
        connection = store.conn()
        connection.execute(
            """INSERT INTO employer_entities(
                 employer_id,canonical_name,public_tier,public_tier_rule_version,
                 created_at,updated_at)
               VALUES(?,?,'C',?,?,?)""",
            (self.company_id, self.company,
             store.company_public_quality.TIER_RULE_VERSION,
             store.now_iso(), store.now_iso()))
        connection.execute(
            """INSERT INTO company_source_registry(
                 source_id,company_id,company_name,company_domain,careers_url,
                 ats_type,tenant_key,discovery_source,created_at,updated_at)
               VALUES(?,?,?,?,?,'test','acme','test',?,?)""",
            ("ats:test:acme", self.company_id, self.company, "example.test",
             "https://jobs.example.test", store.now_iso(), store.now_iso()))
        connection.commit()
        connection.close()
        user_id = store.create_user(
            "daily@example.test", "Daily", "hash", "salt")
        self.user_id = user_id
        store.upsert_profile(user_id, {
            "grad_year": 2027, "degree": "本科", "school_ug": "测试大学",
            "major_ug": "计算机", "school_grad": "", "major_grad": "",
            "experiences": [], "languages": {}, "intent_positions": ["数据"],
            "intent_industries": ["科技"], "intent_cities": ["上海"],
            "salary_floor": 0, "tech_tolerance": "mid", "accept_sales": 1,
            "accept_travel": 1, "accept_onsite": 1, "accept_shift": 1,
            "excluded_positions": [], "career_direction": "数据", "self_intro": "",
        })
        baseline_scan = pipeline.build_scan_snapshot(
            [source([], company=self.company)], "2026-08-13T00:00:00Z")
        pending_baseline = pipeline.create_release(
            baseline_scan, self.release_store,
            {"public_jobs": 48447, "public_companies": 29361},
            mode="MANUAL_APPROVAL", bootstrap=True,
            gate_config=pipeline.GateConfig(
                closure_absolute=5000, public_drop_absolute=5000,
                new_absolute=5000, updated_absolute=5000,
                failed_source_absolute=100))
        self.baseline = pipeline.approve_release(
            pending_baseline["release_dir"], self.release_store,
            approved_at="2026-08-13T01:00:00Z")
        baseline_result = pipeline.apply_release(self.baseline["release_dir"])
        self.assertEqual(baseline_result["affected_jobs"], 0)

    def tearDown(self):
        shutil.rmtree(self.temp)

    def release(self, scan, previous=None):
        result = pipeline.create_release(
            scan, self.release_store,
            {"public_jobs": 48447, "public_companies": 29361},
            mode="AUTO", previous_release=previous,
            gate_config=pipeline.GateConfig(
                closure_absolute=5000, public_drop_absolute=5000,
                new_absolute=5000, updated_absolute=5000,
                failed_source_absolute=100))
        self.assertEqual(result["manifest"]["approval_status"], "APPROVED")
        return result

    def test_release_checksum_apply_idempotency_matches_and_human_fields(self):
        scan1 = pipeline.build_scan_snapshot([
            source([job(company_nature="网页推断", industry="网页行业")],
                   company=self.company)], "2026-08-14T00:00:00Z")
        release1 = self.release(scan1)
        dry = pipeline.apply_release(release1["release_dir"], dry_run=True)
        self.assertEqual(dry["status"], "DRY_RUN_OK")
        connection = store.conn()
        self.assertEqual(connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 0)
        self.assertEqual(connection.execute(
            "SELECT COUNT(*) FROM data_release_ledger").fetchone()[0], 1)
        self.assertEqual(connection.execute(
            "SELECT COUNT(*) FROM data_release_apply_runs").fetchone()[0], 1)
        self.assertEqual(connection.execute(
            "SELECT COUNT(*) FROM data_release_review_items").fetchone()[0], 0)
        self.assertEqual(connection.execute(
            "SELECT COUNT(*) FROM job_subject_assignments").fetchone()[0], 0)
        self.assertEqual(connection.execute(
            "SELECT COUNT(*) FROM system_meta WHERE key='data_release_cursor'"
        ).fetchone()[0], 1)
        connection.close()
        applied = pipeline.apply_release(release1["release_dir"])
        self.assertEqual(applied["status"], "APPLIED")
        self.assertEqual(applied["rows_inserted"], 1)
        self.assertEqual(applied["matches_updated"], 1)
        connection = store.conn()
        governed = connection.execute(
            "SELECT industry,company_nature FROM jobs WHERE job_id='job-one'"
        ).fetchone()
        self.assertEqual(governed["industry"] or "", "")
        self.assertEqual(governed["company_nature"] or "", "")
        evidence = json.loads(connection.execute(
            """SELECT raw_json FROM job_source_records
                WHERE source_id='ats:test:acme'""").fetchone()[0])
        self.assertEqual(evidence["industry"], "网页行业")
        self.assertEqual(evidence["company_nature"], "网页推断")
        connection.close()
        duplicate_result = pipeline.apply_release(release1["release_dir"])
        self.assertEqual(duplicate_result["status"],
                         "NOOP_ALREADY_APPLIED")
        self.assertEqual(duplicate_result["delta_counts"]["new"], 1)
        unchanged_scan = pipeline.build_scan_snapshot([
            source([job(company_nature="网页推断", industry="网页行业")],
                   company=self.company)], "2026-08-15T00:00:00Z")
        unchanged_release = self.release(unchanged_scan, previous=release1)
        unchanged_result = pipeline.apply_release(unchanged_release["release_dir"])
        self.assertEqual(unchanged_result["rows_updated"], 0)
        self.assertEqual(unchanged_result["delta_counts"]["unchanged"], 1)
        connection = store.conn()
        unchanged_row = connection.execute(
            """SELECT j.job_version,r.last_seen_at AS source_seen,
                      o.last_seen_at AS occurrence_seen
                 FROM jobs j JOIN job_source_records r ON r.job_id=j.job_id
                 JOIN job_source_occurrences o ON o.job_id=j.job_id
                WHERE j.job_id='job-one'""").fetchone()
        self.assertEqual(unchanged_row["job_version"], 1)
        self.assertEqual(unchanged_row["source_seen"], "2026-08-15T00:00:00Z")
        self.assertEqual(unchanged_row["occurrence_seen"], "2026-08-15T00:00:00Z")
        self.assertEqual(connection.execute(
            """SELECT canonical_job_id FROM source_record_current_identities
                WHERE source_id='ats:test:acme'
                  AND source_record_key='source_job_id:one'"""
        ).fetchone()[0], "job-one")
        self.assertEqual(connection.execute(
            """SELECT revision_number FROM job_source_records
                WHERE source_id='ats:test:acme'"""
        ).fetchone()[0], 1)
        connection.close()
        connection = store.conn()
        connection.execute(
            "UPDATE jobs SET company_nature='人工确认',company_nature_basis='manual' "
            "WHERE job_id='job-one'")
        connection.commit()
        connection.close()
        scan2 = pipeline.build_scan_snapshot([source([job(
            requirements="熟悉 SQL、Python 与 Spark",
            company_nature="自动值")], company=self.company)], "2026-08-16T00:00:00Z")
        release2 = self.release(scan2, previous=unchanged_release)
        self.assertEqual(
            release2["manifest"]["quality_gate"]["metrics"]["public_jobs"],
            unchanged_release["manifest"]["quality_gate"]["metrics"]["projected_public_jobs"])
        result2 = pipeline.apply_release(release2["release_dir"])
        self.assertEqual(result2["rows_updated"], 1)
        connection = store.conn()
        row = connection.execute(
            "SELECT requirements,company_nature,company_nature_basis FROM jobs WHERE job_id='job-one'"
        ).fetchone()
        self.assertEqual(row["requirements"], "熟悉 SQL、Python 与 Spark")
        self.assertEqual(row["company_nature"], "人工确认")
        self.assertEqual(row["company_nature_basis"], "manual")
        self.assertEqual(connection.execute(
            "SELECT COUNT(*) FROM user_job_matches WHERE job_id='job-one'"
        ).fetchone()[0], 1)
        connection.close()

    def test_new_scanner_identity_reuses_exact_existing_public_job(self):
        existing = job("bootstrap")
        connection = store.conn()
        connection.execute(
            """INSERT INTO jobs(
                 job_id,job_key,company,position,location,requirements,apply_url,
                 canonical_url,recruit_status,first_seen_at,last_change_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            ("job-bootstrap", "job-bootstrap", self.company, "旧岗位标题", "上海",
             "旧要求", existing["apply_url"],
             store.canonical_job_url(existing["apply_url"]), "OPEN",
             "2026-08-12T00:00:00Z", "2026-08-12T00:00:00Z"))
        connection.commit()
        connection.close()

        scan = pipeline.build_scan_snapshot(
            [source([existing], company=self.company)],
            "2026-08-14T00:00:00Z")
        release = self.release(scan)
        self.assertEqual(release["manifest"]["new_count"], 1)
        result = pipeline.apply_release(release["release_dir"])
        self.assertEqual(result["rows_inserted"], 0)
        connection = store.conn()
        self.assertEqual(connection.execute(
            "SELECT COUNT(*) FROM jobs WHERE job_id='job-bootstrap'"
        ).fetchone()[0], 1)
        self.assertEqual(connection.execute(
            "SELECT COUNT(*) FROM jobs WHERE job_id LIKE 'j_daily_%'"
        ).fetchone()[0], 0)
        self.assertEqual(connection.execute(
            """SELECT canonical_job_id FROM source_record_current_identities
                WHERE source_id='ats:test:acme'
                  AND source_record_key='source_job_id:bootstrap'"""
        ).fetchone()[0], "job-bootstrap")
        connection.close()

    def test_new_scanner_identity_reuses_unique_url_after_job_id_migration(self):
        incoming = job("url-migration")
        connection = store.conn()
        connection.execute(
            """INSERT INTO jobs(
                 job_id,job_key,company,position,location,requirements,apply_url,
                 canonical_url,recruit_status,first_seen_at,last_change_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            ("job-legacy-url", "job-legacy-url", self.company, "旧岗位标题", "上海",
             "旧要求", incoming["apply_url"],
             store.canonical_job_url(incoming["apply_url"]), "OPEN",
             "2026-08-12T00:00:00Z", "2026-08-12T00:00:00Z"))
        connection.commit()
        connection.close()
        scan = pipeline.build_scan_snapshot(
            [source([incoming], company=self.company)],
            "2026-08-14T00:00:00Z")
        release = self.release(scan)
        result = pipeline.apply_release(release["release_dir"])
        self.assertEqual(result["rows_inserted"], 0)
        connection = store.conn()
        self.assertEqual(connection.execute(
            "SELECT COUNT(*) FROM jobs"
        ).fetchone()[0], 1)
        self.assertEqual(connection.execute(
            """SELECT canonical_job_id FROM source_record_current_identities
                WHERE source_id='ats:test:acme'
                  AND source_record_key='source_job_id:url-migration'"""
        ).fetchone()[0], "job-legacy-url")
        connection.close()

    def test_catalog_generation_bump_supports_large_production_value(self):
        connection = store.conn()
        connection.execute(
            """INSERT INTO system_meta(key,value)
                 VALUES('catalog_data_generation',?)
                 ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
            ("761052609018914791",))
        store.bump_catalog_data_generation(connection)
        self.assertEqual(connection.execute(
            "SELECT value FROM system_meta WHERE key='catalog_data_generation'"
        ).fetchone()[0], "761052609018914792")
        connection.rollback()
        connection.close()

    def test_new_job_id_collision_without_exact_url_does_not_hijack(self):
        incoming = job("collision")
        connection = store.conn()
        connection.execute(
            """INSERT INTO jobs(
                 job_id,job_key,company,position,location,requirements,apply_url,
                 canonical_url,recruit_status,first_seen_at,last_change_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            ("job-collision", "job-collision", self.company, "已有岗位", "上海",
             "已有要求", "https://jobs.example.test/opening/different",
             "https://jobs.example.test/opening/different", "OPEN",
             "2026-08-12T00:00:00Z", "2026-08-12T00:00:00Z"))
        connection.commit()
        connection.close()

        scan = pipeline.build_scan_snapshot(
            [source([incoming], company=self.company)],
            "2026-08-14T00:00:00Z")
        release = self.release(scan)
        result = pipeline.apply_release(release["release_dir"])
        self.assertEqual(result["rows_inserted"], 1)
        connection = store.conn()
        self.assertEqual(connection.execute(
            "SELECT canonical_url FROM jobs WHERE job_id='job-collision'"
        ).fetchone()[0], "https://jobs.example.test/opening/different")
        self.assertEqual(connection.execute(
            "SELECT COUNT(*) FROM jobs WHERE job_id LIKE 'j_daily_%'"
        ).fetchone()[0], 1)
        connection.close()

    def test_new_release_does_not_reparse_large_artifacts_before_return(self):
        scan = pipeline.build_scan_snapshot([
            source([job("memory-safe")], company=self.company)
        ], "2026-08-14T00:00:00Z")
        with mock.patch.object(
                pipeline, "verify_release", wraps=pipeline.verify_release) as verifier:
            result = pipeline.create_release(
                scan, self.release_store,
                {"public_jobs": 48447, "public_companies": 29361},
                mode="AUTO",
                gate_config=pipeline.GateConfig(
                    closure_absolute=5000, public_drop_absolute=5000,
                    new_absolute=5000, updated_absolute=5000,
                    failed_source_absolute=100))
        # Both calls load the current approved pointer.  A third call would be
        # the former post-write reparse that doubled peak memory.
        self.assertEqual(verifier.call_count, 2)
        self.assertTrue(result["created"])
        checked = pipeline.verify_release(result["release_dir"])
        self.assertEqual(checked["manifest"]["release_id"],
                         result["manifest"]["release_id"])

    def test_sqlite_apply_excludes_known_safe_historical_quarantine(self):
        safe = baseline_quarantine.make_quarantine_record(
            root_job_id="root-safe-quarantine",
            reason_codes=["EMPLOYER_UNRESOLVED_AFTER_V3"],
            source_id="ats:test:acme",
            source_identity="source_job_id:q-safe",
            source_lineage=[{
                "source_id": "ats:test:acme",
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
                "public_job_id": "opening-safe-q",
                "public_visible": False,
                "public_status": "QUARANTINED",
                "canonical_employer_id": "",
                "display_name": "unresolved employer",
            }],
        )
        previous = {
            **self.baseline,
            "manifest": {
                key: value for key, value in self.baseline["manifest"].items()
                if key != "quarantine_control"
            },
            "snapshot": {
                **self.baseline["snapshot"],
                "baseline_quarantine": [safe],
            },
        }
        scan = pipeline.build_scan_snapshot([
            source([job("q-safe"), job("clean")], company=self.company)
        ], "2026-08-14T00:00:00Z")
        pending = pipeline.create_release(
            scan, self.release_store,
            {"public_jobs": 48447, "public_companies": 29361},
            mode="MANUAL_APPROVAL", previous_release=previous,
            gate_config=pipeline.GateConfig(
                closure_absolute=5000, public_drop_absolute=5000,
                new_absolute=5000, updated_absolute=5000,
                failed_source_absolute=100))
        self.assertEqual(pending["manifest"]["approval_status"],
                         "PENDING_APPROVAL")
        self.assertTrue(pending["quarantine_control"]["apply_allowed"])
        approved = pipeline.approve_release(
            pending["release_dir"], self.release_store,
            approved_at="2026-08-14T01:00:00Z")
        result = pipeline.apply_release(approved["release_dir"])
        self.assertEqual(result["rows_inserted"], 1)
        self.assertEqual(result["review_items"], 0)
        connection = store.conn()
        self.assertEqual(connection.execute(
            "SELECT COUNT(*) FROM data_release_review_items WHERE release_id=?",
            (approved["manifest"]["release_id"],)).fetchone()[0], 0)
        self.assertEqual(connection.execute(
            "SELECT COUNT(*) FROM jobs WHERE job_id='job-clean'"
        ).fetchone()[0], 1)
        self.assertEqual(connection.execute(
            "SELECT COUNT(*) FROM jobs WHERE job_id='job-q-safe'"
        ).fetchone()[0], 0)
        connection.close()

    def test_out_of_order_chain_and_checksum_fail_closed(self):
        scan1 = pipeline.build_scan_snapshot([source([job()])], "2026-08-14T00:00:00Z")
        release1 = self.release(scan1)
        scan2 = pipeline.build_scan_snapshot([source([job(
            requirements="changed")])], "2026-08-15T00:00:00Z")
        release2 = self.release(scan2, previous=release1)
        discovered1 = pipeline.discover_next_approved(self.release_store, "")
        self.assertEqual(discovered1["manifest"]["release_id"],
                         self.baseline["manifest"]["release_id"])
        discovered2 = pipeline.discover_next_approved(
            self.release_store, self.baseline["manifest"]["release_id"])
        self.assertEqual(discovered2["manifest"]["release_id"],
                         release1["manifest"]["release_id"])
        with self.assertRaisesRegex(pipeline.PipelineError, "RELEASE_CHAIN_MISMATCH"):
            pipeline.apply_release(release2["release_dir"])
        with open(os.path.join(release1["release_dir"], "delta.json"), "a", encoding="utf-8") as handle:
            handle.write(" ")
        with self.assertRaisesRegex(pipeline.PipelineError, "CHECKSUM_MISMATCH"):
            pipeline.apply_release(release1["release_dir"])

    def test_pending_manifest_cannot_be_promoted_by_rewriting_status(self):
        scan = pipeline.build_scan_snapshot([
            source([job()], company=self.company)], "2026-08-14T00:00:00Z")
        pending = pipeline.create_release(
            scan, self.release_store,
            {"public_jobs": 48447, "public_companies": 29361},
            mode="MANUAL_APPROVAL",
            gate_config=pipeline.GateConfig(
                closure_absolute=5000, public_drop_absolute=5000,
                new_absolute=5000, updated_absolute=5000,
                failed_source_absolute=100))
        manifest_path = os.path.join(pending["release_dir"], "manifest.json")
        manifest = pipeline._read_json(manifest_path)
        manifest["approval_status"] = "APPROVED"
        manifest["approved_at"] = "2026-08-14T01:00:00Z"
        pipeline._write_json(manifest_path, manifest)
        checksum = pipeline._file_sha256(manifest_path)
        Path(os.path.join(pending["release_dir"], "manifest.sha256")).write_text(
            checksum + "  manifest.json\n", encoding="ascii")
        with self.assertRaisesRegex(
                pipeline.PipelineError, "INVALID_RELEASE_APPROVAL_STATE"):
            pipeline.apply_release(pending["release_dir"])

    def test_quality_gated_pending_release_supports_rollback_dry_run_only(self):
        scan = pipeline.build_scan_snapshot([
            source([job()], company=self.company)], "2026-08-14T00:00:00Z")
        pending = pipeline.create_release(
            scan, self.release_store,
            {"public_jobs": 48447, "public_companies": 29361},
            mode="MANUAL_APPROVAL",
            gate_config=pipeline.GateConfig(
                closure_absolute=5000, public_drop_absolute=5000,
                new_absolute=5000, updated_absolute=5000,
                failed_source_absolute=100))
        self.assertEqual(pending["manifest"]["approval_status"], "PENDING_APPROVAL")
        dry_run = pipeline.apply_release(pending["release_dir"], dry_run=True)
        self.assertEqual(dry_run["status"], "DRY_RUN_OK")
        self.assertEqual(dry_run["transaction_rolled_back"], "PASS")
        self.assertEqual(dry_run["production_effective_business_write_count"], 0)
        self.assertEqual(dry_run["planned_inserts"], 1)
        self.assertFalse(dry_run["full_rebuild"])
        self.assertFalse(dry_run["full_user_match_rebuild"])
        connection = store.conn()
        self.assertEqual(connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 0)
        self.assertEqual(connection.execute(
            "SELECT COUNT(*) FROM data_release_apply_runs").fetchone()[0], 1)
        connection.close()
        with self.assertRaisesRegex(pipeline.PipelineError, "RELEASE_NOT_APPROVED"):
            pipeline.apply_release(pending["release_dir"])

    def test_transaction_rollback_and_concurrent_duplicate_protection(self):
        scan = pipeline.build_scan_snapshot([source([
            job(), job("two", apply_url=job()["apply_url"])])],
                                            "2026-08-14T00:00:00Z")
        release = self.release(scan)
        with self.assertRaisesRegex(pipeline.PipelineError, "INJECTED_APPLY_FAILURE"):
            pipeline.apply_release(release["release_dir"], fail_after_events=1)
        connection = store.conn()
        self.assertEqual(connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 0)
        self.assertEqual(connection.execute(
            "SELECT COUNT(*) FROM data_release_ledger").fetchone()[0], 1)
        connection.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(
                lambda _: pipeline.apply_release(release["release_dir"]), range(2)))
        self.assertEqual(sorted(result["status"] for result in results),
                         ["APPLIED", "NOOP_ALREADY_APPLIED"])
        connection = store.conn()
        self.assertEqual(connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 2)
        self.assertEqual(connection.execute(
            "SELECT COUNT(*) FROM data_release_ledger").fetchone()[0], 2)
        connection.close()

    def test_close_reopen_updates_occurrence_match_and_company_projection(self):
        release1 = self.release(pipeline.build_scan_snapshot([
            source([job()], company=self.company)], "2026-08-14T00:00:00Z"))
        pipeline.apply_release(release1["release_dir"])
        connection = store.conn()
        opportunity_count = int(connection.execute(
            store._opportunity_cte(hybrid=True)
            + " SELECT COUNT(*) FROM opportunities WHERE canonical_employer_id=?",
            (self.company_id,)).fetchone()[0])
        aggregate_count = int(connection.execute(
            store._employer_catalog_cte(hybrid=True) + """ SELECT
              COALESCE(jobs.public_job_count,0) FROM employer_entities e
              LEFT JOIN company_job_aggregates jobs ON jobs.employer_id=e.employer_id
              WHERE e.employer_id=?""", (self.company_id,)).fetchone()[0])
        self.assertEqual(opportunity_count, aggregate_count)
        connection.close()

        cards, total, _, _ = store.list_companies(
            self.user_id, keyword=self.company, hybrid=True)
        detail = store.get_company_catalog(
            self.user_id, self.company_id, hybrid=True)
        self.assertEqual(total, 1)
        self.assertEqual(cards[0]["public_job_count"], detail["total"])

        release2 = self.release(pipeline.build_scan_snapshot([
            source([job(recruit_status="CLOSED")], company=self.company)],
            "2026-08-15T00:00:00Z"), previous=release1)
        closed = pipeline.apply_release(release2["release_dir"])
        self.assertEqual(closed["rows_closed"], 1)
        connection = store.conn()
        row = connection.execute(
            "SELECT deadline_status,recruit_status FROM jobs WHERE job_id='job-one'"
        ).fetchone()
        self.assertEqual(row["deadline_status"], "OFFICIAL_CLOSED")
        self.assertEqual(connection.execute(
            """SELECT active FROM job_source_occurrences
                WHERE source_id='ats:test:acme'""").fetchone()[0], 0)
        self.assertEqual(connection.execute(
            "SELECT eligible FROM user_job_matches WHERE job_id='job-one'"
        ).fetchone()[0], 0)
        self.assertEqual(connection.execute(
            """SELECT recruit_status FROM job_source_records
                WHERE source_id='ats:test:acme'""").fetchone()[0], "CLOSED")
        closed_evidence = json.loads(connection.execute(
            """SELECT raw_json FROM job_source_records
                WHERE source_id='ats:test:acme'""").fetchone()[0])
        self.assertEqual(closed_evidence["recruit_status"], "CLOSED")
        self.assertGreaterEqual(connection.execute(
            """SELECT COUNT(*) FROM source_record_revisions
                WHERE source_id='ats:test:acme' AND job_id='job-one'"""
        ).fetchone()[0], 2)
        connection.close()

        release3 = self.release(pipeline.build_scan_snapshot([
            source([job(recruit_status="OPEN")], company=self.company)],
            "2026-08-16T00:00:00Z"), previous=release2)
        reopened = pipeline.apply_release(release3["release_dir"])
        self.assertEqual(reopened["rows_reopened"], 1)
        connection = store.conn()
        self.assertEqual(connection.execute(
            "SELECT deadline_status FROM jobs WHERE job_id='job-one'"
        ).fetchone()[0], "UNKNOWN")
        self.assertEqual(connection.execute(
            """SELECT active FROM job_source_occurrences
                WHERE source_id='ats:test:acme'""").fetchone()[0], 1)
        self.assertEqual(connection.execute(
            "SELECT eligible FROM user_job_matches WHERE job_id='job-one'"
        ).fetchone()[0], 1)
        connection.close()

    def test_expired_deadline_hides_without_physical_delete(self):
        release1 = self.release(pipeline.build_scan_snapshot([
            source([job(deadline_at="2031-08-14")], company=self.company)],
            "2031-08-14T00:00:00Z"))
        pipeline.apply_release(release1["release_dir"])
        release2 = self.release(pipeline.build_scan_snapshot([
            source([job(deadline_at="2031-08-14")], company=self.company)],
            "2031-08-15T00:00:00Z"), previous=release1)
        self.assertEqual(release2["manifest"]["expired_by_deadline_count"], 1)
        self.assertEqual(
            release2["delta"]["events"][0]["evidence"]["closure"],
            "expired_application_deadline")
        result = pipeline.apply_release(release2["release_dir"])
        self.assertEqual(result["rows_closed"], 1)
        connection = store.conn()
        self.assertEqual(connection.execute(
            "SELECT COUNT(*) FROM jobs WHERE job_id='job-one'"
        ).fetchone()[0], 1)
        self.assertEqual(connection.execute(
            "SELECT deadline_status FROM jobs WHERE job_id='job-one'"
        ).fetchone()[0], "EXPIRED")
        self.assertEqual(connection.execute(
            "SELECT active FROM job_source_occurrences WHERE source_id='ats:test:acme'"
        ).fetchone()[0], 0)
        self.assertEqual(connection.execute(
            "SELECT eligible FROM user_job_matches WHERE job_id='job-one'"
        ).fetchone()[0], 0)
        connection.close()

    def test_first_seen_closed_record_becomes_review_not_phantom_close(self):
        closed_scan = pipeline.build_scan_snapshot([
            source([job(recruit_status="CLOSED")], company=self.company)],
            "2026-08-14T00:00:00Z")
        release = self.release(closed_scan)
        result = pipeline.apply_release(release["release_dir"])
        self.assertEqual(result["rows_closed"], 0)
        self.assertEqual(result["review_items"], 1)
        connection = store.conn()
        self.assertEqual(connection.execute(
            "SELECT COUNT(*) FROM jobs").fetchone()[0], 0)
        self.assertEqual(connection.execute(
            """SELECT COUNT(*) FROM data_release_review_items
                WHERE reason_code='CLOSED_IDENTITY_NOT_APPLIED'"""
        ).fetchone()[0], 1)
        connection.close()

    def test_consecutive_healthy_absence_closes_source_record_consistently(self):
        release1 = self.release(pipeline.build_scan_snapshot([
            source([job()], company=self.company)], "2026-08-14T00:00:00Z"))
        pipeline.apply_release(release1["release_dir"])
        scan2 = pipeline.build_scan_snapshot([
            source([], company=self.company)], "2026-08-15T00:00:00Z")
        release2 = self.release(scan2, previous=release1)
        self.assertEqual(release2["manifest"]["needs_review_count"], 1)
        pipeline.apply_release(release2["release_dir"])
        scan3 = pipeline.build_scan_snapshot([
            source([], company=self.company)], "2026-08-16T00:00:00Z")
        release3 = self.release(scan3, previous=release2)
        self.assertEqual(release3["manifest"]["needs_review_count"], 1)
        pipeline.apply_release(release3["release_dir"])
        scan4 = pipeline.build_scan_snapshot([
            source([], company=self.company)], "2026-08-17T00:00:00Z")
        release4 = self.release(scan4, previous=release3)
        self.assertEqual(release4["manifest"]["closed_count"], 1)
        closed = pipeline.apply_release(release4["release_dir"])
        self.assertEqual(closed["rows_closed"], 1)
        connection = store.conn()
        source_row = connection.execute(
            """SELECT recruit_status,last_seen_at FROM job_source_records
                WHERE source_id='ats:test:acme'""").fetchone()
        occurrence = connection.execute(
            """SELECT active FROM job_source_occurrences
                WHERE source_id='ats:test:acme'""").fetchone()
        job_row = connection.execute(
            "SELECT deadline_status FROM jobs WHERE job_id='job-one'").fetchone()
        self.assertEqual(source_row["recruit_status"], "CLOSED")
        self.assertEqual(source_row["last_seen_at"], "2026-08-14T00:00:00Z")
        self.assertEqual(occurrence["active"], 0)
        self.assertEqual(job_row["deadline_status"], "OFFICIAL_CLOSED")
        streak = connection.execute(
            """SELECT consecutive_complete_absences,last_complete_snapshot_id
                 FROM source_job_absence_streaks
                WHERE source_id='ats:test:acme'""").fetchone()
        self.assertEqual(streak["consecutive_complete_absences"], 3)
        self.assertEqual(streak["last_complete_snapshot_id"],
                         release4["manifest"]["source_scan_id"])
        connection.close()
    def test_one_closed_source_does_not_close_job_with_another_active_source(self):
        second_source_id = "ats:test:acme-secondary"
        connection = store.conn()
        connection.execute(
            """INSERT INTO company_source_registry(
                 source_id,company_id,company_name,company_domain,careers_url,
                 ats_type,tenant_key,discovery_source,created_at,updated_at)
               VALUES(?,?,?,?,?,'test','acme-secondary','test',?,?)""",
            (second_source_id, self.company_id, self.company, "example.test",
             "https://jobs.example.test/secondary", store.now_iso(), store.now_iso()))
        connection.commit()
        connection.close()
        first_scan = pipeline.build_scan_snapshot([
            source([job()], company=self.company),
            source([job()], source_id=second_source_id, company=self.company),
        ], "2026-08-14T00:00:00Z")
        release1 = self.release(first_scan)
        pipeline.apply_release(release1["release_dir"])
        second_scan = pipeline.build_scan_snapshot([
            source([job(recruit_status="CLOSED")], company=self.company),
            source([job()], source_id=second_source_id, company=self.company),
        ], "2026-08-15T00:00:00Z")
        release2 = self.release(second_scan, previous=release1)
        result = pipeline.apply_release(release2["release_dir"])
        self.assertEqual(result["rows_closed"], 0)
        connection = store.conn()
        self.assertNotEqual(connection.execute(
            "SELECT deadline_status FROM jobs WHERE job_id='job-one'"
        ).fetchone()[0], "OFFICIAL_CLOSED")
        self.assertEqual(connection.execute(
            """SELECT COUNT(*) FROM job_source_occurrences
                WHERE job_id='job-one' AND active=1""").fetchone()[0], 1)
        connection.close()

    def test_manual_approval_is_immutable_idempotent_and_chain_cannot_fork(self):
        scan1 = pipeline.build_scan_snapshot([
            source([job()], company=self.company)], "2026-08-14T00:00:00Z")
        pending = pipeline.create_release(
            scan1, self.release_store,
            {"public_jobs": 48447, "public_companies": 29361},
            mode="MANUAL_APPROVAL",
            gate_config=pipeline.GateConfig(
                closure_absolute=5000, public_drop_absolute=5000,
                new_absolute=5000, updated_absolute=5000,
                failed_source_absolute=100))
        manifest_path = os.path.join(pending["release_dir"], "manifest.json")
        before = Path(manifest_path).read_bytes()
        approved1 = pipeline.approve_release(
            pending["release_dir"], self.release_store,
            approved_at="2026-08-14T01:00:00Z")
        approved2 = pipeline.approve_release(
            pending["release_dir"], self.release_store,
            approved_at="2026-08-14T02:00:00Z")
        self.assertEqual(approved1["manifest"]["release_id"],
                         approved2["manifest"]["release_id"])
        self.assertEqual(before, Path(manifest_path).read_bytes())
        scan2 = pipeline.build_scan_snapshot([
            source([job(requirements="changed")], company=self.company)],
            "2026-08-15T00:00:00Z")
        release2 = self.release(scan2, previous=approved1)
        with self.assertRaisesRegex(pipeline.PipelineError, "RELEASE_CHAIN_FORK"):
            pipeline.create_release(
                pipeline.build_scan_snapshot([
                    source([job(requirements="stale fork")], company=self.company)],
                    "2026-08-16T00:00:00Z"),
                self.release_store,
                {"public_jobs": 48447, "public_companies": 29361},
                previous_release=approved1)
        self.assertEqual(pipeline.discover_next_approved(
            self.release_store, approved1["manifest"]["release_id"]
        )["manifest"]["release_id"], release2["manifest"]["release_id"])

    def test_external_manual_approval_applies_exact_pending_release(self):
        scan = pipeline.build_scan_snapshot([
            source([job("external-approval")], company=self.company)
        ], "2026-08-14T00:00:00Z")
        pending = pipeline.create_release(
            scan, self.release_store,
            {"public_jobs": 48447, "public_companies": 29361},
            mode="MANUAL_APPROVAL", previous_release=self.baseline,
            gate_config=pipeline.GateConfig(
                closure_absolute=5000, public_drop_absolute=5000,
                new_absolute=5000, updated_absolute=5000,
                failed_source_absolute=100))
        release_id = pending["manifest"]["release_id"]
        manifest_path = os.path.join(pending["release_dir"], "manifest.json")
        immutable_manifest = Path(manifest_path).read_bytes()
        approval = {
            "decision": "APPROVED",
            "release_id": release_id,
            "manifest_sha256": pending["manifest_checksum"],
            "scan_id": pending["manifest"]["source_scan_id"],
            "parent_release_id": "",
            "approved_by": "test-operator",
            "approved_at": "2026-08-14T01:00:00Z",
        }
        with self.assertRaisesRegex(
                pipeline.PipelineError, "MANUAL_APPROVAL_ATTESTATION_INVALID"):
            pipeline.apply_release(
                pending["release_dir"], manual_approval={
                    **approval, "manifest_sha256": "0" * 64})
        result = pipeline.apply_release(
            pending["release_dir"], manual_approval=approval,
            applied_by="test-operator")
        self.assertEqual(result["status"], "APPLIED")
        self.assertEqual(result["release_id"], release_id)
        self.assertEqual(
            result["approval_contract"],
            "EXTERNAL_IMMUTABLE_MANUAL_APPROVAL")
        self.assertEqual(Path(manifest_path).read_bytes(), immutable_manifest)
        connection = store.conn()
        ledger = connection.execute(
            "SELECT release_id,manifest_checksum FROM data_release_ledger WHERE release_id=?",
            (release_id,)).fetchone()
        self.assertEqual(ledger["release_id"], release_id)
        self.assertEqual(ledger["manifest_checksum"], pending["manifest_checksum"])
        approval_row = connection.execute(
            "SELECT value FROM system_meta WHERE key=?",
            ("data_release_manual_approval:" + release_id,)).fetchone()
        self.assertIn("external-manual-approval-v1", approval_row["value"])
        connection.close()
        second = pipeline.apply_release(
            pending["release_dir"], manual_approval=approval,
            applied_by="test-operator")
        self.assertEqual(second["status"], "NOOP_ALREADY_APPLIED")

    def test_first_release_requires_explicit_manual_baseline(self):
        isolated = os.path.join(self.temp, "isolated-releases")
        scan = pipeline.build_scan_snapshot([
            source([job()], company=self.company)], "2026-08-14T00:00:00Z")
        with self.assertRaisesRegex(
                pipeline.PipelineError, "PREVIOUS_SUCCESSFUL_SNAPSHOT_REQUIRED"):
            pipeline.create_release(
                scan, isolated,
                {"public_jobs": 48447, "public_companies": 29361}, mode="AUTO")
        with self.assertRaisesRegex(
                pipeline.PipelineError, "BASELINE_REQUIRES_MANUAL_APPROVAL"):
            pipeline.create_release(
                scan, isolated,
                {"public_jobs": 48447, "public_companies": 29361},
                mode="AUTO", bootstrap=True)
        pending = pipeline.create_release(
            scan, isolated,
            {"public_jobs": 48447, "public_companies": 29361},
            mode="MANUAL_APPROVAL", bootstrap=True)
        self.assertEqual(pending["manifest"]["release_kind"], "BASELINE")
        self.assertEqual(pending["manifest"]["new_count"], 0)
        self.assertEqual(pending["manifest"]["unchanged_count"], 1)
        self.assertEqual(
            pending["manifest"]["quality_gate"]["metrics"][
                "projected_public_companies"], 29361)
        approved = pipeline.approve_release(
            pending["release_dir"], isolated,
            approved_at="2026-08-14T01:00:00Z")
        original_store_path, original_config_path = store.DB_PATH, config.DB_PATH
        try:
            store.DB_PATH = os.path.join(self.temp, "empty-baseline-target.sqlite3")
            config.DB_PATH = store.DB_PATH
            store.init_db()
            connection = store.conn()
            pipeline.install_sqlite_release_schema(connection)
            connection.commit()
            connection.close()
            with self.assertRaisesRegex(
                    pipeline.PipelineError, "BASELINE_IDENTITY_NOT_FOUND"):
                pipeline.apply_release(approved["release_dir"], dry_run=True)
        finally:
            store.DB_PATH = original_store_path
            config.DB_PATH = original_config_path

    def test_paused_mode_blocks_scan_release_and_apply(self):
        release = self.release(pipeline.build_scan_snapshot([
            source([job()], company=self.company)], "2026-08-14T00:00:00Z"))
        previous = os.environ.get("JOBRADAR_DATA_UPDATE_MODE")
        os.environ["JOBRADAR_DATA_UPDATE_MODE"] = "PAUSED"
        try:
            with self.assertRaisesRegex(pipeline.PipelineError, "PIPELINE_PAUSED"):
                pipeline.create_release(
                    pipeline.build_scan_snapshot([
                        source([job()], company=self.company)],
                        "2026-08-15T00:00:00Z"),
                    self.release_store,
                    {"public_jobs": 48447, "public_companies": 29361},
                    mode="PAUSED")
            with self.assertRaisesRegex(pipeline.PipelineError, "PIPELINE_PAUSED"):
                pipeline.apply_release(release["release_dir"])
        finally:
            if previous is None:
                os.environ.pop("JOBRADAR_DATA_UPDATE_MODE", None)
            else:
                os.environ["JOBRADAR_DATA_UPDATE_MODE"] = previous

    def test_external_client_scan_uses_existing_governed_employer(self):
        payload = {
            "generated_at": "20260814T000000",
            "sources": {"td1": {
                "status": "ok", "jobs": [job(company=self.company)]}},
        }
        path = os.path.join(self.temp, "trusted-client.json")
        Path(path).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        scan = pipeline.scan_external_snapshot(path, "2026-08-14T00:00:00Z")
        record = scan["sources"][0]["records"][0]
        self.assertEqual(record["company_id"], self.company_id)
        self.assertEqual(record["expected_company"], self.company)
        self.assertNotIn("CANONICAL_EMPLOYER_BINDING_REQUIRED",
                         record["review_reasons"])
        payload["sources"]["td1"]["jobs"][0].update({
            "canonical_employer_id": self.company_id,
            "company": "opt123",
        })
        Path(path).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        conflict_scan = pipeline.scan_external_snapshot(
            path, "2026-08-15T00:00:00Z")
        conflict = conflict_scan["sources"][0]["records"][0]
        self.assertEqual(conflict["company"], self.company)
        self.assertIn("UNSAFE_PUBLIC_COMPANY_NAME", conflict["review_reasons"])
        self.assertIn("HUMAN_GOVERNED_COMPANY_CONFLICT",
                      conflict["review_reasons"])
        connection = store.conn()
        connection.execute(
            """INSERT INTO employer_aliases(
                 alias_id,employer_id,alias_name,alias_type,normalized_alias,
                 confidence,evidence,mapping_status,created_at)
               VALUES(?,?,?,'SOURCE_NAME',?,1,'{}','VERIFIED',?)""",
            ("daily-alias", self.company_id, "Acme招聘", "acme招聘",
             store.now_iso()))
        connection.commit()
        connection.close()
        payload["sources"]["td1"]["jobs"][0].update({
            "canonical_employer_id": self.company_id,
            "company": "Acme招聘",
        })
        Path(path).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        alias_scan = pipeline.scan_external_snapshot(
            path, "2026-08-16T00:00:00Z")
        alias_record = alias_scan["sources"][0]["records"][0]
        self.assertEqual(alias_record["company"], self.company)
        self.assertNotIn("HUMAN_GOVERNED_COMPANY_CONFLICT",
                         alias_record["review_reasons"])


if __name__ == "__main__":
    unittest.main()
