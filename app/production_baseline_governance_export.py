#!/usr/bin/env python3
"""Read-only evidence export for production baseline governance recovery.

This is intentionally separate from the strict baseline exporter.  The strict
exporter must reject an incomplete production-equivalent projection; this
utility preserves the evidence needed to repair that projection locally.  It
opens one PostgreSQL ``REPEATABLE READ READ ONLY`` transaction, never emits
DML, and excludes credential/session fields from the evidence package.
"""

from __future__ import annotations

import argparse
import datetime as _datetime
import json
import re
import sys
from pathlib import Path
from typing import Any, Iterable, Mapping


FORMAT_VERSION = 1
SCHEMA_VERSION = "0027"
EXPECTED_PUBLIC_JOBS = 48_447
EXPECTED_PUBLIC_COMPANIES = 29_361
PROJECT_ROOT = Path(__file__).resolve().parents[1]

PUBLIC_TABLES = (
    "jobs", "job_openings", "job_source_records", "job_source_occurrences",
    "source_record_current_identities", "fusion_canonical_jobs", "fusion_source_job_record",
    "canonical_job_source_links", "job_subject_assignments",
    "recruiting_organizations", "employer_entities", "employer_aliases",
    "employer_source_mappings", "company_source_registry",
    "employer_source_registry",
)

_IDENTITY_PREFIXES = (
    "source_record_key:", "source_job_key:", "external_job_id:",
    "external_requisition_id:", "requisition_id:", "source_job_id:",
    "external_application_id:", "permanent_row_id:", "canonical_url:",
    "job_id:",
)
_INTERNAL_NAME = re.compile(
    r"^(?:opt[\w:.-]*|org[_:-].*|company[_:-]?.*|co[_:-].*|"
    r"[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-"
    r"[0-9a-f]{12})$", re.IGNORECASE)
_SENSITIVE_KEY = re.compile(
    r"(?:password|passwd|secret|token|credential|cookie|authorization|"
    r"access[_-]?key|private[_-]?key|session[_-]?cookie|refresh[_-]?token)",
    re.IGNORECASE,
)
_EMBEDDED_JSON_KEY = re.compile(
    r"(?:raw[_-]?json|raw[_-]?payload|evidence|metadata(?:[_-]?json)?)$",
    re.IGNORECASE,
)


class GovernanceExportError(RuntimeError):
    """Stable fail-closed error for the read-only evidence export."""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(f"{self.code}: {self.detail}" if detail else self.code)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _json_value(value: Any, *, key_hint: str = "") -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        if isinstance(value, str) and _EMBEDDED_JSON_KEY.fullmatch(key_hint):
            try:
                parsed = json.loads(value)
            except (TypeError, ValueError):
                return value
            if isinstance(parsed, (Mapping, list, tuple)):
                return json.dumps(
                    _json_value(parsed), ensure_ascii=False, sort_keys=True,
                    separators=(",", ":"))
        return value
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, Mapping):
        return {
            str(key): None if _SENSITIVE_KEY.search(str(key))
            else _json_value(item, key_hint=str(key))
            for key, item in value.items()
            if not _SENSITIVE_KEY.search(str(key))
        }
    return str(value)


def _row_dict(row: Any) -> dict[str, Any]:
    if isinstance(row, Mapping):
        return {str(key): _json_value(value) for key, value in row.items()}
    if hasattr(row, "keys"):
        return {str(key): _json_value(row[key]) for key in row.keys()}
    raise GovernanceExportError("DATABASE_ROW_INVALID")


def _rows(cursor: Any) -> list[dict[str, Any]]:
    try:
        return [_row_dict(row) for row in cursor.fetchall()]
    except AttributeError as exc:
        raise GovernanceExportError("DATABASE_CURSOR_INVALID") from exc


def _now_utc() -> str:
    return _datetime.datetime.now(_datetime.timezone.utc).replace(
        microsecond=0).isoformat().replace("+00:00", "Z")


