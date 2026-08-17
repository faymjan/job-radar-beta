#!/usr/bin/env python3
"""Read-only PostgreSQL export for a production-equivalent baseline.

The exporter is intentionally a separate control-plane utility.  It imports
the deployed :mod:`store` module for the public projection SQL, starts one
repeatable-read, read-only transaction, and emits JSON only.  No INSERT,
UPDATE, DELETE, DDL, or commit is issued by this module.

The export contract is consumed by ``production_baseline.import_production_baseline_export``.
Public child openings are grouped under their authoritative ``root_job_id``;
source identity is resolved only through active occurrence rows and an exact
current-identity/source-record key (with the importer-approved bare-key
compatibility rule).  Title/company matching is deliberately absent.
"""

from __future__ import annotations

import argparse
import datetime as _datetime
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional


FORMAT_VERSION = 1
SCHEMA_VERSION = "0027"
EXPECTED_PUBLIC_JOBS = 48_447
EXPECTED_PUBLIC_COMPANIES = 29_361

_IDENTITY_PREFIXES = (
    "source_record_key:", "source_job_key:", "external_job_id:",
    "external_requisition_id:", "requisition_id:", "source_job_id:",
    "external_application_id:", "permanent_row_id:", "canonical_url:",
    "job_id:",
)
_INTERNAL_PUBLIC_NAME = re.compile(
    r"^(?:opt[\w:.-]*|org[_:-].*|company[_:-]?.*|co[_:-].*|"
    r"[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-"
    r"[0-9a-f]{12})$", re.IGNORECASE)


class ProductionBaselineExportError(RuntimeError):
    """Stable fail-closed error raised by the read-only exporter."""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _unsafe_public_name(value: Any) -> bool:
    """Reject empty, opaque, and compound-opaque display values."""

    text = _text(value)
    if not text or _INTERNAL_PUBLIC_NAME.fullmatch(text):
        return True
    tokens = [item for item in re.split(r"\s+", text) if item]
    return len(tokens) > 1 and all(_INTERNAL_PUBLIC_NAME.fullmatch(item) for item in tokens)


