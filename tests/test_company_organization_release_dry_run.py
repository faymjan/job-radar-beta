"""Focused tests for the company/organization release dry-run."""

from __future__ import annotations

import sys
import inspect
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "scripts"))

import company_organization_release_dry_run as release
import company_organization_local_write as local_write
from db.migrations.postgres import MIGRATIONS
from db.migrations.postgres import v0026_company_organization_nature as migration
import generate_company_organization_release_dry_run as generator


class CompanyOrganizationDryRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snapshot = {
            "database_identity": {"database": "jobradar_local", "port": 55441},
            "transaction_read_only": "on",
            "migration_count": 24,
            "latest_migration": "0025",
            "table_counts": {
                "employer_entities": 29575,
                "company_field_evidence": 15651,
                "employer_aliases": 30420,
                "raw_job_source_record": 80148,
                "fusion_source_job_record": 79013,
                "fusion_canonical_jobs": 57503,
                "jobs": 76953,
                "job_openings": 82292,
            },
            "columns": [],
        }
        cls.report = release.build_dry_run(generator.input_paths(), cls.snapshot)

    def test_migration_is_registered_non_destructive_and_reversible(self):
        self.assertFalse(migration.IS_DESTRUCTIVE)
        self.assertIn("v0026_company_organization_nature", MIGRATIONS)
        self.assertNotIn("UPDATE ", migration.sql().upper())
        self.assertNotIn("DELETE ", migration.sql().upper())
        self.assertIn("DROP TABLE IF EXISTS job_subject_assignments", migration.rollback_sql())

    def test_locked_explicit_and_pending_public_scope(self):
        counts = self.report["counts"]
        self.assertEqual(counts["explicit_enterprise_nature_write_count"], 13385)
        self.assertEqual(counts["explicit_public_job_count"], 18365)
        self.assertEqual(counts["pending_public_job_count"], 30082)
        self.assertEqual(18365 + 30082, 48447)
        self.assertEqual(
            {row["enterprise_nature_status"] for row in self.report["explicit_natures"]},
            release.EXPLICIT_STATUSES,
        )

    def test_pending_values_are_null_and_never_explicit_filter_eligible(self):
        self.assertTrue(all(
            not row["enterprise_nature"]
            and not row["explicit_filter_eligible"]
            and row["enterprise_nature_status"] in release.PENDING_STATUSES
            for row in self.report["pending_natures"]
        ))

    def test_exact_five_new_canonical_subjects_and_generic_action_token(self):
        created = [
            row for row in self.report["entity_plan"]
            if row["action"] == release.CREATE_ACTION
        ]
        self.assertEqual({row["canonical_subject_name"] for row in created}, release.CREATE_NAMES)
        self.assertEqual(len(created), 5)
        self.assertTrue(all("COMPANY_ENTITY" not in row["action"] for row in created))
        types = {row["canonical_subject_name"]: row["subject_type"] for row in created}
        self.assertEqual(types["湖南广播电视台"], "PUBLIC_INSTITUTION")
        self.assertEqual(types["中国铁建"], "ENTERPRISE")
        self.assertEqual(types["邮储银行"], "ENTERPRISE")

    def test_recruiting_organizations_are_not_top_level_subjects(self):
        self.assertGreater(len(self.report["organizations"]), 0)
        self.assertTrue(all(
            not row["creates_top_level_subject"]
            and row["canonical_employer_id"]
            for row in self.report["organizations"]
        ))
        mapping = {row["raw_source_name"]: row for row in self.report["assignments"]}
        self.assertEqual(mapping["科华集团"]["canonical_subject_name"], "科华数据")
        self.assertEqual(mapping["科华集团"]["job_display_subject"], "科华集团")
        self.assertEqual(mapping["湖南娱乐频道"]["canonical_subject_name"], "湖南广播电视台")

    def test_china_railway_boundary_and_five_reuse_audit(self):
        mapping = {row["raw_source_name"]: row for row in self.report["assignments"]}
        self.assertEqual(mapping["中铁上海院"]["canonical_subject_name"], "中国铁建")
        self.assertNotEqual(mapping["中铁上海院"]["canonical_subject_name"], "中国中铁")

    def test_south_finance_scope_is_exact_three_and_preserves_display(self):
        rows = [
            row for row in self.report["assignments"]
            if row["canonical_subject_name"] == "南方财经"
        ]
        self.assertEqual({row["review_id"] for row in rows}, release.SOUTH_FINANCE_REVIEWS)
        self.assertEqual(len(rows), 3)
        self.assertEqual({row["job_display_subject"] for row in rows}, {
            "南方财经", "21世纪数字传媒", "21世纪经济报道",
        })
        self.assertTrue(all(row["canonical_employer_id"] == release.SOUTH_FINANCE_ENTITY_ID for row in rows))

    def test_lineage_and_idempotency_keys_are_complete_and_unique(self):
        assignments = self.report["assignments"]
        self.assertEqual(len(assignments), 51)
        self.assertTrue(all(
            row["review_id"] and row["source_record_id"]
            and row["canonical_job_id"] and row["root_job_id"]
            for row in assignments
        ))
        self.assertEqual(len(assignments), len({row["idempotency_key"] for row in assignments}))

    def test_manual_priority_conflicts_and_polluted_lineage_are_preserved(self):
        self.assertEqual(len(self.report["conflicts"]), 734)
        self.assertEqual(self.report["gates"]["checks"]["manual_confirmation_overridden_by_lower_priority"], 0)
        self.assertEqual(self.report["gates"]["checks"]["polluted_entity_lineage_incomplete"], 0)

    def test_all_prewrite_gates_are_zero(self):
        self.assertTrue(self.report["gates"]["passed"])
        self.assertEqual(self.report["gates"]["blockers"], [])
        self.assertTrue(all(value == 0 for value in self.report["gates"]["checks"].values()))
        self.assertEqual(self.report["database_modified_count"], 0)

    def test_existing_entity_update_is_limited_to_six_new_authority_fields(self):
        source = inspect.getsource(local_write._update_natures)
        update_sql = source.split("UPDATE employer_entities SET", 1)[1].split(
            "WHERE employer_id=?", 1
        )[0]
        self.assertNotIn("ownership_type", update_sql)
        self.assertNotIn("canonical_name", update_sql)
        self.assertNotIn("entity_type", update_sql)
        self.assertEqual(len(local_write.AUTHORITY_FIELDS), 6)

    def test_five_created_subjects_are_pending_and_not_in_explicit_scope(self):
        created_ids = {
            row["canonical_employer_id"] for row in self.report["entity_plan"]
            if row["action"] == release.CREATE_ACTION
        }
        explicit_ids = {row["employer_entity_id"] for row in self.report["explicit_natures"]}
        pending_ids = {row["employer_entity_id"] for row in self.report["pending_natures"]}
        self.assertEqual(len(created_ids), 5)
        self.assertTrue(created_ids <= pending_ids)
        self.assertFalse(created_ids & explicit_ids)


if __name__ == "__main__":
    unittest.main()
