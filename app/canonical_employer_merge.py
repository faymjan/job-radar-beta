"""Fail-closed canonical-employer merge and foreign-key repoint contract.

Employer identities are referenced by more than the public job projection.  A
string-similarity decision must therefore never be implemented as ``DELETE``
or as a handful of ad-hoc updates.  This module builds a deterministic,
auditable plan first, checks all database foreign keys and unique-key
collisions, and only then permits an explicitly approved apply.

The module is deliberately backend-neutral at the application boundary: use
the project's ``app.db.Connection`` (or a DB-API SQLite connection in tests),
which accepts qmark parameters for both supported database engines.
"""

from __future__ import annotations

import copy
import datetime as _datetime
import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Mapping
from typing import Any


CONTRACT_VERSION = "canonical-employer-merge-v1"
MERGE_MODE = "CANONICAL_EMPLOYER_MERGE_DRY_RUN"
MERGE_DECISIONS = frozenset({"CONFIRMED", "MANUAL_CONFIRMED"})
RETIRED_EMPLOYER_STATUS = "MERGED"

# These are identity-bearing fields.  Scores, timestamps, and activity counts
# are intentionally excluded: they describe the record, not legal identity.
IDENTITY_FIELDS = (
    "canonical_name",
    "english_name",
    "official_domain",
    "entity_type",
    "ownership_type",
    "parent_employer_id",
    "industry",
    "country",
    "province",
    "city",
    "enterprise_nature",
)

# Non-FK columns which may contain an employer ID.  These are audited rather
# than silently rewritten.  Raw/source names are intentionally not included.
NON_FK_ID_COLUMNS = frozenset({
    "employer_id",
    "source_employer_id",
    "target_employer_id",
    "canonical_employer_id",
    "company_key",
    "employer_entity_id",
    "subject_id",
})
AUDIT_PRESERVE_NON_FK = frozenset({
    ("employer_merge_evidence", "source_employer_id"),
    ("employer_merge_evidence", "target_employer_id"),
})
GOVERNANCE_SUBJECT_REFS = frozenset({
    ("governance_facts", "subject_id"),
})
AUDIT_TABLE = "employer_merge_evidence"
AUDIT_COLUMNS = frozenset({
    "evidence_id",
    "source_employer_id",
    "target_employer_id",
    "confidence",
    "evidence",
    "decision",
    "reviewed_by",
    "reviewed_at",
    "created_at",
})

_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")


class MergeContractError(RuntimeError):
    """Raised when a merge plan or apply would violate the contract."""


def _text(value: Any) -> str:
    return str(value if value is not None else "").strip()


def _now() -> str:
    return _datetime.datetime.now(_datetime.timezone.utc).isoformat()


def quote_identifier(value: str) -> str:
    """Quote a database identifier after validating its shape.

    Identifiers originate from catalog introspection, never from a user input
    row.  Validation still matters because a malformed catalog response must
    fail closed rather than become SQL text.
    """
    value = _text(value)
    if not _IDENTIFIER_RE.fullmatch(value):
        raise MergeContractError(f"invalid SQL identifier: {value!r}")
    return '"' + value.replace('"', '""') + '"'


def _is_sqlite(connection) -> bool:
    backend = _text(getattr(connection, "backend", "")).lower()
    if backend:
        return backend == "sqlite"
    module = type(connection).__module__.lower()
    return module.startswith("sqlite3") or module.startswith("apsw")


def _execute(connection, sql: str, params=()):
    """Execute qmark SQL through either the app facade or a DB-API handle."""
    # ``app.db.Connection`` compiles qmarks for psycopg.  A raw psycopg handle
    # is not the supported application boundary, but adapting it here makes
    # the helper less surprising in maintenance scripts and tests.
    if not _is_sqlite(connection):
        backend = _text(getattr(connection, "backend", "")).lower()
        module = type(connection).__module__.lower()
        if backend == "postgresql" or module.startswith("psycopg"):
            try:
                from db.sql import compile_qmark_to_postgres
                sql = compile_qmark_to_postgres(sql)
            except ImportError:
                sql = sql.replace("?", "%s")
    return connection.execute(sql, tuple(params or ()))