def _json_value(value: Any) -> Any:
    """Keep database scalar values JSON serializable without coercing meaning."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    # Decimal/date/driver-specific values are evidence fields; their stable
    # textual representation is preferable to dropping them.
    return str(value)


def _row_dict(row: Any) -> dict[str, Any]:
    if isinstance(row, Mapping):
        return {str(key): _json_value(value) for key, value in row.items()}
    if hasattr(row, "keys"):
        return {str(key): _json_value(row[key]) for key in row.keys()}
    raise ProductionBaselineExportError("DATABASE_ROW_INVALID")


def _rows(cursor: Any) -> list[dict[str, Any]]:
    try:
        return [_row_dict(row) for row in cursor.fetchall()]
    except AttributeError as exc:
        raise ProductionBaselineExportError("DATABASE_CURSOR_INVALID") from exc


def _now_utc() -> str:
    return _datetime.datetime.now(_datetime.timezone.utc).replace(
        microsecond=0).isoformat().replace("+00:00", "Z")


def _is_prefixed_identity(value: Any) -> bool:
    text = _text(value)
    return text.startswith(_IDENTITY_PREFIXES)


def _legacy_identity_compatible(occurrence_key: str, identity_key: str) -> bool:
    """Allow only the explicit typed-key -> bare-native-key compatibility."""
    occurrence_key = _text(occurrence_key)
    identity_key = _text(identity_key)
    if not occurrence_key or not identity_key or occurrence_key == identity_key:
        return occurrence_key == identity_key
    if _is_prefixed_identity(occurrence_key):
        return False
    prefix, separator, suffix = identity_key.partition(":")
    return bool(separator and suffix and prefix in {
        item[:-1] for item in _IDENTITY_PREFIXES
    } and suffix == occurrence_key)


def _parse_raw_json(value: Any, *, error_code: str) -> dict[str, Any]:
    if value in (None, ""):
        return {}
    decoded = value
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ProductionBaselineExportError(error_code) from exc
    if not isinstance(decoded, Mapping):
        raise ProductionBaselineExportError(error_code)
    return {str(key): _json_value(item) for key, item in decoded.items()}


def _first_nonempty(*values: Any) -> str:
    for value in values:
        text = _text(value)
        if text:
            return text
    return ""


def _public_status(row: Mapping[str, Any]) -> str:
    return _first_nonempty(
        row.get("recruit_status"), row.get("user_display_status"),
        row.get("deadline_status"), "UNKNOWN")


def _require_backend(connection: Any) -> None:
    if str(getattr(connection, "backend", "")).lower() != "postgresql":
        raise ProductionBaselineExportError("POSTGRESQL_BACKEND_REQUIRED")


def _begin_read_only(connection: Any) -> None:
    # Keep this exact statement visible in audit logs and tests.  It is the
    # only transaction-opening statement emitted by the exporter.
    try:
        connection.execute(
            "BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
    except Exception as exc:
        raise ProductionBaselineExportError("READ_ONLY_TRANSACTION_FAILED") from exc


def _schema_preflight(connection: Any) -> None:
    """Refuse drifted/deployed schemas before reading any business rows."""
    try:
        version_rows = _rows(connection.execute(
            "SELECT version FROM schema_migrations "
            "ORDER BY version DESC LIMIT 1"))
    except Exception as exc:
        raise ProductionBaselineExportError("SCHEMA_VERSION_QUERY_FAILED") from exc
    if not version_rows or _text(version_rows[0].get("version")) != SCHEMA_VERSION:
        actual = _text(version_rows[0].get("version")) if version_rows else "missing"
        raise ProductionBaselineExportError("SCHEMA_VERSION_MISMATCH", actual)

    required: dict[str, set[str]] = {
        "jobs": {
            "job_id", "company", "position", "location", "industry", "batch",
            "jiebie_years", "requirements", "apply_url", "notice_url",
            "deadline_status", "deadline_at", "deadline_raw", "deadline_evidence",
            "recruit_status", "first_seen_at", "last_change_at", "canonical_url",
            "source_job_id", "requisition_id", "user_display_status", "sources",
        },
        "job_source_occurrences": {
            "source_id", "source_job_key", "job_id", "active", "last_seen_at",
            "last_successful_snapshot_at",
        },
        "source_record_current_identities": {
            "source_id", "source_record_key", "canonical_job_id", "raw_json",
            "content_hash", "source_updated_at", "first_seen_at", "last_seen_at",
            "match_type", "match_confidence",
        },
        "job_source_records": {
            "source_id", "job_id", "source_record_key", "raw_json", "company",
            "position", "location", "industry", "requirements", "apply_url",
            "notice_url", "deadline_at", "deadline_raw", "recruit_status",
            "source_updated_at", "first_seen_at", "last_seen_at",
        },
        "employer_entities": {
            "employer_id", "canonical_name", "employer_status", "mapping_status",
            "public_quality_status", "public_quality_rule_version", "public_tier",
            "public_tier_rule_version", "public_tier_reasons", "public_quality_reasons",
            "company_location", "company_location_type", "company_location_source",
            "recruitment_regions", "enterprise_nature_status",
            "enterprise_nature_conflict_reason",
        },
        "employer_aliases": {"alias_id", "employer_id", "alias_name", "mapping_status"},
        "company_source_registry": {
            "source_id", "company_id", "company_name", "ats_type", "careers_url",
            "review_status", "sync_enabled",
        },
        "employer_source_mappings": {
            "employer_id", "source_id", "relationship_type", "audience_scope",
            "confidence", "evidence",
        },
    }
    table_names = tuple(required)
    placeholders = ",".join("?" for _ in table_names)
    try:
        rows = _rows(connection.execute(
            "SELECT table_name,column_name FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name IN (" + placeholders + ")",
            table_names))
    except Exception as exc:
        raise ProductionBaselineExportError("SCHEMA_COLUMNS_QUERY_FAILED") from exc
    actual: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        actual[_text(row.get("table_name"))].add(_text(row.get("column_name")))
    missing = sorted(
        f"{table}.{column}"
        for table, columns in required.items()
        for column in columns - actual.get(table, set())
    )
    if missing:
        raise ProductionBaselineExportError(
            "SCHEMA_REQUIRED_COLUMNS_MISSING", ",".join(missing[:12]))


def _public_opportunities(connection: Any) -> list[dict[str, Any]]:
    try:
        cte = connection._baseline_store._opportunity_cte(hybrid=True)
    except AttributeError:
        raise ProductionBaselineExportError("PUBLIC_PROJECTION_API_UNAVAILABLE")
    sql = cte + """
 /* production_baseline_export:public_opportunities */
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
        raise ProductionBaselineExportError("PUBLIC_PROJECTION_QUERY_FAILED") from exc


