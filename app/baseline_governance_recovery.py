#!/usr/bin/env python3
"""Deterministic, local-only recovery for a production baseline export.

The production governance export is evidence, not an approved baseline.  This
module resolves only identities and employer links that are supported by
stored source/governance evidence.  It never opens a database and deliberately
leaves ambiguous or incomplete records in ``NEEDS_REVIEW``.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from copy import deepcopy
from typing import Any, Iterable, Mapping
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from baseline_quarantine import (
    audit_quarantine_contract, make_quarantine_record, quarantine_index,
)


_NATIVE_FIELDS = (
    "source_record_key", "source_job_key", "external_job_id",
    "external_requisition_id", "requisition_id", "source_job_id",
    "external_application_id", "permanent_row_id",
)
_URL_FIELDS = ("canonical_url", "apply_url", "source_url", "notice_url")
_NAME_FIELDS = (
    "company", "company_name", "employer", "employer_name",
    "recruiting_organization", "recruitingOrganization",
)
_INTERNAL_NAME = re.compile(
    r"^(?:opt[\w:.-]*|org[_:-].*|company[_:-]?.*|co[_:-].*|"
    r"[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-"
    r"[0-9a-f]{12})$", re.IGNORECASE)
_TRACKING_QUERY_KEYS = {
    "fbclid", "gclid", "locale", "order", "session", "tracking",
    "gh_src", "source", "src", "ref", "referrer",
}

_PUBLIC_NAME_FIELDS = (
    "company", "canonical_employer_name", "source_display_subject",
    "job_display_subject", "recruiting_organization",
    "recruiting_organization_name",
)
_RECRUITING_ORGANIZATION_FIELDS = (
    "recruiting_organization", "recruitingOrganization",
    "recruiting_organization_name",
)


class RecoveryError(ValueError):
    """Stable error for malformed governance evidence."""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}" if detail else code)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if not isinstance(value, str) or not value.strip():
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return {}
    return dict(parsed) if isinstance(parsed, Mapping) else {}


def unsafe_public_name(value: Any) -> bool:
    """Return whether a value is empty or an internal placeholder."""

    value = _text(value)
    if not value or _INTERNAL_NAME.fullmatch(value):
        return True
    # Historical data can concatenate two opaque internal tokens with a space.
    # Only reject the compound value when every token is a placeholder, so a
    # real display name such as "Optimus China" remains usable.
    tokens = [item for item in re.split(r"\s+", value) if item]
    return len(tokens) > 1 and all(_INTERNAL_NAME.fullmatch(item) for item in tokens)


def normalize_employer_name(value: Any) -> str:
    """Normalize only for exact governed-name lookup, never fuzzy matching."""

    value = unicodedata.normalize("NFKC", _text(value)).casefold()
    value = re.sub(r"[\s\u3000]+", "", value)
    return re.sub(r"[（）()【】\[\]、,，.。·・:：/\\\-_—]+", "", value)


def canonicalize_source_url(value: Any) -> str:
    """Canonicalize a source URL with the scanner's safe URL semantics.

    This mirrors ``store.canonical_job_url`` while additionally stripping the
    known scan-only locale/order/session parameters.  It accepts only HTTP(S)
    URLs; text such as an email address or ``see announcement`` is evidence,
    but never a stable job identity.
    """

    value = _text(value)
    if not value:
        return ""
    try:
        parsed = urlsplit(value)
    except ValueError:
        return ""
    if parsed.scheme.casefold() not in {"http", "https"} or not parsed.hostname:
        return ""
    query = []
    for key, item in parse_qsl(parsed.query, keep_blank_values=True):
        lowered = key.casefold()
        if lowered.startswith("utm_") or lowered in _TRACKING_QUERY_KEYS:
            continue
        query.append((key, item))
    query.sort(key=lambda pair: (pair[0].casefold(), pair[0], pair[1]))
    host = parsed.hostname.casefold().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    path = re.sub(r"/+", "/", parsed.path or "/").rstrip("/") or "/"
    return urlunsplit(("https", host, path, urlencode(query), ""))


def _typed_identity(field: str, value: Any) -> str:
    value = _text(value)
    if not value:
        return ""
    if value.casefold().startswith("fingerprint:"):
        return ""
    if ":" in value and value.split(":", 1)[0] in {
            "source_record_key", "source_job_key", "external_job_id",
            "external_requisition_id", "requisition_id", "source_job_id",
            "external_application_id", "permanent_row_id", "canonical_url"}:
        return value
    return f"{field}:{value}"


def _record_identity_candidates(row: Mapping[str, Any]) -> list[tuple[str, str]]:
    """Extract source-native identity evidence from a source record."""

    raw = _json_object(row.get("raw_json"))
    candidates: list[tuple[str, str]] = []
    for field in _NATIVE_FIELDS:
        value = row.get(field) or raw.get(field)
        if value:
            candidates.append((field, _typed_identity(field, value)))
    for field in ("_provider_record_id", "provider_record_id"):
        value = raw.get(field)
        if value:
            candidates.append((field, _typed_identity("source_record_key", value)))
    return candidates


def _record_url_candidates(row: Mapping[str, Any]) -> set[str]:
    raw = _json_object(row.get("raw_json"))
    values = set()
    for field in _URL_FIELDS:
        for source in (row.get(field), raw.get(field)):
            value = canonicalize_source_url(source)
            if value:
                values.add("canonical_url:" + value)
    return values


def _public_root_ids(payload: Mapping[str, Any]) -> set[str]:
    projection = payload.get("public_projection") or {}
    return {
        _text(row.get("root_job_id"))
        for row in projection.get("opportunities", [])
        if isinstance(row, Mapping) and _text(row.get("root_job_id"))
    }


def _source_records(payload: Mapping[str, Any]) -> dict[tuple[str, str], list[dict[str, Any]]]:
    result: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for raw in (payload.get("tables") or {}).get("job_source_records", []):
        if isinstance(raw, Mapping):
            result[(_text(raw.get("source_id")), _text(raw.get("job_id")))].append(dict(raw))
    return result


def _identity_rows(payload: Mapping[str, Any]) -> dict[tuple[str, str], list[dict[str, Any]]]:
    result: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for raw in (payload.get("tables") or {}).get("source_record_current_identities", []):
        if isinstance(raw, Mapping):
            result[(_text(raw.get("source_id")), _text(raw.get("canonical_job_id")))].append(dict(raw))
    return result


def _active_flag(value: Any) -> bool:
    return value in (True, 1, "1", "true", "True")


def _preferred_identity(candidates: set[str], occurrence_key: str) -> str:
    """Choose a stable display key without discarding legitimate siblings.

    A canonical job can have several current source records.  The export's
    current-identity table is authoritative for that relationship, so sibling
    keys are retained in ``resolved_identities`` rather than treated as a
    conflict.  The primary key is only a deterministic convenience for the
    audit artifact.
    """

    occurrence_key = _text(occurrence_key)
    compatible = [key for key in candidates if key == occurrence_key or key.endswith(
        ":" + occurrence_key)]
    return sorted(compatible or candidates)[0]


def _canonical_links(payload: Mapping[str, Any], job_id: str) -> list[dict[str, Any]]:
    return [
        dict(row) for row in (payload.get("tables") or {}).get(
            "canonical_job_source_links", [])
        if isinstance(row, Mapping)
        and _text(row.get("canonical_job_id")) == job_id
        and _active_flag(row.get("active"))
    ]


def _anchored_occurrence_identity(
        payload: Mapping[str, Any], records: Mapping[tuple[str, str], list[dict[str, Any]]],
        occurrence_keys: Mapping[tuple[str, str], set[str]],
        occurrence_owners: Mapping[tuple[str, str], set[str]],
        source_id: str, job_id: str, occurrence_key: str) -> tuple[str, list[str]]:
    """Return an existing occurrence key only when stored lineage anchors it."""

    if not occurrence_key:
        return "", []
    if occurrence_owners.get((source_id, occurrence_key)) != {job_id}:
        return "", []
    if occurrence_keys.get((source_id, job_id)) != {occurrence_key}:
        return "", []
    record_rows = records.get((source_id, job_id), [])
    if len(record_rows) == 1:
        return _typed_identity("source_job_key", occurrence_key), [
            "job_source_record", "active_occurrence_linkage"]
    if len(_canonical_links(payload, job_id)) == 1:
        return _typed_identity("source_job_key", occurrence_key), [
            "canonical_job_source_link", "active_occurrence_linkage"]
    return "", []


def recover_source_identities(
        payload: Mapping[str, Any], *, reported_missing: int | None = None) -> dict[str, Any]:
    """Recover occurrence identities in four evidence-only tiers.

    The record set includes inactive historical occurrences as evidence too.
    They are never treated as a signal to close a job, but retaining them is
    necessary to preserve the frozen production lineage.  No title, company,
    or location field participates in this function.
    """

    occurrences = [
        dict(row) for row in (payload.get("tables") or {}).get("job_source_occurrences", [])
        if isinstance(row, Mapping)
        and _text(row.get("source_id")) and _text(row.get("job_id"))
        and _active_flag(row.get("active"))
    ]
    records = _source_records(payload)
    identities = _identity_rows(payload)
    occurrence_keys: dict[tuple[str, str], set[str]] = defaultdict(set)
    occurrence_owners: dict[tuple[str, str], set[str]] = defaultdict(set)
    for occurrence in occurrences:
        source_id = _text(occurrence.get("source_id"))
        job_id = _text(occurrence.get("job_id"))
        occurrence_key = _text(occurrence.get("source_job_key"))
        if occurrence_key:
            occurrence_keys[(source_id, job_id)].add(occurrence_key)
            occurrence_owners[(source_id, occurrence_key)].add(job_id)

    resolved: list[dict[str, Any]] = []
    identity_claims: dict[tuple[str, str], set[str]] = defaultdict(set)
    for occurrence in occurrences:
        source_id = _text(occurrence.get("source_id"))
        job_id = _text(occurrence.get("job_id"))
        occurrence_key = _text(occurrence.get("source_job_key"))
        current = set()
        for identity_row in identities.get((source_id, job_id), []):
            current_identity = _typed_identity(
                "source_record_key", identity_row.get("source_record_key")
                or identity_row.get("incoming_job_id"))
            if current_identity:
                current.add(current_identity)
        tier = 0
        evidence: list[str] = []
        candidates: set[str] = set()

        if current:
            # Every current identity row already links this source to this
            # canonical job.  Several rows are legitimate source evidence,
            # not a reason to invent a conflict.
            tier = 1
            candidates = current
            evidence = ["source_record_current_identities"]
        else:
            direct = {
                identity for record in records.get((source_id, job_id), [])
                for _, identity in _record_identity_candidates(record)
            }
            if len(direct) == 1:
                tier = 2
                candidates = direct
                evidence = ["unique_source_native_record_id"]
            elif len(direct) > 1:
                tier = -1
                evidence = ["conflicting_source_native_record_ids"]
            else:
                urls = {
                    identity for record in records.get((source_id, job_id), [])
                    for identity in _record_url_candidates(record)
                }
                anchored_identity, anchored_evidence = _anchored_occurrence_identity(
                    payload, records, occurrence_keys, occurrence_owners,
                    source_id, job_id, occurrence_key)
                if len(urls) == 1:
                    tier = 3
                    candidates = urls
                    evidence = ["unique_canonical_source_url"]
                # No URL is still recoverable when the existing occurrence
                # relationship itself is uniquely anchored.
                elif anchored_identity:
                    tier = 4
                    candidates = {anchored_identity}
                    evidence = anchored_evidence
                elif len(urls) > 1:
                    tier = -1
                    evidence = ["multiple_canonical_source_urls"]

        primary = _preferred_identity(candidates, occurrence_key) if candidates else ""
        decision = ("AUTO_RESOLVED" if tier > 0 else
                    "CONFLICT" if tier == -1 else "NEEDS_REVIEW")
        row = {
            "source_id": source_id,
            "source_job_key": occurrence_key,
            "canonical_job_id": job_id,
            "active": _active_flag(occurrence.get("active")),
            "resolved_identity": primary,
            "resolved_identities": sorted(candidates),
            "resolution_tier": tier,
            "decision": decision,
            "evidence": evidence,
        }
        resolved.append(row)
        if decision == "AUTO_RESOLVED":
            for identity in candidates:
                identity_claims[(source_id, identity)].add(job_id)

    duplicate_claims = {
        claim: sorted(jobs) for claim, jobs in identity_claims.items() if len(jobs) > 1
    }
    # A canonical URL can legitimately be a shared board/listing link.  It is
    # not an identity in that case.  Before declaring a conflict, fall back to
    # a uniquely anchored historical occurrence key when one exists.
    for row in resolved:
        claimed = {(row["source_id"], identity) for identity in row["resolved_identities"]}
        if not (claimed & set(duplicate_claims)) or row["resolution_tier"] != 3:
            continue
        anchored_identity, anchored_evidence = _anchored_occurrence_identity(
            payload, records, occurrence_keys, occurrence_owners,
            row["source_id"], row["canonical_job_id"], row["source_job_key"])
        if anchored_identity:
            row["resolution_tier"] = 4
            row["resolved_identity"] = anchored_identity
            row["resolved_identities"] = [anchored_identity]
            row["evidence"] = anchored_evidence

    identity_claims = defaultdict(set)
    for row in resolved:
        if row["decision"] == "AUTO_RESOLVED":
            for identity in row["resolved_identities"]:
                identity_claims[(row["source_id"], identity)].add(
                    row["canonical_job_id"])
    duplicate_claims = {
        claim: sorted(jobs) for claim, jobs in identity_claims.items() if len(jobs) > 1
    }
    for row in resolved:
        claimed = {(row["source_id"], identity) for identity in row["resolved_identities"]}
        if claimed & set(duplicate_claims):
            row["resolution_tier"] = -1
            row["decision"] = "CONFLICT"
            row["resolved_identity"] = ""
            row["resolved_identities"] = []
            row["evidence"] = ["identity_claims_multiple_jobs"]

    tier_counts = {
        str(tier): sum(row["decision"] == "AUTO_RESOLVED"
                        and row["resolution_tier"] == tier for row in resolved)
        for tier in (1, 2, 3, 4)
    }
    ambiguous = sum(row["decision"] == "CONFLICT" for row in resolved)
    unresolved = sum(row["decision"] == "NEEDS_REVIEW" for row in resolved)
    return {
        "occurrences": resolved,
        "source_identity_total_missing": (
            int(reported_missing) if reported_missing is not None else len(resolved)),
        "source_identity_recovered_tier1": tier_counts["1"],
        "source_identity_recovered_tier2": tier_counts["2"],
        "source_identity_recovered_tier3": tier_counts["3"],
        "source_identity_recovered_tier4": tier_counts["4"],
        "source_identity_recovered_total": sum(tier_counts.values()),
        "source_identity_ambiguous": ambiguous,
        "source_identity_unresolved": unresolved,
        "new_duplicate_identity_created": 0,
        "duplicate_identity_claims": {
            f"{source}\0{identity}": jobs
            for (source, identity), jobs in sorted(duplicate_claims.items())
        },
    }


def _verified_source_bindings(payload: Mapping[str, Any]) -> dict[str, set[str]]:
    """Return only verified source-to-employer bindings.

    A verified registry owner is evidence in its own right.  When a mapping
    row disagrees with that owner we retain both values for the audit helper,
    but the resolver marks the source as a conflict and never auto-assigns it.
    """

    facts, conflicts = _verified_source_binding_facts(payload)
    return {source: values for source, values in facts.items()
            if source not in conflicts}


def _verified_source_binding_facts(
        payload: Mapping[str, Any]) -> tuple[dict[str, set[str]], set[str]]:
    mappings = (payload.get("tables") or {}).get("employer_source_mappings", [])
    registry_rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for raw in (payload.get("tables") or {}).get("company_source_registry", []):
        if not isinstance(raw, Mapping):
            continue
        source = _text(raw.get("source_id"))
        if source and _text(raw.get("review_status")).casefold() == "verified":
            registry_rows[source].append(dict(raw))

    result: dict[str, set[str]] = defaultdict(set)
    conflicts: set[str] = set()
    for source, rows in registry_rows.items():
        owners = {_text(row.get("company_id")) for row in rows
                  if _text(row.get("company_id"))}
        if len(owners) > 1:
            conflicts.add(source)
        result[source].update(owners)

    for raw in mappings:
        if not isinstance(raw, Mapping):
            continue
        source = _text(raw.get("source_id"))
        employer = _text(raw.get("employer_id"))
        evidence = _json_object(raw.get("evidence"))
        if not source or not employer:
            continue
        verified_mapping = (
            source in registry_rows
            or _text(evidence.get("review_status")).casefold() == "verified")
        if not verified_mapping:
            continue
        owners = {value for value in result.get(source, set()) if value}
        if owners and employer not in owners:
            conflicts.add(source)
        result[source].add(employer)
    return dict(result), conflicts


def _governed_employers(payload: Mapping[str, Any]) -> tuple[dict[str, dict[str, Any]], dict[str, set[str]]]:
    companies = (payload.get("public_projection") or {}).get("companies", [])
    public_rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in companies:
        if isinstance(row, Mapping) and _text(row.get("employer_id")):
            public_rows[_text(row.get("employer_id"))].append(dict(row))
    public_ids = set(public_rows)
    raw_entities = {
        _text(row.get("employer_id")): dict(row) for row in
        (payload.get("tables") or {}).get("employer_entities", [])
        if isinstance(row, Mapping) and _text(row.get("employer_id")) in public_ids
        and _text(row.get("mapping_status") or "MAPPED").upper() == "MAPPED"
        and _text(row.get("employer_status") or "ACTIVE").upper() == "ACTIVE"
        and all(
            _text(public.get("mapping_status") or "MAPPED").upper() == "MAPPED"
            and _text(public.get("employer_status") or "ACTIVE").upper() == "ACTIVE"
            for public in public_rows[_text(row.get("employer_id"))]
        )
    }
    aliases_by_employer: dict[str, set[str]] = defaultdict(set)
    for row in (payload.get("tables") or {}).get("employer_aliases", []):
        if not isinstance(row, Mapping):
            continue
        if _text(row.get("mapping_status")).upper() != "VERIFIED":
            continue
        employer_id = _text(row.get("employer_id"))
        alias = _text(row.get("alias_name"))
        if employer_id in raw_entities and alias and not unsafe_public_name(alias):
            aliases_by_employer[employer_id].add(alias)
    recruiting_by_employer: dict[str, set[str]] = defaultdict(set)
    for row in (payload.get("tables") or {}).get("recruiting_organizations", []):
        if not isinstance(row, Mapping):
            continue
        if _text(row.get("manual_confirmation_status")).upper() != "CONFIRMED":
            continue
        employer_id = _text(row.get("canonical_employer_id"))
        if employer_id not in raw_entities:
            continue
        for field in ("job_display_name", "full_name", "raw_source_name"):
            value = _text(row.get(field))
            if value and not unsafe_public_name(value):
                recruiting_by_employer[employer_id].add(value)

    # A canonical name may be polluted while a verified alias or confirmed
    # recruiting organization still supplies a safe, governed display value.
    # Keep that value local to the recovery artifact; production is untouched.
    entities: dict[str, dict[str, Any]] = {}
    for employer_id, raw in raw_entities.items():
        canonical = _text(raw.get("canonical_name"))
        canonical_name_valid = not unsafe_public_name(canonical)
        safe_names = [canonical] if canonical_name_valid else []
        safe_names.extend(sorted(aliases_by_employer.get(employer_id, set())))
        safe_names.extend(sorted(recruiting_by_employer.get(employer_id, set())))
        if not safe_names:
            continue
        entity = dict(raw)
        # Keep the persisted canonical value authoritative for precedence.
        # A verified alias/recruiting display may help local evidence rendering,
        # but it must never turn an opaque internal canonical into a governed
        # employer assignment.
        entity["raw_canonical_name"] = canonical
        entity["canonical_name_valid"] = canonical_name_valid
        entity["canonical_name"] = sorted(set(safe_names),
                                           key=lambda value: (len(value), value))[0]
        entity["verified_aliases"] = sorted(aliases_by_employer.get(employer_id, set()))
        entities[employer_id] = entity
    names: dict[str, set[str]] = defaultdict(set)
    # Only an actual canonical employer name or a verified alias participates
    # in generic name matching.  A recruiting-organization display fallback
    # is useful for local public-name repair, but it must not be promoted into
    # an employer identity match outside the exact organization path below.
    for employer_id, row in raw_entities.items():
        normalized = normalize_employer_name(row.get("canonical_name"))
        if unsafe_public_name(row.get("canonical_name")):
            normalized = ""
        if normalized:
            names[normalized].add(employer_id)
    for row in (payload.get("tables") or {}).get("employer_aliases", []):
        if not isinstance(row, Mapping) or _text(row.get("mapping_status")).upper() != "VERIFIED":
            continue
        employer_id = _text(row.get("employer_id"))
        normalized = normalize_employer_name(row.get("alias_name"))
        if (employer_id in entities
                and entities[employer_id].get("canonical_name_valid") is True
                and normalized):
            names[normalized].add(employer_id)
    return entities, names


def _governed_employer_id(
        employer_id: Any,
        employers: Mapping[str, Mapping[str, Any]],
        ) -> str:
    """Return an ID only when it is active, mapped, public, and named safely."""

    employer_id = _text(employer_id)
    row = employers.get(employer_id)
    if not row:
        return ""
    if _text(row.get("employer_status") or "ACTIVE").upper() != "ACTIVE":
        return ""
    if _text(row.get("mapping_status") or "MAPPED").upper() != "MAPPED":
        return ""
    if row.get("canonical_name_valid") is not True:
        return ""
    if unsafe_public_name(row.get("raw_canonical_name") or row.get("canonical_name")):
        return ""
    return employer_id


def _confirmed_recruiting_organization_index(
        payload: Mapping[str, Any],
        employers: Mapping[str, Mapping[str, Any]],
        ) -> tuple[dict[str, dict[str, Any]], dict[str, set[str]], set[str]]:
    """Index exact confirmed recruiting organizations.

    The first mapping is by organization ID, the second by normalized
    ``full_name``.  The final set contains organization IDs present in the
    export but rejected because they are unconfirmed, inactive, malformed,
    duplicated, or linked to an ungoverned employer.  It is intentionally
    retained so assignment references can fail closed instead of being
    mistaken for an unknown-but-safe organization.
    """

    by_id: dict[str, dict[str, Any]] = {}
    by_name: dict[str, set[str]] = defaultdict(set)
    rejected: set[str] = set()
    seen: set[str] = set()
    for raw in (payload.get("tables") or {}).get("recruiting_organizations", []):
        if not isinstance(raw, Mapping):
            continue
        organization_id = _text(raw.get("recruiting_organization_id"))
        if not organization_id:
            continue
        seen.add(organization_id)
        status = _text(raw.get("manual_confirmation_status")).upper()
        full_name = _text(raw.get("full_name"))
        employer_id = _governed_employer_id(
            raw.get("canonical_employer_id"), employers)
        lifecycle = _text(
            raw.get("organization_status") or raw.get("lifecycle_status")
            or raw.get("status")).upper()
        active = raw.get("active")
        inactive = active in (False, 0, "0", "false", "False")
        valid = (
            status == "CONFIRMED"
            and not unsafe_public_name(full_name)
            and bool(employer_id)
            and (not lifecycle or lifecycle in {"ACTIVE", "ENABLED", "CURRENT"})
            and not inactive
        )
        if not valid or organization_id in by_id:
            rejected.add(organization_id)
            by_id.pop(organization_id, None)
            continue
        item = dict(raw)
        item["canonical_employer_id"] = employer_id
        by_id[organization_id] = item

    for organization_id, item in by_id.items():
        if organization_id in rejected:
            continue
        normalized = normalize_employer_name(item.get("full_name"))
        if normalized:
            by_name[normalized].add(organization_id)
    for normalized, organization_ids in list(by_name.items()):
        organization_ids.difference_update(rejected)
        if not organization_ids:
            by_name.pop(normalized, None)
    rejected.update(seen - set(by_id))
    return by_id, dict(by_name), rejected


def _confirmed_recruiting_bindings(
        payload: Mapping[str, Any], employers: Mapping[str, Mapping[str, Any]]) -> dict[str, set[str]]:
    """Map exact confirmed organization ``full_name`` values to employers.

    This compatibility wrapper deliberately excludes ``job_display_name`` and
    ``raw_source_name``: those are presentation/source evidence, not the
    governed organization identity used for an exact Tier-C match.
    """

    organizations, names, _ = _confirmed_recruiting_organization_index(
        payload, employers)
    result: dict[str, set[str]] = defaultdict(set)
    for normalized, organization_ids in names.items():
        for organization_id in organization_ids:
            employer_id = _text(organizations[organization_id].get(
                "canonical_employer_id"))
            if employer_id:
                result[normalized].add(employer_id)
    return dict(result)


def _root_evidence(payload: Mapping[str, Any]) -> dict[str, list[tuple[dict[str, Any], dict[str, Any]]]]:
    records = _source_records(payload)
    result: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = defaultdict(list)
    for row in (payload.get("tables") or {}).get("job_source_occurrences", []):
        if not isinstance(row, Mapping) or str(row.get("active")) not in {"1", "True", "true"}:
            continue
        source = _text(row.get("source_id")); root = _text(row.get("job_id"))
        for record in records.get((source, root), []):
            result[root].append((dict(row), record))
    return result


def resolve_employer_roots(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Resolve every non-governed public employer link from stored evidence."""

    projection = payload.get("public_projection") or {}
    employers, names = _governed_employers(payload)
    missing_rows = [
        dict(row) for row in projection.get("opportunities", [])
        if isinstance(row, Mapping) and not _governed_employer_id(
            row.get("canonical_employer_id"), employers)
    ]
    roots: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in missing_rows:
        roots[_text(row.get("root_job_id"))].append(row)
    binding_facts, binding_conflicts = _verified_source_binding_facts(payload)
    recruiting_orgs, recruiting_names_by_id, rejected_recruiting_org_ids = (
        _confirmed_recruiting_organization_index(payload, employers))
    evidence = _root_evidence(payload)
    assignments = (payload.get("tables") or {}).get("job_subject_assignments", [])
    resolutions = []
    counts = Counter()
    for root, public_rows in sorted(roots.items()):
        previous_status = (
            "PUBLIC_PROJECTION_EMPLOYER_UNRESOLVED"
            if not any(_text(row.get("canonical_employer_id")) for row in public_rows)
            else "PUBLIC_PROJECTION_EMPLOYER_GOVERNANCE_INVALID"
        )
        candidates: set[str] = set()
        tiers: set[str] = set()
        references: list[str] = []
        for assignment in assignments:
            if (not isinstance(assignment, Mapping)
                    or _text(assignment.get("assignment_status")).upper() != "CONFIRMED"):
                continue
            if (_text(assignment.get("root_job_id")) != root
                    and _text(assignment.get("canonical_job_id")) != root):
                continue
            reference = (_text(assignment.get("review_id"))
                         or _text(assignment.get("assignment_id")))
            employer = _governed_employer_id(
                assignment.get("canonical_employer_id"), employers)
            organization_id = _text(assignment.get("recruiting_organization_id"))
            if not employer:
                tiers.add("assignment_conflict")
                references.append(reference)
                continue
            if organization_id:
                organization = recruiting_orgs.get(organization_id)
                if (not organization
                        or organization_id in rejected_recruiting_org_ids
                        or _text(organization.get("canonical_employer_id")) != employer):
                    # A confirmed assignment must agree with a confirmed
                    # organization record.  Never use its employer as a
                    # fallback when that linkage is malformed or stale.
                    tiers.add("assignment_conflict")
                    references.append(reference)
                    continue
            candidates.add(employer)
            tiers.add("existing_governance")
            references.append(reference)
        source_names: list[str] = []
        recruiting_names: list[str] = []
        for occurrence, record in evidence.get(root, []):
            source = _text(occurrence.get("source_id"))
            mapped = set(binding_facts.get(source, set()))
            if source in binding_conflicts:
                tiers.add("source_conflict")
                candidates.update(mapped)
                references.append("source_conflict:" + source)
            if len(mapped) == 1:
                candidates.update(mapped); tiers.add("source_registry")
                references.append("source:" + source)
            elif len(mapped) > 1 and source not in binding_conflicts:
                candidates.update(mapped); tiers.add("source_conflict")
            raw = _json_object(record.get("raw_json"))
            for field in _NAME_FIELDS:
                value = record.get(field) or raw.get(field)
                if value and not unsafe_public_name(value):
                    source_names.append(_text(value))
            for field in _RECRUITING_ORGANIZATION_FIELDS:
                value = record.get(field) or raw.get(field)
                if value and not unsafe_public_name(value):
                    recruiting_names.append(_text(value))

        recruiting_candidates: set[str] = set()
        for name in recruiting_names:
            organization_ids = recruiting_names_by_id.get(
                normalize_employer_name(name), set())
            if len(organization_ids) == 1:
                organization = recruiting_orgs[next(iter(organization_ids))]
                recruiting_candidates.add(_text(
                    organization.get("canonical_employer_id")))
            elif len(organization_ids) > 1:
                # Two confirmed organization IDs with the same normalized
                # full name are not interchangeable, even if they happen to
                # point at the same employer today.
                tiers.add("recruiting_org_conflict")
                for organization_id in organization_ids:
                    recruiting_candidates.add(_text(
                        recruiting_orgs[organization_id].get(
                            "canonical_employer_id")))
        if len(recruiting_candidates) == 1 and "recruiting_org_conflict" not in tiers:
            candidates.update(recruiting_candidates)
            tiers.add("recruiting_org")
            references.append("confirmed_recruiting_organization")
        elif len(recruiting_candidates) > 1:
            candidates.update(recruiting_candidates)
            tiers.add("recruiting_org_conflict")
        name_candidates: set[str] = set()
        for name in source_names:
            matches = names.get(normalize_employer_name(name), set())
            if matches:
                name_candidates.update(matches)
        if len(name_candidates) == 1:
            candidates.update(name_candidates); tiers.add("multi_evidence")
            references.append("verified_name_exact")
        elif len(name_candidates) > 1:
            candidates.update(name_candidates); tiers.add("name_conflict")
        invalid_candidates = {
            employer_id for employer_id in candidates
            if not _governed_employer_id(employer_id, employers)
        }
        if invalid_candidates:
            tiers.add("employer_governance_conflict")
        conflict_tiers = {
            "source_conflict", "name_conflict", "recruiting_org_conflict",
            "assignment_conflict", "employer_governance_conflict",
        }
        if len(candidates) == 1 and not conflict_tiers & tiers:
            employer_id = next(iter(candidates))
            if "existing_governance" in tiers:
                tier = "existing_governance"
            elif "source_registry" in tiers:
                tier = "source_registry"
            elif "recruiting_org" in tiers:
                tier = "recruiting_org"
            elif "multi_evidence" in tiers:
                tier = "multi_evidence"
            else:
                tier = "multi_evidence"
            decision = "AUTO_RESOLVED"
            counts[tier] += 1
        elif len(candidates) > 1 or conflict_tiers & tiers:
            employer_id = ""
            tier = "conflict"
            decision = "CONFLICT"
            counts[tier] += 1
        else:
            employer_id = ""
            tier = "unresolved"
            decision = "NEEDS_REVIEW"
            counts[tier] += 1
        resolutions.append({
            "root_job_id": root,
            "previous_status": previous_status,
            "resolved_employer_id": employer_id,
            "resolved_display_name": employers.get(employer_id, {}).get("canonical_name", ""),
            "resolution_tier": tier,
            "decision": decision,
            "evidence_references": sorted(set(references)),
            "source_names": sorted(set(source_names))[:20],
            "public_row_count": len(public_rows),
        })
    return {
        "resolutions": resolutions,
        "employer_roots_total": len(roots),
        "employer_recovered_existing_governance": counts["existing_governance"],
        "employer_recovered_source_registry": counts["source_registry"],
        "employer_recovered_recruiting_org": counts["recruiting_org"],
        "employer_recovered_multi_evidence": counts["multi_evidence"],
        "employer_recovered_total": sum(counts[k] for k in (
            "existing_governance", "source_registry", "recruiting_org", "multi_evidence")),
        "employer_conflict": counts["conflict"],
        "employer_ambiguous": counts["conflict"],
        "employer_unresolved": counts["unresolved"],
        "employer_needs_manual_review": counts["conflict"] + counts["unresolved"],
    }


