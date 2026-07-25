# -*- coding: utf-8 -*-
"""Operational CLI for the additive company source migration.

Examples:
  python3 app/source_migration_cli.py dry-run --db data/job-radar-beta.sqlite3
  python3 app/source_migration_cli.py apply --db data/job-radar-beta.sqlite3 --backup ...
  python3 app/source_migration_cli.py rollback --db ... --company-id co_xxx
"""
import argparse
import json
import os
import shutil
import sqlite3
import tempfile

import config
import source_migration
import store


def _select_database(path, temp_root=None):
    path = os.path.abspath(path)
    store.DB_PATH = path
    config.DB_PATH = path
    runtime_root = temp_root or os.path.dirname(path)
    config.DATA_DIR = runtime_root
    config.BACKUP_DIR = os.path.join(runtime_root, "backups")
    config.UPLOAD_DIR = os.path.join(runtime_root, "uploads")
    config.REPORTS_DIR = os.path.join(runtime_root, "reports")
    config.LOGS_DIR = os.path.join(runtime_root, "logs")


def _consistent_copy(source, target):
    source_connection = sqlite3.connect(f"file:{os.path.abspath(source)}?mode=ro", uri=True)
    target_connection = sqlite3.connect(target)
    try:
        source_connection.backup(target_connection)
    finally:
        target_connection.close()
        source_connection.close()


def _integrity(path):
    connection = sqlite3.connect(f"file:{os.path.abspath(path)}?mode=ro", uri=True)
    try:
        return connection.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        connection.close()


def _document_source_metadata():
    path = os.path.join(config.APP_DIR, "document_sources.json")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            rows = json.load(handle).get("sources", [])
    except (OSError, TypeError, ValueError):
        rows = []
    return {row["id"]: row for row in rows if isinstance(row, dict) and row.get("id")}


def dry_run(args):
    temp_root = tempfile.mkdtemp(prefix="jobradar_source_migration_")
    rehearsal_db = os.path.join(temp_root, "rehearsal.sqlite3")
    try:
        _consistent_copy(args.db, rehearsal_db)
        _select_database(rehearsal_db, temp_root=temp_root)
        before = source_migration.migration_counts()
        store.init_db()
        provenance = store.backfill_legacy_source_provenance(
            _document_source_metadata())
        seeded = source_migration.seed_first_shadow_batch(
            limit=args.batch_size, actor_user_id="dry_run", dry_run=False)
        after = source_migration.migration_counts()
        report = source_migration.write_comparison_report(
            os.path.abspath(args.report), before, after, "dry-run-on-consistent-copy")
        return {
            "ok": report["noUnexpectedJobDrop"],
            "database": os.path.abspath(args.db),
            "rehearsalIntegrity": _integrity(rehearsal_db),
            "provenance": provenance,
            "seed": seeded,
            "report": os.path.abspath(args.report),
            **report,
        }
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)


def apply(args):
    if not args.backup or not os.path.isfile(args.backup):
        raise SystemExit("--backup 必须指向迁移前已验证的一致性备份")
    if _integrity(args.backup) != "ok":
        raise SystemExit("备份完整性校验失败，拒绝迁移")
    _select_database(args.db)
    before = source_migration.migration_counts()
    store.init_db()
    provenance = store.backfill_legacy_source_provenance(
        _document_source_metadata())
    seeded = source_migration.seed_first_shadow_batch(
        limit=args.batch_size, actor_user_id=args.actor, dry_run=False)
    after = source_migration.migration_counts()
    report = source_migration.write_comparison_report(
        os.path.abspath(args.report), before, after, "additive-live-apply")
    if not report["noUnexpectedJobDrop"]:
        raise SystemExit("保护计数下降，迁移已停止；请按报告执行公司级回滚")
    return {
        "ok": True,
        "database": os.path.abspath(args.db),
        "backup": os.path.abspath(args.backup),
        "backupIntegrity": "ok",
        "provenance": provenance,
        "seed": seeded,
        "report": os.path.abspath(args.report),
        **report,
    }


def rollback(args):
    _select_database(args.db)
    store.init_db()
    migration = source_migration.get_company_migration(args.company_id)
    if not migration:
        raise SystemExit("company_id 未进入迁移批次")
    status, item = source_migration.rollback_company(
        args.company_id, args.actor, target_state=args.target_state,
        reason=args.reason, expected_version=migration["state_version"])
    return {
        "ok": status == "ok",
        "status": status,
        "companyId": args.company_id,
        "migration": item,
        "dataDeleted": False,
    }


def main():
    parser = argparse.ArgumentParser(prog="source_migration_cli")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("dry-run", "apply"):
        command = sub.add_parser(name)
        command.add_argument("--db", required=True)
        command.add_argument("--batch-size", type=int, default=20)
        command.add_argument(
            "--report",
            default=f"reports/source-migration-{name}-2026-07-25.json")
    apply_parser = sub.choices["apply"]
    apply_parser.add_argument("--backup", required=True)
    apply_parser.add_argument("--actor", default="migration_cli")
    rollback_parser = sub.add_parser("rollback")
    rollback_parser.add_argument("--db", required=True)
    rollback_parser.add_argument("--company-id", required=True)
    rollback_parser.add_argument(
        "--target-state", choices=("LEGACY_ONLY", "FALLBACK_ACTIVE"),
        default="FALLBACK_ACTIVE")
    rollback_parser.add_argument("--actor", default="migration_cli")
    rollback_parser.add_argument("--reason", default="manual_company_rollback")
    args = parser.parse_args()
    result = {
        "dry-run": dry_run,
        "apply": apply,
        "rollback": rollback,
    }[args.command](args)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
