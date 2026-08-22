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
import public_contracts
import store


CONFIRMED_MATCHES = ("EXACT_MATCH", "HIGH_CONFIDENCE")


def enabled_for(actor=None, is_admin=False) -> bool:
    """The deployment flag controls the same read path for every authenticated role."""
    return bool(config.ENABLE_HYBRID_JOB_READ)


def _canonical_rows(job_ids):
    job_ids = list(dict.fromkeys(str(value) for value in job_ids if str(value)))
    if not job_ids:
        return {}
    placeholders = ",".join("?" for _ in job_ids)
    c = store.conn()
    rows = c.execute(
        f"""WITH canonical_match_type AS (
                SELECT canonical_job_id,MIN(match_type) AS match_type
                  FROM fusion_source_job_record
                 WHERE match_type IN ('EXACT_MATCH','HIGH_CONFIDENCE')
                 GROUP BY canonical_job_id
            ), confirmed_job_members_raw AS (
                SELECT fc.canonical_job_id,fc.production_job_id AS job_id
                  FROM fusion_canonical_jobs fc
                  JOIN canonical_match_type match
                    ON match.canonical_job_id=fc.canonical_job_id
                 WHERE fc.production_job_id IS NOT NULL
                   AND TRIM(fc.production_job_id)<>''
                   AND fc.production_job_id IN ({placeholders})
                UNION ALL
                SELECT fsr.canonical_job_id,jsr.job_id
                  FROM fusion_source_job_record fsr
                  JOIN raw_job_source_record raw
                    ON raw.raw_record_id=fsr.raw_record_id
                  JOIN job_source_records jsr
                    ON jsr.source_id=raw.source_id
                   AND COALESCE(jsr.import_batch_id,'')=COALESCE(raw.batch_id,'')
                   AND jsr.source_row_number=raw.row_number
                 WHERE fsr.match_type IN ('EXACT_MATCH','HIGH_CONFIDENCE')
                   AND jsr.job_id IN ({placeholders})
            ), confirmed_job_members_grouped AS (
                SELECT canonical_job_id,job_id
                  FROM confirmed_job_members_raw
                 GROUP BY canonical_job_id,job_id
            ), confirmed_job_members AS (
                SELECT grouped.canonical_job_id,grouped.job_id
                  FROM confirmed_job_members_grouped grouped
                  JOIN (
                    SELECT job_id FROM confirmed_job_members_grouped
                     GROUP BY job_id HAVING COUNT(DISTINCT canonical_job_id)=1
                  ) unambiguous ON unambiguous.job_id=grouped.job_id
            )
            SELECT members.job_id AS production_job_id,
                   fc.canonical_job_id,fc.canonical_title,
                   fc.location AS canonical_location,fc.job_description,
                   fc.requirement,fc.salary,fc.application_url,fc.official_url,
                   fc.source_count,fc.quality_score,fc.quality_level,
                   fc.last_seen_at,match.match_type
              FROM confirmed_job_members members
              JOIN fusion_canonical_jobs fc
                ON fc.canonical_job_id=members.canonical_job_id
              JOIN canonical_match_type match
                ON match.canonical_job_id=fc.canonical_job_id
             WHERE members.job_id IN ({placeholders})""",
        tuple(job_ids) * 3,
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
        job_id = str(row.get("job_id") or "")
        parent_job_id = str(row.get("parent_job_id") or "")
        is_child_opening = bool(parent_job_id and job_id != parent_job_id)
        # Canonical values are only used when non-empty. Source provenance and
        # the existing public relationship ID remain unchanged.
        for target, source in (
            ("position", "canonical_title"),
            ("location", "canonical_location"),
            ("requirements", "requirement"),
            ("apply_url", "application_url"),
        ):
            # A root-level canonical title describes the aggregate recruitment
            # record. It must never replace the identity-bearing title of one
            # concrete child opening under that root.
            if (target == "position" and is_child_opening
                    and str(row.get("position") or "").strip()):
                continue
            # Any P1 work-location fact is the public authority for this job:
            # confirmed facts provide the value, while pending facts require
            # the public pending label. Canonical fusion assets predate that
            # field-level governance and may contain raw option identifiers.
            # Only a job with no governance fact may use the legacy fallback.
            if (target == "location"
                    and str(row.get(
                        "job_work_location_governance_fact_present") or ""
                    ).strip().lower() in ("1", "true", "t", "yes")):
                continue
            value = asset.get(source)
            if target == "location":
                # A canonical location can still contain a provider option ID.
                # It is not a public location fact, so retain the safe legacy
                # fallback (or let the public boundary mark it pending) instead
                # of replacing a concrete city with an empty value.
                value = public_contracts.sanitize_public_text(value)
            if str(value or "").strip():
                row[target] = value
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


def search_job_opportunities(filters=None, page=1, page_size=None, list_view=False):
    rows, total, page, page_size = store.search_job_opportunities(
        filters, page, page_size, hybrid=True, list_view=list_view)
    overlaid, meta = overlay_rows(rows)
    meta["total"] = total
    meta["enabled"] = True
    return overlaid, total, page, page_size, meta


def comparison(filters=None, page_size=100):
    """Return a bounded admin preview comparing legacy and hybrid rows."""
    legacy, total, _, _ = store.search_job_opportunities(filters or {}, 1, page_size)
    hybrid, hybrid_total, _, _, meta = search_job_opportunities(filters or {}, 1, page_size)
    legacy_ids = {str(row.get("job_id")) for row in legacy}
    hybrid_ids = {str(row.get("job_id")) for row in hybrid}
    confirmed_total = _count_confirmed_production_jobs()
    return {
        "legacyTotal": total,
        "hybridTotal": hybrid_total,
        "canonicalOverlayCount": confirmed_total,
        "legacyPassthroughCount": max(0, hybrid_total - confirmed_total),
        "confirmedDuplicateReduction": max(0, total - hybrid_total),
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
