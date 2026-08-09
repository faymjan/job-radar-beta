#!/usr/bin/env python3
"""Fail-closed tests for the guarded production catalog executor."""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "catalog_production_upgrade.py"
SPEC = importlib.util.spec_from_file_location("catalog_production_upgrade", SCRIPT)
module = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(module)


class _Result:
    def __init__(self, value):
        self.value = value

    def fetchone(self):
        return self.value


class _SchemaConnection:
    def __init__(self, migration="0026"):
        self.migration = migration

    def execute(self, sql, params=()):
        if "pg_is_in_recovery" in sql:
            return _Result((False,))
        if "MAX(version)" in sql:
            return _Result((self.migration, 26))
        raise AssertionError(sql)


class _ExecuteOnlyConnection:
    def execute(self, sql, params=()):
        return self


class CatalogProductionUpgradeTests(unittest.TestCase):
    def test_production_mode_allows_only_exact_production_target(self):
        self.assertEqual(module.guard_execution_target(
            "production", "postgresql://deploy@127.0.0.1:15432/jobradar"),
            module.PRODUCTION_TARGET)
        for url in (
            "postgresql://deploy@127.0.0.1:55441/jobradar_local",
            "postgresql://deploy@127.0.0.1:5432/jobradar",
            "postgresql://deploy@127.0.0.1:55442/"
            "jobradar_rehearsal_production_upgrade_20260808",
            "postgresql://deploy@localhost:15432/jobradar",
            "postgresql://deploy@127.0.0.1:15432/jobradar_other",
        ):
            with self.subTest(url=url), self.assertRaises(
                    module.sync.CatalogSyncRefused):
                module.guard_execution_target("production", url)

    def test_self_test_mode_refuses_production_and_all_other_targets(self):
        expected = "postgresql://faymeg@127.0.0.1:55442/" \
            "jobradar_rehearsal_production_upgrade_20260808"
        self.assertEqual(
            module.guard_execution_target("self-test", expected),
            module.SELF_TEST_TARGET)
        for url in (
            "postgresql://deploy@127.0.0.1:15432/jobradar",
            "postgresql://deploy@127.0.0.1:5432/jobradar_rehearsal_x",
            "postgresql://deploy@127.0.0.1:55442/jobradar_rehearsal_other",
        ):
            with self.subTest(url=url), self.assertRaises(
                    module.sync.CatalogSyncRefused):
                module.guard_execution_target("self-test", url)

    def test_missing_fresh_backup_proof_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(
                    module.sync.CatalogSyncRefused, "backup proof is missing"):
                module._backup_proof(
                    Path(tmp) / "missing.dump", "0" * 64, 1, 60)

    def test_bundle_archive_sha_mismatch_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "bundle.tar.gz"
            archive.write_bytes(b"bundle")
            with self.assertRaisesRegex(
                    module.sync.CatalogSyncRefused, "archive SHA-256 mismatch"):
                module._bundle_proof(
                    Path(tmp), archive, {}, "0" * 64, "1" * 64)

    def test_bundle_semantic_sha_mismatch_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "bundle.tar.gz"
            archive.write_bytes(b"bundle")
            archive_sha = module._file_sha256(archive)
            validated = {
                "bundle_semantic_sha256": "2" * 64,
                "catalog_semantic_sha256": "3" * 64,
                "table_count": 46, "total_rows": 1,
                "bundle": {},
            }
            with mock.patch.object(
                    module.offline, "validate_bundle", return_value=validated):
                with self.assertRaisesRegex(
                        module.sync.CatalogSyncRefused, "semantic SHA-256 mismatch"):
                    module._bundle_proof(
                        Path(tmp), archive, {}, archive_sha, "4" * 64)

    def test_registration_mode_must_be_invite(self):
        with mock.patch.dict(os.environ, {
                "REGISTRATION_MODE": "open",
                "JOBRADAR_MAINTENANCE_WINDOW_CONFIRMED": "1",
        }, clear=False):
            with self.assertRaisesRegex(
                    module.sync.CatalogSyncRefused, "must be invite"):
                module._require_operational_environment()

    def test_schema_must_be_0026_before_catalog_execution(self):
        identity = {
            "database": module.SELF_TEST_TARGET[2], "port": 55442,
            "server_version_num": 160014, "transaction_read_only": "on",
        }
        with mock.patch.object(
                module.sync, "database_identity", return_value=identity):
            with self.assertRaisesRegex(
                    module.sync.CatalogSyncRefused, "max must be 0026"):
                module._schema_proof(
                    _SchemaConnection("0025"), module.SELF_TEST_TARGET)

    def test_apply_requires_exact_plan_sha(self):
        with self.assertRaisesRegex(
                module.sync.CatalogSyncRefused, "exact expected plan SHA"):
            module._require_plan_sha({"plan_sha256": "expected"}, "wrong")

    def test_preserve_hash_drift_is_refused(self):
        with self.assertRaisesRegex(
                module.sync.CatalogSyncRefused, "Preserve hash drift"):
            module._validate_preserve_snapshot(
                {"users": {"sha256": "new"}},
                {"users": {"sha256": "old"}},
            )

    def test_unknown_system_meta_blocker_is_refused(self):
        with self.assertRaisesRegex(
                module.sync.CatalogSyncRefused, "unknown meta keys"):
            module._validate_merge_plan({
                "blockers": [{
                    "table": "system_meta",
                    "code": "SYSTEM_META_KEY_POLICY_INCOMPLETE",
                }],
            })

    def _authorization(self, expires_at: str) -> dict:
        payload = {
            "authorization_version": module.AUTHORIZATION_VERSION,
            "mode": "self-test",
            "target": {
                "host": module.SELF_TEST_TARGET[0],
                "port": module.SELF_TEST_TARGET[1],
                "database": module.SELF_TEST_TARGET[2],
            },
            "manifest": {}, "bundle": {}, "backup": {}, "release": {},
            "compose": {}, "health": {}, "registration_mode": "invite",
            "maintenance_window": {}, "schema": {},
            "pre_write_preserve_hashes": {},
            "generated_at": "2026-08-09T00:00:00Z",
            "expires_at": expires_at,
        }
        payload["authorization_sha256"] = module._authorization_hash(payload)
        return payload

    def test_missing_authorization_artifact_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(
                    module.sync.CatalogSyncRefused, "artifact is missing"):
                module._load_authorization(
                    Path(tmp) / "missing.json", "self-test",
                    module.SELF_TEST_TARGET)

    def test_expired_authorization_artifact_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "authorization.json"
            payload = self._authorization("2020-01-01T00:00:00Z")
            path.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaisesRegex(
                    module.sync.CatalogSyncRefused, "expired or stale"):
                module._load_authorization(
                    path, "self-test", module.SELF_TEST_TARGET)

    def test_tampered_authorization_artifact_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "authorization.json"
            expires = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=30)
            payload = self._authorization(module._timestamp(expires))
            payload["registration_mode"] = "open"
            path.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaisesRegex(
                    module.sync.CatalogSyncRefused, "hash mismatch"):
                module._load_authorization(
                    path, "self-test", module.SELF_TEST_TARGET)

    def test_authorized_context_rejects_cli_bundle_path_drift(self):
        authorization = self._authorization(module._timestamp(
            dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=30)))
        authorization["bundle"] = {
            "directory": "/tmp/authorized-bundle",
            "archive": "/tmp/authorized-bundle.tar.gz",
        }
        authorization["authorization_sha256"] = module._authorization_hash(
            authorization)
        args = mock.Mock(
            mode="self-test",
            target_url=("postgresql://faymeg@127.0.0.1:55442/"
                        "jobradar_rehearsal_production_upgrade_20260808"),
            authorization=Path("/tmp/authorization.json"),
            bundle_dir=Path("/tmp/wrong-bundle"),
            bundle_archive=Path("/tmp/authorized-bundle.tar.gz"),
        )
        with mock.patch.object(
                module, "_load_authorization", return_value=authorization):
            with self.assertRaisesRegex(
                    module.sync.CatalogSyncRefused, "directory path drift"):
                module._validate_authorized_context(args, {})

    def test_authorized_context_does_not_repeat_write_health_probe(self):
        source = SCRIPT.read_text(encoding="utf-8")
        function = source.split(
            "def _validate_authorized_context", 1)[1].split(
                "def _require_plan_sha", 1)[0]
        self.assertNotIn("_health_check(", function)
        self.assertIn("authorized health proof is invalid", function)

    def test_executor_is_bundle_only_and_has_no_all_in_one_command(self):
        source = SCRIPT.read_text(encoding="utf-8").casefold()
        self.assertNotIn("--source-url", source)
        self.assertNotIn("run-all", source)
        self.assertNotIn("session_replication_role", source)
        self.assertNotIn("disable trigger", source)
        self.assertNotIn("truncate ", source)

    def test_rehearsal_guard_remains_permanently_separate(self):
        source = (ROOT / "scripts" / "catalog_pg_sync.py").read_text(
            encoding="utf-8")
        self.assertIn(
            "real production 15432/jobradar is permanently refused by this tool",
            source)
        with self.assertRaises(module.sync.CatalogSyncRefused):
            module.sync.guard_target_url(
                "postgresql://deploy@127.0.0.1:15432/jobradar")

    def test_shared_engines_default_to_rehearsal_and_refuse_production(self):
        identity = {
            "database": "jobradar", "port": 15432,
            "server_version_num": 160014, "transaction_read_only": "off",
        }
        target = _ExecuteOnlyConnection()
        catalog_plan = {
            "plan_sha256": "same", "blockers": [], "planned_changes": 1,
            "target": identity,
        }
        manifest = {"categories": {
            "LOCAL_CATALOG_SYNC": ["jobs"],
            "PRODUCTION_PRESERVE": [],
            "MERGE_REQUIRED": [],
        }}
        with mock.patch.object(
                module.sync, "database_identity", return_value=identity):
            with self.assertRaisesRegex(
                    module.sync.CatalogSyncRefused, "target identity changed"):
                module.offline.apply_bundle_plan(
                    target, manifest, Path("/tmp"), {}, catalog_plan, "same")
            with self.assertRaisesRegex(
                    module.sync.CatalogSyncRefused, "target identity changed"):
                module.rebuild.apply_rebuild_plan(
                    target, manifest,
                    {"plan_sha256": "same", "planned_writes": 1,
                     "target": identity}, {}, "same")


if __name__ == "__main__":
    unittest.main()
