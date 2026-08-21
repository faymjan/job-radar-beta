#!/usr/bin/env python3
"""PostgreSQL acceptance for the public subject-name projection guard."""

import os
import sys
from collections import Counter


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
os.environ.setdefault("DATABASE_BACKEND", "postgresql")
os.environ.setdefault(
    "DATABASE_URL", "postgresql://faymeg@127.0.0.1:55441/jobradar_local")
os.environ.setdefault("SESSION_SECRET", "public-subject-postgres-session-secret")
os.environ.setdefault("SIGN_SECRET", "public-subject-postgres-sign-secret")
os.environ.setdefault("CSRF_SECRET", "public-subject-postgres-csrf-secret")
os.environ.setdefault("SYNC_SECRET", "public-subject-postgres-sync-secret")
sys.path.insert(0, APP)

import public_contracts  # noqa: E402
import public_references  # noqa: E402
import server  # noqa: E402
import store  # noqa: E402


SUBJECT_FIELDS = (
    ("canonical_employer_name", "canonical"),
    ("company", "company"),
    ("company_name", "company"),
    ("job_display_subject", "job_display"),
    ("source_display_subject", "source"),
    ("recruiting_organization_name", "recruiting_organization"),
)
LEGAL_COUNTEREXAMPLES = (
    "OPPO", "3M", "IBM", "AMD", "SAP", "SHEIN", "58同城", "B站",
    "A.O.史密斯", "Recruitment", "AppLovin",
)
PROTECTED_TABLES = (
    "raw_job_source_record", "job_source_records", "job_openings", "jobs",
    "employer_entities", "employer_aliases", "job_subject_assignments",
)


def table_counts(connection):
    return {
        table: int(connection.execute("SELECT COUNT(*) FROM " + table).fetchone()[0])
        for table in PROTECTED_TABLES
    }


def assert_no_public_leak(item, identity):
    for field, kind in SUBJECT_FIELDS:
        if field not in item:
            continue
        value = item.get(field)
        if not public_contracts.normalize_text(value):
            continue
        result = public_contracts.validate_public_subject_name(value, item, kind)
        assert result["is_public_safe"], (identity, field, value, result)
    assert not public_contracts.extract_internal_subject_tokens(
        item.get("summary_text")), (identity, item.get("summary_text"))


