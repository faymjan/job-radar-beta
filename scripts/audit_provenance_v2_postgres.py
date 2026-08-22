#!/usr/bin/env python3
"""Read-only PostgreSQL v0030/provenance query gate for an isolated *_test DB."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "tests"))


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--database-url", required=True)
    args = parser.parse_args(argv)
    database = args.database_url.rsplit("/", 1)[-1].split("?", 1)[0]
    if "test" not in database.lower() or "127.0.0.1:55441" not in args.database_url:
        raise SystemExit("refusing non-local test database")
    os.environ.update({"DATABASE_BACKEND": "postgresql", "DATABASE_URL": args.database_url,
                       "ENABLE_HYBRID_JOB_READ": "1", "JOBRADAR_DATA_DIR": "/tmp/jobradar-provenance-v2-pg"})
    import store
    connection = store.conn()
    try:
        identity = connection.execute("SELECT current_database() AS database,current_user AS db_user,inet_server_port() AS port").fetchone()
        schema = str(connection.execute("SELECT max(version) AS version FROM schema_migrations").fetchone()["version"])
        indexes = [row["indexname"] for row in connection.execute(
            "SELECT indexname FROM pg_indexes WHERE tablename='governance_facts' ORDER BY indexname").fetchall()]
        plan = connection.execute(
            "EXPLAIN (FORMAT TEXT) SELECT normalized_value FROM governance_facts WHERE subject_type=? AND subject_id=? AND field_name=? AND status=?",
            ("job", "missing-test-subject", "job_work_location", "CONFIRMED")).fetchall()
        plan_text = "\n".join(str(row.get("QUERY PLAN") or row[0]) for row in plan)
        facts = int(connection.execute("SELECT COUNT(*) AS n FROM governance_facts").fetchone()["n"])
        evidence = int(connection.execute("SELECT COUNT(*) AS n FROM governance_fact_evidence").fetchone()["n"])
    finally:
        connection.close()
    public_jobs = store.get_public_opportunity_total(hybrid=True)
    public_companies = store.get_public_company_total(hybrid=True)
    page1, total1, _, _ = store.search_job_opportunities({}, page=1, page_size=40, hybrid=True)
    page2, total2, _, _ = store.search_job_opportunities({}, page=2, page_size=40, hybrid=True)
    shanghai, shanghai_total, _, _ = store.search_job_opportunities({"location": "上海"}, page=1, page_size=40, hybrid=True)
    report = {
        "database": identity["database"], "db_user": identity["db_user"], "port": int(identity["port"]),
        "schema": schema, "facts": facts, "evidence": evidence, "fact_evidence_equal": facts == evidence,
        "required_indexes": {name: name in indexes for name in ["governance_facts_pkey", "governance_facts_subject_type_subject_id_field_name_key", "idx_governance_facts_subject", "idx_governance_facts_field_status"]},
        "index_plan_uses_index": "Index" in plan_text or "index" in plan_text,
        "fact_lookup_plan": plan_text.splitlines(), "public_jobs": public_jobs, "public_companies": public_companies,
        "page_totals_equal": total1 == total2 == public_jobs, "page_overlap": len(set(x["job_id"] for x in page1) & set(x["job_id"] for x in page2)),
        "shanghai_total": shanghai_total,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if schema == "0030" and report["fact_evidence_equal"] and report["index_plan_uses_index"] and all(report["required_indexes"].values()) and report["page_totals_equal"] and report["page_overlap"] == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
