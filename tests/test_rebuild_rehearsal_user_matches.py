#!/usr/bin/env python3
"""Static safety contract for isolated production-user match rebuilds."""

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "rebuild_rehearsal_user_matches.py"


class RehearsalUserMatchTests(unittest.TestCase):
    def test_never_connects_to_golden_source_or_production(self):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("55441", source)
        self.assertNotIn("15432", source)
        self.assertNotIn("jobradar_local", source)

    def test_selects_users_from_target_and_never_copies_matches(self):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("FROM users u", source)
        self.assertIn("account_status='active'", source)
        self.assertIn("EXISTS (SELECT 1 FROM user_profiles", source)
        self.assertNotIn("COPY user_job_matches", source)
        self.assertIn('"local_match_rows_copied": 0', source)

    def test_disables_external_ai_enrichment(self):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertIn('"DEEPSEEK_API_KEY": ""', source)


if __name__ == "__main__":
    unittest.main()