def _public_companies(connection: Any) -> list[dict[str, Any]]:
    store = connection._baseline_store
    try:
        cte = store._employer_catalog_cte(hybrid=True)
        predicates = store._public_company_predicates("e", jobs_alias="jobs")
    except AttributeError:
        raise ProductionBaselineExportError("PUBLIC_COMPANY_PROJECTION_API_UNAVAILABLE")
    where = " AND ".join(predicates)
    sql = cte + """
 /* production_baseline_export:public_companies */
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
        raise ProductionBaselineExportError("PUBLIC_COMPANY_PROJECTION_QUERY_FAILED") from exc


def _active_occurrences(connection: Any) -> list[dict[str, Any]]:
    store = connection._baseline_store
    try:
        cte = store._opportunity_cte(hybrid=True)
    except AttributeError:
        raise ProductionBaselineExportError("PUBLIC_PROJECTION_API_UNAVAILABLE")
    sql = cte + """
 , public_roots AS (SELECT DISTINCT root_job_id FROM opportunities)
 /* production_baseline_export:active_occurrences */
 SELECT o.source_id,o.source_job_key,o.job_id AS canonical_job_id,
        o.first_seen_at,o.last_seen_at,o.last_successful_snapshot_at
   FROM job_source_occurrences o
   JOIN public_roots p ON p.root_job_id=o.job_id
  WHERE o.active=1
  ORDER BY o.source_id,o.source_job_key
"""
    try:
        return _rows(connection.execute(sql))
    except Exception as exc:
        raise ProductionBaselineExportError("ACTIVE_OCCURRENCE_QUERY_FAILED") from exc


def _root_jobs(connection: Any) -> list[dict[str, Any]]:
    store = connection._baseline_store
    try:
        cte = store._opportunity_cte(hybrid=True)
    except AttributeError:
        raise ProductionBaselineExportError("PUBLIC_PROJECTION_API_UNAVAILABLE")
    sql = cte + """
 , public_roots AS (SELECT DISTINCT root_job_id FROM opportunities)
 /* production_baseline_export:root_jobs */
 SELECT j.job_id AS canonical_job_id,j.company,j.position,j.location,j.industry,
        j.batch,j.jiebie_years,j.requirements,j.apply_url,j.notice_url,
        j.deadline_status,j.deadline_at,j.deadline_raw,j.deadline_evidence,
        j.recruit_status,j.first_seen_at,j.last_change_at,j.canonical_url,
        j.source_job_id,j.requisition_id
   FROM jobs j JOIN public_roots p ON p.root_job_id=j.job_id
  ORDER BY j.job_id
"""
    try:
        return _rows(connection.execute(sql))
    except Exception as exc:
        raise ProductionBaselineExportError("ROOT_JOB_QUERY_FAILED") from exc


def _identity_rows(connection: Any) -> list[dict[str, Any]]:
    sql = """
 /* production_baseline_export:current_identities */
 SELECT i.source_id,i.source_record_key,i.canonical_job_id,i.raw_json,
        i.content_hash,i.source_updated_at,i.first_seen_at,i.last_seen_at,
        i.match_type,i.match_confidence
   FROM source_record_current_identities i
  ORDER BY i.source_id,i.canonical_job_id,i.source_record_key
"""
    try:
        return _rows(connection.execute(sql))
    except Exception as exc:
        raise ProductionBaselineExportError("CURRENT_IDENTITY_QUERY_FAILED") from exc


def _source_record_rows(connection: Any) -> list[dict[str, Any]]:
    sql = """
 /* production_baseline_export:source_records */
 SELECT r.source_id,r.job_id,r.source_record_key,r.raw_json,
        r.company,r.position,r.location,r.industry,r.requirements,
        r.apply_url,r.notice_url,r.deadline_at,r.deadline_raw,
        r.recruit_status,r.source_updated_at,r.first_seen_at,r.last_seen_at
   FROM job_source_records r
  ORDER BY r.source_id,r.job_id,r.source_record_key
"""
    try:
        return _rows(connection.execute(sql))
    except Exception as exc:
        raise ProductionBaselineExportError("SOURCE_RECORD_QUERY_FAILED") from exc


def _registry_rows(connection: Any) -> list[dict[str, Any]]:
    sql = """
 /* production_baseline_export:source_registry */
 SELECT source_id,company_id,company_name,ats_type,careers_url,review_status,
        sync_enabled
   FROM company_source_registry
  ORDER BY source_id
