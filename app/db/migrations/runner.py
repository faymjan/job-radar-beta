"""Versioned PostgreSQL migration runner with checksum verification."""

import importlib
import re

from .postgres import MIGRATIONS


class MigrationError(RuntimeError):
    pass


def _accepted_checksums(module):
    accepted = getattr(module, "accepted_checksums", None)
    if accepted is None:
        return {module.checksum()}
    return set(accepted())


_DOLLAR_START = re.compile(r"\$[A-Za-z_][A-Za-z0-9_]*\$|\$\$")


def split_statements(script):
    """Split migration SQL at code-level semicolons.

    Strings, identifiers, comments, and PostgreSQL dollar-quoted function
    bodies are preserved. This keeps schema execution independent of driver
    multi-statement behavior.
    """
    statements, buffer = [], []
    index, state, dollar_tag = 0, "code", None
    while index < len(script):
        char = script[index]
        following = script[index + 1] if index + 1 < len(script) else ""
        if state == "code":
            if char == "'":
                state = "single"
                buffer.append(char)
            elif char == '"':
                state = "double"
                buffer.append(char)
            elif char == "-" and following == "-":
                state = "line_comment"
                buffer.extend((char, following))
                index += 1
            elif char == "/" and following == "*":
                state = "block_comment"
                buffer.extend((char, following))
                index += 1
            elif char == "$":
                match = _DOLLAR_START.match(script, index)
                if match:
                    dollar_tag = match.group(0)
                    state = "dollar"
                    buffer.append(dollar_tag)
                    index = match.end() - 1
                else:
                    buffer.append(char)
            elif char == ";":
                statement = "".join(buffer).strip()
                if statement:
                    statements.append(statement)
                buffer = []
            else:
                buffer.append(char)
        elif state == "single":
            buffer.append(char)
            if char == "'":
                if following == "'":
                    buffer.append(following)
                    index += 1
                else:
                    state = "code"
        elif state == "double":
            buffer.append(char)
            if char == '"':
                if following == '"':
                    buffer.append(following)
                    index += 1
                else:
                    state = "code"
        elif state == "line_comment":
            buffer.append(char)
            if char in "\r\n":
                state = "code"
        elif state == "block_comment":
            buffer.append(char)
            if char == "*" and following == "/":
                buffer.append(following)
                index += 1
                state = "code"
        elif state == "dollar":
            if dollar_tag and script.startswith(dollar_tag, index):
                buffer.append(dollar_tag)
                index += len(dollar_tag) - 1
                state, dollar_tag = "code", None
            else:
                buffer.append(char)
        index += 1
    tail = "".join(buffer).strip()
    if tail:
        statements.append(tail)
    if state not in ("code", "line_comment"):
        raise MigrationError(f"unterminated migration SQL {state}")
    return statements


def _modules():
    prefix = "db.migrations.postgres."
    return [importlib.import_module(prefix + name) for name in MIGRATIONS]


def ensure_ledger(connection):
    connection.execute("""
        CREATE TABLE IF NOT EXISTS schema_migrations (
          version TEXT PRIMARY KEY,
          name TEXT NOT NULL,
          checksum TEXT NOT NULL,
          applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    connection.commit()


def migration_status(connection):
    ensure_ledger(connection)
    applied = {
        row["version"]: row for row in connection.execute(
            "SELECT version,name,checksum,applied_at FROM schema_migrations"
        ).fetchall()
    }
    status = []
    for module in _modules():
        row = applied.get(module.VERSION)
        checksum = module.checksum()
        state = "PENDING"
        if row:
            state = "APPLIED" if row["checksum"] in _accepted_checksums(module) else "CHECKSUM_MISMATCH"
        status.append({
            "version": module.VERSION,
            "name": module.NAME,
            "checksum": checksum,
            "state": state,
            "applied_at": row["applied_at"] if row else None,
            "destructive": bool(module.IS_DESTRUCTIVE),
        })
    return status


def migration_status_read_only(connection):
    """Return migration status without creating or updating the ledger.

    ``serve`` uses this guard so an unprepared database is rejected rather than
    being repaired as a side effect of starting HTTP.  A missing ledger is
    represented as all migrations pending; callers can safely close the
    connection and run the explicit ``migrate`` command.
    """
    try:
        applied = {
            row["version"]: row for row in connection.execute(
                "SELECT version,name,checksum,applied_at FROM schema_migrations"
            ).fetchall()
        }
    except Exception:
        applied = {}
    status = []
    for module in _modules():
        row = applied.get(module.VERSION)
        checksum = module.checksum()
        state = "PENDING"
        if row:
            state = "APPLIED" if row["checksum"] in _accepted_checksums(module) else "CHECKSUM_MISMATCH"
        status.append({
            "version": module.VERSION,
            "name": module.NAME,
            "checksum": checksum,
            "state": state,
            "applied_at": row["applied_at"] if row else None,
            "destructive": bool(module.IS_DESTRUCTIVE),
        })
    return status


def apply_migrations(connection, allow_destructive=False, target_version=None):
    modules = _modules()
    if target_version is not None:
        known_versions = {module.VERSION for module in modules}
        if target_version not in known_versions:
            raise MigrationError(f"unknown target migration {target_version}")
    ensure_ledger(connection)
    connection.execute("SELECT pg_advisory_xact_lock(?)", (0x4A6F625261646172,))
    existing = {
        row["version"]: row for row in connection.execute(
            "SELECT version,name,checksum FROM schema_migrations"
        ).fetchall()
    }
    applied = []
    try:
        for module in modules:
            if target_version is not None and module.VERSION > target_version:
                break
            checksum = module.checksum()
            current = existing.get(module.VERSION)
            if current:
                if current["checksum"] not in _accepted_checksums(module):
                    raise MigrationError(
                        f"migration {module.VERSION} checksum changed after application")
                continue
            if module.IS_DESTRUCTIVE and not allow_destructive:
                raise MigrationError(
                    f"migration {module.VERSION} is destructive and requires explicit approval")
            for statement in split_statements(module.sql()):
                connection.execute(statement)
            connection.execute(
                """INSERT INTO schema_migrations(version,name,checksum,applied_at)
                   VALUES(?,?,?,CURRENT_TIMESTAMP)""",
                (module.VERSION, module.NAME, checksum),
            )
            applied.append(module.VERSION)
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    return applied
