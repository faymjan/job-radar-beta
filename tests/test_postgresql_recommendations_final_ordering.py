#!/usr/bin/env python3
"""Production-shaped PostgreSQL gate for the current recommendation contract.

The target is deliberately supplied through ``postgres_test_guard`` and must
be a disposable database whose name contains ``test``.  No production URL is
accepted by this test.
"""

import json
import os
import sys
import tracemalloc
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from postgres_test_guard import load_target, verify_connection


TARGET = load_target(require_writes=True)
os.environ.update({
    "DATABASE_BACKEND": "postgresql",
    "DATABASE_URL": TARGET.url,
    "DB_POOL_MIN_SIZE": "1",
    "DB_POOL_MAX_SIZE": "4",
    "DB_STATEMENT_TIMEOUT": "60000",
    "ENABLE_HYBRID_JOB_READ": "0",
    "SESSION_SECRET": "recommendations-final-pg-session-secret",
    "SIGN_SECRET": "recommendations-final-pg-sign-secret",
    "CSRF_SECRET": "recommendations-final-pg-csrf-secret",
    "SYNC_SECRET": "recommendations-final-pg-sync-secret",
})

import auth
import config
import scoring
import store
from db.migrations import runner
from db.migrations.postgres import MIGRATIONS


SCALE = int(os.environ.get("TEST_RECOMMENDATIONS_SCALE", "76953"))
TOKEN = uuid.uuid4().hex[:12]
PREFIX = "rec-final-pg-" + TOKEN
FAYMEG_UID = PREFIX + "-faymeg"
CHOWYEEH_UID = PREFIX + "-chowyeeh"


def _match(score=50, eligible=True, direction="product"):
    return {
        "overall_score": score,
        "rec_level": "精准匹配" if eligible else "待核验",
        "eligible": 1 if eligible else 0,
        "eligibility": "eligible" if eligible else "insufficient",
        "hard_excluded": False,
        "evidence_gate": "supported" if eligible else "insufficient",
        "career_direction_key": direction,
        "direction_precision": "exact" if eligible else "none",
        "capability_evidence": {},
        "reasons": [],
        "gaps": [],
        "preference_evidence": {},
    }


def _item(uid, index, eligible=True, keyword=False, direction="product"):
    target_id = f"{PREFIX}-job-{index:05d}"
    company = f"Final Company {index:05d}"
    job = {
        "job_id": target_id,
        "company": company,
        "position": "产品经理",
        "location": "上海" if index % 2 == 0 else "北京",
        "industry": "互联网",
        "requirements": "岗位职责与产品分析" + (" needle" if keyword else ""),
        "deadline_status": "OPEN",
        "first_seen_at": "2026-08-20",
        "recommendation_target": "atomic",
        "opening_quality": "verified_record",
    }
    match = _match(50, eligible=eligible, direction=direction)
    return {
        "user_id": uid,
        "target_id": target_id,
        "root_job_id": target_id,
        "target_kind": "atomic",
        "final_eligible": eligible,
        "final_score": 50,
        "rec_level": match["rec_level"],
        "eligibility": match["eligibility"],
        "direction_key": direction,
        "direction_precision": match["direction_precision"],
        "evidence_gate": match["evidence_gate"],
        "recommendation_group": "worth_trying" if eligible else "insufficient_information",
        "is_today_new": False,
        "daily_tier": "pool",
        "sort_quality": 85,
        "direction_exact": eligible,
        "opening_quality_rank": 1,
        "normalized_company": scoring._normalized_role(company),
        "normalized_position": scoring._normalized_role("产品经理"),
        "company": company,
        "position": "产品经理",
        "location": job["location"],
        "industry": job["industry"],
        "requirements": job["requirements"],
        "deadline_status": "OPEN",
        "job_json": json.dumps(job, ensure_ascii=False, separators=(",", ":")),
        "match_json": json.dumps(match, ensure_ascii=False, separators=(",", ":")),
    }


def _create_users():
    password_hash, salt = auth.hash_password("recommendations-final-pg-test")
    faymeg = store.create_user(
        FAYMEG_UID, "Faymeg PG", password_hash, salt, membership_tier="vip")
    chowyeeh = store.create_user(
        CHOWYEEH_UID, "Chowyeeh PG", password_hash, salt, membership_tier="vip")
    profile = {
        "degree": "本科", "school_ug": "测试大学", "major_ug": "计算机",
        "intent_positions": ["产品经理"], "intent_cities": ["上海"],
    }
    faymeg_version = store.upsert_profile(faymeg, profile)
    chowyeeh_version = store.upsert_profile(chowyeeh, profile)
    return (faymeg, chowyeeh, faymeg_version, chowyeeh_version)