def _rows(cursor) -> list[dict[str, Any]]:
    raw = cursor.fetchall()
    if not raw:
        return []
    first = raw[0]
    if isinstance(first, Mapping):
        return [dict(row) for row in raw]
    description = getattr(cursor, "description", None) or ()
    columns = [item[0] for item in description]
    return [dict(zip(columns, row)) for row in raw]


def _fetchall(connection, sql: str, params=()) -> list[dict[str, Any]]:
    return _rows(_execute(connection, sql, params))


def _fetchone(connection, sql: str, params=()) -> dict[str, Any] | None:
    cursor = _execute(connection, sql, params)
    row = cursor.fetchone()
    if row is None:
        return None
    if isinstance(row, Mapping):
        return dict(row)
    description = getattr(cursor, "description", None) or ()
    return dict(zip((item[0] for item in description), row))


def _rowcount(cursor) -> int:
    try:
        count = int(cursor.rowcount)
    except (AttributeError, TypeError, ValueError):
        return 0
    return max(count, 0)


def _table_names(connection) -> list[str]:
    if _is_sqlite(connection):
        rows = _fetchall(
            connection,
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name",
        )
        return [_text(row.get("name")) for row in rows if _text(row.get("name"))]
    rows = _fetchall(
        connection,
        "SELECT table_name AS name FROM information_schema.tables "
        "WHERE table_schema='public' AND table_type='BASE TABLE' ORDER BY table_name",
    )
    return [_text(row.get("name")) for row in rows if _text(row.get("name"))]


def _table_columns(connection, table: str) -> list[str]:
    quote_identifier(table)
    if _is_sqlite(connection):
        rows = _fetchall(connection, f"PRAGMA table_info({quote_identifier(table)})")
        return [_text(row.get("name")) for row in rows if _text(row.get("name"))]
    rows = _fetchall(
        connection,
        "SELECT column_name AS name FROM information_schema.columns "
        "WHERE table_schema='public' AND table_name=? ORDER BY ordinal_position",
        (table,),
    )
    return [_text(row.get("name")) for row in rows if _text(row.get("name"))]


def _foreign_key_refs(connection) -> list[dict[str, Any]]:
    """Return single-column FKs which reference employer_entities."""
    if _is_sqlite(connection):
        refs: list[dict[str, Any]] = []
        for table in _table_names(connection):
            if table == AUDIT_TABLE:
                # Audit links are intentionally immutable.  The source row is
                # retained, so these references remain valid and must not be
                # rewritten to the target identity.
                continue
            rows = _fetchall(
                connection, f"PRAGMA foreign_key_list({quote_identifier(table)})"
            )
            grouped: dict[int, list[dict[str, Any]]] = defaultdict(list)
            for row in rows:
                if _text(row.get("table")) == "employer_entities":
                    grouped[int(row.get("id") or 0)].append(row)
            for constraint_id, group in grouped.items():
                group.sort(key=lambda row: int(row.get("seq") or 0))
                if len(group) != 1:
                    refs.append({
                        "table": table,
                        "column": _text(group[0].get("from")),
                        "ref_column": _text(group[0].get("to")) or "employer_id",
                        "constraint": f"{table}_fk_{constraint_id}",
                        "composite": True,
                        "columns": [_text(item.get("from")) for item in group],
                    })
                    continue
                row = group[0]
                refs.append({
                    "table": table,
                    "column": _text(row.get("from")),
                    "ref_column": _text(row.get("to")) or "employer_id",
                    "constraint": f"{table}_fk_{constraint_id}",
                    "composite": False,
                    "columns": [_text(row.get("from"))],
                })
        return sorted(refs, key=lambda row: (row["table"], row["column"]))

    rows = _fetchall(
        connection,
        """
        SELECT tc.constraint_name, tc.table_name, kcu.column_name,
               ccu.table_name AS foreign_table_name,
               ccu.column_name AS foreign_column_name,
               kcu.ordinal_position
          FROM information_schema.table_constraints tc
          JOIN information_schema.key_column_usage kcu
            ON kcu.constraint_schema=tc.constraint_schema
           AND kcu.constraint_name=tc.constraint_name
           AND kcu.table_name=tc.table_name
          JOIN information_schema.constraint_column_usage ccu
            ON ccu.constraint_schema=tc.constraint_schema
           AND ccu.constraint_name=tc.constraint_name
         WHERE tc.constraint_schema='public'
           AND tc.constraint_type='FOREIGN KEY'
           AND ccu.table_schema='public'
           AND ccu.table_name='employer_entities'
         ORDER BY tc.table_name,tc.constraint_name,kcu.ordinal_position
        """,
    )
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[(_text(row.get("table_name")), _text(row.get("constraint_name")))].append(row)
    refs = []
    for (table, constraint), group in sorted(grouped.items()):
        if table == AUDIT_TABLE:
            continue
        group.sort(key=lambda row: int(row.get("ordinal_position") or 0))
        refs.append({
            "table": table,
            "column": _text(group[0].get("column_name")),
            "ref_column": _text(group[0].get("foreign_column_name")) or "employer_id",
            "constraint": constraint,
            "composite": len(group) != 1,
            "columns": [_text(item.get("column_name")) for item in group],
        })
    return refs