def _begin_read_only(connection: Any) -> None:
    try:
        connection.execute(
            "BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
    except Exception as exc:
        raise GovernanceExportError("READ_ONLY_TRANSACTION_FAILED") from exc


def _schema_version(connection: Any) -> str:
    try:
        rows = _rows(connection.execute(
            "SELECT version FROM schema_migrations ORDER BY version DESC LIMIT 1"))
    except Exception as exc:
        raise GovernanceExportError("SCHEMA_VERSION_QUERY_FAILED") from exc
    actual = _text(rows[0].get("version")) if rows else ""
    if actual != SCHEMA_VERSION:
        raise GovernanceExportError("SCHEMA_VERSION_MISMATCH", actual or "missing")
    return actual


def _table_columns(connection: Any, table: str) -> list[str]:
    if not re.fullmatch(r"[a-z_][a-z0-9_]*", table):
        raise GovernanceExportError("TABLE_NAME_INVALID", table)
    rows = _rows(connection.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema='public' AND table_name=? ORDER BY ordinal_position",
        (table,),
    ))
    return [_text(row.get("column_name")) for row in rows if _text(row.get("column_name"))]


def _safe_columns(columns: Iterable[str]) -> list[str]:
    result = []
    for column in columns:
        if _SENSITIVE_KEY.search(column):
            continue
        if not re.fullmatch(r"[a-z_][a-z0-9_]*", column):
            continue
        result.append(column)
    return result


def _select_table(connection: Any, table: str) -> tuple[list[dict[str, Any]], list[str]]:
    columns = _safe_columns(_table_columns(connection, table))
    if not columns:
        return [], []
    quoted = ",".join('"' + column + '"' for column in columns)
    try:
        return _rows(connection.execute(
            f'SELECT {quoted} FROM "{table}"')), columns
    except Exception as exc:
        raise GovernanceExportError("TABLE_EXPORT_FAILED", table) from exc


def _evidence_rows(
        connection: Any, table: str, columns: list[str], *,
        public_roots: set[str], public_ids: set[str], source_keys: set[str]) -> list[dict[str, Any]]:
    where, where_params = _evidence_scope(
        table, columns, public_roots, public_ids, source_keys)
    rows: list[dict[str, Any]] = []
    for batch in _table_batches(
            connection, table, columns, where=where, where_params=where_params):
        rows.extend(batch)
    return rows


def _primary_key_columns(connection: Any, table: str) -> list[str]:
    """Return the PostgreSQL primary-key columns in index order."""
    rows = _rows(connection.execute(
        "SELECT attribute.attname AS column_name "
        "FROM pg_index index_row "
        "JOIN pg_class table_row ON table_row.oid=index_row.indrelid "
        "JOIN pg_namespace namespace ON namespace.oid=table_row.relnamespace "
        "JOIN unnest(index_row.indkey) WITH ORDINALITY AS key(attnum,position) ON TRUE "
        "JOIN pg_attribute attribute ON attribute.attrelid=table_row.oid "
        " AND attribute.attnum=key.attnum "
        "WHERE namespace.nspname='public' AND table_row.relname=? "
        " AND index_row.indisprimary ORDER BY key.position",
        (table,),
    ))
    return [
        _text(row.get("column_name")) for row in rows
        if re.fullmatch(r"[a-z_][a-z0-9_]*", _text(row.get("column_name")))
    ]


def _table_batches(connection: Any, table: str, columns: list[str], *, where: str = "", where_params: tuple[Any, ...] = (), batch_size: int = 500) -> Iterable[list[dict[str, Any]]]:
    """Read a table in bounded pages so raw evidence never fills the cgroup."""
    quoted = ",".join('"' + column + '"' for column in columns)
    primary_key = _primary_key_columns(connection, table)
    order_by = (",".join('"' + column + '"' for column in primary_key)
                if primary_key else ",".join(
                    'COALESCE("' + column + '"::text,\'\')'
                    for column in columns))
    offset = 0
    while True:
        try:
            predicate = f" WHERE {where}" if where else ""
            # The first selected column is not necessarily unique (for
            # example, thousands of occurrence rows share one source_id).
            # OFFSET over ORDER BY 1 can therefore repeat/skip rows. A primary
            # key is unique and index-backed. Views have neither a primary key
            # nor ctid, so their complete selected row is the stable fallback.
            rows = _rows(connection.execute(
                f'SELECT {quoted} FROM "{table}"{predicate} ORDER BY {order_by} LIMIT ? OFFSET ?',
                tuple(where_params) + (batch_size, offset),
            ))
        except Exception as exc:
            raise GovernanceExportError("TABLE_EXPORT_FAILED", table) from exc
        if not rows:
            return
        yield rows
        offset += len(rows)