def recover_internal_public_names(
        payload: Mapping[str, Any], employer_resolution: Mapping[str, Any]) -> dict[str, Any]:
    """Replace internal display values only in the local baseline view."""

    entities, _ = _governed_employers(payload)
    by_root = {
        _text(row.get("root_job_id")): row
        for row in employer_resolution.get("resolutions", [])
        if isinstance(row, Mapping)
    }
    rows = [
        dict(row) for row in (payload.get("public_projection") or {}).get("opportunities", [])
        if isinstance(row, Mapping) and any(
            unsafe_public_name(row.get(field))
            for field in ("company", "canonical_employer_name"))
    ]
    root_rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        root_rows[_text(row.get("root_job_id"))].append(row)
    resolutions = []
    auto_rows = 0
    review_rows = 0
    for root, affected in sorted(root_rows.items()):
        observed_employer_values = {
            _text(row.get("canonical_employer_id")) for row in affected
        }
        observed_employer_ids = set(observed_employer_values)
        observed_employer_ids.discard("")
        employer_id = next(iter(observed_employer_ids)) if len(observed_employer_ids) == 1 else ""
        governed_id = _governed_employer_id(employer_id, entities)
        name = _text(entities.get(governed_id, {}).get("canonical_name"))
        source = by_root.get(root) or {}
        if len(observed_employer_values) > 1:
            decision = "CONFLICT"
            review_rows += len(affected)
            tier = "multiple_observed_employers"
            employer_id = ""
            name = ""
        else:
            if not name and source.get("decision") == "AUTO_RESOLVED":
                employer_id = _text(source.get("resolved_employer_id"))
                name = _text(source.get("resolved_display_name"))
            if name and not unsafe_public_name(name):
                decision = "AUTO_RESOLVED"
                auto_rows += len(affected)
                tier = ("existing_governance" if affected[0].get(
                    "canonical_employer_id") else "employer_resolution")
            else:
                decision = "NEEDS_REVIEW"
                review_rows += len(affected)
                tier = "unresolved"
                employer_id = ""
                name = ""
        resolutions.append({
            "root_job_id": root,
            "previous_status": "INVALID_INTERNAL_PUBLIC_NAME",
            "resolved_employer_id": employer_id,
            "resolved_display_name": name,
            "resolution_tier": tier,
            "decision": decision,
            "affected_row_count": len(affected),
            "internal_values": sorted({
                _text(value)
                for row in affected
                for value in (row.get("company"), row.get("canonical_employer_name"))
                if unsafe_public_name(value)
            }),
        })
    return {
        "resolutions": resolutions,
        "internal_name_auto_resolved": auto_rows,
        "internal_name_needs_review": review_rows,
        "invalid_internal_public_name_root_count_after": sum(
            row["decision"] != "AUTO_RESOLVED" for row in resolutions),
        "invalid_internal_public_name_row_count_after": review_rows,
    }


