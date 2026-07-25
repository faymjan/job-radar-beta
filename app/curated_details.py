# -*- coding: utf-8 -*-
"""Import a small, auditable registry of official job-detail evidence.

This is a fallback for high-value official pages that are public and indexable
but render a bot/interstitial shell to the normal enrichment fetcher.  Every
entry must match the existing job id, company, position and official URL before
it can enrich a record.  The registry never creates jobs.
"""
import hashlib
import json
import os
import urllib.parse

import job_translation
import store


DEFAULT_PATH = os.path.join(os.path.dirname(__file__), "curated_job_details.json")


def _canonical_url(value):
    parsed = urllib.parse.urlparse(str(value or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return ""
    path = parsed.path.rstrip("/") or "/"
    return urllib.parse.urlunparse((parsed.scheme.lower(), parsed.netloc.lower(), path, "", "", ""))


def apply_registry(path=DEFAULT_PATH):
    with open(path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    entries = payload.get("details", []) if isinstance(payload, dict) else []
    report = {"registered": len(entries), "applied": 0, "unchanged": 0, "rejected": 0}
    c = store.conn()
    try:
        for entry in entries:
            if not isinstance(entry, dict):
                report["rejected"] += 1
                continue
            job_id = str(entry.get("job_id") or "").strip()
            row = c.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if not row:
                report["rejected"] += 1
                continue
            job = dict(row)
            source_url = _canonical_url(entry.get("source_url"))
            if (job.get("company") or "").strip() != str(entry.get("company") or "").strip():
                report["rejected"] += 1
                continue
            if (job.get("position") or "").strip() != str(entry.get("position") or "").strip():
                report["rejected"] += 1
                continue
            if not source_url or source_url != _canonical_url(job.get("apply_url")):
                report["rejected"] += 1
                continue
            description = str(entry.get("description_en") or "").strip()
            requirements_zh = str(entry.get("requirements_zh") or "").strip()
            if len(description) < 120 or len(requirements_zh) < 80:
                report["rejected"] += 1
                continue
            verified_on = str(entry.get("verified_on") or "").strip()
            evidence = json.dumps({
                "method": "curated_official_page",
                "matched_fields": ["description"],
                "official_title": str(entry.get("official_title") or "").strip(),
                "verified_on": verified_on,
            }, ensure_ascii=False)
            content_hash = hashlib.sha256(description.encode("utf-8")).hexdigest()
            existing = c.execute(
                "SELECT content_hash FROM job_enrichments WHERE job_id=?", (job_id,)
            ).fetchone()
            translation_hash = job_translation.source_hash(
                job.get("company"), job.get("position"), description)
            c.execute("""INSERT INTO job_enrichments(
                job_id,source_url,page_title,description,salary_text,education_text,
                experience_text,employment_type,skills,date_posted,valid_through,status,
                http_status,evidence,content_hash,fetched_at,error_code
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
              ON CONFLICT(job_id) DO UPDATE SET
                source_url=excluded.source_url,page_title=excluded.page_title,
                description=excluded.description,salary_text=excluded.salary_text,
                education_text=excluded.education_text,experience_text=excluded.experience_text,
                employment_type=excluded.employment_type,skills=excluded.skills,
                date_posted=excluded.date_posted,valid_through=excluded.valid_through,
                status=excluded.status,http_status=excluded.http_status,evidence=excluded.evidence,
                content_hash=excluded.content_hash,fetched_at=excluded.fetched_at,
                error_code=excluded.error_code""", (
                job_id, source_url, str(entry.get("official_title") or "").strip(),
                description, "", "", "", "", "[]", "", "", "enriched", 200,
                evidence, content_hash, store.now_iso(), "",
            ))
            previous_translation = c.execute(
                "SELECT company_zh,position_zh FROM job_translations WHERE job_id=?", (job_id,)
            ).fetchone()
            c.execute("""INSERT INTO job_translations(
                job_id,source_hash,company_zh,position_zh,requirements_zh,translation_mode,updated_at
            ) VALUES(?,?,?,?,?,?,?) ON CONFLICT(job_id) DO UPDATE SET
                source_hash=excluded.source_hash,company_zh=excluded.company_zh,
                position_zh=excluded.position_zh,requirements_zh=excluded.requirements_zh,
                translation_mode=excluded.translation_mode,updated_at=excluded.updated_at""", (
                job_id, translation_hash,
                (previous_translation["company_zh"] if previous_translation else ""),
                (previous_translation["position_zh"] if previous_translation else ""),
                requirements_zh, "official_curated_zh", store.now_iso(),
            ))
            if existing and existing["content_hash"] == content_hash:
                report["unchanged"] += 1
            else:
                report["applied"] += 1
        c.commit()
    finally:
        c.close()
    return report
