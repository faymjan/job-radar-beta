#!/usr/bin/env python3
"""Safety and portability contracts for the one-user profile transfer."""

import copy
import hashlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "transfer_user_profile.py"
SPEC = importlib.util.spec_from_file_location("transfer_user_profile", SCRIPT)
transfer = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
SPEC.loader.exec_module(transfer)


def sample_profile():
    result = {field: None for field in transfer.PROFILE_PORTABLE_COLUMNS}
    result.update({
        "grad_year": 2027,
        "degree": "master",
        "experiences": ["JobRadar project"],
        "languages": {"English": "CET-6"},
        "intent_positions": ["AI product manager"],
        "intent_industries": ["AI"],
        "intent_cities": ["Shanghai"],
        "excluded_positions": [],
        "pref_weights": {},
        "graduation_status": "CURRENT_STUDENT",
        "expected_graduation_date": "2027-06-30",
        "graduation_date_source": "user_confirmed",
        "graduation_date_confidence": 1,
        "graduation_cohort_year": 2027,
        "value_priorities": ["growth", "income", "freedom", "stability"],
    })
    return result


class TransferProfileTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="profile-transfer-test-", dir="/tmp"))

    def tearDown(self):
        shutil.rmtree(self.temp, ignore_errors=True)

    def make_snapshot(self):
        snapshot = self.temp / "snapshot"
        snapshot.mkdir(mode=0o700)
        profile = {
            "profile": sample_profile(),
            "source_metadata": {
                "profile_version": 9,
                "preference_version": 1,
                "updated_at": "2026-08-05T20:43:15+08:00",
            },
        }
        related = {"user_recommendation_preferences": []}
        schema = {
            "schema_version": transfer.EXPECTED_SCHEMA_VERSION,
            "tables": {},
            "sha256": transfer.sha256_value({}),
        }
        manifest = {
            "format": "jobradar-portable-profile",
            "format_version": transfer.FORMAT_VERSION,
            "exported_at": "2026-08-14T00:00:00Z",
            "source": {
                "database": "jobradar_local",
                "email": transfer.TARGET_EMAIL,
                "account_status": "active",
                "user_reference_sha256": "0" * 64,
            },
            "schema": schema,
            "record_counts": {
                "user_profiles": 1,
                "user_recommendation_preferences": 0,
            },
            "included_tables": {},
            "excluded_tables": transfer.EXCLUDED_RELATED_TABLES,
            "attachments": {
                "status": "NOT_PRESENT", "resume_record_count": 0,
                "local_paths_included": 0, "file_content_included": 0,
            },
            "security": {
                "auth_fields_included": 0,
                "role_fields_included": 0,
                "session_token_fields_included": 0,
                "source_user_id_required_for_import": False,
            },
            "content_sha256": transfer.sha256_value({
                "profile": profile, "related": related,
            }),
        }
        payloads = {
            "manifest.json": manifest,
            "profile.json": profile,
            "related_records.json": related,
        }
        for name, value in payloads.items():
            (snapshot / name).write_text(
                json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
        checksums = []
        for name in sorted(payloads):
            checksums.append(f"{transfer.file_sha256(snapshot / name)}  {name}")
        (snapshot / "checksums.sha256").write_text(
            "\n".join(checksums) + "\n", encoding="ascii",
        )
        return snapshot

    def test_snapshot_is_portable_and_contains_no_auth_fields(self):
        snapshot = transfer.load_snapshot(self.make_snapshot())
        serializable = dict(snapshot)
        serializable["dir"] = str(serializable["dir"])
        serialized = json.dumps(serializable, ensure_ascii=False)
        self.assertNotIn("pwd_hash", serialized)
        self.assertNotIn("pwd_salt", serialized)
        self.assertNotIn("pwd_hash", serialized)
        self.assertNotIn("pwd_salt", serialized)
        self.assertNotIn("session_id", serialized)
        self.assertNotIn("access_token", serialized)
        self.assertNotIn("user_id\"", serialized)
        self.assertEqual(snapshot["profile"]["profile"]["grad_year"], 2027)

    def test_checksum_tampering_fails_closed(self):
        snapshot = self.make_snapshot()
        with (snapshot / "profile.json").open("a", encoding="utf-8") as handle:
            handle.write(" ")
        with self.assertRaisesRegex(transfer.TransferRefused, "checksum mismatch"):
            transfer.load_snapshot(snapshot)

    def test_unknown_profile_field_fails_closed(self):
        snapshot = self.make_snapshot()
        profile_path = snapshot / "profile.json"
        payload = json.loads(profile_path.read_text(encoding="utf-8"))
        payload["profile"]["role"] = "superadmin"
        profile_path.write_text(json.dumps(payload), encoding="utf-8")
        manifest_path = snapshot / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["content_sha256"] = transfer.sha256_value({
            "profile": payload,
            "related": json.loads((snapshot / "related_records.json").read_text()),
        })
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        lines = []
        for name in ("manifest.json", "profile.json", "related_records.json"):
            lines.append(f"{transfer.file_sha256(snapshot / name)}  {name}")
        (snapshot / "checksums.sha256").write_text("\n".join(sorted(lines)) + "\n")
        with self.assertRaisesRegex(transfer.TransferRefused, "keys mismatch"):
            transfer.load_snapshot(snapshot)

    def test_field_diff_is_noop_for_equal_profiles(self):
        profile = sample_profile()
        self.assertEqual(transfer.field_diff(copy.deepcopy(profile), profile), [])
        changed = copy.deepcopy(profile)
        changed["intent_cities"].append("Hangzhou")
        diff = transfer.field_diff(profile, changed)
        self.assertEqual([item["field"] for item in diff], ["intent_cities"])
        self.assertNotIn("Hangzhou", json.dumps(diff))

    def test_production_target_is_locked(self):
        transfer.require_database_target(
            "postgresql://deploy@127.0.0.1:15432/jobradar",
            transfer.PRODUCTION_TARGET,
            "production database",
        )
        with self.assertRaises(transfer.TransferRefused):
            transfer.require_database_target(
                "postgresql://deploy@127.0.0.1:5432/jobradar",
                transfer.PRODUCTION_TARGET,
                "production database",
            )

    def test_unreachable_production_fails_closed(self):
        with self.assertRaisesRegex(transfer.TransferRefused, "connection failed"):
            transfer.dry_run(
                "postgresql://deploy@127.0.0.1:15432/jobradar",
                transfer.TARGET_EMAIL,
                self.make_snapshot(),
            )

    def test_self_test_target_is_separate_from_production(self):
        self.assertNotEqual(transfer.SELF_TEST_TARGET, transfer.PRODUCTION_TARGET)
        transfer.require_database_target(
            "postgresql://faymeg@127.0.0.1:55441/jobradar_profile_transfer_test",
            transfer.target_for_mode("self-test"),
            "self-test database",
        )
        with self.assertRaises(transfer.TransferRefused):
            transfer.require_database_target(
                "postgresql://faymeg@127.0.0.1:55441/jobradar_profile_transfer_test",
                transfer.target_for_mode("production"),
                "production database",
            )

    def test_database_profile_values_canonicalizes_json(self):
        values = transfer.database_profile_values(sample_profile())
        self.assertEqual(values["intent_cities"], '["Shanghai"]')
        self.assertEqual(values["languages"], '{"English":"CET-6"}')
        self.assertNotIn("user_id", values)
        self.assertNotIn("profile_version", values)


if __name__ == "__main__":
    unittest.main()
