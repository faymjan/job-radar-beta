#!/usr/bin/env python3
"""Read-only R6/R8 acceptance for the isolated catalog rehearsal database."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import catalog_pg_sync as sync


COMPANY_GATES = {
    "OPPO": ("co_88593a0892e1667fd2", 41),
    "江西铜业": ("co_f8637294dbff658c58", 10),
    "南方财经": ("co_745d3105ebb9315c93", 7),
}
CHINA_MOBILE_EMPLOYER_ID = "co_c912e498d859b24c52"
CHINA_MOBILE_PENDING_ORGANIZATIONS = {
    "org_8effbe1f73bde8e9ab9b",
    "org_832f03cf604229673237",
}


def _scalar(connection, sql, params=()) -> int:
    return int(connection.execute(sql, params).fetchone()[0] or 0)


def _normalized(value) -> str:
    return re.sub(
        r"[\s/·｜|、，,（）()\-_:：；;]+", "", str(value or "").strip()
    ).lower()


def _normalized_url(value) -> str:
    value = str(value or "").strip()
    if not value:
        return ""
    parsed = urlsplit(value)
    query = [
        (key, item)
        for key, item in parse_qsl(parsed.query, keep_blank_values=True)
        if not key.lower().startswith("utm_")
    ]
    return urlunsplit(
        (parsed.scheme.lower(), parsed.netloc.lower(), parsed.path.rstrip("/"),
         urlencode(sorted(query)), "")
    )


def _display_title(row) -> str:
    position = str(row.get("position") or "").strip()
    if row.get("record_kind") == "collection":
        return "招聘岗位范围（待细分）"
    if not position or re.search(
            r"具体岗位未公开|具体参见官网|详见官网|岗位详见|职位详见|具体看官网",
            position):
        return str(row.get("position_scope") or "").strip() or "在招岗位"
    return position


def _display_fingerprint(row) -> str:
    """Mirror the public CompanyJobCard fields used by the frozen audit."""
    return "|".join((
        _normalized(row.get("job_display_subject")
                    or row.get("recruiting_organization_name")
                    or row.get("company")),
        _normalized(_display_title(row)),
        _normalized(row.get("location")),
        _normalized(row.get("batch") or row.get("employment_type")),
        _normalized(row.get("audience_type")),
        _normalized_url(row.get("apply_url")),
        str(row.get("last_change_at") or row.get("first_seen_at") or "")[:10],
    ))


def _possible_match_group_count(connection, store) -> int:
    rows = connection.execute(store._opportunity_cte(hybrid=True) + """ SELECT
        opp.canonical_employer_id,opp.job_id,opp.root_job_id,opp.position,
        opp.position_scope,opp.location,opp.batch,opp.apply_url,
        opp.first_seen_at,opp.last_change_at,opp.record_kind,
        opp.recruiting_organization_name,opp.job_display_subject,opp.company,
        enrichment.employment_type,
        COALESCE(eligibility.audience_type,'UNCERTAIN') AS audience_type
      FROM opportunities opp
      LEFT JOIN job_enrichments enrichment
        ON enrichment.job_id=COALESCE(opp.parent_job_id,opp.job_id)
      LEFT JOIN job_graduate_eligibility eligibility
        ON eligibility.job_id=opp.root_job_id
     WHERE TRIM(COALESCE(opp.canonical_employer_id,''))<>''""").fetchall()
    groups = defaultdict(list)
    for raw_row in rows:
        row = dict(raw_row)
        groups[(row["canonical_employer_id"], _display_fingerprint(row))].append(row)
    return sum(
        len({str(row.get("root_job_id") or "") for row in members}) != 1
        or len({_normalized(row.get("position")) for row in members}) != 1
        for members in groups.values()
        if len(members) > 1
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target-url", required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    sync.guard_target_url(args.target_url)
    import psycopg
    with psycopg.connect(sync.read_only_url(args.target_url)) as direct:
        identity = sync.database_identity(direct)
        users = sync.table_snapshot(direct, "users")
    os.environ.update({
        "DATABASE_BACKEND": "postgresql",
        "DATABASE_URL": sync.read_only_url(args.target_url),
        "SESSION_SECRET": "rehearsal-audit-session-secret",
        "SIGN_SECRET": "rehearsal-audit-sign-secret",
        "CSRF_SECRET": "rehearsal-audit-csrf-secret",
        "SYNC_SECRET": "rehearsal-audit-sync-secret",
        "ENABLE_HYBRID_JOB_READ": "1",
    })
    app_dir = str(sync.ROOT / "app")
    if app_dir not in sys.path:
        sys.path.insert(0, app_dir)
    import db
    import public_references
    import store
    connection = store.conn()
    try:
        migration = connection.execute(
            "SELECT MAX(version),COUNT(*) FROM schema_migrations").fetchone()
        employer_count = _scalar(connection, "SELECT COUNT(*) FROM employer_entities")
        pending_rows = connection.execute(
            """SELECT enterprise_nature_status,COUNT(*)
                 FROM employer_entities
                WHERE enterprise_nature IS NULL
                  AND enterprise_nature_status IN (
                    'PENDING_REVIEW','INVALID_SOURCE_ONLY','BLOCKED_CONFLICT')
                GROUP BY enterprise_nature_status""").fetchall()
        pending = {row[0]: int(row[1]) for row in pending_rows}
        public_jobs = _scalar(
            connection,
            store._opportunity_cte(hybrid=True) + """
            SELECT COUNT(*) FROM opportunities
             WHERE opening_quality<>'unpublished'
               AND TRIM(COALESCE(position,''))<>''""",
        )
        company_where = " AND ".join(
            store._public_company_predicates("e", jobs_alias="jobs"))
        company_cte = store._employer_catalog_cte(hybrid=True)
        public_companies = _scalar(
            connection,
            company_cte + """
            SELECT COUNT(*) FROM employer_entities e
            LEFT JOIN company_job_aggregates jobs ON jobs.employer_id=e.employer_id
            WHERE """ + company_where,
        )
        company_counts = {}
        for label, (employer_id, expected) in COMPANY_GATES.items():
            actual = _scalar(
                connection,
                company_cte + """
                SELECT COALESCE(jobs.public_job_count,0)
                  FROM employer_entities e
                  LEFT JOIN company_job_aggregates jobs
                    ON jobs.employer_id=e.employer_id
                 WHERE e.employer_id=?""",
                (employer_id,),
            )
            company_counts[label] = {
                "expected": expected, "actual": actual,
                "passed": actual == expected,
            }
        mismatch_count = _scalar(
            connection,
            company_cte + """
            SELECT COUNT(*) FROM (
              SELECT e.employer_id,COALESCE(jobs.public_job_count,0) stored_count,
                     COUNT(DISTINCT company_jobs.job_id) recomputed_count
                FROM employer_entities e
                LEFT JOIN company_job_aggregates jobs
                  ON jobs.employer_id=e.employer_id
                LEFT JOIN company_jobs ON company_jobs.employer_id=e.employer_id
               WHERE """ + company_where + """
               GROUP BY e.employer_id,jobs.public_job_count
            ) compared WHERE stored_count<>recomputed_count""",
        )
        possible_match_groups = _possible_match_group_count(connection, store)
        invalid_fk_constraints = _scalar(
            connection,
            "SELECT COUNT(*) FROM pg_constraint WHERE contype='f' AND NOT convalidated",
        )
        deferred_orphans = {
            "parent_employer_id": _scalar(connection, """
                SELECT COUNT(*) FROM employer_entities e
                LEFT JOIN employer_entities parent
                  ON parent.employer_id=e.parent_employer_id
                WHERE e.parent_employer_id IS NOT NULL
                  AND parent.employer_id IS NULL"""),
            "enterprise_nature_evidence_id": _scalar(connection, """
                SELECT COUNT(*) FROM employer_entities e
                LEFT JOIN company_field_evidence evidence
                  ON evidence.evidence_id=e.enterprise_nature_evidence_id
                WHERE e.enterprise_nature_evidence_id IS NOT NULL
                  AND evidence.evidence_id IS NULL"""),
            "enterprise_nature_review_batch_id": _scalar(connection, """
                SELECT COUNT(*) FROM employer_entities e
                LEFT JOIN company_organization_review_batches batch
                  ON batch.review_batch_id=e.enterprise_nature_review_batch_id
                WHERE e.enterprise_nature_review_batch_id IS NOT NULL
                  AND batch.review_batch_id IS NULL"""),
        }
        invalid_unique_indexes = _scalar(
            connection,
            "SELECT COUNT(*) FROM pg_index WHERE indisunique AND NOT indisvalid",
        )
        unknown_match_users = _scalar(connection, """
            SELECT COUNT(DISTINCT m.user_id) FROM user_job_matches m
            LEFT JOIN users u ON u.user_id=m.user_id WHERE u.user_id IS NULL""")
        lineage_counts = {
            table: _scalar(connection, "SELECT COUNT(*) FROM " + sync._quote(table))
            for table in (
                "company_field_evidence", "company_organization_change_history",
                "job_subject_assignments", "raw_job_source_record",
                "fusion_source_job_record",
            )
        }
    finally:
        connection.close()
        db.close_pool()
    china_mobile = store.get_company_catalog(
        "pg16-rehearsal-audit", CHINA_MOBILE_EMPLOYER_ID,
        page=1, page_size=20, hybrid=True)
    expected_organization_references = {
        public_references.public_reference("organization", organization_id)
        for organization_id in CHINA_MOBILE_PENDING_ORGANIZATIONS
    }
    rows = {
        row["recruiting_organization_id"]: row
        for row in (china_mobile or {}).get("recruitingOrganizations", [])
        if row["recruiting_organization_id"] in expected_organization_references
    }
    china_mobile_passed = set(rows) == expected_organization_references and all(
        row.get("current_job_count") == 0
        and row.get("current_job_count_status") == "PENDING_SPLIT"
        and row.get("current_job_count_display") == "岗位数据整理中"
        for row in rows.values()
    )
    db.close_pool()
    gates = {
        "postgresql_16_port_55442": (
            160000 <= identity["server_version_num"] < 170000
            and identity["port"] == 55442),
        "migration_0026": migration[0] == "0026",
        "employer_entities_29580": employer_count == 29580,
        "public_jobs_48447": public_jobs == 48447,
        "public_companies_29361": public_companies == 29361,
        "pending_32": sum(pending.values()) == 32,
        "pending_distribution_5_26_1": pending == {
            "PENDING_REVIEW": 5,
            "INVALID_SOURCE_ONLY": 26,
            "BLOCKED_CONFLICT": 1,
        },
        "company_counts": all(row["passed"] for row in company_counts.values()),
        "china_mobile_pending_labels": china_mobile_passed,
        "possible_match_groups_12": possible_match_groups == 12,
        "foreign_key_orphans_0": (
            invalid_fk_constraints == 0 and not any(deferred_orphans.values())),
        "unique_duplicates_0": invalid_unique_indexes == 0,
        "production_users_6": users["count"] == 6,
        "unknown_match_users_0": unknown_match_users == 0,
        "company_count_mismatch_0": mismatch_count == 0,
    }
    payload = {
        "status": "PASS" if all(gates.values()) else "FAIL",
        "database_write_count": 0,
        "identity": identity,
        "migration_max": migration[0],
        "migration_rows": int(migration[1]),
        "employer_entities": employer_count,
        "public_jobs": public_jobs,
        "public_companies": public_companies,
        "pending": pending,
        "company_counts": company_counts,
        "china_mobile_pending_organizations": len(rows),
        "possible_match_groups": possible_match_groups,
        "invalid_fk_constraints": invalid_fk_constraints,
        "deferred_orphans": deferred_orphans,
        "invalid_unique_indexes": invalid_unique_indexes,
        "users": users,
        "unknown_match_users": unknown_match_users,
        "company_count_mismatches": mismatch_count,
        "lineage_counts": lineage_counts,
        "gates": gates,
    }
    rendered = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0 if payload["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
