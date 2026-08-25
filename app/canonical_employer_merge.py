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
REFERENCE_POLICY_VERSION = "canonical-employer-reference-policy-v1"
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

# Employer references are not interchangeable just because they are foreign
# keys.  Derived projections and append-only history need their own handling;
# otherwise a generic UPDATE either loses a derived row or rewrites historical
# subject identity.  The policy is intentionally data-independent and applies
# to every merge plan (including future tables which follow these conventions).
REFERENCE_POLICY_CLASSES = frozenset({
    "FOREIGN_KEY_REPOINT",
    "DERIVED_SINGLETON",
    "IMMUTABLE_HISTORY",
    "ALIAS_REPOINT",
})
IMMUTABLE_HISTORY_SUFFIXES = ("_audit", "_history")
REFERENCE_POLICY_OVERRIDES = {
    ("company_public_summaries", "company_key"): {
        "class": "DERIVED_SINGLETON",
        "action": "PRESERVE_TARGET_REBUILD",
        "description": "preserve both source/target summaries when both exist; rebuild target from canonical facts",
    },
    ("employer_aliases", "employer_id"): {
        "class": "ALIAS_REPOINT",
        "action": "REPOINT_PRESERVE_NORMALIZED_ALIAS",
        "description": "repoint ownership while retaining the source-name normalization key",
    },
    (AUDIT_TABLE, "source_employer_id"): {
        "class": "IMMUTABLE_HISTORY",
        "action": "PRESERVE_SOURCE",
        "description": "merge evidence retains the historical source identity",
    },
    (AUDIT_TABLE, "target_employer_id"): {
        "class": "IMMUTABLE_HISTORY",
        "action": "PRESERVE_TARGET",
        "description": "merge evidence retains the historical target identity",
    },
}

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


def _reference_policy(table: str, column: str) -> dict[str, Any]:
    """Return the deterministic policy for one employer reference.

    Explicit overrides win.  Tables named as audit/history are immutable by
    convention, while all other references use the ordinary FK repoint path.
    Keeping the default explicit makes the plan explain every discovered FK
    instead of silently dropping an unfamiliar reference class.
    """
    table_name = _text(table)
    column_name = _text(column)
    override = REFERENCE_POLICY_OVERRIDES.get((table_name, column_name))
    if override:
        return {
            "version": REFERENCE_POLICY_VERSION,
            "table": table_name,
            "column": column_name,
            **override,
        }
    if table_name.endswith(IMMUTABLE_HISTORY_SUFFIXES):
        return {
            "version": REFERENCE_POLICY_VERSION,
            "table": table_name,
            "column": column_name,
            "class": "IMMUTABLE_HISTORY",
            "action": "PRESERVE_SOURCE",
            "description": "append-only audit/history references retain source identity",
        }
    return {
        "version": REFERENCE_POLICY_VERSION,
        "table": table_name,
        "column": column_name,
        "class": "FOREIGN_KEY_REPOINT",
        "action": "REPOINT",
        "description": "ordinary active foreign-key reference",
    }


def _policy_key(policy: Mapping[str, Any]) -> str:
    return f"{_text(policy.get('table'))}.{_text(policy.get('column'))}"


