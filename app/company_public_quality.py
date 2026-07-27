# -*- coding: utf-8 -*-
"""Auditable public-quality rules for canonical employer entities.

The module intentionally keeps company identity separate from display quality.
It never derives a company location from job locations and never rewrites an
``employer_id`` or source record.
"""

from __future__ import annotations

import collections
import hashlib
import json
import re
import unicodedata


RULE_VERSION = "company-public-v2"
PUBLIC_READY = "PUBLIC_READY"
QUALITY_STATUSES = (
    PUBLIC_READY,
    "NAME_PENDING",
    "LOCATION_PENDING",
    "NAME_AND_LOCATION_PENDING",
    "INVALID_PLACEHOLDER",
    "IDENTITY_CONFLICT",
    "DISABLED",
)

_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.I,
)
_INTERNAL_KEY_RE = re.compile(r"^(?:co|emp|company|entity)_[0-9a-f]{12,}$", re.I)
_HASH_RE = re.compile(r"^(?:[0-9a-f]{32,128}|(?:sha1|sha256|md5):[0-9a-f]+)$", re.I)
_URL_RE = re.compile(r"(?:https?://|www\.)", re.I)
_STRAY_PREFIX_RE = re.compile(r"^[!#%*'\";.\-]")
_ROW_INDEX_PREFIX_RE = re.compile(r"^[0-9][\u3400-\u9fff]")
_COHORT_ONLY_RE = re.compile(
    r"^(?:\d{2}届)(?:\s*[,，、/;；]\s*\d{2}届)*$",
    re.I,
)
_RECRUITMENT_LABEL_RE = re.compile(
    r"^(?:[（(].*(?:届|可投).*[）)]|.*(?:急招|校招专项|春节联欢晚会))$",
    re.I,
)
_INVALID_NAME_REASONS = {
    "NAME_INTERNAL_ID", "NAME_UUID", "NAME_DOLLAR_PREFIX",
    "NAME_PLACEHOLDER", "NAME_EMPTY", "NAME_STRAY_PREFIX",
    "NAME_ROW_INDEX_PREFIX", "NAME_COHORT_PLACEHOLDER",
    "NAME_RECRUITMENT_LABEL",
}
_PLACEHOLDERS = {
    "未知", "未知公司", "未命名", "未命名公司", "企业未公开", "公司未公开",
    "未公开", "待确认", "待补充", "暂无", "无", "n/a", "na", "null", "none",
    "unknown", "unnamed", "company", "test company", "demo company", "测试公司",
    "示例公司",
}
_LOCATION_PLACEHOLDERS = {
    "未知", "未公开", "待确认", "待补充", "暂无", "无", "n/a", "na", "null",
    "none", "unknown", "全国", "远程", "remote", "全国/远程", "远程/全国",
}


def normalize_text(value):
    return re.sub(r"\s+", " ", unicodedata.normalize(
        "NFKC", str(value if value is not None else ""))).strip()


def normalize_name_key(value):
    return re.sub(r"[\s（）()·•\-—_]+", "", normalize_text(value)).casefold()


def _technical_name_reasons(value, employer_id=""):
    text = normalize_text(value)
    folded = text.casefold()
    reasons = []
    if not text:
        return ["NAME_EMPTY"]
    if text.startswith("$"):
        reasons.append("NAME_DOLLAR_PREFIX")
    candidate = text[1:] if text.startswith("$") else text
    if _UUID_RE.fullmatch(candidate):
        reasons.append("NAME_UUID")
    if (candidate == normalize_text(employer_id)
            or _INTERNAL_KEY_RE.fullmatch(candidate)):
        reasons.append("NAME_INTERNAL_ID")
    if _HASH_RE.fullmatch(candidate):
        reasons.append("NAME_INTERNAL_ID")
    if folded in _PLACEHOLDERS:
        reasons.append("NAME_PLACEHOLDER")
    if _URL_RE.search(text):
        reasons.append("NAME_URL")
        reasons.append("NAME_INTERNAL_ID")
    if "@" in text:
        reasons.append("NAME_EMAIL")
        reasons.append("NAME_INTERNAL_ID")
    if _STRAY_PREFIX_RE.search(candidate):
        reasons.append("NAME_STRAY_PREFIX")
    if _ROW_INDEX_PREFIX_RE.search(candidate):
        reasons.append("NAME_ROW_INDEX_PREFIX")
    if _COHORT_ONLY_RE.fullmatch(candidate):
        reasons.append("NAME_COHORT_PLACEHOLDER")
    if _RECRUITMENT_LABEL_RE.fullmatch(candidate):
        reasons.append("NAME_RECRUITMENT_LABEL")
    # A one-character numeric token is an upstream placeholder. Longer numeric
    # brands (for example 4399) remain eligible when source evidence supports it.
    if candidate.isdigit() and len(candidate) == 1:
        reasons.append("NAME_PLACEHOLDER")
    return sorted(set(reasons))


