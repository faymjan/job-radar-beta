#!/usr/bin/env python3
"""Focused tests for deterministic redacted daily-release review reports."""

import copy
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import daily_data_pipeline as pipeline
import daily_data_review_report as report


UUID = "11111111-1111-4111-8111-111111111111"
OPT_IDENTIFIER = "opt_5cb5e65b"
COMPANY_KEY = "company_key:private-company"


def event(action, source_id, record=None, previous_record=None, **kwargs):
    return {
        "action": action,
        "source_id": source_id,
        "source_identity": kwargs.pop("source_identity", "source_job_id:example-1"),
        "job_id": kwargs.pop("job_id", "j_1234567890abcdef"),
        "record": record or {},
        "previous_record": previous_record,
        **kwargs,
    }


def record(company="Atlas Systems", position="Data Engineer", location="Shanghai",
           apply_url="https://jobs.example.test/openings/42", **kwargs):
    return {
        "company": company,
        "company_id": "co_1234567890abcdef",
        "position": position,
        "location": location,
        "apply_url": apply_url,
        "recruit_status": "OPEN",
        "source_evidence": {
            "canonical_employer_name": company,
            "apply_url": apply_url,
            "confidence": "HIGH",
        },
        **kwargs,
    }


def verified_release_data():
    events = [
        event("NEW", "ats:greenhouse:atlas", record()),
        event(
            "UPDATED", "ats:greenhouse:atlas",
            record(company="Atlas Systems " + OPT_IDENTIFIER,
                   position="Senior Data Engineer"),
            previous_record=record(position="Data Engineer"),
            changed_fields=["position", "description"],
        ),
        event(
            "CLOSED", "ats:workday:marvell",
            record(company="Beacon Labs", position="Data Analyst",
                   apply_url="https://jobs.example.test/" + UUID,
                   deadline_at="2026-08-15", deadline_status="EXPIRED"),
            previous_record=record(company="Beacon Labs", position="Data Analyst"),
            evidence={"closure": "expired_application_deadline",
                      "deadline_at": "2026-08-15", "reference_date": "2026-08-17",
                      "confidence": "HIGH"},
        ),
        event(
            "CLOSED", "ats:workday:marvell",
            record(company="Beacon Labs", position="Platform Engineer"),
            previous_record=record(company="Beacon Labs", position="Platform Engineer"),
            evidence={"closure": "explicit_source_closure"},
        ),
        event("REOPENED", "ats:lever:shieldai", record(company="Shield AI")),
        event(
            "FETCH_FAILED", "ats:workday:herbertsmithfreehills", {},
            evidence={"error_code": "URLError: EOF occurred in protocol", "health": "FAILED",
                      "status": "FETCH_FAILED"},
        ),
        event(
            "NEEDS_REVIEW", "ats:workable:rystad-energy",
            record(company=COMPANY_KEY, position="Marketing Manager"),
            evidence={"reasons": ["DUPLICATE_SOURCE_IDENTITY", UUID]},
        ),
    ]
    counts = {
        "new": 1,
        "updated": 1,
        "unchanged": 0,
        "closed": 2,
        "reopened": 1,
        "fetch_failed": 1,
        "invalid": 0,
        "needs_review": 1,
    }
    delta = {
        "format_version": 1,
        "current_scan_id": "scan_review_fixture",
        "counts": counts,
        "diagnostics": {"duplicate_identity_count": 1},
        "events": events,
    }
    snapshot = {"format_version": 1, "snapshot_id": "effective_review_fixture", "records": []}
    metrics = {
        "public_jobs": 48447,
        "projected_public_jobs": 48446,
        "public_companies": 29361,
        "projected_public_companies": 29361,
    }
    manifest = {
        "format_version": 1,
        "release_kind": "DELTA",
        "previous_release_id": "dr_previous_fixture",
        "source_scan_id": "scan_review_fixture",
        "snapshot_id": "effective_review_fixture",
        "approval_status": "PENDING_REVIEW_ONLY",
        "pipeline_mode": "MANUAL_APPROVAL",
        "created_at": "2026-08-17T10:00:00Z",
        "scan_started_at": "2026-08-17T09:55:00Z",
        "scan_finished_at": "2026-08-17T10:00:00Z",
        "scanner_version": "daily-data-pipeline-v1",
        "code_version": "test-commit",
        "quality_gate_status": "PASS",
        "quality_gate": {
            "status": "PASS",
            "metrics": metrics,
            "checks": [
                {"name": "public_job_drop", "status": "PASS", "detail": "",
                 "actual": {"before": 48447, "projected": 48446},
                 "threshold": {"absolute": 1000, "percentage": 0.15}},
                {"name": "duplicate_explosion", "status": "WARN",
                 "detail": "review duplicate candidate", "actual": [COMPANY_KEY],
                 "threshold": 0},
            ],
        },
        "visibility_projection": {
            "new_public_jobs": 1,
            "reopened_public_jobs": 1,
            "closed_public_jobs": 2,
            "updated_public_jobs_added": 0,
            "updated_public_jobs_removed": 0,
            "new_public_companies": 0,
            "closed_public_companies": 0,
        },
        "source_health": {"healthy": 2, "degraded": 0, "failed": 2},
        "source_runs": [
            {"source_id": "ats:greenhouse:atlas", "health": "HEALTHY",
             "status": "COMPLETE_SUCCESS", "records_scanned": 3, "error_code": ""},
            {"source_id": "ats:workday:marvell", "health": "HEALTHY",
             "status": "COMPLETE_SUCCESS", "records_scanned": 2, "error_code": ""},
            {"source_id": "ats:workday:herbertsmithfreehills", "health": "FAILED",
             "status": "FETCH_FAILED", "records_scanned": 0,
             "error_code": "URLError: " + UUID},
            {"source_id": "ats:workable:rystad-energy", "health": "FAILED",
             "status": "FETCH_FAILED", "records_scanned": 0,
             "error_code": "company_key=private-company"},
        ],
        "expired_by_deadline_count": 1,
        "explicitly_closed_count": 1,
        "closed_by_consecutive_miss_count": 0,
        "affected_jobs": sorted({item["job_id"] for item in events
                                   if item["action"] in {"NEW", "UPDATED", "CLOSED", "REOPENED"}}),
        "affected_companies": ["co_1234567890abcdef"],
    }
    delta_checksum = pipeline._json_file_sha256(delta)
    snapshot_checksum = pipeline._json_file_sha256(snapshot)
    manifest["quarantine_control"] = pipeline._quarantine_control_manifest(
        pipeline._baseline_quarantine_control([]), delta)
    manifest["artifacts"] = {
        "delta": {"path": "delta.json", "sha256": delta_checksum},
        "snapshot": {"path": "snapshot.json", "sha256": snapshot_checksum},
    }
    manifest["release_id"] = pipeline._base_release_id(
        manifest["release_kind"], manifest["previous_release_id"],
        manifest["source_scan_id"], delta_checksum, snapshot_checksum)
    for name, count in counts.items():
        manifest[name + "_count"] = count
    return {"manifest": manifest, "delta": delta, "snapshot": snapshot,
            "manifest_checksum": "a" * 64}


