"""Strict, database-free import of a read-only production baseline export.

This module deliberately does not import :mod:`store` or the daily pipeline.
The production query/export step remains read-only, while this module turns
that export into ``source_results`` that can subsequently be normalized by the
existing scanner.  It never invents a source identity from job title/company.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import unicodedata
from collections import defaultdict
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple


EXPORT_FORMAT_VERSION = 1
REQUIRED_SCHEMA_VERSION = "0027"
APPROVED_BASELINE_ARTIFACT_VERSION = 1

_IDENTITY_PREFIXES = (
    "source_record_key:", "source_job_key:", "external_job_id:",
    "external_requisition_id:", "requisition_id:", "source_job_id:",
    "external_application_id:", "permanent_row_id:", "canonical_url:",
    "job_id:",
)
_INTERNAL_NAME = re.compile(
    r"^(?:opt[\w:.-]*|org[_:-].*|company[_:-]?key(?:[_:-].*)?|co[_:-].*|"
    r"[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-"
    r"[0-9a-f]{12})$",
    re.IGNORECASE,
)
_DIRECT_RAW_FIELDS = {
    "company", "position", "title", "location", "industry", "job_category",
    "job_family", "requirements", "description", "education", "education_text",
    "major", "major_requirement", "deadline_at", "valid_through", "apply_url",
    "application_url", "canonical_url", "official_url", "source_url", "raw_url",
    "employment_type", "record_status", "recruit_status", "deadline_status",
    "batch", "jiebie_years", "recruiting_organization", "recruitingOrganization",
    "external_requisition_id", "requisition_id", "source_job_id", "source_job_key",
    "external_job_id", "external_application_id", "permanent_row_id",
    "deadline_raw", "deadline_evidence", "record_http_status", "fetch_scope",
    "evidence_scope", "source_page_reachable", "job_removed_from_source",
    "is_valid_job", "source_updated_at",
}


class BaselineImportError(ValueError):
    """A non-recoverable export-contract validation failure.

    ``code`` is stable so callers can report a fail-closed reason without
    parsing human-readable exception text.
    """

    def __init__(self, code: str, detail: str = "", *,
                 quarantine: Optional[Iterable[Mapping[str, Any]]] = None) -> None:
        self.code = code
        self.detail = detail
        self.quarantine = [deepcopy(dict(item)) for item in (quarantine or [])]
        super().__init__(f"{code}: {detail}" if detail else code)


def unsafe_public_name(value: Any) -> bool:
    """Return whether a display name is empty or looks like an internal ID."""

    text = _text(value)
    if not text or _INTERNAL_NAME.fullmatch(text):
        return True
    tokens = [item for item in re.split(r"\s+", text) if item]
    return len(tokens) > 1 and all(_INTERNAL_NAME.fullmatch(item) for item in tokens)


def is_prefixed_scanner_identity(value: Any) -> bool:
    """Whether ``value`` has the stable-key prefix used by the scanner."""

    text = _text(value, compact=True)
    return text.startswith(_IDENTITY_PREFIXES)


def legacy_occurrence_rekey(source_id: Any, occurrence_key: Any,
                            scanner_identity: Any) -> Optional[Dict[str, str]]:
    """Return conservative compatibility evidence for a legacy bare key.

    Older occurrence rows can store ``42`` while the scanner stores
    ``source_job_id:42``.  The function returns a mapping only for that exact,
    unambiguous suffix match.  It never rewrites either key and returns
    ``None`` for already-prefixed, mismatched, or ambiguous-looking values.
    """

    source = _required_text(source_id, "SOURCE_ID_REQUIRED")
    legacy = _required_text(occurrence_key, "OCCURRENCE_KEY_REQUIRED")
    scanner = _required_text(scanner_identity, "SOURCE_IDENTITY_REQUIRED")
    if legacy == scanner or is_prefixed_scanner_identity(legacy):
        return None
    if not is_prefixed_scanner_identity(scanner):
        return None
    prefix, value = scanner.split(":", 1)
    if not value or value != legacy:
        return None
    return {
        "kind": "BARE_LEGACY_OCCURRENCE_REKEY",
        "source_id": source,
        "legacy_occurrence_key": legacy,
        "scanner_identity": scanner,
        "scanner_identity_prefix": prefix,
    }


def import_production_baseline_export(
        payload: Mapping[str, Any], *, expected_public_jobs: int,
        expected_public_companies: int) -> Dict[str, Any]:
    """Validate a production export and return a scanner-compatible baseline.

    Required export contract (all arrays contain JSON objects)::

        {
          "format_version": 1,
          "schema_version": "0027",
          "provenance": {
            "read_only": true,
            "transaction_isolation": "REPEATABLE_READ"
          },
          "public_projection": {
            "public_job_ids": ["..."],
            "public_company_ids": ["..."]
          },
          "jobs": [{"canonical_job_id": "...", "canonical_employer_id": "...",
                    "public_visible": true, "public_status": "OPEN",
                    "public_job_ids": ["..."]}],
          "identities": [{"source_id": "...", "source_record_key": "...",
                          "canonical_job_id": "...", "raw": {...}}],
          "active_occurrences": [{"source_id": "...", "source_job_key": "...",
                                  "canonical_job_id": "...", "active": true}],
          "governed_employers": [{"employer_id": "...", "canonical_name": "..."}],
          "source_bindings": [{"source_id": "...", "canonical_employer_id": "..."}]
        }

    ``public_job_ids`` allows a public structured opening to point at a root
    job that owns its source identity.  An identity row that cannot be used is
    included in ``quarantine``.  The import fails closed if such problems leave
    any public root without a usable, active source identity.  No local
    database is opened or consulted.
    """

    if not isinstance(payload, Mapping):
        raise BaselineImportError("INVALID_EXPORT_PAYLOAD")
    _validate_header(payload)
    public_jobs, public_companies = _validate_projection(
        payload.get("public_projection"), expected_public_jobs,
        expected_public_companies)
    jobs, public_job_roots = _index_jobs(payload.get("jobs"), public_jobs)
    employers = _index_governed_employers(
        payload.get("governed_employers"), public_companies)
    bindings = _index_source_bindings(payload.get("source_bindings"), employers)

    _validate_public_job_mappings(
        jobs, public_job_roots, public_jobs, public_companies, employers)
    occurrences, active_occurrence_rows = _index_active_occurrences(
        payload.get("active_occurrences"))
    quarantined: List[Dict[str, Any]] = []
    usable: List[Dict[str, Any]] = []
    public_root_ids = set(public_job_roots.values())
    identities_by_public_root: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    rekeys: List[Dict[str, str]] = []
    identity_owners: Dict[Tuple[str, str], str] = {}
    identity_claims: Dict[Tuple[str, str], str] = {}
    used_occurrences: set[Tuple[str, str, str]] = set()

    identity_rows = _required_list(payload.get("identities"), "IDENTITIES_REQUIRED")
    for row_number, raw_identity in enumerate(identity_rows, start=1):
        if not isinstance(raw_identity, Mapping):
            quarantined.append(_quarantine(
                row_number, "IDENTITY_ROW_INVALID", "identity row is not an object"))
            continue
        claim = _identity_claim(raw_identity)
        if claim:
            identity_key, claimed_job_id = claim
            existing_claim = identity_claims.get(identity_key)
            if existing_claim and existing_claim != claimed_job_id:
                raise BaselineImportError(
                    "CONFLICTING_SOURCE_IDENTITY",
                    f"{identity_key[0]}:{identity_key[1]} maps to both "
                    f"{existing_claim} and {claimed_job_id}",
                    quarantine=quarantined)
            identity_claims[identity_key] = claimed_job_id
        try:
            identity = _validated_identity(
                raw_identity, jobs=jobs, employers=employers, bindings=bindings)
        except BaselineImportError as exc:
            quarantined.append(_quarantine(
                row_number, exc.code, exc.detail, raw_identity))
            continue

        identity_key = (identity["source_id"], identity["source_record_key"])
        existing_owner = identity_owners.get(identity_key)
        if existing_owner and existing_owner != identity["canonical_job_id"]:
            raise BaselineImportError(
                "CONFLICTING_SOURCE_IDENTITY",
                f"{identity['source_id']}:{identity['source_record_key']} maps to "
                f"both {existing_owner} and {identity['canonical_job_id']}")
        if existing_owner:
            quarantined.append(_quarantine(
                row_number, "DUPLICATE_IDENTITY_ROW",
                f"duplicate {identity['source_id']}:{identity['source_record_key']}",
                raw_identity))
            continue
        identity_owners[identity_key] = identity["canonical_job_id"]

        occurrence_key = _usable_occurrence_key(identity, occurrences)
        if occurrence_key is None:
            quarantined.append(_quarantine(
                row_number, "ACTIVE_OCCURRENCE_REQUIRED",
                f"no active occurrence for {identity['source_id']}:"
                f"{identity['source_record_key']}", raw_identity))
            continue
        occurrence_id = (
            identity["source_id"], identity["canonical_job_id"], occurrence_key)
        if occurrence_id in used_occurrences:
            quarantined.append(_quarantine(
                row_number, "ACTIVE_OCCURRENCE_AMBIGUOUS",
                f"{identity['source_id']}:{occurrence_key} is already bound to another identity",
                raw_identity))
            continue
        if occurrence_key != identity["source_record_key"]:
            rekey = legacy_occurrence_rekey(
                identity["source_id"], occurrence_key,
                identity["source_record_key"])
            if rekey is None:
                quarantined.append(_quarantine(
                    row_number, "ACTIVE_OCCURRENCE_IDENTITY_MISMATCH",
                    f"{identity['source_id']}:{occurrence_key} does not match "
                    f"{identity['source_record_key']}", raw_identity))
                continue
            rekeys.append(rekey)
        used_occurrences.add(occurrence_id)
        usable.append(identity)
        if identity["canonical_job_id"] in public_root_ids:
            identities_by_public_root[identity["canonical_job_id"]].append(identity)

    for occurrence in active_occurrence_rows:
        occurrence_id = (
            occurrence["source_id"], occurrence["canonical_job_id"],
            occurrence["source_job_key"])
        if occurrence_id not in used_occurrences:
            quarantined.append(_quarantine(
                occurrence["row_number"], "UNRESOLVED_ACTIVE_OCCURRENCE",
                f"{occurrence['source_id']}:{occurrence['source_job_key']} has no usable identity",
                occurrence))

    missing_public_roots = sorted({root_id for root_id in public_job_roots.values()
                                   if not identities_by_public_root.get(root_id)})
    if missing_public_roots:
        sample = ",".join(missing_public_roots[:5])
        raise BaselineImportError(
            "PUBLIC_ROOT_IDENTITY_UNRESOLVED",
            f"{len(missing_public_roots)} public roots lack a usable active identity: {sample}",
            quarantine=quarantined)

    source_results = _source_results(usable, bindings, employers)
    result = {
        "format_version": EXPORT_FORMAT_VERSION,
        "schema_version": REQUIRED_SCHEMA_VERSION,
        "provenance": deepcopy(dict(payload["provenance"])),
        "public_projection": {
            "public_job_ids": sorted(public_jobs),
            "public_company_ids": sorted(public_companies),
            "public_job_roots": [{
                "public_job_id": public_job_id,
                "canonical_job_id": public_job_roots[public_job_id],
                "canonical_employer_id": jobs[public_job_roots[public_job_id]][
                    "canonical_employer_id"],
            } for public_job_id in sorted(public_job_roots)],
        },
        "source_results": source_results,
        "governance_index": {
            "public_company_ids": sorted(public_companies),
            "employers_by_id": {
                employer_id: deepcopy(employers[employer_id])
                for employer_id in sorted(employers)
            },
            "source_bindings_by_id": _bindings_by_source(bindings),
        },
        "identity_rekeys": sorted(
            rekeys, key=lambda item: (item["source_id"],
                                      item["legacy_occurrence_key"],
                                      item["scanner_identity"])),
        "quarantine": sorted(
            quarantined, key=lambda item: (item["row_number"], item["reason_code"])),
        "metrics": {
            "public_jobs": len(public_jobs),
            "public_companies": len(public_companies),
            "public_root_jobs": len(set(public_job_roots.values())),
            "usable_identities": len(usable),
            "quarantined_rows": len(quarantined),
            "missing_public_root_identities": 0,
        },
    }
    return result


def load_production_baseline_export(
        path: str | Path, *, expected_public_jobs: int,
        expected_public_companies: int) -> Dict[str, Any]:
    """Read one local JSON export and apply :func:`import_production_baseline_export`."""

    try:
        with Path(path).open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise BaselineImportError("BASELINE_EXPORT_READ_FAILED", str(exc)) from exc
    return import_production_baseline_export(
        payload, expected_public_jobs=expected_public_jobs,
        expected_public_companies=expected_public_companies)


def write_approved_baseline_artifact(
        imported: Mapping[str, Any], snapshot: Mapping[str, Any], output: str | Path,
        *, created_at: Optional[str] = None) -> Dict[str, Any]:
    """Write an immutable production-equivalent approved baseline directory.

    The directory is a control-plane artifact only. It contains the validated
    source snapshot and governance index used for future diffs; it is never a
    delta release and is never applied to production.
    """

    if not isinstance(imported, Mapping) or not isinstance(snapshot, Mapping):
        raise BaselineImportError("BASELINE_ARTIFACT_INPUT_INVALID")
    metrics = dict(imported.get("metrics") or {})
    projection = dict(imported.get("public_projection") or {})
    public_jobs = list(projection.get("public_job_ids") or [])
    public_companies = list(projection.get("public_company_ids") or [])
    if not public_jobs or not public_companies:
        raise BaselineImportError("BASELINE_ARTIFACT_PROJECTION_EMPTY")
    if int(metrics.get("public_jobs") or 0) != len(public_jobs):
        raise BaselineImportError("BASELINE_ARTIFACT_PUBLIC_JOB_METRICS_MISMATCH")
    if int(metrics.get("public_companies") or 0) != len(public_companies):
        raise BaselineImportError("BASELINE_ARTIFACT_PUBLIC_COMPANY_METRICS_MISMATCH")
    snapshot_projection = snapshot.get("public_projection") or []
    if not isinstance(snapshot_projection, list):
        raise BaselineImportError("BASELINE_ARTIFACT_PROJECTION_MISMATCH")
    snapshot_public_ids = {
        _text(row.get("public_job_id"))
        for row in snapshot_projection if isinstance(row, Mapping)
    }
    if snapshot_public_ids != set(public_jobs):
        raise BaselineImportError("BASELINE_ARTIFACT_PROJECTION_MISMATCH")
    snapshot_json = _canonical_json(snapshot) + "\n"
    governance = {
        "governance_index": deepcopy(dict(imported.get("governance_index") or {})),
        "quarantine": deepcopy(list(imported.get("quarantine") or [])),
        "identity_rekeys": deepcopy(list(imported.get("identity_rekeys") or [])),
        "metrics": metrics,
    }
    governance_json = _canonical_json(governance) + "\n"
    snapshot_sha256 = hashlib.sha256(snapshot_json.encode("utf-8")).hexdigest()
    governance_sha256 = hashlib.sha256(governance_json.encode("utf-8")).hexdigest()
    timestamp = _text(created_at or (imported.get("provenance") or {}).get("exported_at"))
    if not timestamp:
        raise BaselineImportError("BASELINE_ARTIFACT_TIMESTAMP_REQUIRED")
    baseline_id = "bl_" + _sha256_text({
        "artifact_version": APPROVED_BASELINE_ARTIFACT_VERSION,
        "schema_version": REQUIRED_SCHEMA_VERSION,
        "snapshot_sha256": snapshot_sha256,
        "governance_sha256": governance_sha256,
        "created_at": timestamp,
    })[:32]
    manifest = {
        "artifact_version": APPROVED_BASELINE_ARTIFACT_VERSION,
        "artifact_type": "PRODUCTION_EQUIVALENT_BASELINE",
        "release_id": baseline_id,
        "status": "APPROVED_BASELINE",
        "schema_version": REQUIRED_SCHEMA_VERSION,
        "created_at": timestamp,
        "snapshot_id": snapshot.get("snapshot_id") or "",
        "source_scan_id": snapshot.get("source_scan_id") or "",
        "public_jobs": len(public_jobs),
        "public_companies": len(public_companies),
        "public_projection": {
            "public_job_ids": sorted(public_jobs),
            "public_company_ids": sorted(public_companies),
            "public_job_roots": deepcopy(list(projection.get("public_job_roots") or [])),
        },
        "quarantined_rows": len(governance["quarantine"]),
        "artifacts": {
            "snapshot": {"path": "snapshot.json", "sha256": snapshot_sha256},
            "governance": {"path": "governance.json", "sha256": governance_sha256},
        },
    }
    manifest_json = _canonical_json(manifest) + "\n"
    manifest_sha256 = hashlib.sha256(manifest_json.encode("utf-8")).hexdigest()
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        existing = load_approved_baseline_artifact(
            target, expected_public_jobs=len(public_jobs),
            expected_public_companies=len(public_companies))
        if existing["manifest"] != _baseline_manifest_view(manifest, snapshot, metrics):
            raise BaselineImportError("BASELINE_ARTIFACT_IMMUTABLE_CONFLICT", baseline_id)
        return existing
    temporary = Path(tempfile.mkdtemp(prefix=".baseline-", dir=str(target.parent)))
    try:
        (temporary / "snapshot.json").write_text(snapshot_json, encoding="utf-8")
        (temporary / "governance.json").write_text(governance_json, encoding="utf-8")
        (temporary / "manifest.json").write_text(manifest_json, encoding="utf-8")
        (temporary / "manifest.sha256").write_text(
            manifest_sha256 + "  manifest.json\n", encoding="ascii")
        os.replace(temporary, target)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return load_approved_baseline_artifact(
        target, expected_public_jobs=len(public_jobs),
        expected_public_companies=len(public_companies))


def load_approved_baseline_artifact(
        path: str | Path, *, expected_public_jobs: int,
        expected_public_companies: int) -> Dict[str, Any]:
    """Verify and load one immutable approved baseline directory."""

    root = Path(path)
    if not root.is_dir():
        raise BaselineImportError("BASELINE_ARTIFACT_DIRECTORY_REQUIRED", str(root))
    try:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        snapshot = json.loads((root / "snapshot.json").read_text(encoding="utf-8"))
        governance = json.loads((root / "governance.json").read_text(encoding="utf-8"))
        manifest_digest = (root / "manifest.sha256").read_text(
            encoding="ascii").split()[0]
    except (OSError, ValueError, IndexError) as exc:
        raise BaselineImportError("BASELINE_ARTIFACT_READ_FAILED", str(exc)) from exc
    if manifest.get("artifact_version") != APPROVED_BASELINE_ARTIFACT_VERSION:
        raise BaselineImportError("BASELINE_ARTIFACT_VERSION_UNSUPPORTED")
    if manifest.get("artifact_type") != "PRODUCTION_EQUIVALENT_BASELINE":
        raise BaselineImportError("BASELINE_ARTIFACT_TYPE_INVALID")
    if manifest.get("status") != "APPROVED_BASELINE":
        raise BaselineImportError("BASELINE_ARTIFACT_NOT_APPROVED")
    if str(manifest.get("schema_version") or "") != REQUIRED_SCHEMA_VERSION:
        raise BaselineImportError("SCHEMA_VERSION_UNSUPPORTED")
    if _sha256_file(root / "manifest.json") != manifest_digest:
        raise BaselineImportError("BASELINE_ARTIFACT_MANIFEST_CHECKSUM_MISMATCH")
    for key in ("snapshot", "governance"):
        item = manifest.get("artifacts", {}).get(key) or {}
        filename = item.get("path")
        if filename != key + ".json":
            raise BaselineImportError("BASELINE_ARTIFACT_PATH_INVALID", key)
        if _sha256_file(root / filename) != item.get("sha256"):
            raise BaselineImportError("BASELINE_ARTIFACT_CHECKSUM_MISMATCH", key)
    projection = manifest.get("public_projection") or {}
    public_jobs = projection.get("public_job_ids") or []
    public_companies = projection.get("public_company_ids") or []
    snapshot_projection = snapshot.get("public_projection") or []
    snapshot_public_jobs = {
        _text(row.get("public_job_id"))
        for row in snapshot_projection if isinstance(row, Mapping)
    }
    if snapshot_public_jobs != set(public_jobs):
        raise BaselineImportError("BASELINE_ARTIFACT_PROJECTION_MISMATCH")
    if len(set(public_jobs)) != int(expected_public_jobs):
        raise BaselineImportError("BASELINE_PUBLIC_JOB_COUNT_MISMATCH")
    if len(set(public_companies)) != int(expected_public_companies):
        raise BaselineImportError("BASELINE_PUBLIC_COMPANY_COUNT_MISMATCH")
    if int(manifest.get("public_jobs") or 0) != len(set(public_jobs)):
        raise BaselineImportError("BASELINE_MANIFEST_PUBLIC_JOB_MISMATCH")
    if int(manifest.get("public_companies") or 0) != len(set(public_companies)):
        raise BaselineImportError("BASELINE_MANIFEST_PUBLIC_COMPANY_MISMATCH")
    if not isinstance(governance.get("governance_index"), Mapping):
        raise BaselineImportError("BASELINE_GOVERNANCE_INDEX_REQUIRED")
    metrics = dict(governance.get("metrics") or {})
    return {
        "manifest": _baseline_manifest_view(manifest, snapshot, metrics),
        "snapshot": snapshot,
        "governance_index": deepcopy(dict(governance["governance_index"])),
        "quarantine": deepcopy(list(governance.get("quarantine") or [])),
        "identity_rekeys": deepcopy(list(governance.get("identity_rekeys") or [])),
        "metrics": metrics,
        "artifact_dir": str(root),
    }


def _baseline_manifest_view(manifest: Mapping[str, Any], snapshot: Mapping[str, Any],
                            metrics: Mapping[str, Any]) -> Dict[str, Any]:
    """Return the release-shaped control-plane view consumed by diffing."""
    projection = manifest.get("public_projection") or {}
    public_jobs = list(projection.get("public_job_ids") or [])
    public_companies = list(projection.get("public_company_ids") or [])
    return {
        "release_id": manifest["release_id"],
        "release_kind": "BASELINE",
        "approval_status": "APPROVED_BASELINE",
        "quality_gate_status": "PASS",
        "created_at": manifest["created_at"],
        "scan_finished_at": manifest["created_at"],
        "source_scan_id": manifest.get("source_scan_id"),
        "quality_gate": {"status": "PASS", "metrics": {
            "public_jobs": len(set(public_jobs)),
            "public_companies": len(set(public_companies)),
            "scanner_open_records": len(snapshot.get("records") or []),
            "scanner_open_companies": len({
                row.get("company_id") for row in snapshot.get("records", [])
                if row.get("company_id")}),
            **dict(metrics),
        }},
    }


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))


def _sha256_text(value: Any) -> str:
    return hashlib.sha256((_canonical_json(value) + "\n").encode("utf-8")).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_header(payload: Mapping[str, Any]) -> None:
    if payload.get("format_version") != EXPORT_FORMAT_VERSION:
        raise BaselineImportError(
            "EXPORT_FORMAT_VERSION_UNSUPPORTED", str(payload.get("format_version")))
    if str(payload.get("schema_version") or "") != REQUIRED_SCHEMA_VERSION:
        raise BaselineImportError(
            "SCHEMA_VERSION_UNSUPPORTED", str(payload.get("schema_version") or ""))
    provenance = payload.get("provenance")
    if not isinstance(provenance, Mapping):
        raise BaselineImportError("PROVENANCE_REQUIRED")
    if provenance.get("read_only") is not True:
        raise BaselineImportError("PROVENANCE_NOT_READ_ONLY")
    isolation = _text(provenance.get("transaction_isolation"), compact=True).upper()
    if isolation != "REPEATABLE_READ":
        raise BaselineImportError("PROVENANCE_NOT_REPEATABLE_READ", isolation)


def _validate_projection(value: Any, expected_jobs: int,
                         expected_companies: int) -> Tuple[set[str], set[str]]:
    if not isinstance(expected_jobs, int) or expected_jobs < 0:
        raise BaselineImportError("EXPECTED_PUBLIC_JOBS_INVALID")
    if not isinstance(expected_companies, int) or expected_companies < 0:
        raise BaselineImportError("EXPECTED_PUBLIC_COMPANIES_INVALID")
    if not isinstance(value, Mapping):
        raise BaselineImportError("PUBLIC_PROJECTION_REQUIRED")
    jobs = _id_set(value.get("public_job_ids"), "PUBLIC_JOB_ID")
    companies = _id_set(value.get("public_company_ids"), "PUBLIC_COMPANY_ID")
    if len(jobs) != expected_jobs:
        raise BaselineImportError(
            "PUBLIC_JOB_COUNT_MISMATCH", f"expected={expected_jobs},actual={len(jobs)}")
    if len(companies) != expected_companies:
        raise BaselineImportError(
            "PUBLIC_COMPANY_COUNT_MISMATCH",
            f"expected={expected_companies},actual={len(companies)}")
    return jobs, companies


def _index_jobs(value: Any, public_jobs: set[str]) -> Tuple[
        Dict[str, Dict[str, Any]], Dict[str, str]]:
    """Index canonical roots and map every public projection row to one root.

    A public opportunity can be a structured child opening while source
    evidence lives on its authoritative parent job.  ``public_job_ids`` on a
    job row makes that relationship explicit.  When omitted, the historical
    one-to-one ``canonical_job_id == public_job_id`` shape remains supported.
    """

    result: Dict[str, Dict[str, Any]] = {}
    public_roots: Dict[str, str] = {}
    for row_number, row in enumerate(_required_list(value, "JOBS_REQUIRED"), start=1):
        if not isinstance(row, Mapping):
            raise BaselineImportError("JOB_ROW_INVALID", str(row_number))
        job_id = _required_text(row.get("canonical_job_id"), "CANONICAL_JOB_ID_REQUIRED")
        if job_id in result:
            raise BaselineImportError("DUPLICATE_CANONICAL_JOB_ID", job_id)
        employer_id = _required_text(
            row.get("canonical_employer_id"), "CANONICAL_EMPLOYER_ID_REQUIRED")
        public_visible = row.get("public_visible")
        if not isinstance(public_visible, bool):
            raise BaselineImportError("JOB_PUBLIC_VISIBILITY_REQUIRED", job_id)
        public_status = _required_text(row.get("public_status"), "JOB_PUBLIC_STATUS_REQUIRED")
        raw_public_ids = row.get("public_job_ids")
        if raw_public_ids is None:
            public_ids = [job_id] if job_id in public_jobs else []
        else:
            public_ids = _id_list(raw_public_ids, "JOB_PUBLIC_ID")
            unexpected = sorted(set(public_ids) - public_jobs)
            if unexpected:
                raise BaselineImportError(
                    "PUBLIC_JOB_NOT_IN_PROJECTION", unexpected[0])
        for public_job_id in public_ids:
            prior_root = public_roots.get(public_job_id)
            if prior_root and prior_root != job_id:
                raise BaselineImportError(
                    "PUBLIC_JOB_ROOT_AMBIGUOUS",
                    f"{public_job_id}:{prior_root},{job_id}")
            public_roots[public_job_id] = job_id
        result[job_id] = {
            "canonical_job_id": job_id,
            "canonical_employer_id": employer_id,
            "public_visible": public_visible,
            "public_status": public_status,
            "public_job_ids": public_ids,
        }
        display_name = row.get("public_company_name") or row.get("company")
        if display_name not in (None, "") and unsafe_public_name(display_name):
            raise BaselineImportError("UNSAFE_PUBLIC_COMPANY_NAME", job_id)
    missing = sorted(public_jobs - set(public_roots))
    if missing:
        raise BaselineImportError(
            "PUBLIC_JOB_NOT_EXPORTED", f"{len(missing)} missing: {','.join(missing[:5])}")
    return result, public_roots


def _index_governed_employers(value: Any,
                              public_companies: set[str]) -> Dict[str, Dict[str, Any]]:
    result: Dict[str, Dict[str, Any]] = {}
    for row_number, row in enumerate(
            _required_list(value, "GOVERNED_EMPLOYERS_REQUIRED"), start=1):
        if not isinstance(row, Mapping):
            raise BaselineImportError("GOVERNED_EMPLOYER_ROW_INVALID", str(row_number))
        employer_id = _required_text(row.get("employer_id"), "EMPLOYER_ID_REQUIRED")
        if employer_id in result:
            raise BaselineImportError("DUPLICATE_GOVERNED_EMPLOYER", employer_id)
        canonical_name = _required_text(
            row.get("canonical_name"), "CANONICAL_EMPLOYER_NAME_REQUIRED")
        if unsafe_public_name(canonical_name):
            raise BaselineImportError("UNSAFE_PUBLIC_COMPANY_NAME", employer_id)
        result[employer_id] = {
            "employer_id": employer_id,
            "canonical_name": canonical_name,
            "employer_status": _text(row.get("employer_status") or "ACTIVE"),
            "mapping_status": _text(row.get("mapping_status") or "MAPPED"),
            "verified_aliases": _clean_text_list(row.get("verified_aliases")),
        }
    missing = sorted(public_companies - set(result))
    if missing:
        raise BaselineImportError(
            "PUBLIC_COMPANY_NOT_GOVERNED", f"{len(missing)} missing: {','.join(missing[:5])}")
    for employer_id in sorted(public_companies):
        employer = result[employer_id]
        if (employer["employer_status"].upper() != "ACTIVE"
                or employer["mapping_status"].upper() != "MAPPED"):
            raise BaselineImportError(
                "PUBLIC_COMPANY_GOVERNANCE_INVALID", employer_id)
    return result


def _index_source_bindings(value: Any,
                           employers: Mapping[str, Mapping[str, Any]]) -> Dict[
                               Tuple[str, str], Dict[str, Any]]:
    """Index source-to-employer governance mappings.

    Historical document sources legitimately cover more than one employer, so
    the stable key is ``(source_id, canonical_employer_id)``.  A record cannot
    borrow a binding for another employer merely because its source happens to
    be shared.
    """

    result: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for row_number, row in enumerate(
            _required_list(value, "SOURCE_BINDINGS_REQUIRED"), start=1):
        if not isinstance(row, Mapping):
            raise BaselineImportError("SOURCE_BINDING_ROW_INVALID", str(row_number))
        source_id = _required_text(row.get("source_id"), "SOURCE_ID_REQUIRED")
        employer_id = _required_text(
            row.get("canonical_employer_id"), "SOURCE_BINDING_EMPLOYER_REQUIRED")
        binding_key = (source_id, employer_id)
        if binding_key in result:
            raise BaselineImportError(
                "DUPLICATE_SOURCE_BINDING", source_id + ":" + employer_id)
        employer = employers.get(employer_id)
        if not employer:
            raise BaselineImportError("SOURCE_BINDING_EMPLOYER_UNRESOLVED", source_id)
        source_name = _text(row.get("source_name") or row.get("company") or "")
        if source_name and unsafe_public_name(source_name):
            raise BaselineImportError("UNSAFE_SOURCE_BINDING_NAME", source_id)
        result[binding_key] = {
            "source_id": source_id,
            "canonical_employer_id": employer_id,
            "canonical_employer_name": employer["canonical_name"],
            "provider": _text(row.get("provider") or "production_export"),
            "source_name": source_name or employer["canonical_name"],
            "source_name_verified": bool(row.get("source_name_verified", False)),
        }
    return result


def _validate_public_job_mappings(jobs: Mapping[str, Mapping[str, Any]],
                                  public_job_roots: Mapping[str, str],
                                  public_jobs: Iterable[str],
                                  public_companies: set[str],
                                  employers: Mapping[str, Mapping[str, Any]]) -> None:
    for public_job_id in sorted(public_jobs):
        root_id = public_job_roots.get(public_job_id)
        if not root_id or root_id not in jobs:
            raise BaselineImportError("PUBLIC_JOB_NOT_EXPORTED", public_job_id)
        job = jobs[root_id]
        if not job["public_visible"]:
            raise BaselineImportError("PUBLIC_JOB_VISIBILITY_MISMATCH", public_job_id)
        employer_id = job["canonical_employer_id"]
        if employer_id not in employers:
            raise BaselineImportError("PUBLIC_JOB_EMPLOYER_UNRESOLVED", public_job_id)
        if employer_id not in public_companies:
            raise BaselineImportError("PUBLIC_JOB_COMPANY_NOT_IN_PROJECTION", public_job_id)


def _index_active_occurrences(value: Any) -> Tuple[
        Dict[Tuple[str, str], List[str]], List[Dict[str, Any]]]:
    by_source_job: Dict[Tuple[str, str], List[str]] = defaultdict(list)
    rows: List[Dict[str, Any]] = []
    for row_number, row in enumerate(
            _required_list(value, "ACTIVE_OCCURRENCES_REQUIRED"), start=1):
        if not isinstance(row, Mapping):
            raise BaselineImportError("ACTIVE_OCCURRENCE_ROW_INVALID", str(row_number))
        if row.get("active") is not True:
            continue
        source_id = _required_text(row.get("source_id"), "OCCURRENCE_SOURCE_ID_REQUIRED")
        job_id = _required_text(
            row.get("canonical_job_id"), "OCCURRENCE_CANONICAL_JOB_ID_REQUIRED")
        key = _required_text(
            row.get("source_job_key") or row.get("source_record_key"),
            "OCCURRENCE_SOURCE_JOB_KEY_REQUIRED")
        if key not in by_source_job[(source_id, job_id)]:
            by_source_job[(source_id, job_id)].append(key)
        rows.append({
            "row_number": row_number,
            "source_id": source_id,
            "canonical_job_id": job_id,
            "source_job_key": key,
        })
    return by_source_job, rows


def _validated_identity(raw_identity: Mapping[str, Any], *,
                        jobs: Mapping[str, Mapping[str, Any]],
                        employers: Mapping[str, Mapping[str, Any]],
                        bindings: Mapping[Tuple[str, str], Mapping[str, Any]]) -> Dict[str, Any]:
    source_id = _required_text(raw_identity.get("source_id"), "SOURCE_ID_REQUIRED")
    source_record_key = _valid_identity_key(raw_identity.get("source_record_key"))
    job_id = _required_text(
        raw_identity.get("canonical_job_id"), "IDENTITY_CANONICAL_JOB_ID_REQUIRED")
    job = jobs.get(job_id)
    if not job:
        raise BaselineImportError("IDENTITY_CANONICAL_JOB_UNRESOLVED", job_id)
    binding = bindings.get((source_id, job["canonical_employer_id"]))
    if not binding:
        raise BaselineImportError(
            "IDENTITY_SOURCE_BINDING_REQUIRED",
            f"{source_id}:{job['canonical_employer_id']}")
    identity_employer = _text(raw_identity.get("canonical_employer_id"))
    if identity_employer and identity_employer != job["canonical_employer_id"]:
        raise BaselineImportError(
            "IDENTITY_EMPLOYER_CONFLICT", f"{source_id}:{source_record_key}")
    employer = employers[job["canonical_employer_id"]]
    record = _identity_raw_record(raw_identity)
    record_company = _text(record.get("company"))
    if record_company and unsafe_public_name(record_company):
        raise BaselineImportError(
            "UNSAFE_PUBLIC_COMPANY_NAME", f"{source_id}:{source_record_key}")
    reference = _text(
        raw_identity.get("source_reference") or record.get("apply_url")
        or record.get("application_url") or record.get("canonical_url")
        or record.get("official_url") or record.get("source_url") or record.get("raw_url"))
    if not reference:
        raise BaselineImportError(
            "SOURCE_REFERENCE_REQUIRED", f"{source_id}:{source_record_key}")

    # Deliberately preserve this stored key.  A later compatibility rekey is
    # evidence only; it must not mutate the primary source identity.
    record["source_record_key"] = source_record_key
    record["job_id"] = job_id
    record["canonical_job_id"] = job_id
    record["canonical_employer_id"] = job["canonical_employer_id"]
    record["canonical_employer_name"] = employer["canonical_name"]
    record["_governed_employer_binding"] = True
    record["_governed_source_name_verified"] = binding["source_name_verified"]
    record["source_reference"] = reference
    if not _text(record.get("recruit_status")):
        record["recruit_status"] = job["public_status"]
    return {
        "source_id": source_id,
        "source_record_key": source_record_key,
        "canonical_job_id": job_id,
        "record": record,
    }


def _identity_raw_record(identity: Mapping[str, Any]) -> Dict[str, Any]:
    if "raw" in identity:
        raw = identity["raw"]
        if not isinstance(raw, Mapping):
            raise BaselineImportError("IDENTITY_RAW_FIELDS_INVALID")
        return deepcopy(dict(raw))
    if "raw_fields" in identity:
        raw = identity["raw_fields"]
        if not isinstance(raw, Mapping):
            raise BaselineImportError("IDENTITY_RAW_FIELDS_INVALID")
        return deepcopy(dict(raw))
    if "raw_json" in identity:
        raw = identity["raw_json"]
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise BaselineImportError("IDENTITY_RAW_JSON_INVALID", str(exc)) from exc
        if not isinstance(raw, Mapping):
            raise BaselineImportError("IDENTITY_RAW_JSON_INVALID")
        return deepcopy(dict(raw))
    direct = {key: deepcopy(identity[key]) for key in _DIRECT_RAW_FIELDS if key in identity}
    if direct:
        return direct
    raise BaselineImportError("IDENTITY_RAW_RECORD_REQUIRED")


def _identity_claim(identity: Mapping[str, Any]) -> Optional[Tuple[Tuple[str, str], str]]:
    """Extract a conflict-detection claim without accepting the identity row.

    This happens before raw-field validation so a malformed duplicate cannot
    hide an otherwise dangerous source-key-to-job remapping.
    """

    source_id = _text(identity.get("source_id"))
    source_record_key = _text(identity.get("source_record_key"))
    canonical_job_id = _text(identity.get("canonical_job_id"))
    if not source_id or not source_record_key or not canonical_job_id:
        return None
    return (source_id, source_record_key), canonical_job_id


def _usable_occurrence_key(identity: Mapping[str, Any],
                           occurrences: Mapping[Tuple[str, str], List[str]]) -> Optional[str]:
    keys = occurrences.get(
        (identity["source_id"], identity["canonical_job_id"]), [])
    if identity["source_record_key"] in keys:
        return identity["source_record_key"]
    compatible = [key for key in keys if legacy_occurrence_rekey(
        identity["source_id"], key, identity["source_record_key"]) is not None]
    return compatible[0] if len(compatible) == 1 else None


def _source_results(identities: Iterable[Mapping[str, Any]],
                    bindings: Mapping[Tuple[str, str], Mapping[str, Any]],
                    employers: Mapping[str, Mapping[str, Any]]) -> List[Dict[str, Any]]:
    records_by_source: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for identity in identities:
        records_by_source[identity["source_id"]].append(deepcopy(identity["record"]))
    results = []
    for source_id in sorted(records_by_source):
        source_bindings = [binding for (bound_source_id, _), binding in bindings.items()
                           if bound_source_id == source_id]
        employer_ids = sorted({binding["canonical_employer_id"]
                               for binding in source_bindings})
        # Source-level fields are metadata only.  Every record carries its
        # independently validated canonical binding, so shared historical
        # sources never inherit a random employer from this container.
        source_employer_id = employer_ids[0] if len(employer_ids) == 1 else ""
        source_company = (
            employers[source_employer_id]["canonical_name"] if source_employer_id else "")
        records = sorted(records_by_source[source_id], key=lambda record: (
            _text(record.get("source_record_key")), _text(record.get("job_id"))))
        results.append({
            "source_id": source_id,
            "company_id": source_employer_id,
            "company": source_company,
            "provider": (source_bindings[0]["provider"] if len(source_bindings) == 1
                         else "production_export"),
            "health": "HEALTHY",
            "status": "COMPLETE_SUCCESS",
            "records": records,
            "records_scanned": len(records),
        })
    return results


def _bindings_by_source(bindings: Mapping[Tuple[str, str], Mapping[str, Any]]) -> Dict[
        str, List[Dict[str, Any]]]:
    result: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for (source_id, _), binding in sorted(bindings.items()):
        result[source_id].append(deepcopy(dict(binding)))
    return dict(result)


def _valid_identity_key(value: Any) -> str:
    key = _required_text(value, "SOURCE_RECORD_KEY_REQUIRED")
    if len(key) > 500 or "\x00" in key or key.startswith("fingerprint:"):
        raise BaselineImportError("SOURCE_RECORD_KEY_INVALID", key[:80])
    return key


def _required_list(value: Any, code: str) -> List[Any]:
    if not isinstance(value, list):
        raise BaselineImportError(code)
    return value


def _id_set(value: Any, label: str) -> set[str]:
    return set(_id_list(value, label))


def _id_list(value: Any, label: str) -> List[str]:
    entries = _required_list(value, label + "_LIST_REQUIRED")
    result: set[str] = set()
    for entry in entries:
        identifier = _required_text(entry, label + "_REQUIRED")
        if identifier in result:
            raise BaselineImportError("DUPLICATE_" + label, identifier)
        result.add(identifier)
    return sorted(result)


def _clean_text_list(value: Any) -> List[str]:
    if value in (None, ""):
        return []
    if not isinstance(value, list):
        raise BaselineImportError("VERIFIED_ALIASES_INVALID")
    result = []
    for item in value:
        text = _required_text(item, "VERIFIED_ALIAS_REQUIRED")
        if unsafe_public_name(text):
            raise BaselineImportError("UNSAFE_PUBLIC_COMPANY_NAME", text)
        if text not in result:
            result.append(text)
    return sorted(result)


def _quarantine(row_number: int, reason_code: str, detail: str,
                row: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    item: Dict[str, Any] = {
        "row_number": row_number,
        "reason_code": reason_code,
        "detail": detail,
    }
    if isinstance(row, Mapping):
        item["source_id"] = _text(row.get("source_id"))
        item["source_record_key"] = _text(row.get("source_record_key"))
        item["canonical_job_id"] = _text(row.get("canonical_job_id"))
    return item


def _required_text(value: Any, code: str) -> str:
    text = _text(value)
    if not text:
        raise BaselineImportError(code)
    return text


def _text(value: Any, compact: bool = False) -> str:
    text = unicodedata.normalize("NFKC", str(value or ""))
    return re.sub(r"\s+", "" if compact else " ", text).strip()
