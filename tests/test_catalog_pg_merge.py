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
        self.assertIn("source_import_batches", module.BLOCK_ON_CONFLICT_APPEND_TABLES)
        self.assertEqual(module.PRESERVE_CONFLICT_APPEND_TABLES, (
            "source_import_batch",
        ))
        self.assertNotIn("system_meta", module.APPEND_TABLES)
        self.assertNotIn("user_job_matches", module.APPEND_TABLES)

    def test_protected_tables_include_ledgers_and_system_meta(self):
        self.assertEqual(set(module.PRESERVE_TABLES), {
            "schema_migrations", "sqlite_import_runs",
            "sqlite_import_tables",
        })

    def test_schema_ledger_is_target_authoritative(self):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("TARGET_AUTHORITATIVE_NO_COPY", source)
        self.assertIn('"target_only_versions": target_only', source)
        self.assertNotIn('and not conflicts and not unknown', source)
        self.assertNotIn(
            'source.execute(\n            "SELECT version,name,checksum FROM schema_migrations"',
            source,
        )

    def test_source_batch_conflicts_are_preserved_without_update(self):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("PRESERVE_TARGET_SKIP_SOURCE_HISTORY", source)
        self.assertIn("APPEND_NEW_PRESERVE_CONFLICTING_TARGET_PK", source)
        self.assertIn("HISTORICAL_AGGREGATE_NO_PHYSICAL_FK", source)
        self.assertIn("physical_fk_reference_count", source)
        self.assertNotIn("UPDATE source_import_batch SET", source)

    def test_system_meta_inventory_is_fail_closed(self):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("unclassified_keys", source)
        self.assertIn("SYSTEM_META_KEY_POLICY_INCOMPLETE", source)
        self.assertIn("production system_meta key changed", source)

    def test_plan_hash_ignores_its_own_hash_field(self):
        payload = {"status": "PARTIAL_READY", "plan_sha256": "old"}
        first = module._plan_sha(payload)
        payload["plan_sha256"] = "new"
        self.assertEqual(first, module._plan_sha(payload))

    def test_plan_hash_ignores_only_volatile_health_ping(self):
        payload = {
            "system_meta": {"target_key_hashes": {
                "deploy_kind": "stable", "health_ping": "first",
            }},
        }
        first = module._plan_sha(payload)
        payload["system_meta"]["target_key_hashes"]["health_ping"] = "second"
        self.assertEqual(first, module._plan_sha(payload))
        payload["system_meta"]["target_key_hashes"]["deploy_kind"] = "changed"
        self.assertNotEqual(first, module._plan_sha(payload))

    def test_table_level_blockers_do_not_authorize_writes_to_blocked_table(self):
        source = Path(SCRIPT).read_text(encoding="utf-8")
        self.assertIn('if plan["blockers"]:', source)
        self.assertIn("blocked merge plan cannot be applied", source)


if __name__ == "__main__":
    unittest.main()