def _is_policy_class(policy: Mapping[str, Any], expected: str) -> bool:
    return _text(policy.get("class")) == expected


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
        # The project facade owns qmark compilation.  Passing it SQL that was
        # already rewritten to ``%s`` makes its compiler escape the percent
        # again, leaving psycopg with no bind marker.  Only raw DB-API handles
        # need the adaptation here.
        facade_compiler = getattr(connection, "_compile", None)
        if (module.startswith("psycopg") or
                (backend == "postgresql" and not callable(facade_compiler))):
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
                    ref = {
                        "table": table,
                        "column": _text(group[0].get("from")),
                        "ref_column": _text(group[0].get("to")) or "employer_id",
                        "constraint": f"{table}_fk_{constraint_id}",
                        "composite": True,
                        "columns": [_text(item.get("from")) for item in group],
                    }
                    ref["policy"] = _reference_policy(ref["table"], ref["column"])
                    refs.append(ref)
                    continue
                row = group[0]
                ref = {
                    "table": table,
                    "column": _text(row.get("from")),
                    "ref_column": _text(row.get("to")) or "employer_id",
                    "constraint": f"{table}_fk_{constraint_id}",
                    "composite": False,
                    "columns": [_text(row.get("from"))],
                }
                ref["policy"] = _reference_policy(ref["table"], ref["column"])
                refs.append(ref)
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
        group.sort(key=lambda row: int(row.get("ordinal_position") or 0))
        ref = {
            "table": table,
            "column": _text(group[0].get("column_name")),
            "ref_column": _text(group[0].get("foreign_column_name")) or "employer_id",
            "constraint": constraint,
            "composite": len(group) != 1,
            "columns": [_text(item.get("column_name")) for item in group],
        }
        ref["policy"] = _reference_policy(ref["table"], ref["column"])
        refs.append(ref)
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