def scalar_values(value):
    if isinstance(value, dict):
        for child in value.values():
            yield from scalar_values(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            yield from scalar_values(child)
    elif value is not None:
        yield str(value)


def main():
    connection = store.conn()
    connection.execute("SET statement_timeout = 120000")
    before_counts = table_counts(connection)
    raw_rows = [dict(row) for row in connection.execute(
        store._opportunity_cte(hybrid=True) + """
        SELECT * FROM opportunities
         WHERE opening_quality<>'unpublished'
           AND TRIM(COALESCE(position,''))<>''
         ORDER BY job_id
        """).fetchall()]
    employer_rows = [dict(row) for row in connection.execute(
        "SELECT * FROM employer_entities ORDER BY employer_id").fetchall()]
    company_scope_where = " AND ".join(
        store._public_company_predicates("e", jobs_alias="jobs"))
    public_company_ids = {
        str(row["employer_id"]) for row in connection.execute(
            store._employer_catalog_cte(hybrid=True) + """
            SELECT e.employer_id FROM employer_entities e
            LEFT JOIN company_job_aggregates jobs ON jobs.employer_id=e.employer_id
            WHERE """ + company_scope_where + " ORDER BY e.employer_id").fetchall()
    }
    raw_examples = [dict(row) for row in connection.execute("""
        SELECT employer_id,canonical_name,enterprise_nature,
               enterprise_nature_status,public_quality_evidence
          FROM employer_entities
         WHERE canonical_name LIKE 'opt%'
         ORDER BY employer_id LIMIT 20
    """).fetchall()]
    connection.close()

    public_job_ids = {str(row.get("job_id") or "") for row in raw_rows}
    public_organization_ids = {
        str(row.get("recruiting_organization_id") or "")
        for row in raw_rows if str(row.get("recruiting_organization_id") or "")
    }
    assert len(public_job_ids) == 48447, len(public_job_ids)
    # The visibility/ledger split deliberately excludes the 188 OPT-like
    # entities from the ordinary directory while preserving the 29,580
    # canonical entity universe.
    assert len(public_company_ids) == 29173, len(public_company_ids)

    preload = store.preload_public_references(hybrid=True)
    assert preload["preload_count"] == (
        len(public_job_ids) + len(public_company_ids) + len(public_organization_ids)
    ), preload
    sample_job_id = min(public_job_ids)
    sample_job_reference = public_references.public_reference("job", sample_job_id)
    assert store.resolve_public_reference("job", sample_job_reference) == sample_job_id
    preload_metrics = public_references.public_reference_metrics()
    assert preload_metrics["cache_hit"] >= 1, preload_metrics
    assert preload_metrics["resolve_duration_ms"] >= 0, preload_metrics

    raw_suspicious_jobs = 0
    for row in raw_rows:
        if any(
            public_contracts.normalize_text(row.get(field))
            and not public_contracts.validate_public_subject_name(
                row.get(field), row, kind)["is_public_safe"]
            for field, kind in SUBJECT_FIELDS
        ):
            raw_suspicious_jobs += 1
        public = server._job_public(
            row, include_internal=False, full_content_access=False)
        assert_no_public_leak(public, row.get("job_id"))
        values = set(scalar_values(public))
        assert public_references.is_public_reference(public["job_id"], "job")
        assert row["job_id"] not in values
        if row.get("canonical_employer_id"):
            assert public_references.is_public_reference(
                public.get("canonical_employer_id"), "company")
            assert row["canonical_employer_id"] not in values
        if (row.get("canonical_employer_id")
                and row.get("enterprise_nature_status")
                in store.company_org.PENDING_STATUSES):
            assert public.get("apply_url") is None
            assert public.get("apply_urls") == []
    assert raw_suspicious_jobs > 0

    employer_by_id = {
        str(row.get("employer_id") or ""): row for row in employer_rows
    }
    public_company_count = 0
    for employer_id in sorted(public_company_ids):
        row = dict(employer_by_id[employer_id])
        row.update({
            "company_key": employer_id,
            "canonical_employer_id": employer_id,
            "company": row.get("canonical_name"),
            "company_name": row.get("canonical_name"),
            "canonical_employer_name": row.get("canonical_name"),
        })
        public = server._company_public(row)
        assert_no_public_leak(public, employer_id)
        assert public_references.is_public_reference(
            public["canonical_employer_id"], "company")
        assert employer_id not in set(scalar_values(public))
        public_company_count += 1
    assert public_company_count == 29173

    for value in LEGAL_COUNTEREXAMPLES:
        result = public_contracts.validate_public_subject_name(
            value, {}, "company")
        assert result["is_public_safe"], (value, result)
        assert result["display_value"] == value

    connection = store.conn()
    after_counts = table_counts(connection)
    after_examples = [dict(row) for row in connection.execute("""
        SELECT employer_id,canonical_name,enterprise_nature,
               enterprise_nature_status,public_quality_evidence
          FROM employer_entities
         WHERE canonical_name LIKE 'opt%'
         ORDER BY employer_id LIMIT 20
    """).fetchall()]
    nature_counts = Counter(
        (row["enterprise_nature"], row["enterprise_nature_status"])
        for row in connection.execute(
            "SELECT enterprise_nature,enterprise_nature_status FROM employer_entities")
    )
    connection.close()
    assert before_counts == after_counts, (before_counts, after_counts)
    assert raw_examples == after_examples
    assert raw_examples, "expected preserved raw opt evidence"
    assert sum(nature_counts.values()) == before_counts["employer_entities"]

    print({
        "public_jobs": len(public_job_ids),
        "public_companies": public_company_count,
        "public_reference_preload": preload["preload_count"],
        "raw_suspicious_jobs": raw_suspicious_jobs,
        "public_leaked_records": 0,
        "protected_table_counts_unchanged": True,
        "legal_counterexamples": len(LEGAL_COUNTEREXAMPLES),
    })
    print("public subject PostgreSQL acceptance: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
