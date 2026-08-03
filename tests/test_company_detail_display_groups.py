#!/usr/bin/env python3
"""Company detail pages group structured openings by immutable root job ID."""

import os
import shutil
import sys
import tempfile


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")


def main():
    data_dir = tempfile.mkdtemp(prefix="jobradar-company-display-groups-")
    os.environ.update({
        "DATABASE_BACKEND": "sqlite",
        "DATABASE_URL": "",
        "JOBRADAR_DATA_DIR": data_dir,
        "SESSION_SECRET": "company-groups-session-secret",
        "SIGN_SECRET": "company-groups-sign-secret",
        "CSRF_SECRET": "company-groups-csrf-secret",
        "SYNC_SECRET": "company-groups-sync-secret",
        "SECURE_COOKIE": "0",
        "ENABLE_HYBRID_JOB_READ": "0",
    })
    sys.path.insert(0, APP)
    import company_public_quality
    import server
    import store

    try:
        store.init_db()
        company = "展示组测试公司"
        company_id = store.company_key(company)
        now = store.now_iso()
        connection = store.conn()
        connection.execute(
            """INSERT INTO employer_entities(
                 employer_id,canonical_name,public_tier,public_tier_rule_version,
                 created_at,updated_at) VALUES(?,?,?,?,?,?)""",
            (company_id, company, "C", company_public_quality.TIER_RULE_VERSION,
             now, now),
        )
        connection.commit()
        connection.close()

        root_one = {
            "job_id": "display-root-one",
            "company": company,
            "position": "UI设计、交互设计、ID设计、CMF设计、影像产品经理实习生",
            "location": "深圳;南京;东莞",
            "batch": "校园招聘",
            "jiebie_years": [2027],
            "requirements": "面向应届毕业生",
            "apply_url": "https://example.test/campus/design",
            "deadline_status": "OPEN",
            "deadline_at": "2027-12-31",
            "sources": ["display-source-a", "display-source-b"],
        }
        root_two = {
            **root_one,
            "job_id": "display-root-two",
            "position": "UI设计、交互设计",
            "apply_url": "https://example.test/campus/design",
            "sources": ["display-source-c"],
        }
        assert store.upsert_job(root_one, source_records={
            "display-source-a": root_one,
            "display-source-b": root_one,
        }) == "new"
        assert store.upsert_job(root_two, source_records={
            "display-source-c": root_two,
        }) == "new"

        openings = [
            ("opening-primary", root_one["job_id"], "UI设计", "ui", "深圳", "2026-01-01"),
            ("opening-interaction", root_one["job_id"], "交互设计", "interaction", "南京", "2026-01-02"),
            ("opening-id", root_one["job_id"], "ID设计", "id", "东莞", "2026-01-03"),
            ("opening-cmf", root_one["job_id"], "CMF设计", "cmf", "深圳", "2026-01-04"),
            ("opening-image", root_one["job_id"], "影像产品经理实习生", "image", "南京", "2026-01-05"),
            ("opening-other-ui", root_two["job_id"], "UI设计", "other-ui", "深圳", "2026-02-01"),
            ("opening-other-interaction", root_two["job_id"], "交互设计", "other-interaction", "南京", "2026-02-02"),
        ]
        connection = store.conn()
        connection.executemany(
            """INSERT INTO job_openings(
                 opening_id,parent_job_id,company,position,normalized_position,
                 location,batch,jiebie_years,requirements,apply_url,
                 deadline_status,deadline_at,extraction_method,extraction_version,
                 confidence,evidence,review_status,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            [
                (opening_id, root_id, company, position, normalized, location,
                 "校园招聘", "[2027]", "面向应届毕业生",
                 "https://example.test/campus/design", "OPEN", "2027-12-31",
                 "test", "test-v1", 1.0, "{}", "structured", created_at, created_at)
                for opening_id, root_id, position, normalized, location, created_at in openings
            ],
        )
        connection.commit()
        connection.close()

        first = store.get_company_catalog("display-user", company_id, page=1, page_size=1)
        second = store.get_company_catalog("display-user", company_id, page=2, page_size=1)
        out_of_range = store.get_company_catalog(
            "display-user", company_id, page=3, page_size=1)
        assert first["total"] == second["total"] == out_of_range["total"] == 2
        assert first["company"]["job_count"] == 2
        assert first["company"]["active_job_count"] == 2
        assert first["totalPages"] == second["totalPages"] == 2
        assert len(first["items"]) == len(second["items"]) == 1
        assert out_of_range["items"] == []
        by_root = {
            item["display_group_id"]: item
            for item in first["items"] + second["items"]
        }
        assert set(by_root) == {root_one["job_id"], root_two["job_id"]}
        grouped = by_root[root_one["job_id"]]
        assert grouped["job_id"] == "opening-primary"
        assert grouped["opening_count"] == grouped["direction_count"] == 5
        assert grouped["directions"] == [
            "CMF设计", "ID设计", "影像产品经理实习生", "交互设计", "UI设计"]
        assert set(grouped["display_locations"]) == {"东莞", "南京", "深圳"}
        assert grouped["jiebie_years"] == [2027]
        assert grouped["graduation_cohorts"] == ["2027 届"]
        assert grouped["source_count"] == 2, grouped
        assert grouped["apply_urls"] == ["https://example.test/campus/design"]
        assert by_root[root_two["job_id"]]["opening_count"] == 2
        assert by_root[root_two["job_id"]]["directions"] == ["交互设计", "UI设计"]
        assert len({item["display_group_id"] for item in by_root.values()}) == 2

        public_group = server._job_public(grouped)
        assert public_group["display_group_id"] == root_one["job_id"]
        assert public_group["opening_count"] == 5
        assert "root_job_id" not in public_group
        restricted_group = {
            **grouped,
            "enterprise_nature": "FOREIGN_ENTERPRISE",
            "enterprise_nature_evidence_type": "SOURCE_EXPLICIT",
            "enterprise_nature_evidence_detail": "source column: foreign enterprise",
            "enterprise_nature_evidence_captured_at": "2026-07-29T10:00:00+08:00",
            "enterprise_nature_evidence_confidence": 0.95,
            "enterprise_nature_rule_version": "enterprise-nature-v1",
        }
        locked_group = server._job_public(restricted_group)
        assert locked_group["apply_url"] is None
        assert locked_group["apply_urls"] is None

        connection = store.conn()
        connection.execute(
            """INSERT INTO job_openings(
                 opening_id,parent_job_id,company,position,normalized_position,
                 location,batch,jiebie_years,requirements,apply_url,
                 deadline_status,deadline_at,extraction_method,extraction_version,
                 confidence,evidence,review_status,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            ("opening-a-later", root_one["job_id"], company, "包装设计", "packaging",
             "深圳", "校园招聘", "[2027]", "面向应届毕业生",
             "https://example.test/campus/design", "OPEN", "2027-12-31",
             "test", "test-v1", 1.0, "{}", "structured",
             "2026-03-01", "2026-03-01"),
        )
        connection.commit()
        counts = connection.execute(
            """SELECT (SELECT COUNT(*) FROM jobs) AS jobs,
                      (SELECT COUNT(*) FROM job_openings) AS openings,
                      (SELECT COUNT(*) FROM job_source_records) AS sources"""
        ).fetchone()
        connection.close()
        refreshed = store.get_company_catalog(
            "display-user", company_id, page=1, page_size=20)
        refreshed_group = next(
            item for item in refreshed["items"]
            if item["display_group_id"] == root_one["job_id"])
        assert refreshed_group["job_id"] == "opening-primary"
        assert refreshed_group["opening_count"] == 6
        assert dict(counts) == {"jobs": 2, "openings": 8, "sources": 3}

        print("company detail display groups: PASS")
        return 0
    finally:
        shutil.rmtree(data_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
