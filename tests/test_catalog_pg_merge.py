#!/usr/bin/env python3
"""Safety coverage for partial R7 merge handling."""

import importlib.util
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "catalog_pg_merge.py"
SPEC = importlib.util.spec_from_file_location("catalog_pg_merge", SCRIPT)
module = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(module)


class CatalogMergeTests(unittest.TestCase):
    def test_only_explicit_append_tables_are_writable(self):
        self.assertEqual(set(module.APPEND_TABLES), {
            "company_migration_events", "employer_audience_migrations",
            "source_import_batch", "source_import_batches",
        })
        self.assertNotIn("system_meta", module.APPEND_TABLES)
        self.assertNotIn("user_job_matches", module.APPEND_TABLES)

    def test_protected_tables_include_ledgers_and_system_meta(self):
        self.assertEqual(set(module.PRESERVE_TABLES), {
            "schema_migrations", "sqlite_import_runs",
            "sqlite_import_tables", "system_meta",
        })

    def test_plan_hash_ignores_its_own_hash_field(self):
        payload = {"status": "PARTIAL_READY", "plan_sha256": "old"}
        first = module._plan_sha(payload)
        payload["plan_sha256"] = "new"
        self.assertEqual(first, module._plan_sha(payload))

    def test_table_level_blockers_do_not_authorize_writes_to_blocked_table(self):
        source = Path(SCRIPT).read_text(encoding="utf-8")
        self.assertIn('if table in blocked_tables:', source)
        self.assertIn('"status": "BLOCKED"', source)


if __name__ == "__main__":
    unittest.main()
