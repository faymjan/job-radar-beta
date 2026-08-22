#!/usr/bin/env python3
"""Dry-run or transactionally import normalized GPT governance results."""

import argparse
import json
import os
import sys


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
sys.path.insert(0, APP)

import governance_import


def _write_report(path, payload):
    if path:
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description="confirmed governance fact importer")
    parser.add_argument("--input-json", required=True)
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--allow-production", action="store_true")
    parser.add_argument("--expected-database", default="")
    parser.add_argument("--report", default="")
    args = parser.parse_args(argv)
    database_url = str(args.database_url or "").strip()
    if not database_url.startswith(("postgresql://", "postgres://")):
        raise SystemExit("PostgreSQL DATABASE_URL is required")
    database_name = database_url.rsplit("/", 1)[-1].split("?", 1)[0]
    if args.expected_database and database_name != args.expected_database:
        raise SystemExit("database identity does not match --expected-database")
    if args.apply and "test" not in database_name.lower() and not args.allow_production:
        raise SystemExit("apply refused: non-test database requires --allow-production")
    os.environ["DATABASE_BACKEND"] = "postgresql"
    os.environ["DATABASE_URL"] = database_url
    from db import connection as database

    payload = governance_import.load_payload(args.input_json)
    connection = database.get_connection()
    try:
        identity = connection.execute(
            "SELECT current_database() AS database,current_user AS db_user"
        ).fetchone()
        if args.expected_database and identity["database"] != args.expected_database:
            raise SystemExit("connected database identity mismatch")
        result = (governance_import.apply_import(connection, payload)
                  if args.apply else governance_import.plan_import(connection, payload))
        if args.apply:
            result["verify"] = governance_import.verify_applied(connection, payload)
        result["database"] = identity["database"]
        result["db_user"] = identity["db_user"]
    finally:
        connection.close()
        database.close_pool()
    _write_report(args.report, result)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if result.get("ok") and (not args.apply or result.get("verify", {}).get("ok")) else 2


if __name__ == "__main__":
    raise SystemExit(main())
