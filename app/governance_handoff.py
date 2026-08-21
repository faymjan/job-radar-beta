"""Safe GPT governance handoff collection and result validation.

This module is intentionally side-effect free by default.  It reads an
isolated local catalog snapshot, removes facts that are already confirmed or
deterministically resolvable, and emits bounded, auditable row dictionaries
for the spreadsheet builder.  Production connections and secrets are never
accepted by the CLI.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

try:
    from company_organization_contract import ENTERPRISE_NATURES
    from governance_facts import (
        MATERIAL_EVIDENCE_CHANGED,
        STATUS_CONFIRMED,
        STATUS_CONFLICT,
        STATUS_PENDING,
        STATUS_UNRESOLVED,
        normalize_industry,
        normalize_location,
    )
    from location_terms import LOCATION_GROUPS
except ImportError:  # pragma: no cover - supports direct package imports
    from .company_organization_contract import ENTERPRISE_NATURES
    from .governance_facts import (
        MATERIAL_EVIDENCE_CHANGED,
        STATUS_CONFIRMED,
        STATUS_CONFLICT,
        STATUS_PENDING,
        STATUS_UNRESOLVED,
        normalize_industry,
        normalize_location,
    )
    from .location_terms import LOCATION_GROUPS


HANDOFF_VERSION = "gpt-handoff-v1"
REVIEW_STATUSES = frozenset((STATUS_PENDING, STATUS_CONFLICT, STATUS_UNRESOLVED))
SENSITIVE_KEY_RE = re.compile(
    r"(?:password|passwd|cookie|session|secret|token|smtp|api[_-]?key|authorization|credential)",
    re.IGNORECASE,
)
INDUSTRY_TAXONOMY = (
    "互联网/软件", "人工智能", "金融/银行", "教育", "医药/医疗", "制造业",
    "能源/化工", "汽车/交通", "零售/消费", "房地产/建筑", "传媒/游戏",
    "专业服务", "科研/公共服务", "其他",
)
ENTERPRISE_NATURE_TAXONOMY = tuple(ENTERPRISE_NATURES)
LOCATION_AMBIGUITY_RE = re.compile(
    r"(?:全国|各地|区域|详见|面议|base|驻地|多地|就近|任选|多个|待定|以正文|远程优先)",
    re.IGNORECASE,
)
LOCATION_SPLIT_RE = re.compile(r"[,，、;；/|｜]+")
LOCATION_CITY_NAMES = frozenset(city for _, cities in LOCATION_GROUPS for city in cities)

# Only mappings whose source label has a stable ownership meaning are treated
# as deterministic reuse.  Unknown entity types remain in the GPT queue.
LEGACY_ENTITY_NATURE_MAP = {
    "CENTRAL_SOE": "央企",
    "LOCAL_SOE": "地方国企",
    "PRIVATE_COMPANY": "民营企业",
}


def _clean(value) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(value or ""))).strip()


def _safe_url(value) -> str:
    """Remove credential/session-like query parameters before handoff."""
    value = _clean(value)
    if not value or not re.match(r"^https?://", value, re.IGNORECASE):
        return value
    try:
        parsed = urlsplit(value)
        query = [
            (key, item) for key, item in parse_qsl(parsed.query, keep_blank_values=True)
            if not SENSITIVE_KEY_RE.search(key)
        ]
        return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(query), ""))
    except ValueError:
        return re.sub(r"[?&](?:sessionid|token|sourceToken|xsec_token|api[_-]?key)=[^&#;]*", "", value, flags=re.IGNORECASE)


def _json(value, fallback):
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value or "")
    except (TypeError, ValueError):
        return fallback


def _json_text(value, fallback=None):
    return json.dumps(value if value is not None else (fallback or {}), ensure_ascii=False, sort_keys=True)


def _table_exists(connection, name: str) -> bool:
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return bool(row)


def _columns(connection, table: str) -> set[str]:
    if not _table_exists(connection, table):
        return set()
    return {str(row[1]) for row in connection.execute("PRAGMA table_info(" + table + ")")}


def _rows(connection, table: str, columns: tuple[str, ...], where="", params=()):
    available = _columns(connection, table)
    if not available:
        return []
    selected = [column for column in columns if column in available]
    if not selected:
        return []
    sql = "SELECT " + ",".join(selected) + " FROM " + table
    if where:
        sql += " " + where
    return [dict(row) for row in connection.execute(sql, params).fetchall()]


def _source_values(connection, employer_id: str) -> list[str]:
    values = []
    for row in _rows(connection, "company_source_evidence", ("company_id", "evidence_url"),
                     "WHERE company_id=? ORDER BY evidence_url", (employer_id,)):
        value = _safe_url(row.get("evidence_url"))
        if value and value not in values:
            values.append(value)
    for row in _rows(connection, "company_source_registry", ("company_id", "careers_url"),
                     "WHERE company_id=? ORDER BY careers_url", (employer_id,)):
        value = _safe_url(row.get("careers_url"))
        if value and value not in values:
            values.append(value)
    return values[:20]


def _aliases(connection, employer_id: str) -> list[str]:
    values = []
    for row in _rows(connection, "employer_aliases", ("alias_name", "mapping_status"),
                     "WHERE employer_id=? ORDER BY alias_name", (employer_id,)):
        value = _clean(row.get("alias_name"))
        if value and value not in values and str(row.get("mapping_status") or "").upper() != "REJECTED":
            values.append(value)
    return values[:30]


def _company_summary(connection, employer_id: str) -> str:
    rows = _rows(connection, "company_public_summaries", ("company_key", "summary_text"),
                 "WHERE company_key=? ORDER BY generated_at DESC LIMIT 1", (employer_id,))
    return _clean(rows[0].get("summary_text")) if rows else ""


def _fact_map(connection) -> dict[tuple[str, str, str], dict]:
    if not _table_exists(connection, "governance_facts"):
        return {}
    rows = _rows(connection, "governance_facts", (
        "subject_type", "subject_id", "field_name", "normalized_value", "display_value",
        "status", "decision", "source_type", "source_ref", "evidence_hash", "evidence_json",
        "version", "updated_at",
    ), "ORDER BY subject_type,subject_id,field_name,version DESC")
    facts = {}
    for row in rows:
        key = (str(row.get("subject_type") or ""), str(row.get("subject_id") or ""),
               str(row.get("field_name") or ""))
        facts.setdefault(key, row)
    return facts


def _fact(facts, subject_type, subject_id, field_name):
    return facts.get((subject_type, str(subject_id or ""), field_name))


def stable_job_backfill_key(job_id: str, *, opening_id: str = "", parent_job_id: str = "") -> str:
    """Stable key independent of spreadsheet row order."""
    raw = "\x1f".join((_clean(opening_id), _clean(job_id), _clean(parent_job_id)))
    return "job_" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _is_sensitive_key(key) -> bool:
    return bool(SENSITIVE_KEY_RE.search(str(key or "")))


def contains_sensitive_fields(value) -> bool:
    if isinstance(value, dict):
        return any(_is_sensitive_key(key) or contains_sensitive_fields(item)
                   for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return any(contains_sensitive_fields(item) for item in value)
    return False


def _legacy_industry(value: str) -> tuple[str, bool]:
    raw = _clean(value)
    if not raw:
        return "", False
    normalized = normalize_industry(raw)
    return normalized, normalized in INDUSTRY_TAXONOMY


def _legacy_nature(entity_type: str, ownership_type: str) -> tuple[str, bool]:
    raw = _clean(ownership_type)
    if raw in ENTERPRISE_NATURE_TAXONOMY:
        return raw, True
    mapped = LEGACY_ENTITY_NATURE_MAP.get(_clean(entity_type).upper(), "")
    return mapped, bool(mapped)


def _industry_row(connection, entity, facts, counters):
    employer_id = _clean(entity.get("employer_id"))
    fact = _fact(facts, "company", employer_id, "industry")
    if fact and str(fact.get("status") or "").upper() == STATUS_CONFIRMED:
        counters["industry_reused_existing"] += 1
        return None
    normalized, deterministic = _legacy_industry(entity.get("industry"))
    if not fact and deterministic:
        counters["industry_reused_existing"] += 1
        return None
    status = str((fact or {}).get("status") or STATUS_UNRESOLVED).upper()
    if status not in REVIEW_STATUSES:
        status = STATUS_UNRESOLVED
    evidence = {
        "legacy_industry": _clean(entity.get("industry")),
        "industry_basis": "legacy_employer_entities",
        "fact_version": (fact or {}).get("version"),
        "fact_evidence_hash": (fact or {}).get("evidence_hash"),
        "public_quality_evidence": _json(entity.get("public_quality_evidence"), {}),
    }
    counters["industry_review_required"] += 1
    return {
        "canonical_employer_id": employer_id,
        "company_name": _clean(entity.get("canonical_name")),
        "aliases": "; ".join(_aliases(connection, employer_id)),
        "recruitment_organizations": "",
        "current_industry": normalized or _clean(entity.get("industry")),
        "industry_status": status,
        "company_description": _company_summary(connection, employer_id),
        "existing_evidence": _json_text(evidence),
        "source_urls_or_clues": "; ".join(_source_values(connection, employer_id)),
        "official_site_clue": _safe_url(entity.get("official_domain")),
        "conflict_reason": _clean((fact or {}).get("decision")) or "NO_CONFIRMED_INDUSTRY_FACT",
        "requested_decision": "选择一个允许的行业 taxonomy 值，并提供可核验 evidence",
        "allowed_industry_taxonomy": " | ".join(INDUSTRY_TAXONOMY),
    }


def _enterprise_row(connection, entity, facts, counters):
    employer_id = _clean(entity.get("employer_id"))
    fact = _fact(facts, "company", employer_id, "enterprise_nature")
    if fact and str(fact.get("status") or "").upper() == STATUS_CONFIRMED:
        counters["enterprise_reused_existing"] += 1
        return None
    normalized, deterministic = _legacy_nature(entity.get("entity_type"), entity.get("ownership_type"))
    if not fact and deterministic:
        counters["enterprise_reused_existing"] += 1
        return None
    status = str((fact or {}).get("status") or STATUS_UNRESOLVED).upper()
    if status not in REVIEW_STATUSES:
        status = STATUS_UNRESOLVED
    evidence = {
        "legacy_entity_type": _clean(entity.get("entity_type")),
        "legacy_ownership_type": _clean(entity.get("ownership_type")),
        "parent_employer_id": _clean(entity.get("parent_employer_id")),
        "fact_version": (fact or {}).get("version"),
        "fact_evidence_hash": (fact or {}).get("evidence_hash"),
        "public_quality_evidence": _json(entity.get("public_quality_evidence"), {}),
    }
    counters["enterprise_review_required"] += 1
    return {
        "canonical_employer_id": employer_id,
        "company_name": _clean(entity.get("canonical_name")),
        "group_entity": _clean(entity.get("parent_employer_id")),
        "legal_entity_clues": _clean(entity.get("entity_type")),
        "current_enterprise_nature": normalized or _clean(entity.get("ownership_type")),
        "enterprise_nature_status": status,
        "existing_ownership_evidence": _json_text(evidence),
        "existing_source_evidence": _json_text({"official_domain": _safe_url(entity.get("official_domain"))}),
        "source_urls_or_clues": "; ".join(_source_values(connection, employer_id)),
        "conflict_reason": _clean((fact or {}).get("decision")) or "NO_CONFIRMED_ENTERPRISE_NATURE_FACT",
        "requested_decision": "选择一个允许的企业性质值，并提供 legal/entity evidence",
        "allowed_enterprise_nature_values": " | ".join(ENTERPRISE_NATURE_TAXONOMY),
    }


def _location_resolution(raw: str) -> tuple[str, str, str]:
    """Return (status, province, city) without guessing ambiguous locations."""
    value = _clean(raw)
    if not value or LOCATION_AMBIGUITY_RE.search(value):
        return STATUS_UNRESOLVED, "", ""
    parts = [part for part in LOCATION_SPLIT_RE.split(value) if _clean(part)]
    if len(parts) != 1:
        return STATUS_UNRESOLVED, "", ""
    part = _clean(parts[0])
    matches = []
    for province, cities in LOCATION_GROUPS:
        aliases = {province}
        for alias in (province.removesuffix("省"), province.removesuffix("市"),
                      province.removesuffix("自治区")):
            if alias and alias not in LOCATION_CITY_NAMES:
                aliases.add(alias)
        if part == province:
            matches.append((province, cities[0] if len(cities) == 1 else ""))
            continue
        if part in aliases:
            if (province, "") not in matches:
                matches.append((province, ""))
        for city in cities:
            if part in (city, city + "市", city + "地区"):
                if (province, city) not in matches:
                    matches.append((province, city))
    if len(matches) == 1:
        province, city = matches[0]
        return STATUS_CONFIRMED, province, city
    return STATUS_UNRESOLVED, "", ""


def _job_source_urls(connection, job_id: str, apply_url: str, notice_url: str) -> list[str]:
    values = []
    for value in (apply_url, notice_url):
        value = _safe_url(value)
        if value and value not in values:
            values.append(value)
    for row in _rows(connection, "job_enrichments", ("job_id", "source_url"),
                     "WHERE job_id=? ORDER BY fetched_at DESC LIMIT 5", (job_id,)):
        value = _clean(row.get("source_url"))
        if value and value not in values:
            values.append(value)
    return values[:10]


def _job_rows(connection, facts, counters):
    employers = {
        _clean(row.get("canonical_name")): row
        for row in _rows(connection, "employer_entities", (
            "employer_id", "canonical_name", "company_location", "company_location_type",
        )) if _clean(row.get("canonical_name"))
    }
    jobs = _rows(connection, "jobs", (
        "job_id", "company", "position", "location", "requirements", "apply_url",
        "notice_url", "sources", "canonical_url", "last_change_at", "first_seen_at",
    ), "ORDER BY job_id")
    openings = _rows(connection, "job_openings", (
        "opening_id", "parent_job_id", "company", "position", "location", "requirements",
        "apply_url", "review_status", "evidence",
    ), "WHERE review_status IN ('structured','verified') ORDER BY opening_id")
    job_by_id = {str(row.get("job_id")): row for row in jobs}
    rows = []
    for source in jobs + openings:
        opening_id = _clean(source.get("opening_id"))
        job_id = _clean(source.get("job_id") or source.get("parent_job_id"))
        parent_job_id = _clean(source.get("parent_job_id"))
        if not job_id:
            continue
        fact_subject = opening_id or job_id
        fact = _fact(facts, "job", fact_subject, "job_work_location")
        if fact and str(fact.get("status") or "").upper() == STATUS_CONFIRMED:
            counters["job_location_reused_existing"] += 1
            continue
        raw_location = _clean(source.get("location"))
        status, province, city = _location_resolution(raw_location)
        if not fact and status == STATUS_CONFIRMED:
            counters["job_location_deterministic_resolved"] += 1
            continue
        if status == STATUS_CONFIRMED and fact and str(fact.get("status") or "").upper() not in (STATUS_CONFLICT, STATUS_UNRESOLVED, STATUS_PENDING):
            counters["job_location_deterministic_resolved"] += 1
            continue
        parent = job_by_id.get(parent_job_id or job_id, {})
        company_name = _clean(source.get("company") or parent.get("company"))
        employer = employers.get(company_name, {})
        body_clues = _clean(source.get("requirements") or parent.get("requirements"))
        if len(body_clues) > 2000:
            body_clues = body_clues[:2000] + "..."
        evidence = {
            "raw_location": raw_location,
            "opening_evidence": _json(source.get("evidence"), {}),
            "job_id": job_id,
            "opening_id": opening_id,
            "fact_version": (fact or {}).get("version"),
            "fact_evidence_hash": (fact or {}).get("evidence_hash"),
        }
        counters["job_location_review_required"] += 1
        rows.append({
            "stable_job_backfill_key": stable_job_backfill_key(job_id, opening_id=opening_id, parent_job_id=parent_job_id),
            "job_title": _clean(source.get("position") or parent.get("position")),
            "company_name": company_name,
            "raw_location": raw_location,
            "recruitment_page_location": raw_location,
            "body_location_clues": body_clues,
            "current_province": province,
            "current_city": city,
            "location_status": str((fact or {}).get("status") or status).upper(),
            "company_hq_location_if_known": _clean(employer.get("company_location")),
            "company_registered_location_if_known": "",
            "source_evidence": _json_text(evidence),
            "source_urls_or_clues": "; ".join(_job_source_urls(
                connection, job_id, source.get("apply_url") or parent.get("apply_url"),
                source.get("notice_url") or parent.get("notice_url"))),
            "conflict_reason": _clean((fact or {}).get("decision")) or "AMBIGUOUS_OR_UNRESOLVED_LOCATION",
            "requested_decision": "确定岗位工作地点 province/city 或明确全国/多地语义，并提供 evidence",
        })
    return rows


def collect_handoff(connection) -> dict:
    """Collect all three bounded handoff sets from a read-only connection."""
    facts = _fact_map(connection)
    counters = defaultdict(int)
    companies = _rows(connection, "employer_entities", (
        "employer_id", "canonical_name", "official_domain", "entity_type", "ownership_type",
        "parent_employer_id", "industry", "public_quality_evidence",
    ), "ORDER BY canonical_name,employer_id")
    industry = []
    enterprise = []
    for entity in companies:
        row = _industry_row(connection, entity, facts, counters)
        if row:
            industry.append(row)
        row = _enterprise_row(connection, entity, facts, counters)
        if row:
            enterprise.append(row)
    locations = _job_rows(connection, facts, counters)
    return {
        "metadata": {
            "handoff_version": HANDOFF_VERSION,
            "fact_layer_available": bool(facts),
            "source_connection": "isolated local SQLite snapshot",
            "industry_taxonomy": list(INDUSTRY_TAXONOMY),
            "enterprise_nature_taxonomy": list(ENTERPRISE_NATURE_TAXONOMY),
            "counts": {
                "industry_reused_existing": counters["industry_reused_existing"],
                "industry_review_required": counters["industry_review_required"],
                "enterprise_reused_existing": counters["enterprise_reused_existing"],
                "enterprise_review_required": counters["enterprise_review_required"],
                "job_location_deterministic_resolved": counters["job_location_deterministic_resolved"],
                "job_location_reused_existing": counters["job_location_reused_existing"],
                "job_location_review_required": counters["job_location_review_required"],
            },
        },
        "industry": industry,
        "enterprise_nature": enterprise,
        "job_location": locations,
    }


KIND_FIELDS = {
    "industry": (
        "canonical_employer_id", "company_name", "industry_decision",
        "evidence", "evidence_urls",
    ),
    "enterprise_nature": (
        "canonical_employer_id", "company_name", "enterprise_nature_decision",
        "evidence", "evidence_urls",
    ),
    "job_location": (
        "stable_job_backfill_key", "job_title", "company_name", "province", "city",
        "location_decision", "evidence", "evidence_urls",
    ),
}


def validate_result_rows(kind: str, rows: list[dict]) -> dict:
    """Validate a GPT result without touching a database."""
    if kind not in KIND_FIELDS:
        return {"ok": False, "errors": ["unknown_kind"], "duplicates": [], "accepted": 0}
    errors = []
    duplicates = []
    seen = {}
    required = KIND_FIELDS[kind]
    for index, row in enumerate(rows or [], 2):
        if not isinstance(row, dict):
            errors.append(f"row={index}:not_object")
            continue
        if contains_sensitive_fields(row):
            errors.append(f"row={index}:sensitive_field")
        missing = [field for field in required if not _clean(row.get(field))]
        if missing:
            errors.append(f"row={index}:missing={','.join(missing)}")
        key = _clean(row.get(required[0]))
        if key and key in seen:
            duplicates.append({"key": key, "rows": [seen[key], index]})
        elif key:
            seen[key] = index
        if kind == "industry" and _clean(row.get("industry_decision")) not in INDUSTRY_TAXONOMY:
            errors.append(f"row={index}:invalid_industry_enum")
        if kind == "enterprise_nature" and _clean(row.get("enterprise_nature_decision")) not in ENTERPRISE_NATURE_TAXONOMY:
            errors.append(f"row={index}:invalid_enterprise_nature_enum")
        if kind == "job_location" and not (_clean(row.get("province")) or _clean(row.get("city"))):
            errors.append(f"row={index}:location_without_province_or_city")
        if not _clean(row.get("evidence")) and not _clean(row.get("evidence_urls")):
            errors.append(f"row={index}:missing_provenance")
    errors.extend(f"duplicate_key={item['key']}" for item in duplicates)
    return {"ok": not errors, "errors": errors, "duplicates": duplicates,
            "accepted": len(rows or []) - len(errors)}


def dry_run_import(kind: str, rows: list[dict], existing: dict | None = None) -> dict:
    """Return a no-write import plan with conflict and reuse decisions."""
    validation = validate_result_rows(kind, rows)
    existing = existing or {}
    key_field = KIND_FIELDS.get(kind, ("",))[0]
    plan = []
    for row in rows or []:
        key = _clean(row.get(key_field))
        if not key or contains_sensitive_fields(row):
            continue
        old = existing.get(key) or {}
        if old.get("status") == STATUS_CONFIRMED and _clean(old.get("evidence_hash")) == _clean(row.get("evidence_hash")):
            decision = "REUSE_EXISTING_GOVERNANCE"
        elif old.get("status") == STATUS_CONFIRMED and old:
            decision = MATERIAL_EVIDENCE_CHANGED
        else:
            decision = "WOULD_APPLY"
        plan.append({"key": key, "decision": decision})
    return {"ok": validation["ok"], "validation": validation, "plan": plan,
            "writes": 0, "mode": "dry-run"}


def write_json_snapshot(db_path: str, output_path: str) -> dict:
    """Read a local SQLite DB read-only and write sanitized JSON for builders."""
    db_path = str(Path(db_path).expanduser().resolve())
    uri = "file:" + db_path.replace("?", "%3F") + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=3)
    connection.row_factory = sqlite3.Row
    try:
        payload = collect_handoff(connection)
    finally:
        connection.close()
    Path(output_path).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def _build_readme(payload, timestamp: str) -> str:
    metadata = payload["metadata"]
    counts = metadata["counts"]
    return f"""JobRadar GPT semantic governance handoff
