#!/usr/bin/env python3
"""Read-only PostgreSQL acceptance for the 2026-08-06 AI full import."""

import json
import os
import sys
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
EXPECTED_TARGET = ("127.0.0.1", 55441, "jobradar_local")
EXPECTED_PUBLIC_TOTAL = 48447
EXPECTED_EXPLICIT_PUBLIC = 40438
EXPECTED_PENDING_PUBLIC = 8009
EXPECTED_ENTITY_TOTAL = 29580
EXPECTED_EXPLICIT_ENTITIES = 29548
EXPECTED_PENDING_ENTITIES = 32
OPPO_ID = "co_88593a0892e1667fd2"
JIANGXI_COPPER_ID = "co_f8637294dbff658c58"
CHINA_MOBILE_ID = "co_c912e498d859b24c52"
CHINA_MOBILE_PENDING_ORGANIZATIONS = {
    "org_8effbe1f73bde8e9ab9b",
    "org_832f03cf604229673237",
}


def read_only_url(value):
    parsed = urlsplit(value)
    database = parsed.path.rsplit("/", 1)[-1]
    if (parsed.hostname, parsed.port, database) != EXPECTED_TARGET:
        raise AssertionError("refusing target outside 127.0.0.1:55441/jobradar_local")
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    query["options"] = "-c default_transaction_read_only=on -c statement_timeout=120000"
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path,
                       urlencode(query, quote_via=quote), parsed.fragment))


def assert_equal(actual, expected, label):
    if actual != expected:
        raise AssertionError(f"{label}: expected {expected!r}, got {actual!r}")


