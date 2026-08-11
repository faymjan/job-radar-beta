#!/usr/bin/env python3
"""Plan or apply a catalog-only PostgreSQL-to-PostgreSQL synchronization.

The planner validates the fixed local golden source, an isolated PostgreSQL 16
rehearsal target, the table manifest, column parity, FK ordering, protected
production references, and deterministic row hashes. Apply mode is permanently
limited to an isolated rehearsal target and requires the exact SHA of a
validated dry-run plan.
"""

from __future__ import annotations

import argparse
import datetime as dt
import decimal
import hashlib
import json
import math
import os
import re
import struct
import sys
import uuid
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = ROOT / "deploy" / "catalog-sync-manifest-v1.json"
CANONICAL_ROW_FORMAT_VERSION = "postgresql-typed-v3"
CANONICAL_PRIMARY_KEY_ORDER_VERSION = (
    "declared-pk-order-collate-c-text-v1"
)
SUPPORTED_CANONICAL_UDTS = frozenset({
    "bool", "bytea", "date", "float4", "float8", "int2", "int4", "int8",
    "json", "jsonb", "numeric", "text", "time", "timestamp", "timestamptz",
    "timetz", "uuid", "varchar", "bpchar", "name",
})
COLLATABLE_TEXT_UDTS = frozenset({"text", "varchar", "bpchar", "name"})
# JSON values deliberately do not participate in the primary-key order
# contract. PostgreSQL's JSON ordering is not an approved cross-version key
# contract for catalog transport, even if an individual installation accepts
# such an index.
DETERMINISTIC_PRIMARY_KEY_UDTS = (
    SUPPORTED_CANONICAL_UDTS - {"json", "jsonb"}
)
DEFAULT_SOURCE_URL = "postgresql://faymeg@127.0.0.1:55441/jobradar_local"
DEFAULT_TARGET_URL = (
    "postgresql://faymeg@127.0.0.1:55442/"
    "jobradar_rehearsal_catalog"
)
EXPECTED_CATEGORY_COUNTS = {
    "PRODUCTION_PRESERVE": 40,
    "LOCAL_CATALOG_SYNC": 46,
    "REBUILD_AFTER_IMPORT": 17,
    "MERGE_REQUIRED": 8,
}
IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class CatalogSyncRefused(RuntimeError):
    pass


def _database_target(value: str) -> tuple[str, int, str]:
    parsed = urlsplit(str(value or ""))
    if parsed.scheme not in ("postgres", "postgresql"):
        raise CatalogSyncRefused("PostgreSQL URL is required")
    if not parsed.hostname or not parsed.port:
        raise CatalogSyncRefused("database host and explicit port are required")
    database = parsed.path.lstrip("/").split("/", 1)[0]
    if not database:
        raise CatalogSyncRefused("database name is required")
    return parsed.hostname.casefold(), parsed.port, database


def guard_source_url(value: str) -> tuple[str, int, str]:
    target = _database_target(value)
    if target[1] == 5432:
        raise CatalogSyncRefused("port 5432 is forbidden")
    if target != ("127.0.0.1", 55441, "jobradar_local"):
        raise CatalogSyncRefused(
            "source must be 127.0.0.1:55441/jobradar_local")
    return target


def guard_target_url(value: str) -> tuple[str, int, str]:
    target = _database_target(value)
    if target[1] == 5432:
        raise CatalogSyncRefused("port 5432 is forbidden")
    if target == ("127.0.0.1", 55441, "jobradar_local"):
        raise CatalogSyncRefused("target cannot be the golden source")
    if target[1] == 15432 or target[2] == "jobradar":
        raise CatalogSyncRefused(
            "real production 15432/jobradar is permanently refused by this tool")
    if target[0] not in ("127.0.0.1", "localhost", "::1"):
        raise CatalogSyncRefused("rehearsal target must be loopback-only")
    if not target[2].startswith("jobradar_rehearsal_"):
        raise CatalogSyncRefused(
            "target database must use the jobradar_rehearsal_ prefix")
    return target


def read_only_url(value: str) -> str:
    parsed = urlsplit(value)
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    existing = query.get("options", "").strip()
    safety = "-c default_transaction_read_only=on -c statement_timeout=120000"
    query["options"] = (existing + " " + safety).strip()
    return urlunsplit((
        parsed.scheme, parsed.netloc, parsed.path,
        urlencode(query, quote_via=quote), parsed.fragment,
    ))


