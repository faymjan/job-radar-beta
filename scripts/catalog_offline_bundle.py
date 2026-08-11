#!/usr/bin/env python3
"""Export, validate, and import a deterministic offline catalog bundle.

The bundle contains only the 46 ``LOCAL_CATALOG_SYNC`` tables.  It is a
transport for the already-audited catalog synchronization semantics, not a
database backup: production-preserved, merge, rebuild, and user-domain rows
never enter the archive.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import re
import sys
import tarfile
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import catalog_pg_sync as sync


BUNDLE_FORMAT_VERSION = 3
DEFAULT_BUNDLE_TARGET_URL = (
    "postgresql://faymeg@127.0.0.1:55442/"
    "jobradar_rehearsal_production_upgrade_20260808"
)
RUNTIME_ROOT = (sync.ROOT / ".runtime").resolve()
ROOT_FILES = {
    "catalog-bundle-manifest.json",
    "checksums.sha256",
    "export-summary.json",
}
BUNDLE_MANIFEST_KEYS = {
    "bundle_format_version",
    "bundle_semantic_sha256",
    "canonicalization",
    "catalog_semantic_sha256",
    "catalog_sync_manifest_id",
    "catalog_sync_manifest_sha256",
    "source_baseline",
    "source_identity",
    "table_count",
    "total_rows",
    "tables",
    "transport",
}
TABLE_ENTRY_KEYS = {
    "canonical_row_sha256",
    "columns",
    "data_file_sha256",
    "file",
    "postgres_types",
    "primary_key",
    "row_count",
    "table",
    "transport_row_sha256",
}


def _canonical_json(value) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")


def _semantic_sha256(value) -> str:
    return hashlib.sha256(_canonical_json(value)).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _guard_runtime_path(path: Path) -> Path:
    resolved = path.resolve()
    try:
        resolved.relative_to(RUNTIME_ROOT)
    except ValueError as exc:
        raise sync.CatalogSyncRefused(
            "catalog bundle artifacts must stay under .runtime"
        ) from exc
    return resolved


def _column_types(connection, table: str) -> list[dict]:
    return sync.postgres_column_types(connection, table)


def _copy_query(table: str, columns: list[str], primary_key: list[str],
                postgres_types) -> str:
    selected = ",".join(sync._quote(column) for column in columns)
    ordered = sync.primary_key_order_clause(columns, primary_key, postgres_types)
    return (
        "COPY (SELECT " + selected + " FROM " + sync._quote(table)
        + " ORDER BY " + ordered + ") TO STDOUT "
        "WITH (FORMAT CSV, NULL '\\N', ENCODING 'UTF8')"
    )


def _write_copy_csv(connection, table: str, columns: list[str],
                    primary_key: list[str], postgres_types, output: Path) -> None:
    with output.open("wb") as handle:
        with connection.cursor().copy(
                _copy_query(table, columns, primary_key, postgres_types)) as copy:
            for block in copy:
                handle.write(bytes(block))


def _csv_state(path: Path, expected_columns: int) -> dict:
    old_limit = csv.field_size_limit()
    csv.field_size_limit(max(old_limit, 64 * 1024 * 1024))
    count = 0
    digest = hashlib.sha256()
    try:
        with path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.reader(handle)
            for row in reader:
                if len(row) != expected_columns:
                    raise sync.CatalogSyncRefused(
                        f"CSV column count mismatch in {path.name} at row {count + 1}"
                    )
                digest.update(hashlib.sha256(_canonical_json(row)).digest())
                count += 1
    except (csv.Error, UnicodeError) as exc:
        raise sync.CatalogSyncRefused(
            f"invalid UTF-8 COPY CSV: {path.name}"
        ) from exc
    finally:
        csv.field_size_limit(old_limit)
    return {"count": count, "sha256": digest.hexdigest()}


def _catalog_semantic_payload(manifest_sha: str, tables: list[dict]) -> dict:
    return {
        "catalog_sync_manifest_sha256": manifest_sha,
        "canonicalization": sync.canonicalization_contract(),
        "tables": [
            {
                "table": row["table"],
                "columns": row["columns"],
                "primary_key": row["primary_key"],
                "row_count": row["row_count"],
                "canonical_row_sha256": row["canonical_row_sha256"],
            }
            for row in tables
        ],
    }


def _bundle_semantic_payload(bundle: dict) -> dict:
    return {
        key: value for key, value in bundle.items()
        if key not in {"bundle_semantic_sha256"}
    }


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _checksummed_files(bundle: dict) -> list[str]:
    return [
        "catalog-bundle-manifest.json",
        "export-summary.json",
        *[row["file"] for row in bundle["tables"]],
    ]


def export_bundle(source, manifest: dict, output: Path,
                  store_module=None) -> dict:
    if output.exists() and any(output.iterdir()):
        raise sync.CatalogSyncRefused("bundle output directory must be new or empty")
    output.mkdir(parents=True, exist_ok=True)
    tables_dir = output / "tables"
    tables_dir.mkdir()
    identity = sync.database_identity(source)
    if identity["transaction_read_only"] != "on":
        raise sync.CatalogSyncRefused("bundle source connection must be read-only")
    baseline = sync.source_audit(source, manifest, store_module)
    manifest_hash = sync.manifest_sha256(manifest)
    table_entries = []
    for table in manifest["categories"]["LOCAL_CATALOG_SYNC"]:
        columns = sync.table_columns(source, table)
        primary_key = sync.primary_key_columns(source, table)
        if not primary_key:
            raise sync.CatalogSyncRefused(f"catalog table {table} has no primary key")
        postgres_types = _column_types(source, table)
        state = sync.table_state(
            source, table, columns, primary_key, postgres_types)
        relative = f"tables/{table}.csv"
        path = output / relative
        _write_copy_csv(source, table, columns, primary_key, postgres_types, path)
        csv_state = _csv_state(path, len(columns))
        if csv_state["count"] != state["count"]:
            raise sync.CatalogSyncRefused(f"export row count mismatch for {table}")
        table_entries.append({
            "table": table,
            "file": relative,
            "columns": columns,
            "postgres_types": postgres_types,
            "primary_key": primary_key,
            "row_count": state["count"],
            "canonical_row_sha256": state["sha256"],
            "transport_row_sha256": csv_state["sha256"],
            "data_file_sha256": _file_sha256(path),
        })
    catalog_hash = _semantic_sha256(
        _catalog_semantic_payload(manifest_hash, table_entries))
    bundle = {
        "bundle_format_version": BUNDLE_FORMAT_VERSION,
        "canonicalization": sync.canonicalization_contract(),
        "catalog_sync_manifest_id": manifest["manifest_id"],
        "catalog_sync_manifest_sha256": manifest_hash,
        "source_identity": {
            "database": identity["database"],
            "port": identity["port"],
            "server_version_num": identity["server_version_num"],
            "transaction_read_only": identity["transaction_read_only"],
        },
        "source_baseline": baseline,
        "transport": {
            "format": "POSTGRESQL_COPY_CSV",
            "encoding": "UTF8",
            "null": "\\N",
            "header": False,
            "row_order": sync.CANONICAL_PRIMARY_KEY_ORDER_VERSION,
        },
        "table_count": len(table_entries),
        "total_rows": sum(row["row_count"] for row in table_entries),
        "catalog_semantic_sha256": catalog_hash,
        "tables": table_entries,
    }
    bundle["bundle_semantic_sha256"] = _semantic_sha256(
        _bundle_semantic_payload(bundle))
    summary = {
        "mode": "CATALOG_BUNDLE_EXPORT",
        "status": "VALID",
        "database_write_count": 0,
        "bundle_format_version": BUNDLE_FORMAT_VERSION,
        "canonical_row_format": sync.CANONICAL_ROW_FORMAT_VERSION,
        "bundle_semantic_sha256": bundle["bundle_semantic_sha256"],
        "catalog_semantic_sha256": catalog_hash,
        "catalog_sync_manifest_sha256": manifest_hash,
        "table_count": bundle["table_count"],
        "total_rows": bundle["total_rows"],
        "source_baseline": baseline,
    }
    _write_json(output / "catalog-bundle-manifest.json", bundle)
    _write_json(output / "export-summary.json", summary)
    checksums = []
    for relative in _checksummed_files(bundle):
        checksums.append(f"{_file_sha256(output / relative)}  {relative}")
    (output / "checksums.sha256").write_text(
        "\n".join(checksums) + "\n", encoding="ascii")
    return summary


def _parse_checksums(path: Path) -> dict[str, str]:
    rows: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="ascii").splitlines()
    except (OSError, UnicodeError) as exc:
        raise sync.CatalogSyncRefused("invalid checksums.sha256") from exc
    for line in lines:
        parts = line.split("  ", 1)
        if len(parts) != 2:
            raise sync.CatalogSyncRefused("invalid checksums.sha256 line")
        checksum, relative = parts
        if not re.fullmatch(r"[0-9a-f]{64}", checksum):
            raise sync.CatalogSyncRefused("invalid checksum value")
        if relative in rows or relative.startswith("/") or ".." in Path(relative).parts:
            raise sync.CatalogSyncRefused("unsafe or duplicate checksum path")
        rows[relative] = checksum
    return rows


def _actual_bundle_files(root: Path) -> set[str]:
    return {
        path.relative_to(root).as_posix()
        for path in root.rglob("*") if path.is_file()
    }


def validate_bundle(root: Path, manifest: dict) -> dict:
    if not root.is_dir():
        raise sync.CatalogSyncRefused("bundle directory does not exist")
    try:
        bundle = json.loads(
            (root / "catalog-bundle-manifest.json").read_text(encoding="utf-8"))
        summary = json.loads(
            (root / "export-summary.json").read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise sync.CatalogSyncRefused("bundle metadata is unreadable") from exc
    if set(bundle) != BUNDLE_MANIFEST_KEYS:
        raise sync.CatalogSyncRefused("bundle manifest fields are not exact")
    if bundle["bundle_format_version"] != BUNDLE_FORMAT_VERSION:
        raise sync.CatalogSyncRefused("unsupported bundle format version")
    if bundle["canonicalization"] != sync.canonicalization_contract():
        raise sync.CatalogSyncRefused("unsupported canonicalization contract")
    if bundle["transport"] != {
            "format": "POSTGRESQL_COPY_CSV", "encoding": "UTF8",
            "null": "\\N", "header": False,
            "row_order": sync.CANONICAL_PRIMARY_KEY_ORDER_VERSION,
    }:
        raise sync.CatalogSyncRefused("unsupported canonical transport ordering")
    manifest_hash = sync.manifest_sha256(manifest)
    if bundle["catalog_sync_manifest_id"] != manifest["manifest_id"]:
        raise sync.CatalogSyncRefused("bundle manifest id mismatch")
    if bundle["catalog_sync_manifest_sha256"] != manifest_hash:
        raise sync.CatalogSyncRefused("bundle manifest semantic hash mismatch")
    for key, expected in manifest["source_baseline"].items():
        if key in {"database", "port"}:
            continue
        if bundle["source_baseline"].get(key) != expected:
            raise sync.CatalogSyncRefused(f"bundle source baseline mismatch: {key}")
    identity = bundle["source_identity"]
    if (set(identity) != {
            "database", "port", "server_version_num", "transaction_read_only"}
            or identity["database"] != "jobradar_local"
            or identity["port"] != 55441
            or identity["transaction_read_only"] != "on"):
        raise sync.CatalogSyncRefused("bundle source identity is not the golden source")
    expected_tables = manifest["categories"]["LOCAL_CATALOG_SYNC"]
    rows = bundle["tables"]
    if not isinstance(rows, list) or len(rows) != len(expected_tables):
        raise sync.CatalogSyncRefused("bundle must contain exactly 46 catalog tables")
    names = [row.get("table") for row in rows]
    if names != expected_tables or len(names) != len(set(names)):
        raise sync.CatalogSyncRefused("bundle table inventory is incomplete or duplicated")
    if bundle["table_count"] != len(expected_tables):
        raise sync.CatalogSyncRefused("bundle table count mismatch")
    prohibited = set().union(
        manifest["categories"]["PRODUCTION_PRESERVE"],
        manifest["categories"]["REBUILD_AFTER_IMPORT"],
        manifest["categories"]["MERGE_REQUIRED"],
    )
    if prohibited & set(names) or "user_job_matches" in names:
        raise sync.CatalogSyncRefused("bundle contains a prohibited table")
    expected_files = set(ROOT_FILES)
    for row in rows:
        if set(row) != TABLE_ENTRY_KEYS:
            raise sync.CatalogSyncRefused(
                f"bundle table fields are not exact: {row.get('table')}")
        table = row["table"]
        expected_file = f"tables/{table}.csv"
        if row["file"] != expected_file:
            raise sync.CatalogSyncRefused(f"unsafe bundle data path for {table}")
        expected_files.add(expected_file)
        columns = row["columns"]
        primary_key = row["primary_key"]
        if (not columns or len(columns) != len(set(columns))
                or any(not sync.IDENTIFIER.fullmatch(value) for value in columns)):
            raise sync.CatalogSyncRefused(f"invalid column inventory for {table}")
        if not primary_key or any(column not in columns for column in primary_key):
            raise sync.CatalogSyncRefused(f"invalid primary key for {table}")
        types = row["postgres_types"]
        if (not isinstance(types, list)
                or any(not isinstance(item, dict)
                       or set(item) != {"column", "data_type", "udt_name"}
                       for item in types)
                or [item.get("column") for item in types] != columns):
            raise sync.CatalogSyncRefused(f"invalid type inventory for {table}")
        sync.validate_postgres_type_inventory(types)
        path = root / expected_file
        if _file_sha256(path) != row["data_file_sha256"]:
            raise sync.CatalogSyncRefused(f"bundle data checksum mismatch for {table}")
        csv_state = _csv_state(path, len(columns))
        if csv_state["count"] != row["row_count"]:
            raise sync.CatalogSyncRefused(f"bundle row count mismatch for {table}")
        if csv_state["sha256"] != row["transport_row_sha256"]:
            raise sync.CatalogSyncRefused(f"bundle row hash mismatch for {table}")
        for field in ("canonical_row_sha256", "data_file_sha256",
                      "transport_row_sha256"):
            if not re.fullmatch(r"[0-9a-f]{64}", str(row[field])):
                raise sync.CatalogSyncRefused(f"invalid {field} for {table}")
    if _actual_bundle_files(root) != expected_files:
        raise sync.CatalogSyncRefused("bundle contains unknown or missing files")
    checksums = _parse_checksums(root / "checksums.sha256")
    expected_checksum_files = set(_checksummed_files(bundle))
    if set(checksums) != expected_checksum_files:
        raise sync.CatalogSyncRefused("checksum inventory is incomplete")
    for relative, expected in checksums.items():
        if _file_sha256(root / relative) != expected:
            raise sync.CatalogSyncRefused(f"checksum mismatch for {relative}")
    catalog_hash = _semantic_sha256(
        _catalog_semantic_payload(manifest_hash, rows))
    if bundle["catalog_semantic_sha256"] != catalog_hash:
        raise sync.CatalogSyncRefused("catalog semantic hash mismatch")
    bundle_hash = _semantic_sha256(_bundle_semantic_payload(bundle))
    if bundle["bundle_semantic_sha256"] != bundle_hash:
        raise sync.CatalogSyncRefused("bundle semantic hash mismatch")
    total_rows = sum(int(row["row_count"]) for row in rows)
    if bundle["total_rows"] != total_rows:
        raise sync.CatalogSyncRefused("bundle total row count mismatch")
    expected_summary = {
        "mode": "CATALOG_BUNDLE_EXPORT",
        "status": "VALID",
        "database_write_count": 0,
        "bundle_format_version": BUNDLE_FORMAT_VERSION,
        "canonical_row_format": sync.CANONICAL_ROW_FORMAT_VERSION,
        "bundle_semantic_sha256": bundle_hash,
        "catalog_semantic_sha256": catalog_hash,
        "catalog_sync_manifest_sha256": manifest_hash,
        "table_count": len(rows),
        "total_rows": total_rows,
        "source_baseline": bundle["source_baseline"],
    }
    if summary != expected_summary:
        raise sync.CatalogSyncRefused("export summary mismatch")
    return {
        "mode": "CATALOG_BUNDLE_VALIDATE",
        "status": "VALID",
        "database_write_count": 0,
        "table_count": len(rows),
        "total_rows": total_rows,
        "bundle_semantic_sha256": bundle_hash,
        "catalog_semantic_sha256": catalog_hash,
        "bundle": bundle,
    }


def _copy_bundle_file(target, table: str, stage: str, columns: list[str],
                      root: Path) -> None:
    sql = (
        "COPY " + sync._quote(stage) + " ("
        + ",".join(sync._quote(column) for column in columns)
        + ") FROM STDIN WITH (FORMAT CSV, NULL '\\N', ENCODING 'UTF8')"
    )
    with (root / "tables" / f"{table}.csv").open("rb") as handle:
        with target.cursor().copy(sql) as copy:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                copy.write(block)


def _plan_sha(plan: dict) -> str:
    import catalog_pg_merge as merge
    return _semantic_sha256(merge._plan_hash_payload(plan))


def _entry_map(bundle: dict) -> dict[str, dict]:
    return {row["table"]: row for row in bundle["tables"]}


def build_bundle_plan(target, manifest: dict, bundle_root: Path,
                      bundle: dict) -> dict:
    identity = sync.database_identity(target)
    if not 160000 <= identity["server_version_num"] < 170000:
        raise sync.CatalogSyncRefused("rehearsal target must run PostgreSQL 16")
    expected_tables = sorted(
        table for tables in manifest["categories"].values() for table in tables)
    if sync.base_tables(target) != expected_tables:
        raise sync.CatalogSyncRefused("target must have the migrated 111-table schema")
    if sync.migration_max(target) != "0026":
        raise sync.CatalogSyncRefused("target migrations v0022-v0026 are required")
    catalog = manifest["categories"]["LOCAL_CATALOG_SYNC"]
    deferred = manifest.get("deferred_columns") or {}
    order = sync.dependency_order(catalog, sync.foreign_keys(target), deferred)
    entries = _entry_map(bundle)
    source_key_sets = {}
    target_key_sets = {}
    table_plans = []
    for position, table in enumerate(order):
        entry = entries[table]
        columns = sync.table_columns(target, table)
        primary_key = sync.primary_key_columns(target, table)
        if columns != entry["columns"] or primary_key != entry["primary_key"]:
            raise sync.CatalogSyncRefused(f"bundle schema mismatch for {table}")
        if _column_types(target, table) != entry["postgres_types"]:
            raise sync.CatalogSyncRefused(f"bundle type mismatch for {table}")
        stage = f"bundle_plan_{position:03d}"
        target.execute(
            "CREATE TEMP TABLE " + sync._quote(stage) + " (LIKE "
            + sync._quote(table) + " INCLUDING DEFAULTS) ON COMMIT DROP")
        _copy_bundle_file(target, table, stage, columns, bundle_root)
        source_state = sync.table_state(
            target, stage, columns, primary_key, entry["postgres_types"])
        if (source_state["count"] != entry["row_count"]
                or source_state["sha256"] != entry["canonical_row_sha256"]):
            raise sync.CatalogSyncRefused(
                f"typed bundle round-trip mismatch for {table}")
        target_state = sync.table_state(
            target, table, columns, primary_key, entry["postgres_types"])
        comparison = sync.compare_states(source_state, target_state)
        comparison.update({"table": table, "primary_key": primary_key})
        table_plans.append(comparison)
        source_key_sets[table] = set(source_state["rows"])
        target_key_sets[table] = set(target_state["rows"])
    blockers = []
    for reference in manifest.get("logical_protected_references") or []:
        target_table = reference["target_table"]
        stale = target_key_sets.get(target_table, set()) - source_key_sets.get(
            target_table, set())
        if not stale:
            continue
        rows = target.execute(
            "SELECT DISTINCT " + sync._quote(reference["column"])
            + " FROM " + sync._quote(reference["table"])
            + " WHERE " + sync._quote(reference["column"]) + " IS NOT NULL"
        ).fetchall()
        referenced = {(sync._canonical(row[0], "text"),) for row in rows}
        blocked = stale & referenced
        if blocked:
            blockers.append({
                "code": "PRODUCTION_REFERENCE_TO_STALE_CATALOG",
                "table": reference["table"],
                "target_table": target_table,
                "count": len(blocked),
            })
    plan = {
        "mode": "BUNDLE_DRY_RUN",
        "database_write_count": 0,
        "manifest_id": manifest["manifest_id"],
        "manifest_sha256": sync.manifest_sha256(manifest),
        "bundle_semantic_sha256": bundle["bundle_semantic_sha256"],
        "catalog_semantic_sha256": bundle["catalog_semantic_sha256"],
        "source": {
            "kind": "VALIDATED_OFFLINE_BUNDLE",
            "table_count": bundle["table_count"],
            "total_rows": bundle["total_rows"],
        },
        "target": identity,
        "source_baseline": bundle["source_baseline"],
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
        "NO_OP" if not plan["planned_changes"] else "READY_FOR_TEMP_APPLY")
    plan["plan_sha256"] = _plan_sha(plan)
    return plan


def apply_bundle_plan(target, manifest: dict, bundle_root: Path,
                      bundle: dict, plan: dict, expected_plan_sha256: str,
                      inject_failure_after_table: Optional[str] = None,
                      expected_target: Optional[tuple[str, int, str]] = None) -> dict:
    if not expected_plan_sha256 or plan["plan_sha256"] != expected_plan_sha256:
        raise sync.CatalogSyncRefused("validated bundle plan SHA is required")
    if plan["blockers"]:
        raise sync.CatalogSyncRefused("blocked bundle plan cannot be applied")
    if plan["planned_changes"] == 0:
        return {
            "mode": "BUNDLE_APPLY", "status": "NO_OP",
            "planned_writes": 0, "actual_writes": 0,
            "database_write_count": 0,
            "plan_sha256": plan["plan_sha256"],
            "catalog_semantic_sha256": bundle["catalog_semantic_sha256"],
        }
    catalog = manifest["categories"]["LOCAL_CATALOG_SYNC"]
    preserve = manifest["categories"]["PRODUCTION_PRESERVE"]
    deferred_map = manifest.get("deferred_columns") or {}
    if inject_failure_after_table and inject_failure_after_table not in catalog:
        raise sync.CatalogSyncRefused("failure injection table is outside catalog")
    target.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE")
    target.execute("SELECT pg_advisory_xact_lock(%s)", (0x4A6F625243617461,))
    identity = sync.database_identity(target)
    expected_port = expected_target[1] if expected_target else 55442
    expected_database = expected_target[2] if expected_target else plan["target"]["database"]
    if (identity["port"] != expected_port
            or identity["database"] != expected_database
            or identity["port"] != plan["target"]["port"]
            or identity["database"] != plan["target"]["database"]):
        raise sync.CatalogSyncRefused("bundle target identity changed after dry-run")
    sync._verify_target_matches_plan(target, plan)
    preserve_before = sync.category_snapshot(target, preserve)
    table_plan = {row["table"]: row for row in plan["tables"]}
    entries = _entry_map(bundle)
    stage_by_table = {}
    deferred_stage_by_table = {}
    for position, table in enumerate(plan["insert_order"]):
        columns = entries[table]["columns"]
        details = sync._column_details(target, table)
        if any(row["generated"] != "NEVER" for row in details):
            raise sync.CatalogSyncRefused(
                f"generated catalog column unsupported in {table}")
        stage = sync._stage_name(position)
        stage_by_table[table] = stage
        target.execute(
            "CREATE TEMP TABLE " + sync._quote(stage) + " (LIKE "
            + sync._quote(table) + " INCLUDING DEFAULTS) ON COMMIT DROP")
        _copy_bundle_file(target, table, stage, columns, bundle_root)
        if int(target.execute(
                "SELECT COUNT(*) FROM " + sync._quote(stage)).fetchone()[0]) \
                != table_plan[table]["source_count"]:
            raise sync.CatalogSyncRefused(f"staged row count mismatch for {table}")
        deferred = deferred_map.get(table, [])
        if deferred:
            primary_key = table_plan[table]["primary_key"]
            deferred_stage = f"bundle_deferred_{position:03d}"
            deferred_stage_by_table[table] = deferred_stage
            selected = primary_key + deferred
            target.execute(
                "CREATE TEMP TABLE " + sync._quote(deferred_stage)
                + " AS SELECT " + ",".join(sync._quote(column) for column in selected)
                + " FROM " + sync._quote(stage))
            target.execute(
                "UPDATE " + sync._quote(stage) + " SET "
                + ",".join(sync._quote(column) + "=NULL" for column in deferred))
    actual_writes = 0
    table_results = []
    for table in plan["delete_order"]:
        cursor = target.execute(sync._delete_sql(
            table, stage_by_table[table], table_plan[table]["primary_key"]))
        deleted = max(int(cursor.rowcount or 0), 0)
        if deleted != table_plan[table]["delete_count"]:
            raise sync.CatalogSyncRefused(f"delete count drift for {table}")
        actual_writes += deleted
    for table in plan["insert_order"]:
        columns = entries[table]["columns"]
        deferred = set(deferred_map.get(table, []))
        cursor = target.execute(sync._upsert_sql(
            table, stage_by_table[table], columns,
            table_plan[table]["primary_key"], deferred))
        changed = max(int(cursor.rowcount or 0), 0)
        actual_writes += changed
        table_results.append({
            "table": table,
            "deleted": table_plan[table]["delete_count"],
            "upserted": changed,
        })
        if inject_failure_after_table == table:
            raise RuntimeError("injected bundle failure after " + table)
    deferred_writes = 0
    for table, deferred in sorted(deferred_map.items()):
        cursor = target.execute(sync._update_deferred_sql(
            table, deferred_stage_by_table[table],
            table_plan[table]["primary_key"], deferred))
        changed = max(int(cursor.rowcount or 0), 0)
        deferred_writes += changed
        actual_writes += changed
    catalog_after = sync._verify_catalog_matches_source(target, plan)
    preserve_after = sync.category_snapshot(target, preserve)
    if preserve_after != preserve_before:
        raise sync.CatalogSyncRefused(
            "PRODUCTION_PRESERVE hash changed during bundle apply")
    final_hash = _semantic_sha256(
        _catalog_semantic_payload(sync.manifest_sha256(manifest), [
            {**entries[table],
             "row_count": catalog_after[table]["count"],
             "canonical_row_sha256": catalog_after[table]["sha256"]}
            for table in manifest["categories"]["LOCAL_CATALOG_SYNC"]
        ]))
    if final_hash != bundle["catalog_semantic_sha256"]:
        raise sync.CatalogSyncRefused("bundle final catalog semantic hash mismatch")
    return {
        "mode": "BUNDLE_APPLY", "status": "APPLIED",
        "manifest_id": manifest["manifest_id"],
        "manifest_sha256": sync.manifest_sha256(manifest),
        "bundle_semantic_sha256": bundle["bundle_semantic_sha256"],
        "catalog_semantic_sha256": final_hash,
        "live_source_final_hash": bundle["catalog_semantic_sha256"],
        "bundle_source_final_hash": final_hash,
        "source_hashes_equal": final_hash == bundle["catalog_semantic_sha256"],
        "plan_sha256": plan["plan_sha256"],
        "planned_writes": plan["planned_changes"],
        "actual_writes": actual_writes,
        "deferred_fk_writes": deferred_writes,
        "database_write_count": actual_writes,
        "tables": table_results,
        "production_preserve_before": preserve_before,
        "production_preserve_after": preserve_after,
    }


def _opening_fingerprint(target) -> str:
    app_dir = str(sync.ROOT / "app")
    if app_dir not in sys.path:
        sys.path.insert(0, app_dir)
    import opening_normalization
    row = target.execute(
        "SELECT COUNT(*),COALESCE(SUM(job_version),0) FROM jobs").fetchone()
    return f"{opening_normalization.EXTRACTION_VERSION}:{int(row[0])}:{int(row[1])}"


def _bundle_generation(bundle: dict) -> str:
    return str(int(bundle["catalog_semantic_sha256"][:15], 16))


def build_bundle_merge_plan(target, manifest: dict, bundle: dict) -> dict:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import catalog_pg_merge as merge
    identity = sync.database_identity(target)
    entries = _entry_map(bundle)
    for table in manifest["categories"]["LOCAL_CATALOG_SYNC"]:
        snapshot = sync.table_snapshot(target, table)
        entry = entries[table]
        if snapshot != {
                "count": entry["row_count"],
                "sha256": entry["canonical_row_sha256"]}:
            raise sync.CatalogSyncRefused(
                f"bundle catalog must be applied before offline merge: {table}")
    ledger = merge._target_ledger_status(
        target, str(manifest["source_baseline"]["migration_max"]))
    blockers = []
    if not ledger["passed"]:
        blockers.append({
            "table": "schema_migrations",
            "code": "TARGET_AUTHORITATIVE_LEDGER_INVALID",
            "count": len(ledger["pending"]) + len(ledger["checksum_conflicts"]),
        })
    policy = manifest["system_meta_key_strategies"]
    target_meta = merge._meta_inventory(target)
    classified = {key for values in policy.values() for key in values}
    unclassified = sorted(set(target_meta) - classified)
    missing_preserve = sorted(set(policy["PRODUCTION_PRESERVE"]) - set(target_meta))
    if unclassified or missing_preserve or policy["REBUILD"]:
        blockers.append({
            "table": "system_meta",
            "code": "SYSTEM_META_KEY_POLICY_INCOMPLETE",
            "count": len(unclassified) + len(missing_preserve) + len(policy["REBUILD"]),
        })
    desired = {
        "catalog_data_generation": _bundle_generation(bundle),
        "opening_normalization_fingerprint": _opening_fingerprint(target),
    }
    if set(desired) != set(policy["CATALOG_REPLACE"]):
        raise sync.CatalogSyncRefused("offline system_meta derivation is incomplete")
    replace_keys = sorted(
        key for key, value in desired.items() if target_meta.get(key) != value)
    deprecated = sorted(key for key in policy["DEPRECATED"] if key in target_meta)
    protected = {
        table: sync.table_snapshot(target, table)
        for table in merge.PRESERVE_TABLES
    }
    plan = {
        "mode": "BUNDLE_MERGE_DRY_RUN",
        "database_write_count": 0,
        "manifest_id": manifest["manifest_id"],
        "manifest_sha256": sync.manifest_sha256(manifest),
        "bundle_semantic_sha256": bundle["bundle_semantic_sha256"],
        "target": identity,
        "schema_migrations": ledger,
        "merge_table_transport": {
            table: "TARGET_PRESERVE_NO_BUNDLE_DATA"
            for table in manifest["categories"]["MERGE_REQUIRED"]
            if table != "system_meta"
        },
        "system_meta": {
            "policy": policy,
            "target_key_hashes": merge._meta_value_hashes(target_meta),
            "desired_value_hashes": merge._meta_value_hashes(desired),
            "unclassified_keys": unclassified,
            "missing_target_preserve": missing_preserve,
            "replace_keys": replace_keys,
            "deprecated_keys": deprecated,
        },
        "desired_system_meta": desired,
        "protected_target": protected,
        "planned_writes": len(replace_keys) + len(deprecated),
        "blockers": blockers,
    }
    plan["status"] = "BLOCKED" if blockers else (
        "NO_OP" if not plan["planned_writes"] else "READY")
    plan["plan_sha256"] = _plan_sha(plan)
    return plan


def apply_bundle_merge(target, manifest: dict, plan: dict,
                       expected_plan_sha256: str,
                       expected_target: Optional[tuple[str, int, str]] = None) -> dict:
    if plan["plan_sha256"] != expected_plan_sha256:
        raise sync.CatalogSyncRefused("validated offline merge plan SHA is required")
    if plan["blockers"]:
        raise sync.CatalogSyncRefused("blocked offline merge plan cannot be applied")
    if not plan["planned_writes"]:
        return {
            "mode": "BUNDLE_MERGE_APPLY", "status": "NO_OP",
            "planned_writes": 0, "actual_writes": 0,
            "database_write_count": 0, "plan_sha256": plan["plan_sha256"],
        }
    import catalog_pg_merge as merge
    target.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE")
    target.execute("SELECT pg_advisory_xact_lock(%s)", (0x4A6F62524F66666C,))
    identity = sync.database_identity(target)
    expected_port = expected_target[1] if expected_target else 55442
    expected_database = expected_target[2] if expected_target else plan["target"]["database"]
    if (identity["port"] != expected_port
            or identity["database"] != expected_database
            or identity["port"] != plan["target"]["port"]
            or identity["database"] != plan["target"]["database"]):
        raise sync.CatalogSyncRefused("offline merge target identity changed")
    protected_before = {
        table: sync.table_snapshot(target, table) for table in merge.PRESERVE_TABLES
    }
    if protected_before != plan["protected_target"]:
        raise sync.CatalogSyncRefused("offline merge protected target drift")
    preserve_before = sync.category_snapshot(
        target, manifest["categories"]["PRODUCTION_PRESERVE"])
    catalog_before = sync.category_snapshot(
        target, manifest["categories"]["LOCAL_CATALOG_SYNC"])
    merge_tables = [
        table for table in manifest["categories"]["MERGE_REQUIRED"]
        if table != "system_meta"
    ]
    merge_before = sync.category_snapshot(target, merge_tables)
    target_meta_before = merge._meta_inventory(target)
    actual = 0
    for key in plan["system_meta"]["replace_keys"]:
        value = plan["desired_system_meta"][key]
        cursor = target.execute(
            """INSERT INTO system_meta(key,value) VALUES(%s,%s)
               ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value
               WHERE system_meta.value IS DISTINCT FROM EXCLUDED.value""",
            (key, value),
        )
        actual += max(int(cursor.rowcount or 0), 0)
    for key in plan["system_meta"]["deprecated_keys"]:
        cursor = target.execute("DELETE FROM system_meta WHERE key=%s", (key,))
        actual += max(int(cursor.rowcount or 0), 0)
    preserve_after = sync.category_snapshot(
        target, manifest["categories"]["PRODUCTION_PRESERVE"])
    catalog_after = sync.category_snapshot(
        target, manifest["categories"]["LOCAL_CATALOG_SYNC"])
    merge_after = sync.category_snapshot(target, merge_tables)
    if preserve_after != preserve_before or catalog_after != catalog_before:
        raise sync.CatalogSyncRefused("offline merge wrote outside system_meta")
    if merge_after != merge_before:
        raise sync.CatalogSyncRefused("offline merge changed a preserved merge table")
    policy = manifest["system_meta_key_strategies"]
    target_meta_after = merge._meta_inventory(target)
    if any(target_meta_after.get(key) != target_meta_before.get(key)
           for key in policy["PRODUCTION_PRESERVE"]):
        raise sync.CatalogSyncRefused("production system_meta key changed")
    if any(target_meta_after.get(key) != plan["desired_system_meta"][key]
           for key in policy["CATALOG_REPLACE"]):
        raise sync.CatalogSyncRefused("offline system_meta rebuild failed")
    if actual != plan["planned_writes"]:
        raise sync.CatalogSyncRefused("offline merge write count drift")
    return {
        "mode": "BUNDLE_MERGE_APPLY", "status": "APPLIED",
        "planned_writes": plan["planned_writes"], "actual_writes": actual,
        "database_write_count": actual, "plan_sha256": plan["plan_sha256"],
        "production_preserve_unchanged": True,
        "catalog_unchanged": True,
        "non_system_merge_tables_unchanged": True,
        "system_meta_before_hashes": merge._meta_value_hashes(target_meta_before),
        "system_meta_after_hashes": merge._meta_value_hashes(target_meta_after),
    }


def pack_bundle(root: Path, output: Path) -> dict:
    files = sorted(_actual_bundle_files(root))
    if not files:
        raise sync.CatalogSyncRefused("cannot archive an empty bundle")
    with output.open("wb") as raw:
        with gzip.GzipFile(fileobj=raw, mode="wb", filename="", mtime=0) as zipped:
            with tarfile.open(fileobj=zipped, mode="w", format=tarfile.PAX_FORMAT) as tar:
                for relative in files:
                    path = root / relative
                    info = tar.gettarinfo(str(path), arcname=relative)
                    info.uid = 0
                    info.gid = 0
                    info.uname = ""
                    info.gname = ""
                    info.mtime = 0
                    info.mode = 0o644
                    with path.open("rb") as handle:
                        tar.addfile(info, handle)
    return {
        "mode": "CATALOG_BUNDLE_PACK",
        "status": "VALID",
        "archive": str(output),
        "archive_size": output.stat().st_size,
        "archive_sha256": _file_sha256(output),
        "file_count": len(files),
        "database_write_count": 0,
    }


def emit(payload: dict, output: Optional[Path]) -> None:
    rendered = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, default=sync.DEFAULT_MANIFEST)
    subparsers = parser.add_subparsers(dest="command", required=True)

    export_parser = subparsers.add_parser("export")
    export_parser.add_argument("--source-url", default=sync.DEFAULT_SOURCE_URL)
    export_parser.add_argument("--bundle-dir", type=Path, required=True)
    export_parser.add_argument("--output", type=Path)

    validate_parser = subparsers.add_parser("validate")
    validate_parser.add_argument("--bundle-dir", type=Path, required=True)
    validate_parser.add_argument("--output", type=Path)

    for name in ("plan", "apply", "merge-plan", "merge-apply"):
        command = subparsers.add_parser(name)
        command.add_argument("--bundle-dir", type=Path, required=True)
        command.add_argument("--target-url", default=DEFAULT_BUNDLE_TARGET_URL)
        command.add_argument("--output", type=Path)
        if name in ("apply", "merge-apply"):
            command.add_argument("--expected-plan-sha256", required=True)
        if name == "apply":
            command.add_argument("--inject-failure-after-table")

    pack_parser = subparsers.add_parser("pack")
    pack_parser.add_argument("--bundle-dir", type=Path, required=True)
    pack_parser.add_argument("--archive", type=Path, required=True)
    pack_parser.add_argument("--output", type=Path)

    args = parser.parse_args()
    manifest = sync.load_manifest(args.manifest)
    if args.command == "export":
        sync.guard_source_url(args.source_url)
        root = _guard_runtime_path(args.bundle_dir)
        try:
            import psycopg
        except ImportError as exc:
            raise sync.CatalogSyncRefused("psycopg is required") from exc
        with psycopg.connect(sync.read_only_url(args.source_url)) as source:
            source.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            store = sync.load_store_module(args.source_url)
            result = export_bundle(source, manifest, root, store)
        emit(result, args.output)
        return 0
    root = _guard_runtime_path(args.bundle_dir)
    validated = validate_bundle(root, manifest)
    if args.command == "validate":
        result = dict(validated)
        result.pop("bundle")
        emit(result, args.output)
        return 0
    if args.command == "pack":
        archive = _guard_runtime_path(args.archive)
        result = pack_bundle(root, archive)
        emit(result, args.output)
        return 0
    sync.guard_target_url(args.target_url)
    import psycopg
    bundle = validated["bundle"]
    if args.command in ("plan", "apply"):
        with psycopg.connect(args.target_url) as target:
            target.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            plan = build_bundle_plan(target, manifest, root, bundle)
            target.rollback()
        if args.command == "plan":
            emit(plan, args.output)
            return 0
        with psycopg.connect(args.target_url) as target:
            result = apply_bundle_plan(
                target, manifest, root, bundle, plan,
                args.expected_plan_sha256, args.inject_failure_after_table)
            target.commit()
        emit(result, args.output)
        return 0
    with psycopg.connect(sync.read_only_url(args.target_url)) as target:
        target.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        plan = build_bundle_merge_plan(target, manifest, bundle)
    if args.command == "merge-plan":
        emit(plan, args.output)
        return 0
    with psycopg.connect(args.target_url) as target:
        result = apply_bundle_merge(
            target, manifest, plan, args.expected_plan_sha256)
        target.commit()
    emit(result, args.output)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except sync.CatalogSyncRefused as exc:
        print(json.dumps({
            "status": "REFUSED", "error": str(exc),
            "database_write_count": 0,
        }, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(2)
