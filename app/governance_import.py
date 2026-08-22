"""Fail-closed import planning for confirmed semantic governance facts."""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlparse

import governance_facts
import provenance_v2


IMPORT_SCHEMA_VERSION = "gpt-governance-import-v1"
IMPORT_RULE_VERSION = "gpt-semantic-governance-v1"
SOURCE_TYPE = "GPT_SEMANTIC_GOVERNANCE"
PENDING_SOURCE_TYPE = "GOVERNANCE_HANDOFF_PENDING"
LOCATION_TYPES = frozenset((
    "CITY", "MULTI_CITY", "NATIONWIDE", "NATIONWIDE_WITH_EXPLICIT_CITIES",
    "PROVINCE_ONLY", "REMOTE", "REMOTE_INTERNATIONAL", "INTERNATIONAL",
    "INTERNATIONAL_REGION", "MULTI_INTERNATIONAL", "OVERSEAS",
    "CITY_WITH_OVERSEAS", "MULTI_CITY_WITH_OVERSEAS",
    "REGION_MULTI_PROVINCE",
))
INDUSTRY_TAXONOMY = frozenset(governance_facts.INDUSTRY_TAXONOMY)
KIND_CONTRACTS = {
    "industry": ("company", "industry"),
    "enterprise_nature": ("company", "enterprise_nature"),
    "job_location": ("job", "job_work_location"),
}
PENDING_DISPLAY = {
    "industry": "所属行业待确认",
    "enterprise_nature": "企业性质待确认",
    "job_location": "工作地点待确认",
}
SENSITIVE_KEY_RE = re.compile(
    r"(?:password|passwd|cookie|session|secret|token|smtp|api[_-]?key|authorization|credential)",
    re.IGNORECASE,
)
EVIDENCE_URL_SCHEMES = frozenset(("http", "https"))


def _valid_evidence_url(value) -> bool:
    """Require a dereferenceable, non-sensitive URL for confirmed facts."""
    text = _clean(value)
    if not text:
        return False
    try:
        parsed = urlparse(text)
    except ValueError:
        return False
    if parsed.scheme.lower() not in EVIDENCE_URL_SCHEMES or not parsed.netloc:
        return False
    try:
        query_keys = (key for key, _ in parse_qsl(parsed.query, keep_blank_values=True))
    except ValueError:
        return False
    return not any(SENSITIVE_KEY_RE.search(key or "") for key in query_keys)


class GovernanceImportRefused(RuntimeError):
    """Raised when an import would violate a governance gate."""


