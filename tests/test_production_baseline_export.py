#!/usr/bin/env python3
"""Focused, database-free checks for the production baseline exporter."""

import json
import sys
import types
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import production_baseline as importer
import production_baseline_export as exporter


def export_inputs(*, occurrence_key="source_job_id:77", identity_key="source_job_id:77"):
    return {
        "public_opportunities": [
            {
                "job_id": "opening-1", "root_job_id": "job-root",
                "canonical_employer_id": "emp-1",
                "canonical_employer_name": "Atlas Systems",
                "recruit_status": "OPEN", "deadline_status": "OPEN",
                "position": "Data Engineer",
            },
            {
                "job_id": "opening-2", "root_job_id": "job-root",
                "canonical_employer_id": "emp-1",
                "canonical_employer_name": "Atlas Systems",
                "recruit_status": "OPEN", "deadline_status": "OPEN",
                "position": "Analytics Engineer",
            },
        ],
        "public_companies": [{
            "employer_id": "emp-1", "canonical_name": "Atlas Systems",
            "employer_status": "ACTIVE", "mapping_status": "MAPPED",
        }],
        "root_jobs": [{
            "canonical_job_id": "job-root", "company": "Atlas Systems",
            "position": "Data Engineering", "location": "Shanghai",
            "requirements": "SQL", "apply_url": "https://atlas.test/jobs/77",
            "recruit_status": "OPEN", "deadline_status": "OPEN",
            "source_job_id": "77", "canonical_url": "https://atlas.test/jobs/77",
        }],
        "active_occurrences": [{
            "source_id": "ats:atlas", "source_job_key": occurrence_key,
            "canonical_job_id": "job-root", "last_seen_at": "2026-08-17T00:00:00Z",
            "last_successful_snapshot_at": "2026-08-17T00:00:00Z",
        }],
        "identities": [{
            "source_id": "ats:atlas", "source_record_key": identity_key,
            "canonical_job_id": "job-root", "content_hash": "abc",
            "source_updated_at": "2026-08-16T00:00:00Z",
            "raw_json": json.dumps({
                "company": "Atlas Systems", "position": "Data Engineer",
                "location": "Shanghai", "apply_url": "https://atlas.test/jobs/77",
                "source_job_id": "77", "requirements": "SQL",
            }),
        }],
        "source_records": [{
            "source_id": "ats:atlas", "job_id": "job-root",
            "source_record_key": identity_key,
            "raw_json": json.dumps({"notice_url": "https://atlas.test/jobs/77"}),
            "company": "Atlas Systems", "position": "Data Engineer",
            "location": "Shanghai", "apply_url": "https://atlas.test/jobs/77",
        }],
        "source_registry": [{
            "source_id": "ats:atlas", "company_id": "emp-1",
            "company_name": "Atlas Systems", "ats_type": "workday",
            "careers_url": "https://atlas.test/careers", "review_status": "verified",
            "sync_enabled": 1,
        }],
        "employer_source_mappings": [{
            "source_id": "ats:atlas", "employer_id": "emp-1",
            "relationship_type": "RECRUITING_SOURCE", "audience_scope": "UNKNOWN",
        }],
        "employer_aliases": [{
            "employer_id": "emp-1", "alias_name": "Atlas", "mapping_status": "VERIFIED",
        }],
    }


def build_payload(**changes):
    values = export_inputs()
    values.update(changes)
    return exporter.build_export_payload(
        **values,
        exported_at="2026-08-17T08:00:00Z",
        expected_public_jobs=2,
        expected_public_companies=1,
    )


class ProductionBaselineExportTransformTests(unittest.TestCase):
    def test_structured_openings_keep_root_mapping_and_import_cleanly(self):
        payload = build_payload()
        self.assertEqual(payload["public_projection"]["public_job_ids"], [
            "opening-1", "opening-2"])
        self.assertEqual(payload["jobs"], [{
            "canonical_job_id": "job-root", "canonical_employer_id": "emp-1",
            "public_visible": True, "public_status": "OPEN",
            "public_job_ids": ["opening-1", "opening-2"],
            "public_company_name": "Atlas Systems",
        }])
        self.assertEqual(payload["source_bindings"][0]["provider"], "workday")
        imported = importer.import_production_baseline_export(
            payload, expected_public_jobs=2, expected_public_companies=1)
        self.assertEqual(imported["metrics"]["public_root_jobs"], 1)
        self.assertEqual(imported["metrics"]["usable_identities"], 1)
        self.assertEqual(imported["source_results"][0]["records"][0]["source_reference"],
                         "https://atlas.test/jobs/77")

    def test_bare_legacy_occurrence_uses_typed_stored_identity_without_guessing(self):
        values = export_inputs(occurrence_key="77", identity_key="source_job_id:77")
        payload = exporter.build_export_payload(
            **values, exported_at="2026-08-17T08:00:00Z",
            expected_public_jobs=2, expected_public_companies=1)
        self.assertEqual(payload["identities"][0]["source_record_key"], "source_job_id:77")
        imported = importer.import_production_baseline_export(
            payload, expected_public_jobs=2, expected_public_companies=1)
        self.assertEqual(imported["identity_rekeys"][0]["legacy_occurrence_key"], "77")

    def test_unmapped_occurrence_fails_instead_of_title_or_company_matching(self):
        values = export_inputs(occurrence_key="unrelated", identity_key="source_job_id:77")
        with self.assertRaisesRegex(
                exporter.ProductionBaselineExportError,
                "ACTIVE_OCCURRENCE_IDENTITY_UNRESOLVED") as raised:
            exporter.build_export_payload(
                **values, exported_at="2026-08-17T08:00:00Z",
                expected_public_jobs=2, expected_public_companies=1)
        self.assertEqual(raised.exception.code, "ACTIVE_OCCURRENCE_IDENTITY_UNRESOLVED")

    def test_compound_internal_governed_name_fails_closed(self):
        values = export_inputs()
        values["public_companies"][0]["canonical_name"] = "optOpaqueOne optOpaqueTwo"
        with self.assertRaisesRegex(
                exporter.ProductionBaselineExportError,
                "UNSAFE_PUBLIC_EMPLOYER_NAME") as raised:
            exporter.build_export_payload(
                **values, exported_at="2026-08-17T08:00:00Z",
                expected_public_jobs=2, expected_public_companies=1)
        self.assertEqual(raised.exception.code, "UNSAFE_PUBLIC_EMPLOYER_NAME")