Generated: {timestamp}
Handoff version: {metadata['handoff_version']}
Source: {metadata['source_connection']}
Fact layer available in source snapshot: {metadata['fact_layer_available']}

Files and purpose
- company-industry-review-{timestamp}.xlsx: unresolved company industry decisions.
- enterprise-nature-review-{timestamp}.xlsx: unresolved or conflicting enterprise nature decisions.
- job-location-review-{timestamp}.xlsx: locations not safely resolved by deterministic normalization.

Input row counts
- industry: {len(payload['industry'])}
- enterprise_nature: {len(payload['enterprise_nature'])}
- job_location: {len(payload['job_location'])}

Reuse and review accounting
INDUSTRY_REUSED_EXISTING={counts['industry_reused_existing']}
INDUSTRY_GPT_REVIEW_REQUIRED={counts['industry_review_required']}
ENTERPRISE_NATURE_REUSED_EXISTING={counts['enterprise_reused_existing']}
ENTERPRISE_NATURE_GPT_REVIEW_REQUIRED={counts['enterprise_review_required']}
JOB_LOCATION_DETERMINISTIC_RESOLVED={counts['job_location_deterministic_resolved']}
JOB_LOCATION_REUSED_EXISTING={counts['job_location_reused_existing']}
JOB_LOCATION_GPT_REVIEW_REQUIRED={counts['job_location_review_required']}

