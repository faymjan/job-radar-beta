"""Deterministic public references that never encode raw database keys."""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import threading
import time

import config


PREFIXES = {
    "company": "company-public",
    "job": "job-public",
    "organization": "organization-public",
}
_REFERENCE = re.compile(
    r"^(company-public|job-public|organization-public)-[a-z2-7]{32}$"
)
_KNOWN_REFERENCES_LOCK = threading.RLock()
_RAW_TO_PUBLIC = {kind: {} for kind in PREFIXES}
_PUBLIC_TO_RAW = {kind: {} for kind in PREFIXES}
_REFERENCE_METRICS = {
    "cache_hit": 0,
    "cache_miss": 0,
    "preload_count": 0,
    "preload_runs": 0,
    "resolve_count": 0,
    "resolve_duration_ms": 0.0,
    "resolve_total_duration_ms": 0.0,
    "resolve_max_duration_ms": 0.0,
}
_REQUEST_REFERENCE_METRICS = threading.local()


def _secret() -> bytes:
    return config.SECRETS["SIGN_SECRET"].encode("utf-8")


def _derive_reference(kind: str, value: str) -> str:
    prefix = PREFIXES[kind]
    payload = (kind + "\x00" + value).encode("utf-8")
    digest = hmac.new(_secret(), payload, hashlib.sha256).digest()[:20]
    token = base64.b32encode(digest).decode("ascii").rstrip("=").lower()
    return prefix + "-" + token


def _register_reference(kind: str, value: str, reference: str) -> str:
    raw_map = _RAW_TO_PUBLIC[kind]
    public_map = _PUBLIC_TO_RAW[kind]
    existing = public_map.get(reference)
    if existing and existing != value:
        raise RuntimeError("public reference collision")
    raw_map[value] = reference
    public_map[reference] = value
    return reference


def public_reference(kind: str, internal_value: object) -> str:
    """Return a stable, non-reversible reference for one internal identity."""
    value = str(internal_value or "").strip()
    if kind not in PREFIXES or not value:
        return ""
    if is_public_reference(value, kind):
        return value
    with _KNOWN_REFERENCES_LOCK:
        reference = _RAW_TO_PUBLIC[kind].get(value)
        if reference:
            return reference
        return _register_reference(kind, value, _derive_reference(kind, value))


def is_public_reference(value: object, kind: str | None = None) -> bool:
    text = str(value or "").strip()
    if not _REFERENCE.fullmatch(text):
        return False
    return kind is None or text.startswith(PREFIXES.get(kind, "") + "-")


def resolve_known_reference(kind: str, value: object) -> str | None:
    """Resolve a preloaded reference in O(1), never by querying catalog rows."""
    started = time.perf_counter()
    reference = str(value or "").strip()
    if not is_public_reference(reference, kind):
        return None
    with _KNOWN_REFERENCES_LOCK:
        internal_value = _PUBLIC_TO_RAW[kind].get(reference)
        duration_ms = (time.perf_counter() - started) * 1000
        _REFERENCE_METRICS["resolve_count"] += 1
        _REFERENCE_METRICS["resolve_duration_ms"] = duration_ms
        _REFERENCE_METRICS["resolve_total_duration_ms"] += duration_ms
        _REFERENCE_METRICS["resolve_max_duration_ms"] = max(
            _REFERENCE_METRICS["resolve_max_duration_ms"], duration_ms)
        if internal_value:
            _REFERENCE_METRICS["cache_hit"] += 1
        else:
            _REFERENCE_METRICS["cache_miss"] += 1
        request_metrics = getattr(_REQUEST_REFERENCE_METRICS, "value", None)
        if request_metrics is not None:
            request_metrics["cache_hit"] += 1 if internal_value else 0
            request_metrics["cache_miss"] += 0 if internal_value else 1
            request_metrics["resolve_count"] += 1
            request_metrics["resolve_duration_ms"] += duration_ms
        return internal_value


def begin_request_reference_metrics():
    """Reset aggregate-only reference timing for one local HTTP request."""
    _REQUEST_REFERENCE_METRICS.value = {
        "cache_hit": 0,
        "cache_miss": 0,
        "resolve_count": 0,
        "resolve_duration_ms": 0.0,
    }


def request_reference_metrics() -> dict:
    """Return the current request's resolver metrics without raw identities."""
    metrics = getattr(_REQUEST_REFERENCE_METRICS, "value", None) or {}
    with _KNOWN_REFERENCES_LOCK:
        return {
            "cache_hit": int(metrics.get("cache_hit", 0)),
            "cache_miss": int(metrics.get("cache_miss", 0)),
            "preload_count": int(_REFERENCE_METRICS["preload_count"]),
            "resolve_count": int(metrics.get("resolve_count", 0)),
            "resolve_duration_ms": round(
                float(metrics.get("resolve_duration_ms", 0.0)), 3),
        }


def replace_preloaded_references(values_by_kind: dict[str, object]) -> dict:
    """Atomically rebuild public reference maps from bounded batch-query results.

    The caller supplies only public-scope identities.  The maps are process
    memory only and deliberately never persist raw identities or keys.
    """
    staged_raw = {kind: {} for kind in PREFIXES}
    staged_public = {kind: {} for kind in PREFIXES}
    for kind in PREFIXES:
        for raw_value in values_by_kind.get(kind, ()) or ():
            value = str(raw_value or "").strip()
            if not value:
                continue
            reference = _derive_reference(kind, value)
            previous = staged_public[kind].get(reference)
            if previous and previous != value:
                raise RuntimeError("public reference collision")
            staged_raw[kind][value] = reference
            staged_public[kind][reference] = value
    with _KNOWN_REFERENCES_LOCK:
        for kind in PREFIXES:
            _RAW_TO_PUBLIC[kind] = staged_raw[kind]
            _PUBLIC_TO_RAW[kind] = staged_public[kind]
        _REFERENCE_METRICS["preload_count"] = sum(
            len(staged_raw[kind]) for kind in PREFIXES)
        _REFERENCE_METRICS["preload_runs"] += 1
    return public_reference_metrics()


def public_reference_metrics() -> dict:
    """Return aggregate-only resolver timing without raw identities or secrets."""
    with _KNOWN_REFERENCES_LOCK:
        return {
            "cache_hit": int(_REFERENCE_METRICS["cache_hit"]),
            "cache_miss": int(_REFERENCE_METRICS["cache_miss"]),
            "preload_count": int(_REFERENCE_METRICS["preload_count"]),
            "preload_runs": int(_REFERENCE_METRICS["preload_runs"]),
            "resolve_count": int(_REFERENCE_METRICS["resolve_count"]),
            "resolve_duration_ms": round(
                float(_REFERENCE_METRICS["resolve_duration_ms"]), 3),
            "resolve_total_duration_ms": round(
                float(_REFERENCE_METRICS["resolve_total_duration_ms"]), 3),
            "resolve_max_duration_ms": round(
                float(_REFERENCE_METRICS["resolve_max_duration_ms"]), 3),
        }
