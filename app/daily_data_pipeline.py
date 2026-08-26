"""Fail-closed daily scan, immutable release, and transactional apply pipeline.

The scanner side writes filesystem artifacts only.  The updater side is the
only component allowed to mutate serving data, and it applies one verified
delta release in one database transaction.
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
import time
import unicodedata

import ats_sources
import config
import db
import scoring
import source_orchestrator
import store


FORMAT_VERSION = 1
SCHEMA_VERSION = "0030"
PIPELINE_VERSION = "daily-data-pipeline-v1"
QUARANTINE_CONTROL_VERSION = 2
TERMINAL_CLOSED = {"CLOSED", "EXPIRED", "OFFICIAL_CLOSED", "INACTIVE"}
OPEN_STATUSES = {"OPEN", "ACTIVE", "REOPENED", "ROLLING", "UNKNOWN", ""}
_STRICT_DEADLINE_RE = re.compile(
    r"^(?P<date>\d{4}[-/]\d{2}[-/]\d{2})"
    r"(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?"
    r"(?:Z|[+-]\d{2}:?\d{2})?)?$")
_DEADLINE_FIELDS = (
    "deadline_at", "valid_through", "application_deadline", "applicationDeadline",
)
_REOPEN_OR_EXTENSION_MARKERS = (
    "reopened", "re-opened", "open again", "重新开放", "重新开启", "恢复招聘",
    "重新招聘", "延期", "延长", "extended", "extension",
)
SEMANTIC_FIELDS = (
    "position", "company", "recruiting_organization", "location", "industry",
    "job_category", "requirements", "description", "education", "major",
    "deadline_at", "apply_url", "employment_type", "recruit_status", "batch",
    "jiebie_years", "requisition_id", "source_job_id",
)
SCANNER_OWNED_FIELDS = {
    "position", "location", "requirements", "description", "education", "major",
    "employment_type", "job_category", "apply_url", "deadline_at",
    "deadline_raw", "deadline_evidence", "recruit_status", "batch",
    "jiebie_years", "source_job_id", "requisition_id", "canonical_url",
    "company_domain", "normalized_position", "normalized_location",
    "body_fingerprint", "discovery_sources", "verification_sources",
}
HUMAN_GOVERNED_FIELDS = {
    "company", "industry", "industry_basis", "company_nature",
    "company_nature_basis", "enterprise_nature", "canonical_employer_id",
    "recruiting_organization_id", "job_display_subject",
    "enterprise_nature_evidence_type", "enterprise_nature_evidence_url",
    "enterprise_nature_evidence_detail", "enterprise_nature_evidence_captured_at",
    "enterprise_nature_evidence_confidence", "enterprise_nature_rule_version",
}
_INTERNAL_NAME = re.compile(
    r"^(?:opt[\w:.-]*|org[_:-].*|company[_:-]?key(?:[_:-].*)?|co[_:-].*|"
    r"[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12})$",
    re.IGNORECASE,
)


class PipelineError(RuntimeError):
    """A fail-closed pipeline refusal with a stable error code."""

    def __init__(self, code, detail=""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class GateConfig:
    closure_absolute: int = 500
    closure_percentage: float = 0.10
    public_drop_absolute: int = 1000
    public_drop_percentage: float = 0.15
    new_absolute: int = 10000
    new_percentage: float = 0.25
    updated_absolute: int = 10000
    updated_percentage: float = 0.30
    failed_source_absolute: int = 2
    failed_source_percentage: float = 0.25
    duplicate_absolute: int = 10
    duplicate_percentage: float = 0.01

    @classmethod
    def from_env(cls):
        def integer(name, default):
            return max(0, int(os.environ.get(name, default)))

        def ratio(name, default):
            return max(0.0, min(float(os.environ.get(name, default)), 1.0))

        return cls(
            closure_absolute=integer("JOBRADAR_GATE_CLOSED_ABSOLUTE", 500),
            closure_percentage=ratio("JOBRADAR_GATE_CLOSED_PERCENTAGE", 0.10),
            public_drop_absolute=integer("JOBRADAR_GATE_PUBLIC_DROP_ABSOLUTE", 1000),
            public_drop_percentage=ratio("JOBRADAR_GATE_PUBLIC_DROP_PERCENTAGE", 0.15),
            new_absolute=integer("JOBRADAR_GATE_NEW_ABSOLUTE", 10000),
            new_percentage=ratio("JOBRADAR_GATE_NEW_PERCENTAGE", 0.25),
            updated_absolute=integer("JOBRADAR_GATE_UPDATED_ABSOLUTE", 10000),
            updated_percentage=ratio("JOBRADAR_GATE_UPDATED_PERCENTAGE", 0.30),
            failed_source_absolute=integer("JOBRADAR_GATE_FAILED_SOURCE_ABSOLUTE", 2),
            failed_source_percentage=ratio("JOBRADAR_GATE_FAILED_SOURCE_PERCENTAGE", 0.25),
            duplicate_absolute=integer("JOBRADAR_GATE_DUPLICATE_ABSOLUTE", 10),
            duplicate_percentage=ratio("JOBRADAR_GATE_DUPLICATE_PERCENTAGE", 0.01),
        )


def _now():
    return datetime.datetime.now(datetime.timezone.utc).replace(
        microsecond=0).isoformat().replace("+00:00", "Z")


def code_version():
    configured = os.environ.get("JOBRADAR_SCANNER_CODE_VERSION", "").strip()
    if configured:
        return configured
    root = Path(__file__).resolve().parents[1]
    version = (root / "VERSION").read_text(encoding="utf-8").strip()
    digest = hashlib.sha256()
    for path in (
            Path(__file__), Path(ats_sources.__file__), Path(store.__file__),
            Path(source_orchestrator.__file__),
            root / "app" / "daily_data_cli.py"):
        digest.update(path.read_bytes())
    return version + "+" + digest.hexdigest()[:16]


def _canonical_json(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_bytes(value):
    return hashlib.sha256(value).hexdigest()


def _sha256_json(value):
    return _sha256_bytes(_canonical_json(value).encode("utf-8"))


def _json_file_sha256(value):
    return _sha256_bytes((_canonical_json(value) + "\n").encode("utf-8"))


def _base_release_id(release_kind, previous_release_id, current_scan_id,
                     delta_checksum, snapshot_checksum):
    return "dr_" + _sha256_json({
        "format_version": FORMAT_VERSION,
        "pipeline_version": PIPELINE_VERSION,
        "release_kind": release_kind,
        "previous_release_id": previous_release_id,
        "current_scan_id": current_scan_id,
        "delta_checksum": delta_checksum,
        "snapshot_checksum": snapshot_checksum,
    })[:32]


def _review_successor_release_id(review_predecessor_release_id, release_kind,
                                 previous_release_id, current_scan_id,
                                 delta_checksum, snapshot_checksum):
    """Bind a review-closure successor without rewriting its predecessor.

    A successor may intentionally reuse the same scan and approved baseline as
    an immutable first-review release. Its separate identity records review
    lineage even when deterministic closure leaves the business artifacts
    otherwise unchanged.
    """

    return "dr_" + _sha256_json({
        "format_version": FORMAT_VERSION,
        "pipeline_version": PIPELINE_VERSION,
        "release_kind": release_kind,
        "previous_release_id": previous_release_id,
        "current_scan_id": current_scan_id,
        "delta_checksum": delta_checksum,
        "snapshot_checksum": snapshot_checksum,
        "review_predecessor_release_id": review_predecessor_release_id,
    })[:32]


def _approval_release_id(pending_release_id, approved_at, approved_by,
                         delta_checksum, snapshot_checksum):
    return "dr_" + _sha256_json({
        "pending_release_id": pending_release_id,
        "approved_at": approved_at,
        "approved_by": approved_by,
        "delta_checksum": delta_checksum,
        "snapshot_checksum": snapshot_checksum,
    })[:32]


def _read_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _write_json(path, value):
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(_canonical_json(value) + "\n")


def _file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _text(value, compact=False):
    value = unicodedata.normalize("NFKC", str(value or ""))
    return re.sub(r"\s+", "" if compact else " ", value).strip()


def _name_key(value):
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", _text(value).casefold())


def unsafe_public_name(value):
    text = _text(value)
    if not text or _INTERNAL_NAME.fullmatch(text):
        return True
    tokens = [item for item in re.split(r"\s+", text) if item]
    return len(tokens) > 1 and all(_INTERNAL_NAME.fullmatch(item) for item in tokens)


def install_sqlite_release_schema(connection):
    """Install v0027 control tables only in an explicit SQLite test database."""
    if connection.backend != "sqlite":
        raise PipelineError("SQLITE_RELEASE_SCHEMA_ONLY")
    connection.execute("""CREATE TABLE IF NOT EXISTS data_release_ledger (
      release_id TEXT PRIMARY KEY,previous_release_id TEXT UNIQUE,snapshot_id TEXT NOT NULL,
      manifest_checksum TEXT NOT NULL,delta_checksum TEXT NOT NULL,schema_version TEXT NOT NULL,
      applied_at TEXT NOT NULL,applied_by TEXT NOT NULL,rows_inserted INTEGER NOT NULL DEFAULT 0,
      rows_updated INTEGER NOT NULL DEFAULT 0,rows_closed INTEGER NOT NULL DEFAULT 0,
      rows_reopened INTEGER NOT NULL DEFAULT 0,matches_updated INTEGER NOT NULL DEFAULT 0,
      affected_jobs INTEGER NOT NULL DEFAULT 0,affected_companies INTEGER NOT NULL DEFAULT 0,
      duration_ms INTEGER NOT NULL DEFAULT 0,manifest_json TEXT NOT NULL,
      FOREIGN KEY(previous_release_id) REFERENCES data_release_ledger(release_id)
        DEFERRABLE INITIALLY DEFERRED)""")
    connection.execute("""CREATE TABLE IF NOT EXISTS data_release_apply_runs (
      run_id TEXT PRIMARY KEY,release_id TEXT,previous_release_id TEXT,started_at TEXT NOT NULL,
      finished_at TEXT,apply_mode TEXT NOT NULL,status TEXT NOT NULL,
      rows_inserted INTEGER NOT NULL DEFAULT 0,rows_updated INTEGER NOT NULL DEFAULT 0,
      rows_closed INTEGER NOT NULL DEFAULT 0,rows_reopened INTEGER NOT NULL DEFAULT 0,
      matches_updated INTEGER NOT NULL DEFAULT 0,duration_ms INTEGER NOT NULL DEFAULT 0,
      error_code TEXT,error_detail TEXT)""")
    connection.execute("""CREATE TABLE IF NOT EXISTS data_release_review_items (
      review_id TEXT PRIMARY KEY,release_id TEXT NOT NULL REFERENCES data_release_ledger(release_id)
        DEFERRABLE INITIALLY DEFERRED,source_id TEXT NOT NULL,
      source_identity TEXT NOT NULL,job_id TEXT,reason_code TEXT NOT NULL,
      evidence_json TEXT NOT NULL DEFAULT '{}',review_status TEXT NOT NULL DEFAULT 'PENDING',
      created_at TEXT NOT NULL,UNIQUE(release_id,source_id,source_identity,reason_code))""")
    connection.execute("""CREATE INDEX IF NOT EXISTS idx_data_release_ledger_applied
      ON data_release_ledger(applied_at,release_id)""")
    connection.execute("""CREATE UNIQUE INDEX IF NOT EXISTS uq_data_release_ledger_parent
      ON data_release_ledger(COALESCE(previous_release_id,''))""")
    connection.execute("""CREATE INDEX IF NOT EXISTS idx_data_release_apply_runs_release
      ON data_release_apply_runs(release_id,started_at)""")
    connection.execute("""CREATE INDEX IF NOT EXISTS idx_data_release_review_pending
      ON data_release_review_items(review_status,created_at)""")


def _normalize_list(value):
    if value is None:
        return []
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
            value = decoded if isinstance(decoded, list) else [value]
        except (TypeError, ValueError):
            value = [value]
    return sorted({_text(item) for item in value if _text(item)})


def source_identity(source_id, record):
    """Return a stable source-local identity, never title/company alone."""
    identity_record = dict(record or {})
    # ``job_id`` is often a derived canonical key containing title/company.
    # It is not source-native evidence and must not decide daily identity.
    identity_record.pop("job_id", None)
    native_fields = (
        "source_record_key", "source_job_key", "external_job_id",
        "external_requisition_id", "requisition_id", "source_job_id",
        "external_application_id", "permanent_row_id",
    )
    if not any(identity_record.get(key) for key in native_fields):
        identity_record["source_job_key"] = (
            identity_record.get("official_job_id") or identity_record.get("ats_id"))
    if any(identity_record.get(key) for key in native_fields):
        key = store.stable_source_record_key(source_id, identity_record)
        return "" if key.startswith("fingerprint:") else key
    key = store.stable_source_record_key(source_id, identity_record)
    return "" if key.startswith("fingerprint:") else key


def semantic_record(source, record):
    """Normalize only user-meaningful source fields for deterministic diff."""
    raw = dict(record or {})
    source_id = _text(source.get("source_id"))
    expected_company = _text(
        raw.get("canonical_employer_name") or raw.get("expected_company")
        or source.get("company"))
    company_id = _text(
        raw.get("canonical_employer_id") or raw.get("company_id")
        or source.get("company_id"))
    governed_binding = bool(raw.get("_governed_employer_binding"))
    source_company = _text(raw.get("company") or expected_company)
    identity_record = dict(raw)
    if expected_company and company_id:
        identity_record["company"] = expected_company
    result = {
        "source_id": source_id,
        "source_identity": source_identity(source_id, identity_record),
        "company_id": company_id,
        "expected_company": expected_company,
        "job_id": _text(raw.get("job_id")),
        "canonical_job_id": _text(raw.get("canonical_job_id")),
        "position": _text(raw.get("position") or raw.get("title")),
        "company": expected_company if governed_binding else source_company,
        "source_company": source_company,
        "governed_source_name_verified": bool(
            raw.get("_governed_source_name_verified")),
        "recruiting_organization": _text(
            raw.get("recruiting_organization") or raw.get("recruitingOrganization")),
        "location": _text(raw.get("location")),
        "industry": _text(raw.get("industry")),
        "job_category": _text(raw.get("job_category") or raw.get("job_family")),
        "requirements": _text(raw.get("requirements")),
        "description": _text(raw.get("description")),
        "education": _text(raw.get("education") or raw.get("education_text")),
        "major": _text(raw.get("major") or raw.get("major_requirement")),
        "deadline_at": _text(raw.get("deadline_at") or raw.get("valid_through")),
        "apply_url": store.canonical_job_url(
            raw.get("apply_url") or raw.get("application_url") or ""),
        "employment_type": _text(raw.get("employment_type")),
        "recruit_status": _text(
            raw.get("record_status") or raw.get("recruit_status")
            or raw.get("deadline_status")),
        "batch": _text(raw.get("batch")),
        "jiebie_years": _normalize_list(raw.get("jiebie_years")),
        "requisition_id": _text(
            raw.get("external_requisition_id") or raw.get("requisition_id"),
            compact=True),
        "source_job_id": _text(
            raw.get("source_job_id") or raw.get("source_job_key"), compact=True),
        "raw_record": raw,
    }
    if not result["job_id"] and result["source_identity"]:
        result["job_id"] = "j_daily_" + _sha256_bytes(
            (source_id + "\0" + result["source_identity"]).encode("utf-8"))[:28]
    fingerprint_payload = {key: result[key] for key in SEMANTIC_FIELDS}
    result["semantic_fingerprint"] = _sha256_json(fingerprint_payload)
    result["closure_evidence"] = _closure_evidence(raw, result)
    result["explicit_closed"] = bool(result["closure_evidence"])
    result["explicit_invalid"] = _explicit_invalid(raw, result)
    result["review_reasons"] = record_review_reasons(result)
    return result


def _closure_evidence(raw, record):
    status = _text(record.get("recruit_status")).upper()
    if status in TERMINAL_CLOSED:
        return "explicit_source_status"
    lowered = status.casefold()
    if any(marker in lowered for marker in (
        "已关闭", "已截止", "停止招聘", "招聘结束", "下线", "expired",
        "closed", "inactive", "no longer accepting",
    )):
        return "explicit_source_status"
    record_scope = _text(
        raw.get("fetch_scope") or raw.get("evidence_scope")).upper()
    http_status = int(raw.get("record_http_status") or 0)
    if record_scope in {"JOB_DETAIL", "SOURCE_RECORD"} and http_status in {404, 410}:
        return "record_http_" + str(http_status)
    if (raw.get("source_page_reachable") is True
            and raw.get("job_removed_from_source") is True):
        return "reachable_source_explicitly_removed"
    return ""


def _scan_reference_date(value):
    """Return the scanner-local calendar date, or ``None`` when unparseable.

    A malformed scan timestamp must not turn a stale source date into a close.
    Daily scans use Asia/Shanghai as the business calendar when the timestamp
    carries an offset; a date-only timestamp remains the source-provided date.
    """
    text = _text(value)
    if not text:
        return None
    try:
        parsed = datetime.datetime.fromisoformat(
            text.replace("Z", "+00:00") if text.endswith("Z") else text)
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        return parsed.astimezone(store.TZ).date()
    return parsed.date()


def _strict_deadline_date(value):
    """Parse only one complete ISO-like application deadline value.

    This intentionally rejects prose, ranges, partial dates, and trailing
    annotations.  Those forms are useful source evidence but are not safe
    enough to hide a public job automatically.
    """
    text = _text(value)
    matched = _STRICT_DEADLINE_RE.fullmatch(text)
    if not matched:
        return None
    normalized = text.replace("/", "-")
    try:
        parsed = datetime.datetime.fromisoformat(
            normalized.replace("Z", "+00:00") if normalized.endswith("Z")
            else normalized)
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        return parsed.astimezone(store.TZ).date()
    return parsed.date()


def _explicit_reopen_or_extension(raw, record):
    """Return an explicit reopen/extension marker that blocks date closure."""
    raw = raw if isinstance(raw, dict) else {}
    values = [
        raw.get("recruit_status"), raw.get("record_status"),
        raw.get("deadline_status"), raw.get("application_status"),
        raw.get("status"), raw.get("deadline_raw"), raw.get("deadline_evidence"),
        record.get("recruit_status"),
    ]
    for value in values:
        lowered = _text(value).casefold()
        marker = next((item for item in _REOPEN_OR_EXTENSION_MARKERS
                       if item.casefold() in lowered), "")
        if marker:
            return marker
    return ""


def _expired_deadline_evidence(raw, record, reference_date):
    """Return strict expiry evidence, never an inferred date-only closure.

    A closing candidate requires exactly one unambiguous, fully parsed source
    deadline and a scanner date after it.  Explicit reopening or extension
    evidence wins over an otherwise stale deadline.
    """
    if reference_date is None or _explicit_reopen_or_extension(raw, record):
        return {}
    raw = raw if isinstance(raw, dict) else {}
    candidates = []
    for field in _DEADLINE_FIELDS:
        if field not in raw:
            continue
        value = _text(raw.get(field))
        if value:
            candidates.append((field, value))
    if not candidates:
        value = _text(record.get("deadline_at"))
        if value:
            candidates.append(("deadline_at", value))
    if not candidates:
        return {}
    parsed = []
    for field, value in candidates:
        deadline = _strict_deadline_date(value)
        if deadline is None:
            return {}
        parsed.append((field, value, deadline))
    dates = {value[2] for value in parsed}
    if len(dates) != 1:
        return {}
    deadline = parsed[0][2]
    if deadline >= reference_date:
        return {}
    return {
        "closure": "expired_application_deadline",
        "deadline_field": parsed[0][0],
        "deadline_at": parsed[0][1],
        "deadline_date": deadline.isoformat(),
        "reference_date": reference_date.isoformat(),
    }


def _reopened_stale_deadline(raw, record, reference_date):
    """Whether a reopen marker conflicts with an otherwise expired date."""
    if reference_date is None or not _explicit_reopen_or_extension(raw, record):
        return False
    deadline = _strict_deadline_date(record.get("deadline_at"))
    return bool(deadline and deadline < reference_date)


def _explicit_invalid(raw, record):
    status = _text(record.get("recruit_status")).upper()
    return bool(raw.get("is_valid_job") is False or status in {
        "INVALID", "NOT_A_JOB", "NON_RECRUITMENT", "SOURCE_INVALID"})


def record_review_reasons(record):
    reasons = []
    if not record.get("source_identity"):
        reasons.append("SOURCE_IDENTITY_MISSING")
    if len(_text(record.get("position"))) < 2:
        reasons.append("INVALID_POSITION")
    company = record.get("company") or ""
    source_company = record.get("source_company") or company
    expected = record.get("expected_company") or ""
    if (unsafe_public_name(company) or unsafe_public_name(source_company)
            or unsafe_public_name(expected)):
        reasons.append("UNSAFE_PUBLIC_COMPANY_NAME")
    if (expected and source_company
            and not record.get("governed_source_name_verified")
            and _name_key(expected) != _name_key(source_company)):
        reasons.append("HUMAN_GOVERNED_COMPANY_CONFLICT")
    company_id = record.get("company_id") or ""
    if not company_id:
        reasons.append("CANONICAL_EMPLOYER_BINDING_REQUIRED")
    return sorted(set(reasons))


def _scan_core(sources):
    return {
        "format_version": FORMAT_VERSION,
        "scanner_version": PIPELINE_VERSION,
        "sources": sources,
    }


def _baseline_quarantine_control(records):
    """Validate frozen baseline roots and index only their exact lineage.

    Quarantine is a local-control-plane feature.  It cannot use title,
    employer, location, URL similarity, or an inferred canonical job to match
    a subsequent scan.  A record without exact source lineage is therefore
    unsafe for delta analysis and blocks before any event can be generated.
    """

    if records in (None, []):
        return {
            "records": [], "by_root": {}, "by_lineage": {},
            "contract_sha256": _sha256_json([]),
        }
    if not isinstance(records, list):
        raise PipelineError("APPROVED_BASELINE_QUARANTINE_INVALID")
    try:
        from baseline_quarantine import quarantine_index
        by_root = quarantine_index(records)
    except (ImportError, TypeError, ValueError) as exc:
        raise PipelineError("APPROVED_BASELINE_QUARANTINE_INVALID") from exc
    normalized = [by_root[root] for root in sorted(by_root)]
    by_lineage = {}
    for root, record in by_root.items():
        lineage = record.get("source_lineage") or []
        if not lineage:
            raise PipelineError("QUARANTINE_DELTA_LINEAGE_REQUIRED", root)
        for item in lineage:
            source_id = _text(item.get("source_id"), compact=True)
            identity = _text(item.get("source_identity"), compact=True)
            if not source_id or not identity:
                raise PipelineError("QUARANTINE_DELTA_LINEAGE_REQUIRED", root)
            key = (source_id, identity)
            existing = by_lineage.get(key)
            if existing and existing["root_job_id"] != root:
                raise PipelineError("QUARANTINE_DELTA_LINEAGE_CONFLICT", source_id)
            by_lineage[key] = record
    return {
        "records": normalized,
        "by_root": by_root,
        "by_lineage": by_lineage,
        "contract_sha256": _sha256_json(normalized),
    }


def _legacy_quarantine_control_manifest(control):
    """Reconstruct the frozen v1 declaration for old release verification."""

    records = list(control.get("records") or [])
    return {
        "version": 1,
        "root_count": len(control.get("by_root") or {}),
        "lineage_count": len(control.get("by_lineage") or {}),
        "contract_sha256": control.get("contract_sha256") or _sha256_json(records),
        "apply_allowed": not bool(records),
        "local_review_only": bool(records),
    }


def _known_safe_baseline_quarantine_record(record):
    """Require evidence that one historical quarantine is private and isolated.

    The legacy record is accepted only after ``_baseline_quarantine_control``
    has validated its destructive-action contract and exact source lineage.
    This stronger release check also requires the recovered root-sidecar
    manifest reference and proves every frozen opening is non-public.
    """

    state = dict(record.get("current_state") or {})
    if (state.get("public_visible") is not False
            or _text(state.get("public_status")).upper() != "QUARANTINED"):
        return False
    openings = list(record.get("observed_openings") or [])
    if (not openings or any(not isinstance(item, dict) for item in openings)
            or any(item.get("public_visible") is not False
                   or _text(item.get("public_status")).upper() != "QUARANTINED"
                   for item in openings)):
        return False
    sidecar_references = [
        _text(value, compact=True)
        for value in record.get("evidence_references") or []]
    if not any(re.fullmatch(r"sidecar_manifest_sha256:[0-9a-f]{64}", value)
               for value in sidecar_references):
        return False
    return bool(record.get("source_lineage"))


def _quarantine_control_manifest(control, delta=None):
    """Declare baseline safety separately from release-scoped blockers."""

    records = list(control.get("records") or [])
    by_root = dict(control.get("by_root") or {})
    by_lineage = dict(control.get("by_lineage") or {})
    safe_roots = {
        root for root, record in by_root.items()
        if _known_safe_baseline_quarantine_record(record)}
    blocking_roots = set(by_root) - safe_roots
    historical_review_events = 0
    lifecycle_guard_events = 0
    release_scoped_review_events = 0
    release_scoped_invalid_events = 0
    baseline_mutation_violations = 0
    for event in (delta or {}).get("events", []):
        action = _text(event.get("action"), compact=True).upper()
        key = (
            _text(event.get("source_id"), compact=True),
            _text(event.get("source_identity"), compact=True),
        )
        frozen = by_lineage.get(key)
        evidence = dict(event.get("evidence") or {})
        reasons = set(evidence.get("reasons") or [])
        safe_historical = bool(
            frozen
            and frozen.get("root_job_id") in safe_roots
            and action == "NEEDS_REVIEW"
            and evidence.get("quarantine_root_id") == frozen.get("root_job_id")
            and evidence.get("destructive_action_eligible") is False
            and evidence.get("review_scope") == "KNOWN_SAFE_BASELINE_QUARANTINE"
            and evidence.get("release_apply_blocker") is False
            and reasons
            and reasons <= {
                "BASELINE_QUARANTINED",
                "BASELINE_QUARANTINED_MISSING_FROM_HEALTHY_SOURCE",
            })
        if safe_historical:
            historical_review_events += 1
        elif (action == "NEEDS_REVIEW"
              and reasons == {"CONSECUTIVE_MISSING_PENDING"}
              and bool(event.get("job_id"))
              and 0 < int(evidence.get("missing_successes") or 0)
              < int(evidence.get("threshold") or 0)):
            # This pre-closure guard writes only the source absence streak; it
            # is neither a new unresolved entity nor a public mutation.
            lifecycle_guard_events += 1
        elif action == "NEEDS_REVIEW":
            release_scoped_review_events += 1
        if action == "INVALID":
            release_scoped_invalid_events += 1
        if frozen and not safe_historical:
            baseline_mutation_violations += 1
        if action in {"NEW", "UPDATED", "CLOSED", "REOPENED"}:
            record = event.get("record") if isinstance(event.get("record"), dict) else {}
            previous = (event.get("previous_record")
                        if isinstance(event.get("previous_record"), dict) else {})
            if ({_text(event.get("job_id"), compact=True),
                 _text(record.get("job_id"), compact=True),
                 _text(previous.get("job_id"), compact=True)} & safe_roots):
                baseline_mutation_violations += 1
    apply_allowed = not any((
        blocking_roots,
        baseline_mutation_violations,
        release_scoped_review_events,
        release_scoped_invalid_events,
    ))
    return {
        "version": QUARANTINE_CONTROL_VERSION,
        "classification": "KNOWN_SAFE_BASELINE_QUARANTINE_ISOLATION",
        "atomic_release": True,
        "root_count": len(by_root),
        "lineage_count": len(by_lineage),
        "known_safe_baseline_root_count": len(safe_roots),
        "blocking_baseline_root_count": len(blocking_roots),
        "known_safe_historical_review_event_count": historical_review_events,
        "nonblocking_lifecycle_guard_event_count": lifecycle_guard_events,
        "release_scoped_needs_review_count": release_scoped_review_events,
        "release_scoped_invalid_count": release_scoped_invalid_events,
        "known_safe_mutation_violation_count": baseline_mutation_violations,
        "mutation_set_excludes_known_safe_quarantine": (
            baseline_mutation_violations == 0),
        "contract_sha256": control.get("contract_sha256") or _sha256_json(records),
        "apply_allowed": apply_allowed,
        "local_review_only": not apply_allowed,
    }


def _validate_quarantine_control_manifest(value, control, delta=None):
    """Prove a manifest declares exactly the sidecar carried by its snapshot."""

    if not isinstance(value, dict):
        raise PipelineError("RELEASE_QUARANTINE_CONTROL_INVALID")
    version = value.get("version")
    if version == 1:
        expected = _legacy_quarantine_control_manifest(control)
    elif version == QUARANTINE_CONTROL_VERSION:
        expected = _quarantine_control_manifest(control, delta)
    else:
        raise PipelineError("RELEASE_QUARANTINE_CONTROL_INVALID")
    if set(value) != set(expected):
        raise PipelineError("RELEASE_QUARANTINE_CONTROL_INVALID")
    if value != expected:
        raise PipelineError("RELEASE_QUARANTINE_CONTROL_MISMATCH")
    return expected


def _release_baseline_quarantine(previous_release):
    """Load the only quarantine format that can participate in delta analysis.

    Older production-baseline imports also expose a row-level ``quarantine``
    list for importer diagnostics.  That format has no frozen state or exact
    source lineage and must never be treated as this control plane sidecar.
    """

    previous_release = previous_release or {}
    snapshot = dict(previous_release.get("snapshot") or {})
    control = _baseline_quarantine_control(snapshot.get("baseline_quarantine", []))
    # The recovered-baseline helper may hand a context directly to this
    # function before it has been written as a release artifact.  Accept a
    # top-level *contract-shaped* sidecar only when it is byte-for-byte the
    # same normalized control carried by the snapshot.  Do not interpret the
    # legacy importer diagnostic list (row_number/reason_code) as a sidecar.
    direct = previous_release.get("quarantine")
    contract_shaped = (
        isinstance(direct, list)
        and any(isinstance(item, dict) and (
            "contract_version" in item or item.get("status") == "BASELINE_QUARANTINED")
                for item in direct))
    if contract_shaped:
        direct_control = _baseline_quarantine_control(direct)
        if direct_control["contract_sha256"] != control["contract_sha256"]:
            raise PipelineError("RELEASE_QUARANTINE_SIDECAR_MISMATCH")
    manifest = dict(previous_release.get("manifest") or {})
    declared = manifest.get("quarantine_control")
    if declared is not None:
        _validate_quarantine_control_manifest(
            declared, control, previous_release.get("delta"))
    return control


def build_scan_snapshot(source_results, created_at=None, started_at=None, finished_at=None,
                        public_projection=None, baseline_quarantine=None):
    created_at = created_at or _now()
    started_at = started_at or created_at
    finished_at = finished_at or created_at
    sources = []
    for source in sorted(source_results, key=lambda item: item["source_id"]):
        item = dict(source)
        normalized = [semantic_record(item, record) for record in item.get("records", [])]
        job_id_counts = {}
        for record in normalized:
            job_id = record.get("job_id") or ""
            if job_id:
                job_id_counts[job_id] = job_id_counts.get(job_id, 0) + 1
        for record in normalized:
            if (record.get("source_identity")
                    and not record.get("canonical_job_id")
                    and job_id_counts.get(record.get("job_id") or "", 0) > 1):
                record["job_id"] = "j_daily_" + _sha256_bytes(
                    (item["source_id"] + "\0" + record["source_identity"])
                    .encode("utf-8"))[:28]
        normalized.sort(key=lambda record: (
            record["source_identity"], record["job_id"],
            record["semantic_fingerprint"]))
        identity_counts = {}
        for record in normalized:
            identity = record["source_identity"]
            if identity:
                identity_counts[identity] = identity_counts.get(identity, 0) + 1
        item["duplicate_identity_count"] = sum(
            count - 1 for count in identity_counts.values())
        duplicate_identities = {
            identity for identity, count in identity_counts.items() if count > 1}
        for record in normalized:
            if record["source_identity"] in duplicate_identities:
                record["review_reasons"] = sorted(set(
                    record["review_reasons"] + ["DUPLICATE_SOURCE_IDENTITY"]))
        item["records"] = normalized
        item["records_scanned"] = len(normalized)
        item.setdefault("health", "HEALTHY")
        item.setdefault("status", "COMPLETE_SUCCESS")
        item.setdefault("error_code", "")
        item.setdefault("error_detail", "")
        sources.append(item)
    core = _scan_core(sources)
    quarantine = _baseline_quarantine_control(baseline_quarantine)
    identity = {
        **core, "created_at": created_at,
        "started_at": started_at, "finished_at": finished_at,
        "public_projection": public_projection or [],
    }
    if quarantine["records"]:
        identity["baseline_quarantine"] = quarantine["records"]
    snapshot = {
        **core,
        "snapshot_id": "scan_" + _sha256_json(identity)[:32],
        "created_at": created_at,
        "started_at": started_at,
        "finished_at": finished_at,
        "public_projection": _public_projection_rows(public_projection),
    }
    if quarantine["records"]:
        snapshot["baseline_quarantine"] = quarantine["records"]
    return snapshot


def _governed_employer_index(governance_index=None):
    if governance_index is not None:
        if not isinstance(governance_index, dict):
            raise PipelineError("INVALID_GOVERNANCE_INDEX")
        employers = governance_index.get("employers_by_id") or {}
        bindings = governance_index.get("source_bindings_by_id") or {}
        raw_public_company_ids = governance_index.get("public_company_ids")
        if (raw_public_company_ids is not None
                and not isinstance(raw_public_company_ids, (list, tuple, set))):
            raise PipelineError("INVALID_GOVERNANCE_INDEX")
        public_company_ids = {
            _text(value) for value in (raw_public_company_ids or []) if _text(value)
        }
        if not isinstance(employers, dict) or not isinstance(bindings, dict):
            raise PipelineError("INVALID_GOVERNANCE_INDEX")
        employer_by_id = {
            str(employer_id): dict(row) for employer_id, row in employers.items()
            if isinstance(row, dict)
            and (not public_company_ids or str(employer_id) in public_company_ids)
            and _text(row.get("employer_status") or "ACTIVE").upper() == "ACTIVE"
            and _text(row.get("mapping_status") or "MAPPED").upper() == "MAPPED"
            and not unsafe_public_name(row.get("canonical_name"))
        }
        by_key = {}
        for employer_id, row in employer_by_id.items():
            by_key.setdefault(_name_key(row.get("canonical_name")), set()).add(
                employer_id)
            for alias in row.get("verified_aliases") or []:
                if not unsafe_public_name(alias):
                    by_key.setdefault(_name_key(alias), set()).add(employer_id)
        return employer_by_id, by_key
    connection = store.conn()
    try:
        employers = [dict(row) for row in connection.execute(
            """SELECT employer_id,canonical_name FROM employer_entities
                WHERE employer_status='ACTIVE' AND mapping_status='MAPPED'
                ORDER BY employer_id""").fetchall()]
        aliases = [dict(row) for row in connection.execute(
            """SELECT employer_id,alias_name FROM employer_aliases
                WHERE mapping_status='VERIFIED' ORDER BY employer_id,alias_id""").fetchall()]
    finally:
        connection.close()
    by_key = {}
    employer_by_id = {row["employer_id"]: row for row in employers}
    for row in employers:
        if not unsafe_public_name(row["canonical_name"]):
            by_key.setdefault(_name_key(row["canonical_name"]), set()).add(
                row["employer_id"])
    for row in aliases:
        if row["employer_id"] in employer_by_id and not unsafe_public_name(
                row["alias_name"]):
            by_key.setdefault(_name_key(row["alias_name"]), set()).add(
                row["employer_id"])
    return employer_by_id, by_key


def _approved_baseline_governance_index(previous_release):
    """Return the verified baseline governance index, never a local fallback.

    An imported production-equivalent baseline is deliberately usable from an
    isolated scanner.  Its employer IDs therefore must be checked against the
    governance snapshot that was verified with the baseline artifact, not
    against whichever database happens to be configured on the scanner host.
    """
    manifest = dict((previous_release or {}).get("manifest") or {})
    if manifest.get("approval_status") != "APPROVED_BASELINE":
        return None
    governance_index = (previous_release or {}).get("governance_index")
    if not isinstance(governance_index, dict):
        raise PipelineError("APPROVED_BASELINE_GOVERNANCE_REQUIRED")
    employers = governance_index.get("employers_by_id")
    bindings = governance_index.get("source_bindings_by_id")
    public_company_ids = governance_index.get("public_company_ids")
    if (not isinstance(employers, dict) or not employers
            or not isinstance(bindings, dict)
            or not isinstance(public_company_ids, (list, tuple, set))
            or not public_company_ids):
        raise PipelineError("APPROVED_BASELINE_GOVERNANCE_INVALID")
    public_company_ids = {_text(value) for value in public_company_ids if _text(value)}
    if not public_company_ids:
        raise PipelineError("APPROVED_BASELINE_GOVERNANCE_INVALID")
    # Validate the supplied JSON shape before it reaches the gate.  This is
    # intentionally stricter than a failed FK check: no malformed artifact can
    # make the scanner silently consult its local database.
    for employer_id, employer in employers.items():
        if (not isinstance(employer, dict)
                or _text(employer_id) != _text(employer.get("employer_id"))
                or not _text(employer.get("canonical_name"))
                or unsafe_public_name(employer.get("canonical_name"))
                or _text(employer.get("employer_status") or "ACTIVE").upper() != "ACTIVE"
                or _text(employer.get("mapping_status") or "MAPPED").upper() != "MAPPED"
                or _text(employer_id) not in public_company_ids
                or not isinstance(employer.get("verified_aliases") or [], list)):
            raise PipelineError("APPROVED_BASELINE_GOVERNANCE_INVALID")
    for source_id, source_bindings in bindings.items():
        if not _text(source_id) or not isinstance(source_bindings, list):
            raise PipelineError("APPROVED_BASELINE_GOVERNANCE_INVALID")
        for binding in source_bindings:
            if (not isinstance(binding, dict)
                    or _text(binding.get("source_id")) != _text(source_id)
                    or _text(binding.get("canonical_employer_id")) not in employers):
                raise PipelineError("APPROVED_BASELINE_GOVERNANCE_INVALID")
    return governance_index


def _approved_baseline_quarantine(previous_release):
    """Return the validated local-only control for a quarantined baseline."""

    manifest = dict((previous_release or {}).get("manifest") or {})
    if manifest.get("approval_status") != "APPROVED_BASELINE":
        return _release_baseline_quarantine(previous_release)
    try:
        return _release_baseline_quarantine(previous_release)
    except PipelineError as exc:
        raise PipelineError("APPROVED_BASELINE_QUARANTINE_INVALID") from exc


def bind_governed_employers(source_results, governance_index=None):
    """Attach only existing canonical or verified-alias employer bindings."""
    employer_by_id, by_key = _governed_employer_index(governance_index)
    source_bindings = ((governance_index or {}).get("source_bindings_by_id") or {})
    bound = []
    for source in source_results:
        item = dict(source)
        records = []
        for value in item.get("records", []):
            record = dict(value)
            explicit_id = _text(record.get("canonical_employer_id"))
            if governance_index is None and not explicit_id:
                explicit_id = _text(record.get("company_id"))
            employer = employer_by_id.get(explicit_id) if explicit_id else None
            if not employer:
                company = _text(record.get("company"))
                candidates = by_key.get(_name_key(company), set()) if company else set()
                source_id = source.get("source_id") or ""
                allowed = {
                    _text(binding.get("canonical_employer_id"))
                    for binding in source_bindings.get(source_id, [])
                    if isinstance(binding, dict) and binding.get("canonical_employer_id")
                }
                if allowed:
                    candidates = candidates & allowed
                if len(candidates) == 1:
                    employer = employer_by_id[next(iter(candidates))]
            if employer:
                source_company = _text(record.get("company"))
                verified_names = by_key.get(_name_key(source_company), set())
                record["canonical_employer_id"] = employer["employer_id"]
                record["canonical_employer_name"] = employer["canonical_name"]
                record["_governed_employer_binding"] = True
                record["_governed_source_name_verified"] = bool(
                    source_company and employer["employer_id"] in verified_names)
            else:
                record.pop("canonical_employer_id", None)
                record.pop("company_id", None)
            records.append(record)
        item["records"] = records
        bound.append(item)
    return bound


def scan_external_snapshot(path, created_at=None, governance_index=None):
    """Normalize a trusted-client or source-results artifact without DB writes."""
    if os.environ.get("JOBRADAR_DATA_UPDATE_MODE", "").upper() == "PAUSED":
        raise PipelineError("PIPELINE_PAUSED")
    payload = _read_json(path)
    if payload.get("demo"):
        raise PipelineError("DEMO_SCAN_REJECTED")
    if isinstance(payload.get("source_results"), list):
        results = payload["source_results"]
    elif isinstance(payload.get("sources"), dict):
        results = []
        failed = {
            "unavailable", "error", "partial_result", "request_failed", "timeout",
            "blocked", "parser_failed", "schema_changed",
        }
        for source_id, spec in sorted(payload["sources"].items()):
            if not isinstance(spec, dict):
                spec = {"status": "error", "error_code": "INVALID_SOURCE_SPEC"}
            status = _text(spec.get("status")).lower()
            healthy = status in {"ok", "complete_success"}
            results.append({
                "source_id": source_id,
                "company_id": spec.get("company_id") or "",
                "company": spec.get("company") or "",
                "provider": spec.get("provider") or "trusted_client",
                "health": "HEALTHY" if healthy else (
                    "FAILED" if status in failed else "DEGRADED"),
                "status": "COMPLETE_SUCCESS" if healthy else "FETCH_FAILED",
                "error_code": spec.get("error_code") or (
                    "" if healthy else "SOURCE_UNHEALTHY"),
                "error_detail": spec.get("error_detail") or "",
                "records": list(spec.get("jobs") or spec.get("records") or []),
            })
    else:
        raise PipelineError("INVALID_EXTERNAL_SCAN_FORMAT")
    timestamp = created_at or _now()
    return build_scan_snapshot(
        bind_governed_employers(results, governance_index=governance_index),
        created_at=timestamp,
        started_at=payload.get("started_at") or timestamp,
        finished_at=payload.get("finished_at") or timestamp)


def build_production_baseline_snapshot(imported_baseline, created_at=None,
                                       baseline_quarantine=None):
    """Turn a validated production export into the scanner's previous state.

    This is a filesystem/control-plane operation. It does not open the local
    or production database and it preserves the export's explicit public
    opening-to-canonical-root projection.
    """
    if not isinstance(imported_baseline, dict):
        raise PipelineError("INVALID_BASELINE_IMPORT")
    source_results = imported_baseline.get("source_results")
    governance_index = imported_baseline.get("governance_index")
    if not isinstance(source_results, list) or not isinstance(governance_index, dict):
        raise PipelineError("INVALID_BASELINE_IMPORT")
    projection = imported_baseline.get("public_projection") or {}
    rows = projection.get("public_job_roots") or []
    timestamp = created_at or (imported_baseline.get("provenance") or {}).get("exported_at")
    if not timestamp:
        raise PipelineError("BASELINE_TIMESTAMP_REQUIRED")
    baseline_scan = build_scan_snapshot(
        bind_governed_employers(source_results, governance_index=governance_index),
        created_at=timestamp, started_at=timestamp, finished_at=timestamp,
        public_projection=rows, baseline_quarantine=baseline_quarantine)
    # A scan snapshot contains raw source results; a subsequent delta needs an
    # effective snapshot with a flat ``records`` state.  Materialize that
    # state locally so a production-equivalent baseline cannot reclassify its
    # current records as NEW on the first real scan.
    _, effective_snapshot = build_delta(
        {}, baseline_scan, quarantine_records=baseline_quarantine)
    return effective_snapshot


def _previous_source_counts(store_root):
    latest = load_latest_approved(store_root)
    counts = {}
    if not latest:
        return counts
    for record in latest["snapshot"].get("records", []):
        if record.get("lifecycle") != "CLOSED":
            source_id = record.get("source_id")
            counts[source_id] = counts.get(source_id, 0) + 1
    return counts


def _scan_feed(row, feed, previous_count=0, fetcher=None):
    started = time.monotonic()
    result = {
        "source_id": row["source_id"],
        "company_id": row.get("company_id") or "",
        "company": row.get("company_name") or feed.get("company") or "",
        "provider": feed.get("provider") or "",
        "records": [], "health": "FAILED", "status": "FETCH_FAILED",
        "error_code": "", "error_detail": "",
    }
    try:
        if feed["provider"] == "workday":
            payload = ats_sources._workday_fetch_all(feed, fetcher=fetcher)
        else:
            payload = ats_sources._fetch_json(
                ats_sources.endpoint(feed), fetcher=fetcher, feed=feed)
        records = list(ats_sources.PARSERS[feed["provider"]](payload, feed))
        diagnostics = ats_sources._snapshot_diagnostics(payload, records)
        result["records"] = records
        result["status"] = diagnostics["outcome"]
        if diagnostics["outcome"] != "COMPLETE_SUCCESS":
            result["health"] = "DEGRADED"
            result["error_code"] = "PARTIAL_RESULT"
        elif previous_count and not records:
            result["health"] = "DEGRADED"
            result["status"] = "EMPTY_SUSPICIOUS"
            result["error_code"] = "EMPTY_SUSPICIOUS"
        elif (previous_count >= 3 and records
              and len(records) < previous_count * (1.0 - config.SOURCE_DROP_REVIEW_RATIO)):
            result["health"] = "DEGRADED"
            result["status"] = "DROP_QUARANTINED"
            result["error_code"] = "DROP_QUARANTINED"
        else:
            result["health"] = "HEALTHY"
            result["status"] = "COMPLETE_SUCCESS"
        result["diagnostics"] = diagnostics
    except Exception as exc:
        result["health"] = "FAILED"
        result["status"] = "FETCH_FAILED"
        result["error_code"] = type(exc).__name__
        result["error_detail"] = str(exc)[:500]
    result["duration_ms"] = int((time.monotonic() - started) * 1000)
    return result


def scan_registered_sources(store_root, source_ids=None, limit=0, max_workers=4,
                            due_only=False, fetcher=None, created_at=None,
                            governance_index=None):
    """Read the verified source registry and write no database business rows."""
    if os.environ.get("JOBRADAR_DATA_UPDATE_MODE", "").upper() == "PAUSED":
        raise PipelineError("PIPELINE_PAUSED")
    started_at = created_at or _now()
    requested = {str(value) for value in (source_ids or []) if str(value)}
    rows = [row for row in store.get_company_source_registry_rows(include_pending=True)
            if row.get("review_status") == "verified"
            and bool(row.get("sync_enabled"))
            and (not requested or row["source_id"] in requested)
            and (not due_only or requested or source_orchestrator._is_due(row))]
    if limit:
        rows = rows[:max(1, min(int(limit), 5000))]
    metadata = source_orchestrator._seed_metadata()
    previous_counts = _previous_source_counts(store_root)
    immediate, runnable = [], []
    for row in rows:
        provider = str(row.get("ats_type") or "")
        if row.get("access_status") in source_orchestrator.BLOCKED_ACCESS:
            immediate.append({
                "source_id": row["source_id"], "company_id": row.get("company_id") or "",
                "company": row.get("company_name") or "", "provider": provider,
                "records": [], "health": "FAILED", "status": "FETCH_FAILED",
                "error_code": "AUTHORIZATION_REQUIRED", "error_detail": "",
            })
            continue
        if provider not in ats_sources.PARSERS:
            immediate.append({
                "source_id": row["source_id"], "company_id": row.get("company_id") or "",
                "company": row.get("company_name") or "", "provider": provider,
                "records": [], "health": "DEGRADED", "status": "ADAPTER_UNAVAILABLE",
                "error_code": "ADAPTER_UNAVAILABLE", "error_detail": "",
            })
            continue
        feed = source_orchestrator.materialize_feed(
            row, metadata.get(row["source_id"]))
        runnable.append((row, feed))
    results = list(immediate)
    workers = max(1, min(int(max_workers or 1), 8, len(runnable) or 1))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="daily-scan") as pool:
        futures = {
            pool.submit(_scan_feed, row, feed,
                        previous_counts.get(row["source_id"], 0), fetcher): row
            for row, feed in runnable
        }
        for future in as_completed(futures):
            results.append(future.result())
    finished_at = created_at or _now()
    return build_scan_snapshot(
        bind_governed_employers(results, governance_index=governance_index),
        created_at=finished_at,
        started_at=started_at, finished_at=finished_at)


def write_scan_snapshot(scan, store_root):
    root = Path(store_root)
    scans = root / "scans"
    scans.mkdir(parents=True, exist_ok=True)
    path = scans / (scan["snapshot_id"] + ".json")
    if path.exists():
        existing = _read_json(path)
        if existing != scan:
            raise PipelineError("IMMUTABLE_SCAN_CONFLICT", scan["snapshot_id"])
    else:
        temporary = scans / ("." + scan["snapshot_id"] + ".tmp")
        _write_json(temporary, scan)
        os.replace(temporary, path)
    pointer = root / "latest-scan.json"
    temporary_pointer = root / (".latest-scan-" + scan["snapshot_id"] + ".tmp")
    _write_json(temporary_pointer, {
        "snapshot_id": scan["snapshot_id"], "path": str(path.relative_to(root)),
        "sha256": _file_sha256(path), "created_at": scan["created_at"],
    })
    os.replace(temporary_pointer, pointer)
    return str(path)


def load_latest_scan(store_root):
    root = Path(store_root)
    pointer = _read_json(root / "latest-scan.json")
    path = root / pointer["path"]
    if _file_sha256(path) != pointer["sha256"]:
        raise PipelineError("CHECKSUM_MISMATCH", str(path))
    scan = _read_json(path)
    if scan.get("snapshot_id") != pointer.get("snapshot_id"):
        raise PipelineError("SCAN_POINTER_MISMATCH")
    return scan


def _previous_records(previous_snapshot):
    return {
        (record["source_id"], record["source_identity"]): dict(record)
        for record in (previous_snapshot or {}).get("records", [])
    }


def _business_record(record):
    business = {
        key: value for key, value in record.items()
        if key not in {
            "first_seen_at", "last_seen_at", "last_scanned_at", "last_changed_at",
            "missing_successes", "lifecycle", "raw_record", "review_reasons",
            "_closure_evidence_detail",
        }
    }
    if "raw_record" in record:
        business["source_evidence"] = record.get("raw_record") or {}
    return business


def _changed_fields(before, after):
    return [
        field for field in SEMANTIC_FIELDS
        if before.get(field) != after.get(field)
    ]


def _url_migration_key(record):
    """Return the strict semantic key allowed to survive a URL-only slug move."""
    identity = str(record.get("source_identity") or "")
    if not identity.startswith("canonical_url:"):
        return None
    fields = tuple(
        field for field in SEMANTIC_FIELDS
        if field not in {"apply_url", "requisition_id", "source_job_id"})
    return tuple(_canonical_json(record.get(field)) for field in fields)


def _url_identity_migrations(previous, current_scan):
    """Map only unique, otherwise-identical URL records to their prior identity."""
    prior_by_key = {}
    current_by_key = {}
    for (source_id, identity), record in previous.items():
        key = _url_migration_key(record)
        if key is not None:
            prior_by_key.setdefault((source_id, key), []).append(identity)
    for source in current_scan.get("sources", []):
        if (source.get("health") != "HEALTHY"
                or source.get("status") != "COMPLETE_SUCCESS"):
            continue
        for record in source.get("records", []):
            key = _url_migration_key(record)
            if key is not None:
                current_by_key.setdefault((source["source_id"], key), []).append(
                    record["source_identity"])
    migrations, ambiguous = {}, {}
    for key, current_identities in current_by_key.items():
        prior_identities = prior_by_key.get(key, [])
        if len(current_identities) == 1 and len(prior_identities) == 1:
            current_identity = current_identities[0]
            prior_identity = prior_identities[0]
            if current_identity != prior_identity:
                migrations[(key[0], current_identity)] = prior_identity
        elif prior_identities and set(current_identities) != set(prior_identities):
            for identity in current_identities:
                ambiguous[(key[0], identity)] = tuple(sorted(prior_identities))
    return migrations, ambiguous


_LEGACY_SOURCE_IDENTITY_PREFIXES = {
    "source_record_key", "source_job_key", "external_job_id",
    "external_requisition_id", "requisition_id", "source_job_id",
    "external_application_id", "permanent_row_id",
}


def _legacy_source_identity_value(identity):
    """Return the native suffix of a current typed identity, if it is safe.

    Older source-occurrence rows stored the native key without a type prefix.
    The scanner now consistently uses ``store.stable_source_record_key`` and
    therefore emits typed identities.  This compatibility rule is intentionally
    limited to source-native ID fields, never title/company or a fuzzy key.
    """
    prefix, separator, value = str(identity or "").partition(":")
    if separator and prefix in _LEGACY_SOURCE_IDENTITY_PREFIXES and value:
        return value
    return ""


def _legacy_identity_migrations(previous, current_scan):
    """Map a unique typed scanner identity onto one legacy bare prior key."""
    prior_by_native = {}
    current_by_native = {}
    for source_id, identity in previous:
        # Only a pre-typed value can be an old storage key. A current typed
        # identity must retain its exact representation.
        if identity and not _legacy_source_identity_value(identity):
            prior_by_native.setdefault((source_id, identity), []).append(identity)
    for source in current_scan.get("sources", []):
        if (source.get("health") != "HEALTHY"
                or source.get("status") != "COMPLETE_SUCCESS"):
            continue
        source_id = source.get("source_id") or ""
        for record in source.get("records", []):
            identity = record.get("source_identity") or ""
            native = _legacy_source_identity_value(identity)
            if native:
                current_by_native.setdefault((source_id, native), []).append(identity)
    migrations = {}
    for key, current_identities in current_by_native.items():
        prior_identities = prior_by_native.get(key, [])
        if len(current_identities) == 1 and len(prior_identities) == 1:
            current_identity = current_identities[0]
            prior_identity = prior_identities[0]
            if current_identity != prior_identity:
                migrations[(key[0], current_identity)] = prior_identity
    return migrations


def _closure_aggregates(events):
    """Classify CLOSED events without conflating expiry and source removal."""
    aggregates = {
        "expired_by_deadline": 0,
        "explicitly_closed": 0,
        "closed_by_consecutive_miss": 0,
    }
    for event in events:
        if event.get("action") != "CLOSED":
            continue
        reason = _text((event.get("evidence") or {}).get("closure"))
        if reason == "expired_application_deadline":
            aggregates["expired_by_deadline"] += 1
        elif reason == "consecutive_complete_absences":
            aggregates["closed_by_consecutive_miss"] += 1
        else:
            # Record-level 404/410 and reachable explicit removal are source
            # evidence, not absence inference, so retain them here too.
            aggregates["explicitly_closed"] += 1
    return aggregates


def _visible_job_key(record):
    """Return the only safe cross-source key available before an apply.

    The canonical job ID is authoritative when present.  A source-local key
    is a deliberately conservative fallback; never group by title/company.
    """
    job_id = _text((record or {}).get("job_id"), compact=True)
    if job_id:
        return "job:" + job_id
    source_id = _text((record or {}).get("source_id"), compact=True)
    identity = _text((record or {}).get("source_identity"), compact=True)
    if source_id and identity:
        return "source:" + source_id + "\0" + identity
    return ""


def _record_is_publicly_visible(record):
    if not record or record.get("lifecycle") == "CLOSED":
        return False
    # A production-equivalent export may carry an explicit visibility flag.
    # Keep a missing flag backward compatible with historical snapshots.
    return record.get("public_visible") is not False


def _public_projection_rows(value):
    """Validate the optional public-opportunity-to-root projection contract.

    The import uses a flat, immutable list of rows so a hybrid public
    opportunity can be counted separately even when several opportunities
    share one canonical source job::

      {"public_job_id": "...", "canonical_job_id": "...",
       "canonical_employer_id": "..."}
    """
    if value in (None, []):
        return []
    if not isinstance(value, list):
        raise PipelineError("INVALID_PUBLIC_PROJECTION")
    rows, seen = [], set()
    for raw in value:
        if not isinstance(raw, dict):
            raise PipelineError("INVALID_PUBLIC_PROJECTION")
        public_job_id = _text(raw.get("public_job_id"), compact=True)
        canonical_job_id = _text(raw.get("canonical_job_id"), compact=True)
        canonical_employer_id = _text(
            raw.get("canonical_employer_id"), compact=True)
        if not public_job_id or not canonical_job_id or not canonical_employer_id:
            raise PipelineError("INVALID_PUBLIC_PROJECTION")
        if public_job_id in seen:
            raise PipelineError("DUPLICATE_PUBLIC_PROJECTION_JOB", public_job_id)
        seen.add(public_job_id)
        rows.append({
            "public_job_id": public_job_id,
            "canonical_job_id": canonical_job_id,
            "canonical_employer_id": canonical_employer_id,
        })
    return sorted(rows, key=lambda row: (
        row["public_job_id"], row["canonical_job_id"],
        row["canonical_employer_id"]))


def _visibility_projection(previous_records, effective_records, events,
                           public_projection=None, quarantine_records=None):
    """Compute job/company visibility transitions from source snapshots.

    Per-source events are not public-job deltas: one canonical job can have
    several active source occurrences.  Compare the before/after state by
    canonical job ID instead, falling back only to its source identity.
    """
    root_projection = {}
    for row in _public_projection_rows(public_projection):
        item = root_projection.setdefault("job:" + row["canonical_job_id"], {
            "public_job_ids": set(), "company_ids": set(),
        })
        item["public_job_ids"].add(row["public_job_id"])
        item["company_ids"].add(row["canonical_employer_id"])

    def state(rows):
        result = {}
        for row in rows:
            key = _visible_job_key(row)
            if not key:
                continue
            item = result.setdefault(key, {"visible": False, "companies": set()})
            if _record_is_publicly_visible(row):
                item["visible"] = True
                company_id = _text(row.get("company_id"), compact=True)
                if company_id:
                    item["companies"].add(company_id)
        return result

    before = state(previous_records)
    after = state(effective_records)
    frozen_public_weights = {}

    # Quarantined roots are intentionally absent from scanner records.  Their
    # last observed public state is nevertheless part of the production
    # baseline, so add it to both sides of the projection.  This freezes their
    # public count without letting a scan update, close, reopen, remap, or
    # rename them.
    for quarantine in quarantine_records or []:
        root = _text(quarantine.get("root_job_id"), compact=True)
        current_state = dict(quarantine.get("current_state") or {})
        if not root or current_state.get("public_visible") is not True:
            continue
        key = "job:" + root
        observed_openings = quarantine.get("observed_openings") or []
        frozen_public_weights[key] = len({
            _text(item.get("public_job_id"), compact=True)
            for item in observed_openings if isinstance(item, dict)
            and _text(item.get("public_job_id"), compact=True)
        }) or 1
        company_id = _text(current_state.get("canonical_employer_id"), compact=True)
        for collection in (before, after):
            item = collection.setdefault(key, {"visible": False, "companies": set()})
            item["visible"] = True
            if company_id:
                item["companies"].add(company_id)
    actions_by_key = {}
    for event in events:
        if event.get("action") not in {"NEW", "REOPENED", "CLOSED"}:
            continue
        key = _visible_job_key(
            event.get("record") or event.get("previous_record") or {
                "source_id": event.get("source_id"),
                "source_identity": event.get("source_identity"),
                "job_id": event.get("job_id"),
            })
        if key:
            actions_by_key.setdefault(key, set()).add(event["action"])

    new_jobs = reopened_jobs = closed_jobs = 0
    previous_companies, effective_companies = set(), set()
    for key, item in before.items():
        if item["visible"]:
            previous_companies.update(
                root_projection.get(key, {}).get("company_ids") or item["companies"])
    for key, item in after.items():
        if item["visible"]:
            effective_companies.update(
                root_projection.get(key, {}).get("company_ids") or item["companies"])

    def public_weight(key):
        projected = root_projection.get(key, {}).get("public_job_ids") or set()
        return len(projected) or frozen_public_weights.get(key, 1)

    for key in sorted(set(before) | set(after)):
        was_visible = bool(before.get(key, {}).get("visible"))
        is_visible = bool(after.get(key, {}).get("visible"))
        if not was_visible and is_visible:
            if "REOPENED" in actions_by_key.get(key, set()):
                reopened_jobs += public_weight(key)
            else:
                new_jobs += public_weight(key)
        elif was_visible and not is_visible:
            closed_jobs += public_weight(key)
    return {
        "basis": ("production_public_projection" if root_projection
                  else "canonical_job_visibility"),
        "previous_visible_jobs": sum(
            public_weight(key) for key, item in before.items() if item["visible"]),
        "effective_visible_jobs": sum(
            public_weight(key) for key, item in after.items() if item["visible"]),
        "new_public_jobs": new_jobs,
        "reopened_public_jobs": reopened_jobs,
        "closed_public_jobs": closed_jobs,
        "updated_public_jobs_added": 0,
        "updated_public_jobs_removed": 0,
        "net_public_jobs": new_jobs + reopened_jobs - closed_jobs,
        "previous_visible_companies": len(previous_companies),
        "effective_visible_companies": len(effective_companies),
        "new_public_companies": len(effective_companies - previous_companies),
        "closed_public_companies": len(previous_companies - effective_companies),
        "net_public_companies": len(effective_companies) - len(previous_companies),
    }


def _empty_visibility_projection():
    """Return an explicit zero-delta visibility projection for a bootstrap."""
    return {
        "basis": "baseline_bootstrap_no_delta",
        "previous_visible_jobs": 0,
        "effective_visible_jobs": 0,
        "new_public_jobs": 0,
        "reopened_public_jobs": 0,
        "closed_public_jobs": 0,
        "updated_public_jobs_added": 0,
        "updated_public_jobs_removed": 0,
        "net_public_jobs": 0,
        "previous_visible_companies": 0,
        "effective_visible_companies": 0,
        "new_public_companies": 0,
        "closed_public_companies": 0,
        "net_public_companies": 0,
    }


def build_delta(previous_snapshot, current_scan, missing_threshold=None,
                quarantine_records=None):
    """Build a deterministic delta plus the next effective source snapshot."""
    threshold = max(2, int(
        missing_threshold or os.environ.get(
            "JOBRADAR_DAILY_CLOSE_MISSING_SUCCESSES",
            config.SOURCE_CLOSE_MISSING_SUCCESSES)))
    previous = _previous_records(previous_snapshot)
    public_projection = _public_projection_rows(
        (previous_snapshot or {}).get("public_projection")
        or current_scan.get("public_projection"))
    quarantine = _baseline_quarantine_control(
        (previous_snapshot or {}).get("baseline_quarantine", [])
        if quarantine_records is None else quarantine_records)
    effective = {}
    events = []
    current_keys = set()
    quarantined_seen = set()
    source_state = {}
    reference_date = _scan_reference_date(current_scan.get("created_at"))
    url_migrations, ambiguous_url_migrations = _url_identity_migrations(
        previous, current_scan)
    legacy_identity_migrations = _legacy_identity_migrations(
        previous, current_scan)

    for source in current_scan.get("sources", []):
        source_id = source["source_id"]
        source_control_id = _text(source_id, compact=True)
        healthy = (source.get("health") == "HEALTHY"
                   and source.get("status") == "COMPLETE_SUCCESS")
        source_state[source_control_id] = dict(source)
        if not healthy:
            events.append({
                "action": "FETCH_FAILED",
                "source_id": source_id,
                "source_identity": "__source__",
                "job_id": "",
                "evidence": {
                    "health": source.get("health"),
                    "status": source.get("status"),
                    "error_code": source.get("error_code") or "SOURCE_UNHEALTHY",
                },
            })
            continue
        for source_record in source.get("records", []):
            record = dict(source_record)
            scanned_identity = _text(record.get("source_identity"), compact=True)
            quarantined = quarantine["by_lineage"].get(
                (source_control_id, scanned_identity))
            if quarantined:
                quarantined_seen.add((source_control_id, scanned_identity))
                events.append({
                    "action": "NEEDS_REVIEW",
                    "source_id": source_id,
                    "source_identity": scanned_identity,
                    "job_id": "",
                    "record": _business_record(record),
                    "evidence": {
                        "reasons": ["BASELINE_QUARANTINED"],
                        "quarantine_root_id": quarantined["root_job_id"],
                        "destructive_action_eligible": False,
                        "review_scope": "KNOWN_SAFE_BASELINE_QUARANTINE",
                        "release_apply_blocker": False,
                    },
                })
                continue
            if not record.get("closure_evidence"):
                deadline_evidence = _expired_deadline_evidence(
                    record.get("raw_record"), record, reference_date)
                if deadline_evidence:
                    record["closure_evidence"] = deadline_evidence["closure"]
                    record["explicit_closed"] = True
                    record["_closure_evidence_detail"] = {
                        key: value for key, value in deadline_evidence.items()
                        if key != "closure"
                    }
            scanned_identity = record["source_identity"]
            migrated_from = (url_migrations.get((source_id, scanned_identity))
                             or legacy_identity_migrations.get(
                                 (source_id, scanned_identity)))
            ambiguous_prior = ambiguous_url_migrations.get(
                (source_id, scanned_identity), ())
            if migrated_from:
                record["source_identity"] = migrated_from
            key = (source_id, record["source_identity"])
            current_keys.add(key)
            for prior_identity in ambiguous_prior:
                prior_key = (source_id, prior_identity)
                current_keys.add(prior_key)
                if prior_key in previous:
                    effective[prior_key] = dict(previous[prior_key])
            before = previous.get(key)
            reasons = list(record.get("review_reasons") or [])
            if ambiguous_prior:
                reasons.append("AMBIGUOUS_URL_IDENTITY_CHANGE")
            reasons = sorted(set(reasons))
            invalid_reasons = [reason for reason in reasons if reason == "INVALID_POSITION"]
            if record.get("explicit_invalid"):
                invalid_reasons.append("EXPLICIT_INVALID_SOURCE_RECORD")
            if invalid_reasons:
                events.append({
                    "action": "INVALID", "source_id": source_id,
                    "source_identity": record["source_identity"],
                    "job_id": record.get("job_id") or "", "record": _business_record(record),
                    "evidence": {"reasons": invalid_reasons},
                })
                if before:
                    effective[key] = before
                continue
            if reasons:
                events.append({
                    "action": "NEEDS_REVIEW", "source_id": source_id,
                    "source_identity": record["source_identity"],
                    "job_id": (before or record).get("job_id") or "",
                    "record": _business_record(record),
                    "evidence": {"reasons": reasons},
                })
                if before:
                    effective[key] = before
                continue
            now = current_scan["created_at"]
            state = _business_record(record)
            if before and before.get("job_id"):
                state["job_id"] = before["job_id"]
            reopened_stale_deadline = _reopened_stale_deadline(
                record.get("raw_record"), record, reference_date)
            if reopened_stale_deadline:
                # Keep the raw source evidence for review, but do not hand a
                # known stale deadline to store.classify_deadline(), which
                # would immediately hide a source that explicitly reopened.
                state["deadline_at"] = ""
            state.update({
                "first_seen_at": (before or {}).get("first_seen_at") or now,
                "last_seen_at": now,
                "last_scanned_at": now,
                "missing_successes": 0,
                "lifecycle": "CLOSED" if record.get("explicit_closed") else "OPEN",
            })
            if not before:
                action = "CLOSED" if record.get("explicit_closed") else "NEW"
                state["last_changed_at"] = now
                changed = list(SEMANTIC_FIELDS)
            elif before.get("lifecycle") == "CLOSED" and not record.get("explicit_closed"):
                action = "REOPENED"
                state["last_changed_at"] = now
                changed = ["recruit_status"]
            elif record.get("explicit_closed") and before.get("lifecycle") != "CLOSED":
                action = "CLOSED"
                state["last_changed_at"] = now
                changed = ["recruit_status"]
            elif before.get("semantic_fingerprint") != record.get("semantic_fingerprint"):
                action = "UPDATED"
                state["last_changed_at"] = now
                changed = _changed_fields(before, record)
            else:
                action = "UNCHANGED"
                state["last_changed_at"] = before.get("last_changed_at")
                changed = []
            effective[key] = state
            event_evidence = {}
            if action == "CLOSED":
                event_evidence = {"closure": record.get("closure_evidence")}
                event_evidence.update(record.get("_closure_evidence_detail") or {})
            elif reopened_stale_deadline:
                event_evidence = {
                    "deadline": "stale_date_suppressed_by_explicit_reopen",
                    "source_deadline_at": record.get("deadline_at") or "",
                }
            elif migrated_from:
                event_evidence = {
                    "identity": (
                        "unique_semantic_url_migration"
                        if (source_id, scanned_identity) in url_migrations
                        else "legacy_source_identity_rekey"),
                    "scanned_identity": scanned_identity,
                }
            events.append({
                "action": action, "source_id": source_id,
                "source_identity": record["source_identity"],
                "job_id": state.get("job_id") or "", "record": _business_record(state),
                "previous_record": _business_record(before) if before else None,
                "changed_fields": changed,
                "evidence": event_evidence,
            })

    for key, before in sorted(previous.items()):
        if key in current_keys or key in effective:
            continue
        source_id, identity = key
        if (source_id, identity) in quarantine["by_lineage"]:
            # A malformed/inherited snapshot may still contain a frozen root.
            # Its exact lineage is never eligible for missing-streak progress
            # or a closure, even when the current scan omitted it.
            continue
        source = source_state.get(_text(source_id, compact=True))
        healthy = bool(source and source.get("health") == "HEALTHY"
                       and source.get("status") == "COMPLETE_SUCCESS")
        effective[key] = dict(before)
        if not healthy:
            continue
        if before.get("lifecycle") == "CLOSED":
            continue
        streak = int(before.get("missing_successes") or 0) + 1
        effective[key]["missing_successes"] = streak
        effective[key]["last_scanned_at"] = current_scan["created_at"]
        if streak >= threshold:
            effective[key]["lifecycle"] = "CLOSED"
            effective[key]["last_changed_at"] = current_scan["created_at"]
            closed_record = _business_record(before)
            closed_record["recruit_status"] = "CLOSED"
            events.append({
                "action": "CLOSED", "source_id": source_id,
                "source_identity": identity, "job_id": before.get("job_id") or "",
                "record": closed_record,
                "previous_record": _business_record(before),
                "changed_fields": ["recruit_status"],
                "evidence": {
                    "closure": "consecutive_complete_absences",
                    "missing_successes": streak, "threshold": threshold,
                },
            })
        else:
            events.append({
                "action": "NEEDS_REVIEW", "source_id": source_id,
                "source_identity": identity, "job_id": before.get("job_id") or "",
                "record": _business_record(before),
                "evidence": {
                    "reasons": ["CONSECUTIVE_MISSING_PENDING"],
                    "missing_successes": streak, "threshold": threshold,
                },
            })

    for (source_id, identity), quarantined in sorted(quarantine["by_lineage"].items()):
        if (source_id, identity) in quarantined_seen:
            continue
        source = source_state.get(_text(source_id, compact=True))
        healthy = bool(source and source.get("health") == "HEALTHY"
                       and source.get("status") == "COMPLETE_SUCCESS")
        if not healthy:
            continue
        events.append({
            "action": "NEEDS_REVIEW",
            "source_id": source_id,
            "source_identity": identity,
            "job_id": "",
            "evidence": {
                "reasons": ["BASELINE_QUARANTINED_MISSING_FROM_HEALTHY_SOURCE"],
                "quarantine_root_id": quarantined["root_job_id"],
                "destructive_action_eligible": False,
                "review_scope": "KNOWN_SAFE_BASELINE_QUARANTINE",
                "release_apply_blocker": False,
            },
        })

    events.sort(key=lambda item: (
        item["source_id"], item["source_identity"], item["action"], item.get("job_id", "")))
    effective_rows = sorted(effective.values(), key=lambda item: (
        item["source_id"], item["source_identity"], item.get("job_id", "")))
    counts = {name.lower(): 0 for name in (
        "NEW", "UPDATED", "UNCHANGED", "CLOSED", "REOPENED", "FETCH_FAILED",
        "INVALID", "NEEDS_REVIEW")}
    for event in events:
        counts[event["action"].lower()] += 1
    aggregates = {
        "closures": _closure_aggregates(events),
        "visibility": _visibility_projection(
            previous.values(), effective_rows, events, public_projection,
            quarantine["records"]),
    }
    return {
        "format_version": FORMAT_VERSION,
        "previous_snapshot_id": (previous_snapshot or {}).get("snapshot_id"),
        "current_scan_id": current_scan["snapshot_id"],
        "missing_success_threshold": threshold,
        "counts": counts,
        "diagnostics": {
            "duplicate_identity_count": sum(
                int(source.get("duplicate_identity_count") or 0)
                for source in current_scan.get("sources", [])),
            "quarantined_lineage_count": len(quarantine["by_lineage"]),
            "quarantined_root_count": len(quarantine["by_root"]),
        },
        "aggregates": aggregates,
        "events": events,
    }, {
        "format_version": FORMAT_VERSION,
        "snapshot_id": "effective_" + _sha256_json({
            "records": effective_rows, "public_projection": public_projection,
            "baseline_quarantine": quarantine["records"],
        })[:32],
        "source_scan_id": current_scan["snapshot_id"],
        "records": effective_rows,
        "public_projection": public_projection,
        "baseline_quarantine": quarantine["records"],
    }


def quality_gate(delta, effective_snapshot, source_count, baseline_metrics,
                 gate_config=None, valid_company_ids=None,
                 previous_company_counts=None):
    cfg = gate_config or GateConfig.from_env()
    counts = delta["counts"]
    baseline = dict(baseline_metrics or {})
    checks = []

    def add(name, failed, actual, threshold, detail=""):
        checks.append({
            "name": name, "status": "FAIL" if failed else "PASS",
            "actual": actual, "threshold": threshold, "detail": detail,
        })

    open_records = [row for row in effective_snapshot["records"]
                    if row.get("lifecycle") != "CLOSED"]
    open_companies = {row.get("company_id") for row in open_records if row.get("company_id")}
    baseline_records = int(baseline.get("scanner_open_records") or 0)
    baseline_public = int(baseline.get("public_jobs") or 0)
    baseline_companies = int(baseline.get("public_companies") or 0)
    visibility = dict((delta.get("aggregates") or {}).get("visibility") or {})
    if visibility:
        job_additions = (int(visibility.get("new_public_jobs") or 0)
                         + int(visibility.get("reopened_public_jobs") or 0)
                         + int(visibility.get("updated_public_jobs_added") or 0))
        job_removals = (int(visibility.get("closed_public_jobs") or 0)
                        + int(visibility.get("updated_public_jobs_removed") or 0))
        company_additions = int(visibility.get("new_public_companies") or 0)
        company_removals = int(visibility.get("closed_public_companies") or 0)
        projected_public = max(0, baseline_public + job_additions - job_removals)
        projected_companies = max(
            0, baseline_companies + company_additions - company_removals)
    else:
        # Releases written before visibility transitions existed retain the
        # former event-count calculation for read compatibility only.
        job_additions = counts["new"] + counts["reopened"]
        job_removals = counts["closed"]
        company_additions = len(open_companies)
        baseline_scanner_companies = int(
            baseline.get("scanner_open_companies") or 0)
        company_removals = baseline_scanner_companies
        projected_public = max(0, baseline_public + job_additions - job_removals)
        projected_companies = max(
            0, baseline_companies + company_additions - company_removals)
        visibility = {
            "basis": "legacy_event_counts",
            "new_public_jobs": counts["new"],
            "reopened_public_jobs": counts["reopened"],
            "closed_public_jobs": counts["closed"],
            "updated_public_jobs_added": 0,
            "updated_public_jobs_removed": 0,
            "net_public_jobs": job_additions - job_removals,
            "new_public_companies": company_additions,
            "closed_public_companies": company_removals,
            "net_public_companies": company_additions - company_removals,
        }
    closed_ratio = counts["closed"] / max(1, baseline_records or len(open_records))
    comparison_records = baseline_records or baseline_public
    new_ratio = counts["new"] / max(1, comparison_records)
    updated_ratio = counts["updated"] / max(1, comparison_records)
    failed_sources = counts["fetch_failed"]
    failed_ratio = failed_sources / max(1, source_count)
    duplicate_count = int((delta.get("diagnostics") or {}).get(
        "duplicate_identity_count") or 0) + len(effective_snapshot["records"]) - len({
        (row["source_id"], row["source_identity"])
        for row in effective_snapshot["records"]})
    duplicate_ratio = duplicate_count / max(1, len(effective_snapshot["records"]))

    add("baseline_metrics_present", not baseline_public or not baseline_companies,
        {"public_jobs": baseline_public, "public_companies": baseline_companies},
        "both values > 0", "Initial enablement must supply audited production-equivalent counts.")
    add("all_sources_failed", source_count == 0 or failed_sources == source_count,
        {"sources": source_count, "failed": failed_sources},
        "at least one HEALTHY source")
    add("mass_closure", counts["closed"] >= cfg.closure_absolute
        and closed_ratio >= cfg.closure_percentage,
        {"count": counts["closed"], "ratio": round(closed_ratio, 6)},
        {"absolute": cfg.closure_absolute, "percentage": cfg.closure_percentage})
    public_drop = max(0, baseline_public - projected_public)
    public_drop_ratio = public_drop / max(1, baseline_public)
    add("public_job_drop", public_drop >= cfg.public_drop_absolute
        and public_drop_ratio >= cfg.public_drop_percentage,
        {"before": baseline_public, "projected": projected_public,
         "drop": public_drop, "ratio": round(public_drop_ratio, 6)},
        {"absolute": cfg.public_drop_absolute,
         "percentage": cfg.public_drop_percentage})
    add("public_company_drop", projected_companies < baseline_companies
        and (baseline_companies - projected_companies) >= cfg.public_drop_absolute
        and ((baseline_companies - projected_companies) / max(1, baseline_companies))
        >= cfg.public_drop_percentage,
        {"before": baseline_companies, "projected": projected_companies},
        {"absolute": cfg.public_drop_absolute,
         "percentage": cfg.public_drop_percentage})
    add("new_spike", comparison_records > 0 and counts["new"] >= cfg.new_absolute
        and new_ratio >= cfg.new_percentage,
        {"count": counts["new"], "ratio": round(new_ratio, 6)},
        {"absolute": cfg.new_absolute, "percentage": cfg.new_percentage})
    add("updated_spike", comparison_records > 0
        and counts["updated"] >= cfg.updated_absolute
        and updated_ratio >= cfg.updated_percentage,
        {"count": counts["updated"], "ratio": round(updated_ratio, 6)},
        {"absolute": cfg.updated_absolute, "percentage": cfg.updated_percentage})
    add("fetch_failure_spike", failed_sources >= cfg.failed_source_absolute
        and failed_ratio >= cfg.failed_source_percentage,
        {"count": failed_sources, "ratio": round(failed_ratio, 6)},
        {"absolute": cfg.failed_source_absolute,
         "percentage": cfg.failed_source_percentage})
    add("duplicate_explosion", duplicate_count >= cfg.duplicate_absolute
        and duplicate_ratio >= cfg.duplicate_percentage,
        {"count": duplicate_count, "ratio": round(duplicate_ratio, 6)},
        {"absolute": cfg.duplicate_absolute,
         "percentage": cfg.duplicate_percentage})
    unsafe = sorted({row.get("company") for row in effective_snapshot["records"]
                     if unsafe_public_name(row.get("company"))})
    valid_company_ids = (set(valid_company_ids)
                         if valid_company_ids is not None else None)
    invalid_fk = sorted({str(row.get("company_id") or "<missing>")
                         for row in open_records
                         if not row.get("company_id") or (
                             valid_company_ids is not None
                             and row.get("company_id") not in valid_company_ids)})
    add("internal_id_leak", bool(unsafe), unsafe, 0)
    add("source_company_fk_present", bool(invalid_fk), invalid_fk, 0)
    current_company_counts = {}
    for row in open_records:
        company_id = row.get("company_id")
        if company_id:
            current_company_counts[company_id] = current_company_counts.get(
                company_id, 0) + 1
    company_drop_anomalies = []
    for company_id, before in sorted((previous_company_counts or {}).items()):
        after = current_company_counts.get(company_id, 0)
        drop = max(0, int(before) - after)
        ratio = drop / max(1, int(before))
        if (drop >= cfg.closure_absolute
                and ratio >= cfg.closure_percentage):
            company_drop_anomalies.append({
                "company_id": company_id, "before": int(before), "after": after,
                "drop": drop, "ratio": round(ratio, 6),
            })
    add("company_active_count_consistency", bool(company_drop_anomalies),
        company_drop_anomalies[:20],
        {"absolute": cfg.closure_absolute,
         "percentage": cfg.closure_percentage})
    status = "PASS" if all(item["status"] == "PASS" for item in checks) else "FAIL"
    return {
        "status": status, "checks": checks, "config": asdict(cfg),
        "metrics": {
            **baseline,
            "scanner_open_records": len(open_records),
            "scanner_open_companies": len(open_companies),
            "projected_public_jobs": projected_public,
            "projected_public_companies": projected_companies,
            "visibility_projection": visibility,
            "projected_public_job_additions": job_additions,
            "projected_public_job_removals": job_removals,
            "projected_public_company_additions": company_additions,
            "projected_public_company_removals": company_removals,
        },
    }


def _release_pointer(store_root):
    return Path(store_root) / "latest-approved.json"


def load_latest_approved(store_root):
    pointer = _release_pointer(store_root)
    if not pointer.exists():
        return None
    value = _read_json(pointer)
    release_id = str(value.get("release_id") or "")
    if not release_id:
        raise PipelineError("INVALID_RELEASE_POINTER")
    release_dir = Path(store_root) / release_id
    verified = verify_release(release_dir, require_approved=True)
    if value.get("manifest_checksum") != verified["manifest_checksum"]:
        raise PipelineError("RELEASE_POINTER_CHECKSUM_MISMATCH", release_id)
    return {**verified, "release_dir": str(release_dir)}


def discover_next_approved(store_root, current_release_id=""):
    """Find the unique direct successor of the applied cursor."""
    root = Path(store_root)
    latest = load_latest_approved(root)
    if not latest:
        return None
    latest_id = latest["manifest"]["release_id"]
    if str(current_release_id or "") == latest_id:
        return None
    candidates = []
    for path in sorted(root.iterdir(), key=lambda item: item.name):
        if not path.is_dir() or not path.name.startswith("dr_"):
            continue
        try:
            candidate = verify_release(path, require_approved=True)
        except PipelineError:
            continue
        if str(candidate["manifest"].get("previous_release_id") or "") == str(
                current_release_id or ""):
            candidates.append({**candidate, "release_dir": str(path)})
    if not candidates:
        raise PipelineError(
            "RELEASE_CHAIN_GAP",
            f"current={current_release_id or '<root>'} latest={latest_id}")
    if len(candidates) != 1:
        raise PipelineError(
            "RELEASE_CHAIN_FORK",
            ",".join(item["manifest"]["release_id"] for item in candidates))
    return candidates[0]


def applied_release_cursor():
    connection = store.conn()
    try:
        _schema_preflight(connection)
        return _current_cursor(connection)
    finally:
        connection.close()


def _publish_pointer(store_root, manifest_checksum, manifest):
    root = Path(store_root)
    root.mkdir(parents=True, exist_ok=True)
    pointer = {
        "release_id": manifest["release_id"],
        "previous_release_id": manifest.get("previous_release_id"),
        "manifest_checksum": manifest_checksum,
        "approved_at": manifest.get("approved_at") or manifest["created_at"],
    }
    temporary = root / (".latest-approved-" + manifest["release_id"] + ".tmp")
    _write_json(temporary, pointer)
    os.replace(temporary, _release_pointer(root))


def create_release(current_scan, store_root, baseline_metrics, mode="AUTO",
                   previous_release=None, gate_config=None, bootstrap=False,
                   review_predecessor_release_id=None):
    mode = str(mode or "AUTO").upper()
    if mode not in {"AUTO", "MANUAL_APPROVAL", "PAUSED"}:
        raise PipelineError("INVALID_PIPELINE_MODE", mode)
    if mode == "PAUSED":
        raise PipelineError("PIPELINE_PAUSED")
    review_predecessor_release_id = _text(
        review_predecessor_release_id, compact=True)
    if (review_predecessor_release_id
            and not re.fullmatch(r"dr_[0-9a-f]{32}",
                                 review_predecessor_release_id)):
        raise PipelineError("REVIEW_PREDECESSOR_RELEASE_INVALID")
    if review_predecessor_release_id and mode != "MANUAL_APPROVAL":
        raise PipelineError("REVIEW_SUCCESSOR_REQUIRES_MANUAL_APPROVAL")
    latest_approved = load_latest_approved(store_root)
    if (latest_approved
            and latest_approved["manifest"].get("source_scan_id")
            == current_scan.get("snapshot_id")):
        return {**latest_approved, "created": False}
    previous_release = previous_release or load_latest_approved(store_root)
    approved_baseline_governance = _approved_baseline_governance_index(
        previous_release)
    baseline_quarantine = _approved_baseline_quarantine(previous_release)
    if (approved_baseline_governance is not None
            and mode != "MANUAL_APPROVAL"):
        raise PipelineError("APPROVED_BASELINE_REQUIRES_MANUAL_APPROVAL")
    if baseline_quarantine["records"] and mode != "MANUAL_APPROVAL":
        raise PipelineError("QUARANTINED_BASELINE_REQUIRES_MANUAL_APPROVAL")
    if bootstrap:
        if previous_release:
            raise PipelineError("BASELINE_ALREADY_EXISTS")
        if mode != "MANUAL_APPROVAL":
            raise PipelineError("BASELINE_REQUIRES_MANUAL_APPROVAL")
    elif not previous_release:
        raise PipelineError("PREVIOUS_SUCCESSFUL_SNAPSHOT_REQUIRED")
    if latest_approved and previous_release and (
            previous_release["manifest"]["release_id"]
            != latest_approved["manifest"]["release_id"]):
        raise PipelineError("RELEASE_CHAIN_FORK")
    if previous_release and str(current_scan.get("created_at") or "") <= str(
            previous_release["manifest"].get("scan_finished_at") or ""):
        raise PipelineError(
            "OUT_OF_ORDER_SCAN", str(current_scan.get("created_at") or ""))
    previous_snapshot = (previous_release or {}).get("snapshot") or {
        "format_version": FORMAT_VERSION, "snapshot_id": None, "records": []}
    previous_metrics = dict(
        ((previous_release or {}).get("manifest") or {}).get("quality_gate", {})
        .get("metrics", {}))
    inherited_baseline = dict(previous_metrics)
    if previous_metrics:
        inherited_baseline["public_jobs"] = int(
            previous_metrics.get("projected_public_jobs")
            or previous_metrics.get("public_jobs") or 0)
        inherited_baseline["public_companies"] = int(
            previous_metrics.get("projected_public_companies")
            or previous_metrics.get("public_companies") or 0)
    if not previous_metrics:
        for key, value in (baseline_metrics or {}).items():
            if value not in (None, "", 0, 0.0):
                inherited_baseline[key] = value
    delta, effective_snapshot = build_delta(
        previous_snapshot, current_scan,
        quarantine_records=baseline_quarantine["records"])
    release_kind = "BASELINE" if bootstrap else "DELTA"
    if bootstrap:
        for event in delta["events"]:
            if event["action"] in {"NEW", "UPDATED", "CLOSED", "REOPENED"}:
                event["action"] = "UNCHANGED"
                event["changed_fields"] = []
                event["evidence"] = {"baseline": "initial_successful_snapshot"}
        delta["counts"] = {name: 0 for name in delta["counts"]}
        for event in delta["events"]:
            delta["counts"][event["action"].lower()] += 1
        delta["aggregates"] = {
            "closures": _closure_aggregates(delta["events"]),
            # A bootstrap declares the scan as the already-public baseline;
            # it must not project an insert, close, or visibility mutation.
            "visibility": _empty_visibility_projection(),
        }
        delta["release_kind"] = release_kind
        inherited_baseline["scanner_open_records"] = sum(
            row.get("lifecycle") != "CLOSED"
            for row in effective_snapshot["records"])
        inherited_baseline["scanner_open_companies"] = len({
            row.get("company_id") for row in effective_snapshot["records"]
            if row.get("lifecycle") != "CLOSED" and row.get("company_id")})
    governed_employers, _ = _governed_employer_index(
        approved_baseline_governance)
    previous_company_counts = {}
    for row in previous_snapshot.get("records", []):
        company_id = row.get("company_id")
        if company_id and row.get("lifecycle") != "CLOSED":
            previous_company_counts[company_id] = previous_company_counts.get(
                company_id, 0) + 1
    gate = quality_gate(
        delta, effective_snapshot, len(current_scan.get("sources", [])),
        inherited_baseline, gate_config=gate_config,
        valid_company_ids=set(governed_employers),
        previous_company_counts=previous_company_counts)
    delta_checksum = _json_file_sha256(delta)
    snapshot_checksum = _json_file_sha256(effective_snapshot)
    previous_release_id = (
        (previous_release or {}).get("manifest", {}).get("release_id"))
    if review_predecessor_release_id:
        release_id = _review_successor_release_id(
            review_predecessor_release_id, release_kind, previous_release_id,
            current_scan["snapshot_id"], delta_checksum, snapshot_checksum)
    else:
        release_id = _base_release_id(
            release_kind, previous_release_id, current_scan["snapshot_id"],
            delta_checksum, snapshot_checksum)
    quarantine_control = _quarantine_control_manifest(
        baseline_quarantine, delta)
    approved = (gate["status"] == "PASS" and mode == "AUTO"
                and quarantine_control["apply_allowed"])
    status = ("APPROVED" if approved else
              "PENDING_REVIEW_ONLY" if (gate["status"] == "PASS"
                                         and quarantine_control["local_review_only"])
              else "PENDING_APPROVAL" if gate["status"] == "PASS" else
              "REJECTED_QUALITY")
    affected_events = [event for event in delta["events"]
                       if event["action"] in {"NEW", "UPDATED", "CLOSED", "REOPENED"}]
    affected_jobs = sorted({event.get("job_id") for event in affected_events
                            if event.get("job_id")})
    affected_companies = sorted({
        (event.get("record") or {}).get("company_id") for event in affected_events
        if (event.get("record") or {}).get("company_id")})
    source_health = {
        "healthy": sum(source.get("health") == "HEALTHY"
                       for source in current_scan.get("sources", [])),
        "degraded": sum(source.get("health") == "DEGRADED"
                        for source in current_scan.get("sources", [])),
        "failed": sum(source.get("health") == "FAILED"
                      for source in current_scan.get("sources", [])),
    }
    source_runs = [{
        "source_id": source.get("source_id") or "",
        "health": source.get("health") or "FAILED",
        "status": source.get("status") or "FETCH_FAILED",
        "records_scanned": int(source.get("records_scanned") or 0),
        "error_code": source.get("error_code") or "",
        "duration_ms": int(source.get("duration_ms") or 0),
    } for source in current_scan.get("sources", [])]
    closure_aggregates = dict((delta.get("aggregates") or {}).get("closures") or {})
    visibility_projection = dict(
        ((gate.get("metrics") or {}).get("visibility_projection") or {}))
    manifest = {
        "format_version": FORMAT_VERSION,
        "release_kind": release_kind,
        "release_id": release_id,
        "created_at": current_scan["created_at"],
        "scan_started_at": current_scan.get("started_at") or current_scan["created_at"],
        "scan_finished_at": current_scan.get("finished_at") or current_scan["created_at"],
        "approved_at": current_scan["created_at"] if approved else None,
        "approval_status": status,
        "pipeline_mode": mode,
        "scanner_version": current_scan.get("scanner_version") or PIPELINE_VERSION,
        "code_version": code_version(),
        "previous_release_id": previous_release_id,
        "review_predecessor_release_id": (
            review_predecessor_release_id or None),
        "snapshot_id": effective_snapshot["snapshot_id"],
        "source_scan_id": current_scan["snapshot_id"],
        "schema_compatibility": {"minimum": SCHEMA_VERSION, "maximum": SCHEMA_VERSION},
        "records_scanned": sum(source.get("records_scanned", 0)
                               for source in current_scan.get("sources", [])),
        **{name + "_count": value for name, value in delta["counts"].items()},
        "expired_by_deadline_count": int(
            closure_aggregates.get("expired_by_deadline") or 0),
        "explicitly_closed_count": int(
            closure_aggregates.get("explicitly_closed") or 0),
        "closed_by_consecutive_miss_count": int(
            closure_aggregates.get("closed_by_consecutive_miss") or 0),
        "visibility_projection": visibility_projection,
        "source_health": source_health,
        "source_runs": source_runs,
        "affected_jobs": affected_jobs,
        "affected_companies": affected_companies,
        "artifacts": {
            "delta": {"path": "delta.json", "sha256": delta_checksum},
            "snapshot": {"path": "snapshot.json", "sha256": snapshot_checksum},
        },
        "quality_gate_status": gate["status"],
        "quality_gate": gate,
        "quarantine_control": quarantine_control,
    }
    root = Path(store_root)
    root.mkdir(parents=True, exist_ok=True)
    release_dir = root / release_id
    if release_dir.exists():
        existing = verify_release(release_dir, require_approved=False)
        if (existing["delta"] != delta or existing["snapshot"] != effective_snapshot
                or existing["manifest"] != manifest):
            raise PipelineError("IMMUTABLE_RELEASE_CONFLICT", release_id)
        return {**existing, "release_dir": str(release_dir), "created": False}
    temporary = Path(tempfile.mkdtemp(prefix=".release-", dir=str(root)))
    try:
        _write_json(temporary / "delta.json", delta)
        _write_json(temporary / "snapshot.json", effective_snapshot)
        _write_json(temporary / "manifest.json", manifest)
        manifest_checksum = _file_sha256(temporary / "manifest.json")
        with open(temporary / "manifest.sha256", "w", encoding="ascii") as handle:
            handle.write(manifest_checksum + "  manifest.json\n")
        os.replace(temporary, release_dir)
    except Exception:
        try:
            for child in temporary.iterdir():
                child.unlink()
            temporary.rmdir()
        except OSError:
            pass
        raise
    # The just-written values have already passed every structural check used
    # to construct a release.  Re-reading both JSON artifacts here can double
    # peak memory while ``delta`` and ``effective_snapshot`` are still live;
    # a real first scan can exceed the app cgroup even though the immutable
    # files were written successfully.  Verify the persisted bytes without
    # deserializing a second copy.  Existing-directory/idempotency paths above
    # still use the full independent verifier.
    persisted = {
        "manifest.json": manifest_checksum,
        "delta.json": delta_checksum,
        "snapshot.json": snapshot_checksum,
    }
    for filename, expected_checksum in persisted.items():
        if _file_sha256(release_dir / filename) != expected_checksum:
            raise PipelineError("CHECKSUM_MISMATCH", filename)
    verified = {
        "manifest": manifest,
        "manifest_checksum": manifest_checksum,
        "delta": delta,
        "snapshot": effective_snapshot,
        "quarantine_control": quarantine_control,
    }
    if approved:
        _publish_pointer(root, verified["manifest_checksum"], manifest)
    return {**verified, "release_dir": str(release_dir), "created": True}


def verify_release(release_dir, require_approved=True):
    release_dir = Path(release_dir)
    required = ("manifest.json", "manifest.sha256", "delta.json", "snapshot.json")
    missing = [name for name in required if not (release_dir / name).is_file()]
    if missing:
        raise PipelineError("RELEASE_ARTIFACT_MISSING", ",".join(missing))
    manifest = _read_json(release_dir / "manifest.json")
    expected_manifest_checksum = (release_dir / "manifest.sha256").read_text(
        encoding="ascii").split()[0]
    manifest_checksum = _file_sha256(release_dir / "manifest.json")
    if manifest_checksum != expected_manifest_checksum:
        raise PipelineError("CHECKSUM_MISMATCH", "manifest.json")
    if manifest.get("release_id") != release_dir.name:
        raise PipelineError("RELEASE_ID_MISMATCH", release_dir.name)
    if manifest.get("format_version") != FORMAT_VERSION:
        raise PipelineError("UNSUPPORTED_RELEASE_FORMAT")
    if manifest.get("release_kind") not in {"BASELINE", "DELTA"}:
        raise PipelineError("UNSUPPORTED_RELEASE_KIND")
    for artifact_name in ("delta", "snapshot"):
        artifact = manifest.get("artifacts", {}).get(artifact_name) or {}
        filename = artifact.get("path")
        if filename != artifact_name + ".json":
            raise PipelineError("INVALID_ARTIFACT_PATH", str(filename))
        if _file_sha256(release_dir / filename) != artifact.get("sha256"):
            raise PipelineError("CHECKSUM_MISMATCH", filename)
    delta = _read_json(release_dir / "delta.json")
    snapshot = _read_json(release_dir / "snapshot.json")
    delta_checksum = manifest["artifacts"]["delta"]["sha256"]
    snapshot_checksum = manifest["artifacts"]["snapshot"]["sha256"]
    quarantine = _baseline_quarantine_control(snapshot.get("baseline_quarantine", []))
    declared_quarantine_control = manifest.get("quarantine_control")
    if declared_quarantine_control is None:
        if quarantine["records"]:
            raise PipelineError("RELEASE_QUARANTINE_CONTROL_REQUIRED")
        quarantine_control = _quarantine_control_manifest(quarantine, delta)
    else:
        quarantine_control = _validate_quarantine_control_manifest(
            declared_quarantine_control, quarantine, delta)
    if manifest.get("approved_from"):
        if not quarantine_control["apply_allowed"]:
            raise PipelineError("QUARANTINE_RELEASE_APPROVAL_FORBIDDEN")
        expected_release_id = _approval_release_id(
            manifest["approved_from"], manifest.get("approved_at"),
            manifest.get("approved_by"),
            delta_checksum, snapshot_checksum)
        valid_status = (manifest.get("pipeline_mode") == "MANUAL_APPROVAL"
                        and manifest.get("approval_status") == "APPROVED"
                        and bool(manifest.get("approved_by")))
    else:
        if manifest.get("review_predecessor_release_id"):
            expected_release_id = _review_successor_release_id(
                manifest["review_predecessor_release_id"],
                manifest["release_kind"], manifest.get("previous_release_id"),
                manifest.get("source_scan_id"), delta_checksum,
                snapshot_checksum)
        else:
            expected_release_id = _base_release_id(
                manifest["release_kind"], manifest.get("previous_release_id"),
                manifest.get("source_scan_id"), delta_checksum,
                snapshot_checksum)
        gate_pass = manifest.get("quality_gate_status") == "PASS"
        expected_status = (
            "PENDING_REVIEW_ONLY" if gate_pass and quarantine_control["local_review_only"]
            else "APPROVED" if gate_pass and manifest.get("pipeline_mode") == "AUTO"
            else "PENDING_APPROVAL" if gate_pass
            and manifest.get("pipeline_mode") == "MANUAL_APPROVAL"
            else "REJECTED_QUALITY")
        valid_status = manifest.get("approval_status") == expected_status
    if manifest.get("release_id") != expected_release_id:
        raise PipelineError("RELEASE_ID_CHECKSUM_MISMATCH", release_dir.name)
    if not valid_status:
        raise PipelineError("INVALID_RELEASE_APPROVAL_STATE", release_dir.name)
    if delta.get("current_scan_id") != manifest.get("source_scan_id"):
        raise PipelineError("RELEASE_MANIFEST_MISMATCH", "source_scan_id")
    if snapshot.get("snapshot_id") != manifest.get("snapshot_id"):
        raise PipelineError("RELEASE_MANIFEST_MISMATCH", "snapshot_id")
    for name in (
            "new", "updated", "unchanged", "closed", "reopened",
            "fetch_failed", "invalid", "needs_review"):
        if int(manifest.get(name + "_count") or 0) != int(
                (delta.get("counts") or {}).get(name) or 0):
            raise PipelineError("RELEASE_MANIFEST_MISMATCH", name + "_count")
    quarantined_roots = set(quarantine["by_root"])
    for event in delta.get("events", []):
        if not isinstance(event, dict):
            raise PipelineError("RELEASE_DELTA_EVENT_INVALID")
        key = (_text(event.get("source_id"), compact=True),
               _text(event.get("source_identity"), compact=True))
        frozen = quarantine["by_lineage"].get(key)
        evidence = dict(event.get("evidence") or {})
        if frozen:
            if (event.get("action") != "NEEDS_REVIEW"
                    or evidence.get("quarantine_root_id") != frozen["root_job_id"]
                    or evidence.get("destructive_action_eligible") is not False):
                raise PipelineError("QUARANTINE_RELEASE_EVENT_FORBIDDEN")
            continue
        event_record = event.get("record") if isinstance(event.get("record"), dict) else {}
        previous_record = (
            event.get("previous_record")
            if isinstance(event.get("previous_record"), dict) else {})
        event_root_ids = {
            _text(event.get("job_id"), compact=True),
            _text(event_record.get("job_id"), compact=True),
            _text(previous_record.get("job_id"), compact=True),
        }
        if quarantined_roots & event_root_ids and event.get("action") != "NEEDS_REVIEW":
            raise PipelineError("QUARANTINE_RELEASE_EVENT_FORBIDDEN")
    affected_events = [event for event in delta.get("events", [])
                       if event.get("action") in {
                           "NEW", "UPDATED", "CLOSED", "REOPENED"}]
    expected_jobs = sorted({event.get("job_id") for event in affected_events
                            if event.get("job_id")})
    expected_companies = sorted({
        (event.get("record") or {}).get("company_id")
        for event in affected_events
        if (event.get("record") or {}).get("company_id")})
    if manifest.get("affected_jobs") != expected_jobs:
        raise PipelineError("RELEASE_MANIFEST_MISMATCH", "affected_jobs")
    if manifest.get("affected_companies") != expected_companies:
        raise PipelineError("RELEASE_MANIFEST_MISMATCH", "affected_companies")
    if require_approved and (manifest.get("approval_status") != "APPROVED"
                             or manifest.get("quality_gate_status") != "PASS"):
        raise PipelineError("RELEASE_NOT_APPROVED", manifest.get("release_id"))
    return {
        "manifest": manifest,
        "manifest_checksum": manifest_checksum,
        "delta": delta,
        "snapshot": snapshot,
        "quarantine_control": quarantine_control,
    }


def approve_release(release_dir, store_root, approved_at=None,
                    approved_by="manual-operator"):
    """Approve one pending release by creating a new immutable approval release.

    Artifact directories are never edited in place.  Approval copies the same
    delta/snapshot into a new release identity whose manifest records approval.
    """
    pending = verify_release(release_dir, require_approved=False)
    manifest = pending["manifest"]
    if not pending["quarantine_control"]["apply_allowed"]:
        raise PipelineError("QUARANTINE_RELEASE_APPROVAL_FORBIDDEN")
    if manifest.get("approval_status") != "PENDING_APPROVAL":
        raise PipelineError("RELEASE_NOT_PENDING", manifest.get("release_id"))
    if manifest["quality_gate_status"] != "PASS":
        raise PipelineError("QUALITY_GATE_FAILED")
    latest = load_latest_approved(store_root)
    current_previous = (latest or {}).get("manifest", {}).get("release_id")
    approved_candidates = []
    root = Path(store_root)
    for path in sorted(root.glob("dr_*"), key=lambda item: item.name):
        if not path.is_dir():
            continue
        try:
            candidate = verify_release(path, require_approved=True)
        except PipelineError:
            continue
        if candidate["manifest"].get("approved_from") == manifest["release_id"]:
            approved_candidates.append({**candidate, "release_dir": str(path)})
    if len(approved_candidates) > 1:
        raise PipelineError("RELEASE_CHAIN_FORK", manifest["release_id"])
    if approved_candidates:
        candidate = approved_candidates[0]
        candidate_previous = candidate["manifest"].get("previous_release_id")
        if candidate_previous != current_previous and (
                candidate["manifest"]["release_id"] != current_previous):
            raise PipelineError("RELEASE_CHAIN_MISMATCH")
        _publish_pointer(
            root, candidate["manifest_checksum"], candidate["manifest"])
        return {**candidate, "created": False}
    if manifest.get("previous_release_id") != current_previous:
        raise PipelineError("RELEASE_CHAIN_MISMATCH")
    approved_at = approved_at or _now()
    approved_by = _text(approved_by)
    if not approved_by:
        raise PipelineError("APPROVER_REQUIRED")
    approved_id = _approval_release_id(
        manifest["release_id"], approved_at, approved_by,
        manifest["artifacts"]["delta"]["sha256"],
        manifest["artifacts"]["snapshot"]["sha256"])
    approved_manifest = {
        **manifest, "release_id": approved_id, "approved_at": approved_at,
        "approved_by": approved_by, "approval_status": "APPROVED",
        "approved_from": manifest["release_id"],
    }
    target = root / approved_id
    if target.exists():
        verified = verify_release(target, require_approved=True)
        _publish_pointer(root, verified["manifest_checksum"], verified["manifest"])
        return {**verified, "release_dir": str(target), "created": False}
    temporary = Path(tempfile.mkdtemp(prefix=".approval-", dir=str(root)))
    _write_json(temporary / "delta.json", pending["delta"])
    _write_json(temporary / "snapshot.json", pending["snapshot"])
    _write_json(temporary / "manifest.json", approved_manifest)
    checksum = _file_sha256(temporary / "manifest.json")
    with open(temporary / "manifest.sha256", "w", encoding="ascii") as handle:
        handle.write(checksum + "  manifest.json\n")
    os.replace(temporary, target)
    verified = verify_release(target, require_approved=True)
    _publish_pointer(root, verified["manifest_checksum"], approved_manifest)
    return {**verified, "release_dir": str(target), "created": True}


def _existing_job_for_identity(connection, source_id, identity, incoming_job_id,
                               allow_job_id_fallback=True):
    row = connection.execute(
        """SELECT canonical_job_id FROM source_record_current_identities
            WHERE source_id=? AND source_record_key=?""",
        (source_id, identity),
    ).fetchone()
    if row:
        return row["canonical_job_id"]
    row = connection.execute(
        """SELECT job_id FROM job_source_records
            WHERE source_id=? AND source_record_key=?""",
        (source_id, identity),
    ).fetchone()
    if row:
        return row["job_id"]
    if not allow_job_id_fallback:
        return ""
    row = connection.execute(
        "SELECT job_id FROM jobs WHERE job_id=?", (incoming_job_id,)).fetchone()
    return row["job_id"] if row else ""


def _cross_source_job_id(connection, source_id, record):
    """Reuse an existing job only with governed employer and exact URL evidence."""
    canonical_url = store.canonical_job_url(record.get("apply_url") or "")
    company_id = record.get("company_id") or ""
    if not canonical_url or not company_id:
        return ""
    rows = connection.execute(
        """SELECT DISTINCT j.job_id
             FROM jobs j
             JOIN job_subject_assignments a
               ON a.assignment_status='CONFIRMED'
              AND (a.canonical_job_id=j.job_id OR a.root_job_id=j.job_id)
            WHERE a.canonical_employer_id=? AND j.canonical_url=?
              AND EXISTS (
                SELECT 1 FROM job_source_occurrences occurrence
                 WHERE occurrence.job_id=j.job_id AND occurrence.source_id<>?)
            ORDER BY j.job_id""", (company_id, canonical_url, source_id)
    ).fetchall()
    return rows[0]["job_id"] if len(rows) == 1 else ""


def _existing_new_url_candidates(connection, events, page_size=2000):
    """Index only pre-apply jobs whose canonical URL occurs in ``NEW`` events.

    PostgreSQL production intentionally has no broad URL index on ``jobs``.
    Repeating a URL predicate for every bootstrap event would therefore scan
    the table thousands of times.  Walk the primary key once in bounded pages,
    canonicalize legacy ``apply_url`` values in Python, and retain only exact
    release URLs.  Loading this before mutations also proves every candidate
    predates the current apply.
    """

    requested = {
        store.canonical_job_url(
            ((event.get("record") or {}).get("apply_url") or ""))
        for event in events
        if event.get("action") == "NEW" and event.get("record")
    }
    requested.discard("")
    if not requested:
        return {}
    candidates = {}
    last_job_id = ""
    while True:
        rows = connection.execute(
            """SELECT job_id,company,canonical_url,apply_url FROM jobs
                WHERE job_id>? ORDER BY job_id LIMIT ?""",
            (last_job_id, int(page_size)),
        ).fetchall()
        if not rows:
            break
        for row in rows:
            canonical_url = store.canonical_job_url(
                row["canonical_url"] or row["apply_url"] or "")
            if canonical_url in requested:
                candidates.setdefault(canonical_url, {})[row["job_id"]] = dict(row)
        last_job_id = rows[-1]["job_id"]
    return {key: tuple(value.values()) for key, value in candidates.items()}


def _verified_existing_new_job_id(connection, record, employer,
                                  exclude_job_ids=None, candidate_rows=None):
    """Reuse an exact public job during a scanner-history bootstrap.

    ``NEW`` is defined against the previous scanner snapshot.  A first scan
    may therefore encounter a job that is already present in the public pool
    even though no daily source-identity row exists yet.  Reusing that row is
    safe only when the canonical application URL and already-validated
    employer agree.  Prefer the stable incoming job ID when it is one of those
    exact candidates; otherwise accept only one unique URL/employer row, which
    covers a deterministic job-ID migration without fuzzy matching.  Jobs
    inserted earlier in the same apply are excluded so two distinct incoming
    identities are not collapsed merely because they share one URL.  A partial
    or ambiguous match deliberately returns no candidate so the caller retains
    the collision-safe ``j_daily_*`` fallback.
    """

    incoming_job_id = _text(record.get("job_id"), compact=True)
    canonical_url = store.canonical_job_url(record.get("apply_url") or "")
    employer_name = _text((employer or {}).get("canonical_name"))
    if not canonical_url or not employer_name:
        return ""
    excluded = set(exclude_job_ids or ())
    rows = candidate_rows
    if rows is None:
        rows = connection.execute(
            """SELECT job_id,company,canonical_url,apply_url FROM jobs
                WHERE job_id=? OR canonical_url=? OR apply_url=?
                ORDER BY job_id""",
            (incoming_job_id, canonical_url, record.get("apply_url") or ""),
        ).fetchall()
    candidates = {}
    for row in rows:
        existing_url = store.canonical_job_url(
            row["canonical_url"] or row["apply_url"] or "")
        if (row["job_id"] not in excluded
                and existing_url == canonical_url
                and _name_key(row["company"]) == _name_key(employer_name)):
            candidates[row["job_id"]] = row
    if incoming_job_id in candidates:
        return incoming_job_id
    if len(candidates) == 1:
        return next(iter(candidates))
    return ""


def _validated_employer(connection, record, source_id):
    company_id = record.get("company_id") or ""
    expected = record.get("expected_company") or ""
    if not company_id:
        raise PipelineError("CANONICAL_EMPLOYER_BINDING_REQUIRED", company_id)
    row = connection.execute(
        """SELECT employer_id,canonical_name FROM employer_entities
            WHERE employer_id=? AND employer_status='ACTIVE'
              AND mapping_status='MAPPED'""",
        (company_id,),
    ).fetchone()
    if not row or unsafe_public_name(row["canonical_name"]):
        raise PipelineError("INVALID_CANONICAL_EMPLOYER", company_id)
    if _name_key(row["canonical_name"]) != _name_key(expected):
        raise PipelineError("CANONICAL_EMPLOYER_NAME_CONFLICT", company_id)
    registry = connection.execute(
        "SELECT company_id FROM company_source_registry WHERE source_id=?",
        (source_id,),
    ).fetchone()
    if registry:
        if registry["company_id"] != company_id:
            raise PipelineError("CANONICAL_EMPLOYER_BINDING_REQUIRED", source_id)
        return dict(row)
    mapping = connection.execute(
        """SELECT 1 FROM employer_source_mappings
            WHERE source_id=? AND employer_id=? AND confidence>=0.8 LIMIT 1""",
        (source_id, company_id),
    ).fetchone()
    source_company = _text(record.get("source_company"))
    if mapping or _name_key(source_company) == _name_key(row["canonical_name"]):
        return dict(row)
    aliases = connection.execute(
        """SELECT alias_name FROM employer_aliases
            WHERE employer_id=? AND mapping_status='VERIFIED'""",
        (company_id,),
    ).fetchall()
    if source_company and any(
            _name_key(value["alias_name"]) == _name_key(source_company)
            for value in aliases):
        return dict(row)
    raise PipelineError("CANONICAL_EMPLOYER_BINDING_REQUIRED", source_id)


def _source_payload(record, identity, observed_at):
    payload = dict(record.get("source_evidence") or record.get("raw_record") or {})
    payload.update({
        field: record.get(field) for field in (
            "position", "location", "requirements", "description",
            "education", "major", "employment_type", "job_category",
            "recruiting_organization", "apply_url", "deadline_at",
            "recruit_status", "batch", "jiebie_years", "source_job_id",
            "requisition_id",
        )
    })
    payload.update({
        "company": record.get("source_company") or record.get("company"),
        "canonical_url": record.get("apply_url"),
        "source_record_key": identity,
        "_imported_at": observed_at,
    })
    payload.pop("job_id", None)
    payload.pop("job_key", None)
    return payload


def _job_payload(record, existing=None):
    raw = dict(record.get("source_evidence") or record.get("raw_record") or {})
    for field in HUMAN_GOVERNED_FIELDS | {
            "nature", "enterprise_nature_status", "enterprise_nature_source_type",
            "enterprise_nature_evidence_id", "enterprise_nature_review_batch_id",
            "enterprise_nature_conflict_reason"}:
        raw.pop(field, None)
    payload = {
        **raw,
        "job_id": (existing or {}).get("job_id") or record.get("job_id"),
        "job_key": (existing or {}).get("job_key") or record.get("job_id"),
        "company": record.get("expected_company") or record.get("company"),
        "position": record.get("position"),
        "location": record.get("location"),
        "requirements": record.get("requirements") or record.get("description"),
        "description": record.get("description"),
        "education": record.get("education"),
        "major": record.get("major"),
        "employment_type": record.get("employment_type"),
        "job_category": record.get("job_category"),
        "recruiting_organization": record.get("recruiting_organization"),
        "apply_url": record.get("apply_url"),
        "deadline_at": record.get("deadline_at"),
        "deadline_raw": record.get("deadline_at"),
        "recruit_status": record.get("recruit_status"),
        "batch": record.get("batch"),
        "jiebie_years": record.get("jiebie_years") or [],
        "source_job_id": record.get("source_job_id"),
        "requisition_id": record.get("requisition_id"),
        "canonical_url": record.get("apply_url"),
        "sources": [record.get("source_id")],
        "discovery_sources": [record.get("source_id")],
        "verification_sources": ["daily_data_release"],
    }
    if existing:
        for field in HUMAN_GOVERNED_FIELDS:
            if field in existing:
                payload[field] = existing[field]
    return payload


def _insert_review(connection, release_id, event, reason):
    source_id = event.get("source_id") or ""
    identity = event.get("source_identity") or ""
    review_id = "drr_" + _sha256_json({
        "release_id": release_id, "source_id": source_id,
        "identity": identity, "reason": reason,
    })[:28]
    evidence = dict(event.get("evidence") or {})
    if event.get("record"):
        evidence["record"] = event["record"]
    connection.execute(
        """INSERT INTO data_release_review_items(
             review_id,release_id,source_id,source_identity,job_id,reason_code,
             evidence_json,review_status,created_at)
           VALUES(?,?,?,?,?,?,?,'PENDING',?) ON CONFLICT DO NOTHING""",
        (review_id, release_id, source_id, identity, event.get("job_id") or None,
         reason, _canonical_json(evidence), store.now_iso()),
    )


def _ensure_subject_batch(connection, release_id, expected_jobs):
    batch_id = "daily_" + release_id
    if connection.backend != "postgresql":
        return batch_id
    now = store.now_iso()
    input_manifest = _canonical_json({
        "policy": "verified_source_binding", "release_id": release_id})
    connection.execute(
        """INSERT INTO company_organization_review_batches(
             review_batch_id,batch_type,batch_status,input_manifest,
             input_manifest_sha256,expected_entity_count,expected_job_count,
             approved_by,approved_at,rollback_status,created_at,updated_at)
           VALUES(?,'DAILY_VERIFIED_SOURCE','APPLIED',?,?,0,?,
                  'daily-data-updater',?,'READY',?,?)
           ON CONFLICT(review_batch_id) DO NOTHING""",
        (batch_id, input_manifest, _sha256_bytes(input_manifest.encode("utf-8")),
         int(expected_jobs or 0), now, now, now),
    )
    return batch_id


def _ensure_subject_assignment(connection, batch_id, source_id, job_id, employer):
    existing = connection.execute(
        """SELECT canonical_employer_id FROM job_subject_assignments
            WHERE assignment_status='CONFIRMED'
              AND (canonical_job_id=? OR root_job_id=?)
            ORDER BY assignment_id""",
        (job_id, job_id),
    ).fetchall()
    employers = {row["canonical_employer_id"] for row in existing}
    if employers and employers != {employer["employer_id"]}:
        raise PipelineError("HUMAN_GOVERNED_COMPANY_CONFLICT", job_id)
    if existing:
        return 0
    now = store.now_iso()
    assignment_id = "jsa_daily_" + _sha256_json({
        "job_id": job_id, "employer_id": employer["employer_id"]})[:24]
    idempotency_key = "daily-subject:" + job_id
    connection.execute(
        """INSERT INTO job_subject_assignments(
             assignment_id,canonical_employer_id,recruiting_organization_id,
             job_display_subject,raw_source_name,raw_record_id,source_record_id,
             fusion_canonical_job_id,canonical_job_id,root_job_id,review_id,
             review_batch_id,assignment_status,idempotency_key,created_at,updated_at)
           VALUES(?,?,NULL,?,?,NULL,NULL,NULL,?,?,?,?,'CONFIRMED',?,?,?)
           ON CONFLICT(idempotency_key) DO NOTHING""",
        (assignment_id, employer["employer_id"], employer["canonical_name"],
         employer["canonical_name"], job_id, job_id,
         "daily-source:" + source_id, batch_id, idempotency_key, now, now),
    )
    row = connection.execute(
        """SELECT canonical_employer_id FROM job_subject_assignments
            WHERE idempotency_key=?""", (idempotency_key,)).fetchone()
    if not row or row["canonical_employer_id"] != employer["employer_id"]:
        raise PipelineError("HUMAN_GOVERNED_COMPANY_CONFLICT", job_id)
    return 1


def _upsert_source_enrichment(connection, job_id, record):
    description = _text(record.get("description"))
    education = _text(record.get("education"))
    employment_type = _text(record.get("employment_type"))
    major = _text(record.get("major"))
    if not any((description, education, employment_type, major)):
        return 0
    existing_row = connection.execute(
        "SELECT * FROM job_enrichments WHERE job_id=?", (job_id,)).fetchone()
    existing = dict(existing_row) if existing_row else {}
    try:
        existing_evidence = json.loads(existing.get("evidence") or "{}")
    except (TypeError, ValueError):
        existing_evidence = {}
    if existing and existing_evidence.get("method") != "daily_verified_source":
        return 0
    evidence = {
        "method": "daily_verified_source",
        "major_requirement": major,
        "source_id": record.get("source_id") or "",
        "source_identity": record.get("source_identity") or "",
    }
    effective_description = description or existing.get("description") or ""
    content_hash = _sha256_bytes(effective_description.encode("utf-8"))
    result = connection.execute(
        """INSERT INTO job_enrichments(
             job_id,source_url,page_title,description,salary_text,education_text,
             experience_text,employment_type,skills,date_posted,valid_through,status,
             http_status,evidence,content_hash,fetched_at,error_code)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,'enriched',NULL,?,?,?,'')
           ON CONFLICT(job_id) DO UPDATE SET
             source_url=excluded.source_url,page_title=excluded.page_title,
             description=excluded.description,education_text=excluded.education_text,
             employment_type=excluded.employment_type,status=excluded.status,
             evidence=excluded.evidence,content_hash=excluded.content_hash,
             fetched_at=excluded.fetched_at,error_code=''""",
        (job_id, record.get("apply_url") or existing.get("source_url") or "",
         record.get("position") or existing.get("page_title") or "",
         effective_description, existing.get("salary_text") or "",
         education or existing.get("education_text") or "",
         existing.get("experience_text") or "",
         employment_type or existing.get("employment_type") or "",
         existing.get("skills") or "[]", existing.get("date_posted") or "",
         existing.get("valid_through") or "", _canonical_json(evidence),
         content_hash, store.now_iso()),
    )
    store.refresh_job_user_display_status(connection, job_id)
    return max(0, int(result.rowcount or 0))


def _update_explicit_closed_source(connection, source_id, identity, job_id,
                                   incoming_job_id, record, observed_at):
    """Persist the new closure evidence without routing it through jobs upsert."""
    payload = _source_payload(record, identity, observed_at)
    payload["recruit_status"] = payload.get("recruit_status") or "CLOSED"
    store._upsert_source_record(
        connection, job_id, [source_id], payload, observed_at,
        source_records={source_id: payload})
    raw_json = _canonical_json(
        record.get("source_evidence") or record.get("raw_record") or payload)
    connection.execute(
        """UPDATE job_source_records
              SET raw_json=?,last_seen_at=?
            WHERE source_id=? AND source_record_key=?""",
        (raw_json, observed_at, source_id, identity),
    )
    store.upsert_source_record_identity(
        source_id, identity, incoming_job_id, job_id, payload, "UPDATE",
        "EXACT_MATCH", 1.0, connection=connection)
    connection.execute(
        """UPDATE source_record_current_identities SET last_seen_at=?
            WHERE source_id=? AND source_record_key=?""",
        (observed_at, source_id, identity),
    )


def _upsert_match_row(connection, user_id, job, profile):
    match = scoring.score_one(job, store.profile_to_scoring(user_id))
    match["scored_at"] = store.now_iso()
    connection.execute(
        """INSERT INTO user_job_matches(
             user_id,job_id,eligible,eligibility,eligibility_basis,overall_score,
             career_score,bg_score,pref_score,capability_fit,capability_evidence,
             preference_fit,preference_evidence,action_suggestion,info_confidence,
             rec_level,daily_tier,reasons,gaps,scored_at,job_version,profile_version,
             preference_version,model_version)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(user_id,job_id) DO UPDATE SET
             eligible=excluded.eligible,eligibility=excluded.eligibility,
             eligibility_basis=excluded.eligibility_basis,
             overall_score=excluded.overall_score,career_score=excluded.career_score,
             bg_score=excluded.bg_score,pref_score=excluded.pref_score,
             capability_fit=excluded.capability_fit,
             capability_evidence=excluded.capability_evidence,
             preference_fit=excluded.preference_fit,
             preference_evidence=excluded.preference_evidence,
             action_suggestion=excluded.action_suggestion,
             info_confidence=excluded.info_confidence,rec_level=excluded.rec_level,
             daily_tier=NULL,reasons=excluded.reasons,gaps=excluded.gaps,
             scored_at=excluded.scored_at,job_version=excluded.job_version,
             profile_version=excluded.profile_version,
             preference_version=excluded.preference_version,
             model_version=excluded.model_version""",
        (user_id, job["job_id"], match["eligible"], match["eligibility"],
         match["eligibility_basis"], match["overall_score"], match["career_score"],
         match["bg_score"], match["pref_score"], match["capability_fit"],
         _canonical_json(match["capability_evidence"]), match["preference_fit"],
         _canonical_json(match["preference_evidence"]), match["action_suggestion"],
         match["info_confidence"], match["rec_level"], None,
         _canonical_json(match["reasons"]), _canonical_json(match["gaps"]),
         match["scored_at"], int(job.get("job_version") or 1),
         int(profile.get("profile_version") or 1),
         int(profile.get("preference_version") or 1), config.MODEL_VERSION),
    )


def _refresh_incremental_matches(connection, affected_job_ids):
    if not affected_job_ids:
        return 0
    placeholders = ",".join("?" for _ in affected_job_ids)
    jobs = [dict(row) for row in connection.execute(
        f"SELECT * FROM jobs WHERE job_id IN ({placeholders}) ORDER BY job_id",
        affected_job_ids).fetchall()]
    profiles = [dict(row) for row in connection.execute(
        """SELECT p.* FROM user_profiles p JOIN users u ON u.user_id=p.user_id
            WHERE u.account_status='active' ORDER BY p.user_id""").fetchall()]
    updated = 0
    for profile in profiles:
        for job in jobs:
            _upsert_match_row(connection, profile["user_id"], job, profile)
            updated += 1
    return updated


def _refresh_company_summaries(connection, company_ids):
    ids = sorted({value for value in company_ids if value})
    if not ids:
        return 0
    public_where = " AND ".join(store._public_company_predicates(
        "e", jobs_alias="jobs"))
    placeholders = ",".join("?" for _ in ids)
    rows = connection.execute(
        store._employer_catalog_cte(hybrid=True) + """ SELECT
          e.employer_id AS company_key,e.canonical_name AS company,
          COALESCE(jobs.public_job_count,0) AS public_job_count,
          jobs.locations,jobs.last_updated,e.company_location,e.company_location_type,
          e.company_location_verified_at,e.recruitment_regions
          FROM employer_entities e
          LEFT JOIN company_job_aggregates jobs ON jobs.employer_id=e.employer_id
          WHERE """ + public_where + f" AND e.employer_id IN ({placeholders})",
        ids,
    ).fetchall()
    changed = 0
    now = store.now_iso()
    for row in rows:
        item = dict(row)
        stored = store.public_contracts.normalize_regions(item.get("recruitment_regions"))
        job_regions = store.public_contracts.normalize_regions(
            [value.strip() for value in str(item.get("locations") or "").split(",")
             if value.strip()])
        item["recruitment_regions"] = store._public_recruitment_regions(
            stored, job_regions)
        summary, evidence = store._company_summary_from_catalog_facts(item)
        result = connection.execute(
            """INSERT INTO company_public_summaries(
                 company_key,summary_text,summary_source,source_url,source_record,
                 generated_at,confidence,generated_by_ai,verification_status,
                 last_verified_at)
               VALUES(?,?,'verified_catalog_facts',NULL,?,?,?,?, 'SOURCE_BACKED',?)
               ON CONFLICT(company_key) DO UPDATE SET
                 summary_text=excluded.summary_text,source_record=excluded.source_record,
                 generated_at=excluded.generated_at,confidence=excluded.confidence,
                 generated_by_ai=excluded.generated_by_ai,
                 verification_status=excluded.verification_status,
                 last_verified_at=excluded.last_verified_at
               WHERE company_public_summaries.summary_source='verified_catalog_facts'
                 AND company_public_summaries.source_record<>excluded.source_record""",
            (item["company_key"], summary, evidence, now, 0.9, False,
             item.get("company_location_verified_at")
             or item.get("last_updated") or now),
        )
        changed += max(0, int(result.rowcount or 0))
    return changed


def _schema_preflight(connection):
    try:
        connection.execute("SELECT release_id FROM data_release_ledger LIMIT 0")
    except Exception as exc:
        raise PipelineError("DATA_RELEASE_SCHEMA_MISSING", SCHEMA_VERSION) from exc
    if connection.backend == "postgresql":
        row = connection.execute(
            "SELECT version FROM schema_migrations ORDER BY version DESC LIMIT 1"
        ).fetchone()
        if not row or row["version"] != SCHEMA_VERSION:
            raise PipelineError(
                "SCHEMA_COMPATIBILITY_MISMATCH", row["version"] if row else "missing")


def _current_cursor(connection):
    row = connection.execute(
        "SELECT value FROM system_meta WHERE key='data_release_cursor'"
    ).fetchone()
    cursor = str(row["value"] or "") if row else ""
    ledger_count = int(connection.execute(
        "SELECT COUNT(*) FROM data_release_ledger").fetchone()[0] or 0)
    if not cursor and ledger_count:
        raise PipelineError("RELEASE_LEDGER_CURSOR_MISMATCH", "cursor missing")
    if cursor:
        successor = connection.execute(
            "SELECT release_id FROM data_release_ledger WHERE previous_release_id=?",
            (cursor,),
        ).fetchone()
        seen = set()
        release_id = cursor
        while release_id:
            if release_id in seen:
                raise PipelineError("RELEASE_LEDGER_CURSOR_MISMATCH", "cycle")
            row = connection.execute(
                """SELECT release_id,previous_release_id FROM data_release_ledger
                    WHERE release_id=?""", (release_id,)
            ).fetchone()
            if not row:
                raise PipelineError("RELEASE_LEDGER_CURSOR_MISMATCH", release_id)
            seen.add(release_id)
            release_id = str(row["previous_release_id"] or "")
        if successor or len(seen) != ledger_count:
            raise PipelineError("RELEASE_LEDGER_CURSOR_MISMATCH", cursor)
    return cursor


def _post_apply_invariants(connection, affected_job_ids, affected_company_ids):
    issues = []
    for job_id in affected_job_ids:
        row = connection.execute(
            "SELECT job_id,company,position FROM jobs WHERE job_id=?", (job_id,)
        ).fetchone()
        if not row:
            issues.append("missing_job:" + job_id)
        elif unsafe_public_name(row["company"]):
            issues.append("unsafe_company:" + job_id)
    for company_id in affected_company_ids:
        row = connection.execute(
            "SELECT canonical_name FROM employer_entities WHERE employer_id=?",
            (company_id,),
        ).fetchone()
        if not row or unsafe_public_name(row["canonical_name"]):
            issues.append("invalid_company:" + company_id)
            continue
        opportunity_count = int(connection.execute(
            store._opportunity_cte(hybrid=True) + """ SELECT COUNT(*)
              FROM opportunities WHERE canonical_employer_id=?""",
            (company_id,),
        ).fetchone()[0] or 0)
        catalog_count = int(connection.execute(
            store._employer_catalog_cte(hybrid=True) + """ SELECT
              COALESCE(jobs.public_job_count,0)
              FROM employer_entities e
              LEFT JOIN company_job_aggregates jobs ON jobs.employer_id=e.employer_id
              WHERE e.employer_id=?""",
            (company_id,),
        ).fetchone()[0] or 0)
        if opportunity_count != catalog_count:
            issues.append(
                f"company_public_count:{company_id}:{catalog_count}!={opportunity_count}")
    if issues:
        raise PipelineError("POST_APPLY_INVARIANT_FAILED", ",".join(issues[:20]))
    return {"status": "PASS", "affected_jobs": len(affected_job_ids),
            "affected_companies": len(affected_company_ids)}


def _record_failed_apply(run_id, manifest, mode, error, started_at, duration_ms):
    connection = store.conn()
    try:
        _schema_preflight(connection)
        connection.execute(
            """INSERT INTO data_release_apply_runs(
                 run_id,release_id,previous_release_id,started_at,finished_at,
                 apply_mode,status,duration_ms,error_code,error_detail)
               VALUES(?,?,?,?,?,?,'FAILED',?,?,?) ON CONFLICT DO NOTHING""",
            (run_id, manifest.get("release_id"), manifest.get("previous_release_id"),
             started_at, store.now_iso(), mode, int(duration_ms or 0),
             getattr(error, "code", type(error).__name__), str(error)[:1000]),
        )
        connection.commit()
    except Exception:
        connection.rollback()
    finally:
        connection.close()


def _external_manual_approval_contract(verified, approval):
    """Validate an operator approval without mutating an immutable release.

    A pending manual release is the reviewed artifact the operator names.  The
    approval is a separate control-plane attestation pinned to every identity
    that matters; it never rewrites the manifest or substitutes a new release
    ID.  The canonical contract is stored transactionally with the apply
    ledger so approval and data mutation cannot diverge.
    """

    if not isinstance(approval, dict):
        raise PipelineError("MANUAL_APPROVAL_ATTESTATION_INVALID", "object required")
    manifest = verified["manifest"]
    if (manifest.get("pipeline_mode") != "MANUAL_APPROVAL"
            or manifest.get("approval_status") != "PENDING_APPROVAL"
            or manifest.get("quality_gate_status") != "PASS"):
        raise PipelineError(
            "MANUAL_APPROVAL_RELEASE_STATE_INVALID", manifest.get("release_id"))
    contract = {
        "format_version": "external-manual-approval-v1",
        "decision": _text(approval.get("decision"), compact=True).upper(),
        "release_id": _text(approval.get("release_id"), compact=True),
        "manifest_sha256": _text(
            approval.get("manifest_sha256"), compact=True).lower(),
        "scan_id": _text(approval.get("scan_id"), compact=True),
        "parent_release_id": _text(
            approval.get("parent_release_id"), compact=True),
        "approved_by": _text(approval.get("approved_by")),
        "approved_at": _text(approval.get("approved_at"), compact=True),
    }
    expected = {
        "decision": "APPROVED",
        "release_id": manifest["release_id"],
        "manifest_sha256": verified["manifest_checksum"],
        "scan_id": manifest.get("source_scan_id") or "",
        "parent_release_id": manifest.get("review_predecessor_release_id") or "",
    }
    mismatches = [
        name for name, value in expected.items() if contract.get(name) != value]
    if mismatches or not contract["approved_by"] or not contract["approved_at"]:
        detail = ",".join(mismatches or ["approved_by_or_at"])
        raise PipelineError("MANUAL_APPROVAL_ATTESTATION_INVALID", detail)
    return {
        **contract,
        "contract_sha256": _sha256_json(contract),
    }


def apply_release(release_dir, dry_run=False, applied_by="production-data-updater",
                  fail_after_events=None, manual_approval=None):
    if os.environ.get("JOBRADAR_DATA_UPDATE_MODE", "").upper() == "PAUSED":
        raise PipelineError("PIPELINE_PAUSED")
    # Verify the immutable artifacts first, then reject quarantined releases
    # before the normal approval check.  That produces a stable refusal for
    # both dry-run and real apply without ever opening a database connection.
    verified = verify_release(release_dir, require_approved=False)
    manifest, delta = verified["manifest"], verified["delta"]
    approval_contract = (
        _external_manual_approval_contract(verified, manual_approval)
        if manual_approval is not None else None)
    if not verified["quarantine_control"]["apply_allowed"]:
        # This check intentionally precedes ``store.conn()`` below.  A local
        # quarantine review must never create an apply-run row or even open a
        # production database connection, including for dry-run inspection.
        raise PipelineError("QUARANTINE_RELEASE_APPLY_FORBIDDEN")
    # Pending releases may be inspected by the explicit dry-run path. A real
    # apply remains restricted to an immutable APPROVED release.
    if not dry_run and ((manifest.get("approval_status") != "APPROVED"
                         and approval_contract is None)
                        or manifest.get("quality_gate_status") != "PASS"):
        raise PipelineError("RELEASE_NOT_APPROVED", manifest.get("release_id"))
    release_id = manifest["release_id"]
    started_at = _now()
    run_id = "dra_" + _sha256_json({
        "release_id": release_id, "dry_run": bool(dry_run), "started_at": started_at,
        "nonce": secrets.token_hex(8)})[:28]
    started = time.monotonic()
    connection = store.conn()
    mode = "DRY_RUN" if dry_run else "APPLY"
    try:
        connection.begin(immediate=True)
        connection.advisory_xact_lock("daily_data_release", "apply")
        _schema_preflight(connection)
        current = _current_cursor(connection)
        duplicate = connection.execute(
            "SELECT release_id FROM data_release_ledger WHERE release_id=?",
            (release_id,),
        ).fetchone()
        if duplicate:
            if approval_contract is not None:
                approval_row = connection.execute(
                    "SELECT value FROM system_meta WHERE key=?",
                    ("data_release_manual_approval:" + release_id,),
                ).fetchone()
                if (not approval_row
                        or str(approval_row["value"] or "")
                        != _canonical_json(approval_contract)):
                    raise PipelineError(
                        "MANUAL_APPROVAL_ATTESTATION_MISMATCH", release_id)
            connection.rollback()
            return {
                "status": "NOOP_ALREADY_APPLIED", "release_id": release_id,
                "previous_release_id": manifest.get("previous_release_id"),
                "release_kind": manifest["release_kind"],
                "quality_gate": manifest["quality_gate_status"],
                "source_health": manifest["source_health"],
                "delta_counts": {
                    name: manifest[name + "_count"] for name in (
                        "new", "updated", "unchanged", "closed", "reopened",
                        "fetch_failed", "invalid", "needs_review")
                },
            }
        expected = str(manifest.get("previous_release_id") or "")
        baseline_root = expected.startswith("bl_")
        first_baseline_anchor = bool(not current and baseline_root)
        if current != expected and not first_baseline_anchor:
            raise PipelineError(
                "RELEASE_CHAIN_MISMATCH", f"current={current or '<root>'} expected={expected or '<root>'}")
        ledger_previous_id = None if first_baseline_anchor else (expected or None)
        if manifest.get("schema_compatibility") != {
                "minimum": SCHEMA_VERSION, "maximum": SCHEMA_VERSION}:
            raise PipelineError("SCHEMA_COMPATIBILITY_MISMATCH")
        connection.execute(
            """INSERT INTO data_release_apply_runs(
                 run_id,release_id,previous_release_id,started_at,apply_mode,status)
               VALUES(?,?,?,?,?,'RUNNING')""",
            (run_id, release_id, manifest.get("previous_release_id"),
             store.now_iso(), mode),
        )
        counters = {"inserted": 0, "updated": 0, "closed": 0, "reopened": 0,
                    "unchanged": 0, "review": 0, "subject_assignments": 0,
                    "enrichments": 0, "translations_invalidated": 0}
        affected_jobs, affected_companies = set(), set()
        inserted_job_ids = set()
        applied_events = 0
        subject_batch_id = None
        observed_at = manifest.get("scan_finished_at") or manifest["created_at"]
        existing_new_url_candidates = _existing_new_url_candidates(
            connection, delta.get("events", []))
        for event in delta.get("events", []):
            action = event["action"]
            evidence = dict(event.get("evidence") or {})
            if (action == "NEEDS_REVIEW"
                    and evidence.get("review_scope")
                    == "KNOWN_SAFE_BASELINE_QUARANTINE"
                    and evidence.get("release_apply_blocker") is False):
                # The verifier proved exact frozen lineage and mutation-set
                # exclusion. Historical known-safe quarantine is evidence in
                # the artifact, never a production mutation or review insert.
                continue
            if action in {"FETCH_FAILED", "INVALID", "NEEDS_REVIEW"}:
                if action in {"INVALID", "NEEDS_REVIEW"}:
                    reasons = (event.get("evidence") or {}).get("reasons") or [action]
                    for reason in reasons:
                        _insert_review(connection, release_id, event, reason)
                        counters["review"] += 1
                missing = int((event.get("evidence") or {}).get(
                    "missing_successes") or 0)
                if action == "NEEDS_REVIEW" and missing:
                    connection.execute(
                        """INSERT INTO source_job_absence_streaks(
                             source_id,source_job_key,canonical_job_id,
                             consecutive_complete_absences,last_complete_snapshot_id,
                             updated_at)
                           VALUES(?,?,?,?,?,?)
                           ON CONFLICT(source_id,source_job_key) DO UPDATE SET
                             canonical_job_id=excluded.canonical_job_id,
                             consecutive_complete_absences=
                               excluded.consecutive_complete_absences,
                             last_complete_snapshot_id=
                               excluded.last_complete_snapshot_id,
                             updated_at=excluded.updated_at""",
                        (event["source_id"], event["source_identity"],
                         event.get("job_id") or None, missing,
                         manifest["source_scan_id"], observed_at),
                    )
                elif action == "NEEDS_REVIEW" and event.get("record"):
                    existing_id = _existing_job_for_identity(
                        connection, event["source_id"], event["source_identity"],
                        event.get("job_id"))
                    if existing_id:
                        store.upsert_source_occurrence(
                            event["source_id"], event["source_identity"], existing_id,
                            snapshot_at=observed_at, connection=connection)
                continue
            if action == "UNCHANGED":
                counters["unchanged"] += 1
                if manifest["release_kind"] == "BASELINE":
                    record = event.get("record") or {}
                    if record and not _existing_job_for_identity(
                            connection, event["source_id"],
                            event["source_identity"], event.get("job_id")):
                        raise PipelineError(
                            "BASELINE_IDENTITY_NOT_FOUND",
                            event["source_id"] + ":" + event["source_identity"])
                    continue
                existing_id = _existing_job_for_identity(
                    connection, event["source_id"], event["source_identity"],
                    event.get("job_id"))
                if not existing_id:
                    raise PipelineError(
                        "UNCHANGED_IDENTITY_NOT_FOUND",
                        event["source_id"] + ":" + event["source_identity"])
                record = dict(event.get("record") or {})
                employer = _validated_employer(
                    connection, record, event["source_id"])
                existing_job = connection.execute(
                    "SELECT * FROM jobs WHERE job_id=?", (existing_id,)
                ).fetchone()
                if (not existing_job or _name_key(existing_job["company"])
                        != _name_key(employer["canonical_name"])):
                    raise PipelineError(
                        "HUMAN_GOVERNED_COMPANY_CONFLICT", existing_id)
                source_payload = _source_payload(
                    record, event["source_identity"], observed_at)
                store._upsert_source_record(
                    connection, existing_id, [event["source_id"]], source_payload,
                    observed_at, source_records={event["source_id"]: source_payload})
                store.upsert_source_record_identity(
                    event["source_id"], event["source_identity"],
                    event.get("job_id"), existing_id, source_payload, "SKIP",
                    "EXACT_MATCH", 1.0, connection=connection)
                store.upsert_source_occurrence(
                    event["source_id"], event["source_identity"], existing_id,
                    snapshot_at=observed_at, connection=connection)
                continue
            record = dict(event.get("record") or {})
            source_id = event["source_id"]
            identity = event["source_identity"]
            incoming_job_id = record.get("job_id") or event.get("job_id")
            existing_id = _existing_job_for_identity(
                connection, source_id, identity, incoming_job_id,
                allow_job_id_fallback=action != "NEW")
            existing_row = None
            if existing_id:
                row = connection.execute(
                    "SELECT * FROM jobs WHERE job_id=?", (existing_id,)).fetchone()
                existing_row = dict(row) if row else None
            employer = _validated_employer(connection, record, source_id)
            if existing_row and _name_key(existing_row.get("company")) != _name_key(
                    employer["canonical_name"]):
                _insert_review(connection, release_id, event,
                               "HUMAN_GOVERNED_COMPANY_CONFLICT")
                counters["review"] += 1
                continue
            record["expected_company"] = employer["canonical_name"]
            record["source_identity"] = identity
            if action == "NEW":
                cross_source_id = _cross_source_job_id(
                    connection, source_id, record)
                verified_existing_id = (
                    cross_source_id
                    or _verified_existing_new_job_id(
                        connection, record, employer, inserted_job_ids,
                        existing_new_url_candidates.get(
                            store.canonical_job_url(
                                record.get("apply_url") or ""), ())))
                if verified_existing_id:
                    row = connection.execute(
                        "SELECT * FROM jobs WHERE job_id=?",
                        (verified_existing_id,),
                    ).fetchone()
                    existing_id = verified_existing_id
                    existing_row = dict(row)
            if (action == "NEW" and not existing_id and incoming_job_id
                    and connection.execute(
                    "SELECT 1 FROM jobs WHERE job_id=?", (incoming_job_id,)
                    ).fetchone()):
                record["job_id"] = (_cross_source_job_id(
                                        connection, source_id, record)
                                    or "j_daily_" + _sha256_bytes(
                                        (source_id + "\0" + identity)
                                        .encode("utf-8"))[:28])
            payload = _job_payload(record, existing_row)
            if action == "CLOSED":
                job_id = existing_id or incoming_job_id
                job_exists = bool(job_id and connection.execute(
                    "SELECT 1 FROM jobs WHERE job_id=?", (job_id,)
                ).fetchone())
                if not job_exists:
                    _insert_review(connection, release_id, event,
                                   "CLOSED_IDENTITY_NOT_APPLIED")
                    counters["review"] += 1
                    continue
                closure_evidence = (event.get("evidence") or {}).get("closure")
                if closure_evidence == "consecutive_complete_absences":
                    connection.execute(
                        """UPDATE job_source_occurrences SET active=0
                            WHERE source_id=? AND source_job_key=?""",
                        (source_id, identity),
                    )
                    connection.execute(
                        """UPDATE job_source_records SET recruit_status=?
                            WHERE source_id=? AND source_record_key=?""",
                        (record.get("recruit_status") or "CLOSED", source_id, identity),
                    )
                    connection.execute(
                        """INSERT INTO source_job_absence_streaks(
                             source_id,source_job_key,canonical_job_id,
                             consecutive_complete_absences,last_complete_snapshot_id,
                             updated_at)
                           VALUES(?,?,?,?,?,?)
                           ON CONFLICT(source_id,source_job_key) DO UPDATE SET
                             canonical_job_id=excluded.canonical_job_id,
                             consecutive_complete_absences=
                               excluded.consecutive_complete_absences,
                             last_complete_snapshot_id=
                               excluded.last_complete_snapshot_id,
                             updated_at=excluded.updated_at""",
                        (source_id, identity, job_id,
                         int((event.get("evidence") or {}).get(
                             "missing_successes") or 0),
                         manifest["source_scan_id"], observed_at),
                    )
                else:
                    connection.execute(
                        """UPDATE job_source_occurrences
                              SET active=0,last_seen_at=?,last_successful_snapshot_at=?
                            WHERE source_id=? AND source_job_key=?""",
                        (observed_at, observed_at, source_id, identity),
                    )
                    _update_explicit_closed_source(
                        connection, source_id, identity, job_id, incoming_job_id,
                        record, observed_at)
                other = connection.execute(
                    """SELECT COUNT(*) FROM job_source_occurrences
                        WHERE job_id=? AND active=1""", (job_id,)).fetchone()[0]
                if int(other or 0) == 0:
                    expired = closure_evidence == "expired_application_deadline"
                    deadline_status = "EXPIRED" if expired else "OFFICIAL_CLOSED"
                    recruit_status = "已截止" if expired else "已下线"
                    changed = connection.execute(
                        """UPDATE jobs SET deadline_status=?,days_left=0,
                             recruit_status=?,last_change_at=?,job_version=job_version+1
                           WHERE job_id=? AND COALESCE(deadline_status,'')
                             NOT IN ('EXPIRED','OFFICIAL_CLOSED','CLOSED')""",
                        (deadline_status, recruit_status, store.now_iso(), job_id),
                    ).rowcount
                    counters["closed"] += max(0, int(changed or 0))
                    if changed:
                        affected_jobs.add(job_id)
                        affected_companies.add(record["company_id"])
                continue
            if not existing_row and action == "UPDATED":
                raise PipelineError("UPDATED_IDENTITY_NOT_FOUND", identity)
            source_payload = _source_payload(record, identity, observed_at)
            outcome = store.upsert_job(
                payload, source_records={source_id: source_payload}, connection=connection,
                resolve_identity=False)
            job_id = payload["job_id"]
            store.upsert_source_record_identity(
                source_id, identity, incoming_job_id, job_id, source_payload,
                "INSERT" if outcome == "new" else "UPDATE" if outcome == "changed" else "SKIP",
                "EXACT_MATCH", 1.0, connection=connection)
            connection.execute(
                """UPDATE job_source_occurrences SET active=0
                    WHERE source_id=? AND job_id=? AND source_job_key<>?""",
                (source_id, job_id, identity),
            )
            store.upsert_source_occurrence(
                source_id, identity, job_id, snapshot_at=observed_at,
                connection=connection)
            connection.execute(
                """UPDATE job_source_records SET last_seen_at=?
                    WHERE source_id=? AND source_record_key=?""",
                (observed_at, source_id, identity),
            )
            connection.execute(
                """UPDATE source_record_current_identities SET last_seen_at=?
                    WHERE source_id=? AND source_record_key=?""",
                (observed_at, source_id, identity),
            )
            if subject_batch_id is None:
                subject_batch_id = _ensure_subject_batch(
                    connection, release_id,
                    len(manifest.get("affected_jobs") or []))
            counters["subject_assignments"] += _ensure_subject_assignment(
                connection, subject_batch_id, source_id, job_id, employer)
            counters["enrichments"] += _upsert_source_enrichment(
                connection, job_id, record)
            if action == "REOPENED":
                counters["reopened"] += 1
            elif outcome == "new":
                counters["inserted"] += 1
                inserted_job_ids.add(job_id)
            elif outcome == "changed":
                counters["updated"] += 1
            else:
                counters["unchanged"] += 1
            if outcome != "unchanged" or action == "REOPENED":
                affected_jobs.add(job_id)
                affected_companies.add(record["company_id"])
                counters["translations_invalidated"] += max(0, int(
                    connection.execute(
                        "DELETE FROM job_translations WHERE job_id=?", (job_id,)
                    ).rowcount or 0))
            applied_events += 1
            if fail_after_events is not None and applied_events >= int(fail_after_events):
                raise PipelineError("INJECTED_APPLY_FAILURE")
        matches = _refresh_incremental_matches(connection, sorted(affected_jobs))
        summaries = _refresh_company_summaries(connection, sorted(affected_companies))
        if affected_jobs:
            store.bump_catalog_data_generation(connection)
        invariants = _post_apply_invariants(
            connection, sorted(affected_jobs), sorted(affected_companies))
        duration_ms = int((time.monotonic() - started) * 1000)
        result = {
            "status": "DRY_RUN_OK" if dry_run else "APPLIED",
            "release_id": release_id,
            "previous_release_id": manifest.get("previous_release_id"),
            "rows_inserted": counters["inserted"],
            "rows_updated": counters["updated"],
            "rows_closed": counters["closed"],
            "rows_reopened": counters["reopened"],
            "matches_updated": matches,
            "company_summaries_updated": summaries,
            "subject_assignments_inserted": counters["subject_assignments"],
            "enrichments_updated": counters["enrichments"],
            "translations_invalidated": counters["translations_invalidated"],
            "affected_jobs": len(affected_jobs),
            "affected_companies": len(affected_companies),
            "review_items": counters["review"],
            "duration_ms": duration_ms,
            "invariants": invariants,
            "release_kind": manifest["release_kind"],
            "quality_gate": manifest["quality_gate_status"],
            "source_health": manifest["source_health"],
            "approval_contract": (
                "EXTERNAL_IMMUTABLE_MANUAL_APPROVAL"
                if approval_contract is not None else "ARTIFACT_APPROVED"),
            "ledger_previous_release_id": ledger_previous_id,
            "baseline_anchor_release_id": expected if first_baseline_anchor else "",
            "delta_counts": {
                name: manifest[name + "_count"] for name in (
                    "new", "updated", "unchanged", "closed", "reopened",
                    "fetch_failed", "invalid", "needs_review")
            },
        }
        if dry_run:
            connection.rollback()
            result.update({
                "transaction_rolled_back": "PASS",
                "production_effective_business_write_count": 0,
                "planned_inserts": counters["inserted"],
                "planned_updates": counters["updated"],
                "planned_closures": counters["closed"],
                "planned_reopens": counters["reopened"],
                "planned_expired_hides": int(
                    manifest.get("expired_by_deadline_count") or 0),
                "planned_affected_companies": len(affected_companies),
                "incremental_match_jobs": len(affected_jobs),
                "full_rebuild": False,
                "full_user_match_rebuild": False,
            })
            return result
        connection.execute(
            """INSERT INTO data_release_ledger(
                 release_id,previous_release_id,snapshot_id,manifest_checksum,
                 delta_checksum,schema_version,applied_at,applied_by,rows_inserted,
                 rows_updated,rows_closed,rows_reopened,matches_updated,affected_jobs,
                 affected_companies,duration_ms,manifest_json)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (release_id, ledger_previous_id, manifest["snapshot_id"],
             verified["manifest_checksum"], manifest["artifacts"]["delta"]["sha256"],
             SCHEMA_VERSION, store.now_iso(), applied_by, counters["inserted"],
             counters["updated"], counters["closed"], counters["reopened"], matches,
             len(affected_jobs), len(affected_companies), duration_ms,
             _canonical_json(manifest)),
        )
        if approval_contract is not None:
            approval_key = "data_release_manual_approval:" + release_id
            approval_value = _canonical_json(approval_contract)
            existing_approval = connection.execute(
                "SELECT value FROM system_meta WHERE key=?", (approval_key,)
            ).fetchone()
            if (existing_approval
                    and str(existing_approval["value"] or "") != approval_value):
                raise PipelineError(
                    "MANUAL_APPROVAL_ATTESTATION_MISMATCH", release_id)
            connection.execute(
                """INSERT INTO system_meta(key,value) VALUES(?,?)
                   ON CONFLICT(key) DO NOTHING""",
                (approval_key, approval_value),
            )
        if first_baseline_anchor:
            anchor = {
                "format_version": "external-baseline-anchor-v1",
                "baseline_release_id": expected,
                "first_release_id": release_id,
                "manifest_sha256": verified["manifest_checksum"],
            }
            anchor_value = _canonical_json(anchor)
            existing_anchor = connection.execute(
                "SELECT value FROM system_meta WHERE key='data_release_baseline_anchor'"
            ).fetchone()
            if (existing_anchor
                    and str(existing_anchor["value"] or "") != anchor_value):
                raise PipelineError("BASELINE_ANCHOR_MISMATCH", expected)
            connection.execute(
                """INSERT INTO system_meta(key,value) VALUES(?,?)
                   ON CONFLICT(key) DO NOTHING""",
                ("data_release_baseline_anchor", anchor_value),
            )
        connection.execute(
            """INSERT INTO system_meta(key,value) VALUES('data_release_cursor',?)
               ON CONFLICT(key) DO UPDATE SET value=excluded.value""", (release_id,))
        connection.execute(
            """UPDATE data_release_apply_runs SET finished_at=?,status='APPLIED',
                 rows_inserted=?,rows_updated=?,rows_closed=?,rows_reopened=?,
                 matches_updated=?,duration_ms=? WHERE run_id=?""",
            (store.now_iso(), counters["inserted"], counters["updated"],
             counters["closed"], counters["reopened"], matches, duration_ms, run_id),
        )
        connection.commit()
        return result
    except Exception as exc:
        connection.rollback()
        if not dry_run:
            _record_failed_apply(
                run_id, manifest, mode, exc, started_at,
                int((time.monotonic() - started) * 1000))
        raise
    finally:
        connection.close()
