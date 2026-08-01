#!/usr/bin/env python3
"""Read-only, full-catalog P0 audit for the local JobRadar beta dataset."""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import unicodedata
from pathlib import Path
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

MISSING_COMPANIES = frozenset((
    "", "企业未公开", "公司名称待确认", "主体待确认", "未知公司", "未命名公司",
))
MISSING_VALUES = frozenset((
    "", "未知", "未公开", "待确认", "待补充", "暂无", "无", "n/a", "na",
    "null", "none", "unknown",
))
INTERNAL_RE = re.compile(
    r"(?:\bopt[A-Za-z0-9]{6,}\b|\b[0-9a-f]{8}-[0-9a-f-]{27,}\b|"
    r"\b[0-9a-f]{24,}\b|https?://|\b(?:company|entity|source|option)_?id\b)", re.I)
PROJECT_RE = re.compile(
    r"(?:提前批|实习生|管培生|岗位专场|扩招|校招|招聘|计划|新锐之星|TGT|TET|JD YOUNG)",
    re.I,
)
JD_SUBJECT_RE = re.compile(r"(?:物流|科技|零售|健康|工业|国际|五星电器|欧洲|Joybuy)", re.I)


def _args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--database-url",
        default="postgresql://faymeg@127.0.0.1:55441/jobradar_local",
    )
    parser.add_argument(
        "--output",
        default=str(ROOT / "reports" / "p0-public-quality-audit-before.json"),
    )
    return parser.parse_args()


def _validate_target(value):
    parsed = urlsplit(value)
    database = unquote(parsed.path.rsplit("/", 1)[-1]).strip()
    if (parsed.scheme not in ("postgres", "postgresql")
            or parsed.hostname != "127.0.0.1"
            or parsed.port != 55441
            or database != "jobradar_local"):
        raise SystemExit("refusing audit target outside 127.0.0.1:55441/jobradar_local")


def _text(value):
    return re.sub(r"\s+", " ", unicodedata.normalize(
        "NFKC", str(value if value is not None else ""))).strip()


def _norm(value):
    return _text(value).casefold()


def _norm_name(value):
    return re.sub(r"[\s（）()·•_—-]+", "", _norm(value))


def _missing(value):
    return _norm(value) in MISSING_VALUES


def _real_company(value):
    value = _text(value)
    return bool(value and value not in MISSING_COMPANIES and not INTERNAL_RE.search(value))


def _json(value, fallback):
    if isinstance(value, type(fallback)):
        return value
    try:
        parsed = json.loads(value or ("[]" if isinstance(fallback, list) else "{}"))
    except (TypeError, ValueError):
        return fallback
    return parsed if isinstance(parsed, type(fallback)) else fallback


def _url_key(value):
    raw = _text(value)
    if not raw:
        return ""
    parsed = urlsplit(raw if "://" in raw else "https://" + raw)
    host = (parsed.hostname or "").lower().removeprefix("www.")
    path = re.sub(r"/+", "/", parsed.path or "/").rstrip("/") or "/"
    return host + path


def _group(rows, key_fn, require_all=True):
    grouped = collections.defaultdict(list)
    for row in rows:
        key = tuple(key_fn(row))
        if require_all and any(not _text(value) for value in key):
            continue
        grouped[key].append(row)
    return {key: values for key, values in grouped.items() if len(values) > 1}


def _group_stats(groups):
    return {
        "groups": len(groups),
        "rows": sum(len(values) for values in groups.values()),
        "extraRows": sum(len(values) - 1 for values in groups.values()),
    }


def _samples(groups, identity, limit=30):
    return [
        {"key": list(key), "ids": [identity(row) for row in values[:30]], "size": len(values)}
        for key, values in sorted(groups.items(), key=lambda item: (-len(item[1]), item[0]))[:limit]
    ]


def _load_jobs(connection, store):
    columns = """job_id,root_job_id,parent_job_id,hybrid_canonical_job_id,company,
        position,location,industry,company_nature,batch,jiebie_years,requirements,
        apply_url,deadline_status,deadline_at,record_kind,recommendation_target,
        opening_quality,first_seen_at,last_change_at,user_display_status"""
    return [dict(row) for row in connection.execute(
        store._opportunity_cte(hybrid=True)
        + " SELECT " + columns + " FROM opportunities ORDER BY job_id"
    ).fetchall()]


