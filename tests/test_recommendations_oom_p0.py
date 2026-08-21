"""Final recommendation version, pagination, and bounded-read regressions."""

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

import auth
import config
import scoring
import store

# This module owns an atomic-only fixture.  Pin the feature flag after import
# so a multi-module unittest process cannot inherit another test's config.
config.ENABLE_HYBRID_JOB_READ = False


def _match(score, direction="product", evidence_gate="supported"):
    return {
        "overall_score": score,
        "rec_level": "精准匹配",
        "eligible": 1,
        "eligibility": "eligible",
        "hard_excluded": False,
        "evidence_gate": evidence_gate,
        "career_direction_key": direction,
        "direction_precision": "exact",
        "capability_evidence": {},
        "reasons": [],
        "gaps": [],
        "preference_evidence": {},
    }


def _version_item(index, score=50, direction=None, keyword=False, company=None):
    job_id = f"version-job-{index:05d}"
    company = company or f"Company {index:05d}"
    job = {
        "job_id": job_id,
        "company": company,
        "position": "产品经理",
        "location": "上海" if index % 2 == 0 else "北京",
        "industry": "互联网",
        "requirements": "产品分析" + (" needle" if keyword else ""),
        "deadline_status": "OPEN",
        "first_seen_at": "2026-08-20",
        "recommendation_target": "atomic",
        "opening_quality": "verified_record",
    }
    match = _match(score, direction=direction or f"direction-{index % 7}")
    return {
        "target_id": job_id,
        "root_job_id": job_id,
        "target_kind": "atomic",
        "final_score": score,
        "rec_level": match["rec_level"],
        "eligibility": match["eligibility"],
        "direction_key": match["career_direction_key"],
        "direction_precision": match["direction_precision"],
        "evidence_gate": match["evidence_gate"],
        "recommendation_group": "worth_trying",
        "is_today_new": False,
        "sort_quality": 85,
        "direction_exact": True,
        "opening_quality_rank": 1,
        "normalized_company": scoring._normalized_role(company),
        "normalized_position": scoring._normalized_role(job["position"]),
        "company": company,
        "position": job["position"],
        "location": job["location"],
        "industry": job["industry"],
        "requirements": job["requirements"],
        "deadline_status": job["deadline_status"],
        "job": job,
        "match": match,
    }


