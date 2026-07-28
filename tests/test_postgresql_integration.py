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
import provision_test_accounts
import scoring
import store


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
    first_provision = provision_test_accounts.provision_accounts()
    second_provision = provision_test_accounts.provision_accounts()
    assert second_provision["created"] == 0
    assert second_provision["updated"] == 0
    assert second_provision["unchanged"] == 3
    connection = store.conn()
    versions = connection.execute(
        "SELECT version FROM schema_migrations ORDER BY version").fetchall()
    assert [row["version"] for row in versions] == [
        "0001", "0002", "0003", "0004", "0005", "0006", "0007", "0009",
        "0010", "0011", "0012", "0013", "0014", "0015"]
    # v0011/v0012 are additive and expose the same contract columns as SQLite.
    connection.execute(
        "SELECT company_location,company_location_type,recruitment_regions "
        "FROM employer_entities LIMIT 0").fetchall()
    connection.execute(
        "SELECT user_display_status FROM jobs LIMIT 0").fetchall()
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
        ("286512146@qq.com", "chowyeeh@qq.com", "faymeg@qq.com"),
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
        "deadline_status": "UNKNOWN",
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

    store.upsert_profile(user_a, {
        "grad_year": 2027,
        "degree": "硕士",
        "intent_positions": ["产品经理", "数据分析"],
        "intent_cities": ["上海"],
    })
    scoring.rescore_user(user_a)
    matched_targets = {
        row["job_id"] for row in store.search_matches(
            user_a, filters={"tab": "all"}, page=1, page_size=20,
            hybrid=True)[0]
    }
    legacy_targets = {
        row["job_id"] for row in store.get_user_matches(
            user_a, tab="all", page_size=20, hybrid=True)
    }
    assert {complete_id, incomplete_id}.issubset(matched_targets)
    assert {complete_id, incomplete_id}.issubset(legacy_targets)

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
        {"company": TOKEN}, 1, 20)
    visible_ids = {row["job_id"] for row in visible_rows}
    assert complete_id in visible_ids and incomplete_id in visible_ids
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
    assert by_id[complete_id]["position"] == "规范化产品经理"
    assert by_id[complete_id]["hybrid_source"] == "canonical_overlay"
    assert by_id[incomplete_id]["hybrid_source"] == "legacy"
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
    assert incomplete_id in {
        row["job_id"] for row in store.search_job_opportunities(
            {"company": TOKEN}, 1, 50)[0]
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
        base_job, job_id=concurrent_job_id, position="并发测试工程师",
        sources=[source_id], source_record_key=ident("stable_record"))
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