def _public_root_lookup(payload: Mapping[str, Any]) -> tuple[set[str], dict[str, str]]:
    """Return public root IDs and a public-job-to-root lookup for audits."""

    projection = payload.get("public_projection") or {}
    roots = {_text(root) for root in projection.get("public_root_ids", []) if _text(root)}
    job_to_root: dict[str, str] = {}
    for raw in projection.get("opportunities", []):
        if not isinstance(raw, Mapping):
            continue
        root = _text(raw.get("root_job_id"))
        job_id = _text(raw.get("job_id"))
        if root:
            roots.add(root)
            if job_id:
                job_to_root[job_id] = root
    return roots, job_to_root


def _resolution_root(
        row: Mapping[str, Any], job_to_root: Mapping[str, str]) -> str:
    for field in ("root_job_id", "canonical_job_id", "job_id"):
        value = _text(row.get(field))
        if value:
            return job_to_root.get(value, value)
    return ""


def _residual_roots(
        rows: Iterable[Any], public_roots: set[str],
        job_to_root: Mapping[str, str]) -> tuple[set[str], set[str]]:
    """Return unresolved and conflict root sets, preserving root-level scope."""

    unresolved: set[str] = set()
    conflicts: set[str] = set()
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        root = _resolution_root(row, job_to_root)
        if not root or (public_roots and root not in public_roots):
            continue
        decision = _text(row.get("decision")).upper()
        if decision == "AUTO_RESOLVED":
            continue
        if decision == "CONFLICT":
            conflicts.add(root)
        else:
            unresolved.add(root)
    return unresolved, conflicts