class RecommendationsP0Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        store.init_db()
        password_hash, salt = auth.hash_password("P0-test-password")
        cls.uid = store.create_user(
            "recommendations-p0@example.test", "P0", password_hash, salt,
            membership_tier="vip")
        store.upsert_profile(cls.uid, {
            "degree": "本科", "school_ug": "测试大学", "major_ug": "计算机",
            "intent_positions": ["产品经理"], "intent_cities": ["上海"],
        })
        cls.digest = store.recommendation_input_hash(cls.uid)
        cls.version = store.begin_recommendation_version(
            cls.uid, store.get_profile(cls.uid)["profile_version"], cls.digest)
        for start in range(0, 1000, 200):
            store.write_recommendation_items_batch(
                cls.uid, cls.version,
                [_version_item(index, keyword=index % 10 == 0)
                 for index in range(start, start + 200)])
        assert store.finalize_recommendation_version(
            cls.uid, cls.version, store.get_profile(cls.uid)["profile_version"],
            cls.digest, hybrid=False)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TMP, ignore_errors=True)

    def test_completed_get_never_scores_and_materializes_only_page(self):
        with mock.patch.object(
                scoring, "score_vip_target",
                side_effect=AssertionError("GET must not score")), \
             mock.patch.object(
                scoring.store, "get_user_matches_map",
                side_effect=AssertionError("GET must not read full matches")):
            items, total, page, page_size = scoring.search_vip_recommendations(
                self.uid, page=1, page_size=40)
        self.assertEqual((total, page, page_size, len(items)), (1000, 1, 40, 40))

    def test_pages_are_disjoint_complete_and_deterministic_with_large_ties(self):
        pages = {}
        for page in (1, 2, 3, 18, 25):
            first, total, _, _ = scoring.search_vip_recommendations(
                self.uid, page=page, page_size=40)
            second, repeated_total, _, _ = scoring.search_vip_recommendations(
                self.uid, page=page, page_size=40)
            pages[page] = [item["job"]["job_id"] for item in first]
            self.assertEqual(pages[page], [item["job"]["job_id"] for item in second])
            self.assertEqual(total, repeated_total)
        first_three = pages[1] + pages[2] + pages[3]
        self.assertEqual(len(first_three), len(set(first_three)))
        all_ids = []
        for page in range(1, 26):
            items, total, _, _ = scoring.search_vip_recommendations(
                self.uid, page=page, page_size=40)
            all_ids.extend(item["job"]["job_id"] for item in items)
        self.assertEqual(total, 1000)
        self.assertEqual(len(all_ids), len(set(all_ids)))
        self.assertEqual(len(all_ids), total)

    def test_keyword_location_company_count_equals_paged_population(self):
        cases = (
            ({"keyword": "needle"}, 100),
            ({"location": "上海"}, 500),
            ({"company": "Company 00042"}, 1),
        )
        for filters, expected in cases:
            seen = []
            page = 1
            while True:
                items, total, _, _ = scoring.search_vip_recommendations(
                    self.uid, filters=filters, page=page, page_size=40)
                seen.extend(item["job"]["job_id"] for item in items)
                if not items:
                    break
                page += 1
            self.assertEqual(total, expected)
            self.assertEqual(len(seen), expected)
            self.assertEqual(len(seen), len(set(seen)))

    def test_building_v2_never_replaces_completed_v1(self):
        before = store.get_current_recommendation_version(self.uid)
        profile_version = store.upsert_profile(self.uid, {"career_direction": "AI 产品"})
        digest = store.recommendation_input_hash(self.uid)
        v2 = store.begin_recommendation_version(self.uid, profile_version, digest)
        store.write_recommendation_items_batch(
            self.uid, v2, [_version_item(9001, score=100)])
        current = store.get_current_recommendation_version(self.uid)
        items, total, _, _ = scoring.search_vip_recommendations(
            self.uid, page=1, page_size=40)
        self.assertEqual(current["recommendation_version"], before["recommendation_version"])
        self.assertEqual(total, 1000)
        self.assertNotIn("version-job-09001", {
            item["job"]["job_id"] for item in items})

    def test_later_eligible_rows_fill_page_when_early_direction_is_none(self):
        password_hash, salt = auth.hash_password("P0-chow-password")
        uid = store.create_user(
            "recommendations-chow@example.test", "Chow", password_hash, salt,
            membership_tier="vip")
        profile_version = store.upsert_profile(uid, {
            "degree": "本科", "school_ug": "测试大学", "major_ug": "计算机",
            "intent_positions": ["产品经理"], "intent_cities": ["上海"],
        })
        profile = store.profile_to_scoring(uid)
        digest = store.recommendation_input_hash(uid)

        def candidate(index):
            return {
                "job_id": f"chow-candidate-{index:04d}",
                "company": f"Chow Company {index:04d}",
                "position": "产品经理", "location": "上海", "industry": "互联网",
                "batch": "秋招", "jiebie_years": "[2027]",
                "requirements": "产品分析与项目交付", "apply_url": "https://example.test",
                "deadline_status": "OPEN", "days_left": 30, "deadline_at": "",
                "first_seen_at": "2026-08-20", "job_version": 1,
                "record_kind": "atomic", "recruit_status": "",
                "target_kind": "atomic",
            }

        def candidate_page(_uid, phase, after, limit):
            self.assertLessEqual(limit, 200)
            if phase == "opening":
                return [], None
            if not after:
                return [candidate(index) for index in range(200)], "chow-candidate-0199"
            if after == "chow-candidate-0199":
                return [candidate(index) for index in range(200, 250)], "chow-candidate-0249"
            return [], None

        def score(job, *_args, **_kwargs):
            index = int(job["job_id"].rsplit("-", 1)[-1])
            return None if index < 200 else _match(80, direction="product")

        with mock.patch.object(
                scoring.store, "get_recommendation_candidates_batch",
                side_effect=candidate_page), \
             mock.patch.object(scoring, "score_vip_target", side_effect=score):
            scoring._build_final_recommendation_version(
                uid, profile, profile_version, digest, 200)
        items, total, _, _ = scoring.search_vip_recommendations(
            uid, page=1, page_size=20)
        self.assertEqual(total, 50)
        self.assertEqual(len(items), 20)


if __name__ == "__main__":
    unittest.main()