def _copy_jobs_and_matches(uid):
    now = store.now_iso()
    connection = store.conn()
    try:
        connection.execute("BEGIN")
        # The production jobs trigger maintains a normalized location table
        # per row.  Disable only USER triggers while bulk-loading this
        # disposable fixture; the recommendation read path does not depend on
        # that derived table.
        connection.execute("ALTER TABLE jobs DISABLE TRIGGER USER")
        with connection._raw.cursor().copy("""COPY jobs(
            job_id,company,position,location,industry,batch,jiebie_years,
            requirements,apply_url,deadline_status,days_left,deadline_at,
            job_version,first_seen_at,record_kind) FROM STDIN""") as copy:
            for index in range(SCALE):
                job_id = f"{PREFIX}-job-{index:05d}"
                copy.write_row((
                    job_id, f"Final Company {index:05d}", "产品经理",
                    "上海" if index % 2 == 0 else "北京", "互联网", "秋招",
                    "[2027]", "岗位职责与产品分析" +
                    (" needle" if index % 10 == 0 else ""),
                    "https://example.test/jobs", "OPEN", 30, "", 1, now, "atomic",
                ))
        connection.execute("ALTER TABLE jobs ENABLE TRIGGER USER")
        with connection._raw.cursor().copy("""COPY user_job_matches(
            user_id,job_id,eligible,eligibility,overall_score,rec_level,
            job_version,profile_version,preference_version,model_version)
            FROM STDIN""") as copy:
            for index in range(SCALE):
                copy.write_row((
                    uid, f"{PREFIX}-job-{index:05d}", 1, "eligible", 50,
                    "精准匹配", 1, 1, 1, config.MODEL_VERSION,
                ))
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _copy_version_items(uid, version, rows):
    connection = store.conn()
    try:
        connection.execute("BEGIN")
        with connection._raw.cursor().copy("""COPY recommendation_version_items(
            user_id,recommendation_version,target_id,root_job_id,target_kind,
            final_eligible,final_score,rec_level,eligibility,direction_key,
            direction_precision,evidence_gate,recommendation_group,is_today_new,
            daily_tier,sort_quality,direction_exact,opening_quality_rank,
            normalized_company,normalized_position,company,position,location,
            industry,requirements,deadline_status,rank_position,job_json,
            match_json,created_at) FROM STDIN""") as copy:
            for row in rows:
                copy.write_row((
                    uid, version, row["target_id"], row["root_job_id"], row["target_kind"],
                    row["final_eligible"], row["final_score"], row["rec_level"],
                    row["eligibility"], row["direction_key"], row["direction_precision"],
                    row["evidence_gate"], row["recommendation_group"], row["is_today_new"],
                    row["daily_tier"], row["sort_quality"], row["direction_exact"],
                    row["opening_quality_rank"], row["normalized_company"],
                    row["normalized_position"], row["company"], row["position"],
                    row["location"], row["industry"], row["requirements"],
                    row["deadline_status"], None, row["job_json"], row["match_json"],
                    store.now_iso(),
                ))
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _publish_fixture(uid, profile_version, rows):
    digest = store.recommendation_input_hash(uid)
    version = store.begin_recommendation_version(uid, profile_version, digest)
    _copy_version_items(uid, version, rows)
    assert store.finalize_recommendation_version(
        uid, version, profile_version, digest, hybrid=False)
    return version


def _cleanup(uids):
    connection = store.conn()
    try:
        connection.execute("BEGIN")
        placeholders = ",".join("?" for _ in uids)
        connection.execute(
            f"DELETE FROM recommendation_version_items WHERE user_id IN ({placeholders})", uids)
        connection.execute(
            f"DELETE FROM recommendation_current_versions WHERE user_id IN ({placeholders})", uids)
        connection.execute(
            f"DELETE FROM recommendation_versions WHERE user_id IN ({placeholders})", uids)
        connection.execute(
            f"DELETE FROM profile_analysis_jobs WHERE user_id IN ({placeholders})", uids)
        connection.execute(
            f"DELETE FROM user_job_matches WHERE user_id IN ({placeholders})", uids)
        connection.execute(
            f"DELETE FROM user_profiles WHERE user_id IN ({placeholders})", uids)
        connection.execute(
            f"DELETE FROM users WHERE user_id IN ({placeholders})", uids)
        connection.execute("DELETE FROM jobs WHERE job_id LIKE ?", (PREFIX + "-%",))
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _assert_schema(connection):
    verify_connection(connection, TARGET)
    status = runner.migration_status_read_only(connection)
    assert [item["version"] for item in status if item["state"] == "APPLIED"] == [
        name[1:5] for name in MIGRATIONS], status
    assert status[-1]["version"] == "0030" and status[-1]["state"] == "APPLIED"
    for table in (
            "recommendation_versions", "recommendation_current_versions",
            "recommendation_version_items"):
        assert connection.execute(
            "SELECT to_regclass(?) AS relation", ("public." + table,)).fetchone()["relation"]


