# -*- coding: utf-8 -*-
"""Public ATS job-board monitor.

Only documented, anonymous GET endpoints intended for public career sites are
supported.  The monitor never calls candidate, application, private-job or
authenticated ATS endpoints and never guesses a board identifier.
"""
import hashlib
import html
import ipaddress
import json
import re
import time
import urllib.parse

import job_enrichment
import store
from collectors import _to_v4_job


PROVIDERS = {"greenhouse", "lever", "ashby", "workable"}


def _public_http_url(value):
    """Validate a public application URL without performing DNS during parsing.

    Network resolution and redirect validation still happens inside the fetcher.  A
    parser must also work offline against saved, signed test fixtures.
    """
    try:
        parsed = urllib.parse.urlparse(str(value or "").strip())
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
            return False
        host = parsed.hostname.lower().rstrip(".")
        if host == "localhost" or host.endswith(".localhost"):
            return False
        try:
            address = ipaddress.ip_address(host)
            if address.is_private or address.is_loopback or address.is_link_local or address.is_reserved or address.is_multicast:
                return False
        except ValueError:
            pass
        return True
    except Exception:
        return False


def _clean(value, limit=12000):
    if value is None:
        return ""
    if isinstance(value, (list, dict)):
        value = json.dumps(value, ensure_ascii=False)
    return job_enrichment._clean_text(html.unescape(str(value)))[:limit]


def _years(text):
    values = set()
    for raw in re.findall(r"(?<!\d)(20\d{2}|\d{2})\s*届", text or ""):
        year = int(raw)
        if year < 100:
            year += 2000
        if 2020 <= year <= 2035:
            values.add(year)
    return sorted(values)


def _batch(title, description, employment=""):
    title_text = str(title or "").lower()
    description_text = str(description or "").lower()
    employment_text = str(employment or "").lower()
    # Do not use ``"intern" in text`` here: ordinary words such as
    # "internal", "international" and "internally" otherwise turn a full-time
    # role into an internship.  The structured employment field and title are
    # stronger evidence than incidental wording in a long description.
    if (re.search(r"\bintern(?:ship)?\b", employment_text)
            or re.search(r"\bintern(?:ship)?\b", title_text)
            or "实习" in title_text
            or "实习岗位" in description_text
            or "实习生" in description_text):
        return "实习"
    if ("校招" in title_text or "校园招聘" in description_text
            or re.search(r"\b(?:new grad(?:uate)?|campus hire|graduate program(?:me)?)\b",
                         title_text + " " + description_text)):
        return "校招"
    return "社会招聘"


def _location(*values):
    result = []
    for value in values:
        if isinstance(value, list):
            candidates = value
        else:
            candidates = [value]
        for candidate in candidates:
            if isinstance(candidate, dict):
                candidate = candidate.get("location") or candidate.get("name") or candidate.get("city") or ""
            label = re.sub(r"\s+", " ", str(candidate or "")).strip(" ,")
            if label and label not in result:
                result.append(label)
    return "、".join(result[:8])


def _identifier(provider, board, value, title, apply_url):
    raw = str(value or "").strip()
    if raw:
        return raw
    return hashlib.sha256((provider + "\0" + board + "\0" + title + "\0" + apply_url).encode("utf-8")).hexdigest()[:28]


def _job(feed, identifier, title, location, description, apply_url, employment="", industry="", salary=""):
    provider = feed["provider"]
    board = feed["board"]
    source_id = f"ats:{provider}:{feed['id']}"
    company = str(feed.get("company") or "").strip()
    title = re.sub(r"\s+", " ", str(title or "")).strip()
    apply_url = str(apply_url or "").strip()
    description = _clean(description)
    identifier = _identifier(provider, board, identifier, title, apply_url)
    if len(company) < 2 or len(title) < 2 or not _public_http_url(apply_url):
        return None
    job = _to_v4_job(
        company=company,
        position=title,
        location=location,
        industry=industry or str(feed.get("industry") or ""),
        requirements=description,
        apply_url=apply_url,
        deadline_at="",
        jiebie_years=_years(title + "\n" + description),
        batch=_batch(title, description, employment),
        source_job_key=identifier,
        source_id=source_id,
        ats_id=f"{provider}:{board}:{identifier}",
        company_nature=str(feed.get("companyNature") or ""),
    )
    job["industry_basis"] = "public_ats_registry" if job.get("industry") else ""
    job["company_nature_basis"] = "public_ats_registry" if job.get("company_nature") else ""
    job["recruit_status"] = "公开 ATS 在招"
    job["ats_provider"] = provider
    job["ats_board"] = board
    job["employment_type"] = str(employment or "")
    job["salary_text"] = str(salary or "")
    return job


def parse_greenhouse(payload, feed):
    result = []
    for item in payload.get("jobs", []) if isinstance(payload, dict) else []:
        location = _location((item.get("location") or {}).get("name"), item.get("offices") or [])
        job = _job(feed, item.get("id"), item.get("title"), location, item.get("content"),
                   item.get("absolute_url"), industry=feed.get("industry", ""))
        if job:
            result.append(job)
    return result


