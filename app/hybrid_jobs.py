# -*- coding: utf-8 -*-
"""Read-only hybrid job view for the public beta.

The production ``jobs``/``job_openings`` tables remain authoritative for IDs and
user relationships.  This module only overlays a confirmed, bounded fusion
asset onto rows returned by the legacy opportunity query.  Possible matches and
unmapped rows are deliberately left separate.
"""
from __future__ import annotations

import json

import config
import store


CONFIRMED_MATCHES = ("EXACT_MATCH", "HIGH_CONFIDENCE")


def enabled_for(actor=None, is_admin=False) -> bool:
    """Return whether a request may use the hybrid read path."""
    if not config.ENABLE_HYBRID_JOB_READ:
        return False
    if is_admin:
        return True
    email = str((actor or {}).get("email") or "").strip().lower()
    return email in config.HYBRID_READ_TEST_EMAILS


def _canonical_rows(job_ids):
    if not job_ids:
        return {}
    placeholders = ",".join("?" for _ in job_ids)
    c = store.conn()
    rows = c.execute(
        f"""SELECT fc.production_job_id,fc.canonical_job_id,fc.canonical_title,
                   fc.location AS canonical_location,fc.job_description,
                   fc.requirement,fc.salary,fc.application_url,fc.official_url,
                   fc.source_count,fc.quality_score,fc.quality_level,
                   fc.last_seen_at,
                   COALESCE(MIN(fsr.match_type),'NO_MATCH') AS match_type
              FROM fusion_canonical_jobs fc
              LEFT JOIN fusion_source_job_record fsr
                ON fsr.canonical_job_id=fc.canonical_job_id
             WHERE fc.production_job_id IN ({placeholders})
             GROUP BY fc.canonical_job_id""",
        tuple(job_ids),
    ).fetchall()
    c.close()
    result = {}
    for row in rows:
        item = dict(row)
        if item["match_type"] not in CONFIRMED_MATCHES:
            continue
        # A production ID may only have one confirmed overlay. If data is
        # ambiguous, keeping the legacy row is safer than choosing silently.
        if item["production_job_id"] in result:
            result[item["production_job_id"]] = None
        else:
            result[item["production_job_id"]] = item
    return {key: value for key, value in result.items() if value}


def overlay_rows(rows):
    """Overlay confirmed canonical fields while preserving legacy job IDs."""
    rows = [dict(row) for row in (rows or [])]
    ids = []
    for row in rows:
        ids.append(str(row.get("parent_job_id") or row.get("job_id") or ""))
    canonical = _canonical_rows([value for value in ids if value])
    overlay_count = 0
    for row in rows:
        source_id = str(row.get("parent_job_id") or row.get("job_id") or "")
        asset = canonical.get(source_id)
        if not asset:
            row.setdefault("hybrid_source", "legacy")
            continue
        # Canonical values are only used when non-empty. Source provenance and
        # the existing public relationship ID remain unchanged.
        for target, source in (
            ("position", "canonical_title"),
            ("location", "canonical_location"),
            ("requirements", "requirement"),
            ("apply_url", "application_url"),
        ):
            if str(asset.get(source) or "").strip():
                row[target] = asset[source]
        if asset.get("job_description") and not str(row.get("enriched_requirements") or "").strip():
            row["enriched_requirements"] = asset["job_description"]
        row["hybrid_source"] = "canonical_overlay"
        row["canonical_job_id"] = asset["canonical_job_id"]
        row["canonical_source_count"] = int(asset.get("source_count") or 0)
        row["canonical_quality_score"] = float(asset.get("quality_score") or 0)
        row["canonical_quality_level"] = asset.get("quality_level") or "C"
        row["canonical_last_seen_at"] = asset.get("last_seen_at")
        row["canonical_official_url"] = asset.get("official_url") or ""
        overlay_count += 1
    return rows, {
        "overlayCount": overlay_count,
        "legacyPassthroughCount": max(0, len(rows) - overlay_count),
        "total": len(rows),
    }


def search_job_opportunities(filters=None, page=1, page_size=None):
    rows, total, page, page_size = store.search_job_opportunities(filters, page, page_size)
    overlaid, meta = overlay_rows(rows)
    meta["total"] = total
    return overlaid, total, page, page_size, meta


def comparison(filters=None, page_size=100):
    """Return a bounded admin preview comparing legacy and hybrid rows."""
    legacy, total, _, _ = store.search_job_opportunities(filters or {}, 1, page_size)
    hybrid, _, _, _, meta = search_job_opportunities(filters or {}, 1, page_size)
    legacy_ids = {str(row.get("job_id")) for row in legacy}
    hybrid_ids = {str(row.get("job_id")) for row in hybrid}
    confirmed_total = _count_confirmed_production_jobs()
    return {
        "legacyTotal": total,
        "hybridTotal": total,
        "canonicalOverlayCount": confirmed_total,
        "legacyPassthroughCount": max(0, total - confirmed_total),
        "confirmedDuplicateReduction": 0,
        "possibleDuplicateCount": _count_possible_matches(),
        "incompleteCount": _count_incomplete(),
        "unknownEligibilityCount": _count_unknown_eligibility(),
        "closedCount": _count_closed(),
        "newVisibleRows": sorted(hybrid_ids - legacy_ids),
        "removedRows": sorted(legacy_ids - hybrid_ids),
        "coverageRate": 100.0,
    }


def _count_confirmed_production_jobs():
    c = store.conn()
    value = c.execute(
        """SELECT COUNT(DISTINCT fc.production_job_id)
             FROM fusion_canonical_jobs fc
             JOIN fusion_source_job_record fsr
               ON fsr.canonical_job_id=fc.canonical_job_id
            WHERE fc.production_job_id IS NOT NULL
              AND fc.production_job_id<>'' 
              AND fsr.match_type IN ('EXACT_MATCH','HIGH_CONFIDENCE')"""
    ).fetchone()[0]
    c.close()
    return int(value or 0)


def _count_possible_matches():
    c = store.conn()
    value = c.execute(
        "SELECT COUNT(*) FROM fusion_source_job_record WHERE match_type='POSSIBLE_MATCH'"
    ).fetchone()[0]
    c.close()
    return int(value or 0)


def _count_incomplete():
    c = store.conn()
    value = c.execute(
        """SELECT COUNT(*) FROM jobs
           WHERE TRIM(COALESCE(company,''))='' OR TRIM(COALESCE(position,''))=''
              OR TRIM(COALESCE(location,''))='' OR TRIM(COALESCE(apply_url,''))=''"""
    ).fetchone()[0]
    c.close()
    return int(value or 0)


def _count_unknown_eligibility():
    c = store.conn()
    try:
        value = c.execute(
            """SELECT COUNT(*) FROM job_graduate_eligibility
               WHERE audience_type IN ('UNCERTAIN','UNKNOWN')"""
        ).fetchone()[0]
    except Exception:
        value = 0
    c.close()
    return int(value or 0)


def _count_closed():
    c = store.conn()
    value = c.execute(
        "SELECT COUNT(*) FROM jobs WHERE deadline_status IN ('EXPIRED','OFFICIAL_CLOSED')"
    ).fetchone()[0]
    c.close()
    return int(value or 0)