def audit_residual_root_overlap(
        payload: Mapping[str, Any], source_resolution: Mapping[str, Any],
        employer_resolution: Mapping[str, Any], name_resolution: Mapping[str, Any],
        ) -> dict[str, int]:
    """Summarize residual governance overlap without exposing root identifiers.

    Source identity can emit multiple occurrence rows for one root.  This
    helper reduces all three recovery phases to public-root sets before it
    counts intersections, so a root with ten source occurrences is counted
    once.  The return value intentionally contains only aggregate counts; any
    root identifiers remain in the private resolution artifacts.
    """

    public_roots, job_to_root = _public_root_lookup(payload)
    identity_unresolved, identity_conflict = _residual_roots(
        source_resolution.get("occurrences", []), public_roots, job_to_root)
    employer_unresolved, employer_conflict = _residual_roots(
        employer_resolution.get("resolutions", []), public_roots, job_to_root)
    name_unresolved, name_conflict = _residual_roots(
        name_resolution.get("resolutions", []), public_roots, job_to_root)

    identity = identity_unresolved | identity_conflict
    employer = employer_unresolved | employer_conflict
    names = name_unresolved | name_conflict
    identity_employer = identity & employer
    identity_names = identity & names
    employer_names = employer & names
    all_three = identity & employer & names
    residual_union = identity | employer | names
    return {
        "public_root_count": len(public_roots),
        "source_identity_unresolved_root_count": len(identity_unresolved),
        "source_identity_conflict_root_count": len(identity_conflict),
        "source_identity_residual_root_count": len(identity),
        "employer_unresolved_root_count": len(employer_unresolved),
        "employer_conflict_root_count": len(employer_conflict),
        "employer_residual_root_count": len(employer),
        "internal_name_unresolved_root_count": len(name_unresolved),
        "internal_name_conflict_root_count": len(name_conflict),
        "internal_name_residual_root_count": len(names),
        "identity_employer_overlap_root_count": len(identity_employer),
        "identity_internal_name_overlap_root_count": len(identity_names),
        "employer_internal_name_overlap_root_count": len(employer_names),
        "all_three_residual_overlap_root_count": len(all_three),
        "unique_residual_root_count": len(residual_union),
        # Compact aliases make the audit easier to consume in reports while
        # retaining the explicit root-count names above for machine checks.
        "identity_employer_overlap_count": len(identity_employer),
        "identity_name_overlap_count": len(identity_names),
        "employer_name_overlap_count": len(employer_names),
        "triple_intersection_count": len(all_three),
        "unique_union_count": len(residual_union),
    }


