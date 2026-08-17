#!/usr/bin/env python3
"""Contracts for Workable native-identity location normalization."""
import os
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
os.environ.setdefault("DATABASE_BACKEND", "sqlite")
os.environ.setdefault("DATABASE_URL", "")
os.environ.setdefault("SESSION_SECRET", "workable-adapter-test-session-secret")
os.environ.setdefault("SIGN_SECRET", "workable-adapter-test-sign-secret")
os.environ.setdefault("CSRF_SECRET", "workable-adapter-test-csrf-secret")
os.environ.setdefault("SYNC_SECRET", "workable-adapter-test-sync-secret")

import ats_sources
import daily_data_pipeline as pipeline


FEED = {
    "id": "rystad-energy",
    "sourceId": "ats:workable:rystad-energy",
    "provider": "workable",
    "board": "rystad-energy",
    "company": "Rystad Energy",
}


def posting(*, city, title="Marketing Manager, Latin America",
            description="Own regional marketing."):
    return {
        "shortcode": "7D4AB1C229",
        "title": title,
        "city": city,
        "state": "State",
        "country": "Country",
        "application_url": "https://apply.workable.com/j/7D4AB1C229/apply",
        "employment_type": "Full-time",
        "description": description,
    }


class WorkableAdapterTests(unittest.TestCase):
    def test_same_native_job_at_multiple_locations_is_one_occurrence(self):
        jobs = ats_sources.parse_workable({"jobs": [
            posting(city="Rio de Janeiro"),
            posting(city="Houston"),
        ]}, FEED)

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["source_job_key"], "7D4AB1C229")
        self.assertEqual(jobs[0]["source_job_id"], "7D4AB1C229")
        self.assertEqual(
            jobs[0]["apply_url"],
            "https://apply.workable.com/j/7D4AB1C229/apply",
        )
        self.assertEqual(jobs[0]["location"], "Houston、State、Country、Rio de Janeiro")

        scan = pipeline.build_scan_snapshot([{
            "source_id": FEED["sourceId"], "company": "Rystad Energy",
            "provider": "workable", "health": "HEALTHY",
            "status": "COMPLETE_SUCCESS", "records": jobs,
        }], created_at="2026-08-17T00:00:00Z")
        self.assertEqual(scan["sources"][0]["duplicate_identity_count"], 0)

    def test_conflicting_same_native_identity_remains_for_review(self):
        jobs = ats_sources.parse_workable({"jobs": [
            posting(city="Rio de Janeiro"),
            posting(city="Houston", title="Marketing Director, Latin America"),
        ]}, FEED)

        self.assertEqual(len(jobs), 2)
        scan = pipeline.build_scan_snapshot([{
            "source_id": FEED["sourceId"], "company": "Rystad Energy",
            "provider": "workable", "health": "HEALTHY",
            "status": "COMPLETE_SUCCESS", "records": jobs,
        }], created_at="2026-08-17T00:00:00Z")
        records = scan["sources"][0]["records"]
        self.assertEqual(scan["sources"][0]["duplicate_identity_count"], 1)
        self.assertTrue(all(
            "DUPLICATE_SOURCE_IDENTITY" in record["review_reasons"]
            for record in records
        ))


if __name__ == "__main__":
    raise SystemExit(unittest.main())
