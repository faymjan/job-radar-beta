#!/usr/bin/env python3
"""Focused coverage for the non-persisting fixed-account verifier."""

import hashlib
import importlib.util
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "fixed_account_verifier",
    ROOT / "scripts/verify_fixed_accounts_interactive.py",
)
VERIFIER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(VERIFIER)


def fixture_row(password="correct-password"):
    salt = bytes.fromhex("00112233445566778899aabbccddeeff")
    password_hash = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, VERIFIER.ITERATIONS
    ).hex()
    return {
        "email": "user@example.test",
        "user_id": "u_test",
        "role": "user",
        "account_status": "active",
        "membership_tier": "free",
        "pwd_hash": password_hash,
        "pwd_salt": salt.hex(),
    }


def test_direct_verification_uses_formal_pbkdf2_contract():
    row = fixture_row()
    assert VERIFIER.direct_verify(row, "correct-password") is True
    assert VERIFIER.direct_verify(row, "wrong-password") is False


def test_public_result_never_contains_authentication_material():
    result = VERIFIER.public_result(fixture_row(), True, True)
    assert result["store_verified"] is True
    assert result["direct_verified"] is True
    assert result["crosscheck_equal"] is True
    assert set(result) == {
        "email", "store_verified", "direct_verified", "crosscheck_equal",
        "user_id", "role", "status", "tier",
    }
    assert "pwd_hash" not in result and "pwd_salt" not in result


if __name__ == "__main__":
    test_direct_verification_uses_formal_pbkdf2_contract()
    test_public_result_never_contains_authentication_material()
    print("fixed account verifier tests: ok")