def _load_job_evidence(connection):
    rows = connection.execute("""SELECT jsr.job_id,jsr.source_id,jsr.source_record_key,
        jsr.company,jsr.position,jsr.location,jsr.batch,jsr.jiebie_years,
        jsr.requirements,jsr.apply_url,jsr.notice_url,jsr.deadline_at,jsr.deadline_raw,
        jsr.recruit_status,jsr.import_batch_id,jsr.source_row_number,
        raw.raw_record_id,raw.raw_company_name,raw.raw_company_alias,raw.raw_job_title,
        raw.raw_job_description,raw.raw_requirement,raw.raw_location,raw.raw_url,
        raw.raw_apply_url,raw.raw_deadline,raw.content_hash AS snapshot_hash
      FROM job_source_records jsr
      LEFT JOIN raw_job_source_record raw
        ON raw.source_id=jsr.source_id
       AND COALESCE(raw.batch_id,'')=COALESCE(jsr.import_batch_id,'')
       AND raw.row_number=jsr.source_row_number
      ORDER BY jsr.job_id,jsr.source_id,jsr.source_record_key""").fetchall()
    by_job = collections.defaultdict(list)
    for row in rows:
        by_job[str(row["job_id"])].append(dict(row))
    canonical_rows = connection.execute("""SELECT fsr.canonical_job_id,fsr.source_record_id,
        fsr.source_id,fsr.match_type,fsr.match_confidence,fsr.raw_url,
        raw.raw_company_name,raw.raw_company_alias,raw.raw_job_title,
        raw.raw_job_description,raw.raw_requirement,raw.raw_location,raw.raw_url AS source_url,
        raw.raw_apply_url,raw.raw_deadline,raw.content_hash AS snapshot_hash
      FROM fusion_source_job_record fsr
      JOIN raw_job_source_record raw ON raw.raw_record_id=fsr.raw_record_id
      ORDER BY fsr.canonical_job_id,fsr.source_record_id""").fetchall()
    by_canonical = collections.defaultdict(list)
    possible = collections.defaultdict(list)
    for row in canonical_rows:
        item = dict(row)
        by_canonical[str(row["canonical_job_id"])].append(item)
        if row["match_type"] == "POSSIBLE_MATCH":
            possible[str(row["canonical_job_id"])].append(item)
    return by_job, by_canonical, possible


