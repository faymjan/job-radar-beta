#!/usr/bin/env python3
"""Guarded, bundle-only catalog upgrade executor for production.

The production entry point is intentionally separate from the rehearsal CLI.
It never accepts a live source URL and requires a fresh preflight authorization
artifact before every plan, apply, audit, or NO_OP verification stage.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
import platform
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import audit_pg16_catalog_rehearsal as catalog_audit
import catalog_offline_bundle as offline
import catalog_pg_rebuild as rebuild
import catalog_pg_sync as sync
import release_tree_digest
import rebuild_rehearsal_user_matches as user_matches


PRODUCTION_TARGET = ("127.0.0.1", 15432, "jobradar")
SELF_TEST_TARGET = (
    "127.0.0.1", 55442,
    "jobradar_rehearsal_production_upgrade_20260808",
)
TARGETS = {"production": PRODUCTION_TARGET, "self-test": SELF_TEST_TARGET}
AUTHORIZATION_VERSION = 3
ENVIRONMENT_CONTRACT = sync.ROOT / "deploy" / "production-environment-contract-v1.json"
DEFAULT_AUTHORIZATION_TTL_MINUTES = 90
DEFAULT_BACKUP_MAX_AGE_MINUTES = 120
AUTHORIZATION_KEYS = {
    "authorization_version", "authorization_sha256", "backup", "bundle",
    "compose", "expires_at", "generated_at", "health", "maintenance_window",
    "manifest", "mode", "pre_write_preserve_hashes", "registration_mode",
    "release", "schema", "target", "environment",
}


def _canonical_json(value) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")


def _sha256_value(value) -> str:
    return hashlib.sha256(_canonical_json(value)).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _timestamp(value: dt.datetime) -> str:
    return value.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_timestamp(value: str) -> dt.datetime:
    try:
        return dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise sync.CatalogSyncRefused("authorization timestamp is invalid") from exc


def _guard_artifact_path(path: Path) -> Path:
    resolved = path.resolve()
    allowed_roots = {
        (sync.ROOT / ".runtime").resolve(),
        Path("/tmp").resolve(),
        Path(tempfile.gettempdir()).resolve(),
    }
    for allowed in allowed_roots:
        try:
            resolved.relative_to(allowed)
            return resolved
        except ValueError:
            continue
    raise sync.CatalogSyncRefused(
        "authorization and executor outputs must stay under .runtime or /tmp"
    )


def guard_execution_target(mode: str, target_url: str) -> tuple[str, int, str]:
    if mode not in TARGETS:
        raise sync.CatalogSyncRefused("mode must be production or self-test")
    actual = sync._database_target(target_url)
    if actual[1] == 5432:
        raise sync.CatalogSyncRefused("port 5432 is forbidden")
    expected = TARGETS[mode]
    if actual != expected:
        raise sync.CatalogSyncRefused(
            f"{mode} target must be {expected[0]}:{expected[1]}/{expected[2]}"
        )
    return actual


def _require_release_identity(mode: str, root: Path = sync.ROOT) -> dict:
    commit = os.environ.get("JOBRADAR_RELEASE_COMMIT", "").strip().lower()
    tree = os.environ.get("JOBRADAR_RELEASE_TREE_SHA256", "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise sync.CatalogSyncRefused("JOBRADAR_RELEASE_COMMIT must be a 40-hex commit")
    if not re.fullmatch(r"[0-9a-f]{64}", tree):
        raise sync.CatalogSyncRefused(
            "JOBRADAR_RELEASE_TREE_SHA256 must be a 64-hex release tree digest")
    try:
        digest = release_tree_digest.calculate_release_tree_digest(root)
    except release_tree_digest.ReleaseTreeDigestError as exc:
        raise sync.CatalogSyncRefused(
            "canonical release tree digest could not be computed") from exc
    if tree != digest.release_tree_sha256:
        raise sync.CatalogSyncRefused(
            "JOBRADAR_RELEASE_TREE_SHA256 does not match the current release tree")
    return {
        "commit": commit,
        "tree_sha256": digest.release_tree_sha256,
        "included_file_count": digest.included_file_count,
        "canonical_manifest_sha256": digest.canonical_manifest_sha256,
        "canonical_manifest_format": digest.canonical_manifest_format,
        "mode": mode,
    }


def _require_operational_environment() -> tuple[str, str]:
    registration = os.environ.get("REGISTRATION_MODE", "").strip().lower()
    if registration != "invite":
        raise sync.CatalogSyncRefused("effective REGISTRATION_MODE must be invite")
    maintenance = os.environ.get(
        "JOBRADAR_MAINTENANCE_WINDOW_CONFIRMED", "").strip()
    if maintenance != "1":
        raise sync.CatalogSyncRefused("maintenance window confirmation is required")
    if os.environ.get("SOURCE_AUTH_ENABLED", "").strip() != "0":
        raise sync.CatalogSyncRefused("effective SOURCE_AUTH_ENABLED must be 0")
    return registration, maintenance


def _load_environment_contract(path: Path = ENVIRONMENT_CONTRACT) -> dict:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise sync.CatalogSyncRefused("production environment contract is unreadable") from exc
    if payload.get("contract_version") != 1 or set(payload) != {
            "contract_version", "application", "python", "postgresql"}:
        raise sync.CatalogSyncRefused("production environment contract is invalid")
    return payload


def _environment_contract_proof(connection, health_url: str) -> dict:
    """Verify the executor runtime and PostgreSQL session before authorization."""
    contract = _load_environment_contract()
    try:
        import psycopg
        import psycopg_pool
    except ImportError as exc:
        raise sync.CatalogSyncRefused("production psycopg runtime is incomplete") from exc
    python_actual = {
        "major_minor": f"{sys.version_info.major}.{sys.version_info.minor}",
        "platform": platform.system().lower(),
        "psycopg": psycopg.__version__,
        "psycopg_pool": psycopg_pool.__version__,
    }
    if python_actual != contract["python"]:
        raise sync.CatalogSyncRefused("Python/psycopg environment contract mismatch")
    parsed = urllib.parse.urlsplit(health_url)
    application_actual = {
        "health_host": parsed.hostname,
        "health_port": parsed.port,
        "registration_mode": os.environ.get("REGISTRATION_MODE", "").strip().lower(),
        "source_auth_enabled": os.environ.get("SOURCE_AUTH_ENABLED", "").strip(),
    }
    if application_actual != contract["application"]:
        raise sync.CatalogSyncRefused("application environment contract mismatch")
    row = connection.execute("""
        SELECT current_setting('server_version_num')::integer,
               d.datcollate,d.datctype,d.datlocprovider,
               current_setting('server_encoding'),
               current_setting('client_encoding'),
               current_setting('TimeZone'),current_setting('DateStyle'),
               current_setting('IntervalStyle'),
               current_setting('extra_float_digits'),
               current_setting('lc_numeric'),
               current_setting('standard_conforming_strings'),
               current_setting('bytea_output'),
               current_setting('transaction_read_only')
          FROM pg_database d WHERE d.datname=current_database()
    """).fetchone()
    keys = (
        "server_version_num", "datcollate", "datctype", "datlocprovider",
        "server_encoding", "client_encoding", "TimeZone", "DateStyle",
        "IntervalStyle", "extra_float_digits", "lc_numeric",
        "standard_conforming_strings", "bytea_output", "transaction_read_only",
    )
    postgres_actual = dict(zip(keys, row))
    role_row = connection.execute("""
        SELECT rolbypassrls,rolcanlogin,rolcreatedb,rolcreaterole,
               rolreplication,rolsuper FROM pg_roles WHERE rolname=current_user
    """).fetchone()
    postgres_actual["role"] = dict(zip(
        ("rolbypassrls", "rolcanlogin", "rolcreatedb", "rolcreaterole",
         "rolreplication", "rolsuper"), role_row))
    extensions = sorted(row[0] for row in connection.execute(
        "SELECT extname FROM pg_extension WHERE extname<>'plpgsql'"))
    required = contract["postgresql"]["required_extensions"]
    postgres_actual["required_extensions"] = required
    if not set(required).issubset(extensions):
        raise sync.CatalogSyncRefused("required PostgreSQL extension is missing")
    manifest = sync.load_manifest(sync.DEFAULT_MANIFEST)
    all_tables = sorted(
        table for tables in manifest["categories"].values() for table in tables)
    write_tables = sorted(set(
        manifest["categories"]["LOCAL_CATALOG_SYNC"]
        + manifest["categories"]["MERGE_REQUIRED"]
        + manifest["categories"]["REBUILD_AFTER_IMPORT"]))
    db_permissions = connection.execute("""
        SELECT has_database_privilege(current_user,current_database(),'CONNECT'),
               has_database_privilege(current_user,current_database(),'TEMPORARY')
    """).fetchone()
    read_missing = int(connection.execute("""
        SELECT COUNT(*) FROM unnest(%s::text[]) AS requested(table_name)
         WHERE NOT has_table_privilege(
           current_user,format('public.%%I',requested.table_name),'SELECT')
    """, (all_tables,)).fetchone()[0])
    write_missing = int(connection.execute("""
        SELECT COUNT(*) FROM unnest(%s::text[]) AS requested(table_name)
         WHERE NOT has_table_privilege(
           current_user,format('public.%%I',requested.table_name),
           'INSERT,UPDATE,DELETE')
    """, (write_tables,)).fetchone()[0])
    postgres_actual["permissions"] = {
        "database_connect_temporary": all(bool(value) for value in db_permissions),
        "manifest_tables_read": read_missing == 0,
        "catalog_targets_write": write_missing == 0,
    }
    if postgres_actual != contract["postgresql"]:
        raise sync.CatalogSyncRefused("PostgreSQL environment contract mismatch")
    return {
        "contract_version": contract["contract_version"],
        "contract_sha256": _file_sha256(ENVIRONMENT_CONTRACT),
        "python": python_actual,
        "postgresql": postgres_actual,
        "application": application_actual,
        "extension_inventory": extensions,
    }


def _health_check(url: str) -> dict:
    from urllib.parse import urlsplit

    parsed = urlsplit(url)
    if (parsed.scheme not in {"http", "https"}
            or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
            or parsed.path != "/api/health"):
        raise sync.CatalogSyncRefused(
            "health URL must be the loopback /api/health endpoint")
    try:
        request = urllib.request.Request(
            url, headers={"User-Agent": "JobRadar-production-preflight/1"})
        with urllib.request.urlopen(request, timeout=10) as response:
            body = response.read(1024 * 1024)
            status = int(response.status)
    except Exception as exc:
        raise sync.CatalogSyncRefused("production health check failed") from exc
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise sync.CatalogSyncRefused("health response is not valid JSON") from exc
    if status != 200 or payload.get("ok") is not True:
        raise sync.CatalogSyncRefused("health response is not successful")
    return {
        "url": url,
        "status": status,
        "ok": True,
        "response_sha256": hashlib.sha256(body).hexdigest(),
        "checked_at": _timestamp(_utc_now()),
    }


def _compose_proof(path: Path) -> dict:
    resolved = path.resolve()
    if not resolved.is_file():
        raise sync.CatalogSyncRefused("rendered production compose config is missing")
    text = resolved.read_text(encoding="utf-8")
    tokens = (
        "host.docker.internal:host-gateway",
        "host.docker.internal=host-gateway",
    )
    if "extra_hosts" not in text or not any(token in text for token in tokens):
        raise sync.CatalogSyncRefused(
            "rendered compose config is missing host.docker.internal:host-gateway")
    return {
        "path": str(resolved),
        "sha256": _file_sha256(resolved),
        "required_extra_host": "host.docker.internal:host-gateway",
    }


def _backup_toc_count(path: Path) -> int:
    try:
        result = subprocess.run(
            ["pg_restore", "--list", str(path)],
            check=True, capture_output=True, text=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise sync.CatalogSyncRefused("backup pg_restore TOC validation failed") from exc
    return len(result.stdout.splitlines())


def _backup_proof(path: Path, expected_sha256: str, expected_toc_count: int,
                  max_age_minutes: int) -> dict:
    resolved = path.resolve()
    if not resolved.is_file():
        raise sync.CatalogSyncRefused("fresh production backup proof is missing")
    if not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
        raise sync.CatalogSyncRefused("backup SHA-256 is invalid")
    actual_sha = _file_sha256(resolved)
    if actual_sha != expected_sha256:
        raise sync.CatalogSyncRefused("backup SHA-256 mismatch")
    toc_count = _backup_toc_count(resolved)
    if toc_count != expected_toc_count or toc_count <= 0:
        raise sync.CatalogSyncRefused("backup TOC count mismatch")
    age_seconds = max(_utc_now().timestamp() - resolved.stat().st_mtime, 0)
    if age_seconds > max_age_minutes * 60:
        raise sync.CatalogSyncRefused("production backup proof is stale")
    return {
        "path": str(resolved),
        "sha256": actual_sha,
        "toc_count": toc_count,
        "size": resolved.stat().st_size,
        "mtime": _timestamp(dt.datetime.fromtimestamp(
            resolved.stat().st_mtime, tz=dt.timezone.utc)),
        "max_age_minutes": max_age_minutes,
    }


def _bundle_proof(bundle_dir: Path, archive: Path, manifest: dict,
                  expected_archive_sha256: str,
                  expected_semantic_sha256: str) -> tuple[dict, dict]:
    root = bundle_dir.resolve()
    archive = archive.resolve()
    if not archive.is_file():
        raise sync.CatalogSyncRefused("offline bundle archive is missing")
    if not re.fullmatch(r"[0-9a-f]{64}", expected_archive_sha256):
        raise sync.CatalogSyncRefused("bundle archive SHA-256 is invalid")
    if not re.fullmatch(r"[0-9a-f]{64}", expected_semantic_sha256):
        raise sync.CatalogSyncRefused("bundle semantic SHA-256 is invalid")
    archive_sha = _file_sha256(archive)
    if archive_sha != expected_archive_sha256:
        raise sync.CatalogSyncRefused("bundle archive SHA-256 mismatch")
    validated = offline.validate_bundle(root, manifest)
    if validated["bundle_semantic_sha256"] != expected_semantic_sha256:
        raise sync.CatalogSyncRefused("bundle semantic SHA-256 mismatch")
    proof = {
        "directory": str(root),
        "archive": str(archive),
        "archive_sha256": archive_sha,
        "archive_size": archive.stat().st_size,
        "bundle_semantic_sha256": validated["bundle_semantic_sha256"],
        "catalog_semantic_sha256": validated["catalog_semantic_sha256"],
        "table_count": validated["table_count"],
        "total_rows": validated["total_rows"],
    }
    return proof, validated["bundle"]


def _schema_proof(connection, expected_target: tuple[str, int, str]) -> dict:
    identity = sync.database_identity(connection)
    recovery = bool(connection.execute("SELECT pg_is_in_recovery()").fetchone()[0])
    migration = connection.execute(
        "SELECT MAX(version),COUNT(*) FROM schema_migrations").fetchone()
    if (identity["port"] != expected_target[1]
            or identity["database"] != expected_target[2]):
        raise sync.CatalogSyncRefused("connected target identity does not match mode")
    if not 160000 <= identity["server_version_num"] < 170000:
        raise sync.CatalogSyncRefused("production catalog target must run PostgreSQL 16")
    if recovery:
        raise sync.CatalogSyncRefused("production catalog target cannot be in recovery")
    if migration[0] != "0026":
        raise sync.CatalogSyncRefused(
            "schema_migrations max must be 0026 before catalog execution")
    return {
        "migration_max": str(migration[0]),
        "migration_rows": int(migration[1]),
        "pg_is_in_recovery": recovery,
        "server_version_num": identity["server_version_num"],
    }


def _target_identity(expected: tuple[str, int, str], schema: dict) -> dict:
    return {
        "host": expected[0], "port": expected[1], "database": expected[2],
        "server_version_num": schema["server_version_num"],
        "pg_is_in_recovery": schema["pg_is_in_recovery"],
    }


def _authorization_hash(payload: dict) -> str:
    value = dict(payload)
    value.pop("authorization_sha256", None)
    return _sha256_value(value)


def build_authorization(args, manifest: dict) -> dict:
    expected = guard_execution_target(args.mode, args.target_url)
    registration, _ = _require_operational_environment()
    release = _require_release_identity(args.mode)
    bundle_proof, _ = _bundle_proof(
        args.bundle_dir, args.bundle_archive, manifest,
        args.expected_archive_sha256, args.expected_bundle_semantic_sha256)
    backup = _backup_proof(
        args.backup_path, args.backup_sha256, args.backup_toc_count,
        args.backup_max_age_minutes)
    compose = _compose_proof(args.compose_config)
    import psycopg
    with psycopg.connect(sync.read_only_url(args.target_url)) as target:
        target.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        environment = _environment_contract_proof(target, args.health_url)
        schema = _schema_proof(target, expected)
        preserve = sync.category_snapshot(
            target, manifest["categories"]["PRODUCTION_PRESERVE"])
    # The health endpoint updates the preserved system_meta.health_ping key.
    # Keep that single volatile write behind every database read-only proof so
    # an environment, schema, or Preserve mismatch remains write-free.
    health = _health_check(args.health_url)
    generated = _utc_now()
    expires = generated + dt.timedelta(minutes=args.authorization_ttl_minutes)
    payload = {
        "authorization_version": AUTHORIZATION_VERSION,
        "mode": args.mode,
        "target": _target_identity(expected, schema),
        "manifest": {
            "id": manifest["manifest_id"],
            "sha256": sync.manifest_sha256(manifest),
        },
        "bundle": bundle_proof,
        "backup": backup,
        "release": release,
        "compose": compose,
        "health": health,
        "registration_mode": registration,
        "maintenance_window": {
            "confirmed": True, "id": args.maintenance_window_id,
        },
        "schema": schema,
        "environment": environment,
        "pre_write_preserve_hashes": preserve,
        "generated_at": _timestamp(generated),
        "expires_at": _timestamp(expires),
    }
    payload["authorization_sha256"] = _authorization_hash(payload)
    return payload


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _load_authorization(path: Path, mode: str,
                        expected_target: tuple[str, int, str]) -> dict:
    resolved = _guard_artifact_path(path)
    if not resolved.is_file():
        raise sync.CatalogSyncRefused("authorization artifact is missing")
    try:
        payload = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise sync.CatalogSyncRefused("authorization artifact is unreadable") from exc
    if set(payload) != AUTHORIZATION_KEYS:
        raise sync.CatalogSyncRefused("authorization artifact fields are not exact")
    if payload["authorization_version"] != AUTHORIZATION_VERSION:
        raise sync.CatalogSyncRefused("authorization artifact version is invalid")
    if payload["authorization_sha256"] != _authorization_hash(payload):
        raise sync.CatalogSyncRefused("authorization artifact hash mismatch")
    if payload["mode"] != mode:
        raise sync.CatalogSyncRefused("authorization mode mismatch")
    target = payload["target"]
    if (target.get("host"), target.get("port"), target.get("database")) != expected_target:
        raise sync.CatalogSyncRefused("authorization target mismatch")
    if _utc_now() >= _parse_timestamp(payload["expires_at"]):
        raise sync.CatalogSyncRefused("authorization artifact is expired or stale")
    return payload


def _validate_preserve_snapshot(current: dict, expected: dict) -> None:
    if current != expected:
        raise sync.CatalogSyncRefused("pre-write Preserve hash drift")


def _validate_authorized_context(args, manifest: dict) -> tuple[dict, dict]:
    expected = guard_execution_target(args.mode, args.target_url)
    authorization = _load_authorization(args.authorization, args.mode, expected)
    if args.bundle_dir.resolve() != Path(
            authorization["bundle"]["directory"]).resolve():
        raise sync.CatalogSyncRefused("bundle directory path drift after preflight")
    if args.bundle_archive.resolve() != Path(
            authorization["bundle"]["archive"]).resolve():
        raise sync.CatalogSyncRefused("bundle archive path drift after preflight")
    registration, _ = _require_operational_environment()
    if registration != authorization["registration_mode"]:
        raise sync.CatalogSyncRefused("registration mode drift after preflight")
    if _require_release_identity(args.mode) != authorization["release"]:
        raise sync.CatalogSyncRefused("release identity drift after preflight")
    if sync.manifest_sha256(manifest) != authorization["manifest"]["sha256"]:
        raise sync.CatalogSyncRefused("catalog manifest drift after preflight")
    proof, bundle_payload = _bundle_proof(
        Path(authorization["bundle"]["directory"]),
        Path(authorization["bundle"]["archive"]), manifest,
        authorization["bundle"]["archive_sha256"],
        authorization["bundle"]["bundle_semantic_sha256"])
    if proof != authorization["bundle"]:
        raise sync.CatalogSyncRefused("bundle proof drift after preflight")
    backup = _backup_proof(
        Path(authorization["backup"]["path"]),
        authorization["backup"]["sha256"],
        authorization["backup"]["toc_count"],
        authorization["backup"]["max_age_minutes"])
    if backup != authorization["backup"]:
        raise sync.CatalogSyncRefused("backup proof drift after preflight")
    if _compose_proof(Path(authorization["compose"]["path"])) != authorization["compose"]:
        raise sync.CatalogSyncRefused("compose config drift after preflight")
    # The application health endpoint is a read/write probe that updates the
    # production-preserved ``system_meta.health_ping`` key. Run it exactly once
    # during preflight; probing again here would make a reviewed Merge plan
    # drift before its apply stage. Artifact freshness and the signed health
    # proof bind that successful check to every subsequent stage.
    if (authorization["health"].get("status") != 200
            or authorization["health"].get("ok") is not True):
        raise sync.CatalogSyncRefused("authorized health proof is invalid")
    import psycopg
    with psycopg.connect(sync.read_only_url(args.target_url)) as target:
        environment = _environment_contract_proof(
            target, authorization["health"]["url"])
        if environment != authorization.get("environment"):
            raise sync.CatalogSyncRefused("production environment contract drift")
        schema = _schema_proof(target, expected)
        if schema != authorization["schema"]:
            raise sync.CatalogSyncRefused("schema identity drift after preflight")
        preserve = sync.category_snapshot(
            target, manifest["categories"]["PRODUCTION_PRESERVE"])
    _validate_preserve_snapshot(
        preserve, authorization["pre_write_preserve_hashes"])
    return authorization, bundle_payload


def _require_plan_sha(plan: dict, expected: Optional[str]) -> None:
    if not expected or plan.get("plan_sha256") != expected:
        raise sync.CatalogSyncRefused("exact expected plan SHA is required")


def _validate_merge_plan(plan: dict) -> None:
    if plan.get("blockers"):
        raise sync.CatalogSyncRefused("merge plan is blocked, including unknown meta keys")


def _load_scoring(target_url: str, mode: str):
    os.environ.update({
        "DATABASE_BACKEND": "postgresql",
        "DATABASE_URL": target_url,
        "ENABLE_HYBRID_JOB_READ": "1",
        "DEEPSEEK_API_KEY": "",
    })
    if mode == "self-test":
        os.environ.setdefault("SESSION_SECRET", "production-executor-selftest-session")
        os.environ.setdefault("SIGN_SECRET", "production-executor-selftest-sign")
        os.environ.setdefault("CSRF_SECRET", "production-executor-selftest-csrf")
        os.environ.setdefault("SYNC_SECRET", "production-executor-selftest-sync")
    app_dir = str(sync.ROOT / "app")
    if app_dir not in sys.path:
        sys.path.insert(0, app_dir)
    import config
    import db
    import scoring
    return config, db, scoring


def _user_match_plan(target_url: str, mode: str, expected_target) -> tuple[dict, dict]:
    config, db, _ = _load_scoring(target_url, mode)
    import psycopg
    manifest = sync.load_manifest(sync.DEFAULT_MANIFEST)
    with psycopg.connect(sync.read_only_url(target_url)) as target:
        identity = sync.database_identity(target)
        if (identity["port"] != expected_target[1]
                or identity["database"] != expected_target[2]):
            raise sync.CatalogSyncRefused("user-match plan target identity mismatch")
        users = user_matches._production_users(target)
        unknown = user_matches._unknown_user_count(target)
        missing_jobs = user_matches._missing_job_count(target)
        if unknown or missing_jobs:
            raise sync.CatalogSyncRefused(
                "pre-existing match rows have unknown users or jobs")
        pending = {
            user["user_id"]: user_matches._pending_match_count(
                target, user, config.MODEL_VERSION)
            for user in users
        }
        snapshots = {
            "preserve": sync.category_snapshot(
                target, manifest["categories"]["PRODUCTION_PRESERVE"]),
            "catalog": sync.category_snapshot(
                target, manifest["categories"]["LOCAL_CATALOG_SYNC"]),
            "merge": sync.category_snapshot(
                target, manifest["categories"]["MERGE_REQUIRED"]),
            "user_job_matches": sync.table_snapshot(target, "user_job_matches"),
        }
    db.close_pool()
    rows = [{
        "user_id_sha256": user_matches._hash(user["user_id"]),
        "email_sha256": user_matches._hash(str(user["email"]).strip().casefold()),
        "profile_version": user["profile_version"],
        "preference_version": user["preference_version"],
        "planned_writes": pending[user["user_id"]],
    } for user in users]
    plan = {
        "mode": "PRODUCTION_USER_MATCH_DRY_RUN",
        "target": identity,
        "model_version": config.MODEL_VERSION,
        "eligible_production_users": len(users),
        "local_match_rows_copied": 0,
        "unknown_user_ids": unknown,
        "missing_job_ids": missing_jobs,
        "users": rows,
        "snapshots": snapshots,
        "planned_writes": sum(pending.values()),
        "database_write_count": 0,
    }
    plan["status"] = "NO_OP" if not plan["planned_writes"] else "READY"
    plan["plan_sha256"] = offline._plan_sha(plan)
    return plan, {"users": users, "pending": pending, "manifest": manifest}


def _apply_user_match_plan(target_url: str, mode: str, expected_target,
                           plan: dict, state: dict, expected_plan_sha256: str) -> dict:
    _require_plan_sha(plan, expected_plan_sha256)
    if not plan["planned_writes"]:
        return {
            "mode": "PRODUCTION_USER_MATCH_APPLY", "status": "NO_OP",
            "planned_writes": 0, "actual_writes": 0,
            "database_write_count": 0, "plan_sha256": plan["plan_sha256"],
            "local_match_rows_copied": 0,
        }
    config, db, scoring = _load_scoring(target_url, mode)
    manifest = state["manifest"]
    import psycopg
    with psycopg.connect(sync.read_only_url(target_url)) as target:
        current = {
            "preserve": sync.category_snapshot(
                target, manifest["categories"]["PRODUCTION_PRESERVE"]),
            "catalog": sync.category_snapshot(
                target, manifest["categories"]["LOCAL_CATALOG_SYNC"]),
            "merge": sync.category_snapshot(
                target, manifest["categories"]["MERGE_REQUIRED"]),
            "user_job_matches": sync.table_snapshot(target, "user_job_matches"),
        }
    if current != plan["snapshots"]:
        raise sync.CatalogSyncRefused("user-match plan snapshot drift")
    results = []
    try:
        for user in state["users"]:
            scored, hits, score_mode = scoring.rescore_user(user["user_id"])
            results.append({
                "user_id_sha256": user_matches._hash(user["user_id"]),
                "email_sha256": user_matches._hash(
                    str(user["email"]).strip().casefold()),
                "planned_writes": state["pending"][user["user_id"]],
                "scored": int(scored), "cache_hits": int(hits),
                "mode": score_mode,
            })
    finally:
        db.close_pool()
    with psycopg.connect(sync.read_only_url(target_url)) as target:
        identity = sync.database_identity(target)
        if (identity["port"] != expected_target[1]
                or identity["database"] != expected_target[2]):
            raise sync.CatalogSyncRefused("user-match apply target identity mismatch")
        after = {
            "preserve": sync.category_snapshot(
                target, manifest["categories"]["PRODUCTION_PRESERVE"]),
            "catalog": sync.category_snapshot(
                target, manifest["categories"]["LOCAL_CATALOG_SYNC"]),
            "merge": sync.category_snapshot(
                target, manifest["categories"]["MERGE_REQUIRED"]),
        }
        unknown = user_matches._unknown_user_count(target)
        missing_jobs = user_matches._missing_job_count(target)
    if after["preserve"] != plan["snapshots"]["preserve"]:
        raise sync.CatalogSyncRefused("production user domain changed during match rebuild")
    if (after["catalog"] != plan["snapshots"]["catalog"]
            or after["merge"] != plan["snapshots"]["merge"]):
        raise sync.CatalogSyncRefused("user-match rebuild changed catalog or merge domain")
    if unknown or missing_jobs:
        raise sync.CatalogSyncRefused("rebuilt matches contain unknown users or jobs")
    actual = sum(row["scored"] for row in results)
    if actual != plan["planned_writes"]:
        raise sync.CatalogSyncRefused("user-match write count drift")
    return {
        "mode": "PRODUCTION_USER_MATCH_APPLY", "status": "APPLIED",
        "planned_writes": plan["planned_writes"], "actual_writes": actual,
        "database_write_count": actual, "plan_sha256": plan["plan_sha256"],
        "eligible_production_users": len(results),
        "local_match_rows_copied": 0, "unknown_user_ids_after": unknown,
        "missing_job_ids_after": missing_jobs,
        "production_preserve_unchanged": True,
        "catalog_unchanged": True, "merge_unchanged": True,
        "users": results,
    }


def _catalog_gate_audit(target_url: str, mode: str, expected_target) -> dict:
    os.environ.update({
        "DATABASE_BACKEND": "postgresql",
        "DATABASE_URL": sync.read_only_url(target_url),
        "ENABLE_HYBRID_JOB_READ": "1",
    })
    if mode == "self-test":
        os.environ.setdefault("SESSION_SECRET", "production-executor-selftest-session")
        os.environ.setdefault("SIGN_SECRET", "production-executor-selftest-sign")
        os.environ.setdefault("CSRF_SECRET", "production-executor-selftest-csrf")
        os.environ.setdefault("SYNC_SECRET", "production-executor-selftest-sync")
    app_dir = str(sync.ROOT / "app")
    if app_dir not in sys.path:
        sys.path.insert(0, app_dir)
    import db
    import public_references
    import store
    import psycopg
    with psycopg.connect(sync.read_only_url(target_url)) as audit_target:
        identity = sync.database_identity(audit_target)
        users = sync.table_snapshot(audit_target, "users")
    connection = store.conn()
    try:
        migration = connection.execute(
            "SELECT MAX(version),COUNT(*) FROM schema_migrations").fetchone()
        employers = catalog_audit._scalar(
            connection, "SELECT COUNT(*) FROM employer_entities")
        pending = {row[0]: int(row[1]) for row in connection.execute("""
            SELECT enterprise_nature_status,COUNT(*) FROM employer_entities
             WHERE enterprise_nature IS NULL AND enterprise_nature_status IN
                   ('PENDING_REVIEW','INVALID_SOURCE_ONLY','BLOCKED_CONFLICT')
             GROUP BY enterprise_nature_status""").fetchall()}
        public_jobs = catalog_audit._scalar(
            connection, store._opportunity_cte(hybrid=True) + """
            SELECT COUNT(*) FROM opportunities
             WHERE opening_quality<>'unpublished'
               AND TRIM(COALESCE(position,''))<>''""")
        company_where = " AND ".join(
            store._public_company_predicates("e", jobs_alias="jobs"))
        company_cte = store._employer_catalog_cte(hybrid=True)
        public_companies = catalog_audit._scalar(connection, company_cte + """
            SELECT COUNT(*) FROM employer_entities e
            LEFT JOIN company_job_aggregates jobs ON jobs.employer_id=e.employer_id
            WHERE """ + company_where)
        company_counts = {}
        for label, (employer_id, expected) in catalog_audit.COMPANY_GATES.items():
            actual = catalog_audit._scalar(connection, company_cte + """
                SELECT COALESCE(jobs.public_job_count,0) FROM employer_entities e
                LEFT JOIN company_job_aggregates jobs ON jobs.employer_id=e.employer_id
                WHERE e.employer_id=?""", (employer_id,))
            company_counts[label] = {"actual": actual, "expected": expected}
        mismatch = catalog_audit._scalar(connection, company_cte + """
            SELECT COUNT(*) FROM (
              SELECT e.employer_id,COALESCE(jobs.public_job_count,0) stored_count,
                     COUNT(DISTINCT company_jobs.job_id) recomputed_count
                FROM employer_entities e
                LEFT JOIN company_job_aggregates jobs ON jobs.employer_id=e.employer_id
                LEFT JOIN company_jobs ON company_jobs.employer_id=e.employer_id
               WHERE """ + company_where + """
               GROUP BY e.employer_id,jobs.public_job_count
            ) compared WHERE stored_count<>recomputed_count""")
        possible = catalog_audit._possible_match_group_count(connection, store)
        invalid_fk = catalog_audit._scalar(
            connection,
            "SELECT COUNT(*) FROM pg_constraint WHERE contype='f' AND NOT convalidated")
        orphans = {
            "parent_employer_id": catalog_audit._scalar(connection, """
                SELECT COUNT(*) FROM employer_entities e LEFT JOIN employer_entities p
                  ON p.employer_id=e.parent_employer_id
                 WHERE e.parent_employer_id IS NOT NULL AND p.employer_id IS NULL"""),
            "enterprise_nature_evidence_id": catalog_audit._scalar(connection, """
                SELECT COUNT(*) FROM employer_entities e LEFT JOIN company_field_evidence f
                  ON f.evidence_id=e.enterprise_nature_evidence_id
                 WHERE e.enterprise_nature_evidence_id IS NOT NULL AND f.evidence_id IS NULL"""),
            "enterprise_nature_review_batch_id": catalog_audit._scalar(connection, """
                SELECT COUNT(*) FROM employer_entities e
                LEFT JOIN company_organization_review_batches b
                  ON b.review_batch_id=e.enterprise_nature_review_batch_id
                 WHERE e.enterprise_nature_review_batch_id IS NOT NULL
                   AND b.review_batch_id IS NULL"""),
        }
        invalid_unique = catalog_audit._scalar(
            connection, "SELECT COUNT(*) FROM pg_index WHERE indisunique AND NOT indisvalid")
        unknown_users = user_matches._unknown_user_count(connection)
        china_mobile = store.get_company_catalog(
            "production-executor-audit", catalog_audit.CHINA_MOBILE_EMPLOYER_ID,
            page=1, page_size=20, hybrid=True)
        expected_references = {
            public_references.public_reference("organization", organization_id)
            for organization_id in catalog_audit.CHINA_MOBILE_PENDING_ORGANIZATIONS
        }
        organizations = {
            row["recruiting_organization_id"]: row
            for row in (china_mobile or {}).get("recruitingOrganizations", [])
            if row["recruiting_organization_id"] in expected_references
        }
    finally:
        connection.close()
        db.close_pool()
    china_mobile_ok = set(organizations) == expected_references and all(
        row.get("current_job_count") == 0
        and row.get("current_job_count_status") == "PENDING_SPLIT"
        and row.get("current_job_count_display") == "岗位数据整理中"
        for row in organizations.values())
    gates = {
        "target_identity": identity["port"] == expected_target[1]
        and identity["database"] == expected_target[2],
        "postgresql_16": 160000 <= identity["server_version_num"] < 170000,
        "migration_0026": migration[0] == "0026",
        "employers_29580": employers == 29580,
        "public_jobs_48447": public_jobs == 48447,
        "public_companies_29361": public_companies == 29361,
        "pending_5_26_1": pending == {
            "PENDING_REVIEW": 5, "INVALID_SOURCE_ONLY": 26,
            "BLOCKED_CONFLICT": 1},
        "company_counts": all(
            row["actual"] == row["expected"] for row in company_counts.values()),
        "china_mobile_pending_labels": china_mobile_ok,
        "possible_match_groups_12": possible == 12,
        "fk_orphans_0": invalid_fk == 0 and not any(orphans.values()),
        "unique_duplicates_0": invalid_unique == 0,
        "production_users_6": users["count"] == 6,
        "unknown_match_users_0": unknown_users == 0,
        "company_count_mismatch_0": mismatch == 0,
    }
    return {
        "status": "PASS" if all(gates.values()) else "FAIL",
        "database_write_count": 0, "identity": identity,
        "migration_max": migration[0], "employer_entities": employers,
        "public_jobs": public_jobs, "public_companies": public_companies,
        "pending": pending, "company_counts": company_counts,
        "possible_match_groups": possible, "users": users,
        "unknown_match_users": unknown_users, "deferred_orphans": orphans,
        "invalid_fk_constraints": invalid_fk,
        "invalid_unique_indexes": invalid_unique,
        "company_count_mismatches": mismatch, "gates": gates,
    }


def _public_leak_audit(target_url: str, mode: str, output_dir: Path) -> dict:
    output_dir = _guard_artifact_path(output_dir)
    env = dict(os.environ)
    env.update({
        "DATABASE_BACKEND": "postgresql",
        "DATABASE_URL": sync.read_only_url(target_url),
        "ENABLE_HYBRID_JOB_READ": "1",
    })
    if mode == "self-test":
        env.setdefault("SESSION_SECRET", "production-executor-selftest-session")
        env.setdefault("SIGN_SECRET", "production-executor-selftest-sign")
        env.setdefault("CSRF_SECRET", "production-executor-selftest-csrf")
        env.setdefault("SYNC_SECRET", "production-executor-selftest-sync")
    result = subprocess.run(
        [sys.executable, str(sync.ROOT / "scripts" /
                            "audit_global_public_subject_identifiers.py"),
         "--output-dir", str(output_dir)],
        env=env, check=False, capture_output=True, text=True,
    )
    if result.returncode != 0:
        raise sync.CatalogSyncRefused("public identifier audit failed")
    summary_path = output_dir / "serialization-exit-summary.json"
    try:
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise sync.CatalogSyncRefused("public identifier audit summary is missing") from exc
    leaks = int(summary.get("public_leaked_records", -1))
    serializer_errors = summary.get("serializer_errors")
    if leaks != 0 or serializer_errors != []:
        raise sync.CatalogSyncRefused("public identifier or serializer gate failed")
    return {
        "status": "PASS", "public_leaked_records": leaks,
        "serializer_errors": 0, "output_dir": str(output_dir),
    }


def _emit(payload: dict, output: Optional[Path]) -> None:
    rendered = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
    if output:
        _write_json(_guard_artifact_path(output), payload)
    print(rendered)


def _common_arguments(parser) -> None:
    parser.add_argument("--mode", choices=tuple(TARGETS), required=True)
    parser.add_argument("--target-url", required=True)
    parser.add_argument("--bundle-dir", type=Path, required=True)
    parser.add_argument("--bundle-archive", type=Path, required=True)
    parser.add_argument("--authorization", type=Path, required=True)
    parser.add_argument("--output", type=Path)


def _authorized_plan_context(args):
    manifest = sync.load_manifest(sync.DEFAULT_MANIFEST)
    authorization, bundle_payload = _validate_authorized_context(args, manifest)
    expected = guard_execution_target(args.mode, args.target_url)
    return manifest, authorization, bundle_payload, expected


def main() -> int:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    preflight = commands.add_parser("preflight")
    _common_arguments(preflight)
    preflight.add_argument("--expected-archive-sha256", required=True)
    preflight.add_argument("--expected-bundle-semantic-sha256", required=True)
    preflight.add_argument("--backup-path", type=Path, required=True)
    preflight.add_argument("--backup-sha256", required=True)
    preflight.add_argument("--backup-toc-count", type=int, required=True)
    preflight.add_argument(
        "--backup-max-age-minutes", type=int,
        default=DEFAULT_BACKUP_MAX_AGE_MINUTES)
    preflight.add_argument("--compose-config", type=Path, required=True)
    preflight.add_argument("--health-url", required=True)
    preflight.add_argument("--maintenance-window-id", required=True)
    preflight.add_argument(
        "--authorization-ttl-minutes", type=int,
        default=DEFAULT_AUTHORIZATION_TTL_MINUTES)

    for name in (
            "catalog-plan", "catalog-apply", "merge-plan", "merge-apply",
            "rebuild-plan", "rebuild-apply", "user-match-plan",
            "user-match-apply", "audit", "noop-verify"):
        command = commands.add_parser(name)
        _common_arguments(command)
        if name.endswith("-apply"):
            command.add_argument("--expected-plan-sha256", required=True)
        if name == "audit":
            command.add_argument("--public-audit-output-dir", type=Path, required=True)

    args = parser.parse_args()
    if args.command == "preflight":
        if args.authorization_ttl_minutes <= 0 or args.authorization_ttl_minutes > 120:
            raise sync.CatalogSyncRefused("authorization TTL must be 1-120 minutes")
        if args.backup_max_age_minutes <= 0 or args.backup_max_age_minutes > 240:
            raise sync.CatalogSyncRefused("backup max age must be 1-240 minutes")
        if not args.maintenance_window_id.strip():
            raise sync.CatalogSyncRefused("maintenance window id is required")
        manifest = sync.load_manifest(sync.DEFAULT_MANIFEST)
        payload = build_authorization(args, manifest)
        authorization_path = _guard_artifact_path(args.authorization)
        _write_json(authorization_path, payload)
        _emit({
            "mode": "PRODUCTION_PREFLIGHT", "status": "AUTHORIZED",
            "authorization": str(authorization_path),
            "authorization_sha256": payload["authorization_sha256"],
            "expires_at": payload["expires_at"], "target": payload["target"],
            "bundle": payload["bundle"], "backup": payload["backup"],
            "database_write_count": 0,
        }, args.output)
        return 0

    manifest, authorization, bundle_payload, expected = _authorized_plan_context(args)
    import psycopg
    if args.command in {"catalog-plan", "catalog-apply"}:
        with psycopg.connect(args.target_url) as target:
            target.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            plan = offline.build_bundle_plan(
                target, manifest, Path(authorization["bundle"]["directory"]),
                bundle_payload)
            target.rollback()
        if args.command == "catalog-plan":
            _emit(plan, args.output)
            return 0
        _require_plan_sha(plan, args.expected_plan_sha256)
        with psycopg.connect(args.target_url) as target:
            result = offline.apply_bundle_plan(
                target, manifest, Path(authorization["bundle"]["directory"]),
                bundle_payload, plan, args.expected_plan_sha256,
                expected_target=expected)
            target.commit()
        _emit(result, args.output)
        return 0

    if args.command in {"merge-plan", "merge-apply"}:
        with psycopg.connect(sync.read_only_url(args.target_url)) as target:
            plan = offline.build_bundle_merge_plan(target, manifest, bundle_payload)
        if args.command == "merge-plan":
            _emit(plan, args.output)
            return 0
        _validate_merge_plan(plan)
        _require_plan_sha(plan, args.expected_plan_sha256)
        with psycopg.connect(args.target_url) as target:
            result = offline.apply_bundle_merge(
                target, manifest, plan, args.expected_plan_sha256,
                expected_target=expected)
            target.commit()
        _emit(result, args.output)
        return 0

    if args.command in {"rebuild-plan", "rebuild-apply"}:
        with psycopg.connect(sync.read_only_url(args.target_url)) as target:
            plan, desired = rebuild.build_rebuild_plan(
                target, manifest, args.target_url)
        if args.command == "rebuild-plan":
            _emit(plan, args.output)
            return 0
        _require_plan_sha(plan, args.expected_plan_sha256)
        with psycopg.connect(args.target_url) as target:
            result = rebuild.apply_rebuild_plan(
                target, manifest, plan, desired, args.expected_plan_sha256,
                expected_target=expected)
            target.commit()
        _emit(result, args.output)
        return 0

    if args.command in {"user-match-plan", "user-match-apply"}:
        plan, state = _user_match_plan(args.target_url, args.mode, expected)
        if args.command == "user-match-plan":
            _emit(plan, args.output)
            return 0
        result = _apply_user_match_plan(
            args.target_url, args.mode, expected, plan, state,
            args.expected_plan_sha256)
        _emit(result, args.output)
        return 0

    if args.command == "audit":
        catalog_result = _catalog_gate_audit(args.target_url, args.mode, expected)
        public_result = _public_leak_audit(
            args.target_url, args.mode, args.public_audit_output_dir)
        status = "PASS" if (
            catalog_result["status"] == "PASS"
            and public_result["status"] == "PASS") else "FAIL"
        payload = {
            "mode": "PRODUCTION_CATALOG_AUDIT", "status": status,
            "catalog": catalog_result, "public": public_result,
            "database_write_count": 0,
        }
        _emit(payload, args.output)
        return 0 if status == "PASS" else 1

    plans = {}
    with psycopg.connect(args.target_url) as target:
        target.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        plans["catalog"] = offline.build_bundle_plan(
            target, manifest, Path(authorization["bundle"]["directory"]),
            bundle_payload)
        target.rollback()
    with psycopg.connect(sync.read_only_url(args.target_url)) as target:
        plans["merge"] = offline.build_bundle_merge_plan(
            target, manifest, bundle_payload)
        plans["rebuild"], _ = rebuild.build_rebuild_plan(
            target, manifest, args.target_url)
    plans["user_matches"], _ = _user_match_plan(
        args.target_url, args.mode, expected)
    pending = {
        key: int(value.get("planned_changes", value.get("planned_writes", 0)))
        for key, value in plans.items()
    }
    if any(pending.values()):
        raise sync.CatalogSyncRefused("NO_OP verification found planned writes")
    _emit({
        "mode": "PRODUCTION_CATALOG_NOOP_VERIFY", "status": "NO_OP",
        "planned_writes": pending, "actual_writes": 0,
        "database_write_count": 0,
    }, args.output)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except sync.CatalogSyncRefused as exc:
        print(json.dumps({
            "status": "REFUSED", "error": str(exc),
            "database_write_count": 0,
        }, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(2)
