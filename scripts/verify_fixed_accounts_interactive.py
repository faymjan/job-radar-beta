#!/usr/bin/env python3
"""Interactively verify fixed local accounts without persisting passwords."""

from __future__ import annotations

import getpass
import hashlib
import json
import os
from pathlib import Path
import secrets
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

DATABASE_URL = "postgresql://127.0.0.1:55441/jobradar_local"
EMAILS = (
    "286512146@qq.com",
    "chowyeeh@qq.com",
    "faymeg@qq.com",
)
ITERATIONS = 200_000


def direct_verify(row, password):
    try:
        expected = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            bytes.fromhex(row["pwd_salt"]),
            ITERATIONS,
        ).hex()
    except (AttributeError, TypeError, ValueError):
        return False
    return secrets.compare_digest(expected, row["pwd_hash"])


def public_result(row, store_verified, direct_verified):
    return {
        "email": row["email"],
        "store_verified": bool(store_verified),
        "direct_verified": bool(direct_verified),
        "crosscheck_equal": bool(store_verified) == bool(direct_verified),
        "user_id": row["user_id"],
        "role": row["role"],
        "status": row["account_status"],
        "tier": row["membership_tier"],
    }


def main():
    # Set the fixed local endpoint before importing the application modules so
    # inherited shell state cannot redirect this credential check.
    os.environ["DATABASE_BACKEND"] = "postgresql"
    os.environ["DATABASE_URL"] = DATABASE_URL

    import db
    import store

    connection = store.conn()
    try:
        identity = connection.execute(
            "SELECT current_database() database, inet_server_addr() host, "
            "inet_server_port() port"
        ).fetchone()
        if (
            identity["database"] != "jobradar_local"
            or str(identity["host"]) != "127.0.0.1"
            or int(identity["port"]) != 55441
        ):
            raise RuntimeError("database_identity_mismatch")
        rows = {
            row["email"]: row
            for row in connection.execute(
                "SELECT user_id,email,role,account_status,membership_tier,"
                "pwd_hash,pwd_salt FROM users WHERE email IN (?,?,?)",
                EMAILS,
            ).fetchall()
        }
    finally:
        connection.close()

    results = []
    for email in EMAILS:
        row = rows.get(email)
        if row is None:
            raise RuntimeError(f"fixed_account_missing:{email}")
        password = getpass.getpass(f"Password for {email}: ")
        store_verified = store.verify_password(row["user_id"], password)
        direct_verified = direct_verify(row, password)
        result = public_result(row, store_verified, direct_verified)
        password = None
        print(json.dumps(result, ensure_ascii=False), flush=True)
        results.append(result)

    db.close_pool()
    return 0 if all(
        result["store_verified"]
        and result["direct_verified"]
        and result["crosscheck_equal"]
        for result in results
    ) else 2


if __name__ == "__main__":
    raise SystemExit(main())
