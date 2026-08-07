#!/usr/bin/env python3
"""Recompute derived matches for real users in an isolated PG16 rehearsal."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import catalog_pg_sync as sync


def _hash(value: str) -> str:
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()


def _unknown_user_count(connection) -> int:
    return int(connection.execute(
        """SELECT COUNT(DISTINCT m.user_id)
             FROM user_job_matches m
             LEFT JOIN users u ON u.user_id=m.user_id
            WHERE u.user_id IS NULL""").fetchone()[0])


def _missing_job_count(connection) -> int:
    return int(connection.execute(
        """SELECT COUNT(*) FROM user_job_matches m
             LEFT JOIN jobs j ON j.job_id=m.job_id
            WHERE j.job_id IS NULL""").fetchone()[0])


def _production_users(connection) -> list[dict]:
    rows = connection.execute(
        """SELECT u.user_id,u.email,
                  (SELECT COUNT(*) FROM user_job_matches m
                    WHERE m.user_id=u.user_id) AS match_count
             FROM users u
            WHERE u.account_status='active'
              AND EXISTS (SELECT 1 FROM user_profiles p
                           WHERE p.user_id=u.user_id)
            ORDER BY LOWER(TRIM(u.email)),u.user_id""").fetchall()
    return [{
        "user_id": row[0], "email": row[1], "match_count": int(row[2]),
    } for row in rows]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target-url", required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    sync.guard_target_url(args.target_url)
    import psycopg
    manifest = sync.load_manifest(sync.DEFAULT_MANIFEST)
    preserve = manifest["categories"]["PRODUCTION_PRESERVE"]
    with psycopg.connect(sync.read_only_url(args.target_url)) as connection:
        identity = sync.database_identity(connection)
        if identity["port"] != 55442 or not 160000 <= identity["server_version_num"] < 170000:
            raise sync.CatalogSyncRefused("user-match rebuild requires isolated PG16 port 55442")
        users = _production_users(connection)
        before = sync.category_snapshot(connection, preserve)
        unknown_before = _unknown_user_count(connection)
        missing_jobs_before = _missing_job_count(connection)
    if unknown_before or missing_jobs_before:
        raise sync.CatalogSyncRefused("pre-existing match rows have unknown users or jobs")
    os.environ.update({
        "DATABASE_BACKEND": "postgresql",
        "DATABASE_URL": args.target_url,
        "SESSION_SECRET": "rehearsal-user-match-session-secret",
        "SIGN_SECRET": "rehearsal-user-match-sign-secret",
        "CSRF_SECRET": "rehearsal-user-match-csrf-secret",
        "SYNC_SECRET": "rehearsal-user-match-sync-secret",
        "DEEPSEEK_API_KEY": "",
        "ENABLE_HYBRID_JOB_READ": "1",
    })
    app_dir = str(sync.ROOT / "app")
    if app_dir not in sys.path:
        sys.path.insert(0, app_dir)
    import db
    import scoring
    import store
    results = []
    try:
        for user in users:
            scored, hits, mode = scoring.rescore_user(user["user_id"])
            results.append({
                "email_sha256": _hash(str(user["email"]).strip().casefold()),
                "user_id_sha256": _hash(user["user_id"]),
                "before_match_count": user["match_count"],
                "scored": int(scored),
                "cache_hits": int(hits),
                "mode": mode,
            })
    finally:
        db.close_pool()
    with psycopg.connect(sync.read_only_url(args.target_url)) as connection:
        after = sync.category_snapshot(connection, preserve)
        unknown_after = _unknown_user_count(connection)
        missing_jobs_after = _missing_job_count(connection)
        total_matches = int(connection.execute(
            "SELECT COUNT(*) FROM user_job_matches").fetchone()[0])
        for item, user in zip(results, _production_users(connection)):
            item["after_match_count"] = user["match_count"]
    if before != after:
        raise sync.CatalogSyncRefused("production-preserve domain changed during match rebuild")
    if unknown_after or missing_jobs_after:
        raise sync.CatalogSyncRefused("rebuilt matches contain unknown users or jobs")
    payload = {
        "mode": "REBUILD_PRODUCTION_USER_MATCHES",
        "status": "COMPLETE",
        "target": identity,
        "eligible_production_users": len(users),
        "local_match_rows_copied": 0,
        "unknown_user_ids_before": unknown_before,
        "unknown_user_ids_after": unknown_after,
        "missing_job_ids_before": missing_jobs_before,
        "missing_job_ids_after": missing_jobs_after,
        "total_match_rows_after": total_matches,
        "production_preserve_unchanged": before == after,
        "users": results,
    }
    rendered = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except sync.CatalogSyncRefused as exc:
        print(json.dumps({"status": "REFUSED", "error": str(exc)}, ensure_ascii=False))
        raise SystemExit(2)
