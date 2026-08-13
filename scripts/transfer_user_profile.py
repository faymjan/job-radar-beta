#!/usr/bin/env python3
"""Export and transactionally transfer one user's portable profile data.

This executor is deliberately narrower than the account export API. It never
copies an account row, authentication material, permissions, resumes, matches,
or catalog data. Production writes are restricted to the confirmed profile
root and, when present in the source bundle, confirmed recommendation
preferences.
"""

from __future__ import annotations

import argparse
import datetime as dt
import decimal
import hashlib
import json
import os
import stat
import sys
import urllib.parse
from pathlib import Path
from typing import Any, Optional


FORMAT_VERSION = 1
EXPECTED_SCHEMA_VERSION = "0026"
SOURCE_TARGET = ("127.0.0.1", 55441, "jobradar_local")
PRODUCTION_TARGET = ("127.0.0.1", 15432, "jobradar")
SELF_TEST_TARGET = ("127.0.0.1", 55441, "jobradar_profile_transfer_test")
TARGETS = {"production": PRODUCTION_TARGET, "self-test": SELF_TEST_TARGET}
TARGET_EMAIL = "faymeg@qq.com"
IMPORT_CONFIRMATION = "JOBRADAR_FAYMEG_PROFILE_LOCAL_TO_PRODUCTION_TRANSFER"
ROLLBACK_CONFIRMATION = "JOBRADAR_FAYMEG_PROFILE_ROLLBACK"

PROFILE_COLUMNS = (
    "user_id", "profile_version", "preference_version", "grad_year", "degree",
    "school_ug", "major_ug", "school_grad", "major_grad", "experiences",
    "languages", "intent_positions", "intent_industries", "intent_cities",
    "salary_floor", "tech_tolerance", "accept_sales", "accept_travel",
    "accept_onsite", "accept_shift", "excluded_positions", "career_direction",
    "self_intro", "pref_weights", "graduation_status",
    "work_experience_months", "current_employment_status", "accepts_internship",
    "accepts_public_sector", "accepts_enterprise_roles",
    "accepts_fixed_term_programs", "updated_at", "actual_graduation_date",
    "expected_graduation_date", "graduation_date_source",
    "graduation_date_confidence", "graduation_cohort_year",
    "months_since_graduation", "communication_preference",
    "work_style_preference", "value_priorities", "risk_appetite",
)
PROFILE_METADATA_COLUMNS = {
    "user_id", "profile_version", "preference_version", "updated_at",
}
PROFILE_PORTABLE_COLUMNS = tuple(
    column for column in PROFILE_COLUMNS if column not in PROFILE_METADATA_COLUMNS
)
PROFILE_JSON_TYPES = {
    "experiences": (list,),
    "languages": (dict,),
    "intent_positions": (list,),
    "intent_industries": (list,),
    "intent_cities": (list,),
    "excluded_positions": (list,),
    "pref_weights": (dict,),
    "value_priorities": (list, type(None)),
}
PROFILE_JSON_DEFAULTS = {
    "experiences": [], "languages": {}, "intent_positions": [],
    "intent_industries": [], "intent_cities": [], "excluded_positions": [],
    "pref_weights": {}, "value_priorities": None,
}
RECOMMENDATION_COLUMNS = (
    "user_id", "preference_text", "structured_json", "updated_at", "pending_json",
)
RECOMMENDATION_PORTABLE_COLUMNS = ("preference_text", "structured_json")
AUTH_COLUMNS = (
    "user_id", "email", "display_name", "role", "membership_tier",
    "membership_expires_at", "account_status", "pwd_hash", "pwd_salt",
    "created_at", "deleted_at",
)
SAFE_USER_COLUMNS = (
    "user_id", "email", "display_name", "role", "membership_tier",
    "membership_expires_at", "account_status", "created_at", "deleted_at",
)
EXCLUDED_RELATED_TABLES = {
    "profile_analysis_jobs": "derived_workflow_status",
    "profile_drafts": "unconfirmed_ai_proposals",
    "resumes": "separate_attachment_asset",
    "resume_job_analyses": "derived_resume_analysis",
    "user_job_matches": "derived_match_cache",
    "notification_preferences": "account_setting_not_profile",
    "user_privacy_preferences": "account_setting_not_profile",
}
ALLOWED_SNAPSHOT_FILES = {
    "manifest.json", "profile.json", "related_records.json", "checksums.sha256",
}


class TransferRefused(RuntimeError):
    """Raised whenever a fail-closed transfer check does not pass."""


