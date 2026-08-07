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


APPEND_TABLES = (
    "company_migration_events",
    "employer_audience_migrations",
    "source_import_batch",
    "source_import_batches",
)
PRESERVE_TABLES = (
    "schema_migrations",
    "sqlite_import_runs",
    "sqlite_import_tables",
    "system_meta",
)


def _plan_sha(payload: dict) -> str:
    value = dict(payload)
    value.pop("plan_sha256", None)
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _state(connection, table: str) -> dict:
    columns = sync.table_columns(connection, table)
    primary_key = sync.primary_key_columns(connection, table)
    return sync.table_state(connection, table, columns, primary_key)


def build_merge_plan(source, target, manifest: dict) -> dict:
    strategies = manifest["merge_strategies"]
    for table in APPEND_TABLES:
        if strategies.get(table) != "APPEND_BY_PRIMARY_KEY_BLOCK_CONFLICT":
            raise sync.CatalogSyncRefused(f"unsafe merge strategy for {table}")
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
        conflicts = sum(
            source_state["rows"][key] != target_state["rows"][key]
            for key in shared
        )
        row = {
            "table": table,
            "primary_key": sync.primary_key_columns(source, table),
            "source_count": source_state["count"],
            "source_sha256": source_state["sha256"],
            "target_count": target_state["count"],
            "target_sha256": target_state["sha256"],
            "insert_count": len(source_keys - target_keys),
            "conflict_count": conflicts,
        }
        append.append(row)
        if conflicts:
            blockers.append({
                "table": table,
                "code": "APPEND_PRIMARY_KEY_CONFLICT",
                "count": conflicts,
            })
    source_ledger = {
        row[0]: (row[1], row[2]) for row in source.execute(
            "SELECT version,name,checksum FROM schema_migrations").fetchall()
    }
    target_ledger = {
        row[0]: (row[1], row[2]) for row in target.execute(
            "SELECT version,name,checksum FROM schema_migrations").fetchall()
    }
    ledger_conflicts = sorted(
        version for version in set(source_ledger) & set(target_ledger)
        if source_ledger[version] != target_ledger[version]
    )
    if ledger_conflicts:
        blockers.append({
            "table": "schema_migrations",
            "code": "TARGET_LEDGER_CHECKSUM_CONFLICT",
            "count": len(ledger_conflicts),
        })
    protected = {
        table: sync.table_snapshot(target, table) for table in PRESERVE_TABLES
    }
    blockers.append({
        "table": "system_meta",
        "code": "EXPLICIT_KEY_ALLOWLIST_NOT_DEFINED",
        "count": 1,
    })
    blocked_append_tables = {
        item["table"] for item in blockers
        if item["code"] == "APPEND_PRIMARY_KEY_CONFLICT"
    }
    safe_inserts = sum(
        row["insert_count"] for row in append
        if row["table"] not in blocked_append_tables
    )
    plan = {
        "mode": "MERGE_DRY_RUN",
        "manifest_id": manifest["manifest_id"],
        "manifest_sha256": sync.manifest_sha256(manifest),
        "source": sync.database_identity(source),
        "target": sync.database_identity(target),
        "append_tables": append,
        "protected_target": protected,
        "planned_safe_inserts": safe_inserts,
        "blockers": blockers,
        "database_write_count": 0,
        "status": "PARTIAL_READY" if safe_inserts else "BLOCKED",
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
    blocked_tables = {item["table"] for item in plan["blockers"]}
    if plan["planned_safe_inserts"] == 0:
        return {
            "mode": "MERGE_APPLY", "status": "NO_OP",
            "planned_writes": 0, "actual_writes": 0,
            "database_write_count": 0,
            "blocked_tables": sorted(blocked_tables),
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
    actual = 0
    rows = []
    for position, row in enumerate(plan["append_tables"]):
        table = row["table"]
        if table in blocked_tables:
            rows.append({"table": table, "status": "BLOCKED", "inserted": 0})
            continue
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
    _verify_append_result(target, plan, blocked_tables)
    protected_after = {
        table: sync.table_snapshot(target, table) for table in PRESERVE_TABLES
    }
    if protected_after != protected_before:
        raise sync.CatalogSyncRefused("protected merge tables changed")
    return {
        "mode": "MERGE_APPLY", "status": "PARTIAL_APPLIED",
        "planned_writes": plan["planned_safe_inserts"],
        "actual_writes": actual,
        "database_write_count": actual,
        "blocked_tables": sorted(blocked_tables),
        "plan_sha256": plan["plan_sha256"],
        "tables": rows,
        "protected_before": protected_before,
        "protected_after": protected_after,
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
