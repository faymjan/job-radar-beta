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

import public_contracts


RULE_VERSION = "company-public-v2"
TIER_RULE_VERSION = "company-tier-v1"
PUBLIC_TIERS = ("A", "B", "C", "Q")
PUBLIC_READY = "PUBLIC_READY"
# ``PUBLIC_READY`` is retained in the persisted ledger for compatibility. It
# is the strict evidence-completeness state, not the ordinary directory gate.
STRICT_GOVERNANCE_READY = PUBLIC_READY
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
_CATEGORY_LABEL_RE = re.compile(
    r"^(?:国有企业|国企|央企|央国企|民营企业|民营|民企|私企|外资企业|外企|外资|"
    r"外商独资企业|外商独资|中外合资|合资企业|合资|股份制企业|股份制|事业单位|上市公司|"
    r"互联网|独角兽|其他企业)(?:[（(][^()（）]{0,60}[）)])?$"
)
_INVALID_NAME_REASONS = {
    "NAME_INTERNAL_ID", "NAME_UUID", "NAME_DOLLAR_PREFIX",
    "NAME_PLACEHOLDER", "NAME_EMPTY", "NAME_STRAY_PREFIX",
    "NAME_ROW_INDEX_PREFIX", "NAME_COHORT_PLACEHOLDER",
    "NAME_RECRUITMENT_LABEL",
    "INVALID_PUBLIC_NAME", "CATEGORY_LABEL_AS_NAME",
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
    if public_contracts.is_internal_identifier_like(candidate):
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
    if _CATEGORY_LABEL_RE.fullmatch(candidate):
        reasons.extend(("INVALID_PUBLIC_NAME", "CATEGORY_LABEL_AS_NAME"))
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
    # Public display intentionally depends on safe identity and resolved
    # subject state. Location, industry, and enterprise-nature evidence remain
    # governance fields and do not block an otherwise valid public directory
    # entry. The SQL catalog predicate additionally requires public business
    # basis (for example a current public job or recruitment region).
    public_display_ready = bool(
        name_ready and not normalized_conflict
        and normalize_text(entity.get("employer_status")).upper() == "ACTIVE"
        and normalize_text(entity.get("mapping_status") or "MAPPED").upper() == "MAPPED"
        and status not in ("INVALID_PLACEHOLDER", "IDENTITY_CONFLICT", "DISABLED")
    )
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
        "public_display_ready": public_display_ready,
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
        # Compatibility field: this is the strict governance ledger count.
        "publicReadyTotal": counts.get(STRICT_GOVERNANCE_READY, 0),
        "strictGovernanceReadyTotal": counts.get(STRICT_GOVERNANCE_READY, 0),
        "publicDisplayReadyTotal": sum(
            1 for item in assessments if item["public_display_ready"]),
        "pendingTaskTotal": task_count,
        "changedTotal": len(changes),
        "repairedDollarPrefixTotal": sum(
            1 for item in changes if item["before"]["canonical_name"] != item["after"]["canonical_name"]),
        "changes": changes,
        "assessments": assessments,
    }


def _json_dump(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        default=str)


def _same_backfill_value(key, left, right):
    if key in ("profile_completeness_score", "source_reliability_score"):
        return float(left or 0) == float(right or 0)
    return str(left or "") == str(right or "")


def _by_id(connection, sql, key="employer_id", params=()):
    return {row[key]: dict(row) for row in connection.execute(sql, params).fetchall()}


