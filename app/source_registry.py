# -*- coding: utf-8 -*-
"""Company source discovery and ATS identity detection.

This module only derives public source candidates from URLs and page evidence.
It never logs in, bypasses a challenge, or promotes a candidate without review.
"""
import re
import urllib.parse
import json

import store


DISCOVERABLE_ADAPTERS = {
    "greenhouse": {"phase": 1, "mode": "json_api"},
    "lever": {"phase": 1, "mode": "json_api"},
    "ashby": {"phase": 1, "mode": "json_api"},
    "workday": {"phase": 1, "mode": "page_api"},
    "smartrecruiters": {"phase": 1, "mode": "json_api"},
    "workable": {"phase": 2, "mode": "json_api"},
    "teamtailor": {"phase": 2, "mode": "page_api"},
    "jobvite": {"phase": 2, "mode": "page_api"},
    "icims": {"phase": 2, "mode": "page_api"},
    "recruitee": {"phase": 2, "mode": "json_api"},
    "personio": {"phase": 2, "mode": "json_api"},
    "bamboohr": {"phase": 2, "mode": "page_api"},
    "oracle_recruiting": {"phase": 2, "mode": "page_api"},
    "sap_successfactors": {"phase": 2, "mode": "page_api"},
    "eightfold": {"phase": 2, "mode": "page_api"},
    "generic_site": {"phase": 1, "mode": "website_fallback"},
}

_LOCALE_SEGMENTS = {
    "en-us", "en-gb", "zh-cn", "zh-tw", "ja-jp", "de-de", "fr-fr",
}


def _parts(url):
    try:
        parsed = urllib.parse.urlsplit(str(url or "").strip())
    except ValueError:
        return None, []
    host = (parsed.hostname or "").lower().rstrip(".")
    path = [part for part in (parsed.path or "").split("/") if part]
    return parsed, path


def _tenant_from_path(path):
    for part in path:
        if part.lower() not in _LOCALE_SEGMENTS and part.lower() not in {"jobs", "careers", "job", "postings"}:
            return part
    return ""


def detect_ats(url, page_text=""):
    """Identify an ATS and tenant from public URL/page evidence."""
    parsed, path = _parts(url)
    host = parsed.hostname.lower().rstrip(".") if parsed and parsed.hostname else ""
    text = str(page_text or "").lower()
    evidence = []
    ats_type = "generic_site"
    tenant = ""
    if host.endswith("greenhouse.io") or "greenhouse" in host or "greenhouse" in text:
        ats_type = "greenhouse"
        tenant = _tenant_from_path(path)
        evidence.append("greenhouse")
    elif host.endswith("lever.co") or "lever" in host or "lever.co" in text:
        ats_type = "lever"
        tenant = _tenant_from_path(path)
        evidence.append("lever")
    elif host.endswith("ashbyhq.com") or "ashby" in host or "ashbyhq" in text:
        ats_type = "ashby"
        tenant = _tenant_from_path(path)
        evidence.append("ashby")
    elif "myworkdayjobs.com" in host or re.search(r"\bworkday\b", text):
        ats_type = "workday"
        tenant = host.split(".")[0] if host else ""
        if not tenant:
            tenant = _tenant_from_path(path)
        evidence.append("workday")
    elif "smartrecruiters.com" in host or "smartrecruiters" in text:
        ats_type = "smartrecruiters"
        tenant = _tenant_from_path(path)
        evidence.append("smartrecruiters")
    elif "workable.com" in host or "workable" in text:
        ats_type = "workable"
        tenant = _tenant_from_path(path)
        evidence.append("workable")
    elif "teamtailor.com" in host or "teamtailor" in text:
        ats_type = "teamtailor"
        tenant = _tenant_from_path(path)
        evidence.append("teamtailor")
    elif "jobvite.com" in host or "jobvite" in text:
        ats_type = "jobvite"
        tenant = _tenant_from_path(path)
        evidence.append("jobvite")
    elif "icims.com" in host or "icims" in text:
        ats_type = "icims"
        tenant = _tenant_from_path(path)
        evidence.append("icims")
    elif "recruitee.com" in host or "recruitee" in text:
        ats_type = "recruitee"
        tenant = _tenant_from_path(path)
        evidence.append("recruitee")
    elif "personio." in host or "personio" in text:
        ats_type = "personio"
        tenant = _tenant_from_path(path)
        evidence.append("personio")
    elif "bamboohr.com" in host or "bamboohr" in text:
        ats_type = "bamboohr"
        tenant = _tenant_from_path(path)
        evidence.append("bamboohr")
    elif "oraclecloud.com" in host or "oracle recruiting" in text:
        ats_type = "oracle_recruiting"
        tenant = _tenant_from_path(path)
        evidence.append("oracle")
    elif "successfactors." in host or "successfactors" in text:
        ats_type = "sap_successfactors"
        tenant = _tenant_from_path(path)
        evidence.append("successfactors")
    elif "eightfold.ai" in host or "eightfold" in text:
        ats_type = "eightfold"
        tenant = _tenant_from_path(path)
        evidence.append("eightfold")
    confidence = 0.95 if ats_type != "generic_site" else (0.55 if text else 0.40)
    return {
        "ats_type": ats_type,
        "tenant_key": urllib.parse.unquote(tenant).strip(),
        "confidence": confidence,
        "evidence": evidence or ["public_job_url"],
        "adapter_mode": DISCOVERABLE_ADAPTERS[ats_type]["mode"],
        "phase": DISCOVERABLE_ADAPTERS[ats_type]["phase"],
    }


