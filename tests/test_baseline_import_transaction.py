#!/usr/bin/env python3
"""Rollback and idempotency checks for the batched baseline import path."""

import os
import sys
import tempfile


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")


def main():
    with tempfile.TemporaryDirectory(prefix="jobradar-baseline-tx-") as data_dir:
        os.environ.update({
            "DATABASE_BACKEND": "sqlite",
            "DATABASE_URL": "",
            "JOBRADAR_DATA_DIR": data_dir,
            "SESSION_SECRET": "x" * 24,
            "SIGN_SECRET": "y" * 24,
            "CSRF_SECRET": "z" * 24,
            "SYNC_SECRET": "s" * 24,
        })
        sys.path.insert(0, APP)
        import config
        import store
        import tasks

        store.init_db()
        jobs = [
            {
                "job_id": "tx-job-1", "job_key": "tx-job-1",
                "company": "事务回滚公司", "position": "产品经理",
                "location": "上海", "requirements": "",
                "apply_url": "https://example.test/jobs/1",
                "sources": ["td1"],
            },
            {
                "job_id": "tx-job-2", "job_key": "tx-job-2",
                "company": "事务回滚公司", "position": "工程师",
                "location": "北京", "requirements": "",
                "apply_url": "https://example.test/jobs/2",
                "sources": ["td4"],
            },
        ]

        initial_generation = store.get_catalog_data_generation()
        original_upsert_job = store.upsert_job
        calls = {"jobs": 0}

        def fail_job_batch(*args, **kwargs):
            calls["jobs"] += 1
            if calls["jobs"] == 2:
                raise RuntimeError("injected baseline job failure")
            return original_upsert_job(*args, **kwargs)

        store.upsert_job = fail_job_batch
        try:
            try:
                store.import_baseline_jobs(jobs)
            except RuntimeError as exc:
                assert str(exc) == "injected baseline job failure"
            else:
                raise AssertionError("injected job failure was not raised")
        finally:
            store.upsert_job = original_upsert_job

        connection = store.conn()
        assert connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM job_source_occurrences").fetchone()[0] == 0
        connection.close()
        assert store.get_catalog_data_generation() == initial_generation

        first = store.import_baseline_jobs(jobs)
        assert first == (2, 0), first
        connection = store.conn()
        fields = dict(connection.execute(
            "SELECT company,position,apply_url FROM jobs WHERE job_id=?",
            ("tx-job-1",)).fetchone())
        connection.close()
        assert fields == {
            "company": "事务回滚公司",
            "position": "产品经理",
            "apply_url": "https://example.test/jobs/1",
        }, fields
        changed_generation = store.get_catalog_data_generation()
        assert changed_generation != initial_generation

        second = store.import_baseline_jobs(jobs)
        assert second == (0, 2), second
        assert store.get_catalog_data_generation() == changed_generation

        original_occurrence = store.upsert_source_occurrence
        calls = {"occurrences": 0}

        def fail_occurrence_batch(*args, **kwargs):
            calls["occurrences"] += 1
            if calls["occurrences"] == 2:
                raise RuntimeError("injected occurrence failure")
            return original_occurrence(*args, **kwargs)

        store.upsert_source_occurrence = fail_occurrence_batch
        try:
            try:
                tasks._import_baseline_source_occurrences(jobs)
            except RuntimeError as exc:
                assert str(exc) == "injected occurrence failure"
            else:
                raise AssertionError("injected occurrence failure was not raised")
        finally:
            store.upsert_source_occurrence = original_occurrence

        connection = store.conn()
        assert connection.execute(
            "SELECT COUNT(*) FROM job_source_occurrences").fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM source_status").fetchone()[0] == 0
        connection.close()
        assert store.get_catalog_data_generation() == changed_generation

        tasks._import_baseline_source_occurrences(jobs)
        connection = store.conn()
        assert connection.execute(
            "SELECT COUNT(*) FROM job_source_occurrences").fetchone()[0] == 2
        assert connection.execute(
            "SELECT COUNT(*) FROM source_status WHERE state='baseline_loaded'"
        ).fetchone()[0] == len(config.SOURCES)
        connection.close()

        tasks._import_baseline_source_occurrences(jobs)
        connection = store.conn()
        assert connection.execute(
            "SELECT COUNT(*) FROM job_source_occurrences").fetchone()[0] == 2
        connection.close()
        assert store.get_catalog_data_generation() == changed_generation

    print("baseline import transaction rollback/idempotency: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
