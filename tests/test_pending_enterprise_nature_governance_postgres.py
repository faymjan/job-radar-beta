#!/usr/bin/env python3
"""Read-only production-candidate acceptance for the 32 Pending subjects."""

import os
import sys
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
EXPECTED_TARGET = ("127.0.0.1", 55441, "jobradar_local")
POLLUTED_PENDING_DIRECTORY_COUNT = 30
PUBLIC_COMPANY_TOTAL_AFTER_POLLUTION_EXCLUSION = 29361
POLLUTED_PRIMARY_SOURCE_REASON = "invalid_or_polluted_primary_source_value"


def read_only_url(value):
    parsed = urlsplit(value)
    database = parsed.path.rsplit("/", 1)[-1]
    if (parsed.hostname, parsed.port, database) != EXPECTED_TARGET:
        raise AssertionError("refusing target outside 127.0.0.1:55441/jobradar_local")
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    query["options"] = "-c default_transaction_read_only=on -c statement_timeout=120000"
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path,
                       urlencode(query, quote_via=quote), parsed.fragment))


os.environ.update({
    "DATABASE_BACKEND": "postgresql",
    "DATABASE_URL": read_only_url(os.environ.get(
        "JOBRADAR_ACCEPTANCE_DATABASE_URL",
        "postgresql://faymeg@127.0.0.1:55441/jobradar_local",
    )),
    "DB_STATEMENT_TIMEOUT": "0",
    "SESSION_SECRET": "pending-governance-session-secret",
    "SIGN_SECRET": "pending-governance-sign-secret",
    "CSRF_SECRET": "pending-governance-csrf-secret",
    "SYNC_SECRET": "pending-governance-sync-secret",
})
sys.path.insert(0, str(APP))

import public_references  # noqa: E402
import server  # noqa: E402
import store  # noqa: E402


