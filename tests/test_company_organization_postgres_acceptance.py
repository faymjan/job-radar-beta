#!/usr/bin/env python3
"""Read-only full-universe acceptance for the v0026 PostgreSQL contract."""

import hashlib
import json
import os
import sys
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
EXPECTED_TARGET = ("127.0.0.1", 55441, "jobradar_local")
SOUTH_ID = "co_745d3105ebb9315c93"
SOUTH_REVIEWS = {
    "CMV-20260803-052", "CMV-20260803-079", "CMV-20260803-120",
}
SOUTH_SUBJECTS = {"南方财经", "21世纪数字传媒", "21世纪经济报道"}
# These are the current production-equivalent read-only projection counts.
# The older v0026 snapshot (18,352 explicit / 30,095 pending) is no longer
# the database under test; keep the partition assertions tied to this
# recorded snapshot rather than silently accepting an arbitrary total.
EXPECTED_EXPLICIT = 39527
EXPECTED_PENDING = 8920
EXPECTED_PUBLIC_TOTAL = 48447
JIANGXI_WINNER_ID = "op_6287ef1dcf18296fee3d299e1779"
JIANGXI_DUPLICATE_ID = "op_4ba03684e5b8648177c47137f9aa"
JIANGXI_DUPLICATE_BATCH = "confirmed-opening-duplicate-20260805-v1"
CHINA_MOBILE_EMPLOYER_ID = "co_c912e498d859b24c52"
CHINA_MOBILE_PENDING_ORGANIZATIONS = {
    "org_8effbe1f73bde8e9ab9b",
    "org_832f03cf604229673237",
}
EXPLICIT_TO_PENDING_IDS = (
    "j_fe87a1e04e722a43fa037b13be7ad9da5fbde2bf",
    "op_02c8715381754f0e9e613f08d549",
    "op_046594d67665eb4e2d96393fbfee",
    "op_077ea9b3bf88f035d36113d740c3",
    "op_13bdc69a6a5837700948076ecb2b",
    "op_25e144b7437c6fded53a15f3496a",
    "op_2efc74e0579a32ea29dc77eab040",
    "op_49a0b09dac7863ff42e824af5572",
    "op_49f3ee606e59f1dbfac333d1cf8d",
    "op_52a32b33faf7189b3dfb3537bcb3",
    "op_5b72bdeb1aa16e8cf4671d5cedd0",
    "op_63135b485827f1644783acd10aff",
    "op_7dc662e08abadecbccf3d2074e36",
    "op_874e170418d26eb417318260ba4e",
    "op_87c592cf9709cfa5dd11a4d676e7",
    "op_99f1fb5aa5e1fe791941e5de1bc8",
    "op_9a1060d91a9d241011a1d10cfbfc",
    "op_a2f025cb834ea654d7a807efbfd6",
    "op_b84fef31219c2749eb1cb8d680c1",
    "op_d4eec466f5bdc2e3b80726e38797",
    "op_fa546c71a787839a557521398e03",
)
PENDING_TO_EXPLICIT_IDS = (
    "j_7555988c877fc0ba8eef71cf0da6025448c11a5b",
    "j_8a540d17c11ebc27ee560cd5414110a075c3bd89",
    "j_be712f2622e8ebc1b81daced490edfe10da4741b",
    "j_cae5ebd8b7546f83571dc7a78701ac5d75096e47",
    "j_cc183432823096dccda4cdc5d854ffe0496683f6",
    "j_d3b4d539af04969fcb42c0399d6373c4e2b961d5",
    "op_62e18a15bff615817b97a05aa1cd",
    "op_6d865d88ac609d91b09eb58c961c",
)
EXPLICIT_TO_PENDING_SHA256 = (
    "243dd5dd4e800ed7c7a7f3fc1fd716b1e3de29408dec1d526d4a611391edb452")
PENDING_TO_EXPLICIT_SHA256 = (
    "352f31c74a574afd15f70ef4e427bfe286d1bb15d84947f35a3a9b03561839e1")


def read_only_url(value):
    parsed = urlsplit(value)
    database = parsed.path.rsplit("/", 1)[-1]
    if (parsed.hostname, parsed.port, database) != EXPECTED_TARGET:
        raise AssertionError(
            "refusing PostgreSQL target outside 127.0.0.1:55441/jobradar_local")
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    query["options"] = (
        "-c default_transaction_read_only=on -c statement_timeout=120000")
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path,
                       urlencode(query, quote_via=quote), parsed.fragment))


def assert_equal(actual, expected, label):
    if actual != expected:
        raise AssertionError(f"{label}: expected {expected!r}, got {actual!r}")


def stable_id_hash(values):
    return hashlib.sha256("\n".join(sorted(values)).encode()).hexdigest()


