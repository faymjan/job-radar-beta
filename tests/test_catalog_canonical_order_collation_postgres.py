#!/usr/bin/env python3
"""Database-collation regression for catalog primary-key canonical ordering.

This test is explicit because it creates and drops two small, isolated PG16
databases on the existing 55442 rehearsal cluster. It never connects to the
golden source or any production endpoint.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import catalog_pg_sync as sync


PORT = 55442
ADMIN_URL = "postgresql://faymeg@127.0.0.1:55442/postgres"
DATABASES = {
    "c": "jobradar_rehearsal_canonical_order_c",
    "en": "jobradar_rehearsal_canonical_order_en_us",
}
TEXT_COLUMNS = ["company_id", "evidence_url", "payload"]
TEXT_TYPES = ["text", "text", "int4"]
TEXT_PK = ["company_id", "evidence_url"]


def _database_url(name: str) -> str:
    return "postgresql://faymeg@127.0.0.1:55442/" + name


def _legacy_state(connection, table: str, columns, primary_key, postgres_types):
    """The pre-v3 table_state ordering, retained only to prove the defect."""
    positions = [columns.index(column) for column in primary_key]
    query = (
        "SELECT " + ",".join(sync._quote(column) for column in columns)
        + " FROM " + sync._quote(table)
        + " ORDER BY " + ",".join(sync._quote(column) for column in primary_key)
    )
    digest = hashlib.sha256()
    order = []
    for row in connection.execute(query).fetchall():
        key = tuple(sync._canonical(row[index], postgres_types[index])
                    for index in positions)
        order.append(key)
        digest.update(json.dumps(key, ensure_ascii=False).encode("utf-8"))
        digest.update(sync._row_digest(row, postgres_types).encode("ascii"))
    return {"order": order, "sha256": digest.hexdigest()}


@unittest.skipUnless(
    os.environ.get("JOBRADAR_RUN_PG_CANONICAL_COLLATION") == "1",
    "set JOBRADAR_RUN_PG_CANONICAL_COLLATION=1 for isolated PG16 locale tests",
)
class CatalogCanonicalOrderCollationPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg

        cls.psycopg = psycopg
        for database in DATABASES.values():
            sync.guard_target_url(_database_url(database))
        with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
            server_version = int(admin.info.server_version)
            if not 160000 <= server_version < 170000:
                raise unittest.SkipTest("requires PostgreSQL 16 on 55442")
            for database in DATABASES.values():
                cls._drop_database(admin, database)
            admin.execute(
                "CREATE DATABASE " + sync._quote(DATABASES["c"])
                + " WITH TEMPLATE template0 ENCODING 'UTF8' "
                  "LC_COLLATE 'C' LC_CTYPE 'C'"
            )
            admin.execute(
                "CREATE DATABASE " + sync._quote(DATABASES["en"])
                + " WITH TEMPLATE template0 ENCODING 'UTF8' "
                  "LC_COLLATE 'en_US.UTF-8' LC_CTYPE 'en_US.UTF-8'"
            )
        for database in DATABASES.values():
            with psycopg.connect(_database_url(database)) as connection:
                connection.execute("""
                    CREATE TABLE canonical_text_pk (
                        company_id text NOT NULL,
                        evidence_url text NOT NULL,
                        payload integer NOT NULL,
                        PRIMARY KEY(company_id,evidence_url)
                    )
                """)
                connection.execute("""
                    CREATE TABLE canonical_integer_pk (
                        sequence_id integer PRIMARY KEY,
                        payload text NOT NULL
                    )
                """)
                connection.execute("""
                    CREATE TABLE canonical_mixed_pk (
                        company_id text NOT NULL,
                        sequence_id integer NOT NULL,
                        payload text NOT NULL,
                        PRIMARY KEY(company_id,sequence_id)
                    )
                """)
                with connection.cursor() as cursor:
                    cursor.executemany(
                        """INSERT INTO canonical_text_pk(company_id,evidence_url,payload)
                           VALUES(%s,%s,%s)""",
                        [
                            ("a", "https://example.test/Z", 1),
                            ("A", "https://example.test/a", 2),
                            ("a-", "https://example.test/alpha", 3),
                            ("Z", "https://example.test/z", 4),
                            ("ä", "https://example.test/umlaut", 5),
                            ("é", "https://example.test/acute", 6),
                            ("e\u0301", "https://example.test/combining", 7),
                            ("中文", "https://example.test/zh", 8),
                            ("中文", "https://example.test/another", 9),
                        ],
                    )
                    cursor.executemany(
                        "INSERT INTO canonical_integer_pk(sequence_id,payload) "
                        "VALUES(%s,%s)",
                        [(7, "seven"), (-1, "minus"), (0, "zero")],
                    )
                    cursor.executemany(
                        """INSERT INTO canonical_mixed_pk(company_id,sequence_id,payload)
                           VALUES(%s,%s,%s)""",
                        [("a", 2, "two"), ("a", 1, "one"),
                         ("中文", -1, "minus")],
                    )

    @classmethod
    def tearDownClass(cls):
        with cls.psycopg.connect(ADMIN_URL, autocommit=True) as admin:
            for database in DATABASES.values():
                cls._drop_database(admin, database)

    @staticmethod
    def _drop_database(admin, database: str) -> None:
        admin.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname=%s AND pid <> pg_backend_pid()", (database,))
        admin.execute("DROP DATABASE IF EXISTS " + sync._quote(database))

    def _state_in_formats(self, connection, table: str, columns, primary_key,
                          postgres_types):
        order = sync.primary_key_order_clause(columns, primary_key, postgres_types)
        query = (
            "SELECT " + ",".join(sync._quote(column) for column in columns)
            + " FROM " + sync._quote(table) + " ORDER BY " + order
        )
        text_rows = connection.execute(query).fetchall()
        with connection.cursor(binary=True) as cursor:
            cursor.execute(query)
            binary_rows = cursor.fetchall()
        return (
            sync._state_from_ordered_rows(
                text_rows, columns, primary_key, postgres_types),
            sync._state_from_ordered_rows(
                binary_rows, columns, primary_key, postgres_types),
        )

    def test_legacy_locale_order_diverges_but_v3_state_is_identical(self):
        states = {}
        legacy = {}
        for name, database in DATABASES.items():
            with self.psycopg.connect(_database_url(database)) as connection:
                locale = connection.execute(
                    "SELECT datcollate FROM pg_database "
                    "WHERE datname=current_database()"
                ).fetchone()[0]
                if name == "c":
                    self.assertEqual(locale, "C")
                else:
                    self.assertEqual(locale, "en_US.UTF-8")
                legacy[name] = _legacy_state(
                    connection, "canonical_text_pk", TEXT_COLUMNS, TEXT_PK,
                    TEXT_TYPES)
                states[name] = self._state_in_formats(
                    connection, "canonical_text_pk", TEXT_COLUMNS, TEXT_PK,
                    TEXT_TYPES)

        self.assertNotEqual(legacy["c"]["order"], legacy["en"]["order"])
        self.assertNotEqual(legacy["c"]["sha256"], legacy["en"]["sha256"])
        self.assertEqual(states["c"][0], states["c"][1])
        self.assertEqual(states["en"][0], states["en"][1])
        self.assertEqual(states["c"][0]["sha256"], states["en"][0]["sha256"])
        self.assertEqual(states["c"][0]["rows"], states["en"][0]["rows"])

    def test_integer_and_mixed_primary_keys_are_locale_independent(self):
        specs = [
            ("canonical_integer_pk", ["sequence_id", "payload"],
             ["sequence_id"], ["int4", "text"]),
            ("canonical_mixed_pk", ["company_id", "sequence_id", "payload"],
             ["company_id", "sequence_id"], ["text", "int4", "text"]),
        ]
        for table, columns, primary_key, postgres_types in specs:
            states = []
            for database in DATABASES.values():
                with self.psycopg.connect(_database_url(database)) as connection:
                    text_state, binary_state = self._state_in_formats(
                        connection, table, columns, primary_key, postgres_types)
                    self.assertEqual(text_state, binary_state)
                    states.append(text_state)
            self.assertEqual(states[0]["sha256"], states[1]["sha256"])

    def test_null_primary_key_is_refused_before_digesting(self):
        with self.assertRaisesRegex(
                sync.CatalogSyncRefused, "NULL is not allowed"):
            sync.canonical_primary_key(
                (None, "https://example.test/invalid", 1), TEXT_COLUMNS,
                TEXT_PK, TEXT_TYPES)


if __name__ == "__main__":
    unittest.main()