def _unique_constraints(connection, table: str) -> list[dict[str, Any]]:
    """Return primary/unique key column sets for a table."""
    if _is_sqlite(connection):
        result = []
        for row in _fetchall(connection, f"PRAGMA index_list({quote_identifier(table)})"):
            if not int(row.get("unique") or 0) and _text(row.get("origin")) != "pk":
                continue
            index = _text(row.get("name"))
            if not index:
                continue
            info = _fetchall(connection, f"PRAGMA index_info({quote_identifier(index)})")
            columns = [
                _text(item.get("name")) for item in sorted(
                    info, key=lambda item: int(item.get("seqno") or 0)
                ) if _text(item.get("name"))
            ]
            if columns:
                result.append({
                    "name": index,
                    "columns": columns,
                    "kind": "PRIMARY_KEY" if _text(row.get("origin")) == "pk" else "UNIQUE",
                })
        return result
    rows = _fetchall(
        connection,
        """
        SELECT tc.constraint_name, tc.constraint_type, kcu.column_name,
               kcu.ordinal_position
          FROM information_schema.table_constraints tc
          JOIN information_schema.key_column_usage kcu
            ON kcu.constraint_schema=tc.constraint_schema
           AND kcu.constraint_name=tc.constraint_name
           AND kcu.table_name=tc.table_name
         WHERE tc.constraint_schema='public'
           AND tc.table_name=?
           AND tc.constraint_type IN ('PRIMARY KEY','UNIQUE')
         ORDER BY tc.constraint_name,kcu.ordinal_position
        """,
        (table,),
    )
    grouped: dict[str, dict[str, Any]] = {}
    for row in rows:
        name = _text(row.get("constraint_name"))
        grouped.setdefault(name, {
            "name": name,
            "columns": [],
            "kind": _text(row.get("constraint_type")),
        })["columns"].append(_text(row.get("column_name")))
    return list(grouped.values())


def _employer_row(connection, employer_id: str) -> dict[str, Any] | None:
    return _fetchone(
        connection,
        "SELECT * FROM employer_entities WHERE employer_id=?",
        (employer_id,),
    )


def identity_differences(source: Mapping[str, Any], target: Mapping[str, Any]) -> dict[str, list[Any]]:
    """Return persisted identity fields that differ between two entities."""
    differences: dict[str, list[Any]] = {}
    for field in IDENTITY_FIELDS:
        source_value = source.get(field)
        target_value = target.get(field)
        if _text(source_value) != _text(target_value):
            differences[field] = [source_value, target_value]
    return differences


def _reference_counts(connection, ref: Mapping[str, Any], source_id: str, target_id: str) -> dict[str, Any]:
    table = quote_identifier(_text(ref["table"]))
    column = quote_identifier(_text(ref["column"]))
    source = _fetchone(
        connection, f"SELECT COUNT(*) AS count FROM {table} WHERE {column}=?", (source_id,)
    )
    target = _fetchone(
        connection, f"SELECT COUNT(*) AS count FROM {table} WHERE {column}=?", (target_id,)
    )
    return {
        "table": _text(ref["table"]),
        "column": _text(ref["column"]),
        "ref_column": _text(ref.get("ref_column")) or "employer_id",
        "constraint": _text(ref.get("constraint")),
        "composite": bool(ref.get("composite")),
        "source_count": int((source or {}).get("count") or 0),
        "target_count": int((target or {}).get("count") or 0),
    }


