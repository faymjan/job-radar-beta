#!/usr/bin/env python3
"""Deterministic first-daily review audit and Web GPT export tests."""

import importlib.util
from pathlib import Path
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "first_daily_review_audit", ROOT / "scripts" / "audit_first_daily_release.py")
audit = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(audit)


def record(identity, *, title="Engineer", location="Shanghai", requirements="Python"):
    return {
        "source_id": "ats:test:atlas",
        "source_identity": "source_job_id:" + identity,
        "source_job_id": identity,
        "job_id": "job-" + identity,
        "company": "Atlas Systems",
        "company_id": "co_atlas",
        "position": title,
        "location": location,
        "industry": "Technology",
        "requirements": requirements,
        "apply_url": "https://jobs.example.test/" + identity,
        "semantic_fingerprint": "fingerprint-" + identity + "-" + requirements,
    }


class FirstDailyReviewAuditTests(unittest.TestCase):
    def release(self, include_semantic=True):
        previous = record("prior", requirements="Python")
        updated = record("prior", requirements="Python and SQL")
        events = [{
            "action": "NEW",
            "source_id": "ats:test:atlas",
            "source_identity": "source_job_id:new",
            "job_id": "job-new",
            "record": record("new"),
            "previous_record": None,
            "changed_fields": ["position", "requirements"],
            "evidence": {},
        }, {
            "action": "UPDATED",
            "source_id": "ats:test:atlas",
            "source_identity": "source_job_id:prior",
            "job_id": "job-prior",
            "record": updated,
            "previous_record": previous,
            "changed_fields": ["requirements"],
            "evidence": {},
        }, {
            "action": "NEEDS_REVIEW",
            "source_id": "ats:test:atlas",
            "source_identity": "source_job_id:missing",
            "job_id": "job-missing",
            "record": record("missing"),
            "evidence": {
                "reasons": ["CONSECUTIVE_MISSING_PENDING"],
                "missing_successes": 1,
                "threshold": 3,
            },
        }]
        if include_semantic:
            events.append({
                "action": "NEEDS_REVIEW",
                "source_id": "ats:test:atlas",
                "source_identity": "source_job_id:semantic",
                "job_id": "job-semantic",
                "record": record("semantic", location=""),
                "evidence": {"reasons": ["LOCATION_UNRESOLVED"]},
            })
        counts = {
            "new": 1,
            "updated": 1,
            "unchanged": 0,
            "closed": 0,
            "reopened": 0,
            "fetch_failed": 0,
            "invalid": 0,
            "needs_review": 2 if include_semantic else 1,
        }
        release = {
            "manifest": {
                "release_id": "dr_" + "a" * 32,
                "source_scan_id": "scan_fixture",
            },
            "delta": {"counts": counts, "events": events},
        }
        previous_snapshot = {"records": [previous, record("missing")],
                             "baseline_quarantine": []}
        governance = {"governance_index": {"employers_by_id": {
            "co_atlas": {"employer_id": "co_atlas",
                         "canonical_name": "Atlas Systems"}}}}
        return release, previous_snapshot, governance

    def test_deterministic_missing_closes_without_web_gpt(self):
        release, previous, governance = self.release(include_semantic=False)
        report = audit.audit_release(release, previous, governance)
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(report["review"]["deterministic_resolved"], 1)
        self.assertEqual(report["review"]["true_semantic_review"], 0)
        self.assertFalse(report["web_gpt_handoff_required"])
        self.assertEqual(report["diff_audit"]["false_new_rate"], 0.0)
        self.assertEqual(report["diff_audit"]["false_updated_rate"], 0.0)
        self.assertTrue(report["diff_audit"]["closure_detection_ran"])
        self.assertIn("BELOW_CONSECUTIVE_THRESHOLD_3",
                      report["diff_audit"]["zero_closed_reason"])

    def test_true_semantic_review_exports_required_sheets_and_lineage(self):
        release, previous, governance = self.release(include_semantic=True)
        report = audit.audit_release(release, previous, governance)
        self.assertEqual(report["review"]["true_semantic_review"], 1)
        self.assertTrue(report["web_gpt_handoff_required"])
        with tempfile.TemporaryDirectory(prefix="jobradar-review-xlsx-") as root:
            path = Path(root) / "first-daily-needs-review-fixture.xlsx"
            result = audit.write_webgpt_handoff(report, path)
            self.assertEqual(result["input_rows"], 1)
            self.assertEqual(result["input_roots"], 1)
            self.assertEqual(len(result["sha256"]), 64)
            from openpyxl import load_workbook
            workbook = load_workbook(path, read_only=True)
            self.assertEqual(workbook.sheetnames, [
                "Summary", "Employer Review", "Job Location Review",
                "Industry Review", "Enterprise Nature Review", "Conflicts",
            ])
            row = next(workbook["Job Location Review"].iter_rows(
                min_row=2, values_only=True))
            headers = [cell.value for cell in workbook[
                "Job Location Review"][1]]
            values = dict(zip(headers, row))
            self.assertEqual(values["stable_root_job_id"], "job-semantic")
            self.assertEqual(values["scan_id"], "scan_fixture")
            self.assertTrue(values["stable_backfill_key"].startswith(
                "daily_review_"))


if __name__ == "__main__":
    unittest.main()