def natural_display_name(value, employer_id="", supported_names=()):
    """Return a safe display name and final name reasons.

    One leading ``$`` may be removed only when the remainder is a natural name
    and is supported by source-derived names. UUIDs and internal identifiers are
    never converted into public names.
    """
    original = normalize_text(value)
    technical = _technical_name_reasons(original, employer_id)
    candidate = original[1:] if original.startswith("$") else original
    blocking = set(technical) - {"NAME_DOLLAR_PREFIX"}
    supported_keys = {
        normalize_name_key(str(item)[1:] if normalize_text(item).startswith("$") else item)
        for item in supported_names if normalize_text(item)
    }
    if not blocking and candidate:
        if supported_keys and normalize_name_key(candidate) not in supported_keys:
            blocking.add("NAME_UNSUPPORTED")
        if not supported_keys:
            blocking.add("NAME_UNSUPPORTED")
    if blocking:
        return original, sorted(blocking | ({"NAME_DOLLAR_PREFIX"} if original.startswith("$") else set())), False
    return candidate, [], True


def assess_location(entity, stored_evidence=None):
    """Assess explicit corporate-location facts only.

    Job work locations, nationwide recruitment scope and remote-work markers are
    deliberately excluded. A location is public-ready only when an explicit
    headquarters/registered-office review record is marked verified.
    """
    evidence = stored_evidence if isinstance(stored_evidence, dict) else {}
    location_evidence = evidence.get("location") if isinstance(evidence.get("location"), dict) else {}
    values = [normalize_text(entity.get(key)) for key in ("country", "province", "city")]
    explicit = [value for value in values if value]
    reasons = []
    if not explicit:
        reasons.append("LOCATION_EMPTY")
    if any(value.casefold() in _LOCATION_PLACEHOLDERS for value in explicit):
        reasons.append("LOCATION_PLACEHOLDER")
    if any(_UUID_RE.fullmatch(value) or _HASH_RE.fullmatch(value)
           or _INTERNAL_KEY_RE.fullmatch(value) for value in explicit):
        reasons.append("LOCATION_PLACEHOLDER")
    verified = bool(location_evidence.get("verified"))
    kind = normalize_text(location_evidence.get("kind")).upper()
    source = normalize_text(location_evidence.get("source"))
    reviewed_value = normalize_text(location_evidence.get("value"))
    if kind not in ("HEADQUARTERS", "REGISTERED_OFFICE") or not source or not reviewed_value:
        verified = False
    if evidence.get("locationConflict"):
        reasons.append("LOCATION_CONFLICT")
        verified = False
    if not verified:
        reasons.append("LOCATION_UNVERIFIED")
    return not reasons, sorted(set(reasons))


