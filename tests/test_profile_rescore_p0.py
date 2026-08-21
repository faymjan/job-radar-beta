"""P0 regression tests for isolated, bounded profile rescoring."""

import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
TMP = tempfile.mkdtemp(prefix="jobradar-profile-p0-")
os.environ.update({
    "DATABASE_BACKEND": "sqlite",
    "DATABASE_URL": "",
    "SQLITE_DATABASE_PATH": os.path.join(TMP, "profile.db"),
    "JOBRADAR_DATA_DIR": TMP,
    "SESSION_SECRET": "x" * 24,
    "SIGN_SECRET": "y" * 24,
    "CSRF_SECRET": "z" * 24,
    "SYNC_SECRET": "s" * 24,
})
sys.path.insert(0, APP)

import auth
import scoring
import store
import profile_worker


class ProfileRescoreP0Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        store.init_db()
        password_hash, salt = auth.hash_password("P0-test-password")
        cls.uid = store.create_user("profile-p0@example.test", "P0", password_hash, salt,
                                    membership_tier="vip")
        store.upsert_profile(cls.uid, {
            "degree": "本科", "intent_positions": ["产品经理"],
            "intent_cities": ["上海"], "experiences": [],
        })

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TMP, ignore_errors=True)

    def test_unchanged_profile_hash_is_noop_and_changed_hash_requeues(self):
        pv = store.get_profile(self.uid)["profile_version"]
        first = store.queue_profile_analysis(self.uid, pv)
        second = store.queue_profile_analysis(self.uid, pv)
        self.assertTrue(first["queued"])
        self.assertFalse(second["queued"])
        self.assertEqual(second["reason"], "unchanged")

        new_pv = store.upsert_profile(self.uid, {"career_direction": "AI 产品"})
        third = store.queue_profile_analysis(self.uid, new_pv)
        self.assertTrue(third["queued"])
        self.assertNotEqual(first["profileHash"], third["profileHash"])

    def test_rescore_uses_only_bounded_keyset_batches(self):
        jobs = [
            {"job_id": f"job-{index}", "company": "Company", "position": f"P{index}",
             "job_version": 1}
            for index in range(7)
        ]
        pages = [(jobs[:4], ("Company", "P3", "job-3")), (jobs[4:], None)]
        writes = []

        def get_page(_after, _limit):
            return pages.pop(0) if pages else ([], None)

        def fake_score(job, _profile):
            return {"overall_score": int(job["job_id"].split("-")[-1]), "reasons": []}

        with mock.patch.object(scoring.store, "profile_to_scoring", return_value={}), \
             mock.patch.object(scoring.store, "get_profile", return_value={"profile_version": 2,
                                                                            "preference_version": 1}), \
             mock.patch.object(scoring.store, "get_jobs_batch", side_effect=get_page), \
             mock.patch.object(scoring.store, "get_user_matches_map", side_effect=AssertionError("full read")), \
             mock.patch.object(scoring.store, "get_user_matches_map_for_jobs", return_value={}), \
             mock.patch.object(scoring.store, "upsert_matches_bulk", side_effect=lambda _u, rows: writes.append(rows)), \
             mock.patch.object(scoring, "score_one", side_effect=fake_score), \
             mock.patch.object(scoring, "assign_daily_tiers"), \
             mock.patch.object(scoring, "_build_final_recommendation_version"), \
             mock.patch.object(scoring, "deepseek_available", return_value=False):
            result = scoring.rescore_user(self.uid, batch_size=4)

        self.assertEqual(result[:2], (7, 0))
        self.assertEqual(sum(len(batch) for batch in writes), 7)
        self.assertLessEqual(max(len(batch) for batch in writes), 4)
        actual = {
            row[0]: row[1]["overall_score"]
            for batch in writes for row in batch
        }
        expected = {job["job_id"]: int(job["job_id"].split("-")[-1]) for job in jobs}
        self.assertEqual(actual, expected)

    def test_worker_converts_scoring_failure_to_failed_job(self):
        with mock.patch.object(profile_worker.store, "claim_profile_analysis_job", return_value={
                "user_id": self.uid, "profile_version": 9, "profile_hash": "hash"}), \
             mock.patch.object(profile_worker.scoring, "rescore_user", side_effect=RuntimeError("boom")), \
             mock.patch.object(profile_worker.store, "update_profile_analysis") as update:
            self.assertTrue(profile_worker.run_once())
        update.assert_called_once_with(self.uid, 9, "failed", "analysis_failed")


if __name__ == "__main__":
    unittest.main()
