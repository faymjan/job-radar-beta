#!/usr/bin/env python3
"""Regression coverage for A/B/C/Q tiering, lineage, and rollback."""

import json
import os
import shutil
import sys
import tempfile
import uuid


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")


def insert_employer(connection, employer_id, name, now, evidence="{}"):
    connection.execute("""INSERT INTO employer_entities(
        employer_id,canonical_name,public_quality_evidence,created_at,updated_at)
        VALUES(?,?,?,?,?)""", (employer_id, name, evidence, now, now))
    connection.execute("""INSERT INTO employer_aliases(
        alias_id,employer_id,alias_name,normalized_alias,created_at)
        VALUES(?,?,?,?,?)""", (
        "alias_" + employer_id, employer_id, name, "norm_" + employer_id, now))
    connection.execute("""INSERT INTO company_source_assets(
        company_id,company_name,identity_status,official_source_status,refreshed_at)
        VALUES(?,?,'source_backed','document_only',?)""", (employer_id, name, now))


def job(job_id, company, source):
    return {
        "job_id": job_id,
        "company": company,
        "position": "产品经理",
        "location": "上海",
        "industry": "软件和信息技术服务",
        "company_nature": "民营企业",
        "requirements": "负责产品规划；本科及以上学历",
        "apply_url": "https://example.test/apply/" + job_id,
        "deadline_status": "OPEN",
        "deadline_at": "2027-12-31",
        "sources": [source],
    }