def _clean(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _contains_sensitive_key(value) -> bool:
    if isinstance(value, dict):
        return any((SENSITIVE_KEY_RE.search(str(key or "")) and str(key or "") != "matched_token")
                   or _contains_sensitive_key(item)
                   for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return any(_contains_sensitive_key(item) for item in value)
    return False


def _chunks(values, size=500):
    values = list(values)
    for start in range(0, len(values), size):
        yield values[start:start + size]


def load_payload(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def validate_payload(payload) -> dict:
    errors = []
    metadata = payload.get("metadata") if isinstance(payload, dict) else None
    rows = payload.get("rows") if isinstance(payload, dict) else None
    pending_rows = payload.get("pending_rows") if isinstance(payload, dict) else None
    if not isinstance(metadata, dict) or not isinstance(rows, list) or not isinstance(pending_rows, list):
        return {"ok": False, "errors": ["invalid_payload_shape"], "counts": {}}
    if metadata.get("schema_version") != IMPORT_SCHEMA_VERSION:
        errors.append("invalid_schema_version")
    if metadata.get("source_type") != SOURCE_TYPE:
        errors.append("invalid_source_type")
    expected_counts = metadata.get("counts") or {}
    counts = defaultdict(int)
    identities = {}
    for index, row in enumerate(rows, 1):
        label = f"row={index}"
        if not isinstance(row, dict):
            errors.append(label + ":not_object")
            continue
        kind = _clean(row.get("kind"))
        contract = KIND_CONTRACTS.get(kind)
        if not contract:
            errors.append(label + ":invalid_kind")
            continue
        counts[kind] += 1
        subject_type, field_name = contract
        required = (
            "key", "subject_id", "normalized_value", "display_value", "source_ref",
        )
        missing = [name for name in required if not _clean(row.get(name))]
        if missing:
            errors.append(label + ":missing=" + ",".join(missing))
        if row.get("subject_type") != subject_type or row.get("field_name") != field_name:
            errors.append(label + ":identity_contract_mismatch")
        if row.get("status") != governance_facts.STATUS_CONFIRMED:
            errors.append(label + ":status_not_confirmed")
        if row.get("decision") != governance_facts.STATUS_CONFIRMED:
            errors.append(label + ":decision_not_confirmed")
        if row.get("source_type") != SOURCE_TYPE:
            errors.append(label + ":row_source_type_mismatch")
        evidence = row.get("evidence")
        if not isinstance(evidence, dict):
            errors.append(label + ":evidence_not_object")
        else:
            for name in ("evidence_type", "evidence_text", "result_sha256", "handoff_key"):
                if not _clean(evidence.get(name)):
                    errors.append(label + ":missing_evidence_" + name)
            mode = _clean(evidence.get("provenance_mode")) or "EXTERNAL_URL"
            source_url = _clean(evidence.get("evidence_source_url"))
            if mode == "EXTERNAL_URL":
                if not source_url:
                    errors.append(label + ":missing_evidence_evidence_source_url")
                elif not _valid_evidence_url(source_url):
                    errors.append(label + ":invalid_evidence_source_url")
            for provenance_error in provenance_v2.validate(
                evidence,
                subject_type=subject_type,
                subject_id=_clean(row.get("subject_id")),
                field_name=field_name,
                label=label + ":provenance_v2",
            ):
                errors.append(label + ":" + provenance_error.split(":", 1)[-1])
            if evidence.get("decision") != governance_facts.STATUS_CONFIRMED:
                errors.append(label + ":evidence_decision_not_confirmed")
            if _contains_sensitive_key(evidence):
                errors.append(label + ":sensitive_evidence_key")
        identity = (subject_type, _clean(row.get("subject_id")), field_name)
        if all(identity):
            if identity in identities:
                errors.append(label + f":duplicate_identity_with={identities[identity]}")
            else:
                identities[identity] = index
        if kind == "industry" and _clean(row.get("normalized_value")) not in INDUSTRY_TAXONOMY:
            errors.append(label + ":invalid_industry")
        if kind == "enterprise_nature":
            value = _clean(row.get("normalized_value"))
            if value not in governance_facts.ENTERPRISE_NATURES:
                errors.append(label + ":invalid_enterprise_nature")
        if kind == "job_location" and isinstance(evidence, dict):
            location_type = _clean(evidence.get("location_type"))
            if location_type not in LOCATION_TYPES:
                errors.append(label + ":invalid_location_type")
            for name in ("work_province", "work_city"):
                value = _clean(evidence.get(name))
                if re.search(r"[，、；|｜]", value):
                    errors.append(label + f":invalid_{name}_separator")
            if not _clean(evidence.get("work_province")) and not _clean(evidence.get("work_city")):
                errors.append(label + ":location_without_projection")
    pending_counts = defaultdict(int)
    for index, row in enumerate(pending_rows, 1):
        label = f"pending_row={index}"
        if not isinstance(row, dict):
            errors.append(label + ":not_object")
            continue
        kind = _clean(row.get("kind"))
        contract = KIND_CONTRACTS.get(kind)
        if not contract:
            errors.append(label + ":invalid_kind")
            continue
        pending_counts[kind] += 1
        subject_type, field_name = contract
        if not _clean(row.get("key")) or not _clean(row.get("subject_id")):
            errors.append(label + ":missing_identity")
        if row.get("subject_type") != subject_type or row.get("field_name") != field_name:
            errors.append(label + ":identity_contract_mismatch")
        if _clean(row.get("normalized_value")):
            errors.append(label + ":pending_candidate_value_not_allowed")
        if row.get("display_value") != PENDING_DISPLAY[kind]:
            errors.append(label + ":invalid_pending_display")
        if row.get("status") != governance_facts.STATUS_PENDING:
            errors.append(label + ":invalid_pending_status")
        if row.get("decision") != governance_facts.NEW_UNRESOLVED_FIELD:
            errors.append(label + ":invalid_pending_decision")
        if row.get("source_type") != PENDING_SOURCE_TYPE:
            errors.append(label + ":invalid_pending_source_type")
        evidence = row.get("evidence")
        if (not isinstance(evidence, dict) or not _clean(evidence.get("handoff_key"))
                or evidence.get("candidate_imported") is not False):
            errors.append(label + ":invalid_pending_evidence")
        elif _contains_sensitive_key(evidence):
            errors.append(label + ":sensitive_evidence_key")
        identity = (subject_type, _clean(row.get("subject_id")), field_name)
        if all(identity):
            if identity in identities:
                errors.append(label + f":duplicate_identity_with={identities[identity]}")
            else:
                identities[identity] = "pending:" + str(index)
    for kind in KIND_CONTRACTS:
        if int(expected_counts.get(kind, -1)) != counts[kind]:
            errors.append(f"metadata_count_mismatch:{kind}")
    if int(expected_counts.get("total", -1)) != len(rows):
        errors.append("metadata_count_mismatch:total")
    expected_pending = metadata.get("pending_counts") or {}
    for kind in KIND_CONTRACTS:
        if int(expected_pending.get(kind, -1)) != pending_counts[kind]:
            errors.append(f"metadata_pending_count_mismatch:{kind}")
    if int(expected_pending.get("total", -1)) != len(pending_rows):
        errors.append("metadata_pending_count_mismatch:total")
    return {"ok": not errors, "errors": errors, "counts": dict(counts),
            "total": len(rows), "pending_counts": dict(pending_counts),
            "pending_total": len(pending_rows),
            "duplicate_count": max(0, len(rows) + len(pending_rows) - len(identities))}


def _existing_facts(connection, rows):
    grouped = defaultdict(set)
    for row in rows:
        grouped[(row["subject_type"], row["field_name"])].add(row["subject_id"])
    facts = {}
    for (subject_type, field_name), subject_ids in grouped.items():
        for batch in _chunks(sorted(subject_ids)):
            result = connection.execute(
                "SELECT fact_id,subject_type,subject_id,field_name,normalized_value,"
                "display_value,status,decision,source_type,source_ref,evidence_hash,version "
                "FROM governance_facts WHERE subject_type=? AND field_name=? AND subject_id IN ("
                + ",".join("?" for _ in batch) + ")",
                [subject_type, field_name, *batch],
            ).fetchall()
            for item in result:
                item = dict(item)
                facts[(item["subject_type"], item["subject_id"], item["field_name"])] = item
    return facts


def _existing_subjects(connection, rows):
    companies = sorted({row["subject_id"] for row in rows if row["subject_type"] == "company"})
    jobs = sorted({row["subject_id"] for row in rows if row["subject_type"] == "job"})
    existing = set()
    for batch in _chunks(companies):
        found = connection.execute(
            "SELECT employer_id FROM employer_entities WHERE employer_id IN ("
            + ",".join("?" for _ in batch) + ")", batch).fetchall()
        existing.update(("company", item["employer_id"]) for item in found)
    for batch in _chunks(jobs):
        found = connection.execute(
            "SELECT job_id AS subject_id FROM jobs WHERE job_id IN ("
            + ",".join("?" for _ in batch) + ")", batch).fetchall()
        existing.update(("job", item["subject_id"]) for item in found)
        found = connection.execute(
            "SELECT opening_id AS subject_id FROM job_openings WHERE opening_id IN ("
            + ",".join("?" for _ in batch) + ")", batch).fetchall()
        existing.update(("job", item["subject_id"]) for item in found)
    return existing


def plan_import(connection, payload) -> dict:
    validation = validate_payload(payload)
    rows = payload.get("rows") if isinstance(payload, dict) else []
    pending_rows = payload.get("pending_rows") if isinstance(payload, dict) else []
    all_rows = list(rows) + list(pending_rows)
    summary = {
        kind: {"input": 0, "would_insert": 0, "would_noop": 0,
               "conflict": 0, "missing_subject": 0}
        for kind in KIND_CONTRACTS
    }
    pending_summary = {
        kind: {"input": 0, "would_insert": 0, "would_noop": 0,
               "missing_subject": 0}
        for kind in KIND_CONTRACTS
    }
    if not validation["ok"]:
        return {"ok": False, "mode": "dry-run", "writes": 0,
                "validation": validation, "summary": summary,
                "pending_summary": pending_summary, "errors": validation["errors"],
                "conflicts": [], "plan": []}
    existing_subjects = _existing_subjects(connection, all_rows)
    existing_facts = _existing_facts(connection, all_rows)
    plan = []
    errors = []
    conflicts = []
    for row in rows:
        kind = row["kind"]
        summary[kind]["input"] += 1
        identity = (row["subject_type"], row["subject_id"], row["field_name"])
        if (row["subject_type"], row["subject_id"]) not in existing_subjects:
            summary[kind]["missing_subject"] += 1
            errors.append({"key": row["key"], "reason": "MISSING_SUBJECT"})
            plan.append({"scope": "confirmed", "key": row["key"], "kind": kind,
                         "decision": "REFUSE_MISSING_SUBJECT"})
            continue
        current = existing_facts.get(identity)
        if current and current.get("status") == governance_facts.STATUS_CONFIRMED:
            same = (_clean(current.get("normalized_value")) == _clean(row["normalized_value"])
                    and _clean(current.get("display_value")) == _clean(row["display_value"]))
            if same:
                summary[kind]["would_noop"] += 1
                plan.append({"scope": "confirmed", "key": row["key"], "kind": kind,
                             "decision": governance_facts.REUSE_EXISTING_GOVERNANCE})
            else:
                summary[kind]["conflict"] += 1
                conflict = {
                    "key": row["key"], "kind": kind, "reason": governance_facts.CONFLICT_DETECTED,
                    "existing_value_sha256": hashlib.sha256(
                        _clean(current.get("normalized_value")).encode("utf-8")).hexdigest(),
                    "candidate_value_sha256": hashlib.sha256(
                        _clean(row["normalized_value"]).encode("utf-8")).hexdigest(),
                    "existing_source_type": current.get("source_type") or "",
                }
                conflicts.append(conflict)
                plan.append({"scope": "confirmed", "key": row["key"], "kind": kind,
                             "decision": governance_facts.CONFLICT_DETECTED})
            continue
        summary[kind]["would_insert"] += 1
        plan.append({"scope": "confirmed", "key": row["key"], "kind": kind,
                     "decision": "WOULD_INSERT"})
    for row in pending_rows:
        kind = row["kind"]
        pending_summary[kind]["input"] += 1
        identity = (row["subject_type"], row["subject_id"], row["field_name"])
        if (row["subject_type"], row["subject_id"]) not in existing_subjects:
            pending_summary[kind]["missing_subject"] += 1
            errors.append({"key": row["key"], "reason": "MISSING_PENDING_SUBJECT"})
            plan.append({"scope": "pending", "key": row["key"], "kind": kind,
                         "decision": "REFUSE_MISSING_SUBJECT"})
            continue
        current = existing_facts.get(identity)
        if current and current.get("status") == governance_facts.STATUS_CONFIRMED:
            pending_summary[kind]["would_noop"] += 1
            plan.append({"scope": "pending", "key": row["key"], "kind": kind,
                         "decision": governance_facts.REUSE_EXISTING_GOVERNANCE})
        elif (current and current.get("status") == governance_facts.STATUS_PENDING
              and _clean(current.get("normalized_value")) == ""):
            pending_summary[kind]["would_noop"] += 1
            plan.append({"scope": "pending", "key": row["key"], "kind": kind,
                         "decision": governance_facts.REUSE_EXISTING_GOVERNANCE})
        else:
            pending_summary[kind]["would_insert"] += 1
            plan.append({"scope": "pending", "key": row["key"], "kind": kind,
                         "decision": "WOULD_INSERT_PENDING"})
    ok = not errors and not conflicts
    return {"ok": ok, "mode": "dry-run", "writes": 0, "validation": validation,
            "summary": summary, "pending_summary": pending_summary,
            "errors": errors, "conflicts": conflicts, "plan": plan}


def _evidence_hash(row):
    return governance_facts.evidence_hash(
        row["source_type"], row["source_ref"], row["evidence"])


def apply_import(connection, payload, *, confirmed_at=None) -> dict:
    """Apply a fully accepted plan in one transaction."""
    dry_run = plan_import(connection, payload)
    if not dry_run["ok"]:
        raise GovernanceImportRefused("dry-run import plan did not pass")
    rows_by_key = {
        (scope, row["kind"], row["key"]): row
        for scope, rows in (("confirmed", payload["rows"]), ("pending", payload["pending_rows"]))
        for row in rows
    }
    applicable = [item for item in dry_run["plan"]
                  if item["decision"] in ("WOULD_INSERT", "WOULD_INSERT_PENDING")]
    timestamp = confirmed_at or datetime.now(timezone.utc).isoformat()
    try:
        existing = _existing_facts(
            connection, [rows_by_key[(item["scope"], item["kind"], item["key"])]
                         for item in applicable])
        applied = 0
        for item in applicable:
            row = rows_by_key[(item["scope"], item["kind"], item["key"])]
            identity = (row["subject_type"], row["subject_id"], row["field_name"])
            current = existing.get(identity)
            fact_id = (current or {}).get("fact_id") or governance_facts.stable_fact_id(*identity)
            ev_hash = _evidence_hash(row)
            version = int((current or {}).get("version") or 0) + 1
            evidence = dict(row["evidence"])
            evidence.update({
                "confirmed_at" if item["scope"] == "confirmed" else "recorded_at": timestamp,
                "fact_version": version,
                "provenance_version": IMPORT_RULE_VERSION,
            })
            evidence_json = json.dumps(evidence, ensure_ascii=False, sort_keys=True)
            connection.execute(
                """INSERT INTO governance_facts(
                    fact_id,subject_type,subject_id,field_name,normalized_value,display_value,status,
                    decision,source_type,source_ref,evidence_hash,evidence_json,rule_version,version,
                    last_verified_at,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(subject_type,subject_id,field_name) DO UPDATE SET
                     normalized_value=excluded.normalized_value,
                     display_value=excluded.display_value,status=excluded.status,
                     decision=excluded.decision,source_type=excluded.source_type,
                     source_ref=excluded.source_ref,evidence_hash=excluded.evidence_hash,
                     evidence_json=excluded.evidence_json,rule_version=excluded.rule_version,
                     version=excluded.version,last_verified_at=excluded.last_verified_at,
                     updated_at=excluded.updated_at""",
                (fact_id, *identity, row["normalized_value"], row["display_value"],
                 row["status"], row["decision"], row["source_type"],
                 row["source_ref"], ev_hash, evidence_json,
                 IMPORT_RULE_VERSION, version, timestamp, timestamp, timestamp),
            )
            evidence_id = "gfe_" + hashlib.sha256(
                (fact_id + "\x1f" + ev_hash).encode("utf-8")).hexdigest()[:24]
            connection.execute(
                """INSERT INTO governance_fact_evidence(
                    evidence_id,fact_id,evidence_hash,source_type,source_ref,evidence_json,
                    material_change,captured_at)
                   VALUES(?,?,?,?,?,?,?,?)
                   ON CONFLICT(fact_id,evidence_hash) DO NOTHING""",
                (evidence_id, fact_id, ev_hash, row["source_type"], row["source_ref"], evidence_json,
                 bool(current), timestamp),
            )
            if item["scope"] == "confirmed":
                connection.execute(
                    "UPDATE governance_review_queue SET status='RESOLVED',updated_at=? "
                    "WHERE subject_type=? AND subject_id=? AND field_name=? AND status='OPEN'",
                    (timestamp, *identity),
                )
            else:
                review_id = "gr_" + hashlib.sha256(("\x1f".join(
                    (*identity, governance_facts.NEW_UNRESOLVED_FIELD))).encode("utf-8")).hexdigest()[:24]
                connection.execute(
                    """INSERT INTO governance_review_queue(
                        review_id,subject_type,subject_id,field_name,reason,payload_json,
                        status,created_at,updated_at)
                       VALUES(?,?,?,?,?,?,'OPEN',?,?)
                       ON CONFLICT(subject_type,subject_id,field_name,reason,status)
                       DO UPDATE SET payload_json=excluded.payload_json,updated_at=excluded.updated_at""",
                    (review_id, *identity, governance_facts.NEW_UNRESOLVED_FIELD,
                     json.dumps({"value": "", "sourceRef": row["source_ref"]}, ensure_ascii=False),
                     timestamp, timestamp),
                )
            applied += 1
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    return {"ok": True, "mode": "apply", "writes": applied,
            "noop": len(dry_run["plan"]) - applied, "summary": dry_run["summary"],
            "pending_summary": dry_run["pending_summary"],
            "confirmed_at": timestamp}


def verify_applied(connection, payload) -> dict:
    rows = payload["rows"] + payload["pending_rows"]
    facts = _existing_facts(connection, rows)
    missing = []
    mismatched = []
    for row in rows:
        identity = (row["subject_type"], row["subject_id"], row["field_name"])
        fact = facts.get(identity)
        if not fact:
            missing.append(row["key"])
        elif (fact.get("status") != row["status"]
              or _clean(fact.get("normalized_value")) != _clean(row["normalized_value"])
              or _clean(fact.get("display_value")) != _clean(row["display_value"])):
            mismatched.append(row["key"])
    return {"ok": not missing and not mismatched, "verified": len(rows) - len(missing) - len(mismatched),
            "missing": missing[:100], "mismatched": mismatched[:100]}
