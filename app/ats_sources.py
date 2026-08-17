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
from collections.abc import Mapping
from contextlib import nullcontext
import urllib.parse
import urllib.request

import job_enrichment
import store
from collectors import _to_v4_job


PROVIDERS = {
    "greenhouse", "lever", "ashby", "workday", "smartrecruiters", "workable",
}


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


def _job(feed, identifier, title, location, description, apply_url, employment="", industry="", salary="",
         requisition_id=""):
    provider = feed["provider"]
    board = feed["board"]
    source_id = str(feed.get("sourceId") or f"ats:{provider}:{feed['id']}")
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
    job["source_job_id"] = str(identifier or "")
    job["requisition_id"] = str(requisition_id or identifier or "")
    job["canonical_url"] = store.canonical_job_url(apply_url)
    job["company_domain"] = store.company_domain(feed.get("companyDomain") or apply_url)
    job["discovery_sources"] = [source_id]
    job["verification_sources"] = [f"public_{provider}_api"]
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


class WorkdayPayloadError(ValueError):
    """Raised when a Workday response does not match a supported JSON shape."""


def _workday_postings(payload):
    """Return validated posting rows from a Workday CXS response.

    The documented response uses ``jobPostings``; a few tenants expose the
    equivalent collection as ``jobs``.  Treat every other shape as an error so
    an outage or API contract change cannot be mistaken for an empty snapshot.
    """
    if not isinstance(payload, Mapping):
        raise WorkdayPayloadError("workday_response_object_required")
    if "jobPostings" in payload:
        items = payload["jobPostings"]
    elif "jobs" in payload:
        items = payload["jobs"]
    else:
        raise WorkdayPayloadError("workday_postings_field_missing")
    if not isinstance(items, list):
        raise WorkdayPayloadError("workday_postings_list_required")
    for index, item in enumerate(items):
        if not isinstance(item, Mapping):
            raise WorkdayPayloadError(
                f"workday_posting_object_required:{index}")
    return items


def _workday_scalar_text(value, path="bulletFields"):
    """Flatten JSON scalar values for description text, rejecting odd objects."""
    if value is None:
        return []
    if isinstance(value, (str, int, float, bool)):
        text = str(value).strip()
        return [text] if text else []
    if isinstance(value, Mapping):
        result = []
        for key, nested in value.items():
            result.extend(_workday_scalar_text(nested, f"{path}.{key}"))
        return result
    if isinstance(value, (list, tuple)):
        result = []
        for index, nested in enumerate(value):
            result.extend(_workday_scalar_text(nested, f"{path}[{index}]"))
        return result
    raise WorkdayPayloadError(f"workday_bullet_value_invalid:{path}")


_WORKDAY_FIELD_KEY_NAMES = (
    "fieldName", "field_name", "name", "key", "id", "label", "title",
)
_WORKDAY_FIELD_VALUE_NAMES = (
    "value", "text", "displayValue", "display_value", "description",
)
_WORKDAY_WRAPPER_FIELD_NAMES = {
    re.sub(r"[^a-z0-9]", "", name.lower())
    for name in _WORKDAY_FIELD_KEY_NAMES + _WORKDAY_FIELD_VALUE_NAMES
}


def _workday_key(value):
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def _workday_mapping_value(mapping, names):
    wanted = {_workday_key(name) for name in names}
    for key, value in mapping.items():
        if _workday_key(key) in wanted:
            return value
    return None


