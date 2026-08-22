#!/usr/bin/env python3
"""Create a verified host-side PostgreSQL backup for the JobRadar runtime.

The application container reaches PostgreSQL through ``host.docker.internal``.
That name is deliberately container-only.  A backup executed on the Docker
host must instead use the loopback PostgreSQL listener.  This small runner
keeps that boundary explicit and never puts a database URL or password on a
``pg_dump`` command line.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Mapping
from urllib.parse import unquote, urlsplit


RUNTIME_HOST = "host.docker.internal"
HOST_BACKUP_HOST = "127.0.0.1"
PRODUCTION_PORT = 15432
PRODUCTION_DATABASE = "jobradar"
PRODUCTION_USER = "jobradar"


class BackupRefused(RuntimeError):
    """Raised before an incomplete or unsafe backup can be accepted."""


@dataclass(frozen=True)
class BackupTarget:
    user: str
    password: str
    database: str
    host: str = HOST_BACKUP_HOST
    port: int = PRODUCTION_PORT

    def public_metadata(self) -> dict[str, object]:
        return {
            "host": self.host,
            "port": self.port,
            "database": self.database,
            "user": self.user,
        }


def host_backup_target(runtime_database_url: str) -> BackupTarget:
    """Map the approved container URL to the approved host backup target.

    No caller-selected host, port, database, or user is accepted.  This keeps
    a production backup from silently targeting an arbitrary PostgreSQL server.
    """
    try:
        parsed = urlsplit(str(runtime_database_url or ""))
        port = parsed.port
    except ValueError as exc:
        raise BackupRefused("runtime database URL has an invalid port") from exc
    if parsed.scheme not in {"postgres", "postgresql"}:
        raise BackupRefused("runtime database URL must use PostgreSQL")
    if parsed.hostname != RUNTIME_HOST:
        raise BackupRefused("runtime database URL must use the container endpoint")
    if port != PRODUCTION_PORT:
        raise BackupRefused("runtime database URL port does not match production")
    if parsed.path != f"/{PRODUCTION_DATABASE}" or parsed.query or parsed.fragment:
        raise BackupRefused("runtime database URL database does not match production")
    user = unquote(parsed.username or "")
    password = unquote(parsed.password or "")
    if user != PRODUCTION_USER:
        raise BackupRefused("runtime database URL user does not match production")
    if not password:
        raise BackupRefused("runtime database URL password is missing")
    return BackupTarget(user=user, password=password, database=PRODUCTION_DATABASE)


def command_environment(base: Mapping[str, str], target: BackupTarget,
                        runtime_url_env: str) -> dict[str, str]:
    """Prepare libpq settings without passing credentials through argv."""
    env = dict(base)
    env.pop(runtime_url_env, None)
    env.update({
        "PGHOST": target.host,
        "PGPORT": str(target.port),
        "PGDATABASE": target.database,
        "PGUSER": target.user,
        "PGPASSWORD": target.password,
    })
    return env


def redact_diagnostic(value: object, target: BackupTarget | None = None) -> str:
    """Remove credentials before an operator-visible diagnostic is emitted."""
    text = str(value or "")
    if target and target.password:
        text = text.replace(target.password, "<redacted>")
    return text


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _cleanup_partial(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        raise BackupRefused("incomplete backup could not be removed") from exc


def _toc_count(stdout: str) -> int:
    # pg_restore --list has one header line plus one line per TOC item.  The
    # complete output count is stable enough for a fresh-backup proof and must
    # be positive even for a minimal valid custom-format dump.
    return len([line for line in str(stdout or "").splitlines() if line.strip()])


def create_verified_backup(*, runtime_database_url: str, output: Path,
                           runtime_url_env: str = "JOBRADAR_RUNTIME_DATABASE_URL",
                           environ: Mapping[str, str] | None = None,
                           pg_dump: str = "pg_dump",
                           pg_restore: str = "pg_restore") -> dict[str, object]:
    """Create a custom dump, validate its TOC, then atomically publish it."""
    target = host_backup_target(runtime_database_url)
    output = output.resolve()
    if output.exists():
        raise BackupRefused("backup output already exists")
    output.parent.mkdir(parents=True, exist_ok=True)
    if not output.parent.is_dir():
        raise BackupRefused("backup output directory is unavailable")
    partial_fd, partial_path = tempfile.mkstemp(
        prefix=f".{output.name}.", suffix=".partial", dir=output.parent)
    os.close(partial_fd)
    partial = Path(partial_path)
    _cleanup_partial(partial)
    child_env = command_environment(environ or os.environ, target, runtime_url_env)
    try:
        dump = subprocess.run(
            [pg_dump, "--format=custom", "--file", str(partial)],
            env=child_env, capture_output=True, text=True, check=False,
        )
        if dump.returncode != 0:
            raise BackupRefused(f"pg_dump failed with exit code {dump.returncode}")
        if not partial.is_file() or partial.stat().st_size <= 0:
            raise BackupRefused("pg_dump completed without a non-empty dump")
        restore = subprocess.run(
            [pg_restore, "--list", str(partial)],
            env=child_env, capture_output=True, text=True, check=False,
        )
        toc_count = _toc_count(restore.stdout)
        if restore.returncode != 0 or toc_count <= 0:
            raise BackupRefused("pg_restore TOC validation failed")
        partial.chmod(0o600)
        os.replace(partial, output)
    except (OSError, subprocess.SubprocessError) as exc:
        _cleanup_partial(partial)
        raise BackupRefused("PostgreSQL backup command could not be completed") from exc
    except Exception:
        _cleanup_partial(partial)
        raise
    return {
        "backup": str(output),
        "bytes": output.stat().st_size,
        "sha256": _sha256(output),
        "toc_count": toc_count,
        "target": target.public_metadata(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--runtime-url-env", default="JOBRADAR_RUNTIME_DATABASE_URL",
        help="environment variable holding the container DATABASE_URL",
    )
    args = parser.parse_args(argv)
    runtime_url = os.environ.get(args.runtime_url_env, "")
    try:
        result = create_verified_backup(
            runtime_database_url=runtime_url,
            output=args.output,
            runtime_url_env=args.runtime_url_env,
        )
    except BackupRefused as exc:
        print(redact_diagnostic(exc), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
