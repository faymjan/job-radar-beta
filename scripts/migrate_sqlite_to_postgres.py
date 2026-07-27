#!/usr/bin/env python3
"""Safely copy an immutable JobRadar SQLite snapshot into PostgreSQL.

The source is always opened read-only and immutable.  Target writes are
table-atomic, dependency ordered, and recorded in the PostgreSQL import ledger
so an interrupted run can safely resume without overwriting existing rows.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import sys
import traceback


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
sys.path.insert(0, APP)

IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
LEDGER_TABLES = {
    "schema_migrations", "sqlite_import_runs", "sqlite_import_tables",
}
BUSINESS_UNIQUE_CHECKS = (
    ("job_source_records", ("source_id", "source_record_key"),
     "source_record_key IS NOT NULL"),
    ("sync_upload_receipts_v2", ("client_id", "idempotency_key"), None),
    ("sync_source_uploads",
     ("source_id", "source_payload_hash", "snapshot_scope"), None),
    ("source_record_revisions",
     ("source_id", "source_record_key", "revision_number"), None),
    ("canonical_job_source_links",
     ("canonical_job_id", "record_version_id"), None),
)


class MigrationRefused(RuntimeError):
    pass


def quote_identifier(value):
    if not IDENTIFIER.fullmatch(str(value or "")):
        raise MigrationRefused(f"unsafe SQL identifier: {value!r}")
    return '"' + value + '"'


def utc_now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def sha256_file(path, chunk_size=4 * 1024 * 1024):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def path_hash(path):
    return hashlib.sha256(os.path.realpath(path).encode("utf-8")).hexdigest()


def short_key(value):
    return hashlib.sha256(repr(value).encode("utf-8")).hexdigest()[:12]


def source_is_named_snapshot(path):
    lowered = os.path.basename(path).lower()
    return any(marker in lowered for marker in ("snapshot", "backup", "copy"))


def open_source(path, snapshot_confirmed=False):
    resolved = os.path.realpath(path)
    if not os.path.isfile(resolved):
        raise MigrationRefused(f"SQLite source does not exist: {resolved}")
    if not snapshot_confirmed and not source_is_named_snapshot(resolved):
        raise MigrationRefused(
            "source filename is not recognizable as a snapshot; create a "
            "consistent backup or pass --source-snapshot-confirmed after "
            "independently verifying the file is not being written")
    sidecars = [
        candidate for candidate in (resolved + "-wal", resolved + "-shm")
        if os.path.exists(candidate) and os.path.getsize(candidate) > 0
    ]
    if sidecars:
        raise MigrationRefused(
            "source has active SQLite WAL/SHM sidecars and is not an immutable "
            f"snapshot: {', '.join(os.path.basename(item) for item in sidecars)}")
    uri = "file:" + resolved.replace("?", "%3f") + "?mode=ro&immutable=1"
    connection = sqlite3.connect(uri, uri=True)
    connection.row_factory = sqlite3.Row
    quick = connection.execute("PRAGMA quick_check").fetchone()[0]
    if str(quick).lower() != "ok":
        connection.close()
        raise MigrationRefused(f"SQLite quick_check failed: {quick}")
    foreign_key_errors = connection.execute("PRAGMA foreign_key_check").fetchall()
    if foreign_key_errors:
        connection.close()
        raise MigrationRefused(
            f"SQLite source has {len(foreign_key_errors)} foreign-key violation(s)")
    return resolved, connection


def source_tables(connection):
    return [
        row["name"] for row in connection.execute(
            """SELECT name FROM sqlite_master
                 WHERE type='table' AND name NOT LIKE 'sqlite_%'
                 ORDER BY name""")
    ]


def source_columns(connection, table):
    rows = connection.execute(
        f"PRAGMA table_info({quote_identifier(table)})").fetchall()
    return [{
        "name": row["name"],
        "declared_type": str(row["type"] or "").upper(),
        "not_null": bool(row["notnull"]),
        "default": row["dflt_value"],
        "pk_order": int(row["pk"] or 0),
    } for row in rows]


def dependency_order(connection, selected):
    selected = set(selected)
    dependencies = {}
    for table in selected:
        references = {
            row["table"] for row in connection.execute(
                f"PRAGMA foreign_key_list({quote_identifier(table)})").fetchall()
        }
        dependencies[table] = (references & selected) - {table}
    result, pending = [], set(selected)
    while pending:
        ready = sorted(
            table for table in pending if not (dependencies[table] & pending))
        if not ready:
            cycle = {
                table: sorted(dependencies[table] & pending)
                for table in sorted(pending)
            }
            raise MigrationRefused(f"foreign-key dependency cycle: {cycle}")
        result.extend(ready)
        pending.difference_update(ready)
    return result


def parse_selected_tables(raw_values, available):
    requested = []
    for raw in raw_values or ():
        requested.extend(item.strip() for item in raw.split(",") if item.strip())
    if not requested:
        return list(available)
    unknown = sorted(set(requested) - set(available))
    if unknown:
        raise MigrationRefused(
            "requested SQLite table(s) do not exist: " + ", ".join(unknown))
    return list(dict.fromkeys(requested))


def target_tables(connection):
    return {
        row["table_name"] for row in connection.execute(
            """SELECT table_name FROM information_schema.tables
                 WHERE table_schema=current_schema()
                   AND table_type='BASE TABLE'""").fetchall()
    }


def target_columns(connection, table):
    rows = connection.execute(
        """SELECT column_name,data_type,udt_name,is_nullable,column_default,
                  is_identity
             FROM information_schema.columns
            WHERE table_schema=current_schema() AND table_name=?
            ORDER BY ordinal_position""",
        (table,),
    ).fetchall()
    return {row["column_name"]: dict(row) for row in rows}


def table_count(connection, table):
    return int(connection.execute(
        f"SELECT COUNT(*) FROM {quote_identifier(table)}").fetchone()[0])


def target_business_counts(connection, tables):
    return {
        table: table_count(connection, table)
        for table in sorted(set(tables) - LEDGER_TABLES)
    }


def convert_value(value, target_column, table, column):
    if value is None:
        return None
    data_type = target_column["data_type"]
    try:
        if data_type in ("smallint", "integer", "bigint"):
            if isinstance(value, bool):
                return int(value)
            if isinstance(value, int):
                return value
            if isinstance(value, float) and value.is_integer():
                return int(value)
            if isinstance(value, str) and re.fullmatch(r"[+-]?\d+", value.strip()):
                return int(value.strip())
            raise ValueError("not an integer")
        if data_type in ("real", "double precision", "numeric", "decimal"):
            if isinstance(value, (int, float)):
                return value
            if isinstance(value, str):
                return float(value.strip())
            raise ValueError("not numeric")
        if data_type == "boolean":
            if value in (0, 1, False, True):
                return bool(value)
            if isinstance(value, str) and value.strip().lower() in (
                    "0", "1", "false", "true"):
                return value.strip().lower() in ("1", "true")
            raise ValueError("not boolean")
        if data_type in ("text", "character varying", "character"):
            if isinstance(value, bytes):
                return value.decode("utf-8")
            return str(value) if not isinstance(value, str) else value
        return value
    except (TypeError, ValueError, UnicodeError) as exc:
        raise MigrationRefused(
            f"type conversion failed for {table}.{column} "
            f"to {data_type}: {type(exc).__name__}") from exc


def validate_mapping(source, target, table):
    source_info = source_columns(source, table)
    target_info = target_columns(target, table)
    missing = [item["name"] for item in source_info
               if item["name"] not in target_info]
    if missing:
        raise MigrationRefused(
            f"PostgreSQL table {table} lacks source column(s): {missing}")
    source_names = {item["name"] for item in source_info}
    required_missing = [
        name for name, item in target_info.items()
        if name not in source_names
        and item["is_nullable"] == "NO"
        and item["column_default"] is None
        and item["is_identity"] != "YES"
    ]
    if required_missing:
        raise MigrationRefused(
            f"SQLite table {table} lacks required PostgreSQL column(s): "
            f"{required_missing}")
    return source_info, target_info


def ensure_import_run(target, metadata):
    row = target.execute(
        "SELECT * FROM sqlite_import_runs WHERE source_fingerprint=?",
        (metadata["fingerprint"],),
    ).fetchone()
    if row:
        return dict(row), False
    import_id = "sim_" + metadata["fingerprint"][:24]
    target.execute(
        """INSERT INTO sqlite_import_runs(
             import_id,source_fingerprint,source_path_hash,source_size,
             source_mtime_ns,status,started_at,report_json)
           VALUES(?,?,?,?,?,'RUNNING',?, '{}')""",
        (import_id, metadata["fingerprint"], metadata["path_hash"],
         metadata["size"], metadata["mtime_ns"], utc_now()),
    )
    target.commit()
    return {
        "import_id": import_id,
        "source_fingerprint": metadata["fingerprint"],
        "status": "RUNNING",
    }, True


def ledger_table(target, import_id, table):
    row = target.execute(
        """SELECT * FROM sqlite_import_tables
            WHERE import_id=? AND table_name=?""",
        (import_id, table),
    ).fetchone()
    return dict(row) if row else None


def mark_table(target, import_id, table, source_count, status,
               migrated_count=0, error_detail=None):
    completed = utc_now() if status == "COMPLETED" else None
    target.execute(
        """INSERT INTO sqlite_import_tables(
             import_id,table_name,source_count,migrated_count,status,
             started_at,completed_at,error_detail)
           VALUES(?,?,?,?,?,?,?,?)
           ON CONFLICT(import_id,table_name) DO UPDATE SET
             source_count=excluded.source_count,
             migrated_count=excluded.migrated_count,
             status=excluded.status,
             completed_at=excluded.completed_at,
             error_detail=excluded.error_detail""",
        (import_id, table, source_count, migrated_count, status,
         utc_now(), completed, error_detail),
    )
    target.commit()


def migrate_table(source, target, import_id, table, batch_size, progress):
    source_info, target_info = validate_mapping(source, target, table)
    columns = [item["name"] for item in source_info]
    source_count = int(source.execute(
        f"SELECT COUNT(*) FROM {quote_identifier(table)}").fetchone()[0])
    existing = ledger_table(target, import_id, table)
    if existing and existing["status"] == "COMPLETED":
        actual = table_count(target, table)
        if int(existing["source_count"]) != source_count or actual != source_count:
            raise MigrationRefused(
                f"completed ledger mismatch for {table}: "
                f"source={source_count}, ledger={existing['source_count']}, target={actual}")
        progress(table, "SKIPPED_COMPLETED", source_count, None)
        return {"source": source_count, "target": actual, "status": "SKIPPED_COMPLETED"}
    existing_target = table_count(target, table)
    if existing_target:
        raise MigrationRefused(
            f"target table {table} already contains {existing_target} row(s) "
            "without a completed ledger for this snapshot")
    mark_table(target, import_id, table, source_count, "RUNNING")
    select_columns = ",".join(quote_identifier(name) for name in columns)
    insert_columns = select_columns
    placeholders = ",".join("?" for _ in columns)
    insert_sql = (
        f"INSERT INTO {quote_identifier(table)} ({insert_columns}) "
        f"VALUES({placeholders}) ON CONFLICT DO NOTHING")
    cursor = source.execute(
        f"SELECT {select_columns} FROM {quote_identifier(table)}")
    migrated = 0
    last_range = None
    pk_columns = [item["name"] for item in sorted(
        source_info, key=lambda item: item["pk_order"])
        if item["pk_order"]]
    try:
        target.begin()
        while True:
            rows = cursor.fetchmany(batch_size)
            if not rows:
                break
            converted = [tuple(
                convert_value(row[name], target_info[name], table, name)
                for name in columns
            ) for row in rows]
            target.executemany(insert_sql, converted)
            migrated += len(converted)
            if pk_columns:
                first = tuple(rows[0][name] for name in pk_columns)
                last = tuple(rows[-1][name] for name in pk_columns)
                last_range = {
                    "columns": pk_columns,
                    "firstHash": short_key(first),
                    "lastHash": short_key(last),
                }
            progress(table, "COPYING", migrated, source_count)
        target.execute(
            """UPDATE sqlite_import_tables
                  SET migrated_count=?,status='COMPLETED',completed_at=?,
                      error_detail=NULL
                WHERE import_id=? AND table_name=?""",
            (migrated, utc_now(), import_id, table),
        )
        target.commit()
    except Exception as exc:
        target.rollback()
        detail = {
            "error": f"{type(exc).__name__}: {exc}",
            "processedRows": migrated,
            "primaryKeyRange": last_range,
        }
        mark_table(
            target, import_id, table, source_count, "FAILED", 0,
            json.dumps(detail, ensure_ascii=False),
        )
        raise
    target_count = table_count(target, table)
    if target_count != source_count:
        raise MigrationRefused(
            f"count mismatch after {table}: source={source_count}, "
            f"target={target_count}; target was not modified further")
    return {"source": source_count, "target": target_count, "status": "COMPLETED"}


def reset_sequences(target):
    rows = target.execute(
        """SELECT table_name,column_name
             FROM information_schema.columns
            WHERE table_schema=current_schema() AND is_identity='YES'
            ORDER BY table_name,column_name""").fetchall()
    reset = []
    for row in rows:
        table, column = row["table_name"], row["column_name"]
        maximum = target.execute(
            f"SELECT MAX({quote_identifier(column)}) FROM {quote_identifier(table)}"
        ).fetchone()[0]
        sequence = target.execute(
            "SELECT pg_get_serial_sequence(?,?)", (table, column)
        ).fetchone()[0]
        if not sequence:
            continue
        if maximum is None:
            target.execute("SELECT setval(?::regclass,1,false)", (sequence,))
        else:
            target.execute(
                "SELECT setval(?::regclass,?,true)", (sequence, int(maximum)))
        reset.append({"table": table, "column": column,
                      "nextAfter": int(maximum or 0)})
    target.commit()
    return reset


def backfill_position_classification(target, available):
    """Recompute derived classifiers after source tables are imported.

    Schema migrations run before an empty target is populated, so their
    migration-time backfill cannot classify rows copied afterward.  These
    values are derived from ``jobs.position`` rather than source facts and are
    refreshed after the copy.  The predicate keeps safe reruns write-free.
    """
    if "jobs" not in available:
        return {
            "version": "position-class-v1",
            "examined": 0,
            "updated": 0,
            "remainingMismatches": 0,
            "status": "SKIPPED_TABLE_NOT_SELECTED",
        }
    columns = target_columns(target, "jobs")
    required = {
        "position_is_single", "position_is_multi_scope",
        "position_classification_version", "position_classified_at",
    }
    if not required.issubset(columns):
        raise MigrationRefused(
            "PostgreSQL jobs table is missing position classification columns")
    examined = table_count(target, "jobs")
    cursor = target.execute("""UPDATE jobs
          SET position_is_single=is_single_position(position),
              position_is_multi_scope=is_explicit_multi_position_scope(position),
              position_classification_version='position-class-v1',
              position_classified_at=CURRENT_TIMESTAMP::TEXT
        WHERE position_is_single<>is_single_position(position)
           OR position_is_multi_scope<>is_explicit_multi_position_scope(position)
           OR COALESCE(position_classification_version,'')<>'position-class-v1'
           OR position_classified_at IS NULL""")
    updated = max(0, int(cursor.rowcount or 0))
    remaining = int(target.execute("""SELECT COUNT(*) FROM jobs
        WHERE position_is_single<>is_single_position(position)
           OR position_is_multi_scope<>is_explicit_multi_position_scope(position)
           OR COALESCE(position_classification_version,'')<>'position-class-v1'
           OR position_classified_at IS NULL""").fetchone()[0])
    if remaining:
        target.rollback()
        raise MigrationRefused(
            f"position classification backfill left {remaining} mismatch(es)")
    target.commit()
    return {
        "version": "position-class-v1",
        "examined": examined,
        "updated": updated,
        "remainingMismatches": remaining,
        "status": "COMPLETED",
    }


def foreign_key_audit(target):
    constraints = target.execute(
        """SELECT c.conname,
                  c.conrelid::regclass::text AS child_table,
                  c.confrelid::regclass::text AS parent_table,
                  ARRAY(SELECT a.attname FROM pg_attribute a
                         WHERE a.attrelid=c.conrelid
                           AND a.attnum=ANY(c.conkey)
                         ORDER BY array_position(c.conkey,a.attnum)) AS child_columns,
                  ARRAY(SELECT a.attname FROM pg_attribute a
                         WHERE a.attrelid=c.confrelid
                           AND a.attnum=ANY(c.confkey)
                         ORDER BY array_position(c.confkey,a.attnum)) AS parent_columns
             FROM pg_constraint c
            WHERE c.contype='f'
              AND c.connamespace=current_schema()::regnamespace
            ORDER BY c.conrelid::regclass::text,c.conname""").fetchall()
    results = []
    for item in constraints:
        child_columns = list(item["child_columns"])
        parent_columns = list(item["parent_columns"])
        joins = " AND ".join(
            f"child.{quote_identifier(child)}=parent.{quote_identifier(parent)}"
            for child, parent in zip(child_columns, parent_columns))
        applicable = " AND ".join(
            f"child.{quote_identifier(child)} IS NOT NULL"
            for child in child_columns)
        missing = f"parent.{quote_identifier(parent_columns[0])} IS NULL"
        count = target.execute(
            f"SELECT COUNT(*) FROM {quote_identifier(item['child_table'])} child "
            f"LEFT JOIN {quote_identifier(item['parent_table'])} parent ON {joins} "
            f"WHERE {applicable} AND {missing}"
        ).fetchone()[0]
        results.append({
            "constraint": item["conname"],
            "childTable": item["child_table"],
            "parentTable": item["parent_table"],
            "orphanCount": int(count),
        })
    return results


def unique_key_audit(target, available):
    results = []
    for table, columns, condition in BUSINESS_UNIQUE_CHECKS:
        if table not in available:
            continue
        column_sql = ",".join(quote_identifier(name) for name in columns)
        where = f" WHERE {condition}" if condition else ""
        duplicates = target.execute(
            f"SELECT COUNT(*) FROM (SELECT {column_sql},COUNT(*) n "
            f"FROM {quote_identifier(table)}{where} GROUP BY {column_sql} "
            "HAVING COUNT(*)>1) duplicate_groups"
        ).fetchone()[0]
        results.append({
            "table": table, "columns": list(columns),
            "duplicateGroups": int(duplicates),
        })
    return results


def application_stats():
    import hybrid_jobs
    import store

    catalog = store.get_job_catalog_stats()
    connection = store.conn()
    try:
        counts = {
            "employerEntities": int(connection.execute(
                "SELECT COUNT(*) FROM employer_entities").fetchone()[0]),
            "canonicalJobs": int(connection.execute(
                "SELECT COUNT(*) FROM fusion_canonical_jobs").fetchone()[0]),
            "possibleMatches": int(connection.execute(
                """SELECT COUNT(*) FROM fusion_source_job_record
                    WHERE match_type='POSSIBLE_MATCH'""").fetchone()[0]),
            "unknownEligibility": int(connection.execute(
                """SELECT COUNT(*) FROM job_graduate_eligibility
                    WHERE audience_type IN ('UNCERTAIN','UNKNOWN')""").fetchone()[0]),
            "sourceRecordsLinked": int(connection.execute(
                """SELECT COUNT(*) FROM job_source_records r
                    JOIN jobs j ON j.job_id=r.job_id""").fetchone()[0]),
            "sourceRecordsPendingEnrichment": int(connection.execute(
                """SELECT COUNT(*) FROM job_source_records r
                    JOIN jobs j ON j.job_id=r.job_id
                    LEFT JOIN job_graduate_eligibility g ON g.job_id=r.job_id
                    WHERE TRIM(COALESCE(NULLIF(r.company,''),j.company,''))=''
                       OR TRIM(COALESCE(NULLIF(r.position,''),j.position,''))=''
                       OR TRIM(COALESCE(NULLIF(r.location,''),j.location,''))=''
                       OR TRIM(COALESCE(j.requirements,''))=''
                       OR TRIM(COALESCE(r.apply_url,''))=''
                       OR COALESCE(g.audience_type,'') IN ('','UNCERTAIN','UNKNOWN')"""
            ).fetchone()[0]),
        }
        counts["activeSourceCoverageRate"] = round(
            counts["sourceRecordsLinked"] /
            max(1, int(catalog["sourceRecords"])) * 100, 6)
    finally:
        connection.close()
    comparison = hybrid_jobs.comparison({}, page_size=1)
    return {
        "catalog": catalog,
        "hybrid": {
            key: comparison.get(key) for key in (
                "legacyTotal", "hybridTotal", "canonicalOverlayCount",
                "legacyPassthroughCount", "possibleDuplicateCount",
                "unknownEligibilityCount", "incompleteCount")
        },
        **counts,
    }


def write_reports(prefix, report):
    source = report.get("source") or {}
    prefix = os.path.abspath(prefix)
    os.makedirs(os.path.dirname(prefix), exist_ok=True)
    json_path = prefix + ".json"
    md_path = prefix + ".md"
    with open(json_path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2, default=str)
        handle.write("\n")
    lines = [
        "# SQLite to PostgreSQL Migration Report", "",
        f"- Status: `{report['status']}`",
        f"- Mode: `{report['mode']}`",
        f"- Started: `{report['startedAt']}`",
        f"- Completed: `{report.get('completedAt') or ''}`",
        f"- Source fingerprint: `{source.get('fingerprint', 'unavailable')}`",
        f"- Source size: `{report['source']['size']}` bytes",
        f"- PostgreSQL target: `{report['target']}`", "",
        "## Tables", "",
        "| Table | Source | Target | Status |", "|---|---:|---:|---|",
    ]
    for table, result in report.get("tables", {}).items():
        lines.append(
            f"| `{table}` | {result.get('source', '')} | "
            f"{result.get('target', '')} | `{result.get('status', '')}` |")
    validations = report.get("validation", {})
    lines.extend(["", "## Validation", "",
                  f"- Foreign-key orphans: `{validations.get('foreignKeyOrphans', 'not run')}`",
                  f"- Business duplicate groups: `{validations.get('businessDuplicateGroups', 'not run')}`"])
    if report.get("error"):
        lines.extend(["", "## Error", "", f"`{report['error']}`"])
    with open(md_path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    return json_path, md_path


def progress(table, state, current, total):
    if total is None:
        print(f"[{table}] {state}: {current}", flush=True)
    else:
        print(f"[{table}] {state}: {current}/{total}", flush=True)


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True,
                        help="immutable SQLite snapshot path")
    parser.add_argument("--target-env", default="DATABASE_URL",
                        help="environment variable containing PostgreSQL URL")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--execute", action="store_true")
    parser.add_argument("--batch-size", type=int, default=1000)
    parser.add_argument("--table", action="append", default=[],
                        help="source table name or comma-separated names")
    parser.add_argument("--source-snapshot-confirmed", action="store_true")
    parser.add_argument("--report-prefix", default=os.path.join(
        ROOT, "reports", "postgresql_migration_latest"))
    return parser


def main():
    args = build_parser().parse_args()
    if args.batch_size < 1 or args.batch_size > 100000:
        raise SystemExit("--batch-size must be between 1 and 100000")
    target_url = str(os.environ.get(args.target_env) or "").strip()
    if not target_url:
        raise SystemExit(f"target environment variable {args.target_env} is empty")

    os.environ["DATABASE_BACKEND"] = "postgresql"
    os.environ["DATABASE_URL"] = target_url
    import db
    from db.config import mask_database_url
    from db.migrations.runner import apply_migrations, migration_status

    started = utc_now()
    source = target = None
    import_id = None
    report = {
        "status": "RUNNING",
        "mode": "DRY_RUN" if args.dry_run else "EXECUTE",
        "startedAt": started,
        "completedAt": None,
        "target": mask_database_url(target_url),
        "source": {},
        "tables": {},
        "validation": {},
    }
    try:
        resolved, source = open_source(
            args.source, snapshot_confirmed=args.source_snapshot_confirmed)
        stat = os.stat(resolved)
        fingerprint = sha256_file(resolved)
        report["source"] = {
            "pathHash": path_hash(resolved),
            "fingerprint": fingerprint,
            "size": stat.st_size,
            "mtimeNs": stat.st_mtime_ns,
            "quickCheck": "ok",
            "foreignKeyViolations": 0,
        }
        available_source = source_tables(source)
        selected = parse_selected_tables(args.table, available_source)
        order = dependency_order(source, selected)
        report["migrationOrder"] = order

        target = db.get_connection()
        migrations = migration_status(target)
        pending = [item for item in migrations if item["state"] != "APPLIED"]
        if pending:
            if args.dry_run:
                raise MigrationRefused(
                    "PostgreSQL schema has pending or invalid migrations; run "
                    "scripts/manage_postgres_migrations.py apply first")
            apply_migrations(target)
            migrations = migration_status(target)
        report["schemaMigrations"] = migrations
        available_target = target_tables(target)
        absent = sorted(set(selected) - available_target)
        if absent:
            raise MigrationRefused(
                "PostgreSQL schema is missing source table(s): " + ", ".join(absent))
        for table in order:
            validate_mapping(source, target, table)
            source_count = int(source.execute(
                f"SELECT COUNT(*) FROM {quote_identifier(table)}").fetchone()[0])
            report["tables"][table] = {
                "source": source_count,
                "target": table_count(target, table),
                "status": "PREFLIGHT",
            }

        existing_run = target.execute(
            "SELECT * FROM sqlite_import_runs WHERE source_fingerprint=?",
            (fingerprint,),
        ).fetchone()
        business_counts = target_business_counts(target, available_target)
        nonempty = {table: count for table, count in business_counts.items() if count}
        report["targetPreflight"] = {
            "nonemptyBusinessTables": nonempty,
            "matchingImportRun": dict(existing_run) if existing_run else None,
        }
        if nonempty and not existing_run:
            raise MigrationRefused(
                "target contains business data without a matching snapshot import "
                "ledger; refusing to overwrite or merge")
        if args.dry_run:
            report["status"] = "DRY_RUN_OK"
            return 0

        metadata = {
            "fingerprint": fingerprint,
            "path_hash": report["source"]["pathHash"],
            "size": stat.st_size,
            "mtime_ns": stat.st_mtime_ns,
        }
        run, _ = ensure_import_run(target, metadata)
        import_id = run["import_id"]
        report["importId"] = import_id
        for table in order:
            report["tables"][table] = migrate_table(
                source, target, import_id, table, args.batch_size, progress)

        derived_fields = backfill_position_classification(
            target, set(order) & available_target)
        sequences = reset_sequences(target)
        fk_results = foreign_key_audit(target)
        unique_results = unique_key_audit(target, available_target)
        orphan_count = sum(item["orphanCount"] for item in fk_results)
        duplicate_groups = sum(item["duplicateGroups"] for item in unique_results)
        report["validation"] = {
            "derivedFields": {
                "positionClassification": derived_fields,
            },
            "sequenceResets": sequences,
            "foreignKeys": fk_results,
            "foreignKeyOrphans": orphan_count,
            "businessUniqueKeys": unique_results,
            "businessDuplicateGroups": duplicate_groups,
        }
        if orphan_count or duplicate_groups:
            raise MigrationRefused(
                f"post-migration validation failed: orphans={orphan_count}, "
                f"duplicateGroups={duplicate_groups}")
        report["applicationStats"] = application_stats()
        report["status"] = "COMPLETED"
        report["completedAt"] = utc_now()
        target.execute(
            """UPDATE sqlite_import_runs
                  SET status='COMPLETED',completed_at=?,report_json=?
                WHERE import_id=?""",
            (report["completedAt"], json.dumps(
                report, ensure_ascii=False, default=str), import_id),
        )
        target.commit()
        return 0
    except Exception as exc:
        if target:
            try:
                target.rollback()
            except Exception:
                pass
            if import_id:
                try:
                    target.execute(
                        """UPDATE sqlite_import_runs
                              SET status='FAILED',report_json=?
                            WHERE import_id=?""",
                        (json.dumps({
                            "failedAt": utc_now(),
                            "errorType": type(exc).__name__,
                        }), import_id),
                    )
                    target.commit()
                except Exception:
                    target.rollback()
        report["status"] = "FAILED"
        report["completedAt"] = utc_now()
        report["error"] = f"{type(exc).__name__}: {exc}"
        report["traceback"] = traceback.format_exc()
        print(report["error"], file=sys.stderr)
        return 1
    finally:
        paths = write_reports(args.report_prefix, report)
        print(json.dumps({
            "status": report["status"],
            "reports": list(paths),
        }, ensure_ascii=False))
        if source:
            source.close()
        if target:
            target.close()
        db.close_pool()


if __name__ == "__main__":
    raise SystemExit(main())
