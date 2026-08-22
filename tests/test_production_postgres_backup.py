#!/usr/bin/env python3
"""Focused fail-closed coverage for the host-side PostgreSQL backup runner."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "production_postgres_backup.py"
SPEC = importlib.util.spec_from_file_location("production_postgres_backup", SCRIPT)
module = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
sys.modules[SPEC.name] = module
SPEC.loader.exec_module(module)

RUNTIME_URL = "postgresql://jobradar:secret%2Fvalue@host.docker.internal:15432/jobradar"


class ProductionPostgresBackupTests(unittest.TestCase):
    def test_container_endpoint_maps_to_fixed_host_backup_target(self):
        target = module.host_backup_target(RUNTIME_URL)
        self.assertEqual(target.public_metadata(), {
            "host": "127.0.0.1", "port": 15432,
            "database": "jobradar", "user": "jobradar",
        })
        for url in (
                RUNTIME_URL.replace("host.docker.internal", "127.0.0.1"),
                RUNTIME_URL.replace(":15432", ":5432"),
                RUNTIME_URL.replace("/jobradar", "/other"),
                RUNTIME_URL.replace("jobradar:", "other:")):
            with self.subTest(url=url), self.assertRaises(module.BackupRefused):
                module.host_backup_target(url)

    def test_backup_command_uses_libpq_environment_not_a_secret_url(self):
        commands = []

        def fake_run(command, **kwargs):
            commands.append((command, kwargs["env"]))
            if command[0] == "pg_dump":
                Path(command[-1]).write_bytes(b"custom-dump")
                return subprocess.CompletedProcess(command, 0, "", "")
            return subprocess.CompletedProcess(command, 0, "; header\n1; toc\n", "")

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
                module.subprocess, "run", side_effect=fake_run):
            output = Path(tmp) / "backup.dump"
            result = module.create_verified_backup(
                runtime_database_url=RUNTIME_URL, output=output,
                environ={"JOBRADAR_RUNTIME_DATABASE_URL": RUNTIME_URL},
            )
            self.assertTrue(output.is_file())
            self.assertGreater(result["toc_count"], 0)
        dump_command, dump_env = commands[0]
        self.assertEqual(dump_command[:3], ["pg_dump", "--format=custom", "--file"])
        self.assertNotIn("secret", " ".join(dump_command))
        self.assertNotIn("host.docker.internal", " ".join(dump_command))
        self.assertNotIn("JOBRADAR_RUNTIME_DATABASE_URL", dump_env)
        self.assertEqual(dump_env["PGHOST"], "127.0.0.1")
        self.assertEqual(dump_env["PGPORT"], "15432")
        self.assertEqual(dump_env["PGDATABASE"], "jobradar")
        self.assertEqual(dump_env["PGUSER"], "jobradar")

    def test_partial_or_failed_dump_is_removed_and_refused(self):
        def fake_run(command, **kwargs):
            if command[0] == "pg_dump":
                Path(command[-1]).write_bytes(b"partial")
                return subprocess.CompletedProcess(command, 1, "", "failed")
            raise AssertionError("pg_restore must not run after a failed dump")

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
                module.subprocess, "run", side_effect=fake_run):
            output = Path(tmp) / "backup.dump"
            with self.assertRaisesRegex(module.BackupRefused, "pg_dump failed"):
                module.create_verified_backup(
                    runtime_database_url=RUNTIME_URL, output=output,
                    environ={"JOBRADAR_RUNTIME_DATABASE_URL": RUNTIME_URL},
                )
            self.assertFalse(output.exists())
            self.assertEqual(list(Path(tmp).glob("*.partial")), [])

    def test_zero_byte_dump_is_removed_and_refused(self):
        def fake_run(command, **kwargs):
            return subprocess.CompletedProcess(command, 0, "", "")

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
                module.subprocess, "run", side_effect=fake_run):
            output = Path(tmp) / "backup.dump"
            with self.assertRaisesRegex(module.BackupRefused, "non-empty"):
                module.create_verified_backup(
                    runtime_database_url=RUNTIME_URL, output=output,
                    environ={"JOBRADAR_RUNTIME_DATABASE_URL": RUNTIME_URL},
                )
            self.assertFalse(output.exists())
            self.assertEqual(list(Path(tmp).glob("*.partial")), [])

    def test_diagnostics_redact_runtime_password(self):
        target = module.host_backup_target(RUNTIME_URL)
        self.assertNotIn("secret/value", module.redact_diagnostic(
            "could not connect using secret/value", target))
        self.assertIn("<redacted>", module.redact_diagnostic(
            "could not connect using secret/value", target))


if __name__ == "__main__":
    unittest.main()