def load_manifest(path: Path) -> dict:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("manifest_version") != 1:
        raise CatalogSyncRefused("unsupported manifest version")
    categories = payload.get("categories") or {}
    if set(categories) != set(EXPECTED_CATEGORY_COUNTS):
        raise CatalogSyncRefused("manifest category set is incomplete")
    seen: dict[str, str] = {}
    for category, expected in EXPECTED_CATEGORY_COUNTS.items():
        tables = categories.get(category)
        if not isinstance(tables, list) or len(tables) != expected:
            raise CatalogSyncRefused(
                f"{category} must contain exactly {expected} tables")
        if tables != sorted(tables):
            raise CatalogSyncRefused(f"{category} tables must be sorted")
        for table in tables:
            if not IDENTIFIER.fullmatch(str(table or "")):
                raise CatalogSyncRefused(f"unsafe table name: {table!r}")
            if table in seen:
                raise CatalogSyncRefused(
                    f"table {table} appears in {seen[table]} and {category}")
            seen[table] = category
    if len(seen) != payload.get("expected_table_count"):
        raise CatalogSyncRefused("manifest table count mismatch")
    if seen.get("user_job_matches") != "REBUILD_AFTER_IMPORT":
        raise CatalogSyncRefused("user_job_matches must be rebuilt, never copied")
    for table in seen:
        if table.startswith("source_sheet") and seen[table] != "PRODUCTION_PRESERVE":
            raise CatalogSyncRefused("the complete source_sheet ring must be preserved")
    if set(payload.get("merge_strategies") or {}) != set(
            categories["MERGE_REQUIRED"]):
        raise CatalogSyncRefused("every MERGE_REQUIRED table needs one strategy")
    if set(payload.get("rebuild_strategies") or {}) != set(
            categories["REBUILD_AFTER_IMPORT"]):
        raise CatalogSyncRefused("every REBUILD_AFTER_IMPORT table needs one strategy")
    meta_strategies = payload.get("system_meta_key_strategies") or {}
    expected_meta_categories = {
        "PRODUCTION_PRESERVE", "CATALOG_REPLACE", "REBUILD", "DEPRECATED",
    }
    if set(meta_strategies) != expected_meta_categories:
        raise CatalogSyncRefused("system_meta key strategy categories are incomplete")
    meta_keys = [key for keys in meta_strategies.values() for key in keys]
    if len(meta_keys) != len(set(meta_keys)) or any(
            not isinstance(key, str) or not key.strip() for key in meta_keys):
        raise CatalogSyncRefused("system_meta key strategies must be disjoint names")
    contracts = payload.get("rebuild_contracts") or {}
    if set(contracts) != set(categories["REBUILD_AFTER_IMPORT"]):
        raise CatalogSyncRefused("every REBUILD_AFTER_IMPORT table needs a contract")
    for table, contract in contracts.items():
        if set(contract) != {"builder", "input", "output", "clear", "dependencies"}:
            raise CatalogSyncRefused(f"incomplete rebuild contract for {table}")
        if contract["output"] != [table]:
            raise CatalogSyncRefused(f"rebuild output must be target-only for {table}")
        if any(category not in categories for category in contract["dependencies"]):
            raise CatalogSyncRefused(f"unknown rebuild dependency for {table}")
    catalog = set(categories["LOCAL_CATALOG_SYNC"])
    for table, columns in (payload.get("deferred_columns") or {}).items():
        if table not in catalog or not columns:
            raise CatalogSyncRefused("deferred columns must belong to catalog tables")
        if any(not IDENTIFIER.fullmatch(column) for column in columns):
            raise CatalogSyncRefused("unsafe deferred column")
    return payload


def manifest_sha256(payload: dict) -> str:
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def canonicalization_contract() -> dict:
    return {
        "version": CANONICAL_ROW_FORMAT_VERSION,
        "column_types_required": True,
        "supported_udts": sorted(SUPPORTED_CANONICAL_UDTS),
        "unknown_udt": "fail-closed-before-null",
        "integer": "signed-base10-value",
        "text": "unicode-code-points-exact",
        "bool": "json-boolean",
        "float4": "ieee754-binary32-big-endian",
        "float8": "ieee754-binary64-big-endian",
        "float_non_finite": "normalized-nan-signed-infinity",
        "numeric": "decimal-sign-digits-exponent-scale-preserving",
        "date": "iso8601-date",
        "time": "iso8601-microseconds-offset-preserving",
        "timestamp": "iso8601-naive-microseconds",
        "timestamptz": "utc-iso8601-microseconds",
        "bytea": "content-sha256",
        "json": "parsed-value-object-order-preserving",
        "jsonb": "parsed-value-object-keys-sorted",
        "primary_key_order": (
            "declared-postgresql-btree-order;collatable-text-collate-C"
        ),
        "primary_key_order_version": CANONICAL_PRIMARY_KEY_ORDER_VERSION,
        "primary_key_identity": "typed-canonical-json-utf8-bytes",
    }


def _postgres_type_name(postgres_type) -> Optional[str]:
    if postgres_type is None:
        return None
    if isinstance(postgres_type, str):
        return postgres_type.casefold()
    if isinstance(postgres_type, dict):
        value = postgres_type.get("udt_name")
        if isinstance(value, str) and value:
            return value.casefold()
    raise CatalogSyncRefused("canonical PostgreSQL type metadata is invalid")


def _require_supported_type(postgres_type) -> str:
    type_name = _postgres_type_name(postgres_type)
    if type_name is None:
        raise CatalogSyncRefused("canonical PostgreSQL type metadata is required")
    if type_name not in SUPPORTED_CANONICAL_UDTS:
        raise CatalogSyncRefused(
            f"unsupported canonical PostgreSQL UDT: {type_name}")
    return type_name


def validate_postgres_type_inventory(postgres_types) -> list[str]:
    if not isinstance(postgres_types, (list, tuple)):
        raise CatalogSyncRefused("canonical PostgreSQL type inventory is invalid")
    return [_require_supported_type(item) for item in postgres_types]


def _primary_key_type_names(columns: list[str], pk_columns: list[str],
                            postgres_types) -> list[str]:
    if len(postgres_types) != len(columns):
        raise CatalogSyncRefused("canonical primary-key type count mismatch")
    positions = {column: index for index, column in enumerate(columns)}
    if len(positions) != len(columns) or not pk_columns:
        raise CatalogSyncRefused("canonical primary key is invalid")
    try:
        return [_require_supported_type(postgres_types[positions[column]])
                for column in pk_columns]
    except KeyError as exc:
        raise CatalogSyncRefused(
            "canonical primary key column is absent from type inventory") from exc


def primary_key_order_clause(columns: list[str], pk_columns: list[str],
                             postgres_types) -> str:
    """Return locale-independent SQL ordering for a declared primary key."""
    type_names = _primary_key_type_names(columns, pk_columns, postgres_types)
    expressions = []
    for column, type_name in zip(pk_columns, type_names):
        quoted = _quote(column)
        if type_name in COLLATABLE_TEXT_UDTS:
            expressions.append(quoted + ' COLLATE "C"')
        elif type_name in DETERMINISTIC_PRIMARY_KEY_UDTS:
            expressions.append(quoted)
        else:
            raise CatalogSyncRefused(
                "unsupported canonical primary-key order UDT: " + type_name)
    return ",".join(expressions)


