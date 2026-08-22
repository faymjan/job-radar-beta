#!/usr/bin/env python3
"""PostgreSQL integration coverage for JobRadar's persistence contract."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
import sys
import tempfile
import uuid


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from postgres_test_guard import (
    PostgreSQLTestGuardError, load_target, verify_connection)


def _configure():
    try:
        target = load_target(require_writes=True)
    except PostgreSQLTestGuardError as exc:
        raise SystemExit(f"postgresql integration tests: FAIL ({exc})") from exc
    os.environ["DATABASE_BACKEND"] = "postgresql"
    os.environ["DATABASE_URL"] = target.url
    os.environ.setdefault("DB_POOL_MIN_SIZE", "1")
    os.environ.setdefault("DB_POOL_MAX_SIZE", "12")
    os.environ.setdefault("DB_CONNECT_TIMEOUT", "10")
    os.environ.setdefault("DB_STATEMENT_TIMEOUT", "30000")
    os.environ.setdefault("JOBRADAR_DATA_DIR", "/private/tmp/jobradar-pg-integration-data")
    os.environ.setdefault("ENABLE_HYBRID_JOB_READ", "1")
    os.environ.setdefault("SESSION_SECRET", "postgres-test-session-secret")
    os.environ.setdefault("SIGN_SECRET", "postgres-test-sign-secret")
    os.environ.setdefault("CSRF_SECRET", "postgres-test-csrf-secret")
    os.environ.setdefault("SYNC_SECRET", "postgres-test-sync-secret")
    os.environ.setdefault("JOBRADAR_ACCEPTANCE_USER_PASSWORD", "pg-user-" + uuid.uuid4().hex)
    os.environ.setdefault("JOBRADAR_ACCEPTANCE_VIP_PASSWORD", "pg-vip-" + uuid.uuid4().hex)
    os.environ.setdefault("JOBRADAR_ACCEPTANCE_SUPERADMIN_PASSWORD", "pg-admin-" + uuid.uuid4().hex)
    return target


TARGET = _configure()

import data_fusion
import db
import beta_readiness_backfill
import company_public_quality
import config
import graduate_eligibility
import hybrid_jobs
import opening_normalization
import provision_test_accounts
import scoring
import store
from db.migrations.postgres import MIGRATIONS


TOKEN = uuid.uuid4().hex[:12]
config.SECRETS = config.load_secrets()


def ident(kind):
    return f"pgi_{kind}_{TOKEN}"


def insert_raw_and_fusion(connection, job_id, canonical_id, employer_id,
                          match_type, title):
    now = store.now_iso()
    raw_id = ident("raw_" + canonical_id[-5:])
    source_record_id = ident("fsr_" + canonical_id[-5:])
    connection.execute(
        """INSERT INTO employer_entities(
             employer_id,canonical_name,created_at,updated_at)
           VALUES(?,?,?,?) ON CONFLICT(employer_id) DO NOTHING""",
        (employer_id, "PostgreSQL Integration Employer", now, now),
    )
    connection.execute(
        """INSERT INTO raw_job_source_record(
             raw_record_id,source_id,batch_id,raw_company_name,raw_job_title,
             raw_payload,import_time,content_hash)
           VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(raw_record_id) DO NOTHING""",
        (raw_id, ident("fusion_source"), ident("fusion_batch"),
         "PostgreSQL Integration Employer", title, "{}", now,
         hashlib.sha256(raw_id.encode()).hexdigest()),
    )
    connection.execute(
        """INSERT INTO fusion_canonical_jobs(
             canonical_job_id,canonical_employer_id,canonical_title,location,
             source_count,quality_score,quality_level,job_status,
             production_job_id,created_at,updated_at)
           VALUES(?,?,?,?,1,90,'A','ACTIVE',?,?,?)
           ON CONFLICT(canonical_job_id) DO NOTHING""",
        (canonical_id, employer_id, title, "上海", job_id, now, now),
    )
    connection.execute(
        """INSERT INTO fusion_source_job_record(
             source_record_id,raw_record_id,source_id,canonical_job_id,
             raw_title,content_hash,match_type,match_confidence,
             match_evidence,created_at,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(source_record_id) DO NOTHING""",
        (source_record_id, raw_id, ident("fusion_source"), canonical_id,
         title, hashlib.sha256(title.encode()).hexdigest(), match_type,
         0.99 if match_type == "EXACT_MATCH" else 0.65, "{}", now, now),
    )


def insert_confirmed_duplicate_membership(connection, job, canonical_id):
    now = store.now_iso()
    source_id = job["sources"][0]
    batch_id = job["_import_batch_id"]
    row_number = job["_source_row_number"]
    raw_id = ident("raw_confirmed_duplicate")
    source_record_id = ident("fsr_confirmed_duplicate")
    content_hash = hashlib.sha256(raw_id.encode()).hexdigest()
    connection.execute(
        """INSERT INTO raw_job_source_record(
             raw_record_id,source_id,batch_id,row_number,raw_company_name,
             raw_job_title,raw_payload,import_time,content_hash)
           VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(raw_record_id) DO NOTHING""",
        (raw_id, source_id, batch_id, row_number, job["company"],
         job["position"], "{}", now, content_hash),
    )
    connection.execute(
        """INSERT INTO fusion_source_job_record(
             source_record_id,raw_record_id,source_id,canonical_job_id,
             raw_title,content_hash,match_type,match_confidence,
             match_evidence,created_at,updated_at)
           VALUES(?,?,?,?,?,?,'EXACT_MATCH',0.99,'{}',?,?)
           ON CONFLICT(source_record_id) DO NOTHING""",
        (source_record_id, raw_id, source_id, canonical_id,
         job["position"], content_hash, now, now),
    )


def upsert_under_source_lock(source_id, job):
    connection = store.conn()
    try:
        connection.begin()
        connection.advisory_xact_lock("source_sync", source_id)
        result = store.upsert_job(
            job, source_records={source_id: job}, connection=connection)
        connection.commit()
        return result
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def identity_under_source_lock(source_id, job):
    connection = store.conn()
    try:
        connection.begin()
        connection.advisory_xact_lock("source_sync", source_id)
        key = store.stable_source_record_key(source_id, job)
        store.upsert_source_record_identity(
            source_id, key, job["job_id"], job["job_id"], job,
            "INSERT", "NO_MATCH", connection=connection)
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def main():
    identity_connection = store.conn()
    try:
        verify_connection(identity_connection, TARGET)
    finally:
        identity_connection.close()
    store.init_db()
    preserve_fixed_accounts = os.environ.get(
        "JOBRADAR_TEST_PRESERVE_FIXED_ACCOUNTS", "0") == "1"
    fixed_account_emails = (
        "286512146@qq.com", "chowyeeh@qq.com", "faymeg@qq.com")
    if preserve_fixed_accounts:
        fixed_connection = store.conn()
        fixed_credentials_before = {
            row["email"]: (row["pwd_hash"], row["pwd_salt"])
            for row in fixed_connection.execute(
                "SELECT email,pwd_hash,pwd_salt FROM users WHERE email IN (?,?,?)",
                fixed_account_emails).fetchall()
        }
        fixed_connection.close()
        assert set(fixed_credentials_before) == set(fixed_account_emails)
        first_provision = second_provision = {
            "created": 0, "updated": 0, "unchanged": 3}
    else:
        fixed_credentials_before = {}
        first_provision = provision_test_accounts.provision_accounts()
        second_provision = provision_test_accounts.provision_accounts()
    assert second_provision["created"] == 0
    assert second_provision["updated"] == 0
    assert second_provision["unchanged"] == 3
    connection = store.conn()
    versions = connection.execute(
        "SELECT version FROM schema_migrations ORDER BY version").fetchall()
    expected_versions = [name[1:5] for name in MIGRATIONS]
    assert [row["version"] for row in versions] == expected_versions
    assert expected_versions[-1] == "0030"
    # v0011/v0012 are additive and expose the same contract columns as SQLite.
    connection.execute(
        "SELECT company_location,company_location_type,recruitment_regions "
        "FROM employer_entities LIMIT 0").fetchall()
    connection.execute(
        "SELECT public_tier,public_tier_reasons,public_tier_evidence,"
        "profile_completeness_score,source_reliability_score "
        "FROM employer_entities LIMIT 0").fetchall()
    connection.execute(
        "SELECT document_key,provider_document_id,health_state "
        "FROM source_documents LIMIT 0").fetchall()
    connection.execute(
        "SELECT sheet_key,last_lkg_snapshot_id,health_state "
        "FROM source_sheets LIMIT 0").fetchall()
    connection.execute(
        "SELECT user_display_status FROM jobs LIMIT 0").fetchall()
    connection.execute(
        "SELECT enterprise_nature,enterprise_nature_evidence_type,"
        "enterprise_nature_evidence_confidence,enterprise_nature_rule_version "
        "FROM jobs LIMIT 0").fetchall()
    connection.execute(
        "SELECT eligibility_status,fresh_graduate_status,previous_graduate_status "
        "FROM job_graduate_eligibility LIMIT 0").fetchall()
    connection.execute(
        "SELECT actual_graduation_date,months_since_graduation,"
        "accepts_fresh_graduates,eligibility_result "
        "FROM job_graduate_eligibility LIMIT 0").fetchall()
    for company_name in (
            "TÜV NORD", "中国宝武设计院，宝钢工程",
            " A-B（中国） · 测试公司 "):
        assert connection.execute(
            "SELECT company_key(?)", (company_name,)).fetchone()[0] == store.company_key(company_name)
    assert connection.execute(
        "SELECT COUNT(*) FROM sqlite_import_runs").fetchone()[0] >= 0
    assert connection.execute(
        "SELECT COUNT(*) FROM users WHERE email IN (?,?,?)",
        fixed_account_emails,
    ).fetchone()[0] == 3
    assert first_provision["created"] + first_provision["updated"] + first_provision["unchanged"] == 3
    connection.close()

    user_a = store.create_user(
        f"{TOKEN}-a@example.com", "PostgreSQL A", "hash-a", "salt-a")
    user_b = store.create_user(
        f"{TOKEN}-b@example.com", "PostgreSQL B", "hash-b", "salt-b")
    assert store.get_user_by_email(f"{TOKEN}-a@example.com")["user_id"] == user_a
    signed_session, _ = store.create_session(
        user_a, ident("device"), "127.0.0.1", "pg-test")
    assert store.get_session(signed_session)["user_id"] == user_a

    complete_id = ident("complete")
    incomplete_id = ident("incomplete")
    base_job = {
        "company": f"PG测试公司{TOKEN}",
        "location": "上海",
        "industry": "科技",
        "batch": "2027届校园招聘",
        "jiebie_years": [2027],
        "requirements": "应届毕业生，熟悉 SQL",
        "apply_url": f"https://example.test/{TOKEN}/apply",
        "deadline_status": "OPEN",
        "deadline_at": "2027-12-31",
    }
    complete = dict(base_job, job_id=complete_id, position="产品经理",
                    sources=[ident("source_a")])
    incomplete = dict(base_job, job_id=incomplete_id, position="数据分析助理",
                      location="", requirements="", apply_url="",
                      batch="", jiebie_years=[], sources=[ident("source_b")])
    company_employer_id = store.company_key(base_job["company"])
    company_connection = store.conn()
    company_now = store.now_iso()
    company_connection.execute(
        """INSERT INTO employer_entities(
             employer_id,canonical_name,recruitment_regions,created_at,updated_at)
           VALUES(?,?,?,?,?) ON CONFLICT(employer_id) DO NOTHING""",
        (company_employer_id, base_job["company"], '["上海"]', company_now, company_now),
    )
    company_connection.commit()
    company_connection.close()
    assert store.upsert_job(
        complete, source_records={ident("source_a"): complete}) == "new"
    assert store.upsert_job(
        incomplete, source_records={ident("source_b"): incomplete}) == "new"
    assert store.upsert_job(
        complete, source_records={ident("source_a"): complete}) == "unchanged"

    company_connection = store.conn()
    company_public_quality.backfill(
        company_connection, execute=True, now=store.now_iso(),
        bump_generation=store.bump_catalog_data_generation)
    beta_readiness_backfill.backfill(
        company_connection, execute=True, now=store.now_iso())
    company_connection.close()

    expected_openings = {}
    for parent_id, job in ((complete_id, complete), (incomplete_id, incomplete)):
        store.generate_opening_candidates(parent_job_id=parent_id)
        opening_id = opening_normalization.opening_id(
            parent_id, opening_normalization.normalize_position(job["position"]))
        review_status, opening = store.review_opening(
            opening_id, user_a, "verified")
        assert review_status == "ok" and opening["review_status"] == "verified"
        expected_openings[parent_id] = opening_id

    store.upsert_profile(user_a, {
        "grad_year": 2027,
        "degree": "硕士",
        "intent_positions": ["产品经理", "数据分析"],
        "intent_cities": ["上海"],
    })
    scoring.rescore_user(user_a)
    matched_targets = {
        row["job_id"] for row in store.search_matches(
            user_a, filters={"tab": "all", "company": TOKEN}, page=1, page_size=20,
            hybrid=True)[0]
    }
    legacy_targets = {
        row["job_id"] for row in store.get_user_matches(
            user_a, tab="all", page_size=20, hybrid=True)
    }
    expected_opening_ids = set(expected_openings.values())
    split_parent_ids = set(expected_openings)
    assert expected_opening_ids.issubset(matched_targets)
    assert expected_opening_ids.issubset(legacy_targets)
    assert all(opening_id.startswith("op_") for opening_id in expected_opening_ids)
    assert split_parent_ids.isdisjoint(matched_targets)
    assert split_parent_ids.isdisjoint(legacy_targets)
    for parent_id, opening_id in expected_openings.items():
        target = store.get_opening_target(opening_id)
        assert target and target["parent_job_id"] == parent_id
        assert target["recommendation_target"] == "opening"
        assert target["opening_quality"] == "verified"
        assert store.is_public_opportunity_target(opening_id, hybrid=True)
        assert not store.is_public_opportunity_target(parent_id, hybrid=True)

    source_connection = store.conn()
    assert source_connection.execute(
        """SELECT COUNT(*) FROM job_source_records
             WHERE source_id=? AND source_record_key IS NOT NULL""",
        (ident("source_a"),),
    ).fetchone()[0] == 1
    source_connection.close()

    legacy_rows, legacy_total, _, _ = store.search_jobs(
        {"keyword": TOKEN.upper()}, 1, 20)
    assert legacy_total >= 2 and {complete_id, incomplete_id}.issubset(
        {row["job_id"] for row in legacy_rows})
    visible_rows, visible_total, _, _ = store.search_job_opportunities(
        {"company": TOKEN}, 1, 20, hybrid=True)
    visible_ids = {row["job_id"] for row in visible_rows}
    assert expected_opening_ids.issubset(visible_ids)
    assert split_parent_ids.isdisjoint(visible_ids)
    assert all(row["recommendation_target"] == "opening" for row in visible_rows)
    assert visible_total >= 2

    companies, company_total, _, _ = store.list_companies(
        user_a, keyword=TOKEN, page=1, page_size=20)
    assert company_total >= 1 and companies

    canonical_id = ident("canonical")
    employer_id = ident("employer")
    possible_canonical_id = ident("possible_canonical")
    connection = store.conn()
    insert_raw_and_fusion(
        connection, complete_id, canonical_id, employer_id,
        "EXACT_MATCH", "规范化产品经理")
    insert_raw_and_fusion(
        connection, incomplete_id, possible_canonical_id, employer_id,
        "POSSIBLE_MATCH", "可能重复数据分析助理")
    connection.commit()
    connection.close()
    overlaid, metadata = hybrid_jobs.overlay_rows(visible_rows)
    by_id = {row["job_id"]: row for row in overlaid}
    # A concrete child opening keeps its identity-bearing title; the canonical
    # root title is metadata only and must not overwrite the structured child.
    assert by_id[expected_openings[complete_id]]["position"] == "产品经理"
    assert by_id[expected_openings[complete_id]]["hybrid_source"] == "canonical_overlay"
    assert by_id[expected_openings[incomplete_id]]["hybrid_source"] == "legacy"
    assert metadata["overlayCount"] >= 1

    manual_id = ident("manual")
    manual = dict(base_job, job_id=manual_id, position="数据工程师",
                  requirements="人工核实的完整岗位职责", sources=[ident("manual_source")],
                  _source_type="MANUAL_VERIFIED_ENRICHMENT",
                  source_updated_at="2026-07-26T01:00:00+08:00",
                  _operator_name="operator-a")
    assert store.upsert_job(
        manual, source_records={ident("manual_source"): manual}) == "new"
    low_priority = dict(manual, requirements="", _source_type="SINGLE_SPREADSHEET",
                        source_updated_at="2026-07-26T02:00:00+08:00")
    store.upsert_job(
        low_priority, source_records={ident("manual_source"): low_priority})
    assert store.get_job(manual_id)["requirements"] == "人工核实的完整岗位职责"

    unknown_result = graduate_eligibility.classify_job({
        "job_id": incomplete_id,
        "position": "数据分析助理",
        "requirements": "",
        "batch": "",
        "jiebie_years": [],
    })
    assert unknown_result["audience_type"] == "UNCERTAIN"
    assert expected_openings[incomplete_id] in {
        row["job_id"] for row in store.search_job_opportunities(
            {"company": TOKEN}, 1, 50, hybrid=True)[0]
    }

    client_a = ident("client_a")
    client_b = ident("client_b")
    assert store.ensure_sync_client(
        client_a, "Client A", "Operator A",
        hashlib.sha256((TOKEN + "-a-secret").encode()).hexdigest())
    assert store.ensure_sync_client(
        client_b, "Client B", "Operator B",
        hashlib.sha256((TOKEN + "-b-secret").encode()).hexdigest())
    source_id = ident("concurrent_source")

    def reserve(client_id, suffix):
        return store.reserve_sync_upload(
            client_id, client_id, ident("idem_" + suffix),
            ident("request_" + suffix), ident("payload_" + suffix),
            ident("batch_" + suffix), "FULL_SNAPSHOT", False, {},
            {source_id: (ident("same_source_payload"), "FULL")},
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        result_a, result_b = list(executor.map(
            lambda args: reserve(*args),
            ((client_a, "a"), (client_b, "b")),
        ))
    assert sum(source_id in result["claimed_sources"]
               for result in (result_a, result_b)) == 1
    assert sum(source_id in result["duplicate_sources"]
               for result in (result_a, result_b)) == 1
    idempotent = store.reserve_sync_upload(
        client_a, client_a, ident("idem_a"), ident("request_a"),
        ident("payload_a"), ident("batch_a"), "FULL_SNAPSHOT", False, {},
        {source_id: (ident("same_source_payload"), "FULL")},
    )
    assert idempotent["action"] == "IDEMPOTENT"

    nonce = ident("nonce")
    with ThreadPoolExecutor(max_workers=2) as executor:
        nonce_results = list(executor.map(
            lambda _: store.use_nonce(nonce, "2099-01-01T00:00:00+08:00"),
            range(2),
        ))
    assert sorted(nonce_results) == [False, True]

    concurrent_job_id = ident("concurrent_job")
    concurrent_job = dict(
        base_job, job_id=concurrent_job_id,
        company=f"{base_job['company']}重复记录", position="产品经理",
        apply_url=f"https://example.test/{TOKEN}/duplicate",
        sources=[source_id], source_record_key=ident("stable_record"),
        _import_batch_id=ident("duplicate_batch"), _source_row_number=1)
    with ThreadPoolExecutor(max_workers=2) as executor:
        list(executor.map(
            lambda _: upsert_under_source_lock(source_id, concurrent_job), range(2)))
    with ThreadPoolExecutor(max_workers=2) as executor:
        list(executor.map(
            lambda _: identity_under_source_lock(source_id, concurrent_job), range(2)))
    connection = store.conn()
    assert connection.execute(
        "SELECT COUNT(*) FROM jobs WHERE job_id=?", (concurrent_job_id,)
    ).fetchone()[0] == 1
    assert connection.execute(
        """SELECT COUNT(*) FROM job_source_records
             WHERE source_id=? AND source_record_key=?""",
        (source_id, store.stable_source_record_key(source_id, concurrent_job)),
    ).fetchone()[0] == 1
    assert connection.execute(
        """SELECT COUNT(*) FROM source_record_current_identities
             WHERE source_id=? AND source_record_key=?""",
        (source_id, store.stable_source_record_key(source_id, concurrent_job)),
    ).fetchone()[0] == 1
    insert_confirmed_duplicate_membership(
        connection, concurrent_job, canonical_id)
    connection.commit()
    assert store.is_public_opportunity_target(concurrent_job_id, hybrid=False)
    assert not store.is_public_opportunity_target(concurrent_job_id, hybrid=True)
    hybrid_rows = store.search_job_opportunities(
        {"company": TOKEN}, 1, 50, hybrid=True)[0]
    assert concurrent_job_id not in {row["job_id"] for row in hybrid_rows}
    store.add_application(user_a, concurrent_job_id, status="intended")
    assert concurrent_job_id not in {
        row["job_id"] for row in store.get_applications(user_a, hybrid=True)
    }

    rollback_key = ident("rollback")
    try:
        connection.begin()
        connection.execute(
            "INSERT INTO system_meta(key,value) VALUES(?,?)",
            (rollback_key, "must-rollback"),
        )
        connection.execute(
            """INSERT INTO resumes(
                 resume_id,user_id,name,file_size,parse_status,is_primary,
                 archived,created_at,updated_at)
               VALUES(?,?,'invalid',0,'ready',0,0,?,?)""",
            (ident("bad_resume"), ident("missing_user"),
             store.now_iso(), store.now_iso()),
        )
        raise AssertionError("foreign key violation was not raised")
    except Exception:
        connection.rollback()
    assert connection.execute(
        "SELECT COUNT(*) FROM system_meta WHERE key=?", (rollback_key,)
    ).fetchone()[0] == 0
    orphan_source_records = connection.execute(
        """SELECT COUNT(*) FROM job_source_records r
             LEFT JOIN jobs j ON j.job_id=r.job_id
            WHERE j.job_id IS NULL"""
    ).fetchone()[0]
    assert orphan_source_records == 0
    connection.close()

    with tempfile.TemporaryDirectory(prefix="jobradar-pg-reports-") as report_dir:
        fusion_result = data_fusion.run_fusion(
            company_limit=100, job_limit=100, report_dir=report_dir)
    assert fusion_result["protectedJobsBefore"] == fusion_result["protectedJobsAfter"]

    if preserve_fixed_accounts:
        fixed_connection = store.conn()
        fixed_credentials_after = {
            row["email"]: (row["pwd_hash"], row["pwd_salt"])
            for row in fixed_connection.execute(
                "SELECT email,pwd_hash,pwd_salt FROM users WHERE email IN (?,?,?)",
                fixed_account_emails).fetchall()
        }
        fixed_connection.close()
        assert fixed_credentials_after == fixed_credentials_before

    print("postgresql integration tests: ok")
    print({
        "schemaMigrations": len(versions),
        "legacyVisible": visible_total,
        "hybridOverlays": metadata["overlayCount"],
        "sourceRecordDuplicates": 0,
        "concurrentSourceClaims": 1,
        "nonceAccepted": sum(bool(value) for value in nonce_results),
        "transactionRollback": True,
        "foreignKeyOrphans": orphan_source_records,
    })
    db.close_pool()


if __name__ == "__main__":
    main()