Taxonomy / enum
- Industry: {' | '.join(metadata['industry_taxonomy'])}
- Enterprise nature: {' | '.join(metadata['enterprise_nature_taxonomy'])}
- Location: use a province/city value when unambiguous; retain explicit nationwide or multi-location semantics only when supported by evidence.

GPT may modify only
- Industry: industry_decision, evidence, evidence_urls.
- Enterprise nature: enterprise_nature_decision, evidence, evidence_urls.
- Job location: province, city, location_decision, evidence, evidence_urls.

GPT must not modify
- canonical_employer_id, stable_job_backfill_key, company_name, job_title, raw/source fields,
  current status fields, profile/auth/session fields, role/vip/admin fields, or any secret.
- Do not add credentials, cookies, session IDs, database URLs/passwords, SMTP secrets, or API tokens.

Decision rules
- CONFIRMED facts are reused and are excluded unless MATERIAL_EVIDENCE_CHANGED or CONFLICT_DETECTED is evidenced.
- NEEDS_REVIEW / PENDING_REVIEW / UNRESOLVED rows require a decision plus provenance.
- A row with no auditable evidence or source URL is rejected by the Codex importer.
- Stable backfill keys are mandatory; row number is never an identity.

Expected result schema
- Industry: canonical_employer_id, company_name, industry_decision, evidence, evidence_urls, evidence_hash.
- Enterprise nature: canonical_employer_id, company_name, enterprise_nature_decision, evidence, evidence_urls, evidence_hash.
- Job location: stable_job_backfill_key, job_title, company_name, province, city, location_decision, evidence, evidence_urls, evidence_hash.

Importer behavior
- Codex first performs schema, enum, provenance, duplicate, and conflict validation in dry-run mode.
- No semantic backfill or production deployment is authorized from this handoff alone.
- Final importer must preserve evidence hash/version and append provenance; it must not overwrite unrelated fields.
"""


def build_readme(payload, output_path: str, timestamp: str):
    Path(output_path).write_text(_build_readme(payload, timestamp), encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description="read-only GPT governance handoff collector")
    parser.add_argument("--db", required=True, help="local SQLite snapshot; opened read-only")
    parser.add_argument("--json", required=True, help="sanitized JSON intermediate for spreadsheet builder")
    parser.add_argument("--readme", required=True)
    parser.add_argument("--timestamp", required=True)
    args = parser.parse_args(argv)
    payload = write_json_snapshot(args.db, args.json)
    build_readme(payload, args.readme, args.timestamp)
    print(json.dumps(payload["metadata"]["counts"], ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
