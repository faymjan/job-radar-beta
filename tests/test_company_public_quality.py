#!/usr/bin/env python3
"""Regression coverage for canonical employer public-quality rules."""

import json
import os
import shutil
import sys
import tempfile
import uuid


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")


def _insert_employer(connection, employer_id, name, now, *, country="", province="",
                     city="", evidence="{}"):
    connection.execute(
        """INSERT INTO employer_entities(
             employer_id,canonical_name,country,province,city,public_quality_evidence,
             created_at,updated_at)
           VALUES(?,?,?,?,?,?,?,?)""",
        (employer_id, name, country, province, city, evidence, now, now),
    )
    connection.execute(
        """INSERT INTO employer_aliases(
             alias_id,employer_id,alias_name,normalized_alias,created_at)
           VALUES(?,?,?,?,?)""",
        ("alias_" + employer_id, employer_id, name, "norm_" + employer_id, now),
    )
    connection.execute(
        """INSERT INTO company_source_assets(
             company_id,company_name,refreshed_at)
           VALUES(?,?,?)""", (employer_id, name, now))


def main():
    root = tempfile.mkdtemp(prefix="jobradar-company-quality-")
    os.environ.update({
        "DATABASE_BACKEND": "sqlite",
        "DATABASE_URL": "",
        "JOBRADAR_DATA_DIR": root,
        "SESSION_SECRET": "company-quality-session-secret",
        "SIGN_SECRET": "company-quality-sign-secret",
        "CSRF_SECRET": "company-quality-csrf-secret",
        "SYNC_SECRET": "company-quality-sync-secret",
        "SECURE_COOKIE": "0",
        "ENABLE_HYBRID_JOB_READ": "1",
    })
    sys.path.insert(0, APP)
    import company_public_quality as quality
    import config
    import server
    import store

    try:
        category_name, category_reasons, category_ready = quality.natural_display_name(
            "央企（中央企业）", supported_names=("央企（中央企业）",))
        assert category_name == quality.normalize_text("央企（中央企业）")
        assert category_ready is False
        assert "INVALID_PUBLIC_NAME" in category_reasons
        assert "CATEGORY_LABEL_AS_NAME" in category_reasons
        ordinary_name, ordinary_reasons, ordinary_ready = quality.natural_display_name(
            "中央单位服务中心", supported_names=("中央单位服务中心",))
        assert ordinary_name == "中央单位服务中心"
        assert ordinary_reasons == [] and ordinary_ready is True
        store.init_db()
        pending_job = {
            "job_id": "pending-company-job",
            "company": "",
            "position": "数据工程师",
            "company_nature": "央企（中央企业）",
            "company_name_status": "NAME_PENDING",
            "public_name_status": "INVALID_PUBLIC_NAME",
            "public_name_reasons": ["INVALID_PUBLIC_NAME", "CATEGORY_LABEL_AS_NAME"],
            "sources": ["fs27_early"],
            "source_job_key": "fs27_early:pending-company-record",
        }
        assert store.upsert_job(
            pending_job, source_records={"fs27_early": pending_job}) == "new"
        pending_connection = store.conn()
        pending_row = pending_connection.execute(
            "SELECT company,position FROM jobs WHERE job_id=?",
            (pending_job["job_id"],),
        ).fetchone()
        pending_source = pending_connection.execute(
            "SELECT company,position,raw_json FROM job_source_records WHERE source_id=? AND job_id=?",
            ("fs27_early", pending_job["job_id"]),
        ).fetchone()
        pending_connection.close()
        assert pending_row["company"] == "" and pending_row["position"] == "数据工程师"
        assert pending_source["company"] == "" and pending_source["position"] == "数据工程师"
        pending_raw = json.loads(pending_source["raw_json"])
        assert pending_raw["company_name_status"] == "NAME_PENDING"
        assert pending_raw["public_name_status"] == "INVALID_PUBLIC_NAME"
        assert pending_raw["public_name_reasons"] == [
            "INVALID_PUBLIC_NAME", "CATEGORY_LABEL_AS_NAME"]
        ordinary_user_id = store.create_user(
            "company-quality-user@example.test", "Company Quality User",
            "test-password-hash", "test-password-salt")
        now = store.now_iso()
        dollar_uuid = "$" + str(uuid.uuid4())
        bare_uuid = str(uuid.uuid4())
        ready_evidence = json.dumps({
            "location": {"verified": True, "kind": "HEADQUARTERS",
                         "source": "manual:verified", "value": "上海市"},
        }, ensure_ascii=False)
        connection = store.conn()
        _insert_employer(connection, "co_real", "$真实公司", now)
        _insert_employer(connection, "co_uuid", dollar_uuid, now)
        _insert_employer(connection, "co_bare_uuid", bare_uuid, now)
        _insert_employer(connection, "co_internal", "co_internal", now)
        _insert_employer(connection, "co_blank", "   ", now)
        _insert_employer(connection, "co_url", "https://internal.example/test", now)
        _insert_employer(connection, "co_marker", "!来源列污染公司", now)
        _insert_employer(connection, "co_row_index", "3辽宁省示例公司", now)
        _insert_employer(connection, "co_cohort", "24届,25届", now)
        _insert_employer(connection, "co_campaign", "4399游戏-海外校招专项", now)
        _insert_employer(connection, "co_numeric_brand", "4399", now,
                         country="中国", province="广东省", city="广州市",
                         evidence=ready_evidence)
        _insert_employer(connection, "co_ready", "零岗位合格公司", now,
                         country="中国", province="上海市", city="上海市",
                         evidence=ready_evidence)
        _insert_employer(connection, "co_conflict", "冲突公司", now,
                         country="中国", province="上海市", city="上海市",
                         evidence=json.dumps({"locationConflict": True}, ensure_ascii=False))
        connection.commit()
        result = quality.backfill(
            connection, execute=True, now=now,
            bump_generation=store.bump_catalog_data_generation)
        rerun = quality.backfill(connection, execute=False, now=now)
        assert result["changedTotal"] == 13
        assert result["repairedDollarPrefixTotal"] == 1
        assert rerun["changedTotal"] == 0, rerun["changes"]
        rows = {
            row["employer_id"]: dict(row) for row in connection.execute(
                """SELECT employer_id,canonical_name,public_quality_status,
                          public_quality_reasons FROM employer_entities""").fetchall()
        }
        assert rows["co_real"]["canonical_name"] == "真实公司"
        assert rows["co_real"]["public_quality_status"] == "LOCATION_PENDING"
        assert rows["co_uuid"]["public_quality_status"] == "INVALID_PLACEHOLDER"
        assert rows["co_bare_uuid"]["public_quality_status"] == "INVALID_PLACEHOLDER"
        assert rows["co_internal"]["public_quality_status"] == "INVALID_PLACEHOLDER"
        assert rows["co_blank"]["public_quality_status"] == "INVALID_PLACEHOLDER"
        assert rows["co_url"]["public_quality_status"] == "INVALID_PLACEHOLDER"
        assert rows["co_marker"]["public_quality_status"] == "INVALID_PLACEHOLDER"
        assert "NAME_STRAY_PREFIX" in json.loads(
            rows["co_marker"]["public_quality_reasons"])
        assert rows["co_row_index"]["public_quality_status"] == "INVALID_PLACEHOLDER"
        assert "NAME_ROW_INDEX_PREFIX" in json.loads(
            rows["co_row_index"]["public_quality_reasons"])
        assert rows["co_cohort"]["public_quality_status"] == "INVALID_PLACEHOLDER"
        assert "NAME_COHORT_PLACEHOLDER" in json.loads(
            rows["co_cohort"]["public_quality_reasons"])
        assert rows["co_campaign"]["public_quality_status"] == "INVALID_PLACEHOLDER"
        assert "NAME_RECRUITMENT_LABEL" in json.loads(
            rows["co_campaign"]["public_quality_reasons"])
        assert rows["co_numeric_brand"]["public_quality_status"] == "PUBLIC_READY"
        assert rows["co_conflict"]["public_quality_status"] == "LOCATION_PENDING"
        assert "LOCATION_CONFLICT" in json.loads(rows["co_conflict"]["public_quality_reasons"])
        assert rows["co_ready"]["public_quality_status"] == "PUBLIC_READY"
        assert connection.execute(
            "SELECT alias_name FROM employer_aliases WHERE employer_id='co_real'"
        ).fetchone()[0] == "真实公司"
        assert connection.execute(
            "SELECT company_name FROM company_source_assets WHERE company_id='co_real'"
        ).fetchone()[0] == "真实公司"
        assert connection.execute(
            "SELECT COUNT(*) FROM employer_public_quality_audit"
        ).fetchone()[0] == 13
        connection.execute(
            """INSERT INTO employer_aliases(
                 alias_id,employer_id,alias_name,normalized_alias,created_at)
               VALUES(?,?,?,?,?)""",
            ("alias_co_ready_alt", "co_ready", "合格公司集团", "合格公司集团", now),
        )
        connection.commit()
        # An existing watch relation must not let a now-hidden technical
        # employer identity leak through the ordinary monitoring surface.
        connection.execute(
            """INSERT INTO company_watches(
                 user_id,company_key,company_name,email_enabled,created_at,updated_at)
               VALUES(?,?,?,?,?,?)""",
            (ordinary_user_id, "co_uuid", dollar_uuid, 1, now, now),
        )
        connection.commit()
        connection.close()

        # Strict mode proves that a zero-job company remains public when both
        # identity and explicit corporate-location evidence are complete.
        config.ENFORCE_COMPANY_PUBLIC_QUALITY = True
        items, total, _, _ = store.list_companies(ordinary_user_id, page=1, page_size=50)
        assert total == 2
        assert {item["company_key"] for item in items} == {"co_ready", "co_numeric_brand"}
        details = store.get_company_catalog(ordinary_user_id, "co_ready")
        assert details and details["total"] == 0
        assert details["company"]["company_location"] == "上海市"
        assert details["company"]["location_type"] == "HEADQUARTERS"
        assert details["company"]["recruitment_regions"] == []
        assert details["company"]["job_locations"] == []
        assert store.get_company_catalog(ordinary_user_id, "co_uuid") is None
        pending, pending_total, _, _ = store.list_companies(
            ordinary_user_id, company_name_status="NAME_PENDING", page=1, page_size=50)
        assert pending_total == 9
        assert all(item["company_name_status"] == "NAME_PENDING" for item in pending)
        pending_public = server._company_public(pending[0])
        assert pending_public["company"] == "公司名称待确认"
        assert pending_public["company_name_status"] == "NAME_PENDING"
        assert store.list_companies(
            ordinary_user_id, keyword="公司名称待确认", page=1, page_size=50
        )[1] == 0
        alias_hits, alias_total, _, _ = store.list_companies(
            ordinary_user_id, keyword="合格公司集团", page=1, page_size=50)
        assert alias_total == 1 and alias_hits[0]["company_key"] == "co_ready"
        watched, watched_total, _, _ = store.list_companies(
            ordinary_user_id, watched_only=True, page=1, page_size=50)
        assert watched_total == 0 and watched == []
        stats = store.get_company_catalog_stats()
        assert stats["canonical_total"] == 13
        assert stats["public_display_ready_total"] == 2
        assert stats["strict_governance_ready_total"] == 2
        assert stats["public_ready_total"] == 2
        assert stats["total_employers"] == 2
        strict_cached, _ = store.get_cached_company_catalog_stats()
        assert strict_cached["total_employers"] == 2
        config.ENFORCE_COMPANY_PUBLIC_QUALITY = False
        transition_cached, freshness = store.get_cached_company_catalog_stats()
        assert transition_cached["total_employers"] == 2
        assert freshness["cached"] is True
        admin = store.list_company_public_quality(status="INVALID_PLACEHOLDER")
        assert admin["total"] == 9
        assert admin["summary"]["canonical_total"] == 13
        assert admin["summary"]["public_display_ready_total"] == 2
        assert admin["summary"]["strict_governance_ready_total"] == 2
        assert admin["summary"]["location_pending"] == 2
        print("company public quality: PASS")
        return 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