def assess_entity(entity, supported_names=(), normalized_conflict=False):
    before_evidence = entity.get("public_quality_evidence")
    try:
        stored_evidence = (json.loads(before_evidence or "{}")
                           if isinstance(before_evidence, str) else dict(before_evidence or {}))
    except (TypeError, ValueError):
        stored_evidence = {}
    display_name, name_reasons, name_ready = natural_display_name(
        entity.get("canonical_name"), entity.get("employer_id"), supported_names)
    location_ready, location_reasons = assess_location(entity, stored_evidence)
    reasons = sorted(set(name_reasons + location_reasons))
    if normalize_text(entity.get("employer_status")).upper() != "ACTIVE":
        status = "DISABLED"
    elif normalized_conflict:
        status = "IDENTITY_CONFLICT"
        reasons = sorted(set(reasons + ["IDENTITY_CONFLICT"]))
    elif any(reason in _INVALID_NAME_REASONS for reason in name_reasons):
        status = "INVALID_PLACEHOLDER"
    elif name_ready and location_ready:
        status = PUBLIC_READY
    elif name_ready:
        status = "LOCATION_PENDING"
    elif location_ready:
        status = "NAME_PENDING"
    else:
        status = "NAME_AND_LOCATION_PENDING"
    evidence = dict(stored_evidence)
    prior_name_evidence = (evidence.get("name")
                           if isinstance(evidence.get("name"), dict) else {})
    evidence.update({
        "name": {
            "sourceNameCount": len({
                normalize_name_key(normalize_text(value)[1:]
                                   if normalize_text(value).startswith("$") else value)
                for value in supported_names if normalize_text(value)
            }),
            "repairedDollarPrefix": bool(
                prior_name_evidence.get("repairedDollarPrefix")
                or (normalize_text(entity.get("canonical_name")).startswith("$")
                    and display_name != normalize_text(entity.get("canonical_name")))),
        },
        "locationPolicy": "explicit_verified_headquarters_or_registered_office",
    })
    return {
        "employer_id": entity.get("employer_id"),
        "before_name": normalize_text(entity.get("canonical_name")),
        "display_name": display_name,
        "name_ready": name_ready,
        "location_ready": location_ready,
        "status": status,
        "reasons": reasons,
        "rule_version": RULE_VERSION,
        "evidence": evidence,
    }


def _rows(connection, sql, params=()):
    return [dict(row) for row in connection.execute(sql, params).fetchall()]


def build_evidence(connection):
    names = collections.defaultdict(set)
    for table, id_column, name_column in (
        ("employer_aliases", "employer_id", "alias_name"),
        ("company_source_assets", "company_id", "company_name"),
        ("company_source_registry", "company_id", "company_name"),
        ("company_source_evidence", "company_id", "company_name"),
    ):
        for row in _rows(connection, f"SELECT {id_column} employer_id,{name_column} name FROM {table}"):
            if normalize_text(row.get("name")):
                names[row["employer_id"]].add(normalize_text(row["name"]))
    # Raw source facts are evidence only. They are never rewritten by backfill.
    for table in ("job_source_records", "source_company_leads"):
        for row in _rows(connection, f"SELECT company_key(company) employer_id,company name FROM {table} WHERE TRIM(COALESCE(company,''))<>''"):
            names[row["employer_id"]].add(normalize_text(row["name"]))
    return names


def assess_all(connection):
    entities = _rows(connection, "SELECT * FROM employer_entities ORDER BY employer_id")
    evidence = build_evidence(connection)
    normalized = collections.defaultdict(list)
    for entity in entities:
        raw = normalize_text(entity.get("canonical_name"))
        candidate = raw[1:] if raw.startswith("$") else raw
        normalized[normalize_name_key(candidate)].append(entity["employer_id"])
    assessments = []
    for entity in entities:
        raw = normalize_text(entity.get("canonical_name"))
        candidate = raw[1:] if raw.startswith("$") else raw
        conflict = len(normalized[normalize_name_key(candidate)]) > 1
        assessments.append(assess_entity(
            entity, sorted(evidence.get(entity["employer_id"], set())), conflict))
    return entities, assessments