def _job_audit(jobs, evidence_by_job, evidence_by_canonical, possible):
    def evidence(job):
        return evidence_by_job.get(str(job.get("root_job_id") or job["job_id"]), []) + \
            evidence_by_canonical.get(str(job.get("hybrid_canonical_job_id") or ""), [])

    def job_value(row, field):
        aliases = {
            "company": ("company", "raw_company_name", "raw_company_alias"),
            "position": ("position", "raw_job_title"),
            "location": ("location", "raw_location"),
            "requirements": ("requirements", "raw_requirement", "raw_job_description"),
            "apply_url": ("apply_url", "raw_apply_url", "notice_url", "raw_url", "source_url"),
            "deadline_at": ("deadline_at", "deadline_raw", "raw_deadline"),
        }[field]
        return next((_text(row.get(key)) for key in aliases if _text(row.get(key))), "")

    exact = _group(jobs, lambda row: (
        _norm(row["company"]), _norm(row["position"]), _norm(row["location"]),
        _norm(row["batch"]), _norm(row["jiebie_years"]), _url_key(row["apply_url"]),
        _norm(row["deadline_status"]), _norm(row["requirements"]),
    ))
    semantic = _group(jobs, lambda row: (
        _norm_name(row["company"]), _norm(row["position"]), _norm(row["location"]),
        _norm(row["batch"]), _url_key(row["apply_url"]),
    ))
    canonical = _group(
        [row for row in jobs if row.get("hybrid_canonical_job_id")],
        lambda row: (str(row["hybrid_canonical_job_id"]), _norm(row["position"]),
                     _norm(row["location"]), _url_key(row["apply_url"])),
    )
    placeholders = collections.Counter()
    placeholder_ids = collections.defaultdict(list)
    internal = []
    severe = []
    no_lineage = []
    recoverable = collections.Counter()
    recoverable_company_jobs = []
    truly_missing_company = []
    invalid_apply = []
    homepage_apply = []
    available_field_values = collections.defaultdict(dict)
    for job in jobs:
        rows = evidence(job)
        company = _text(job.get("company"))
        if company in MISSING_COMPANIES:
            label = company or "公司名称待确认"
            placeholders[label] += 1
            placeholder_ids[label].append(job["job_id"])
        # apply_url is an intentional public action link. URLs are leaks only
        # when they appear in ordinary business fields.
        leaking = {
            field: _text(job.get(field)) for field in (
                "company", "position", "location", "batch", "jiebie_years",
                "record_kind", "industry",
            ) if INTERNAL_RE.search(_text(job.get(field)))
        }
        if leaking:
            internal.append({"jobId": job["job_id"], "fields": leaking})
        missing = {
            field for field in ("company", "position", "location", "requirements", "apply_url")
            if (field == "company" and company in MISSING_COMPANIES) or
               (field != "company" and _missing(job.get(field)))
        }
        if len(missing) >= 4:
            severe.append({"jobId": job["job_id"], "missing": sorted(missing)})
        if not rows:
            no_lineage.append(job["job_id"])
        for field in ("company", "position", "location", "requirements", "apply_url", "deadline_at"):
            public_missing = (field == "company" and company in MISSING_COMPANIES) or _missing(job.get(field))
            values = sorted({job_value(row, field) for row in rows if job_value(row, field)})
            if public_missing and values:
                recoverable[field] += 1
                available_field_values[job["job_id"]][field] = values[:10]
        if company in MISSING_COMPANIES:
            candidates = sorted({job_value(row, "company") for row in rows
                                 if _real_company(job_value(row, "company"))})
            if candidates:
                recoverable_company_jobs.append({"jobId": job["job_id"], "candidates": candidates[:10]})
            else:
                truly_missing_company.append(job["job_id"])
        apply_url = _text(job.get("apply_url"))
        if not apply_url or not apply_url.lower().startswith(("http://", "https://")):
            invalid_apply.append(job["job_id"])
        elif (urlsplit(apply_url).path or "/").rstrip("/") in ("", "/"):
            homepage_apply.append(job["job_id"])
    possible_public = collections.defaultdict(set)
    canonical_to_public = collections.defaultdict(set)
    for job in jobs:
        if job.get("hybrid_canonical_job_id"):
            canonical_to_public[str(job["hybrid_canonical_job_id"])].add(job["job_id"])
    for canonical_id in possible:
        possible_public[canonical_id].update(canonical_to_public.get(canonical_id, set()))
    possible_multi = {key: values for key, values in possible_public.items() if len(values) > 1}
    status_unknown_open = [row["job_id"] for row in jobs
                           if row.get("deadline_status") == "UNKNOWN"
                           and row.get("user_display_status") == "OPEN"]
    closed_open = [row["job_id"] for row in jobs
                   if row.get("deadline_status") in ("EXPIRED", "OFFICIAL_CLOSED")
                   and row.get("user_display_status") in ("OPEN", "CLOSING_SOON")]
    return {
        "totals": {"publicJobs": len(jobs), "activePublicJobs": sum(
            row.get("deadline_status") not in ("EXPIRED", "OFFICIAL_CLOSED") for row in jobs)},
        "duplicates": {
            "exactPublicCard": _group_stats(exact),
            "sameCompanyTitleLocationBatchApply": _group_stats(semantic),
            "canonicalMergedStillRepeated": _group_stats(canonical),
            "possibleMatchMultiplePublicRows": {
                "groups": len(possible_multi), "rows": sum(len(v) for v in possible_multi.values())},
            "samples": {
                "exactPublicCard": _samples(exact, lambda row: row["job_id"]),
                "semantic": _samples(semantic, lambda row: row["job_id"]),
                "canonical": _samples(canonical, lambda row: row["job_id"]),
            },
        },
        "companyPlaceholders": {
            "counts": dict(placeholders),
            "uniquePlaceholderTexts": len(placeholders),
            "jobsWithSourceCompanyName": len(recoverable_company_jobs),
            "jobsTrulyWithoutTrustedCompanyName": len(truly_missing_company),
            "distinctUnderlyingCompanyCandidates": len({candidate for row in recoverable_company_jobs
                                                          for candidate in row["candidates"]}),
            "samples": recoverable_company_jobs[:100],
        },
        "quality": {
            "titleMissing": sum(_missing(row.get("position")) for row in jobs),
            "sourceAndLineageMissing": len(no_lineage),
            "severelyBlank": len(severe),
            "internalTokenRows": len(internal),
            "invalidOrMissingApplyUrl": len(invalid_apply),
            "homepageOnlyApplyUrl": len(homepage_apply),
            "unknownIncorrectlyOpen": len(status_unknown_open),
            "closedOrExpiredIncorrectlyOpen": len(closed_open),
            "sourceFieldAvailableButPublicMissing": dict(recoverable),
            "sourceBackfillCandidateRows": len(available_field_values),
            "samples": {
                "severelyBlank": severe[:100],
                "internal": internal[:100],
                "recoverable": [
                    {"jobId": key, "fields": value}
                    for key, value in list(available_field_values.items())[:100]
                ],
            },
        },
    }


