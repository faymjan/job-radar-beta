#!/usr/bin/env python3
"""Regression contracts for fail-closed GPT governance imports."""

import json
import hashlib
import os
import sqlite3
import sys
import unittest


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))

import governance_facts
import governance_import
import provenance_v2


def _row(kind, key, subject_id, value, display=None, evidence=None):
    subject_type, field_name = governance_import.KIND_CONTRACTS[kind]
    body = {
        "evidence_type": "OFFICIAL_SOURCE",
        "evidence_text": "explicit evidence",
        "evidence_source_url": "https://example.test/evidence",
        "decision": "CONFIRMED",
        "result_sha256": "a" * 64,
        "handoff_key": key,
    }
    body.update(evidence or {})
    mode = body.get("provenance_mode")
    if mode == "SOURCE_RECORD_DERIVED":
        body.setdefault("source_record_hash", "c" * 64)
        body["evidence_input_hash"] = hashlib.sha256(
            f"{key}\x1f{body.get('source_field_value', '')}\x1f{body['source_record_hash']}".encode()
        ).hexdigest()
    elif mode in {"SUBJECT_FIELD_DERIVED", "SUBJECT_FIELD_DERIVED_STRICT"}:
        body["evidence_input_hash"] = hashlib.sha256(
            f"{key}\x1f{body.get('source_field_value', '')}\x1f{body.get('evidence_type', '')}".encode()
        ).hexdigest()
    elif mode == "DETERMINISTIC_DICTIONARY":
        body["evidence_input_hash"] = hashlib.sha256(
            f"{key}\x1f{body.get('raw_input', '')}".encode()
        ).hexdigest()
    if mode in {"SOURCE_RECORD_DERIVED", "SUBJECT_FIELD_DERIVED", "SUBJECT_FIELD_DERIVED_STRICT", "DETERMINISTIC_DICTIONARY"}:
        hash_input = {
            "mode": mode, "key": key,
            "evidence_type": body.get("evidence_type", ""),
            "source_field_name": body.get("source_field_name", ""),
            "source_field_value": body.get("source_field_value", ""),
            "raw_input": body.get("raw_input", ""),
            "normalized_output": body.get("normalized_output", ""),
            "evidence_input_hash": body["evidence_input_hash"],
        }
        body["provenance_hash"] = hashlib.sha256(
            json.dumps(hash_input, ensure_ascii=False, separators=(",", ":")).encode()
        ).hexdigest()
    return {
        "kind": kind, "key": key, "subject_type": subject_type,
        "subject_id": subject_id, "field_name": field_name,
        "normalized_value": value, "display_value": display or value,
        "status": "CONFIRMED", "decision": "CONFIRMED",
        "source_type": governance_import.SOURCE_TYPE,
        "source_ref": "fixture:" + key, "evidence": body,
    }


def _payload(rows):
    counts = {kind: sum(row["kind"] == kind for row in rows)
              for kind in governance_import.KIND_CONTRACTS}
    return {"metadata": {
        "schema_version": governance_import.IMPORT_SCHEMA_VERSION,
        "source_type": governance_import.SOURCE_TYPE,
        "counts": {**counts, "total": len(rows)},
        "pending_counts": {"industry": 0, "enterprise_nature": 0,
                           "job_location": 0, "total": 0},
    }, "rows": rows, "pending_rows": []}


def _pending_row(kind, key, subject_id):
    subject_type, field_name = governance_import.KIND_CONTRACTS[kind]
    return {
        "kind": kind, "key": key, "subject_type": subject_type,
        "subject_id": subject_id, "field_name": field_name,
        "normalized_value": "", "display_value": governance_import.PENDING_DISPLAY[kind],
        "status": governance_facts.STATUS_PENDING,
        "decision": governance_facts.NEW_UNRESOLVED_FIELD,
        "source_type": governance_import.PENDING_SOURCE_TYPE,
        "source_ref": "handoff:" + key,
        "evidence": {"handoff_key": key, "candidate_imported": False},
    }


class GovernanceImportTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        self.connection.executescript("""
          CREATE TABLE employer_entities(employer_id TEXT PRIMARY KEY);
          CREATE TABLE jobs(job_id TEXT PRIMARY KEY);
          CREATE TABLE job_openings(opening_id TEXT PRIMARY KEY);
          CREATE TABLE governance_facts(
            fact_id TEXT PRIMARY KEY,subject_type TEXT,subject_id TEXT,field_name TEXT,
            normalized_value TEXT,display_value TEXT,status TEXT,decision TEXT,
            source_type TEXT,source_ref TEXT,evidence_hash TEXT,evidence_json TEXT,
            rule_version TEXT,version INTEGER,last_verified_at TEXT,created_at TEXT,updated_at TEXT,
            UNIQUE(subject_type,subject_id,field_name));
          CREATE TABLE governance_fact_evidence(
            evidence_id TEXT PRIMARY KEY,fact_id TEXT,evidence_hash TEXT,source_type TEXT,
            source_ref TEXT,evidence_json TEXT,material_change BOOLEAN,captured_at TEXT,
            UNIQUE(fact_id,evidence_hash));
          CREATE TABLE governance_review_queue(
            review_id TEXT PRIMARY KEY,subject_type TEXT,subject_id TEXT,field_name TEXT,
            reason TEXT,payload_json TEXT,status TEXT,created_at TEXT,updated_at TEXT,
            UNIQUE(subject_type,subject_id,field_name,reason,status));
          INSERT INTO employer_entities VALUES('co-1');
          INSERT INTO jobs VALUES('job-1');
        """)

    def tearDown(self):
        self.connection.close()

    def test_confirmed_only_validation_and_location_enum(self):
        row = _row("job_location", "job-key", "job-1", "上海;北京", "上海;北京", {
            "work_province": "上海;北京", "work_city": "上海;北京",
            "location_type": "MULTI_CITY",
        })
        self.assertTrue(governance_import.validate_payload(_payload([row]))["ok"])
        row["decision"] = "NEEDS_REVIEW"
        self.assertFalse(governance_import.validate_payload(_payload([row]))["ok"])

    def test_confirmed_fact_requires_safe_evidence_url(self):
        row = _row("industry", "co-1", "co-1", "教育")
        row["evidence"]["evidence_source_url"] = ""
        result = governance_import.validate_payload(_payload([row]))
        self.assertFalse(result["ok"])
        self.assertIn("row=1:missing_evidence_evidence_source_url", result["errors"])

        row["evidence"]["evidence_source_url"] = "file:///tmp/evidence"
        result = governance_import.validate_payload(_payload([row]))
        self.assertFalse(result["ok"])

        row["evidence"]["evidence_source_url"] = "https://example.test/evidence?session=redacted"
        result = governance_import.validate_payload(_payload([row]))
        self.assertFalse(result["ok"])

        row["evidence"]["evidence_source_url"] = "https://example.test/evidence"
        self.assertTrue(governance_import.validate_payload(_payload([row]))["ok"])

    def test_provenance_v2_source_record_contract(self):
        evidence = {
            "provenance_mode": "SOURCE_RECORD_DERIVED",
            "evidence_type": "RAW_LOCATION_EXPLICIT_CITY",
            "evidence_text": "raw_location=上海",
            "handoff_key": "job-key",
            "source_record_ref": "source:job-1",
            "source_record_hash": "c" * 64,
            "source_field_name": "raw_location",
            "source_field_value": "上海",
            "evidence_input_hash": "a" * 64,
            "provenance_hash": "b" * 64,
        }
        row = _row("job_location", "job-key", "job-1", "上海", "上海", {
            **evidence, "evidence_source_url": "",
            "work_province": "上海", "work_city": "上海", "location_type": "CITY",
        })
        self.assertTrue(governance_import.validate_payload(_payload([row]))["ok"])
        row["evidence"].pop("source_field_value")
        self.assertFalse(governance_import.validate_payload(_payload([row]))["ok"])

    def test_provenance_v2_subject_and_strict_contracts(self):
        subject = _row("industry", "co-1", "co-1", "教育", evidence={
            "provenance_mode": "SUBJECT_FIELD_DERIVED",
            "evidence_type": "ENTITY_NAME_EXPLICIT_SECTOR",
            "evidence_source_url": "",
            "source_field_name": "company_name",
            "source_field_value": "某某教育",
            "evidence_snapshot_json": '{"company_name":"某某教育"}',
            "evidence_rule_id": "subject-v1", "evidence_rule_version": "1",
            "evidence_input_hash": "a" * 64, "provenance_hash": "b" * 64,
        })
        self.assertTrue(governance_import.validate_payload(_payload([subject]))["ok"])
        subject["evidence"]["evidence_type"] = "UNSAFE_INFERENCE"
        self.assertFalse(governance_import.validate_payload(_payload([subject]))["ok"])

        strict = _row("enterprise_nature", "co-1", "co-1", "政府或公共机构", evidence={
            "provenance_mode": "SUBJECT_FIELD_DERIVED_STRICT",
            "evidence_type": "ENTITY_NAME_EXPLICIT_GOVERNMENT",
            "evidence_source_url": "", "source_field_name": "company_name",
            "source_field_value": "国家税务总局", "matched_token": "国家税务总局",
            "evidence_snapshot_json": '{"company_name":"国家税务总局"}',
            "evidence_rule_id": "government-token-v1", "evidence_rule_version": "1",
            "evidence_input_hash": "a" * 64, "provenance_hash": "b" * 64,
        })
        self.assertTrue(governance_import.validate_payload(_payload([strict]))["ok"])
        strict["evidence"]["matched_token"] = "不存在"
        self.assertFalse(governance_import.validate_payload(_payload([strict]))["ok"])

    def test_provenance_v2_dictionary_and_malformed_url(self):
        row = _row("job_location", "job-key", "job-1", "河南;林州", "林州", {
            "provenance_mode": "DETERMINISTIC_DICTIONARY",
            "evidence_type": "KNOWN_COUNTY_REGION_MAPPING", "evidence_source_url": "",
            "raw_input": "林州", "normalized_output": "河南;林州",
            "dictionary_name": "admin-region", "dictionary_version": "2026-08-22",
            "dictionary_hash": "a" * 64, "provenance_hash": "b" * 64,
            "work_province": "河南", "work_city": "林州", "location_type": "CITY",
        })
        self.assertTrue(governance_import.validate_payload(_payload([row]))["ok"])
        external = _row("industry", "co-1", "co-1", "教育", evidence={"evidence_source_url": "http://"})
        self.assertFalse(governance_import.validate_payload(_payload([external]))["ok"])

    def test_internal_hash_tampering_fails_closed(self):
        row = _row("job_location", "job-key", "job-1", "上海", "上海", {
            "provenance_mode": "SOURCE_RECORD_DERIVED",
            "evidence_type": "RAW_LOCATION_EXPLICIT_CITY",
            "evidence_source_url": "", "evidence_text": "raw_location=上海",
            "handoff_key": "job-key", "source_record_ref": "source:job-1",
            "source_record_hash": "c" * 64, "source_field_name": "raw_location",
            "source_field_value": "上海", "work_province": "上海",
            "work_city": "上海", "location_type": "CITY",
        })
        row["evidence"]["evidence_input_hash"] = "d" * 64
        result = governance_import.validate_payload(_payload([row]))
        self.assertFalse(result["ok"])
        self.assertTrue(any("hash_mismatch" in item for item in result["errors"]))

    def test_missing_subject_and_existing_confirmed_conflict_fail_closed(self):
        missing = _row("industry", "co-missing", "co-missing", "教育")
        result = governance_import.plan_import(self.connection, _payload([missing]))
        self.assertFalse(result["ok"])
        self.assertEqual(result["summary"]["industry"]["missing_subject"], 1)

        existing = _row("industry", "co-1", "co-1", "教育")
        fact_id = governance_facts.stable_fact_id("company", "co-1", "industry")
        self.connection.execute(
            "INSERT INTO governance_facts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (fact_id, "company", "co-1", "industry", "制造业", "制造业", "CONFIRMED",
             "CONFIRMED", "manual", "manual-review", "old", "{}", "manual-v1", 1,
             "2026-01-01", "2026-01-01", "2026-01-01"))
        self.connection.commit()
        result = governance_import.plan_import(self.connection, _payload([existing]))
        self.assertFalse(result["ok"])
        self.assertEqual(result["summary"]["industry"]["conflict"], 1)
        self.assertEqual(result["conflicts"][0]["existing_source_type"], "manual")

    def test_existing_same_confirmed_is_noop_and_apply_is_idempotent(self):
        row = _row("enterprise_nature", "co-1", "co-1", "央企")
        payload = _payload([row])
        dry_run = governance_import.plan_import(self.connection, payload)
        self.assertTrue(dry_run["ok"])
        self.assertEqual(dry_run["summary"]["enterprise_nature"]["would_insert"], 1)
        applied = governance_import.apply_import(
            self.connection, payload, confirmed_at="2026-08-22T00:00:00+00:00")
        self.assertEqual(applied["writes"], 1)
        second = governance_import.plan_import(self.connection, payload)
        self.assertTrue(second["ok"])
        self.assertEqual(second["summary"]["enterprise_nature"]["would_noop"], 1)
        self.assertEqual(governance_import.apply_import(self.connection, payload)["writes"], 0)
        self.assertTrue(governance_import.verify_applied(self.connection, payload)["ok"])

    def test_same_company_key_can_import_independent_fields(self):
        payload = _payload([
            _row("industry", "co-1", "co-1", "教育"),
            _row("enterprise_nature", "co-1", "co-1", "央企"),
        ])
        applied = governance_import.apply_import(
            self.connection, payload, confirmed_at="2026-08-22T00:00:00+00:00")
        self.assertEqual(applied["writes"], 2)
        rows = self.connection.execute(
            "SELECT field_name,normalized_value FROM governance_facts ORDER BY field_name"
        ).fetchall()
        self.assertEqual(
            [(item["field_name"], item["normalized_value"]) for item in rows],
            [("enterprise_nature", "央企"), ("industry", "教育")],
        )

    def test_pending_placeholder_has_no_candidate_and_never_overrides_confirmed(self):
        pending = _pending_row("industry", "co-1", "co-1")
        payload = _payload([])
        payload["pending_rows"] = [pending]
        payload["metadata"]["pending_counts"] = {
            "industry": 1, "enterprise_nature": 0, "job_location": 0, "total": 1,
        }
        plan = governance_import.plan_import(self.connection, payload)
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["pending_summary"]["industry"]["would_insert"], 1)
        self.assertEqual(governance_import.apply_import(self.connection, payload)["writes"], 1)
        fact = self.connection.execute(
            "SELECT normalized_value,status FROM governance_facts WHERE subject_id='co-1'"
        ).fetchone()
        self.assertEqual((fact["normalized_value"], fact["status"]), ("", "PENDING_REVIEW"))

        self.connection.execute(
            "UPDATE governance_facts SET normalized_value='教育',display_value='教育',status='CONFIRMED',"
            "source_type='manual' WHERE subject_id='co-1'")
        self.connection.commit()
        second = governance_import.plan_import(self.connection, payload)
        self.assertTrue(second["ok"])
        self.assertEqual(second["pending_summary"]["industry"]["would_noop"], 1)
        self.assertEqual(governance_import.apply_import(self.connection, payload)["writes"], 0)
        self.assertEqual(self.connection.execute(
            "SELECT normalized_value FROM governance_facts WHERE subject_id='co-1'").fetchone()[0], "教育")


if __name__ == "__main__":
    unittest.main()
