#!/usr/bin/env python3
"""PostgreSQL equivalence and bounded-read coverage for recommendations P0."""

import os
import subprocess
import sys
import types
import uuid
from unittest import mock


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from postgres_test_guard import load_target, verify_connection


TARGET = load_target(require_writes=True)
os.environ["DATABASE_BACKEND"] = "postgresql"
os.environ["DATABASE_URL"] = TARGET.url
os.environ.setdefault("DB_POOL_MIN_SIZE", "1")
os.environ.setdefault("DB_POOL_MAX_SIZE", "4")
os.environ.setdefault("DB_STATEMENT_TIMEOUT", "60000")
os.environ.setdefault("ENABLE_HYBRID_JOB_READ", "0")
os.environ.setdefault("SESSION_SECRET", "recommendations-pg-session-secret")
os.environ.setdefault("SIGN_SECRET", "recommendations-pg-sign-secret")
os.environ.setdefault("CSRF_SECRET", "recommendations-pg-csrf-secret")
os.environ.setdefault("SYNC_SECRET", "recommendations-pg-sync-secret")

import config
import scoring
import store
from db.migrations.postgres import MIGRATIONS


SCALE = 76_953
TOKEN = uuid.uuid4().hex[:12]
UID = "faymeg-pg-recommendations-" + TOKEN


def _match(*_args, **_kwargs):
    """Deliberately tied score: exercises every deterministic tie-break."""
    return {
        "overall_score": 50,
        "rec_level": "精准匹配",
        "eligible": 1,
        "eligibility": "eligible",
        "hard_excluded": False,
        "evidence_gate": "supported",
        "career_direction_key": "product",
        "direction_precision": "exact",
        "capability_evidence": {},
        "reasons": [],
        "gaps": [],
        "preference_evidence": {},
    }


def _legacy_module():
    source = subprocess.check_output(
        ["git", "show", "028b738^:app/scoring.py"], cwd=ROOT, text=True)
    module = types.ModuleType("legacy_recommendations_scoring")
    module.__file__ = "legacy_recommendations_scoring.py"
    exec(compile(source, module.__file__, "exec"), module.__dict__)
    module.store.ensure_opening_candidates = lambda: None
    return module


def _seed():
    store.upsert_profile(UID, {
        "degree": "本科", "school_ug": "测试大学", "major_ug": "计算机",
        "intent_positions": ["产品经理"], "intent_cities": ["上海"],
    })
    now = store.now_iso()
    c = store.conn()
    try:
        c.execute("BEGIN")
        # COPY keeps fixture setup short without changing the application read
        # path under test.
        with c._raw.cursor().copy("""COPY jobs(
            job_id,company,position,location,industry,batch,jiebie_years,
            requirements,apply_url,deadline_status,days_left,deadline_at,
            job_version,first_seen_at,record_kind) FROM STDIN""") as copy:
            for index in range(SCALE):
                job_id = f"pg-recommendations-{TOKEN}-{index:05d}"
                requirements = "岗位职责与产品分析" + (" needle" if index % 10 == 0 else "")
                copy.write_row((
                    job_id, f"Company {index:05d}", "产品经理", "上海", "互联网", "秋招",
                    "[2027]", requirements, "https://example.test/jobs", "OPEN", 30,
                    "", 1, now, "atomic",
                ))
        with c._raw.cursor().copy("""COPY user_job_matches(
            user_id,job_id,eligible,eligibility,overall_score,rec_level) FROM STDIN""") as copy:
            for index in range(SCALE):
                copy.write_row((UID, f"pg-recommendations-{TOKEN}-{index:05d}",
                                1, "eligible", 50, "精准匹配"))
        c.commit()
    finally:
        c.close()


def _ids(items):
    return [item["job"]["job_id"] for item in items]


def main():
    c = store.conn()
    try:
        verify_connection(c, TARGET)
        versions = [row["version"] for row in c.execute(
            "SELECT version FROM schema_migrations ORDER BY version").fetchall()]
    finally:
        c.close()
    assert versions == [name[1:5] for name in MIGRATIONS]
    assert versions[-1] == "0028"
    _seed()
    legacy = _legacy_module()
    pages = (1, 2, 962, 1924)
    scored = []

    def counted_match(job, *args, **kwargs):
        scored.append(job["job_id"])
        return _match(job, *args, **kwargs)

    with mock.patch.object(scoring, "score_vip_target", side_effect=counted_match), \
         mock.patch.object(legacy, "score_vip_target", side_effect=_match):
        for page in pages:
            old_items, old_total, _, _ = legacy.search_vip_recommendations(
                UID, page=page, page_size=40)
            new_items, new_total, _, _ = scoring.search_vip_recommendations(
                UID, page=page, page_size=40)
            assert _ids(new_items) == _ids(old_items), page
            assert new_total == old_total == SCALE
            assert [item["match"]["overall_score"] for item in new_items] == [50] * len(new_items)
            assert [item["match"]["eligibility"] for item in new_items] == ["eligible"] * len(new_items)
            assert [item["match"]["daily_tier"] for item in new_items] == [
                item["match"]["daily_tier"] for item in old_items]

        all_items, no_keyword_total, _, _ = scoring.search_vip_recommendations(
            UID, page=1, page_size=40)
        keyword_items, keyword_total, _, _ = scoring.search_vip_recommendations(
            UID, filters={"keyword": "needle"}, page=1, page_size=40)

    assert len(all_items) == len(keyword_items) == 40
    assert no_keyword_total == SCALE
    assert keyword_total == (SCALE + 9) // 10
    assert len(scored) <= (len(pages) + 2) * 200
    print("postgresql recommendations OOM P0: PASS")
    print({
        "database": TARGET.database,
        "schema": versions[-1],
        "scaleRows": SCALE,
        "pages": pages,
        "rowsMaterializedMax": 200,
        "keywordTotal": keyword_total,
        "noKeywordTotal": no_keyword_total,
    })


if __name__ == "__main__":
    main()