"""
    try:
        return _rows(connection.execute(sql))
    except Exception as exc:
        raise ProductionBaselineExportError("SOURCE_REGISTRY_QUERY_FAILED") from exc


def _mapping_rows(connection: Any) -> list[dict[str, Any]]:
    sql = """
 /* production_baseline_export:employer_source_mappings */
 SELECT employer_id,source_id,relationship_type,audience_scope,confidence,evidence
   FROM employer_source_mappings
  ORDER BY source_id,employer_id,audience_scope
"""
    try:
        return _rows(connection.execute(sql))
    except Exception as exc:
        raise ProductionBaselineExportError("EMPLOYER_SOURCE_MAPPING_QUERY_FAILED") from exc


def _alias_rows(connection: Any) -> list[dict[str, Any]]:
    sql = """
 /* production_baseline_export:employer_aliases */
 SELECT employer_id,alias_name,mapping_status
   FROM employer_aliases
  WHERE mapping_status='VERIFIED'
  ORDER BY employer_id,alias_id
"""
    try:
        return _rows(connection.execute(sql))
    except Exception as exc:
        raise ProductionBaselineExportError("EMPLOYER_ALIAS_QUERY_FAILED") from exc


def _raw_record(identity: Mapping[str, Any], source: Optional[Mapping[str, Any]],
                root: Mapping[str, Any], registry: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """Merge preserved source evidence; current identity wins over old snapshot."""
    source_raw = (_parse_raw_json(
        source.get("raw_json"), error_code="SOURCE_RECORD_RAW_JSON_INVALID")
                  if source is not None else {})
    identity_raw = _parse_raw_json(
        identity.get("raw_json"), error_code="CURRENT_IDENTITY_RAW_JSON_INVALID")
    merged: dict[str, Any] = {**source_raw, **identity_raw}
    scalar_fields = (
        "company", "position", "location", "industry", "requirements",
        "apply_url", "notice_url", "deadline_at", "deadline_raw", "recruit_status",
        "source_updated_at", "first_seen_at", "last_seen_at",
    )
    for field in scalar_fields:
        # An explicitly captured empty value is still evidence.  Only fill a
        # field that neither current identity nor source-record JSON captured.
        if field in source_raw or field in identity_raw:
            continue
        value = (source or {}).get(field)
        if value in (None, ""):
            value = root.get(field)
        if value not in (None, ""):
            merged[field] = _json_value(value)
    # These are canonical fields only used as missing evidence fallbacks; they
    # never decide identity or employer mapping.
    for field in ("canonical_url", "source_job_id", "requisition_id", "batch",
                  "jiebie_years"):
        if field not in merged and root.get(field) not in (None, ""):
            merged[field] = _json_value(root[field])
    reference = _first_nonempty(
        merged.get("source_reference"), merged.get("apply_url"),
        merged.get("application_url"), merged.get("canonical_url"),
        merged.get("official_url"), merged.get("source_url"), merged.get("raw_url"),
        merged.get("notice_url"), (source or {}).get("notice_url"),
        root.get("apply_url"), root.get("canonical_url"), root.get("notice_url"),
        (registry or {}).get("careers_url"),
    )
    if not reference:
        raise ProductionBaselineExportError("SOURCE_REFERENCE_UNRESOLVED")
    merged["source_reference"] = reference
    if (registry or {}).get("careers_url") and reference == registry.get("careers_url"):
        merged["source_reference_scope"] = "SOURCE_FEED"
    return merged


def _resolve_identity(occurrence: Mapping[str, Any], current_by_job: Mapping[tuple[str, str], list[dict[str, Any]]],
                      source_by_job: Mapping[tuple[str, str], list[dict[str, Any]]]) -> tuple[dict[str, Any], Optional[dict[str, Any]]]:
    source_id = _text(occurrence.get("source_id"))
    root_id = _text(occurrence.get("canonical_job_id"))
    occurrence_key = _text(occurrence.get("source_job_key"))
    if not source_id or not root_id or not occurrence_key:
        raise ProductionBaselineExportError("ACTIVE_OCCURRENCE_IDENTITY_UNRESOLVED")
    candidates = current_by_job.get((source_id, root_id), [])
    exact = [row for row in candidates if _text(row.get("source_record_key")) == occurrence_key]
    if len(exact) == 1:
        source_candidates = source_by_job.get((source_id, root_id), [])
        source = next((row for row in source_candidates
                       if _text(row.get("source_record_key")) == occurrence_key), None)
        return exact[0], source
    compatible = [row for row in candidates if _legacy_identity_compatible(
        occurrence_key, _text(row.get("source_record_key")))]
    if len(compatible) == 1:
        source_candidates = source_by_job.get((source_id, root_id), [])
        identity_key = _text(compatible[0].get("source_record_key"))
        source = next((row for row in source_candidates
                       if _text(row.get("source_record_key")) == identity_key
                       or _legacy_identity_compatible(
                           occurrence_key, _text(row.get("source_record_key")))), None)
        return compatible[0], source
    source_candidates = source_by_job.get((source_id, root_id), [])
    exact_source = [row for row in source_candidates
                    if _text(row.get("source_record_key")) == occurrence_key]
    if len(exact_source) == 1:
        row = exact_source[0]
        # The source-record key is authoritative when current identity history
        # is absent; do not derive one from title/company.
        return {
            "source_id": source_id,
            "source_record_key": _text(row.get("source_record_key")),
            "canonical_job_id": root_id,
            "raw_json": row.get("raw_json"),
            "content_hash": row.get("content_hash"),
            "source_updated_at": row.get("source_updated_at"),
        }, row
    raise ProductionBaselineExportError(
        "ACTIVE_OCCURRENCE_IDENTITY_UNRESOLVED",
        f"{source_id}:{occurrence_key}")


def build_export_payload(*, public_opportunities: Iterable[Mapping[str, Any]],
                         public_companies: Iterable[Mapping[str, Any]],
                         root_jobs: Iterable[Mapping[str, Any]],
                         active_occurrences: Iterable[Mapping[str, Any]],
                         identities: Iterable[Mapping[str, Any]],
                         source_records: Iterable[Mapping[str, Any]],
                         source_registry: Iterable[Mapping[str, Any]] = (),
                         employer_source_mappings: Iterable[Mapping[str, Any]] = (),
                         employer_aliases: Iterable[Mapping[str, Any]] = (),
                         exported_at: Optional[str] = None,
                         expected_public_jobs: int = EXPECTED_PUBLIC_JOBS,
                         expected_public_companies: int = EXPECTED_PUBLIC_COMPANIES) -> dict[str, Any]:
    """Pure transformation layer used by the DB exporter and focused tests."""
    opportunities = [_row_dict(row) for row in public_opportunities]
    companies = [_row_dict(row) for row in public_companies]
    roots: dict[str, dict[str, Any]] = {}
    for row in root_jobs:
        item = _row_dict(row)
        key = _text(item.get("canonical_job_id"))
        if not key:
            raise ProductionBaselineExportError("ROOT_JOB_ID_MISSING")
        if key in roots:
            raise ProductionBaselineExportError("DUPLICATE_ROOT_JOB", key)
        roots[key] = item
    public_ids: set[str] = set()
    public_to_root: dict[str, str] = {}
    root_public_ids: dict[str, set[str]] = defaultdict(set)
    root_employers: dict[str, set[str]] = defaultdict(set)
    root_statuses: dict[str, list[str]] = defaultdict(list)
    for row in opportunities:
        public_id = _text(row.get("job_id"))
        root_id = _text(row.get("root_job_id"))
        employer_id = _text(row.get("canonical_employer_id"))
        if not public_id or not root_id:
            raise ProductionBaselineExportError("PUBLIC_PROJECTION_ID_MISSING")
        if not employer_id:
            raise ProductionBaselineExportError("PUBLIC_PROJECTION_EMPLOYER_UNRESOLVED", root_id)
        prior_root = public_to_root.get(public_id)
        if prior_root and prior_root != root_id:
            raise ProductionBaselineExportError("PUBLIC_JOB_ID_AMBIGUOUS", public_id)
        public_ids.add(public_id)
        public_to_root[public_id] = root_id
        root_public_ids[root_id].add(public_id)
        root_employers[root_id].add(employer_id)
        root_statuses[root_id].append(_public_status(row))
    if len(public_ids) != int(expected_public_jobs):
        raise ProductionBaselineExportError(
            "PUBLIC_JOB_COUNT_MISMATCH", f"expected={expected_public_jobs},actual={len(public_ids)}")
    public_company_ids = {_text(row.get("employer_id")) for row in companies}
    if "" in public_company_ids:
        raise ProductionBaselineExportError("PUBLIC_COMPANY_ID_MISSING")
    if len(public_company_ids) != int(expected_public_companies):
        raise ProductionBaselineExportError(
            "PUBLIC_COMPANY_COUNT_MISMATCH",
            f"expected={expected_public_companies},actual={len(public_company_ids)}")
    for root_id, employer_ids in root_employers.items():
        if len(employer_ids) != 1:
            raise ProductionBaselineExportError("PUBLIC_ROOT_EMPLOYER_AMBIGUOUS", root_id)
        if root_id not in roots:
            raise ProductionBaselineExportError("PUBLIC_ROOT_JOB_UNRESOLVED", root_id)
        if next(iter(employer_ids)) not in public_company_ids:
            raise ProductionBaselineExportError("PUBLIC_JOB_COMPANY_NOT_IN_PROJECTION", root_id)

    governed: dict[str, dict[str, Any]] = {}
    aliases_by_employer: dict[str, list[str]] = defaultdict(list)
    for row in employer_aliases:
        item = _row_dict(row)
        if (_text(item.get("mapping_status")).upper() == "VERIFIED"
                and _text(item.get("alias_name"))):
            aliases_by_employer[_text(item.get("employer_id"))].append(
                _text(item.get("alias_name")))
    for row in companies:
        item = _row_dict(row)
        employer_id = _text(item.get("employer_id"))
        name = _text(item.get("canonical_name"))
        if not employer_id or not name:
            raise ProductionBaselineExportError("GOVERNED_EMPLOYER_INVALID", employer_id)
        if _unsafe_public_name(name):
            raise ProductionBaselineExportError("UNSAFE_PUBLIC_EMPLOYER_NAME", employer_id)
        if employer_id in governed:
            raise ProductionBaselineExportError("DUPLICATE_GOVERNED_EMPLOYER", employer_id)
        if _text(item.get("employer_status") or "ACTIVE").upper() != "ACTIVE":
            raise ProductionBaselineExportError("PUBLIC_COMPANY_GOVERNANCE_INVALID", employer_id)
        if _text(item.get("mapping_status") or "MAPPED").upper() != "MAPPED":
            raise ProductionBaselineExportError("PUBLIC_COMPANY_GOVERNANCE_INVALID", employer_id)
        governed[employer_id] = {
            "employer_id": employer_id,
            "canonical_name": name,
            "employer_status": _text(item.get("employer_status") or "ACTIVE"),
            "mapping_status": _text(item.get("mapping_status") or "MAPPED"),
            "verified_aliases": sorted(set(aliases_by_employer.get(employer_id, []))),
        }
    if public_company_ids - set(governed):
        raise ProductionBaselineExportError("PUBLIC_COMPANY_NOT_GOVERNED")

    registry_by_source: dict[str, dict[str, Any]] = {}
    for row in source_registry:
        item = _row_dict(row)
        source_id = _text(item.get("source_id"))
        if not source_id:
            continue
        if source_id in registry_by_source:
            raise ProductionBaselineExportError("DUPLICATE_SOURCE_REGISTRY", source_id)
        registry_by_source[source_id] = item
    mapped_pairs = {
        (_text(row.get("source_id")), _text(row.get("employer_id"))): _row_dict(row)
        for row in employer_source_mappings
        if _text(row.get("source_id")) and _text(row.get("employer_id"))
    }
    current_by_job: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in identities:
        item = _row_dict(row)
        current_by_job[(_text(item.get("source_id")), _text(item.get("canonical_job_id")))].append(item)
    source_by_job: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in source_records:
        item = _row_dict(row)
        source_by_job[(_text(item.get("source_id")), _text(item.get("job_id")))].append(item)

    occurrences = [_row_dict(row) for row in active_occurrences]
    identity_output: list[dict[str, Any]] = []
    occurrence_output: list[dict[str, Any]] = []
    binding_pairs: set[tuple[str, str]] = set()
    seen_identity: dict[tuple[str, str], str] = {}
    seen_occurrence_identity: dict[tuple[str, str], str] = {}
    for occurrence in occurrences:
        root_id = _text(occurrence.get("canonical_job_id"))
        # Only the exact public projection is eligible for this baseline.
        if root_id not in root_public_ids:
            continue
        identity, source = _resolve_identity(occurrence, current_by_job, source_by_job)
        source_id = _text(occurrence.get("source_id"))
        identity_key = _text(identity.get("source_record_key"))
        if (not identity_key or len(identity_key) > 500 or "\x00" in identity_key
                or identity_key.startswith("fingerprint:")):
            raise ProductionBaselineExportError("SOURCE_RECORD_KEY_UNRESOLVED")
        claim = (source_id, identity_key)
        occurrence_claim = (source_id, _text(occurrence.get("source_job_key")))
        prior_occurrence = seen_occurrence_identity.get(occurrence_claim)
        if prior_occurrence and prior_occurrence != identity_key:
            raise ProductionBaselineExportError(
                "ACTIVE_OCCURRENCE_IDENTITY_AMBIGUOUS",
                f"{source_id}:{occurrence_claim[1]}")
        seen_occurrence_identity[occurrence_claim] = identity_key
        prior = seen_identity.get(claim)
        if prior and prior != root_id:
            raise ProductionBaselineExportError("CONFLICTING_SOURCE_IDENTITY", f"{source_id}:{identity_key}")
        if prior:
            # One source identity may not be represented by two active
            # occurrence keys: the importer would quarantine one as
            # unresolved and the baseline would no longer be complete.
            raise ProductionBaselineExportError(
                "ACTIVE_OCCURRENCE_IDENTITY_AMBIGUOUS",
                f"{source_id}:{identity_key}")
        seen_identity[claim] = root_id
        employer_id = next(iter(root_employers[root_id]))
        registry = registry_by_source.get(source_id)
        raw = _raw_record(identity, source, roots[root_id], registry)
        raw["source_record_key"] = identity_key
        raw["canonical_employer_id"] = employer_id
        raw["canonical_employer_name"] = governed[employer_id]["canonical_name"]
        raw["job_id"] = root_id
        raw["_governed_employer_binding"] = True
        registry_verified = bool(
            registry and _text(registry.get("review_status")).lower() == "verified"
            and (_text(registry.get("company_id")) == employer_id
                 or (source_id, employer_id) in mapped_pairs))
        raw["_governed_source_name_verified"] = registry_verified
        identity_output.append({
            "source_id": source_id,
            "source_record_key": identity_key,
            "canonical_job_id": root_id,
            "canonical_employer_id": employer_id,
            "source_reference": raw["source_reference"],
            "raw": raw,
        })
        occurrence_output.append({
            "source_id": source_id,
            "source_job_key": _text(occurrence.get("source_job_key")),
            "canonical_job_id": root_id,
            "active": True,
            "last_seen_at": occurrence.get("last_seen_at"),
            "last_successful_snapshot_at": occurrence.get("last_successful_snapshot_at"),
        })
        binding_pairs.add((source_id, employer_id))

    binding_output = []
    for source_id, employer_id in sorted(binding_pairs):
        registry = registry_by_source.get(source_id) or {}
        mapping = mapped_pairs.get((source_id, employer_id)) or {}
        source_name = _first_nonempty(registry.get("company_name"), governed[employer_id]["canonical_name"])
        binding_output.append({
            "source_id": source_id,
            "canonical_employer_id": employer_id,
            "provider": _first_nonempty(registry.get("ats_type"), "production_export"),
            "source_name": source_name,
            "source_name_verified": bool(
                _text(registry.get("review_status")).lower() == "verified"
                and (_text(registry.get("company_id")) == employer_id or mapping)),
            "binding_basis": "PUBLIC_ROOT_ACTIVE_OCCURRENCE",
        })

    jobs_output = []
    for root_id in sorted(root_public_ids):
        employer_id = next(iter(root_employers[root_id]))
        root = roots[root_id]
        jobs_output.append({
            "canonical_job_id": root_id,
            "canonical_employer_id": employer_id,
            "public_visible": True,
            "public_status": _first_nonempty(
                root.get("recruit_status"), root.get("deadline_status"),
                *(root_statuses.get(root_id) or []), "UNKNOWN"),
            "public_job_ids": sorted(root_public_ids[root_id]),
            "public_company_name": governed[employer_id]["canonical_name"],
        })
    payload = {
        "format_version": FORMAT_VERSION,
        "schema_version": SCHEMA_VERSION,
        "provenance": {
            "read_only": True,
            "transaction_isolation": "REPEATABLE_READ",
            "exported_at": exported_at or _now_utc(),
            "exporter": "production_baseline_export_v1",
            "public_projection": "store._opportunity_cte(hybrid=True)",
            "company_projection": "store._employer_catalog_cte(hybrid=True)+public_predicates",
            "identity_policy": "active_occurrence_exact_current_identity_or_source_record",
        },
        "public_projection": {
            "public_job_ids": sorted(public_ids),
            "public_company_ids": sorted(public_company_ids),
        },
        "jobs": jobs_output,
        "governed_employers": [governed[key] for key in sorted(governed)],
        "source_bindings": binding_output,
        "identities": sorted(identity_output,
                              key=lambda row: (row["source_id"], row["source_record_key"])),
        "active_occurrences": sorted(
            occurrence_output,
            key=lambda row: (row["source_id"], row["source_job_key"])),
    }
    return payload


def export_from_connection(connection: Any, *, store_module: Any = None,
                           expected_public_jobs: int = EXPECTED_PUBLIC_JOBS,
                           expected_public_companies: int = EXPECTED_PUBLIC_COMPANIES,
                           exported_at: Optional[str] = None) -> dict[str, Any]:
    """Export one snapshot using an already-open connection.

    The caller owns closing the connection.  This function never commits and
    always leaves rollback to the caller, allowing the pool facade to discard
    the read-only transaction safely.
    """
    _require_backend(connection)
    _begin_read_only(connection)
    _schema_preflight(connection)
    if store_module is not None:
        setattr(connection, "_baseline_store", store_module)
    # The store module is explicit so a long-lived connection cannot
    # accidentally use a different public SQL implementation.
    if not hasattr(connection, "_baseline_store"):
        raise ProductionBaselineExportError("STORE_CONTEXT_REQUIRED")
    return build_export_payload(
        public_opportunities=_public_opportunities(connection),
        public_companies=_public_companies(connection),
        root_jobs=_root_jobs(connection),
        active_occurrences=_active_occurrences(connection),
        identities=_identity_rows(connection),
        source_records=_source_record_rows(connection),
        source_registry=_registry_rows(connection),
        employer_source_mappings=_mapping_rows(connection),
        employer_aliases=_alias_rows(connection),
        exported_at=exported_at,
        expected_public_jobs=expected_public_jobs,
        expected_public_companies=expected_public_companies,
    )


def export_from_store(*, expected_public_jobs: int = EXPECTED_PUBLIC_JOBS,
                      expected_public_companies: int = EXPECTED_PUBLIC_COMPANIES,
                      exported_at: Optional[str] = None) -> dict[str, Any]:
    """Open the deployed store connection, export, rollback, and close."""
    try:
        import store  # imported only when the deployed CLI is invoked
    except Exception as exc:
        raise ProductionBaselineExportError("STORE_IMPORT_FAILED") from exc
    connection = store.conn()
    # Attach the exact deployed store module for the projection API without
    # changing the connection implementation or issuing a database write.
    setattr(connection, "_baseline_store", store)
    try:
        return export_from_connection(
            connection,
            store_module=store,
            expected_public_jobs=expected_public_jobs,
            expected_public_companies=expected_public_companies,
            exported_at=exported_at,
        )
    finally:
        try:
            connection.rollback()
        finally:
            connection.close()


def _write_json(payload: Mapping[str, Any], output: str) -> None:
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    if output in ("", "-"):
        sys.stdout.write(text)
        return
    path = Path(output)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name("." + path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only JobRadar production baseline export")
    parser.add_argument("--output", default="-", help="JSON path, or - for stdout")
    parser.add_argument("--expected-public-jobs", type=int, default=EXPECTED_PUBLIC_JOBS)
    parser.add_argument("--expected-public-companies", type=int, default=EXPECTED_PUBLIC_COMPANIES)
    args = parser.parse_args(argv)
    try:
        payload = export_from_store(
            expected_public_jobs=args.expected_public_jobs,
            expected_public_companies=args.expected_public_companies,
        )
        _write_json(payload, args.output)
    except ProductionBaselineExportError as exc:
        print(f"ERROR={exc.code}", file=sys.stderr)
        return 2
    except Exception:
        # Never print database URLs, driver details, or raw source payloads from
        # an unexpected exception on an operator terminal.
        print("ERROR=PRODUCTION_BASELINE_EXPORT_FAILED", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
