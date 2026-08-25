#!/usr/bin/env python3
"""Root-level known-safe quarantine contract tests."""

import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import baseline_quarantine as quarantine


def sidecar(**overrides):
    value = {
        "contract_version": 1,
        "stable_root_job_id": "root-1",
        "reason_codes": ["SOURCE_EVIDENCE_INCOMPLETE"],
        "lineage_stable": True,
        "public_visible": False,
        "search_enabled": False,
        "recommendation_enabled": False,
        "updated_allowed": False,
        "closed_allowed": False,
        "reopened_allowed": False,
        "missing_streak_closure_allowed": False,
        "fetch_failed_is_closed": False,
        "automatic_production_apply": False,
        "affects_public_company_active_counts": False,
        "cross_root_isolated": True,
        "recoverable_source_history": True,
        "destructive_actions_blocked": True,
        "source_lineage": [{
            "source_id": "source-a",
            "source_identity": "record-a",
        }],
        "observed_openings": [{
            "root_job_id": "root-1",
            "public_job_id": "opening-1",
            "public_visible": False,
            "search_enabled": False,
            "recommendation_enabled": False,
        }],
        "public_job_count": 1,
    }
    value.update(overrides)
    return value


class RootQuarantineContractTests(unittest.TestCase):
    def test_complete_sidecar_is_known_safe(self):
        result = quarantine.evaluate_root_quarantine(sidecar())
        self.assertEqual(result["status"], "KNOWN_SAFE_QUARANTINE")
        self.assertEqual(result["public_job_count"], 1)

    def test_missing_openings_or_lineage_fails_closed(self):
        missing_openings = sidecar(observed_openings=[])
        result = quarantine.evaluate_root_quarantine(missing_openings)
        self.assertEqual(result["status"], "BLOCKING_OTHER")
        self.assertIn("OBSERVED_OPENINGS", result["error"])

        missing_lineage = sidecar(source_lineage=[])
        result = quarantine.evaluate_root_quarantine(missing_lineage)
        self.assertEqual(result["status"], "BLOCKING_LINEAGE_UNRESOLVED")

    def test_fetch_failure_cannot_be_closed(self):
        result = quarantine.evaluate_root_quarantine(sidecar(
            fetch_failed_is_closed=True))
        self.assertEqual(result["status"], "BLOCKING_CLOSURE_RISK")
        self.assertIn("FETCH_FAILED_AS_CLOSED", result["error"])

    def test_destructive_or_apply_flags_block(self):
        for field in ("closed_allowed", "reopened_allowed",
                      "missing_streak_closure_allowed",
                      "automatic_production_apply"):
            result = quarantine.evaluate_root_quarantine(sidecar(**{field: True}))
            self.assertTrue(result["status"].startswith("BLOCKING_"))

    def test_audit_aggregates_safe_and_blocking_roots(self):
        report = quarantine.audit_root_quarantine_sidecars([
            sidecar(),
            sidecar(stable_root_job_id="root-2", source_lineage=[]),
        ], expected_root_count=2, expected_public_job_count=2)
        self.assertEqual(report["status"], "FAIL_CLOSED")
        self.assertEqual(report["known_safe_quarantine_roots"], 1)
        self.assertEqual(report["blocking_unresolved_roots"], 1)
        self.assertEqual(report["total_public_jobs"], 2)

    def test_missing_expected_sidecars_fail_closed(self):
        report = quarantine.audit_root_quarantine_sidecars(
            [], expected_root_count=636, expected_public_job_count=2598)
        self.assertEqual(report["status"], "FAIL_CLOSED")
        self.assertFalse(report["classification_complete"])
        self.assertEqual(report["known_safe_quarantine_roots"], 0)
        self.assertEqual(report["blocking_unresolved_roots"], 636)
        self.assertEqual(report["blocking_unresolved_public_jobs"], 2598)
        self.assertIn("ROOT_QUARANTINE_ROOT_SIDECAR_MISSING", report["failures"])
        self.assertIn("ROOT_QUARANTINE_PUBLIC_JOB_SIDECAR_MISSING", report["failures"])

    def test_builder_uses_projection_members_and_resolved_lineage(self):
        payload = {
            "public_projection": {"opportunities": [
                {"job_id": "job-1", "root_job_id": "root-1"},
                {"job_id": "job-2", "root_job_id": "root-1"},
            ]},
            "tables": {
                "job_source_occurrences": [{
                    "source_id": "source-a", "source_job_key": "occ-1",
                    "job_id": "root-1", "active": True,
                }],
            },
        }
        record = {
            "root_job_id": "root-1",
            "reason_codes": ["SOURCE_EVIDENCE_INCOMPLETE"],
            "current_employer_resolution_status": "EMPLOYER_UNRESOLVED_AFTER_V3",
            "source_lineage": [],
            "observed_openings": [
                {"public_job_id": "job-1"},
                {"public_job_id": "job-2"},
            ],
        }
        result = quarantine.build_root_quarantine_sidecars(
            payload, [record], source_resolution={"occurrences": [{
                "source_id": "source-a", "canonical_job_id": "root-1",
                "source_job_key": "occ-1", "resolved_identity": "record-1",
                "resolved_identities": ["record-1"],
                "decision": "AUTO_RESOLVED",
            }]}, expected_root_count=1, expected_public_job_count=2)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["root_count"], 1)
        self.assertEqual(result["public_job_count"], 2)
        self.assertEqual(result["audit"]["known_safe_quarantine_roots"], 1)
        self.assertEqual(result["root_member_reconciliation"], "PASS")
        self.assertEqual(
            result["public_job_membership_reconciliation"]["actual_count"], 2)
        self.assertEqual(
            result["root_sidecars"][0]["source_lineage"],
            [{"source_id": "source-a", "source_identity": "record-1"}],
        )
        root = result["root_sidecars"][0]
        self.assertEqual(root["source_id"], "source-a")
        self.assertEqual(root["source_job_key"], "occ-1")
        self.assertEqual(root["source_record_keys_or_equivalent"], ["record-1"])
        self.assertEqual(root["member_public_jobs"], ["job-1", "job-2"])
        self.assertEqual(root["lineage_status"], "STABLE")
        self.assertEqual(
            root["current_employer_resolution_status"],
            "EMPLOYER_UNRESOLVED_AFTER_V3",
        )
        public_job = result["public_job_sidecars"][0]
        self.assertEqual(public_job["stable_job_id"], "job-1")
        self.assertIs(public_job["public_visibility"], False)
        self.assertIs(public_job["search_eligibility"], False)
        self.assertIs(public_job["recommendation_eligibility"], False)
        self.assertIs(public_job["closure_eligibility"], False)
        self.assertIs(public_job["reopen_eligibility"], False)
        self.assertEqual(
            public_job["missing_streak_behavior"],
            "CLOSURE_BLOCKED_WHILE_QUARANTINED",
        )

    def test_builder_does_not_promote_incoming_job_id_to_source_identity(self):
        payload = {
            "public_projection": {"opportunities": [
                {"job_id": "job-1", "root_job_id": "root-1"},
            ]},
            "tables": {
                "job_source_occurrences": [{
                    "source_id": "source-a", "source_job_key": "occ-1",
                    "job_id": "root-1", "active": True,
                }],
                "source_record_current_identities": [{
                    "source_id": "source-a", "canonical_job_id": "root-1",
                    "incoming_job_id": "root-1",
                }],
            },
        }
        record = {
            "root_job_id": "root-1",
            "reason_codes": ["SOURCE_EVIDENCE_INCOMPLETE"],
            "observed_openings": [{"public_job_id": "job-1"}],
        }

        result = quarantine.build_root_quarantine_sidecars(
            payload, [record], expected_root_count=1,
            expected_public_job_count=1)

        self.assertEqual(result["status"], "FAIL_CLOSED")
        self.assertEqual(result["root_sidecars"][0]["source_lineage"], [])
        self.assertIn("ROOT_QUARANTINE_LINEAGE_MISSING:root-1", result["failures"])

    def test_builder_never_invents_missing_members_or_lineage(self):
        payload = {
            "public_projection": {"opportunities": [
                {"job_id": "job-1", "root_job_id": "root-1"},
            ]},
            "tables": {"job_source_occurrences": [{
                "source_id": "source-a", "source_job_key": "occ-1",
                "job_id": "root-1", "active": True,
            }]},
        }
        record = {
            "root_job_id": "root-1",
            "reason_codes": ["SOURCE_EVIDENCE_INCOMPLETE"],
            "source_lineage": [],
            "observed_openings": [{"public_job_id": "job-claimed-but-not-real"}],
        }
        result = quarantine.build_root_quarantine_sidecars(
            payload, [record], expected_root_count=1, expected_public_job_count=1)
        self.assertEqual(result["status"], "FAIL_CLOSED")
        self.assertEqual(
            result["root_sidecars"][0]["observed_openings"][0]["public_job_id"],
            "job-1",
        )
        self.assertIn("ROOT_QUARANTINE_LINEAGE_MISSING:root-1", result["failures"])
        self.assertIn(
            "ROOT_QUARANTINE_PUBLIC_JOB_MEMBERSHIP_MISMATCH:root-1",
            result["failures"],
        )

    def test_builder_marks_cross_root_member_reuse_blocking(self):
        payload = {"public_projection": {"opportunities": [
            {"job_id": "same-job", "root_job_id": "root-1"},
            {"job_id": "same-job", "root_job_id": "root-2"},
        ]}, "tables": {}}
        records = [{
            "root_job_id": root,
            "reason_codes": ["SOURCE_EVIDENCE_INCOMPLETE"],
            "source_lineage": [{"source_id": "source-" + root,
                                 "source_identity": "record-" + root}],
            "observed_openings": [{"public_job_id": "same-job"}],
        } for root in ("root-1", "root-2")]
        result = quarantine.build_root_quarantine_sidecars(
            payload, records, expected_root_count=2, expected_public_job_count=2)
        self.assertEqual(result["status"], "FAIL_CLOSED")
        self.assertIn("ROOT_QUARANTINE_PUBLIC_JOB_CROSS_ROOT:same-job",
                      result["failures"])


if __name__ == "__main__":
    unittest.main()