def main():
    root = tempfile.mkdtemp(prefix="jobradar-company-tier-test-")
    os.environ.update({
        "DATABASE_BACKEND": "sqlite",
        "DATABASE_URL": "",
        "JOBRADAR_DATA_DIR": root,
        "SESSION_SECRET": "company-tier-session-secret",
        "SIGN_SECRET": "company-tier-sign-secret",
        "CSRF_SECRET": "company-tier-csrf-secret",
        "SYNC_SECRET": "company-tier-sync-secret",
        "SECURE_COOKIE": "0",
    })
    sys.path.insert(0, APP)
    import company_public_quality as quality
    import server
    import store

    try:
        store.init_db()
        now = store.now_iso()
        verified_location = json.dumps({
            "location": {
                "verified": True,
                "kind": "HEADQUARTERS",
                "source": "official_website:https://example.test/about",
                "value": "上海市",
            }
        }, ensure_ascii=False)
        tier_a_id = store.company_key("层级A公司")
        tier_b_id = store.company_key("层级B公司")
        tier_c_id = store.company_key("层级C公司")
        connection = store.conn()
        insert_employer(connection, tier_a_id, "层级A公司", now, verified_location)
        connection.execute("""UPDATE employer_entities SET country='中国',province='上海市',
            city='上海市',company_location='上海市',company_location_type='HEADQUARTERS',
            company_location_source='official_website:https://example.test/about',
            company_location_verified_at=? WHERE employer_id=?""", (now, tier_a_id))
        insert_employer(connection, tier_b_id, "层级B公司", now)
        insert_employer(connection, tier_c_id, "层级C公司", now)
        insert_employer(connection, "co_tier_uuid", str(uuid.uuid4()), now)
        insert_employer(connection, "co_tier_dup_1", "重复实体", now)
        insert_employer(connection, "co_tier_dup_2", "重复实体", now)
        connection.execute("""INSERT INTO company_source_registry(
            source_id,company_id,company_name,company_domain,careers_url,ats_type,
            discovery_source,review_status,verified_at,verified_by,created_at,updated_at)
            VALUES(?,?,?,?,?,?,'official_review','verified',?,?,?,?)""", (
            "source_tier_a", tier_a_id, "层级A公司", "example.test",
            "https://example.test/careers", "greenhouse", now,
            "tier-test", now, now))
        connection.execute("""UPDATE company_source_assets SET
            official_source_status='verified',detected_ats_type='greenhouse',
            best_evidence_url='https://example.test/careers',
            best_evidence_domain='example.test' WHERE company_id=?""", (tier_a_id,))
        connection.execute("""INSERT INTO company_public_summaries(
            company_key,summary_text,summary_source,source_url,source_record,
            generated_at,confidence,generated_by_ai,verification_status,last_verified_at)
            VALUES(?,?,?,?,?,?,?,?,?,?)""", (
            tier_a_id, "层级A公司的官方公司介绍。", "official_website",
            "https://example.test/about", "about-page", now, 1.0, 0,
            "VERIFIED", now))
        connection.commit()
        connection.close()

        for payload in (
            job("tier-a-job", "层级A公司", "tier-a-source"),
            job("tier-b-job", "层级B公司", "tier-b-source"),
        ):
            assert store.upsert_job(
                payload, source_records={payload["sources"][0]: payload}) == "new"

        connection = store.conn()
        connection.executemany("""INSERT INTO fusion_canonical_jobs(
            canonical_job_id,canonical_employer_id,canonical_title,
            production_job_id,created_at,updated_at)
            VALUES(?,?,?,?,?,?)""", (
                ("cj-tier-a", tier_a_id, "产品经理", "tier-a-job", now, now),
                ("cj-tier-b", tier_b_id, "产品经理", "tier-b-job", now, now),
            ))
        connection.commit()
        quality.backfill(connection, execute=True, now=now)
        dry = quality.backfill_public_tiers(connection, execute=False, now=now)
        assert dry["tierCounts"] == {"A": 1, "B": 1, "C": 1, "Q": 3}, dry["tierCounts"]
        assert dry["publicTotal"] == 3
        assert dry["deterministicFieldRepairTotal"] == 4
        applied = quality.backfill_public_tiers(connection, execute=True, now=now)
        assert applied["changedTotal"] == 6
        rerun = quality.backfill_public_tiers(connection, execute=False, now=now)
        assert rerun["changedTotal"] == 0, rerun["changes"][:2]
        tiers = {
            row["employer_id"]: row["public_tier"]
            for row in connection.execute(
                "SELECT employer_id,public_tier FROM employer_entities").fetchall()
        }
        assert tiers == {
            tier_a_id: "A", tier_b_id: "B", tier_c_id: "C",
            "co_tier_uuid": "Q", "co_tier_dup_1": "Q", "co_tier_dup_2": "Q",
        }
        assert connection.execute(
            "SELECT COUNT(*) FROM company_public_tier_audit").fetchone()[0] == 6
        assert connection.execute(
            "SELECT COUNT(*) FROM company_field_evidence").fetchone()[0] == 4
        connection.close()

        connection = store.conn()
        connection.execute("""INSERT INTO company_brand_priorities(
            company_key,priority,rationale,source,verified_by,verified_at,created_at,updated_at)
            VALUES(?,80,'active known brand','maintained test fixture','test',?,?,?)""",
            (tier_b_id, now, now, now))
        connection.execute("""INSERT INTO company_brand_priorities(
            company_key,priority,rationale,source,verified_by,verified_at,created_at,updated_at)
            VALUES(?,100,'inactive known brand','maintained test fixture','test',?,?,?)""",
            (tier_c_id, now, now, now))
        connection.execute("""UPDATE employer_entities
            SET source_reliability_score=99,profile_completeness_score=99
            WHERE employer_id=?""", (tier_c_id,))
        connection.commit()
        connection.close()

        items, total, _, _ = store.list_companies("tier-user", page=1, page_size=20)
        assert total == 3
        assert [item["company_key"] for item in items] == [
            tier_b_id, tier_a_id, tier_c_id]
        assert [item["has_verified_active_openings"] for item in items] == [
            True, True, False]
        assert items[0]["brand_priority"] == 80
        assert items[2]["brand_priority"] == 100
        assert items[2]["active_opening_count"] == 0
        assert "verified active Hybrid public openings first" in items[0]["final_sort_reason"]
        active_items, active_total, _, _ = store.list_companies(
            "tier-user", status="active", page=1, page_size=20, hybrid=True)
        assert active_total == 2
        assert [item["company_key"] for item in active_items] == [tier_b_id, tier_a_id]
        inactive_items, inactive_total, _, _ = store.list_companies(
            "tier-user", status="inactive", page=1, page_size=20, hybrid=True)
        assert inactive_total == 1
        assert [item["company_key"] for item in inactive_items] == [tier_c_id]
        assert {item["company_key"] for item in items} == {
            tier_a_id, tier_b_id, tier_c_id}
        assert store.get_public_company_total() == total
        totals = store.get_company_identity_totals(total)
        assert totals == {"canonicalCompanyTotal": 6, "highQualityCompanyTotal": 2}
        assert store.get_company_catalog("tier-user", tier_c_id)["total"] == 0
        assert store.get_company_catalog("tier-user", "co_tier_uuid") is None
        public_shape = server._company_public({
            "company": "层级B公司", "public_tier": "B",
            "public_tier_reasons": "[]", "public_tier_evidence": "{}",
            "public_tier_rule_version": quality.TIER_RULE_VERSION,
            "profile_completeness_score": 50,
            "source_reliability_score": 60,
            "has_verified_active_openings": True,
            "brand_priority": 80,
            "brand_priority_source": "maintained test fixture",
            "company_quality_score": 50,
            "active_opening_count": 1,
            "official_source_reliability": 60,
            "last_verified_at": now,
            "final_sort_reason": "internal",
        })
        assert not any(key in public_shape for key in (
            "public_tier", "public_tier_reasons", "public_tier_evidence",
            "public_tier_rule_version", "profile_completeness_score",
            "source_reliability_score", "has_verified_active_openings",
            "brand_priority", "brand_priority_source", "company_quality_score",
            "active_opening_count", "official_source_reliability",
            "last_verified_at", "final_sort_reason"))

        connection = store.conn()
        rolled_back = quality.rollback_public_tiers(connection, execute=True, now=now)
        assert rolled_back["changedTotal"] == 6
        rollback_rerun = quality.rollback_public_tiers(
            connection, execute=False, now=now)
        assert rollback_rerun["changedTotal"] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM company_field_evidence").fetchone()[0] == 0
        assert connection.execute("""SELECT COUNT(*) FROM employer_entities
            WHERE public_tier='Q' AND public_tier_rule_version='unassessed'""").fetchone()[0] == 6
        connection.close()
        print("company public tiers: PASS")
        return 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