def _load_companies(connection, store):
    cte = store._employer_catalog_cte(hybrid=True)
    sql = cte + """, company_sets AS (
      SELECT company_key(company) AS company_key,
             COUNT(*) AS job_rows,COUNT(DISTINCT job_id) AS unique_job_rows,
             MD5(STRING_AGG(job_id,',' ORDER BY job_id)) AS job_set_hash,
             STRING_AGG(job_id,',' ORDER BY job_id) AS job_ids
        FROM company_jobs GROUP BY company_key(company)
    ), registry AS (
      SELECT company_id,STRING_AGG(DISTINCT careers_url,',' ORDER BY careers_url)
               FILTER (WHERE TRIM(COALESCE(careers_url,''))<>'') AS careers_urls,
             STRING_AGG(DISTINCT company_name,'|' ORDER BY company_name)
               FILTER (WHERE TRIM(COALESCE(company_name,''))<>'') AS registry_names,
             COUNT(*) AS registry_rows
        FROM company_source_registry GROUP BY company_id
    ), evidence AS (
      SELECT company_id,STRING_AGG(DISTINCT evidence_url,',' ORDER BY evidence_url)
               FILTER (WHERE TRIM(COALESCE(evidence_url,''))<>'') AS evidence_urls,
             STRING_AGG(DISTINCT company_name,'|' ORDER BY company_name)
               FILTER (WHERE TRIM(COALESCE(company_name,''))<>'') AS evidence_names,
             COUNT(*) AS evidence_rows
        FROM company_source_evidence GROUP BY company_id
    ), aliases AS (
      SELECT employer_id,STRING_AGG(DISTINCT alias_name,'|' ORDER BY alias_name) AS alias_names,
             COUNT(*) AS alias_rows FROM employer_aliases GROUP BY employer_id
    )
    SELECT e.employer_id AS company_id,e.canonical_name,e.official_domain,e.parent_employer_id,
           e.entity_type,e.company_location,e.public_tier,e.public_quality_status,
           s.summary_text,s.summary_source,s.source_url AS summary_source_url,
           assets.company_name AS asset_name,assets.best_evidence_url,
           COALESCE(reg.registry_names,'') AS registry_names,COALESCE(reg.careers_urls,'') AS careers_urls,
           COALESCE(ev.evidence_names,'') AS evidence_names,COALESCE(ev.evidence_urls,'') AS evidence_urls,
           COALESCE(reg.registry_rows,0)+COALESCE(ev.evidence_rows,0) AS source_evidence_rows,
           COALESCE(al.alias_names,'') AS alias_names,COALESCE(al.alias_rows,0) AS alias_rows,
           COALESCE(sets.job_rows,0) AS job_rows,COALESCE(sets.unique_job_rows,0) AS unique_job_rows,
           COALESCE(sets.job_set_hash,'') AS job_set_hash,COALESCE(sets.job_ids,'') AS job_ids
      FROM employer_entities e
      LEFT JOIN company_public_summaries s ON s.company_key=e.employer_id
      LEFT JOIN company_source_assets assets ON assets.company_id=e.employer_id
      LEFT JOIN registry reg ON reg.company_id=e.employer_id
      LEFT JOIN evidence ev ON ev.company_id=e.employer_id
      LEFT JOIN aliases al ON al.employer_id=e.employer_id
      LEFT JOIN company_sets sets ON sets.company_key=e.employer_id
     ORDER BY e.employer_id"""
    return [dict(row) for row in connection.execute(sql).fetchall()]


