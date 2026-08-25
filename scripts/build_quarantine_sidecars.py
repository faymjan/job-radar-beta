#!/usr/bin/env python3
"""Build fail-closed quarantine sidecars from a production read-only export.

The builder is deliberately database-free.  It joins a current production
export to a residual/quarantine artifact and emits only facts present in those
inputs.  It never guesses a source identity, membership, or employer.  Any
missing or contradictory evidence is retained as a blocking sidecar and is
reported by the same evaluator used by the baseline gate.

Typical use::

    python scripts/build_quarantine_sidecars.py \
      --export .runtime/production-export.json.gz \
      --residual .runtime/current-residual.json \
      --out-dir .runtime/quarantine-sidecars-<timestamp>

The command is intentionally read-only with respect to PostgreSQL and source
systems.  Output is private runtime evidence, never an apply release.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable, Mapping


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from baseline_quarantine import (  # noqa: E402
    ROOT_QUARANTINE_CONTRACT_VERSION,
    audit_root_quarantine_sidecars,
    evaluate_root_quarantine,
)


BUILDER_VERSION = "quarantine-sidecar-builder-v1"
DEFAULT_SCHEMA_VERSION = "0030"
DEFAULT_EXPECTED_ROOTS = 636
DEFAULT_EXPECTED_PUBLIC_JOBS = 2_598
_IDENTITY_PREFIX = "source_record_key:"
_ROOT_FIELDS = ("stable_root_job_id", "root_job_id", "canonical_job_id")
_JOB_FIELDS = ("stable_job_id", "public_job_id", "job_id", "opening_id")


class SidecarBuildError(ValueError):
    """Stable fail-closed input or lineage error."""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(f"{self.code}: {self.detail}" if detail else self.code)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _boolish(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if value in (1, "1", "true", "True", "TRUE"):
        return True
    if value in (0, "0", "false", "False", "FALSE"):
        return False
    return None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _load_json(path: Path) -> Any:
    if not path.is_file():
        raise SidecarBuildError("INPUT_FILE_MISSING", str(path))
    try:
        if path.suffix.casefold() == ".gz":
            with gzip.open(path, "rt", encoding="utf-8") as handle:
                return json.load(handle)
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise SidecarBuildError("INPUT_JSON_INVALID", str(path)) from exc


def _load_residual(path: Path) -> Any:
    if path.suffix.casefold() != ".jsonl":
        return _load_json(path)
    rows = []
    try:
        with path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                try:
                    value = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise SidecarBuildError(
                        "RESIDUAL_JSONL_INVALID", f"line {line_number}") from exc
                if not isinstance(value, Mapping):
                    raise SidecarBuildError(
                        "RESIDUAL_JSONL_ROW_INVALID", f"line {line_number}")
                rows.append(dict(value))
    except OSError as exc:
        raise SidecarBuildError("INPUT_FILE_READ_FAILED", str(path)) from exc
    return rows


def _as_rows(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [dict(item) for item in value if isinstance(item, Mapping)]


def _projection_rows(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    projection = payload.get("public_projection") or payload.get("projection") or {}
    if not isinstance(projection, Mapping):
        raise SidecarBuildError("PUBLIC_PROJECTION_INVALID")
    rows = _as_rows(projection.get("opportunities"))
    if not rows:
        rows = _as_rows(payload.get("opportunities"))
    if not rows:
        raise SidecarBuildError("PUBLIC_PROJECTION_OPPORTUNITIES_REQUIRED")
    return rows


def _tables(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    value = payload.get("tables") or {}
    if not isinstance(value, Mapping):
        raise SidecarBuildError("EXPORT_TABLES_INVALID")
    return value


def _schema_check(payload: Mapping[str, Any], expected_schema: str) -> None:
    if not isinstance(payload, Mapping):
        raise SidecarBuildError("EXPORT_PAYLOAD_INVALID")
    actual = _text(payload.get("schema_version"))
    if actual != expected_schema:
        raise SidecarBuildError("EXPORT_SCHEMA_VERSION_MISMATCH", actual or "missing")
    provenance = payload.get("provenance") or {}
    if not isinstance(provenance, Mapping) or provenance.get("read_only") is not True:
        raise SidecarBuildError("EXPORT_READ_ONLY_PROVENANCE_REQUIRED")
    if _text(provenance.get("transaction_isolation")) not in {
            "REPEATABLE_READ", "SERIALIZABLE", "READ_COMMITTED"}:
        raise SidecarBuildError("EXPORT_TRANSACTION_ISOLATION_REQUIRED")


def _first_text(row: Mapping[str, Any], fields: Iterable[str]) -> str:
    for field in fields:
        value = _text(row.get(field))
        if value:
            return value
    return ""


def _residual_rows(payload: Any) -> tuple[list[dict[str, Any]], set[str]]:
    """Return residual rows and explicit quarantine roots, fail-closed.

    Aggregate-only reports are intentionally rejected: a count cannot prove
    root membership.  A row-level artifact may use any of the stable-key
    aliases used by the preceding recovery stages.
    """

    if isinstance(payload, list):
        return _as_rows(payload), set()
    if not isinstance(payload, Mapping):
        raise SidecarBuildError("RESIDUAL_PAYLOAD_INVALID")
    rows: list[dict[str, Any]] = []
    for key in ("residual_rows", "quarantine_rows", "rows", "records", "roots"):
        candidate = payload.get(key)
        if isinstance(candidate, list):
            rows = _as_rows(candidate)
            if rows:
                break
    explicit: set[str] = set()
    for key in (
            "quarantined_root_ids", "quarantine_root_ids", "root_ids",
            "quarantined_roots", "quarantine_roots"):
        candidate = payload.get(key)
        if isinstance(candidate, list):
            explicit.update(_text(item) for item in candidate if _text(item))
        elif isinstance(candidate, Mapping):
            explicit.update(_text(item) for item in candidate if _text(item))
    if not rows and not explicit:
        raise SidecarBuildError("RESIDUAL_ROOT_MEMBERSHIP_REQUIRED")
    return rows, explicit


def _root_and_job(row: Mapping[str, Any]) -> tuple[str, str]:
    root = _first_text(row, _ROOT_FIELDS)
    # Prefer explicit child aliases.  The historical residual query exposes
    # its canonical root under a generic ``job_id`` column; when that value is
    # the root itself it is an audit key, not a declared public opening.
    job = _first_text(row, ("stable_job_id", "public_job_id", "opening_id"))
    if not job:
        legacy_job = _text(row.get("job_id"))
        if legacy_job and legacy_job != root:
            job = legacy_job
    return root, job


def _reason_codes(row: Mapping[str, Any]) -> set[str]:
    reasons: set[str] = set()
    raw = row.get("reason_codes") or row.get("reasons")
    if isinstance(raw, str):
        reasons.update(_text(item) for item in re.split(r"[;,|]", raw) if _text(item))
    elif isinstance(raw, list):
        reasons.update(_text(item) for item in raw if _text(item))
    for field in ("conflict_reason", "reason", "status", "requested_decision"):
        value = _text(row.get(field))
        if value:
            reasons.update(_text(item) for item in re.split(r"[;,|]", value) if _text(item))
    return reasons


def _normalize_identity(value: Any) -> str:
    value = _text(value)
    if not value:
        return ""
    return value if ":" in value else _IDENTITY_PREFIX + value


def _normalize_source_job_identity(value: Any) -> str:
    """Preserve an anchored occurrence key as a typed source identity."""

    value = _text(value)
    if not value:
        return ""
    return value if value.startswith("source_job_key:") else "source_job_key:" + value


def _raw_object(value: Any) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return {}
        return parsed if isinstance(parsed, Mapping) else {}
    return {}


def _candidate_record_keys(row: Mapping[str, Any]) -> set[str]:
    raw = _raw_object(row.get("raw_json") or row.get("raw"))
    values = set()
    # ``incoming_job_id`` is the canonical job identity in the production
    # compatibility table, not a source-record identity. Treating it as a
    # second source key makes an otherwise unique source record look
    # ambiguous (for example, ``source_record_key:recv...`` plus
    # ``source_record_key:j_...``). Missing native keys remain fail-closed.
    for field in ("source_record_key", "record_key", "source_record_id"):
        value = _text(row.get(field) or raw.get(field))
        if value:
            values.add(_normalize_identity(value))
    provider_id = _text(raw.get("_provider_record_id") or raw.get("provider_record_id"))
    if provider_id:
        values.add(_normalize_identity(provider_id))
    return values


def _index_lineage_tables(payload: Mapping[str, Any]) -> tuple[
        dict[str, list[dict[str, Any]]],
        dict[tuple[str, str], list[dict[str, Any]]],
        dict[tuple[str, str], list[dict[str, Any]]],
        dict[tuple[str, str], list[dict[str, Any]]]]:
    tables = _tables(payload)
    occurrences: dict[str, list[dict[str, Any]]] = defaultdict(list)
    current: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    records: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    records_by_key: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in _as_rows(tables.get("job_source_occurrences")):
        root = _text(row.get("job_id") or row.get("canonical_job_id"))
        source = _text(row.get("source_id"))
        if root and source and _boolish(row.get("active")) is not False:
            occurrences[root].append(row)
    for row in _as_rows(tables.get("source_record_current_identities")):
        source = _text(row.get("source_id"))
        root = _text(row.get("canonical_job_id") or row.get("job_id"))
        if source and root:
            current[(source, root)].append(row)
            for key in _candidate_record_keys(row):
                records_by_key[(source, key)].append(row)
    for row in _as_rows(tables.get("job_source_records")):
        source = _text(row.get("source_id"))
        root = _text(row.get("job_id") or row.get("canonical_job_id"))
        if source and root:
            records[(source, root)].append(row)
            for key in _candidate_record_keys(row):
                records_by_key[(source, key)].append(row)
    return occurrences, current, records, records_by_key


def _lineage_for_root(
        root: str,
        occurrences: Mapping[str, list[dict[str, Any]]],
        current: Mapping[tuple[str, str], list[dict[str, Any]]],
        records: Mapping[tuple[str, str], list[dict[str, Any]]],
        ) -> tuple[list[dict[str, str]], bool, bool, set[str]]:
    """Resolve source lineage conservatively for one root."""

    root_occurrences = occurrences.get(root, [])
    if not root_occurrences:
        return [], False, False, {"SOURCE_IDENTITY_UNRESOLVED"}
    lineage: set[tuple[str, str]] = set()
    reasons: set[str] = set()
    history_complete = True
    stable = True
    for occurrence in root_occurrences:
        source = _text(occurrence.get("source_id"))
        occurrence_key = _text(occurrence.get("source_job_key"))
        candidates: set[str] = set()
        rows = current.get((source, root), [])
        # Prefer an identity that is anchored to this occurrence key when
        # several current identity rows exist for one source/root.
        keyed = []
        for row in rows:
            keys = _candidate_record_keys(row)
            raw = _raw_object(row.get("raw_json"))
            native = {
                _text(raw.get("source_job_key")),
                _text(raw.get("job_key")),
                _text(row.get("source_job_key")),
            }
            if occurrence_key and occurrence_key in native:
                keyed.extend(keys)
        if keyed:
            candidates.update(keyed)
        elif len(rows) == 1:
            candidates.update(_candidate_record_keys(rows[0]))
        elif rows:
            # Multiple identities are safe only if they are all explicit and
            # distinct; the occurrence still needs a unique anchor.
            union = set().union(*(_candidate_record_keys(row) for row in rows))
            if len(union) == 1:
                candidates.update(union)
        if not candidates:
            source_rows = records.get((source, root), [])
            keyed = []
            for row in source_rows:
                keys = _candidate_record_keys(row)
                native = {
                    _text(row.get("source_job_key")),
                    _text(row.get("source_job_id")),
                    _text(_raw_object(row.get("raw_json")).get("source_job_key")),
                }
                if occurrence_key and occurrence_key in native:
                    keyed.extend(keys)
            if keyed:
                candidates.update(keyed)
            elif len(source_rows) == 1:
                candidates.update(_candidate_record_keys(source_rows[0]))
            elif source_rows:
                union = set().union(*(_candidate_record_keys(row) for row in source_rows))
                if len(union) == 1:
                    candidates.update(union)
            # Legacy rows may have no stored source_record_key at all.  The
            # existing recovery contract permits the exact active occurrence
            # key when it is anchored to one source/root record.  Keep this
            # typed as source_job_key; do not synthesize a source_record_key.
            if not candidates and len(source_rows) == 1 and occurrence_key:
                candidates.add(_normalize_source_job_identity(occurrence_key))
        if len(candidates) != 1:
            stable = False
            reasons.add("SOURCE_IDENTITY_UNRESOLVED")
            history_complete = False if not rows and not records.get((source, root) ) else history_complete
            continue
        identity = next(iter(candidates))
        lineage.add((source, identity))
    return [
        {"source_id": source, "source_identity": identity}
        for source, identity in sorted(lineage)
    ], stable and bool(lineage), history_complete and bool(lineage), reasons


def _global_identity_collisions(
        lineage_by_root: Mapping[str, list[dict[str, str]]]) -> dict[tuple[str, str], set[str]]:
    owners: dict[tuple[str, str], set[str]] = defaultdict(set)
    for root, lineage in lineage_by_root.items():
        for item in lineage:
            pair = (_text(item.get("source_id")), _text(item.get("source_identity")))
            if all(pair):
                owners[pair].add(root)
    return {pair: roots for pair, roots in owners.items() if len(roots) > 1}


def _explicit_surface_flag(row: Mapping[str, Any], *fields: str) -> bool | None:
    for field in fields:
        if field in row:
            parsed = _boolish(row.get(field))
            if parsed is not None:
                return parsed
    return None


def build_sidecars(
        export_payload: Mapping[str, Any], residual_payload: Any, *,
        expected_root_count: int = DEFAULT_EXPECTED_ROOTS,
        expected_public_job_count: int = DEFAULT_EXPECTED_PUBLIC_JOBS,
        expected_schema: str = DEFAULT_SCHEMA_VERSION,
        ) -> dict[str, Any]:
    """Build and audit root/public-job sidecars without external writes."""

    _schema_check(export_payload, expected_schema)
    opportunities = _projection_rows(export_payload)
    rows_by_root: dict[str, list[dict[str, Any]]] = defaultdict(list)
    row_by_job: dict[str, dict[str, Any]] = {}
    duplicate_jobs: set[str] = set()
    for row in opportunities:
        root = _text(row.get("root_job_id"))
        job = _text(row.get("job_id") or row.get("opening_id"))
        if not root or not job:
            continue
        if job in row_by_job and _text(row_by_job[job].get("root_job_id")) != root:
            duplicate_jobs.add(job)
        row_by_job[job] = row
        rows_by_root[root].append(row)
    if not row_by_job:
        raise SidecarBuildError("PUBLIC_JOB_MEMBERSHIP_REQUIRED")

    residual_rows, explicit_roots = _residual_rows(residual_payload)
    residual_roots: set[str] = set(explicit_roots)
    residual_jobs_by_root: dict[str, set[str]] = defaultdict(set)
    reasons_by_root: dict[str, set[str]] = defaultdict(set)
    resolution_statuses_by_root: dict[str, set[str]] = defaultdict(set)
    residual_source_job_keys_by_root: dict[str, set[str]] = defaultdict(set)
    for row in residual_rows:
        root, job = _root_and_job(row)
        if root:
            residual_roots.add(root)
            reasons_by_root[root].update(_reason_codes(row))
            status = _text(
                row.get("current_employer_resolution_status")
                or row.get("v3_residual_status")
                or row.get("employer_resolution_status")
            )
            if status:
                resolution_statuses_by_root[root].add(status)
            source_job_key = _text(row.get("source_job_key"))
            if source_job_key:
                residual_source_job_keys_by_root[root].add(source_job_key)
            if job:
                residual_jobs_by_root[root].add(job)
    if not residual_roots:
        raise SidecarBuildError("RESIDUAL_ROOT_MEMBERSHIP_REQUIRED")
    missing_roots = sorted(root for root in residual_roots if root not in rows_by_root)
    if missing_roots:
        raise SidecarBuildError("RESIDUAL_ROOT_NOT_IN_PRODUCTION_EXPORT", ",".join(missing_roots[:8]))
    if len(residual_roots) != int(expected_root_count):
        raise SidecarBuildError(
            "RESIDUAL_ROOT_COUNT_MISMATCH",
            f"expected={expected_root_count} actual={len(residual_roots)}")

    lineage_occurrences, current, records, _ = _index_lineage_tables(export_payload)
    lineage_by_root: dict[str, list[dict[str, str]]] = {}
    lineage_stable_by_root: dict[str, bool] = {}
    history_by_root: dict[str, bool] = {}
    lineage_reasons: dict[str, set[str]] = defaultdict(set)
    for root in sorted(residual_roots):
        lineage, stable, history, reasons = _lineage_for_root(
            root, lineage_occurrences, current, records)
        lineage_by_root[root] = lineage
        lineage_stable_by_root[root] = stable
        history_by_root[root] = history
        lineage_reasons[root].update(reasons)
    collisions = _global_identity_collisions(lineage_by_root)
    for roots in collisions.values():
        for root in roots:
            lineage_stable_by_root[root] = False
            lineage_reasons[root].add("GLOBAL_SOURCE_IDENTITY_COLLISION")

    public_sidecars: list[dict[str, Any]] = []
    root_sidecars: list[dict[str, Any]] = []
    membership_errors: list[str] = []
    for root in sorted(residual_roots):
        members = sorted(rows_by_root[root], key=lambda item: _text(item.get("job_id")))
        observed_ids = {_text(row.get("job_id") or row.get("opening_id")) for row in members}
        declared_ids = residual_jobs_by_root.get(root, set())
        if declared_ids and declared_ids != observed_ids:
            membership_errors.append(root)
        reasons = set(reasons_by_root.get(root) or {"QUARANTINE_REASON_UNSPECIFIED"})
        reasons.update(lineage_reasons[root])
        if duplicate_jobs & observed_ids:
            reasons.add("PUBLIC_JOB_MEMBERSHIP_CONFLICT")
        source_ids = sorted({
            _text(item.get("source_id")) for item in lineage_by_root[root]
            if _text(item.get("source_id"))
        })
        current_source_job_keys = {
            _text(item.get("source_job_key"))
            for item in lineage_occurrences.get(root, [])
            if _text(item.get("source_job_key"))
        }
        residual_source_job_keys = residual_source_job_keys_by_root.get(root, set())
        source_job_keys = sorted(current_source_job_keys | residual_source_job_keys)
        source_job_key_provenance = []
        if current_source_job_keys:
            source_job_key_provenance.append("PRODUCTION_ACTIVE_OCCURRENCE")
        if residual_source_job_keys:
            source_job_key_provenance.append("FROZEN_V3_RESIDUAL")
        source_lineage_keys = sorted({
            _text(item.get("source_identity")) for item in lineage_by_root[root]
            if _text(item.get("source_identity"))
        })
        resolution_statuses = sorted(resolution_statuses_by_root.get(root, set()))
        lineage_status = (
            "STABLE" if lineage_stable_by_root[root] and root not in membership_errors
            else "UNRESOLVED"
        )
        openings = []
        for row in members:
            job = _text(row.get("job_id") or row.get("opening_id"))
            explicit_public = _explicit_surface_flag(row, "public_visible", "public_visibility")
            explicit_search = _explicit_surface_flag(row, "search_enabled", "search")
            explicit_recommendation = _explicit_surface_flag(
                row, "recommendation_enabled", "recommendation")
            if any(value is True for value in (
                    explicit_public, explicit_search, explicit_recommendation)):
                reasons.add("PUBLIC_STATE_CONFLICT")
            opening = {
                "root_job_id": root,
                "public_job_id": job,
                "public_visible": False,
                "search_enabled": False,
                "recommendation_enabled": False,
            }
            openings.append(opening)
            public_sidecars.append({
                "contract_version": ROOT_QUARANTINE_CONTRACT_VERSION,
                "stable_job_id": job,
                "public_job_id": job,
                "stable_root_job_id": root,
                "public_visible": False,
                "public_visibility": False,
                "search_enabled": False,
                "search_eligibility": False,
                "recommendation_enabled": False,
                "recommendation_eligibility": False,
                "closed_allowed": False,
                "reopened_allowed": False,
                "missing_streak_closure_allowed": False,
                "missing_streak_behavior": "CLOSURE_BLOCKED_WHILE_QUARANTINED",
                "fetch_failed_is_closed": False,
                "automatic_production_apply": False,
                "cross_root_isolated": job not in duplicate_jobs,
                "closure_eligibility": False,
                "reopen_eligibility": False,
            })
        if not openings:
            reasons.add("PUBLIC_JOB_MEMBERSHIP_INCOMPLETE")
        root_sidecars.append({
            "contract_version": ROOT_QUARANTINE_CONTRACT_VERSION,
            "root_job_id": root,
            "stable_root_job_id": root,
            "source_id": source_ids[0] if len(source_ids) == 1 else "",
            "source_ids": source_ids,
            "source_job_key": source_job_keys[0] if len(source_job_keys) == 1 else "",
            "source_job_keys": source_job_keys,
            "source_job_key_provenance": source_job_key_provenance,
            "source_record_key": (
                source_lineage_keys[0]
                if len(source_lineage_keys) == 1
                and source_lineage_keys[0].startswith(_IDENTITY_PREFIX)
                else ""
            ),
            "source_record_keys_or_equivalent": source_lineage_keys,
            "quarantine_reason": ";".join(sorted(reasons)),
            "reason_codes": sorted(reasons),
            "source_lineage": lineage_by_root[root],
            "observed_openings": openings,
            "member_public_jobs": sorted(observed_ids),
            "public_job_count": len(openings),
            "lineage_stable": lineage_stable_by_root[root] and root not in membership_errors,
            "lineage_status": lineage_status,
            "current_employer_resolution_status": (
                resolution_statuses[0] if len(resolution_statuses) == 1 else ""
            ),
            "current_employer_resolution_statuses": resolution_statuses,
            "public_visible": False,
            "search_enabled": False,
            "recommendation_enabled": False,
            "updated_allowed": False,
            "closed_allowed": False,
            "reopened_allowed": False,
            "missing_streak_closure_allowed": False,
            "fetch_failed_is_closed": False,
            "automatic_production_apply": False,
            "affects_public_company_active_counts": False,
            "cross_root_isolated": not bool(duplicate_jobs & observed_ids) and root not in membership_errors,
            "recoverable_source_history": history_by_root[root],
            "destructive_actions_blocked": True,
        })

    root_audit = audit_root_quarantine_sidecars(
        root_sidecars,
        expected_root_count=expected_root_count,
        expected_public_job_count=expected_public_job_count,
    )
    observed_public_job_count = len(public_sidecars)
    failures = list(root_audit.get("failures") or [])
    if observed_public_job_count != int(expected_public_job_count):
        failures.append("PUBLIC_JOB_SIDECAR_COUNT_MISMATCH")
    if membership_errors:
        failures.append("PUBLIC_JOB_MEMBERSHIP_RECONCILIATION_FAILED")
    if duplicate_jobs:
        failures.append("PUBLIC_JOB_DUPLICATE_ROOT_CONFLICT")
    return {
        "artifact_type": "ROOT_QUARANTINE_SIDECARS",
        "builder_version": BUILDER_VERSION,
        "contract_version": ROOT_QUARANTINE_CONTRACT_VERSION,
        "summary": {
            "root_sidecars": len(root_sidecars),
            "public_job_sidecars": observed_public_job_count,
            "expected_root_sidecars": int(expected_root_count),
            "expected_public_job_sidecars": int(expected_public_job_count),
            "global_source_identity_collision_count": len(collisions),
            "membership_error_root_count": len(membership_errors),
            "root_audit": root_audit,
            "status": "PASS" if not failures and root_audit.get("status") == "PASS" else "FAIL_CLOSED",
            "failures": sorted(set(failures)),
        },
        "root_sidecars": root_sidecars,
        "public_job_sidecars": public_sidecars,
    }


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    path.chmod(0o600)


def build_from_paths(
        export_path: Path, residual_path: Path, output_dir: Path, *,
        expected_root_count: int = DEFAULT_EXPECTED_ROOTS,
        expected_public_job_count: int = DEFAULT_EXPECTED_PUBLIC_JOBS,
        expected_schema: str = DEFAULT_SCHEMA_VERSION,
        ) -> dict[str, Any]:
    if output_dir.exists():
        raise SidecarBuildError("OUTPUT_DIR_EXISTS", str(output_dir))
    export_payload = _load_json(export_path)
    residual_payload = _load_residual(residual_path)
    result = build_sidecars(
        export_payload, residual_payload,
        expected_root_count=expected_root_count,
        expected_public_job_count=expected_public_job_count,
        expected_schema=expected_schema,
    )
    output_dir.mkdir(parents=True, mode=0o700)
    root_sidecars_path = output_dir / "root-sidecars.json"
    public_job_sidecars_path = output_dir / "public-job-sidecars.json"
    audit_path = output_dir / "audit.json"
    _write_json(root_sidecars_path, result["root_sidecars"])
    _write_json(public_job_sidecars_path, result["public_job_sidecars"])
    _write_json(audit_path, result["summary"])
    manifest = {
        "artifact_type": result["artifact_type"],
        "builder_version": BUILDER_VERSION,
        "contract_version": ROOT_QUARANTINE_CONTRACT_VERSION,
        "export_path": str(export_path.resolve()),
        "export_sha256": _sha256(export_path),
        "residual_path": str(residual_path.resolve()),
        "residual_sha256": _sha256(residual_path),
        "summary": result["summary"],
        "files": {
            "root_sidecars": "root-sidecars.json",
            "public_job_sidecars": "public-job-sidecars.json",
            "audit": "audit.json",
        },
        "file_sha256": {
            "root_sidecars": _sha256(root_sidecars_path),
            "public_job_sidecars": _sha256(public_job_sidecars_path),
            "audit": _sha256(audit_path),
        },
    }
    _write_json(output_dir / "manifest.json", manifest)
    return {**result["summary"], "output_dir": str(output_dir.resolve())}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", required=True, type=Path)
    parser.add_argument("--residual", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--expected-roots", type=int, default=DEFAULT_EXPECTED_ROOTS)
    parser.add_argument("--expected-public-jobs", type=int, default=DEFAULT_EXPECTED_PUBLIC_JOBS)
    parser.add_argument("--schema-version", default=DEFAULT_SCHEMA_VERSION)
    args = parser.parse_args(argv)
    try:
        report = build_from_paths(
            args.export, args.residual, args.out_dir,
            expected_root_count=args.expected_roots,
            expected_public_job_count=args.expected_public_jobs,
            expected_schema=args.schema_version,
        )
    except SidecarBuildError as exc:
        print(json.dumps({"status": "FAIL_CLOSED", "error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0 if report.get("status") == "PASS" else 3


if __name__ == "__main__":
    raise SystemExit(main())
