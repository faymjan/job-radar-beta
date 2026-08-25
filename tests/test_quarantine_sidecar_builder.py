#!/usr/bin/env python3
"""Read-only production-export quarantine sidecar builder tests."""

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT))

from scripts.build_quarantine_sidecars import (  # noqa: E402
    _candidate_record_keys,
    build_from_paths,
    build_sidecars,
)


def export_payload(*, roots=True, identities=True):
    opportunities = [
        {"job_id": "job-1", "root_job_id": "root-1"},
        {"job_id": "job-2", "root_job_id": "root-1"},
    ]
    if roots:
        opportunities.extend([
            {"job_id": "job-3", "root_job_id": "root-2"},
        ])
    current = []
    if identities:
        current = [
            {"source_id": "source-a", "canonical_job_id": "root-1",
             "source_record_key": "source_record_key:record-1"},
        ]
        if roots:
            current.append({
                "source_id": "source-b", "canonical_job_id": "root-2",
                "source_record_key": "source_record_key:record-2",
            })
    occurrences = [
        {"source_id": "source-a", "job_id": "root-1",
         "source_job_key": "occ-1", "active": True},
    ]
    if roots:
        occurrences.append({
            "source_id": "source-b", "job_id": "root-2",
            "source_job_key": "occ-2", "active": True,
        })
    return {
        "schema_version": "0030",
        "provenance": {
            "read_only": True,
            "transaction_isolation": "REPEATABLE_READ",
        },
        "public_projection": {"opportunities": opportunities},
        "tables": {
            "job_source_occurrences": occurrences,
            "source_record_current_identities": current,
            "job_source_records": [],
        },
    }


