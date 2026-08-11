#!/usr/bin/env python3
"""Fail-closed coverage for catalog offline bundle transport v2."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "catalog_offline_bundle.py"
MANIFEST = ROOT / "deploy" / "catalog-sync-manifest-v1.json"
SPEC = importlib.util.spec_from_file_location("catalog_offline_bundle", SCRIPT)
bundle_tool = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(bundle_tool)


class CatalogOfflineBundleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = bundle_tool.sync.load_manifest(MANIFEST)

    def test_merge_plan_hash_ignores_only_volatile_health_ping(self):
        payload = {
            "system_meta": {"target_key_hashes": {
                "deploy_kind": "stable", "health_ping": "first",
            }},
        }
        first = bundle_tool._plan_sha(payload)
        payload["system_meta"]["target_key_hashes"]["health_ping"] = "second"
        self.assertEqual(first, bundle_tool._plan_sha(payload))
        payload["system_meta"]["target_key_hashes"]["deploy_kind"] = "changed"
        self.assertNotEqual(first, bundle_tool._plan_sha(payload))

    def _make_empty_bundle(self, root: Path) -> dict:
        (root / "tables").mkdir(parents=True)
        empty_hash = hashlib.sha256(b"").hexdigest()
        tables = []
        for table in self.manifest["categories"]["LOCAL_CATALOG_SYNC"]:
            relative = f"tables/{table}.csv"
            (root / relative).write_bytes(b"")
            tables.append({
                "table": table,
                "file": relative,
                "columns": ["id"],
                "postgres_types": [{
                    "column": "id", "data_type": "text", "udt_name": "text",
                }],
                "primary_key": ["id"],
                "row_count": 0,
                "canonical_row_sha256": empty_hash,
                "transport_row_sha256": empty_hash,
                "data_file_sha256": empty_hash,
            })
        manifest_hash = bundle_tool.sync.manifest_sha256(self.manifest)
        catalog_hash = bundle_tool._semantic_sha256(
            bundle_tool._catalog_semantic_payload(manifest_hash, tables))
        payload = {
            "bundle_format_version": bundle_tool.BUNDLE_FORMAT_VERSION,
            "canonicalization": bundle_tool.sync.canonicalization_contract(),
            "catalog_sync_manifest_id": self.manifest["manifest_id"],
            "catalog_sync_manifest_sha256": manifest_hash,
            "source_identity": {
                "database": "jobradar_local", "port": 55441,
                "server_version_num": 160000, "transaction_read_only": "on",
            },
            "source_baseline": dict(self.manifest["source_baseline"]),
            "transport": {
                "format": "POSTGRESQL_COPY_CSV", "encoding": "UTF8",
                "null": "\\N", "header": False,
                "row_order": bundle_tool.sync.CANONICAL_PRIMARY_KEY_ORDER_VERSION,
            },
            "table_count": len(tables),
            "total_rows": 0,
            "catalog_semantic_sha256": catalog_hash,
            "tables": tables,
        }
        payload["bundle_semantic_sha256"] = bundle_tool._semantic_sha256(
            bundle_tool._bundle_semantic_payload(payload))
        summary = {
            "mode": "CATALOG_BUNDLE_EXPORT",
            "status": "VALID",
            "database_write_count": 0,
            "bundle_format_version": bundle_tool.BUNDLE_FORMAT_VERSION,
            "canonical_row_format": (
                bundle_tool.sync.CANONICAL_ROW_FORMAT_VERSION),
            "bundle_semantic_sha256": payload["bundle_semantic_sha256"],
            "catalog_semantic_sha256": catalog_hash,
            "catalog_sync_manifest_sha256": manifest_hash,
            "table_count": len(tables),
            "total_rows": 0,
            "source_baseline": dict(self.manifest["source_baseline"]),
        }
        bundle_tool._write_json(root / "catalog-bundle-manifest.json", payload)
        bundle_tool._write_json(root / "export-summary.json", summary)
        checksums = [
            f"{bundle_tool._file_sha256(root / relative)}  {relative}"
            for relative in bundle_tool._checksummed_files(payload)
        ]
        (root / "checksums.sha256").write_text(
            "\n".join(checksums) + "\n", encoding="ascii")
        return payload

    def test_valid_bundle_has_only_the_46_catalog_tables(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            payload = self._make_empty_bundle(root)
            result = bundle_tool.validate_bundle(root, self.manifest)
        self.assertEqual(result["status"], "VALID")
        self.assertEqual(result["table_count"], 46)
        names = {row["table"] for row in payload["tables"]}
        for category in (
                "PRODUCTION_PRESERVE", "REBUILD_AFTER_IMPORT", "MERGE_REQUIRED"):
            self.assertFalse(names & set(self.manifest["categories"][category]))
        self.assertNotIn("user_job_matches", names)
        self.assertEqual(
            payload["canonicalization"],
            bundle_tool.sync.canonicalization_contract())

    def test_old_or_unknown_canonicalization_contract_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            payload = self._make_empty_bundle(root)
            payload["canonicalization"]["version"] = "postgresql-typed-v1"
            bundle_tool._write_json(root / "catalog-bundle-manifest.json", payload)
            with self.assertRaisesRegex(
                    bundle_tool.sync.CatalogSyncRefused,
                    "canonicalization contract"):
                bundle_tool.validate_bundle(root, self.manifest)

    def test_strict_v2_bundle_is_refused_after_v3_ordering_contract_upgrade(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            payload = self._make_empty_bundle(root)
            payload["bundle_format_version"] = 2
            payload["canonicalization"]["version"] = "postgresql-typed-v2"
            bundle_tool._write_json(root / "catalog-bundle-manifest.json", payload)
            with self.assertRaisesRegex(
                    bundle_tool.sync.CatalogSyncRefused,
                    "unsupported bundle format version"):
                bundle_tool.validate_bundle(root, self.manifest)

    def test_unknown_udt_is_refused_even_for_an_empty_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            payload = self._make_empty_bundle(root)
            payload["tables"][0]["postgres_types"][0].update({
                "data_type": "USER-DEFINED", "udt_name": "unreviewed_domain",
            })
            bundle_tool._write_json(root / "catalog-bundle-manifest.json", payload)
            with self.assertRaisesRegex(
                    bundle_tool.sync.CatalogSyncRefused, "unsupported.*UDT"):
                bundle_tool.validate_bundle(root, self.manifest)

    def test_single_byte_tamper_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._make_empty_bundle(root)
            (root / "tables" / "jobs.csv").write_bytes(b"x")
            with self.assertRaisesRegex(
                    bundle_tool.sync.CatalogSyncRefused, "checksum mismatch"):
                bundle_tool.validate_bundle(root, self.manifest)

    def test_unknown_file_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._make_empty_bundle(root)
            (root / ".DS_Store").write_text("unexpected", encoding="utf-8")
            with self.assertRaisesRegex(
                    bundle_tool.sync.CatalogSyncRefused, "unknown or missing"):
                bundle_tool.validate_bundle(root, self.manifest)

    def test_missing_or_duplicate_table_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            payload = self._make_empty_bundle(root)
            payload["tables"][-1] = dict(payload["tables"][0])
            bundle_tool._write_json(root / "catalog-bundle-manifest.json", payload)
            with self.assertRaisesRegex(
                    bundle_tool.sync.CatalogSyncRefused, "inventory"):
                bundle_tool.validate_bundle(root, self.manifest)

    def test_archive_is_byte_deterministic(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "bundle"
            root.mkdir()
            self._make_empty_bundle(root)
            first = Path(tmp) / "first.tar.gz"
            second = Path(tmp) / "second.tar.gz"
            one = bundle_tool.pack_bundle(root, first)
            two = bundle_tool.pack_bundle(root, second)
            self.assertEqual(one["archive_sha256"], two["archive_sha256"])
            self.assertEqual(first.read_bytes(), second.read_bytes())

    def test_offline_generation_is_numeric_and_deterministic(self):
        payload = {
            "catalog_semantic_sha256": "0123456789abcdef" + "0" * 48,
        }
        first = bundle_tool._bundle_generation(payload)
        self.assertEqual(first, bundle_tool._bundle_generation(payload))
        self.assertTrue(first.isdigit())

    def test_bundle_target_guards_still_refuse_production(self):
        for target in (
            "postgresql://deploy@127.0.0.1:5432/jobradar_rehearsal_x",
            "postgresql://deploy@127.0.0.1:15432/jobradar",
            "postgresql://deploy@127.0.0.1:55442/jobradar",
            "postgresql://deploy@production.example:55442/jobradar_rehearsal_x",
        ):
            with self.assertRaises(bundle_tool.sync.CatalogSyncRefused):
                bundle_tool.sync.guard_target_url(target)

    def test_source_and_artifact_paths_are_fail_closed(self):
        with self.assertRaises(bundle_tool.sync.CatalogSyncRefused):
            bundle_tool.sync.guard_source_url(
                "postgresql://faymeg@localhost:55441/jobradar_local")
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(
                    bundle_tool.sync.CatalogSyncRefused, "under .runtime"):
                bundle_tool._guard_runtime_path(Path(tmp))

    def test_source_contains_no_trigger_or_replication_bypass(self):
        source = SCRIPT.read_text(encoding="utf-8").casefold()
        self.assertNotIn("session_replication_role", source)
        self.assertNotIn("disable trigger", source)
        self.assertNotIn("truncate ", source)


if __name__ == "__main__":
    unittest.main()
