#!/usr/bin/env python3
"""Back up and reset the one approved full-refresh database."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlsplit

import psycopg
from psycopg import sql
from psycopg.rows import dict_row


ROOT = Path(__file__).resolve().parents[2]
HOST = "127.0.0.1"
PORT = 55441
TARGET_DATABASE = "jobradar_full_refresh_20260730_test"
SOURCE_DATABASE = "jobradar_local"
FIXED_EMAILS = ("286512146@qq.com", "chowyeeh@qq.com", "faymeg@qq.com")


def guarded_url(value, expected_database):
    parsed = urlsplit(str(value or "").strip())
    database = unquote(parsed.path.rsplit("/", 1)[-1]).strip()
    if parsed.scheme not in ("postgres", "postgresql"):
        raise ValueError("postgresql_required")
    if parsed.hostname != HOST or parsed.port != PORT:
        raise ValueError("database_endpoint_outside_127.0.0.1_55441")
    if database != expected_database:
        raise ValueError(f"database_name_outside_scope:{database}")
    return parsed


def fingerprint(row):
    material = "\0".join(str(row[key]) for key in (
        "email", "user_id", "pwd_hash", "pwd_salt"))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]


def dump_environment(parsed):
    result = dict(os.environ)
    result.update({"PGHOST": HOST, "PGPORT": str(PORT)})
    if parsed.username:
        result["PGUSER"] = unquote(parsed.username)
    if parsed.password:
        result["PGPASSWORD"] = unquote(parsed.password)
    return result


def backup_target(target_url, output_dir):
    parsed = guarded_url(target_url, TARGET_DATABASE)
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    timestamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = output_dir / f"{TARGET_DATABASE}-before-reset-{timestamp}.dump"
    if path.exists():
        raise RuntimeError(f"backup_exists:{path}")
    subprocess.run([
        "pg_dump", "--format=custom", "--no-owner", "--no-privileges",
        "--dbname", TARGET_DATABASE, "--file", str(path),
    ], check=True, env=dump_environment(parsed), capture_output=True)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return path, digest


def read_fixed_accounts(source_url):
    guarded_url(source_url, SOURCE_DATABASE)
    with psycopg.connect(source_url, row_factory=dict_row) as connection:
        connection.execute("SET TRANSACTION READ ONLY")
        identity = connection.execute(
            "SELECT current_database() database,inet_server_port() port").fetchone()
        if identity != {"database": SOURCE_DATABASE, "port": PORT}:
            raise RuntimeError(f"source_identity_mismatch:{identity}")
        rows = connection.execute(
            "SELECT * FROM users WHERE email=ANY(%s) ORDER BY email",
            (list(FIXED_EMAILS),)).fetchall()
    if {row["email"] for row in rows} != set(FIXED_EMAILS):
        raise RuntimeError("fixed_accounts_missing_from_read_only_source")
    return [dict(row) for row in rows]


def reset_target(target_url, accounts):
    guarded_url(target_url, TARGET_DATABASE)
    with psycopg.connect(target_url, row_factory=dict_row) as connection:
        identity = connection.execute(
            "SELECT current_database() database,inet_server_port() port").fetchone()
        if identity != {"database": TARGET_DATABASE, "port": PORT}:
            raise RuntimeError(f"target_identity_mismatch:{identity}")
        table_rows = connection.execute("""
            SELECT tablename FROM pg_tables
             WHERE schemaname='public' AND tablename<>'schema_migrations'
             ORDER BY tablename
        """).fetchall()
        tables = [row["tablename"] for row in table_rows]
        if "users" not in tables or "jobs" not in tables:
            raise RuntimeError("target_schema_incomplete")
        connection.execute(sql.SQL("TRUNCATE TABLE {} RESTART IDENTITY CASCADE").format(
            sql.SQL(",").join(sql.Identifier(table) for table in tables)))
        target_columns = {
            row["column_name"] for row in connection.execute("""
                SELECT column_name FROM information_schema.columns
                 WHERE table_schema='public' AND table_name='users'
            """).fetchall()
        }
        columns = [key for key in accounts[0] if key in target_columns]
        required = {"user_id", "email", "pwd_hash", "pwd_salt"}
        if not required.issubset(columns):
            raise RuntimeError("fixed_account_schema_mismatch")
        statement = sql.SQL("INSERT INTO users ({}) VALUES ({})").format(
            sql.SQL(",").join(map(sql.Identifier, columns)),
            sql.SQL(",").join(sql.Placeholder() for _ in columns))
        with connection.cursor() as cursor:
            cursor.executemany(
                statement, [tuple(account[column] for column in columns)
                            for account in accounts])
        restored = connection.execute(
            "SELECT * FROM users WHERE email=ANY(%s) ORDER BY email",
            (list(FIXED_EMAILS),)).fetchall()
        total_users = connection.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]
        remaining_jobs = connection.execute("SELECT COUNT(*) n FROM jobs").fetchone()["n"]
    if total_users != 3 or remaining_jobs != 0:
        raise RuntimeError("test_database_reset_postcondition_failed")
    return [dict(row) for row in restored], len(tables)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target-url", required=True)
    parser.add_argument("--account-source-url", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--backup-dir", required=True)
    args = parser.parse_args()
    output = Path(args.output)
    backup_dir = Path(args.backup_dir)
    for path in (output, backup_dir):
        absolute = path.resolve()
        if ROOT not in absolute.parents:
            raise SystemExit(f"output_outside_workspace:{path}")
    accounts = read_fixed_accounts(args.account_source_url)
    before = {row["email"]: fingerprint(row) for row in accounts}
    backup_path, backup_sha256 = backup_target(args.target_url, backup_dir)
    restored, table_count = reset_target(args.target_url, accounts)
    after = {row["email"]: fingerprint(row) for row in restored}
    if before != after:
        raise RuntimeError("fixed_account_fingerprint_changed")
    payload = {
        "status": "FULL_REFRESH_TEST_DATABASE_RESET",
        "database": {"host": HOST, "port": PORT, "name": TARGET_DATABASE},
        "account_source": {"host": HOST, "port": PORT, "name": SOURCE_DATABASE,
                           "transaction": "READ ONLY"},
        "backup": {"path": str(backup_path.relative_to(ROOT)),
                   "sha256": backup_sha256},
        "tables_truncated": table_count,
        "fixed_account_fingerprints_before": before,
        "fixed_account_fingerprints_after": after,
        "provisioning_run": False,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    raise SystemExit(main())
