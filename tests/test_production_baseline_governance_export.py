#!/usr/bin/env python3
"""Database-free contracts for the read-only governance evidence exporter."""

import io
import json
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import production_baseline_governance_export as exporter


class _Cursor:
    def __init__(self, rows):
        self.rows = list(rows)

    def fetchall(self):
        return list(self.rows)


class _ReadOnlyConnection:
    backend = "postgresql"

    def __init__(self, *, schema_version="0027"):
        self.schema_version = schema_version
        self.commands = []

    def execute(self, sql, params=()):
        statement = str(sql)
        self.commands.append((statement, tuple(params)))
        if statement.startswith("BEGIN TRANSACTION"):
            return _Cursor([])
        if "schema_migrations" in statement:
            return _Cursor([{ "version": self.schema_version }])
        if "FROM job_source_occurrences" in statement:
            return _Cursor([{
                "source_id": "ats:atlas",
                "source_job_key": "native-1",
                "job_id": "root-1",
            }])
        raise AssertionError("unexpected SQL: " + statement)


def _public_jobs():
    return [{
        "job_id": "opening-1",
        "root_job_id": "root-1",
        "canonical_employer_id": "emp-1",
        "company": "Atlas Systems",
        "position": "Data Engineer",
    }]


def _public_companies():
    return [{"employer_id": "emp-1", "canonical_name": "Atlas Systems"}]


class GovernanceExportTests(unittest.TestCase):
    def test_compound_internal_name_is_reported_as_unsafe(self):
        self.assertTrue(exporter._internal_name("optOpaqueOne optOpaqueTwo"))
        self.assertFalse(exporter._internal_name("Optimus China"))

    def test_stream_is_repeatable_read_only_and_removes_sensitive_columns(self):
        connection = _ReadOnlyConnection()
        stream = io.StringIO()
        batches = []

        def table_columns(_connection, table):
            return {
                "job_source_records": [
                    "job_id", "source_id", "source_job_key", "access_token"],
                "employer_entities": [
                    "employer_id", "canonical_name", "session_cookie"],
            }[table]

        def table_batches(_connection, table, columns, **kwargs):
            batches.append((table, tuple(columns), kwargs))
            if table == "job_source_records":
                yield [{
                    "job_id": "root-1",
                    "source_id": "ats:atlas",
                    "source_job_key": "native-1",
                }]
            else:
                yield [{"employer_id": "emp-1", "canonical_name": "Atlas Systems"}]

        with mock.patch.object(exporter, "PUBLIC_TABLES", (
                "job_source_records", "employer_entities")), \
                mock.patch.object(exporter, "_public_opportunities", return_value=_public_jobs()), \
                mock.patch.object(exporter, "_public_companies", return_value=_public_companies()), \
                mock.patch.object(exporter, "_table_columns", side_effect=table_columns), \
                mock.patch.object(exporter, "_table_batches", side_effect=table_batches):
            summary = exporter.stream_governance_export(
                connection, object(), stream, exported_at="2026-08-18T00:00:00Z")

        payload = json.loads(stream.getvalue())
        self.assertEqual(summary["public_jobs"], 1)
        self.assertEqual(summary["active_public_occurrences"], 1)
        self.assertEqual(payload["schema_version"], "0027")
        self.assertTrue(payload["provenance"]["read_only"])
        self.assertEqual(payload["table_columns"]["job_source_records"], [
            "job_id", "source_id", "source_job_key"])
        self.assertEqual(payload["table_columns"]["employer_entities"], [
            "employer_id", "canonical_name"])
        self.assertNotIn("access_token", stream.getvalue())
        self.assertNotIn("session_cookie", stream.getvalue())
        self.assertEqual(batches[0][2]["where_params"], (
            ["opening-1", "root-1"], ["native-1"]))
        self.assertEqual(connection.commands[0][0],
                         "BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        for statement, _ in connection.commands:
            command = statement.lstrip().split(None, 1)[0].upper()
            self.assertIn(command, {"BEGIN", "SELECT"})
            words = set(__import__("re").findall(r"\b[A-Z]+\b", statement.upper()))
            self.assertFalse(words & {"INSERT", "UPDATE", "DELETE", "ALTER", "CREATE", "DROP"})

    def test_schema_mismatch_fails_closed_before_evidence_export(self):
        connection = _ReadOnlyConnection(schema_version="0026")
        with self.assertRaisesRegex(exporter.GovernanceExportError,
                                    "SCHEMA_VERSION_MISMATCH"):
            exporter.stream_governance_export(connection, object(), io.StringIO())
        self.assertEqual(len(connection.commands), 2)

    def test_nested_sensitive_values_are_omitted(self):
        rendered = exporter._json_value({
            "company": "Atlas Systems",
            "token": "must-not-export",
            "nested": {"session_cookie": "must-not-export", "source": "official"},
        })
        self.assertEqual(rendered, {
            "company": "Atlas Systems",
            "nested": {"source": "official"},
        })
        embedded = exporter._json_value({
            "raw_json": json.dumps({
                "source": "official", "access_token": "must-not-export",
            }),
        })
        self.assertEqual(json.loads(embedded["raw_json"]), {"source": "official"})

    def test_bounded_table_pages_use_a_unique_snapshot_order(self):
        class PageConnection:
            def __init__(self):
                self.commands = []

            def execute(self, sql, params=()):
                self.commands.append((str(sql), tuple(params)))
                if "FROM pg_index" in str(sql):
                    return _Cursor([
                        {"column_name": "source_id"},
                        {"column_name": "job_id"},
                    ])
                offset = int(params[-1])
                rows = ([{"source_id": "shared", "job_id": "root-1"},
                         {"source_id": "shared", "job_id": "root-2"}]
                        if offset == 0 else [])
                return _Cursor(rows)

        connection = PageConnection()
        pages = list(exporter._table_batches(
            connection, "job_source_occurrences", ["source_id", "job_id"],
            batch_size=2))
        self.assertEqual(len(pages), 1)
        page_queries = [sql for sql, _ in connection.commands
                        if 'FROM "job_source_occurrences"' in sql]
        self.assertTrue(all('ORDER BY "source_id","job_id"' in sql
                            for sql in page_queries))

    def test_file_output_is_private_and_stdout_requires_explicit_opt_in(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as temporary:
            output = Path(temporary) / "nested" / "evidence.json"
            exporter._write_json({"read_only": True}, str(output))
            self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
            with self.assertRaisesRegex(exporter.GovernanceExportError,
                                        "OUTPUT_PATH_MUST_BE_PRIVATE"):
                exporter._write_json({"secret": True}, "/tmp/../private-evidence.json")


if __name__ == "__main__":
    unittest.main()