def assess_public_tiers(connection):
    """Classify every canonical employer using only stored, traceable evidence."""
    entities, legacy = assess_all(connection)
    legacy_by_id = {item["employer_id"]: item for item in legacy}
    assets = _by_id(connection, "SELECT * FROM company_source_assets", "company_id")
    summaries = _by_id(connection, "SELECT * FROM company_public_summaries", "company_key")
    registry = _by_id(connection, """SELECT company_id,
        COUNT(*) AS source_count,
        SUM(CASE WHEN review_status='verified' THEN 1 ELSE 0 END) AS verified_count,
        SUM(CASE WHEN review_status='verified' AND TRIM(COALESCE(ats_type,''))<>''
                 THEN 1 ELSE 0 END) AS verified_ats_count,
        MAX(verified_at) AS verified_at
      FROM company_source_registry GROUP BY company_id""", "company_id")
    raw_jobs = _by_id(connection, """SELECT company_key(company) AS employer_id,
        COUNT(*) AS job_count,
        SUM(CASE WHEN COALESCE(deadline_status,'UNKNOWN')
                  NOT IN ('EXPIRED','OFFICIAL_CLOSED') THEN 1 ELSE 0 END) AS active_job_count,
        MAX(last_change_at) AS last_change_at
      FROM jobs WHERE TRIM(COALESCE(company,''))<>'' GROUP BY company_key(company)""")
    source_facts = _by_id(connection, """SELECT company_key(company) AS employer_id,
        COUNT(*) AS source_record_count,
        COUNT(DISTINCT NULLIF(TRIM(industry),'')) AS industry_value_count,
        MIN(NULLIF(TRIM(industry),'')) AS deterministic_industry,
        COUNT(DISTINCT NULLIF(TRIM(company_nature),'')) AS nature_value_count,
        MIN(NULLIF(TRIM(company_nature),'')) AS deterministic_nature,
        MAX(last_seen_at) AS last_seen_at
      FROM job_source_records WHERE TRIM(COALESCE(company,''))<>''
      GROUP BY company_key(company)""")
    alias_counts = _by_id(connection, """SELECT employer_id,COUNT(*) AS alias_count
      FROM employer_aliases GROUP BY employer_id""")

    results = []
    for entity in entities:
        employer_id = entity["employer_id"]
        old = legacy_by_id[employer_id]
        asset = assets.get(employer_id, {})
        summary = summaries.get(employer_id, {})
        official = registry.get(employer_id, {})
        jobs = raw_jobs.get(employer_id, {})
        facts = source_facts.get(employer_id, {})
        active_jobs = int(jobs.get("active_job_count") or 0)
        identity_evidence = bool(
            asset.get("identity_status") == "source_backed"
            or int(facts.get("source_record_count") or 0) > 0
            or int(alias_counts.get(employer_id, {}).get("alias_count") or 0) > 0)
        verified_official = bool(
            int(official.get("verified_count") or 0) > 0
            or asset.get("official_source_status") == "verified")
        source_candidate = bool(
            verified_official
            or asset.get("official_source_status") in (
                "ats_candidate", "link_candidate"))
        real_summary = bool(
            normalize_text(summary.get("summary_text"))
            and summary.get("summary_source") != "verified_catalog_facts")
        invalid = old["status"] in (
            "INVALID_PLACEHOLDER", "IDENTITY_CONFLICT", "DISABLED")
        if invalid or not old["name_ready"] or not identity_evidence:
            tier = "Q"
        elif (active_jobs > 0 and old["location_ready"] and real_summary
              and verified_official):
            tier = "A"
        elif active_jobs > 0:
            tier = "B"
        else:
            tier = "C"

        reasons = []
        if tier == "Q":
            if old["status"] == "IDENTITY_CONFLICT":
                reasons.append("CONFIRMED_IDENTITY_CONFLICT")
            if old["status"] == "INVALID_PLACEHOLDER":
                reasons.append("INVALID_OR_TECHNICAL_NAME")
            if old["status"] == "DISABLED":
                reasons.append("ENTITY_DISABLED")
            if not identity_evidence:
                reasons.append("IDENTITY_EVIDENCE_MISSING")
        else:
            reasons.append("IDENTITY_SOURCE_BACKED")
            reasons.append("ACTIVE_RECRUITMENT_EVIDENCE" if active_jobs else "NO_CURRENT_JOB")
            if not old["location_ready"]:
                reasons.append("COMPANY_LOCATION_UNVERIFIED")
            if not real_summary:
                reasons.append("COMPANY_INTRODUCTION_PENDING")
            reasons.append(
                "OFFICIAL_SOURCE_VERIFIED" if verified_official
                else "SOURCE_RECORD_EVIDENCE")

        industry = normalize_text(entity.get("industry"))
        ownership = normalize_text(entity.get("ownership_type"))
        repairs = {}
        if (tier != "Q" and not industry
                and int(facts.get("industry_value_count") or 0) == 1
                and normalize_text(facts.get("deterministic_industry"))):
            repairs["industry"] = normalize_text(facts["deterministic_industry"])
            industry = repairs["industry"]
        if (tier != "Q" and not ownership
                and int(facts.get("nature_value_count") or 0) == 1
                and normalize_text(facts.get("deterministic_nature"))):
            repairs["ownership_type"] = normalize_text(facts["deterministic_nature"])
            ownership = repairs["ownership_type"]

        completeness = (
            (25 if old["name_ready"] else 0)
            + (20 if old["location_ready"] else 0)
            + (20 if real_summary else 0)
            + (10 if industry else 0)
            + (10 if ownership else 0)
            + (10 if source_candidate else 0)
            + (5 if active_jobs else 0)
        )
        if verified_official:
            reliability = 100
        elif source_candidate:
            reliability = 80
        elif identity_evidence:
            reliability = 60
        else:
            reliability = 0
        last_verified = max(filter(None, (
            normalize_text(official.get("verified_at")),
            normalize_text(summary.get("last_verified_at")),
            normalize_text(asset.get("last_seen_at")),
            normalize_text(facts.get("last_seen_at")),
            normalize_text(entity.get("public_quality_updated_at")),
        )), default="")
        evidence = {
            "identity": {
                "status": "SOURCE_BACKED" if identity_evidence else "UNSUPPORTED",
                "sourceRecordCount": int(facts.get("source_record_count") or 0),
                "aliasCount": int(alias_counts.get(employer_id, {}).get("alias_count") or 0),
            },
            "officialSource": {
                "status": "VERIFIED" if verified_official else (
                    "CANDIDATE" if source_candidate else "SOURCE_RECORD_ONLY"),
                "registeredSourceCount": int(official.get("source_count") or 0),
                "verifiedSourceCount": int(official.get("verified_count") or 0),
            },
            "companyLocation": {
                "verified": bool(old["location_ready"]),
                "policy": "headquarters_or_registered_office_only",
            },
            "introduction": {
                "verified": real_summary,
                "source": summary.get("summary_source") or "",
            },
            "jobs": {
                "currentCount": active_jobs,
                "recordCount": int(jobs.get("job_count") or 0),
                "lastChangedAt": normalize_text(jobs.get("last_change_at")),
            },
            "lastVerifiedAt": last_verified,
        }
        results.append({
            "employer_id": employer_id,
            "tier": tier,
            "reasons": sorted(set(reasons)),
            "evidence": evidence,
            "profile_completeness_score": completeness,
            "source_reliability_score": reliability,
            "repairs": repairs,
        })
    return results


