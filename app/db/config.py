"""Validated database configuration with redacted diagnostics."""

from dataclasses import dataclass
import os
from urllib.parse import quote, unquote, urlsplit, urlunsplit


class DatabaseConfigurationError(RuntimeError):
    pass


@dataclass(frozen=True)
class DatabaseConfig:
    backend: str
    sqlite_path: str
    database_url: str
    pool_min_size: int
    pool_max_size: int
    connect_timeout: float
    statement_timeout_ms: int


def _int_env(name, default, minimum=0):
    raw = str(os.environ.get(name, default)).strip()
    try:
        value = int(raw)
    except ValueError as exc:
        raise DatabaseConfigurationError(f"{name} must be an integer") from exc
    if value < minimum:
        raise DatabaseConfigurationError(f"{name} must be >= {minimum}")
    return value


def _float_env(name, default, minimum=0.0):
    raw = str(os.environ.get(name, default)).strip()
    try:
        value = float(raw)
    except ValueError as exc:
        raise DatabaseConfigurationError(f"{name} must be a number") from exc
    if value < minimum:
        raise DatabaseConfigurationError(f"{name} must be >= {minimum}")
    return value


def load_database_config(default_sqlite_path=None):
    # PostgreSQL is the only formal runtime backend. SQLite remains available
    # when compatibility tests and historical migration tools select it
    # explicitly.
    backend = str(os.environ.get("DATABASE_BACKEND", "postgresql")).strip().lower()
    if backend == "postgres":
        backend = "postgresql"
    if backend not in ("sqlite", "postgresql"):
        raise DatabaseConfigurationError(
            "DATABASE_BACKEND must be 'sqlite' or 'postgresql'")

    sqlite_path = str(os.environ.get(
        "SQLITE_DATABASE_PATH", default_sqlite_path or "")).strip()
    database_url = str(os.environ.get("DATABASE_URL", "")).strip()
    pool_min = _int_env("DB_POOL_MIN_SIZE", "1", 0)
    pool_max = _int_env("DB_POOL_MAX_SIZE", "10", 1)
    if pool_min > pool_max:
        raise DatabaseConfigurationError(
            "DB_POOL_MIN_SIZE must not exceed DB_POOL_MAX_SIZE")
    connect_timeout = _float_env("DB_CONNECT_TIMEOUT", "10", 0.1)
    statement_timeout = _int_env("DB_STATEMENT_TIMEOUT", "15000", 0)

    if backend == "sqlite" and not sqlite_path:
        raise DatabaseConfigurationError(
            "SQLITE_DATABASE_PATH is required for the SQLite backend")
    if backend == "postgresql":
        if not database_url:
            raise DatabaseConfigurationError(
                "DATABASE_URL is required for the PostgreSQL backend")
        scheme = urlsplit(database_url).scheme.lower()
        if scheme not in ("postgresql", "postgres"):
            raise DatabaseConfigurationError(
                "DATABASE_URL must use the postgresql:// scheme")

    return DatabaseConfig(
        backend=backend,
        sqlite_path=sqlite_path,
        database_url=database_url,
        pool_min_size=pool_min,
        pool_max_size=pool_max,
        connect_timeout=connect_timeout,
        statement_timeout_ms=statement_timeout,
    )


def mask_database_url(value):
    """Return a log-safe URL without exposing a password."""
    value = str(value or "").strip()
    if not value:
        return ""
    try:
        parsed = urlsplit(value)
    except ValueError:
        return "<invalid-database-url>"
    if not parsed.hostname:
        return "<invalid-database-url>"
    user = unquote(parsed.username or "")
    auth = quote(user, safe="") if user else ""
    if parsed.password is not None:
        auth += (":" if auth else "") + "***"
    if auth:
        auth += "@"
    host = parsed.hostname
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    port = f":{parsed.port}" if parsed.port else ""
    return urlunsplit((parsed.scheme, f"{auth}{host}{port}", parsed.path,
                       parsed.query, parsed.fragment))