def _stream_json_value(stream: Any, value: Any) -> None:
    stream.write(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def _evidence_scope(table: str, columns: list[str], public_roots: set[str], public_ids: set[str], source_keys: set[str]) -> tuple[str, tuple[Any, ...]]:
    """Restrict large evidence tables to rows linked by stable keys."""
    root_columns = [column for column in columns if column in {
        "job_id", "canonical_job_id", "root_job_id", "parent_job_id",
        "opening_id", "fusion_canonical_job_id", "source_job_id",
    }]
    key_columns = [column for column in columns if column in {
        "source_record_key", "source_job_key", "source_key",
    }]
    if table in {"employer_entities", "employer_aliases", "employer_source_mappings",
                 "employer_source_registry", "company_source_registry",
                 "recruiting_organizations"}:
        return "", ()
    clauses: list[str] = []
    params: list[Any] = []
    if root_columns and public_roots:
        for column in root_columns:
            clauses.append(f'"{column}" = ANY(?)')
            params.append(sorted(public_roots | public_ids))
    if key_columns and source_keys:
        for column in key_columns:
            clauses.append(f'"{column}" = ANY(?)')
            params.append(sorted(source_keys))
    if not clauses:
        # Small registry/status tables are useful evidence; large tables with
        # no stable linkage columns are omitted rather than exported wholesale.
        return ("FALSE", ()) if table not in {"source_status"} else ("", ())
    return " OR ".join(clauses), tuple(params)


def stream_governance_export(connection: Any, store: Any, stream: Any, *, exported_at: str | None = None) -> dict[str, Any]:
    """Write the evidence package incrementally and return its summary."""
    if str(getattr(connection, "backend", "")).lower() != "postgresql":
        raise GovernanceExportError("POSTGRESQL_BACKEND_REQUIRED")
    _begin_read_only(connection)
    _schema_version(connection)
    public_jobs = _public_opportunities(connection, store)
    public_companies = _public_companies(connection, store)
    public_ids = {_text(row.get("job_id")) for row in public_jobs if _text(row.get("job_id"))}
    public_roots = {_text(row.get("root_job_id")) for row in public_jobs if _text(row.get("root_job_id"))}
    occurrence_seed = _rows(connection.execute(
        "SELECT source_id,source_job_key,job_id FROM job_source_occurrences "
        "WHERE active=1 AND job_id = ANY(?)", (sorted(public_roots),)))
    source_keys = {
        _text(row.get("source_job_key")) for row in occurrence_seed
        if _text(row.get("source_job_key"))
    }
    missing_employer_rows = [
        row for row in public_jobs if not _text(row.get("canonical_employer_id"))
    ]
    missing_employer_roots = sorted({
        _text(row.get("root_job_id")) for row in missing_employer_rows
        if _text(row.get("root_job_id"))
    })
    unsafe_rows = [row for row in public_jobs if _internal_name(row.get("company"))]
    timestamp = exported_at or _now_utc()
    table_columns: dict[str, list[str]] = {}
    missing_tables: list[str] = []
    for table in PUBLIC_TABLES:
        columns = _table_columns(connection, table)
        safe = _safe_columns(columns)
        if not safe:
            missing_tables.append(table)
        else:
            table_columns[table] = safe
    summary = {
        "public_jobs": len(public_ids),
        "public_companies": len(public_companies),
        "public_root_count": len(public_roots),
        "missing_employer_rows": len(missing_employer_rows),
        "missing_employer_roots": len(missing_employer_roots),
        "invalid_internal_public_name_rows": len(unsafe_rows),
        "invalid_internal_public_name_roots": len({
            _text(row.get("root_job_id")) for row in unsafe_rows
        }),
        "active_public_occurrences": len(occurrence_seed),
        "identity_rows": None,
    }
    stream.write("{")
    stream.write('"format_version":1,"schema_version":"0027","provenance":')
    _stream_json_value(stream, {
        "read_only": True,
        "transaction_isolation": "REPEATABLE_READ",
        "exported_at": timestamp,
        "exporter": "production_baseline_governance_export_v1",
        "public_projection": "store._opportunity_cte(hybrid=True)",
        "sensitive_columns_excluded": True,
    })
    stream.write(',"public_projection":')
    _stream_json_value(stream, {
        "public_job_ids": sorted(public_ids),
        "public_root_ids": sorted(public_roots),
        "public_company_ids": sorted({
            _text(row.get("employer_id")) for row in public_companies
            if _text(row.get("employer_id"))
        }),
        "opportunities": public_jobs,
        "companies": public_companies,
    })
    stream.write(',"table_columns":')
    _stream_json_value(stream, table_columns)
    stream.write(',"missing_tables":')
    _stream_json_value(stream, missing_tables)
    stream.write(',"summary":')
    _stream_json_value(stream, summary)
    stream.write(',"tables":{')
    first_table = True
    for table, columns in table_columns.items():
        if not first_table:
            stream.write(",")
        first_table = False
        _stream_json_value(stream, table)
        stream.write(":")
        stream.write("[")
        first_row = True
        where, where_params = _evidence_scope(
            table, columns, public_roots, public_ids, source_keys)
        for batch in _table_batches(
                connection, table, columns, where=where, where_params=where_params):
            for row in batch:
                if not first_row:
                    stream.write(",")
                first_row = False
                _stream_json_value(stream, row)
        stream.write("]")
    stream.write("}}\n")
    stream.flush()
    return summary


def _public_opportunities(connection: Any, store: Any) -> list[dict[str, Any]]:
    try:
        cte = store._opportunity_cte(hybrid=True)
    except AttributeError as exc:
        raise GovernanceExportError("PUBLIC_PROJECTION_API_UNAVAILABLE") from exc
    sql = cte + """
 SELECT job_id,root_job_id,canonical_employer_id,canonical_employer_name,
        company,position,location,industry,batch,jiebie_years,requirements,
        apply_url,notice_url,deadline_status,deadline_at,deadline_raw,
        deadline_evidence,recruit_status,user_display_status,first_seen_at,
        last_change_at,sources
   FROM opportunities
  ORDER BY root_job_id,job_id
"""
    try:
        return _rows(connection.execute(sql))
    except Exception as exc:
        raise GovernanceExportError("PUBLIC_PROJECTION_QUERY_FAILED") from exc


def _public_companies(connection: Any, store: Any) -> list[dict[str, Any]]:
    try:
        cte = store._employer_catalog_cte(hybrid=True)
        where = " AND ".join(store._public_company_predicates("e", jobs_alias="jobs"))
    except AttributeError as exc:
        raise GovernanceExportError("PUBLIC_COMPANY_PROJECTION_API_UNAVAILABLE") from exc
    sql = cte + """
 SELECT e.employer_id,e.canonical_name,e.employer_status,e.mapping_status,
        e.public_quality_status,e.public_quality_rule_version,
        e.public_tier,e.public_tier_rule_version,e.public_tier_reasons,
        e.public_quality_reasons
   FROM employer_entities e
   LEFT JOIN company_job_aggregates jobs ON jobs.employer_id=e.employer_id
  WHERE """ + where + " ORDER BY e.employer_id"
    try:
        return _rows(connection.execute(sql))
    except Exception as exc:
        raise GovernanceExportError("PUBLIC_COMPANY_PROJECTION_QUERY_FAILED") from exc


def _internal_name(value: Any) -> bool:
    text = _text(value)
    if not text or _INTERNAL_NAME.fullmatch(text):
        return True
    tokens = [item for item in re.split(r"\s+", text) if item]
    return len(tokens) > 1 and all(_INTERNAL_NAME.fullmatch(item) for item in tokens)


def build_governance_export(connection: Any, store: Any, *, exported_at: str | None = None) -> dict[str, Any]:
    """Build a private, evidence-preserving package from one read-only snapshot."""
    if str(getattr(connection, "backend", "")).lower() != "postgresql":
        raise GovernanceExportError("POSTGRESQL_BACKEND_REQUIRED")
    _begin_read_only(connection)
    _schema_version(connection)
    public_jobs = _public_opportunities(connection, store)
    public_companies = _public_companies(connection, store)
    public_ids = {_text(row.get("job_id")) for row in public_jobs if _text(row.get("job_id"))}
    public_roots = {_text(row.get("root_job_id")) for row in public_jobs if _text(row.get("root_job_id"))}
    occurrence_seed = _rows(connection.execute(
        "SELECT source_id,source_job_key,job_id FROM job_source_occurrences "
        "WHERE active=1 AND job_id = ANY(?)", (sorted(public_roots),)))
    source_keys = {
        _text(row.get("source_job_key")) for row in occurrence_seed
        if _text(row.get("source_job_key"))
    }
    tables: dict[str, list[dict[str, Any]]] = {}
    table_columns: dict[str, list[str]] = {}
    missing_tables: list[str] = []
    for table in PUBLIC_TABLES:
        columns = _table_columns(connection, table)
        if not columns:
            missing_tables.append(table)
            continue
        safe = _safe_columns(columns)
        if not safe:
            missing_tables.append(table)
            continue
        table_columns[table] = safe
        tables[table] = _evidence_rows(
            connection, table, safe, public_roots=public_roots,
            public_ids=public_ids, source_keys=source_keys)
    missing_employer_rows = [
        row for row in public_jobs if not _text(row.get("canonical_employer_id"))
    ]
    missing_employer_roots = sorted({
        _text(row.get("root_job_id")) for row in missing_employer_rows
        if _text(row.get("root_job_id"))
    })
    unsafe_rows = [row for row in public_jobs if _internal_name(row.get("company"))]
    active_occurrences = [
        row for row in tables.get("job_source_occurrences", [])
        if row.get("active") in (True, 1, "1") and _text(row.get("job_id")) in public_roots
    ]
    identities = tables.get("source_record_current_identities", [])
    identity_job_keys = {
        (_text(row.get("source_id")), _text(row.get("canonical_job_id")))
        for row in identities
    }
    identity_roots_missing = sorted({
        _text(row.get("job_id")) for row in active_occurrences
        if (_text(row.get("source_id")), _text(row.get("job_id"))) not in identity_job_keys
    })
    timestamp = exported_at or _now_utc()
    payload = {
        "format_version": FORMAT_VERSION,
        "schema_version": SCHEMA_VERSION,
        "provenance": {
            "read_only": True,
            "transaction_isolation": "REPEATABLE_READ",
            "exported_at": timestamp,
            "exporter": "production_baseline_governance_export_v1",
            "public_projection": "store._opportunity_cte(hybrid=True)",
            "sensitive_columns_excluded": True,
        },
        "public_projection": {
            "public_job_ids": sorted(public_ids),
            "public_root_ids": sorted(public_roots),
            "public_company_ids": sorted({
                _text(row.get("employer_id")) for row in public_companies
                if _text(row.get("employer_id"))
            }),
            "opportunities": public_jobs,
            "companies": public_companies,
        },
        "tables": tables,
        "table_columns": table_columns,
        "missing_tables": missing_tables,
        "summary": {
            "public_jobs": len(public_ids),
            "public_companies": len(public_companies),
            "public_root_count": len(public_roots),
            "missing_employer_rows": len(missing_employer_rows),
            "missing_employer_roots": len(missing_employer_roots),
            "invalid_internal_public_name_rows": len(unsafe_rows),
            "invalid_internal_public_name_roots": len({
                _text(row.get("root_job_id")) for row in unsafe_rows
            }),
            "active_public_occurrences": len(active_occurrences),
            "identity_roots_missing_exact_job_link": len(identity_roots_missing),
            "identity_rows": len(identities),
        },
    }
    return payload


def export_from_store() -> dict[str, Any]:
    try:
        import store
    except Exception as exc:
        raise GovernanceExportError("STORE_IMPORT_FAILED") from exc
    connection = store.conn()
    try:
        return build_governance_export(connection, store)
    finally:
        try:
            connection.rollback()
        finally:
            connection.close()


def _write_json(payload: Mapping[str, Any], output: str) -> None:
    path = Path(output)
    resolved = path.resolve()
    allowed = ((PROJECT_ROOT / ".runtime").resolve(), Path("/tmp").resolve())
    if not any(resolved == parent or parent in resolved.parents for parent in allowed):
        raise GovernanceExportError("OUTPUT_PATH_MUST_BE_PRIVATE")
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_name("." + path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.chmod(0o600)
    temporary.replace(path)
    path.chmod(0o600)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only JobRadar governance evidence export")
    parser.add_argument("--output", default="-", help="Private JSON path")
    parser.add_argument(
        "--allow-stdout", action="store_true",
        help="Explicitly allow private evidence to be written to stdout")
    args = parser.parse_args(argv)
    try:
        if args.output in ("", "-"):
            if not args.allow_stdout:
                raise GovernanceExportError("OUTPUT_PATH_REQUIRED")
            import store
            connection = store.conn()
            try:
                stream_governance_export(connection, store, sys.stdout)
            finally:
                try:
                    connection.rollback()
                finally:
                    connection.close()
        else:
            _write_json(export_from_store(), args.output)
    except GovernanceExportError as exc:
        print(f"ERROR={exc.code}", file=sys.stderr)
        return 2
    except Exception:
        print("ERROR=PRODUCTION_GOVERNANCE_EXPORT_FAILED", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