def _tier_audit_id(employer_id, action, before, after):
    payload = _json_dump([
        employer_id, action, before, after, TIER_RULE_VERSION])
    return "cpta_" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


def _field_evidence_id(employer_id, field_name, value):
    payload = _json_dump([employer_id, field_name, value, TIER_RULE_VERSION])
    return "cfe_" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


def backfill_public_tiers(connection, execute=False, now="", bump_generation=None):
    """Backfill tiers and deterministic source fields with idempotent lineage."""
    assessments = assess_public_tiers(connection)
    entities = _by_id(connection, "SELECT * FROM employer_entities")
    changes = []
    repair_count = 0
    try:
        if execute:
            connection.execute("BEGIN IMMEDIATE")
        for item in assessments:
            entity = entities[item["employer_id"]]
            before = {
                "public_tier": entity.get("public_tier"),
                "public_tier_reasons": entity.get("public_tier_reasons"),
                "public_tier_evidence": entity.get("public_tier_evidence"),
                "public_tier_rule_version": entity.get("public_tier_rule_version"),
                "profile_completeness_score": entity.get("profile_completeness_score"),
                "source_reliability_score": entity.get("source_reliability_score"),
                "industry": entity.get("industry"),
                "ownership_type": entity.get("ownership_type"),
            }
            after = {
                "public_tier": item["tier"],
                "public_tier_reasons": _json_dump(item["reasons"]),
                "public_tier_evidence": _json_dump(item["evidence"]),
                "public_tier_rule_version": TIER_RULE_VERSION,
                "profile_completeness_score": item["profile_completeness_score"],
                "source_reliability_score": item["source_reliability_score"],
                "industry": item["repairs"].get("industry", entity.get("industry")),
                "ownership_type": item["repairs"].get(
                    "ownership_type", entity.get("ownership_type")),
            }
            changed = any(
                not _same_backfill_value(key, before.get(key), after.get(key))
                for key in after)
            if changed:
                changes.append({**item, "before": before, "after": after})
            repair_count += len(item["repairs"])
            if not execute or not changed:
                continue
            connection.execute("""UPDATE employer_entities SET
                public_tier=?,public_tier_reasons=?,public_tier_evidence=?,
                public_tier_rule_version=?,public_tier_updated_at=?,
                profile_completeness_score=?,source_reliability_score=?,
                industry=?,ownership_type=?,updated_at=? WHERE employer_id=?""",
                (after["public_tier"], after["public_tier_reasons"],
                 after["public_tier_evidence"], TIER_RULE_VERSION, now,
                 after["profile_completeness_score"],
                 after["source_reliability_score"], after["industry"],
                 after["ownership_type"], now, item["employer_id"]))
            audit_id = _tier_audit_id(
                item["employer_id"], "TIER_BACKFILL", before, after)
            connection.execute("""INSERT INTO company_public_tier_audit(
                audit_id,employer_id,action,before_json,after_json,reason_codes,
                rule_version,actor,created_at) VALUES(?,?,?,?,?,?,?,?,?)
                ON CONFLICT DO NOTHING""",
                (audit_id, item["employer_id"], "TIER_BACKFILL",
                 _json_dump(before), _json_dump(after),
                 _json_dump(item["reasons"]), TIER_RULE_VERSION,
                 "company_tier_backfill", now))
            for field_name, value in item["repairs"].items():
                evidence_id = _field_evidence_id(
                    item["employer_id"], field_name, value)
                connection.execute("""INSERT INTO company_field_evidence(
                    evidence_id,company_key,field_name,field_value,source_type,
                    source_ref,confidence,verification_status,verified_at,
                    rule_version,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(company_key,field_name,rule_version) DO UPDATE SET
                      field_value=excluded.field_value,source_ref=excluded.source_ref,
                      confidence=excluded.confidence,
                      verification_status=excluded.verification_status,
                      verified_at=excluded.verified_at""",
                    (evidence_id, item["employer_id"], field_name, value,
                     "RAW_RECRUITMENT_CONSENSUS", "job_source_records",
                     0.8, "SOURCE_BACKED", now, TIER_RULE_VERSION, now))
        if execute:
            from company_brand_priorities import PRIORITIES, RULE_VERSION as brand_version
            for company_name, (priority, rationale) in PRIORITIES.items():
                connection.execute("""INSERT INTO company_brand_priorities(
                    company_key,priority,rationale,source,verified_by,verified_at,
                    created_at,updated_at)
                  SELECT employer_id,?,?,?,?,?,?,? FROM employer_entities
                   WHERE canonical_name=?
                  ON CONFLICT(company_key) DO UPDATE SET
                    priority=excluded.priority,rationale=excluded.rationale,
                    verified_by=excluded.verified_by,verified_at=excluded.verified_at,
                    updated_at=excluded.updated_at
                  WHERE company_brand_priorities.source=excluded.source""",
                    (priority, rationale, brand_version, "launch_product_review",
                     now, now, now, company_name))
            if changes and bump_generation:
                bump_generation(connection)
            connection.commit()
    except Exception:
        if execute:
            connection.rollback()
        raise
    tiers = collections.Counter(item["tier"] for item in assessments)
    return {
        "ruleVersion": TIER_RULE_VERSION,
        "executed": bool(execute),
        "canonicalTotal": len(assessments),
        "publicTotal": sum(tiers.get(tier, 0) for tier in ("A", "B", "C")),
        "highQualityTotal": tiers.get("A", 0) + tiers.get("B", 0),
        "tierCounts": dict(sorted(tiers.items())),
        "changedTotal": len(changes),
        "deterministicFieldRepairTotal": repair_count,
        "changes": changes,
        "assessments": assessments,
    }