def _unique_collisions(connection, ref: Mapping[str, Any], source_id: str, target_id: str) -> list[dict[str, Any]]:
    if bool(ref.get("composite")):
        return [{"code": "UNSUPPORTED_COMPOSITE_FOREIGN_KEY"}]
    collisions = []
    table_name = _text(ref["table"])
    column_name = _text(ref["column"])
    table = quote_identifier(table_name)
    for constraint in _unique_constraints(connection, table_name):
        columns = [_text(item) for item in constraint.get("columns", [])]
        if column_name not in columns:
            continue
        quoted_columns = ",".join(quote_identifier(item) for item in columns)
        rows = _fetchall(
            connection,
            f"SELECT {quoted_columns} FROM {table} WHERE {quote_identifier(column_name)} IN (?,?)",
            (source_id, target_id),
        )
        seen: dict[tuple[Any, ...], list[str]] = defaultdict(list)
        for row in rows:
            values = [row.get(column) for column in columns]
            origin = "source" if values[columns.index(column_name)] == source_id else "target"
            values[columns.index(column_name)] = target_id
            seen[tuple(values)].append(origin)
        for key, origins in seen.items():
            if len(origins) > 1:
                collisions.append({
                    "constraint": _text(constraint.get("name")),
                    "kind": _text(constraint.get("kind")),
                    "columns": columns,
                    "origins": origins,
                    "key": [_json_safe(value) for value in key],
                })
    return collisions


def _non_fk_references(connection, fk_refs: list[Mapping[str, Any]], source_id: str) -> list[dict[str, Any]]:
    fk_pairs = {(_text(ref["table"]), _text(ref["column"])) for ref in fk_refs}
    result = []
    for table in _table_names(connection):
        for column in _table_columns(connection, table):
            # The source entity's own primary key is the identity being
            # retired, not an external reference to rewrite.  It must remain
            # intact so merge evidence and historical joins can retain the
            # source row for audit.
            if table == "employer_entities" and column == "employer_id":
                continue
            if column not in NON_FK_ID_COLUMNS or (table, column) in fk_pairs:
                continue
            # ``employer_merge_evidence`` is the immutable audit trail; it is
            # intentionally preserved, not rewritten.
            count_row = _fetchone(
                connection,
                f"SELECT COUNT(*) AS count FROM {quote_identifier(table)} "
                f"WHERE {quote_identifier(column)}=?",
                (source_id,),
            )
            count = int((count_row or {}).get("count") or 0)
            if not count:
                continue
            if (table, column) in AUDIT_PRESERVE_NON_FK:
                classification = "AUDIT_PRESERVE"
            elif (table, column) in GOVERNANCE_SUBJECT_REFS:
                classification = "GOVERNANCE_SUBJECT_REQUIRES_POLICY"
            else:
                classification = "NON_FK_REFERENCE_REQUIRES_POLICY"
            result.append({
                "table": table,
                "column": column,
                "source_count": count,
                "classification": classification,
            })
    return result


def _json_safe(value: Any) -> Any:
    try:
        json.dumps(value)
        return value
    except (TypeError, ValueError):
        return str(value)


def _hash_payload(plan: Mapping[str, Any]) -> dict[str, Any]:
    payload = copy.deepcopy(dict(plan))
    payload.pop("plan_sha256", None)
    return payload