def discover_from_existing_jobs(limit=0):
    """Derive candidates from canonical jobs and every preserved source record."""
    c = store.conn()
    sql = """SELECT company,apply_url,company_domain,origin FROM (
               SELECT company,apply_url,company_domain,last_change_at AS seen_at,
                      'canonical_job' AS origin
                 FROM jobs
                WHERE TRIM(COALESCE(company,''))<>''
                  AND TRIM(COALESCE(apply_url,''))<>''
               UNION ALL
               SELECT company,COALESCE(NULLIF(apply_url,''),notice_url) AS apply_url,
                      '' AS company_domain,last_seen_at AS seen_at,
                      'source_record' AS origin
                 FROM job_source_records
                WHERE TRIM(COALESCE(company,''))<>''
                  AND TRIM(COALESCE(NULLIF(apply_url,''),notice_url,''))<>''
             ) evidence
             ORDER BY seen_at DESC"""
    params = []
    if limit and int(limit) > 0:
        sql += " LIMIT ?"
        params.append(min(int(limit), 200000))
    rows = c.execute(sql, params).fetchall()
    c.close()
    seen = invalid = 0
    candidates = 0
    by_adapter = {}
    covered_companies = set()
    observed_evidence = set()
    for row in rows:
        url = store.canonical_job_url(row["apply_url"])
        if not url:
            invalid += 1
            continue
        company_id = store.company_key(row["company"])
        evidence_key = (company_id, url)
        if evidence_key in observed_evidence:
            continue
        observed_evidence.add(evidence_key)
        detected = detect_ats(url)
        result, _ = store.upsert_source_discovery_candidate({
            "company_id": company_id,
            "company_name": row["company"],
            "company_domain": row["company_domain"] or store.company_domain(url),
            "careers_url": url,
            "detected_ats_type": detected["ats_type"],
            "tenant_key": detected["tenant_key"],
            "discovery_source": (
                "existing_job_apply_url" if row["origin"] == "canonical_job"
                else "preserved_source_record_url"
            ),
            "evidence_url": url,
            "confidence": detected["confidence"],
            "reason": "；".join(detected["evidence"]),
        })
        seen += 1
        covered_companies.add(company_id)
        if result == "ok":
            candidates += 1
        by_adapter[detected["ats_type"]] = by_adapter.get(detected["ats_type"], 0) + 1
    assets = store.refresh_company_source_assets()
    return {
        "examined": len(rows),
        "seenUrls": seen,
        "invalidUrls": invalid,
        "coveredCompanies": len(covered_companies),
        "newCandidates": candidates,
        "byAdapter": by_adapter,
        "assets": assets,
    }


def seed_registry_from_file(path):
    """Register an existing reviewed ATS manifest without fetching it."""
    with open(path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    feeds = payload.get("feeds") if isinstance(payload, dict) else payload
    registered = duplicates = 0
    for feed in feeds or []:
        if not isinstance(feed, dict):
            continue
        provider = str(feed.get("provider") or "").strip().lower()
        feed_id = str(feed.get("id") or "").strip()
        if not provider or not feed_id or not feed.get("company"):
            continue
        evidence_url = feed.get("evidenceUrl") or feed.get("careersUrl") or ""
        status, _ = store.upsert_company_source({
            "source_id": f"ats:{provider}:{feed_id}",
            "company_id": feed.get("companyId"),
            "company_name": feed.get("company"),
            "company_domain": feed.get("companyDomain") or store.company_domain(evidence_url),
            "careers_url": evidence_url,
            "ats_type": provider,
            "tenant_key": feed.get("board") or feed.get("tenantKey"),
            "country": feed.get("country") or "",
            "source_priority": feed.get("sourcePriority", 30),
            "discovery_source": feed.get("discoverySource") or "ats_registry",
            "review_status": "verified",
        })
        if status == "ok":
            registered += 1
        elif status == "duplicate":
            duplicates += 1
    return {"registered": registered, "duplicates": duplicates}


def adapter_catalog():
    return [{"atsType": name, **meta} for name, meta in sorted(DISCOVERABLE_ADAPTERS.items())]
