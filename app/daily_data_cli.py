"""Operational commands for the daily incremental data pipeline."""

import argparse
import json
import os

import config
import daily_data_pipeline as pipeline
import production_baseline as baseline


def _store(value=None):
    return os.path.abspath(value or os.environ.get(
        "JOBRADAR_DATA_RELEASE_STORE",
        os.path.join(config.DATA_DIR, "daily-data-releases")))


def _print(value):
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def main():
    parser = argparse.ArgumentParser(prog="jobradar-data")
    sub = parser.add_subparsers(dest="command", required=True)
    scan = sub.add_parser("scan-once", help="scan verified sources into immutable staging")
    scan.add_argument("--store")
    scan.add_argument("--input", help="trusted-client or source-results JSON artifact")
    scan.add_argument("--source", action="append", default=[])
    scan.add_argument("--limit", type=int, default=0)
    scan.add_argument("--workers", type=int, default=4)
    scan.add_argument("--due-only", action="store_true")
    scan.add_argument(
        "--baseline", help="verified APPROVED_BASELINE artifact used for governance")
    baseline_cmd = sub.add_parser(
        "baseline-import", help="validate a read-only production export into an approved baseline")
    baseline_cmd.add_argument("--export", required=True)
    baseline_cmd.add_argument("--output", required=True)
    baseline_cmd.add_argument("--expected-public-jobs", type=int, default=48_447)
    baseline_cmd.add_argument("--expected-public-companies", type=int, default=29_361)
    release = sub.add_parser("release-once", help="diff, gate, and create a release")
    release.add_argument("--store")
    release.add_argument("--scan")
    release.add_argument(
        "--baseline", help="verified APPROVED_BASELINE artifact used as previous state")
    release.add_argument("--mode", choices=("AUTO", "MANUAL_APPROVAL", "PAUSED"),
                         default=os.environ.get(
                             "JOBRADAR_DATA_UPDATE_MODE", "MANUAL_APPROVAL").upper())
    release.add_argument(
        "--bootstrap-baseline", action="store_true",
        help="create the first immutable no-business-write baseline release")
    release.add_argument("--public-jobs", type=int,
                         default=int(os.environ.get("JOBRADAR_BASELINE_PUBLIC_JOBS", "0")))
    release.add_argument("--public-companies", type=int,
                         default=int(os.environ.get("JOBRADAR_BASELINE_PUBLIC_COMPANIES", "0")))
    approve = sub.add_parser("approve", help="create immutable approval for a pending release")
    approve.add_argument("--store")
    approve.add_argument("--release", required=True)
    approve.add_argument("--approved-by", default="manual-operator")
    for name in ("apply-dry-run", "apply-once"):
        command = sub.add_parser(name)
        command.add_argument("--store")
        command.add_argument("--release")
        command.add_argument("--applied-by", default="production-data-updater")
        command.add_argument(
            "--manual-approval-file",
            help="external immutable manual-approval attestation JSON")
    args = parser.parse_args()
    root = _store(args.store)
    try:
        baseline_context = None
        baseline_path = getattr(args, "baseline", None) or os.environ.get(
            "JOBRADAR_APPROVED_BASELINE_PATH", "")
        if baseline_path and args.command in {"scan-once", "release-once"}:
            baseline_context = baseline.load_approved_baseline_artifact(
                baseline_path, expected_public_jobs=48_447,
                expected_public_companies=29_361)
        if args.command == "baseline-import":
            imported = baseline.load_production_baseline_export(
                args.export, expected_public_jobs=args.expected_public_jobs,
                expected_public_companies=args.expected_public_companies)
            snapshot = pipeline.build_production_baseline_snapshot(imported)
            artifact = baseline.write_approved_baseline_artifact(
                imported, snapshot, args.output)
            _print({
                "status": "APPROVED_BASELINE",
                "baseline_release_id": artifact["manifest"]["release_id"],
                "artifact_dir": artifact["artifact_dir"],
                "public_jobs": artifact["manifest"]["public_jobs"],
                "public_companies": artifact["manifest"]["public_companies"],
                "quarantine_count": artifact["manifest"]["quarantined_rows"],
            })
            return 0
        if args.command == "scan-once":
            if args.input:
                snapshot = pipeline.scan_external_snapshot(
                    args.input,
                    governance_index=(baseline_context or {}).get("governance_index"))
            else:
                snapshot = pipeline.scan_registered_sources(
                    root, source_ids=args.source, limit=args.limit,
                    max_workers=args.workers, due_only=args.due_only,
                    governance_index=(baseline_context or {}).get("governance_index"))
            path = pipeline.write_scan_snapshot(snapshot, root)
            _print({
                "status": "SCAN_COMPLETE", "snapshot_id": snapshot["snapshot_id"],
                "path": path,
                "records_scanned": sum(source["records_scanned"]
                                       for source in snapshot["sources"]),
                "source_successes": sum(source["health"] == "HEALTHY"
                                        for source in snapshot["sources"]),
                "source_failures": sum(source["health"] != "HEALTHY"
                                       for source in snapshot["sources"]),
                "failed_sources": [{
                    "source_id": source["source_id"],
                    "health": source["health"], "status": source["status"],
                    "error_code": source.get("error_code") or "",
                } for source in snapshot["sources"]
                    if source["health"] != "HEALTHY"],
            })
            return 0
        if args.command == "release-once":
            snapshot = pipeline._read_json(args.scan) if args.scan else pipeline.load_latest_scan(root)
            metrics = {
                "public_jobs": args.public_jobs,
                "public_companies": args.public_companies,
            }
            result = pipeline.create_release(
                snapshot, root, metrics, mode=args.mode,
                bootstrap=args.bootstrap_baseline,
                previous_release=baseline_context)
            manifest = result["manifest"]
            _print({
                "status": manifest["approval_status"],
                "release_id": manifest["release_id"],
                "previous_release_id": manifest["previous_release_id"],
                "quality_gate": manifest["quality_gate_status"],
                "counts": {key: manifest[key] for key in manifest if key.endswith("_count")},
                "source_health": manifest["source_health"],
                "failed_sources": [item for item in manifest["source_runs"]
                                   if item["health"] != "HEALTHY"],
                "release_dir": result["release_dir"],
            })
            return 0 if manifest["quality_gate_status"] == "PASS" else 2
        if args.command == "approve":
            release_dir = (args.release if os.path.isabs(args.release)
                           else os.path.join(root, args.release))
            result = pipeline.approve_release(
                release_dir, root, approved_by=args.approved_by)
            _print({"status": "APPROVED", "release_id": result["manifest"]["release_id"],
                    "approved_by": result["manifest"]["approved_by"],
                    "release_dir": result["release_dir"]})
            return 0
        release_dir = args.release
        if not release_dir:
            next_release = pipeline.discover_next_approved(
                root, pipeline.applied_release_cursor())
            if not next_release:
                _print({"status": "NOOP_NO_NEW_RELEASE"})
                return 0
            release_dir = next_release["release_dir"]
        elif not os.path.isabs(release_dir):
            release_dir = os.path.join(root, release_dir)
        manual_approval = (
            pipeline._read_json(args.manual_approval_file)
            if getattr(args, "manual_approval_file", None) else None)
        result = pipeline.apply_release(
            release_dir, dry_run=args.command == "apply-dry-run",
            applied_by=args.applied_by, manual_approval=manual_approval)
        _print(result)
        return 0
    except pipeline.PipelineError as exc:
        _print({"status": "FAIL_CLOSED", "error_code": exc.code,
                "error_detail": exc.detail})
        return 2
    except Exception as exc:
        _print({"status": "FAIL_CLOSED", "error_code": type(exc).__name__,
                "error_detail": str(exc)[:500]})
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
