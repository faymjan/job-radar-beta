#!/usr/bin/env python3
"""The PostgreSQL test guard rejects implicit or mismatched targets."""

import os
import sys


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests"))

from postgres_test_guard import PostgreSQLTestGuardError, load_target


def rejects(environment, expected_fragment):
    try:
        load_target(environment)
    except PostgreSQLTestGuardError as exc:
        assert expected_fragment in str(exc), str(exc)
        return
    raise AssertionError("unsafe PostgreSQL target was accepted")


rejects({}, "TEST_POSTGRES_DATABASE_URL is required")
rejects({
    "TEST_POSTGRES_DATABASE_URL":
        "postgresql://operator:secret@127.0.0.1/jobradar_integration_v2_test",
    "TEST_POSTGRES_EXPECTED_HOST": "127.0.0.1",
    "TEST_POSTGRES_EXPECTED_PORT": "55441",
    "TEST_POSTGRES_EXPECTED_DATABASE": "jobradar_integration_v2_test",
    "TEST_POSTGRES_ALLOW_WRITES": "1",
}, "must include an explicit port")
rejects({
    "TEST_POSTGRES_DATABASE_URL":
        "postgresql://operator:secret@127.0.0.1:55441/jobradar_integration_v2_test",
    "TEST_POSTGRES_EXPECTED_HOST": "127.0.0.1",
    "TEST_POSTGRES_EXPECTED_PORT": "55441",
    "TEST_POSTGRES_EXPECTED_DATABASE": "jobradar_integration_v2_test",
}, "TEST_POSTGRES_ALLOW_WRITES=1")

target = load_target({
    "TEST_POSTGRES_DATABASE_URL":
        "postgresql://operator:secret@127.0.0.1:55441/jobradar_integration_v2_test",
    "TEST_POSTGRES_EXPECTED_HOST": "127.0.0.1",
    "TEST_POSTGRES_EXPECTED_PORT": "55441",
    "TEST_POSTGRES_EXPECTED_DATABASE": "jobradar_integration_v2_test",
    "TEST_POSTGRES_ALLOW_WRITES": "1",
})
assert target.label == (
    "host=127.0.0.1 port=55441 database=jobradar_integration_v2_test")
assert "secret" not in target.label
print("postgresql test guard: PASS")
