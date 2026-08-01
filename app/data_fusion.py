# -*- coding: utf-8 -*-
"""Multi-source job asset fusion.

The fusion layer is deliberately separate from the production ``jobs`` and
``job_source_records`` tables.  It is append-friendly, deterministic and can
be re-run without deleting or changing any production row.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import re
from collections import defaultdict
from difflib import SequenceMatcher
from itertools import combinations
from urllib.parse import urlsplit

import config
import store


MATCH_TYPES = ("EXACT_MATCH", "HIGH_CONFIDENCE", "POSSIBLE_MATCH", "NO_MATCH")
QUALITY_LEVELS = ("A", "B", "C", "D")


def _stable_id(prefix: str, *parts) -> str:
    raw = "\x1f".join(str(part or "") for part in parts)
    return f"{prefix}_{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:28]}"


def _text(value) -> str:
    return str(value or "").strip()


def _compact(value) -> str:
    return re.sub(r"[\W_]+", "", _text(value).lower(), flags=re.UNICODE)


def _norm_title(value) -> str:
    text = _text(value).lower()
    text = re.sub(r"\([^)]*\)|（[^）]*）", " ", text)
    text = re.sub(r"[\s·•・,，、;；/\\|｜:_：\-—]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _norm_location(value) -> str:
    text = _text(value).lower()
    return re.sub(r"[\s,，、;；/\\|｜]+", " ", text).strip()


def _body_fingerprint(*values) -> str:
    body = "\n".join(re.sub(r"\s+", " ", _text(v).lower()) for v in values if _text(v))
    return hashlib.sha256(body.encode("utf-8")).hexdigest() if body else ""


def _source_name(source_id: str) -> str:
    for item in getattr(config, "SOURCES", []):
        if item.get("id") == source_id:
            return item.get("name") or source_id
    return source_id


def _is_official_source(source_id: str, official_source_ids=None) -> bool:
    if source_id.startswith(("ats:", "ncss", "official:", "gov:", "university:")):
        return True
    return source_id in (official_source_ids or set())


def _parse_payload(raw_json, fallback=None):
    if isinstance(raw_json, dict):
        return dict(raw_json)
    try:
        value = json.loads(raw_json or "{}")
        return value if isinstance(value, dict) else {}
    except (TypeError, ValueError):
        return dict(fallback or {})


def _source_record_payload(source_row, job_row):
    payload = _parse_payload(source_row["raw_json"])
    for key, value in {
        "company": source_row["company"] or job_row["company"],
        "position": source_row["position"] or job_row["position"],
        "location": source_row["location"] or job_row["location"],
        "requirements": source_row["requirements"] or job_row["requirements"],
        "apply_url": source_row["apply_url"] or job_row["apply_url"],
        "notice_url": source_row["notice_url"] or job_row["notice_url"],
        "deadline_at": source_row["deadline_at"] or job_row["deadline_at"],
        "deadline_raw": source_row["deadline_raw"] or job_row["deadline_raw"],
        "batch": source_row["batch"] or job_row["batch"],
    }.items():
        if key not in payload or payload.get(key) in (None, ""):
            payload[key] = value
    payload.setdefault("job_id", job_row["job_id"])
    payload.setdefault("source_id", source_row["source_id"])
    payload.setdefault("company_nature", source_row["company_nature"] or job_row["company_nature"])
    payload.setdefault("salary", job_row["salary"] if "salary" in job_row.keys() else "")
    payload.setdefault("description", job_row["requirements"])
    return payload


def _source_batches(c, source_rows):
    counts = defaultdict(lambda: {"count": 0, "success": 0, "failed": 0})
    for row in source_rows:
        batch_id = row["import_batch_id"] or f"legacy-preserved:{row['source_id']}"
        key = (row["source_id"], batch_id)
        counts[key]["count"] += 1
        counts[key]["success"] += 1
    existing = {
        (row["source_id"], row["import_batch_id"]): row
        for row in c.execute("SELECT * FROM source_import_batches").fetchall()
    }
    now = store.now_iso()
    for (source_id, batch_id), stats in counts.items():
        old = existing.get((source_id, batch_id))
        filename = (old["source_filename"] if old else None) or f"legacy-source-{source_id}"
        file_hash = old["source_file_hash"] if old else None
        imported_at = (old["imported_at"] if old else None) or now
        source_name = _source_name(source_id)
        c.execute(
            """INSERT INTO source_import_batch(
                 batch_id,source_id,source_name,file_name,file_hash,import_time,
                 record_count,success_count,failure_count,status,operator,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(batch_id) DO UPDATE SET
                 record_count=excluded.record_count,
                 success_count=excluded.success_count,
                 failure_count=excluded.failure_count,
                 file_name=COALESCE(source_import_batch.file_name,excluded.file_name),
                 file_hash=COALESCE(source_import_batch.file_hash,excluded.file_hash)""",
            (batch_id, source_id, source_name, filename, file_hash, imported_at,
             stats["count"], stats["success"], stats["failed"], "COMPLETE",
             "legacy_backfill", now),
        )
    return counts


def backfill_raw_repository(c, limit=0):
    """Copy every preserved source row into the immutable raw warehouse."""
    sql = """SELECT r.*,j.company AS job_company,j.position AS job_position,
                    j.location AS job_location,j.requirements AS job_requirements,
                    j.apply_url AS job_apply_url,j.notice_url AS job_notice_url,
                    j.deadline_at AS job_deadline_at,j.deadline_raw AS job_deadline_raw,
                    j.batch AS job_batch,j.company_nature AS job_company_nature
               FROM job_source_records r
               JOIN jobs j ON j.job_id=r.job_id
              ORDER BY r.source_id,r.job_id"""
    params = []
    if limit:
        sql += " LIMIT ?"
        params.append(max(1, int(limit)))
    rows = c.execute(sql, params).fetchall()
    _source_batches(c, rows)
    now = store.now_iso()
    inserted = updated = 0
    raw_ids = {}
    for row in rows:
        payload = _source_record_payload(row, row)
        payload_json = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        content_hash = hashlib.sha256(payload_json.encode("utf-8")).hexdigest()
        batch_id = row["import_batch_id"] or f"legacy-preserved:{row['source_id']}"
        raw_id = _stable_id("raw", row["source_id"], batch_id, row["job_id"], content_hash)
        raw_ids[(row["source_id"], batch_id, row["job_id"])] = raw_id
        cur = c.execute(
            """INSERT INTO raw_job_source_record(
                 raw_record_id,source_id,batch_id,source_file_name,sheet_name,row_number,
                 raw_company_name,raw_company_alias,raw_job_title,raw_job_description,
                 raw_requirement,raw_location,raw_salary,raw_url,raw_apply_url,
                 raw_publish_time,raw_deadline,raw_tags,raw_payload,import_time,
                 content_hash,first_seen_at,last_seen_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT DO NOTHING""",
            (raw_id, row["source_id"], batch_id, row["source_filename"],
             row["sheet_name"] if "sheet_name" in row.keys() else None,
             row["source_row_number"], row["company"] or row["job_company"], None,
             row["position"] or row["job_position"], payload.get("description") or "",
             row["requirements"] or row["job_requirements"], row["location"] or row["job_location"],
             payload.get("salary") or "", row["notice_url"] or row["job_notice_url"],
             row["apply_url"] or row["job_apply_url"], row["first_seen_at"],
             row["deadline_raw"] or row["job_deadline_raw"], row["batch"] or row["job_batch"],
             payload_json, row["imported_at"] or now, content_hash,
             row["first_seen_at"] or row["imported_at"] or now,
             row["last_seen_at"] or row["imported_at"] or now),
        )
        if cur.rowcount:
            inserted += 1
        else:
            c.execute(
                """UPDATE raw_job_source_record
                      SET last_seen_at=?,import_time=?
                    WHERE raw_record_id=?""",
                (row["last_seen_at"] or now, row["imported_at"] or now, raw_id),
            )
            updated += 1
    return {
        "rows": len(rows), "inserted": inserted, "updated": updated,
        "raw_ids": raw_ids,
    }


def _pilot_job_ids(c, company_limit=100, job_limit=5000):
    company_sql = """SELECT company_key(j.company) employer_id,COUNT(DISTINCT j.job_id) job_count
             FROM job_source_records r JOIN jobs j ON j.job_id=r.job_id
            WHERE TRIM(COALESCE(j.company,''))<>''
            GROUP BY company_key(j.company)
            ORDER BY job_count DESC,employer_id"""
    company_params = ()
    if company_limit is not None and int(company_limit) > 0:
        company_sql += " LIMIT ?"
        company_params = (int(company_limit),)
    company_rows = c.execute(company_sql, company_params).fetchall()
    employer_ids = {row["employer_id"] for row in company_rows}
    if not employer_ids:
        return employer_ids, []
    placeholders = ",".join("?" for _ in employer_ids)
    job_sql = f"""SELECT j.job_id FROM jobs j
             WHERE company_key(j.company) IN ({placeholders})
             ORDER BY COALESCE(j.last_change_at,j.first_seen_at) DESC,j.job_id"""
    job_params = tuple(sorted(employer_ids))
    if job_limit is not None and int(job_limit) > 0:
        job_sql += " LIMIT ?"
        job_params += (int(job_limit),)
    rows = c.execute(job_sql, job_params).fetchall()
    return employer_ids, [row["job_id"] for row in rows]


def _ensure_employer_mapping(c, company_name, now):
    name = _text(company_name)
    raw_id = _stable_id("rawco", name)
    compact = store.company_key(name) if name else ""
    exact = c.execute(
        "SELECT employer_id,canonical_name FROM employer_entities WHERE employer_id=?",
        (compact,),
    ).fetchone() if compact else None
    match_type, confidence, employer_id, evidence, review = (
        "EXACT_NAME", 1.0, exact["employer_id"] if exact else None,
        {"method": "company_key_exact"} if exact else {}, 0 if exact else 1)
    if not exact and name:
        aliases = c.execute(
            """SELECT employer_id,alias_name,confidence FROM employer_aliases
                WHERE normalized_alias=? ORDER BY confidence DESC LIMIT 5""",
            (compact,),
        ).fetchall()
        if aliases:
            candidate = aliases[0]
            employer_id = candidate["employer_id"]
            confidence = min(float(candidate["confidence"] or 0), 0.96)
            match_type = "ALIAS"
            evidence = {"method": "alias", "alias": candidate["alias_name"]}
            review = 0 if confidence >= 0.95 else 1
    if not employer_id:
        # Do not create a guessed employer. Keep the candidate auditable.
        match_type, confidence, review = "PENDING_REVIEW", 0.0, 1
        evidence = {"method": "no_canonical_employer", "raw_name": name}
    c.execute(
        """INSERT INTO employer_entity_mapping(
             raw_company_id,canonical_employer_id,raw_company_name,match_type,
             confidence,evidence,review_required,created_at,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?)
           ON CONFLICT(raw_company_id) DO UPDATE SET
             canonical_employer_id=COALESCE(excluded.canonical_employer_id,
                                            employer_entity_mapping.canonical_employer_id),
             match_type=excluded.match_type,confidence=excluded.confidence,
             evidence=excluded.evidence,review_required=excluded.review_required,
             updated_at=excluded.updated_at""",
        (raw_id, employer_id, name, match_type, confidence,
         json.dumps(evidence, ensure_ascii=False), review, now, now),
    )
    return employer_id, raw_id, match_type, confidence, evidence, review


def _record_from_raw(raw, job):
    payload = _parse_payload(raw["raw_payload"])
    return {
        "raw_record_id": raw["raw_record_id"],
        "source_id": raw["source_id"],
        "company": raw["raw_company_name"] or job["company"],
        "title": raw["raw_job_title"] or job["position"],
        "description": raw["raw_job_description"] or payload.get("description") or "",
        "requirement": raw["raw_requirement"] or job["requirements"] or "",
        "location": raw["raw_location"] or job["location"] or "",
        "salary": raw["raw_salary"] or payload.get("salary") or "",
        "url": raw["raw_url"] or "",
        "apply_url": raw["raw_apply_url"] or job["apply_url"] or "",
        "official_url": job["notice_url"] or "",
        "deadline": raw["raw_deadline"] or job["deadline_at"] or "",
        "publish_time": raw["raw_publish_time"] or job["first_seen_at"] or "",
        "last_seen": raw["last_seen_at"] or raw["import_time"] or "",
        "job_id": job["job_id"],
        "requisition_id": job["requisition_id"] or "",
        "source_job_id": job["source_job_id"] or "",
        "employer_id": store.company_key(raw["raw_company_name"] or job["company"]),
    }


def _official_source_ids(c):
    return {
        row["source_id"] for row in c.execute(
            """SELECT source_id FROM company_source_registry
               WHERE review_status IN ('verified','approved')"""
        ).fetchall()
    }


def _source_record_id(raw_id):
    return _stable_id("srcjob", raw_id)


def _url_key(value):
    try:
        return store.canonical_job_url(value)
    except Exception:
        return _text(value)


def _match_candidate(record, candidates):
    """Return (canonical_id, match_type, confidence, evidence)."""
    title = _norm_title(record["title"])
    location = _norm_location(record["location"])
    url = _url_key(record["apply_url"] or record["url"])
    body = _body_fingerprint(record["description"], record["requirement"])
    best = None
    for candidate in candidates:
        if url and candidate["url"] and url == candidate["url"]:
            return candidate["id"], "EXACT_MATCH", 1.0, {"reason": "canonical_url"}
        candidate_title = _norm_title(candidate["title"])
        candidate_location = _norm_location(candidate["location"])
        if not title or not candidate_title:
            continue
        title_ratio = SequenceMatcher(None, title, candidate_title).ratio()
        location_match = bool(location and candidate_location and (
            location == candidate_location or location in candidate_location
            or candidate_location in location))
        body_match = bool(body and candidate["body"] and body == candidate["body"])
        if title == candidate_title and location_match:
            score = 0.96 if body_match else 0.93
            item = (score, candidate, "HIGH_CONFIDENCE", {
                "reason": "title_location", "body_match": body_match})
        elif title_ratio >= 0.91 and location_match:
            item = (0.88, candidate, "HIGH_CONFIDENCE", {
                "reason": "title_similarity_location", "title_ratio": round(title_ratio, 4)})
        elif title_ratio >= 0.78 and (location_match or not location or not candidate_location):
            item = (0.78 * title_ratio, candidate, "POSSIBLE_MATCH", {
                "reason": "possible_title_similarity", "title_ratio": round(title_ratio, 4)})
        else:
            continue
        if best is None or item[0] > best[0]:
            best = item
    if best:
        return best[1]["id"], best[2], best[0], best[3]
    return None, "NO_MATCH", 0.0, {"reason": "no_safe_match"}


def _field_value(record, field):
    mapping = {
        "canonical_title": "title", "location": "location",
        "job_description": "description", "requirement": "requirement",
        "salary": "salary", "application_url": "apply_url",
        "official_url": "official_url",
    }
    return _text(record.get(mapping[field]))


def _quality_for_group(records, official_ids, now):
    sources = {r["source_id"] for r in records}
    official = any(_is_official_source(s, official_ids) for s in sources)
    source_trust = 100 if official else (78 if len(sources) >= 2 else 55)
    fields = ("title", "location", "description", "requirement", "salary", "apply_url")
    complete = sum(bool(_text(r.get(f))) for r in records for f in fields)
    completeness = min(100.0, complete / max(1, len(records) * len(fields)) * 100)
    freshness = 100.0 if any(_text(r.get("last_seen"))[:10] >= store.today_str() for r in records) else 70.0
    consistency = 100.0
    for field in ("title", "location"):
        values = {_norm_title(r.get(field)) if field == "title" else _norm_location(r.get(field))
                  for r in records if _text(r.get(field))}
        if len(values) > 1:
            consistency -= min(25, 10 * (len(values) - 1))
    official_score = 100.0 if official else (35.0 if any(_url_key(r.get("apply_url")) for r in records) else 0.0)
    score = round(source_trust * .30 + completeness * .25 + freshness * .20
                  + consistency * .15 + official_score * .10, 2)
    level = "A" if score >= 82 else ("B" if score >= 65 else ("C" if score >= 45 else "D"))
    return {
        "source_trust_score": round(source_trust, 2),
        "field_completeness_score": round(completeness, 2),
        "freshness_score": round(freshness, 2),
        "consistency_score": round(consistency, 2),
        "official_verification_score": round(official_score, 2),
        "quality_score": score, "quality_level": level,
        "evidence": {"sources": sorted(sources), "official": official},
    }


def _upsert_canonical(c, canonical_id, employer_id, records, now, official_ids):
    # Prefer official sources, then the richest record, while retaining all raw rows.
    ordered = sorted(
        records,
        key=lambda r: (
            _is_official_source(r["source_id"], official_ids),
            sum(bool(_text(r.get(k))) for k in ("title", "location", "description",
                                                 "requirement", "salary", "apply_url")),
            _text(r.get("last_seen")),
        ),
        reverse=True,
    )
    best = ordered[0]
    quality = _quality_for_group(records, official_ids, now)
    values = {
        "canonical_title": best["title"] or "待确认岗位",
        "department": "",
        "job_family": "",
        "location": best["location"],
        "employment_type": "",
        "job_description": next((_text(r["description"]) for r in ordered if _text(r["description"])), ""),
        "requirement": next((_text(r["requirement"]) for r in ordered if _text(r["requirement"])), ""),
        "salary": next((_text(r["salary"]) for r in ordered if _text(r["salary"])), ""),
        "application_url": next((_text(r["apply_url"]) for r in ordered if _text(r["apply_url"])), ""),
        "official_url": next((_text(r["official_url"]) for r in ordered if _text(r["official_url"])), ""),
        "source_count": len({r["source_id"] for r in records}),
        "quality_score": quality["quality_score"],
        "quality_level": quality["quality_level"],
        "first_seen_at": min((_text(r["publish_time"]) for r in records if _text(r["publish_time"])),
                             default=now),
        "last_seen_at": max((_text(r["last_seen"]) for r in records if _text(r["last_seen"])),
                            default=now),
    }
    c.execute(
        """INSERT INTO fusion_canonical_jobs(
             canonical_job_id,canonical_employer_id,canonical_title,department,job_family,
             location,employment_type,job_description,requirement,salary,application_url,
             official_url,source_count,quality_score,quality_level,first_seen_at,last_seen_at,
             job_status,production_job_id,created_at,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'ACTIVE',?,?,?)
           ON CONFLICT(canonical_job_id) DO UPDATE SET
             canonical_title=excluded.canonical_title,location=excluded.location,
             job_description=excluded.job_description,requirement=excluded.requirement,
             salary=excluded.salary,application_url=excluded.application_url,
             official_url=excluded.official_url,source_count=excluded.source_count,
             quality_score=excluded.quality_score,quality_level=excluded.quality_level,
             first_seen_at=excluded.first_seen_at,last_seen_at=excluded.last_seen_at,
             production_job_id=COALESCE(fusion_canonical_jobs.production_job_id,
                                       excluded.production_job_id),
             updated_at=excluded.updated_at""",
        (canonical_id, employer_id, values["canonical_title"], values["department"],
         values["job_family"], values["location"], values["employment_type"],
         values["job_description"], values["requirement"], values["salary"],
         values["application_url"], values["official_url"], values["source_count"],
         values["quality_score"], values["quality_level"], values["first_seen_at"],
         values["last_seen_at"], best["job_id"], now, now),
    )
    c.execute(
        """INSERT INTO job_quality_scores(
             job_id,source_trust_score,field_completeness_score,freshness_score,
             consistency_score,official_verification_score,quality_score,quality_level,
             evidence,calculated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(job_id) DO UPDATE SET
             source_trust_score=excluded.source_trust_score,
             field_completeness_score=excluded.field_completeness_score,
             freshness_score=excluded.freshness_score,
             consistency_score=excluded.consistency_score,
             official_verification_score=excluded.official_verification_score,
             quality_score=excluded.quality_score,quality_level=excluded.quality_level,
             evidence=excluded.evidence,calculated_at=excluded.calculated_at""",
        (canonical_id, quality["source_trust_score"], quality["field_completeness_score"],
         quality["freshness_score"], quality["consistency_score"],
         quality["official_verification_score"], quality["quality_score"],
         quality["quality_level"], json.dumps(quality["evidence"], ensure_ascii=False), now),
    )
    fields = ("canonical_title", "location", "job_description", "requirement", "salary",
              "application_url", "official_url")
    for field in fields:
        chosen = _field_value(best, field)
        if not chosen:
            continue
        for record in records:
            source_value = _field_value(record, field)
            if source_value and source_value != chosen:
                c.execute(
                    """INSERT INTO job_field_enrichment(
                         enrichment_id,job_id,field_name,old_value,new_value,source,confidence,created_at)
                       VALUES(?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
                    (_stable_id("enrich", canonical_id, field, record["source_id"], source_value),
                     canonical_id, field, chosen, source_value, record["source_id"],
                     0.95 if _is_official_source(record["source_id"], official_ids) else 0.75, now),
                )
    return quality


def _fetch_rows_for_job_ids(c, query_template, job_ids):
    """Fetch a large job-id set without exceeding backend bind limits."""
    batch_size = 50000 if c.backend == "postgresql" else 900
    rows = []
    for offset in range(0, len(job_ids), batch_size):
        batch = job_ids[offset:offset + batch_size]
        placeholders = ",".join("?" for _ in batch)
        rows.extend(c.execute(
            query_template.format(placeholders=placeholders),
            tuple(batch),
        ).fetchall())
    return rows


def run_fusion(company_limit=100, job_limit=5000, report_dir=None):
    """Run raw backfill and canonical fusion.

    Positive limits retain the bounded pilot behavior. A limit of zero or
    ``None`` is explicitly unbounded for controlled refresh jobs.
    """
    store.init_db()
    c = store.conn()
    before_jobs = c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    raw_result = backfill_raw_repository(c)
    employer_ids, pilot_job_ids = _pilot_job_ids(c, company_limit, job_limit)
    if not pilot_job_ids:
        c.commit()
        c.close()
        return {"raw": {k: v for k, v in raw_result.items() if k != "raw_ids"},
                "pilot": {"companies": 0, "jobs": 0, "sourceRecords": 0},
                "protectedJobsBefore": before_jobs, "protectedJobsAfter": before_jobs}
    source_rows = _fetch_rows_for_job_ids(
        c,
        """SELECT r.*,j.company AS job_company,j.position AS job_position,j.location AS job_location,
                    j.requirements AS job_requirements,j.apply_url AS job_apply_url,
                    j.notice_url AS job_notice_url,j.deadline_at AS job_deadline_at,
                    j.deadline_raw AS job_deadline_raw,j.batch AS job_batch,
                    j.company_nature AS job_company_nature,j.requisition_id,j.source_job_id,
                    j.first_seen_at AS job_first_seen_at,j.last_change_at AS job_last_change_at
               FROM job_source_records r JOIN jobs j ON j.job_id=r.job_id
              WHERE j.job_id IN ({placeholders})""",
        pilot_job_ids,
    )
    source_rows.sort(key=lambda row: (row["job_id"], row["source_id"]))
    official_ids = _official_source_ids(c)
    now = store.now_iso()
    rows_by_canonical = defaultdict(list)
    candidate_index = defaultdict(list)
    existing_links = {
        row["raw_record_id"]: dict(row)
        for row in c.execute("SELECT * FROM fusion_source_job_record").fetchall()
    }
    raw_lookup = raw_result["raw_ids"]
    job_rows = {row["job_id"]: row for row in _fetch_rows_for_job_ids(
        c, "SELECT * FROM jobs WHERE job_id IN ({placeholders})", pilot_job_ids)}
    mapped_companies = {}
    inserted_mappings = 0
    possible_matches = 0
    matched = 0
    no_match = 0

    for source_row in source_rows:
        batch_id = source_row["import_batch_id"] or f"legacy-preserved:{source_row['source_id']}"
        raw_id = raw_lookup.get((source_row["source_id"], batch_id, source_row["job_id"]))
        if not raw_id:
            continue
        raw = c.execute("SELECT * FROM raw_job_source_record WHERE raw_record_id=?", (raw_id,)).fetchone()
        job = job_rows[source_row["job_id"]]
        record = _record_from_raw(raw, job)
        employer_id = mapped_companies.get(record["company"])
        if employer_id is None:
            result = _ensure_employer_mapping(c, record["company"], now)
            employer_id = result[0] or record["employer_id"]
            mapped_companies[record["company"]] = employer_id
            inserted_mappings += 1
        # A raw company without a verified employer entity remains in the
        # warehouse/review queue; it must not create a dangling canonical FK.
        if not employer_id or not c.execute(
                "SELECT 1 FROM employer_entities WHERE employer_id=?",
                (employer_id,)).fetchone():
            c.execute(
                """INSERT INTO data_enrichment_queue(
                     task_id,task_type,target_id,priority,status,retry_count,last_error,
                     created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
                (_stable_id("task", "COMPANY_NORMALIZATION", record["raw_record_id"]),
                 "COMPANY_NORMALIZATION", record["raw_record_id"], 90, "PENDING", 0,
                 "canonical_employer_missing", now, now),
            )
            continue
        record["employer_id"] = employer_id
        linked = existing_links.get(raw_id)
        if linked and linked.get("canonical_job_id"):
            canonical_id = linked["canonical_job_id"]
            match_type = linked["match_type"]
            confidence = linked["match_confidence"]
            evidence = _parse_payload(linked.get("match_evidence"))
        else:
            canonical_id, match_type, confidence, evidence = _match_candidate(
                record, candidate_index[employer_id])
            if not canonical_id:
                canonical_id = _stable_id(
                    "cj", employer_id, _url_key(record["apply_url"] or record["url"]),
                    _norm_title(record["title"]), _norm_location(record["location"]), raw_id)
                no_match += 1
            elif match_type == "POSSIBLE_MATCH":
                possible_matches += 1
            else:
                matched += 1
        # ``fusion_source_job_record.canonical_job_id`` is an FK.  Insert a
        # minimal placeholder first, then aggregate/update it after all source
        # rows for this canonical job have been collected.
        c.execute(
            """INSERT INTO fusion_canonical_jobs(
                 canonical_job_id,canonical_employer_id,canonical_title,source_count,
                 quality_score,quality_level,job_status,production_job_id,created_at,updated_at)
               VALUES(?,?,?,0,0,'C','ACTIVE',?,?,?) ON CONFLICT DO NOTHING""",
            (canonical_id, employer_id, record["title"] or "待确认岗位",
             record["job_id"], now, now),
        )
        c.execute(
            """INSERT INTO fusion_source_job_record(
                 source_record_id,raw_record_id,source_id,canonical_job_id,raw_title,
                 raw_description,raw_url,content_hash,source_last_seen_at,match_type,
                 match_confidence,match_evidence,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(source_record_id) DO UPDATE SET
                 canonical_job_id=excluded.canonical_job_id,match_type=excluded.match_type,
                 match_confidence=excluded.match_confidence,match_evidence=excluded.match_evidence,
                 source_last_seen_at=excluded.source_last_seen_at,updated_at=excluded.updated_at""",
            (_source_record_id(raw_id), raw_id, record["source_id"], canonical_id,
             record["title"], record["description"], record["url"] or record["apply_url"],
             raw["content_hash"], record["last_seen"], match_type, confidence,
             json.dumps(evidence, ensure_ascii=False), now, now),
        )
        record["match_type"] = match_type
        record["match_confidence"] = confidence
        rows_by_canonical[canonical_id].append(record)
        candidate = {
            "id": canonical_id, "title": record["title"], "location": record["location"],
            "url": _url_key(record["apply_url"] or record["url"]),
            "body": _body_fingerprint(record["description"], record["requirement"]),
        }
        if not any(item["id"] == canonical_id for item in candidate_index[employer_id]):
            candidate_index[employer_id].append(candidate)
        if match_type in ("EXACT_MATCH", "HIGH_CONFIDENCE", "POSSIBLE_MATCH"):
            # Store pairwise evidence for every additional source attached to the job.
            prior = c.execute(
                """SELECT raw_record_id FROM fusion_source_job_record
                    WHERE canonical_job_id=? AND raw_record_id<>?""",
                (canonical_id, raw_id),
            ).fetchall()
            for previous in prior:
                a, b = sorted((previous["raw_record_id"], raw_id))
                c.execute(
                    """INSERT INTO job_match_confidence(
                         match_id,raw_record_id_a,raw_record_id_b,canonical_job_id,
                         match_type,confidence,evidence,review_required,created_at)
                       VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
                     (_stable_id("match", a, b), a, b, canonical_id, match_type,
                     confidence, json.dumps(evidence, ensure_ascii=False),
                     1 if match_type == "POSSIBLE_MATCH" else 0, now),
                )

    quality_counts = defaultdict(int)
    for canonical_id, records in rows_by_canonical.items():
        quality = _upsert_canonical(
            c, canonical_id, records[0]["employer_id"], records, now, official_ids)
        quality_counts[quality["quality_level"]] += 1
        for record in records:
            if record["match_type"] == "POSSIBLE_MATCH":
                c.execute(
                    """INSERT INTO data_enrichment_queue(
                         task_id,task_type,target_id,priority,status,retry_count,last_error,
                         created_at,updated_at)
                       VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
                    (_stable_id("task", "JOB_DEDUPLICATION", record["raw_record_id"]),
                     "JOB_DEDUPLICATION", record["raw_record_id"], 70, "PENDING", 0,
                     None, now, now),
                )
    c.commit()
    after_jobs = c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    c.close()
    report = generate_reports(report_dir=report_dir, pilot_job_ids=pilot_job_ids)
    return {
        "raw": {k: v for k, v in raw_result.items() if k != "raw_ids"},
        "pilot": {
            "companies": len(employer_ids), "jobs": len(pilot_job_ids),
            "sourceRecords": len(source_rows), "canonicalJobs": len(rows_by_canonical),
            "matched": matched, "possibleMatches": possible_matches, "newCanonical": no_match,
            "quality": dict(quality_counts), "mappingCandidates": inserted_mappings,
        },
        "protectedJobsBefore": before_jobs, "protectedJobsAfter": after_jobs,
        "reports": report,
    }


def _write_csv(path, fieldnames, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    return path


def _report_root(report_dir=None):
    root = report_dir or os.path.join(config.PROJECT_DIR, "reports")
    os.makedirs(root, exist_ok=True)
    return root


def generate_reports(report_dir=None, pilot_job_ids=None):
    root = _report_root(report_dir)
    c = store.conn()
    rows = c.execute(
        """SELECT r.source_id,r.company,r.position,r.location,r.requirements,r.apply_url,
                  r.raw_json,j.job_id,j.first_seen_at,j.last_change_at
             FROM job_source_records r JOIN jobs j ON j.job_id=r.job_id"""
    ).fetchall()
    by_source = defaultdict(list)
    for row in rows:
        by_source[row["source_id"]].append(row)
    overlap = []
    source_ids = sorted(by_source)
    source_sets = {
        sid: {store.company_key(row["company"]) for row in by_source[sid] if row["company"]}
        for sid in source_ids
    }
    job_sets = {
        sid: {
            f"{store.company_key(row['company'])}|{_norm_title(row['position'])}|"
            f"{_norm_location(row['location'])}"
            for row in by_source[sid] if row["company"] and row["position"]
        } for sid in source_ids
    }
    for a, b in combinations(source_ids, 2):
        shared_companies = len(source_sets[a] & source_sets[b])
        shared_jobs = len(job_sets[a] & job_sets[b])
        union_jobs = len(job_sets[a] | job_sets[b])
        duplicate_rate = round(shared_jobs / max(1, min(len(job_sets[a]), len(job_sets[b]))) * 100, 2)
        complementary = 0
        comparable = 0
        for key in job_sets[a] & job_sets[b]:
            # Compare only a compact signature here; detailed enrichment is stored
            # in job_field_enrichment and remains source-specific.
            comparable += 1
            if key.split("|")[-1] or key.split("|")[1]:
                complementary += 1
        overlap.append({
            "来源A": _source_name(a), "来源B": _source_name(b),
            "source_a_id": a, "source_b_id": b,
            "共同公司数量": shared_companies, "共同岗位数量": shared_jobs,
            "重复率": duplicate_rate,
            "字段互补情况": round(complementary / max(1, comparable) * 100, 2),
            "source_a_jobs": len(job_sets[a]), "source_b_jobs": len(job_sets[b]),
            "union_jobs": union_jobs,
        })
    overlap_path = _write_csv(
        os.path.join(root, "source_overlap_analysis.csv"),
        ["来源A", "来源B", "source_a_id", "source_b_id", "共同公司数量",
         "共同岗位数量", "重复率", "字段互补情况", "source_a_jobs", "source_b_jobs",
         "union_jobs"], overlap)

    merge_rows = [
        dict(row) for row in c.execute(
            """SELECT raw_company_name 原名称,canonical_employer_id 候选主体,
                      match_type 匹配理由,confidence 置信度,
                      review_required 是否需要审核,evidence 证据
                 FROM employer_entity_mapping
                ORDER BY review_required DESC,confidence,raw_company_name"""
        ).fetchall()
    ]
    merge_path = _write_csv(
        os.path.join(root, "employer_merge_candidates.csv"),
        ["原名称", "候选主体", "匹配理由", "置信度", "是否需要审核", "证据"], merge_rows)

    pilot_count = len(pilot_job_ids or [])
    if not pilot_count:
        pilot_count = int(c.execute(
            "SELECT COUNT(DISTINCT production_job_id) FROM fusion_canonical_jobs "
            "WHERE production_job_id IS NOT NULL AND production_job_id<>''"
        ).fetchone()[0])
    canonical_count = int(c.execute("SELECT COUNT(*) FROM fusion_canonical_jobs").fetchone()[0])
    linked_count = int(c.execute(
        "SELECT COUNT(*) FROM fusion_source_job_record WHERE canonical_job_id IS NOT NULL"
    ).fetchone()[0])
    possible = int(c.execute(
        "SELECT COUNT(*) FROM fusion_source_job_record WHERE match_type='POSSIBLE_MATCH'"
    ).fetchone()[0])
    dedup_rows = [{
        "原岗位数量": pilot_count, "合并后数量": canonical_count,
        "合并比例": round((pilot_count - canonical_count) / max(1, pilot_count) * 100, 2),
        "主要重复来源": "；".join(
            f"{row['source_id']}:{row['n']}" for row in c.execute(
                """SELECT source_id,COUNT(*) n FROM fusion_source_job_record
                    GROUP BY source_id ORDER BY n DESC LIMIT 5"""
            ).fetchall()),
        "误匹配风险": "需要审核" if possible else "低",
        "融合来源记录数": linked_count, "可能匹配数": possible,
    }]
    dedup_path = _write_csv(
        os.path.join(root, "job_deduplication_report.csv"),
        ["原岗位数量", "合并后数量", "合并比例", "主要重复来源", "误匹配风险",
         "融合来源记录数", "可能匹配数"], dedup_rows)
    c.close()
    return {
        "sourceOverlap": overlap_path, "employerMerge": merge_path,
        "jobDeduplication": dedup_path,
    }


def asset_dashboard():
    c = store.conn()
    def count(query, params=()):
        return int(c.execute(query, params).fetchone()[0])
    quality = {
        row["quality_level"]: int(row["n"])
        for row in c.execute(
            "SELECT quality_level,COUNT(*) n FROM fusion_canonical_jobs GROUP BY quality_level"
        ).fetchall()
    }
    source_counts = [
        dict(row) for row in c.execute(
            """SELECT r.source_id,COUNT(*) raw_records,
                      COUNT(DISTINCT json_extract(r.raw_payload,'$.company')) companies
                 FROM raw_job_source_record r GROUP BY r.source_id ORDER BY raw_records DESC"""
        ).fetchall()
    ]
    dashboard = {
        "rawSourceRecords": count("SELECT COUNT(*) FROM raw_job_source_record"),
        "sourceRecords": count("SELECT COUNT(*) FROM job_source_records"),
        "sourceImportBatches": count("SELECT COUNT(*) FROM source_import_batch"),
        "canonicalJobs": count("SELECT COUNT(*) FROM fusion_canonical_jobs"),
        "employerEntities": count("SELECT COUNT(*) FROM employer_entities"),
        "employerMappingRows": count("SELECT COUNT(*) FROM employer_entity_mapping"),
        "pendingEmployerMergeCandidates": count(
            "SELECT COUNT(*) FROM employer_entity_mapping WHERE review_required=1"),
        "possibleJobMatches": count(
            "SELECT COUNT(*) FROM fusion_source_job_record WHERE match_type='POSSIBLE_MATCH'"),
        "averageSourcesPerJob": round(float(c.execute(
            "SELECT COALESCE(AVG(source_count),0) FROM fusion_canonical_jobs"
        ).fetchone()[0]), 2),
        "fieldEnrichmentCount": count("SELECT COUNT(*) FROM job_field_enrichment"),
        "officialVerificationCount": count(
            """SELECT COUNT(*) FROM fusion_canonical_jobs
                WHERE official_url<>'' OR EXISTS (
                  SELECT 1 FROM fusion_source_job_record sr
                   WHERE sr.canonical_job_id=fusion_canonical_jobs.canonical_job_id
                     AND sr.source_id LIKE 'ats:%')"""),
        "qualityAB": quality.get("A", 0) + quality.get("B", 0),
        "quality": quality,
        "pendingTasks": count(
            "SELECT COUNT(*) FROM data_enrichment_queue WHERE status='PENDING'"),
        "productionJobs": count("SELECT COUNT(*) FROM jobs"),
        "sourceOverlapRate": round(
            count("SELECT COUNT(*) FROM fusion_source_job_record WHERE match_type IN ('EXACT_MATCH','HIGH_CONFIDENCE')")
            / max(1, count("SELECT COUNT(*) FROM fusion_source_job_record")) * 100, 2),
        "sourceCounts": source_counts,
    }
    c.close()
    return dashboard
