"""Controlled, evidence-backed company profile completion.

Only records whose URL is the employer's verified domain or an existing
audited company-source evidence URL are publishable.  The module is a local
batch boundary: callers provide captured facts and the normal database publish
path records lineage before replacing the public summary.
"""

from __future__ import annotations

import hashlib
import json
import urllib.parse

import store


ALLOWED_SOURCE_TYPES = frozenset((
    "official_website", "official_careers", "official_filing", "audited_source",
))


def _host(url: str) -> str:
    try:
        value = str(url or "").strip()
        parsed = urllib.parse.urlsplit(value if "://" in value else "//" + value)
        return (parsed.hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def _is_https(url: str) -> bool:
    return str(url or "").strip().lower().startswith("https://") and bool(_host(url))


def _source_is_reliable(connection, company_key: str, source_url: str) -> tuple[bool, str]:
    row = connection.execute(
        "SELECT official_domain FROM employer_entities WHERE employer_id=?",
        (company_key,),
    ).fetchone()
    host = _host(source_url)
    official_domain = _host(row["official_domain"] if row else "")
    if official_domain and (host == official_domain or host.endswith("." + official_domain)):
        return True, "official_domain"
    evidence = connection.execute(
        """SELECT 1 FROM company_source_evidence
           WHERE company_id=? AND evidence_url=? LIMIT 1""",
        (company_key, source_url),
    ).fetchone()
    return bool(evidence), "audited_company_source" if evidence else "unverified_domain"


def publish_official_profiles(profiles, actor="company_profile_batch"):
    """Validate and publish a batch; rejected rows never create summaries."""
    connection = store.conn()
    accepted = rejected = published = 0
    errors = []
    now = store.now_iso()
    try:
        for profile in profiles or []:
            item = dict(profile or {})
            company_key = str(item.get("company_key") or "").strip()
            summary = str(item.get("summary_text") or "").strip()
            source_url = str(item.get("source_url") or "").strip()
            source_type = str(item.get("source_type") or "").strip().lower()
            try:
                confidence = float(item.get("confidence", 0))
            except (TypeError, ValueError):
                confidence = -1
            reason = ""
            if not company_key or not connection.execute(
                    "SELECT 1 FROM employer_entities WHERE employer_id=?", (company_key,)).fetchone():
                reason = "company_not_found"
            elif not summary:
                reason = "empty_summary"
            elif source_type not in ALLOWED_SOURCE_TYPES:
                reason = "unsupported_source_type"
            elif not _is_https(source_url):
                reason = "source_url_not_https"
            elif not 0 <= confidence <= 1:
                reason = "confidence_out_of_range"
            else:
                reliable, basis = _source_is_reliable(connection, company_key, source_url)
                if not reliable:
                    reason = basis
            if reason:
                rejected += 1
                errors.append({"company_key": company_key, "reason": reason})
                continue
            accepted += 1
            fetched_at = str(item.get("fetched_at") or now)
            source_record = item.get("source_record") or {}
            if not isinstance(source_record, dict):
                source_record = {"value": str(source_record)}
            source_record_json = json.dumps(source_record, ensure_ascii=False, sort_keys=True,
                                            separators=(",", ":"))
            content_hash = hashlib.sha256(summary.encode("utf-8")).hexdigest()
            profile_id = "cp_" + hashlib.sha256(
                (company_key + "\0" + source_url + "\0" + content_hash).encode("utf-8")
            ).hexdigest()[:32]
            connection.execute(
                """INSERT INTO company_public_profile_evidence(
                    profile_id,company_key,summary_text,source_type,source_url,source_record,
                    fetched_at,confidence,verification_status,published_at,published_by,
                    content_hash,created_at)
                   VALUES(?,?,?,?,?,?,?,?,'PUBLISHED',?,?,?,?)
                   ON CONFLICT(company_key,source_url,content_hash) DO UPDATE SET
                     fetched_at=excluded.fetched_at,confidence=excluded.confidence,
                     source_record=excluded.source_record,verification_status='PUBLISHED',
                     published_at=excluded.published_at,published_by=excluded.published_by""",
                (profile_id, company_key, summary, source_type, source_url, source_record_json,
                 fetched_at, confidence, now, actor, content_hash, now),
            )
            connection.execute(
                """INSERT INTO company_public_summaries(
                    company_key,summary_text,summary_source,source_url,source_record,
                    generated_at,confidence,generated_by_ai,verification_status,last_verified_at)
                   VALUES(?,?,?,?,?,?,?,FALSE,'SOURCE_BACKED',?)
                   ON CONFLICT(company_key) DO UPDATE SET
                     summary_text=excluded.summary_text,summary_source=excluded.summary_source,
                     source_url=excluded.source_url,source_record=excluded.source_record,
                     generated_at=excluded.generated_at,confidence=excluded.confidence,
                     generated_by_ai=FALSE,verification_status='SOURCE_BACKED',
                     last_verified_at=excluded.last_verified_at
                   WHERE company_public_summaries.summary_source<>'official_company_profile'
                      OR excluded.confidence>=company_public_summaries.confidence""",
                (company_key, summary, "official_company_profile", source_url, source_record_json,
                 now, confidence, now),
            )
            published += 1
        connection.commit()
    finally:
        connection.close()
    return {"accepted": accepted, "rejected": rejected, "published": published,
            "errors": errors, "source": "official_company_profile", "actor": actor}
