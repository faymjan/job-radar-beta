# -*- coding: utf-8 -*-
"""Non-destructive company-level source migration regression."""
import os
import shutil
import sys
import tempfile


TMP = tempfile.mkdtemp(prefix="jrb_source_migration_")
os.environ.update({
    "DATABASE_BACKEND": "sqlite",
    "DATABASE_URL": "",
    "SESSION_SECRET": "x" * 24,
    "SIGN_SECRET": "y" * 24,
    "CSRF_SECRET": "z" * 24,
    "SYNC_SECRET": "s" * 24,
    "JOBRADAR_DATA_DIR": TMP,
    "ENABLE_OFFICIAL_PRIMARY_SWITCH": "1",
})
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))

import source_migration
import store


def _job(index, company="Acme Migration", source_id="td1"):
    return {
        "job_id": f"legacy-{index}",
        "source_job_id": f"official-{index}",
        "source_job_key": f"official-{index}",
        "company": company,
        "position": f"Software Engineer {index}",
        "location": "Shanghai",
        "industry": "Software",
        "company_nature": "Private",
        "requirements": "Build and operate reliable services.",
        "apply_url": f"https://jobs.example.com/acme/{index}",
        "sources": [source_id],
        "record_kind": "atomic",
    }


def _success():
    return {
        "outcome": "COMPLETE_SUCCESS",
        "complete": True,
        "pageCount": 1,
        "expectedPageCount": 1,
        "detailTotal": 0,
        "detailSucceeded": 0,
        "detailFailed": 0,
    }


def _counts(*tables):
    c = store.conn()
    result = {
        table: c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        for table in tables
    }
    c.close()
    return result