def canonical_json(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_value(value: Any) -> str:
    return sha256_bytes(canonical_json(value))


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def json_scalar(value: Any) -> Any:
    if isinstance(value, decimal.Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", "replace")
    return value


def row_dict(row: Any) -> Optional[dict]:
    if row is None:
        return None
    if isinstance(row, dict):
        return {key: json_scalar(value) for key, value in row.items()}
    return {key: json_scalar(value) for key, value in dict(row).items()}


def parse_database_target(url: str) -> tuple[str, int, str]:
    try:
        parsed = urllib.parse.urlsplit(str(url).strip())
        host = parsed.hostname
        port = parsed.port
        database = parsed.path.lstrip("/")
    except (TypeError, ValueError) as exc:
        raise TransferRefused("database URL is invalid") from exc
    if parsed.scheme not in ("postgresql", "postgres") or not host or not port or not database:
        raise TransferRefused("database URL must identify PostgreSQL host, port, and database")
    return host, port, database


def require_database_target(url: str, expected: tuple[str, int, str], label: str) -> None:
    if parse_database_target(url) != expected:
        host, port, database = expected
        raise TransferRefused(f"{label} must be exactly {host}:{port}/{database}")


def connect(url: str, read_only: bool):
    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError as exc:
        raise TransferRefused("psycopg 3 is required") from exc
    try:
        connection = psycopg.connect(url, row_factory=dict_row, connect_timeout=10)
    except psycopg.Error as exc:
        # Keep endpoint, credentials, and driver details out of the operator
        # report while preserving the fail-closed contract.
        raise TransferRefused("database connection failed; no writes were attempted") from exc
    if read_only:
        connection.execute("SET TRANSACTION READ ONLY")
    connection.execute("SET LOCAL statement_timeout = '15s'")
    connection.execute("SET LOCAL lock_timeout = '5s'")
    return connection


def database_identity(connection) -> dict:
    row = row_dict(connection.execute(
        """SELECT current_database() AS database,current_user AS database_user,
                  current_schema() AS schema,
                  current_setting('server_version_num')::integer AS server_version_num,
                  current_setting('transaction_read_only') AS transaction_read_only"""
    ).fetchone())
    if not row or row["schema"] != "public":
        raise TransferRefused("database schema must resolve to public")
    return row


def schema_versions(connection) -> list[str]:
    rows = connection.execute(
        "SELECT version FROM schema_migrations ORDER BY version"
    ).fetchall()
    versions = [str(row["version"]) for row in rows]
    if not versions or max(versions) != EXPECTED_SCHEMA_VERSION:
        raise TransferRefused(
            f"schema mismatch: expected max {EXPECTED_SCHEMA_VERSION}, got "
            f"{max(versions) if versions else 'none'}"
        )
    return versions


def table_schema(connection, table: str) -> list[dict]:
    rows = connection.execute(
        """SELECT ordinal_position,column_name,data_type,udt_name,is_nullable,
                  column_default
             FROM information_schema.columns
            WHERE table_schema='public' AND table_name=%s
            ORDER BY ordinal_position""",
        (table,),
    ).fetchall()
    if not rows:
        raise TransferRefused(f"required table is missing: {table}")
    return [row_dict(row) for row in rows]


def require_columns(connection, table: str, expected: tuple[str, ...]) -> list[dict]:
    schema = table_schema(connection, table)
    actual = tuple(item["column_name"] for item in schema)
    if actual != expected:
        unknown = sorted(set(actual) - set(expected))
        missing = sorted(set(expected) - set(actual))
        raise TransferRefused(
            f"{table} columns mismatch; unknown={unknown}, missing={missing}"
        )
    return schema


def schema_contract(connection) -> dict:
    tables = {
        "user_profiles": require_columns(connection, "user_profiles", PROFILE_COLUMNS),
        "user_recommendation_preferences": require_columns(
            connection, "user_recommendation_preferences", RECOMMENDATION_COLUMNS),
    }
    return {
        "schema_version": max(schema_versions(connection)),
        "tables": tables,
        "sha256": sha256_value(tables),
    }


def resolve_user(connection, email: str, require_active: bool = True) -> dict:
    columns = ",".join(SAFE_USER_COLUMNS)
    rows = connection.execute(
        f"SELECT {columns} FROM users WHERE LOWER(TRIM(email))=LOWER(TRIM(%s))",
        (email,),
    ).fetchall()
    if len(rows) != 1:
        raise TransferRefused(
            f"expected exactly one user for {email}, found {len(rows)}"
        )
    user = row_dict(rows[0])
    if require_active and user.get("account_status") != "active":
        raise TransferRefused(f"user {email} is not active")
    return user


def auth_state(connection, user_id: str) -> dict:
    columns = ",".join(AUTH_COLUMNS)
    row = row_dict(connection.execute(
        f"SELECT {columns} FROM users WHERE user_id=%s", (user_id,),
    ).fetchone())
    if not row:
        raise TransferRefused("target user disappeared while validating auth state")
    return {
        "sha256": sha256_value(row),
        "role": row["role"],
        "membership_tier": row["membership_tier"],
        "account_status": row["account_status"],
        "is_admin": row["role"] in ("admin", "superadmin"),
        "is_superadmin": row["role"] == "superadmin",
    }


def parse_json_field(field: str, value: Any) -> Any:
    if value in (None, ""):
        parsed = PROFILE_JSON_DEFAULTS[field]
    elif isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as exc:
            raise TransferRefused(f"{field} is not valid JSON") from exc
    else:
        parsed = value
    if not isinstance(parsed, PROFILE_JSON_TYPES[field]):
        names = "/".join(item.__name__ for item in PROFILE_JSON_TYPES[field])
        raise TransferRefused(f"{field} must be {names}")
    return parsed


def portable_profile(row: dict) -> dict:
    if set(row) != set(PROFILE_COLUMNS):
        raise TransferRefused("profile row contains missing or unknown fields")
    result = {}
    for field in PROFILE_PORTABLE_COLUMNS:
        value = json_scalar(row.get(field))
        result[field] = parse_json_field(field, value) if field in PROFILE_JSON_TYPES else value
    return result


def database_profile_values(profile: dict) -> dict:
    require_exact_keys(profile, set(PROFILE_PORTABLE_COLUMNS), "profile fields")
    values = {}
    for field in PROFILE_PORTABLE_COLUMNS:
        value = profile[field]
        if field in PROFILE_JSON_TYPES:
            value = parse_json_field(field, value)
            values[field] = json.dumps(
                value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            )
        else:
            values[field] = value
    return values


def portable_recommendation(row: Optional[dict]) -> list[dict]:
    if not row:
        return []
    if set(row) != set(RECOMMENDATION_COLUMNS):
        raise TransferRefused("recommendation row contains missing or unknown fields")
    try:
        structured = json.loads(row.get("structured_json") or "{}")
    except json.JSONDecodeError as exc:
        raise TransferRefused("structured_json is not valid JSON") from exc
    if not isinstance(structured, dict):
        raise TransferRefused("structured_json must be an object")
    return [{
        "preference_text": row.get("preference_text"),
        "structured": structured,
    }]


def require_exact_keys(value: dict, expected: set[str], label: str) -> None:
    if not isinstance(value, dict) or set(value) != expected:
        actual = set(value) if isinstance(value, dict) else set()
        raise TransferRefused(
            f"{label} keys mismatch; unknown={sorted(actual - expected)}, "
            f"missing={sorted(expected - actual)}"
        )


def fetch_profile_row(connection, user_id: str) -> Optional[dict]:
    row = connection.execute(
        f"SELECT {','.join(PROFILE_COLUMNS)} FROM user_profiles WHERE user_id=%s",
        (user_id,),
    ).fetchone()
    return row_dict(row)


def fetch_recommendation_row(connection, user_id: str) -> Optional[dict]:
    row = connection.execute(
        f"SELECT {','.join(RECOMMENDATION_COLUMNS)} "
        "FROM user_recommendation_preferences WHERE user_id=%s",
        (user_id,),
    ).fetchone()
    return row_dict(row)


def related_counts(connection, user_id: str) -> dict[str, int]:
    result = {}
    for table in EXCLUDED_RELATED_TABLES:
        result[table] = int(connection.execute(
            f"SELECT COUNT(*) AS count FROM {table} WHERE user_id=%s", (user_id,),
        ).fetchone()["count"])
    return result


def write_private_json(path: Path, payload: Any) -> None:
    path.write_bytes(json.dumps(
        payload, ensure_ascii=False, indent=2, sort_keys=True,
    ).encode("utf-8") + b"\n")
    path.chmod(stat.S_IRUSR | stat.S_IWUSR)


def assert_private_output_path(path: Path) -> None:
    resolved = path.resolve()
    runtime = (Path(__file__).resolve().parents[1] / ".runtime").resolve()
    temporary = Path("/tmp").resolve()
    if not any(resolved == root or root in resolved.parents for root in (runtime, temporary)):
        raise TransferRefused("private transfer artifacts must stay under .runtime or /tmp")


def create_snapshot(source_url: str, source_email: str, output_dir: Path) -> dict:
    require_database_target(source_url, SOURCE_TARGET, "source database")
    assert_private_output_path(output_dir)
    if output_dir.exists():
        raise TransferRefused(f"snapshot output already exists: {output_dir}")
    output_dir.mkdir(parents=True, mode=0o700)
    output_dir.chmod(0o700)

    with connect(source_url, read_only=True) as connection:
        identity = database_identity(connection)
        contract = schema_contract(connection)
        user = resolve_user(connection, source_email)
        profile_row = fetch_profile_row(connection, user["user_id"])
        if not profile_row:
            raise TransferRefused("source user has no user_profiles row")
        recommendation_row = fetch_recommendation_row(connection, user["user_id"])
        counts = related_counts(connection, user["user_id"])
        profile_payload = {
            "profile": portable_profile(profile_row),
            "source_metadata": {
                "profile_version": profile_row["profile_version"],
                "preference_version": profile_row["preference_version"],
                "updated_at": profile_row["updated_at"],
            },
        }
        related_payload = {
            "user_recommendation_preferences": portable_recommendation(
                recommendation_row),
        }
        exported_at = utc_now()
        record_counts = {
            "user_profiles": 1,
            "user_recommendation_preferences": int(recommendation_row is not None),
            **counts,
        }
        manifest = {
            "format": "jobradar-portable-profile",
            "format_version": FORMAT_VERSION,
            "exported_at": exported_at,
            "source": {
                "database": identity["database"],
                "email": user["email"],
                "account_status": user["account_status"],
                "user_reference_sha256": sha256_value(user["user_id"]),
            },
            "schema": contract,
            "record_counts": record_counts,
            "included_tables": {
                "user_profiles": "profile_source_of_truth",
                "user_recommendation_preferences": "confirmed_user_preferences_when_present",
            },
            "excluded_tables": EXCLUDED_RELATED_TABLES,
            "attachments": {
                "status": "NOT_PRESENT" if counts["resumes"] == 0 else "EXCLUDED_SEPARATE_ASSET",
                "resume_record_count": counts["resumes"],
                "local_paths_included": 0,
                "file_content_included": 0,
            },
            "security": {
                "auth_fields_included": 0,
                "role_fields_included": 0,
                "session_token_fields_included": 0,
                "source_user_id_required_for_import": False,
            },
            "content_sha256": sha256_value({
                "profile": profile_payload, "related": related_payload,
            }),
        }

    files = {
        "manifest.json": manifest,
        "profile.json": profile_payload,
        "related_records.json": related_payload,
    }
    for name, payload in files.items():
        write_private_json(output_dir / name, payload)
    checksum_lines = [
        f"{file_sha256(output_dir / name)}  {name}"
        for name in sorted(files)
    ]
    checksums_path = output_dir / "checksums.sha256"
    checksums_path.write_text("\n".join(checksum_lines) + "\n", encoding="ascii")
    checksums_path.chmod(0o600)
    export_sha256 = file_sha256(checksums_path)
    return {
        "status": "EXPORTED",
        "profile_export": str(output_dir.resolve()),
        "export_sha256": export_sha256,
        "source_user": {
            "email": user["email"], "account_status": user["account_status"],
            "user_reference_sha256": manifest["source"]["user_reference_sha256"],
        },
        "source_record_counts": record_counts,
        "attachment_transfer_status": manifest["attachments"],
    }


def load_snapshot(snapshot_dir: Path) -> dict:
    assert_private_output_path(snapshot_dir)
    if not snapshot_dir.is_dir():
        raise TransferRefused("snapshot directory does not exist")
    actual_files = {item.name for item in snapshot_dir.iterdir() if item.is_file()}
    if actual_files != ALLOWED_SNAPSHOT_FILES:
        raise TransferRefused(
            f"snapshot files mismatch; unknown={sorted(actual_files - ALLOWED_SNAPSHOT_FILES)}, "
            f"missing={sorted(ALLOWED_SNAPSHOT_FILES - actual_files)}"
        )
    expected = {}
    for line in (snapshot_dir / "checksums.sha256").read_text(encoding="ascii").splitlines():
        parts = line.split("  ", 1)
        if len(parts) != 2 or parts[1] not in ALLOWED_SNAPSHOT_FILES - {"checksums.sha256"}:
            raise TransferRefused("checksums.sha256 has an invalid entry")
        if parts[1] in expected:
            raise TransferRefused("checksums.sha256 has a duplicate entry")
        expected[parts[1]] = parts[0]
    required = ALLOWED_SNAPSHOT_FILES - {"checksums.sha256"}
    if set(expected) != required:
        raise TransferRefused("checksums.sha256 does not cover every payload file")
    for name, digest in expected.items():
        if file_sha256(snapshot_dir / name) != digest:
            raise TransferRefused(f"snapshot checksum mismatch: {name}")
    try:
        manifest = json.loads((snapshot_dir / "manifest.json").read_text(encoding="utf-8"))
        profile = json.loads((snapshot_dir / "profile.json").read_text(encoding="utf-8"))
        related = json.loads((snapshot_dir / "related_records.json").read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise TransferRefused("snapshot JSON is unreadable") from exc

    require_exact_keys(profile, {"profile", "source_metadata"}, "profile.json")
    require_exact_keys(profile["profile"], set(PROFILE_PORTABLE_COLUMNS), "profile fields")
    require_exact_keys(
        profile["source_metadata"],
        {"profile_version", "preference_version", "updated_at"},
        "source profile metadata",
    )
    require_exact_keys(
        related, {"user_recommendation_preferences"}, "related_records.json",
    )
    recommendations = related["user_recommendation_preferences"]
    if not isinstance(recommendations, list) or len(recommendations) > 1:
        raise TransferRefused("recommendation preferences must contain zero or one row")
    if recommendations:
        require_exact_keys(
            recommendations[0], {"preference_text", "structured"},
            "recommendation preference",
        )
        if not isinstance(recommendations[0]["structured"], dict):
            raise TransferRefused("recommendation structured value must be an object")
    for field in PROFILE_JSON_TYPES:
        parse_json_field(field, profile["profile"][field])
    if manifest.get("format") != "jobradar-portable-profile" or manifest.get(
            "format_version") != FORMAT_VERSION:
        raise TransferRefused("snapshot format is unsupported")
    if manifest.get("schema", {}).get("schema_version") != EXPECTED_SCHEMA_VERSION:
        raise TransferRefused("snapshot schema version does not match 0026")
    if manifest.get("source", {}).get("email", "").strip().casefold() != TARGET_EMAIL:
        raise TransferRefused("snapshot source must be the exact active faymeg@qq.com user")
    if manifest.get("security") != {
        "auth_fields_included": 0,
        "role_fields_included": 0,
        "session_token_fields_included": 0,
        "source_user_id_required_for_import": False,
    }:
        raise TransferRefused("snapshot security contract is invalid")
    if manifest.get("content_sha256") != sha256_value({
            "profile": profile, "related": related}):
        raise TransferRefused("snapshot content hash mismatch")
    expected_counts = manifest.get("record_counts", {})
    if expected_counts.get("user_profiles") != 1 or expected_counts.get(
            "user_recommendation_preferences") != len(recommendations):
        raise TransferRefused("snapshot record counts do not match payload")
    return {
        "dir": snapshot_dir.resolve(),
        "manifest": manifest,
        "profile": profile,
        "related": related,
        "export_sha256": file_sha256(snapshot_dir / "checksums.sha256"),
    }


def load_backup(path: Path) -> dict:
    assert_private_output_path(path)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise TransferRefused("logical backup is unreadable") from exc
    expected_keys = {
        "format", "format_version", "created_at", "target_email",
        "target_user_reference_sha256", "schema_version", "profile",
        "profile_metadata", "user_recommendation_preferences", "auth_hash",
        "bound_plan_sha256", "content_sha256",
    }
    require_exact_keys(payload, expected_keys, "logical backup")
    content_sha256 = payload.pop("content_sha256")
    if content_sha256 != sha256_value(payload):
        raise TransferRefused("logical backup content hash mismatch")
    payload["content_sha256"] = content_sha256
    if payload["format"] != "jobradar-profile-logical-backup" or payload[
            "format_version"] != FORMAT_VERSION:
        raise TransferRefused("logical backup format is unsupported")
    if payload["target_email"].strip().casefold() != TARGET_EMAIL:
        raise TransferRefused("logical backup target email is invalid")
    if payload["schema_version"] != EXPECTED_SCHEMA_VERSION:
        raise TransferRefused("logical backup schema version is invalid")
    if payload["profile"] is not None:
        require_exact_keys(
            payload["profile"], set(PROFILE_PORTABLE_COLUMNS),
            "backup profile fields",
        )
        for field in PROFILE_JSON_TYPES:
            parse_json_field(field, payload["profile"][field])
        require_exact_keys(
            payload["profile_metadata"],
            {"profile_version", "preference_version", "updated_at"},
            "backup profile metadata",
        )
    elif payload["profile_metadata"] is not None:
        raise TransferRefused("backup profile metadata must be null without a profile")
    recommendations = payload["user_recommendation_preferences"]
    if not isinstance(recommendations, list) or len(recommendations) > 1:
        raise TransferRefused("backup recommendation rows are invalid")
    if recommendations:
        require_exact_keys(
            recommendations[0], {"preference_text", "structured"},
            "backup recommendation preference",
        )
        if not isinstance(recommendations[0]["structured"], dict):
            raise TransferRefused("backup recommendation structured value is invalid")
    return payload


def value_summary(value: Any) -> dict:
    if value is None:
        return {"type": "null", "sha256": sha256_value(value)}
    if isinstance(value, (list, dict)):
        return {
            "type": "array" if isinstance(value, list) else "object",
            "items": len(value), "sha256": sha256_value(value),
        }
    text = str(value)
    return {"type": type(value).__name__, "length": len(text), "sha256": sha256_value(value)}


def field_diff(before: Optional[dict], after: dict) -> list[dict]:
    before = before or {}
    result = []
    for field in sorted(after):
        if before.get(field) != after[field]:
            result.append({
                "field": field,
                "before": value_summary(before.get(field)),
                "after": value_summary(after[field]),
            })
    return result


def domain_counts(connection, target_user_id: str) -> dict:
    def count(table: str, where: str = "", params: tuple = ()) -> int:
        row = connection.execute(
            f"SELECT COUNT(*) AS count FROM {table}{where}", params,
        ).fetchone()
        return int(row["count"])

    return {
        "users": count("users"),
        "other_user_profiles": count(
            "user_profiles", " WHERE user_id<>%s", (target_user_id,)),
        "jobs": count("jobs"),
        "employer_entities": count("employer_entities"),
    }


def build_plan(connection, snapshot: dict, target_email: str) -> dict:
    identity = database_identity(connection)
    contract = schema_contract(connection)
    if contract["sha256"] != snapshot["manifest"]["schema"]["sha256"]:
        raise TransferRefused("target profile schema fingerprint does not match snapshot")
    target = resolve_user(connection, target_email)
    target_auth = auth_state(connection, target["user_id"])
    target_profile_row = fetch_profile_row(connection, target["user_id"])
    target_profile = portable_profile(target_profile_row) if target_profile_row else None
    source_profile = snapshot["profile"]["profile"]
    profile_diff = field_diff(target_profile, source_profile)

    target_recommendation_row = fetch_recommendation_row(connection, target["user_id"])
    target_recommendation = portable_recommendation(target_recommendation_row)
    source_recommendation = snapshot["related"]["user_recommendation_preferences"]
    recommendation_diff = []
    conflicts = []
    if source_recommendation:
        before = target_recommendation[0] if target_recommendation else None
        recommendation_diff = field_diff(before, source_recommendation[0])
    elif target_recommendation:
        conflicts.append({
            "table": "user_recommendation_preferences",
            "strategy": "preserve_target_because_snapshot_has_no_source_row",
        })

    insert_count = int(target_profile is None) + int(
        bool(source_recommendation) and not target_recommendation)
    update_count = int(target_profile is not None and bool(profile_diff)) + int(
        bool(source_recommendation) and bool(target_recommendation)
        and bool(recommendation_diff))
    target_counts = {
        "user_profiles": int(target_profile_row is not None),
        "user_recommendation_preferences": int(target_recommendation_row is not None),
    }
    stable_plan = {
        "target": {
            "database": identity["database"],
            "schema": identity["schema"],
            "email": target["email"],
            "user_id": target["user_id"],
        },
        "schema_version": contract["schema_version"],
        "snapshot_sha256": snapshot["export_sha256"],
        "source_record_counts": snapshot["manifest"]["record_counts"],
        "target_existing_record_counts": target_counts,
        "target_profile_hash": sha256_value(target_profile),
        "target_recommendation_hash": sha256_value(target_recommendation),
        "target_auth_hash": target_auth["sha256"],
        "profile_diff": profile_diff,
        "recommendation_diff": recommendation_diff,
        "conflicts": conflicts,
        "insert_count": insert_count,
        "update_count": update_count,
        "delete_count": 0,
        "auth_fields_touched": 0,
        "role_fields_touched": 0,
        "job_data_touched": 0,
        "company_data_touched": 0,
    }
    return {
        "status": "NOOP" if insert_count + update_count == 0 else "DRY_RUN_READY",
        "generated_at": utc_now(),
        **stable_plan,
        "plan_sha256": sha256_value(stable_plan),
        "target_user": {
            "user_id": target["user_id"],
            "email": target["email"],
            "role": target_auth["role"],
            "membership_tier": target_auth["membership_tier"],
            "account_status": target_auth["account_status"],
            "is_admin": target_auth["is_admin"],
            "is_superadmin": target_auth["is_superadmin"],
        },
        "domain_counts": domain_counts(connection, target["user_id"]),
    }


def target_for_mode(mode: str) -> tuple[str, int, str]:
    try:
        return TARGETS[mode]
    except KeyError as exc:
        raise TransferRefused("mode must be production or self-test") from exc


def dry_run(
        target_url: str, target_email: str, snapshot_dir: Path,
        mode: str = "production") -> dict:
    require_database_target(target_url, target_for_mode(mode), f"{mode} database")
    if target_email.strip().casefold() != TARGET_EMAIL:
        raise TransferRefused("production target email must be faymeg@qq.com")
    snapshot = load_snapshot(snapshot_dir)
    with connect(target_url, read_only=True) as connection:
        plan = build_plan(connection, snapshot, target_email)
    return plan


def write_pre_import_backup(
        backup_dir: Path, target_email: str, target_user_id: str,
        profile_row: Optional[dict], recommendation_row: Optional[dict],
        auth: dict, plan: dict) -> tuple[Path, str, str]:
    assert_private_output_path(backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    backup_dir.chmod(0o700)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = backup_dir / f"faymeg-profile-pre-import-{stamp}.json"
    if path.exists():
        raise TransferRefused("pre-import backup path collision")
    profile = portable_profile(profile_row) if profile_row else None
    recommendation = portable_recommendation(recommendation_row)
    payload = {
        "format": "jobradar-profile-logical-backup",
        "format_version": FORMAT_VERSION,
        "created_at": utc_now(),
        "target_email": target_email,
        "target_user_reference_sha256": sha256_value(target_user_id),
        "schema_version": EXPECTED_SCHEMA_VERSION,
        "profile": profile,
        "profile_metadata": ({
            "profile_version": profile_row["profile_version"],
            "preference_version": profile_row["preference_version"],
            "updated_at": profile_row["updated_at"],
        } if profile_row else None),
        "user_recommendation_preferences": recommendation,
        "auth_hash": auth["sha256"],
        "bound_plan_sha256": plan["plan_sha256"],
    }
    payload["content_sha256"] = sha256_value(payload)
    write_private_json(path, payload)
    return path.resolve(), file_sha256(path), sha256_value(profile)


def apply_profile(connection, user_id: str, snapshot: dict, has_profile: bool) -> None:
    profile = database_profile_values(snapshot["profile"]["profile"])
    now = utc_now()
    if has_profile:
        assignments = ",".join(f"{field}=%s" for field in PROFILE_PORTABLE_COLUMNS)
        values = [profile[field] for field in PROFILE_PORTABLE_COLUMNS]
        cursor = connection.execute(
            f"UPDATE user_profiles SET {assignments},"
            "profile_version=profile_version+1,updated_at=%s WHERE user_id=%s",
            (*values, now, user_id),
        )
        if cursor.rowcount != 1:
            raise TransferRefused("profile update did not affect exactly one row")
    else:
        columns = ("user_id", "profile_version", "preference_version") + PROFILE_PORTABLE_COLUMNS + ("updated_at",)
        placeholders = ",".join(["%s"] * len(columns))
        values = [user_id, 1, 1] + [profile[field] for field in PROFILE_PORTABLE_COLUMNS] + [now]
        cursor = connection.execute(
            f"INSERT INTO user_profiles({','.join(columns)}) VALUES({placeholders})",
            tuple(values),
        )
        if cursor.rowcount != 1:
            raise TransferRefused("profile insert did not affect exactly one row")


def apply_recommendation(
        connection, user_id: str, snapshot: dict, has_recommendation: bool) -> None:
    rows = snapshot["related"]["user_recommendation_preferences"]
    if not rows:
        return
    row = rows[0]
    structured = json.dumps(
        row["structured"], ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    )
    now = utc_now()
    if has_recommendation:
        cursor = connection.execute(
            """UPDATE user_recommendation_preferences
                  SET preference_text=%s,structured_json=%s,updated_at=%s
                WHERE user_id=%s""",
            (row["preference_text"], structured, now, user_id),
        )
    else:
        cursor = connection.execute(
            """INSERT INTO user_recommendation_preferences(
                   user_id,preference_text,structured_json,updated_at,pending_json)
                 VALUES(%s,%s,%s,%s,'{}')""",
            (user_id, row["preference_text"], structured, now),
        )
    if cursor.rowcount != 1:
        raise TransferRefused("recommendation preference write did not affect exactly one row")


def import_snapshot(
        target_url: str, target_email: str, snapshot_dir: Path,
        expected_plan_sha256: str, backup_dir: Path, confirmation: str,
        mode: str = "production") -> dict:
    require_database_target(target_url, target_for_mode(mode), f"{mode} database")
    if target_email.strip().casefold() != TARGET_EMAIL:
        raise TransferRefused("production target email must be faymeg@qq.com")
    if confirmation != IMPORT_CONFIRMATION:
        raise TransferRefused("production profile import confirmation is missing")
    snapshot = load_snapshot(snapshot_dir)
    connection = connect(target_url, read_only=False)
    backup_path = None
    try:
        connection.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
            (f"jobradar-profile-transfer:{target_email.casefold()}",),
        )
        target = resolve_user(connection, target_email)
        connection.execute(
            "SELECT user_id FROM users WHERE user_id=%s FOR UPDATE",
            (target["user_id"],),
        )
        plan = build_plan(connection, snapshot, target_email)
        if plan["plan_sha256"] != expected_plan_sha256:
            raise TransferRefused(
                "current production plan does not match reviewed dry-run plan"
            )
        if plan["status"] == "NOOP":
            connection.commit()
            return {
                **plan,
                "import_status": "NOOP",
                "pre_import_profile_backup": None,
                "pre_import_profile_hash": plan["target_profile_hash"],
                "post_import_record_counts": plan["target_existing_record_counts"],
                "idempotency_ready": True,
            }

        auth_before = auth_state(connection, target["user_id"])
        domains_before = domain_counts(connection, target["user_id"])
        profile_before = fetch_profile_row(connection, target["user_id"])
        recommendation_before = fetch_recommendation_row(connection, target["user_id"])
        backup_path, backup_sha256, profile_hash = write_pre_import_backup(
            backup_dir, target_email, target["user_id"], profile_before,
            recommendation_before, auth_before, plan,
        )

        if plan["profile_diff"]:
            apply_profile(
                connection, target["user_id"], snapshot, profile_before is not None,
            )
        if plan["recommendation_diff"]:
            apply_recommendation(
                connection, target["user_id"], snapshot,
                recommendation_before is not None,
            )

        profile_after_row = fetch_profile_row(connection, target["user_id"])
        profile_after = portable_profile(profile_after_row) if profile_after_row else None
        recommendation_after_row = fetch_recommendation_row(
            connection, target["user_id"])
        recommendation_after = portable_recommendation(recommendation_after_row)
        if profile_after != snapshot["profile"]["profile"]:
            raise TransferRefused("post-import profile does not match snapshot")
        source_recommendation = snapshot["related"]["user_recommendation_preferences"]
        if source_recommendation and recommendation_after != source_recommendation:
            raise TransferRefused("post-import recommendation preference mismatch")
        auth_after = auth_state(connection, target["user_id"])
        if auth_after["sha256"] != auth_before["sha256"]:
            raise TransferRefused("auth, role, VIP, or account state changed")
        domains_after = domain_counts(connection, target["user_id"])
        if domains_after != domains_before:
            raise TransferRefused("users/jobs/companies/other-user counts changed")
        post_counts = {
            "user_profiles": int(profile_after_row is not None),
            "user_recommendation_preferences": int(
                recommendation_after_row is not None),
        }
        connection.commit()
        return {
            **plan,
            "import_status": "IMPORTED",
            "pre_import_profile_backup": str(backup_path),
            "pre_import_backup_sha256": backup_sha256,
            "pre_import_profile_hash": profile_hash,
            "post_import_profile_hash": sha256_value(profile_after),
            "post_import_record_counts": post_counts,
            "auth_hash_unchanged": True,
            "vip_status_changed": False,
            "admin_status_changed": False,
            "other_users_touched": 0,
            "job_data_touched": 0,
            "company_data_touched": 0,
            "idempotency_ready": True,
        }
    except Exception:
        connection.rollback()
        if backup_path:
            # The logical backup remains useful evidence even though the DB rolled back.
            pass
        raise
    finally:
        connection.close()


def restore_profile_row(
        connection, user_id: str, profile: Optional[dict],
        metadata: Optional[dict]) -> None:
    current = fetch_profile_row(connection, user_id)
    if profile is None:
        if current:
            connection.execute(
                "DELETE FROM user_profiles WHERE user_id=%s", (user_id,))
        return
    values = database_profile_values(profile)
    if current:
        assignments = ",".join(f"{field}=%s" for field in PROFILE_PORTABLE_COLUMNS)
        cursor = connection.execute(
            f"UPDATE user_profiles SET {assignments},profile_version=%s,"
            "preference_version=%s,updated_at=%s WHERE user_id=%s",
            (*[values[field] for field in PROFILE_PORTABLE_COLUMNS],
             metadata["profile_version"], metadata["preference_version"],
             metadata["updated_at"], user_id),
        )
    else:
        columns = ("user_id",) + PROFILE_PORTABLE_COLUMNS + (
            "profile_version", "preference_version", "updated_at")
        cursor = connection.execute(
            f"INSERT INTO user_profiles({','.join(columns)}) "
            f"VALUES({','.join(['%s'] * len(columns))})",
            (user_id, *[values[field] for field in PROFILE_PORTABLE_COLUMNS],
             metadata["profile_version"], metadata["preference_version"],
             metadata["updated_at"]),
        )
    if cursor.rowcount != 1:
        raise TransferRefused("rollback profile write did not affect exactly one row")


def restore_recommendation_rows(
        connection, user_id: str, recommendations: list[dict]) -> None:
    current = fetch_recommendation_row(connection, user_id)
    if not recommendations:
        if current:
            connection.execute(
                "DELETE FROM user_recommendation_preferences WHERE user_id=%s",
                (user_id,),
            )
        return
    row = recommendations[0]
    structured = json.dumps(
        row["structured"], ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    )
    if current:
        cursor = connection.execute(
            """UPDATE user_recommendation_preferences
                  SET preference_text=%s,structured_json=%s,updated_at=%s
                WHERE user_id=%s""",
            (row["preference_text"], structured, utc_now(), user_id),
        )
    else:
        cursor = connection.execute(
            """INSERT INTO user_recommendation_preferences(
                   user_id,preference_text,structured_json,updated_at,pending_json)
                 VALUES(%s,%s,%s,%s,'{}')""",
            (user_id, row["preference_text"], structured, utc_now()),
        )
    if cursor.rowcount != 1:
        raise TransferRefused(
            "rollback recommendation write did not affect exactly one row")


def rollback_import(
        target_url: str, target_email: str, backup_path: Path,
        expected_current_profile_sha256: str, confirmation: str,
        mode: str = "production") -> dict:
    require_database_target(target_url, target_for_mode(mode), f"{mode} database")
    if target_email.strip().casefold() != TARGET_EMAIL:
        raise TransferRefused("production target email must be faymeg@qq.com")
    if confirmation != ROLLBACK_CONFIRMATION:
        raise TransferRefused("production profile rollback confirmation is missing")
    backup = load_backup(backup_path)
    connection = connect(target_url, read_only=False)
    try:
        connection.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
            (f"jobradar-profile-transfer:{target_email.casefold()}",),
        )
        schema_contract(connection)
        target = resolve_user(connection, target_email)
        connection.execute(
            "SELECT user_id FROM users WHERE user_id=%s FOR UPDATE",
            (target["user_id"],),
        )
        if sha256_value(target["user_id"]) != backup["target_user_reference_sha256"]:
            raise TransferRefused("logical backup belongs to a different target user")
        auth_before = auth_state(connection, target["user_id"])
        if auth_before["sha256"] != backup["auth_hash"]:
            raise TransferRefused("target auth state no longer matches the backup")
        current_row = fetch_profile_row(connection, target["user_id"])
        current_profile = portable_profile(current_row) if current_row else None
        current_hash = sha256_value(current_profile)
        if current_hash != expected_current_profile_sha256:
            raise TransferRefused("current profile hash does not match rollback approval")
        domains_before = domain_counts(connection, target["user_id"])
        restore_profile_row(
            connection, target["user_id"], backup["profile"],
            backup["profile_metadata"],
        )
        restore_recommendation_rows(
            connection, target["user_id"],
            backup["user_recommendation_preferences"],
        )
        restored_row = fetch_profile_row(connection, target["user_id"])
        restored_profile = portable_profile(restored_row) if restored_row else None
        restored_recommendation = portable_recommendation(
            fetch_recommendation_row(connection, target["user_id"]))
        if restored_profile != backup["profile"]:
            raise TransferRefused("rollback profile verification failed")
        if restored_recommendation != backup["user_recommendation_preferences"]:
            raise TransferRefused("rollback recommendation verification failed")
        if auth_state(connection, target["user_id"])["sha256"] != auth_before["sha256"]:
            raise TransferRefused("auth state changed during rollback")
        if domain_counts(connection, target["user_id"]) != domains_before:
            raise TransferRefused("users/jobs/companies/other-user counts changed")
        connection.commit()
        return {
            "rollback_status": "RESTORED",
            "target_email": target["email"],
            "backup": str(backup_path.resolve()),
            "backup_sha256": file_sha256(backup_path),
            "previous_profile_hash": current_hash,
            "restored_profile_hash": sha256_value(restored_profile),
            "auth_hash_unchanged": True,
            "auth_fields_touched": 0,
            "role_fields_touched": 0,
            "other_users_touched": 0,
            "job_data_touched": 0,
            "company_data_touched": 0,
        }
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def render(payload: dict, output: Optional[Path]) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if output:
        assert_private_output_path(output)
        output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        output.write_text(text, encoding="utf-8")
        output.chmod(0o600)
    print(text, end="")


def default_snapshot_dir() -> Path:
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    root = Path(__file__).resolve().parents[1]
    return root / ".runtime" / "profile-transfers" / f"faymeg-profile-export-{stamp}"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    export = subparsers.add_parser("export")
    export.add_argument("--source-url", required=True)
    export.add_argument("--source-email", default=TARGET_EMAIL)
    export.add_argument("--output-dir", type=Path)
    export.add_argument("--output", type=Path)

    verify = subparsers.add_parser("verify-snapshot")
    verify.add_argument("--snapshot-dir", type=Path, required=True)
    verify.add_argument("--output", type=Path)

    plan = subparsers.add_parser("dry-run")
    plan.add_argument("--mode", choices=tuple(TARGETS), default="production")
    plan.add_argument("--target-url", required=True)
    plan.add_argument("--target-email", default=TARGET_EMAIL)
    plan.add_argument("--snapshot-dir", type=Path, required=True)
    plan.add_argument("--output", type=Path)

    apply = subparsers.add_parser("import")
    apply.add_argument("--mode", choices=tuple(TARGETS), default="production")
    apply.add_argument("--target-url", required=True)
    apply.add_argument("--target-email", default=TARGET_EMAIL)
    apply.add_argument("--snapshot-dir", type=Path, required=True)
    apply.add_argument("--expected-plan-sha256", required=True)
    apply.add_argument("--backup-dir", type=Path, required=True)
    apply.add_argument("--confirm", required=True)
    apply.add_argument("--output", type=Path)

    rollback = subparsers.add_parser("rollback")
    rollback.add_argument("--mode", choices=tuple(TARGETS), default="production")
    rollback.add_argument("--target-url", required=True)
    rollback.add_argument("--target-email", default=TARGET_EMAIL)
    rollback.add_argument("--backup", type=Path, required=True)
    rollback.add_argument("--expected-current-profile-sha256", required=True)
    rollback.add_argument("--confirm", required=True)
    rollback.add_argument("--output", type=Path)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        if args.command == "export":
            payload = create_snapshot(
                args.source_url, args.source_email,
                args.output_dir or default_snapshot_dir(),
            )
        elif args.command == "verify-snapshot":
            snapshot = load_snapshot(args.snapshot_dir)
            payload = {
                "status": "VALID",
                "profile_export": str(snapshot["dir"]),
                "export_sha256": snapshot["export_sha256"],
                "source_record_counts": snapshot["manifest"]["record_counts"],
                "auth_fields_included": 0,
            }
        elif args.command == "dry-run":
            payload = dry_run(
                args.target_url, args.target_email, args.snapshot_dir, args.mode)
        elif args.command == "import":
            payload = import_snapshot(
                args.target_url, args.target_email, args.snapshot_dir,
                args.expected_plan_sha256, args.backup_dir, args.confirm,
                args.mode,
            )
        else:
            payload = rollback_import(
                args.target_url, args.target_email, args.backup,
                args.expected_current_profile_sha256, args.confirm, args.mode,
            )
        render(payload, args.output)
        return 0
    except TransferRefused as exc:
        print(json.dumps({
            "status": "FAIL_CLOSED", "error": str(exc),
        }, ensure_ascii=False, sort_keys=True), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
