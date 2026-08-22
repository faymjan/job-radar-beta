#!/usr/bin/env python3
"""Read-only PostgreSQL acceptance gate for the P1 governance projection.

The caller must point this script at an explicitly named local ``*_test``
database that has already been migrated and populated by the governance
importer.  The script deliberately performs no writes and refuses any other
host, port, or database name.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from urllib.parse import urlsplit


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))


EXPECTED_SCHEMA = "0030"
EXPECTED_PUBLIC_JOBS = 48_447
EXPECTED_PUBLIC_COMPANIES = 29_173
PENDING_INDUSTRY = "所属行业待确认"
PENDING_LOCATION = "工作地点待确认"
PENDING_NATURE = "待确认"


def _target(url: str):
    parsed = urlsplit(url)
    database = parsed.path.rsplit("/", 1)[-1]
    if parsed.hostname != "127.0.0.1" or parsed.port != 55441:
        raise SystemExit("refusing PostgreSQL target outside 127.0.0.1:55441")
    if "test" not in database.lower():
        raise SystemExit("refusing non-test PostgreSQL database")
    return database


def _assert(condition, message):
    if not condition:
        raise AssertionError(message)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL", ""))
    args = parser.parse_args(argv)
    database_url = str(args.database_url or "").strip()
    database = _target(database_url)
    os.environ.update({
        "DATABASE_BACKEND": "postgresql",
        "DATABASE_URL": database_url,
        "ENABLE_HYBRID_JOB_READ": "1",
    })
    sys.path.insert(0, os.path.join(ROOT, "tests"))
    from postgres_test_guard import PostgreSQLTestTarget

    target = PostgreSQLTestTarget(database_url, "127.0.0.1", 55441, database)
    import db
    import store

    report = {"database": database, "writes": 0}
    connection = store.conn()
    try:
        identity = connection.execute(
            "SELECT current_database() AS database,current_user AS db_user,"
            "inet_server_addr()::text AS server_host,inet_server_port() AS server_port"
        ).fetchone()
        _assert(identity["database"] == database, "database identity mismatch")
        _assert(int(identity["server_port"]) == 55441, "server port mismatch")
        report["identity"] = {
            "database": identity["database"],
            "db_user": identity["db_user"],
            "server_host": identity["server_host"],
            "server_port": int(identity["server_port"]),
        }
        report["db_user"] = identity["db_user"]
        schema = connection.execute(
            "SELECT max(version) AS version FROM schema_migrations"
        ).fetchone()["version"]
        _assert(str(schema) == EXPECTED_SCHEMA, f"schema={schema!r}")
        report["schema"] = str(schema)

        migration_rows = connection.execute(
            "SELECT version,checksum FROM schema_migrations ORDER BY version"
        ).fetchall()
        # The formal registry intentionally skips retired v0008; compare to
        # the current registry rather than assuming contiguous numbering.
        from db.migrations.postgres import MIGRATIONS
        _assert(len(migration_rows) == len(MIGRATIONS), "migration ledger incomplete")
        report["migration_count"] = len(migration_rows)

        status_rows = connection.execute(
            "SELECT field_name,status,source_type,COUNT(*) AS n "
            "FROM governance_facts GROUP BY field_name,status,source_type "
            "ORDER BY field_name,status,source_type"
        ).fetchall()
        report["fact_status_counts"] = [dict(row) for row in status_rows]
        fact_count = int(connection.execute(
            "SELECT COUNT(*) AS n FROM governance_facts"
        ).fetchone()["n"])
        evidence_count = int(connection.execute(
            "SELECT COUNT(*) AS n FROM governance_fact_evidence"
        ).fetchone()["n"])
        _assert(fact_count == 36_989, f"fact_count={fact_count}")
        _assert(evidence_count == fact_count, "evidence/fact count mismatch")
        _assert(int(connection.execute(
            "SELECT COUNT(*) AS n FROM governance_facts "
            "WHERE status='CONFIRMED' AND source_type<>?",
            ("GPT_SEMANTIC_GOVERNANCE",),
        ).fetchone()["n"]) == 0, "confirmed source provenance mismatch")
        report["facts"] = fact_count
        report["evidence"] = evidence_count

        index_rows = connection.execute(
            "SELECT indexname FROM pg_indexes WHERE tablename='governance_facts' "
            "ORDER BY indexname"
        ).fetchall()
        indexes = [row["indexname"] for row in index_rows]
        required_indexes = {
            "governance_facts_pkey",
            "governance_facts_subject_type_subject_id_field_name_key",
            "idx_governance_facts_subject",
            "idx_governance_facts_field_status",
        }
        _assert(required_indexes.issubset(set(indexes)),
                f"missing governance indexes: {sorted(required_indexes - set(indexes))}")
        report["governance_indexes"] = indexes

        # The subject lookup used by every public projection must plan without
        # scanning the 36k-row fact table.  EXPLAIN is read-only.
        plan = connection.execute(
            "EXPLAIN (FORMAT TEXT) SELECT normalized_value FROM governance_facts "
            "WHERE subject_type=? AND subject_id=? AND field_name=? AND status=?",
            ("job", "missing-test-subject", "job_work_location", "CONFIRMED"),
        ).fetchall()
        plan_text = "\n".join(str(row.get("QUERY PLAN") or row[0]) for row in plan)
        report["fact_lookup_plan"] = plan_text.splitlines()
        _assert("Index" in plan_text or "index" in plan_text,
                "governance fact lookup did not use an index")
    finally:
        connection.close()

    started = time.perf_counter()
    public_jobs = store.get_public_opportunity_total(hybrid=True)
    public_companies = store.get_public_company_total(hybrid=True)
    report["public_jobs"] = public_jobs
    report["public_companies"] = public_companies
    _assert(public_jobs == EXPECTED_PUBLIC_JOBS, f"public_jobs={public_jobs}")
    _assert(public_companies == EXPECTED_PUBLIC_COMPANIES,
            f"public_companies={public_companies}")
    report["scope_seconds"] = round(time.perf_counter() - started, 3)

    page1, total1, _, _ = store.search_job_opportunities({}, page=1, page_size=40, hybrid=True)
    page2, total2, _, _ = store.search_job_opportunities({}, page=2, page_size=40, hybrid=True)
    _assert(total1 == total2 == public_jobs, "job total/page mismatch")
    ids1 = [item["job_id"] for item in page1]
    ids2 = [item["job_id"] for item in page2]
    _assert(set(ids1).isdisjoint(ids2), "job page overlap")
    report["pagination"] = {"page1": ids1, "page2": ids2, "overlap": 0}

    confirmed, confirmed_total, _, _ = store.search_job_opportunities(
        {"industry": "人工智能"}, page=1, page_size=50, hybrid=True)
    _assert(all(item["industry_status"] == "CONFIRMED" and
                item["industry"] == "人工智能" for item in confirmed),
            "industry filter returned non-confirmed item")
    pending, pending_total, _, _ = store.search_job_opportunities(
        {"industry": PENDING_INDUSTRY}, page=1, page_size=50, hybrid=True)
    _assert(pending_total > 0 and all(
        item["industry_status"] != "CONFIRMED" and item["industry"] == PENDING_INDUSTRY
        for item in pending), "pending industry projection/filter mismatch")
    locations, location_total, _, _ = store.search_job_opportunities(
        {"location": "上海"}, page=1, page_size=50, hybrid=True)
    _assert(location_total > 0, "location filter unexpectedly empty")
    _assert(all(item["location"] == PENDING_LOCATION or
                item["job_work_location_status"] == "CONFIRMED" for item in locations),
            "location display/status mismatch")
    report["job_filters"] = {
        "industry_confirmed_total": confirmed_total,
        "industry_pending_total": pending_total,
        "shanghai_total": location_total,
    }

    company_page, company_total, _, _ = store.list_companies(
        "p1-governance-readonly", page=1, page_size=40, hybrid=True)
    _assert(company_total == public_companies, "company total/page mismatch")
    company_facets = store.get_company_filter_facets(hybrid=True)
    _assert(PENDING_NATURE in company_facets["companyNatures"],
            "company pending nature bucket missing")
    report["company_filters"] = {
        "total": company_total,
        "pending_nature_bucket": True,
        "facet_natures": company_facets["companyNatures"],
    }
    import public_contracts
    public_company_page = [public_contracts.publicize_record_identifiers(
        public_contracts.sanitize_public_subject_fields(dict(item)))
                           for item in company_page]
    raw_ids = {str(item.get("company_key") or "") for item in company_page}
    serialized = json.dumps(public_company_page, ensure_ascii=False, default=str)
    _assert(not any(value and value in serialized for value in raw_ids),
            "internal company identifier leaked")

    db.close_pool()
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
