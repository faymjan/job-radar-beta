#!/usr/bin/env python3
"""Read-only business-count and real-query performance validation."""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
sys.path.insert(0, APP)

import db
import hybrid_jobs
import store


def scalar(connection, sql, params=()):
    return int(connection.execute(sql, params).fetchone()[0] or 0)


def table_names(connection):
    if connection.backend == "sqlite":
        rows = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    else:
        rows = connection.execute("""SELECT table_name AS name
            FROM information_schema.tables
            WHERE table_schema=current_schema()""").fetchall()
    return {row["name"] for row in rows}


def column_names(connection, table):
    if connection.backend == "sqlite":
        return {row["name"] for row in connection.execute(
            f'PRAGMA table_info("{table}")').fetchall()}
    return {row["column_name"] for row in connection.execute(
        """SELECT column_name FROM information_schema.columns
            WHERE table_schema=current_schema() AND table_name=?""",
        (table,),
    ).fetchall()}


def source_record_lookup_column(connection):
    columns = column_names(connection, "job_source_records")
    if "source_record_key" in columns:
        populated = scalar(connection, """SELECT COUNT(*)
            FROM job_source_records WHERE source_record_key IS NOT NULL""")
        if populated:
            return "source_record_key"
    return "job_id"


def counts():
    catalog = store.get_job_catalog_stats()
    hybrid = hybrid_jobs.comparison({}, page_size=1)
    connection = store.conn()
    try:
        linked = scalar(connection, """SELECT COUNT(*)
            FROM job_source_records r JOIN jobs j ON j.job_id=r.job_id""")
        source_records = scalar(connection, "SELECT COUNT(*) FROM job_source_records")
        result = {
            "jobs": scalar(connection, "SELECT COUNT(*) FROM jobs"),
            "jobOpenings": scalar(connection, "SELECT COUNT(*) FROM job_openings"),
            "sourceRecords": source_records,
            "sourceOccurrences": scalar(
                connection, "SELECT COUNT(*) FROM job_source_occurrences"),
            "employerEntities": scalar(
                connection, "SELECT COUNT(*) FROM employer_entities"),
            "canonicalJobs": scalar(
                connection, "SELECT COUNT(*) FROM fusion_canonical_jobs"),
            "possibleMatches": scalar(connection, """SELECT COUNT(*)
                FROM fusion_source_job_record WHERE match_type='POSSIBLE_MATCH'"""),
            "unknownEligibility": scalar(connection, """SELECT COUNT(*)
                FROM job_graduate_eligibility
                WHERE audience_type IN ('UNCERTAIN','UNKNOWN')"""),
            "incompleteJobs": scalar(connection, """SELECT COUNT(*) FROM jobs
                WHERE TRIM(COALESCE(company,''))=''
                   OR TRIM(COALESCE(position,''))=''
                   OR TRIM(COALESCE(location,''))=''
                   OR TRIM(COALESCE(apply_url,''))=''"""),
            "sourceRecordsPendingEnrichment": scalar(connection, """SELECT COUNT(*)
                FROM job_source_records r
                JOIN jobs j ON j.job_id=r.job_id
                LEFT JOIN job_graduate_eligibility g ON g.job_id=r.job_id
                WHERE TRIM(COALESCE(NULLIF(r.company,''),j.company,''))=''
                   OR TRIM(COALESCE(NULLIF(r.position,''),j.position,''))=''
                   OR TRIM(COALESCE(NULLIF(r.location,''),j.location,''))=''
                   OR TRIM(COALESCE(j.requirements,''))=''
                   OR TRIM(COALESCE(r.apply_url,''))=''
                   OR COALESCE(g.audience_type,'') IN ('','UNCERTAIN','UNKNOWN')"""),
            "manualVerifiedOverrides": scalar(connection, """SELECT COUNT(*)
                FROM field_overrides
                WHERE source_type='VERIFIED_MANUAL' AND superseded_at IS NULL""")
                if "field_overrides" in table_names(connection) else 0,
            "sourceRecordsLinked": linked,
            "sourceCoverageRate": round(linked / max(1, source_records) * 100, 6),
            "catalog": catalog,
            "hybrid": {key: hybrid[key] for key in (
                "legacyTotal", "hybridTotal", "canonicalOverlayCount",
                "legacyPassthroughCount", "possibleDuplicateCount",
                "unknownEligibilityCount", "incompleteCount", "coverageRate")},
        }
        return result
    finally:
        connection.close()


def timed(name, callback, iterations):
    samples, returned = [], None
    for _ in range(iterations):
        started = time.perf_counter()
        value = callback()
        samples.append((time.perf_counter() - started) * 1000)
        if isinstance(value, tuple) and len(value) > 1 and isinstance(value[1], int):
            returned = value[1]
        elif isinstance(value, (list, tuple, dict)):
            returned = len(value)
        else:
            returned = 1 if value else 0
    return name, {
        "iterations": iterations,
        "minMs": round(min(samples), 3),
        "medianMs": round(statistics.median(samples), 3),
        "maxMs": round(max(samples), 3),
        "returned": returned,
    }


