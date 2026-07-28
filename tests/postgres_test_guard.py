"""Fail-closed identity checks for writable PostgreSQL acceptance targets."""

from dataclasses import dataclass
import os
from urllib.parse import unquote, urlsplit


class PostgreSQLTestGuardError(RuntimeError):
    pass


@dataclass(frozen=True)
class PostgreSQLTestTarget:
    url: str
    host: str
    port: int
    database: str

    @property
    def label(self):
        return f"host={self.host} port={self.port} database={self.database}"


def _required(name, environ):
    value = str(environ.get(name) or "").strip()
    if not value:
        raise PostgreSQLTestGuardError(f"{name} is required")
    return value


def load_target(environ=None, require_writes=True):
    env = os.environ if environ is None else environ
    url = _required("TEST_POSTGRES_DATABASE_URL", env)
    try:
        parsed = urlsplit(url)
        configured_host = parsed.hostname or ""
        if parsed.port is None:
            raise PostgreSQLTestGuardError(
                "TEST_POSTGRES_DATABASE_URL must include an explicit port")
        configured_port = parsed.port
    except ValueError as exc:
        raise PostgreSQLTestGuardError(
            "TEST_POSTGRES_DATABASE_URL is invalid") from exc
    configured_database = unquote(parsed.path.rsplit("/", 1)[-1]).strip()
    if parsed.scheme.lower() not in ("postgresql", "postgres"):
        raise PostgreSQLTestGuardError(
            "TEST_POSTGRES_DATABASE_URL must use postgresql://")

    expected_host = _required("TEST_POSTGRES_EXPECTED_HOST", env)
    expected_database = _required("TEST_POSTGRES_EXPECTED_DATABASE", env)
    try:
        expected_port = int(_required("TEST_POSTGRES_EXPECTED_PORT", env))
    except ValueError as exc:
        raise PostgreSQLTestGuardError(
            "TEST_POSTGRES_EXPECTED_PORT must be an integer") from exc
    if expected_port < 1 or expected_port > 65535:
        raise PostgreSQLTestGuardError(
            "TEST_POSTGRES_EXPECTED_PORT must be between 1 and 65535")
    if "test" not in expected_database.lower():
        raise PostgreSQLTestGuardError(
            "refusing PostgreSQL test target: expected database must contain 'test'")
    if (configured_host, configured_port, configured_database) != (
            expected_host, expected_port, expected_database):
        raise PostgreSQLTestGuardError(
            "PostgreSQL URL identity does not match explicit expected host/port/database")
    if require_writes and str(env.get("TEST_POSTGRES_ALLOW_WRITES") or "") != "1":
        raise PostgreSQLTestGuardError(
            "TEST_POSTGRES_ALLOW_WRITES=1 is required for this disposable target")
    return PostgreSQLTestTarget(
        url=url, host=expected_host, port=expected_port,
        database=expected_database)


def verify_connection(connection, target):
    row = connection.execute(
        "SELECT current_database() AS database_name,"
        "inet_server_addr()::text AS server_host,"
        "inet_server_port() AS server_port"
    ).fetchone()
    actual_database = str(row["database_name"] or "")
    actual_port = int(row["server_port"] or 0)
    actual_host = str(row["server_host"] or target.host)
    if actual_database != target.database or actual_port != target.port:
        raise PostgreSQLTestGuardError(
            "connected PostgreSQL identity does not match expected database/port")
    print(
        "postgresql identity preflight: PASS "
        f"configured_host={target.host} server_host={actual_host} "
        f"port={actual_port} database={actual_database}")
    return {
        "configuredHost": target.host,
        "serverHost": actual_host,
        "port": actual_port,
        "database": actual_database,
    }
