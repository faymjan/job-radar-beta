# -*- coding: utf-8 -*-
"""job-radar-beta v4 · 命令行入口。

用法:
  python job_radar.py serve                 # 启动 HTTP 服务(需 SESSION/SIGN/CSRF 密钥)
  python job_radar.py initdb                # 仅建库
  python job_radar.py collect [--seed path] # 每日采集/差异/评分/shadow推送
  python job_radar.py create-invite EMAIL   # 生成一次性邀请码(首批账号)
  python job_radar.py backup [--out PATH] [--verify PATH]  # VACUUM INTO 备份/恢复校验
  python job_radar.py health                # 探活(读写探针)
  python job_radar.py baseline-status       # 查看 live baseline 状态(建立时间/各来源/稳定计数)
  python job_radar.py establish-baseline    # 显式标记 live baseline 已建立(等价 reconcile 首次对齐)
  python job_radar.py shadow-run [N]        # 影子运行: 连续处理 N 次已暂存快照, 不发送邮件(默认 N=3)
"""
import sys, os, argparse

import config
import store

def main():
    ap = argparse.ArgumentParser(prog="job_radar")
    sub = ap.add_subparsers(dest="cmd")

    sub.add_parser("serve")
    sub.add_parser("initdb")
    p_collect = sub.add_parser("collect"); p_collect.add_argument("--seed", default=None)
    sub.add_parser("recompute-deadlines")
    p_base = sub.add_parser("import-baseline")
    p_base.add_argument("--path", default=None, help="真实池 JSON 路径; 缺省用 app/baseline_jobs.json")
    p_inv = sub.add_parser("create-invite"); p_inv.add_argument("email")
    p_bk = sub.add_parser("backup")
    p_bk.add_argument("--out", default=None)
    p_bk.add_argument("--verify", default=None)
    sub.add_parser("health")
    sub.add_parser("sync-cron")   # 处理最近一次客户端上传快照; 无新快照仅记录「无新客户端快照」
    p_syncinfo = sub.add_parser("last-sync")  # 查看最近一次 sync 处理记录
    sub.add_parser("baseline-status")  # 查看 live baseline 状态(P0 闭环: 基线建立时间/各来源/稳定计数)
    sub.add_parser("establish-baseline")  # 显式标记 live baseline 已建立(等价 reconcile 首次对齐)
    p_shadow = sub.add_parser("shadow-run")  # 影子运行: 连续处理已暂存快照, 不发送邮件
    p_shadow.add_argument("n", type=int, nargs="?", default=3, help="连续影子运行次数(默认 3)")

    args = ap.parse_args()
    cmd = args.cmd or "serve"

    if cmd == "serve":
        config.require_secrets()
        store.init_db()
        import server
        server.serve()
        return

    if cmd == "sync-cron":
        # 验收 #一.7: 处理最近一次成功上传的快照; 无新快照则只记录「无新客户端快照」, 不重放旧快照
        config.require_secrets()
        store.init_db()
        import tasks
        r = tasks.sync_cron()
        print("sync-cron:", r)
        return

    if cmd == "last-sync":
        config.require_secrets()
        store.init_db()
        row = store.last_sync_run()
        print("last-sync:", row)
        return

    if cmd == "initdb":
        config.require_secrets()  # 建库也要求密钥(避免半启动)
        store.init_db()
        print("initdb ok:", config.DB_PATH)
        return

    if cmd == "collect":
        config.require_secrets()
        store.init_db()
        import tasks
        r = tasks.collect()
        print("collect:", r)
        return

    if cmd == "recompute-deadlines":
        config.require_secrets()
        store.init_db()
        n = store.recompute_deadlines()
        m = store.flag_web_clue_jobs()
        print(f"recompute-deadlines: updated={n} web_clue_flagged={m}")
        return

    if cmd == "import-baseline":
        config.require_secrets()
        store.init_db()
        import tasks
        new_n, unchanged_n, skipped = tasks.import_baseline(args.path)
        print(f"import-baseline: new={new_n} unchanged={unchanged_n} skipped_removed={skipped}")
        return

    if cmd == "create-invite":
        config.require_secrets()
        store.init_db()
        code = store.create_invite(args.email)
        print(f"invite_code={code}  email={args.email}")
        print("将该码发给用户, 用户在 /login 用「邀请码注册」设置独立密码。")
        return

    if cmd == "backup":
        config.require_secrets()
        store.init_db()
        import backup
        if args.verify:
            ok, src, res = backup.verify(args.verify)
            print("verify ok:", ok)
            print("src :", src)
            print("rest:", res)
            sys.exit(0 if ok else 1)
        out = backup.backup(out=args.out)
        print("backup ->", out)
        return

    if cmd == "health":
        config.require_secrets()
        store.init_db()
        ok, detail = store.health_check_rw()
        print("health ok:", ok, detail)
        sys.exit(0 if ok else 1)

    if cmd == "baseline-status":
        config.require_secrets()
        store.init_db()
        import json as _json
        status = store.get_meta("live_baseline_status", "not_established")
        stable = store.get_meta("stable_snapshot_count", "0")
        established_at = store.get_meta("live_baseline_established_at", "")
        c = store.conn()
        sources = c.execute("SELECT source_id,state,capability,job_count,last_success_at,last_attempt_at,detail FROM source_status ORDER BY source_id").fetchall()
        total_jobs = c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        total_occ = c.execute("SELECT COUNT(*) FROM job_source_occurrences WHERE active=1").fetchone()[0]
        audits = c.execute("SELECT COUNT(*) FROM audit_logs WHERE action='live_baseline_established'").fetchone()[0]
        c.close()
        print(f"live_baseline_status: {status}")
        print(f"established_at: {established_at or '(未建立)'}")
        print(f"stable_snapshot_count: {stable} (开启推送阈值: {config.STABLE_SNAPSHOTS_BEFORE_PUSH})")
        print(f"reconcile_mode: {'ON' if config.RECONCILE_MODE else 'OFF'}")
        print(f"total_jobs: {total_jobs}")
        print(f"active_occurrences: {total_occ}")
        print(f"baseline_audit_count: {audits}")
        print("sources:")
        for s in sources:
            print(f"  {s['source_id']}: state={s['state']} capability={s['capability']} jobs={s['job_count']} last_success={s['last_success_at']} detail={s['detail']}")
        return

    if cmd == "establish-baseline":
        config.require_secrets()
        store.init_db()
        import datetime as _dt
        ts = store.now_iso()
        store.set_meta("live_baseline_status", "established")
        store.set_meta("live_baseline_established_at", ts)
        store.set_meta("stable_snapshot_count", "0")
        store.audit(None, "system", "live_baseline_established",
                    detail=f"手动标记 live baseline 已建立(establish-baseline 命令); 时间={ts}")
        print(f"live baseline established at {ts}")
        print("后续真实快照将进入 established 模式(稳定计数达标后开启新增推送)")
        return

    if cmd == "shadow-run":
        config.require_secrets()
        store.init_db()
        import tasks, json as _json
        n = max(1, int(args.n))
        results = []
        for i in range(n):
            path = store.latest_staged_snapshot()
            if not path:
                results.append({"run": i+1, "event": "no_new_snapshot", "new": 0, "changed": 0, "push_new": 0, "push_changed": 0})
                print(f"shadow-run [{i+1}/{n}]: no_new_snapshot (无已暂存快照)")
                continue
            new_n, changed_n, seen, event, push_new, push_changed, report = tasks.process_client_snapshot(path)
            store.mark_snapshot_processed(path)
            store.record_sync_run(event, snapshot=os.path.basename(path), new_jobs=new_n, changed_jobs=changed_n,
                                  detail=f"shadow-run[{i+1}/{n}] sources={seen} event={event} push_new={push_new} push_changed={push_changed}")
            r = {"run": i+1, "event": event, "new": new_n, "changed": changed_n,
                 "push_new": push_new, "push_changed": push_changed, "sources": seen}
            results.append(r)
            print(f"shadow-run [{i+1}/{n}]: event={event} new={new_n} changed={changed_n} push_new={push_new} push_changed={push_changed} sources={seen}")
        # 影子运行不发送任何真实邮件/微信/短信
        print(f"\nshadow-run complete: {n} runs, 0 emails sent")
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return

    ap.print_help()

if __name__ == "__main__":
    main()
