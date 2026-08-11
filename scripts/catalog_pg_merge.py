#!/usr/bin/env python3
"""Plan and apply only the explicitly safe catalog rehearsal merge strategies."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import catalog_pg_sync as sync


BLOCK_ON_CONFLICT_APPEND_TABLES = (
    "company_migration_events",
    "employer_audience_migrations",
    "source_import_batches",
)
PRESERVE_CONFLICT_APPEND_TABLES = (
    "source_import_batch",
)
APPEND_TABLES = BLOCK_ON_CONFLICT_APPEND_TABLES + PRESERVE_CONFLICT_APPEND_TABLES
PRESERVE_TABLES = (
    "schema_migrations",
    "sqlite_import_runs",
    "sqlite_import_tables",
)
VOLATILE_SYSTEM_META_PLAN_KEYS = frozenset({"health_ping"})


def _plan_hash_payload(payload: dict) -> dict:
    value = json.loads(json.dumps(payload, ensure_ascii=False))
    value.pop("plan_sha256", None)
    target_hashes = value.get("system_meta", {}).get("target_key_hashes")
    if isinstance(target_hashes, dict):
        for key in VOLATILE_SYSTEM_META_PLAN_KEYS:
            target_hashes.pop(key, None)
    return value


def _plan_sha(payload: dict) -> str:
    encoded = json.dumps(
        _plan_hash_payload(payload), ensure_ascii=False, sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _state(connection, table: str) -> dict:
    columns = sync.table_columns(connection, table)
    primary_key = sync.primary_key_columns(connection, table)
    return sync.table_state(connection, table, columns, primary_key)


def _target_ledger_status(target, expected_max: str) -> dict:
    app_dir = str(sync.ROOT / "app")
    if app_dir not in sys.path:
        sys.path.insert(0, app_dir)
    from db.migrations import runner
    modules = {module.VERSION: module for module in runner._modules()}
    rows = {
        row[0]: {"name": row[1], "checksum": row[2]}
        for row in target.execute(
            "SELECT version,name,checksum FROM schema_migrations ORDER BY version"
        ).fetchall()
    }
    expected_versions = [
        version for version in sorted(modules) if version <= expected_max
    ]
    pending = [version for version in expected_versions if version not in rows]
    conflicts = [
        version for version in expected_versions
        if version in rows
        and rows[version]["checksum"] not in runner._accepted_checksums(modules[version])
    ]
    target_only = sorted(set(rows) - set(modules))
    return {
        "strategy": "TARGET_AUTHORITATIVE_NO_COPY",
        "expected_max": expected_max,
        "target_max": max(rows) if rows else None,
        "pending": pending,
        "checksum_conflicts": conflicts,
        "target_only_versions": target_only,
        "passed": not pending and not conflicts
        and (max(rows) if rows else None) == expected_max,
    }


def _meta_inventory(connection) -> dict[str, str]:
    return {
        str(row[0]): str(row[1] or "")
        for row in connection.execute(
            "SELECT key,value FROM system_meta ORDER BY key"
        ).fetchall()
    }


def _meta_value_hashes(values: dict[str, str]) -> dict[str, str]:
    return {
        key: hashlib.sha256(value.encode("utf-8")).hexdigest()
        for key, value in sorted(values.items())
    }


def _batch_conflict_references(source, key: str) -> dict[str, int]:
    references = {}
    for table, column in (
        ("job_source_records", "import_batch_id"),
        ("raw_job_source_record", "batch_id"),
        ("source_job_record_versions", "import_batch_id"),
        ("spreadsheet_source_record_versions", "import_batch_id"),
    ):
        count = int(source.execute(
            "SELECT COUNT(*) FROM " + sync._quote(table)
            + " WHERE " + sync._quote(column) + "=%s", (key,),
        ).fetchone()[0])
        if count:
            references[table + "." + column] = count
    return references


def _physical_fk_reference_count(connection, table: str) -> int:
    return int(connection.execute("""
        SELECT COUNT(*)
          FROM information_schema.table_constraints tc
          JOIN information_schema.constraint_column_usage ccu
            ON ccu.constraint_name=tc.constraint_name
           AND ccu.constraint_schema=tc.constraint_schema
         WHERE tc.table_schema='public' AND tc.constraint_type='FOREIGN KEY'
           AND ccu.table_schema='public' AND ccu.table_name=%s
    """, (table,)).fetchone()[0])


def build_merge_plan(source, target, manifest: dict) -> dict:
    strategies = manifest["merge_strategies"]
    for table in BLOCK_ON_CONFLICT_APPEND_TABLES:
        if strategies.get(table) != "APPEND_BY_PRIMARY_KEY_BLOCK_CONFLICT":
            raise sync.CatalogSyncRefused(f"unsafe blocking merge strategy for {table}")
    for table in PRESERVE_CONFLICT_APPEND_TABLES:
        if strategies.get(table) != "APPEND_NEW_PRESERVE_CONFLICTING_TARGET_PK":
            raise sync.CatalogSyncRefused(f"unsafe preserving merge strategy for {table}")
    if strategies.get("schema_migrations") != "TARGET_AUTHORITATIVE_NO_COPY":
        raise sync.CatalogSyncRefused("schema_migrations must be target authoritative")
    if strategies.get("system_meta") != "EXPLICIT_KEY_POLICY_FAIL_CLOSED":
        raise sync.CatalogSyncRefused("system_meta must use the fail-closed key policy")
    append = []
    blockers = []
    for table in APPEND_TABLES:
        if sync.table_columns(source, table) != sync.table_columns(target, table):
            raise sync.CatalogSyncRefused(f"merge column mismatch for {table}")
        source_state = _state(source, table)
        target_state = _state(target, table)
        source_keys = set(source_state["rows"])
        target_keys = set(target_state["rows"])
        shared = source_keys & target_keys
        conflict_keys = sorted(
            key for key in shared
            if source_state["rows"][key] != target_state["rows"][key]
        )
        conflicts = len(conflict_keys)
        row = {
            "table": table,
            "primary_key": sync.primary_key_columns(source, table),
            "source_count": source_state["count"],
            "source_sha256": source_state["sha256"],
            "target_count": target_state["count"],
            "target_sha256": target_state["sha256"],
            "insert_count": len(source_keys - target_keys),
            "conflict_count": conflicts,
            "conflict_action": (
                "PRESERVE_TARGET_SKIP_SOURCE_HISTORY"
                if table in PRESERVE_CONFLICT_APPEND_TABLES
                else "BLOCK"
            ),
            "conflicts": [
                {
                    "primary_key_sha256": sync.canonical_primary_key_sha256(key),
                    "source_row_sha256": source_state["rows"][key],
                    "target_row_sha256": target_state["rows"][key],
                    "semantic_classification": (
                        "HISTORICAL_AGGREGATE_NO_PHYSICAL_FK"
                        if table == "source_import_batch" else ""
                    ),
                    "physical_fk_reference_count": (
                        _physical_fk_reference_count(source, table)
                        if table == "source_import_batch" else None
                    ),
                    "source_catalog_reference_counts": (
                        _batch_conflict_references(
                            source, sync.decode_canonical_text_primary_key(key[0]))
                        if table == "source_import_batch" else {}
                    ),
                    "target_catalog_reference_counts": (
                        _batch_conflict_references(
                            target, sync.decode_canonical_text_primary_key(key[0]))
                        if table == "source_import_batch" else {}
                    ),
                }
                for key in conflict_keys
            ],
        }
        append.append(row)
        if conflicts and table in BLOCK_ON_CONFLICT_APPEND_TABLES:
            blockers.append({
                "table": table,
                "code": "APPEND_PRIMARY_KEY_CONFLICT",
                "count": conflicts,
            })
    ledger = _target_ledger_status(
        target, str(manifest["source_baseline"]["migration_max"]))
    if not ledger["passed"]:
        blockers.append({
            "table": "schema_migrations",
            "code": "TARGET_AUTHORITATIVE_LEDGER_INVALID",
            "count": len(ledger["pending"])
            + len(ledger["checksum_conflicts"]),
        })
    protected = {
        table: sync.table_snapshot(target, table) for table in PRESERVE_TABLES
    }
    meta_policy = manifest["system_meta_key_strategies"]
    classified_keys = {
        key for keys in meta_policy.values() for key in keys
    }
    source_meta = _meta_inventory(source)
    target_meta = _meta_inventory(target)
    unclassified = sorted((set(source_meta) | set(target_meta)) - classified_keys)
    missing_source_replacements = sorted(
        set(meta_policy["CATALOG_REPLACE"]) - set(source_meta))
    missing_target_preserve = sorted(
        set(meta_policy["PRODUCTION_PRESERVE"]) - set(target_meta))
    if unclassified or missing_source_replacements or missing_target_preserve:
        blockers.append({
            "table": "system_meta",
            "code": "SYSTEM_META_KEY_POLICY_INCOMPLETE",
            "count": len(unclassified) + len(missing_source_replacements)
            + len(missing_target_preserve),
        })
    replacements = [
        key for key in meta_policy["CATALOG_REPLACE"]
        if target_meta.get(key) != source_meta.get(key)
    ]
    deprecated = [
        key for key in meta_policy["DEPRECATED"] if key in target_meta
    ]
    if meta_policy["REBUILD"]:
        blockers.append({
            "table": "system_meta",
            "code": "SYSTEM_META_REBUILD_BUILDER_NOT_DEFINED",
            "count": len(meta_policy["REBUILD"]),
        })
    blocked_append_tables = {
        item["table"] for item in blockers
        if item["code"] == "APPEND_PRIMARY_KEY_CONFLICT"
    }
    safe_inserts = sum(
        row["insert_count"] for row in append
        if row["table"] not in blocked_append_tables
    )
    planned_writes = safe_inserts + len(replacements) + len(deprecated)
    plan = {
        "mode": "MERGE_DRY_RUN",
        "manifest_id": manifest["manifest_id"],
        "manifest_sha256": sync.manifest_sha256(manifest),
        "source": sync.database_identity(source),
        "target": sync.database_identity(target),
        "append_tables": append,
        "schema_migrations": ledger,
        "system_meta": {
            "policy": meta_policy,
            "source_key_hashes": _meta_value_hashes(source_meta),
            "target_key_hashes": _meta_value_hashes(target_meta),
            "unclassified_keys": unclassified,
            "missing_source_replacements": missing_source_replacements,
            "missing_target_preserve": missing_target_preserve,
            "replace_keys": replacements,
            "deprecated_keys": deprecated,
        },
        "protected_target": protected,
        "planned_safe_inserts": safe_inserts,
        "planned_writes": planned_writes,
        "blockers": blockers,
        "database_write_count": 0,
        "status": (
            "BLOCKED" if blockers else "NO_OP" if not planned_writes else "READY"
        ),
    }
    plan["plan_sha256"] = _plan_sha(plan)
    return plan


def _verify_append_result(target, plan: dict, blocked_tables: set[str]) -> None:
    for row in plan["append_tables"]:
        if row["table"] in blocked_tables:
            continue
        state = _state(target, row["table"])
        if state["count"] != row["target_count"] + row["insert_count"]:
            raise sync.CatalogSyncRefused(
                f"safe merge count mismatch for {row['table']}")


def apply_safe_merges(source, target, manifest: dict, plan: dict,
                      expected_plan_sha256: str) -> dict:
    if plan["plan_sha256"] != expected_plan_sha256:
        raise sync.CatalogSyncRefused("validated merge plan SHA is required")
    if plan["blockers"]:
        raise sync.CatalogSyncRefused("blocked merge plan cannot be applied")
    if plan["planned_writes"] == 0:
        return {
            "mode": "MERGE_APPLY", "status": "NO_OP",
            "planned_writes": 0, "actual_writes": 0,
            "database_write_count": 0,
            "plan_sha256": plan["plan_sha256"],
        }
    target.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE")
    target.execute("SELECT pg_advisory_xact_lock(%s)", (0x4A6F62524D657267,))
    identity = sync.database_identity(target)
    if identity["port"] != 55442 or identity["database"] != plan["target"]["database"]:
        raise sync.CatalogSyncRefused("merge target identity changed")
    protected_before = {
        table: sync.table_snapshot(target, table) for table in PRESERVE_TABLES
    }
    if protected_before != plan["protected_target"]:
        raise sync.CatalogSyncRefused("merge protected target drift")
    preserve_before = sync.category_snapshot(
        target, manifest["categories"]["PRODUCTION_PRESERVE"])
    catalog_before = sync.category_snapshot(
        target, manifest["categories"]["LOCAL_CATALOG_SYNC"])
    target_meta_before = _meta_inventory(target)
    actual = 0
    rows = []
    for position, row in enumerate(plan["append_tables"]):
        table = row["table"]
        columns = sync.table_columns(target, table)
        primary_key = row["primary_key"]
        stage = f"merge_stage_{position:03d}"
        target.execute(
            "CREATE TEMP TABLE " + sync._quote(stage) + " (LIKE " +
            sync._quote(table) + " INCLUDING DEFAULTS) ON COMMIT DROP")
        sync._copy_to_stage(source, target, table, stage, columns, set())
        match = " AND ".join(
            "current." + sync._quote(column) + "=staged." + sync._quote(column)
            for column in primary_key
        )
        quoted = ",".join(sync._quote(column) for column in columns)
        cursor = target.execute(
            "INSERT INTO " + sync._quote(table) + " (" + quoted + ") "
            "SELECT " + quoted + " FROM " + sync._quote(stage) + " AS staged "
            "WHERE NOT EXISTS (SELECT 1 FROM " + sync._quote(table) +
            " AS current WHERE " + match + ") ON CONFLICT DO NOTHING")
        inserted = max(int(cursor.rowcount or 0), 0)
        if inserted != row["insert_count"]:
            raise sync.CatalogSyncRefused(f"safe merge insert drift for {table}")
        actual += inserted
        rows.append({"table": table, "inserted": inserted})
    _verify_append_result(target, plan, set())
    source_meta = _meta_inventory(source)
    for key in plan["system_meta"]["replace_keys"]:
        cursor = target.execute(
            "UPDATE system_meta SET value=%s WHERE key=%s AND value IS DISTINCT FROM %s",
            (source_meta[key], key, source_meta[key]),
        )
        actual += max(int(cursor.rowcount or 0), 0)
    for key in plan["system_meta"]["deprecated_keys"]:
        cursor = target.execute("DELETE FROM system_meta WHERE key=%s", (key,))
        actual += max(int(cursor.rowcount or 0), 0)
    protected_after = {
        table: sync.table_snapshot(target, table) for table in PRESERVE_TABLES
    }
    if protected_after != protected_before:
        raise sync.CatalogSyncRefused("protected merge tables changed")
    preserve_after = sync.category_snapshot(
        target, manifest["categories"]["PRODUCTION_PRESERVE"])
    catalog_after = sync.category_snapshot(
        target, manifest["categories"]["LOCAL_CATALOG_SYNC"])
    if preserve_after != preserve_before or catalog_after != catalog_before:
        raise sync.CatalogSyncRefused("merge wrote outside its bounded tables")
    policy = manifest["system_meta_key_strategies"]
    target_meta_after = _meta_inventory(target)
    if any(target_meta_after.get(key) != target_meta_before.get(key)
           for key in policy["PRODUCTION_PRESERVE"]):
        raise sync.CatalogSyncRefused("production system_meta key changed")
    if any(target_meta_after.get(key) != source_meta.get(key)
           for key in policy["CATALOG_REPLACE"]):
        raise sync.CatalogSyncRefused("catalog system_meta key was not replaced")
    return {
        "mode": "MERGE_APPLY", "status": "APPLIED",
        "planned_writes": plan["planned_writes"],
        "actual_writes": actual,
        "database_write_count": actual,
        "plan_sha256": plan["plan_sha256"],
        "tables": rows,
        "protected_before": protected_before,
        "protected_after": protected_after,
        "production_preserve_unchanged": preserve_after == preserve_before,
        "catalog_unchanged": catalog_after == catalog_before,
        "system_meta_before_hashes": _meta_value_hashes(target_meta_before),
        "system_meta_after_hashes": _meta_value_hashes(target_meta_after),
    }


def emit(value: dict, output: Optional[Path]) -> None:
    rendered = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, default=sync.DEFAULT_MANIFEST)
    parser.add_argument("--source-url", default=sync.DEFAULT_SOURCE_URL)
    parser.add_argument("--target-url", default=sync.DEFAULT_TARGET_URL)
    parser.add_argument("--apply-safe-merges", action="store_true")
    parser.add_argument("--expected-plan-sha256")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    sync.guard_source_url(args.source_url)
    sync.guard_target_url(args.target_url)
    manifest = sync.load_manifest(args.manifest)
    import psycopg
    with psycopg.connect(sync.read_only_url(args.source_url)) as source:
        source.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        with psycopg.connect(sync.read_only_url(args.target_url)) as target:
            target.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            plan = build_merge_plan(source, target, manifest)
        if not args.apply_safe_merges:
            emit(plan, args.output)
            return 0
        with psycopg.connect(args.target_url) as target:
            result = apply_safe_merges(
                source, target, manifest, plan, args.expected_plan_sha256)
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
        }, ensure_ascii=False))
        raise SystemExit(2)