def canonical_primary_key(row, columns: list[str], pk_columns: list[str],
                          postgres_types) -> tuple[bytes, ...]:
    """Encode key identity without Python object comparison or repr()."""
    type_names = _primary_key_type_names(columns, pk_columns, postgres_types)
    positions = {column: index for index, column in enumerate(columns)}
    encoded = []
    for column, type_name in zip(pk_columns, type_names):
        value = row[positions[column]]
        if value is None:
            raise CatalogSyncRefused(
                "NULL is not allowed in canonical primary-key rows")
        encoded.append(json.dumps(
            _canonical(value, type_name), ensure_ascii=False, sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8"))
    return tuple(encoded)


def canonical_primary_key_sha256(key: tuple[bytes, ...]) -> str:
    if not isinstance(key, tuple) or not key or any(
            not isinstance(component, bytes) for component in key):
        raise CatalogSyncRefused("canonical primary-key bytes are invalid")
    digest = hashlib.sha256()
    for component in key:
        digest.update(component)
        digest.update(b"\0")
    return digest.hexdigest()


def decode_canonical_text_primary_key(component: bytes) -> str:
    """Decode a text primary-key component for an explicit internal lookup."""
    if not isinstance(component, bytes):
        raise CatalogSyncRefused("canonical text primary-key bytes are invalid")
    try:
        value = json.loads(component.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CatalogSyncRefused("canonical text primary-key bytes are invalid") from exc
    if not isinstance(value, str):
        raise CatalogSyncRefused("canonical primary key is not PostgreSQL text")
    return value


def _canonical_float(value, postgres_type: str):
    if isinstance(value, bool) or not isinstance(
            value, (float, int, decimal.Decimal)):
        raise CatalogSyncRefused(
            f"unexpected Python value for PostgreSQL {postgres_type}")
    number = float(value)
    if math.isnan(number):
        return {postgres_type: "nan"}
    if math.isinf(number):
        return {postgres_type: "infinity" if number > 0 else "-infinity"}
    try:
        packed = struct.pack(">f" if postgres_type == "float4" else ">d", number)
    except (OverflowError, struct.error) as exc:
        raise CatalogSyncRefused(
            f"value cannot be represented as PostgreSQL {postgres_type}") from exc
    return {postgres_type: packed.hex()}


def _canonical_decimal(value) -> dict:
    if isinstance(value, bool) or not isinstance(value, (decimal.Decimal, int)):
        raise CatalogSyncRefused("unexpected Python value for PostgreSQL numeric")
    number = value if isinstance(value, decimal.Decimal) else decimal.Decimal(value)
    if not number.is_finite():
        return {"numeric": str(number).casefold()}
    parts = number.as_tuple()
    return {"numeric": {
        "sign": parts.sign,
        "digits": "".join(str(digit) for digit in parts.digits) or "0",
        "exponent": parts.exponent,
    }}


def _canonical_json_value(value, *, sort_object_keys: bool):
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return _canonical_float(value, "float8")
    if isinstance(value, decimal.Decimal):
        return _canonical_decimal(value)
    if isinstance(value, list):
        return [
            _canonical_json_value(item, sort_object_keys=sort_object_keys)
            for item in value
        ]
    if isinstance(value, dict):
        if not all(isinstance(key, str) for key in value):
            raise CatalogSyncRefused("JSON object keys must be strings")
        items = value.items()
        if sort_object_keys:
            items = sorted(items)
        return {"object_pairs": [
            [key, _canonical_json_value(item, sort_object_keys=sort_object_keys)]
            for key, item in items
        ]}
    raise CatalogSyncRefused(
        f"unsupported decoded JSON value type: {type(value).__name__}")


def _canonical(value, postgres_type):
    type_name = _require_supported_type(postgres_type)
    if value is None:
        return None
    if type_name in {"float4", "float8"}:
        return _canonical_float(value, type_name)
    if type_name == "numeric":
        return _canonical_decimal(value)
    if type_name == "json":
        return {"json": _canonical_json_value(value, sort_object_keys=False)}
    if type_name == "jsonb":
        return {"jsonb": _canonical_json_value(value, sort_object_keys=True)}
    if type_name == "bool":
        if not isinstance(value, bool):
            raise CatalogSyncRefused("unexpected Python value for PostgreSQL bool")
        return value
    if type_name in {"int2", "int4", "int8"}:
        if isinstance(value, bool) or not isinstance(value, int):
            raise CatalogSyncRefused(
                f"unexpected Python value for PostgreSQL {type_name}")
        return value
    if type_name in {"text", "varchar", "bpchar", "name"}:
        if not isinstance(value, str):
            raise CatalogSyncRefused(
                f"unexpected Python value for PostgreSQL {type_name}")
        return value
    if type_name == "uuid":
        if not isinstance(value, uuid.UUID):
            raise CatalogSyncRefused("unexpected Python value for PostgreSQL uuid")
        return str(value)
    if type_name in {"time", "timetz"}:
        if not isinstance(value, dt.time):
            raise CatalogSyncRefused(
                f"unexpected Python value for PostgreSQL {type_name}")
        if type_name == "time" and value.tzinfo is not None:
            raise CatalogSyncRefused("PostgreSQL time value unexpectedly has timezone")
        if type_name == "timetz" and value.tzinfo is None:
            raise CatalogSyncRefused("PostgreSQL timetz value is missing timezone")
        return value.isoformat(timespec="microseconds")
    if type_name == "date":
        if isinstance(value, dt.datetime) or not isinstance(value, dt.date):
            raise CatalogSyncRefused("unexpected Python value for PostgreSQL date")
        return value.isoformat()
    if type_name in {"timestamp", "timestamptz"}:
        if not isinstance(value, dt.datetime):
            raise CatalogSyncRefused(
                f"unexpected Python value for PostgreSQL {type_name}")
        if type_name == "timestamp":
            if value.tzinfo is not None:
                raise CatalogSyncRefused(
                    "PostgreSQL timestamp value unexpectedly has timezone")
            return value.isoformat(timespec="microseconds")
        if value.tzinfo is None:
            raise CatalogSyncRefused(
                "PostgreSQL timestamptz value is missing timezone")
        return value.astimezone(dt.timezone.utc).isoformat(
            timespec="microseconds").replace("+00:00", "Z")
    if type_name == "bytea":
        if isinstance(value, memoryview):
            value = value.tobytes()
        if not isinstance(value, bytes):
            raise CatalogSyncRefused("unexpected Python value for PostgreSQL bytea")
        return {"bytea_sha256": hashlib.sha256(value).hexdigest()}
    raise CatalogSyncRefused(f"canonicalizer missing for PostgreSQL UDT: {type_name}")


def _row_digest(row, postgres_types) -> str:
    if len(postgres_types) != len(row):
        raise CatalogSyncRefused("canonical row type count mismatch")
    encoded = json.dumps(
        [_canonical(value, postgres_types[index])
         for index, value in enumerate(row)], ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _quote(name: str) -> str:
    if not IDENTIFIER.fullmatch(name):
        raise CatalogSyncRefused(f"unsafe identifier: {name!r}")
    return '"' + name + '"'


def database_identity(connection) -> dict:
    row = connection.execute(
        """SELECT current_database() AS database_name,
                  inet_server_port() AS server_port,
                  current_setting('server_version_num')::integer
                    AS server_version_num,
                  current_setting('transaction_read_only')
                    AS transaction_read_only"""
    ).fetchone()
    return {
        "database": row[0],
        "port": int(row[1]),
        "server_version_num": int(row[2]),
        "transaction_read_only": row[3],
    }


def base_tables(connection) -> list[str]:
    return [row[0] for row in connection.execute(
        """SELECT table_name FROM information_schema.tables
             WHERE table_schema='public' AND table_type='BASE TABLE'
             ORDER BY table_name""").fetchall()]


def table_columns(connection, table: str) -> list[str]:
    return [row[0] for row in connection.execute(
        """SELECT column_name FROM information_schema.columns
             WHERE table_schema='public' AND table_name=%s
             ORDER BY ordinal_position""", (table,)).fetchall()]


def postgres_column_types(connection, table: str) -> list[dict]:
    rows = connection.execute(
        """SELECT column_name,data_type,udt_name
             FROM information_schema.columns
            WHERE table_schema='public' AND table_name=%s
            ORDER BY ordinal_position""",
        (table,),
    ).fetchall()
    return [
        {"column": row[0], "data_type": row[1], "udt_name": row[2]}
        for row in rows
    ]


def table_type_names(connection, table: str, columns: list[str]) -> list[str]:
    if not IDENTIFIER.fullmatch(table):
        raise CatalogSyncRefused(f"unsafe identifier: {table!r}")
    rows = connection.execute(
        """SELECT a.attname,t.typname
             FROM pg_catalog.pg_attribute a
             JOIN pg_catalog.pg_type t ON t.oid=a.atttypid
            WHERE a.attrelid=to_regclass(%s)
              AND a.attnum>0 AND NOT a.attisdropped
            ORDER BY a.attnum""",
        (table,),
    ).fetchall()
    names = [str(row[0]) for row in rows]
    if names != columns:
        raise CatalogSyncRefused(f"canonical type inventory mismatch for {table}")
    return [str(row[1]) for row in rows]


def primary_key_columns(connection, table: str) -> list[str]:
    return [row[0] for row in connection.execute(
        """SELECT kcu.column_name
             FROM information_schema.table_constraints tc
             JOIN information_schema.key_column_usage kcu
               ON kcu.constraint_name=tc.constraint_name
              AND kcu.constraint_schema=tc.constraint_schema
            WHERE tc.table_schema='public' AND tc.table_name=%s
              AND tc.constraint_type='PRIMARY KEY'
            ORDER BY kcu.ordinal_position""", (table,)).fetchall()]


def foreign_keys(connection) -> list[dict]:
    rows = connection.execute(
        """SELECT tc.table_name,kcu.column_name,ccu.table_name,ccu.column_name
             FROM information_schema.table_constraints tc
             JOIN information_schema.key_column_usage kcu
               ON kcu.constraint_name=tc.constraint_name
              AND kcu.constraint_schema=tc.constraint_schema
             JOIN information_schema.constraint_column_usage ccu
               ON ccu.constraint_name=tc.constraint_name
              AND ccu.constraint_schema=tc.constraint_schema
            WHERE tc.constraint_type='FOREIGN KEY'
              AND tc.table_schema='public'
            ORDER BY tc.table_name,kcu.ordinal_position"""
    ).fetchall()
    return [{
        "child_table": row[0], "child_column": row[1],
        "parent_table": row[2], "parent_column": row[3],
    } for row in rows]


def dependency_order(catalog: list[str], edges: list[dict], deferred: dict) -> list[str]:
    selected = set(catalog)
    dependencies = {table: set() for table in catalog}
    for edge in edges:
        child = edge["child_table"]
        parent = edge["parent_table"]
        if child not in selected or parent not in selected:
            continue
        if edge["child_column"] in set(deferred.get(child, [])):
            continue
        if child != parent:
            dependencies[child].add(parent)
    result: list[str] = []
    pending = set(catalog)
    while pending:
        ready = sorted(table for table in pending if not (dependencies[table] & pending))
        if not ready:
            cycle = {table: sorted(dependencies[table] & pending) for table in sorted(pending)}
            raise CatalogSyncRefused(f"unresolved catalog FK cycle: {cycle}")
        result.extend(ready)
        pending.difference_update(ready)
    return result


def _state_from_ordered_rows(rows_iter, columns: list[str], pk_columns: list[str],
                             postgres_types, *, table: str = "<row-stream>") -> dict:
    """Hash rows after SQL has applied the canonical primary-key order."""
    if not pk_columns:
        raise CatalogSyncRefused("catalog table has no primary key")
    if len(postgres_types) != len(columns):
        raise CatalogSyncRefused("canonical type count mismatch")
    validate_postgres_type_inventory(postgres_types)
    rows: dict[tuple, str] = {}
    digest = hashlib.sha256()
    for row in rows_iter:
        if len(row) != len(columns):
            raise CatalogSyncRefused("canonical row column count mismatch")
        key = canonical_primary_key(row, columns, pk_columns, postgres_types)
        row_hash = _row_digest(row, postgres_types)
        if key in rows:
            raise CatalogSyncRefused(f"duplicate primary key in {table}: {key!r}")
        rows[key] = row_hash
        for component in key:
            digest.update(component)
            digest.update(b"\0")
        digest.update(row_hash.encode("ascii"))
        digest.update(b"\n")
    return {"count": len(rows), "sha256": digest.hexdigest(), "rows": rows}


def table_state(connection, table: str, columns: list[str], pk_columns: list[str],
                postgres_types=None) -> dict:
    if not pk_columns:
        raise CatalogSyncRefused(f"catalog table {table} has no primary key")
    if postgres_types is None:
        postgres_types = table_type_names(connection, table, columns)
    query = "SELECT " + ",".join(_quote(column) for column in columns)
    query += " FROM " + _quote(table)
    query += " ORDER BY " + primary_key_order_clause(
        columns, pk_columns, postgres_types)
    cursor = connection.cursor(name="catalog_hash_" + table)
    try:
        cursor.execute(query)
        return _state_from_ordered_rows(
            cursor, columns, pk_columns, postgres_types, table=table)
    finally:
        cursor.close()


def table_snapshot(connection, table: str) -> dict:
    """Return a deterministic count/hash without retaining sensitive rows."""
    columns = table_columns(connection, table)
    primary_key = primary_key_columns(connection, table)
    if primary_key:
        state = table_state(connection, table, columns, primary_key)
        return {"count": state["count"], "sha256": state["sha256"]}
    query = "SELECT " + ",".join(_quote(column) for column in columns)
    query += " FROM " + _quote(table)
    postgres_types = table_type_names(connection, table, columns)
    row_hashes = []
    cursor = connection.cursor(name="catalog_snapshot_" + table)
    cursor.execute(query)
    for row in cursor:
        row_hashes.append(_row_digest(row, postgres_types))
    cursor.close()
    row_hashes.sort()
    digest = hashlib.sha256()
    for row_hash in row_hashes:
        digest.update(row_hash.encode("ascii"))
    return {"count": len(row_hashes), "sha256": digest.hexdigest()}


def category_snapshot(connection, tables: list[str]) -> dict:
    return {table: table_snapshot(connection, table) for table in tables}


def compare_states(source: dict, target: dict) -> dict:
    source_keys = set(source["rows"])
    target_keys = set(target["rows"])
    shared = source_keys & target_keys
    result = {
        "source_count": source["count"],
        "target_count": target["count"],
        "source_sha256": source["sha256"],
        "target_sha256": target["sha256"],
        "insert_count": len(source_keys - target_keys),
        "update_count": sum(
            source["rows"][key] != target["rows"][key] for key in shared),
        "delete_count": len(target_keys - source_keys),
    }
    result["action"] = (
        "NO_OP" if not any(result[key] for key in (
            "insert_count", "update_count", "delete_count"))
        else "SYNC_REQUIRED"
    )
    return result


def migration_max(connection) -> str:
    row = connection.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
    return str(row[0] or "")


def source_audit(connection, manifest: dict, store_module=None) -> dict:
    expected_tables = sorted(
        table for tables in manifest["categories"].values() for table in tables)
    actual_tables = base_tables(connection)
    if actual_tables != expected_tables:
        raise CatalogSyncRefused(
            "source table inventory differs from the 111-table manifest")
    baseline = manifest["source_baseline"]
    employer_count = int(connection.execute(
        "SELECT COUNT(*) FROM employer_entities").fetchone()[0])
    pending_count = int(connection.execute(
        """SELECT COUNT(*) FROM employer_entities
             WHERE enterprise_nature IS NULL
               AND enterprise_nature_status IN (
                 'PENDING_REVIEW','BLOCKED_CONFLICT','INVALID_SOURCE_ONLY'
               )""").fetchone()[0])
    if employer_count != baseline["employer_entities"]:
        raise CatalogSyncRefused("source employer_entities baseline drift")
    if pending_count != baseline["pending_employers"]:
        raise CatalogSyncRefused("source Pending baseline drift")
    latest = migration_max(connection)
    if latest != baseline["migration_max"]:
        raise CatalogSyncRefused("source migration ledger drift")
    result = {
        "table_count": len(actual_tables),
        "employer_entities": employer_count,
        "pending_employers": pending_count,
        "migration_max": latest,
    }
    if store_module is not None:
        store_connection = store_module.conn()
        try:
            public_jobs = int(store_connection.execute(
                store_module._opportunity_cte(hybrid=True) + """
                SELECT COUNT(*) FROM opportunities
                 WHERE opening_quality<>'unpublished'
                   AND TRIM(COALESCE(position,''))<>''
                """).fetchone()[0])
            company_where = " AND ".join(
                store_module._public_company_predicates("e", jobs_alias="jobs"))
            public_companies = int(store_connection.execute(
                store_module._employer_catalog_cte(hybrid=True) + """
                SELECT COUNT(*) FROM employer_entities e
                LEFT JOIN company_job_aggregates jobs
                  ON jobs.employer_id=e.employer_id
                WHERE """ + company_where).fetchone()[0])
        finally:
            store_connection.close()
        if public_jobs != baseline["hybrid_public_jobs"]:
            raise CatalogSyncRefused("source Hybrid public-job baseline drift")
        if public_companies != baseline["public_companies"]:
            raise CatalogSyncRefused("source public-company baseline drift")
        result.update({
            "hybrid_public_jobs": public_jobs,
            "public_companies": public_companies,
        })
    return result


def load_store_module(source_url: str):
    os.environ.update({
        "DATABASE_BACKEND": "postgresql",
        "DATABASE_URL": read_only_url(source_url),
        "SESSION_SECRET": "catalog-sync-read-only-session-secret",
        "SIGN_SECRET": "catalog-sync-read-only-sign-secret",
        "CSRF_SECRET": "catalog-sync-read-only-csrf-secret",
        "SYNC_SECRET": "catalog-sync-read-only-sync-secret",
    })
    app_dir = str(ROOT / "app")
    if app_dir not in sys.path:
        sys.path.insert(0, app_dir)
    import store
    return store


def build_plan(source, target, manifest: dict, store_module=None) -> dict:
    source_identity = database_identity(source)
    target_identity = database_identity(target)
    if source_identity["transaction_read_only"] != "on":
        raise CatalogSyncRefused("source connection must be read-only")
    if target_identity["transaction_read_only"] != "on":
        raise CatalogSyncRefused("dry-run target connection must be read-only")
    if not 160000 <= target_identity["server_version_num"] < 170000:
        raise CatalogSyncRefused("rehearsal target must run PostgreSQL 16")
    source_summary = source_audit(source, manifest, store_module)
    expected_tables = sorted(
        table for tables in manifest["categories"].values() for table in tables)
    if base_tables(target) != expected_tables:
        raise CatalogSyncRefused("target must have the complete migrated 111-table schema")
    if migration_max(target) != "0026":
        raise CatalogSyncRefused("target migrations v0022-v0026 must be applied first")
    catalog = manifest["categories"]["LOCAL_CATALOG_SYNC"]
    deferred = manifest.get("deferred_columns") or {}
    order = dependency_order(catalog, foreign_keys(target), deferred)
    table_plans = []
    target_key_sets = {}
    source_key_sets = {}
    for table in order:
        source_columns = table_columns(source, table)
        target_columns = table_columns(target, table)
        if source_columns != target_columns:
            raise CatalogSyncRefused(f"column mismatch for catalog table {table}")
        source_pk = primary_key_columns(source, table)
        target_pk = primary_key_columns(target, table)
        if source_pk != target_pk:
            raise CatalogSyncRefused(f"primary-key mismatch for catalog table {table}")
        source_types = postgres_column_types(source, table)
        target_types = postgres_column_types(target, table)
        if source_types != target_types:
            raise CatalogSyncRefused(f"type mismatch for catalog table {table}")
        source_state = table_state(
            source, table, source_columns, source_pk, source_types)
        target_state = table_state(
            target, table, target_columns, target_pk, target_types)
        comparison = compare_states(source_state, target_state)
        comparison.update({"table": table, "primary_key": source_pk})
        table_plans.append(comparison)
        source_key_sets[table] = set(source_state["rows"])
        target_key_sets[table] = set(target_state["rows"])
    blockers = []
    for reference in manifest.get("logical_protected_references") or []:
        target_table = reference["target_table"]
        stale = target_key_sets.get(target_table, set()) - source_key_sets.get(target_table, set())
        if not stale:
            continue
        rows = target.execute(
            "SELECT DISTINCT " + _quote(reference["column"]) +
            " FROM " + _quote(reference["table"]) +
            " WHERE " + _quote(reference["column"]) + " IS NOT NULL"
        ).fetchall()
        referenced = {
            canonical_primary_key(row, [reference["column"]],
                                  [reference["column"]], ["text"])
            for row in rows
        }
        blocked = stale & referenced
        if blocked:
            blockers.append({
                "code": "PRODUCTION_REFERENCE_TO_STALE_CATALOG",
                "table": reference["table"],
                "target_table": target_table,
                "count": len(blocked),
            })
    plan = {
        "mode": "DRY_RUN",
        "database_write_count": 0,
        "manifest_id": manifest["manifest_id"],
        "manifest_sha256": manifest_sha256(manifest),
        "source": source_identity,
        "target": target_identity,
        "source_baseline": source_summary,
        "category_counts": {
            key: len(value) for key, value in manifest["categories"].items()
        },
        "insert_order": order,
        "delete_order": list(reversed(order)),
        "deferred_columns": deferred,
        "tables": table_plans,
        "merge_strategies": manifest["merge_strategies"],
        "rebuild_strategies": manifest["rebuild_strategies"],
        "blockers": blockers,
    }
    plan["planned_changes"] = sum(
        row["insert_count"] + row["update_count"] + row["delete_count"]
        for row in table_plans)
    plan["status"] = "BLOCKED" if blockers else (
        "NO_OP" if plan["planned_changes"] == 0 else "READY_FOR_TEMP_APPLY")
    plan["plan_sha256"] = hashlib.sha256(json.dumps(
        plan, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")).hexdigest()
    return plan


def _stage_name(position: int) -> str:
    return f"catalog_stage_{position:03d}"


def _column_details(connection, table: str) -> list[dict]:
    rows = connection.execute(
        """SELECT column_name,is_generated,is_identity
             FROM information_schema.columns
            WHERE table_schema='public' AND table_name=%s
            ORDER BY ordinal_position""", (table,)).fetchall()
    return [
        {"name": row[0], "generated": row[1], "identity": row[2]}
        for row in rows
    ]


def _copy_to_stage(source, target, table: str, stage: str,
                   columns: list[str], deferred: set[str]) -> None:
    select_columns = [
        ("NULL AS " + _quote(column)) if column in deferred else _quote(column)
        for column in columns
    ]
    copy_out_sql = (
        "COPY (SELECT " + ",".join(select_columns) +
        " FROM " + _quote(table) + ") TO STDOUT "
        "WITH (FORMAT CSV, NULL '\\N', ENCODING 'UTF8')"
    )
    copy_in_sql = (
        "COPY " + _quote(stage) + " (" +
        ",".join(_quote(column) for column in columns) +
        ") FROM STDIN WITH (FORMAT CSV, NULL '\\N', ENCODING 'UTF8')"
    )
    with source.cursor().copy(copy_out_sql) as copy_out:
        with target.cursor().copy(copy_in_sql) as copy_in:
            for block in copy_out:
                copy_in.write(block)


def _delete_sql(table: str, stage: str, primary_key: list[str]) -> str:
    match = " AND ".join(
        "s." + _quote(column) + "=t." + _quote(column)
        for column in primary_key
    )
    return (
        "DELETE FROM " + _quote(table) + " AS t WHERE NOT EXISTS ("
        "SELECT 1 FROM " + _quote(stage) + " AS s WHERE " + match + ")"
    )


def _upsert_sql(table: str, stage: str, columns: list[str],
                primary_key: list[str], deferred: set[str]) -> str:
    quoted_columns = ",".join(_quote(column) for column in columns)
    base = (
        "INSERT INTO " + _quote(table) + " AS current (" + quoted_columns + ") "
        "SELECT " + quoted_columns + " FROM " + _quote(stage) + " WHERE TRUE "
        "ON CONFLICT (" + ",".join(_quote(column) for column in primary_key) + ") "
    )
    mutable = [
        column for column in columns
        if column not in primary_key and column not in deferred
    ]
    if not mutable:
        return base + "DO NOTHING"
    assignments = ",".join(
        _quote(column) + "=EXCLUDED." + _quote(column)
        for column in mutable
    )
    changed = " OR ".join(
        "current." + _quote(column) + " IS DISTINCT FROM EXCLUDED." + _quote(column)
        for column in mutable
    )
    return base + "DO UPDATE SET " + assignments + " WHERE " + changed


def _copy_deferred_stage(source, target, table: str, stage: str,
                         primary_key: list[str], deferred: list[str]) -> None:
    columns = primary_key + deferred
    target.execute(
        "CREATE TEMP TABLE " + _quote(stage) + " AS SELECT " +
        ",".join(_quote(column) for column in columns) + " FROM " +
        _quote(table) + " WITH NO DATA")
    _copy_to_stage(source, target, table, stage, columns, set())


def _update_deferred_sql(table: str, stage: str, primary_key: list[str],
                         deferred: list[str]) -> str:
    assignments = ",".join(
        _quote(column) + "=source." + _quote(column)
        for column in deferred
    )
    key_match = " AND ".join(
        "current." + _quote(column) + "=source." + _quote(column)
        for column in primary_key
    )
    changed = " OR ".join(
        "current." + _quote(column) + " IS DISTINCT FROM source." + _quote(column)
        for column in deferred
    )
    return (
        "UPDATE " + _quote(table) + " AS current SET " + assignments +
        " FROM " + _quote(stage) + " AS source WHERE " + key_match +
        " AND (" + changed + ")"
    )


def _verify_target_matches_plan(target, plan: dict) -> None:
    for row in plan["tables"]:
        state = table_snapshot(target, row["table"])
        expected = {
            "count": row["target_count"],
            "sha256": row["target_sha256"],
        }
        if state != expected:
            raise CatalogSyncRefused(
                f"target drift after dry-run for {row['table']}")


def _verify_catalog_matches_source(target, plan: dict) -> dict:
    result = {}
    for row in plan["tables"]:
        state = table_snapshot(target, row["table"])
        expected = {
            "count": row["source_count"],
            "sha256": row["source_sha256"],
        }
        if state != expected:
            raise CatalogSyncRefused(
                f"post-apply source hash mismatch for {row['table']}")
        result[row["table"]] = state
    return result


def apply_catalog_plan(source, target, manifest: dict, plan: dict,
                       expected_plan_sha256: str,
                       inject_failure_after_table: Optional[str] = None) -> dict:
    if not expected_plan_sha256 or plan["plan_sha256"] != expected_plan_sha256:
        raise CatalogSyncRefused("validated dry-run plan SHA is required")
    if plan["blockers"] or plan["status"] == "BLOCKED":
        raise CatalogSyncRefused("blocked catalog plan cannot be applied")
    if plan["planned_changes"] == 0:
        return {
            "mode": "APPLY", "status": "NO_OP",
            "manifest_id": manifest["manifest_id"],
            "manifest_sha256": manifest_sha256(manifest),
            "plan_sha256": plan["plan_sha256"],
            "planned_writes": 0, "actual_writes": 0,
            "database_write_count": 0,
        }
    catalog = manifest["categories"]["LOCAL_CATALOG_SYNC"]
    preserve = manifest["categories"]["PRODUCTION_PRESERVE"]
    deferred_map = manifest.get("deferred_columns") or {}
    table_plan = {row["table"]: row for row in plan["tables"]}
    if inject_failure_after_table and inject_failure_after_table not in catalog:
        raise CatalogSyncRefused("failure injection table must be in catalog manifest")
    target.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE")
    target.execute("SELECT pg_advisory_xact_lock(%s)", (0x4A6F625243617461,))
    identity = database_identity(target)
    if identity["database"] != plan["target"]["database"] or identity["port"] != 55442:
        raise CatalogSyncRefused("writable target identity changed after dry-run")
    _verify_target_matches_plan(target, plan)
    preserve_before = category_snapshot(target, preserve)
    stage_by_table = {}
    for position, table in enumerate(plan["insert_order"]):
        columns = table_columns(target, table)
        details = _column_details(target, table)
        if any(row["generated"] != "NEVER" for row in details):
            raise CatalogSyncRefused(f"generated catalog column unsupported in {table}")
        stage = _stage_name(position)
        stage_by_table[table] = stage
        target.execute(
            "CREATE TEMP TABLE " + _quote(stage) + " (LIKE " +
            _quote(table) + " INCLUDING DEFAULTS) ON COMMIT DROP")
        _copy_to_stage(
            source, target, table, stage, columns,
            set(deferred_map.get(table, [])),
        )
        staged = int(target.execute(
            "SELECT COUNT(*) FROM " + _quote(stage)).fetchone()[0])
        if staged != table_plan[table]["source_count"]:
            raise CatalogSyncRefused(f"staged row count mismatch for {table}")
    actual_writes = 0
    table_results = []
    for table in plan["delete_order"]:
        primary_key = table_plan[table]["primary_key"]
        cursor = target.execute(_delete_sql(
            table, stage_by_table[table], primary_key))
        deleted = max(int(cursor.rowcount or 0), 0)
        if deleted != table_plan[table]["delete_count"]:
            raise CatalogSyncRefused(f"delete count drift for {table}")
        actual_writes += deleted
    for table in plan["insert_order"]:
        columns = table_columns(target, table)
        primary_key = table_plan[table]["primary_key"]
        deferred = set(deferred_map.get(table, []))
        cursor = target.execute(_upsert_sql(
            table, stage_by_table[table], columns, primary_key, deferred))
        changed = max(int(cursor.rowcount or 0), 0)
        actual_writes += changed
        table_results.append({
            "table": table,
            "deleted": table_plan[table]["delete_count"],
            "upserted": changed,
        })
        if inject_failure_after_table == table:
            raise RuntimeError("injected catalog rehearsal failure after " + table)
    deferred_writes = 0
    for position, (table, deferred) in enumerate(sorted(deferred_map.items())):
        primary_key = table_plan[table]["primary_key"]
        stage = f"catalog_deferred_{position:03d}"
        _copy_deferred_stage(
            source, target, table, stage, primary_key, deferred)
        cursor = target.execute(_update_deferred_sql(
            table, stage, primary_key, deferred))
        changed = max(int(cursor.rowcount or 0), 0)
        deferred_writes += changed
        actual_writes += changed
    catalog_after = _verify_catalog_matches_source(target, plan)
    preserve_after = category_snapshot(target, preserve)
    if preserve_after != preserve_before:
        raise CatalogSyncRefused("PRODUCTION_PRESERVE hash changed during catalog apply")
    return {
        "mode": "APPLY", "status": "APPLIED",
        "manifest_id": manifest["manifest_id"],
        "manifest_sha256": manifest_sha256(manifest),
        "plan_sha256": plan["plan_sha256"],
        "planned_writes": plan["planned_changes"],
        "actual_writes": actual_writes,
        "deferred_fk_writes": deferred_writes,
        "database_write_count": actual_writes,
        "tables": table_results,
        "catalog_after": catalog_after,
        "production_preserve_before": preserve_before,
        "production_preserve_after": preserve_after,
    }


def emit(payload: dict, output: Optional[Path]) -> None:
    rendered = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--source-url", default=DEFAULT_SOURCE_URL)
    parser.add_argument("--target-url", default=DEFAULT_TARGET_URL)
    parser.add_argument("--manifest-only", action="store_true")
    parser.add_argument("--source-only", action="store_true")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--expected-plan-sha256")
    parser.add_argument("--inject-failure-after-table")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    manifest = load_manifest(args.manifest)
    guard_source_url(args.source_url)
    if args.manifest_only:
        emit({
            "mode": "MANIFEST_ONLY",
            "database_write_count": 0,
            "manifest_id": manifest["manifest_id"],
            "manifest_sha256": manifest_sha256(manifest),
            "category_counts": {
                key: len(value) for key, value in manifest["categories"].items()
            },
            "status": "VALID",
        }, args.output)
        return 0
    if not args.source_only:
        guard_target_url(args.target_url)
    if args.apply and args.source_only:
        raise CatalogSyncRefused("apply cannot be combined with source-only")
    if args.inject_failure_after_table and not args.apply:
        raise CatalogSyncRefused("failure injection requires apply mode")
    try:
        import psycopg
    except ImportError as exc:
        raise CatalogSyncRefused("psycopg is required") from exc
    with psycopg.connect(read_only_url(args.source_url)) as source:
        source.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        store_module = load_store_module(args.source_url)
        if args.source_only:
            identity = database_identity(source)
            audit = source_audit(source, manifest, store_module)
            emit({
                "mode": "SOURCE_ONLY",
                "database_write_count": 0,
                "manifest_id": manifest["manifest_id"],
                "source": identity,
                "source_baseline": audit,
                "status": "VALID",
            }, args.output)
            return 0
        with psycopg.connect(read_only_url(args.target_url)) as target:
            target.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            plan = build_plan(source, target, manifest, store_module)
        if not args.apply:
            emit(plan, args.output)
            return 0
        with psycopg.connect(args.target_url) as target:
            result = apply_catalog_plan(
                source, target, manifest, plan,
                args.expected_plan_sha256,
                args.inject_failure_after_table,
            )
            target.commit()
        emit(result, args.output)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except CatalogSyncRefused as exc:
        print(json.dumps({
            "status": "REFUSED", "error": str(exc),
            "database_write_count": 0,
        }, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(2)
