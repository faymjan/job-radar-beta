#!/usr/bin/env python3
"""Focused V4 canonical create/repoint release contract tests."""

from __future__ import annotations

import os
import hashlib
import json
import sqlite3
import sys
import unittest


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT + "/app")

import store  # noqa: E402
from v4_canonical_resolution_release import (  # noqa: E402
    CREATE_NEW_CANONICAL,
    REPOINT_INTERNAL_TOKEN,
    V4CanonicalReleaseError,
    _execute,
    apply_release_plan,
    apply_release_plan_in_transaction,
    build_release_plan,
    build_v4_manifest,
)


DECISION_SHA = "7b0bf98d122157c80e46da682e6e863060e490bfaf00e4e475a6fe5a020c7764"
ORIGINAL_SHA = "e7106c1eff8ad08feb26da4a0b452b4a8b58e1fa5f4f00386332c2e83e424bcf"


def _backup_manifest():
    return {
        "path": "/secure/backups/jobradar-pre-v4.dump",
        "sha256": "a" * 64,
        "pg_dump_exit": 0,
        "dump_exists": True,
        "dump_size_gt_0": True,
        "pg_restore_list": True,
        "toc_gt_0": True,
        "restore_proof": True,
    }


class _PostgresFacadeProbe:
    """Exercise the production qmark facade path without a live database."""

    backend = "postgresql"

    def __init__(self):
        self.received_sql = ""
        self.compiled_sql = ""
        self.received_params = ()

    def _compile(self, sql):
        self.compiled_sql = str(sql).replace("?", "%s")
        return self.compiled_sql

    def execute(self, sql, params=()):
        self.received_sql = str(sql)
        self.received_params = tuple(params or ())
        self._compile(sql)
        return object()


class V4CanonicalResolutionReleaseTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys=ON")
        self.connection.executescript(
            """
            CREATE TABLE employer_entities(
              employer_id TEXT PRIMARY KEY,
              canonical_name TEXT NOT NULL,
              entity_type TEXT NOT NULL DEFAULT 'OTHER',
              employer_status TEXT NOT NULL DEFAULT 'ACTIVE',
              mapping_status TEXT NOT NULL DEFAULT 'MAPPED',
              created_at TEXT NOT NULL DEFAULT '',
              updated_at TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE employer_aliases(
              alias_id TEXT PRIMARY KEY,
              employer_id TEXT NOT NULL REFERENCES employer_entities(employer_id),
              alias_name TEXT NOT NULL,
              alias_type TEXT NOT NULL DEFAULT 'SOURCE_NAME',
              normalized_alias TEXT NOT NULL,
              confidence REAL NOT NULL DEFAULT 1,
              evidence TEXT NOT NULL DEFAULT '{}',
              mapping_status TEXT NOT NULL DEFAULT 'VERIFIED',
              created_at TEXT NOT NULL DEFAULT '',
              UNIQUE(employer_id,normalized_alias)
            );
            CREATE TABLE company_field_evidence(
              evidence_id TEXT PRIMARY KEY,
              company_key TEXT NOT NULL REFERENCES employer_entities(employer_id),
              field_name TEXT NOT NULL,
              field_value TEXT NOT NULL,
              source_type TEXT NOT NULL,
              source_ref TEXT NOT NULL,
              confidence REAL NOT NULL,
              verification_status TEXT NOT NULL,
              verified_at TEXT NOT NULL,
              rule_version TEXT NOT NULL,
              created_at TEXT NOT NULL,
              UNIQUE(company_key,field_name,rule_version)
            );
            CREATE TABLE company_organization_review_batches(
              review_batch_id TEXT PRIMARY KEY,
              batch_type TEXT NOT NULL,
              batch_status TEXT NOT NULL,
              input_manifest TEXT NOT NULL,
              input_manifest_sha256 TEXT NOT NULL,
              expected_entity_count INTEGER NOT NULL,
              expected_job_count INTEGER NOT NULL,
              approved_by TEXT,
              approved_at TEXT,
              backup_path TEXT,
              backup_sha256 TEXT,
              rollback_status TEXT NOT NULL,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE company_organization_change_history(
              change_id TEXT PRIMARY KEY,
              change_order INTEGER UNIQUE,
              review_batch_id TEXT NOT NULL,
              table_name TEXT NOT NULL,
              record_key TEXT NOT NULL,
              operation TEXT NOT NULL,
              before_json TEXT NOT NULL,
              after_json TEXT NOT NULL,
              idempotency_key TEXT NOT NULL UNIQUE,
              created_at TEXT NOT NULL
            );
            CREATE TABLE raw_job_source_record(
              raw_record_id TEXT PRIMARY KEY,
              source_id TEXT NOT NULL,
              batch_id TEXT,
              row_number INTEGER,
              raw_company_name TEXT,
              content_hash TEXT NOT NULL
            );
            CREATE TABLE fusion_canonical_jobs(
              canonical_job_id TEXT PRIMARY KEY,
              canonical_employer_id TEXT,
              production_job_id TEXT,
              canonical_title TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL DEFAULT '',
              updated_at TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE fusion_source_job_record(
              source_record_id TEXT PRIMARY KEY,
              raw_record_id TEXT NOT NULL REFERENCES raw_job_source_record(raw_record_id),
              source_id TEXT NOT NULL,
              canonical_job_id TEXT REFERENCES fusion_canonical_jobs(canonical_job_id),
              content_hash TEXT NOT NULL
            );
            CREATE TABLE source_record_current_identities(
              source_id TEXT NOT NULL,
              source_record_key TEXT NOT NULL,
              incoming_job_id TEXT NOT NULL,
              canonical_job_id TEXT NOT NULL,
              content_hash TEXT NOT NULL,
              raw_json TEXT NOT NULL DEFAULT '{}',
              PRIMARY KEY(source_id,source_record_key)
            );
            CREATE TABLE job_source_records(
              source_id TEXT NOT NULL,
              job_id TEXT NOT NULL,
              source_record_key TEXT NOT NULL,
              content_hash TEXT NOT NULL,
              raw_json TEXT NOT NULL DEFAULT '{}',
              company TEXT NOT NULL,
              position TEXT NOT NULL,
              import_batch_id TEXT,
              source_row_number INTEGER,
              PRIMARY KEY(source_id,source_record_key)
            );
            CREATE TABLE job_source_occurrences(
              source_id TEXT NOT NULL,
              source_job_key TEXT NOT NULL,
              job_id TEXT NOT NULL,
              active INTEGER NOT NULL DEFAULT 1,
              PRIMARY KEY(source_id,source_job_key)
            );
            CREATE TABLE job_subject_assignments(
              assignment_id TEXT PRIMARY KEY,
              canonical_employer_id TEXT NOT NULL REFERENCES employer_entities(employer_id),
              recruiting_organization_id TEXT,
              job_display_subject TEXT NOT NULL,
              raw_source_name TEXT NOT NULL,
              raw_record_id TEXT,
              source_record_id TEXT,
              fusion_canonical_job_id TEXT,
              canonical_job_id TEXT NOT NULL,
              root_job_id TEXT NOT NULL,
              review_id TEXT NOT NULL,
              review_batch_id TEXT NOT NULL,
              assignment_status TEXT NOT NULL DEFAULT 'CONFIRMED',
              idempotency_key TEXT NOT NULL UNIQUE,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE governance_facts(
              fact_id TEXT PRIMARY KEY,
              subject_type TEXT NOT NULL,
              subject_id TEXT NOT NULL,
              field_name TEXT NOT NULL,
              normalized_value TEXT NOT NULL DEFAULT '',
              display_value TEXT NOT NULL DEFAULT '',
              status TEXT NOT NULL DEFAULT 'PENDING_REVIEW',
              decision TEXT NOT NULL DEFAULT '',
              source_type TEXT NOT NULL DEFAULT '',
              source_ref TEXT NOT NULL DEFAULT '',
              evidence_hash TEXT NOT NULL DEFAULT '',
              evidence_json TEXT NOT NULL DEFAULT '{}',
              rule_version TEXT NOT NULL DEFAULT '',
              version INTEGER NOT NULL DEFAULT 1,
              last_verified_at TEXT,
              created_at TEXT NOT NULL DEFAULT '',
              updated_at TEXT NOT NULL DEFAULT ''
            );
            """
        )
        self._seed_existing_employers()
        self.manifest = build_v4_manifest(
            self._decisions(), decision_sha256=DECISION_SHA, original_sha256=ORIGINAL_SHA)
        self._seed_lineage()
        self._seed_opaque_repoint_assignments()
        self.connection.commit()

    def tearDown(self):
        self.connection.close()

    def _seed_existing_employers(self):
        self.connection.executemany(
            """INSERT INTO employer_entities(
                 employer_id,canonical_name,entity_type,employer_status,mapping_status,
                 created_at,updated_at) VALUES(?,?,?,?,?,?,?)""",
            [
                ("co_old_one", "optb3AlZax", "OTHER", "ACTIVE", "MAPPED", "old", "old"),
                ("co_old_two", "optnflxyu3", "OTHER", "ACTIVE", "MAPPED", "old", "old"),
                ("co_target_one", "Verified Employer One", "OTHER", "ACTIVE", "MAPPED", "old", "old"),
                ("co_target_two", "Verified Employer Two", "OTHER", "ACTIVE", "MAPPED", "old", "old"),
                ("co_unrelated", "Unrelated Employer", "OTHER", "ACTIVE", "MAPPED", "old", "old"),
            ],
        )

    def _decisions(self):
        rows = []
        for index in range(18):
            rows.append(self._decision(
                index=index,
                root=f"j_create_{index:02d}",
                action=CREATE_NEW_CANONICAL,
                name=f"New Employer {index:02d}",
            ))
        rows.extend([
            self._decision(
                index=18, root="j_repoint_one", action=REPOINT_INTERNAL_TOKEN,
                name="Verified Employer One", reuse="co_target_one", old="co_old_one",
            ),
            self._decision(
                index=19, root="j_repoint_two", action=REPOINT_INTERNAL_TOKEN,
                name="Verified Employer Two", reuse="co_target_two", old="co_old_two",
            ),
        ])
        return rows

    @staticmethod
    def _decision(index, root, action, name, reuse="", old=""):
        return {
            "stable_root_job_id": root,
            "semantic_status": "CONFIRMED",
            "final_action": action,
            "final_canonical_name": name,
            "reuse_canonical_id": reuse,
            "old_internal_token_canonical_id": old,
            "canonical_scope": "LEGAL_OR_OPERATING_EMPLOYER",
            "decision_reason": "Verified V4 decision",
            "employer_evidence_text": f"{name} recruiting evidence",
            "evidence_source": "PAGE_TITLE_OR_META",
            "source_url": f"https://example.test/{index}",
            "source_id": f"source_{index:02d}",
            "source_job_key": f"source_{index:02d}:job_{index:02d}",
            "source_record_key": f"source_record_key:record_{index:02d}",
            "content_hash": f"{index + 1:064x}",
            "ready_after_write_gates": "YES_AFTER_STANDARD_WRITE_GATES",
            "further_webgpt_review_required": "NO",
        }

    def _seed_lineage(self):
        for index, row in enumerate(self.manifest["decision_rows"]):
            raw = f"raw_{index:02d}"
            source_record = f"source_record_{index:02d}"
            canonical = f"canonical_job_{index:02d}"
            self.connection.execute(
                "INSERT INTO raw_job_source_record VALUES(?,?,?,?,?,?)",
                (raw, row["source_id"], f"batch_{index:02d}", index + 1,
                 f"optToken{index:06d}", hashlib.sha256(
                     f"raw:{row['content_hash']}".encode()).hexdigest()),
            )
            self.connection.execute(
                """INSERT INTO fusion_canonical_jobs(
                     canonical_job_id,canonical_employer_id,production_job_id,canonical_title,
                     created_at,updated_at) VALUES(?,?,?,?,?,?)""",
                (canonical,
                 row["old_internal_token_canonical_id"] or "co_old_one",
                 row["stable_root_job_id"], "Title", "now", "now"),
            )
            self.connection.execute(
                "INSERT INTO fusion_source_job_record VALUES(?,?,?,?,?)",
                (source_record, raw, row["source_id"], canonical, row["content_hash"]),
            )
            self.connection.execute(
                "INSERT INTO source_record_current_identities VALUES(?,?,?,?,?,?)",
                (row["source_id"], row["source_record_key"], f"incoming_{index}",
                 row["stable_root_job_id"], hashlib.sha256(
                     f"current:{row['content_hash']}".encode()).hexdigest(), json.dumps({
                     "source_record_key": row["source_record_key"],
                     "source_job_key": f"{row['source_id']}:business:{index:02d}",
                     "job_id": row["stable_root_job_id"],
                 }, sort_keys=True)),
            )
            self.connection.execute(
                "INSERT INTO job_source_records VALUES(?,?,?,?,?,?,?,?,?)",
                (row["source_id"], row["stable_root_job_id"], row["source_record_key"],
                 row["content_hash"], "{}", f"optToken{index:06d}", "Title",
                 f"batch_{index:02d}", index + 1),
            )
            self.connection.execute(
                "INSERT INTO job_source_occurrences VALUES(?,?,?,1)",
                (row["source_id"], row["source_job_key"], row["stable_root_job_id"]),
            )

    def _seed_opaque_repoint_assignments(self):
        for index, row in enumerate(self.manifest["decision_rows"]):
            if row["final_action"] != REPOINT_INTERNAL_TOKEN:
                continue
            canonical = f"canonical_job_{index:02d}"
            self.connection.execute(
                """INSERT INTO job_subject_assignments(
                     assignment_id,canonical_employer_id,recruiting_organization_id,
                     job_display_subject,raw_source_name,raw_record_id,source_record_id,
                     fusion_canonical_job_id,canonical_job_id,root_job_id,review_id,
                     review_batch_id,assignment_status,idempotency_key,created_at,updated_at)
                   VALUES(?,?,NULL,?,?,?,?,?,?,?,?,?,'CONFIRMED',?,?,?)""",
                (f"old_assignment_{index}", row["old_internal_token_canonical_id"],
                 f"optToken{index:06d}", f"optToken{index:06d}", f"raw_{index:02d}",
                 f"source_record_{index:02d}", canonical, canonical,
                 row["stable_root_job_id"], "old-review", "old-batch",
                 f"old-idempotency-{index}", "old", "old"),
            )

    def _entry(self, root):
        return next(item for item in build_release_plan(self.connection, self.manifest)["entries"]
                    if item["root_job_id"] == root)

    def test_manifest_rejects_duplicate_root(self):
        rows = self._decisions()
        rows[-1] = dict(rows[-1], stable_root_job_id=rows[0]["stable_root_job_id"])
        with self.assertRaisesRegex(V4CanonicalReleaseError, "ROOTS_NOT_UNIQUE"):
            build_v4_manifest(rows, decision_sha256=DECISION_SHA, original_sha256=ORIGINAL_SHA)

    def test_manifest_accepts_url_anchored_evidence_without_copied_snippet(self):
        rows = self._decisions()
        rows[4] = dict(
            rows[4],
            final_canonical_name="Boston Consulting Group",
            canonical_scope="GLOBAL_BRAND_EMPLOYER",
            employer_evidence_text="",
            evidence_source="JSONLD_HIRING_ORGANIZATION",
            source_url="https://careers.example.test/global/job/52752",
        )

        manifest = build_v4_manifest(
            rows, decision_sha256=DECISION_SHA, original_sha256=ORIGINAL_SHA)

        bcg = next(row for row in manifest["decision_rows"]
                   if row["final_canonical_name"] == "Boston Consulting Group")
        self.assertEqual(bcg["canonical_scope"], "GLOBAL_BRAND_EMPLOYER")
        self.assertEqual(bcg["employer_evidence_text"], "")
        self.assertTrue(bcg["source_url"])

    def test_manifest_rejects_decision_without_text_or_url_evidence_anchor(self):
        rows = self._decisions()
        rows[4] = dict(rows[4], employer_evidence_text="", source_url="")

        with self.assertRaisesRegex(
                V4CanonicalReleaseError, "EVIDENCE_ANCHOR_MISSING"):
            build_v4_manifest(
                rows, decision_sha256=DECISION_SHA, original_sha256=ORIGINAL_SHA)

    def test_opt_existing_canonical_does_not_block_repoint(self):
        entry = self._entry("j_repoint_one")
        self.assertEqual(entry["status"], "READY")
        self.assertEqual(entry["precedence"]["valid_different"], [])
        self.assertEqual([row["canonical_employer_id"] for row in entry["precedence"]["invalid_old"]],
                         ["co_old_one"])
        self.assertEqual(entry["revoke_assignment_ids"], ["old_assignment_18"])

    def test_invalid_fusion_fallback_is_overridden_without_deleting_history(self):
        self.connection.execute(
            "DELETE FROM job_subject_assignments WHERE root_job_id='j_repoint_one'"
        )
        self.connection.commit()

        entry = self._entry("j_repoint_one")

        self.assertEqual(entry["status"], "READY")
        self.assertEqual(entry["revoke_assignment_ids"], [])
        self.assertEqual(
            [row["canonical_employer_id"] for row in entry["precedence"]["invalid_old"]],
            ["co_old_one"],
        )
        self.assertEqual(
            entry["precedence"]["invalid_old"][0]["assignment_source"],
            "FUSION_FALLBACK",
        )

    def test_valid_human_existing_canonical_still_has_precedence(self):
        self.connection.execute(
            """INSERT INTO employer_entities(
                 employer_id,canonical_name,entity_type,employer_status,mapping_status,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?)""",
            ("co_human", "Human Existing Employer", "OTHER", "ACTIVE", "MAPPED", "now", "now"),
        )
        self.connection.execute(
            """INSERT INTO job_subject_assignments(
                 assignment_id,canonical_employer_id,recruiting_organization_id,
                 job_display_subject,raw_source_name,raw_record_id,source_record_id,
                 fusion_canonical_job_id,canonical_job_id,root_job_id,review_id,
                 review_batch_id,assignment_status,idempotency_key,created_at,updated_at)
               VALUES(?,?,NULL,?,?,?,?,?,?,?,?,?,'CONFIRMED',?,?,?)""",
            ("human_existing_assignment", "co_human", "Human Existing Employer", "source",
             "raw_00", "source_record_00", "canonical_job_00", "canonical_job_00",
             "j_create_00", "human-review", "human-batch", "human-idempotency", "now", "now"),
        )
        self.connection.commit()

        plan = build_release_plan(self.connection, self.manifest)

        entry = next(item for item in plan["entries"] if item["root_job_id"] == "j_create_00")
        self.assertEqual(entry["status"], "BLOCKED")
        self.assertIn("VALID_EXISTING_CANONICAL_PRECEDENCE", entry["blockers"])

    def test_source_lineage_content_hash_mismatch_fails_closed(self):
        self.connection.execute(
            "UPDATE job_source_records SET content_hash=? WHERE source_id=?",
            ("f" * 64, "source_01"),
        )
        self.connection.commit()

        entry = self._entry("j_create_01")

        self.assertEqual(entry["status"], "BLOCKED")
        self.assertIn("FROZEN_SOURCE_RECORD_NOT_UNIQUE", entry["blockers"])

    def test_current_identity_hash_drift_preserves_frozen_source_anchor(self):
        entry = self._entry("j_create_03")

        self.assertEqual(entry["status"], "READY")
        self.assertNotEqual(
            entry["lineage"]["identity_content_hash"],
            entry["lineage"]["decision_content_hash"],
        )
        self.assertEqual(entry["lineage"]["source_content_hash"],
                         entry["lineage"]["decision_content_hash"])

    def test_metadata_business_key_does_not_replace_active_occurrence_key(self):
        entry = self._entry("j_create_03")

        self.assertEqual(entry["status"], "READY")
        self.assertNotEqual(
            entry["lineage"]["identity_metadata_source_job_key"],
            entry["decision"]["source_job_key"],
        )

    def test_source_job_key_must_match_current_production_occurrence(self):
        self.connection.execute(
            "UPDATE job_source_occurrences SET source_job_key=? WHERE source_id=? AND source_job_key=?",
            ("unexpected-source-key", "source_04", "source_04:job_04"),
        )
        self.connection.commit()

        entry = self._entry("j_create_04")

        self.assertEqual(entry["status"], "BLOCKED")
        self.assertIn("SOURCE_JOB_KEY_NOT_CURRENT", entry["blockers"])

    def test_inactive_source_job_key_fails_closed(self):
        self.connection.execute(
            "UPDATE job_source_occurrences SET active=0 WHERE source_id=? AND source_job_key=?",
            ("source_04", "source_04:job_04"),
        )
        self.connection.commit()

        entry = self._entry("j_create_04")

        self.assertEqual(entry["status"], "BLOCKED")
        self.assertIn("SOURCE_JOB_KEY_NOT_ACTIVE", entry["blockers"])

    def test_raw_source_metadata_must_reproduce_stored_source_record_key(self):
        self.connection.execute(
            "UPDATE source_record_current_identities SET raw_json=? "
            "WHERE source_id=? AND source_record_key=?",
            (json.dumps({"source_job_key": "source_05:job_05"}),
             "source_05", "source_record_key:record_05"),
        )
        self.connection.commit()

        entry = self._entry("j_create_05")

        self.assertEqual(entry["status"], "BLOCKED")
        self.assertIn("SOURCE_RECORD_KEY_METADATA_MISMATCH", entry["blockers"])

    def test_conflicting_confirmed_governance_fact_fails_closed(self):
        self.connection.execute(
            """INSERT INTO governance_facts(
                 fact_id,subject_type,subject_id,field_name,normalized_value,display_value,
                 status,decision,source_type,source_ref,evidence_hash,evidence_json,
                 rule_version,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            ("fact-conflict", "job", "j_create_02", "company_name", "Other Employer",
             "Other Employer", "CONFIRMED", "REUSE_EXISTING_GOVERNANCE", "external",
             "source", "hash", "{}", "v1", "now", "now"),
        )
        self.connection.commit()

        entry = self._entry("j_create_02")

        self.assertEqual(entry["status"], "BLOCKED")
        self.assertIn("CONFIRMED_GOVERNANCE_FACT_CONFLICT", entry["blockers"])

    def test_target_company_confirmed_name_conflict_fails_closed(self):
        self.connection.execute(
            """INSERT INTO governance_facts(
                 fact_id,subject_type,subject_id,field_name,normalized_value,display_value,
                 status,decision,source_type,source_ref,evidence_hash,evidence_json,
                 rule_version,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            ("fact-target-conflict", "company", "co_target_one", "company_name",
             "Different Employer", "Different Employer", "CONFIRMED",
             "REUSE_EXISTING_GOVERNANCE", "external", "source", "hash", "{}", "v1",
             "now", "now"),
        )
        self.connection.commit()

        entry = self._entry("j_repoint_one")

        self.assertEqual(entry["status"], "BLOCKED")
        self.assertIn("CONFIRMED_GOVERNANCE_FACT_CONFLICT", entry["blockers"])

    def test_create_plan_uses_existing_company_key_contract(self):
        entry = self._entry("j_create_03")

        self.assertEqual(entry["status"], "READY")
        self.assertEqual(entry["entity_action"], "CREATE_NEW_CANONICAL")
        self.assertEqual(entry["target_employer_id"], store.company_key("New Employer 03"))

    def test_apply_is_root_scoped_audited_and_idempotent(self):
        before_fusion = self.connection.execute(
            "SELECT canonical_employer_id FROM fusion_canonical_jobs WHERE canonical_job_id='canonical_job_00'"
        ).fetchone()[0]
        self.connection.execute(
            """INSERT INTO governance_facts(
                 fact_id,subject_type,subject_id,field_name,normalized_value,display_value,
                 status,decision,source_type,source_ref,evidence_hash,evidence_json,
                 rule_version,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            ("fact-unrelated", "company", "co_unrelated", "industry", "technology",
             "technology", "CONFIRMED", "REUSE_EXISTING_GOVERNANCE", "external",
             "source", "hash", "{}", "v1", "now", "now"),
        )
        self.connection.commit()
        plan = build_release_plan(self.connection, self.manifest)
        self.assertEqual(plan["status"], "READY")

        result = apply_release_plan(
            self.connection, self.manifest, plan,
            expected_plan_sha256=plan["plan_sha256"], approved_by="release-approver",
            backup_manifest=_backup_manifest(),
        )

        self.assertEqual(result["mode"], "APPLIED")
        self.assertEqual(result["entities_created"], 18)
        self.assertEqual(result["aliases_created"], 18)
        self.assertEqual(result["evidence_created"], 20)
        self.assertEqual(result["assignments_created"], 20)
        self.assertEqual(result["assignments_revoked"], 2)
        self.assertEqual(self.connection.execute(
            "SELECT canonical_name FROM employer_entities WHERE employer_id='co_old_one'"
        ).fetchone()[0], "optb3AlZax")
        self.assertEqual(self.connection.execute(
            "SELECT assignment_status FROM job_subject_assignments WHERE assignment_id='old_assignment_18'"
        ).fetchone()[0], "REVOKED")
        current = self.connection.execute(
            """SELECT canonical_employer_id FROM job_subject_assignments
                 WHERE root_job_id='j_repoint_one' AND assignment_status='CONFIRMED'"""
        ).fetchall()
        self.assertEqual([row[0] for row in current], ["co_target_one"])
        self.assertEqual(self.connection.execute(
            "SELECT canonical_employer_id FROM fusion_canonical_jobs WHERE canonical_job_id='canonical_job_00'"
        ).fetchone()[0], before_fusion)
        self.assertEqual(self.connection.execute(
            "SELECT status FROM governance_facts WHERE fact_id='fact-unrelated'"
        ).fetchone()[0], "CONFIRMED")
        self.assertEqual(self.connection.execute(
            "SELECT COUNT(*) FROM company_organization_change_history"
        ).fetchone()[0], 78)

        second = apply_release_plan(
            self.connection, self.manifest, plan,
            expected_plan_sha256=plan["plan_sha256"], approved_by="release-approver",
            backup_manifest=_backup_manifest(),
        )
        self.assertEqual(second["mode"], "IDEMPOTENT_NOOP")
        self.assertEqual(self.connection.execute(
            "SELECT COUNT(*) FROM employer_entities"
        ).fetchone()[0], 23)

    def test_in_transaction_apply_does_not_commit_outer_release(self):
        plan = build_release_plan(self.connection, self.manifest)
        self.assertEqual(plan["status"], "READY")

        self.connection.execute("BEGIN IMMEDIATE")
        result = apply_release_plan_in_transaction(
            self.connection, self.manifest, plan,
            expected_plan_sha256=plan["plan_sha256"], approved_by="release-approver",
            backup_manifest=_backup_manifest(),
        )
        self.assertEqual(result["mode"], "APPLIED")
        self.assertEqual(self.connection.execute(
            "SELECT COUNT(*) FROM company_organization_review_batches"
        ).fetchone()[0], 1)
        self.connection.rollback()

        self.assertEqual(self.connection.execute(
            "SELECT COUNT(*) FROM company_organization_review_batches"
        ).fetchone()[0], 0)

    def test_postgresql_facade_compiles_qmarks_exactly_once(self):
        connection = _PostgresFacadeProbe()

        _execute(
            connection,
            "SELECT employer_id FROM employer_entities WHERE employer_id=?",
            ("co_target_one",),
        )

        self.assertEqual(
            connection.received_sql,
            "SELECT employer_id FROM employer_entities WHERE employer_id=?",
        )
        self.assertEqual(
            connection.compiled_sql,
            "SELECT employer_id FROM employer_entities WHERE employer_id=%s",
        )
        self.assertEqual(connection.received_params, ("co_target_one",))


if __name__ == "__main__":
    unittest.main()
