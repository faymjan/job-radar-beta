# -*- coding: utf-8 -*-
"""Registry-driven company source polling.

``company_source_registry`` is the production source of truth. JSON files may
seed that registry, but scheduling, adapter dispatch and health all read from
SQLite so the source count can grow without adding one collector per company.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
import datetime
import os
import threading
import time
import urllib.parse

import ats_sources
import source_migration
import source_registry
import store


DEFAULT_SEED = os.path.join(os.path.dirname(__file__), "ats_sources.json")
BLOCKED_ACCESS = {"login_required", "reauth_required", "authorization_required"}


class ProviderBudget:
    """Small process-local rate budget shared by tenants using one ATS."""

    def __init__(self, interval=0.25):
        self.interval = max(0.0, min(float(interval or 0), 5.0))
        self._lock = threading.Lock()
        self._last_request = {}

    def wait(self, provider):
        if not self.interval:
            return
        with self._lock:
            last = self._last_request.get(provider, 0.0)
            remaining = self.interval - (time.monotonic() - last)
            if remaining > 0:
                time.sleep(remaining)
            self._last_request[provider] = time.monotonic()


def seed_registry(path=DEFAULT_SEED):
    """Idempotently bootstrap known tenants while preserving durable run state."""
    if not path or not os.path.exists(path):
        return {"registered": 0, "inserted": 0, "updated": 0, "invalid": 0}
    feeds = ats_sources.load_registry(path)
    result = {"registered": len(feeds), "inserted": 0, "updated": 0, "invalid": 0}
    existing = {
        row["source_id"] for row in store.get_company_source_registry_rows(include_pending=True)
    }
    for feed in feeds:
        source_id = f"ats:{feed['provider']}:{feed['id']}"
        status, _ = store.upsert_company_source({
            "source_id": source_id,
            "company_name": feed["company"],
            "company_domain": (
                feed.get("companyDomain") or feed.get("evidenceUrl") or ats_sources.endpoint(feed)
            ),
            "careers_url": (
                feed.get("careersUrl") or feed.get("evidenceUrl") or ats_sources.endpoint(feed)
            ),
            "ats_type": feed["provider"],
            "tenant_key": feed["board"],
            "country": feed.get("country") or "",
            "source_priority": feed.get("sourcePriority", 30),
            "discovery_source": feed.get("discoverySource") or "ats_seed",
            "review_status": "verified",
        })
        if status not in ("ok", "duplicate"):
            result["invalid"] += 1
        elif source_id in existing:
            result["updated"] += 1
        else:
            result["inserted"] += 1
    return result


def _seed_metadata(path=DEFAULT_SEED):
    metadata = {}
    if not path or not os.path.exists(path):
        return metadata
    for feed in ats_sources.load_registry(path):
        source_id = f"ats:{feed['provider']}:{feed['id']}"
        metadata[source_id] = dict(feed)
    return metadata


def _workday_api_url(row):
    careers_url = str(row.get("careers_url") or "")
    if "/wday/cxs/" in careers_url:
        return careers_url
    parsed = urllib.parse.urlsplit(careers_url)
    path = [
        part for part in parsed.path.split("/") if part
        and part.lower() not in source_registry._LOCALE_SEGMENTS
    ]
    site = path[0] if path else ""
    tenant = (parsed.hostname or "").split(".")[0] or str(row.get("tenant_key") or "")
    if not parsed.hostname or not site or not tenant:
        return ""
    return urllib.parse.urlunsplit((
        "https", parsed.hostname, f"/wday/cxs/{tenant}/{site}/jobs", "", "",
    ))


def materialize_feed(row, seed=None):
    """Compile one verified registry row into the common ATS adapter contract."""
    seed = dict(seed or {})
    provider = str(row.get("ats_type") or "").strip().lower()
    source_id = str(row.get("source_id") or "").strip()
    feed_id = source_id.rsplit(":", 1)[-1] if ":" in source_id else source_id
    board = str(row.get("tenant_key") or "").strip()
    feed = {
        **seed,
        "id": feed_id,
        "sourceId": source_id,
        "provider": provider,
        "board": board,
        "company": str(row.get("company_name") or "").strip(),
        "companyDomain": str(row.get("company_domain") or "").strip(),
        "careersUrl": str(row.get("careers_url") or "").strip(),
        "country": str(row.get("country") or "").strip(),
        "sourcePriority": int(row.get("source_priority") or 50),
        "discoverySource": str(row.get("discovery_source") or "company_source_registry"),
    }
    if provider == "workday":
        feed["apiUrl"] = str(seed.get("apiUrl") or _workday_api_url(row))
    return feed


def _is_due(row, now=None):
    if not row.get("next_poll_at"):
        return True
    now = now or store.now_iso()
    return str(row["next_poll_at"]) <= now


def _record_non_runnable(row, state, detail, trigger_kind, persist=True):
    source_id = row["source_id"]
    metrics = {
        "recruitment": int(row.get("recruitmentRecords") or row.get("last_recruitment_count") or 0),
        "independent": int(row.get("independentJobCount") or row.get("last_independent_job_count") or 0),
    }
    processing = "waiting_adapter" if state == "adapter_pending" else "waiting_authorization"
    if persist:
        store.record_company_source_sync(
            source_id, state, metrics["recruitment"], metrics["independent"],
            snapshot_tag=f"registry-{store.today_str()}", error=detail,
            trigger_kind=trigger_kind, adapter_type=row.get("ats_type") or "",
            error_code=state, processing_status=processing,
        )
    return {
        "sourceId": source_id,
        "company": row.get("company_name") or "",
        "provider": row.get("ats_type") or "",
        "found": 0, "new": 0, "changed": 0, "closed": 0, "reopened": 0,
        "state": state, "detail": detail, "attempts": 0,
    }


def _poll_with_retry(feed, budget, attempts, backoff, fetcher, dry_run, trigger_kind,
                     write_lock):
    result = None
    for attempt in range(1, attempts + 1):
        budget.wait(feed["provider"])
        try:
            result = ats_sources.sync_feed(
                feed, dry_run=dry_run, fetcher=fetcher,
                trigger_kind=trigger_kind, attempt_number=attempt,
                register=False, write_lock=write_lock)
        except Exception as exc:
            result = {
                "id": feed["id"], "sourceId": feed["sourceId"],
                "provider": feed["provider"], "found": 0, "new": 0,
                "changed": 0, "closed": 0, "reopened": 0,
                "state": "error", "detail": str(exc)[:300],
            }
            if not dry_run and attempt == attempts:
                try:
                    for migration in source_migration.get_source_migrations(
                            feed["sourceId"]):
                        if migration["migration_state"] not in ("LEGACY_ONLY", "PAUSED"):
                            source_migration.record_shadow_failure(
                                feed["sourceId"], exc,
                                company_id=migration["company_id"])
                except Exception:
                    pass
        result["attempts"] = attempt
        result["company"] = feed["company"]
        if result["state"] != "error":
            return result
        if attempt < attempts and backoff:
            time.sleep(min(float(backoff) * (2 ** (attempt - 1)), 15.0))
    return result


def orchestration_summary(rows=None):
    rows = rows if rows is not None else store.get_company_source_registry_rows(
        include_pending=True)
    now = store.now_iso()
    state_counts, processing_counts, adapter_counts = {}, {}, {}
    for row in rows:
        state = str(row.get("health_status") or row.get("state") or "not_run")
        processing = str(row.get("processing_status") or "ready")
        adapter = str(row.get("ats_type") or "unknown")
        state_counts[state] = state_counts.get(state, 0) + 1
        processing_counts[processing] = processing_counts.get(processing, 0) + 1
        adapter_counts[adapter] = adapter_counts.get(adapter, 0) + 1
    verified = [
        row for row in rows
        if row.get("review_status") == "verified" and bool(row.get("sync_enabled"))
    ]
    return {
        "generatedAt": now,
        "registered": len(rows),
        "enabled": len(verified),
        "runnable": sum(row.get("ats_type") in ats_sources.PARSERS for row in verified),
        "due": sum(_is_due(row, now) for row in verified),
        "healthy": sum(
            (row.get("health_status") == "healthy" or row.get("state") == "live_ok")
            for row in verified),
        "retryScheduled": sum(
            (row.get("processing_status") == "retry_scheduled") for row in verified),
        "adapterPending": sum(
            row.get("ats_type") not in ats_sources.PARSERS for row in verified),
        "authorizationRequired": sum(
            row.get("access_status") in BLOCKED_ACCESS for row in verified),
        "stateCounts": state_counts,
        "processingCounts": processing_counts,
        "adapterCounts": adapter_counts,
        "implementedAdapters": sorted(ats_sources.PARSERS),
        "definition": "注册表是唯一调度事实源；JSON 仅作初始化种子，失败或空快照不会清空历史岗位。",
    }


def monitor_company_sources(limit=0, source_ids=None, due_only=False, max_workers=4,
                            attempts=2, rate_interval=0.25, backoff=0.75,
                            dry_run=False, fetcher=None, seed_path=DEFAULT_SEED,
                            trigger_kind="scheduler", normalize=True):
    """Poll every eligible registry source with bounded concurrency and retry."""
    started = time.monotonic()
    bootstrap = seed_registry(seed_path)
    metadata = _seed_metadata(seed_path)
    rows = store.get_company_source_registry_rows(include_pending=True)
    requested = {str(value) for value in (source_ids or []) if str(value)}
    eligible = [
        row for row in rows
        if row.get("review_status") == "verified"
        and bool(row.get("sync_enabled"))
        and source_migration.source_sync_mode(row["source_id"]) != "paused"
        and (not requested or row["source_id"] in requested)
        and (not due_only or requested or _is_due(row))
    ]
    if limit:
        eligible = eligible[:max(1, min(int(limit), 5000))]
    report = {
        "startedAt": store.now_iso(),
        "bootstrap": bootstrap,
        "registered": len(rows),
        "eligible": len(eligible),
        "checked": 0,
        "healthy": 0,
        "failed": 0,
        "quarantined": 0,
        "adapterPending": 0,
        "authorizationRequired": 0,
        "found": 0,
        "new": 0,
        "changed": 0,
        "closed": 0,
        "reopened": 0,
        "dryRun": bool(dry_run),
        "sources": [],
    }
    runnable = []
    for row in eligible:
        provider = str(row.get("ats_type") or "")
        if row.get("access_status") in BLOCKED_ACCESS:
            report["authorizationRequired"] += 1
            report["sources"].append(_record_non_runnable(
                row, "authorization_required", "source_authorization_required",
                trigger_kind, persist=not dry_run))
            continue
        if provider not in ats_sources.PARSERS:
            report["adapterPending"] += 1
            report["sources"].append(_record_non_runnable(
                row, "adapter_pending", "adapter_not_implemented",
                trigger_kind, persist=not dry_run))
            continue
        feed = materialize_feed(row, metadata.get(row["source_id"]))
        if not feed["board"] or (provider == "workday" and not feed.get("apiUrl")):
            report["adapterPending"] += 1
            report["sources"].append(_record_non_runnable(
                row, "adapter_pending", "tenant_or_endpoint_incomplete",
                trigger_kind, persist=not dry_run))
            continue
        if not dry_run:
            store.mark_company_source_processing(row["source_id"], "queued")
        runnable.append(feed)

    budget = ProviderBudget(rate_interval)
    write_lock = threading.Lock()
    worker_count = max(1, min(int(max_workers or 1), 8, len(runnable) or 1))
    attempts = max(1, min(int(attempts or 1), 4))
    with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="source-poll") as pool:
        futures = {
            pool.submit(
                _poll_with_retry, feed, budget, attempts, backoff, fetcher,
                dry_run, trigger_kind, write_lock): feed
            for feed in runnable
        }
        for future in as_completed(futures):
            feed = futures[future]
            try:
                result = future.result()
            except Exception as exc:
                detail = str(exc)[:160]
                result = {
                    "id": feed["id"],
                    "sourceId": feed["sourceId"],
                    "company": feed["company"],
                    "provider": feed["provider"],
                    "found": 0, "new": 0, "changed": 0,
                    "closed": 0, "reopened": 0,
                    "state": "error", "detail": detail, "attempts": attempts,
                }
                if not dry_run:
                    with write_lock:
                        store.set_source_status(
                            feed["sourceId"], "error", detail, job_count=0,
                            success=False, capability="public_ats_api")
                        store.record_company_source_sync(
                            feed["sourceId"], "error", 0, 0,
                            snapshot_tag=f"ats-{store.today_str()}", error=detail,
                            trigger_kind=trigger_kind, adapter_type=feed["provider"],
                            attempt_number=attempts,
                            error_code="orchestrator_worker_exception")
            report["sources"].append(result)
            report["checked"] += 1
            report["healthy"] += int(result["state"] == "live_ok")
            report["failed"] += int(result["state"] == "error")
            report["quarantined"] += int(result["state"] == "quarantined")
            for key in ("found", "new", "changed", "closed", "reopened"):
                report[key] += int(result.get(key) or 0)

    report["sources"].sort(key=lambda item: (item.get("provider", ""), item.get("company", "")))
    if (normalize and not dry_run and report["healthy"]
            and any(not item.get("shadow") for item in report["sources"])):
        report["normalization"] = store.generate_opening_candidates(limit=0)
        report["verification"] = store.verify_deterministic_openings(limit=0)
        report["sourceAssets"] = source_registry.discover_from_existing_jobs().get("assets")
    else:
        report["normalization"] = None
        report["verification"] = None
        report["sourceAssets"] = None
    report["completedAt"] = store.now_iso()
    report["durationMs"] = int((time.monotonic() - started) * 1000)
    report["summary"] = orchestration_summary()
    return report
