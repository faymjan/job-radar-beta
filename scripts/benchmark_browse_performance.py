#!/usr/bin/env python3
"""Benchmark the golden PostgreSQL browse path without mutating business data."""

from __future__ import annotations

import argparse
import importlib
import json
import os
import statistics
import subprocess
import sys
import time
import types


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
sys.path.insert(0, APP)


def load_store(mode):
    if mode == "after":
        return importlib.import_module("store")
    source = subprocess.check_output(
        ["git", "show", "HEAD:app/store.py"], cwd=ROOT, text=True)
    module = types.ModuleType("jobradar_store_before")
    module.__file__ = os.path.join(ROOT, "app", "store.py")
    exec(compile(source, module.__file__, "exec"), module.__dict__)
    return module


class TimedConnection:
    def __init__(self, raw, sink):
        self.raw = raw
        self.sink = sink

    def execute(self, sql, params=()):
        started = time.perf_counter()
        result = self.raw.execute(sql, params)
        self.sink.append({
            "seconds": time.perf_counter() - started,
            "sql": str(sql),
            "params": list(params or ()),
        })
        return result

    def __getattr__(self, name):
        return getattr(self.raw, name)


def percentile(values, percent):
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = max(0, min(len(ordered) - 1, int((len(ordered) * percent + 99) // 100) - 1))
    return ordered[index]


def run_endpoint(store, endpoint, page, mode, cold_connection=False):
    sql_events = []
    original_conn = store.conn
    store.conn = lambda: TimedConnection(original_conn(), sql_events)
    try:
        if cold_connection:
            store.db.close_pool()
        started = time.perf_counter()
        if endpoint == "jobs":
            items, total, resolved_page, page_size = store.search_job_opportunities(
                {}, page, 40, hybrid=True, list_view=(mode == "after"))
            if mode == "after":
                import server
                items = [server._job_public(item, list_view=True) for item in items]
            payload = {
                "items": items, "page": resolved_page, "pageSize": page_size,
                "total": total,
                "totalPages": max(1, (total + page_size - 1) // page_size),
            }
            if mode == "before":
                payload["catalogStats"] = store.get_job_catalog_stats(hybrid=True)
                payload["visibilityLedger"] = store.get_job_visibility_ledger(hybrid=True)
        else:
            items, total, resolved_page, page_size = store.list_companies(
                "benchmark-ordinary-user", page=page, page_size=40,
                sort="name", status="all", hybrid=True)
            payload = {
                "items": items, "page": resolved_page, "pageSize": page_size,
                "total": total,
                "totalPages": max(1, (total + page_size - 1) // page_size),
            }
            if mode == "before":
                payload["summary"] = store.get_company_catalog_stats(hybrid=True)
        query_done = time.perf_counter()
        json_started = time.perf_counter()
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        completed = time.perf_counter()
        return {
            "endpoint": endpoint,
            "page": page,
            "total": int(total),
            "rows": len(items),
            "apiSeconds": completed - started,
            "applicationQuerySeconds": query_done - started,
            "sqlExecuteSeconds": sum(event["seconds"] for event in sql_events),
            "jsonSeconds": completed - json_started,
            "jsonBytes": len(body),
            "sqlStatementCount": len(sql_events),
            "sql": sql_events,
        }
    finally:
        store.conn = original_conn


def explain(store, sample, output):
    candidates = [
        event for event in sample["sql"]
        if "LIMIT ? OFFSET ?" in event["sql"] and event["sql"].lstrip().startswith("WITH")
    ]
    if not candidates:
        raise RuntimeError("main paginated CTE was not captured")
    query = max(candidates, key=lambda item: len(item["sql"]))
    connection = store.conn()
    try:
        rows = connection.execute(
            "EXPLAIN (ANALYZE, BUFFERS, VERBOSE, SETTINGS) " + query["sql"],
            query["params"],
        ).fetchall()
    finally:
        connection.close()
    with open(output, "w", encoding="utf-8") as handle:
        handle.write("\n".join(str(row[0]) for row in rows) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("before", "after"), required=True)
    parser.add_argument("--endpoint", choices=("jobs", "companies"), required=True)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--cold-connection", action="store_true")
    parser.add_argument("--output", required=True)
    parser.add_argument("--explain-output")
    args = parser.parse_args()
    if os.environ.get("DATABASE_BACKEND") != "postgresql":
        raise SystemExit("DATABASE_BACKEND=postgresql is required")
    if args.runs < 1:
        raise SystemExit("--runs must be positive")

    store = load_store(args.mode)
    samples = [
        run_endpoint(store, args.endpoint, page, args.mode, args.cold_connection)
        for page in (1, 2)
        for _ in range(args.runs)
    ]
    if args.explain_output:
        explain(store, next(item for item in samples if item["page"] == 2),
                args.explain_output)
    values = [item["apiSeconds"] for item in samples]
    report = {
        "mode": args.mode,
        "endpoint": args.endpoint,
        "runCount": len(samples),
        "connectionMode": "new_pool_per_request" if args.cold_connection else "reused_pool",
        "p50Seconds": statistics.median(values),
        "p95Seconds": percentile(values, 95),
        "samples": [{key: value for key, value in item.items() if key != "sql"}
                    for item in samples],
    }
    with open(args.output, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    store.db.close_pool()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
