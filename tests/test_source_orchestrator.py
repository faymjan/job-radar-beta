# -*- coding: utf-8 -*-
"""Registry-first scheduling, adapter dispatch and stable re-poll regression."""
import json
import os
import shutil
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="jrb_orchestrator_")
os.environ.update({
    "DATABASE_BACKEND": "sqlite",
    "DATABASE_URL": "",
    "SESSION_SECRET": "x" * 24,
    "SIGN_SECRET": "y" * 24,
    "CSRF_SECRET": "z" * 24,
    "SYNC_SECRET": "s" * 24,
    "JOBRADAR_DATA_DIR": TMP,
})
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))

import source_orchestrator
import store


def main():
    try:
        store.init_db()
        seed_path = os.path.join(TMP, "seed.json")
        with open(seed_path, "w", encoding="utf-8") as handle:
            json.dump({"feeds": [{
                "id": "demo",
                "provider": "greenhouse",
                "board": "demo",
                "company": "Demo Technology",
                "industry": "Enterprise Software",
                "companyNature": "Foreign Enterprise",
                "evidenceUrl": "https://boards.greenhouse.io/demo",
            }]}, handle)
        status, _ = store.upsert_company_source({
            "source_id": "ats:teamtailor:pending",
            "company_name": "Pending Adapter Company",
            "company_domain": "jobs.teamtailor.com",
            "careers_url": "https://jobs.teamtailor.com/pending",
            "ats_type": "teamtailor",
            "tenant_key": "pending",
            "discovery_source": "test",
            "review_status": "verified",
        })
        assert status == "ok"

        def fetcher(_url, _feed=None):
            return {"jobs": [{
                "id": 101,
                "title": "Backend Engineer",
                "location": {"name": "Shanghai"},
                "content": "Build public APIs.",
                "absolute_url": "https://boards.greenhouse.io/demo/jobs/101",
            }]}

        first = source_orchestrator.monitor_company_sources(
            seed_path=seed_path, fetcher=fetcher, attempts=1,
            max_workers=2, rate_interval=0, backoff=0, normalize=False)
        assert first["eligible"] == 2, first
        assert first["checked"] == 1 and first["healthy"] == 1, first
        assert first["adapterPending"] == 1 and first["new"] == 1, first
        assert store.get_job_catalog_stats()["directJobs"] == 1

        second = source_orchestrator.monitor_company_sources(
            seed_path=seed_path, fetcher=fetcher, attempts=1,
            max_workers=2, rate_interval=0, backoff=0, normalize=False)
        assert second["new"] == 0 and second["changed"] == 0, second
        rows = {
            row["source_id"]: row
            for row in store.get_company_source_registry_rows(include_pending=True)
        }
        assert rows["ats:greenhouse:demo"]["processing_status"] == "ready"
        assert rows["ats:greenhouse:demo"]["next_poll_at"]
        assert rows["ats:teamtailor:pending"]["health_status"] == "adapter_pending"
        assert rows["ats:teamtailor:pending"]["consecutive_failures"] == 0
        runs = store.list_company_source_sync_runs("ats:greenhouse:demo")
        assert runs[0]["adapter_type"] == "greenhouse"
        assert runs[0]["trigger_kind"] == "scheduler"

        original_sync_feed = source_orchestrator.ats_sources.sync_feed
        try:
            source_orchestrator.ats_sources.sync_feed = (
                lambda *_args, **_kwargs: (_ for _ in ()).throw(
                    RuntimeError("unexpected adapter failure")))
            isolated = source_orchestrator.monitor_company_sources(
                seed_path=seed_path, source_ids=["ats:greenhouse:demo"],
                fetcher=fetcher, attempts=1, max_workers=1,
                rate_interval=0, backoff=0, normalize=False, dry_run=True)
            assert isolated["failed"] == 1
            assert isolated["sources"][0]["detail"] == "unexpected adapter failure"
        finally:
            source_orchestrator.ats_sources.sync_feed = original_sync_feed
        print("[OK] 注册表统一调度、待适配状态、幂等轮询和持久重试字段通过")
        return 0
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