def _normalize_workday_bullet_fields(raw):
    """Normalize Workday ``bulletFields`` dict/list variants.

    Workday tenants return either a mapping (legacy CXS shape) or a list of
    scalar labels / ``{label, value}`` objects.  The returned mapping is used
    only for identity hints; text is flattened independently for descriptions.
    Unsupported values raise ``WorkdayPayloadError`` so the source remains
    failed-closed.
    """
    if raw is None:
        return {}, []
    if not isinstance(raw, (Mapping, list, tuple)):
        raise WorkdayPayloadError("workday_bullet_fields_object_or_list_required")

    fields = {}
    text_values = []

    def add_field(key, value):
        if key is not None and str(key).strip():
            key = str(key).strip()
            # Preserve the first non-empty value if a list repeats a label.
            if key not in fields or fields[key] in (None, ""):
                fields[key] = value
        text_values.extend(_workday_scalar_text(value, f"bulletFields.{key}"))

    if isinstance(raw, Mapping):
        for key, value in raw.items():
            add_field(key, value)
        return fields, text_values

    for index, item in enumerate(raw):
        if item is None:
            continue
        if isinstance(item, Mapping):
            field_key = _workday_mapping_value(item, _WORKDAY_FIELD_KEY_NAMES)
            field_value = _workday_mapping_value(item, _WORKDAY_FIELD_VALUE_NAMES)
            if field_key is not None and field_value is not None:
                add_field(field_key, field_value)
                # Preserve additional scalar detail in the description while
                # avoiding duplicate key/value text from the wrapper object.
                for key, value in item.items():
                    if _workday_key(key) not in _WORKDAY_WRAPPER_FIELD_NAMES:
                        text_values.extend(
                            _workday_scalar_text(value, f"bulletFields[{index}].{key}")
                        )
            else:
                for key, value in item.items():
                    add_field(key, value)
            continue
        if isinstance(item, (str, int, float, bool)):
            add_field(str(index), item)
            continue
        raise WorkdayPayloadError(
            f"workday_bullet_entry_invalid:bulletFields[{index}]")
    return fields, text_values


def _workday_field(fields, *names):
    wanted = {_workday_key(name) for name in names}
    for key, value in fields.items():
        if _workday_key(key) in wanted and value not in (None, ""):
            return value
    return ""


def _workday_identity_text(value, field):
    """Return a stable native identifier or reject a changed response shape."""
    if value in (None, ""):
        return ""
    if isinstance(value, (str, int)) and not isinstance(value, bool):
        text = str(value).strip()
        return text
    raise WorkdayPayloadError(f"workday_identity_scalar_required:{field}")


def _workday_first_identity(*candidates):
    """Select a native ID without silently stringifying JSON objects or lists."""
    for field, value in candidates:
        text = _workday_identity_text(value, field)
        if text:
            return text
    return ""


def parse_workday(payload, feed):
    """Parse the public Workday CXS list response.

    Workday has no single global API; the tenant/site endpoint is registered
    per company and the request body is handled by the fetcher.
    """
    result = []
    items = _workday_postings(payload)
    for item in items:
        status = str(item.get("status") or item.get("jobStatus") or "").lower()
        if item.get("isActive") is False or status in {"closed", "inactive", "expired"}:
            continue
        bullet, bullet_text = _normalize_workday_bullet_fields(
            item.get("bulletFields"))
        description = "\n".join(filter(None, [
            item.get("jobDescription"),
            item.get("description"),
            item.get("jobDescriptionPlainText"),
            *bullet_text,
        ]))
        external_path = item.get("externalPath") or item.get("externalUrl") or ""
        apply_url = external_path
        if apply_url and apply_url.startswith("/"):
            apply_url = str(feed.get("careersUrl") or "").rstrip("/") + apply_url
        source_key = _workday_first_identity(
            ("jobPostingId", item.get("jobPostingId")),
            ("externalJobId", item.get("externalJobId")),
            ("bulletFields.jobPostingId", _workday_field(bullet, "jobPostingId")),
            ("bulletFields.requisitionId", _workday_field(
                bullet, "requisitionId", "requisition")),
            ("bulletFields.externalJobId", _workday_field(
                bullet, "externalJobId")),
            ("externalPath", external_path),
        )
        if not source_key:
            raise WorkdayPayloadError("workday_native_identity_required")
        requisition_id = _workday_first_identity(
            ("requisitionId", item.get("requisitionId")),
            ("bulletFields.requisitionId", _workday_field(
                bullet, "requisitionId", "requisition")),
            ("externalJobId", item.get("externalJobId")),
            ("sourceKey", source_key),
        )
        job = _job(
            feed, source_key,
            item.get("title") or item.get("jobPostingTitle"),
            item.get("locationsText") or item.get("location"),
            description, apply_url, item.get("timeType") or item.get("employmentType") or "",
            feed.get("industry", ""), requisition_id=requisition_id,
        )
        if job:
            job["posted_date"] = item.get("postedOn") or item.get("postedDate") or ""
            job["updated_date"] = item.get("updatedOn") or item.get("lastUpdated") or ""
            job["eligibility_text"] = str(
                item.get("eligibilityText") or item.get("requirements") or description)
            job["source_metadata"] = {
                "provider": "workday",
                "tenant": feed.get("board") or feed.get("tenantKey") or "",
                "site": feed.get("workdaySite") or "",
                "jobPostingId": item.get("jobPostingId") or "",
                "externalJobId": item.get("externalJobId") or "",
                "postedDate": job["posted_date"],
                "updatedDate": job["updated_date"],
                "status": status or "open",
            }
            result.append(job)
    return result