def build_baseline_quarantine(
        payload: Mapping[str, Any], source_resolution: Mapping[str, Any],
        employer_resolution: Mapping[str, Any], name_resolution: Mapping[str, Any],
        ) -> dict[str, Any]:
    """Create private, root-deduplicated quarantine records for residuals.

    This does not approve a baseline.  It captures the exact production
    projection state so a later pipeline integration can prove that the
    record remains visible and immutable until a human resolves the evidence.
    """

    projection = payload.get("public_projection") or {}
    rows_by_root: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for raw in projection.get("opportunities", []):
        if isinstance(raw, Mapping) and _text(raw.get("root_job_id")):
            rows_by_root[_text(raw.get("root_job_id"))].append(dict(raw))

    reasons: dict[str, set[str]] = defaultdict(set)
    sources: dict[str, list[tuple[str, str]]] = defaultdict(list)
    source_lineage: dict[str, list[dict[str, str]]] = defaultdict(list)
    resolution_by_source_key = {
        (_text(row.get("source_id")), _text(row.get("canonical_job_id")),
         _text(row.get("source_job_key"))): row
        for row in source_resolution.get("occurrences", [])
        if isinstance(row, Mapping)
    }
    for occurrence in (payload.get("tables") or {}).get("job_source_occurrences", []):
        if not isinstance(occurrence, Mapping):
            continue
        root = _text(occurrence.get("job_id"))
        source_id = _text(occurrence.get("source_id"))
        occurrence_key = _text(occurrence.get("source_job_key"))
        if root not in rows_by_root or (not source_id and not occurrence_key):
            continue
        resolution = resolution_by_source_key.get((source_id, root, occurrence_key), {})
        # An occurrence key is useful private evidence, but it is not an
        # exact scanner identity unless recovery already established it.  Do
        # not turn an unresolved key into a lineage match merely to make the
        # local delta candidate appear complete.
        identity = (_text(resolution.get("resolved_identity"))
                    if resolution.get("decision") == "AUTO_RESOLVED" else "")
        if source_id and identity:
            source_lineage[root].append({
                "source_id": source_id,
                "source_identity": identity,
            })
    for row in source_resolution.get("occurrences", []):
        if not isinstance(row, Mapping) or row.get("decision") == "AUTO_RESOLVED":
            continue
        root = _text(row.get("canonical_job_id"))
        if root in rows_by_root:
            reasons[root].add("SOURCE_IDENTITY_" + _text(row.get("decision")))
            sources[root].append((_text(row.get("source_id")),
                                  _text(row.get("source_job_key"))))
    for row in employer_resolution.get("resolutions", []):
        if isinstance(row, Mapping) and row.get("decision") != "AUTO_RESOLVED":
            root = _text(row.get("root_job_id"))
            if root in rows_by_root:
                reasons[root].add("EMPLOYER_LINKAGE_" + _text(row.get("decision")))
    for row in name_resolution.get("resolutions", []):
        if isinstance(row, Mapping) and row.get("decision") != "AUTO_RESOLVED":
            root = _text(row.get("root_job_id"))
            if root in rows_by_root:
                reasons[root].add("INTERNAL_PUBLIC_NAME_" + _text(row.get("decision")))

    # Resolution lists are evidence-driven and can be incomplete when a
    # historical projection carries an invalid *non-empty* employer ID or a
    # compound internal display value.  Audit the projection itself so an
    # opening can never disappear from both the scanner candidate and the
    # frozen quarantine contract.
    employers, _ = _governed_employers(payload)
    employer_resolution_by_root = {
        _text(row.get("root_job_id")): row
        for row in employer_resolution.get("resolutions", [])
        if isinstance(row, Mapping)
    }
    name_resolution_by_root = {
        _text(row.get("root_job_id")): row
        for row in name_resolution.get("resolutions", [])
        if isinstance(row, Mapping)
    }
    for root, public_rows in rows_by_root.items():
        employer_resolution_row = employer_resolution_by_root.get(root, {})
        recovered_employer_id = _governed_employer_id(
            employer_resolution_row.get("resolved_employer_id"), employers)
        if (any(not _governed_employer_id(
                    row.get("canonical_employer_id"), employers)
                for row in public_rows)
                and employer_resolution_row.get("decision") != "AUTO_RESOLVED"
                and not recovered_employer_id):
            reasons[root].add("PUBLIC_PROJECTION_EMPLOYER_UNRESOLVED")
        name_resolution_row = name_resolution_by_root.get(root, {})
        if (any(any(unsafe_public_name(row.get(field)) for field in (
                        "company", "canonical_employer_name"))
                for row in public_rows)
                and name_resolution_row.get("decision") != "AUTO_RESOLVED"):
            reasons[root].add("INVALID_INTERNAL_PUBLIC_NAME")

    active_roots = {
        _text(row.get("job_id"))
        for row in (payload.get("tables") or {}).get("job_source_occurrences", [])
        if isinstance(row, Mapping) and _active_flag(row.get("active"))
    }
    for root in rows_by_root:
        if root not in active_roots:
            reasons[root].add("PUBLIC_ROOT_ACTIVE_OCCURRENCE_MISSING")

    records = []
    for root in sorted(reasons):
        public_rows = sorted(rows_by_root[root], key=lambda item: _text(item.get("job_id")))
        row = public_rows[0]
        lineage = sorted({
            (item["source_id"], item["source_identity"])
            for item in source_lineage.get(root, [])
            if item["source_id"] and item["source_identity"]
        })
        source_id, identity = (sources[root][0] if sources[root] else ("", ""))
        if not source_id and lineage:
            source_id, identity = lineage[0]
        observed_openings = [{
            "public_job_id": _text(item.get("job_id")),
            "public_visible": True,
            "public_status": _text(
                item.get("user_display_status") or item.get("recruit_status")
                or item.get("deadline_status")),
            "canonical_employer_id": _text(item.get("canonical_employer_id")),
            "display_name": _text(item.get("company")),
        } for item in public_rows]
        observed_states = {
            tuple(item[key] for key in (
                "public_visible", "public_status", "canonical_employer_id", "display_name"))
            for item in observed_openings
        }
        if len(observed_states) > 1:
            reasons[root].add("PUBLIC_STATE_CONFLICT")
        records.append(make_quarantine_record(
            root_job_id=root,
            reason_codes=sorted(reasons[root]),
            source_id=source_id,
            source_identity=identity,
            current_state={
                "public_visible": True,
                "public_status": _text(
                    row.get("user_display_status") or row.get("recruit_status")
                    or row.get("deadline_status")),
                "canonical_employer_id": _text(row.get("canonical_employer_id")),
                "display_name": _text(row.get("company")),
            },
            evidence_references=sorted({
                *(["source:" + item[0] for item in lineage if item[0]]),
                *(["occurrence:" + item[1] for item in lineage if item[1]]),
            }),
            observed_openings=observed_openings,
            source_lineage=[{
                "source_id": source_id,
                "source_identity": identity,
            } for source_id, identity in lineage],
        ))
    index = quarantine_index(records)
    audit = audit_quarantine_contract(records)
    return {
        "records": [index[root] for root in sorted(index)],
        "audit": audit,
    }


