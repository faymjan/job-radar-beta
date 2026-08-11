#!/usr/bin/env python3
"""PG18-to-PG16 canonical hash round-trip regression.

Run explicitly against the isolated catalog endpoints. The golden source is
always opened read-only; the PG16 side uses only a temporary table and rolls
the transaction back.
"""

from __future__ import annotations

import io
import hashlib
import json
import os
import struct
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import catalog_pg_sync as sync
import catalog_offline_bundle as offline


SOURCE_URL = "postgresql://faymeg@127.0.0.1:55441/jobradar_local"
TARGET_URL = (
    "postgresql://faymeg@127.0.0.1:55442/"
    "jobradar_rehearsal_production_upgrade_20260808"
)


@unittest.skipUnless(
    os.environ.get("JOBRADAR_RUN_PG_CANONICAL_ROUNDTRIP") == "1",
    "set JOBRADAR_RUN_PG_CANONICAL_ROUNDTRIP=1 for the isolated PG test",
)
class CatalogCanonicalRoundTripPostgresTests(unittest.TestCase):
    @staticmethod
    def _rows_digest(rows, postgres_types):
        digest = hashlib.sha256()
        for row in rows:
            digest.update(sync._row_digest(row, postgres_types).encode("ascii"))
        return digest.hexdigest()

    def test_float_hashes_survive_copy_and_text_binary_result_formats(self):
        import psycopg

        sync.guard_source_url(SOURCE_URL)
        sync.guard_target_url(TARGET_URL)
        select_sql = """
            SELECT * FROM (VALUES
              (1, 0::real, 0::double precision),
              (2, '-0'::real, '-0'::double precision),
              (3, 0.4::real, 0.4::double precision),
              (4, 'NaN'::real, 'NaN'::double precision),
              (5, 'Infinity'::real, 'Infinity'::double precision),
              (6, '-Infinity'::real, '-Infinity'::double precision),
              (7, '1.401298464324817e-45'::real, '5e-324'::double precision),
              (8, '3.4028234663852886e38'::real,
                  '1.7976931348623157e308'::double precision)
            ) AS values(id,r4,r8) ORDER BY id
        """
        postgres_types = ["int4", "float4", "float8"]
        copy_bytes = io.BytesIO()
        with psycopg.connect(sync.read_only_url(SOURCE_URL)) as source:
            source.execute(
                "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            self.assertGreaterEqual(int(source.info.server_version), 180000)
            source_text_rows = source.execute(select_sql).fetchall()
            with source.cursor(binary=True) as cursor:
                cursor.execute(select_sql)
                source_binary_rows = cursor.fetchall()
            with source.cursor().copy(
                    "COPY (" + select_sql + ") TO STDOUT WITH "
                    "(FORMAT CSV, NULL '\\N', ENCODING 'UTF8')") as copy:
                for block in copy:
                    copy_bytes.write(bytes(block))

        with psycopg.connect(TARGET_URL) as target:
            self.assertGreaterEqual(int(target.info.server_version), 160000)
            self.assertLess(int(target.info.server_version), 170000)
            target.execute(
                "CREATE TEMP TABLE canonical_floats "
                "(id integer,r4 real,r8 double precision) "
                "ON COMMIT DROP")
            with target.cursor().copy("""
                    COPY canonical_floats (id,r4,r8) FROM STDIN
                    WITH (FORMAT CSV, NULL '\\N', ENCODING 'UTF8')
                    """) as copy:
                copy.write(copy_bytes.getvalue())
            target_text_rows = target.execute(
                "SELECT id,r4,r8 FROM canonical_floats ORDER BY id").fetchall()
            with target.cursor(binary=True) as cursor:
                cursor.execute("SELECT id,r4,r8 FROM canonical_floats ORDER BY id")
                target_binary_rows = cursor.fetchall()
            target.rollback()

        digests = {
            self._rows_digest(rows, postgres_types)
            for rows in (
                source_text_rows, source_binary_rows,
                target_text_rows, target_binary_rows,
            )
        }
        self.assertEqual(len(digests), 1)
        self.assertEqual(
            struct.pack(">f", source_text_rows[2][1]),
            struct.pack(">f", target_binary_rows[2][1]))
        legacy_source = hashlib.sha256(json.dumps(
            list(source_text_rows[2]), separators=(",", ":")).encode()).hexdigest()
        legacy_target = hashlib.sha256(json.dumps(
            list(target_binary_rows[2]), separators=(",", ":")).encode()).hexdigest()
        self.assertNotEqual(
            legacy_source, legacy_target,
            "the regression must prove the old untyped float4 contract fails")

    def test_company_source_evidence_hash_survives_copy_csv_round_trip(self):
        import psycopg

        sync.guard_source_url(SOURCE_URL)
        sync.guard_target_url(TARGET_URL)
        copy_bytes = io.BytesIO()
        with psycopg.connect(sync.read_only_url(SOURCE_URL)) as source:
            source.execute(
                "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            columns = sync.table_columns(source, "company_source_evidence")
            primary_key = sync.primary_key_columns(
                source, "company_source_evidence")
            postgres_types = sync.postgres_column_types(
                source, "company_source_evidence")
            source_state = sync.table_state(
                source, "company_source_evidence", columns, primary_key,
                postgres_types)
            with source.cursor().copy(offline._copy_query(
                    "company_source_evidence", columns, primary_key,
                    postgres_types)) as copy:
                for block in copy:
                    copy_bytes.write(bytes(block))

        with psycopg.connect(TARGET_URL) as target:
            target.execute("""
                CREATE TEMP TABLE canonical_company_source_evidence
                (LIKE company_source_evidence INCLUDING DEFAULTS) ON COMMIT DROP
                """)
            sql = (
                "COPY canonical_company_source_evidence ("
                + ",".join(sync._quote(column) for column in columns)
                + ") FROM STDIN WITH "
                  "(FORMAT CSV, NULL '\\N', ENCODING 'UTF8')"
            )
            with target.cursor().copy(sql) as copy:
                copy.write(copy_bytes.getvalue())
            target_state = sync.table_state(
                target, "canonical_company_source_evidence", columns,
                primary_key)
            target.rollback()

        self.assertEqual(source_state["count"], target_state["count"])
        self.assertEqual(source_state["sha256"], target_state["sha256"])

    def test_supported_scalar_semantics_survive_cross_version_driver_formats(self):
        import psycopg

        sync.guard_source_url(SOURCE_URL)
        sync.guard_target_url(TARGET_URL)
        select_sql = """
            SELECT 7::integer AS id,
                   123.4500::numeric AS n4,
                   123.45::numeric AS n2,
                   DATE '2026-08-10' AS d,
                   TIME '12:34:56.123456' AS t,
                   TIMESTAMP '2026-08-10 12:34:56.123456' AS ts,
                   TIMESTAMPTZ '2026-08-10 12:34:56.123456+08' AS tz,
                   TRUE AS b,
                   '{"z":1,"a":[0.1,false]}'::json AS j,
                   '{"z":1,"a":[0.1,false]}'::jsonb AS jb,
                   decode('00ff','hex') AS raw
        """
        postgres_types = [
            "int4", "numeric", "numeric", "date", "time", "timestamp",
            "timestamptz", "bool", "json", "jsonb", "bytea",
        ]
        copy_bytes = io.BytesIO()
        with psycopg.connect(sync.read_only_url(SOURCE_URL)) as source:
            source.execute(
                "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            source_text_row = source.execute(select_sql).fetchone()
            with source.cursor(binary=True) as cursor:
                cursor.execute(select_sql)
                source_binary_row = cursor.fetchone()
            with source.cursor().copy(
                    "COPY (" + select_sql + ") TO STDOUT WITH "
                    "(FORMAT CSV, NULL '\\N', ENCODING 'UTF8')") as copy:
                for block in copy:
                    copy_bytes.write(bytes(block))

        with psycopg.connect(TARGET_URL) as target:
            target.execute("""
                CREATE TEMP TABLE canonical_scalar_types (
                    id integer,n4 numeric,n2 numeric,
                    d date,t time,ts timestamp,tz timestamptz,b boolean,
                    j json,jb jsonb,raw bytea
                ) ON COMMIT DROP
                """)
            with target.cursor().copy("""
                    COPY canonical_scalar_types FROM STDIN
                    WITH (FORMAT CSV, NULL '\\N', ENCODING 'UTF8')
                    """) as copy:
                copy.write(copy_bytes.getvalue())
            target_text_row = target.execute(
                "SELECT * FROM canonical_scalar_types").fetchone()
            with target.cursor(binary=True) as cursor:
                cursor.execute("SELECT * FROM canonical_scalar_types")
                target_binary_row = cursor.fetchone()
            target.rollback()

        digests = {
            sync._row_digest(row, postgres_types)
            for row in (
                source_text_row, source_binary_row,
                target_text_row, target_binary_row,
            )
        }
        self.assertEqual(len(digests), 1)
        self.assertNotEqual(
            sync._canonical(source_text_row[1], "numeric"),
            sync._canonical(source_text_row[2], "numeric"),
            "numeric scale is part of the canonical contract",
        )

    def test_actual_catalog_udt_inventory_is_complete_and_supported(self):
        import psycopg

        manifest = sync.load_manifest(sync.DEFAULT_MANIFEST)
        catalog = manifest["categories"]["LOCAL_CATALOG_SYNC"]
        with psycopg.connect(sync.read_only_url(SOURCE_URL)) as source:
            source.execute(
                "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            rows = source.execute("""
                SELECT udt_name,count(*)::integer
                  FROM information_schema.columns
                 WHERE table_schema='public' AND table_name=ANY(%s)
                 GROUP BY udt_name ORDER BY udt_name
            """, (catalog,)).fetchall()
        inventory = dict(rows)
        self.assertEqual(inventory, {
            "bool": 1, "float4": 24, "float8": 1, "int2": 2,
            "int4": 52, "int8": 4, "numeric": 6, "text": 578,
            "timestamptz": 5,
        })
        self.assertTrue(set(inventory).issubset(sync.SUPPORTED_CANONICAL_UDTS))


if __name__ == "__main__":
    unittest.main()
