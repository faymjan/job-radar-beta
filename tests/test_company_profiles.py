#!/usr/bin/env python3
"""Official company profile publication rejects unverifiable sources."""

import os
import shutil
import sys
import tempfile


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")


def main():
    data_dir = tempfile.mkdtemp(prefix="jobradar-company-profiles-")
    os.environ.update({"DATABASE_BACKEND": "sqlite", "DATABASE_URL": "",
                       "JOBRADAR_DATA_DIR": data_dir, "SECURE_COOKIE": "0"})
    sys.path.insert(0, APP)
    import company_profiles
    import store
    try:
        store.init_db()
        now = store.now_iso()
        c = store.conn()
        c.execute("""INSERT INTO employer_entities(
          employer_id,canonical_name,official_domain,created_at,updated_at)
          VALUES(?,?,?,?,?)""", ("co_profile", "受控简介公司", "example.test", now, now))
        c.commit(); c.close()
        result = company_profiles.publish_official_profiles([
            {"company_key": "co_profile", "summary_text": "官方简介。",
             "source_type": "official_website", "source_url": "https://example.test/about",
             "confidence": 0.95, "source_record": {"title": "About"}},
            {"company_key": "co_profile", "summary_text": "不应发布。",
             "source_type": "official_website", "source_url": "https://untrusted.example/about",
             "confidence": 0.95},
        ])
        assert result["accepted"] == result["published"] == 1, result
        assert result["rejected"] == 1, result
        c = store.conn()
        row = c.execute("SELECT summary_text,summary_source,source_url FROM company_public_summaries WHERE company_key=?", ("co_profile",)).fetchone()
        evidence = c.execute("SELECT verification_status,confidence FROM company_public_profile_evidence WHERE company_key=?", ("co_profile",)).fetchone()
        c.close()
        assert row["summary_text"] == "官方简介。" and row["summary_source"] == "official_company_profile"
        assert row["source_url"] == "https://example.test/about"
        assert evidence["verification_status"] == "PUBLISHED" and float(evidence["confidence"]) == 0.95
        print("company profiles: PASS")
    finally:
        shutil.rmtree(data_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