def plan_sha256(plan: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        _hash_payload(plan), ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _evidence_is_confirmed(evidence: Mapping[str, Any] | None) -> tuple[bool, list[str]]:
    evidence = evidence if isinstance(evidence, Mapping) else {}
    blockers = []
    decision = _text(evidence.get("decision")).upper()
    if decision not in MERGE_DECISIONS:
        blockers.append("MERGE_DECISION_NOT_CONFIRMED")
    basis = _text(evidence.get("canonical_equivalence_basis"))
    if not basis:
        blockers.append("MERGE_EVIDENCE_REQUIRED")
    return not blockers, blockers


def build_merge_plan(
    connection,
    source_employer_id: str,
    target_employer_id: str,
    *,
    evidence: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a deterministic, side-effect-free merge/repoint plan.

    ``source_employer_id`` is the duplicate being retired and
    ``target_employer_id`` is the canonical identity to retain.  No DML is
    executed.  A plan is ``READY`` only when all checks pass; callers should
    persist the returned plan and require its SHA at apply time.
    """
    source_id = _text(source_employer_id)
    target_id = _text(target_employer_id)
    supplied_evidence = dict(evidence or {})
    blockers: list[str] = []
    warnings: list[str] = []
    if not source_id or not target_id:
        blockers.append("EMPLOYER_ID_REQUIRED")
    elif source_id == target_id:
        blockers.append("SOURCE_TARGET_MUST_DIFFER")
    source = _employer_row(connection, source_id) if source_id else None
    target = _employer_row(connection, target_id) if target_id else None
    if source is None:
        blockers.append("SOURCE_EMPLOYER_NOT_FOUND")
    if target is None:
        blockers.append("TARGET_EMPLOYER_NOT_FOUND")
    differences = identity_differences(source or {}, target or {}) if source and target else {}
    if differences and not bool(supplied_evidence.get("identity_equivalence_confirmed")):
        blockers.append("IDENTITY_METADATA_DIFFERENCE")
    evidence_ok, evidence_blockers = _evidence_is_confirmed(supplied_evidence)
    if not evidence_ok:
        blockers.extend(evidence_blockers)
    if source and _text(source.get("employer_status")).upper() == RETIRED_EMPLOYER_STATUS:
        blockers.append("SOURCE_ALREADY_MERGED")
    if target and _text(target.get("employer_status")).upper() != "ACTIVE":
        blockers.append("TARGET_NOT_ACTIVE")

    # Applying a merge must always leave an immutable, queryable audit record.
    # Fail during planning when a legacy/partial schema cannot provide that
    # guarantee, rather than discovering it after FK updates have started.
    tables = set(_table_names(connection))
    if AUDIT_TABLE not in tables:
        blockers.append("MERGE_EVIDENCE_TABLE_REQUIRED")
    else:
        missing_audit_columns = AUDIT_COLUMNS.difference(
            set(_table_columns(connection, AUDIT_TABLE))
        )
        if missing_audit_columns:
            blockers.append("MERGE_EVIDENCE_SCHEMA_INCOMPLETE")

    fk_refs = _foreign_key_refs(connection) if source and target else []
    references = []
    for ref in fk_refs:
        detail = _reference_counts(connection, ref, source_id, target_id)
        detail["unique_collisions"] = _unique_collisions(connection, ref, source_id, target_id)
        if _text(ref.get("ref_column")) != "employer_id":
            blockers.append("UNSUPPORTED_FOREIGN_KEY_TARGET")
        if detail["composite"]:
            blockers.append("UNSUPPORTED_COMPOSITE_FOREIGN_KEY")
        if detail["unique_collisions"]:
            blockers.append("REFERENCES_REQUIRE_REPOINT")
        references.append(detail)
    non_fk = _non_fk_references(connection, fk_refs, source_id) if source and target else []
    preserved_non_fk = [row for row in non_fk if row["classification"] == "AUDIT_PRESERVE"]
    actionable_non_fk = [row for row in non_fk if row["classification"] != "AUDIT_PRESERVE"]
    if actionable_non_fk:
        blockers.append("NON_FK_REFERENCE_REQUIRES_POLICY")
    if any(row["classification"] == "GOVERNANCE_SUBJECT_REQUIRES_POLICY" for row in actionable_non_fk):
        blockers.append("GOVERNANCE_SUBJECT_REPOINT_REQUIRES_POLICY")

    # A parent-child cycle would be created if the target is currently below
    # the source in the entity hierarchy.  Do not attempt to infer hierarchy.
    if source and target:
        parent = _text(target.get("parent_employer_id"))
        seen = set()
        while parent and parent not in seen:
            if parent == source_id:
                blockers.append("PARENT_HIERARCHY_CYCLE")
                break
            seen.add(parent)
            parent_row = _employer_row(connection, parent)
            parent = _text(parent_row.get("parent_employer_id")) if parent_row else ""

    if differences and supplied_evidence.get("identity_equivalence_confirmed"):
        warnings.append("IDENTITY_METADATA_DIFFERENCE_EXPLICITLY_REVIEWED")
    planned_repoints = sum(int(row.get("source_count") or 0) for row in references)
    plan: dict[str, Any] = {
        "contract_version": CONTRACT_VERSION,
        "mode": MERGE_MODE,
        "source_employer_id": source_id,
        "target_employer_id": target_id,
        "source_snapshot": {field: _json_safe((source or {}).get(field)) for field in IDENTITY_FIELDS + ("employer_status", "mapping_status", "updated_at")},
        "target_snapshot": {field: _json_safe((target or {}).get(field)) for field in IDENTITY_FIELDS + ("employer_status", "mapping_status", "updated_at")},
        "identity_field_differences": {field: [_json_safe(item[0]), _json_safe(item[1])] for field, item in differences.items()},
        "evidence": supplied_evidence,
        "foreign_key_references": references,
        "non_fk_references": non_fk,
        "preserved_non_fk_references": preserved_non_fk,
        "planned_repoints": planned_repoints,
        "planned_source_retirement": bool(source is not None),
        "warnings": sorted(set(warnings)),
        "blockers": sorted(set(blockers)),
        "database_write_count": 0,
    }
    plan["status"] = "BLOCKED" if plan["blockers"] else "READY"
    plan["plan_sha256"] = plan_sha256(plan)
    return plan


def _begin(connection) -> None:
    begin = getattr(connection, "begin", None)
    if callable(begin):
        begin()
    else:
        connection.execute("BEGIN")


def _rollback(connection) -> None:
    rollback = getattr(connection, "rollback", None)
    if callable(rollback):
        rollback()


def _commit(connection) -> None:
    commit = getattr(connection, "commit", None)
    if callable(commit):
        commit()


def _advisory_lock(connection) -> None:
    lock = getattr(connection, "advisory_xact_lock", None)
    if callable(lock):
        lock(CONTRACT_VERSION, "employer-entity")
        return
    if not _is_sqlite(connection):
        _execute(connection, "SELECT pg_advisory_xact_lock(hashtextextended(?,0))", (CONTRACT_VERSION,))


def apply_merge_plan(
    connection,
    plan: Mapping[str, Any],
    *,
    expected_plan_sha256: str,
    approved_by: str,
) -> dict[str, Any]:
    """Apply a previously validated plan, or raise without committing.

    The source row is retained and marked ``MERGED``.  This preserves the old
    identity and its raw/audit references; the canonical target becomes the
    only active identity used by canonical foreign keys.
    """
    expected = _text(expected_plan_sha256)
    approver = _text(approved_by)
    if not approver:
        raise MergeContractError("approved_by is required")
    payload = dict(plan)
    if payload.get("status") != "READY" or payload.get("blockers"):
        raise MergeContractError("blocked merge plan cannot be applied")
    actual_sha = plan_sha256(payload)
    if not expected or actual_sha != expected:
        raise MergeContractError("validated merge plan SHA is required")
    if _text(payload.get("contract_version")) != CONTRACT_VERSION:
        raise MergeContractError("unsupported merge contract version")
    evidence = payload.get("evidence") if isinstance(payload.get("evidence"), Mapping) else {}
    evidence_ok, evidence_blockers = _evidence_is_confirmed(evidence)
    if not evidence_ok:
        raise MergeContractError("merge evidence is not confirmed: " + ",".join(evidence_blockers))

    source_id = _text(payload.get("source_employer_id"))
    target_id = _text(payload.get("target_employer_id"))
    _begin(connection)
    writes = 0
    try:
        _advisory_lock(connection)
        # Rebuild against the current transaction snapshot.  This catches
        # changed identities, newly-created target rows, and new collisions.
        fresh = build_merge_plan(connection, source_id, target_id, evidence=evidence)
        if fresh["plan_sha256"] != actual_sha:
            raise MergeContractError("merge plan drifted since dry-run")
        if fresh["blockers"]:
            raise MergeContractError("merge plan is no longer ready")

        for ref in fresh["foreign_key_references"]:
            count = int(ref.get("source_count") or 0)
            if not count:
                continue
            table = quote_identifier(_text(ref["table"]))
            column = quote_identifier(_text(ref["column"]))
            writes += _rowcount(_execute(
                connection,
                f"UPDATE {table} SET {column}=? WHERE {column}=?",
                (target_id, source_id),
            ))

        now = _now()
        writes += _rowcount(_execute(
            connection,
            "UPDATE employer_entities SET employer_status=?,mapping_status=?,updated_at=? "
            "WHERE employer_id=? AND employer_status<>?",
            (RETIRED_EMPLOYER_STATUS, RETIRED_EMPLOYER_STATUS, now, source_id, RETIRED_EMPLOYER_STATUS),
        ))

        evidence_id = "merge_" + hashlib.sha256(
            (source_id + "\0" + target_id + "\0" + actual_sha).encode("utf-8")
        ).hexdigest()[:24]
        evidence_payload = {
            "contract_version": CONTRACT_VERSION,
            "plan_sha256": actual_sha,
            "approved_by": approver,
            "decision_evidence": dict(evidence),
        }
        existing = _fetchone(
            connection,
            "SELECT evidence_id FROM employer_merge_evidence WHERE evidence_id=?",
            (evidence_id,),
        )
        if existing is None:
            writes += _rowcount(_execute(
                connection,
                "INSERT INTO employer_merge_evidence("
                "evidence_id,source_employer_id,target_employer_id,confidence,evidence,"
                "decision,reviewed_by,reviewed_at,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    evidence_id, source_id, target_id,
                    float(evidence.get("confidence", 1.0) or 0),
                    json.dumps(evidence_payload, ensure_ascii=False, sort_keys=True),
                    _text(evidence.get("decision")).upper(), approver, now, now,
                ),
            ))

        # Postconditions are checked before commit.  A failure rolls back all
        # repoints and leaves the production database untouched.
        for ref in fresh["foreign_key_references"]:
            remaining = _fetchone(
                connection,
                f"SELECT COUNT(*) AS count FROM {quote_identifier(_text(ref['table']))} "
                f"WHERE {quote_identifier(_text(ref['column']))}=?",
                (source_id,),
            )
            if int((remaining or {}).get("count") or 0):
                raise MergeContractError("source foreign-key references remain")
        retired = _fetchone(
            connection,
            "SELECT employer_status,mapping_status FROM employer_entities WHERE employer_id=?",
            (source_id,),
        )
        if not retired or _text(retired.get("employer_status")).upper() != RETIRED_EMPLOYER_STATUS:
            raise MergeContractError("source employer was not retired")
        _commit(connection)
        return {
            "contract_version": CONTRACT_VERSION,
            "mode": "CANONICAL_EMPLOYER_MERGE_APPLY",
            "status": "APPLIED",
            "source_employer_id": source_id,
            "target_employer_id": target_id,
            "evidence_id": evidence_id,
            "plan_sha256": actual_sha,
            "planned_repoints": fresh["planned_repoints"],
            "actual_writes": writes,
            "database_write_count": writes,
            "source_retained": True,
            "source_status": RETIRED_EMPLOYER_STATUS,
        }
    except Exception:
        _rollback(connection)
        raise


# Explicit aliases make the contract discoverable to maintenance scripts while
# retaining the descriptive function names used by the application.
plan_canonical_employer_merge = build_merge_plan
apply_canonical_employer_merge = apply_merge_plan


__all__ = [
    "CONTRACT_VERSION",
    "IDENTITY_FIELDS",
    "MergeContractError",
    "apply_canonical_employer_merge",
    "apply_merge_plan",
    "build_merge_plan",
    "identity_differences",
    "plan_canonical_employer_merge",
    "plan_sha256",
    "quote_identifier",
]
