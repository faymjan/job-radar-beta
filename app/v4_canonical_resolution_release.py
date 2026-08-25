"""Fail-closed V4 canonical-employer resolution release contract.

This module is deliberately separate from the historical company-organization
writer and the canonical-employer merge contract.  It converts the immutable
V4 Web GPT decision set into a read-only plan first, then applies only the
rechecked plan in one transaction.  In particular, it never treats an opaque
``opt...`` display value as a valid existing employer precedence.

The public functions accept the project's qmark-compatible DB connection.  A
plain SQLite connection is also supported for isolated contract tests; formal
production use remains PostgreSQL schema 0030.
"""

from __future__ import annotations

import datetime as _datetime
import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

import public_contracts
import store


CONTRACT_VERSION = "v4-canonical-resolution-release-v1"
BATCH_TYPE = "V4_CANONICAL_RESOLUTION"
BATCH_PREFIX = "daily-canonical-webgpt-v4-20260824"

EXPECTED_DECISION_SHA256 = (
    "7b0bf98d122157c80e46da682e6e863060e490bfaf00e4e475a6fe5a020c7764"
)
EXPECTED_ORIGINAL_SHA256 = (
    "e7106c1eff8ad08feb26da4a0b452b4a8b58e1fa5f4f00386332c2e83e424bcf"
)
EXPECTED_ROOT_COUNT = 20
EXPECTED_CREATE_COUNT = 18
EXPECTED_REPOINT_COUNT = 2

CREATE_NEW_CANONICAL = "CREATE_NEW_CANONICAL"
REPOINT_INTERNAL_TOKEN = "REPOINT_ROOT_FROM_INTERNAL_TOKEN_TO_EXISTING_CANONICAL"
_ALLOWED_ACTIONS = frozenset((CREATE_NEW_CANONICAL, REPOINT_INTERNAL_TOKEN))
_REQUIRED_TABLES = (
    "employer_entities",
    "employer_aliases",
    "company_field_evidence",
    "company_organization_review_batches",
    "company_organization_change_history",
    "job_subject_assignments",
    "source_record_current_identities",
    "job_source_records",
    "job_source_occurrences",
    "raw_job_source_record",
    "fusion_source_job_record",
    "fusion_canonical_jobs",
    "governance_facts",
)
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")
# ``public_contracts`` intentionally permits ordinary lower-case words that
# happen to start with a provider prefix (for example ``optional``).  A full
# opaque ``opt...`` value is different: it is an internal option token and can
# never establish canonical-employer precedence.  Keep this narrow so a real
# human-readable English employer is not rejected by prefix alone.
_OPAQUE_OPT_CANONICAL = re.compile(r"^opt[A-Za-z0-9]{6,}$")


class V4CanonicalReleaseError(RuntimeError):
    """Raised when V4 data or live state fails a release invariant."""


