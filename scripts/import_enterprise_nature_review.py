#!/usr/bin/env python3
"""Validate or explicitly apply enterprise-nature review results.

The default operation is read-only dry-run. Applying requires both --apply and
JOBRADAR_ALLOW_ENTERPRISE_NATURE_APPLY=1; no apply operation is run in this
acceptance phase.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from validate_enterprise_nature_review import load_rows, read_only_url, validate_rows  # noqa: E402


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("--batch-id", required=True)
    parser.add_argument("--reviewer", required=True)
    parser.add_argument("--database-url", default=os.environ.get(
        "DATABASE_URL", "postgresql://faymeg@127.0.0.1:55441/jobradar_local"))
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.apply and os.environ.get("JOBRADAR_ALLOW_ENTERPRISE_NATURE_APPLY") != "1":
        raise SystemExit("apply is disabled unless JOBRADAR_ALLOW_ENTERPRISE_NATURE_APPLY=1")
    if args.apply and args.dry_run:
        raise SystemExit("choose --apply or --dry-run, not both")
    rows = load_rows(args.input)
    input_sha = hashlib.sha256(args.input.read_bytes()).hexdigest()
    os.environ.update({
        "DATABASE_BACKEND": "postgresql",
        "DATABASE_URL": read_only_url(args.database_url) if not args.apply else args.database_url,
        "DB_STATEMENT_TIMEOUT": "0",
        "DB_POOL_MIN_SIZE": "1",
        "DB_POOL_MAX_SIZE": "2",
    })
    import store  # noqa: PLC0415
    connection = store.conn()
    identity = dict(connection.execute("""SELECT current_database() AS database,
        inet_server_port() AS port,current_setting('transaction_read_only') AS read_only""").fetchone())
    if not args.apply and identity != {"database": "jobradar_local", "port": 55441, "read_only": "on"}:
        raise RuntimeError(f"unexpected database identity: {identity}")
    database_rows = {
        str(row["employer_id"]): dict(row)
        for row in connection.execute("""SELECT employer_id,enterprise_nature,
            enterprise_nature_status FROM employer_entities""").fetchall()
    }
    result = validate_rows(rows, database_rows)
    result.update({"batch_id": args.batch_id, "reviewer": args.reviewer,
                   "input_sha256": input_sha, "database": identity,
                   "dry_run": not args.apply, "database_writes": 0})
    if not result["ok"]:
        connection.close()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 2
    confirmed_rows = [row for row in rows
                      if str(row.get("review_decision") or "").strip().upper() == "CONFIRMED"]
    if not args.apply:
        result["planned_updates"] = [{
            "canonical_employer_id": str(row["canonical_employer_id"]).strip(),
            "enterprise_nature": str(row["confirmed_enterprise_nature"]).strip(),
            "action": "UPDATE_PENDING_ONLY",
        } for row in confirmed_rows]
        connection.close()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    # Formal apply is intentionally guarded and transaction-scoped. The command
    # is not invoked by this task; future use must provide a verified backup.
    connection.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE")
    ts = now_iso()
    connection.execute("""INSERT INTO company_organization_review_batches(
        review_batch_id,batch_type,batch_status,input_manifest,input_manifest_sha256,
        expected_entity_count,expected_job_count,created_at,updated_at)
      VALUES(?,?,?,?,?,?,?,?,?)
      ON CONFLICT(review_batch_id) DO NOTHING""", (
        args.batch_id, "ENTERPRISE_NATURE_REVIEW", "APPLYING", str(args.input), input_sha,
        len(confirmed_rows), 0, ts, ts))
    applied = 0
    for row in confirmed_rows:
        employer_id = str(row["canonical_employer_id"]).strip()
        nature = str(row["confirmed_enterprise_nature"]).strip()
        current = connection.execute(
            "SELECT * FROM employer_entities WHERE employer_id=? FOR UPDATE", (employer_id,)).fetchone()
        if not current or current["enterprise_nature_status"] == "MANUAL_CONFIRMED":
            raise RuntimeError(f"refusing protected or missing entity {employer_id}")
        evidence_id = "enev_" + hashlib.sha256(
            f"{args.batch_id}:{employer_id}:{input_sha}".encode()).hexdigest()[:24]
        before = {"enterprise_nature": current["enterprise_nature"],
                  "enterprise_nature_status": current["enterprise_nature_status"]}
        connection.execute("""INSERT INTO company_field_evidence(
            evidence_id,company_key,field_name,field_value,source_type,source_ref,
            confidence,verification_status,verified_at,rule_version,created_at)
          VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(evidence_id) DO NOTHING""", (
            evidence_id, employer_id, "enterprise_nature", nature, "GPT_REVIEW",
            str(row.get("evidence_url") or ""), float(row.get("confidence") or 0),
            "MANUAL_CONFIRMED", ts, args.batch_id, ts))
        connection.execute("""UPDATE employer_entities SET enterprise_nature=?,
            enterprise_nature_status='MANUAL_CONFIRMED',enterprise_nature_source_type='GPT_REVIEW',
            enterprise_nature_evidence_id=?,enterprise_nature_review_batch_id=?,
            enterprise_nature_conflict_reason=NULL WHERE employer_id=?""", (
            nature, evidence_id, args.batch_id, employer_id))
        after = {"enterprise_nature": nature, "enterprise_nature_status": "MANUAL_CONFIRMED"}
        change_id = "echn_" + hashlib.sha256(
            f"{args.batch_id}:{employer_id}:{input_sha}".encode()).hexdigest()[:24]
        connection.execute("""INSERT INTO company_organization_change_history(
            change_id,review_batch_id,table_name,record_key,operation,before_json,
            after_json,idempotency_key,created_at) VALUES(?,?,?,?,?,?,?,?,?)
          ON CONFLICT(idempotency_key) DO NOTHING""", (
            change_id, args.batch_id, "employer_entities", employer_id, "UPDATE",
            json.dumps(before, ensure_ascii=False), json.dumps(after, ensure_ascii=False),
            f"{args.batch_id}:enterprise_nature:{employer_id}", ts))
        applied += 1
    connection.execute("""UPDATE company_organization_review_batches
        SET batch_status='APPLIED',approved_by=?,approved_at=?,updated_at=?
      WHERE review_batch_id=?""", (args.reviewer, ts, ts, args.batch_id))
    connection.commit()
    result["database_writes"] = applied
    connection.close()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