def _company_audit(companies):
    public = [row for row in companies if row.get("public_tier") != "Q"]
    exact_name = _group(public, lambda row: (_norm(row["canonical_name"]),))
    normalized_name = _group(public, lambda row: (_norm_name(row["canonical_name"]),))
    same_entry_jobs = _group(public, lambda row: (
        _norm_name(row["canonical_name"]), _norm(row["careers_urls"]), row["job_set_hash"]),
    )
    full = _group(public, lambda row: (
        _norm(row["canonical_name"]), _norm(row["summary_text"]),
        _url_key(row["official_domain"]), _norm(row["careers_urls"]),
        _norm(row["company_location"]), row["job_set_hash"],
        hashlib.sha256(_norm(row["evidence_urls"]).encode()).hexdigest(),
    ))
    summaries = _group(public, lambda row: (_norm(row["summary_text"]),))
    placeholders = [row for row in public
                    if _text(row["canonical_name"]) in MISSING_COMPANIES]
    source_named_placeholder = []
    truly_missing = []
    internal = []
    empty = []
    alias_candidates = []
    for row in public:
        names = sorted({value for key in ("asset_name", "registry_names", "evidence_names", "alias_names")
                        for value in _text(row.get(key)).split("|") if _real_company(value)})
        if _text(row["canonical_name"]) in MISSING_COMPANIES:
            if names:
                source_named_placeholder.append({"companyId": row["company_id"], "names": names})
            else:
                truly_missing.append(row["company_id"])
        if INTERNAL_RE.search(_text(row["canonical_name"])):
            internal.append(row["company_id"])
        if not row["job_rows"] and not row["source_evidence_rows"] and not _real_company(row["canonical_name"]):
            empty.append(row["company_id"])
        if names and any(_norm_name(value) != _norm_name(row["canonical_name"]) for value in names):
            alias_candidates.append({"companyId": row["company_id"],
                                     "canonicalName": row["canonical_name"], "names": names})
    same_name_different = []
    for key, rows in normalized_name.items():
        signatures = {(row["official_domain"], row["careers_urls"], row["job_set_hash"]) for row in rows}
        if len(signatures) > 1:
            same_name_different.append({"name": key[0], "companyIds": [row["company_id"] for row in rows]})
    jd = []
    for row in companies:
        if not re.match(r"^京东(?:$|[-【2J]|物流|科技|零售|健康|工业|国际|五星|欧洲)",
                        _text(row["canonical_name"]), re.I):
            continue
        name = _text(row["canonical_name"])
        if JD_SUBJECT_RE.search(name):
            decision, reason = "keep", "name contains evidence of a distinct business/subsidiary subject"
        elif PROJECT_RE.search(name):
            decision, reason = "review", "recruitment project/campaign label; job set differs, so no forced entity merge"
        elif _norm_name(name) in ("京东", "京东jd"):
            decision, reason = "keep", "group-level name backed by its own source/job set"
        else:
            decision, reason = "review", "insufficient legal-subject evidence"
        jd.append({
            "companyId": row["company_id"], "rawName": name, "displayName": name,
            "officialDomain": row["official_domain"] or "", "careersEntry": row["careers_urls"] or "",
            "sourceEvidence": row["evidence_urls"] or row["best_evidence_url"] or "",
            "jobCount": int(row["job_rows"] or 0), "jobSetHash": row["job_set_hash"] or "",
            "confirmedDuplicate": False, "decision": decision, "reason": reason,
        })
    return {
        "totals": {"entities": len(companies), "publicCompanies": len(public),
                   "companySummaries": sum(bool(_text(row["summary_text"])) for row in companies)},
        "duplicates": {
            "exactDisplayName": _group_stats(exact_name),
            "normalizedDisplayName": _group_stats(normalized_name),
            "sameNameCareersEntryJobSet": _group_stats(same_entry_jobs),
            "fullyIdenticalPublicCompany": _group_stats(full),
            "duplicateSummaryText": _group_stats(summaries),
            "sameNameDifferentEvidenceGroups": len(same_name_different),
            "samples": {
                "fullyIdentical": _samples(full, lambda row: row["company_id"]),
                "sameNameEntryJobs": _samples(same_entry_jobs, lambda row: row["company_id"]),
                "sameNameDifferent": same_name_different[:100],
            },
        },
        "details": {
            "duplicateJobIds": sum(max(0, int(row["job_rows"]) - int(row["unique_job_rows"]))
                                   for row in public),
            "companiesWithDuplicateJobIds": sum(row["job_rows"] != row["unique_job_rows"] for row in public),
            "sameEntityDifferentNameCandidates": len(alias_candidates),
            "emptyCompanies": len(empty),
            "internalNameRows": len(internal),
            "summaryRowsWithRepeatedText": _group_stats(summaries)["rows"],
        },
        "companyNameSemantics": {
            "placeholderRows": len(placeholders),
            "placeholderWithSourceName": len(source_named_placeholder),
            "trulyWithoutTrustedName": len(truly_missing),
            "distinctPlaceholderEntities": len({row["company_id"] for row in placeholders}),
            "sourceNamedSamples": source_named_placeholder[:100],
            "searchFieldsBefore": ["employer_entities.canonical_name", "employer_entities.industry"],
            "displayFieldsBefore": ["employer_entities.canonical_name"],
            "aliasOrSourceNamesIndexedBefore": False,
            "placeholderIsStructuredStatusBefore": False,
        },
        "jingdong": jd,
    }


