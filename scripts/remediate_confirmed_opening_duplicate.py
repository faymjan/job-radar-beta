#!/usr/bin/env python3
"""Safely fold reviewer-confirmed duplicate openings without deleting evidence.

The default mode is a read-only dry-run. Apply and rollback are both guarded,
manifest-driven, serializable, and recorded in ``opening_review_logs``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import unicodedata
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

EXPECTED_DATABASE = "jobradar_local"
EXPECTED_HOST = "127.0.0.1"
EXPECTED_PORT = 55441
APPLY_GUARD = "JOBRADAR_ALLOW_CONFIRMED_DUPLICATE_APPLY"
ROLLBACK_GUARD = "JOBRADAR_ALLOW_CONFIRMED_DUPLICATE_ROLLBACK"
PUBLIC_STATUSES = {"structured", "verified"}


def stable_text(value: object) -> str:
    return "".join(
        character.casefold()
        for character in unicodedata.normalize("NFKC", str(value or ""))
        if character.isalnum()
    )


def stable_url(value: object) -> str:
    parsed = urlsplit(str(value or "").strip())
    query = sorted(parse_qsl(parsed.query, keep_blank_values=True))
    path = parsed.path.rstrip("/") or "/"
    return urlunsplit((parsed.scheme.casefold(), parsed.netloc.casefold(), path,
                       urlencode(query, doseq=True), ""))


def guarded_url(value: str, read_only: bool) -> str:
    parsed = urlsplit(value)
    database = parsed.path.rsplit("/", 1)[-1]
    if (parsed.hostname, parsed.port, database) != (
            EXPECTED_HOST, EXPECTED_PORT, EXPECTED_DATABASE):
        raise ValueError(
            "database must be 127.0.0.1:55441/jobradar_local")
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    if read_only:
        query["options"] = (
            "-c default_transaction_read_only=on -c statement_timeout=120000")
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path,
                       urlencode(query, quote_via=quote), parsed.fragment))


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_manifest(path: Path) -> dict:
    payload = json.loads(path.read_text(encoding="utf-8"))
    groups = payload.get("groups")
    if not isinstance(groups, list) or not groups:
        raise ValueError("manifest must contain a non-empty groups list")
    batch_id = str(payload.get("batch_id") or "").strip()
    reviewer = str(payload.get("reviewer") or "").strip()
    if not batch_id or not reviewer:
        raise ValueError("manifest requires batch_id and reviewer")
    seen = set()
    for index, group in enumerate(groups, 1):
        winner = str(group.get("winner_opening_id") or "").strip()
        duplicate = str(group.get("duplicate_opening_id") or "").strip()
        reason = str(group.get("reason") or "").strip()
        if not winner or not duplicate or winner == duplicate or not reason:
            raise ValueError(f"group {index} requires distinct IDs and a reason")
        if winner in seen or duplicate in seen:
            raise ValueError(f"group {index} reuses an opening ID")
        seen.update((winner, duplicate))
    return payload


def evidence_lineage(row: dict) -> object:
    try:
        evidence = json.loads(row.get("evidence") or "{}")
    except (TypeError, ValueError):
        return None
    return evidence.get("source_lineage")


def reference_counts(connection, opening_id: str) -> dict:
    tables = (
        "applications", "campaign_jobs", "job_enrichments",
        "job_graduate_eligibility", "job_location_terms", "job_quality_scores",
        "job_translations", "resume_job_analyses", "user_job_feedback",
        "user_job_matches",
    )
    return {
        table: int(connection.execute(
            f"SELECT COUNT(*) AS count FROM {table} WHERE job_id=?",
            (opening_id,)).fetchone()["count"] or 0)
        for table in tables
    }


def load_pair(connection, group: dict, lock: bool = False) -> dict:
    winner_id = str(group["winner_opening_id"]).strip()
    duplicate_id = str(group["duplicate_opening_id"]).strip()
    suffix = " FOR UPDATE" if lock else ""
    rows = [dict(row) for row in connection.execute(
        """SELECT opening_id,parent_job_id,position,normalized_position,location,
                  apply_url,review_status,reviewed_by,reviewed_at,evidence,
                  created_at,updated_at
             FROM job_openings WHERE opening_id IN (?,?)""" + suffix,
        (winner_id, duplicate_id)).fetchall()]
    by_id = {row["opening_id"]: row for row in rows}
    if set(by_id) != {winner_id, duplicate_id}:
        raise ValueError("both opening IDs must exist")
    winner = by_id[winner_id]
    duplicate = by_id[duplicate_id]
    checks = {
        "same_parent_job_id": winner["parent_job_id"] == duplicate["parent_job_id"],
        "same_position_fingerprint": stable_text(winner["position"]) == stable_text(duplicate["position"]),
        "same_location_fingerprint": stable_text(winner["location"]) == stable_text(duplicate["location"]),
        "same_apply_url": stable_url(winner["apply_url"]) == stable_url(duplicate["apply_url"]),
        "same_source_lineage": evidence_lineage(winner) == evidence_lineage(duplicate),
        "winner_is_public": winner["review_status"] in PUBLIC_STATUSES,
        "duplicate_is_reviewable": duplicate["review_status"] in PUBLIC_STATUSES | {"rejected"},
    }
    if not all(checks.values()):
        raise ValueError("duplicate evidence gate failed: " + json.dumps(
            checks, ensure_ascii=False, sort_keys=True))
    return {
        "winner": winner,
        "duplicate": duplicate,
        "checks": checks,
        "references": reference_counts(connection, duplicate_id),
    }


def batch_log(connection, opening_id: str, batch_id: str) -> dict | None:
    rows = connection.execute(
        """SELECT id,opening_id,actor_user_id,old_status,new_status,
                  changed_fields,reviewed_at
             FROM opening_review_logs
            WHERE opening_id=? AND changed_fields LIKE ? ORDER BY id DESC""",
        (opening_id, f'%"batch_id": "{batch_id}"%')).fetchall()
    return dict(rows[0]) if rows else None


def apply_group(connection, payload: dict, group: dict, timestamp: str) -> dict:
    state = load_pair(connection, group, lock=True)
    duplicate = state["duplicate"]
    batch_id = str(payload["batch_id"])
    reviewer = str(payload["reviewer"])
    existing_log = batch_log(connection, duplicate["opening_id"], batch_id)
    if duplicate["review_status"] == "rejected":
        if existing_log and existing_log["new_status"] == "rejected":
            return {"opening_id": duplicate["opening_id"], "action": "NO_OP"}
        raise RuntimeError("opening is rejected by a different review; refusing overwrite")
    changed_fields = {
        "batch_id": batch_id,
        "resolution": "CONFIRMED_DUPLICATE",
        "winner_opening_id": group["winner_opening_id"],
        "reason": group["reason"],
        "before": {
            "review_status": duplicate["review_status"],
            "reviewed_by": duplicate["reviewed_by"],
            "reviewed_at": duplicate["reviewed_at"],
            "updated_at": duplicate["updated_at"],
        },
    }
    connection.execute(
        """UPDATE job_openings SET review_status='rejected',reviewed_by=?,
                  reviewed_at=?,updated_at=? WHERE opening_id=?""",
        (reviewer, timestamp, timestamp, duplicate["opening_id"]))
    connection.execute(
        """INSERT INTO opening_review_logs(opening_id,parent_job_id,actor_user_id,
                  old_status,new_status,changed_fields,reviewed_at)
             VALUES(?,?,?,?,?,?,?)""",
        (duplicate["opening_id"], duplicate["parent_job_id"], reviewer,
         duplicate["review_status"], "rejected",
         json.dumps(changed_fields, ensure_ascii=False, sort_keys=True), timestamp))
    return {"opening_id": duplicate["opening_id"], "action": "REJECT_DUPLICATE"}


def rollback_group(connection, payload: dict, group: dict, timestamp: str) -> dict:
    duplicate_id = str(group["duplicate_opening_id"])
    log = batch_log(connection, duplicate_id, str(payload["batch_id"]))
    if not log:
        return {"opening_id": duplicate_id, "action": "NO_OP"}
    changed = json.loads(log["changed_fields"] or "{}")
    before = changed.get("before") or {}
    current = connection.execute(
        "SELECT * FROM job_openings WHERE opening_id=? FOR UPDATE",
        (duplicate_id,)).fetchone()
    if not current:
        raise RuntimeError(f"opening missing during rollback: {duplicate_id}")
    rollback_batch = str(payload["batch_id"]) + ":rollback"
    if batch_log(connection, duplicate_id, rollback_batch):
        return {"opening_id": duplicate_id, "action": "NO_OP"}
    if current["review_status"] != "rejected" or current["reviewed_by"] != payload["reviewer"]:
        raise RuntimeError("opening changed after remediation; refusing rollback")
    old_status = str(before.get("review_status") or "verified")
    connection.execute(
        """UPDATE job_openings SET review_status=?,reviewed_by=?,reviewed_at=?,
                  updated_at=? WHERE opening_id=?""",
        (old_status, before.get("reviewed_by"), before.get("reviewed_at"),
         timestamp, duplicate_id))
    rollback_fields = {
        "batch_id": rollback_batch,
        "rolled_back_batch_id": payload["batch_id"],
        "restored_status": old_status,
    }
    connection.execute(
        """INSERT INTO opening_review_logs(opening_id,parent_job_id,actor_user_id,
                  old_status,new_status,changed_fields,reviewed_at)
             VALUES(?,?,?,?,?,?,?)""",
        (duplicate_id, current["parent_job_id"], payload["reviewer"],
         "rejected", old_status,
         json.dumps(rollback_fields, ensure_ascii=False, sort_keys=True), timestamp))
    return {"opening_id": duplicate_id, "action": "ROLLBACK"}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--rollback", action="store_true")
    parser.add_argument("--backup", type=Path)
    parser.add_argument("--backup-sha256")
    parser.add_argument("--database-url", default=os.environ.get(
        "DATABASE_URL", "postgresql://faymeg@127.0.0.1:55441/jobradar_local"))
    args = parser.parse_args()
    payload = load_manifest(args.manifest)
    writing = args.apply or args.rollback
    if args.apply and os.environ.get(APPLY_GUARD) != "1":
        raise SystemExit(f"apply requires {APPLY_GUARD}=1")
    if args.rollback and os.environ.get(ROLLBACK_GUARD) != "1":
        raise SystemExit(f"rollback requires {ROLLBACK_GUARD}=1")
    if writing:
        if not args.backup or not args.backup_sha256:
            raise SystemExit("apply/rollback requires --backup and --backup-sha256")
        actual_sha = file_sha256(args.backup)
        if actual_sha != args.backup_sha256:
            raise SystemExit("backup SHA-256 mismatch")
    os.environ.update({
        "DATABASE_BACKEND": "postgresql",
        "DATABASE_URL": guarded_url(args.database_url, read_only=not writing),
        "DB_STATEMENT_TIMEOUT": "0",
        "DB_POOL_MIN_SIZE": "1",
        "DB_POOL_MAX_SIZE": "2",
    })
    import store  # noqa: PLC0415
    import db  # noqa: PLC0415

    connection = store.conn()
    try:
        identity = dict(connection.execute(
            """SELECT current_database() AS database,inet_server_port() AS port,
                      current_setting('transaction_read_only') AS read_only""").fetchone())
        expected_read_only = "off" if writing else "on"
        if identity != {"database": EXPECTED_DATABASE, "port": EXPECTED_PORT,
                        "read_only": expected_read_only}:
            raise RuntimeError(f"unexpected database identity: {identity}")
        if writing:
            # The identity query opens a transaction in psycopg. End that
            # read-only probe before selecting the isolation level for writes.
            connection.rollback()
            connection.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE")
        states = []
        writes = 0
        timestamp = store.now_iso()
        for group in payload["groups"]:
            if args.apply:
                result = apply_group(connection, payload, group, timestamp)
            elif args.rollback:
                result = rollback_group(connection, payload, group, timestamp)
            else:
                result = load_pair(connection, group)
            states.append(result)
            if result.get("action") not in (None, "NO_OP"):
                writes += 1
        if writing:
            connection.commit()
        output = {
            "ok": True,
            "mode": "rollback" if args.rollback else "apply" if args.apply else "dry-run",
            "database": identity,
            "batch_id": payload["batch_id"],
            "reviewer": payload["reviewer"],
            "manifest_sha256": file_sha256(args.manifest),
            "backup_sha256": args.backup_sha256 if writing else None,
            "group_count": len(payload["groups"]),
            "database_writes": writes,
            "groups": states,
        }
        print(json.dumps(output, ensure_ascii=False, indent=2, default=str))
        return 0
    except Exception:
        if writing:
            connection.rollback()
        raise
    finally:
        connection.close()
        db.close_pool()


if __name__ == "__main__":
    raise SystemExit(main())
