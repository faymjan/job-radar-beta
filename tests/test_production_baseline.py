#!/usr/bin/env python3
"""Focused contract tests for the pure production baseline importer."""

import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import production_baseline as baseline
import daily_data_pipeline as pipeline
import baseline_quarantine as quarantine


def export_payload():
    return {
        "format_version": 1,
        "schema_version": "0027",
        "provenance": {
            "read_only": True,
            "transaction_isolation": "REPEATABLE_READ",
            "exported_at": "2026-08-17T08:00:00Z",
        },
        "public_projection": {
            "public_job_ids": ["job-1", "job-2"],
            "public_company_ids": ["emp-1", "emp-2"],
        },
        "jobs": [
            {
                "canonical_job_id": "job-1", "canonical_employer_id": "emp-1",
                "public_visible": True, "public_status": "OPEN",
            },
            {
                "canonical_job_id": "job-2", "canonical_employer_id": "emp-2",
                "public_visible": True, "public_status": "OPEN",
            },
        ],
        "governed_employers": [
            {"employer_id": "emp-1", "canonical_name": "Atlas Systems"},
            {"employer_id": "emp-2", "canonical_name": "Beacon Labs"},
        ],
        "source_bindings": [
            {
                "source_id": "ats:atlas", "canonical_employer_id": "emp-1",
                "provider": "workday", "source_name": "Atlas Systems",
                "source_name_verified": True,
            },
            {
                "source_id": "ats:beacon", "canonical_employer_id": "emp-2",
                "provider": "greenhouse", "source_name": "Beacon Labs",
                "source_name_verified": True,
            },
        ],
        "identities": [
            {
                "source_id": "ats:atlas", "source_record_key": "source_job_id:123",
                "canonical_job_id": "job-1",
                "raw": {
                    "company": "Atlas Systems", "position": "Data Engineer",
                    "location": "Shanghai", "apply_url": "https://atlas.test/jobs/123",
                    "source_job_id": "123",
                },
            },
            {
                "source_id": "ats:beacon", "source_record_key": "source_job_id:456",
                "canonical_job_id": "job-2",
                "raw_json": '{"company":"Beacon Labs","position":"Product Manager",'
                            '"location":"Beijing","apply_url":"https://beacon.test/jobs/456",'
                            '"source_job_id":"456"}',
            },
        ],
        "active_occurrences": [
            {
                "source_id": "ats:atlas", "source_job_key": "source_job_id:123",
                "canonical_job_id": "job-1", "active": True,
            },
            {
                "source_id": "ats:beacon", "source_job_key": "source_job_id:456",
                "canonical_job_id": "job-2", "active": True,
            },
        ],
    }