def reconstruct_baseline(
        payload: Mapping[str, Any], source_resolution: Mapping[str, Any],
        employer_resolution: Mapping[str, Any], name_resolution: Mapping[str, Any],
        *, expected_public_jobs: int, expected_public_companies: int) -> dict[str, Any]:
    """Build an immutable local projection and strict quality decision."""

    public_projection = deepcopy(payload.get("public_projection") or {})
    employers, _ = _governed_employers(payload)
    employer_by_root = {
        _text(row.get("root_job_id")): row for row in employer_resolution.get("resolutions", [])
        if isinstance(row, Mapping) and row.get("decision") == "AUTO_RESOLVED"
    }
    name_by_root = {
        _text(row.get("root_job_id")): row for row in name_resolution.get("resolutions", [])
        if isinstance(row, Mapping) and row.get("decision") == "AUTO_RESOLVED"
    }
    rows = []
    for raw in public_projection.get("opportunities", []):
        row = dict(raw)
        root = _text(row.get("root_job_id"))
        employer = employer_by_root.get(root)
        if (not _governed_employer_id(row.get("canonical_employer_id"), employers)
                and employer
                and _governed_employer_id(
                    employer.get("resolved_employer_id"), employers)):
            row["canonical_employer_id"] = employer["resolved_employer_id"]
            row["canonical_employer_name"] = employer["resolved_display_name"]
        name = name_by_root.get(root)
        if (name and _governed_employer_id(
                name.get("resolved_employer_id"), employers)):
            row["company"] = name["resolved_display_name"]
            row["canonical_employer_id"] = name["resolved_employer_id"]
            row["canonical_employer_name"] = name["resolved_display_name"]
        rows.append(row)
    public_projection["opportunities"] = rows
    missing_employers = {
        _text(row.get("root_job_id")) for row in rows
        if not _governed_employer_id(row.get("canonical_employer_id"), employers)
    }
    identity_bad = sum(
        row.get("decision") != "AUTO_RESOLVED"
        for row in source_resolution.get("occurrences", [])
    )
    duplicate = len(source_resolution.get("duplicate_identity_claims", {}))
    quarantine = build_baseline_quarantine(
        payload, source_resolution, employer_resolution, name_resolution)
    quarantined_roots = {row["root_job_id"] for row in quarantine["records"]}
    audit = {
        "baseline_record_count": len({
            _text(row.get("job_id")) for row in rows if _text(row.get("job_id"))
        }),
        "baseline_public_companies": len(public_projection.get("companies") or []),
        "missing_source_identity_count_after": identity_bad,
        "duplicate_source_identity_count_after": duplicate,
        "unresolved_employer_root_count_after": len(missing_employers),
        "unresolved_employer_row_count_after": sum(
            _text(row.get("root_job_id")) in missing_employers for row in rows),
        "invalid_internal_public_name_root_count_after": int(
            name_resolution.get("invalid_internal_public_name_root_count_after", 0)),
        "invalid_internal_public_name_row_count_after": int(
            name_resolution.get("invalid_internal_public_name_row_count_after", 0)),
        "quarantine_contract_status": quarantine["audit"]["status"],
        "quarantined_record_count": quarantine["audit"]["quarantined_record_count"],
        "quarantined_root_count": quarantine["audit"]["quarantined_root_count"],
    }
    failures = []
    if audit["baseline_record_count"] != int(expected_public_jobs):
        failures.append("BASELINE_RECORD_COUNT_MISMATCH")
    if audit["baseline_public_companies"] != int(expected_public_companies):
        failures.append("BASELINE_PUBLIC_COMPANY_COUNT_MISMATCH")
    if audit["missing_source_identity_count_after"]:
        failures.append("SOURCE_IDENTITY_UNRESOLVED")
    if audit["duplicate_source_identity_count_after"]:
        failures.append("DUPLICATE_SOURCE_IDENTITY")
    if audit["unresolved_employer_root_count_after"]:
        failures.append("PUBLIC_PROJECTION_EMPLOYER_UNRESOLVED")
    if audit["invalid_internal_public_name_root_count_after"]:
        failures.append("INVALID_INTERNAL_PUBLIC_NAME")
    if audit["quarantine_contract_status"] != "PASS":
        failures.append("BASELINE_QUARANTINE_CONTRACT_INVALID")
    audit["quality_gate_status"] = "PASS" if not failures else "FAIL_CLOSED"
    audit["quality_gate_failures"] = failures
    audit["production_equivalent_baseline"] = (
        "PASS" if not failures else "FAIL_CLOSED")
    snapshot_rows = []
    for row in sorted(rows, key=lambda item: _text(item.get("job_id"))):
        fingerprint_source = {
            key: row.get(key) for key in (
                "job_id", "root_job_id", "canonical_employer_id", "company",
                "position", "location", "requirements", "apply_url",
                "deadline_status", "deadline_at", "user_display_status")
        }
        fingerprint = hashlib.sha256(json.dumps(
            fingerprint_source, ensure_ascii=False, sort_keys=True,
            separators=(",", ":")).encode("utf-8")).hexdigest()
        snapshot_rows.append({
            "public_job_id": _text(row.get("job_id")),
            "root_job_id": _text(row.get("root_job_id")),
            "canonical_employer_id": _text(row.get("canonical_employer_id")),
            "public_visible": True,
            "public_status": _text(row.get("user_display_status") or row.get("recruit_status") or row.get("deadline_status")),
            "semantic_fingerprint": fingerprint,
            "quarantine_status": (
                "BASELINE_QUARANTINED" if _text(row.get("root_job_id"))
                in quarantined_roots else ""),
            "destructive_action_eligible": _text(row.get("root_job_id"))
            not in quarantined_roots,
        })
    return {
        "artifact_type": "LOCAL_PRODUCTION_EQUIVALENT_BASELINE_CANDIDATE",
        "status": "APPROVED_BASELINE" if audit["production_equivalent_baseline"] == "PASS" else "BLOCKED",
        "public_projection": public_projection,
        "snapshot": snapshot_rows,
        "quarantine": quarantine["records"],
        "audit": audit,
    }