class QuarantineSidecarBuilderTests(unittest.TestCase):
    def test_canonical_incoming_job_id_is_not_source_identity(self):
        row = {
            "canonical_job_id": "j-canonical",
            "incoming_job_id": "j-canonical",
            "source_record_key": "source_record_key:native-1",
        }
        self.assertEqual(
            _candidate_record_keys(row), {"source_record_key:native-1"})

    def test_root_only_query_job_id_does_not_claim_public_membership(self):
        residual = {"rows": [{
            "root": "root-1",
            "job_id": "root-1",
            "stable_root_job_id": "root-1",
        }]}
        result = build_sidecars(
            export_payload(roots=False), residual,
            expected_root_count=1, expected_public_job_count=2)
        self.assertEqual(result["summary"]["membership_error_root_count"], 0)
        self.assertEqual(result["summary"]["status"], "PASS")

    def test_builds_complete_sidecars_from_projection_and_lineage(self):
        residual = {"rows": [
            {"root_job_id": "root-1", "public_job_id": "job-1",
             "reason_codes": ["SOURCE_EVIDENCE_INCOMPLETE"],
             "current_employer_resolution_status": "SOURCE_EVIDENCE_INCOMPLETE"},
            {"root_job_id": "root-1", "public_job_id": "job-2",
             "reason_codes": ["SOURCE_EVIDENCE_INCOMPLETE"],
             "current_employer_resolution_status": "SOURCE_EVIDENCE_INCOMPLETE"},
            {"root_job_id": "root-2", "public_job_id": "job-3",
             "reason_codes": ["SOURCE_FETCH_FAILED"],
             "current_employer_resolution_status": "SOURCE_FETCH_FAILED"},
        ]}
        result = build_sidecars(
            export_payload(), residual,
            expected_root_count=2, expected_public_job_count=3)
        self.assertEqual(result["summary"]["status"], "PASS")
        self.assertEqual(result["summary"]["root_sidecars"], 2)
        self.assertEqual(result["summary"]["public_job_sidecars"], 3)
        self.assertEqual(
            result["root_sidecars"][0]["source_lineage"],
            [{"source_id": "source-a", "source_identity":
              "source_record_key:record-1"}],
        )
        root = result["root_sidecars"][0]
        self.assertEqual(root["source_id"], "source-a")
        self.assertEqual(root["source_job_key"], "occ-1")
        self.assertEqual(root["source_record_key"], "source_record_key:record-1")
        self.assertEqual(root["member_public_jobs"], ["job-1", "job-2"])
        self.assertEqual(root["lineage_status"], "STABLE")
        self.assertEqual(
            root["current_employer_resolution_status"],
            "SOURCE_EVIDENCE_INCOMPLETE",
        )
        public_job = result["public_job_sidecars"][0]
        self.assertIs(public_job["public_visibility"], False)
        self.assertIs(public_job["search_eligibility"], False)
        self.assertIs(public_job["recommendation_eligibility"], False)
        self.assertEqual(
            public_job["missing_streak_behavior"],
            "CLOSURE_BLOCKED_WHILE_QUARANTINED",
        )

    def test_missing_identity_remains_blocking(self):
        residual = {"rows": [
            {"root_job_id": "root-1", "public_job_id": "job-1"},
            {"root_job_id": "root-1", "public_job_id": "job-2"},
        ]}
        result = build_sidecars(
            export_payload(roots=False, identities=False), residual,
            expected_root_count=1, expected_public_job_count=2)
        self.assertEqual(result["summary"]["status"], "FAIL_CLOSED")
        # The evaluator's stable error is ROOT_QUARANTINE_LINEAGE_REQUIRED;
        # the audit exposes the contract-level category separately.
        self.assertEqual(
            result["summary"]["root_audit"]["blocking_breakdown"][
                "lineage_unresolved"],
            1,
        )

    def test_unique_anchored_legacy_occurrence_is_stable_lineage(self):
        payload = export_payload(roots=False, identities=False)
        payload["tables"]["job_source_records"] = [{
            "source_id": "source-a",
            "job_id": "root-1",
            "source_record_key": None,
            "raw_json": '{"company":"opaque"}',
        }]
        payload["tables"]["job_source_occurrences"][0][
            "source_job_key"] = "source-a:legacy-root-1"
        residual = {"rows": [
            {"root_job_id": "root-1", "public_job_id": "job-1"},
            {"root_job_id": "root-1", "public_job_id": "job-2"},
        ]}
        result = build_sidecars(
            payload, residual,
            expected_root_count=1, expected_public_job_count=2)
        self.assertEqual(result["summary"]["status"], "PASS")
        self.assertEqual(
            result["root_sidecars"][0]["source_lineage"], [{
                "source_id": "source-a",
                "source_identity": "source_job_key:source-a:legacy-root-1",
            }])

    def test_duplicate_global_identity_is_not_auto_safe(self):
        payload = export_payload()
        # Identity uniqueness is source-scoped.  Use the same source_id as
        # root-1 to construct a real collision under the production contract.
        payload["tables"]["source_record_current_identities"][1][
            "source_id"] = "source-a"
        payload["tables"]["job_source_occurrences"][1][
            "source_id"] = "source-a"
        payload["tables"]["source_record_current_identities"][1][
            "source_record_key"] = "source_record_key:record-1"
        residual = {"rows": [
            {"root_job_id": "root-1", "public_job_id": "job-1"},
            {"root_job_id": "root-1", "public_job_id": "job-2"},
            {"root_job_id": "root-2", "public_job_id": "job-3"},
        ]}
        result = build_sidecars(
            payload, residual,
            expected_root_count=2, expected_public_job_count=3)
        self.assertEqual(result["summary"]["status"], "FAIL_CLOSED")
        self.assertEqual(
            result["summary"]["global_source_identity_collision_count"], 1)

    def test_manifest_hashes_every_sidecar_output(self):
        residual = {"rows": [
            {"root_job_id": "root-1", "public_job_id": "job-1"},
            {"root_job_id": "root-1", "public_job_id": "job-2"},
        ]}
        with tempfile.TemporaryDirectory() as directory:
            temp_dir = Path(directory)
            export_path = temp_dir / "export.json"
            residual_path = temp_dir / "residual.json"
            output_dir = temp_dir / "sidecars"
            export_path.write_text(
                json.dumps(export_payload(roots=False)), encoding="utf-8")
            residual_path.write_text(json.dumps(residual), encoding="utf-8")

            report = build_from_paths(
                export_path, residual_path, output_dir,
                expected_root_count=1, expected_public_job_count=2)

            self.assertEqual(report["status"], "PASS")
            manifest = json.loads(
                (output_dir / "manifest.json").read_text(encoding="utf-8"))
            for key, filename in manifest["files"].items():
                digest = hashlib.sha256(
                    (output_dir / filename).read_bytes()).hexdigest()
                self.assertEqual(manifest["file_sha256"][key], digest)


if __name__ == "__main__":
    unittest.main()
