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
  python job_radar.py normalize-openings     # 生成独立岗位候选(不自动核验)
  python job_radar.py ai-extract-openings    # AI提取模糊记录(仍只生成候选)
  python job_radar.py enrich-jobs             # 从公开官网页保守补全岗位字段
  python job_radar.py monitor-ats              # 同步已登记的公开 ATS 职位板
  python job_radar.py translate-jobs           # 建立英文岗位中文检索缓存
  python job_radar.py cloud-source-monitor      # 验证 WPS/腾讯文档/飞书云端授权
  python job_radar.py prepare-notifications     # 为 VIP 生成 HTML 邮件队列
  python job_radar.py send-notifications        # 发送到期的 HTML 邮件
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
    p_openings = sub.add_parser("normalize-openings")
    p_openings.add_argument("--limit", type=int, default=0, help="最多处理招聘信息数，0=全部")
    p_openings.add_argument("--parent-job-id", default=None, help="仅处理指定父招聘信息")
    p_ai_openings = sub.add_parser("ai-extract-openings")
    p_ai_openings.add_argument("--limit", type=int, default=30, help="最多调用 AI 处理的招聘信息数(上限100)")
    p_ai_openings.add_argument("--parent-job-id", default=None, help="仅处理指定父招聘信息")
    p_verify_openings = sub.add_parser("verify-openings-safe", help="发布原文可证明且企业字段完整的单岗位")
    p_verify_openings.add_argument("--limit", type=int, default=0, help="最多发布数量，0=全部")
    p_enrich = sub.add_parser("enrich-jobs")
    p_enrich.add_argument("--limit", type=int, default=20, help="本次最多访问的招聘信息数(上限200)")
    p_enrich.add_argument("--parent-job-id", default=None, help="仅补全指定招聘信息")
    p_enrich.add_argument("--retry", action="store_true", help="重新尝试已有补全记录")
    p_enrich.add_argument("--delay", type=float, default=0.5, help="不同页面请求之间的等待秒数")
    p_enrich.add_argument("--dry-run", action="store_true", help="只验证抓取与解析，不写入数据库")
    p_verify = sub.add_parser("verify-company", help="用可审计证据核验企业行业与性质")
    p_verify.add_argument("--company", required=True)
    p_verify.add_argument("--industry", default="")
    p_verify.add_argument("--nature", default="")
    p_verify.add_argument("--evidence-url", required=True)
    p_verify.add_argument("--evidence-title", default="")
    sub.add_parser("company-coverage", help="查看行业和企业性质核验覆盖率")
    p_official = sub.add_parser("monitor-official", help="监控管理员登记的公开官网 JobPosting")
    p_official.add_argument("--registry", required=True, help="官网来源登记 JSON")
    p_official.add_argument("--limit", type=int, default=20)
    p_official.add_argument("--delay", type=float, default=1.0)
    p_official.add_argument("--dry-run", action="store_true")
    p_ncss = sub.add_parser("monitor-ncss", help="低频监控国家大学生就业服务平台公开单岗位")
    p_ncss.add_argument("--pages", type=int, default=1, help="读取最新列表页数(1-10，每页20条)")
    p_ncss.add_argument("--detail-limit", type=int, default=20, help="本次最多核验的详情数(1-200)")
    p_ncss.add_argument("--delay", type=float, default=0.6, help="公开页面之间的等待秒数")
    p_ncss.add_argument("--dry-run", action="store_true")
    p_ats = sub.add_parser("monitor-ats", help="同步管理员登记的公开 ATS 职位板")
    p_ats.add_argument("--registry", default=os.path.join(os.path.dirname(__file__), "ats_sources.json"),
                       help="ATS 来源登记 JSON")
    p_ats.add_argument("--limit", type=int, default=50, help="本次最多检查的已登记职位板")
    p_ats.add_argument("--delay", type=float, default=0.4, help="各公开 ATS 请求间隔秒数")
    p_ats.add_argument("--dry-run", action="store_true", help="只验证连通性和解析，不写入数据库")
    p_translate = sub.add_parser("translate-jobs", help="为英文岗位建立中文检索与阅读缓存")
    p_translate.add_argument("--limit", type=int, default=200, help="本次最多处理数量(上限50000)")
    p_translate.add_argument("--ai", action="store_true",
                             help="使用已配置的低成本模型翻译官网要求；默认只用本地岗位词典")
    p_cloud_sources = sub.add_parser(
        "cloud-source-monitor", help="验证登录型文档的加密云端授权状态")
    p_cloud_sources.add_argument(
        "--provider", choices=("all", "wps", "tencent_docs", "feishu"), default="all")
    p_curated = sub.add_parser("import-official-details",
                               help="导入公司/岗位/链接均匹配的官方详情证据清单")
    p_curated.add_argument("--registry", default=os.path.join(os.path.dirname(__file__),
                           "curated_job_details.json"))
    p_prepare_notifications = sub.add_parser("prepare-notifications",
                                              help="为 VIP 生成高匹配岗位邮件队列")
    p_prepare_notifications.add_argument("--limit-per-user", type=int, default=5)
    p_send_notifications = sub.add_parser("send-notifications",
                                           help="通过已配置 SMTP 发送到期提醒")
    p_send_notifications.add_argument("--limit", type=int, default=20)

    args = ap.parse_args()
    cmd = args.cmd or "serve"

    if cmd == "serve":
        config.require_secrets()
        store.init_db()
        store.flag_web_clue_jobs()
        # VIP 推荐使用岗位级目标；启动时仅在岗位版本指纹变化后重建保守拆分索引。
        store.ensure_opening_candidates()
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

    if cmd == "normalize-openings":
        config.require_secrets()
        store.init_db()
        result = store.generate_opening_candidates(limit=args.limit, parent_job_id=args.parent_job_id)
        import json as _json
        print("normalize-openings:", _json.dumps(result, ensure_ascii=False))
        print("所有新结果均为 candidate；未经管理员核验前不计入独立岗位。")
        return

    if cmd == "ai-extract-openings":
        config.require_secrets()
        store.init_db()
        result = store.generate_ai_opening_candidates(limit=args.limit, parent_job_id=args.parent_job_id)
        import json as _json
        print("ai-extract-openings:", _json.dumps(result, ensure_ascii=False))
        print("AI 结果必须通过原文证据校验，且仍为 candidate；未经管理员核验前不计入独立岗位。")
        return

    if cmd == "verify-openings-safe":
        config.require_secrets()
        store.init_db()
        store.ensure_opening_candidates()
        import json as _json
        result = store.verify_deterministic_openings(limit=args.limit)
        store.audit(None, "system", "deterministic_openings_verified",
                    detail=f"verified={result['verified']} invalid={result['invalidEvidence']} "
                           f"duplicates={result['duplicateHeldForReview']}")
        print(_json.dumps(result, ensure_ascii=False, indent=2))
        print("原文可证明的单岗位进入岗位库；企业字段不完整的继续在线补全，疑似重复不重复展示。")
        return

    if cmd == "enrich-jobs":
        config.require_secrets()
        store.init_db()
        import job_enrichment
        result = job_enrichment.enrich_jobs(limit=args.limit, parent_job_id=args.parent_job_id,
            retry=args.retry, delay=args.delay, dry_run=args.dry_run)
        import json as _json
        print("enrich-jobs:", _json.dumps(result, ensure_ascii=False))
        print("只写入官网可核验字段；原始四来源记录保持不变。")
        return

    if cmd == "verify-company":
        config.require_secrets()
        store.init_db()
        status, affected = store.verify_company_facts(
            args.company, args.industry, args.nature, args.evidence_url,
            args.evidence_title, verified_by="cli_admin")
        if status != "ok":
            print(f"verify-company: {status} affected={affected}")
            sys.exit(1)
        store.audit(None, "admin", "company_facts_verified",
                    detail=f"company={args.company} affected={affected}")
        print(f"verify-company: ok affected={affected}")
        return

    if cmd == "company-coverage":
        config.require_secrets()
        store.init_db()
        import json as _json
        print(_json.dumps(store.company_verification_coverage(), ensure_ascii=False, indent=2))
        return

    if cmd == "prepare-notifications":
        config.require_secrets()
        store.init_db()
        import notifications, json as _json
        print(_json.dumps(notifications.prepare_vip_alerts(args.limit_per_user),
                          ensure_ascii=False, indent=2))
        return

    if cmd == "send-notifications":
        config.require_secrets()
        store.init_db()
        import notifications, json as _json
        print(_json.dumps(notifications.send_pending(args.limit), ensure_ascii=False, indent=2))
        return

    if cmd == "monitor-official":
        config.require_secrets()
        store.init_db()
        import official_sources, json as _json
        result = official_sources.monitor_registry(args.registry, args.limit, args.delay, args.dry_run)
        if not args.dry_run:
            store.audit(None, "system", "official_sources_monitor",
                        detail=f"checked={result['checked']} found={result['found']} new={result['new']} failed={result['failed']}")
        print(_json.dumps(result, ensure_ascii=False, indent=2))
        print("仅采集公开官网明确提供的 schema.org JobPosting；不绕过登录、验证码或 robots 规则。")
        return

    if cmd == "monitor-ncss":
        config.require_secrets()
        store.init_db()
        import public_sources, json as _json
        result = public_sources.monitor_ncss(
            pages=args.pages, detail_limit=args.detail_limit, delay=args.delay, dry_run=args.dry_run)
        if not args.dry_run:
            store.audit(None, "system", "ncss_public_monitor",
                        detail=f"complete={result['complete']} incomplete={result['incomplete']} "
                               f"new={result['new']} changed={result['changed']} failed={result['failed']}")
        print(_json.dumps(result, ensure_ascii=False, indent=2))
        print("仅发布同时具备单岗位 ID、公司、岗位、行业和企业性质的公开记录。")
        return

    if cmd == "monitor-ats":
        config.require_secrets()
        store.init_db()
        import ats_sources, json as _json
        result = ats_sources.monitor_registry(
            args.registry, limit=args.limit, delay=args.delay, dry_run=args.dry_run)
        if not args.dry_run:
            store.audit(None, "system", "public_ats_monitor",
                        detail=f"checked={result['checked']} found={result['found']} "
                               f"new={result['new']} changed={result['changed']} failed={result['failed']}")
            import job_translation
            result["translations"] = job_translation.backfill(limit=50000, use_ai=False)
        print(_json.dumps(result, ensure_ascii=False, indent=2))
        print("仅读取官方文档允许匿名 GET 的公开职位板；同步后自动更新中文岗位检索缓存。")
        return

    if cmd == "import-official-details":
        config.require_secrets()
        store.init_db()
        import curated_details, json as _json
        result = curated_details.apply_registry(args.registry)
        store.audit(None, "system", "curated_official_details_import",
                    detail=f"registered={result['registered']} applied={result['applied']} "
                           f"unchanged={result['unchanged']} rejected={result['rejected']}")
        print(_json.dumps(result, ensure_ascii=False, indent=2))
        print("只更新已存在且公司、岗位和官方链接完全匹配的记录；不创建岗位。")
        return

    if cmd == "translate-jobs":
        config.require_secrets()
        store.init_db()
        import job_translation, json as _json
        result = job_translation.backfill(limit=args.limit, use_ai=args.ai)
        store.audit(None, "system", "job_translation_backfill",
                    detail=f"selected={result['selected']} translated={result['translated']} "
                           f"ai={result['aiCached']} glossary={result['glossary']}")
        print(_json.dumps(result, ensure_ascii=False, indent=2))
        if args.ai and not config.DEEPSEEK_API_KEY:
            print("未配置模型密钥：已安全降级为本地岗位词典，未伪造官网要求译文。")
        else:
            print("中文字段为独立缓存；英文原文继续保留，并在来源内容变化后按哈希失效。")
        return

    if cmd == "cloud-source-monitor":
        config.require_secrets()
        store.init_db()
        import source_authorization, json as _json
        result = (source_authorization.verify_all() if args.provider == "all"
                  else source_authorization.verify_provider(args.provider))
        print(_json.dumps(result, ensure_ascii=False, indent=2))
        return

    if cmd == "import-baseline":
        config.require_secrets()
        store.init_db()
        import tasks
        new_n, unchanged_n, skipped = tasks.import_baseline(args.path)
        store.ensure_opening_candidates()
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