class _Cursor:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return list(self._rows)


class _Store:
    @staticmethod
    def _opportunity_cte(hybrid=True):
        assert hybrid is True
        return "WITH opportunities AS (SELECT 1)"

    @staticmethod
    def _employer_catalog_cte(hybrid=True):
        assert hybrid is True
        return "WITH company_job_aggregates AS (SELECT 1)"

    @staticmethod
    def _public_company_predicates(alias, jobs_alias="jobs"):
        assert (alias, jobs_alias) == ("e", "jobs")
        return ["TRUE"]


def _schema_rows():
    required = {
        "jobs": "job_id company position location industry batch jiebie_years requirements apply_url notice_url deadline_status deadline_at deadline_raw deadline_evidence recruit_status first_seen_at last_change_at canonical_url source_job_id requisition_id user_display_status sources",
        "job_source_occurrences": "source_id source_job_key job_id active last_seen_at last_successful_snapshot_at",
        "source_record_current_identities": "source_id source_record_key canonical_job_id raw_json content_hash source_updated_at first_seen_at last_seen_at match_type match_confidence",
        "job_source_records": "source_id job_id source_record_key raw_json company position location industry requirements apply_url notice_url deadline_at deadline_raw recruit_status source_updated_at first_seen_at last_seen_at",
        "employer_entities": "employer_id canonical_name employer_status mapping_status public_quality_status public_quality_rule_version public_tier public_tier_rule_version public_tier_reasons public_quality_reasons company_location company_location_type company_location_source recruitment_regions enterprise_nature_status enterprise_nature_conflict_reason",
        "employer_aliases": "alias_id employer_id alias_name mapping_status",
        "company_source_registry": "source_id company_id company_name ats_type careers_url review_status sync_enabled",
        "employer_source_mappings": "employer_id source_id relationship_type audience_scope confidence evidence",
    }
    return [
        {"table_name": table, "column_name": column}
        for table, columns in required.items() for column in columns.split()
    ]


class _ReadOnlyFakeConnection:
    backend = "postgresql"

    def __init__(self, values):
        self.values = values
        self.commands = []
        self.rollback_count = 0
        self.close_count = 0

    def execute(self, sql, params=()):
        text = str(sql)
        self.commands.append((text, tuple(params)))
        if text.startswith("BEGIN TRANSACTION"):
            return _Cursor([])
        if "schema_migrations" in text:
            return _Cursor([{"version": "0027"}])
        if "information_schema.columns" in text:
            return _Cursor(_schema_rows())
        markers = {
            "public_opportunities": "public_opportunities",
            "public_companies": "public_companies",
            "root_jobs": "root_jobs",
            "active_occurrences": "active_occurrences",
            "current_identities": "identities",
            "source_records": "source_records",
            "source_registry": "source_registry",
            "employer_source_mappings": "employer_source_mappings",
            "employer_aliases": "employer_aliases",
        }
        for marker, key in markers.items():
            if "production_baseline_export:" + marker in text:
                return _Cursor(self.values[key])
        raise AssertionError("unexpected SQL")

    def rollback(self):
        self.rollback_count += 1

    def close(self):
        self.close_count += 1


class ProductionBaselineExportConnectionTests(unittest.TestCase):
    def test_store_entrypoint_is_read_only_repeatable_and_rolls_back(self):
        values = export_inputs()
        connection = _ReadOnlyFakeConnection(values)
        fake_store = _Store()
        fake_store.conn = lambda: connection
        with mock.patch.dict(sys.modules, {"store": fake_store}):
            payload = exporter.export_from_store(
                expected_public_jobs=2, expected_public_companies=1,
                exported_at="2026-08-17T08:00:00Z")
        self.assertEqual(payload["schema_version"], "0027")
        self.assertEqual(connection.rollback_count, 1)
        self.assertEqual(connection.close_count, 1)
        self.assertEqual(connection.commands[0][0],
                         "BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        for sql, _ in connection.commands:
            command = sql.lstrip().split(None, 1)[0].upper()
            self.assertIn(command, {"BEGIN", "SELECT", "WITH", "/*"})
            # Field names such as ``source_updated_at`` are allowed; only SQL
            # operations are forbidden.  Strip identifiers before this check.
            words = {token for token in __import__("re").findall(
                r"\\b[A-Z]+\\b", sql.upper())}
            self.assertFalse(words & {"INSERT", "UPDATE", "DELETE", "ALTER", "CREATE", "DROP"})


if __name__ == "__main__":
    unittest.main()
