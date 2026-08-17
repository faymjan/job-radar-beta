#!/usr/bin/env python3
"""Focused contracts for fail-closed baseline quarantine."""

import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import baseline_quarantine as quarantine


def record(*, root="root-1", reason="SOURCE_IDENTITY_MISSING", source="source-1"):
    return quarantine.make_quarantine_record(
        root_job_id=root,
        reason_codes=[reason],
        source_id=source,
        current_state={
            "public_visible": True,
            "public_status": "OPEN",
            "canonical_employer_id": "emp-1",
            "display_name": "Atlas Systems",
        },
        evidence_references=["occurrence:source-1"],
    )


class BaselineQuarantineTests(unittest.TestCase):
    def test_quarantine_blocks_every_destructive_transition(self):
        value = record()
        checked = quarantine.validate_quarantine_record(value)
        self.assertEqual(checked["status"], "BASELINE_QUARANTINED")
        self.assertFalse(checked["destructive_action_eligible"])
        for action in quarantine.DESTRUCTIVE_ACTIONS:
            self.assertFalse(quarantine.destructive_action_allowed(checked, action))
        self.assertTrue(quarantine.destructive_action_allowed(
            checked, "CAPTURE_SOURCE_EVIDENCE"))

    def test_missing_preservation_or_forbidden_action_fails_closed(self):
        value = record()
        value["forbidden_actions"] = ["CLOSED"]
        with self.assertRaisesRegex(
                quarantine.QuarantineContractError,
                "QUARANTINE_FORBIDDEN_ACTIONS_INCOMPLETE"):
            quarantine.validate_quarantine_record(value)
        with self.assertRaisesRegex(
                quarantine.QuarantineContractError,
                "QUARANTINE_PRESERVATION_REQUIRED"):
            quarantine.make_quarantine_record(
                root_job_id="root-2", reason_codes=["X"],
                current_state={"public_visible": True})

    def test_same_root_keeps_one_current_state_and_combines_reasons(self):
        one = record(reason="SOURCE_IDENTITY_MISSING")
        two = record(reason="INVALID_INTERNAL_PUBLIC_NAME")
        index = quarantine.quarantine_index([one, two])
        self.assertEqual(list(index), ["root-1"])
        self.assertEqual(index["root-1"]["reason_codes"], [
            "INVALID_INTERNAL_PUBLIC_NAME", "SOURCE_IDENTITY_MISSING"])
        changed = record()
        changed["current_state"]["display_name"] = "Other"
        with self.assertRaisesRegex(
                quarantine.QuarantineContractError, "QUARANTINE_ROOT_STATE_CONFLICT"):
            quarantine.quarantine_index([one, changed])

    def test_audit_fails_closed_when_a_record_is_tampered(self):
        value = record()
        value["destructive_action_eligible"] = True
        audit = quarantine.audit_quarantine_contract([value])
        self.assertEqual(audit["status"], "FAIL_CLOSED")
        self.assertIn("QUARANTINE_DESTRUCTIVE_ACTION_ENABLED", audit["failures"][0])

    def test_malformed_contract_fields_and_unknown_actions_fail_closed(self):
        value = record()
        value["contract_version"] = "not-a-version"
        audit = quarantine.audit_quarantine_contract([value])
        self.assertEqual(audit["status"], "FAIL_CLOSED")
        self.assertIn("QUARANTINE_CONTRACT_VERSION_INVALID", audit["failures"][0])

        value = record()
        value["destructive_action_eligible"] = "false"
        audit = quarantine.audit_quarantine_contract([value])
        self.assertEqual(audit["status"], "FAIL_CLOSED")
        self.assertIn("QUARANTINE_DESTRUCTIVE_ACTION_FLAG_INVALID", audit["failures"][0])

        value = record()
        self.assertFalse(quarantine.destructive_action_allowed(value, "UNKNOWN_ACTION"))

    def test_all_openings_and_source_lineage_are_retained(self):
        value = quarantine.make_quarantine_record(
            root_job_id="root-1", reason_codes=["X"],
            current_state={
                "public_visible": True, "public_status": "OPEN",
                "canonical_employer_id": "emp-1", "display_name": "Atlas Systems",
            },
            observed_openings=[
                {
                    "public_job_id": "opening-2", "public_visible": True,
                    "public_status": "OPEN", "canonical_employer_id": "emp-1",
                    "display_name": "Atlas Systems",
                },
                {
                    "public_job_id": "opening-1", "public_visible": True,
                    "public_status": "OPEN", "canonical_employer_id": "emp-1",
                    "display_name": "Atlas Systems",
                },
            ],
            source_lineage=[
                {"source_id": "source-b", "source_identity": "key-b"},
                {"source_id": "source-a", "source_identity": "key-a"},
            ],
        )
        checked = quarantine.validate_quarantine_record(value)
        self.assertEqual([row["public_job_id"] for row in checked["observed_openings"]],
                         ["opening-1", "opening-2"])
        self.assertEqual(checked["source_lineage"], [
            {"source_id": "source-a", "source_identity": "key-a"},
            {"source_id": "source-b", "source_identity": "key-b"},
        ])

    def test_partial_source_lineage_is_rejected_by_the_contract(self):
        value = record()
        value["source_lineage"] = [{"source_id": "source-1", "source_identity": ""}]
        with self.assertRaisesRegex(
                quarantine.QuarantineContractError, "QUARANTINE_SOURCE_LINEAGE_EMPTY"):
            quarantine.validate_quarantine_record(value)


if __name__ == "__main__":
    unittest.main()