class ProductionBaselineImportTests(unittest.TestCase):
    def import_payload(self, payload=None):
        return baseline.import_production_baseline_export(
            payload or export_payload(), expected_public_jobs=2,
            expected_public_companies=2)

    def test_good_export_produces_scanner_input_and_governance_without_db(self):
        result = self.import_payload()
        self.assertEqual(result["metrics"], {
            "public_jobs": 2,
            "public_companies": 2,
            "public_root_jobs": 2,
            "usable_identities": 2,
            "quarantined_rows": 0,
            "missing_public_root_identities": 0,
        })
        self.assertEqual([item["source_id"] for item in result["source_results"]],
                         ["ats:atlas", "ats:beacon"])
        atlas = result["source_results"][0]
        self.assertEqual(atlas["records"][0]["source_record_key"], "source_job_id:123")
        self.assertEqual(atlas["records"][0]["canonical_employer_name"], "Atlas Systems")
        self.assertTrue(atlas["records"][0]["_governed_employer_binding"])
        self.assertEqual(result["governance_index"]["employers_by_id"]["emp-1"], {
            "employer_id": "emp-1",
            "canonical_name": "Atlas Systems",
            "employer_status": "ACTIVE",
            "mapping_status": "MAPPED",
            "verified_aliases": [],
        })
        self.assertEqual(
            result["governance_index"]["source_bindings_by_id"]["ats:atlas"], [{
                "source_id": "ats:atlas",
                "canonical_employer_id": "emp-1",
                "canonical_employer_name": "Atlas Systems",
                "provider": "workday",
                "source_name": "Atlas Systems",
                "source_name_verified": True,
            }])

    def test_approved_baseline_artifact_is_immutable_and_release_shaped(self):
        imported = self.import_payload()
        snapshot = pipeline.build_production_baseline_snapshot(
            imported, created_at="2026-08-17T08:00:00Z")
        with tempfile.TemporaryDirectory(prefix="jobradar-approved-baseline-") as root:
            path = Path(root) / "approved"
            written = baseline.write_approved_baseline_artifact(
                imported, snapshot, path, created_at="2026-08-17T08:00:00Z")
            loaded = baseline.load_approved_baseline_artifact(
                path, expected_public_jobs=2, expected_public_companies=2)
            self.assertEqual(written["manifest"]["release_id"],
                             loaded["manifest"]["release_id"])
            self.assertEqual(loaded["manifest"]["approval_status"],
                             "APPROVED_BASELINE")
            self.assertEqual(loaded["snapshot"]["public_projection"],
                             snapshot["public_projection"])
            self.assertEqual(
                loaded["manifest"]["quality_gate"]["metrics"]["public_jobs"], 2)
            (path / "snapshot.json").write_text("{}", encoding="utf-8")
            with self.assertRaises(baseline.BaselineImportError):
                baseline.load_approved_baseline_artifact(
                    path, expected_public_jobs=2, expected_public_companies=2)

    def test_approved_baseline_release_uses_artifact_governance_without_local_db(self):
        imported = self.import_payload()
        previous = {
            "manifest": {
                "release_id": "bl_fixture",
                "approval_status": "APPROVED_BASELINE",
                "scan_finished_at": "2026-08-17T08:00:00Z",
            },
            "snapshot": pipeline.build_production_baseline_snapshot(imported),
            "governance_index": imported["governance_index"],
        }
        current = pipeline.build_scan_snapshot(
            imported["source_results"], "2026-08-18T08:00:00Z")
        gate = pipeline.GateConfig(
            closure_absolute=100, public_drop_absolute=100, new_absolute=100,
            updated_absolute=100, failed_source_absolute=100)
        with tempfile.TemporaryDirectory(prefix="jobradar-baseline-release-") as root:
            with mock.patch.object(
                    pipeline.store, "conn",
                    side_effect=AssertionError("local database must not be opened")):
                release = pipeline.create_release(
                    current, root, imported["metrics"], mode="MANUAL_APPROVAL",
                    previous_release=previous, gate_config=gate)
        self.assertEqual(release["manifest"]["quality_gate_status"], "PASS")
        self.assertEqual(release["manifest"]["approval_status"], "PENDING_APPROVAL")
        self.assertEqual(release["manifest"]["new_count"], 0)
        self.assertEqual(release["manifest"]["updated_count"], 0)
        checks = {item["name"]: item["status"]
                  for item in release["manifest"]["quality_gate"]["checks"]}
        self.assertEqual(checks["source_company_fk_present"], "PASS")

    def test_approved_baseline_missing_or_invalid_governance_fails_closed(self):
        imported = self.import_payload()
        previous = {
            "manifest": {
                "release_id": "bl_fixture",
                "approval_status": "APPROVED_BASELINE",
                "scan_finished_at": "2026-08-17T08:00:00Z",
            },
            "snapshot": pipeline.build_production_baseline_snapshot(imported),
            "governance_index": imported["governance_index"],
        }
        current = pipeline.build_scan_snapshot(
            imported["source_results"], "2026-08-18T08:00:00Z")
        invalid = {
            **previous,
            "governance_index": {
                "employers_by_id": {"emp-1": {"employer_id": "different"}},
                "source_bindings_by_id": {},
            },
        }
        with tempfile.TemporaryDirectory(prefix="jobradar-baseline-release-") as root:
            with mock.patch.object(
                    pipeline.store, "conn",
                    side_effect=AssertionError("local database must not be opened")):
                missing = dict(previous)
                missing.pop("governance_index")
                with self.assertRaisesRegex(
                        pipeline.PipelineError,
                        "APPROVED_BASELINE_GOVERNANCE_REQUIRED"):
                    pipeline.create_release(
                        current, root, imported["metrics"],
                        mode="MANUAL_APPROVAL", previous_release=missing)
                with self.assertRaisesRegex(
                        pipeline.PipelineError,
                        "APPROVED_BASELINE_GOVERNANCE_INVALID"):
                    pipeline.create_release(
                        current, root, imported["metrics"],
                        mode="MANUAL_APPROVAL", previous_release=invalid)

    def test_approved_baseline_rejects_non_public_or_inactive_governed_employer(self):
        imported = self.import_payload()
        previous = {
            "manifest": {
                "release_id": "bl_fixture",
                "approval_status": "APPROVED_BASELINE",
                "scan_finished_at": "2026-08-17T08:00:00Z",
            },
            "snapshot": pipeline.build_production_baseline_snapshot(imported),
            "governance_index": imported["governance_index"],
        }
        current = pipeline.build_scan_snapshot(
            imported["source_results"], "2026-08-18T08:00:00Z")
        for field, value in (("employer_status", "INACTIVE"),
                             ("mapping_status", "UNMAPPED")):
            invalid_governance = {
                **imported["governance_index"],
                "employers_by_id": {
                    "emp-1": {
                        **imported["governance_index"]["employers_by_id"]["emp-1"],
                        field: value,
                    },
                },
            }
            with tempfile.TemporaryDirectory(prefix="jobradar-baseline-release-") as root:
                with self.assertRaisesRegex(
                        pipeline.PipelineError,
                        "APPROVED_BASELINE_GOVERNANCE_INVALID"):
                    pipeline.create_release(
                        current, root, imported["metrics"], mode="MANUAL_APPROVAL",
                        previous_release={**previous, "governance_index": invalid_governance})

        with tempfile.TemporaryDirectory(prefix="jobradar-baseline-release-") as root:
            missing_public = {
                **imported["governance_index"],
                "public_company_ids": [],
            }
            with self.assertRaisesRegex(
                    pipeline.PipelineError,
                    "APPROVED_BASELINE_GOVERNANCE_INVALID"):
                pipeline.create_release(
                    current, root, imported["metrics"], mode="MANUAL_APPROVAL",
                    previous_release={**previous, "governance_index": missing_public})

    def test_approved_baseline_requires_manual_approval_mode(self):
        imported = self.import_payload()
        previous = {
            "manifest": {
                "release_id": "bl_fixture",
                "approval_status": "APPROVED_BASELINE",
                "scan_finished_at": "2026-08-17T08:00:00Z",
            },
            "snapshot": pipeline.build_production_baseline_snapshot(imported),
            "governance_index": imported["governance_index"],
        }
        current = pipeline.build_scan_snapshot(
            imported["source_results"], "2026-08-18T08:00:00Z")
        with tempfile.TemporaryDirectory(prefix="jobradar-baseline-release-") as root:
            with self.assertRaisesRegex(
                    pipeline.PipelineError,
                    "APPROVED_BASELINE_REQUIRES_MANUAL_APPROVAL"):
                pipeline.create_release(
                    current, root, imported["metrics"], mode="AUTO",
                    previous_release=previous)

    def test_incomplete_quarantined_baseline_refuses_delta_before_any_mutation(self):
        imported = self.import_payload()
        previous = {
            "manifest": {
                "release_id": "bl_fixture",
                "approval_status": "APPROVED_BASELINE",
                "scan_finished_at": "2026-08-17T08:00:00Z",
            },
            "snapshot": pipeline.build_production_baseline_snapshot(imported),
            "governance_index": imported["governance_index"],
            "quarantine": [quarantine.make_quarantine_record(
                root_job_id="job-1", reason_codes=["SOURCE_IDENTITY_NEEDS_REVIEW"],
                current_state={
                    "public_visible": True, "public_status": "OPEN",
                    "canonical_employer_id": "emp-1", "display_name": "Atlas Systems",
                })],
        }
        current = pipeline.build_scan_snapshot(
            imported["source_results"], "2026-08-18T08:00:00Z")
        with tempfile.TemporaryDirectory(prefix="jobradar-baseline-release-") as root:
            with self.assertRaisesRegex(
                    pipeline.PipelineError,
                    "APPROVED_BASELINE_QUARANTINE_INVALID"):
                pipeline.create_release(
                    current, root, imported["metrics"], mode="MANUAL_APPROVAL",
                    previous_release=previous)

    def test_structured_opening_projection_can_share_one_source_root(self):
        payload = export_payload()
        payload["public_projection"]["public_job_ids"] = [
            "opening-1", "opening-2"]
        payload["public_projection"]["public_company_ids"] = ["emp-1"]
        payload["jobs"] = [{
            "canonical_job_id": "job-root", "canonical_employer_id": "emp-1",
            "public_visible": True, "public_status": "OPEN",
            "public_job_ids": ["opening-1", "opening-2"],
        }]
        payload["governed_employers"] = payload["governed_employers"][:1]
        payload["source_bindings"] = payload["source_bindings"][:1]
        payload["identities"] = [{
            "source_id": "ats:atlas", "source_record_key": "source_job_id:123",
            "canonical_job_id": "job-root",
            "raw": {
                "company": "Atlas Systems", "position": "Data Engineer",
                "location": "Shanghai", "apply_url": "https://atlas.test/jobs/123",
                "source_job_id": "123",
            },
        }]
        payload["active_occurrences"] = [{
            "source_id": "ats:atlas", "source_job_key": "source_job_id:123",
            "canonical_job_id": "job-root", "active": True,
        }]
        result = baseline.import_production_baseline_export(
            payload, expected_public_jobs=2, expected_public_companies=1)
        self.assertEqual(result["metrics"]["public_root_jobs"], 1)
        self.assertEqual(result["public_projection"]["public_job_roots"], [
            {"public_job_id": "opening-1", "canonical_job_id": "job-root",
             "canonical_employer_id": "emp-1"},
            {"public_job_id": "opening-2", "canonical_job_id": "job-root",
             "canonical_employer_id": "emp-1"},
        ])

    def test_shared_source_requires_an_explicit_per_employer_binding(self):
        payload = export_payload()
        payload["source_bindings"].append({
            "source_id": "historical:document", "canonical_employer_id": "emp-1",
            "provider": "document", "source_name": "Atlas Systems",
            "source_name_verified": True,
        })
        payload["source_bindings"].append({
            "source_id": "historical:document", "canonical_employer_id": "emp-2",
            "provider": "document", "source_name": "Beacon Labs",
            "source_name_verified": True,
        })
        payload["identities"] = [{
            "source_id": "historical:document", "source_record_key": "source_job_id:1",
            "canonical_job_id": "job-1",
            "raw": {"company": "Atlas Systems", "position": "Data Engineer",
                    "apply_url": "https://atlas.test/jobs/1", "source_job_id": "1"},
        }, {
            "source_id": "historical:document", "source_record_key": "source_job_id:2",
            "canonical_job_id": "job-2",
            "raw": {"company": "Beacon Labs", "position": "Product Manager",
                    "apply_url": "https://beacon.test/jobs/2", "source_job_id": "2"},
        }]
        payload["active_occurrences"] = [{
            "source_id": "historical:document", "source_job_key": "source_job_id:1",
            "canonical_job_id": "job-1", "active": True,
        }, {
            "source_id": "historical:document", "source_job_key": "source_job_id:2",
            "canonical_job_id": "job-2", "active": True,
        }]
        result = self.import_payload(payload)
        self.assertEqual(len(result["governance_index"]["source_bindings_by_id"]
                             ["historical:document"]), 2)
        source = next(item for item in result["source_results"]
                      if item["source_id"] == "historical:document")
        self.assertEqual(source["company_id"], "")
        self.assertEqual({record["canonical_employer_id"] for record in source["records"]},
                         {"emp-1", "emp-2"})

    def test_malformed_identity_is_quarantined_but_public_root_fails_closed(self):
        payload = export_payload()
        payload["identities"][0]["raw"] = []
        with self.assertRaisesRegex(
                baseline.BaselineImportError, "PUBLIC_ROOT_IDENTITY_UNRESOLVED") as raised:
            self.import_payload(payload)
        self.assertEqual(raised.exception.code, "PUBLIC_ROOT_IDENTITY_UNRESOLVED")
        self.assertEqual(raised.exception.quarantine[0]["reason_code"],
                         "IDENTITY_RAW_FIELDS_INVALID")

    def test_incomplete_public_coverage_fails_before_any_baseline_is_emitted(self):
        payload = export_payload()
        payload["jobs"] = payload["jobs"][:1]
        with self.assertRaisesRegex(
                baseline.BaselineImportError, "PUBLIC_JOB_NOT_EXPORTED") as raised:
            self.import_payload(payload)
        self.assertEqual(raised.exception.code, "PUBLIC_JOB_NOT_EXPORTED")

    def test_unsafe_governed_public_name_is_rejected(self):
        payload = export_payload()
        payload["governed_employers"][0]["canonical_name"] = "opt_5cb5e65b"
        with self.assertRaisesRegex(
                baseline.BaselineImportError, "UNSAFE_PUBLIC_COMPANY_NAME") as raised:
            self.import_payload(payload)
        self.assertEqual(raised.exception.code, "UNSAFE_PUBLIC_COMPANY_NAME")

    def test_org_co_and_compound_opt_internal_placeholders_are_never_public_names(self):
        for value in (
                "org_internal", "org:internal", "co_internal", "co-private",
                "optOpaqueOne optOpaqueTwo"):
            self.assertTrue(baseline.unsafe_public_name(value))
            self.assertTrue(pipeline.unsafe_public_name(value))
        self.assertFalse(baseline.unsafe_public_name("Optimus China"))
        self.assertFalse(pipeline.unsafe_public_name("Optimus China"))

    def test_public_company_requires_active_mapped_governance(self):
        payload = export_payload()
        payload["governed_employers"][0]["mapping_status"] = "UNMAPPED"
        with self.assertRaisesRegex(
                baseline.BaselineImportError, "PUBLIC_COMPANY_GOVERNANCE_INVALID") as raised:
            self.import_payload(payload)
        self.assertEqual(raised.exception.code, "PUBLIC_COMPANY_GOVERNANCE_INVALID")

    def test_non_public_malformed_identity_stays_explicitly_quarantined(self):
        payload = export_payload()
        payload["jobs"].append({
            "canonical_job_id": "private-job", "canonical_employer_id": "emp-1",
            "public_visible": False, "public_status": "CLOSED",
        })
        payload["identities"].append({
            "source_id": "ats:atlas", "source_record_key": "fingerprint:unsafe",
            "canonical_job_id": "private-job", "raw": {"position": "Old role"},
        })
        result = self.import_payload(payload)
        self.assertEqual(result["metrics"]["quarantined_rows"], 1)
        self.assertEqual(result["quarantine"][0]["reason_code"], "SOURCE_RECORD_KEY_INVALID")

    def test_bare_legacy_occurrence_emits_evidence_without_rewriting_identity(self):
        payload = export_payload()
        payload["active_occurrences"][0]["source_job_key"] = "123"
        result = self.import_payload(payload)
        self.assertEqual(result["source_results"][0]["records"][0]["source_record_key"],
                         "source_job_id:123")
        self.assertEqual(result["identity_rekeys"], [{
            "kind": "BARE_LEGACY_OCCURRENCE_REKEY",
            "source_id": "ats:atlas",
            "legacy_occurrence_key": "123",
            "scanner_identity": "source_job_id:123",
            "scanner_identity_prefix": "source_job_id",
        }])
        self.assertIsNone(baseline.legacy_occurrence_rekey(
            "ats:atlas", "source_job_id:123", "source_job_id:123"))
        self.assertIsNone(baseline.legacy_occurrence_rekey(
            "ats:atlas", "124", "source_job_id:123"))

    def test_unused_active_occurrence_is_explicitly_quarantined(self):
        payload = export_payload()
        payload["active_occurrences"].append({
            "source_id": "ats:atlas", "source_job_key": "source_job_id:retired",
            "canonical_job_id": "job-1", "active": True,
        })
        result = self.import_payload(payload)
        self.assertEqual(result["quarantine"][-1]["reason_code"],
                         "UNRESOLVED_ACTIVE_OCCURRENCE")

    def test_conflicting_identity_claim_is_not_hidden_by_malformed_row(self):
        payload = export_payload()
        payload["identities"][0]["raw"] = []
        payload["identities"].append({
            "source_id": "ats:atlas", "source_record_key": "source_job_id:123",
            "canonical_job_id": "job-2", "raw": {"position": "Conflicting role"},
        })
        with self.assertRaisesRegex(
                baseline.BaselineImportError, "CONFLICTING_SOURCE_IDENTITY") as raised:
            self.import_payload(payload)
        self.assertEqual(raised.exception.code, "CONFLICTING_SOURCE_IDENTITY")


if __name__ == "__main__":
    unittest.main()
