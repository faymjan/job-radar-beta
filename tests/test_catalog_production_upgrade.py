#!/usr/bin/env python3
"""Fail-closed tests for the guarded production catalog executor."""

from __future__ import annotations

import datetime as dt
import importlib.util
import inspect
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


class _EnvironmentConnection:
    def execute(self, sql, params=()):
        if "FROM pg_database" in sql:
            return _Result((
                160011, "en_US.UTF-8", "en_US.UTF-8", "c", "UTF8", "UTF8",
                "UTC", "ISO, YMD", "postgres", "3", "en_US.UTF-8", "on",
                "hex", "on",
            ))
        if "FROM pg_roles" in sql:
            return _Result((False, True, False, False, False, False))
        if "FROM pg_extension" in sql:
            return [("pgcrypto",)]
        if "has_database_privilege" in sql:
            return _Result((True, True))
        if "FROM unnest" in sql:
            return _Result((0,))
        raise AssertionError(sql)


class CatalogProductionUpgradeTests(unittest.TestCase):
    def test_environment_contract_is_exact_and_fail_closed(self):
        contract = module._load_environment_contract()
        import platform
        import psycopg
        import psycopg_pool
        contract["python"] = {
            "major_minor": f"{module.sys.version_info.major}.{module.sys.version_info.minor}",
            "platform": platform.system().lower(),
            "psycopg": psycopg.__version__,
            "psycopg_pool": psycopg_pool.__version__,
        }
        with mock.patch.object(module, "_load_environment_contract",
                               return_value=contract), mock.patch.dict(
                os.environ, {"REGISTRATION_MODE": "invite",
                             "SOURCE_AUTH_ENABLED": "0"}, clear=False):
            proof = module._environment_contract_proof(
                _EnvironmentConnection(), "http://127.0.0.1:38080/api/health")
            self.assertEqual(proof["contract_version"], 1)
            broken = json.loads(json.dumps(contract))
            broken["postgresql"]["datcollate"] = "C"
            with mock.patch.object(module, "_load_environment_contract",
                                   return_value=broken):
                with self.assertRaisesRegex(
                        module.sync.CatalogSyncRefused,
                        "PostgreSQL environment contract mismatch"):
                    module._environment_contract_proof(
                        _EnvironmentConnection(),
                        "http://127.0.0.1:38080/api/health")

    def test_preflight_environment_failure_occurs_before_health_write_probe(self):
        source = inspect.getsource(module.build_authorization)
        self.assertLess(
            source.index("_environment_contract_proof"),
            source.index("_health_check"))

    def test_environment_permission_inventory_escapes_psycopg_percent_tokens(self):
        source = inspect.getsource(module._environment_contract_proof)
        self.assertNotIn("format('public.%I'", source)
        self.assertEqual(source.count("format('public.%%I'"), 2)

    def test_preflight_and_authorized_stages_recompute_release_digest(self):
        self.assertIn(
            "_require_release_identity(args.mode)",
            inspect.getsource(module.build_authorization))
        self.assertIn(
            "_require_release_identity(args.mode)",
            inspect.getsource(module._validate_authorized_context))

    def test_runbook_freezes_production_stage_order(self):
        checklist = (ROOT / "docs" / "PRODUCTION_DEPLOYMENT_CHECKLIST.md").read_text(
            encoding="utf-8")
        markers = (
            "### C1: Release artifact and canonical digest",
            "### C2: Rendered compose configuration",
            "### C4: Offline catalog bundle",
            "complete C3: take an immediate custom-format production",
            "Deploy exactly the C1 release artifact",
            "do not rerun those migrations during this replay",
            "Only now run `scripts/catalog_production_upgrade.py preflight`",
            "`REGISTRATION_MODE=open`",
        )
        positions = [checklist.index(marker) for marker in markers]
        self.assertEqual(positions, sorted(positions))
        self.assertNotIn(
            "manage_postgres_migrations.py apply --target-version 0026",
            checklist)
        self.assertIn("post-migration catalog-write authorization", checklist)
        self.assertIn("must not participate in\ncatalog, Merge, Rebuild", checklist)

    def test_release_identity_rejects_non_hex_and_digest_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "app").mkdir()
            (root / "app" / "main.py").write_bytes(b"release\n")
            base = {"JOBRADAR_RELEASE_COMMIT": "a" * 40}
            with mock.patch.dict(os.environ, {
                    **base, "JOBRADAR_RELEASE_TREE_SHA256": "not-a-digest",
            }, clear=False):
                with self.assertRaisesRegex(
                        module.sync.CatalogSyncRefused, "must be a 64-hex"):
                    module._require_release_identity("self-test", root)
            with mock.patch.dict(os.environ, {
                    **base, "JOBRADAR_RELEASE_TREE_SHA256": "0" * 64,
            }, clear=False):
                with self.assertRaisesRegex(
                        module.sync.CatalogSyncRefused, "does not match"):
                    module._require_release_identity("self-test", root)

    def test_release_identity_recomputes_and_binds_current_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "app").mkdir()
            formal = root / "app" / "main.py"
            formal.write_bytes(b"release\n")
            digest = module.release_tree_digest.calculate_release_tree_digest(root)
            environment = {
                "JOBRADAR_RELEASE_COMMIT": "a" * 40,
                "JOBRADAR_RELEASE_TREE_SHA256": digest.release_tree_sha256,
            }
            with mock.patch.dict(os.environ, environment, clear=False):
                identity = module._require_release_identity("self-test", root)
                self.assertEqual(identity["tree_sha256"], digest.release_tree_sha256)
                self.assertEqual(identity["included_file_count"], 1)
                formal.write_bytes(b"Release\n")
                with self.assertRaisesRegex(
                        module.sync.CatalogSyncRefused, "does not match"):
                    module._require_release_identity("self-test", root)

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

    def test_source_auth_must_be_disabled_during_catalog_window(self):
        with mock.patch.dict(os.environ, {
                "REGISTRATION_MODE": "invite",
                "SOURCE_AUTH_ENABLED": "1",
                "JOBRADAR_MAINTENANCE_WINDOW_CONFIRMED": "1",
        }, clear=False):
            with self.assertRaisesRegex(
                    module.sync.CatalogSyncRefused, "SOURCE_AUTH_ENABLED must be 0"):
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
            "maintenance_window": {}, "schema": {}, "environment": {},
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