def _alias_normalization_snapshot(
    connection, source_id: str, target_id: str,
) -> dict[str, Any]:
    """Validate and snapshot alias normalization before an ownership repoint.

    ``normalized_alias`` is a source-name lookup key (often a ``co_`` key),
    not the employer FK.  It must therefore be preserved during a merge.  The
    helper intentionally does not recompute or rewrite it: without the exact
    historical normalizer, doing so would change lookup semantics.
    """
    tables = set(_table_names(connection))
    if "employer_aliases" not in tables:
        return {"status": "NOT_APPLICABLE", "rows": []}
    columns = set(_table_columns(connection, "employer_aliases"))
    required = {"employer_id", "alias_name", "normalized_alias"}
    missing = sorted(required - columns)
    if missing:
        return {"status": "SCHEMA_INCOMPLETE", "missing_columns": missing, "rows": []}
    rows = _fetchall(
        connection,
        "SELECT alias_id,employer_id,alias_name,normalized_alias "
        "FROM employer_aliases WHERE employer_id IN (?,?) ORDER BY alias_id",
        (source_id, target_id),
    )
    violations = []
    for row in rows:
        if not _text(row.get("alias_name")) or not _text(row.get("normalized_alias")):
            violations.append({
                "alias_id": _text(row.get("alias_id")),
                "code": "ALIAS_NORMALIZED_KEY_REQUIRED",
            })
    return {
        "status": "PASS" if not violations else "INVALID",
        "rows": [
            {
                "alias_id": _text(row.get("alias_id")),
                "employer_id": _text(row.get("employer_id")),
                "alias_name": _text(row.get("alias_name")),
                "normalized_alias": _text(row.get("normalized_alias")),
            }
            for row in rows
        ],
        "source_rows": sum(1 for row in rows if _text(row.get("employer_id")) == source_id),
        "target_rows": sum(1 for row in rows if _text(row.get("employer_id")) == target_id),
        "violations": violations,
        "normalization_action": "PRESERVE_SOURCE_NAME_KEYS",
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
            policy = _reference_policy(table, column)
            if _is_policy_class(policy, "IMMUTABLE_HISTORY") or (table, column) in AUDIT_PRESERVE_NON_FK:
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
                "policy": policy,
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
    preserved_fk_references = []
    derived_summary_rebuilds = []
    alias_snapshots = []
    reference_policy_classes = set()
    unknown_reference_policies = []
    for ref in fk_refs:
        detail = _reference_counts(connection, ref, source_id, target_id)
        policy = dict(ref.get("policy") or _reference_policy(
            _text(ref.get("table")), _text(ref.get("column"))))
        policy_class = _text(policy.get("class"))
        reference_policy_classes.add(policy_class)
        detail["policy"] = policy
        detail["policy_key"] = _policy_key(policy)
        detail["unique_collisions"] = _unique_collisions(connection, ref, source_id, target_id)
        detail["repoint"] = False
        detail["policy_action"] = _text(policy.get("action"))
        if policy_class not in REFERENCE_POLICY_CLASSES:
            unknown_reference_policies.append(detail["policy_key"])
        if _text(ref.get("ref_column")) != "employer_id":
            blockers.append("UNSUPPORTED_FOREIGN_KEY_TARGET")
        if detail["composite"]:
            blockers.append("UNSUPPORTED_COMPOSITE_FOREIGN_KEY")
        if policy_class == "IMMUTABLE_HISTORY":
            if detail["source_count"]:
                detail["policy_action"] = "PRESERVE_SOURCE"
                preserved_fk_references.append(detail)
        elif policy_class == "DERIVED_SINGLETON":
            if detail["source_count"] and detail["target_count"]:
                # A summary is a derived cache, not identity evidence.  When
                # both sides have rows, preserving both is safer than choosing
                # one text/confidence tuple.  The target is rebuilt later from
                # canonical facts under its own projection contract.
                detail["policy_action"] = "PRESERVE_TARGET_REBUILD"
                detail["rebuild_required"] = True
                derived_summary_rebuilds.append(detail)
            elif detail["source_count"] and not detail["target_count"]:
                detail["repoint"] = True
                detail["policy_action"] = "REPOINT_SOURCE_ONLY"
            # target-only/no-row cases require no DML.
        elif policy_class == "ALIAS_REPOINT":
            alias_snapshot = _alias_normalization_snapshot(connection, source_id, target_id)
            detail["alias_normalization"] = alias_snapshot
            alias_snapshots.append(alias_snapshot)
            if alias_snapshot.get("status") == "SCHEMA_INCOMPLETE":
                blockers.append("ALIAS_NORMALIZATION_SCHEMA_INCOMPLETE")
            elif alias_snapshot.get("status") == "INVALID":
                blockers.append("ALIAS_NORMALIZATION_INVARIANT")
            if detail["unique_collisions"]:
                blockers.append("ALIAS_UNIQUE_COLLISION")
            elif detail["source_count"]:
                detail["repoint"] = True
                detail["policy_action"] = "REPOINT_PRESERVE_NORMALIZED_ALIAS"
        else:
            if detail["unique_collisions"]:
                blockers.append("REFERENCES_REQUIRE_REPOINT")
            elif detail["source_count"]:
                detail["repoint"] = True
        references.append(detail)
    if unknown_reference_policies:
        blockers.append("REFERENCE_POLICY_REQUIRED")
    if derived_summary_rebuilds:
        warnings.append("DERIVED_SUMMARY_PRESERVE_TARGET_REBUILD")
    if preserved_fk_references:
        warnings.append("IMMUTABLE_HISTORY_REFERENCES_PRESERVED")
    if alias_snapshots and all(item.get("status") == "PASS" for item in alias_snapshots):
        warnings.append("ALIAS_NORMALIZED_KEYS_PRESERVED")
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
    planned_repoints = sum(
        int(row.get("source_count") or 0)
        for row in references if bool(row.get("repoint"))
    )
    reference_policy_coverage = {
        "version": REFERENCE_POLICY_VERSION,
        "reference_count": len(references),
        "classified_count": len(references) - len(unknown_reference_policies),
        "unknown": sorted(set(unknown_reference_policies)),
        "classes": sorted(reference_policy_classes),
        "all_reference_classes_covered": not unknown_reference_policies,
    }
    plan: dict[str, Any] = {
        "contract_version": CONTRACT_VERSION,
        "reference_policy_version": REFERENCE_POLICY_VERSION,
        "mode": MERGE_MODE,
        "source_employer_id": source_id,
        "target_employer_id": target_id,
        "source_snapshot": {field: _json_safe((source or {}).get(field)) for field in IDENTITY_FIELDS + ("employer_status", "mapping_status", "updated_at")},
        "target_snapshot": {field: _json_safe((target or {}).get(field)) for field in IDENTITY_FIELDS + ("employer_status", "mapping_status", "updated_at")},
        "identity_field_differences": {field: [_json_safe(item[0]), _json_safe(item[1])] for field, item in differences.items()},
        "evidence": supplied_evidence,
        "foreign_key_references": references,
        "preserved_fk_references": preserved_fk_references,
        "derived_summary_rebuilds": derived_summary_rebuilds,
        "reference_policy_coverage": reference_policy_coverage,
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


def apply_merge_plan_in_transaction(
    connection,
    plan: Mapping[str, Any],
    *,
    expected_plan_sha256: str,
    approved_by: str,
    acquire_advisory_lock: bool = True,
) -> dict[str, Any]:
    """Apply a validated merge inside an already-open transaction.

    This helper deliberately never begins, commits, or rolls back a database
    transaction.  A release coordinator can therefore compose multiple
    independently fail-closed operations into one serializable release while
    preserving the same fresh-plan and postcondition checks as the standalone
    API.  Callers own rollback on every exception.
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
    evidence_id = "merge_" + hashlib.sha256(
        (source_id + "\0" + target_id + "\0" + actual_sha).encode("utf-8")
    ).hexdigest()[:24]
    writes = 0
    if acquire_advisory_lock:
        _advisory_lock(connection)
    source_current = _employer_row(connection, source_id)
    if (source_current
            and _text(source_current.get("employer_status")).upper()
            == RETIRED_EMPLOYER_STATUS):
        target_current = _employer_row(connection, target_id)
        existing_evidence = _fetchone(
            connection,
            "SELECT evidence_id,source_employer_id,target_employer_id "
            "FROM employer_merge_evidence WHERE evidence_id=?",
            (evidence_id,),
        )
        if (not target_current
                or _text(target_current.get("employer_status")).upper() != "ACTIVE"
                or not existing_evidence
                or _text(existing_evidence.get("source_employer_id")) != source_id
                or _text(existing_evidence.get("target_employer_id")) != target_id):
            raise MergeContractError("merged source lacks matching target/evidence state")
        for ref in payload.get("foreign_key_references", []):
            if not bool(ref.get("repoint")):
                continue
            remaining = _fetchone(
                connection,
                f"SELECT COUNT(*) AS count FROM {quote_identifier(_text(ref['table']))} "
                f"WHERE {quote_identifier(_text(ref['column']))}=?",
                (source_id,),
            )
            if int((remaining or {}).get("count") or 0):
                raise MergeContractError("merged source gained active foreign-key references")
        return {
            "contract_version": CONTRACT_VERSION,
            "mode": "IDEMPOTENT_NOOP",
            "status": "APPLIED",
            "source_employer_id": source_id,
            "target_employer_id": target_id,
            "evidence_id": evidence_id,
            "plan_sha256": actual_sha,
            "planned_repoints": payload.get("planned_repoints", 0),
            "actual_writes": 0,
            "database_write_count": 0,
            "source_retained": True,
            "source_status": RETIRED_EMPLOYER_STATUS,
        }
    # Rebuild against the current transaction snapshot.  This catches changed
    # identities, newly-created target rows, and new collisions.
    fresh = build_merge_plan(connection, source_id, target_id, evidence=evidence)
    if fresh["plan_sha256"] != actual_sha:
        raise MergeContractError("merge plan drifted since dry-run")
    if fresh["blockers"]:
        raise MergeContractError("merge plan is no longer ready")

    for ref in fresh["foreign_key_references"]:
        if not bool(ref.get("repoint")):
            continue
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

    # Postconditions are checked before the coordinator commits.  A failure
    # propagates to its transaction boundary and leaves the release untouched.
    for ref in fresh["foreign_key_references"]:
        if not bool(ref.get("repoint")):
            continue
        remaining = _fetchone(
            connection,
            f"SELECT COUNT(*) AS count FROM {quote_identifier(_text(ref['table']))} "
            f"WHERE {quote_identifier(_text(ref['column']))}=?",
            (source_id,),
        )
        if int((remaining or {}).get("count") or 0):
            raise MergeContractError("source foreign-key references remain")
    # Derived singleton projections with rows on both identities are
    # intentionally preserved until their canonical rebuild.  Verify that
    # neither row disappeared during the merge transaction.
    for rebuild in fresh.get("derived_summary_rebuilds", []):
        table = quote_identifier(_text(rebuild["table"]))
        column = quote_identifier(_text(rebuild["column"]))
        for employer_id, expected_count in (
            (source_id, int(rebuild.get("source_count") or 0)),
            (target_id, int(rebuild.get("target_count") or 0)),
        ):
            if not expected_count:
                continue
            present = _fetchone(
                connection,
                f"SELECT COUNT(*) AS count FROM {table} WHERE {column}=?",
                (employer_id,),
            )
            if int((present or {}).get("count") or 0) < expected_count:
                raise MergeContractError("derived summary preservation failed")
    # Alias normalization is deliberately not rewritten.  Check the
    # source-name keys again after FK ownership repoints so a future schema
    # change cannot silently make alias lookup ambiguous or empty.
    for alias_snapshot in fresh.get("foreign_key_references", []):
        if _text((alias_snapshot.get("policy") or {}).get("class")) != "ALIAS_REPOINT":
            continue
        validation = _alias_normalization_snapshot(connection, source_id, target_id)
        if validation.get("status") != "PASS":
            raise MergeContractError("alias normalization invariant failed")
    retired = _fetchone(
        connection,
        "SELECT employer_status,mapping_status FROM employer_entities WHERE employer_id=?",
        (source_id,),
    )
    if not retired or _text(retired.get("employer_status")).upper() != RETIRED_EMPLOYER_STATUS:
        raise MergeContractError("source employer was not retired")
    return {
        "contract_version": CONTRACT_VERSION,
        "mode": "CANONICAL_EMPLOYER_MERGE_APPLY",
        "status": "APPLIED",
        "source_employer_id": source_id,
        "target_employer_id": target_id,
        "evidence_id": evidence_id,
        "plan_sha256": actual_sha,
        "planned_repoints": fresh["planned_repoints"],
        "preserved_fk_references": len(fresh.get("preserved_fk_references", [])),
        "derived_summary_rebuilds": len(fresh.get("derived_summary_rebuilds", [])),
        "actual_writes": writes,
        "database_write_count": writes,
        "source_retained": True,
        "source_status": RETIRED_EMPLOYER_STATUS,
    }


def apply_merge_plan(
    connection,
    plan: Mapping[str, Any],
    *,
    expected_plan_sha256: str,
    approved_by: str,
) -> dict[str, Any]:
    """Apply a previously validated plan in its own transaction.

    The source row is retained and marked ``MERGED``.  This preserves the old
    identity and its raw/audit references; the canonical target becomes the
    only active identity used by canonical foreign keys.  Multi-operation
    releases should instead call :func:`apply_merge_plan_in_transaction`.
    """
    _begin(connection)
    try:
        result = apply_merge_plan_in_transaction(
            connection,
            plan,
            expected_plan_sha256=expected_plan_sha256,
            approved_by=approved_by,
            acquire_advisory_lock=True,
        )
        _commit(connection)
        return result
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
    "REFERENCE_POLICY_VERSION",
    "REFERENCE_POLICY_CLASSES",
    "REFERENCE_POLICY_OVERRIDES",
    "MergeContractError",
    "apply_canonical_employer_merge",
    "apply_merge_plan_in_transaction",
    "apply_merge_plan",
    "build_merge_plan",
    "identity_differences",
    "plan_canonical_employer_merge",
    "plan_sha256",
    "quote_identifier",
]