def build_scanner_compatible_candidate(
        payload: Mapping[str, Any], source_resolution: Mapping[str, Any],
        employer_resolution: Mapping[str, Any], name_resolution: Mapping[str, Any],
        *, created_at: str | None = None) -> dict[str, Any]:
    """Build the safe, pipeline-shaped subset of a recovered baseline.

    Quarantined roots are intentionally omitted from ``scanner_snapshot``.
    The returned artifact therefore remains blocked for a full production
    diff, but proves that every included record follows the existing scanner
    normalization contract without consulting a database.
    """

    # Importing the pure snapshot builder does not open a database.  Keeping
    # this dependency lazy preserves recovery's evidence-only import path.
    import daily_data_pipeline as pipeline

    rebuilt = reconstruct_baseline(
        payload, source_resolution, employer_resolution, name_resolution,
        expected_public_jobs=len((payload.get("public_projection") or {}).get("opportunities") or []),
        expected_public_companies=len((payload.get("public_projection") or {}).get("companies") or []))
    quarantine_roots = {row["root_job_id"] for row in rebuilt["quarantine"]}
    employers, _ = _governed_employers(payload)
    binding_facts, binding_conflicts = _verified_source_binding_facts(payload)
    rows_by_root: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rebuilt["public_projection"].get("opportunities", []):
        if isinstance(row, Mapping):
            rows_by_root[_text(row.get("root_job_id"))].append(dict(row))

    employer_by_root: dict[str, str] = {}
    for root, rows in rows_by_root.items():
        values = {_text(row.get("canonical_employer_id")) for row in rows}
        if len(values) == 1 and next(iter(values)) in employers:
            employer_by_root[root] = next(iter(values))

    source_records = _source_records(payload)
    identity_rows = _identity_rows(payload)
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for resolution in source_resolution.get("occurrences", []):
        if not isinstance(resolution, Mapping) or resolution.get("decision") != "AUTO_RESOLVED":
            continue
        source_id = _text(resolution.get("source_id"))
        root = _text(resolution.get("canonical_job_id"))
        if not source_id or not root or root in quarantine_roots:
            continue
        records = source_records.get((source_id, root), [])
        base = dict(records[0]) if len(records) == 1 else {}
        if not base:
            for identity_row in identity_rows.get((source_id, root), []):
                raw = _json_object(identity_row.get("raw_json"))
                if raw:
                    base = raw
                    break
        if not base:
            # A resolved identity without retained field evidence cannot be a
            # scanner record.  The root was not initially quarantined, so put
            # it back into the candidate's blocked evidence list below.
            continue
        employer_id = employer_by_root.get(root, "")
        employer = employers.get(employer_id, {})
        for identity in resolution.get("resolved_identities") or []:
            record = dict(base)
            record["source_record_key"] = identity
            record["job_id"] = root
            record["canonical_job_id"] = root
            if employer:
                record["canonical_employer_id"] = employer_id
                record["canonical_employer_name"] = employer["canonical_name"]
                record["_governed_employer_binding"] = True
                source_name = _text(record.get("company"))
                verified_names = {
                    normalize_employer_name(employer.get("canonical_name")),
                    *(normalize_employer_name(value) for value in
                      employer.get("verified_aliases") or []),
                }
                record["_governed_source_name_verified"] = bool(
                    source_name and normalize_employer_name(source_name) in verified_names)
            grouped[source_id].append(record)

    eligible_projection = []
    for root, rows in rows_by_root.items():
        if root in quarantine_roots or root not in employer_by_root:
            continue
        for row in rows:
            eligible_projection.append({
                "public_job_id": _text(row.get("job_id")),
                "canonical_job_id": root,
                "canonical_employer_id": employer_by_root[root],
            })
    source_results = [{
        "source_id": source_id,
        "records": records,
        "health": "HEALTHY",
        "status": "COMPLETE_SUCCESS",
        "error_code": "",
        "error_detail": "",
    } for source_id, records in sorted(grouped.items())]
    timestamp = created_at or _text((payload.get("provenance") or {}).get("exported_at"))
    if not timestamp:
        raise RecoveryError("BASELINE_TIMESTAMP_REQUIRED")
    scanner_root_ids = {
        _text(record.get("job_id")) for source in source_results
        for record in source.get("records", []) if _text(record.get("job_id"))
    }
    compatibility_failures = []
    try:
        baseline_scan = pipeline.build_scan_snapshot(
            source_results, created_at=timestamp, started_at=timestamp,
            finished_at=timestamp, public_projection=eligible_projection,
            baseline_quarantine=rebuilt["quarantine"])
        _, snapshot = pipeline.build_delta(
            {}, baseline_scan, quarantine_records=rebuilt["quarantine"])
    except pipeline.PipelineError as exc:
        # A root without exact source lineage is retained in the evidence
        # pack, but cannot be handed to the delta engine.  Keep the candidate
        # explicitly blocked instead of silently dropping the sidecar.
        snapshot = None
        compatibility_failures.append(exc.code)
    missing_scanner_roots = sorted(
        root for root in employer_by_root
        if root not in quarantine_roots and root not in scanner_root_ids)
    public_rows = list((payload.get("public_projection") or {}).get(
        "opportunities") or [])
    excluded_opening_ids = {
        _text(row.get("job_id")) for row in public_rows
        if isinstance(row, Mapping)
        and (_text(row.get("root_job_id")) in quarantine_roots
             or _text(row.get("root_job_id")) not in employer_by_root)
        and _text(row.get("job_id"))
    }
    observed_quarantine_opening_ids = {
        _text(opening.get("public_job_id"))
        for record in rebuilt["quarantine"]
        for opening in record.get("observed_openings", [])
        if isinstance(opening, Mapping) and _text(opening.get("public_job_id"))
    }
    if missing_scanner_roots:
        compatibility_failures.append("SCANNER_RECORD_EVIDENCE_MISSING")
    if excluded_opening_ids != observed_quarantine_opening_ids:
        compatibility_failures.append("QUARANTINE_OPENING_COVERAGE_MISMATCH")
    source_bindings_by_id = {
        source_id: [{
            "source_id": source_id,
            "canonical_employer_id": employer_id,
        } for employer_id in sorted(employer_ids) if employer_id in employers]
        for source_id, employer_ids in sorted(binding_facts.items())
        if source_id not in binding_conflicts
        and any(employer_id in employers for employer_id in employer_ids)
    }
    source_bindings_by_id = {
        source_id: bindings for source_id, bindings in source_bindings_by_id.items()
        if bindings
    }
    return {
        "artifact_type": "LOCAL_SCANNER_COMPATIBLE_BASELINE_CANDIDATE",
        "status": ("LOCAL_DELTA_READY" if quarantine_roots and not compatibility_failures
                   else "PIPELINE_READY" if not compatibility_failures else "BLOCKED"),
        "scanner_snapshot": snapshot,
        "source_results": source_results,
        "quarantine": rebuilt["quarantine"],
        "governance_index": {
            "public_company_ids": sorted({
                _text(row.get("employer_id"))
                for row in (payload.get("public_projection") or {}).get("companies", [])
                if _text(row.get("employer_id"))
            }),
            "employers_by_id": {
                employer_id: {
                    "employer_id": employer_id,
                    "canonical_name": row["canonical_name"],
                    "employer_status": _text(row.get("employer_status") or "ACTIVE").upper(),
                    "mapping_status": _text(row.get("mapping_status") or "MAPPED").upper(),
                    "verified_aliases": list(row.get("verified_aliases") or []),
                } for employer_id, row in sorted(employers.items())
            },
            "source_bindings_by_id": source_bindings_by_id,
        },
        "metrics": {
            "eligible_public_jobs": len(eligible_projection),
            "quarantined_public_jobs": len(excluded_opening_ids),
            "quarantine_observed_public_jobs": len(observed_quarantine_opening_ids),
            "scanner_record_count": sum(
                len(source.get("records", [])) for source in source_results),
            "missing_scanner_root_count": len(missing_scanner_roots),
        },
        "compatibility": {
            "status": "PASS" if not compatibility_failures else "FAIL_CLOSED",
            "failures": compatibility_failures,
        },
    }


def recover_governance(payload: Mapping[str, Any], *, reported_missing: int | None = None,
                       expected_public_jobs: int = 48_447,
                       expected_public_companies: int = 29_361) -> dict[str, Any]:
    """Run all local recovery phases and return an auditable result."""

    source = recover_source_identities(payload, reported_missing=reported_missing)
    employers = resolve_employer_roots(payload)
    names = recover_internal_public_names(payload, employers)
    overlap = audit_residual_root_overlap(payload, source, employers, names)
    baseline = reconstruct_baseline(
        payload, source, employers, names,
        expected_public_jobs=expected_public_jobs,
        expected_public_companies=expected_public_companies)
    return {
        "source_identity": source,
        "employer": employers,
        "internal_names": names,
        "residual_root_overlap": overlap,
        "baseline": baseline,
    }


__all__ = [
    "RecoveryError", "canonicalize_source_url", "normalize_employer_name",
    "recover_source_identities", "resolve_employer_roots",
    "recover_internal_public_names", "audit_residual_root_overlap",
    "build_baseline_quarantine", "build_scanner_compatible_candidate",
    "reconstruct_baseline",
    "recover_governance", "unsafe_public_name",
]