def _text(value: Any) -> str:
    return str(value if value is not None else "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _stable_id(prefix: str, *parts: Any) -> str:
    raw = "\x1f".join(_text(part) for part in parts)
    return prefix + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _now() -> str:
    return _datetime.datetime.now(_datetime.timezone.utc).replace(microsecond=0).isoformat()


def _is_sqlite(connection: Any) -> bool:
    backend = _text(getattr(connection, "backend", "")).lower()
    if backend:
        return backend == "sqlite"
    return type(connection).__module__.lower().startswith("sqlite3")


def _execute(connection: Any, sql: str, params: Sequence[Any] = ()):
    """Execute qmark SQL through the project facade or DB-API SQLite.

    ``app.db.Connection`` owns qmark compilation for PostgreSQL.  Raw psycopg
    is not the production boundary, but adapting it here keeps maintenance
    use unsurprising without double-compiling facade SQL.
    """
    if not _is_sqlite(connection):
        backend = _text(getattr(connection, "backend", "")).lower()
        module = type(connection).__module__.lower()
        if ((module.startswith("psycopg") or backend == "postgresql")
                and not callable(getattr(connection, "_compile", None))):
            try:
                from db.sql import compile_qmark_to_postgres
                sql = compile_qmark_to_postgres(sql)
            except ImportError:
                sql = sql.replace("?", "%s")
    return connection.execute(sql, tuple(params or ()))


def _rows(cursor: Any) -> list[dict[str, Any]]:
    raw = cursor.fetchall()
    if not raw:
        return []
    first = raw[0]
    if isinstance(first, Mapping):
        return [dict(row) for row in raw]
    columns = [item[0] for item in (getattr(cursor, "description", None) or ())]
    return [dict(zip(columns, row)) for row in raw]


def _fetchall(connection: Any, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
    return _rows(_execute(connection, sql, params))


def _fetchone(connection: Any, sql: str, params: Sequence[Any] = ()) -> dict[str, Any] | None:
    cursor = _execute(connection, sql, params)
    row = cursor.fetchone()
    if row is None:
        return None
    if isinstance(row, Mapping):
        return dict(row)
    return dict(zip([item[0] for item in (getattr(cursor, "description", None) or ())], row))


def _commit(connection: Any) -> None:
    commit = getattr(connection, "commit", None)
    if callable(commit):
        commit()


def _rollback(connection: Any) -> None:
    rollback = getattr(connection, "rollback", None)
    if callable(rollback):
        rollback()


def _assert_identifier(value: str) -> str:
    value = _text(value)
    if not _IDENTIFIER.fullmatch(value):
        raise V4CanonicalReleaseError(f"invalid SQL identifier: {value!r}")
    return value


def _required_schema(connection: Any) -> None:
    """Fail closed before plan construction when a 0030 table is unavailable."""
    missing = []
    for table in _REQUIRED_TABLES:
        try:
            _execute(connection, f"SELECT 1 FROM {_assert_identifier(table)} WHERE 1=0")
        except Exception:
            missing.append(table)
    if missing:
        raise V4CanonicalReleaseError("REQUIRED_SCHEMA_MISSING:" + ",".join(missing))


def _normalized_name(value: Any) -> str:
    """The existing deterministic canonical-name normalization, never fuzzy."""
    value = public_contracts.normalize_text(value).casefold()
    value = re.sub(r"[\s\u3000]+", "", value)
    return re.sub(r"[\(\)（）【】\[\]、,，.。\u00b7\u30fb:：/\\\\_\-\u2014]+", "", value)


def _valid_public_employer(row: Mapping[str, Any] | None) -> bool:
    if not row:
        return False
    if _text(row.get("employer_status") or "ACTIVE").upper() != "ACTIVE":
        return False
    if _text(row.get("mapping_status") or "MAPPED").upper() != "MAPPED":
        return False
    name = _text(row.get("canonical_name"))
    result = public_contracts.validate_public_subject_name(name, field_type="canonical")
    return bool(public_contracts.is_resolved_public_subject(result)
                and not public_contracts.is_internal_identifier_like(name)
                and not _OPAQUE_OPT_CANONICAL.fullmatch(name))


def _manifest_without_hash(manifest: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in manifest.items() if key != "manifest_sha256"}


def _validate_manifest_hash(manifest: Mapping[str, Any]) -> str:
    expected = _text(manifest.get("manifest_sha256"))
    actual = _sha256_text(_canonical_json(_manifest_without_hash(manifest)))
    if not expected or expected != actual:
        raise V4CanonicalReleaseError("V4_MANIFEST_SHA256_MISMATCH")
    return actual


def _decision_snapshot(row: Mapping[str, Any]) -> dict[str, str]:
    """Preserve every supplied decision cell in a deterministic audited form."""
    if not isinstance(row, Mapping):
        raise V4CanonicalReleaseError("V4_DECISION_ROW_NOT_MAPPING")
    return {str(key): _text(value) for key, value in sorted(row.items(), key=lambda item: str(item[0]))}


def _validate_decisions(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    decisions = [_decision_snapshot(row) for row in rows]
    roots = [_text(row.get("stable_root_job_id")) for row in decisions]
    if len(decisions) != EXPECTED_ROOT_COUNT:
        raise V4CanonicalReleaseError("V4_DECISION_ROOT_COUNT_MISMATCH")
    if not all(roots) or len(set(roots)) != EXPECTED_ROOT_COUNT:
        raise V4CanonicalReleaseError("V4_DECISION_ROOTS_NOT_UNIQUE")
    if any(_text(row.get("semantic_status")) != "CONFIRMED" for row in decisions):
        raise V4CanonicalReleaseError("V4_DECISION_NOT_CONFIRMED")
    if any(_text(row.get("further_webgpt_review_required")).upper() != "NO" for row in decisions):
        raise V4CanonicalReleaseError("V4_FURTHER_REVIEW_REQUIRED")
    if any(_text(row.get("ready_after_write_gates")).upper()
           != "YES_AFTER_STANDARD_WRITE_GATES" for row in decisions):
        raise V4CanonicalReleaseError("V4_WRITE_GATE_NOT_ACKNOWLEDGED")
    actions = [_text(row.get("final_action")) for row in decisions]
    if any(action not in _ALLOWED_ACTIONS for action in actions):
        raise V4CanonicalReleaseError("V4_UNSUPPORTED_ACTION")
    if actions.count(CREATE_NEW_CANONICAL) != EXPECTED_CREATE_COUNT:
        raise V4CanonicalReleaseError("V4_CREATE_COUNT_MISMATCH")
    if actions.count(REPOINT_INTERNAL_TOKEN) != EXPECTED_REPOINT_COUNT:
        raise V4CanonicalReleaseError("V4_REPOINT_COUNT_MISMATCH")
    for row in decisions:
        required = (
            "stable_root_job_id", "final_canonical_name", "evidence_source",
            "source_id", "source_job_key", "source_record_key", "content_hash",
        )
        if any(not _text(row.get(field)) for field in required):
            raise V4CanonicalReleaseError("V4_DECISION_REQUIRED_FIELD_MISSING")
        # The authoritative BCG decision is anchored by JSON-LD, a source URL,
        # source-native lineage, and a content hash, but has no copied evidence
        # snippet.  Require at least one human-auditable evidence surface while
        # preserving the workbook verbatim; never invent text to satisfy the
        # release contract.
        if (not _text(row.get("employer_evidence_text"))
                and not _text(row.get("source_url"))):
            raise V4CanonicalReleaseError("V4_DECISION_EVIDENCE_ANCHOR_MISSING")
        name_result = public_contracts.validate_public_subject_name(
            row["final_canonical_name"], field_type="canonical")
        if not public_contracts.is_resolved_public_subject(name_result):
            raise V4CanonicalReleaseError("V4_CANONICAL_NAME_NOT_PUBLIC_SAFE")
        if row["final_action"] == CREATE_NEW_CANONICAL:
            if _text(row.get("reuse_canonical_id")) or _text(row.get("old_internal_token_canonical_id")):
                raise V4CanonicalReleaseError("V4_CREATE_CONTAINS_REPOINT_FIELDS")
        else:
            if (not _text(row.get("reuse_canonical_id"))
                    or not _text(row.get("old_internal_token_canonical_id"))):
                raise V4CanonicalReleaseError("V4_REPOINT_REQUIRED_FIELD_MISSING")
            if _text(row.get("reuse_canonical_id")) == _text(row.get("old_internal_token_canonical_id")):
                raise V4CanonicalReleaseError("V4_REPOINT_SOURCE_EQUALS_TARGET")
    return sorted(decisions, key=lambda row: row["stable_root_job_id"])


def build_v4_manifest(
        decision_rows: Sequence[Mapping[str, Any]], *,
        decision_sha256: str,
        original_sha256: str,
        expected_decision_sha256: str = EXPECTED_DECISION_SHA256,
        expected_original_sha256: str = EXPECTED_ORIGINAL_SHA256,
        ) -> dict[str, Any]:
    """Build an immutable, hash-addressed V4 decision manifest.

    The manifest deliberately has no generated-at timestamp: the same verified
    workbook must result in the same release identity on every dry run.
    """
    if _text(decision_sha256).lower() != _text(expected_decision_sha256).lower():
        raise V4CanonicalReleaseError("WEBGPT_V4_DECISION_SHA256_MISMATCH")
    if _text(original_sha256).lower() != _text(expected_original_sha256).lower():
        raise V4CanonicalReleaseError("WEBGPT_V4_ORIGINAL_SHA256_MISMATCH")
    decisions = _validate_decisions(decision_rows)
    batch_id = BATCH_PREFIX + "-" + _text(decision_sha256)[:12]
    manifest = {
        "contract_version": CONTRACT_VERSION,
        "review_batch_id": batch_id,
        "decision_sha256": _text(decision_sha256).lower(),
        "original_sha256": _text(original_sha256).lower(),
        "expected_root_count": EXPECTED_ROOT_COUNT,
        "expected_create_count": EXPECTED_CREATE_COUNT,
        "expected_repoint_count": EXPECTED_REPOINT_COUNT,
        "decision_rows": decisions,
    }
    manifest["manifest_sha256"] = _sha256_text(_canonical_json(manifest))
    return manifest


def _lookup_candidates(connection: Any, name: str) -> dict[str, list[dict[str, Any]]]:
    """Run only strict existing canonical/alias lookups; no fuzzy matching."""
    normalized_alias = store.company_key(name)
    canonical = _fetchall(connection, """
        SELECT employer_id,canonical_name,employer_status,mapping_status
          FROM employer_entities
         WHERE TRIM(canonical_name)=?
         ORDER BY employer_id
    """, (name,))
    alias = _fetchall(connection, """
        SELECT e.employer_id,e.canonical_name,e.employer_status,e.mapping_status,
               a.alias_id,a.alias_name,a.normalized_alias
          FROM employer_aliases a
          JOIN employer_entities e ON e.employer_id=a.employer_id
         WHERE a.mapping_status='VERIFIED' AND TRIM(a.alias_name)=?
         ORDER BY e.employer_id,a.alias_id
    """, (name,))
    normalized = _fetchall(connection, """
        SELECT e.employer_id,e.canonical_name,e.employer_status,e.mapping_status,
               a.alias_id,a.alias_name,a.normalized_alias
          FROM employer_aliases a
          JOIN employer_entities e ON e.employer_id=a.employer_id
         WHERE a.mapping_status='VERIFIED' AND a.normalized_alias=?
         ORDER BY e.employer_id,a.alias_id
    """, (normalized_alias,))
    # Do not allow a stale/malformed employer to count as a reusable target.
    result = {
        "canonical_exact": [row for row in canonical if _valid_public_employer(row)],
        "approved_alias_exact": [row for row in alias if _valid_public_employer(row)],
        "normalized_alias": [row for row in normalized if _valid_public_employer(row)],
    }
    return result


def _candidate_ids(lookup: Mapping[str, Sequence[Mapping[str, Any]]]) -> list[str]:
    return sorted({
        _text(row.get("employer_id"))
        for rows in lookup.values() for row in rows if _text(row.get("employer_id"))
    })


def _json_mapping(value: Any) -> dict[str, Any] | None:
    """Decode persisted source metadata without accepting a fabricated shape."""
    if isinstance(value, Mapping):
        return dict(value)
    try:
        decoded = json.loads(_text(value))
    except (TypeError, ValueError):
        return None
    return dict(decoded) if isinstance(decoded, Mapping) else None


def _active_occurrence(value: Any) -> bool:
    return value is True or value == 1 or _text(value).casefold() in {"1", "true", "t", "yes"}


def _lineage_for_decision(connection: Any, decision: Mapping[str, Any]) -> dict[str, Any]:
    """Recover all assignment lineage from production facts, never from GPT."""
    root = decision["stable_root_job_id"]
    identities = _fetchall(connection, """
        SELECT source_id,source_record_key,
               canonical_job_id AS identity_canonical_job_id,
               content_hash AS identity_content_hash,
               raw_json AS identity_raw_json
          FROM source_record_current_identities
         WHERE source_id=? AND source_record_key=?
         ORDER BY canonical_job_id,content_hash
    """, (decision["source_id"], decision["source_record_key"]))
    if len(identities) != 1:
        return {
            "status": "BLOCKED", "blocker": "SOURCE_IDENTITY_NOT_UNIQUE",
            "rows": identities,
        }
    identity = identities[0]
    if _text(identity.get("identity_canonical_job_id")) != root:
        return {
            "status": "BLOCKED", "blocker": "SOURCE_IDENTITY_ROOT_MISMATCH",
            "rows": identities,
        }

    # ``source_record_current_identities.content_hash`` is the current mutable
    # compatibility payload hash. The workbook is frozen against the imported
    # source row, whose immutable hash lives in ``job_source_records``.
    source_rows = _fetchall(connection, """
        SELECT source_id,job_id AS source_root_job_id,source_record_key,
               content_hash AS source_content_hash,raw_json AS source_raw_json,
               company AS source_company,position AS source_position,
               import_batch_id,source_row_number
          FROM job_source_records
         WHERE source_id=? AND source_record_key=?
           AND job_id=? AND content_hash=?
         ORDER BY job_id,content_hash
    """, (
        decision["source_id"], decision["source_record_key"], root,
        decision["content_hash"],
    ))
    if len(source_rows) != 1:
        return {
            "status": "BLOCKED", "blocker": "FROZEN_SOURCE_RECORD_NOT_UNIQUE",
            "rows": source_rows,
        }
    source = source_rows[0]
    required = (
        "source_id", "source_record_key", "identity_canonical_job_id",
        "identity_content_hash", "source_root_job_id", "source_content_hash",
        "source_company", "import_batch_id", "source_row_number",
    )
    combined = {**identity, **source}
    if any(not _text(combined.get(field)) for field in required):
        return {
            "status": "BLOCKED", "blocker": "SOURCE_LINEAGE_FIELD_MISSING",
            "rows": [combined],
        }

    raw_rows = _fetchall(connection, """
        SELECT r.raw_record_id,r.raw_company_name,
               s.source_record_id,s.canonical_job_id AS fusion_canonical_job_id,
               f.production_job_id AS fusion_root_job_id
          FROM raw_job_source_record r
          LEFT JOIN fusion_source_job_record s ON s.raw_record_id=r.raw_record_id
          LEFT JOIN fusion_canonical_jobs f ON f.canonical_job_id=s.canonical_job_id
         WHERE r.source_id=? AND COALESCE(r.batch_id,'')=COALESCE(?,'')
           AND r.row_number=?
         ORDER BY r.raw_record_id,s.source_record_id
    """, (
        decision["source_id"], source["import_batch_id"],
        source["source_row_number"],
    ))
    raw_ids = sorted({_text(row.get("raw_record_id")) for row in raw_rows
                      if _text(row.get("raw_record_id"))})
    if len(raw_ids) != 1:
        return {
            "status": "BLOCKED", "blocker": "RAW_SOURCE_LINEAGE_NOT_UNIQUE",
            "rows": raw_rows,
        }
    raw_id = raw_ids[0]
    raw_name = next(
        (_text(row.get("raw_company_name")) for row in raw_rows
         if _text(row.get("raw_record_id")) == raw_id
         and _text(row.get("raw_company_name"))),
        _text(source.get("source_company")),
    )
    fusion_rows = [
        row for row in raw_rows
        if _text(row.get("fusion_root_job_id")) == root
        and _text(row.get("source_record_id"))
        and _text(row.get("fusion_canonical_job_id"))
    ]
    fusion_keys = sorted({
        (_text(row["source_record_id"]), _text(row["fusion_canonical_job_id"]))
        for row in fusion_rows
    })
    if len(fusion_keys) > 1:
        return {
            "status": "BLOCKED", "blocker": "FUSION_SOURCE_LINEAGE_NOT_UNIQUE",
            "rows": fusion_rows,
        }
    source_record_id, fusion_canonical_job_id = fusion_keys[0] if fusion_keys else ("", "")

    # The workbook's source_job_key is an occurrence key, not a string we may
    # reconstruct from a title or provider convention.  Require the exact
    # production occurrence for this root and source, then verify the captured
    # source payload still yields the stored source-record identity.
    occurrences = _fetchall(connection, """
        SELECT source_id,source_job_key,job_id,active
          FROM job_source_occurrences
         WHERE source_id=? AND source_job_key=? AND job_id=?
         ORDER BY source_id,source_job_key
    """, (decision["source_id"], decision["source_job_key"], root))
    if len(occurrences) != 1:
        return {
            "status": "BLOCKED", "blocker": "SOURCE_JOB_KEY_NOT_CURRENT",
            "rows": [combined], "occurrences": occurrences,
        }
    if not _active_occurrence(occurrences[0].get("active")):
        return {
            "status": "BLOCKED", "blocker": "SOURCE_JOB_KEY_NOT_ACTIVE",
            "rows": [combined], "occurrences": occurrences,
        }
    raw_metadata = _json_mapping(identity.get("identity_raw_json"))
    if not raw_metadata:
        return {
            "status": "BLOCKED", "blocker": "SOURCE_LINEAGE_RAW_METADATA_MISSING",
            "rows": identities,
        }
    metadata_job_id = _text(raw_metadata.get("job_id"))
    if metadata_job_id and metadata_job_id != root:
        return {
            "status": "BLOCKED", "blocker": "SOURCE_METADATA_ROOT_MISMATCH",
            "rows": identities,
        }
    try:
        persisted_key = store.stable_source_record_key(identity["source_id"], raw_metadata)
    except Exception:
        return {
            "status": "BLOCKED", "blocker": "SOURCE_LINEAGE_RAW_METADATA_INVALID",
            "rows": identities,
        }
    if not persisted_key or persisted_key != _text(identity["source_record_key"]):
        return {
            "status": "BLOCKED", "blocker": "SOURCE_RECORD_KEY_METADATA_MISMATCH",
            "rows": identities,
        }
    return {
        "status": "READY",
        "lineage": {
            **combined,
            "decision_content_hash": decision["content_hash"],
            "identity_metadata_source_job_key": _text(raw_metadata.get("source_job_key")),
            "raw_record_id": raw_id,
            "raw_company_name": raw_name,
            "source_record_id": source_record_id or None,
            "fusion_canonical_job_id": fusion_canonical_job_id or None,
            "canonical_job_id": root,
            "root_job_id": root,
            "lineage_mode": "FUSION_LINKED" if fusion_keys else "COMPATIBILITY_SOURCE_RECORD",
        },
    }


def _current_assignments(connection: Any, root: str, fusion_canonical_job_id: str = "") -> list[dict[str, Any]]:
    explicit = _fetchall(connection, """
        SELECT 'JOB_SUBJECT_ASSIGNMENT' AS assignment_source,
               a.assignment_id,a.canonical_employer_id,a.job_display_subject,
               a.raw_source_name,a.raw_record_id,a.source_record_id,
               a.fusion_canonical_job_id,a.canonical_job_id,a.root_job_id,
               a.review_id,a.review_batch_id,a.assignment_status,a.idempotency_key,
               e.canonical_name,e.employer_status,e.mapping_status
          FROM job_subject_assignments a
          LEFT JOIN employer_entities e ON e.employer_id=a.canonical_employer_id
         WHERE a.assignment_status='CONFIRMED'
           AND (a.root_job_id=? OR a.canonical_job_id=?
                OR (?<>'' AND a.fusion_canonical_job_id=?))
         ORDER BY a.assignment_id
    """, (root, root, _text(fusion_canonical_job_id), _text(fusion_canonical_job_id)))
    if explicit:
        return explicit
    return _fetchall(connection, """
        SELECT 'FUSION_FALLBACK' AS assignment_source,
               ('fusion:' || f.canonical_job_id) AS assignment_id,
               f.canonical_employer_id,e.canonical_name AS job_display_subject,
               e.canonical_name AS raw_source_name,NULL AS raw_record_id,
               NULL AS source_record_id,f.canonical_job_id AS fusion_canonical_job_id,
               f.production_job_id AS canonical_job_id,
               f.production_job_id AS root_job_id,'' AS review_id,
               '' AS review_batch_id,'FALLBACK' AS assignment_status,
               ('fusion-fallback:' || f.canonical_job_id) AS idempotency_key,
               e.canonical_name,e.employer_status,e.mapping_status
          FROM fusion_canonical_jobs f
          LEFT JOIN employer_entities e ON e.employer_id=f.canonical_employer_id
         WHERE f.production_job_id=?
           AND TRIM(COALESCE(f.canonical_employer_id,''))<>''
         ORDER BY f.canonical_job_id
    """, (root,))


def _governance_conflicts(
        connection: Any, root: str, canonical_job_id: str, final_name: str,
        target_employer_id: str,
        ) -> list[dict[str, Any]]:
    rows = _fetchall(connection, """
        SELECT fact_id,subject_type,subject_id,field_name,normalized_value,
               display_value,status,decision,source_type,source_ref,evidence_hash,
               rule_version
          FROM governance_facts
         WHERE field_name='company_name' AND status='CONFIRMED'
           AND (
                (subject_type='job' AND (subject_id=? OR subject_id=?))
                OR (subject_type='company' AND subject_id=?)
           )
         ORDER BY fact_id
    """, (root, canonical_job_id, target_employer_id))
    expected = _normalized_name(final_name)
    conflicts = []
    for row in rows:
        value = _text(row.get("display_value") or row.get("normalized_value"))
        if value and _normalized_name(value) != expected:
            conflicts.append(row)
    return conflicts


def _assignment_precedence(
        assignments: Sequence[Mapping[str, Any]], target_id: str, old_id: str = "",
        ) -> dict[str, Any]:
    """Classify existing effective assignments without trusting opaque names."""
    valid_different = []
    valid_target = []
    invalid_existing = []
    invalid_old = []
    unexpected_invalid = []
    for row in assignments:
        employer_id = _text(row.get("canonical_employer_id"))
        if _valid_public_employer(row):
            if employer_id == target_id:
                valid_target.append(dict(row))
            else:
                valid_different.append(dict(row))
        else:
            invalid_existing.append(dict(row))
            if old_id and employer_id == old_id:
                invalid_old.append(dict(row))
            elif old_id:
                unexpected_invalid.append(dict(row))
    blockers = []
    if valid_different:
        blockers.append("VALID_EXISTING_CANONICAL_PRECEDENCE")
    if unexpected_invalid:
        blockers.append("UNEXPECTED_INVALID_EXISTING_ASSIGNMENT")
    if valid_target and invalid_old:
        blockers.append("MIXED_TARGET_AND_INVALID_ASSIGNMENTS")
    return {
        "valid_different": valid_different,
        "valid_target": valid_target,
        "invalid_existing": invalid_existing,
        "invalid_old": invalid_old,
        "unexpected_invalid": unexpected_invalid,
        "blockers": blockers,
    }


def _target_row(connection: Any, target_id: str) -> dict[str, Any] | None:
    return _fetchone(connection, """
        SELECT employer_id,canonical_name,entity_type,employer_status,mapping_status
          FROM employer_entities WHERE employer_id=?
    """, (target_id,))


def _plan_entry(connection: Any, decision: Mapping[str, Any]) -> dict[str, Any]:
    root = decision["stable_root_job_id"]
    entry: dict[str, Any] = {
        "root_job_id": root,
        "decision": dict(decision),
        "blockers": [],
        "warnings": [],
    }
    lineage_result = _lineage_for_decision(connection, decision)
    if lineage_result["status"] != "READY":
        entry["blockers"].append(lineage_result["blocker"])
        entry["lineage_rows"] = lineage_result.get("rows", [])
        entry["status"] = "BLOCKED"
        return entry
    lineage = lineage_result["lineage"]
    entry["lineage"] = lineage
    if lineage.get("lineage_mode") == "COMPATIBILITY_SOURCE_RECORD":
        entry["warnings"].append("FUSION_LINK_ABSENT_COMPATIBILITY_LINEAGE_USED")

    lookup = _lookup_candidates(connection, decision["final_canonical_name"])
    entry["lookup"] = lookup
    lookup_ids = _candidate_ids(lookup)
    action = decision["final_action"]
    target_id = ""
    entity_action = ""
    old_id = _text(decision.get("old_internal_token_canonical_id"))
    if action == CREATE_NEW_CANONICAL:
        if len(lookup_ids) > 1:
            entry["blockers"].append("AMBIGUOUS_CANONICAL_LOOKUP")
        elif len(lookup_ids) == 1:
            target_id = lookup_ids[0]
            entity_action = "REUSE_EXISTING_CANONICAL"
        else:
            target_id = store.company_key(decision["final_canonical_name"])
            collision = _target_row(connection, target_id)
            if collision and _normalized_name(collision.get("canonical_name")) != _normalized_name(
                    decision["final_canonical_name"]):
                entry["blockers"].append("CANONICAL_ID_COLLISION")
            elif collision:
                if not _valid_public_employer(collision):
                    entry["blockers"].append("CANONICAL_ID_COLLISION_INVALID_TARGET")
                else:
                    entity_action = "REUSE_EXISTING_CANONICAL"
            else:
                entity_action = "CREATE_NEW_CANONICAL"
    else:
        target_id = _text(decision.get("reuse_canonical_id"))
        target = _target_row(connection, target_id)
        if not _valid_public_employer(target):
            entry["blockers"].append("REPOINT_TARGET_NOT_VALID_CANONICAL")
        elif _normalized_name(target.get("canonical_name")) != _normalized_name(
                decision["final_canonical_name"]):
            entry["blockers"].append("REPOINT_TARGET_NAME_MISMATCH")
        entity_action = "REUSE_EXISTING_CANONICAL"
        old = _target_row(connection, old_id)
        if old is None:
            entry["blockers"].append("REPOINT_OLD_CANONICAL_NOT_FOUND")
        elif _valid_public_employer(old):
            entry["blockers"].append("REPOINT_OLD_CANONICAL_IS_VALID")

    entry["target_employer_id"] = target_id
    entry["entity_action"] = entity_action
    if not target_id:
        entry["blockers"].append("TARGET_CANONICAL_UNRESOLVED")
    assignments = _current_assignments(connection, root, lineage.get("fusion_canonical_job_id") or "")
    precedence = _assignment_precedence(assignments, target_id, old_id)
    entry["existing_assignments"] = assignments
    entry["precedence"] = precedence
    entry["blockers"].extend(precedence["blockers"])
    conflicts = _governance_conflicts(
        connection, root, lineage.get("fusion_canonical_job_id") or root,
        decision["final_canonical_name"],
        target_id)
    entry["governance_conflicts"] = conflicts
    if conflicts:
        entry["blockers"].append("CONFIRMED_GOVERNANCE_FACT_CONFLICT")

    entry["revoke_assignment_ids"] = [
        row["assignment_id"] for row in precedence["invalid_existing"]
        if row.get("assignment_source") == "JOB_SUBJECT_ASSIGNMENT"
    ]
    if any(row.get("assignment_source") == "FUSION_FALLBACK"
           for row in precedence["invalid_existing"]):
        entry["warnings"].append("INVALID_FUSION_FALLBACK_PRESERVED_AS_PROVENANCE")
    if action == REPOINT_INTERNAL_TOKEN:
        if not precedence["invalid_old"] and not precedence["valid_target"]:
            entry["blockers"].append("REPOINT_OLD_ASSIGNMENT_NOT_EFFECTIVE")
    if precedence["valid_target"] and not entry["revoke_assignment_ids"]:
        entry["resolution_action"] = "NOOP_ALREADY_RESOLVED"
    else:
        entry["resolution_action"] = "REPOINT_ROOT_TO_VERIFIED_CANONICAL"
    entry["blockers"] = sorted(set(entry["blockers"]))
    entry["status"] = "READY" if not entry["blockers"] else "BLOCKED"
    return entry


def build_release_plan(connection: Any, manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Build a current-state V4 plan without changing the database."""
    _validate_manifest_hash(manifest)
    _required_schema(connection)
    decisions = _validate_decisions(manifest.get("decision_rows") or [])
    if decisions != list(manifest.get("decision_rows") or []):
        # Re-ordering or discarded fields changes the immutable source of truth.
        raise V4CanonicalReleaseError("V4_MANIFEST_DECISION_CANONICALIZATION_MISMATCH")
    entries = [_plan_entry(connection, decision) for decision in decisions]
    blockers = sorted({blocker for entry in entries for blocker in entry["blockers"]})
    plan = {
        "contract_version": CONTRACT_VERSION,
        "review_batch_id": manifest["review_batch_id"],
        "manifest_sha256": manifest["manifest_sha256"],
        "entries": entries,
        "status": "READY" if not blockers else "BLOCKED",
        "blockers": blockers,
        "expected_creates": sum(
            1 for entry in entries if entry.get("entity_action") == "CREATE_NEW_CANONICAL"
        ),
        "expected_reuses": sum(
            1 for entry in entries if entry.get("entity_action") == "REUSE_EXISTING_CANONICAL"
        ),
        "expected_root_repoints": sum(
            1 for entry in entries
            if entry.get("resolution_action") == "REPOINT_ROOT_TO_VERIFIED_CANONICAL"
        ),
        "expected_assignment_revocations": sum(
            len(entry.get("revoke_assignment_ids") or []) for entry in entries
        ),
    }
    plan["plan_sha256"] = _sha256_text(_canonical_json(plan))
    return plan


def _validate_backup_manifest(backup_manifest: Mapping[str, Any] | None) -> dict[str, str]:
    if not isinstance(backup_manifest, Mapping):
        raise V4CanonicalReleaseError("PRE_WRITE_BACKUP_MANIFEST_REQUIRED")
    checks = {
        "path": bool(_text(backup_manifest.get("path"))),
        "sha256": bool(re.fullmatch(r"[0-9a-fA-F]{64}", _text(backup_manifest.get("sha256")))),
        "pg_dump_exit": int(backup_manifest.get("pg_dump_exit", -1)) == 0,
        "dump_exists": backup_manifest.get("dump_exists") is True,
        "dump_size_gt_0": backup_manifest.get("dump_size_gt_0") is True,
        "pg_restore_list": backup_manifest.get("pg_restore_list") is True,
        "toc_gt_0": backup_manifest.get("toc_gt_0") is True,
        "restore_proof": backup_manifest.get("restore_proof") is True,
    }
    failed = [name for name, passed in checks.items() if not passed]
    if failed:
        raise V4CanonicalReleaseError("PRE_WRITE_BACKUP_GATE_FAILED:" + ",".join(failed))
    return {"path": _text(backup_manifest["path"]), "sha256": _text(backup_manifest["sha256"]).lower()}


def _record_history(
        connection: Any, batch_id: str, table: str, record_key: str,
        operation: str, before: Mapping[str, Any], after: Mapping[str, Any], suffix: str,
        ) -> None:
    _execute(connection, """
        INSERT INTO company_organization_change_history(
             change_id,review_batch_id,table_name,record_key,operation,
             before_json,after_json,idempotency_key,created_at)
        VALUES(?,?,?,?,?,?,?,?,?)
    """, (
        _stable_id("chg_v4_", batch_id, table, record_key, suffix), batch_id,
        table, record_key, operation, _canonical_json(dict(before)),
        _canonical_json(dict(after)),
        _stable_id("hist_v4_", batch_id, table, record_key, suffix), _now(),
    ))


def _insert_batch(
        connection: Any, manifest: Mapping[str, Any], plan: Mapping[str, Any],
        approved_by: str, backup: Mapping[str, str],
        ) -> None:
    now = _now()
    _execute(connection, """
        INSERT INTO company_organization_review_batches(
             review_batch_id,batch_type,batch_status,input_manifest,input_manifest_sha256,
             expected_entity_count,expected_job_count,approved_by,approved_at,
             backup_path,backup_sha256,rollback_status,created_at,updated_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """, (
        manifest["review_batch_id"], BATCH_TYPE, "APPLYING",
        _canonical_json({
            "manifest": _manifest_without_hash(manifest),
            "manifest_sha256": manifest["manifest_sha256"],
            "plan_sha256": plan["plan_sha256"],
        }),
        manifest["manifest_sha256"], int(plan["expected_creates"]),
        len(plan["entries"]), _text(approved_by), now, backup["path"],
        backup["sha256"], "READY", now, now,
    ))


def _entity_after(entry: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "employer_id": entry["target_employer_id"],
        "canonical_name": entry["decision"]["final_canonical_name"],
        "entity_type": "OTHER",
        "employer_status": "ACTIVE",
        "mapping_status": "MAPPED",
    }


def _create_entity_and_alias(connection: Any, batch_id: str, entry: Mapping[str, Any]) -> int:
    after = _entity_after(entry)
    now = _now()
    _execute(connection, """
        INSERT INTO employer_entities(
             employer_id,canonical_name,entity_type,employer_status,mapping_status,
             created_at,updated_at)
        VALUES(?,?,?,?,?,?,?)
    """, (
        after["employer_id"], after["canonical_name"], after["entity_type"],
        after["employer_status"], after["mapping_status"], now, now,
    ))
    _record_history(connection, batch_id, "employer_entities", after["employer_id"],
                    "INSERT", {}, after, "create")
    alias = {
        "alias_id": _stable_id("alias_v4_", batch_id, after["employer_id"], after["canonical_name"]),
        "employer_id": after["employer_id"],
        "alias_name": after["canonical_name"],
        "alias_type": "CANONICAL_NAME",
        "normalized_alias": store.company_key(after["canonical_name"]),
        "confidence": 1.0,
        "evidence": _canonical_json({"contract_version": CONTRACT_VERSION, "batch_id": batch_id}),
        "mapping_status": "VERIFIED",
        "created_at": now,
    }
    _execute(connection, """
        INSERT INTO employer_aliases(
             alias_id,employer_id,alias_name,alias_type,normalized_alias,
             confidence,evidence,mapping_status,created_at)
        VALUES(?,?,?,?,?,?,?,?,?)
    """, tuple(alias.values()))
    _record_history(connection, batch_id, "employer_aliases", alias["alias_id"],
                    "INSERT", {}, alias, "canonical-alias")
    return 1


def _insert_evidence(connection: Any, batch_id: str, entry: Mapping[str, Any]) -> int:
    decision = entry["decision"]
    root = entry["root_job_id"]
    evidence = {
        "evidence_id": _stable_id("ev_v4_", batch_id, root, entry["target_employer_id"]),
        "company_key": entry["target_employer_id"],
        "field_name": "canonical_employer_resolution",
        "field_value": decision["final_canonical_name"],
        "source_type": "WEBGPT_V4_CONFIRMED_SOURCE_EVIDENCE",
        "source_ref": _canonical_json({
            "contract_version": CONTRACT_VERSION,
            "root_job_id": root,
            "source_id": decision["source_id"],
            "source_job_key": decision["source_job_key"],
            "source_record_key": decision["source_record_key"],
            "content_hash": decision["content_hash"],
            "evidence_source": decision["evidence_source"],
            "source_url": decision.get("source_url", ""),
            "evidence_text": decision["employer_evidence_text"],
        }),
        "confidence": 1.0,
        "verification_status": "MANUAL_CONFIRMED",
        "verified_at": _now(),
        "rule_version": CONTRACT_VERSION + ":" + root,
        "created_at": _now(),
    }
    _execute(connection, """
        INSERT INTO company_field_evidence(
             evidence_id,company_key,field_name,field_value,source_type,source_ref,
             confidence,verification_status,verified_at,rule_version,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?)
    """, tuple(evidence.values()))
    _record_history(connection, batch_id, "company_field_evidence", evidence["evidence_id"],
                    "INSERT", {}, evidence, "root-evidence")
    return 1


def _revoke_assignments(connection: Any, batch_id: str, entry: Mapping[str, Any]) -> int:
    changed = 0
    for assignment_id in entry.get("revoke_assignment_ids") or []:
        before = _fetchone(connection, "SELECT * FROM job_subject_assignments WHERE assignment_id=?", (assignment_id,))
        if not before or _text(before.get("assignment_status")) != "CONFIRMED":
            raise V4CanonicalReleaseError("REPOINT_ASSIGNMENT_CHANGED_DURING_APPLY")
        _execute(connection, """
            UPDATE job_subject_assignments SET assignment_status='REVOKED',updated_at=?
             WHERE assignment_id=? AND assignment_status='CONFIRMED'
        """, (_now(), assignment_id))
        after = dict(before)
        after["assignment_status"] = "REVOKED"
        after["updated_at"] = _now()
        _record_history(connection, batch_id, "job_subject_assignments", assignment_id,
                        "UPDATE", before, after, "revoke-invalid-precedence")
        changed += 1
    return changed


def _insert_assignment(connection: Any, batch_id: str, entry: Mapping[str, Any]) -> int:
    lineage = entry["lineage"]
    decision = entry["decision"]
    root = entry["root_job_id"]
    assignment = {
        "assignment_id": _stable_id("jsa_v4_", batch_id, root, entry["target_employer_id"]),
        "canonical_employer_id": entry["target_employer_id"],
        "recruiting_organization_id": None,
        "job_display_subject": decision["final_canonical_name"],
        "raw_source_name": lineage["raw_company_name"],
        "raw_record_id": lineage["raw_record_id"],
        "source_record_id": lineage["source_record_id"],
        "fusion_canonical_job_id": lineage.get("fusion_canonical_job_id"),
        "canonical_job_id": lineage["canonical_job_id"],
        "root_job_id": root,
        "review_id": "v4:" + root,
        "review_batch_id": batch_id,
        "assignment_status": "CONFIRMED",
        "idempotency_key": _stable_id("v4-root-resolution:", root, entry["target_employer_id"]),
        "created_at": _now(),
        "updated_at": _now(),
    }
    existing = _fetchone(connection, """
        SELECT assignment_id,canonical_employer_id,assignment_status,root_job_id
          FROM job_subject_assignments WHERE idempotency_key=?
    """, (assignment["idempotency_key"],))
    if existing:
        if (existing.get("canonical_employer_id") == assignment["canonical_employer_id"]
                and existing.get("assignment_status") == "CONFIRMED"
                and existing.get("root_job_id") == root):
            return 0
        raise V4CanonicalReleaseError("V4_ASSIGNMENT_IDEMPOTENCY_CONFLICT")
    _execute(connection, """
        INSERT INTO job_subject_assignments(
             assignment_id,canonical_employer_id,recruiting_organization_id,
             job_display_subject,raw_source_name,raw_record_id,source_record_id,
             fusion_canonical_job_id,canonical_job_id,root_job_id,review_id,
             review_batch_id,assignment_status,idempotency_key,created_at,updated_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """, tuple(assignment.values()))
    _record_history(connection, batch_id, "job_subject_assignments", assignment["assignment_id"],
                    "INSERT", {}, assignment, "verified-root-assignment")
    return 1


def _verify_postconditions(connection: Any, manifest: Mapping[str, Any], plan: Mapping[str, Any]) -> None:
    batch = _fetchone(connection, """
        SELECT batch_status,input_manifest_sha256 FROM company_organization_review_batches
         WHERE review_batch_id=?
    """, (manifest["review_batch_id"],))
    if not batch or batch["batch_status"] != "APPLIED" or batch["input_manifest_sha256"] != manifest["manifest_sha256"]:
        raise V4CanonicalReleaseError("V4_BATCH_POSTCONDITION_FAILED")
    for entry in plan["entries"]:
        target = _target_row(connection, entry["target_employer_id"])
        if not _valid_public_employer(target):
            raise V4CanonicalReleaseError("V4_TARGET_POSTCONDITION_FAILED")
        assignments = _current_assignments(
            connection, entry["root_job_id"],
            entry["lineage"].get("fusion_canonical_job_id") or "")
        ids = {row["canonical_employer_id"] for row in assignments}
        if ids != {entry["target_employer_id"]}:
            raise V4CanonicalReleaseError("V4_ROOT_ASSIGNMENT_POSTCONDITION_FAILED")
        evidence = _fetchone(connection, """
            SELECT evidence_id FROM company_field_evidence
             WHERE company_key=? AND field_name='canonical_employer_resolution'
               AND rule_version=?
        """, (entry["target_employer_id"], CONTRACT_VERSION + ":" + entry["root_job_id"]))
        if not evidence:
            raise V4CanonicalReleaseError("V4_EVIDENCE_POSTCONDITION_FAILED")


def apply_release_plan_in_transaction(
        connection: Any, manifest: Mapping[str, Any], plan: Mapping[str, Any], *,
        expected_plan_sha256: str, approved_by: str, backup_manifest: Mapping[str, Any],
        acquire_advisory_lock: bool = True,
        ) -> dict[str, Any]:
    """Apply V4 inside an already-open transaction without committing it.

    A production coordinator uses this with the canonical merge contract so
    creates, root repoints, and historical duplicate merges share one
    serializable transaction.  The caller owns the transaction boundary and
    must roll it back if this helper raises.
    """
    if not _text(approved_by):
        raise V4CanonicalReleaseError("V4_APPROVER_REQUIRED")
    _validate_manifest_hash(manifest)
    backup = _validate_backup_manifest(backup_manifest)
    if plan.get("status") != "READY":
        raise V4CanonicalReleaseError("V4_PLAN_NOT_READY")
    if _text(expected_plan_sha256) != _text(plan.get("plan_sha256")):
        raise V4CanonicalReleaseError("V4_EXPECTED_PLAN_SHA256_MISMATCH")
    if _text(plan.get("manifest_sha256")) != _text(manifest.get("manifest_sha256")):
        raise V4CanonicalReleaseError("V4_PLAN_MANIFEST_MISMATCH")

    if acquire_advisory_lock and not _is_sqlite(connection):
        _execute(connection, "SELECT pg_advisory_xact_lock(?)", (0x563443414E4F4E,))
    existing = _fetchone(connection, """
        SELECT review_batch_id,batch_status,input_manifest_sha256,backup_path,backup_sha256
          FROM company_organization_review_batches WHERE review_batch_id=?
    """, (manifest["review_batch_id"],))
    if existing:
        if (existing.get("batch_status") == "APPLIED"
                and existing.get("input_manifest_sha256") == manifest["manifest_sha256"]
                and existing.get("backup_path") == backup["path"]
                and existing.get("backup_sha256") == backup["sha256"]):
            _verify_postconditions(connection, manifest, plan)
            return {"mode": "IDEMPOTENT_NOOP", "batch_id": manifest["review_batch_id"]}
        raise V4CanonicalReleaseError("V4_BATCH_ALREADY_EXISTS_WITH_DIFFERENT_STATE")

    current = build_release_plan(connection, manifest)
    if current["status"] != "READY":
        raise V4CanonicalReleaseError("V4_RECHECK_PLAN_BLOCKED")
    if current["plan_sha256"] != expected_plan_sha256:
        raise V4CanonicalReleaseError("V4_RECHECK_PLAN_SHA256_DRIFT")
    _insert_batch(connection, manifest, current, approved_by, backup)
    counters = {"entities_created": 0, "aliases_created": 0, "evidence_created": 0,
                "assignments_created": 0, "assignments_revoked": 0}
    for entry in current["entries"]:
        if entry["entity_action"] == "CREATE_NEW_CANONICAL":
            counters["entities_created"] += _create_entity_and_alias(
                connection, manifest["review_batch_id"], entry)
            counters["aliases_created"] += 1
    for entry in current["entries"]:
        counters["evidence_created"] += _insert_evidence(
            connection, manifest["review_batch_id"], entry)
        counters["assignments_revoked"] += _revoke_assignments(
            connection, manifest["review_batch_id"], entry)
        if entry["resolution_action"] == "REPOINT_ROOT_TO_VERIFIED_CANONICAL":
            counters["assignments_created"] += _insert_assignment(
                connection, manifest["review_batch_id"], entry)
    _execute(connection, """
        UPDATE company_organization_review_batches
           SET batch_status='APPLIED',updated_at=? WHERE review_batch_id=?
    """, (_now(), manifest["review_batch_id"]))
    _verify_postconditions(connection, manifest, current)
    return {"mode": "APPLIED", "batch_id": manifest["review_batch_id"], **counters}


def apply_release_plan(
        connection: Any, manifest: Mapping[str, Any], plan: Mapping[str, Any], *,
        expected_plan_sha256: str, approved_by: str, backup_manifest: Mapping[str, Any],
        ) -> dict[str, Any]:
    """Apply one V4 release in its own serializable transaction.

    Multi-operation production releases should call
    :func:`apply_release_plan_in_transaction` from their shared transaction
    coordinator, together with the canonical-employer merge helper.
    """
    began = False
    try:
        if _is_sqlite(connection):
            _execute(connection, "BEGIN IMMEDIATE")
        else:
            _execute(connection, "BEGIN ISOLATION LEVEL SERIALIZABLE")
        began = True
        result = apply_release_plan_in_transaction(
            connection, manifest, plan, expected_plan_sha256=expected_plan_sha256,
            approved_by=approved_by, backup_manifest=backup_manifest,
            acquire_advisory_lock=True)
        _commit(connection)
        return result
    except Exception:
        if began:
            _rollback(connection)
        raise


__all__ = [
    "BATCH_PREFIX", "CONTRACT_VERSION", "CREATE_NEW_CANONICAL",
    "EXPECTED_DECISION_SHA256", "EXPECTED_ORIGINAL_SHA256", "REPOINT_INTERNAL_TOKEN",
    "V4CanonicalReleaseError", "apply_release_plan", "apply_release_plan_in_transaction",
    "build_release_plan", "build_v4_manifest",
]
