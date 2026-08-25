#!/usr/bin/env python3
"""Local-only delta and release controls for a quarantined baseline."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import baseline_quarantine
import daily_data_pipeline as pipeline


def raw_job(identity="q-1", *, title="Engineer", status="OPEN", url=None,
            company="Atlas Systems", location="Shanghai"):
    return {
        "source_record_key": identity,
        "company": company,
        "canonical_employer_id": "emp-1",
        "canonical_employer_name": company,
        "_governed_employer_binding": True,
        "_governed_source_name_verified": True,
        "position": title,
        "location": location,
        "requirements": "Python",
        "apply_url": url or "https://jobs.example.test/" + identity,
        "record_status": status,
    }


def source(records, *, source_id="ats:atlas", health="HEALTHY",
           status="COMPLETE_SUCCESS", error_code=""):
    return {
        "source_id": source_id,
        "records": records,
        "health": health,
        "status": status,
        "error_code": error_code,
    }


def quarantine_record(identity="q-1", root="root-q"):
    return baseline_quarantine.make_quarantine_record(
        root_job_id=root,
        reason_codes=["PUBLIC_PROJECTION_EMPLOYER_UNRESOLVED"],
        source_id="ats:atlas",
        source_identity="source_record_key:" + identity,
        source_lineage=[{
            "source_id": "ats:atlas",
            "source_identity": "source_record_key:" + identity,
        }],
        current_state={
            "public_visible": True,
            "public_status": "OPEN",
            "canonical_employer_id": "emp-1",
            "display_name": "Atlas Systems",
        },
        observed_openings=[{
            "public_job_id": "opening-q",
            "public_visible": True,
            "public_status": "OPEN",
            "canonical_employer_id": "emp-1",
            "display_name": "Atlas Systems",
        }],
    )


def known_safe_quarantine_record(identity="q-1", root="root-q"):
    return baseline_quarantine.make_quarantine_record(
        root_job_id=root,
        reason_codes=["EMPLOYER_UNRESOLVED_AFTER_V3"],
        source_id="ats:atlas",
        source_identity="source_record_key:" + identity,
        source_lineage=[{
            "source_id": "ats:atlas",
            "source_identity": "source_record_key:" + identity,
        }],
        evidence_references=["sidecar_manifest_sha256:" + "a" * 64],
        current_state={
            "public_visible": False,
            "public_status": "QUARANTINED",
            "canonical_employer_id": "",
            "display_name": "unresolved employer",
        },
        observed_openings=[{
            "public_job_id": "opening-q",
            "public_visible": False,
            "public_status": "QUARANTINED",
            "canonical_employer_id": "",
            "display_name": "unresolved employer",
        }],
    )


def baseline_snapshot(*, q_record=None, normal_missing_successes=0):
    baseline_scan = pipeline.build_scan_snapshot(
        [source([raw_job("normal-1", title="Normal")])],
        created_at="2026-08-17T00:00:00Z",
        public_projection=[
            {"public_job_id": "opening-q", "canonical_job_id": "root-q",
             "canonical_employer_id": "emp-1"},
            {"public_job_id": "opening-normal", "canonical_job_id": "root-normal",
             "canonical_employer_id": "emp-1"},
        ],
        baseline_quarantine=[q_record] if q_record else None,
    )
    _, normal = pipeline.build_delta(
        {}, baseline_scan, quarantine_records=[q_record] if q_record else None)
    if normal_missing_successes:
        normal["records"][0]["missing_successes"] = normal_missing_successes
        normal["records"][0]["lifecycle"] = "OPEN"
    return normal


def approved_previous(snapshot):
    return {
        "manifest": {
            "release_id": "bl_fixture",
            "approval_status": "APPROVED_BASELINE",
            "scan_finished_at": "2026-08-17T00:00:00Z",
        },
        "snapshot": snapshot,
        "governance_index": {
            "public_company_ids": ["emp-1"],
            "employers_by_id": {
                "emp-1": {
                    "employer_id": "emp-1",
                    "canonical_name": "Atlas Systems",
                    "employer_status": "ACTIVE",
                    "mapping_status": "MAPPED",
                    "verified_aliases": [],
                },
            },
            "source_bindings_by_id": {
                "ats:atlas": [{
                    "source_id": "ats:atlas",
                    "canonical_employer_id": "emp-1",
                }],
            },
        },
    }


class QuarantinedDeltaTests(unittest.TestCase):
    def test_exact_lineage_is_review_only_even_with_close_evidence(self):
        q = quarantine_record()
        previous = baseline_snapshot(q_record=q, normal_missing_successes=1)
        current = pipeline.build_scan_snapshot(
            [source([raw_job("q-1", status="CLOSED")])],
            created_at="2026-08-18T00:00:00Z",
            public_projection=previous["public_projection"],
        )

        delta, effective = pipeline.build_delta(
            previous, current, missing_threshold=2)

        q_events = [event for event in delta["events"]
                    if event["source_identity"] == "source_record_key:q-1"]
        self.assertEqual([event["action"] for event in q_events], ["NEEDS_REVIEW"])
        self.assertEqual(delta["counts"]["closed"], 1)  # normal root only
        self.assertEqual(
            q_events[0]["evidence"]["reasons"], ["BASELINE_QUARANTINED"])
        self.assertFalse(q_events[0]["evidence"]["destructive_action_eligible"])
        self.assertEqual(
            q_events[0]["evidence"]["review_scope"],
            "KNOWN_SAFE_BASELINE_QUARANTINE")
        self.assertFalse(q_events[0]["evidence"]["release_apply_blocker"])
        self.assertNotIn("root-q", {row.get("job_id") for row in effective["records"]})
        self.assertEqual(effective["baseline_quarantine"], [q])
        visibility = delta["aggregates"]["visibility"]
        self.assertEqual(visibility["previous_visible_jobs"], 2)
        self.assertEqual(visibility["effective_visible_jobs"], 1)

    def test_known_safe_historical_quarantine_does_not_block_apply_contract(self):
        q = known_safe_quarantine_record()
        previous = approved_previous(baseline_snapshot(q_record=q))
        current = pipeline.build_scan_snapshot(
            [source([raw_job("q-1")])], created_at="2026-08-18T00:00:00Z",
            public_projection=previous["snapshot"]["public_projection"])
        gate = pipeline.GateConfig(
            closure_absolute=100, public_drop_absolute=100,
            new_absolute=100, updated_absolute=100, failed_source_absolute=100)
        with tempfile.TemporaryDirectory(prefix="jobradar-safe-quarantine-") as root:
            release = pipeline.create_release(
                current, root, {"public_jobs": 2, "public_companies": 1},
                mode="MANUAL_APPROVAL", previous_release=previous,
                gate_config=gate)
            control = release["quarantine_control"]
            self.assertEqual(release["manifest"]["approval_status"],
                             "PENDING_APPROVAL")
            self.assertTrue(control["apply_allowed"])
            self.assertEqual(control["known_safe_baseline_root_count"], 1)
            self.assertEqual(control["blocking_baseline_root_count"], 0)
            self.assertEqual(control["release_scoped_needs_review_count"], 0)
            self.assertEqual(
                control["known_safe_historical_review_event_count"], 1)
            self.assertTrue(
                control["mutation_set_excludes_known_safe_quarantine"])
            with mock.patch.object(
                    pipeline, "load_latest_approved", return_value=previous):
                approved = pipeline.approve_release(
                    release["release_dir"], root,
                    approved_at="2026-08-18T01:00:00Z")
            self.assertEqual(approved["manifest"]["approval_status"], "APPROVED")

    def test_release_scoped_needs_review_still_blocks_atomic_apply(self):
        q = known_safe_quarantine_record()
        previous = approved_previous(baseline_snapshot(q_record=q))
        unresolved = raw_job("new-review", company="opt123")
        unresolved["canonical_employer_name"] = "opt123"
        current = pipeline.build_scan_snapshot(
            [source([raw_job("q-1"), unresolved])],
            created_at="2026-08-18T00:00:00Z",
            public_projection=previous["snapshot"]["public_projection"])
        gate = pipeline.GateConfig(
            closure_absolute=100, public_drop_absolute=100,
            new_absolute=100, updated_absolute=100, failed_source_absolute=100)
        with tempfile.TemporaryDirectory(prefix="jobradar-scoped-review-") as root:
            release = pipeline.create_release(
                current, root, {"public_jobs": 2, "public_companies": 1},
                mode="MANUAL_APPROVAL", previous_release=previous,
                gate_config=gate)
            self.assertEqual(release["manifest"]["approval_status"],
                             "PENDING_REVIEW_ONLY")
            self.assertFalse(release["quarantine_control"]["apply_allowed"])
            self.assertEqual(
                release["quarantine_control"]["release_scoped_needs_review_count"],
                1)
            with mock.patch.object(
                    pipeline.store, "conn",
                    side_effect=AssertionError("blocked release must not connect")):
                with self.assertRaisesRegex(
                        pipeline.PipelineError,
                        "QUARANTINE_RELEASE_APPROVAL_FORBIDDEN"):
                    pipeline.approve_release(release["release_dir"], root)
                with self.assertRaisesRegex(
                        pipeline.PipelineError,
                        "QUARANTINE_RELEASE_APPLY_FORBIDDEN"):
                    pipeline.apply_release(release["release_dir"], dry_run=True)

    def test_review_successor_preserves_immutable_predecessor_and_scan(self):
        q = known_safe_quarantine_record()
        previous = approved_previous(baseline_snapshot(q_record=q))
        current = pipeline.build_scan_snapshot(
            [source([raw_job("q-1")])], created_at="2026-08-18T00:00:00Z",
            public_projection=previous["snapshot"]["public_projection"])
        gate = pipeline.GateConfig(
            closure_absolute=100, public_drop_absolute=100,
            new_absolute=100, updated_absolute=100, failed_source_absolute=100)
        with tempfile.TemporaryDirectory(prefix="jobradar-review-successor-") as root:
            first = pipeline.create_release(
                current, root, {"public_jobs": 2, "public_companies": 1},
                mode="MANUAL_APPROVAL", previous_release=previous,
                gate_config=gate)
            first_manifest = Path(first["release_dir"], "manifest.json").read_bytes()
            successor = pipeline.create_release(
                current, root, {"public_jobs": 2, "public_companies": 1},
                mode="MANUAL_APPROVAL", previous_release=previous,
                gate_config=gate,
                review_predecessor_release_id=first["manifest"]["release_id"])
            self.assertNotEqual(
                successor["manifest"]["release_id"],
                first["manifest"]["release_id"])
            self.assertEqual(
                successor["manifest"]["review_predecessor_release_id"],
                first["manifest"]["release_id"])
            self.assertEqual(
                successor["manifest"]["source_scan_id"],
                first["manifest"]["source_scan_id"])
            self.assertEqual(
                Path(first["release_dir"], "manifest.json").read_bytes(),
                first_manifest)
            checked = pipeline.verify_release(
                successor["release_dir"], require_approved=False)
            self.assertEqual(
                checked["manifest"]["release_id"],
                successor["manifest"]["release_id"])

    def test_healthy_omission_never_closes_quarantined_lineage(self):
        q = quarantine_record()
        previous = baseline_snapshot(q_record=q)
        current = pipeline.build_scan_snapshot(
            [source([])], created_at="2026-08-18T00:00:00Z",
            public_projection=previous["public_projection"])

        delta, effective = pipeline.build_delta(previous, current, missing_threshold=2)

        q_events = [event for event in delta["events"]
                    if event["source_identity"] == "source_record_key:q-1"]
        self.assertEqual([event["action"] for event in q_events], ["NEEDS_REVIEW"])
        self.assertEqual(
            q_events[0]["evidence"]["reasons"],
            ["BASELINE_QUARANTINED_MISSING_FROM_HEALTHY_SOURCE"])
        self.assertEqual(delta["counts"]["closed"], 0)
        self.assertEqual(effective["baseline_quarantine"], [q])

    def test_source_failure_does_not_advance_quarantine_or_close(self):
        q = quarantine_record()
        previous = baseline_snapshot(q_record=q, normal_missing_successes=1)
        current = pipeline.build_scan_snapshot(
            [source([], health="FAILED", status="FETCH_FAILED", error_code="TIMEOUT")],
            created_at="2026-08-18T00:00:00Z",
            public_projection=previous["public_projection"])

        delta, _ = pipeline.build_delta(previous, current, missing_threshold=2)

        self.assertEqual(delta["counts"]["fetch_failed"], 1)
        self.assertEqual(delta["counts"]["closed"], 0)
        self.assertFalse(any(
            event["source_identity"] == "source_record_key:q-1"
            for event in delta["events"]))

    def test_title_and_company_similarity_cannot_claim_quarantine(self):
        q = quarantine_record()
        previous = baseline_snapshot(q_record=q)
        fake = raw_job("different", title="same title", company="Atlas Systems")
        current = pipeline.build_scan_snapshot(
            [source([fake])],
            created_at="2026-08-18T00:00:00Z",
            public_projection=previous["public_projection"])

        delta, _ = pipeline.build_delta(previous, current)

        event = next(event for event in delta["events"]
                     if event["source_identity"] == "source_record_key:different")
        self.assertEqual(event["action"], "NEW")
        self.assertNotIn("BASELINE_QUARANTINED", str(event))

    def test_missing_lineage_fails_closed_before_delta(self):
        q = quarantine_record()
        q["source_lineage"] = []
        previous = baseline_snapshot(q_record=None)
        previous["baseline_quarantine"] = [q]
        current = pipeline.build_scan_snapshot(
            [source([])], created_at="2026-08-18T00:00:00Z",
            public_projection=previous["public_projection"])
        with self.assertRaisesRegex(
                pipeline.PipelineError, "QUARANTINE_DELTA_LINEAGE_REQUIRED"):
            pipeline.build_delta(previous, current)

    def test_release_is_review_only_and_rejects_approval_and_apply_before_db(self):
        q = quarantine_record()
        previous = approved_previous(baseline_snapshot(q_record=q))
        current = pipeline.build_scan_snapshot(
            [source([raw_job("q-1")])], created_at="2026-08-18T00:00:00Z",
            public_projection=previous["snapshot"]["public_projection"])
        gate = pipeline.GateConfig(
            closure_absolute=100, public_drop_absolute=100,
            new_absolute=100, updated_absolute=100, failed_source_absolute=100)
        with tempfile.TemporaryDirectory(prefix="jobradar-quarantine-release-") as root:
            release = pipeline.create_release(
                current, root, {"public_jobs": 2, "public_companies": 1},
                mode="MANUAL_APPROVAL", previous_release=previous,
                gate_config=gate)
            self.assertEqual(release["manifest"]["approval_status"],
                             "PENDING_REVIEW_ONLY")
            self.assertFalse(release["quarantine_control"]["apply_allowed"])
            self.assertEqual(
                release["snapshot"]["baseline_quarantine"][0]["root_job_id"],
                "root-q")
            with mock.patch.object(
                    pipeline.store, "conn",
                    side_effect=AssertionError("quarantine path must not connect")):
                with self.assertRaisesRegex(
                        pipeline.PipelineError,
                        "QUARANTINE_RELEASE_APPROVAL_FORBIDDEN"):
                    pipeline.approve_release(release["release_dir"], root)
                with self.assertRaisesRegex(
                        pipeline.PipelineError,
                        "QUARANTINE_RELEASE_APPLY_FORBIDDEN"):
                    pipeline.apply_release(release["release_dir"], dry_run=True)
                with self.assertRaisesRegex(
                        pipeline.PipelineError,
                        "QUARANTINE_RELEASE_APPLY_FORBIDDEN"):
                    pipeline.apply_release(release["release_dir"], dry_run=False)

    def test_tampered_manifest_control_and_mismatched_context_fail_closed(self):
        q = quarantine_record()
        previous = approved_previous(baseline_snapshot(q_record=q))
        current = pipeline.build_scan_snapshot(
            [source([raw_job("q-1")])], created_at="2026-08-18T00:00:00Z",
            public_projection=previous["snapshot"]["public_projection"])
        gate = pipeline.GateConfig(
            closure_absolute=100, public_drop_absolute=100,
            new_absolute=100, updated_absolute=100, failed_source_absolute=100)
        with tempfile.TemporaryDirectory(prefix="jobradar-quarantine-release-") as root:
            release = pipeline.create_release(
                current, root, {"public_jobs": 2, "public_companies": 1},
                mode="MANUAL_APPROVAL", previous_release=previous,
                gate_config=gate)
            manifest_path = Path(release["release_dir"]) / "manifest.json"
            manifest = pipeline._read_json(manifest_path)
            manifest["quarantine_control"]["root_count"] = 999
            pipeline._write_json(manifest_path, manifest)
            (Path(release["release_dir"]) / "manifest.sha256").write_text(
                pipeline._file_sha256(manifest_path) + "  manifest.json\n",
                encoding="ascii")
            with self.assertRaisesRegex(
                    pipeline.PipelineError, "RELEASE_QUARANTINE_CONTROL_MISMATCH"):
                pipeline.verify_release(release["release_dir"], require_approved=False)

        mismatched = approved_previous(baseline_snapshot(q_record=q))
        mismatched["quarantine"] = [quarantine_record(identity="other")]
        with tempfile.TemporaryDirectory(prefix="jobradar-quarantine-context-") as root:
            with self.assertRaisesRegex(
                    pipeline.PipelineError, "APPROVED_BASELINE_QUARANTINE_INVALID"):
                pipeline.create_release(
                    current, root, {"public_jobs": 2, "public_companies": 1},
                    mode="MANUAL_APPROVAL", previous_release=mismatched,
                    gate_config=gate)


if __name__ == "__main__":
    unittest.main()