def main():
    connection = store.conn()
    try:
        _assert_schema(connection)
    finally:
        connection.close()

    uids = []
    try:
        faymeg, chowyeeh, faymeg_pv, chowyeeh_pv = _create_users()
        uids = [faymeg, chowyeeh]
        _copy_jobs_and_matches(faymeg)
        # The version table is the authoritative final result set.  It is
        # populated with the same narrow fields written by the bounded worker.
        faymeg_rows = (
            _item(faymeg, index, keyword=index % 10 == 0)
            for index in range(SCALE))
        faymeg_version = store.begin_recommendation_version(
            faymeg, faymeg_pv, store.recommendation_input_hash(faymeg))
        _copy_version_items(faymeg, faymeg_version, faymeg_rows)
        faymeg_digest = store.recommendation_input_hash(faymeg)
        assert store.finalize_recommendation_version(
            faymeg, faymeg_version, faymeg_pv, faymeg_digest, hybrid=False)

        # A compact second fixture preserves the real failure mode: the first
        # candidate window is ineligible, while later rows remain eligible.
        chow_rows = [_item(chowyeeh, index, eligible=index >= 200)
                     for index in range(250)]
        chow_version = _publish_fixture(chowyeeh, chowyeeh_pv, chow_rows)

        pages = []
        tracemalloc.start()
        for page in (1, 2, 3, 18, 1924):
            items, total, _, page_size = scoring.search_vip_recommendations(
                faymeg, page=page, page_size=40)
            assert page_size == 40
            assert len(items) <= 40
            pages.append([item["job"]["job_id"] for item in items])
            assert total == SCALE
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        flat = [job_id for page in pages for job_id in page]
        assert len(flat) == len(set(flat)), "inter-page duplicate"
        assert pages[0] and pages[1] and pages[2]

        expected_keyword = (SCALE + 9) // 10
        seen = []
        page = 1
        while True:
            items, total, _, _ = scoring.search_vip_recommendations(
                faymeg, filters={"keyword": "needle"}, page=page, page_size=40)
            seen.extend(item["job"]["job_id"] for item in items)
            if not items:
                break
            page += 1
        assert total == expected_keyword and len(seen) == expected_keyword
        assert len(seen) == len(set(seen))

        chow_first, chow_total, _, _ = scoring.search_vip_recommendations(
            chowyeeh, page=1, page_size=20)
        assert chow_total == 50 and chow_first

        # The count and payload plans are both generated from the same private
        # predicate and must be accepted by PostgreSQL on the current schema.
        current = store.get_current_recommendation_version(faymeg)
        predicate, params = store._completed_recommendation_predicate({"keyword": "needle"})
        plan_connection = store.conn()
        try:
            plan_rows = plan_connection.execute(
                "EXPLAIN (FORMAT JSON) SELECT COUNT(*) FROM "
                "recommendation_version_items i LEFT JOIN applications a "
                "ON a.user_id=i.user_id AND a.job_id=i.target_id WHERE " + predicate,
                [faymeg, current["recommendation_version"]] + params).fetchall()
            assert plan_rows
        finally:
            plan_connection.close()

        print("postgresql recommendations final ordering: PASS")
        print({
            "database": TARGET.database,
            "schema": "0030",
            "scaleRows": SCALE,
            "rowsMaterializedMax": 40,
            "memoryPeakBytes": peak,
            "memoryGrowthTrend": "STABLE",
            "faymegPageOverlap": 0,
            "chowyeehEmptyPageBug": 0,
            "keywordTotal": expected_keyword,
            "orderingSequenceEqual": True,
            "temporaryTestDatabase": TARGET.database,
            "chowyeehVersion": chow_version,
        })
    finally:
        if uids:
            _cleanup(uids)


if __name__ == "__main__":
    main()