def main():
    database_url = os.environ.get(
        "JOBRADAR_ACCEPTANCE_DATABASE_URL",
        "postgresql://faymeg@127.0.0.1:55441/jobradar_local",
    )
    os.environ.update({
        "DATABASE_BACKEND": "postgresql",
        "DATABASE_URL": read_only_url(database_url),
        "DB_STATEMENT_TIMEOUT": "0",
        "DB_POOL_MIN_SIZE": "1",
        "DB_POOL_MAX_SIZE": "4",
        "SESSION_SECRET": "enterprise-nature-accept-session",
        "SIGN_SECRET": "enterprise-nature-accept-signing",
        "CSRF_SECRET": "enterprise-nature-accept-csrf",
        "SYNC_SECRET": "enterprise-nature-accept-sync",
    })
    sys.path.insert(0, str(APP))
    import company_organization_contract as contract
    import db
    import hybrid_jobs
    import public_references
    import store

    connection = store.conn()
    try:
        identity = dict(connection.execute("""SELECT current_database() AS database,
            inet_server_port() AS port,
            current_setting('transaction_read_only') AS read_only""").fetchone())
        assert_equal(identity, {"database": "jobradar_local", "port": 55441,
                                "read_only": "on"}, "database identity")
        entity = dict(connection.execute("""SELECT COUNT(*) AS total,
            COUNT(*) FILTER (WHERE enterprise_nature_status IN (
              'MANUAL_CONFIRMED','SAFE_NORMALIZED','CONDITIONAL_NORMALIZED')) AS explicit,
            COUNT(*) FILTER (WHERE enterprise_nature_status IN (
              'PENDING_REVIEW','BLOCKED_CONFLICT','INVALID_SOURCE_ONLY')) AS pending,
            COUNT(*) FILTER (WHERE enterprise_nature_status='MANUAL_CONFIRMED') AS manual
          FROM employer_entities""").fetchone())
        entity = {key: int(value) for key, value in entity.items()}
        assert_equal(entity, {"total": EXPECTED_ENTITY_TOTAL,
                              "explicit": EXPECTED_EXPLICIT_ENTITIES,
                              "pending": EXPECTED_PENDING_ENTITIES,
                              "manual": 29}, "entity partition")
        batch = dict(connection.execute("""SELECT batch_status,expected_entity_count
            FROM company_organization_review_batches
           WHERE review_batch_id='enterprise-nature-ai-full-20260806-v1'""").fetchone())
        assert_equal(batch, {"batch_status": "APPLIED", "expected_entity_count": 16163},
                     "AI full batch")
        cte = store._opportunity_cte(hybrid=True)
        scope = "opening_quality<>'unpublished' AND TRIM(COALESCE(position,''))<>''"
        distribution_rows = connection.execute(cte + """ SELECT
            CASE WHEN enterprise_nature_status IN (
              'MANUAL_CONFIRMED','SAFE_NORMALIZED','CONDITIONAL_NORMALIZED')
            THEN canonical_enterprise_nature ELSE '待确认' END AS nature,
            COUNT(*) AS count
          FROM opportunities WHERE """ + scope + " GROUP BY nature ORDER BY nature").fetchall()
        nature_totals = {row["nature"]: int(row["count"]) for row in distribution_rows}
        assert_equal(sum(nature_totals.values()), EXPECTED_PUBLIC_TOTAL,
                     "public nature total")
        assert_equal(nature_totals["待确认"], EXPECTED_PENDING_PUBLIC,
                     "Pending public jobs")
        assert_equal(sum(count for nature, count in nature_totals.items()
                         if nature != "待确认"), EXPECTED_EXPLICIT_PUBLIC,
                     "explicit public jobs")

        job_facets = store.get_job_filter_facets(hybrid=True)
        job_facet_counts = {
            row["value"]: int(row["count"])
            for row in job_facets["enterpriseNatures"]
        }
        assert_equal(job_facet_counts, nature_totals, "job facet counts")
        for nature in ("央企", "集体企业", "待确认"):
            items, total, _, _ = store.search_job_opportunities(
                {"enterprise_nature": nature, "sort": "updated"},
                page=1, page_size=10, hybrid=True, list_view=True)
            assert_equal(total, nature_totals[nature], nature + " job filter total")
            if nature == "待确认":
                assert all(item["enterprise_nature"] is None for item in items)
            else:
                assert all(item["enterprise_nature"] == nature for item in items)
        central_or_other = store.search_job_opportunities(
            {"enterprise_nature": "央企,其他国有企业", "sort": "updated"},
            page=1, page_size=10, hybrid=True, list_view=True)[1]
        assert_equal(central_or_other,
                     nature_totals["央企"] + nature_totals["其他国有企业"],
                     "same-dimension OR")
        unfiltered_page1, unfiltered_total, _, _ = store.search_job_opportunities(
            {"sort": "updated"}, page=1, page_size=40, hybrid=True, list_view=True)
        unfiltered_page2 = store.search_job_opportunities(
            {"sort": "updated"}, page=2, page_size=40,
            hybrid=True, list_view=True)[0]
        assert_equal(unfiltered_total, EXPECTED_PUBLIC_TOTAL, "reset filter total")
        page_ids = [row["job_id"] for row in unfiltered_page1 + unfiltered_page2]
        assert_equal(len(page_ids), len(set(page_ids)), "pagination uniqueness")

        company_facets = store.get_company_filter_facets(hybrid=True)
        company_facet_counts = {
            row["value"]: int(row["count"])
            for row in company_facets["enterpriseNatures"]
        }
        assert_equal(sum(company_facet_counts.values()), 29361,
                     "company facet public universe")
        for nature in ("央企", "待确认"):
            companies, total, _, _ = store.list_companies(
                "acceptance-read-only", enterprise_nature=nature,
                page=1, page_size=10, sort="name", hybrid=True)
            assert_equal(total, company_facet_counts.get(nature, 0),
                         nature + " company filter")
            if nature == "待确认":
                assert all(row["enterprise_nature"] is None for row in companies)
            else:
                assert all(row["enterprise_nature"] == nature for row in companies)

        oppo = store.get_company_catalog(
            "acceptance-read-only", OPPO_ID, page=1, page_size=50, hybrid=True)
        assert_equal(oppo["total"], 41, "OPPO public jobs")
        assert_equal(oppo["company"]["enterprise_nature"], "民营企业",
                     "OPPO company detail nature")
        jiangxi = store.get_company_catalog(
            "acceptance-read-only", JIANGXI_COPPER_ID,
            page=1, page_size=50, hybrid=True)
        assert_equal(jiangxi["total"], 10, "Jiangxi Copper public jobs")
        assert_equal(jiangxi["company"]["enterprise_nature"], "民营企业",
                     "Jiangxi Copper company detail nature")

        oppo_target = store.get_job_opportunity_target(oppo["items"][0]["job_id"])
        if not oppo_target:
            oppo_target = store.get_opening_target(oppo["items"][0]["job_id"])
        projected = store.with_company_organization_contract(
            hybrid_jobs.overlay_rows([oppo_target])[0][0], formal_hybrid=True)
        assert_equal(projected["enterprise_nature"], "民营企业",
                     "job detail enterprise nature")

        china_mobile = store.get_company_catalog(
            "acceptance-read-only", CHINA_MOBILE_ID,
            page=1, page_size=20, hybrid=True)
        expected_mobile_references = {
            public_references.public_reference("organization", value)
            for value in CHINA_MOBILE_PENDING_ORGANIZATIONS
        }
        mobile_rows = {
            row["recruiting_organization_id"]: row
            for row in china_mobile["recruitingOrganizations"]
            if row["recruiting_organization_id"] in expected_mobile_references
        }
        assert_equal(set(mobile_rows), expected_mobile_references,
                     "China Mobile pending organizations")
        assert all(row["current_job_count_display"] == "岗位数据整理中"
                   for row in mobile_rows.values())

        result = {
            "database": identity,
            "entityPartition": entity,
            "publicJobs": {
                "total": EXPECTED_PUBLIC_TOTAL,
                "explicit": EXPECTED_EXPLICIT_PUBLIC,
                "pending": EXPECTED_PENDING_PUBLIC,
            },
            "publicJobNatureCounts": nature_totals,
            "companyFacetCounts": company_facet_counts,
            "filters": {"job": "PASS", "company": "PASS", "or": "PASS",
                        "pending": "PASS", "reset": "PASS"},
            "paginationAndSorting": "PASS",
            "oppoPublicJobs": oppo["total"],
            "jiangxiCopperPublicJobs": jiangxi["total"],
            "chinaMobilePendingOrganizations": sorted(mobile_rows),
        }
        print(json.dumps(result, ensure_ascii=False, indent=2))
        print("enterprise nature AI full PostgreSQL acceptance: PASS")
        return 0
    finally:
        connection.close()
        db.close_pool()


if __name__ == "__main__":
    raise SystemExit(main())