def scalar_values(value):
    if isinstance(value, dict):
        for child in value.values():
            yield from scalar_values(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            yield from scalar_values(child)
    elif isinstance(value, str):
        yield value


def main():
    connection = store.conn()
    identity = dict(connection.execute("""SELECT current_database() AS database,
        inet_server_port() AS port,
        current_setting('transaction_read_only') AS read_only""").fetchone())
    assert identity == {
        "database": "jobradar_local", "port": 55441, "read_only": "on"
    }, identity
    pending_rows = [dict(row) for row in connection.execute("""SELECT employer_id,
            canonical_name,enterprise_nature_status
          FROM employer_entities
         WHERE enterprise_nature IS NULL
           AND enterprise_nature_status IN (
                 'PENDING_REVIEW','BLOCKED_CONFLICT','INVALID_SOURCE_ONLY')
         ORDER BY employer_id""").fetchall()]
    polluted_directory_rows = [dict(row) for row in connection.execute("""SELECT
            employer_id,canonical_name,enterprise_nature_status
          FROM employer_entities
         WHERE enterprise_nature_status IN (
             'PENDING_REVIEW','BLOCKED_CONFLICT','INVALID_SOURCE_ONLY')
           AND public_quality_status='LOCATION_PENDING'
           AND LOWER(COALESCE(enterprise_nature_conflict_reason,'')) LIKE ?
         ORDER BY employer_id""", (
             "%" + POLLUTED_PRIMARY_SOURCE_REASON + "%",)).fetchall()]
    company_scope_where = " AND ".join(
        store._public_company_predicates("e", jobs_alias="jobs"))
    public_company_ids = {
        str(row["employer_id"]) for row in connection.execute(
            store._employer_catalog_cte(hybrid=True) + """
            SELECT e.employer_id FROM employer_entities e
            LEFT JOIN company_job_aggregates jobs ON jobs.employer_id=e.employer_id
            WHERE """ + company_scope_where).fetchall()
    }
    public_jobs = [dict(row) for row in connection.execute(
        store._opportunity_cte(hybrid=True) + """ SELECT * FROM opportunities
         WHERE opening_quality<>'unpublished'
           AND TRIM(COALESCE(position,''))<>''
           AND canonical_employer_id IN (
             SELECT employer_id FROM employer_entities
              WHERE enterprise_nature IS NULL
                AND enterprise_nature_status IN (
                  'PENDING_REVIEW','BLOCKED_CONFLICT','INVALID_SOURCE_ONLY'))
         ORDER BY canonical_employer_id,job_id""").fetchall()]
    connection.close()

    assert len(pending_rows) == 32, len(pending_rows)
    assert len(public_jobs) == 1662, len(public_jobs)
    assert len(polluted_directory_rows) == POLLUTED_PENDING_DIRECTORY_COUNT
    polluted_directory_ids = {
        str(row["employer_id"]) for row in polluted_directory_rows
    }
    assert not (public_company_ids & polluted_directory_ids), (
        public_company_ids & polluted_directory_ids)
    assert len(public_company_ids) == PUBLIC_COMPANY_TOTAL_AFTER_POLLUTION_EXCLUSION
    catalog_stats = store.get_company_catalog_stats(hybrid=True)
    assert catalog_stats["public_company_total"] == (
        PUBLIC_COMPANY_TOTAL_AFTER_POLLUTION_EXCLUSION), catalog_stats
    company_facets = store.get_company_filter_facets(hybrid=True)
    facet_values = company_facets.get("enterpriseNatures") or []
    assert sum(int(item.get("count") or 0) for item in facet_values) == (
        PUBLIC_COMPANY_TOTAL_AFTER_POLLUTION_EXCLUSION), company_facets
    search_items, _, _, _ = store.list_companies(
        "acceptance-read-only", keyword="opt", page=1, page_size=50,
        sort="name", hybrid=True)
    assert not (polluted_directory_ids & {
        str(item.get("company_key") or item.get("canonical_employer_id") or "")
        for item in search_items
    }), search_items
    # The detail query uses the same exact public scope. Check representative
    # records through the catalog function as well as the full SQL intersection
    # above, while keeping this read-only acceptance bounded.
    detail_samples = sorted(polluted_directory_ids)[::max(1, len(polluted_directory_ids) // 3)][:3]
    for employer_id in detail_samples:
        assert store.get_company_catalog(
            "acceptance-read-only", employer_id, page=1, page_size=1,
            hybrid=True) is None, employer_id
    pending_ids = {row["employer_id"] for row in pending_rows}
    pending_names = {str(row["canonical_name"] or "") for row in pending_rows}
    assert {
        row["canonical_employer_id"] for row in public_jobs
        if row.get("canonical_employer_id")
    } <= pending_ids

    for row in public_jobs:
        public = server._job_public(
            row, include_internal=False, full_content_access=False)
        values = set(scalar_values(public))
        assert public_references.is_public_reference(public["job_id"], "job")
        assert public_references.is_public_reference(
            public["canonical_employer_id"], "company")
        assert row["job_id"] not in values
        assert row["canonical_employer_id"] not in values
        assert not (pending_names & values), pending_names & values
        assert public["canonical_employer_name"] == "规范主体待确认"
        assert public["job_display_subject"] == "岗位展示主体待确认"
        assert public["source_display_subject"] == "来源主体待确认"
        if row.get("recruiting_organization_name"):
            assert public["recruiting_organization_name"] == "招聘组织待确认"
        assert public.get("apply_url") is None
        assert public.get("apply_urls") == []
        assert "notice_url" not in public

    # The jobs remain searchable and safely projected even though their
    # polluted aggregate employers have no ordinary company-directory entry.
    assert any(row["canonical_employer_id"] in polluted_directory_ids
               for row in public_jobs)

    for row in pending_rows:
        public = server._company_public({
            **row,
            "company_key": row["employer_id"],
            "canonical_employer_id": row["employer_id"],
            "company": row["canonical_name"],
            "company_name": row["canonical_name"],
            "canonical_employer_name": row["canonical_name"],
            "public_job_count": 0,
        })
        values = set(scalar_values(public))
        assert row["employer_id"] not in values
        assert row["canonical_name"] not in values, {
            key: value for key, value in public.items()
            if str(value) == str(row["canonical_name"])
        }
        assert public["canonical_employer_name"] == "规范主体待确认"

    ledger = store.list_enterprise_nature_pending_governance()
    assert ledger["total"] == 32
    assert {row["employer_id"] for row in ledger["items"]} == pending_ids
    assert sum(row["public_job_count"] for row in ledger["items"]) == 1662
    target = max(ledger["items"], key=lambda item: item["public_job_count"])
    detail = store.get_enterprise_nature_pending_governance(
        target["employer_id"], page=1, page_size=50)
    assert detail and detail["entity"]["employer_id"] == target["employer_id"]
    assert detail["entity"]["canonical_name"] == target["canonical_name"]
    assert detail["totalJobs"] == target["public_job_count"]
    assert all(job["canonical_employer_id"] == target["employer_id"]
               for job in detail["jobs"])

    preload = store.preload_public_references(hybrid=True)
    assert preload["preload_count"] >= len(public_company_ids)
    for employer_id in polluted_directory_ids:
        reference = public_references._derive_reference("company", employer_id)
        assert store.resolve_public_reference("company", reference) is None

    assert server._is_faymeg_governance_admin({
        "role": "superadmin", "email": "FAYMEG@qq.com"
    })
    assert not server._is_faymeg_governance_admin({
        "role": "superadmin", "email": "other@example.test"
    })
    assert not server._is_faymeg_governance_admin({
        "role": "admin", "email": "faymeg@qq.com"
    })

    print({
        "database": identity,
        "pendingEntities": len(pending_rows),
        "pendingPublicJobs": len(public_jobs),
        "ordinaryRawValueLeaks": 0,
        "ordinaryPendingLinks": 0,
        "faymegRawGovernance": "PASS",
        "otherAccountAccessPredicate": "DENIED",
    })
    print("pending enterprise nature governance PostgreSQL acceptance: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
