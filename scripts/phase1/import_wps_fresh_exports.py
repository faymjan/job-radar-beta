#!/usr/bin/env python3
"""Import verified WPS Fresh XLSX exports into the frozen full-refresh database."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "app"))
TARGET_DATABASE = "jobradar_full_refresh_20260730_test"
EXPORTS = (
    (
        "wps_foreign_june",
        ROOT / "reports/overnight/raw/wps/wps_foreign_june__ck8dh6XKHmg9__7fac5ada.xlsx",
    ),
    (
        "wps_foreign_july",
        ROOT / "reports/overnight/raw/wps/wps_foreign_july__csASwdBT78i0__0c4a79d0.xlsx",
    ),
)


def guarded_target(database_url: str) -> str:
    parsed = urlsplit(database_url)
    database = unquote(parsed.path.rsplit("/", 1)[-1]).strip()
    if parsed.scheme not in ("postgres", "postgresql"):
        raise SystemExit("PostgreSQL is required")
    if parsed.hostname != "127.0.0.1" or parsed.port != 55441:
        raise SystemExit("refusing target outside 127.0.0.1:55441")
    if database != TARGET_DATABASE:
        raise SystemExit(f"refusing database outside frozen full-refresh scope: {database}")
    return database


def scalar(connection, sql: str, params=()):
    row = connection.execute(sql, params).fetchone()
    return list(row.values())[0] if row else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL", ""))
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    expected_database = guarded_target(args.database_url)

    os.environ.update({
        "DATABASE_BACKEND": "postgresql",
        "DATABASE_URL": args.database_url,
        "JOBRADAR_DATA_DIR": "/private/tmp/jobradar-full-refresh-test",
        "DB_STATEMENT_TIMEOUT": "600000",
    })

    import db
    import store
    import tasks

    store.init_db()
    identity_connection = db.get_connection()
    try:
        identity = dict(identity_connection.execute(
            "SELECT current_database() database,inet_server_port() port"
        ).fetchone())
    finally:
        identity_connection.close()
    if identity != {"database": expected_database, "port": 55441}:
        raise RuntimeError(f"database identity mismatch: {identity}")

    imports = []
    for source_id, path in EXPORTS:
        if not path.is_file():
            raise FileNotFoundError(path)
        result = tasks.import_authorized_source_export(
            source_id, path.read_bytes(), filename=path.name, actor_user_id=None,
            discovery_complete=True, sheet_id="xlsx-sheetId-2",
            sheet_name="任务表",
        )
        imports.append({
            "source_id": source_id,
            "file": str(path.relative_to(ROOT)),
            "monitor_status": result.get("monitorStatus"),
            "monitor_run_id": result.get("monitorRunId"),
            "rows": result.get("rows", 0),
            "new": result.get("new", 0),
            "changed": result.get("changed", 0),
            "published_sheets": result.get("publishedSheets", 0),
            "quarantined_sheets": result.get("quarantinedSheets", 0),
            "post_publish_errors": result.get("postPublishErrors") or [],
        })

    connection = store.conn()
    try:
        counts = {
            "jobs": int(scalar(connection, "SELECT COUNT(*) FROM jobs") or 0),
            "source_records": int(scalar(connection, """SELECT COUNT(*)
                FROM job_source_records WHERE source_id IN (?,?)""",
                ("wps_foreign_june", "wps_foreign_july")) or 0),
            "opening_candidates": int(scalar(connection, """SELECT COUNT(*)
                FROM job_openings WHERE parent_job_id IN (
                    SELECT job_id FROM job_source_records WHERE source_id IN (?,?))""",
                ("wps_foreign_june", "wps_foreign_july")) or 0),
            "source_record_orphans": int(scalar(connection, """SELECT COUNT(*)
                FROM job_source_records source LEFT JOIN jobs job USING(job_id)
                WHERE job.job_id IS NULL""") or 0),
        }
    finally:
        connection.close()
        db.close_pool()

    payload = {
        "schema_version": "jobradar.wps-fresh-import/v1",
        "database": identity,
        "imports": imports,
        "counts": counts,
        "provisioning_run": False,
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
