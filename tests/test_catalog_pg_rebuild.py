#!/usr/bin/env python3
"""Safety and completeness tests for bounded R7 derived-table rebuilds."""

import importlib.util
import datetime as dt
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "catalog_pg_rebuild.py"
SPEC = importlib.util.spec_from_file_location("catalog_pg_rebuild", SCRIPT)
module = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(module)


class CatalogRebuildTests(unittest.TestCase):
    def setUp(self):
        self.manifest = module.sync.load_manifest(module.sync.DEFAULT_MANIFEST)

    def test_every_rebuild_table_has_exactly_one_bounded_owner(self):
        implemented = module.INTERNAL_TABLES | {module.EXTERNAL_USER_TABLE}
        expected = set(self.manifest["categories"]["REBUILD_AFTER_IMPORT"])
        self.assertEqual(implemented, expected)
        self.assertEqual(len(expected), 17)

    def test_runtime_and_source_history_tables_are_target_preserved(self):
        self.assertEqual(module.TARGET_PRESERVE, {
            "audience_snapshot_counts", "company_source_diff_reports",
            "company_source_sync_runs", "daily_runs", "data_enrichment_queue",
            "employer_audience_diff_reports", "source_job_absence_streaks",
            "source_status", "sync_job_match_audit",
        })

    def test_rebuilder_has_no_golden_source_or_production_endpoint(self):
        source = SCRIPT.read_text(encoding="utf-8").casefold()
        self.assertNotIn("55441", source)
        self.assertNotIn("15432", source)
        self.assertNotIn("jobradar_local", source)
        self.assertNotIn("session_replication_role", source)
        self.assertNotIn("disable trigger", source)

    def test_no_op_plan_does_not_touch_database(self):
        plan = {"plan_sha256": "same", "planned_writes": 0}
        result = module.apply_rebuild_plan(
            None, self.manifest, plan, {}, "same")
        self.assertEqual(result["status"], "NO_OP")
        self.assertEqual(result["actual_writes"], 0)

    def test_apply_requires_exact_plan_sha(self):
        with self.assertRaisesRegex(
                module.sync.CatalogSyncRefused, "plan SHA"):
            module.apply_rebuild_plan(
                None, self.manifest,
                {"plan_sha256": "expected", "planned_writes": 1},
                {}, "wrong")

    def test_failure_injection_cannot_name_unowned_table(self):
        with self.assertRaisesRegex(
                module.sync.CatalogSyncRefused, "outside internal rebuild"):
            module.apply_rebuild_plan(
                None, self.manifest,
                {"plan_sha256": "same", "planned_writes": 1},
                {}, "same", "jobs")

    def test_builder_values_use_postgres_round_trip_types(self):
        self.assertEqual(module._date("2026-08-08"), dt.date(2026, 8, 8))
        self.assertIsNone(module._date(None))
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertIn('int(result["current_student_eligible"])', source)
        self.assertIn('float(result["eligibility_confidence"])', source)
        self.assertIn('int(match_type == "POSSIBLE_MATCH")', source)
        self.assertIn('.quantize(Decimal("0.0001"))', source)

    def test_eligibility_raw_text_comes_from_owned_table(self):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertIn(
            "LEFT JOIN job_graduate_eligibility g ON g.job_id=j.job_id", source)
        self.assertIn("COALESCE(g.raw_requirement_text,j.requirements,'')", source)
        self.assertNotIn(
            "SELECT job_id,position,requirements,batch,jiebie_years,\n"
            "               raw_requirement_text", source)

    def test_eligibility_fingerprint_excludes_derived_output_fields(self):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("stable_payload = {**payload", source)
        self.assertIn("result = classifier.classify(stable_payload)", source)
        self.assertIn('"actual_graduation_date", "expected_graduation_date",\n', source)
        self.assertNotIn(
            '"actual_graduation_date", "expected_graduation_date", "graduation_status",',
            source)

    def test_apply_refuses_per_table_write_count_drift(self):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("R7 write count drift for", source)
        self.assertIn("R7 total write count drift", source)


if __name__ == "__main__":
    unittest.main()