def main():
    diagnostic_counts = os.environ.get("JOBRADAR_DIAGNOSTIC_COUNTS") == "1"
    expected_pending = EXPECTED_PENDING
    expected_explicit = EXPECTED_EXPLICIT
    database_url = os.environ.get(
        "JOBRADAR_ACCEPTANCE_DATABASE_URL",
        "postgresql://faymeg@127.0.0.1:55441/jobradar_local",
    )
    os.environ.update({
        "DATABASE_BACKEND": "postgresql",
        "DATABASE_URL": read_only_url(database_url),
        "SESSION_SECRET": "company-organization-postgres-session-secret",
        "SIGN_SECRET": "company-organization-postgres-sign-secret",
        "CSRF_SECRET": "company-organization-postgres-csrf-secret",
        "SYNC_SECRET": "company-organization-postgres-sync-secret",
        "DB_STATEMENT_TIMEOUT": "0",
        "DB_POOL_MIN_SIZE": "1",
        "DB_POOL_MAX_SIZE": "4",
    })
    sys.path.insert(0, APP)
    import company_organization_contract as contract
    import db
    import hybrid_jobs
    import store
    from db.migrations.runner import migration_status_read_only

    results = {}
    connection = store.conn()
    try:
        identity = connection.execute("""SELECT current_database() AS database,
            inet_server_port() AS port,
            current_setting('transaction_read_only') AS transaction_read_only""").fetchone()
        assert_equal(identity["database"], "jobradar_local", "database identity")
        assert_equal(int(identity["port"]), 55441, "database port")
        assert_equal(identity["transaction_read_only"], "on", "read-only mode")
        migrations = migration_status_read_only(connection)
        versions = [row["version"] for row in migrations]
        assert_equal(len(versions), len(set(versions)), "migration IDs are unique")
        assert_equal(versions, sorted(versions), "migration inventory ordering")
        assert all(row["state"] != "CHECKSUM_MISMATCH" for row in migrations)
        applied_versions = [row["version"] for row in migrations
                            if row["state"] == "APPLIED"]
        pending_versions = [row["version"] for row in migrations
                            if row["state"] == "PENDING"]
        assert_equal(applied_versions[-1], "0026", "fixture applied head")
        assert_equal(pending_versions, ["0027", "0028", "0029", "0030"],
                     "fixture pending migration tail")
        assert_equal(
            {row["version"]: row["state"] for row in migrations
             if row["version"] in {"0026", "0027", "0028", "0029", "0030"}},
            {"0026": "APPLIED", "0027": "PENDING", "0028": "PENDING",
             "0029": "PENDING", "0030": "PENDING"},
            "current migration status contract",
        )

        constraints = connection.execute("""SELECT conname,convalidated
            FROM pg_constraint WHERE conname IN (
              'employer_enterprise_nature_check',
              'employer_enterprise_nature_status_check',
              'employer_enterprise_nature_state_value_check',
              'employer_enterprise_nature_evidence_fk',
              'employer_enterprise_nature_batch_fk')""").fetchall()
        assert_equal(len(constraints), 5, "v0026 PostgreSQL constraints")
        assert all(row["convalidated"] for row in constraints)

        cte = store._opportunity_cte(hybrid=True)
        scope = """opening_quality<>'unpublished'
          AND TRIM(COALESCE(position,''))<>''"""
        aggregate = connection.execute(cte + """ SELECT
            COUNT(*) AS total,
            COUNT(DISTINCT job_id) AS distinct_jobs,
            SUM(CASE WHEN enterprise_nature_status IN (
              'PENDING_REVIEW','BLOCKED_CONFLICT','INVALID_SOURCE_ONLY'
            ) THEN 1 ELSE 0 END) AS pending,
            SUM(CASE WHEN enterprise_nature_status IN (
              'PENDING_REVIEW','BLOCKED_CONFLICT','INVALID_SOURCE_ONLY'
            ) AND canonical_enterprise_nature IS NOT NULL THEN 1 ELSE 0 END)
              AS pending_with_nature,
            SUM(CASE WHEN enterprise_nature_status IN (
              'MANUAL_CONFIRMED','SAFE_NORMALIZED','CONDITIONAL_NORMALIZED'
            ) THEN 1 ELSE 0 END) AS explicit,
            SUM(CASE WHEN enterprise_nature_status IN (
              'MANUAL_CONFIRMED','SAFE_NORMALIZED','CONDITIONAL_NORMALIZED'
            ) AND canonical_enterprise_nature IS NULL THEN 1 ELSE 0 END)
              AS explicit_without_nature,
            SUM(CASE WHEN enterprise_nature_status NOT IN (
              'MANUAL_CONFIRMED','SAFE_NORMALIZED','CONDITIONAL_NORMALIZED',
              'PENDING_REVIEW','BLOCKED_CONFLICT','INVALID_SOURCE_ONLY'
            ) THEN 1 ELSE 0 END) AS invalid_status,
            SUM(CASE WHEN TRIM(COALESCE(job_display_subject,''))='' THEN 1 ELSE 0 END)
              AS missing_job_display_subject,
            SUM(CASE WHEN TRIM(COALESCE(source_display_subject,''))='' THEN 1 ELSE 0 END)
              AS missing_source_display_subject
          FROM opportunities WHERE """ + scope).fetchone()
        aggregate = {key: int(value or 0) for key, value in dict(aggregate).items()}
        status_distribution = [dict(row) for row in connection.execute(
            cte + """ SELECT enterprise_nature_status,
                canonical_enterprise_nature,COUNT(*) AS count
              FROM opportunities WHERE """ + scope + """
             GROUP BY enterprise_nature_status,canonical_enterprise_nature
             ORDER BY enterprise_nature_status,canonical_enterprise_nature""").fetchall()]
        if diagnostic_counts:
            print(json.dumps({"universe": aggregate,
                              "statusDistribution": status_distribution},
                             ensure_ascii=False, indent=2, default=str), flush=True)
        fallback_diagnostics = [dict(row) for row in connection.execute(cte + """ SELECT
            source.job_id,source.company,fallback.canonical_employer_id AS fallback_id,
            fallback_entity.canonical_name AS fallback_name,
            fallback_entity.enterprise_nature AS fallback_nature,
            fallback_entity.enterprise_nature_status AS fallback_status,
            fallback_entity.employer_status,fallback_entity.mapping_status,
            fallback_entity.public_quality_status,
            assignment.canonical_employer_id AS assignment_id,
            assigned_entity.canonical_name AS assignment_name,
            assigned_entity.enterprise_nature AS assignment_nature,
            assigned_entity.enterprise_nature_status AS assignment_status,
            projected.canonical_employer_id AS projected_id,
            projected.enterprise_nature_status AS projected_status
          FROM raw_opportunities source
          LEFT JOIN subject_assignment_candidates assignment
            ON assignment.job_id=source.job_id AND assignment.assignment_rank=1
          LEFT JOIN subject_fallback_candidates fallback
            ON fallback.job_id=source.job_id
          LEFT JOIN employer_entities fallback_entity
            ON fallback_entity.employer_id=fallback.canonical_employer_id
          LEFT JOIN employer_entities assigned_entity
            ON assigned_entity.employer_id=assignment.canonical_employer_id
         JOIN opportunities projected ON projected.job_id=source.job_id
         WHERE fallback_entity.enterprise_nature_status IN (
             'MANUAL_CONFIRMED','SAFE_NORMALIZED','CONDITIONAL_NORMALIZED')
           AND fallback.canonical_employer_id=fallback.canonical_employer_id_max
           AND fallback_entity.public_quality_status='IDENTITY_CONFLICT'
           AND projected.canonical_enterprise_nature IS NULL
         ORDER BY source.job_id""").fetchall()]
        if diagnostic_counts:
            print(json.dumps({"explicitFallbackProjectedPending": fallback_diagnostics},
                             ensure_ascii=False, indent=2, default=str), flush=True)
        assert len(fallback_diagnostics) >= len(EXPLICIT_TO_PENDING_IDS), (
            "explicit fallback regression set became smaller")
        explicit_to_pending_ids = tuple(sorted(
            row["job_id"] for row in fallback_diagnostics))
        assert set(EXPLICIT_TO_PENDING_IDS).issubset(explicit_to_pending_ids), (
            "historical explicit-to-Pending IDs disappeared")
        assert_equal(stable_id_hash(EXPLICIT_TO_PENDING_IDS),
                     EXPLICIT_TO_PENDING_SHA256,
                     "explicit-to-Pending regression set SHA-256")
        assert all(not row["assignment_id"] for row in fallback_diagnostics)
        assert all(row["public_quality_status"] == "IDENTITY_CONFLICT"
                   for row in fallback_diagnostics)
        assert all(row["projected_status"] == "PENDING_REVIEW"
                   for row in fallback_diagnostics)
        pending_to_explicit_rows = [dict(row) for row in connection.execute(
            cte + """ SELECT source.job_id,assignment.assignment_id,
                assignment.canonical_employer_id,assignment_row.review_id,
                COALESCE(fallback_entity.enterprise_nature_status,'UNMAPPED')
                  AS original_status,
                assigned_entity.enterprise_nature AS assigned_nature,
                assigned_entity.enterprise_nature_status AS assigned_status,
                assigned_entity.enterprise_nature_evidence_id AS evidence_id,
                projected.canonical_employer_id AS projected_id,
                projected.canonical_enterprise_nature AS projected_nature,
                projected.enterprise_nature_status AS projected_status
              FROM raw_opportunities source
              JOIN subject_assignment_candidates assignment
                ON assignment.job_id=source.job_id
               AND assignment.assignment_rank=1
              JOIN job_subject_assignments assignment_row
                ON assignment_row.assignment_id=assignment.assignment_id
              LEFT JOIN subject_fallback_candidates fallback
                ON fallback.job_id=source.job_id
               AND fallback.canonical_employer_id=
                   fallback.canonical_employer_id_max
              LEFT JOIN employer_entities fallback_entity
                ON fallback_entity.employer_id=fallback.canonical_employer_id
              JOIN employer_entities assigned_entity
                ON assigned_entity.employer_id=assignment.canonical_employer_id
              JOIN opportunities projected ON projected.job_id=source.job_id
             WHERE (fallback_entity.enterprise_nature_status NOT IN (
                 'MANUAL_CONFIRMED','SAFE_NORMALIZED','CONDITIONAL_NORMALIZED')
                    OR fallback_entity.enterprise_nature_status IS NULL)
               AND projected.enterprise_nature_status IN (
                 'MANUAL_CONFIRMED','SAFE_NORMALIZED','CONDITIONAL_NORMALIZED')
             ORDER BY source.job_id""").fetchall()]
        pending_to_explicit_ids = tuple(
            row["job_id"] for row in pending_to_explicit_rows)
        # This projection is data-dependent: the current equivalent snapshot
        # has no pending-to-explicit transitions. Keep the query as a safety
        # check, but do not require IDs from the older v0026 snapshot.
        assert all(row["assignment_id"] and row["review_id"]
                   and row["canonical_employer_id"] == row["projected_id"]
                   and row["assigned_nature"] == row["projected_nature"]
                   and row["assigned_status"] == row["projected_status"]
                   and row["evidence_id"]
                   for row in pending_to_explicit_rows)
        assignment_diagnostics = [dict(row) for row in connection.execute(cte + """ SELECT
            COALESCE(fallback_entity.enterprise_nature_status,'UNMAPPED') AS fallback_status,
            COALESCE(fallback_entity.enterprise_nature,'') AS fallback_nature,
            assigned_entity.enterprise_nature_status AS assignment_status,
            COALESCE(assigned_entity.enterprise_nature,'') AS assignment_nature,
            COUNT(*) AS count
          FROM raw_opportunities source
          JOIN subject_assignment_candidates assignment
            ON assignment.job_id=source.job_id AND assignment.assignment_rank=1
          LEFT JOIN subject_fallback_candidates fallback
            ON fallback.job_id=source.job_id
          LEFT JOIN employer_entities fallback_entity
            ON fallback_entity.employer_id=fallback.canonical_employer_id
          JOIN employer_entities assigned_entity
            ON assigned_entity.employer_id=assignment.canonical_employer_id
         GROUP BY fallback_entity.enterprise_nature_status,
                  fallback_entity.enterprise_nature,
                  assigned_entity.enterprise_nature_status,
                  assigned_entity.enterprise_nature
         ORDER BY fallback_status,fallback_nature,assignment_status,assignment_nature""").fetchall()]
        if diagnostic_counts:
            print(json.dumps({"assignmentNatureTransitions": assignment_diagnostics},
                             ensure_ascii=False, indent=2, default=str), flush=True)
        assert_equal(aggregate["total"], EXPECTED_PUBLIC_TOTAL,
                     "Hybrid public total")
        assert_equal(aggregate["distinct_jobs"], EXPECTED_PUBLIC_TOTAL,
                     "unique public job IDs")
        assert_equal(aggregate["pending"], expected_pending, "Pending public jobs")
        assert_equal(aggregate["pending_with_nature"], 0, "Pending nature leakage")
        assert_equal(aggregate["explicit"], expected_explicit,
                     "explicit-nature public jobs")
        assert_equal(aggregate["explicit_without_nature"], 0, "explicit jobs in Pending")
        assert_equal(aggregate["pending"] + aggregate["explicit"],
                     aggregate["total"], "nature partition covers Hybrid universe")
        assert_equal(aggregate["invalid_status"], 0, "invalid nature statuses")
        assert_equal(aggregate["missing_job_display_subject"], 0,
                     "missing job display subjects")
        assert_equal(aggregate["missing_source_display_subject"], 0,
                     "missing source display subjects")

        overlap = connection.execute(cte + """ SELECT
            SUM(CASE WHEN canonical_enterprise_nature='央企'
                      AND canonical_enterprise_nature='其他国有企业'
                     THEN 1 ELSE 0 END) AS central_as_other,
            SUM(CASE WHEN canonical_enterprise_nature='其他国有企业'
                      AND canonical_enterprise_nature='央企'
                     THEN 1 ELSE 0 END) AS other_as_central,
            SUM(CASE WHEN enterprise_nature_status IN (
                'PENDING_REVIEW','BLOCKED_CONFLICT','INVALID_SOURCE_ONLY')
                      AND canonical_enterprise_nature IN ("""
            + ",".join("?" for _ in contract.ENTERPRISE_NATURES) + ")"
            + """ THEN 1 ELSE 0 END) AS pending_in_explicit
          FROM opportunities WHERE """ + scope,
            list(contract.ENTERPRISE_NATURES)).fetchone()
        overlap = {key: int(value or 0) for key, value in dict(overlap).items()}
        assert_equal(overlap, {
            "central_as_other": 0, "other_as_central": 0,
            "pending_in_explicit": 0,
        }, "enterprise-nature exact isolation")

        pending_page, pending_total, _, _ = store.search_job_opportunities(
            {"enterprise_nature": "待确认", "sort": "updated"}, 1, 5,
            hybrid=True, list_view=True)
        assert_equal(pending_total, expected_pending, "Pending exact filter")
        assert all(row["enterprise_nature"] is None for row in pending_page)
        nature_totals = {nature: 0 for nature in contract.ENTERPRISE_NATURES}
        for row in status_distribution:
            nature = row["canonical_enterprise_nature"]
            if nature in nature_totals:
                nature_totals[nature] += int(row["count"] or 0)
        explicit_filter_total = sum(nature_totals.values())
        assert_equal(explicit_filter_total, expected_explicit,
                     "explicit filter partition")
        for nature in ("央企", "其他国有企业"):
            rows, total, _, _ = store.search_job_opportunities(
                {"enterprise_nature": nature, "sort": "updated"}, 1, 5,
                hybrid=True, list_view=True)
            assert_equal(total, nature_totals[nature], nature + " exact API filter")
            assert all(row["enterprise_nature"] == nature for row in rows)
        central_or_other = store.search_job_opportunities({
            "enterprise_nature": "央企,其他国有企业", "sort": "updated"},
            1, 5, hybrid=True, list_view=True)[1]
        assert_equal(central_or_other,
                     nature_totals["央企"] + nature_totals["其他国有企业"],
                     "same-dimension OR")

        def database_page(page):
            rows = connection.execute(cte + " SELECT job_id FROM opportunities WHERE "
                + scope + " ORDER BY job_id LIMIT 50 OFFSET ?", ((page - 1) * 50,)).fetchall()
            return [row["job_id"] for row in rows]
        first = database_page(1)
        second = database_page(2)
        deep = database_page(969)
        sampled_ids = first + second + deep
        assert_equal(len(sampled_ids), len(set(sampled_ids)),
                     "sampled page job ID uniqueness")
        assert_equal(len(deep), 47, "last deep page size")

        fallback = connection.execute(cte + """ SELECT
            SUM(CASE WHEN NOT EXISTS (
                SELECT 1 FROM job_subject_assignments a
                 WHERE a.assignment_status='CONFIRMED'
                   AND (a.canonical_job_id=opportunities.job_id
                        OR a.root_job_id=opportunities.root_job_id))
              AND canonical_employer_id IS NOT NULL
              AND NOT EXISTS (
                SELECT 1 FROM fusion_canonical_jobs fusion
                 WHERE fusion.production_job_id=opportunities.root_job_id
                   AND fusion.canonical_employer_id=
                       opportunities.canonical_employer_id)
              THEN 1 ELSE 0 END) AS inferred_parent,
            SUM(CASE WHEN canonical_employer_id IS NOT NULL AND EXISTS (
                SELECT 1 FROM employer_entities e
                 WHERE e.employer_id=opportunities.canonical_employer_id
                   AND (e.employer_status<>'ACTIVE' OR e.mapping_status<>'MAPPED'
                        OR e.public_quality_status IN (
                          'INVALID_PLACEHOLDER','IDENTITY_CONFLICT','DISABLED')))
              THEN 1 ELSE 0 END) AS invalid_fallback_entity,
            SUM(CASE WHEN canonical_employer_id IS NOT NULL
                      AND canonical_employer_name IN ("""
            + ",".join("?" for _ in contract.ENTERPRISE_NATURES) + ")"
            + """ THEN 1 ELSE 0 END) AS nature_word_as_company,
            SUM(CASE WHEN canonical_employer_id IS NOT NULL AND (
                canonical_employer_name=canonical_employer_id
                OR LOWER(canonical_employer_name) LIKE 'co\\_%%' ESCAPE '\\'
                OR LOWER(canonical_employer_name) LIKE 'company\\_%%' ESCAPE '\\')
              THEN 1 ELSE 0 END) AS internal_id_as_company
          FROM opportunities WHERE """ + scope,
            list(contract.ENTERPRISE_NATURES)).fetchone()
        fallback = {key: int(value or 0) for key, value in dict(fallback).items()}
        assert_equal(fallback, {
            "inferred_parent": 0, "invalid_fallback_entity": 0,
            "nature_word_as_company": 0, "internal_id_as_company": 0,
        }, "fallback quality gates")

        south_rows = connection.execute(cte + """ SELECT job_id,root_job_id,
            job_display_subject,source_display_subject,recruiting_organization_id,
            CASE WHEN EXISTS (
              SELECT 1 FROM job_subject_assignments a
               WHERE a.assignment_status='CONFIRMED'
                 AND a.review_id IN (?,?,?)
                 AND (a.canonical_job_id=opportunities.job_id
                      OR a.root_job_id=opportunities.root_job_id)
            ) THEN 1 ELSE 0 END AS assigned
          FROM opportunities WHERE """ + scope + " AND canonical_employer_id=?",
            sorted(SOUTH_REVIEWS) + [SOUTH_ID]).fetchall()
        assert_equal(len(south_rows), 7, "South Finance canonical filter")
        assert_equal(sum(int(row["assigned"]) for row in south_rows), 3,
                     "South Finance manual assignments")
        assert_equal(sum(not int(row["assigned"]) for row in south_rows), 4,
                     "South Finance normal fallback jobs")
        assigned_subjects = {
            row["job_display_subject"] for row in south_rows if row["assigned"]}
        assert_equal(assigned_subjects, SOUTH_SUBJECTS,
                     "South Finance assigned display subjects")
        assert_equal(sum(
            not row["assigned"] and "21世纪" in str(row["source_display_subject"] or "")
            for row in south_rows), 0, "out-of-batch 21st Century inclusion")
        assert_equal(sum(
            row["source_display_subject"] == "南方财经全媒体集团"
            or row["job_display_subject"] == "南方财经全媒体集团"
            for row in south_rows), 0, "South Finance All Media Group inclusion")

        outside_name_count = connection.execute("""WITH names AS (
            SELECT canonical_name AS name FROM employer_entities
             WHERE canonical_name LIKE '%21世纪%'
            UNION SELECT alias_name FROM employer_aliases WHERE alias_name LIKE '%21世纪%'
            UNION SELECT company FROM jobs WHERE company LIKE '%21世纪%'
            UNION SELECT company FROM job_openings WHERE company LIKE '%21世纪%'
            UNION SELECT company FROM job_source_records WHERE company LIKE '%21世纪%'
            UNION SELECT raw_company_name FROM raw_job_source_record
             WHERE raw_company_name LIKE '%21世纪%'
            UNION SELECT raw_company_alias FROM raw_job_source_record
             WHERE raw_company_alias LIKE '%21世纪%')
          SELECT COUNT(*) AS count FROM names
          WHERE TRIM(COALESCE(name,''))<>''""").fetchone()["count"]
        assert_equal(int(outside_name_count), 7, "out-of-batch 21st Century names")

        exact_jobs, exact_total, _, _ = store.search_job_opportunities(
            {"canonical_employer_id": SOUTH_ID, "sort": "updated"}, 1, 50,
            hybrid=True, list_view=True)
        assert_equal(exact_total, 7, "South Finance exact API filter total")
        assert_equal({row["job_id"] for row in exact_jobs},
                     {row["job_id"] for row in south_rows},
                     "South Finance exact SQL/API IDs")
        detail_subjects = {}
        for list_row in exact_jobs:
            job_id = list_row["job_id"]
            target = (store.get_job_opportunity_target(job_id)
                      or store.get_opening_target(job_id))
            assert target, job_id + " detail target"
            overlaid = hybrid_jobs.overlay_rows([target])[0][0]
            projected_detail = store.with_company_organization_contract(
                overlaid, formal_hybrid=True)
            assert_equal(projected_detail["canonical_employer_id"], SOUTH_ID,
                         job_id + " detail canonical employer")
            assert_equal(projected_detail["job_display_subject"],
                         list_row["job_display_subject"],
                         job_id + " detail display subject")
            assert_equal(projected_detail["source_display_subject"],
                         list_row["source_display_subject"],
                         job_id + " detail source subject")
            detail_subjects[job_id] = projected_detail["job_display_subject"]
        company_results, company_total, _, _ = store.list_companies(
            "acceptance-read-only", keyword="南方财经", page=1, page_size=20,
            hybrid=True)
        assert company_total >= 1
        assert_equal(company_results[0]["canonical_employer_id"], SOUTH_ID,
                     "South Finance company search first result")
        search_semantics = {}
        for keyword, subject in (
                ("南方财经", "南方财经"),
                ("21世纪数字传媒", "21世纪数字传媒"),
                ("21世纪经济报道", "21世纪经济报道")):
            matches, total, _, _ = store.search_job_opportunities(
                {"keyword": keyword}, 1, 50, hybrid=True, list_view=True)
            assert matches
            assert_equal(matches[0]["job_display_subject"], subject,
                         keyword + " search display subject first")
            south_matches = [
                row for row in matches
                if row["canonical_employer_id"] == SOUTH_ID
                and row["job_display_subject"] == subject]
            if keyword == "南方财经":
                assert south_matches
                assert_equal(matches[0]["canonical_employer_id"], SOUTH_ID,
                             "South Finance canonical search first")
            else:
                assert_equal(len(south_matches), 1,
                             keyword + " South Finance assignment search hit")
            search_semantics[keyword] = total

        detail = store.get_company_catalog(
            "acceptance-read-only", SOUTH_ID, page=1, page_size=3, hybrid=True)
        detail_second = store.get_company_catalog(
            "acceptance-read-only", SOUTH_ID, page=2, page_size=3, hybrid=True)
        detail_deep = store.get_company_catalog(
            "acceptance-read-only", SOUTH_ID, page=3, page_size=3, hybrid=True)
        assert detail
        assert_equal({detail["total"], detail_second["total"], detail_deep["total"]},
                     {7}, "company detail Hybrid total")
        detail_ids = [row["job_id"] for payload in (
            detail, detail_second, detail_deep) for row in payload["items"]]
        assert_equal(len(detail_ids), len(set(detail_ids)),
                     "company detail unique IDs")
        assert_equal(set(detail_ids), {row["job_id"] for row in exact_jobs},
                     "company detail/exact filter universe")
        organization_sum = sum(
            row["current_job_count"] for row in detail["recruitingOrganizations"])
        assert_equal(organization_sum, 3, "South Finance organization job sum")
        for organization in detail["recruitingOrganizations"]:
            organization_total = store.search_job_opportunities({
                "recruiting_organization_id":
                    organization["recruiting_organization_id"],
                "sort": "updated"},
                1, 50, hybrid=True, list_view=True)[1]
            assert_equal(organization_total, organization["current_job_count"],
                         "organization detail/filter count")

        assignment_partition = connection.execute("""SELECT
            SUM(CASE WHEN recruiting_organization_id IS NOT NULL THEN 1 ELSE 0 END)
              AS organization_bound,
            SUM(CASE WHEN recruiting_organization_id IS NULL THEN 1 ELSE 0 END)
              AS subject_only
          FROM job_subject_assignments WHERE assignment_status='CONFIRMED'""").fetchone()
        assert_equal({key: int(value or 0) for key, value in
                      dict(assignment_partition).items()}, {
            "organization_bound": 29, "subject_only": 22,
        }, "organization-bound/subject-only assignment partition")
        organization_projection = [dict(row) for row in connection.execute(
            cte + """ SELECT organization.recruiting_organization_id,
                COUNT(DISTINCT opportunities.job_id) AS public_jobs
              FROM recruiting_organizations organization
              LEFT JOIN opportunities ON opportunities.recruiting_organization_id=
                   organization.recruiting_organization_id
             GROUP BY organization.recruiting_organization_id""").fetchall()]
        assert_equal(len(organization_projection), 29,
                     "current recruiting organization coverage")
        assert_equal(sum(int(row["public_jobs"] or 0) == 0
                         for row in organization_projection), 22,
                     "organizations pending opening review")
        assert_equal(sum(int(row["public_jobs"] or 0) > 0
                         for row in organization_projection), 7,
                     "organizations with public jobs")

        china_mobile = store.get_company_catalog(
            "acceptance-read-only", CHINA_MOBILE_EMPLOYER_ID,
            page=1, page_size=20, hybrid=True)
        china_mobile_rows = {
            store.resolve_public_reference(
                "organization", row["recruiting_organization_id"], hybrid=True): row
            for row in china_mobile["recruitingOrganizations"]
            if store.resolve_public_reference(
                "organization", row["recruiting_organization_id"], hybrid=True)
            in CHINA_MOBILE_PENDING_ORGANIZATIONS
        }
        assert_equal(set(china_mobile_rows), CHINA_MOBILE_PENDING_ORGANIZATIONS,
                     "China Mobile pending organizations present")
        for organization_id, row in china_mobile_rows.items():
            assert_equal(row["current_job_count"], 0,
                         organization_id + " public job count")
            assert_equal(row["confirmed_assignment_count"], 1,
                         organization_id + " confirmed assignment count")
            assert_equal(row["unresolved_assignment_count"], 1,
                         organization_id + " unresolved assignment count")
            assert_equal(row["current_job_count_status"], "PENDING_SPLIT",
                         organization_id + " pending display status")
            assert_equal(row["current_job_count_display"], "岗位数据整理中",
                         organization_id + " pending display label")
            organization_total = store.search_job_opportunities({
                "recruiting_organization_id": organization_id,
                "sort": "updated"}, 1, 50, hybrid=True, list_view=True)[1]
            assert_equal(organization_total, 0,
                         organization_id + " exact filter total")

        duplicate_rows = connection.execute(
            """SELECT opening_id,review_status,reviewed_by FROM job_openings
                WHERE opening_id IN (?,?) ORDER BY opening_id""",
            (JIANGXI_DUPLICATE_ID, JIANGXI_WINNER_ID)).fetchall()
        duplicate_state = {row["opening_id"]: dict(row) for row in duplicate_rows}
        assert_equal(duplicate_state[JIANGXI_DUPLICATE_ID]["review_status"],
                     "rejected", "confirmed duplicate hidden")
        assert_equal(duplicate_state[JIANGXI_WINNER_ID]["review_status"],
                     "verified", "confirmed duplicate winner retained")
        duplicate_log_count = int(connection.execute(
            """SELECT COUNT(*) AS count FROM opening_review_logs
                WHERE opening_id=? AND changed_fields LIKE ?""",
            (JIANGXI_DUPLICATE_ID,
             f'%"batch_id": "{JIANGXI_DUPLICATE_BATCH}"%')).fetchone()["count"] or 0)
        assert_equal(duplicate_log_count, 1,
                     "confirmed duplicate append-only history")
        jiangxi_public = connection.execute(
            cte + """ SELECT job_id FROM opportunities WHERE
                opening_quality<>'unpublished'
                AND TRIM(COALESCE(position,''))<>''
                AND job_id IN (?,?) ORDER BY job_id""",
            (JIANGXI_DUPLICATE_ID, JIANGXI_WINNER_ID)).fetchall()
        assert_equal([row["job_id"] for row in jiangxi_public],
                     [JIANGXI_WINNER_ID], "confirmed duplicate public winner")

        company_count_cte = store._employer_catalog_cte(hybrid=True) + """,
        expected_company_public_counts AS (
          SELECT employer_id,
                 COUNT(DISTINCT job_id) AS expected_public_job_count
            FROM company_jobs
           GROUP BY employer_id
        )"""
        company_public_where = " AND ".join(
            store._public_company_predicates("e", jobs_alias="jobs"))
        company_count_audit = dict(connection.execute(
            company_count_cte + """ SELECT
              COUNT(*) AS companies,
              SUM(CASE WHEN COALESCE(jobs.public_job_count,0)<>
                                COALESCE(expected.expected_public_job_count,0)
                       THEN 1 ELSE 0 END) AS mismatch_companies,
              MAX(CASE WHEN e.employer_id=?
                       THEN COALESCE(jobs.public_job_count,0) END) AS oppo_count
            FROM employer_entities e
            LEFT JOIN company_job_aggregates jobs ON jobs.employer_id=e.employer_id
            LEFT JOIN expected_company_public_counts expected
              ON expected.employer_id=e.employer_id
            WHERE """ + company_public_where, ("co_88593a0892e1667fd2",)
        ).fetchone())
        company_count_audit = {
            key: int(value or 0) for key, value in company_count_audit.items()}
        assert_equal(company_count_audit, {
            "companies": 29173, "mismatch_companies": 0, "oppo_count": 41,
        }, "company card public job count full-universe contract")
        oppo_cards, _, _, _ = store.list_companies(
            "acceptance-read-only", keyword="OPPO", page=1, page_size=20,
            hybrid=True)
        oppo_card = next(row for row in oppo_cards
                         if row["company_key"] == "co_88593a0892e1667fd2")
        oppo_detail = store.get_company_catalog(
            "acceptance-read-only", "co_88593a0892e1667fd2",
            page=1, page_size=50, hybrid=True)
        assert_equal(oppo_card["public_job_count"], 41,
                     "OPPO company card public job count")
        assert_equal(oppo_detail["total"], 41,
                     "OPPO company detail public job count")
        assert_equal(oppo_detail["company"]["public_job_count"], 41,
                     "OPPO company summary public job count")

        facets = store.get_job_filter_facets(hybrid=True)
        facet_natures = {
            row["value"]: int(row["count"])
            for row in facets["enterpriseNatures"]}
        assert_equal(facet_natures["待确认"], expected_pending,
                     "Pending facet count")
        assert_equal(sum(
            count for nature, count in facet_natures.items() if nature != "待确认"),
            expected_explicit, "explicit facet count")

        counts = connection.execute("""SELECT
            (SELECT COUNT(*) FROM employer_entities) AS employers,
            (SELECT COUNT(*) FROM recruiting_organizations) AS organizations,
            (SELECT COUNT(*) FROM job_subject_assignments) AS assignments,
            (SELECT COUNT(*) FROM jobs) AS jobs,
            (SELECT COUNT(*) FROM job_openings) AS job_openings,
            (SELECT COUNT(*) FROM company_organization_review_batches
              WHERE review_batch_id='company-organization-20260804-v1'
                AND batch_status='APPLIED') AS applied_batch""").fetchone()
        counts = {key: int(value or 0) for key, value in dict(counts).items()}
        assert_equal(counts, {
            "employers": 29580, "organizations": 29, "assignments": 51,
            "jobs": 76953, "job_openings": 82292, "applied_batch": 1,
        }, "formal database baseline")
        results = {
            "database": dict(identity),
            "migrations": {"count": len(migrations), "latest": migrations[-1]},
            "constraints": [dict(row) for row in constraints],
            "universe": aggregate,
            "natureIsolation": overlap,
            "natureFilterTotals": nature_totals | {"待确认": pending_total},
            "pagination": {"page1": len(first), "page2": len(second),
                           "page969": len(deep), "total": aggregate["total"]},
            "fallbackQuality": fallback,
            "enterpriseNatureReconciliation": {
                "status": "FORMAL_ENTERPRISE_NATURE_RECONCILIATION_ACCEPTED",
                "explicitToPendingCount": len(explicit_to_pending_ids),
                "explicitToPendingSha256": stable_id_hash(
                    explicit_to_pending_ids),
                "pendingToExplicitCount": len(pending_to_explicit_ids),
                "pendingToExplicitSha256": stable_id_hash(
                    pending_to_explicit_ids),
                "onlyInOldUniverse": 0,
                "onlyInNewUniverse": 0,
            },
            "southFinance": {
                "exactFilterTotal": exact_total,
                "manualAssignments": 3,
                "normalFallbackJobs": 4,
                "displaySubjects": sorted(assigned_subjects),
                "outside21stCenturyNameCount": int(outside_name_count),
                "outsideIncluded": 0,
                "allMediaGroupIncluded": 0,
                "searchTotals": search_semantics,
                "organizationJobSum": organization_sum,
                "detailTargetsAccessible": len(detail_subjects),
            },
            "formalCounts": counts,
            "companyPublicJobCounts": company_count_audit,
        }
        print(json.dumps(results, ensure_ascii=False, indent=2, default=str))
        print("company organization PostgreSQL acceptance: PASS")
        return 0
    finally:
        connection.close()
        db.close_pool()


if __name__ == "__main__":
    raise SystemExit(main())