def rollback_public_tiers(connection, execute=False, now="", bump_generation=None):
    """Restore the earliest pre-v1 values and remove v1 field/brand evidence."""
    rows = connection.execute("""SELECT employer_id,before_json
        FROM company_public_tier_audit
       WHERE action='TIER_BACKFILL' AND rule_version=?
       ORDER BY created_at,audit_id""", (TIER_RULE_VERSION,)).fetchall()
    earliest = {}
    for row in rows:
        earliest.setdefault(row["employer_id"], json.loads(row["before_json"]))
    changed = 0
    try:
        if execute:
            connection.execute("BEGIN IMMEDIATE")
        for employer_id, before in earliest.items():
            current = connection.execute("""SELECT public_tier,public_tier_reasons,
                public_tier_evidence,public_tier_rule_version,
                profile_completeness_score,source_reliability_score,industry,
                ownership_type FROM employer_entities WHERE employer_id=?""",
                (employer_id,)).fetchone()
            if not current:
                continue
            if all(_same_backfill_value(key, current[key], before.get(key))
                   for key in before):
                continue
            changed += 1
            if execute:
                connection.execute("""UPDATE employer_entities SET
                    public_tier=?,public_tier_reasons=?,public_tier_evidence=?,
                    public_tier_rule_version=?,public_tier_updated_at=?,
                    profile_completeness_score=?,source_reliability_score=?,
                    industry=?,ownership_type=?,updated_at=? WHERE employer_id=?""",
                    (before.get("public_tier") or "Q",
                     before.get("public_tier_reasons") or "[]",
                     before.get("public_tier_evidence") or "{}",
                     before.get("public_tier_rule_version") or "unassessed", now,
                     before.get("profile_completeness_score") or 0,
                     before.get("source_reliability_score") or 0,
                     before.get("industry"), before.get("ownership_type"), now,
                     employer_id))
        if execute:
            connection.execute(
                "DELETE FROM company_field_evidence WHERE rule_version=?",
                (TIER_RULE_VERSION,))
            connection.execute(
                "DELETE FROM company_brand_priorities WHERE source=?",
                ("curated-launch-v1",))
            if changed and bump_generation:
                bump_generation(connection)
            connection.commit()
    except Exception:
        if execute:
            connection.rollback()
        raise
    return {
        "ruleVersion": TIER_RULE_VERSION,
        "executed": bool(execute),
        "auditedEmployerTotal": len(earliest),
        "changedTotal": changed,
    }