def parse_smartrecruiters(payload, feed):
    result = []
    items = payload.get("content") if isinstance(payload, dict) else payload
    for item in items or []:
        if not isinstance(item, dict):
            continue
        identifier = item.get("id") or item.get("refNumber")
        ref = item.get("ref") or ""
        apply_url = ref if str(ref).startswith("http") else (
            f"https://jobs.smartrecruiters.com/{feed['board']}/{identifier}" if identifier else "")
        location = item.get("location") or {}
        location_text = _location(
            location.get("city") if isinstance(location, dict) else location,
            location.get("country") if isinstance(location, dict) else "",
        )
        job = _job(
            feed, identifier, item.get("name") or item.get("title"), location_text,
            item.get("jobAd") or item.get("description") or "",
            apply_url, item.get("typeOfEmployment") or "", feed.get("industry", ""),
            requisition_id=item.get("refNumber") or identifier or "",
        )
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
    return _coalesce_workable_locations(result)


def _coalesce_workable_locations(jobs):
    """Combine only exact Workable duplicates which differ solely by location.

    Workable can emit one native job code once per eligible office.  Those rows
    describe one source occurrence, so retaining each row would manufacture a
    duplicate source identity downstream.  A merge is safe only when every
    non-location, non-derived-id field agrees exactly.  Conflicts deliberately
    remain separate for the daily pipeline's ``NEEDS_REVIEW`` quarantine.
    """
    grouped = {}
    for job in jobs:
        key = str(job.get("source_job_key") or "").strip()
        if not key:
            # ``_job`` always supplies a key today, but do not make an
            # assumption that could accidentally combine malformed records.
            key = "__missing__:" + str(len(grouped))
        grouped.setdefault(key, []).append(job)

    result = []
    ignored = {"location", "job_id", "job_key"}
    for key in sorted(grouped):
        rows = grouped[key]
        if len(rows) == 1:
            result.extend(rows)
            continue
        signatures = {
            json.dumps(
                {field: value for field, value in row.items() if field not in ignored},
                ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            )
            for row in rows
        }
        if len(signatures) != 1:
            # Retain all evidence. ``build_scan_snapshot`` marks the shared
            # identity as a review item rather than selecting a winner.
            result.extend(sorted(rows, key=lambda row: (
                str(row.get("job_id") or ""), str(row.get("location") or ""))))
            continue
        canonical = min(rows, key=lambda row: (
            str(row.get("job_id") or ""), str(row.get("location") or "")))
        merged = dict(canonical)
        merged["location"] = _merge_location_texts(
            row.get("location") for row in rows)
        result.append(merged)
    return result


def _merge_location_texts(values):
    """Produce a stable, de-duplicated display value from ATS location rows."""
    result, seen = [], set()
    for value in sorted({
            str(value or "").strip() for value in values if str(value or "").strip()}):
        # ``_location`` uses the Chinese enumeration delimiter.  Splitting it
        # lets ``Houston、Texas、United States`` and
        # ``Rio de Janeiro、Texas、United States`` retain their shared context
        # only once without applying geographic inference.
        for part in value.split("、"):
            part = part.strip()
            if part and part not in seen:
                seen.add(part)
                result.append(part)
    return "、".join(result)