def _render_markdown(report):
    jobs = report["jobs"]
    companies = report["companies"]
    return "\n".join((
        "# P0 public quality audit (before)", "",
        "> Full-catalog, read-only audit against jobradar_local@127.0.0.1:55441.", "",
        "## Baseline", "",
        f"- Public jobs: **{jobs['totals']['publicJobs']:,}**",
        f"- Active public jobs: **{jobs['totals']['activePublicJobs']:,}**",
        f"- Employer entities: **{companies['totals']['entities']:,}**",
        f"- Public companies: **{companies['totals']['publicCompanies']:,}**", "",
        "## P0 findings", "",
        f"- Exact duplicate public job cards: **{jobs['duplicates']['exactPublicCard']['extraRows']:,}** extra rows",
        f"- Semantic duplicate public jobs: **{jobs['duplicates']['sameCompanyTitleLocationBatchApply']['extraRows']:,}** extra rows",
        f"- Fully identical public companies: **{companies['duplicates']['fullyIdenticalPublicCompany']['extraRows']:,}** extra rows",
        f"- Company detail duplicate job ids: **{companies['details']['duplicateJobIds']:,}**",
        f"- Severely blank jobs: **{jobs['quality']['severelyBlank']:,}**",
        f"- Jobs with source-backed missing fields: **{jobs['quality']['sourceBackfillCandidateRows']:,}**",
        f"- Placeholder company jobs with a source name: **{jobs['companyPlaceholders']['jobsWithSourceCompanyName']:,}**",
        f"- Public placeholder company entities with a source name: **{companies['companyNameSemantics']['placeholderWithSourceName']:,}**",
        f"- Public internal-token company names: **{companies['details']['internalNameRows']:,}**", "",
        "The JSON companion contains all counts, definitions, samples, evidence candidates, and every Jingdong-related entity conclusion.", "",
    ))