def main():
    try:
        store.init_db()
        ts = store.now_iso()
        dry_company = store.company_key("Dry Run Company")
        c = store.conn()
        c.execute(
            """INSERT INTO company_source_assets(
                 company_id,company_name,official_source_status,detected_ats_type,
                 tenant_key,best_evidence_url,best_evidence_domain,
                 current_open_job_count,refreshed_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (dry_company, "Dry Run Company", "verified", "greenhouse",
             "dry-run-company", "https://boards.greenhouse.io/dry-run-company",
             "dry-run.example", 20, ts),
        )
        c.commit()
        c.close()
        before_dry = _counts("company_source_registry", "company_source_migrations")
        dry_plan = source_migration.seed_first_shadow_batch(
            limit=1, actor_user_id="test", dry_run=True)
        after_dry = _counts("company_source_registry", "company_source_migrations")
        assert dry_plan["selected"] == 1 and dry_plan["readySources"] == 1
        assert before_dry == after_dry, (before_dry, after_dry)

        company = "Acme Migration"
        company_id = store.company_key(company)
        source_id = "ats:greenhouse:acme-migration"
        status, _ = store.upsert_company_source({
            "source_id": source_id,
            "company_id": company_id,
            "company_name": company,
            "company_domain": "jobs.example.com",
            "careers_url": "https://boards.greenhouse.io/acme-migration",
            "ats_type": "greenhouse",
            "tenant_key": "acme-migration",
            "discovery_source": "test",
            "review_status": "verified",
        })
        assert status == "ok"

        legacy_jobs = [_job(index) for index in range(10)]
        for job in legacy_jobs:
            store.upsert_job(job, source_records={"td1": job})
        protected_before = _counts(
            "jobs", "job_source_records", "job_source_occurrences")
        enrollment = source_migration.enroll_company(
            company_id, company, source_id, actor_user_id="test")
        assert enrollment["migration"]["migration_state"] == "SHADOW_SYNC"
        protected_after = _counts(
            "jobs", "job_source_records", "job_source_occurrences")
        assert protected_before == protected_after

        timeout = source_migration.record_shadow_failure(
            source_id, TimeoutError("request timed out"), company_id)
        assert timeout["outcome"] == "TIMEOUT"
        empty = source_migration.record_shadow_snapshot(
            source_id, [], _success(), company_id)
        assert empty["outcome"] == "EMPTY_RESULT_ANOMALY"
        partial = source_migration.record_shadow_snapshot(
            source_id, legacy_jobs, {
                **_success(), "pageCount": 1, "expectedPageCount": 2,
            }, company_id)
        assert partial["outcome"] == "PARTIAL_RESULT"
        schema_changed = source_migration.record_shadow_snapshot(
            source_id, [], {
                "outcome": "SCHEMA_CHANGED", "complete": False,
                "errorCode": "schema_changed",
            }, company_id)
        assert schema_changed["outcome"] == "SCHEMA_CHANGED"
        parser_failed = source_migration.record_shadow_failure(
            source_id, ValueError("invalid payload"), company_id)
        assert parser_failed["outcome"] == "PARSER_FAILED"
        blocked = source_migration.record_shadow_failure(
            source_id, PermissionError("blocked"), company_id)
        assert blocked["outcome"] == "BLOCKED"
        assert _counts("jobs") == {"jobs": 10}

        first = source_migration.record_shadow_snapshot(
            source_id, legacy_jobs, _success(), company_id)
        second = source_migration.record_shadow_snapshot(
            source_id, legacy_jobs, _success(), company_id)
        assert first["snapshotId"] != second["snapshotId"]
        sharp_drop = source_migration.record_shadow_snapshot(
            source_id, legacy_jobs[:5], _success(), company_id)
        assert sharp_drop["outcome"] == "PARTIAL_RESULT"

        for _ in range(3):
            accepted = source_migration.record_shadow_snapshot(
                source_id, legacy_jobs, _success(), company_id)
            assert accepted["outcome"] == "COMPLETE_SUCCESS"
        ready = source_migration.readiness(company_id)
        assert ready["eligible"] is True, ready
        transition, migration = source_migration.transition_company(
            company_id, "READY_TO_SWITCH", "superadmin", "reviewed",
            expected_version=enrollment["migration"]["state_version"])
        assert transition == "ok", (transition, migration)

        official_only = {
            **_job(99, source_id=source_id),
            "job_id": "official-only-99",
            "source_job_id": "official-only-99",
            "source_job_key": "official-only-99",
            "apply_url": "https://jobs.example.com/acme/official-only-99",
        }
        final_jobs = [*legacy_jobs, official_only]
        for _ in range(3):
            accepted = source_migration.record_shadow_snapshot(
                source_id, final_jobs, _success(), company_id)
            assert accepted["outcome"] == "COMPLETE_SUCCESS"
        current = source_migration.get_company_migration(company_id)
        transition, migration = source_migration.transition_company(
            company_id, "OFFICIAL_PRIMARY", "superadmin", "manual approval",
            expected_version=current["state_version"], manual_confirm=True)
        assert transition == "ok", (transition, migration)
        assert store.get_job("official-only-99") is not None
        assert store.get_job_opportunity_target("official-only-99") is not None

        remaining = final_jobs[1:]
        for attempt in range(3):
            snapshot = source_migration.record_shadow_snapshot(
                source_id, remaining, _success(), company_id)
            reconcile = store.reconcile_company_source_occurrences(
                source_id,
                {job["source_job_key"] for job in remaining},
                sync_outcome=snapshot["outcome"],
                snapshot_id=snapshot["snapshotId"],
                company_id=company_id,
            )
            if attempt < 2:
                assert reconcile["closed"] == 0
        assert reconcile["closed"] == 1
        assert store.get_job("legacy-0")["deadline_status"] == "OFFICIAL_CLOSED"

        current = source_migration.get_company_migration(company_id)
        rollback, migration = source_migration.rollback_company(
            company_id, "superadmin", target_state="LEGACY_ONLY",
            reason="fault drill", expected_version=current["state_version"])
        assert rollback == "ok", (rollback, migration)
        assert migration["migration_state"] == "LEGACY_ONLY"
        assert migration["rollback"]["deletedJobs"] == 0
        assert store.get_job("legacy-0")["deadline_status"] != "OFFICIAL_CLOSED"
        assert store.get_job("official-only-99") is not None
        assert store.get_job_opportunity_target("official-only-99") is None

        provenance = store.backfill_legacy_source_provenance({
            "td1": {"title": "2027届校招信息汇总表",
                    "url": "https://docs.qq.com/example"},
        })
        assert provenance["versionsInserted"] >= 10
        c = store.conn()
        traced = c.execute(
            """SELECT COUNT(*) FROM job_source_records
                WHERE source_id='td1' AND import_batch_id<>''
                  AND source_filename<>'' AND source_row_number IS NOT NULL
                  AND imported_at<>'' AND raw_json<>''"""
        ).fetchone()[0]
        history = c.execute(
            """SELECT COUNT(*) FROM spreadsheet_source_record_versions
                WHERE source_id='td1'"""
        ).fetchone()[0]
        c.close()
        assert traced == 10 and history == 10
        print("[OK] 双轨影子同步、异常保护、人工切换、三次缺失关闭、无删除回滚和来源溯源通过")
        return 0
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