PARSERS = {
    "greenhouse": parse_greenhouse,
    "lever": parse_lever,
    "ashby": parse_ashby,
    "workday": parse_workday,
    "smartrecruiters": parse_smartrecruiters,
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


def _workday_endpoint(feed):
    configured = str(feed.get("apiUrl") or "").strip()
    if "/wday/cxs/" in configured:
        return configured.rstrip("/")
    parsed = urllib.parse.urlsplit(str(
        feed.get("careersUrl") or feed.get("evidenceUrl") or ""))
    host = (parsed.hostname or "").lower()
    parts = [part for part in (parsed.path or "").split("/")
             if part and part.lower() not in {
                 "en-us", "en-gb", "zh-cn", "zh-tw", "ja-jp", "de-de", "fr-fr",
             }]
    site = str(feed.get("workdaySite") or (parts[0] if parts else "")).strip()
    tenant = str(feed.get("tenantKey") or feed.get("board") or
                 (host.split(".")[0] if host else "")).strip()
    if not host or not site or not tenant or "myworkdayjobs.com" not in host:
        return configured
    return f"https://{host}/wday/cxs/{urllib.parse.quote(tenant)}/{urllib.parse.quote(site)}/jobs"


def endpoint(feed):
    board = urllib.parse.quote(feed["board"], safe="._-")
    provider = feed["provider"]
    if provider == "greenhouse":
        return f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"
    if provider == "lever":
        return f"https://api.lever.co/v0/postings/{board}?mode=json&limit=1000"
    if provider == "ashby":
        return f"https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true"
    if provider == "workday":
        return _workday_endpoint(feed)
    if provider == "smartrecruiters":
        return f"https://api.smartrecruiters.com/v1/companies/{board}/postings?limit=100"
    return f"https://www.workable.com/api/accounts/{board}?details=true"


def _workday_request(url, offset=0, limit=20, locale="en-US"):
    payload = json.dumps({
        "appliedFacets": {},
        "limit": max(1, min(int(limit or 20), 20)),
        "offset": max(0, int(offset or 0)),
        "searchText": "",
    }).encode("utf-8")
    origin = urllib.parse.urlsplit(url)
    request = urllib.request.Request(url, data=payload, method="POST", headers={
        "User-Agent": "Mozilla/5.0 (compatible; Suoxiang-Source-Monitor/2.0)",
        "Accept": "application/json",
        "Accept-Language": f"{locale},en;q=0.8",
        "Content-Type": "application/json",
        "Origin": urllib.parse.urlunsplit((origin.scheme, origin.netloc, "", "", "")),
        "Referer": urllib.parse.urlunsplit((origin.scheme, origin.netloc, "/", "", "")),
    })
    opener = urllib.request.build_opener(job_enrichment._SafeRedirect())
    with opener.open(request, timeout=25) as response:
        raw = response.read(12 * 1024 * 1024)
        return json.loads(raw.decode("utf-8", errors="replace"))


def _workday_fetch_all(feed, fetcher=None):
    """Fetch a bounded, complete Workday CXS list without authenticated APIs."""
    url = endpoint(feed)
    page_size = max(1, min(int(feed.get("pageSize") or 20), 20))
    max_pages = max(1, min(int(feed.get("maxPages") or 100), 250))
    locale = str(feed.get("locale") or "en-US")
    all_items, total_hint, pages, terminal_page = [], 0, 0, False
    seen_page_hashes = set()
    while pages < max_pages:
        offset = pages * page_size
        if fetcher:
            try:
                payload = fetcher(url, feed, {
                    "offset": offset, "limit": page_size, "locale": locale,
                })
            except TypeError:
                try:
                    payload = fetcher(url, feed)
                except TypeError:
                    payload = fetcher(url)
        else:
            payload = _workday_request(url, offset=offset, limit=page_size, locale=locale)
        if isinstance(payload, tuple):
            payload = payload[0]
        if not isinstance(payload, dict):
            payload = json.loads(str(payload))
        items = _workday_postings(payload)
        for total_field in ("total", "totalFound"):
            value = payload.get(total_field)
            if value in (None, ""):
                continue
            try:
                total_hint = max(total_hint, int(value))
            except (TypeError, ValueError) as exc:
                raise WorkdayPayloadError(
                    f"workday_total_invalid:{total_field}") from exc
        if items:
            page_hash = hashlib.sha256(json.dumps(
                items, ensure_ascii=False, sort_keys=True,
                separators=(",", ":")).encode("utf-8")).hexdigest()
            if page_hash in seen_page_hashes:
                raise WorkdayPayloadError("workday_repeated_page")
            seen_page_hashes.add(page_hash)
        all_items.extend(item for item in items if isinstance(item, dict))
        pages += 1
        if not items or len(items) < page_size:
            terminal_page = True
            break
        if total_hint and len(all_items) >= total_hint:
            break
    complete = bool(total_hint and len(all_items) >= total_hint) or (
        terminal_page and not total_hint)
    combined = {
        "total": total_hint or len(all_items),
        "jobPostings": all_items,
        "_workday": {
            "pageCount": pages,
            "expectedPageCount": (
                max(1, (total_hint + page_size - 1) // page_size)
                if total_hint else pages
            ),
            "complete": complete,
        },
    }
    return combined


def _fetch_json(url, fetcher=None, feed=None):
    if fetcher:
        try:
            content = fetcher(url, feed)
        except TypeError:
            content = fetcher(url)
    elif feed and feed.get("provider") == "workday":
        content = _workday_request(url)
    else:
        content = job_enrichment.fetch_page(url, timeout=25, max_bytes=12 * 1024 * 1024)[0]
    if isinstance(content, tuple):
        content = content[0]
    if isinstance(content, (dict, list)):
        return content
    return json.loads(str(content))


def _snapshot_diagnostics(payload, jobs):
    total_hint = 0
    if isinstance(payload, dict):
        for key in ("total", "totalFound", "count"):
            try:
                total_hint = max(total_hint, int(payload.get(key) or 0))
            except (TypeError, ValueError):
                pass
    complete = not total_hint or total_hint <= len(jobs)
    expected_pages = 1
    if total_hint:
        expected_pages = max(1, (total_hint + max(1, len(jobs)) - 1) // max(1, len(jobs)))
    workday_meta = payload.get("_workday") if isinstance(payload, dict) else {}
    if isinstance(workday_meta, dict):
        complete = complete and bool(workday_meta.get("complete", True))
        expected_pages = int(workday_meta.get("expectedPageCount") or expected_pages)
    return {
        "outcome": "COMPLETE_SUCCESS" if complete else "PARTIAL_RESULT",
        "complete": complete,
        "pageCount": int(workday_meta.get("pageCount") or 1) if isinstance(workday_meta, dict) else 1,
        "expectedPageCount": expected_pages,
        "detailTotal": len(jobs),
        "detailSucceeded": len(jobs),
        "detailFailed": 0,
    }


def _sync_migrated_feed(feed, payload, jobs, trigger_kind, attempt_number):
    """Persist an official snapshot without touching the legacy serving model."""
    import source_migration

    source_id = feed["sourceId"]
    migrations = [
        row for row in source_migration.get_source_migrations(source_id)
        if row["migration_state"] not in ("LEGACY_ONLY", "PAUSED")
    ]
    if not migrations:
        return None
    diagnostics = _snapshot_diagnostics(payload, jobs)
    snapshots = [
        source_migration.record_shadow_snapshot(
            source_id, jobs, diagnostics, company_id=row["company_id"])
        for row in migrations
    ]
    accepted = all(item["outcome"] == "COMPLETE_SUCCESS" for item in snapshots)
    state = "live_ok" if accepted else "quarantined"
    detail = "" if accepted else ",".join(sorted({
        item["outcome"] for item in snapshots if item["outcome"] != "COMPLETE_SUCCESS"
    }))
    store.set_source_status(
        source_id, state if accepted else "quarantine",
        "shadow snapshot accepted" if accepted else detail,
        job_count=len(jobs), success=accepted, capability="public_ats_api",
        snapshot_tag=snapshots[0]["snapshotId"] if snapshots else None,
        last_successful_snapshot_at=store.now_iso() if accepted else None)
    promoted = []
    reconciled = []
    if accepted:
        for row, snapshot in zip(migrations, snapshots):
            if row["migration_state"] == "OFFICIAL_PRIMARY":
                promoted.append(source_migration.promote_latest_snapshot(
                    row["company_id"], "official_sync"))
                reconciled.append(store.reconcile_company_source_occurrences(
                    source_id,
                    {job["source_job_key"] for job in jobs},
                    sync_outcome=snapshot["outcome"],
                    snapshot_id=snapshot["snapshotId"],
                    company_id=row["company_id"]))
    new_count = sum(item.get("promotedOfficialOnlyJobs", 0) for item in promoted)
    closed_count = sum(int(item.get("closed", 0)) for item in reconciled)
    store.record_company_source_sync(
        source_id, "healthy" if accepted else "quarantined", len(jobs), len(jobs),
        new_count=new_count, changed_count=0, closed_count=closed_count,
        reopened_count=0,
        snapshot_tag=snapshots[0]["snapshotId"] if snapshots else None,
        error=detail, trigger_kind=trigger_kind, adapter_type=feed["provider"],
        attempt_number=attempt_number,
        error_code="" if accepted else "shadow_snapshot_quarantined",
        processing_status="ready" if accepted else "quarantined")
    return {
        "id": feed["id"],
        "sourceId": source_id,
        "provider": feed["provider"],
        "found": len(jobs),
        "new": new_count,
        "changed": 0,
        "closed": closed_count,
        "reopened": 0,
        "state": state,
        "detail": detail,
        "shadow": True,
        "snapshots": snapshots,
    }


def sync_feed(feed, dry_run=False, fetcher=None, trigger_kind="scheduler",
              attempt_number=1, register=True, write_lock=None):
    """Synchronize one validated public ATS tenant and return a durable run result."""
    started = time.monotonic()
    feed = dict(feed)
    source_id = str(feed.get("sourceId") or f"ats:{feed['provider']}:{feed['id']}")
    feed["sourceId"] = source_id
    feed.setdefault("careersUrl", feed.get("evidenceUrl") or endpoint(feed) or "")
    feed.setdefault(
        "companyDomain",
        store.company_domain(
            feed.get("companyDomain") or feed.get("evidenceUrl") or endpoint(feed) or ""),
    )
    registry_status = "ok"
    if register:
        registry_status, _ = store.upsert_company_source({
            "source_id": source_id,
            "company_name": feed["company"],
            "company_domain": feed.get("companyDomain") or feed.get("evidenceUrl"),
            "careers_url": feed.get("careersUrl") or feed.get("evidenceUrl"),
            "ats_type": feed["provider"],
            "tenant_key": feed["board"],
            "country": feed.get("country") or "",
            "source_priority": feed.get("sourcePriority", 30),
            "discovery_source": feed.get("discoverySource") or "ats_registry",
            "review_status": "verified",
        })
    if registry_status not in ("ok", "duplicate"):
        return {
            "id": feed["id"], "sourceId": source_id, "provider": feed["provider"],
            "found": 0, "new": 0, "changed": 0, "closed": 0, "reopened": 0,
            "state": "error", "detail": "invalid_source_registry",
        }
    if not dry_run:
        store.mark_company_source_processing(source_id, "syncing")
    try:
        if feed["provider"] == "workday":
            payload = _workday_fetch_all(feed, fetcher=fetcher)
        else:
            payload = _fetch_json(endpoint(feed), fetcher=fetcher, feed=feed)
        jobs = list({job["job_id"]: job for job in PARSERS[feed["provider"]](payload, feed)}.values())
        if not dry_run:
            migrated = _sync_migrated_feed(
                feed, payload, jobs, trigger_kind, attempt_number)
            if migrated is not None:
                migrated["durationMs"] = int((time.monotonic() - started) * 1000)
                return migrated
        feed_new = feed_changed = reopened = 0
        reconciliation = {"state": "dry_run", "closed": 0}
        state, detail = "live_ok", ""
        if not dry_run:
            with (write_lock or nullcontext()):
                for job in jobs:
                    before = store.get_job(job["job_id"])
                    outcome = store.upsert_job(job)
                    feed_new += int(outcome == "new")
                    feed_changed += int(outcome == "changed")
                    store.upsert_source_occurrence(
                        source_id, job["source_job_key"], job["job_id"])
                    store.mark_verified_public_single_job(job["job_id"])
                    if before and before.get("deadline_status") in ("OFFICIAL_CLOSED", "CLOSED"):
                        reopened += 1
                reconciliation = store.reconcile_company_source_occurrences(
                    source_id, {job["source_job_key"] for job in jobs})
                duration_ms = int((time.monotonic() - started) * 1000)
                if reconciliation["state"] == "quarantined":
                    state, detail = "quarantined", "snapshot_drop_protected"
                    store.set_source_status(
                        source_id, "quarantine", "公开快照数量骤降，保留历史岗位",
                        job_count=len(jobs), success=False, capability="public_ats_api")
                    store.record_company_source_sync(
                        source_id, "quarantined", len(jobs), len(jobs),
                        feed_new, feed_changed, 0, reopened,
                        snapshot_tag=f"ats-{store.today_str()}", error=detail,
                        trigger_kind=trigger_kind, adapter_type=feed["provider"],
                        duration_ms=duration_ms, attempt_number=attempt_number,
                        error_code="snapshot_drop_protected", processing_status="quarantined")
                else:
                    store.set_source_status(
                        source_id, "live_ok", "documented anonymous public ATS endpoint",
                        job_count=len(jobs), success=True, capability="public_ats_api")
                    store.record_company_source_sync(
                        source_id, "healthy", len(jobs), len(jobs),
                        feed_new, feed_changed, reconciliation.get("closed", 0), reopened,
                        snapshot_tag=f"ats-{store.today_str()}",
                        trigger_kind=trigger_kind, adapter_type=feed["provider"],
                        duration_ms=duration_ms, attempt_number=attempt_number)
        return {
            "id": feed["id"], "sourceId": source_id, "provider": feed["provider"],
            "found": len(jobs), "new": feed_new, "changed": feed_changed,
            "closed": int(reconciliation.get("closed", 0)), "reopened": reopened,
            "state": state, "detail": detail,
            "durationMs": int((time.monotonic() - started) * 1000),
        }
    except Exception as exc:
        detail = str(exc)[:160]
        duration_ms = int((time.monotonic() - started) * 1000)
        if not dry_run:
            with (write_lock or nullcontext()):
                try:
                    import source_migration
                    for migration in source_migration.get_source_migrations(source_id):
                        if migration["migration_state"] not in ("LEGACY_ONLY", "PAUSED"):
                            source_migration.record_shadow_failure(
                                source_id, exc,
                                company_id=migration["company_id"])
                except Exception:
                    # Health logging must still complete if the additive audit
                    # layer itself is temporarily unavailable.
                    pass
                store.set_source_status(
                    source_id, "error", detail, job_count=0,
                    success=False, capability="public_ats_api")
                store.record_company_source_sync(
                    source_id, "error", 0, 0, error=str(exc)[:500],
                    snapshot_tag=f"ats-{store.today_str()}", trigger_kind=trigger_kind,
                    adapter_type=feed["provider"], duration_ms=duration_ms,
                    attempt_number=attempt_number, error_code=type(exc).__name__)
        return {
            "id": feed["id"], "sourceId": source_id, "provider": feed["provider"],
            "found": 0, "new": 0, "changed": 0, "closed": 0, "reopened": 0,
            "state": "error", "detail": detail, "durationMs": duration_ms,
        }


def monitor_feeds(feeds, limit=50, delay=0.4, dry_run=False, fetcher=None,
                  trigger_kind="scheduler"):
    """Run already-materialized feed definitions.

    The JSON registry is intentionally not required here. Production orchestration
    supplies feeds from ``company_source_registry``; JSON remains a bootstrap seed.
    """
    feeds = list(feeds)[:max(1, min(int(limit or 50), 1000))]
    report = {"registered": len(feeds), "checked": 0, "failed": 0, "found": 0,
              "new": 0, "changed": 0, "unchanged": 0, "dryRun": bool(dry_run), "feeds": []}
    for feed in feeds:
        result = sync_feed(
            feed, dry_run=dry_run, fetcher=fetcher, trigger_kind=trigger_kind)
        report["checked"] += int(result["state"] != "error")
        report["failed"] += int(result["state"] == "error")
        report["found"] += int(result["found"])
        report["new"] += int(result["new"])
        report["changed"] += int(result["changed"])
        report["unchanged"] += max(0, int(result["found"]) - int(result["new"]) - int(result["changed"]))
        report["feeds"].append(result)
        if delay:
            time.sleep(max(0, min(float(delay), 5.0)))
    return report


def monitor_registry(path, limit=50, delay=0.4, dry_run=False, fetcher=None):
    """Compatibility entrypoint that seeds/runs a JSON registry."""
    return monitor_feeds(
        load_registry(path), limit=limit, delay=delay, dry_run=dry_run,
        fetcher=fetcher, trigger_kind="json_registry")
