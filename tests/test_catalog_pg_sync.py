#!/usr/bin/env python3
"""Safety and determinism tests for the catalog-only PostgreSQL planner."""

from __future__ import annotations

import datetime as dt
import decimal
import importlib.util
import json
import math
import struct
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "catalog_pg_sync.py"
MANIFEST = ROOT / "deploy" / "catalog-sync-manifest-v1.json"
SPEC = importlib.util.spec_from_file_location("catalog_pg_sync", SCRIPT)
catalog_sync = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(catalog_sync)


class CatalogPgSyncTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = catalog_sync.load_manifest(MANIFEST)

    def test_manifest_is_a_complete_disjoint_111_table_partition(self):
        categories = self.manifest["categories"]
        self.assertEqual(
            {name: len(tables) for name, tables in categories.items()},
            catalog_sync.EXPECTED_CATEGORY_COUNTS,
        )
        flattened = [table for tables in categories.values() for table in tables]
        self.assertEqual(len(flattened), 111)
        self.assertEqual(len(set(flattened)), 111)

    def test_typed_canonicalization_is_stable_across_driver_formats(self):
        text_float4 = 0.4
        binary_float4 = struct.unpack(">f", bytes.fromhex("3ecccccd"))[0]
        self.assertNotEqual(text_float4, binary_float4)
        self.assertEqual(
            catalog_sync._canonical(text_float4, "float4"),
            catalog_sync._canonical(binary_float4, "float4"),
        )
        self.assertNotEqual(
            catalog_sync._canonical(text_float4, "float8"),
            catalog_sync._canonical(binary_float4, "float8"),
        )
        row_types = [
            "float4", "float8", "numeric", "date", "time", "timestamp",
            "timestamptz", "bool", "jsonb", "bytea",
        ]
        first = (
            text_float4, 0.1, decimal.Decimal("123.4500"),
            dt.date(2026, 8, 10), dt.time(12, 34, 56, 123456),
            dt.datetime(2026, 8, 10, 12, 34, 56, 123456),
            dt.datetime(2026, 8, 10, 12, 34, 56, 123456,
                        tzinfo=dt.timezone(dt.timedelta(hours=8))),
            True, {"z": 1, "a": [0.1, False]}, b"\x00\xff",
        )
        second = (
            binary_float4, 0.1, decimal.Decimal("123.4500"),
            dt.date(2026, 8, 10), dt.time(12, 34, 56, 123456),
            dt.datetime(2026, 8, 10, 12, 34, 56, 123456),
            dt.datetime(2026, 8, 10, 4, 34, 56, 123456,
                        tzinfo=dt.timezone.utc),
            True, {"a": [0.1, False], "z": 1}, memoryview(b"\x00\xff"),
        )
        first_digest = catalog_sync._row_digest(first, row_types)
        self.assertEqual(first_digest, catalog_sync._row_digest(second, row_types))
        self.assertEqual(
            first_digest,
            "0d989eebdc88ca1f70b97ce514976390b5c8703e77735c7910a5aaa1fe9b355c",
        )

    def test_float_canonicalization_covers_signed_zero_nonfinite_and_edges(self):
        cases = {
            "positive_zero": 0.0,
            "negative_zero": -0.0,
            "ordinary": 0.4,
            "min_float4_subnormal": struct.unpack(">f", bytes.fromhex("00000001"))[0],
            "max_float4": struct.unpack(">f", bytes.fromhex("7f7fffff"))[0],
        }
        canonical = {
            name: catalog_sync._canonical(value, "float4")
            for name, value in cases.items()
        }
        self.assertNotEqual(canonical["positive_zero"], canonical["negative_zero"])
        self.assertEqual(canonical["min_float4_subnormal"], {"float4": "00000001"})
        self.assertEqual(canonical["max_float4"], {"float4": "7f7fffff"})
        self.assertEqual(
            catalog_sync._canonical(math.nan, "float4"), {"float4": "nan"})
        self.assertEqual(
            catalog_sync._canonical(math.inf, "float8"), {"float8": "infinity"})
        self.assertEqual(
            catalog_sync._canonical(-math.inf, "float8"), {"float8": "-infinity"})

    def test_numeric_scale_and_json_semantics_are_explicit(self):
        self.assertNotEqual(
            catalog_sync._canonical(decimal.Decimal("1.0"), "numeric"),
            catalog_sync._canonical(decimal.Decimal("1.00"), "numeric"),
        )
        ordered = {"z": 1, "a": 2}
        reordered = {"a": 2, "z": 1}
        self.assertNotEqual(
            catalog_sync._canonical(ordered, "json"),
            catalog_sync._canonical(reordered, "json"),
        )
        self.assertEqual(
            catalog_sync._canonical(ordered, "jsonb"),
            catalog_sync._canonical(reordered, "jsonb"),
        )

    def test_canonicalization_contract_is_explicit_and_fail_closed(self):
        contract = catalog_sync.canonicalization_contract()
        self.assertEqual(contract["version"], "postgresql-typed-v3")
        self.assertTrue(contract["column_types_required"])
        self.assertEqual(
            contract["primary_key_order_version"],
            "declared-pk-order-collate-c-text-v1",
        )
        with self.assertRaisesRegex(
                catalog_sync.CatalogSyncRefused, "type count mismatch"):
            catalog_sync._row_digest((1, 0.4), ["int4"])
        for value in (None, "opaque"):
            with self.assertRaisesRegex(
                    catalog_sync.CatalogSyncRefused, "unsupported.*UDT"):
                catalog_sync._canonical(value, "unreviewed_domain")
        with self.assertRaisesRegex(
                catalog_sync.CatalogSyncRefused, "metadata is required"):
            catalog_sync._canonical("value", None)
        with self.assertRaisesRegex(
                catalog_sync.CatalogSyncRefused, "unsupported.*UDT"):
                catalog_sync.validate_postgres_type_inventory([
                {"column": "empty_value", "data_type": "USER-DEFINED",
                 "udt_name": "unreviewed_domain"},
            ])

    def test_primary_key_order_is_declared_type_aware_and_fail_closed(self):
        columns = ["company_id", "rank", "evidence_url"]
        types = ["text", "int4", "varchar"]
        self.assertEqual(
            catalog_sync.primary_key_order_clause(
                columns, ["company_id", "rank", "evidence_url"], types),
            '"company_id" COLLATE "C","rank","evidence_url" COLLATE "C"',
        )
        key = catalog_sync.canonical_primary_key(
            ("中文-A", 7, "https://example.test/a"), columns,
            ["company_id", "rank", "evidence_url"], types)
        self.assertEqual(len(key), 3)
        self.assertTrue(all(isinstance(value, bytes) for value in key))
        with self.assertRaisesRegex(
                catalog_sync.CatalogSyncRefused, "NULL is not allowed"):
            catalog_sync.canonical_primary_key(
                (None, 7, "https://example.test/a"), columns,
                ["company_id", "rank", "evidence_url"], types)
        with self.assertRaisesRegex(
                catalog_sync.CatalogSyncRefused, "primary-key order UDT"):
            catalog_sync.primary_key_order_clause(
                ["payload"], ["payload"], ["jsonb"])

    def test_production_and_user_domains_cannot_enter_catalog_copy(self):
        categories = self.manifest["categories"]
        preserve = set(categories["PRODUCTION_PRESERVE"])
        catalog = set(categories["LOCAL_CATALOG_SYNC"])
        self.assertTrue({
            "users", "sessions", "applications", "company_watches",
            "user_job_feedback", "source_sheets", "source_sheet_snapshots",
        }.issubset(preserve))
        self.assertFalse(preserve & catalog)
        self.assertIn("user_job_matches", categories["REBUILD_AFTER_IMPORT"])
        self.assertNotIn("user_job_matches", catalog)

    def test_source_and_target_guards_fail_closed(self):
        self.assertEqual(
            catalog_sync.guard_source_url(catalog_sync.DEFAULT_SOURCE_URL),
            ("127.0.0.1", 55441, "jobradar_local"),
        )
        for source in (
            "postgresql://faymeg@127.0.0.1:5432/jobradar_local",
            "postgresql://faymeg@localhost:55441/jobradar_local",
            "postgresql://faymeg@127.0.0.1:55441/jobradar",
        ):
            with self.assertRaises(catalog_sync.CatalogSyncRefused):
                catalog_sync.guard_source_url(source)
        for target in (
            "postgresql://deploy@127.0.0.1:5432/jobradar_rehearsal_x",
            "postgresql://deploy@127.0.0.1:15432/jobradar",
            "postgresql://deploy@127.0.0.1:55442/jobradar",
            catalog_sync.DEFAULT_SOURCE_URL,
            "postgresql://deploy@production.example:55442/jobradar_rehearsal_x",
        ):
            with self.assertRaises(catalog_sync.CatalogSyncRefused):
                catalog_sync.guard_target_url(target)
        self.assertEqual(
            catalog_sync.guard_target_url(catalog_sync.DEFAULT_TARGET_URL),
            ("127.0.0.1", 55442, "jobradar_rehearsal_catalog"),
        )

    def test_fk_order_defers_only_the_declared_employer_cycle(self):
        catalog = ["employer_entities", "company_field_evidence", "employer_aliases"]
        edges = [
            {
                "child_table": "company_field_evidence",
                "child_column": "company_key",
                "parent_table": "employer_entities",
                "parent_column": "employer_id",
            },
            {
                "child_table": "employer_entities",
                "child_column": "enterprise_nature_evidence_id",
                "parent_table": "company_field_evidence",
                "parent_column": "evidence_id",
            },
            {
                "child_table": "employer_aliases",
                "child_column": "employer_id",
                "parent_table": "employer_entities",
                "parent_column": "employer_id",
            },
        ]
        order = catalog_sync.dependency_order(
            catalog, edges, self.manifest["deferred_columns"])
        self.assertLess(order.index("employer_entities"), order.index("company_field_evidence"))
        self.assertLess(order.index("employer_entities"), order.index("employer_aliases"))
        with self.assertRaises(catalog_sync.CatalogSyncRefused):
            catalog_sync.dependency_order(catalog, edges, {})

    def test_row_plan_is_deterministic_and_idempotent(self):
        source = {
            "count": 2, "sha256": "source",
            "rows": {("a",): "same", ("b",): "new"},
        }
        same = {
            "count": 2, "sha256": "source",
            "rows": dict(source["rows"]),
        }
        self.assertEqual(catalog_sync.compare_states(source, same)["action"], "NO_OP")
        target = {
            "count": 2, "sha256": "target",
            "rows": {("a",): "old", ("c",): "stale"},
        }
        plan = catalog_sync.compare_states(source, target)
        self.assertEqual(
            (plan["insert_count"], plan["update_count"], plan["delete_count"]),
            (1, 1, 1),
        )
        self.assertEqual(plan["action"], "SYNC_REQUIRED")

    def test_manifest_requires_independent_merge_and_rebuild_strategies(self):
        self.assertEqual(
            set(self.manifest["merge_strategies"]),
            set(self.manifest["categories"]["MERGE_REQUIRED"]),
        )
        self.assertEqual(
            set(self.manifest["rebuild_strategies"]),
            set(self.manifest["categories"]["REBUILD_AFTER_IMPORT"]),
        )
        self.assertEqual(
            self.manifest["rebuild_strategies"]["user_job_matches"],
            "RECOMPUTE_PRODUCTION_USERS_ONLY",
        )
        self.assertEqual(
            self.manifest["merge_strategies"]["schema_migrations"],
            "TARGET_AUTHORITATIVE_NO_COPY",
        )
        self.assertEqual(
            set(self.manifest["rebuild_contracts"]),
            set(self.manifest["categories"]["REBUILD_AFTER_IMPORT"]),
        )
        for table, contract in self.manifest["rebuild_contracts"].items():
            self.assertEqual(contract["output"], [table])

    def test_system_meta_allowlist_is_complete_and_disjoint(self):
        policy = self.manifest["system_meta_key_strategies"]
        self.assertEqual(set(policy), {
            "PRODUCTION_PRESERVE", "CATALOG_REPLACE", "REBUILD", "DEPRECATED",
        })
        keys = [key for values in policy.values() for key in values]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(set(policy["CATALOG_REPLACE"]), {
            "catalog_data_generation", "opening_normalization_fingerprint",
        })

    def test_tool_contains_no_trigger_or_replication_bypass(self):
        source = SCRIPT.read_text(encoding="utf-8").casefold()
        self.assertNotIn("session_replication_role", source)
        self.assertNotIn("disable trigger", source)
        self.assertNotIn("truncate ", source)
        self.assertNotIn("15432/jobradar is allowed", source)

    def test_upsert_defers_cyclic_fk_columns(self):
        sql = catalog_sync._upsert_sql(
            "employer_entities", "catalog_stage_001",
            ["employer_id", "canonical_name", "parent_employer_id"],
            ["employer_id"], {"parent_employer_id"},
        )
        self.assertIn('"canonical_name"=EXCLUDED."canonical_name"', sql)
        self.assertNotIn(
            '"parent_employer_id"=EXCLUDED."parent_employer_id"', sql)

    def test_delete_is_primary_key_scoped(self):
        sql = catalog_sync._delete_sql(
            "jobs", "catalog_stage_002", ["job_id"])
        self.assertIn('s."job_id"=t."job_id"', sql)
        self.assertNotIn("TRUNCATE", sql.upper())

    def test_apply_requires_exact_validated_plan_sha(self):
        with self.assertRaisesRegex(
                catalog_sync.CatalogSyncRefused, "plan SHA"):
            catalog_sync.apply_catalog_plan(
                None, None, {"manifest_id": "x"},
                {"plan_sha256": "expected", "blockers": [],
                 "status": "READY_FOR_TEMP_APPLY", "planned_changes": 1},
                "wrong",
            )

    def test_no_op_apply_performs_no_database_work(self):
        result = catalog_sync.apply_catalog_plan(
            None, None, self.manifest,
            {"plan_sha256": "same", "blockers": [],
             "status": "NO_OP", "planned_changes": 0},
            "same",
        )
        self.assertEqual(result["status"], "NO_OP")
        self.assertEqual(result["actual_writes"], 0)

    def test_manifest_hash_is_stable(self):
        first = catalog_sync.manifest_sha256(self.manifest)
        second = catalog_sync.manifest_sha256(json.loads(json.dumps(self.manifest)))
        self.assertEqual(first, second)
        self.assertRegex(first, r"^[0-9a-f]{64}$")


if __name__ == "__main__":
    unittest.main()
