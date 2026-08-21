#!/usr/bin/env python3
"""Focused regression checks for the public job/company visibility contract."""

import csv
import os
import shutil
import sys
import tempfile


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")


def main():
    data_dir = tempfile.mkdtemp(prefix="jobradar_visibility_")
    os.environ.update({
        "DATABASE_BACKEND": "sqlite",
        "DATABASE_URL": "",
        "JOBRADAR_DATA_DIR": data_dir,
        "SESSION_SECRET": "visibility-session-secret",
        "SIGN_SECRET": "visibility-sign-secret",
        "CSRF_SECRET": "visibility-csrf-secret",
        "SYNC_SECRET": "visibility-sync-secret",
        "SECURE_COOKIE": "0",
        "ENABLE_HYBRID_JOB_READ": "1",
    })
    sys.path.insert(0, APP)
    import config
    import beta_readiness_backfill
    import company_public_quality
    import store
    import tasks

    try:
        store.init_db()
        now = store.now_iso()
        company_with_jobs = "可见性测试公司A"
        company_without_jobs = "可见性测试公司B"
        connection = store.conn()
        for employer_id, name, public_tier in (
                (store.company_key(company_with_jobs), company_with_jobs, "B"),
                (store.company_key(company_without_jobs), company_without_jobs, "Q")):
            connection.execute(
                """INSERT INTO employer_entities(
                     employer_id,canonical_name,public_tier,
                     public_tier_rule_version,created_at,updated_at)
                   VALUES(?,?,?,?,?,?) ON CONFLICT(employer_id) DO NOTHING""",
                (employer_id, name, public_tier,
                 company_public_quality.TIER_RULE_VERSION, now, now),
            )
        connection.commit()
        connection.close()

        job_id = "visibility-job-a"
        assert store.upsert_job({
            "job_id": job_id,
            "company": company_with_jobs,
            "position": "软件工程师",
            "location": "上海",
            "industry": "科技",
            "requirements": "",
            "apply_url": "",
            "deadline_status": "UNKNOWN",
            "sources": ["visibility-source"],
        }) == "new"
        connection = store.conn()
        beta_readiness_backfill.backfill(connection, execute=True, now=now)
        connection.close()

        first_stats, first_freshness = store.get_cached_job_catalog_stats()
        second_stats, second_freshness = store.get_cached_job_catalog_stats()
        assert first_stats == second_stats
        assert first_freshness["cached"] is False
        assert second_freshness["cached"] is True
        assert store.upsert_job({
            "job_id": job_id,
            "company": company_with_jobs,
            "position": "软件工程师",
            "location": "上海",
            "industry": "科技",
            "requirements": "负责软件研发",
            "apply_url": "",
            "deadline_status": "UNKNOWN",
            "sources": ["visibility-source"],
        }) == "changed"
        refreshed_stats, refreshed_freshness = store.get_cached_job_catalog_stats()
        assert refreshed_stats["visibleRows"] == first_stats["visibleRows"]
        assert refreshed_freshness["cached"] is False
        assert refreshed_freshness["generation"] != first_freshness["generation"]

        # Page responses may use a clearly marked stale value but must never
        # rebuild an aggregate while the user is waiting to paginate.
        store.bump_catalog_data_generation()
        stale_stats, stale_freshness = store.peek_cached_job_catalog_stats()
        assert stale_stats == refreshed_stats
        assert stale_freshness["stale"] is True
        assert stale_freshness["generation"] != stale_freshness["sourceGeneration"]

        all_companies, all_total, _, _ = store.list_companies(
            "visibility-user", page=1, page_size=50, status="all")
        assert all_total == 1, all_total
        assert {row["company_key"] for row in all_companies} == {
            store.company_key(company_with_jobs)}
        inactive, inactive_total, _, _ = store.list_companies(
            "visibility-user", page=1, page_size=50, status="inactive")
        # UNKNOWN deadline rows remain public, but are not promoted into the
        # explicit active-status filter until the source provides an active
        # status.  public_job_count and active_job_count are separate facts.
        assert inactive_total == 1
        assert inactive[0]["public_job_count"] == 1
        active, active_total, _, _ = store.list_companies(
            "visibility-user", page=1, page_size=50, status="active")
        assert active_total == 0 and active == []
        stats = store.get_company_catalog_stats()
        assert stats == {
            "total_employers": 1,
            "with_visible_jobs": 1,
            "with_active_jobs": 0,
            "without_active_jobs": 1,
            "without_any_jobs": 0,
            "canonical_total": 2,
            "identity_ready_total": 2,
            "company_location_ready_total": 0,
            "recruitment_region_ready_total": 1,
            "zero_job_location_ready_total": 0,
            "beta_public_total": 1,
            "location_pending_total": 2,
            "public_display_ready_total": 1,
            "strict_governance_ready_total": 0,
            "public_ready_total": 0,
            "public_quality_enforced": False,
            "public_company_total": 1,
            "high_quality_company_total": 1,
            "tier_a_total": 0,
            "tier_b_total": 1,
            "tier_c_total": 0,
            "tier_q_total": 1,
        }, stats
        empty_company = store.get_company_catalog(
            "visibility-user", store.company_key(company_without_jobs))
        assert empty_company is None

        rows, total, _, _ = store.search_job_opportunities({}, 1, 50)
        assert total == 1 and rows[0]["job_id"] == job_id
        assert rows[0]["needs_information"] is not None
        assert rows[0]["qualification_unknown"] == 1
        assert rows[0]["status_unknown"] == 1

        # Page totals are computed before LIMIT/OFFSET. Neither the job catalog
        # nor the employer catalog may stop at the historic 1,000/3,000 marks.
        connection = store.conn()
        connection.executemany(
            """INSERT INTO jobs(
                 job_id,company,position,location,requirements,apply_url,
                 deadline_status,record_kind,sources,first_seen_at,last_change_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            [
                (f"visibility-bulk-job-{index:04d}", company_with_jobs,
                 "软件工程师", "", "", "", "UNKNOWN",
                 "atomic", "[]", now, now)
                for index in range(1005)
            ],
        )
        connection.executemany(
            """INSERT INTO employer_entities(
                 employer_id,canonical_name,company_location,
                 company_location_type,company_location_source,public_tier,
                 public_tier_rule_version,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            [
                (store.company_key(f"批量用人单位 {index:04d}"),
                 f"批量用人单位 {index:04d}", "上海市", "HEADQUARTERS",
                 "manual:visibility-test", "C",
                 company_public_quality.TIER_RULE_VERSION, now, now)
                for index in range(3000)
            ],
        )
        connection.commit()
        connection.close()

        later_jobs, all_job_total, _, _ = store.search_job_opportunities(
            {}, 26, 40)
        assert all_job_total == 1006 and len(later_jobs) == 6, (
            all_job_total, len(later_jobs))
        assert store.search_job_opportunities({}, 1, 20)[1] == all_job_total
        later_companies, all_company_total, _, _ = store.list_companies(
            "visibility-user", page=76, page_size=40, status="all")
        assert all_company_total == 3001 and len(later_companies) == 1, (
            all_company_total, len(later_companies))
        assert store.list_companies(
            "visibility-user", page=1, page_size=20, status="active")[1] == 0
        assert store.list_companies(
            "visibility-user", page=1, page_size=20, status="inactive")[1] == 3001

        ledger = store.get_job_visibility_ledger()
        assert ledger["gap"] == 0, ledger
        assert ledger["databaseRelatedRecords"] == ledger["reconciledTotal"]
        assert set(ledger["excludedByReason"]) == {
            "SPLIT_INTO_OPENINGS", "MIGRATION_STATE_HIDDEN",
            "NOT_A_SINGLE_JOB", "POSSIBLE_SPLIT_PENDING_REVIEW",
            "DUPLICATE_CONFIRMED",
        }
        assert not {"quality_issue", "not_ready", "other", "unknown"}.intersection(
            {key.lower() for key in ledger["excludedByReason"]})

        # Only an explicitly allow-listed, fully proven snapshot may advance
        # absence streaks. Replaying one snapshot id is idempotent.
        config.SOURCE_ABSENCE_MEANS_INACTIVE = frozenset({
            "visibility-source", "td1"})
        source_key = "visibility-source:visibility-job-a"
        store.upsert_source_occurrence("visibility-source", source_key, job_id,
                                       snapshot_at="2026-07-26T00:00:00+08:00")
        assert not tasks.source_snapshot_absence_eligibility(
            "visibility-source", {"status": "ok"}, "FULL_SNAPSHOT")[0]
        proven = {"status": "complete_success", "is_complete": True,
                  "schema_parse_success": True, "row_count_valid": True,
                  "authorization_valid": True}
        assert tasks.source_snapshot_absence_eligibility(
            "visibility-source", proven, "FULL_SNAPSHOT")[0]
        for unsafe in (
            dict(proven, status="login_failed", authorization_valid=False),
            dict(proven, status="verification_code_failed", authorization_valid=False),
            dict(proven, is_complete=False),
            dict(proven, schema_parse_success=False),
            dict(proven, row_count_valid=False),
        ):
            assert not tasks.source_snapshot_absence_eligibility(
                "td1", unsafe, "FULL_SNAPSHOT")[0], unsafe
        assert not tasks.source_snapshot_absence_eligibility(
            "td1", proven, "INCREMENTAL")[0]
        for snapshot_id, expected_deactivated in (("s1", 0), ("s1", 0),
                                                   ("s2", 0), ("s3", 1)):
            result = store.reconcile_source_occurrence_absences(
                "visibility-source", set(), snapshot_id=snapshot_id, threshold=3)
            assert len(result["deactivated"]) == expected_deactivated, result
        connection = store.conn()
        row = connection.execute(
            "SELECT active FROM job_source_occurrences WHERE source_id=? AND source_job_key=?",
            ("visibility-source", source_key),
        ).fetchone()
        assert row["active"] == 0
        connection.close()
        store.upsert_source_occurrence("visibility-source", source_key, job_id,
                                       snapshot_at="2026-07-26T01:00:00+08:00")
        connection = store.conn()
        streak = connection.execute(
            "SELECT consecutive_complete_absences FROM source_job_absence_streaks WHERE source_id=? AND source_job_key=?",
            ("visibility-source", source_key),
        ).fetchone()
        assert streak["consecutive_complete_absences"] == 0
        connection.close()

        # Empty and sharply reduced full snapshots preserve last known good
        # occurrence rows instead of advancing absence or deleting data.
        assert tasks._finalize_ok_source(
            "visibility-source", 0, set(), "empty-snapshot", False,
            "live_ok", absence_eligible=True) == "empty_suspicious"
        assert store.count_source_occurrences("visibility-source", active=True) == 1
        for index in range(20):
            store.upsert_source_occurrence(
                "visibility-drop", f"visibility-drop:{index}", job_id,
                snapshot_at="2026-07-26T02:00:00+08:00")
        assert tasks._finalize_ok_source(
            "visibility-drop", 1, {"visibility-drop:0"}, "drop-snapshot",
            False, "live_ok", absence_eligible=True) == "quarantine"
        assert store.count_source_occurrences("visibility-drop", active=True) == 20

        report_path = os.path.join(
            ROOT, "reports", "occurrence_deactivation_992.csv")
        with open(report_path, encoding="utf-8-sig", newline="") as handle:
            audited = list(csv.DictReader(handle))
        assert len(audited) == 992
        assert sum(
            row["classification"] == "CONFIRMED_ALREADY_ENDED"
            for row in audited) == 31
        assert sum(
            row["classification"] == "STILL_ACTIVE_IN_OTHER_SOURCE"
            for row in audited) == 169
        assert sum(
            row["classification"] == "SOURCE_INCOMPLETE_CANNOT_DEACTIVATE"
            for row in audited) == 792
        print("visibility rules: PASS")
        return 0
    finally:
        shutil.rmtree(data_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
