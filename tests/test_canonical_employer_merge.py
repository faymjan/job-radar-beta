#!/usr/bin/env python3
"""Fail-closed canonical employer merge/repoint contract tests."""

import json
import os
import sqlite3
import sys
import unittest


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT + "/app")

from canonical_employer_merge import (  # noqa: E402
    MergeContractError,
    _execute,
    apply_merge_plan,
    apply_merge_plan_in_transaction,
    build_merge_plan,
)


EVIDENCE = {
    "decision": "CONFIRMED",
    "canonical_equivalence_basis": "same legal entity; duplicate campaign label",
    "confidence": 1.0,
}


class _PostgresFacadeProbe:
    """Minimal project-facade stand-in for qmark compilation regression tests."""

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


class CanonicalEmployerMergeTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys=ON")
        self.connection.executescript(
            """
            CREATE TABLE employer_entities(
              employer_id TEXT PRIMARY KEY,
              canonical_name TEXT NOT NULL,
              english_name TEXT,
              official_domain TEXT,
              entity_type TEXT NOT NULL DEFAULT 'OTHER',
              ownership_type TEXT,
              parent_employer_id TEXT,
              industry TEXT,
              country TEXT,
              province TEXT,
              city TEXT,
              enterprise_nature TEXT,
              employer_status TEXT NOT NULL DEFAULT 'ACTIVE',
              mapping_status TEXT NOT NULL DEFAULT 'MAPPED',
              updated_at TEXT,
              FOREIGN KEY(parent_employer_id) REFERENCES employer_entities(employer_id)
            );
            CREATE TABLE employer_merge_evidence(
              evidence_id TEXT PRIMARY KEY,
              source_employer_id TEXT NOT NULL,
              target_employer_id TEXT NOT NULL,
              confidence REAL NOT NULL DEFAULT 0,
              evidence TEXT NOT NULL DEFAULT '{}',
              decision TEXT NOT NULL DEFAULT 'PENDING_REVIEW',
              reviewed_by TEXT,
              reviewed_at TEXT,
              created_at TEXT NOT NULL
            );
            CREATE TABLE jobs(
              job_id TEXT PRIMARY KEY,
              employer_id TEXT NOT NULL,
              title TEXT,
              FOREIGN KEY(employer_id) REFERENCES employer_entities(employer_id)
            );
            CREATE TABLE employer_audience_migrations(
              employer_id TEXT NOT NULL,
              audience_scope TEXT NOT NULL,
              migration_state TEXT NOT NULL DEFAULT 'LEGACY_ONLY',
              PRIMARY KEY(employer_id, audience_scope),
              FOREIGN KEY(employer_id) REFERENCES employer_entities(employer_id)
            );
            CREATE TABLE governance_facts(
              fact_id TEXT PRIMARY KEY,
              subject_type TEXT NOT NULL,
              subject_id TEXT NOT NULL,
              field_name TEXT NOT NULL
            );
            CREATE TABLE raw_source_snapshot(
              snapshot_id TEXT PRIMARY KEY,
              raw_company_name TEXT NOT NULL,
              source_employer_id TEXT
            );
            """
        )
        self._insert_employers()

    def tearDown(self):
        self.connection.close()

    def _insert_employers(self, *, source_name="Same employer", target_name="Same employer"):
        self.connection.executemany(
            """INSERT INTO employer_entities(
               employer_id,canonical_name,entity_type,updated_at
             ) VALUES(?,?,?,?)""",
            [
                ("co_source", source_name, "OTHER", "2026-08-23T00:00:00Z"),
                ("co_target", target_name, "OTHER", "2026-08-23T00:00:00Z"),
            ],
        )
        self.connection.commit()

    def test_postgresql_facade_compiles_qmarks_exactly_once(self):
        connection = _PostgresFacadeProbe()

        _execute(
            connection,
            "SELECT employer_id FROM employer_entities WHERE employer_id=?",
            ("co_source",),
        )

        self.assertEqual(
            connection.received_sql,
            "SELECT employer_id FROM employer_entities WHERE employer_id=?",
        )
        self.assertEqual(
            connection.compiled_sql,
            "SELECT employer_id FROM employer_entities WHERE employer_id=%s",
        )
        self.assertEqual(connection.received_params, ("co_source",))

    def test_missing_and_same_ids_fail_closed(self):
        missing = build_merge_plan(
            self.connection, "co_missing", "co_target", evidence=EVIDENCE
        )
        self.assertEqual(missing["status"], "BLOCKED")
        self.assertIn("SOURCE_EMPLOYER_NOT_FOUND", missing["blockers"])

        same = build_merge_plan(
            self.connection, "co_target", "co_target", evidence=EVIDENCE
        )
        self.assertEqual(same["status"], "BLOCKED")
        self.assertIn("SOURCE_TARGET_MUST_DIFFER", same["blockers"])

    def test_missing_audit_schema_blocks_before_any_write(self):
        self.connection.execute("DROP TABLE employer_merge_evidence")
        self.connection.commit()

        plan = build_merge_plan(
            self.connection, "co_source", "co_target", evidence=EVIDENCE
        )
        self.assertEqual(plan["status"], "BLOCKED")
        self.assertIn("MERGE_EVIDENCE_TABLE_REQUIRED", plan["blockers"])

    def test_identity_metadata_difference_requires_explicit_review(self):
        self.connection.execute(
            "UPDATE employer_entities SET industry=? WHERE employer_id=?",
            ("金融", "co_source"),
        )
        self.connection.execute(
            "UPDATE employer_entities SET industry=? WHERE employer_id=?",
            ("科技", "co_target"),
        )
        self.connection.commit()

        blocked = build_merge_plan(
            self.connection, "co_source", "co_target", evidence=EVIDENCE
        )
        self.assertEqual(blocked["status"], "BLOCKED")
        self.assertIn("IDENTITY_METADATA_DIFFERENCE", blocked["blockers"])

        reviewed = dict(EVIDENCE, identity_equivalence_confirmed=True)
        ready = build_merge_plan(
            self.connection, "co_source", "co_target", evidence=reviewed
        )
        self.assertEqual(ready["status"], "READY")
        self.assertIn(
            "IDENTITY_METADATA_DIFFERENCE_EXPLICITLY_REVIEWED",
            ready["warnings"],
        )

    def test_unique_fk_collision_blocks_repoint(self):
        self.connection.executemany(
            "INSERT INTO employer_audience_migrations(employer_id,audience_scope) VALUES(?,?)",
            [("co_source", "FRESH"), ("co_target", "FRESH")],
        )
        self.connection.commit()

        plan = build_merge_plan(
            self.connection, "co_source", "co_target", evidence=EVIDENCE
        )
        self.assertEqual(plan["status"], "BLOCKED")
        self.assertIn("REFERENCES_REQUIRE_REPOINT", plan["blockers"])
        collision_refs = [
            ref for ref in plan["foreign_key_references"]
            if ref["table"] == "employer_audience_migrations"
        ]
        self.assertEqual(len(collision_refs), 1)
        self.assertEqual(len(collision_refs[0]["unique_collisions"]), 1)

    def test_non_fk_and_governance_subject_references_block(self):
        self.connection.execute(
            "INSERT INTO governance_facts VALUES(?,?,?,?)",
            ("fact-1", "company", "co_source", "industry"),
        )
        self.connection.execute(
            "INSERT INTO raw_source_snapshot VALUES(?,?,?)",
            ("snapshot-1", "raw source name", "co_source"),
        )
        self.connection.commit()

        plan = build_merge_plan(
            self.connection, "co_source", "co_target", evidence=EVIDENCE
        )
        self.assertEqual(plan["status"], "BLOCKED")
        self.assertIn("NON_FK_REFERENCE_REQUIRES_POLICY", plan["blockers"])
        self.assertIn("GOVERNANCE_SUBJECT_REPOINT_REQUIRES_POLICY", plan["blockers"])
        classifications = {
            (row["table"], row["column"]): row["classification"]
            for row in plan["non_fk_references"]
        }
        self.assertEqual(
            classifications[("governance_facts", "subject_id")],
            "GOVERNANCE_SUBJECT_REQUIRES_POLICY",
        )
        self.assertEqual(
            classifications[("raw_source_snapshot", "source_employer_id")],
            "NON_FK_REFERENCE_REQUIRES_POLICY",
        )

    def test_apply_repoints_fk_retires_source_and_preserves_audit_identity(self):
        self.connection.executemany(
            "INSERT INTO jobs(job_id,employer_id,title) VALUES(?,?,?)",
            [("job-1", "co_source", "A"), ("job-2", "co_source", "B")],
        )
        self.connection.execute(
            "INSERT INTO raw_source_snapshot VALUES(?,?,?)",
            ("snapshot-1", "raw source name", None),
        )
        self.connection.commit()

        plan = build_merge_plan(
            self.connection, "co_source", "co_target", evidence=EVIDENCE
        )
        self.assertEqual(plan["status"], "READY")
        result = apply_merge_plan(
            self.connection,
            plan,
            expected_plan_sha256=plan["plan_sha256"],
            approved_by="merge-reviewer",
        )
        self.assertEqual(result["status"], "APPLIED")
        self.assertEqual(result["planned_repoints"], 2)

        self.assertEqual(
            [row[0] for row in self.connection.execute(
                "SELECT employer_id FROM jobs ORDER BY job_id"
            ).fetchall()],
            ["co_target", "co_target"],
        )
        source = self.connection.execute(
            "SELECT employer_status,mapping_status FROM employer_entities WHERE employer_id=?",
            ("co_source",),
        ).fetchone()
        self.assertEqual(tuple(source), ("MERGED", "MERGED"))
        raw = self.connection.execute(
            "SELECT raw_company_name,source_employer_id FROM raw_source_snapshot"
        ).fetchone()
        self.assertEqual(tuple(raw), ("raw source name", None))

        evidence = self.connection.execute(
            "SELECT source_employer_id,target_employer_id,decision,reviewed_by,evidence "
            "FROM employer_merge_evidence"
        ).fetchone()
        self.assertEqual(tuple(evidence[:4]), (
            "co_source", "co_target", "CONFIRMED", "merge-reviewer"
        ))
        self.assertEqual(json.loads(evidence[4])["plan_sha256"], plan["plan_sha256"])

    def test_in_transaction_apply_never_commits_or_rolls_back_caller_release(self):
        self.connection.execute(
            "INSERT INTO jobs(job_id,employer_id,title) VALUES(?,?,?)",
            ("job-transaction", "co_source", "A"),
        )
        self.connection.commit()
        plan = build_merge_plan(
            self.connection, "co_source", "co_target", evidence=EVIDENCE
        )
        self.assertEqual(plan["status"], "READY")

        self.connection.execute("BEGIN")
        result = apply_merge_plan_in_transaction(
            self.connection,
            plan,
            expected_plan_sha256=plan["plan_sha256"],
            approved_by="release-coordinator",
        )

        self.assertEqual(result["status"], "APPLIED")
        self.assertTrue(self.connection.in_transaction)
        self.assertEqual(
            self.connection.execute(
                "SELECT employer_id FROM jobs WHERE job_id='job-transaction'"
            ).fetchone()[0],
            "co_target",
        )
        self.connection.rollback()
        self.assertEqual(
            self.connection.execute(
                "SELECT employer_id FROM jobs WHERE job_id='job-transaction'"
            ).fetchone()[0],
            "co_source",
        )
        self.assertEqual(
            self.connection.execute("SELECT COUNT(*) FROM employer_merge_evidence").fetchone()[0],
            0,
        )

    def test_same_validated_plan_is_idempotent(self):
        self.connection.execute(
            "INSERT INTO jobs(job_id,employer_id,title) VALUES(?,?,?)",
            ("job-idempotent", "co_source", "A"),
        )
        self.connection.commit()
        plan = build_merge_plan(
            self.connection, "co_source", "co_target", evidence=EVIDENCE
        )

        first = apply_merge_plan(
            self.connection, plan, expected_plan_sha256=plan["plan_sha256"],
            approved_by="merge-reviewer",
        )
        second = apply_merge_plan(
            self.connection, plan, expected_plan_sha256=plan["plan_sha256"],
            approved_by="merge-reviewer",
        )

        self.assertEqual(first["status"], "APPLIED")
        self.assertEqual(second["mode"], "IDEMPOTENT_NOOP")
        self.assertEqual(second["database_write_count"], 0)
        self.assertEqual(
            self.connection.execute(
                "SELECT employer_id FROM jobs WHERE job_id='job-idempotent'"
            ).fetchone()[0],
            "co_target",
        )
        self.assertEqual(
            self.connection.execute("SELECT COUNT(*) FROM employer_merge_evidence").fetchone()[0],
            1,
        )

    def test_invalid_apply_inputs_and_plan_drift_do_not_write(self):
        self.connection.execute(
            "INSERT INTO jobs(job_id,employer_id,title) VALUES(?,?,?)",
            ("job-1", "co_source", "A"),
        )
        self.connection.commit()
        plan = build_merge_plan(
            self.connection, "co_source", "co_target", evidence=EVIDENCE
        )

        with self.assertRaises(MergeContractError):
            apply_merge_plan(
                self.connection, plan, expected_plan_sha256=plan["plan_sha256"], approved_by=""
            )
        with self.assertRaises(MergeContractError):
            apply_merge_plan(
                self.connection, plan, expected_plan_sha256="0" * 64, approved_by="reviewer"
            )
        self.assertEqual(
            self.connection.execute("SELECT employer_id FROM jobs").fetchone()[0],
            "co_source",
        )

        self.connection.execute(
            "UPDATE employer_entities SET updated_at=? WHERE employer_id=?",
            ("2026-08-24T00:00:00Z", "co_target"),
        )
        self.connection.commit()
        with self.assertRaises(MergeContractError):
            apply_merge_plan(
                self.connection,
                plan,
                expected_plan_sha256=plan["plan_sha256"],
                approved_by="reviewer",
            )
        self.assertEqual(
            self.connection.execute("SELECT employer_id FROM jobs").fetchone()[0],
            "co_source",
        )
        self.assertEqual(
            self.connection.execute(
                "SELECT COUNT(*) FROM employer_merge_evidence"
            ).fetchone()[0],
            0,
        )

    def test_derived_singleton_summary_collision_is_preserved_for_rebuild(self):
        self.connection.executescript(
            """
            CREATE TABLE company_public_summaries(
              company_key TEXT PRIMARY KEY,
              summary_text TEXT NOT NULL,
              confidence REAL NOT NULL,
              FOREIGN KEY(company_key) REFERENCES employer_entities(employer_id)
            );
            """
        )
        self.connection.executemany(
            "INSERT INTO company_public_summaries VALUES(?,?,?)",
            [
                ("co_source", "source-derived summary", 0.71),
                ("co_target", "target-derived summary", 0.92),
            ],
        )
        self.connection.commit()

        plan = build_merge_plan(
            self.connection,
            "co_source",
            "co_target",
            evidence=dict(EVIDENCE, identity_equivalence_confirmed=True),
        )
        self.assertEqual(plan["status"], "READY")
        self.assertNotIn("REFERENCES_REQUIRE_REPOINT", plan["blockers"])
        self.assertEqual(len(plan["derived_summary_rebuilds"]), 1)
        self.assertEqual(plan["reference_policy_coverage"]["all_reference_classes_covered"], True)
        summary_ref = next(
            ref for ref in plan["foreign_key_references"]
            if ref["table"] == "company_public_summaries"
        )
        self.assertFalse(summary_ref["repoint"])
        self.assertEqual(summary_ref["policy"]["class"], "DERIVED_SINGLETON")

        result = apply_merge_plan(
            self.connection,
            plan,
            expected_plan_sha256=plan["plan_sha256"],
            approved_by="merge-reviewer",
        )
        self.assertEqual(result["status"], "APPLIED")
        self.assertEqual(
            self.connection.execute(
                "SELECT COUNT(*) FROM company_public_summaries"
            ).fetchone()[0],
            2,
        )
        self.assertEqual(
            self.connection.execute(
                "SELECT summary_text FROM company_public_summaries WHERE company_key=?",
                ("co_source",),
            ).fetchone()[0],
            "source-derived summary",
        )

    def test_immutable_audit_fk_is_preserved_not_repointed(self):
        self.connection.executescript(
            """
            CREATE TABLE company_public_tier_audit(
              audit_id TEXT PRIMARY KEY,
              employer_id TEXT NOT NULL,
              action TEXT NOT NULL,
              FOREIGN KEY(employer_id) REFERENCES employer_entities(employer_id)
            );
            """
        )
        self.connection.execute(
            "INSERT INTO company_public_tier_audit VALUES(?,?,?)",
            ("audit-1", "co_source", "QUALITY_REVIEW"),
        )
        self.connection.commit()

        plan = build_merge_plan(
            self.connection,
            "co_source",
            "co_target",
            evidence=dict(EVIDENCE, identity_equivalence_confirmed=True),
        )
        self.assertEqual(plan["status"], "READY")
        audit_ref = next(
            ref for ref in plan["foreign_key_references"]
            if ref["table"] == "company_public_tier_audit"
        )
        self.assertFalse(audit_ref["repoint"])
        self.assertEqual(audit_ref["policy"]["class"], "IMMUTABLE_HISTORY")
        self.assertEqual(len(plan["preserved_fk_references"]), 1)

        apply_merge_plan(
            self.connection,
            plan,
            expected_plan_sha256=plan["plan_sha256"],
            approved_by="merge-reviewer",
        )
        self.assertEqual(
            self.connection.execute(
                "SELECT employer_id FROM company_public_tier_audit WHERE audit_id=?",
                ("audit-1",),
            ).fetchone()[0],
            "co_source",
        )

    def test_alias_repoint_preserves_normalized_source_keys(self):
        self.connection.executescript(
            """
            CREATE TABLE employer_aliases(
              alias_id TEXT PRIMARY KEY,
              employer_id TEXT NOT NULL,
              alias_name TEXT NOT NULL,
              normalized_alias TEXT NOT NULL,
              UNIQUE(employer_id, normalized_alias),
              FOREIGN KEY(employer_id) REFERENCES employer_entities(employer_id)
            );
            """
        )
        self.connection.executemany(
            "INSERT INTO employer_aliases VALUES(?,?,?,?)",
            [
                ("alias-source", "co_source", "Source campaign", "co_source"),
                ("alias-target", "co_target", "Target campaign", "co_target"),
            ],
        )
        self.connection.commit()

        plan = build_merge_plan(
            self.connection,
            "co_source",
            "co_target",
            evidence=dict(EVIDENCE, identity_equivalence_confirmed=True),
        )
        self.assertEqual(plan["status"], "READY")
        alias_ref = next(
            ref for ref in plan["foreign_key_references"]
            if ref["table"] == "employer_aliases"
        )
        self.assertTrue(alias_ref["repoint"])
        self.assertEqual(alias_ref["policy"]["class"], "ALIAS_REPOINT")
        self.assertEqual(alias_ref["alias_normalization"]["status"], "PASS")

        apply_merge_plan(
            self.connection,
            plan,
            expected_plan_sha256=plan["plan_sha256"],
            approved_by="merge-reviewer",
        )
        rows = self.connection.execute(
            "SELECT alias_id,employer_id,normalized_alias FROM employer_aliases ORDER BY alias_id"
        ).fetchall()
        self.assertEqual(
            [tuple(row) for row in rows],
            [
                ("alias-source", "co_target", "co_source"),
                ("alias-target", "co_target", "co_target"),
            ],
        )

    def test_alias_normalization_invariant_blocks_empty_key(self):
        self.connection.executescript(
            """
            CREATE TABLE employer_aliases(
              alias_id TEXT PRIMARY KEY,
              employer_id TEXT NOT NULL,
              alias_name TEXT NOT NULL,
              normalized_alias TEXT NOT NULL,
              UNIQUE(employer_id, normalized_alias),
              FOREIGN KEY(employer_id) REFERENCES employer_entities(employer_id)
            );
            """
        )
        self.connection.execute(
            "INSERT INTO employer_aliases VALUES(?,?,?,?)",
            ("alias-source", "co_source", "Source campaign", ""),
        )
        self.connection.commit()

        plan = build_merge_plan(
            self.connection,
            "co_source",
            "co_target",
            evidence=dict(EVIDENCE, identity_equivalence_confirmed=True),
        )
        self.assertEqual(plan["status"], "BLOCKED")
        self.assertIn("ALIAS_NORMALIZATION_INVARIANT", plan["blockers"])


if __name__ == "__main__":
    unittest.main()
