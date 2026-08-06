# -*- coding: utf-8 -*-
"""Closeout regression checks for hybrid reads and sync receipts."""
import os
import shutil
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="jrb_beta_closeout_")
os.environ.update({
    "DATABASE_BACKEND": "sqlite",
    "DATABASE_URL": "",
    "SESSION_SECRET": "x" * 24,
    "SIGN_SECRET": "y" * 24,
    "CSRF_SECRET": "z" * 24,
    "SYNC_SECRET": "s" * 24,
    "JOBRADAR_DATA_DIR": TMP,
})
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))

import hybrid_jobs
import store


def main():
    try:
        store.init_db()
        c = store.conn()
        now = store.now_iso()
        job_id = "job-closeout"
        raw_id = "raw-closeout"
        canonical_id = "cj-closeout"
        c.execute(
            """INSERT INTO employer_entities(
                 employer_id,canonical_name,entity_type,created_at,updated_at)
               VALUES(?,?,?,?,?)""",
            ("co_test", "测试公司", "PRIVATE_COMPANY", now, now),
        )
        c.execute(
            "INSERT INTO jobs(job_id,company,position,location,requirements,apply_url,"
            "deadline_status,record_kind) VALUES(?,?,?,?,?,?,?,?)",
            (job_id, "测试公司", "旧标题", "上海", "旧要求",
             "https://example.test/legacy", "OPEN", "atomic"),
        )
        c.execute(
            """INSERT INTO raw_job_source_record(
                 raw_record_id,source_id,batch_id,raw_company_name,raw_job_title,
                 raw_payload,import_time,content_hash)
               VALUES(?,?,?,?,?,?,?,?)""",
            (raw_id, "sheet-a", "batch-a", "测试公司", "旧标题",
             '{"job_id":"job-closeout"}', now, "hash-closeout"),
        )
        c.execute(
            """INSERT INTO fusion_canonical_jobs(
                 canonical_job_id,canonical_employer_id,canonical_title,
                 location,requirement,application_url,source_count,
                 quality_score,quality_level,job_status,production_job_id,
                 created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (canonical_id, "co_test", "新标题", "北京", "新要求",
             "https://example.test/canonical", 2, 90, "A", "ACTIVE",
             job_id, now, now),
        )
        c.execute(
            """INSERT INTO fusion_source_job_record(
                 source_record_id,raw_record_id,source_id,canonical_job_id,
                 raw_title,content_hash,match_type,match_confidence,
                 created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            ("fsr-closeout", raw_id, "sheet-a", canonical_id, "旧标题",
             "hash-closeout", "EXACT_MATCH", 1, now, now),
        )
        c.commit()
        c.close()

        rows, meta = hybrid_jobs.overlay_rows([{
            "job_id": job_id, "position": "旧标题", "location": "上海",
            "requirements": "旧要求", "apply_url": "https://example.test/legacy",
        }])
        assert rows[0]["position"] == "新标题"
        assert rows[0]["job_id"] == job_id
        assert meta["overlayCount"] == 1

        opening_rows, opening_meta = hybrid_jobs.overlay_rows([
            {
                "job_id": f"opening-{quality}", "parent_job_id": job_id,
                "position": f"{quality} 具体子岗位", "location": "上海",
                "requirements": "子岗位要求",
                "apply_url": "https://example.test/opening",
                "opening_quality": quality,
            }
            for quality in ("structured", "verified", "candidate")
        ] + [{
            "job_id": "opening-empty", "parent_job_id": job_id,
            "position": "", "location": "上海", "opening_quality": "structured",
        }, {
            "job_id": "source-only", "position": "来源岗位", "location": "广州",
        }])
        for quality, opening in zip(
                ("structured", "verified", "candidate"), opening_rows[:3]):
            assert opening["position"] == f"{quality} 具体子岗位"
            assert opening["location"] == "北京"
            assert opening["hybrid_source"] == "canonical_overlay"
        assert opening_rows[3]["position"] == "新标题"
        assert opening_rows[3]["hybrid_source"] == "canonical_overlay"
        assert opening_rows[4]["position"] == "来源岗位"
        assert opening_rows[4]["hybrid_source"] == "legacy"
        assert opening_meta == {
            "overlayCount": 4, "legacyPassthroughCount": 1, "total": 5}
        assert len({
            (opening["job_id"], opening["position"])
            for opening in opening_rows[:3]
        }) == 3

        captured = {}

        class EmptyCursor:
            def fetchall(self):
                return []

        class RecordingConnection:
            def execute(self, sql, params=()):
                captured["sql"] = sql
                captured["params"] = tuple(params)
                return EmptyCursor()

            def close(self):
                pass

        original_conn = hybrid_jobs.store.conn
        hybrid_jobs.store.conn = RecordingConnection
        try:
            assert hybrid_jobs._canonical_rows([job_id, job_id]) == {}
        finally:
            hybrid_jobs.store.conn = original_conn
        assert "fc.production_job_id IN (?)" in captured["sql"]
        assert "jsr.job_id IN (?)" in captured["sql"]
        assert captured["params"] == (job_id, job_id, job_id)

        receipt = store.record_sync_upload_receipt(
            "idempotent-closeout", "client-a", "payload-a",
            "DRY_RUN", True, {"ok": True},
        )
        assert receipt and store.get_sync_upload_receipt(
            "idempotent-closeout")["payload_hash"] == "payload-a"
        print("beta closeout tests: ok")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
