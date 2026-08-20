"""Regression coverage for bounded recommendation reads."""

import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
TMP = tempfile.mkdtemp(prefix="jobradar-recommendations-p0-")
os.environ.update({
    "DATABASE_BACKEND": "sqlite",
    "DATABASE_URL": "",
    "SQLITE_DATABASE_PATH": os.path.join(TMP, "recommendations.db"),
    "JOBRADAR_DATA_DIR": TMP,
    "ENABLE_HYBRID_JOB_READ": "0",
    "SESSION_SECRET": "x" * 24,
    "SIGN_SECRET": "y" * 24,
    "CSRF_SECRET": "z" * 24,
    "SYNC_SECRET": "s" * 24,
})
sys.path.insert(0, APP)

import scoring
import store


class RecommendationsP0Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        store.init_db()
        cls.uid = "recommendations-p0-user"
        store.upsert_profile(cls.uid, {
            "degree": "本科", "school_ug": "测试大学", "major_ug": "计算机",
            "intent_positions": ["产品经理"], "intent_cities": ["上海"],
        })
        c = store.conn()
        for index in range(1000):
            c.execute(
                """INSERT INTO jobs(
                    job_id,company,position,location,industry,batch,jiebie_years,
                    requirements,apply_url,deadline_status,days_left,deadline_at,
                    job_version,first_seen_at,record_kind)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (f"scale-job-{index:04d}", f"Company {index}", "产品经理", "上海",
                 "互联网", "秋招", "[2027]", "产品分析与项目交付", "https://example.test",
                 "OPEN", 30, "", 1, "2026-08-20", "atomic"),
            )
            c.execute(
                "INSERT INTO user_job_matches(user_id,job_id,eligible,overall_score,rec_level) VALUES(?,?,?,?,?)",
                (cls.uid, f"scale-job-{index:04d}", 1, 1000 - index, "精准匹配"),
            )
        c.commit()
        c.close()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TMP, ignore_errors=True)

    def test_large_scope_reads_only_bounded_window(self):
        scored = []

        def fake_score(job, *_args, **_kwargs):
            scored.append(job["job_id"])
            return {
                "overall_score": 50, "rec_level": "精准匹配", "hard_excluded": False,
                "evidence_gate": "supported", "career_direction_key": "product",
                "direction_precision": "exact", "capability_evidence": {},
                "reasons": [], "gaps": [], "preference_evidence": {},
            }

        with mock.patch.object(scoring, "score_vip_target", side_effect=fake_score), \
             mock.patch.object(scoring.store, "ensure_opening_candidates",
                               side_effect=AssertionError("GET must not generate openings")), \
             mock.patch.object(scoring.store, "get_user_matches_map",
                               side_effect=AssertionError("recommendations must not read full matches")):
            items, total, page, page_size = scoring.search_vip_recommendations(
                self.uid, page=1, page_size=20)

        self.assertEqual(page, 1)
        self.assertEqual(page_size, 20)
        self.assertEqual(total, 1000)
        self.assertEqual(len(items), 20)
        self.assertLessEqual(len(scored), 200)

    def test_later_page_remains_bounded(self):
        scored = []

        def fake_score(job, *_args, **_kwargs):
            scored.append(job["job_id"])
            return {
                "overall_score": 50, "rec_level": "精准匹配", "hard_excluded": False,
                "evidence_gate": "supported", "career_direction_key": "product",
                "direction_precision": "exact", "capability_evidence": {},
                "reasons": [], "gaps": [], "preference_evidence": {},
            }

        with mock.patch.object(scoring, "score_vip_target", side_effect=fake_score):
            items, total, page, page_size = scoring.search_vip_recommendations(
                self.uid, page=20, page_size=20)

        self.assertEqual((page, page_size, total), (20, 20, 1000))
        self.assertEqual(len(items), 20)
        self.assertLessEqual(len(scored), 200)


if __name__ == "__main__":
    unittest.main()