def parse_lever(payload, feed):
    result = []
    for item in payload if isinstance(payload, list) else []:
        categories = item.get("categories") or {}
        description = "\n".join(filter(None, [
            item.get("descriptionPlain") or item.get("description"),
            *[_clean(section.get("content")) for section in (item.get("lists") or []) if isinstance(section, dict)],
            item.get("additionalPlain") or item.get("additional"),
        ]))
        salary = item.get("salaryDescriptionPlain") or ""
        if not salary and isinstance(item.get("salaryRange"), dict):
            value = item["salaryRange"]
            salary = f"{value.get('currency') or ''} {value.get('min') or ''}–{value.get('max') or ''} / {value.get('interval') or ''}".strip()
        job = _job(feed, item.get("id"), item.get("text"),
                   _location(categories.get("allLocations"), categories.get("location")),
                   description, item.get("applyUrl") or item.get("hostedUrl"),
                   categories.get("commitment", ""), feed.get("industry", ""), salary)
        if job:
            result.append(job)
    return result


def parse_ashby(payload, feed):
    result = []
    for item in payload.get("jobs", []) if isinstance(payload, dict) else []:
        if item.get("isListed") is False:
            continue
        compensation = item.get("compensation") or {}
        job = _job(feed, item.get("id") or item.get("jobUrl"), item.get("title"),
                   _location(item.get("location"), item.get("secondaryLocations") or []),
                   item.get("descriptionPlain") or item.get("descriptionHtml"),
                   item.get("applyUrl") or item.get("jobUrl"), item.get("employmentType", ""),
                   feed.get("industry", ""),
                   compensation.get("scrapeableCompensationSalarySummary") or compensation.get("compensationTierSummary") or "")
        if job:
            result.append(job)
    return result


def parse_workable(payload, feed):
    result = []
    company = str(payload.get("name") or "").strip() if isinstance(payload, dict) else ""
    effective = {**feed, "company": feed.get("company") or company}
    for item in payload.get("jobs", []) if isinstance(payload, dict) else []:
        job = _job(effective, item.get("shortcode") or item.get("code"), item.get("title"),
                   _location(item.get("city"), item.get("state"), item.get("country")),
                   item.get("description"), item.get("application_url") or item.get("url") or item.get("shortlink"),
                   item.get("employment_type", ""), item.get("industry") or item.get("department") or feed.get("industry", ""))
        if job:
            result.append(job)
    return result


PARSERS = {
    "greenhouse": parse_greenhouse,
    "lever": parse_lever,
    "ashby": parse_ashby,
    "workable": parse_workable,
}


def load_registry(path):
    with open(path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    feeds = payload.get("feeds") if isinstance(payload, dict) else payload
    if not isinstance(feeds, list):
        raise ValueError("registry_feeds_required")
    result, seen = [], set()
    for raw in feeds:
        if not isinstance(raw, dict):
            continue
        feed = dict(raw)
        feed_id = str(feed.get("id") or "").strip()
        provider = str(feed.get("provider") or "").strip().lower()
        board = str(feed.get("board") or "").strip()
        company = str(feed.get("company") or "").strip()
        if not feed_id or feed_id in seen or provider not in PROVIDERS or not board or len(company) < 2:
            continue
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", board):
            continue
        seen.add(feed_id)
        result.append({**feed, "id": feed_id, "provider": provider, "board": board, "company": company})
    return result


def endpoint(feed):
    board = urllib.parse.quote(feed["board"], safe="._-")
    provider = feed["provider"]
    if provider == "greenhouse":
        return f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"
    if provider == "lever":
        return f"https://api.lever.co/v0/postings/{board}?mode=json&limit=1000"
    if provider == "ashby":
        return f"https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true"
    return f"https://www.workable.com/api/accounts/{board}?details=true"


def _fetch_json(url, fetcher=None):
    content = fetcher(url) if fetcher else job_enrichment.fetch_page(url, timeout=25, max_bytes=12 * 1024 * 1024)[0]
    if isinstance(content, tuple):
        content = content[0]
    if isinstance(content, (dict, list)):
        return content
    return json.loads(str(content))


def monitor_registry(path, limit=50, delay=0.4, dry_run=False, fetcher=None):
    feeds = load_registry(path)[:max(1, min(int(limit or 50), 200))]
    report = {"registered": len(feeds), "checked": 0, "failed": 0, "found": 0,
              "new": 0, "changed": 0, "unchanged": 0, "dryRun": bool(dry_run), "feeds": []}
    for feed in feeds:
        source_id = f"ats:{feed['provider']}:{feed['id']}"
        try:
            payload = _fetch_json(endpoint(feed), fetcher=fetcher)
            jobs = PARSERS[feed["provider"]](payload, feed)
            unique = {job["job_id"]: job for job in jobs}
            jobs = list(unique.values())
            report["checked"] += 1
            report["found"] += len(jobs)
            feed_report = {"id": feed["id"], "provider": feed["provider"], "found": len(jobs), "state": "live_ok"}
            if not dry_run:
                for job in jobs:
                    outcome = store.upsert_job(job)
                    report[outcome] = report.get(outcome, 0) + 1
                    store.upsert_source_occurrence(source_id, job["source_job_key"], job["job_id"])
                    store.mark_verified_public_single_job(job["job_id"])
                store.set_source_status(source_id, "live_ok", "documented anonymous public ATS GET endpoint",
                                        job_count=len(jobs), success=True, capability="public_ats_api")
            report["feeds"].append(feed_report)
        except Exception as exc:
            report["failed"] += 1
            report["feeds"].append({"id": feed["id"], "provider": feed["provider"], "found": 0,
                                    "state": "error", "detail": str(exc)[:160]})
            if not dry_run:
                store.set_source_status(source_id, "error", str(exc)[:160], job_count=0,
                                        success=False, capability="public_ats_api")
        if delay:
            time.sleep(max(0, min(float(delay), 5.0)))
    return report