def _audit_id(employer_id, before, after):
    payload = json.dumps([employer_id, before, after, RULE_VERSION],
                         ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "cpqa_" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


def backfill(connection, execute=False, now="", bump_generation=None):
    entities, assessments = assess_all(connection)
    by_id = {row["employer_id"]: row for row in entities}
    changes = []
    task_count = 0
    try:
        if execute:
            connection.execute("BEGIN IMMEDIATE")
        for result in assessments:
            entity = by_id[result["employer_id"]]
            before = {
                "canonical_name": normalize_text(entity.get("canonical_name")),
                "status": entity.get("public_quality_status"),
                "reasons": entity.get("public_quality_reasons"),
                "rule_version": entity.get("public_quality_rule_version"),
                "evidence": entity.get("public_quality_evidence"),
            }
            after = {
                "canonical_name": result["display_name"],
                "status": result["status"],
                "reasons": json.dumps(result["reasons"], ensure_ascii=False, separators=(",", ":")),
                "rule_version": RULE_VERSION,
                "evidence": json.dumps(result["evidence"], ensure_ascii=False,
                                       sort_keys=True, separators=(",", ":")),
            }
            changed = any(str(before.get(key) or "") != str(after.get(key) or "")
                          for key in after)
            if changed:
                changes.append({**result, "before": before, "after": after})
            if execute and changed:
                connection.execute(
                    """UPDATE employer_entities SET canonical_name=?,public_quality_status=?,
                              public_quality_reasons=?,public_quality_rule_version=?,
                              public_quality_evidence=?,public_quality_updated_at=?,updated_at=?
                         WHERE employer_id=?""",
                    (after["canonical_name"], after["status"], after["reasons"],
                     RULE_VERSION, after["evidence"], now, now, result["employer_id"]),
                )
                if before["canonical_name"] != after["canonical_name"]:
                    connection.execute(
                        "UPDATE employer_aliases SET alias_name=? WHERE employer_id=? AND alias_name=?",
                        (after["canonical_name"], result["employer_id"], before["canonical_name"]),
                    )
                    connection.execute(
                        "UPDATE company_source_assets SET company_name=? WHERE company_id=? AND company_name=?",
                        (after["canonical_name"], result["employer_id"], before["canonical_name"]),
                    )
                audit_id = _audit_id(result["employer_id"], before, after)
                connection.execute(
                    """INSERT INTO employer_public_quality_audit(
                           audit_id,employer_id,action,before_json,after_json,reason_codes,
                           rule_version,actor,created_at)
                         VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
                    (audit_id, result["employer_id"],
                     "DOLLAR_PREFIX_REPAIR" if before["canonical_name"] != after["canonical_name"]
                     else "QUALITY_RECALCULATED",
                     json.dumps(before, ensure_ascii=False, sort_keys=True),
                     json.dumps(after, ensure_ascii=False, sort_keys=True),
                     after["reasons"], RULE_VERSION, "company_quality_backfill", now),
                )
            if result["status"] != PUBLIC_READY:
                task_count += 1
                if execute:
                    task_id = "task_" + hashlib.sha256(
                        ("COMPANY_PUBLIC_QUALITY|" + result["employer_id"]).encode("utf-8")
                    ).hexdigest()[:24]
                    connection.execute(
                        """INSERT INTO data_enrichment_queue(
                               task_id,task_type,target_id,priority,status,retry_count,last_error,
                               created_at,updated_at)
                             VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
                        (task_id, "COMPANY_PUBLIC_QUALITY", result["employer_id"],
                         95 if result["status"] in ("INVALID_PLACEHOLDER", "IDENTITY_CONFLICT") else 60,
                         "PENDING", 0, ",".join(result["reasons"]), now, now),
                    )
        if execute:
            if changes and bump_generation:
                bump_generation(connection)
            connection.commit()
    except Exception:
        if execute:
            connection.rollback()
        raise
    counts = collections.Counter(item["status"] for item in assessments)
    reason_counts = collections.Counter(
        reason for item in assessments for reason in item["reasons"])
    return {
        "ruleVersion": RULE_VERSION,
        "executed": bool(execute),
        "canonicalTotal": len(assessments),
        "statusCounts": dict(sorted(counts.items())),
        "reasonCounts": dict(sorted(reason_counts.items())),
        "nameReadyTotal": sum(1 for item in assessments if item["name_ready"]),
        "locationReadyTotal": sum(1 for item in assessments if item["location_ready"]),
        "publicReadyTotal": counts.get(PUBLIC_READY, 0),
        "pendingTaskTotal": task_count,
        "changedTotal": len(changes),
        "repairedDollarPrefixTotal": sum(
            1 for item in changes if item["before"]["canonical_name"] != item["after"]["canonical_name"]),
        "changes": changes,
        "assessments": assessments,
    }
