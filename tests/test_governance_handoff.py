#!/usr/bin/env python3
"""Read-only contracts for GPT handoff export/import validation."""

import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))

import governance_handoff as handoff


class GovernanceHandoffTests(unittest.TestCase):
    def test_stable_job_key_is_order_independent(self):
        self.assertEqual(
            handoff.stable_job_backfill_key("j-1", opening_id="o-1", parent_job_id="j-0"),
            handoff.stable_job_backfill_key("j-1", opening_id="o-1", parent_job_id="j-0"),
        )
        self.assertNotEqual(
            handoff.stable_job_backfill_key("j-1"),
            handoff.stable_job_backfill_key("j-2"),
        )

    def test_location_normalization_excludes_simple_city_and_keeps_ambiguous(self):
        self.assertEqual(handoff._location_resolution("上海"), ("CONFIRMED", "上海市", "上海"))
        self.assertEqual(handoff._location_resolution("北京市"), ("CONFIRMED", "北京市", "北京"))
        self.assertEqual(handoff._location_resolution("全国多地")[0], "UNRESOLVED")
        self.assertEqual(handoff._location_resolution("base 上海/苏州")[0], "UNRESOLVED")

    def test_result_validation_rejects_duplicate_enum_and_secret(self):
        rows = [
            {
                "canonical_employer_id": "co-1",
                "company_name": "A",
                "industry_decision": "not-allowed",
                "evidence": "url",
                "evidence_urls": "https://example.test",
            },
            {
                "canonical_employer_id": "co-1",
                "company_name": "A",
                "industry_decision": "教育",
                "evidence": "url",
                "evidence_urls": "https://example.test",
                "api_token": "must-not-appear",
            },
        ]
        result = handoff.validate_result_rows("industry", rows)
        self.assertFalse(result["ok"])
        self.assertTrue(any("invalid_industry_enum" in item for item in result["errors"]))
        self.assertTrue(any("sensitive_field" in item for item in result["errors"]))
        self.assertTrue(result["duplicates"])

    def test_source_urls_strip_session_and_token_query_parameters(self):
        safe = handoff._safe_url(
            "https://example.test/jobs?sessionid=abc&sourceToken=def&lang=zh")
        self.assertEqual(safe, "https://example.test/jobs?lang=zh")

    def test_dry_run_does_not_write(self):
        rows = [{
            "canonical_employer_id": "co-1", "company_name": "A",
            "industry_decision": "教育", "evidence": "official page",
            "evidence_urls": "https://example.test", "evidence_hash": "new",
        }]
        result = handoff.dry_run_import("industry", rows)
        self.assertEqual(result["writes"], 0)
        self.assertEqual(result["mode"], "dry-run")
        self.assertEqual(result["plan"][0]["decision"], "WOULD_APPLY")

    def test_postgres_v0030_contract_is_additive_and_registered(self):
        migration = Path(ROOT) / "app" / "db" / "migrations" / "postgres" / "v0030_persistent_governance_facts.py"
        text = migration.read_text(encoding="utf-8")
        self.assertIn("CREATE TABLE IF NOT EXISTS governance_facts", text)
        self.assertNotIn("DROP TABLE", text.upper())
        self.assertNotIn("ALTER TABLE", text.upper())
        registry = (Path(ROOT) / "app" / "db" / "migrations" / "postgres" / "__init__.py").read_text(encoding="utf-8")
        self.assertIn('"v0030_persistent_governance_facts"', registry)

    def test_collection_uses_legacy_snapshot_without_mutating_it(self):
        with tempfile.NamedTemporaryFile(suffix=".sqlite3") as handle:
            connection = sqlite3.connect(handle.name)
            connection.row_factory = sqlite3.Row
            connection.executescript("""
              CREATE TABLE employer_entities(
                employer_id TEXT PRIMARY KEY, canonical_name TEXT, official_domain TEXT,
                entity_type TEXT, ownership_type TEXT, parent_employer_id TEXT,
                industry TEXT, public_quality_evidence TEXT
              );
              CREATE TABLE jobs(
                job_id TEXT PRIMARY KEY, company TEXT, position TEXT, location TEXT,
                requirements TEXT, apply_url TEXT, notice_url TEXT
              );
              INSERT INTO employer_entities VALUES
                ('co-1','甲公司','https://a.test','OTHER','','','', '{}');
              INSERT INTO jobs VALUES
                ('j-1','甲公司','工程师','上海','要求','https://a.test/j','');
            """)
            connection.commit()
            before = connection.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0]
            payload = handoff.collect_handoff(connection)
            after = connection.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0]
            connection.close()
        self.assertEqual(before, after)
        self.assertEqual(len(payload["industry"]), 1)
        self.assertEqual(len(payload["job_location"]), 0)


if __name__ == "__main__":
    unittest.main()