class DailyDataReviewReportTests(unittest.TestCase):
    def setUp(self):
        self.release = verified_release_data()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def test_summary_and_markdown_are_deterministic_redacted_and_grouped(self):
        first = report.build_review_summary(self.release)
        second = report.build_review_summary(copy.deepcopy(self.release))
        self.assertEqual(first, second)
        markdown = report.render_review_markdown(first)
        combined = markdown + report._json_text(first)
        for forbidden in (UUID, OPT_IDENTIFIER, COMPANY_KEY, "co_1234567890abcdef",
                          "j_1234567890abcdef", "source_job_id:example-1"):
            self.assertNotIn(forbidden, combined)
        self.assertIn("Atlas Systems", combined)
        self.assertIn("PENDING_REVIEW_ONLY", markdown)
        self.assertIn("Workday / Herbert Smith Freehills", markdown)
        self.assertNotIn("ats:workday:herbertsmithfreehills", markdown)
        self.assertEqual(len(first["samples"]["EXPIRED"]), 1)
        self.assertEqual(len(first["samples"]["CLOSED"]), 1)
        self.assertEqual(len(first["samples"]["FETCH_FAILED"]), 1)
        self.assertEqual(first["projection"]["public_jobs_net_change"], -1)
        self.assertEqual(first["source_health"]["protected_from_closure"], 2)
        self.assertTrue(all(len(samples) <= 20 for samples in first["samples"].values()))

    def test_sample_limit_is_capped_at_twenty(self):
        release = copy.deepcopy(self.release)
        for number in range(25):
            release["delta"]["events"].append(event(
                "NEW", "ats:greenhouse:atlas",
                record(position="Role " + str(number)),
                source_identity="source_job_id:many-" + str(number),
                job_id="j_many_" + str(number)))
        release["delta"]["counts"]["new"] += 25
        release["manifest"]["new_count"] += 25
        summary = report.build_review_summary(release)
        self.assertEqual(len(summary["samples"]["NEW"]), 20)
        with self.assertRaisesRegex(report.ReviewReportError, "INVALID_SAMPLE_LIMIT"):
            report.build_review_summary(release, max_samples=21)

    def test_local_quarantine_release_is_explicitly_not_applyable(self):
        release = copy.deepcopy(self.release)
        release["manifest"].update({
            "approval_status": "PENDING_REVIEW_ONLY",
            "quarantine_control": {
                "version": 1,
                "root_count": 7,
                "lineage_count": 9,
                "contract_sha256": "b" * 64,
                "apply_allowed": False,
                "local_review_only": True,
            },
        })

        summary = report.build_review_summary(release)
        markdown = report.render_review_markdown(summary)

        self.assertTrue(summary["quarantine_control"]["local_review_only"])
        self.assertFalse(summary["quarantine_control"]["apply_allowed"])
        self.assertEqual(summary["quarantine_control"]["root_count"], 7)
        self.assertIn("Cannot approve or apply", markdown)
        self.assertIn("7 blocking baseline root(s)", markdown)

    def test_v2_known_safe_historical_quarantine_is_not_an_apply_blocker(self):
        release = copy.deepcopy(self.release)
        release["manifest"]["quarantine_control"] = {
            "version": 2,
            "classification": "KNOWN_SAFE_BASELINE_QUARANTINE_ISOLATION",
            "atomic_release": True,
            "root_count": 616,
            "lineage_count": 616,
            "known_safe_baseline_root_count": 616,
            "blocking_baseline_root_count": 0,
            "known_safe_historical_review_event_count": 358,
            "nonblocking_lifecycle_guard_event_count": 0,
            "release_scoped_needs_review_count": 0,
            "release_scoped_invalid_count": 0,
            "known_safe_mutation_violation_count": 0,
            "mutation_set_excludes_known_safe_quarantine": True,
            "contract_sha256": "b" * 64,
            "apply_allowed": True,
            "local_review_only": False,
        }
        summary = report.build_review_summary(release)
        markdown = report.render_review_markdown(summary)
        self.assertTrue(summary["quarantine_control"]["apply_allowed"])
        self.assertFalse(summary["quarantine_control"]["local_review_only"])
        self.assertEqual(
            summary["quarantine_control"]["known_safe_baseline_root_count"],
            616)
        self.assertIn("known-safe historical quarantine is excluded", markdown)

    def test_write_is_reproducible_from_a_verified_release_directory(self):
        release_dir = Path(self.temp.name) / self.release["manifest"]["release_id"]
        release_dir.mkdir()
        for name, value in (("delta.json", self.release["delta"]),
                            ("snapshot.json", self.release["snapshot"])):
            pipeline._write_json(release_dir / name, value)
        pipeline._write_json(release_dir / "manifest.json", self.release["manifest"])
        manifest_checksum = hashlib.sha256((release_dir / "manifest.json").read_bytes()).hexdigest()
        (release_dir / "manifest.sha256").write_text(
            manifest_checksum + "  manifest.json\n", encoding="ascii")
        output_dir = Path(self.temp.name) / "review-output"
        first = report.write_review_report(release_dir, output_dir)
        first_bytes = {
            path: Path(path).read_bytes()
            for path in (first["json_path"], first["markdown_path"], first["checksum_path"])
        }
        second = report.write_review_report(release_dir, output_dir)
        self.assertEqual(first["checksums"], second["checksums"])
        self.assertTrue(all(Path(path).read_bytes() == content
                            for path, content in first_bytes.items()))
        checksum_lines = Path(first["checksum_path"]).read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(checksum_lines), 2)
        self.assertFalse(str(Path(first["markdown_path"])).startswith(str(release_dir)))
        with self.assertRaisesRegex(report.ReviewReportError, "REVIEW_OUTPUT_INSIDE_RELEASE_DIR"):
            report.write_review_report(release_dir, release_dir / "reports")


if __name__ == "__main__":
    unittest.main()