def _sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _baseline(connection, jobs, companies):
    status = subprocess.check_output(
        ["git", "status", "--short"], cwd=ROOT, text=True).splitlines()
    ahead_behind = subprocess.check_output(
        ["git", "rev-list", "--left-right", "--count", "@{upstream}...HEAD"],
        cwd=ROOT, text=True,
    ).strip().split()
    pids = {}
    for port in (55441, 38081, 18294):
        result = subprocess.run(
            ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"],
            cwd=ROOT, text=True, capture_output=True, check=False,
        )
        pids[str(port)] = sorted({int(value) for value in result.stdout.split()})
    accounts = [dict(row) for row in connection.execute("""SELECT email,role,membership_tier,
        MD5(pwd_hash) AS pwd_hash_secondary_fingerprint FROM users
        WHERE email IN ('286512146@qq.com','chowyeeh@qq.com','faymeg@qq.com')
        ORDER BY email""").fetchall()]
    backups = sorted(
        (path for path in (ROOT / ".runtime" / "backups").glob("jobradar_local*.dump")
         if path.stat().st_size > 0),
        key=lambda path: path.stat().st_mtime,
    )
    backup = backups[-1] if backups else None
    backup_report = None
    if backup:
        toc = subprocess.check_output(["pg_restore", "-l", str(backup)], text=True)
        backup_report = {
            "path": str(backup.relative_to(ROOT)),
            "bytes": backup.stat().st_size,
            "sha256": _sha256(backup),
            "tocEntries": sum(1 for line in toc.splitlines()
                              if line and not line.startswith(";")),
            "tocHeader": [line for line in toc.splitlines() if line.startswith(";")][:12],
        }
    return {
        "head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "branch": subprocess.check_output(
            ["git", "branch", "--show-current"], cwd=ROOT, text=True).strip(),
        "ahead": int(ahead_behind[1]), "behind": int(ahead_behind[0]),
        "trackedChanges": [line for line in status if not line.startswith("??")],
        "untrackedChanges": [line[3:] for line in status if line.startswith("??")],
        "servicePids": pids,
        "fixedAccounts": accounts,
        "apiProjectionTotals": {"jobs": len(jobs),
                                "companies": sum(row.get("public_tier") != "Q" for row in companies)},
        "latestValidLocalBackup": backup_report,
    }


def main():
    args = _args()
    _validate_target(args.database_url)
    separator = "&" if "?" in args.database_url else "?"
    os.environ.update({
        "DATABASE_BACKEND": "postgresql",
        "DATABASE_URL": args.database_url + separator + "options=-c%20default_transaction_read_only%3Don",
        "DB_STATEMENT_TIMEOUT": "0",
        "DB_POOL_MIN_SIZE": "1",
        "DB_POOL_MAX_SIZE": "2",
    })
    import db
    import store

    connection = store.conn()
    try:
        identity = dict(connection.execute(
            "SELECT current_database() database,inet_server_addr()::text host,"
            "inet_server_port() port,current_setting('transaction_read_only') read_only"
        ).fetchone())
        if (identity["database"], identity["port"], identity["read_only"]) != (
                "jobradar_local", 55441, "on"):
            raise RuntimeError(f"database identity/read-only mismatch: {identity}")
        jobs = _load_jobs(connection, store)
        evidence_by_job, evidence_by_canonical, possible = _load_job_evidence(connection)
        companies = _load_companies(connection, store)
        counts = {table: int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                  for table in ("jobs", "job_source_records", "job_openings",
                                "fusion_canonical_jobs", "fusion_source_job_record",
                                "employer_entities", "company_public_summaries")}
        frozen_baseline = _baseline(connection, jobs, companies)
    finally:
        connection.close()
    report = {
        "schemaVersion": "jobradar.p0-public-quality-audit/v1",
        "generatedAt": dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat(),
        "mode": "read_only", "database": identity,
        "git": {
            "branch": subprocess.check_output(["git", "branch", "--show-current"], cwd=ROOT, text=True).strip(),
            "head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        },
        "tableCounts": counts,
        "frozenBaseline": frozen_baseline,
        "jobs": _job_audit(jobs, evidence_by_job, evidence_by_canonical, possible),
        "companies": _company_audit(companies),
        "pagination": {
            "jobIdsUniqueAcrossFullProjection": len({row["job_id"] for row in jobs}) == len(jobs),
            "companyIdsUniqueAcrossFullProjection": len({row["company_id"] for row in companies}) == len(companies),
            "jobStableTieBreaker": "job_id",
            "companyStableTieBreaker": "company,company_key",
        },
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n",
                      encoding="utf-8")
    output.with_suffix(".md").write_text(_render_markdown(report), encoding="utf-8")
    print(json.dumps({
        "status": "PASS", "output": str(output), "database": identity,
        "jobTotals": report["jobs"]["totals"], "companyTotals": report["companies"]["totals"],
        "jobDuplicateExtras": report["jobs"]["duplicates"]["exactPublicCard"]["extraRows"],
        "companyDuplicateExtras": report["companies"]["duplicates"]["fullyIdenticalPublicCompany"]["extraRows"],
    }, ensure_ascii=False, indent=2))
    db.close_pool()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
