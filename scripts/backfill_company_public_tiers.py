#!/usr/bin/env python3
"""Apply, audit, or roll back evidence-backed company public tiers."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))


def _target(database_url):
    parsed = urlsplit(database_url)
    database = unquote(parsed.path.rsplit("/", 1)[-1]).strip()
    if parsed.scheme not in ("postgresql", "postgres"):
        raise SystemExit("PostgreSQL is required")
    if parsed.hostname != "127.0.0.1" or parsed.port != 55441:
        raise SystemExit("refusing target outside 127.0.0.1:55441")
    return database


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL", ""))
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--execute", action="store_true")
    mode.add_argument("--rollback", action="store_true")
    parser.add_argument("--allow-canonical-jobradar-local", action="store_true")
    parser.add_argument("--output")
    args = parser.parse_args()
    if not args.database_url:
        raise SystemExit("--database-url or DATABASE_URL is required")
    database = _target(args.database_url)
    write_mode = args.execute or args.rollback
    if write_mode and "test" not in database.lower():
        if not (database == "jobradar_local" and args.allow_canonical_jobradar_local):
            raise SystemExit(
                "refusing writable target: database name must contain 'test'; "
                "canonical apply requires --allow-canonical-jobradar-local")

    os.environ["DATABASE_BACKEND"] = "postgresql"
    os.environ["DATABASE_URL"] = args.database_url
    os.environ.setdefault("DB_STATEMENT_TIMEOUT", "120000")
    os.environ.setdefault("JOBRADAR_DATA_DIR", "/private/tmp/jobradar-company-tier-test")

    import company_public_quality
    import db
    import store

    if write_mode:
        store.init_db()
    connection = store.conn()
    try:
        identity = dict(connection.execute(
            "SELECT current_database() AS database,inet_server_port() AS port"
        ).fetchone())
        if identity != {"database": database, "port": 55441}:
            raise RuntimeError(f"connected database identity mismatch: {identity}")
        now = store.now_iso()
        if args.rollback:
            result = company_public_quality.rollback_public_tiers(
                connection, execute=True, now=now,
                bump_generation=store.bump_catalog_data_generation)
        else:
            result = company_public_quality.backfill_public_tiers(
                connection, execute=args.execute, now=now,
                bump_generation=store.bump_catalog_data_generation)
            if args.execute:
                rerun = company_public_quality.backfill_public_tiers(
                    connection, execute=False, now=store.now_iso())
                result["safeRerunChangedTotal"] = rerun["changedTotal"]
            result.pop("changes", None)
            result.pop("assessments", None)
        payload = {"database": identity, **result}
    finally:
        connection.close()
        db.close_pool()
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
            encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
