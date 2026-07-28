#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 phase1_baseline.json (供 validator --baseline 参数使用)."""
import os, sys, json, datetime
sys.path.insert(0, "/Users/faymeg/Projects/job-radar-beta-phase1-data/app")
os.environ["DATABASE_URL"] = "postgresql://faymeg@127.0.0.1:55441/jobradar_phase1_release_data_test"
os.environ["DATABASE_BACKEND"] = "postgresql"

import store

# source_status 基线
rows = store.query("SELECT source_id, state, capability, last_success_at, "
                   "last_successful_snapshot_at, consecutive_failures, job_count, snapshot_tag "
                   "FROM source_status")
source_status = {}
for r in rows:
    source_status[r["source_id"]] = {
        "state": r["state"],
        "capability": r["capability"],
        "last_success_at": r["last_success_at"],
        "last_successful_snapshot_at": r["last_successful_snapshot_at"],
        "consecutive_failures": r["consecutive_failures"],
        "job_count": r["job_count"],
        "snapshot_tag": r["snapshot_tag"],
    }

# 全局基线
global_baseline = {
    "jobs": store.query("SELECT count(*) AS c FROM jobs")[0]["c"],
    "job_source_records": store.query("SELECT count(*) AS c FROM job_source_records")[0]["c"],
    "employer_entities": store.query("SELECT count(*) AS c FROM employer_entities")[0]["c"],
    "fusion_canonical_jobs": store.query("SELECT count(*) AS c FROM fusion_canonical_jobs")[0]["c"],
    "company_public_summaries": store.query("SELECT count(*) AS c FROM company_public_summaries")[0]["c"],
    "users": store.query("SELECT count(*) AS c FROM users")[0]["c"],
    "source_status": store.query("SELECT count(*) AS c FROM source_status")[0]["c"],
    "sync_nonces": store.query("SELECT count(*) AS c FROM sync_nonces")[0]["c"],
    "source_import_batches": store.query("SELECT count(*) AS c FROM source_import_batches")[0]["c"],
    "job_source_occurrences": store.query("SELECT count(*) AS c FROM job_source_occurrences")[0]["c"],
}

# 各来源 job_source_records 行数
source_rows = {}
for r in store.query("SELECT source_id, count(*) AS c FROM job_source_records GROUP BY source_id"):
    source_rows[r["source_id"]] = r["c"]

baseline = {
    "captured_at": datetime.datetime.now().isoformat(),
    "database": "jobradar_phase1_release_data_test",
    "source_status": source_status,
    "source_rows": source_rows,
    "global": global_baseline,
}

out = "/Users/faymeg/Projects/job-radar-beta-phase1-data/scripts/phase1/phase1_baseline.json"
with open(out, "w", encoding="utf-8") as f:
    json.dump(baseline, f, ensure_ascii=False, indent=2)
print(f"[baseline] JSON written: {out}")
print(f"[baseline] source_status count: {len(source_status)}")
print(f"[baseline] global: {global_baseline}")
