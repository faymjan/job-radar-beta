#!/usr/bin/env python3
"""Static safety contract for the isolated R6/R8 audit."""

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "audit_pg16_catalog_rehearsal.py"


class RehearsalAuditTests(unittest.TestCase):
    def test_is_read_only_and_uses_target_guard(self):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("sync.guard_target_url", source)
        self.assertIn("sync.read_only_url", source)
        for mutation in ("INSERT INTO", "UPDATE ", "DELETE FROM", "TRUNCATE"):
            self.assertNotIn(mutation, source)

    def test_contains_all_fixed_business_gates(self):
        source = SCRIPT.read_text(encoding="utf-8")
        for value in ("48447", "29361", "29580", "OPPO", "江西铜业", "南方财经"):
            self.assertIn(value, source)

    def test_possible_match_gate_uses_public_display_fingerprints(self):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("_display_fingerprint", source)
        self.assertIn("_possible_match_group_count", source)
        self.assertNotIn(
            "SELECT COUNT(*) FROM fusion_source_job_record", source)

    def test_china_mobile_gate_compares_public_organization_references(self):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("expected_organization_references", source)
        self.assertIn(
            'public_references.public_reference("organization", organization_id)',
            source,
        )


if __name__ == "__main__":
    unittest.main()
