#!/usr/bin/env python3
"""Regression for volume checks using the pre-write occurrence baseline."""

import os
import shutil
import sys
import tempfile


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")


def main():
    data_dir = tempfile.mkdtemp(prefix="jobradar_prewrite_baseline_test_")
    os.environ.update({
        "DATABASE_BACKEND": "sqlite",
        "DATABASE_URL": "",
        "JOBRADAR_DATA_DIR": data_dir,
        "SESSION_SECRET": "prewrite-session-secret",
        "SIGN_SECRET": "prewrite-sign-secret",
        "CSRF_SECRET": "prewrite-csrf-secret",
        "SYNC_SECRET": "prewrite-sync-secret",
        "SECURE_COOKIE": "0",
    })
    sys.path.insert(0, APP)
    import store
    import tasks

    try:
        store.init_db()
        job_id = "prewrite-baseline-job"
        store.upsert_job({
            "job_id": job_id,
            "company": "预写基线测试公司",
            "position": "数据工程师",
            "location": "上海",
            "requirements": "负责数据平台",
            "apply_url": "https://example.test/jobs/prewrite",
            "deadline_status": "UNKNOWN",
            "sources": ["xiaolin"],
        })
        for index in range(10):
            store.upsert_source_occurrence(
                "xiaolin", f"xiaolin:old:{index}", job_id,
                snapshot_at="2026-07-29T01:00:00+08:00")
        prewrite_baseline = store.count_source_occurrences(
            "xiaolin", active=True)

        current_keys = set()
        for index in range(14):
            key = f"xiaolin:new:{index}"
            current_keys.add(key)
            store.upsert_source_occurrence(
                "xiaolin", key, job_id,
                snapshot_at="2026-07-29T02:00:00+08:00")
        assert store.count_source_occurrences("xiaolin", active=True) == 24

        result = tasks._finalize_ok_source(
            "xiaolin", 14, current_keys, "complete-capture", False,
            "live_ok", absence_eligible=False,
            absence_reasons=("monitor_lkg_protection",),
            baseline_count=prewrite_baseline,
        )
        assert result == "live_ok", result
        status = next(
            row for row in store.get_source_statuses()
            if row["source_id"] == "xiaolin"
        )
        assert status["state"] == "live_ok", status
        assert status["job_count"] == 14, status
        assert store.count_source_occurrences("xiaolin", active=True) == 24
        print("pre-write drop baseline: PASS")
        return 0
    finally:
        shutil.rmtree(data_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