def performance(iterations):
    first_rows = store.search_job_opportunities({}, 1, 20)[0]
    first_job = first_rows[0]["job_id"] if first_rows else ""
    connection = store.conn()
    user = connection.execute(
        "SELECT user_id FROM users ORDER BY created_at,user_id LIMIT 1").fetchone()
    user_id = user["user_id"] if user else ""
    record_key_column = source_record_lookup_column(connection)
    source = connection.execute(
        f"""SELECT source_id FROM job_source_records
            WHERE {record_key_column} IS NOT NULL
            GROUP BY source_id ORDER BY COUNT(*) DESC LIMIT 1""").fetchone()
    source_id = source["source_id"] if source else ""
    keys = [row[record_key_column] for row in connection.execute(
        f"""SELECT {record_key_column} FROM job_source_records
            WHERE source_id=? AND {record_key_column} IS NOT NULL LIMIT 1000""",
        (source_id,),
    ).fetchall()]
    connection.close()

    company_items = store.list_companies(user_id, page=1, page_size=20)[0]
    company_key = company_items[0]["company_key"] if company_items else ""
    jobs = [
        timed("jobListFirstPage",
              lambda: store.search_job_opportunities({}, 1, 20), iterations),
        timed("jobListFiltered",
              lambda: store.search_job_opportunities(
                  {"keyword": "工程师", "sort": "updated"}, 1, 20), iterations),
        timed("jobDetail",
              lambda: store.get_job_opportunity_target(first_job), iterations),
        timed("companyList",
              lambda: store.list_companies(
                  user_id, page=1, page_size=20), iterations),
        timed("companyDetail",
              lambda: store.get_company_catalog(
                  user_id, company_key, 1, 20), iterations),
        timed("recommendationRead",
              lambda: store.get_user_matches(
                  user_id, tab="for_me", page_size=10), iterations),
        timed("sourceManagement",
              store.get_source_management_rows, iterations),
    ]
    if keys:
        placeholders = ",".join("?" for _ in keys)

        def batch_source_lookup():
            current = store.conn()
            try:
                return current.execute(
                    f"""SELECT job_id,{record_key_column}
                          FROM job_source_records
                         WHERE source_id=?
                           AND {record_key_column} IN ({placeholders})""",
                    (source_id, *keys),
                ).fetchall()
            finally:
                current.close()

        jobs.append(timed("batchSyncDedupLookup", batch_source_lookup, iterations))

    def canonical_lookup():
        current = store.conn()
        try:
            return current.execute(
                """SELECT fc.canonical_job_id,fc.production_job_id,
                          COUNT(fsr.source_record_id) AS source_count
                     FROM fusion_canonical_jobs fc
                     LEFT JOIN fusion_source_job_record fsr
                       ON fsr.canonical_job_id=fc.canonical_job_id
                    WHERE fc.production_job_id IS NOT NULL
                    GROUP BY fc.canonical_job_id
                    ORDER BY source_count DESC LIMIT 100""").fetchall()
        finally:
            current.close()

    jobs.append(timed("canonicalAssociation", canonical_lookup, iterations))
    return dict(jobs)


def _postgres_plan_nodes(value, result):
    if isinstance(value, dict):
        if "Node Type" in value:
            result.append({
                "node": value.get("Node Type"),
                "relation": value.get("Relation Name"),
                "index": value.get("Index Name"),
                "planRows": value.get("Plan Rows"),
            })
        for nested in value.values():
            _postgres_plan_nodes(nested, result)
    elif isinstance(value, list):
        for nested in value:
            _postgres_plan_nodes(nested, result)


def explain(sql, params=()):
    connection = store.conn()
    try:
        if connection.backend == "postgresql":
            payload = connection.execute(
                "EXPLAIN (FORMAT JSON) " + sql, params).fetchone()[0]
            nodes = []
            _postgres_plan_nodes(payload, nodes)
            return nodes
        rows = connection.execute(
            "EXPLAIN QUERY PLAN " + sql, params).fetchall()
        return [str(row["detail"]) for row in rows]
    finally:
        connection.close()


def plans():
    connection = store.conn()
    record_key_column = source_record_lookup_column(connection)
    source = connection.execute(
        f"""SELECT source_id,{record_key_column} AS record_key
              FROM job_source_records
             WHERE {record_key_column} IS NOT NULL LIMIT 1""").fetchone()
    record = connection.execute(
        """SELECT record_version_id FROM source_job_record_versions
            LIMIT 1""").fetchone()
    job = connection.execute("SELECT job_id FROM jobs LIMIT 1").fetchone()
    connection.close()
    return {
        "jobDetail": explain(
            "SELECT * FROM jobs WHERE job_id=?", (job["job_id"],)) if job else [],
        "sourceRecordUpsertLookup": explain(
            f"""SELECT * FROM job_source_records
                WHERE source_id=? AND {record_key_column}=?""",
            (source["source_id"], source["record_key"])) if source else [],
        "canonicalAssociation": explain(
            """SELECT * FROM canonical_job_source_links
                WHERE record_version_id=? AND active=1""",
            (record["record_version_id"],)) if record else [],
        "jobListOrdering": explain(
            """SELECT job_id,company,position,last_change_at FROM jobs
                WHERE deadline_status NOT IN ('EXPIRED','OFFICIAL_CLOSED')
                ORDER BY last_change_at DESC LIMIT 20"""),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    parser.add_argument("--iterations", type=int, default=3)
    args = parser.parse_args()
    if args.iterations < 1 or args.iterations > 50:
        raise SystemExit("--iterations must be between 1 and 50")
    report = {
        "backend": db.database_backend(store.DB_PATH),
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "counts": counts(),
        "performance": performance(args.iterations),
        "plans": plans(),
    }
    output = os.path.abspath(args.output)
    os.makedirs(os.path.dirname(output), exist_ok=True)
    with open(output, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2, default=str)
        handle.write("\n")
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
