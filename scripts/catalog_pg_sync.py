#!/usr/bin/env python3
"""Plan a catalog-only PostgreSQL-to-PostgreSQL synchronization.

This command is deliberately dry-run only.  It validates the fixed local
golden source, an isolated PostgreSQL 16 rehearsal target, the table manifest,
column parity, FK ordering, protected production references, and deterministic
row hashes.  The write executor is enabled only after this plan has been
validated against a restored production backup in the isolated rehearsal.
"""

from __future__ import annotations

import argparse
import datetime as dt
import decimal
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = ROOT / "deploy" / "catalog-sync-manifest-v1.json"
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


def _canonical(value):
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, decimal.Decimal):
        return str(value)
    if isinstance(value, (dt.date, dt.datetime, dt.time)):
        return value.isoformat()
    if isinstance(value, memoryview):
        value = value.tobytes()
    if isinstance(value, bytes):
        return {"bytes_sha256": hashlib.sha256(value).hexdigest()}
    if isinstance(value, (list, tuple)):
        return [_canonical(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _canonical(item) for key, item in sorted(value.items())}
    return str(value)


def _row_digest(row) -> str:
    encoded = json.dumps(
        [_canonical(value) for value in row], ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _quote(name: str) -> str:
    if not IDENTIFIER.fullmatch(name):
        raise CatalogSyncRefused(f"unsafe identifier: {name!r}")
    return '"' + name + '"'


def database_identity(connection) -> dict:
    row = connection.execute(
        """SELECT current_database(),inet_server_port(),
                  current_setting('server_version_num')::integer,
                  current_setting('transaction_read_only')"""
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


def table_state(connection, table: str, columns: list[str], pk_columns: list[str]) -> dict:
    if not pk_columns:
        raise CatalogSyncRefused(f"catalog table {table} has no primary key")
    positions = [columns.index(column) for column in pk_columns]
    query = "SELECT " + ",".join(_quote(column) for column in columns)
    query += " FROM " + _quote(table)
    query += " ORDER BY " + ",".join(_quote(column) for column in pk_columns)
    rows: dict[tuple, str] = {}
    digest = hashlib.sha256()
    cursor = connection.cursor(name="catalog_hash_" + table)
    cursor.execute(query)
    for row in cursor:
        key = tuple(_canonical(row[index]) for index in positions)
        row_hash = _row_digest(row)
        if key in rows:
            raise CatalogSyncRefused(f"duplicate primary key in {table}: {key!r}")
        rows[key] = row_hash
        digest.update(json.dumps(key, ensure_ascii=False, default=str).encode("utf-8"))
        digest.update(row_hash.encode("ascii"))
    cursor.close()
    return {"count": len(rows), "sha256": digest.hexdigest(), "rows": rows}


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
        source_state = table_state(source, table, source_columns, source_pk)
        target_state = table_state(target, table, target_columns, target_pk)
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
        referenced = {( _canonical(row[0]), ) for row in rows}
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
    try:
        import psycopg
    except ImportError as exc:
        raise CatalogSyncRefused("psycopg is required") from exc
    with psycopg.connect(read_only_url(args.source_url)) as source:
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
            emit(build_plan(source, target, manifest, store_module), args.output)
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
