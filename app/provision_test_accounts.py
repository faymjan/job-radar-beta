# -*- coding: utf-8 -*-
"""Idempotently provision the fixed JobRadar acceptance accounts.

Passwords are read only from environment variables. They are never printed,
logged, or stored outside the normal application password hash columns.
"""
import os
import hashlib
import secrets

import auth
import store


ACCOUNTS = (
    {
        "email": "286512146@qq.com",
        "display_name": "Acceptance User",
        "role": "user",
        "membership_tier": "free",
        "password_env": "JOBRADAR_ACCEPTANCE_USER_PASSWORD",
    },
    {
        "email": "chowyeeh@qq.com",
        "display_name": "Acceptance VIP",
        "role": "user",
        "membership_tier": "vip",
        "password_env": "JOBRADAR_ACCEPTANCE_VIP_PASSWORD",
    },
    {
        "email": "faymeg@qq.com",
        "display_name": "Acceptance Superadmin",
        "role": "superadmin",
        "membership_tier": "vip",
        "password_env": "JOBRADAR_ACCEPTANCE_SUPERADMIN_PASSWORD",
    },
)


def _password_for(account):
    password = os.environ.get(account["password_env"])
    if not password:
        raise RuntimeError("missing password environment variable: " + account["password_env"])
    if len(password) < 12:
        raise RuntimeError(account["password_env"] + " must be at least 12 characters")
    return password


def _desired_fields(account):
    return {
        "email": account["email"].strip().lower(),
        "display_name": account["display_name"],
        "role": account["role"],
        "membership_tier": account["membership_tier"],
        "membership_expires_at": None,
        "account_status": "active",
        "deleted_at": None,
    }


def _insert_account(connection, desired, password):
    password_hash, password_salt = auth.hash_password(password)
    uid = store.uid_of(desired["email"])
    connection.execute(
        """INSERT INTO users(
             user_id,email,display_name,role,membership_tier,
             membership_expires_at,account_status,pwd_hash,pwd_salt,created_at)
           VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (
            uid,
            desired["email"],
            desired["display_name"],
            desired["role"],
            desired["membership_tier"],
            desired["membership_expires_at"],
            desired["account_status"],
            password_hash,
            password_salt,
            store.now_iso(),
        ),
    )
    return uid


def _update_account(connection, existing, desired, password_matches, password):
    assignments = []
    values = []
    for field in (
        "display_name",
        "role",
        "membership_tier",
        "membership_expires_at",
        "account_status",
        "deleted_at",
    ):
        if existing.get(field) != desired[field]:
            assignments.append(field + "=?")
            values.append(desired[field])
    if not password_matches:
        password_hash, password_salt = auth.hash_password(password)
        assignments.extend(("pwd_hash=?", "pwd_salt=?"))
        values.extend((password_hash, password_salt))
    if not assignments:
        return False
    values.append(existing["user_id"])
    connection.execute(
        "UPDATE users SET " + ",".join(assignments) + " WHERE user_id=?",
        values,
    )
    connection.execute("UPDATE sessions SET revoked=1 WHERE user_id=?", (existing["user_id"],))
    return True


def _password_matches(existing, password):
    try:
        expected = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            bytes.fromhex(existing["pwd_salt"]),
            200000,
        ).hex()
    except (TypeError, ValueError):
        return False
    return secrets.compare_digest(expected, existing["pwd_hash"])


def provision_accounts():
    """Provision all fixed accounts and return created/updated/unchanged counts."""
    passwords = {account["email"]: _password_for(account) for account in ACCOUNTS}
    store.init_db()
    summary = {"created": 0, "updated": 0, "unchanged": 0, "accounts": []}
    connection = store.conn()
    try:
        for account in ACCOUNTS:
            desired = _desired_fields(account)
            existing = connection.execute(
                "SELECT * FROM users WHERE email=?", (desired["email"],)
            ).fetchone()
            if existing is None:
                uid = _insert_account(connection, desired, passwords[account["email"]])
                summary["created"] += 1
            else:
                uid = existing["user_id"]
                password_matches = _password_matches(existing, passwords[account["email"]])
                if _update_account(
                    connection, dict(existing), desired, password_matches,
                    passwords[account["email"]],
                ):
                    summary["updated"] += 1
                else:
                    summary["unchanged"] += 1
            summary["accounts"].append({
                "email": desired["email"],
                "role": desired["role"],
                "membership_tier": desired["membership_tier"],
                "user_id": uid,
            })
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
    return summary


def main():
    try:
        summary = provision_accounts()
    except RuntimeError as exc:
        raise SystemExit(str(exc))
    print(
        "acceptance account provisioning: "
        f"created={summary['created']} updated={summary['updated']} "
        f"unchanged={summary['unchanged']}"
    )
    for account in summary["accounts"]:
        print(
            " - {email} role={role} tier={membership_tier}".format(**account)
        )


if __name__ == "__main__":
    main()
