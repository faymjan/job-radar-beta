#!/usr/bin/env python3
"""Inspect or apply the numbered JobRadar PostgreSQL migrations."""

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))

import db
from db.migrations.runner import apply_migrations, migration_status


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("status", "apply"))
    parser.add_argument("--allow-destructive", action="store_true")
    parser.add_argument(
        "--target-version",
        help="apply pending migrations only through this exact known version",
    )
    args = parser.parse_args()
    if db.database_backend() != "postgresql":
        raise SystemExit("DATABASE_BACKEND=postgresql is required")
    connection = db.get_connection()
    try:
        if args.command == "apply":
            applied = apply_migrations(
                connection,
                allow_destructive=args.allow_destructive,
                target_version=args.target_version,
            )
        else:
            applied = []
        print(json.dumps({
            "backend": "postgresql",
            "appliedNow": applied,
            "migrations": migration_status(connection),
        }, ensure_ascii=False, indent=2, default=str))
    finally:
        connection.close()
        db.close_pool()


if __name__ == "__main__":
    main()
