#!/usr/bin/env python3
"""Focused contracts for public Workday CXS response normalization."""
import json
import os
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
sys.path.insert(0, str(ROOT / "app"))
os.environ.setdefault("DATABASE_BACKEND", "sqlite")
os.environ.setdefault("DATABASE_URL", "")
os.environ.setdefault("SESSION_SECRET", "workday-adapter-test-session-secret")
os.environ.setdefault("SIGN_SECRET", "workday-adapter-test-sign-secret")
os.environ.setdefault("CSRF_SECRET", "workday-adapter-test-csrf-secret")
os.environ.setdefault("SYNC_SECRET", "workday-adapter-test-sync-secret")

import ats_sources
import daily_data_pipeline as pipeline


FEED = {
    "id": "acme",
    "sourceId": "ats:workday:acme",
    "provider": "workday",
    "board": "acme",
    "company": "Acme",
    "careersUrl": "https://acme.wd5.myworkdayjobs.com/acme",
}


def posting(**overrides):
    item = {
        "jobPostingId": "REQ-123",
        "title": "Backend Engineer",
        "externalPath": "/job/REQ-123",
        "locationsText": "Shanghai",
    }
    item.update(overrides)
    return item


class WorkdayAdapterTests(unittest.TestCase):
    def test_legacy_dict_bullet_fields_preserve_native_identity(self):
        jobs = ats_sources.parse_workday({"jobPostings": [posting(
            bulletFields={"requisitionId": "REQ-123", "team": "Engineering"},
        )]}, FEED)

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["source_job_id"], "REQ-123")
        self.assertEqual(jobs[0]["source_job_key"], "REQ-123")
        self.assertEqual(jobs[0]["requisition_id"], "REQ-123")
        self.assertIn("Engineering", jobs[0]["requirements"])

    def test_legacy_dict_requisition_precedes_bullet_external_job_id(self):
        jobs = ats_sources.parse_workday({"jobPostings": [posting(
            jobPostingId="",
            externalJobId="",
            bulletFields={
                "requisitionId": "REQ-123",
                "externalJobId": "EXT-999",
            },
        )]}, FEED)

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["source_job_id"], "REQ-123")
        self.assertEqual(jobs[0]["source_job_key"], "REQ-123")

    def test_list_bullet_fields_match_dict_identity_without_duplicates(self):
        dict_jobs = ats_sources.parse_workday({"jobPostings": [posting(
            bulletFields={"requisitionId": "REQ-123", "team": "Engineering"},
        )]}, FEED)
        with open(FIXTURES / "workday_cxs_list_bullet_fields.json", encoding="utf-8") as handle:
            fixture = json.load(handle)
        bullets = fixture["jobPostings"][0]["bulletFields"]
        self.assertIsInstance(bullets, list)
        self.assertTrue(all(isinstance(value, str) for value in bullets))
        list_jobs = ats_sources.parse_workday(fixture, FEED)

        self.assertEqual(len(list_jobs), 1)
        self.assertEqual(list_jobs[0]["source_job_id"], "REQ-123")
        self.assertEqual(list_jobs[0]["source_job_key"], "REQ-123")
        self.assertEqual(list_jobs[0]["job_id"], dict_jobs[0]["job_id"])
        self.assertIn("Engineering", list_jobs[0]["requirements"])

        wrapped_jobs = ats_sources.parse_workday({"jobPostings": [posting(
            jobPostingId="",
            bulletFields=[
                {"label": "requisitionId", "value": "REQ-123"},
                "Engineering",
            ],
        )]}, FEED)
        self.assertEqual(wrapped_jobs[0]["source_job_id"], "REQ-123")

    def test_empty_bullet_fields_and_empty_snapshot_are_valid(self):
        jobs = ats_sources.parse_workday({"jobPostings": [posting(
            bulletFields=[],
        )]}, FEED)

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["source_job_id"], "REQ-123")
        self.assertEqual(
            ats_sources.parse_workday({"jobPostings": [], "total": 0}, FEED), [])

    def test_malformed_shape_is_fetch_failed_not_empty_success(self):
        malformed = {"jobPostings": [posting(bulletFields="not-a-collection")]}
        with self.assertRaisesRegex(
                ats_sources.WorkdayPayloadError,
                "workday_bullet_fields_object_or_list_required"):
            ats_sources.parse_workday(malformed, FEED)

        result = pipeline._scan_feed(
            {"source_id": FEED["sourceId"], "company_name": "Acme"}, FEED,
            fetcher=lambda *args: malformed,
        )
        self.assertEqual(result["health"], "FAILED")
        self.assertEqual(result["status"], "FETCH_FAILED")
        self.assertEqual(result["error_code"], "WorkdayPayloadError")

    def test_malformed_postings_collection_is_fetch_failed(self):
        malformed = {"jobPostings": {"unexpected": "object"}}
        result = pipeline._scan_feed(
            {"source_id": FEED["sourceId"], "company_name": "Acme"}, FEED,
            fetcher=lambda *args: malformed,
        )
        self.assertEqual(result["health"], "FAILED")
        self.assertEqual(result["status"], "FETCH_FAILED")
        self.assertEqual(result["error_code"], "WorkdayPayloadError")

    def test_full_pages_without_total_are_partial_not_healthy(self):
        paged_feed = {**FEED, "pageSize": 2, "maxPages": 2}

        def full_page_fetcher(_url, _feed, request):
            offset = request["offset"]
            return {"jobPostings": [
                posting(jobPostingId=f"REQ-{offset + 1}",
                        externalPath=f"/job/REQ-{offset + 1}"),
                posting(jobPostingId=f"REQ-{offset + 2}",
                        externalPath=f"/job/REQ-{offset + 2}"),
            ]}

        payload = ats_sources._workday_fetch_all(
            paged_feed, fetcher=full_page_fetcher)
        self.assertFalse(payload["_workday"]["complete"])
        self.assertEqual(payload["_workday"]["pageCount"], 2)

        result = pipeline._scan_feed(
            {"source_id": FEED["sourceId"], "company_name": "Acme"},
            paged_feed, fetcher=full_page_fetcher,
        )
        self.assertEqual(result["health"], "DEGRADED")
        self.assertEqual(result["status"], "PARTIAL_RESULT")
        self.assertEqual(result["error_code"], "PARTIAL_RESULT")

    def test_terminal_short_page_is_complete_without_total_hint(self):
        paged_feed = {**FEED, "pageSize": 2, "maxPages": 2}

        def terminal_page_fetcher(_url, _feed, request):
            offset = request["offset"]
            if offset:
                return {"jobPostings": [posting(
                    jobPostingId="REQ-3", externalPath="/job/REQ-3",
                )]}
            return {"jobPostings": [
                posting(jobPostingId="REQ-1", externalPath="/job/REQ-1"),
                posting(jobPostingId="REQ-2", externalPath="/job/REQ-2"),
            ]}

        payload = ats_sources._workday_fetch_all(
            paged_feed, fetcher=terminal_page_fetcher)
        self.assertTrue(payload["_workday"]["complete"])
        self.assertEqual(len(payload["jobPostings"]), 3)

    def test_total_completion_at_page_limit_is_complete(self):
        paged_feed = {**FEED, "pageSize": 2, "maxPages": 2}

        def counted_page_fetcher(_url, _feed, request):
            offset = request["offset"]
            return {"total": 4, "jobPostings": [
                posting(jobPostingId=f"REQ-{offset + 1}",
                        externalPath=f"/job/REQ-{offset + 1}"),
                posting(jobPostingId=f"REQ-{offset + 2}",
                        externalPath=f"/job/REQ-{offset + 2}"),
            ]}

        payload = ats_sources._workday_fetch_all(
            paged_feed, fetcher=counted_page_fetcher)
        self.assertTrue(payload["_workday"]["complete"])
        self.assertEqual(payload["_workday"]["expectedPageCount"], 2)

    def test_repeated_page_and_non_scalar_identity_fail_closed(self):
        paged_feed = {**FEED, "pageSize": 2, "maxPages": 3}
        repeated_page = {"total": 4, "jobPostings": [
            posting(jobPostingId="REQ-1", externalPath="/job/REQ-1"),
            posting(jobPostingId="REQ-2", externalPath="/job/REQ-2"),
        ]}
        with self.assertRaisesRegex(
                ats_sources.WorkdayPayloadError, "workday_repeated_page"):
            ats_sources._workday_fetch_all(
                paged_feed, fetcher=lambda *_args: repeated_page)

        malformed = {"jobPostings": [posting(jobPostingId=["REQ-123"])]}
        result = pipeline._scan_feed(
            {"source_id": FEED["sourceId"], "company_name": "Acme"}, FEED,
            fetcher=lambda *_args: malformed,
        )
        self.assertEqual(result["health"], "FAILED")
        self.assertEqual(result["status"], "FETCH_FAILED")
        self.assertEqual(result["error_code"], "WorkdayPayloadError")

    def test_short_page_cannot_override_declared_total(self):
        paged_feed = {**FEED, "pageSize": 2, "maxPages": 3}
        payload = ats_sources._workday_fetch_all(
            paged_feed,
            fetcher=lambda *_args: {"total": 10, "jobPostings": [
                posting(jobPostingId="REQ-1", externalPath="/job/REQ-1"),
            ]},
        )
        self.assertFalse(payload["_workday"]["complete"])


if __name__ == "__main__":
    raise SystemExit(unittest.main())
